"""One zone, one day: which nurse does which visit, and in what order.

A vehicle-routing problem with time windows (OR-Tools). Every nurse starts and
ends at the zone hub. A visit may start within a window around its booked time,
and **the booked time itself is never changed** -- families were told it. The
solver only chooses the nurse and the order.

Soft preferences: a visit given to someone other than the patient's home nurse
costs extra, and a high-risk patient's visit gets a tighter window and a drop
penalty ten times larger. A visit that cannot be fitted is **returned as
unassignable**, with a reason, and never silently dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ...core.intelligence import (
    ROUTE_CONTINUITY_PENALTY_MIN,
    ROUTE_DAY_MIN,
    ROUTE_DROP_PENALTY,
    ROUTE_MAX_WAIT_MIN,
    ROUTE_SOLVER_SECONDS,
    ROUTE_WINDOW_HIGH_RISK_MIN,
    ROUTE_WINDOW_MIN,
    TRAVEL_SPEED_KMH,
    VISIT_DURATION_MIN,
)
from .distance import Point, matrix_km


@dataclass
class StopIn:
    visit_id: int
    patient_id: int
    point: Point | None
    booked_min: int  # minutes since midnight
    current_nurse: int | None = None
    home_nurse: int | None = None
    high_risk: bool = False


@dataclass
class StopOut:
    visit_id: int
    patient_id: int
    sequence: int
    eta_min: int
    leg_km: float


@dataclass
class RouteResult:
    routes: dict[int, list[StopOut]] = field(default_factory=dict)
    unassignable: list[tuple[StopIn, str]] = field(default_factory=list)
    total_km: float = 0.0
    method: str = "straight_line"


def _minutes(km: float) -> int:
    return int(round(km / TRAVEL_SPEED_KMH * 60))


def baseline_km(hub: Point, stops: list[StopIn]) -> float:
    """Today's plan: each nurse works their own visits in booked order. Visits
    with no current nurse or no location are not in the figure."""
    from .distance import road_km

    by_nurse: dict[int, list[StopIn]] = {}
    for s in stops:
        if s.current_nurse is not None and s.point is not None:
            by_nurse.setdefault(s.current_nurse, []).append(s)
    total = 0.0
    for visits in by_nurse.values():
        position = hub
        for s in sorted(visits, key=lambda v: v.booked_min):
            total += road_km(position, s.point)  # type: ignore[arg-type]
            position = s.point  # type: ignore[assignment]
        total += road_km(position, hub)
    return round(total, 1)


def solve(hub: Point, stops: list[StopIn], nurse_ids: list[int]) -> RouteResult:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2

    result = RouteResult()
    placeable = []
    for s in stops:
        if s.point is None:
            result.unassignable.append((s, "No home location on file"))
        else:
            placeable.append(s)
    if not nurse_ids:
        result.unassignable.extend((s, "No nurse available in this zone") for s in placeable)
        return result
    if not placeable:
        return result

    points = [hub] + [s.point for s in placeable]  # type: ignore[misc]
    km, result.method = matrix_km(points)
    n_nodes = len(points)
    manager = pywrapcp.RoutingIndexManager(n_nodes, len(nurse_ids), 0)
    routing = pywrapcp.RoutingModel(manager)

    def time_between(a: int, b: int) -> int:
        i, j = manager.IndexToNode(a), manager.IndexToNode(b)
        service = VISIT_DURATION_MIN if i != 0 else 0
        return service + _minutes(km[i][j])

    transit = routing.RegisterTransitCallback(time_between)
    routing.AddDimension(transit, ROUTE_MAX_WAIT_MIN, ROUTE_DAY_MIN, False, "Time")
    time_dim = routing.GetDimensionOrDie("Time")

    # Cost per vehicle = travel time, plus a penalty for taking a visit that
    # belongs to somebody else's caseload.
    for v, nurse_id in enumerate(nurse_ids):

        def arc_cost(a: int, b: int, nurse_id: int = nurse_id) -> int:
            i, j = manager.IndexToNode(a), manager.IndexToNode(b)
            cost = _minutes(km[i][j])
            if j != 0:
                home = placeable[j - 1].home_nurse
                if home is not None and home != nurse_id:
                    cost += ROUTE_CONTINUITY_PENALTY_MIN
            return cost

        routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(arc_cost), v)

    for k, s in enumerate(placeable, start=1):
        window = ROUTE_WINDOW_HIGH_RISK_MIN if s.high_risk else ROUTE_WINDOW_MIN
        index = manager.NodeToIndex(k)
        time_dim.CumulVar(index).SetRange(max(0, s.booked_min - window), min(ROUTE_DAY_MIN, s.booked_min + window))
        routing.AddDisjunction([index], ROUTE_DROP_PENALTY * (10 if s.high_risk else 1))

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = ROUTE_SOLVER_SECONDS
    solution = routing.SolveWithParameters(params)
    if solution is None:
        result.unassignable.extend((s, "No feasible route found") for s in placeable)
        return result

    placed: set[int] = set()
    for v, nurse_id in enumerate(nurse_ids):
        index = routing.Start(v)
        previous = 0
        sequence = 0
        stops_out: list[StopOut] = []
        while not routing.IsEnd(index):
            index = solution.Value(routing.NextVar(index))
            node = manager.IndexToNode(index)
            if routing.IsEnd(index):
                result.total_km += km[previous][0]
                break
            sequence += 1
            s = placeable[node - 1]
            stops_out.append(
                StopOut(s.visit_id, s.patient_id, sequence, solution.Value(time_dim.CumulVar(index)), round(km[previous][node], 2))
            )
            result.total_km += km[previous][node]
            placed.add(node)
            previous = node
        if stops_out:
            result.routes[nurse_id] = stops_out
    for k, s in enumerate(placeable, start=1):
        if k not in placed:
            result.unassignable.append((s, "Could not be fitted around the other visits that day"))
    result.total_km = round(result.total_km, 1)
    return result
