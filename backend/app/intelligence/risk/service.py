"""Nightly recompute, reads, and the privacy hooks for risk scores."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ...core.intelligence import RISK_HORIZON_DAYS
from ...database import now
from ...models import Patient, PatientStatus, RiskScore, RiskTier
from . import explain, features, scorer, tiers

logger = logging.getLogger("doordoctor.risk")


def recompute(db: Session, *, as_of: datetime | None = None) -> list[RiskScore]:
    """One fresh row per active patient, all stamped with the same moment.

    A patient whose scoring fails is skipped and logged: one bad record must
    not leave the other twenty-seven without this week's list.
    """
    moment = as_of or now()
    patients = list(db.scalars(select(Patient).where(Patient.status == PatientStatus.ACTIVE)))
    scored: dict[int, tuple[dict[str, float], scorer.Scored]] = {}
    for patient in patients:
        try:
            vector = features.features_at(features.load_bundle(db, patient), moment)
            scored[patient.id] = (vector, scorer.score(vector))
        except Exception:  # noqa: BLE001 - see docstring
            logger.exception("Risk scoring failed for patient %s", patient.id)
    assigned = tiers.assign({pid: s.probability for pid, (_, s) in scored.items()})
    rows: list[RiskScore] = []
    for pid, (vector, result) in scored.items():
        row = RiskScore(
            patient_id=pid,
            calculated_at=moment,
            horizon_days=RISK_HORIZON_DAYS,
            probability=round(result.probability, 4),
            tier=assigned[pid],
            model_version=result.model_version,
            factors_json=json.dumps(explain.top_factors(result.contributions, vector)),
            features_json=json.dumps({k: round(v, 4) for k, v in vector.items()}),
        )
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def scheduled_tick() -> None:
    """The nightly job body (the scheduler calls this)."""
    from ...database import SessionLocal

    with SessionLocal() as db:
        recompute(db)
        db.commit()


def latest_per_patient(db: Session) -> list[RiskScore]:
    newest = (
        select(RiskScore.patient_id, func.max(RiskScore.id).label("rid"))
        .group_by(RiskScore.patient_id)
        .subquery()
    )
    rows = db.scalars(
        select(RiskScore).join(newest, RiskScore.id == newest.c.rid).order_by(RiskScore.probability.desc())
    )
    return list(rows)


def latest_for(db: Session, patient_id: int) -> RiskScore | None:
    return db.scalars(
        select(RiskScore).where(RiskScore.patient_id == patient_id).order_by(RiskScore.id.desc()).limit(1)
    ).first()


def history_for(db: Session, patient_id: int, limit: int = 60) -> list[RiskScore]:
    rows = db.scalars(
        select(RiskScore).where(RiskScore.patient_id == patient_id).order_by(RiskScore.id.desc()).limit(limit)
    )
    return list(reversed(list(rows)))


def tier_for_patient(db: Session, patient_id: int) -> RiskTier | None:
    row = latest_for(db, patient_id)
    return row.tier if row else None


def serialize(row: RiskScore, *, patient_name: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "patient_id": row.patient_id,
        "calculated_at": row.calculated_at.isoformat(),
        "horizon_days": row.horizon_days,
        "probability": row.probability,
        "tier": row.tier.value,
        "model_version": row.model_version,
        "factors": row.factors,
    }
    if patient_name is not None:
        out["patient_name"] = patient_name
    return out


def export_for_patient(db: Session, patient_id: int) -> list[dict[str, Any]]:
    rows = db.scalars(select(RiskScore).where(RiskScore.patient_id == patient_id).order_by(RiskScore.id))
    return [serialize(r) for r in rows]


def erase_for_patient(db: Session, patient_id: int) -> int:
    result = db.execute(delete(RiskScore).where(RiskScore.patient_id == patient_id))
    return result.rowcount or 0
