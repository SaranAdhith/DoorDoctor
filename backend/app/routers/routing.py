"""Caseload and route proposals (Phase 12, Layer 2). Admin only.

Proposing changes nothing. Only `approve` moves anything in the live schedule,
and it refuses (409) if the data has changed since the proposal was made.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..config import settings
from ..core.dependencies import AdminUser, DbSession
from ..core.exceptions import NotFoundError
from ..core.intelligence import PROPOSAL_NOTE_MAX
from ..core.ops import ZONE_HUBS
from ..intelligence.routing import proposals


def _routing_enabled() -> None:
    if not settings.routing_enabled:
        raise NotFoundError("Not found.")


router = APIRouter(prefix="/admin/routing", tags=["routing"], dependencies=[Depends(_routing_enabled)])


class CaseloadRequest(BaseModel):
    zone: str = Field(min_length=1, max_length=60)


class RouteRequest(BaseModel):
    zone: str = Field(min_length=1, max_length=60)
    date: date


class ApproveRequest(BaseModel):
    move_upcoming_visits: bool = False
    note: str | None = Field(default=None, max_length=PROPOSAL_NOTE_MAX)


class RejectRequest(BaseModel):
    note: str | None = Field(default=None, max_length=PROPOSAL_NOTE_MAX)


@router.get("/zones", response_model=list[str], summary="Zones that can be planned (admin)")
def zones(_: AdminUser) -> list[str]:
    return sorted(ZONE_HUBS)


@router.post("/caseload-proposals", response_model=dict, status_code=201, summary="Propose a caseload split (admin)")
def propose_caseload(body: CaseloadRequest, db: DbSession, admin: AdminUser) -> dict[str, Any]:
    proposal = proposals.create_caseload(db, zone=body.zone, admin=admin)
    db.commit()
    return proposals.serialize(db, proposal, detail=True)


@router.post("/route-proposals", response_model=dict, status_code=201, summary="Propose a day's routes (admin)")
def propose_routes(body: RouteRequest, db: DbSession, admin: AdminUser) -> dict[str, Any]:
    proposal = proposals.create_route(db, zone=body.zone, day=body.date, admin=admin)
    db.commit()
    return proposals.serialize(db, proposal, detail=True)


@router.get("/proposals", response_model=list[dict], summary="Recent proposals (admin)")
def list_proposals(db: DbSession, _: AdminUser) -> list[dict[str, Any]]:
    return [proposals.serialize(db, p) for p in proposals.list_proposals(db)]


@router.get("/proposals/{proposal_id}", response_model=dict, summary="One proposal in full (admin)")
def get_proposal(proposal_id: int, db: DbSession, _: AdminUser) -> dict[str, Any]:
    return proposals.serialize(db, proposals.get(db, proposal_id), detail=True)


@router.post("/proposals/{proposal_id}/approve", response_model=dict, summary="Apply a proposal (admin)")
def approve(proposal_id: int, body: ApproveRequest, db: DbSession, admin: AdminUser) -> dict[str, Any]:
    proposal = proposals.approve(
        db, proposals.get(db, proposal_id), admin, move_upcoming=body.move_upcoming_visits, note=body.note
    )
    db.commit()
    return proposals.serialize(db, proposal, detail=True)


@router.post("/proposals/{proposal_id}/reject", response_model=dict, summary="Turn a proposal down (admin)")
def reject(proposal_id: int, body: RejectRequest, db: DbSession, admin: AdminUser) -> dict[str, Any]:
    proposal = proposals.reject(db, proposals.get(db, proposal_id), admin, note=body.note)
    db.commit()
    return proposals.serialize(db, proposal, detail=True)
