"""Phase 12, Stage 5 -- caseload and route proposals.

What has to be true:

- a caseload keeps every nurse's minutes within tolerance and, unlike plain
  k-means, does not strand one nurse with a heavy neighbourhood;
- a patient with no location is never moved, and is reported;
- a route never changes a booked time, and a visit that cannot fit is returned
  as unassignable, not dropped;
- proposing changes nothing; approving does, once, and refuses a stale proposal;
- admins only, and erasure covers the new tables.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.intelligence.routing import baselines, caseload, proposals, routes
from app.models import (
    HomeNurseAssignment,
    Nurse,
    NurseStatus,
    Patient,
    ProposalStatus,
    ProposedAssignment,
    RouteStop,
    User,
    UserRole,
    VerificationStatus,
    Visit,
    VisitStatus,
)
from app.services import privacy_service
from tests.conftest import DEMO_PASSWORD

API = "/api/v1/admin/routing"
ZONE = "Test Zone"  # not a seeded zone, so the nurses and patients here are the only ones in it
HUB = (12.9352, 77.6245)


# --- the solver on its own ---------------------------------------------------


def _cluster(rng, centre, n, minutes, start_id, current):
    return [
        caseload.PatientPoint(
            start_id + i,
            (centre[0] + rng.uniform(-0.01, 0.01), centre[1] + rng.uniform(-0.01, 0.01)),
            minutes,
            minutes / 45,
            current,
        )
        for i in range(n)
    ]


def test_capacitated_assignment_balances_minutes_where_kmeans_does_not():
    rng = random.Random(1)
    # A dense heavy neighbourhood and a thin light one, two nurses.
    heavy = _cluster(rng, (12.93, 77.62), 12, 360, 1, 1)
    light = _cluster(rng, (12.99, 77.70), 4, 90, 100, 2)
    patients = heavy + light
    nurses = [caseload.NursePoint(1, HUB), caseload.NursePoint(2, HUB)]

    solved = caseload.solve(patients, nurses, tolerance=0.15)
    ours = caseload.evaluate(patients, nurses, solved.assignment)
    plain = caseload.evaluate(patients, nurses, baselines.kmeans(patients, nurses))
    assert solved.feasible
    assert ours["workload_spread_min"] < plain["workload_spread_min"]
    total = sum(p.minutes for p in patients)
    for nurse in nurses:
        load = sum(p.minutes for p in patients if solved.assignment[p.id] == nurse.id)
        assert abs(load - total / 2) <= total / 2 * 0.15 + max(p.minutes for p in patients)


def test_every_patient_is_assigned_exactly_once():
    rng = random.Random(2)
    patients = _cluster(rng, (12.93, 77.62), 10, 180, 1, 1) + _cluster(rng, (12.95, 77.64), 10, 180, 50, 2)
    nurses = [caseload.NursePoint(1, HUB), caseload.NursePoint(2, HUB)]
    solved = caseload.solve(patients, nurses)
    assert set(solved.assignment) == {p.id for p in patients}
    assert set(solved.assignment.values()) <= {1, 2}


def test_continuity_penalty_keeps_patients_when_balance_allows():
    rng = random.Random(3)
    a = _cluster(rng, (12.93, 77.62), 6, 180, 1, 1)
    b = _cluster(rng, (12.99, 77.70), 6, 180, 50, 2)
    nurses = [caseload.NursePoint(1, HUB), caseload.NursePoint(2, HUB)]
    solved = caseload.solve(a + b, nurses)
    assert all(solved.assignment[p.id] == p.current for p in a + b)


def test_dbscan_leaves_isolated_patients_unassigned():
    rng = random.Random(4)
    group = _cluster(rng, (12.93, 77.62), 8, 180, 1, 1)
    outlier = caseload.PatientPoint(99, (13.20, 77.40), 180, 4, 1)
    nurses = [caseload.NursePoint(1, HUB)]
    result = baselines.dbscan(group + [outlier], nurses)
    assert result[99] is None
    assert caseload.evaluate(group + [outlier], nurses, result)["unassigned"] == 1


def test_route_keeps_every_visit_accounted_for_and_orders_by_time_window():
    stops = [
        routes.StopIn(1, 1, (12.936, 77.625), 9 * 60),
        routes.StopIn(2, 2, (12.940, 77.630), 11 * 60),
        routes.StopIn(3, 3, (12.944, 77.640), 13 * 60),
        routes.StopIn(4, 4, None, 10 * 60),  # no location
    ]
    result = routes.solve(HUB, stops, [10, 11])
    placed = [s.visit_id for plan in result.routes.values() for s in plan]
    dropped = [s.visit_id for s, _ in result.unassignable]
    assert sorted(placed + dropped) == [1, 2, 3, 4]
    assert dropped == [4]
    for plan in result.routes.values():
        etas = [s.eta_min for s in plan]
        assert etas == sorted(etas)


def test_a_visit_that_cannot_fit_is_reported_not_dropped():
    # Three 45-minute visits booked at the same minute, one nurse, +/-30 minute
    # windows: two fit back to back, the third would start after its window.
    stops = [routes.StopIn(i, i, (12.936 + i / 1000, 77.625), 9 * 60) for i in (1, 2, 3)]
    result = routes.solve(HUB, stops, [10])
    assert len(result.unassignable) == 1
    assert "fitted" in result.unassignable[0][1]
    assert len(result.routes[10]) == 2


def test_no_nurse_means_everything_is_unassignable():
    stops = [routes.StopIn(1, 1, (12.936, 77.625), 9 * 60)]
    result = routes.solve(HUB, stops, [])
    assert not result.routes and len(result.unassignable) == 1


# --- with a database ---------------------------------------------------------


@pytest.fixture(autouse=True)
def test_zone_hub(monkeypatch):
    monkeypatch.setattr(proposals, "ZONE_HUBS", {**proposals.ZONE_HUBS, ZONE: HUB})


@pytest.fixture
def zone(db):
    """Three verified nurses and nine located patients in one zone, with a week
    of recent visits so continuity can be inferred."""
    rng = random.Random(5)
    nurses = []
    for i in range(3):
        user = User(
            name=f"Zone Nurse {i}",
            email=f"zn{i}@example.test",
            password_hash=hash_password(DEMO_PASSWORD),
            role=UserRole.NURSE,
        )
        db.add(user)
        db.flush()
        nurse = Nurse(
            user_id=user.id,
            credential="RN",
            zone=ZONE,
            verification_status=VerificationStatus.VERIFIED,
            status=NurseStatus.ACTIVE,
        )
        db.add(nurse)
        nurses.append(nurse)
    family = User(
        name="Zone Family", email="zf@example.test", password_hash=hash_password(DEMO_PASSWORD), role=UserRole.FAMILY
    )
    db.add(family)
    db.flush()
    patients = []
    for i in range(9):
        patient = Patient(
            name=f"Zone Patient {i}",
            age=75,
            gender="n/a",
            address="x",
            family_user_id=family.id,
            zone=ZONE,
            home_lat=HUB[0] + rng.uniform(-0.02, 0.02),
            home_lng=HUB[1] + rng.uniform(-0.02, 0.02),
        )
        db.add(patient)
        patients.append(patient)
    db.flush()
    anchor = datetime.now()
    for i, patient in enumerate(patients):
        for d in range(1, 6):
            db.add(
                Visit(
                    patient_id=patient.id,
                    nurse_id=nurses[i % 3].id,
                    scheduled_at=anchor - timedelta(days=d * 3),
                    status=VisitStatus.COMPLETED,
                )
            )
    db.commit()
    return {"nurses": nurses, "patients": patients}


def _tomorrow_visits(db, zone):
    base = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    ids = []
    for i, patient in enumerate(zone["patients"]):
        visit = Visit(
            patient_id=patient.id,
            nurse_id=zone["nurses"][i % 3].id,
            scheduled_at=base + timedelta(minutes=70 * (i // 3)),
            status=VisitStatus.SCHEDULED,
        )
        db.add(visit)
        db.flush()
        ids.append(visit.id)
    db.commit()
    return base.date(), ids


def test_proposing_a_caseload_changes_nothing(client, admin_headers, db, zone):
    before = [(v.id, v.nurse_id) for v in db.scalars(select(Visit).order_by(Visit.id))]
    response = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "proposed"
    assert {"current", "plain_kmeans", "dbscan", "capacitated (proposed)"} <= set(body["metrics"]["comparison"])
    db.expire_all()
    assert [(v.id, v.nurse_id) for v in db.scalars(select(Visit).order_by(Visit.id))] == before
    assert db.scalars(select(HomeNurseAssignment)).first() is None
    assert len(body["nurses"]) == 3


def test_a_patient_with_no_location_is_not_moved_and_is_listed(client, admin_headers, db, zone):
    unlocated = zone["patients"][0]
    unlocated.home_lat = unlocated.home_lng = None
    db.commit()
    body = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers).json()
    assert body["metrics"]["needs_location"] == 1
    row = db.scalars(select(ProposedAssignment).where(ProposedAssignment.patient_id == unlocated.id)).one()
    assert row.proposed_nurse_id is None and row.reason


def test_approving_a_caseload_records_home_nurses_and_optionally_moves_visits(client, admin_headers, db, zone):
    _, visit_ids = _tomorrow_visits(db, zone)
    proposal = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers).json()
    done = client.post(
        f"{API}/proposals/{proposal['id']}/approve", json={"move_upcoming_visits": False}, headers=admin_headers
    )
    assert done.status_code == 200 and done.json()["status"] == "approved"
    db.expire_all()
    assert len(db.scalars(select(HomeNurseAssignment)).all()) == 9
    # Not ticked: tomorrow's visits keep their nurses.
    assert [v.nurse_id for v in db.scalars(select(Visit).where(Visit.id.in_(visit_ids)).order_by(Visit.id))] == [
        zone["nurses"][i % 3].id for i in range(9)
    ]


def test_a_decided_proposal_cannot_be_decided_again(client, admin_headers, zone):
    proposal = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers).json()
    assert client.post(f"{API}/proposals/{proposal['id']}/reject", json={"note": "no"}, headers=admin_headers).status_code == 200
    again = client.post(f"{API}/proposals/{proposal['id']}/approve", json={}, headers=admin_headers)
    assert again.status_code == 409


def test_approving_a_stale_proposal_is_refused(client, admin_headers, db, zone):
    proposal = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers).json()
    zone["nurses"][2].status = NurseStatus.INACTIVE  # the roster changed
    db.commit()
    response = client.post(f"{API}/proposals/{proposal['id']}/approve", json={}, headers=admin_headers)
    assert response.status_code == 409
    assert "changed" in response.json()["detail"]


def test_route_proposal_never_changes_booked_times(client, admin_headers, db, zone):
    day, visit_ids = _tomorrow_visits(db, zone)
    booked = {v.id: v.scheduled_at for v in db.scalars(select(Visit).where(Visit.id.in_(visit_ids)))}
    response = client.post(f"{API}/route-proposals", json={"zone": ZONE, "date": day.isoformat()}, headers=admin_headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert len(body["stops"]) == 9  # every visit is listed, placed or not
    done = client.post(f"{API}/proposals/{body['id']}/approve", json={}, headers=admin_headers)
    assert done.status_code == 200
    db.expire_all()
    for v in db.scalars(select(Visit).where(Visit.id.in_(visit_ids))):
        assert v.scheduled_at == booked[v.id]


def test_route_proposal_orders_stops_per_nurse(client, admin_headers, db, zone):
    day, _ = _tomorrow_visits(db, zone)
    body = client.post(f"{API}/route-proposals", json={"zone": ZONE, "date": day.isoformat()}, headers=admin_headers).json()
    by_nurse: dict[str, list[int]] = {}
    for stop in body["stops"]:
        if stop["nurse"]:
            by_nurse.setdefault(stop["nurse"], []).append(stop["sequence"])
    for sequence in by_nurse.values():
        assert sequence == list(range(1, len(sequence) + 1))


def test_route_with_no_visits_is_a_clear_400(client, admin_headers, zone):
    response = client.post(f"{API}/route-proposals", json={"zone": ZONE, "date": "2031-01-01"}, headers=admin_headers)
    assert response.status_code == 400


def test_unknown_zone_is_a_400(client, admin_headers):
    assert client.post(f"{API}/caseload-proposals", json={"zone": "Atlantis"}, headers=admin_headers).status_code == 400


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", "/proposals"), ("get", "/zones"), ("post", "/caseload-proposals"), ("post", "/proposals/1/approve")],
)
def test_only_admins_use_routing(client, family_headers, nurse_headers, method, path):
    for headers in (family_headers, nurse_headers):
        assert getattr(client, method)(f"{API}{path}", headers=headers, **({"json": {"zone": ZONE}} if method == "post" else {})).status_code == 403
    assert getattr(client, method)(f"{API}{path}").status_code == 401


def test_erasing_a_patient_removes_routing_rows(client, admin_headers, db, zone):
    day, _ = _tomorrow_visits(db, zone)
    client.post(f"{API}/route-proposals", json={"zone": ZONE, "date": day.isoformat()}, headers=admin_headers)
    cl = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers).json()
    client.post(f"{API}/proposals/{cl['id']}/approve", json={}, headers=admin_headers)
    pid = zone["patients"][0].id
    db.expire_all()
    assert db.scalars(select(RouteStop).where(RouteStop.patient_id == pid)).first()
    assert privacy_service.REGISTRY_BY_KEY["routing"].erase(db, pid) >= 2
    db.commit()
    for model in (RouteStop, ProposedAssignment, HomeNurseAssignment):
        assert db.scalars(select(model).where(model.patient_id == pid)).first() is None


def test_proposal_status_enum_is_what_the_api_reports(client, admin_headers, zone):
    body = client.post(f"{API}/caseload-proposals", json={"zone": ZONE}, headers=admin_headers).json()
    assert body["status"] == ProposalStatus.PROPOSED.value
