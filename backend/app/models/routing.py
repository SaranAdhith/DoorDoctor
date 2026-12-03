"""Caseload and route proposals (Phase 12, Layer 2).

A proposal is a *suggestion that changes nothing*. Approving it is the only way
anything in the live schedule moves, and the proposal records exactly what it
was computed from (`input_hash`), so approving a stale one is refused.

`HomeNurseAssignment` is the one table here that outlives a proposal: once an
admin approves a caseload, "this is her nurse" is a recorded fact rather than
something inferred from who happened to visit last.

`ProposedAssignment` and `RouteStop` carry a `patient_id` of their own, so
erasing a patient removes their rows without having to find them through
visits that may already be gone.
"""

from datetime import date, datetime
from typing import Optional

from sqlalchemy import Boolean, Date, DateTime, Enum as SAEnum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base, now
from .enums import ProposalKind, ProposalStatus


class RoutingProposal(Base):
    __tablename__ = "routing_proposals"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[ProposalKind] = mapped_column(
        SAEnum(ProposalKind, values_callable=lambda e: [m.value for m in e]), nullable=False
    )
    zone: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    #: Route proposals only: the day being planned.
    for_date: Mapped[Optional[date]] = mapped_column(Date, index=True)
    #: sha256 of what the proposal was computed from. If the live data hashes
    #: differently at approval time, the proposal is stale.
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    params_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    #: Before/after figures, and for caseloads the baseline comparison. No names.
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    status: Mapped[ProposalStatus] = mapped_column(
        SAEnum(ProposalStatus, values_callable=lambda e: [m.value for m in e]),
        default=ProposalStatus.PROPOSED,
        nullable=False,
    )
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True, nullable=False)
    decided_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    note: Mapped[Optional[str]] = mapped_column(String(255))
    #: Caseloads: the admin ticked "also move upcoming visits".
    moved_upcoming: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class ProposedAssignment(Base):
    """One patient in a caseload proposal. `proposed_nurse_id` is null for a
    patient who could not be placed (`reason` says why, e.g. no location)."""

    __tablename__ = "proposed_assignments"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("routing_proposals.id"), index=True, nullable=False)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    current_nurse_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nurses.id"))
    proposed_nurse_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nurses.id"))
    monthly_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(String(120))


class RouteStop(Base):
    """One visit in a route proposal, in order. `nurse_id` is null for a visit
    that could not be fitted in (`reason` says why): it is listed, never dropped."""

    __tablename__ = "route_stops"

    id: Mapped[int] = mapped_column(primary_key=True)
    proposal_id: Mapped[int] = mapped_column(ForeignKey("routing_proposals.id"), index=True, nullable=False)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    visit_id: Mapped[int] = mapped_column(ForeignKey("visits.id"), index=True, nullable=False)
    nurse_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nurses.id"))
    current_nurse_id: Mapped[Optional[int]] = mapped_column(ForeignKey("nurses.id"))
    sequence: Mapped[Optional[int]] = mapped_column(Integer)
    eta: Mapped[Optional[datetime]] = mapped_column(DateTime)
    leg_km: Mapped[Optional[float]] = mapped_column(Float)
    reason: Mapped[Optional[str]] = mapped_column(String(120))


class HomeNurseAssignment(Base):
    __tablename__ = "home_nurse_assignments"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    nurse_id: Mapped[int] = mapped_column(ForeignKey("nurses.id"), index=True, nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime, default=now, index=True, nullable=False)
    proposal_id: Mapped[Optional[int]] = mapped_column(ForeignKey("routing_proposals.id"))
    created_by: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"))
