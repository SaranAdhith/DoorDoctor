"""Synthetic longitudinal patients, written to a *separate* SQLite file.

The demo database is never touched: the seed's exact counts (34 excursions,
Anitha's one open visit, ...) are asserted by the existing suite, and a model
trained on a demo seed that only has *excursions*, not the weeks that lead up
to them, would learn nothing. This generator is the part the seed cannot give:
**precursors that come before the alerts.**

Each patient follows one latent trajectory:

* `stable`        -- noise around a healthy baseline
* `slow_decline`  -- blood pressure, glucose and oxygen creep the wrong way for
                     weeks before crossing a threshold
* `non_adherence` -- doses are missed first, readings drift a week or so later
* `acute`         -- a sudden change; there is almost no warning, by design
* `recovery`      -- starts unwell and improves

Alerts are produced by the **real** threshold engine
(`vitals_service.evaluate_thresholds`) and the **real** alert constructor
(`alert_service.create_alert`), so they arise exactly as they do in production
and nobody has to label a synthetic case by hand.

**What this proves and what it does not.** A model that scores well here shows
the method and the plumbing work. It says nothing about how well it would
predict real patients, whose trajectories this generator can only imitate.
"""

from __future__ import annotations

import argparse
import math
import random
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from ...core.intelligence import SYNTH_ARCHETYPES, SYNTH_DAYS, SYNTH_PATIENTS, SYNTH_SEED
from ...database import Base
from ...models import (
    Medication,
    MedicationLog,
    MedicationLogStatus,
    Patient,
    PatientThreshold,
    Screening,
    ScreeningInstrument,
    User,
    UserRole,
    Visit,
    VisitStatus,
    Vital,
)
from ...services import alert_service, vitals_service

#: A fixed calendar so a regeneration is byte-for-byte reproducible.
ANCHOR = datetime(2025, 1, 1)
DEFAULT_PATH = Path(__file__).resolve().parents[3] / "ml_synth.db"

#: Daily probability that a nurse visit happens, and that a visit is missed.
VISIT_PROBABILITY = 0.42
MISSED_VISIT_PROBABILITY = 0.06
MEDICINES = ("Amlodipine", "Metformin")
#: Once an alert is raised the care team acts: this many days later the
#: patient starts to respond, with this decay time. Without it a drifting
#: patient stays in breach for the rest of the window and the problem becomes
#: "is she already alerting?", which is not the question.
TREATMENT_LAG_DAYS = 2
TREATMENT_DECAY_DAYS = 6.0


def make_session(path: Path) -> Session:
    engine = create_engine(f"sqlite:///{path}", future=True)
    from ... import models  # noqa: F401  (register every table)

    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, future=True)()


def _archetype(rng: random.Random) -> str:
    roll, edge = rng.random(), 0.0
    for name, share in SYNTH_ARCHETYPES.items():
        edge += share
        if roll < edge:
            return name
    return "stable"


def _ramp(day: int, onset: int, per_day: float, cap: float) -> float:
    return min(cap, max(0.0, (day - onset) * per_day))


def _day_state(kind: str, day: int, onset: int) -> dict[str, float]:
    """Offsets from baseline and the chance a dose is given, for one day."""
    s = {"sys": 0.0, "glu": 0.0, "spo2": 0.0, "hr": 0.0, "wt": 0.0, "adh": 0.95}
    if kind == "slow_decline":
        s["sys"] = _ramp(day, onset, 0.9, 38)
        s["glu"] = _ramp(day, onset, 2.4, 95)
        s["spo2"] = -_ramp(day, onset, 0.06, 4)
        s["hr"] = _ramp(day, onset, 0.3, 14)
        s["adh"] = 0.95 - _ramp(day, onset, 0.01, 0.2)
    elif kind == "non_adherence":
        # Doses first; the readings only start to move about a week later.
        s["adh"] = 0.95 - _ramp(day, onset, 0.09, 0.55)
        s["sys"] = _ramp(day, onset + 8, 1.6, 40)
        s["glu"] = _ramp(day, onset + 8, 4.0, 100)
    elif kind == "acute":
        if 0 <= day - onset < 5:
            s["sys"], s["hr"], s["spo2"], s["glu"] = 42.0, 28.0, -6.0, 60.0
            s["adh"] = 0.8
        elif day - onset == -1:
            s["sys"], s["hr"] = 6.0, 5.0  # the faintest warning, one day out
    elif kind == "recovery":
        decay = math.exp(-day / 14.0)
        s["sys"], s["glu"], s["hr"] = 30 * decay, 70 * decay, 14 * decay
        s["spo2"] = -4 * decay
        s["adh"] = 0.95 - 0.5 * decay
    return s


