"""Create, show, approve and reject caseload and route proposals.

Nothing here changes the live schedule except `approve`, and `approve` refuses
(409) if the data the proposal was computed from has changed since: an admin who
looked at yesterday's picture must not apply it to today's.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...core.exceptions import BadRequestError, ConflictError, NotFoundError
from ...core.intelligence import (
    CASELOAD_TOLERANCE,
    CONTINUITY_HISTORY_DAYS,
    DEFAULT_VISITS_PER_MONTH,
    PROPOSAL_NOTE_MAX,
    VISIT_DURATION_MIN,
    WORKLOAD_HISTORY_DAYS,
)
from ...core.ops import ZONE_HUBS
from ...core.pricing import VISITS_PER_MONTH
from ...database import now
from ...models import (
    AuditAction,
    HomeNurseAssignment,
    Nurse,
    NurseStatus,
    Patient,
    PatientStatus,
    ProposalKind,
    ProposalStatus,
    ProposedAssignment,
    RiskTier,
    RouteStop,
    RoutingProposal,
    User,
    VerificationStatus,
    Visit,
    VisitStatus,
)
from ...services import audit_service, subscription_service
from ..risk import service as risk_service
from . import baselines, caseload, routes

_COUNTED = (VisitStatus.COMPLETED, VisitStatus.SCHEDULED, VisitStatus.IN_PROGRESS)


# --- loading ---------------------------------------------------------------


def _zone_or_400(zone: str) -> tuple[float, float]:
    if zone not in ZONE_HUBS:
        raise BadRequestError(f"Unknown zone. Choose one of: {', '.join(sorted(ZONE_HUBS))}.")
    return ZONE_HUBS[zone]


def zone_nurses(db: Session, zone: str) -> list[Nurse]:
    return list(
        db.scalars(
            select(Nurse)
            .where(
                Nurse.zone == zone,
                Nurse.status == NurseStatus.ACTIVE,
                Nurse.verification_status == VerificationStatus.VERIFIED,
            )
            .order_by(Nurse.id)
        )
    )


def zone_patients(db: Session, zone: str) -> list[Patient]:
    return list(
        db.scalars(
            select(Patient).where(Patient.zone == zone, Patient.status == PatientStatus.ACTIVE).order_by(Patient.id)
        )
    )


def home_nurse_ids(db: Session, patient_ids: list[int]) -> dict[int, int]:
    """The newest recorded home nurse per patient."""
    if not patient_ids:
        return {}
    out: dict[int, int] = {}
    rows = db.scalars(
        select(HomeNurseAssignment)
        .where(HomeNurseAssignment.patient_id.in_(patient_ids))
        .order_by(HomeNurseAssignment.id)
    )
    for row in rows:
        out[row.patient_id] = row.nurse_id
    return out


def _derived_current(db: Session, patient_ids: list[int], nurse_ids: set[int], as_of: datetime) -> dict[int, int]:
    """Whoever completed most of a patient's recent visits, among this zone's nurses."""
    if not patient_ids:
        return {}
    since = as_of - timedelta(days=CONTINUITY_HISTORY_DAYS)
    counts: dict[int, Counter[int]] = {}
    for pid, nid in db.execute(
        select(Visit.patient_id, Visit.nurse_id).where(
            Visit.patient_id.in_(patient_ids),
            Visit.status == VisitStatus.COMPLETED,
            Visit.nurse_id.is_not(None),
            Visit.scheduled_at >= since,
            Visit.scheduled_at < as_of,
        )
    ):
        if nid in nurse_ids:
            counts.setdefault(pid, Counter())[nid] += 1
    return {pid: c.most_common(1)[0][0] for pid, c in counts.items()}


def current_nurses(db: Session, patients: list[Patient], nurse_ids: set[int], as_of: datetime) -> dict[int, int]:
    ids = [p.id for p in patients]
    derived = _derived_current(db, ids, nurse_ids, as_of)
    explicit = {pid: nid for pid, nid in home_nurse_ids(db, ids).items() if nid in nurse_ids}
    return {**derived, **explicit}  # a recorded home nurse beats an inferred one


def monthly_visits(db: Session, patient: Patient, as_of: datetime) -> float:
    """Recent visit volume if there is history, else the plan's allowance."""
    since = as_of - timedelta(days=WORKLOAD_HISTORY_DAYS)
    seen = len(
        list(
            db.scalars(
                select(Visit.id).where(
                    Visit.patient_id == patient.id,
                    Visit.status.in_(_COUNTED),
                    Visit.scheduled_at >= since,
                    Visit.scheduled_at <= as_of + timedelta(days=WORKLOAD_HISTORY_DAYS),
                )
            )
        )
    )
    if seen:
        return float(seen)
    family = db.get(User, patient.family_user_id)
    subscription = subscription_service.for_user(db, family) if family else None
    allowance = subscription_service.entitlement(subscription, VISITS_PER_MONTH) if subscription else None
    return float(allowance if allowance else DEFAULT_VISITS_PER_MONTH)


