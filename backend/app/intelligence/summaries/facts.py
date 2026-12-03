"""One numbered list of facts, for every reader (Stage 3).

The nurse brief and the admin summary are both written *from this list and
nothing else*. Each fact is a short clinical statement with an id (`F1`, `F2`…)
and a record of where it came from, so a summary line can cite it and a reader
can check it.

What goes in, in order — the order is the priority, because the list is capped
and the cap must cut the least important facts:

1. **Documents** — verified facts (confirmed / edited / added) of documents
   verified in the window, out-of-range ones flagged. For the admin audience,
   unverified proposals too, each marked `[unverified]`.
2. **Alerts** — every open alert, and alerts raised in the window.
3. **Medication changes** in the window.
4. **Doses not given** (skipped or refused) in the window, per medicine.
5. **Readings** — the latest reading, and any measure that moved more than its
   noise floor between the first and last reading of the window.
6. **The last visit** — when and who, and the nurse's notes, **quoted**.

Nurse notes and document text are data. They are quoted, never paraphrased,
and nothing in them is an instruction to anything downstream.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ...core.intelligence import FACTS_MAX, NOTE_QUOTE_MAX, READING_CHANGE_FLOOR
from ...database import now
from ...models import (
    Alert,
    AlertStatus,
    Document,
    DocumentStatus,
    ExtractedFact,
    FactStatus,
    Medication,
    MedicationChange,
    MedicationLog,
    MedicationLogStatus,
    Nurse,
    Patient,
    Visit,
    VisitStatus,
    Vital,
)


@dataclass
class Fact:
    id: str
    kind: str  # document | alert | medication_change | doses | reading | trend | visit
    text: str
    source: dict[str, Any] = field(default_factory=dict)
    #: `None` for facts that aren't from documents; False marks an unverified proposal.
    verified: bool | None = None
    #: Worth acting on: an out-of-range lab value, an open alert, a missed dose.
    flagged: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "text": self.text,
            "source": self.source,
            "verified": self.verified,
            "flagged": self.flagged,
        }


@dataclass
class FactList:
    facts: list[Fact]
    since: datetime
    #: How the window was chosen, for the reader: "since the last visit on 3 Nov".
    since_label: str

    def by_id(self) -> dict[str, Fact]:
        return {fact.id: fact for fact in self.facts}

    def render(self) -> str:
        """The prompt form: one fact per line, id first."""
        return "\n".join(f"{fact.id}: {fact.text}" for fact in self.facts)


# --- formatting --------------------------------------------------------------------


def _day(moment: datetime | None) -> str:
    return f"{moment.day} {moment:%b}" if moment else "an unknown date"


def _num(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:g}"


def _range(low: float | None, high: float | None) -> str:
    if low is not None and high is not None:
        return f"range {_num(low)}–{_num(high)}"
    if high is not None:
        return f"range up to {_num(high)}"
    if low is not None:
        return f"range above {_num(low)}"
    return ""


def _fact_text(fact: ExtractedFact, document: Document) -> str:
    value = fact.value_text or _num(fact.value_num)
    unit = f" {fact.unit}" if fact.unit and fact.unit not in value else ""
    rng = _range(fact.ref_low, fact.ref_high)
    when = document.document_date.strftime("%d %b").lstrip("0") if document.document_date else _day(document.created_at)
    # Say what kind of statement this is, so no reader (or model) mistakes a
    # prescription for a dose that was given.
    if fact.kind.value == "medication":
        lead = f"Prescription “{document.title}” ({when}) lists"
    elif fact.kind.value in ("lab_value", "vital_sign"):
        lead = f"Report “{document.title}” ({when}) shows"
    else:
        lead = f"Document “{document.title}” ({when}) notes"
    # "hypoglycemia hypoglycemia" and "DRS DRS 2 sachets": say the label once
    # when the value already starts with it.
    label = fact.label.strip()
    if value.lower().startswith(label.lower()):
        text = f"{lead}: {value}{unit}".rstrip()
    else:
        text = f"{lead}: {label} {value}{unit}".rstrip()
    if rng:
        text += f" ({rng})"
    if fact.out_of_range:
        above = fact.ref_high is not None and fact.value_num is not None and fact.value_num > fact.ref_high
        text += " — above range" if above else " — below range"
    return text


# --- the gatherer ------------------------------------------------------------------


class _Builder:
    def __init__(self) -> None:
        self.facts: list[Fact] = []

    def add(self, kind: str, text: str, *, source: dict[str, Any], verified: bool | None = None, flagged: bool = False) -> None:
        if len(self.facts) >= FACTS_MAX:
            return
        self.facts.append(
            Fact(id=f"F{len(self.facts) + 1}", kind=kind, text=text, source=source, verified=verified, flagged=flagged)
        )


def last_completed_visit(db: Session, patient_id: int, *, before: datetime | None = None) -> Visit | None:
    query = (
        select(Visit)
        .options(selectinload(Visit.nurse).selectinload(Nurse.user))
        .where(Visit.patient_id == patient_id, Visit.status == VisitStatus.COMPLETED)
        .order_by(Visit.scheduled_at.desc())
        .limit(1)
    )
    if before is not None:
        query = query.where(Visit.scheduled_at < before)
    return db.scalar(query)


def gather(
    db: Session,
    patient: Patient,
    *,
    since: datetime,
    since_label: str,
    include_unverified: bool,
    last_visit: Visit | None = None,
) -> FactList:
    builder = _Builder()

    # 1. Documents ------------------------------------------------------------------
    verified = db.execute(
        select(ExtractedFact, Document)
        .join(Document, ExtractedFact.document_id == Document.id)
        .where(
            Document.patient_id == patient.id,
            Document.status == DocumentStatus.VERIFIED,
            Document.verified_at >= since,
            ExtractedFact.status.in_(FactStatus.in_record()),
        )
        .order_by(Document.verified_at.desc(), ExtractedFact.id)
    ).all()
    for fact, document in verified:
        builder.add(
            "document",
            _fact_text(fact, document),
            source={"document_id": document.id, "fact_id": fact.id, "page": fact.page_no},
            verified=True,
            flagged=bool(fact.out_of_range),
        )

    if include_unverified:
        pending = db.execute(
            select(ExtractedFact, Document)
            .join(Document, ExtractedFact.document_id == Document.id)
            .where(
                Document.patient_id == patient.id,
                Document.status.in_([DocumentStatus.EXTRACTED, DocumentStatus.NEEDS_MANUAL]),
                ExtractedFact.status.in_([FactStatus.PROPOSED, *FactStatus.in_record()]),
            )
            .order_by(Document.created_at.desc(), ExtractedFact.id)
        ).all()
        for fact, document in pending:
            builder.add(
                "document",
                f"[unverified] {_fact_text(fact, document)}",
                source={"document_id": document.id, "fact_id": fact.id, "page": fact.page_no},
                verified=False,
                flagged=bool(fact.out_of_range),
            )

    # 2. Alerts ---------------------------------------------------------------------
    alerts = db.scalars(
        select(Alert)
        .where(Alert.patient_id == patient.id)
        .where((Alert.status != AlertStatus.RESOLVED) | (Alert.created_at >= since))
        .order_by(Alert.created_at.desc())
        .limit(10)
    ).all()
    for alert in alerts:
        state = "open" if alert.status != AlertStatus.RESOLVED else "resolved"
        builder.add(
            "alert",
            f"Alert ({alert.severity.value}, {state}, raised {_day(alert.created_at)}): {alert.title}",
            source={"alert_id": alert.id},
            flagged=state == "open",
        )

    # 3. Medication changes -----------------------------------------------------------
    changes = db.scalars(
        select(MedicationChange)
        .where(MedicationChange.patient_id == patient.id, MedicationChange.changed_at >= since)
        .order_by(MedicationChange.changed_at.desc())
    ).all()
    medicines = {m.id: m for m in db.scalars(select(Medication).where(Medication.patient_id == patient.id))}
    for change in changes:
        name = medicines[change.medication_id].name if change.medication_id in medicines else "A medicine"
        detail = ""
        if change.previous_value or change.new_value:
            detail = f": {change.previous_value or '—'} → {change.new_value or '—'}"
        builder.add(
            "medication_change",
            f"Medication change {_day(change.changed_at)}: {name} {change.kind.value.replace('_', ' ')}{detail}"
            f" (by {change.changed_by_name})",
            source={"medication_change_id": change.id},
        )

    # 4. Doses not given ----------------------------------------------------------------
    logs = db.scalars(
        select(MedicationLog)
        .where(
            MedicationLog.medication_id.in_(list(medicines) or [-1]),
            MedicationLog.recorded_at >= since,
        )
    ).all()
    missed: dict[int, dict[str, int]] = {}
    for log in logs:
        if log.status in (MedicationLogStatus.SKIPPED, MedicationLogStatus.REFUSED):
            missed.setdefault(log.medication_id, {}).setdefault(log.status.value, 0)
            missed[log.medication_id][log.status.value] += 1
    for medication_id, counts in missed.items():
        parts = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
        builder.add(
            "doses",
            f"Doses not given since {_day(since)}: {medicines[medication_id].name} ({parts})",
            source={"medication_id": medication_id},
            flagged=True,
        )

    # 5. Readings ---------------------------------------------------------------------
    readings = db.scalars(
        select(Vital).where(Vital.patient_id == patient.id, Vital.recorded_at >= since).order_by(Vital.recorded_at)
    ).all()
    latest = readings[-1] if readings else db.scalar(
        select(Vital).where(Vital.patient_id == patient.id).order_by(Vital.recorded_at.desc()).limit(1)
    )
    if latest is not None:
        builder.add(
            "reading",
            f"Latest reading ({_day(latest.recorded_at)}): BP {_num(latest.systolic_bp)}/{_num(latest.diastolic_bp)}, "
            f"glucose {_num(latest.blood_glucose)} mg/dL, SpO2 {_num(latest.spo2)} %, HR {_num(latest.heart_rate)}, "
            f"temp {_num(latest.temperature)}, weight {_num(latest.weight)} kg"
            + (" — outside the patient's configured range" if latest.threshold_breached else ""),
            source={"vital_id": latest.id},
            flagged=bool(latest.threshold_breached),
        )
    if len(readings) >= 2:
        first, last = readings[0], readings[-1]
        labels = {"systolic_bp": "BP (upper)", "blood_glucose": "Glucose", "spo2": "SpO2",
                  "heart_rate": "Heart rate", "temperature": "Temperature", "weight": "Weight"}
        for key, floor in READING_CHANGE_FLOOR.items():
            a, b = getattr(first, key), getattr(last, key)
            if a is None or b is None or abs(b - a) < floor:
                continue
            builder.add(
                "trend",
                f"{labels[key]} {'up' if b > a else 'down'} from {_num(a)} ({_day(first.recorded_at)}) "
                f"to {_num(b)} ({_day(last.recorded_at)})",
                source={"vital_ids": [first.id, last.id]},
            )

    # 6. The last visit -----------------------------------------------------------------
    if last_visit is not None:
        nurse = last_visit.nurse.user.name if last_visit.nurse and last_visit.nurse.user else "a nurse"
        text = f"Last completed visit {_day(last_visit.scheduled_at)} by {nurse}"
        if last_visit.notes and last_visit.notes.strip():
            quoted = last_visit.notes.strip().replace('"', "'")[:NOTE_QUOTE_MAX]
            text += f'; notes (quoted): "{quoted}"'
        builder.add("visit", text, source={"visit_id": last_visit.id})

    return FactList(facts=builder.facts, since=since, since_label=since_label)


def window_since_last_visit(db: Session, patient: Patient, *, before: datetime | None, fallback_days: int) -> tuple[datetime, str, Visit | None]:
    """The nurse brief's window: from the last completed visit, else `fallback_days`."""
    visit = last_completed_visit(db, patient.id, before=before)
    if visit is not None:
        start = visit.checkout_at or visit.scheduled_at
        return start, f"since the last visit on {_day(visit.scheduled_at)}", visit
    return now() - timedelta(days=fallback_days), f"the last {fallback_days} days (no completed visit yet)", None
