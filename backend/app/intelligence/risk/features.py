"""The one feature function, used by training *and* by scoring.

Training/serving skew -- features computed one way for the model's training set
and another way at scoring time -- is the commonest silent failure of a deployed
model. The defence is to have exactly one implementation: `load_bundle` reads a
patient's history once, and `features_at(bundle, as_of)` turns it into a vector
for any moment. Training calls it for hundreds of past dates; the nightly job
calls it for now.

**Nothing at or after `as_of` is ever read.** Every filter below is strict, and
`tests/test_risk.py` proves it by changing the future and checking the features
do not move.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import fmean, pstdev

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.intelligence import (
    RISK_DAYS_SINCE_CAP,
    RISK_EVENT_SEVERITIES,
    RISK_LONG_DAYS,
    RISK_MIN_POINTS_FOR_SLOPE,
    RISK_SHORT_DAYS,
    RISK_TREND_MEASURES,
)
from ...models import (
    Alert,
    ExtractedFact,
    FactKind,
    FactStatus,
    Medication,
    MedicationLog,
    MedicationLogStatus,
    Patient,
    SafetyScore,
    Screening,
    Visit,
    VisitStatus,
    Vital,
)
from ...services import vitals_service

#: The vector's column order. Training, the model file and scoring all rely on
#: it, and the model card records it.
FEATURE_NAMES: tuple[str, ...] = tuple(
    [
        f"{measure}_{suffix}"
        for measure in RISK_TREND_MEASURES
        for suffix in ("slope_7", "slope_30", "std_30", "vs_baseline")
    ]
    + [
        "out_of_range_share_7",
        "out_of_range_share_30",
        "adherence_7",
        "adherence_30",
        "adherence_change",
        "missed_visits_30",
        "days_since_visit",
        "alerts_7",
        "alerts_30",
        "critical_alerts_30",
        "days_since_alert",
        "mood_screen",
        "safety_score",
        "flagged_document_facts",
        "age",
    ]
)

#: Used for "no data" in the columns where zero would be a lie.
NO_SCREEN = -1.0
NO_SCORE = -1.0


@dataclass
class Bundle:
    """Everything one patient's features can be computed from, loaded once."""

    age: int
    vitals: list[Vital] = field(default_factory=list)
    breach_flags: dict[int, bool] = field(default_factory=dict)
    logs: list[MedicationLog] = field(default_factory=list)
    visits: list[Visit] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)
    screenings: list[Screening] = field(default_factory=list)
    safety_scores: list[SafetyScore] = field(default_factory=list)
    flagged_facts: list[ExtractedFact] = field(default_factory=list)


def _flagged(fact: ExtractedFact) -> bool:
    if fact.value_num is None:
        return False
    return (fact.ref_low is not None and fact.value_num < fact.ref_low) or (
        fact.ref_high is not None and fact.value_num > fact.ref_high
    )


def load_bundle(db: Session, patient: Patient) -> Bundle:
    thresholds = vitals_service.load_thresholds(db, patient.id)
    vitals = list(
        db.scalars(select(Vital).where(Vital.patient_id == patient.id).order_by(Vital.recorded_at))
    )
    # "Out of range" is judged against the patient's own thresholds, by the same
    # function the live alert engine uses -- not against a copy of its rules.
    flags = {
        v.id: bool(vitals_service.evaluate_thresholds(v, thresholds)) if thresholds else False
        for v in vitals
    }
    logs = list(
        db.scalars(
            select(MedicationLog)
            .join(Medication, Medication.id == MedicationLog.medication_id)
            .where(Medication.patient_id == patient.id)
            .order_by(MedicationLog.recorded_at)
        )
    )
    visits = list(db.scalars(select(Visit).where(Visit.patient_id == patient.id)))
    alerts = list(
        db.scalars(select(Alert).where(Alert.patient_id == patient.id).order_by(Alert.created_at))
    )
    screenings = list(
        db.scalars(
            select(Screening)
            .where(Screening.patient_id == patient.id)
            .order_by(Screening.administered_at)
        )
    )
    scores = list(
        db.scalars(
            select(SafetyScore)
            .where(SafetyScore.patient_id == patient.id)
            .order_by(SafetyScore.calculated_at)
        )
    )
    facts = [
        f
        for f in db.scalars(
            select(ExtractedFact).where(
                ExtractedFact.patient_id == patient.id,
                ExtractedFact.status.in_(list(FactStatus.in_record())),
                ExtractedFact.kind == FactKind.LAB_VALUE,
            )
        )
        if _flagged(f)
    ]
    return Bundle(
        age=patient.age,
        vitals=vitals,
        breach_flags=flags,
        logs=logs,
        visits=visits,
        alerts=alerts,
        screenings=screenings,
        safety_scores=scores,
        flagged_facts=facts,
    )