def _hash(parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def _caseload_hash(zone: str, nurse_ids: list[int], current: dict[int, int], patients: list[Patient]) -> str:
    return _hash(
        {
            "zone": zone,
            "nurses": sorted(nurse_ids),
            "patients": sorted((p.id, current.get(p.id), p.home_lat, p.home_lng) for p in patients),
        }
    )


def _day_visits(db: Session, zone: str, day: date) -> list[Visit]:
    start = datetime.combine(day, datetime.min.time())
    return list(
        db.scalars(
            select(Visit)
            .join(Patient, Patient.id == Visit.patient_id)
            .where(
                Patient.zone == zone,
                Visit.scheduled_at >= start,
                Visit.scheduled_at < start + timedelta(days=1),
                Visit.status == VisitStatus.SCHEDULED,
            )
            .order_by(Visit.scheduled_at, Visit.id)
        )
    )


def _route_hash(zone: str, day: date, nurse_ids: list[int], visits: list[Visit]) -> str:
    return _hash(
        {
            "zone": zone,
            "day": day.isoformat(),
            "nurses": sorted(nurse_ids),
            "visits": sorted((v.id, v.status.value, v.nurse_id, v.scheduled_at.isoformat()) for v in visits),
        }
    )


# --- caseload --------------------------------------------------------------


def create_caseload(db: Session, *, zone: str, admin: User, as_of: datetime | None = None) -> RoutingProposal:
    hub = _zone_or_400(zone)
    moment = as_of or now()
    nurses = zone_nurses(db, zone)
    patients = zone_patients(db, zone)
    if len(nurses) < 1:
        raise BadRequestError("This zone has no active, verified nurse to assign patients to.")
    if not patients:
        raise BadRequestError("This zone has no active patients.")
    nurse_ids = {n.id for n in nurses}
    current = current_nurses(db, patients, nurse_ids, moment)

    minutes: dict[int, int] = {}
    visits: dict[int, float] = {}
    for p in patients:
        visits[p.id] = monthly_visits(db, p, moment)
        minutes[p.id] = int(round(visits[p.id] * VISIT_DURATION_MIN))

    nurse_points = [caseload.NursePoint(n.id, hub) for n in nurses]
    located = [p for p in patients if p.home_lat is not None and p.home_lng is not None]
    unlocated = [p for p in patients if p not in located]
    points = [
        caseload.PatientPoint(p.id, (p.home_lat, p.home_lng), minutes[p.id], visits[p.id], current.get(p.id))
        for p in located
    ]
    fixed: dict[int, int] = {}
    for p in unlocated:  # they stay put, and their minutes still count against that nurse
        if current.get(p.id) is not None:
            fixed[current[p.id]] = fixed.get(current[p.id], 0) + minutes[p.id]

    solution = caseload.solve(points, nurse_points, fixed_load=fixed)
    proposed = caseload.evaluate(points, nurse_points, solution.assignment, fixed_load=fixed)
    compare = {
        "current": caseload.evaluate(points, nurse_points, baselines.current(points), fixed_load=fixed),
        "plain_kmeans": caseload.evaluate(points, nurse_points, baselines.kmeans(points, nurse_points), fixed_load=fixed),
        "dbscan": caseload.evaluate(points, nurse_points, baselines.dbscan(points, nurse_points), fixed_load=fixed),
        "capacitated (proposed)": proposed,
    }

    proposal = RoutingProposal(
        kind=ProposalKind.CASELOAD,
        zone=zone,
        input_hash=_caseload_hash(zone, [n.id for n in nurses], current, patients),
        params_json=json.dumps(
            {
                "tolerance": CASELOAD_TOLERANCE,
                "visit_minutes": VISIT_DURATION_MIN,
                "distance": "straight_line_x_detour",
            }
        ),
        created_by=admin.id,
        created_at=moment,
    )
    db.add(proposal)
    db.flush()
    moves = 0
    for p in located:
        target = solution.assignment.get(p.id)
        moves += int(target is not None and target != current.get(p.id))
        db.add(
            ProposedAssignment(
                proposal_id=proposal.id,
                patient_id=p.id,
                current_nurse_id=current.get(p.id),
                proposed_nurse_id=target,
                monthly_minutes=minutes[p.id],
            )
        )
    for p in unlocated:
        db.add(
            ProposedAssignment(
                proposal_id=proposal.id,
                patient_id=p.id,
                current_nurse_id=current.get(p.id),
                proposed_nurse_id=None,
                monthly_minutes=minutes[p.id],
                reason="Needs a home location before they can be placed",
            )
        )
    proposal.metrics_json = json.dumps(
        {
            "patients": len(patients),
            "nurses": len(nurses),
            "moves": moves,
            "needs_location": len(unlocated),
            "iterations": solution.iterations,
            "relaxed_steps": solution.relaxed_steps,
            "feasible": solution.feasible,
            "converged": solution.converged,
            "notes": solution.notes,
            "comparison": compare,
        }
    )
    db.flush()
    return proposal


# --- routes ----------------------------------------------------------------


def create_route(db: Session, *, zone: str, day: date, admin: User, as_of: datetime | None = None) -> RoutingProposal:
    hub = _zone_or_400(zone)
    moment = as_of or now()
    nurses = zone_nurses(db, zone)
    visits = _day_visits(db, zone, day)
    if not visits:
        raise BadRequestError("No scheduled visits in this zone on that day.")
    nurse_ids = [n.id for n in nurses]
    patients = {p.id: p for p in db.scalars(select(Patient).where(Patient.id.in_({v.patient_id for v in visits})))}
    home = home_nurse_ids(db, list(patients))
    derived = _derived_current(db, list(patients), set(nurse_ids), moment)
    stops = []
    for v in visits:
        p = patients[v.patient_id]
        tier = risk_service.tier_for_patient(db, p.id)
        stops.append(
            routes.StopIn(
                visit_id=v.id,
                patient_id=p.id,
                point=(p.home_lat, p.home_lng) if p.home_lat is not None and p.home_lng is not None else None,
                booked_min=v.scheduled_at.hour * 60 + v.scheduled_at.minute,
                current_nurse=v.nurse_id,
                home_nurse=home.get(p.id) or derived.get(p.id),
                high_risk=tier == RiskTier.HIGH,
            )
        )
    result = routes.solve(hub, stops, nurse_ids)
    baseline = routes.baseline_km(hub, stops)

    proposal = RoutingProposal(
        kind=ProposalKind.ROUTE,
        zone=zone,
        for_date=day,
        input_hash=_route_hash(zone, day, nurse_ids, visits),
        params_json=json.dumps({"distance": result.method, "booked_times_unchanged": True}),
        created_by=admin.id,
        created_at=moment,
    )
    db.add(proposal)
    db.flush()
    by_visit = {s.visit_id: s for s in stops}
    midnight = datetime.combine(day, datetime.min.time())
    reassigned = 0
    for nurse_id, planned in result.routes.items():
        for stop in planned:
            before = by_visit[stop.visit_id].current_nurse
            reassigned += int(before != nurse_id)
            db.add(
                RouteStop(
                    proposal_id=proposal.id,
                    patient_id=stop.patient_id,
                    visit_id=stop.visit_id,
                    nurse_id=nurse_id,
                    current_nurse_id=before,
                    sequence=stop.sequence,
                    eta=midnight + timedelta(minutes=stop.eta_min),
                    leg_km=stop.leg_km,
                )
            )
    for stop_in, reason in result.unassignable:
        db.add(
            RouteStop(
                proposal_id=proposal.id,
                patient_id=stop_in.patient_id,
                visit_id=stop_in.visit_id,
                nurse_id=None,
                current_nurse_id=stop_in.current_nurse,
                reason=reason,
            )
        )
    proposal.metrics_json = json.dumps(
        {
            "visits": len(visits),
            "nurses": len(nurse_ids),
            "nurses_used": len(result.routes),
            "unassignable": len(result.unassignable),
            "reassigned": reassigned,
            "baseline_km": baseline,
            "proposed_km": result.total_km,
            "distance": result.method,
        }
    )
    db.flush()
    return proposal


# --- decisions -------------------------------------------------------------


def get(db: Session, proposal_id: int) -> RoutingProposal:
    proposal = db.get(RoutingProposal, proposal_id)
    if proposal is None:
        raise NotFoundError("Proposal not found.")
    return proposal


def _require_open(proposal: RoutingProposal) -> None:
    if proposal.status != ProposalStatus.PROPOSED:
        raise ConflictError(f"This proposal has already been {proposal.status.value}.")


def _stale_check(db: Session, proposal: RoutingProposal) -> None:
    nurses = zone_nurses(db, proposal.zone)
    nurse_ids = [n.id for n in nurses]
    if proposal.kind == ProposalKind.CASELOAD:
        patients = zone_patients(db, proposal.zone)
        current = current_nurses(db, patients, set(nurse_ids), now())
        fresh = _caseload_hash(proposal.zone, nurse_ids, current, patients)
    else:
        assert proposal.for_date is not None
        fresh = _route_hash(proposal.zone, proposal.for_date, nurse_ids, _day_visits(db, proposal.zone, proposal.for_date))
    if fresh != proposal.input_hash:
        raise ConflictError("The schedule or roster has changed since this was proposed. Run it again.")


def approve(db: Session, proposal: RoutingProposal, admin: User, *, move_upcoming: bool = False, note: str | None = None) -> RoutingProposal:
    _require_open(proposal)
    _stale_check(db, proposal)
    moment = now()
    changed = 0
    if proposal.kind == ProposalKind.CASELOAD:
        rows = list(db.scalars(select(ProposedAssignment).where(ProposedAssignment.proposal_id == proposal.id)))
        for row in rows:
            if row.proposed_nurse_id is None:
                continue
            db.add(
                HomeNurseAssignment(
                    patient_id=row.patient_id,
                    nurse_id=row.proposed_nurse_id,
                    effective_from=moment,
                    proposal_id=proposal.id,
                    created_by=admin.id,
                )
            )
            if move_upcoming:
                for visit in db.scalars(
                    select(Visit).where(
                        Visit.patient_id == row.patient_id,
                        Visit.status == VisitStatus.SCHEDULED,
                        Visit.scheduled_at > moment,
                    )
                ):
                    if visit.nurse_id != row.proposed_nurse_id:
                        visit.nurse_id = row.proposed_nurse_id
                        changed += 1
        proposal.moved_upcoming = move_upcoming
    else:
        for stop in db.scalars(select(RouteStop).where(RouteStop.proposal_id == proposal.id)):
            if stop.nurse_id is None:
                continue
            visit = db.get(Visit, stop.visit_id)
            if visit is not None and visit.nurse_id != stop.nurse_id:
                visit.nurse_id = stop.nurse_id
                changed += 1
    proposal.status = ProposalStatus.APPROVED
    proposal.decided_by = admin.id
    proposal.decided_at = moment
    proposal.note = (note or "")[:PROPOSAL_NOTE_MAX] or None
    audit_service.record(
        db,
        action=AuditAction.PROPOSAL_APPROVED,
        subject_type="routing_proposal",
        subject_id=proposal.id,
        actor=admin,
        detail=f"{proposal.kind.value} for {proposal.zone}; {changed} visit(s) reassigned",
    )
    db.flush()
    return proposal


def reject(db: Session, proposal: RoutingProposal, admin: User, *, note: str | None = None) -> RoutingProposal:
    _require_open(proposal)
    proposal.status = ProposalStatus.REJECTED
    proposal.decided_by = admin.id
    proposal.decided_at = now()
    proposal.note = (note or "")[:PROPOSAL_NOTE_MAX] or None
    audit_service.record(
        db,
        action=AuditAction.PROPOSAL_REJECTED,
        subject_type="routing_proposal",
        subject_id=proposal.id,
        actor=admin,
        detail=f"{proposal.kind.value} for {proposal.zone}",
    )
    db.flush()
    return proposal


# --- reading ---------------------------------------------------------------


def list_proposals(db: Session, limit: int = 50) -> list[RoutingProposal]:
    return list(db.scalars(select(RoutingProposal).order_by(RoutingProposal.id.desc()).limit(limit)))


def serialize(db: Session, proposal: RoutingProposal, *, detail: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": proposal.id,
        "kind": proposal.kind.value,
        "zone": proposal.zone,
        "for_date": proposal.for_date.isoformat() if proposal.for_date else None,
        "status": proposal.status.value,
        "created_at": proposal.created_at.isoformat(),
        "decided_at": proposal.decided_at.isoformat() if proposal.decided_at else None,
        "note": proposal.note,
        "metrics": json.loads(proposal.metrics_json or "{}"),
        "params": json.loads(proposal.params_json or "{}"),
    }
    if not detail:
        return out
    nurse_names = {
        n.id: n.user.name for n in db.scalars(select(Nurse).where(Nurse.zone == proposal.zone)) if n.user is not None
    }
    # A caseload can be applied to nurses of the zone only, but past assignments
    # may name a nurse who has since moved: show the name wherever we can find it.
    def name(nurse_id: int | None) -> str | None:
        if nurse_id is None:
            return None
        if nurse_id not in nurse_names:
            nurse = db.get(Nurse, nurse_id)
            nurse_names[nurse_id] = nurse.user.name if nurse and nurse.user else f"Nurse {nurse_id}"
        return nurse_names[nurse_id]

    if proposal.kind == ProposalKind.CASELOAD:
        rows = list(db.scalars(select(ProposedAssignment).where(ProposedAssignment.proposal_id == proposal.id)))
        patients = {p.id: p.name for p in db.scalars(select(Patient).where(Patient.id.in_([r.patient_id for r in rows])))}
        load_before: Counter[int] = Counter()
        load_after: Counter[int] = Counter()
        count_before: Counter[int] = Counter()
        count_after: Counter[int] = Counter()
        for r in rows:
            if r.current_nurse_id is not None:
                load_before[r.current_nurse_id] += r.monthly_minutes
                count_before[r.current_nurse_id] += 1
            target = r.proposed_nurse_id if r.proposed_nurse_id is not None else r.current_nurse_id
            if target is not None:
                load_after[target] += r.monthly_minutes
                count_after[target] += 1
        ids = set(load_before) | set(load_after) | set(nurse_names)
        out["nurses"] = [
            {
                "nurse_id": nid,
                "name": name(nid),
                "patients_before": count_before[nid],
                "patients_after": count_after[nid],
                "minutes_before": load_before[nid],
                "minutes_after": load_after[nid],
            }
            for nid in sorted(ids)
        ]
        out["changes"] = [
            {
                "patient_id": r.patient_id,
                "patient_name": patients.get(r.patient_id),
                "from": name(r.current_nurse_id),
                "to": name(r.proposed_nurse_id),
                "reason": r.reason,
            }
            for r in rows
            if r.reason or (r.proposed_nurse_id is not None and r.proposed_nurse_id != r.current_nurse_id)
        ]
    else:
        stops = list(
            db.scalars(
                select(RouteStop).where(RouteStop.proposal_id == proposal.id).order_by(RouteStop.nurse_id, RouteStop.sequence)
            )
        )
        patients = {p.id: p.name for p in db.scalars(select(Patient).where(Patient.id.in_([s.patient_id for s in stops])))}
        out["stops"] = [
            {
                "visit_id": s.visit_id,
                "patient_name": patients.get(s.patient_id),
                "nurse": name(s.nurse_id),
                "was": name(s.current_nurse_id),
                "sequence": s.sequence,
                "eta": s.eta.isoformat() if s.eta else None,
                "leg_km": s.leg_km,
                "reason": s.reason,
            }
            for s in stops
        ]
    return out


# --- privacy hooks ---------------------------------------------------------


def export_for_patient(db: Session, patient_id: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for a in db.scalars(select(HomeNurseAssignment).where(HomeNurseAssignment.patient_id == patient_id)):
        rows.append({"type": "home_nurse", "nurse_id": a.nurse_id, "effective_from": a.effective_from.isoformat()})
    for a in db.scalars(select(ProposedAssignment).where(ProposedAssignment.patient_id == patient_id)):
        rows.append({"type": "proposed_caseload", "proposal_id": a.proposal_id, "proposed_nurse_id": a.proposed_nurse_id})
    for s in db.scalars(select(RouteStop).where(RouteStop.patient_id == patient_id)):
        rows.append({"type": "proposed_route_stop", "proposal_id": s.proposal_id, "visit_id": s.visit_id, "eta": s.eta.isoformat() if s.eta else None})
    return rows


def erase_for_patient(db: Session, patient_id: int) -> int:
    total = 0
    for model in (RouteStop, ProposedAssignment, HomeNurseAssignment):
        total += int(db.execute(delete(model).where(model.patient_id == patient_id)).rowcount or 0)
    return total