def generate(path: Path = DEFAULT_PATH, *, patients: int = SYNTH_PATIENTS, days: int = SYNTH_DAYS, seed: int = SYNTH_SEED) -> dict:
    """Write a fresh synthetic cohort to `path` (an existing file is replaced)."""
    if path.exists():
        path.unlink()
    rng = random.Random(seed)
    db = make_session(path)
    start = ANCHOR - timedelta(days=days)
    family = User(
        name="Synthetic family",
        email="synthetic@example.invalid",
        password_hash="x",
        role=UserRole.FAMILY,
    )
    db.add(family)
    db.flush()

    counts = {"patients": 0, "vitals": 0, "alerts": 0, "doses": 0}
    archetypes: dict[str, int] = {}
    for n in range(patients):
        kind = _archetype(rng)
        archetypes[kind] = archetypes.get(kind, 0) + 1
        patient = Patient(
            name=f"Synthetic {n + 1}",
            age=rng.randint(62, 91),
            gender="n/a",
            address="n/a",
            family_user_id=family.id,
            created_at=start,
        )
        db.add(patient)
        db.flush()
        for t in vitals_service.create_default_thresholds(db, patient):
            db.add(t)
        meds = [
            Medication(
                patient_id=patient.id, name=name, dosage="1", frequency="daily", scheduled_time="08:00", created_at=start
            )
            for name in MEDICINES
        ]
        db.add_all(meds)
        db.flush()
        thresholds = vitals_service.load_thresholds(db, patient.id)

        base = {
            "sys": rng.gauss(122, 6),
            "dia": rng.gauss(78, 4),
            "hr": rng.gauss(72, 6),
            "glu": rng.gauss(112, 12),
            "spo2": min(99.0, rng.gauss(97, 0.8)),
            "temp": 98.4,
            "wt": rng.gauss(66, 9),
        }
        onset = rng.randint(35, days - 12)
        mood_bias = 1 if kind in ("slow_decline", "non_adherence") else 0
        first_alert_day: int | None = None

        for day in range(days):
            if rng.random() > VISIT_PROBABILITY:
                continue
            moment = start + timedelta(days=day, hours=rng.randint(8, 17), minutes=rng.randint(0, 59))
            if rng.random() < MISSED_VISIT_PROBABILITY:
                db.add(Visit(patient_id=patient.id, scheduled_at=moment, status=VisitStatus.MISSED))
                continue
            visit = Visit(
                patient_id=patient.id,
                scheduled_at=moment,
                status=VisitStatus.COMPLETED,
                checkin_at=moment,
                checkout_at=moment + timedelta(minutes=40),
            )
            db.add(visit)
            db.flush()

            s = _day_state(kind, day, onset)
            if first_alert_day is not None and day >= first_alert_day + TREATMENT_LAG_DAYS:
                fade = math.exp(-(day - first_alert_day - TREATMENT_LAG_DAYS) / TREATMENT_DECAY_DAYS)
                for key in ("sys", "glu", "spo2", "hr"):
                    s[key] *= fade
                s["adh"] = 0.95 - (0.95 - s["adh"]) * fade
            vital = Vital(
                patient_id=patient.id,
                visit_id=visit.id,
                systolic_bp=round(base["sys"] + s["sys"] + rng.gauss(0, 5), 1),
                diastolic_bp=round(base["dia"] + s["sys"] * 0.5 + rng.gauss(0, 3), 1),
                heart_rate=round(base["hr"] + s["hr"] + rng.gauss(0, 4), 1),
                blood_glucose=round(base["glu"] + s["glu"] + rng.gauss(0, 10), 1),
                spo2=round(min(100.0, base["spo2"] + s["spo2"] + rng.gauss(0, 0.7)), 1),
                temperature=round(base["temp"] + rng.gauss(0, 0.3), 1),
                weight=round(base["wt"] + rng.gauss(0, 0.4), 1),
                recorded_at=moment,
            )
            db.add(vital)
            db.flush()
            counts["vitals"] += 1
            breaches = vitals_service.evaluate_thresholds(vital, thresholds)
            if breaches:
                vital.threshold_breached = True
                severity = alert_service.severity_for_breaches(len(breaches))
                alert_service.create_alert(
                    db,
                    patient=patient,
                    alert_type="vital_threshold_breach",
                    severity=severity,
                    title="Synthetic alert",
                    message=alert_service.build_alert_message(breaches),
                    breaches=breaches,
                    vital=vital,
                    notify=False,
                    as_of=moment,
                )
                counts["alerts"] += 1
                if first_alert_day is None and kind != "stable":
                    first_alert_day = day
            for med in meds:
                given = rng.random() < max(0.05, s["adh"])
                db.add(
                    MedicationLog(
                        medication_id=med.id,
                        visit_id=visit.id,
                        status=MedicationLogStatus.ADMINISTERED if given else MedicationLogStatus.SKIPPED,
                        recorded_at=moment,
                    )
                )
                counts["doses"] += 1
            if day % 30 == 0 and rng.random() < 0.7:
                total = min(6, max(0, round(rng.gauss(1 + 2 * mood_bias, 1.2))))
                first = min(3, total)
                screening = Screening(
                    patient_id=patient.id,
                    instrument=ScreeningInstrument.PHQ2,
                    score=total,
                    max_score=6,
                    positive=total >= 3,
                    administered_by=family.id,
                    visit_id=visit.id,
                    administered_at=moment,
                )
                screening.answers = [first, total - first]
                db.add(screening)
        counts["patients"] += 1
        db.commit()
    db.close()
    return {"path": str(path), "seed": seed, "days": days, "archetypes": archetypes, **counts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate the synthetic cohort used to train the risk model")
    parser.add_argument("--patients", type=int, default=SYNTH_PATIENTS)
    parser.add_argument("--days", type=int, default=SYNTH_DAYS)
    parser.add_argument("--out", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    print(generate(args.out, patients=args.patients, days=args.days))