def _slope(points: list[tuple[float, float]]) -> float:
    """Least-squares slope per day; 0.0 when there are too few readings."""
    if len(points) < RISK_MIN_POINTS_FOR_SLOPE:
        return 0.0
    mean_x = fmean(p[0] for p in points)
    denom = sum((x - mean_x) ** 2 for x, _ in points)
    if denom == 0:
        return 0.0
    mean_y = fmean(p[1] for p in points)
    return sum((x - mean_x) * (y - mean_y) for x, y in points) / denom


def _days(a: datetime, b: datetime) -> float:
    return (a - b).total_seconds() / 86400.0


def features_at(bundle: Bundle, as_of: datetime) -> dict[str, float]:
    """The feature vector for one patient at one moment. Strictly past data."""
    short_start = as_of - timedelta(days=RISK_SHORT_DAYS)
    long_start = as_of - timedelta(days=RISK_LONG_DAYS)
    past = [v for v in bundle.vitals if v.recorded_at < as_of]
    in_long = [v for v in past if v.recorded_at >= long_start]
    in_short = [v for v in in_long if v.recorded_at >= short_start]
    f: dict[str, float] = {}

    for measure in RISK_TREND_MEASURES:
        for label, window in (("7", in_short), ("30", in_long)):
            pts = [(_days(v.recorded_at, as_of), float(getattr(v, measure))) for v in window]
            f[f"{measure}_slope_{label}"] = _slope(pts)
        values = [float(getattr(v, measure)) for v in in_long]
        f[f"{measure}_std_30"] = pstdev(values) if len(values) >= 2 else 0.0
        # The latest reading against the patient's own earlier norm (the 30-day
        # window minus the last week), so a chronically high patient is not
        # scored as if the high were new.
        earlier = [float(getattr(v, measure)) for v in in_long if v.recorded_at < short_start]
        f[f"{measure}_vs_baseline"] = (values[-1] - fmean(earlier)) if values and earlier else 0.0

    def share(window: list[Vital]) -> float:
        if not window:
            return 0.0
        return sum(bundle.breach_flags.get(v.id, False) for v in window) / len(window)

    f["out_of_range_share_7"] = share(in_short)
    f["out_of_range_share_30"] = share(in_long)

    def adherence(start: datetime) -> float | None:
        window = [log for log in bundle.logs if start <= log.recorded_at < as_of]
        if not window:
            return None
        return sum(log.status == MedicationLogStatus.ADMINISTERED for log in window) / len(window)

    a7, a30 = adherence(short_start), adherence(long_start)
    # No logs at all is "no information", encoded as full adherence so silence
    # is not mistaken for risk.
    f["adherence_7"] = 1.0 if a7 is None else a7
    f["adherence_30"] = 1.0 if a30 is None else a30
    f["adherence_change"] = f["adherence_7"] - f["adherence_30"]

    f["missed_visits_30"] = float(
        sum(
            1
            for v in bundle.visits
            if long_start <= v.scheduled_at < as_of
            and v.status in (VisitStatus.MISSED, VisitStatus.CANCELLED)
        )
    )
    done = [
        v.checkout_at or v.scheduled_at
        for v in bundle.visits
        if v.status == VisitStatus.COMPLETED and (v.checkout_at or v.scheduled_at) < as_of
    ]
    f["days_since_visit"] = (
        min(_days(as_of, max(done)), RISK_DAYS_SINCE_CAP) if done else float(RISK_DAYS_SINCE_CAP)
    )

    events = [
        a for a in bundle.alerts if a.created_at < as_of and a.severity.value in RISK_EVENT_SEVERITIES
    ]
    f["alerts_7"] = float(sum(a.created_at >= short_start for a in events))
    f["alerts_30"] = float(sum(a.created_at >= long_start for a in events))
    f["critical_alerts_30"] = float(
        sum(a.created_at >= long_start and a.severity.value == "critical" for a in events)
    )
    f["days_since_alert"] = (
        min(_days(as_of, max(a.created_at for a in events)), RISK_DAYS_SINCE_CAP)
        if events
        else float(RISK_DAYS_SINCE_CAP)
    )

    screens = [s for s in bundle.screenings if s.administered_at < as_of]
    f["mood_screen"] = float(screens[-1].score) if screens else NO_SCREEN
    scores = [s for s in bundle.safety_scores if s.calculated_at < as_of]
    f["safety_score"] = float(scores[-1].score) if scores else NO_SCORE
    f["flagged_document_facts"] = float(
        sum(
            1
            for fact in bundle.flagged_facts
            if fact.observed_on is None
            or datetime.combine(fact.observed_on, datetime.min.time()) < as_of
        )
    )
    f["age"] = float(bundle.age)
    return {name: f[name] for name in FEATURE_NAMES}


def label_at(bundle: Bundle, as_of: datetime, horizon_days: int) -> int:
    """1 if a warning-or-worse alert is raised in `[as_of, as_of + horizon)`."""
    end = as_of + timedelta(days=horizon_days)
    return int(
        any(
            a.severity.value in RISK_EVENT_SEVERITIES and as_of <= a.created_at < end
            for a in bundle.alerts
        )
    )
