"""Deterioration risk (Phase 12, Layer 3). Admin only: families never see it,
and a nurse sees nothing more than the tier, inside the visit brief."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from ..config import settings
from ..core.dependencies import AdminUser, DbSession, authorize_patient
from ..core.exceptions import NotFoundError
from ..intelligence.risk import scorer, service
from ..models import Patient


def _risk_enabled() -> None:
    if not settings.risk_enabled:
        raise NotFoundError("Not found.")


router = APIRouter(prefix="/admin/risk", tags=["risk"], dependencies=[Depends(_risk_enabled)])


@router.get("", response_model=dict, summary="Patients ranked by risk of needing attention (admin)")
def ranked(db: DbSession, _: AdminUser) -> dict[str, Any]:
    rows = service.latest_per_patient(db)
    names = {p.id: p.name for p in db.query(Patient).filter(Patient.id.in_([r.patient_id for r in rows]))}
    return {
        "calculated_at": rows[0].calculated_at.isoformat() if rows else None,
        "model_version": rows[0].model_version if rows else scorer.active_version(),
        "items": [service.serialize(r, patient_name=names.get(r.patient_id)) for r in rows],
    }


@router.get("/model", response_model=dict, summary="The model card (admin)")
def model(_: AdminUser) -> dict[str, Any]:
    return scorer.model_card()


@router.post("/recompute", response_model=dict, summary="Recompute every score now (admin)")
def recompute(db: DbSession, _: AdminUser) -> dict[str, Any]:
    rows = service.recompute(db)
    db.commit()
    return {"scored": len(rows), "model_version": rows[0].model_version if rows else scorer.active_version()}


@router.get("/patients/{patient_id}", response_model=dict, summary="One patient's risk and its history (admin)")
def patient_risk(patient_id: int, db: DbSession, user: AdminUser) -> dict[str, Any]:
    patient = authorize_patient(db, user, patient_id)
    latest = service.latest_for(db, patient.id)
    return {
        "patient_id": patient.id,
        "patient_name": patient.name,
        "latest": service.serialize(latest) if latest else None,
        "features": latest.features if latest else {},
        "history": [
            {
                "calculated_at": r.calculated_at.isoformat(),
                "probability": r.probability,
                "tier": r.tier.value,
            }
            for r in service.history_for(db, patient.id)
        ],
    }
