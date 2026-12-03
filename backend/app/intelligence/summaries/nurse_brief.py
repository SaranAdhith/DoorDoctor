"""The pre-visit brief: what's new since someone was last in the home (Stage 3).

Window: **everything since the patient's last completed visit** before this
one (decided 2026-11-11), or `BRIEF_FALLBACK_DAYS` when there hasn't been one.
**Never includes an unverified document fact** — a nurse acts on this.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ...core.exceptions import NotFoundError
from ...core.intelligence import BRIEF_FALLBACK_DAYS, BRIEF_MAX_BULLETS
from ...config import settings
from ...models import Patient, Visit
from ..risk import service as risk_service
from . import facts as fact_list
from . import writer


def build(db: Session, visit: Visit) -> dict[str, Any]:
    patient = db.get(Patient, visit.patient_id)
    if patient is None:  # pragma: no cover - defensive
        raise NotFoundError("Patient not found.")
    since, label, last_visit = fact_list.window_since_last_visit(
        db, patient, before=visit.scheduled_at, fallback_days=BRIEF_FALLBACK_DAYS
    )
    facts = fact_list.gather(
        db, patient, since=since, since_label=label, include_unverified=False, last_visit=last_visit
    )
    bullets, engine = writer.write(
        facts, system=writer.NURSE_SYSTEM, max_bullets=BRIEF_MAX_BULLETS, audience="nurse"
    )
    body = writer.payload(facts, bullets, engine)
    body.update(visit_id=visit.id, patient_id=patient.id)
    # Layer 3: the nurse sees the tier and nothing more -- no probability, no
    # model, no factors. It says how closely to look, not why.
    tier = risk_service.tier_for_patient(db, patient.id) if settings.risk_enabled else None
    body["risk_tier"] = tier.value if tier else None
    return body
