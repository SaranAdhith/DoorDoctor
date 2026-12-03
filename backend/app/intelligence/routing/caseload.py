"""Capacitated k-means: balance nurses' minutes, keep patients close, keep
continuity.

Plain k-means balances nothing: it happily gives one nurse the dense
neighbourhood and another three outlying flats. Here each iteration assigns
patients to nurses *exactly* (a small integer programme, OR-Tools CP-SAT) so
that every nurse's monthly minutes stay within a tolerance of the zone average,
then moves each centroid to the mean of its patients, and repeats until nothing
moves.

The design called for OR-Tools' min-cost flow. A flow cannot carry patients of
different weights (a 12-visit plan is not a 4-visit plan), and CP-SAT is in the
same package and does, so that is what runs.

Pure functions, no database: `proposals.py` loads the data and writes the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ...core.intelligence import (
    CASELOAD_MAX_ITERATIONS,
    CASELOAD_RELAX_STEPS,
    CASELOAD_SOLVER_SECONDS,
    CASELOAD_TOLERANCE,
    CONTINUITY_PENALTY_KM,
)
from .distance import Point, road_km


@dataclass
class PatientPoint:
    id: int
    point: Point
    minutes: int  # per month
    visits: float  # per month
    current: int | None = None  # nurse id


@dataclass
class NursePoint:
    id: int
    hub: Point


@dataclass
class Solution:
    assignment: dict[int, int]
    iterations: int
    relaxed_steps: int
    feasible: bool
    converged: bool = True
    notes: list[str] = field(default_factory=list)


def centroid(points: list[Point], fallback: Point) -> Point:
    if not points:
        return fallback
    return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))


def _assign_once(
    patients: list[PatientPoint],
    nurses: list[NursePoint],
    centroids: dict[int, Point],
    fixed_load: dict[int, int],
    tolerance: float,
    continuity_km: float,
) -> dict[int, int] | None:
    """One exact assignment under the load bounds, or None if none exists."""
    from ortools.sat.python import cp_model

    total = sum(p.minutes for p in patients) + sum(fixed_load.values())
    average = total / len(nurses)
    heaviest = max((p.minutes for p in patients), default=0)
    low = max(0, int(average * (1 - tolerance)))
    high = max(int(average * (1 + tolerance) + 0.999), heaviest)

    model = cp_model.CpModel()
    x = {(p.id, n.id): model.NewBoolVar(f"x_{p.id}_{n.id}") for p in patients for n in nurses}
    for p in patients:
        model.AddExactlyOne(x[p.id, n.id] for n in nurses)
    for n in nurses:
        load = sum(p.minutes * x[p.id, n.id] for p in patients) + fixed_load.get(n.id, 0)
        model.Add(load >= low)
        model.Add(load <= high)

    def cost(p: PatientPoint, n: NursePoint) -> int:
        km = road_km(p.point, centroids[n.id]) + (continuity_km if p.current not in (None, n.id) else 0.0)
        return int(round(km * 1000))  # metres, as an integer

    model.Minimize(sum(cost(p, n) * x[p.id, n.id] for p in patients for n in nurses))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = CASELOAD_SOLVER_SECONDS
    solver.parameters.num_workers = 1  # one worker: the same answer every run
    solver.parameters.random_seed = 12
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return {p.id: next(n.id for n in nurses if solver.Value(x[p.id, n.id])) for p in patients}


def solve(
    patients: list[PatientPoint],
    nurses: list[NursePoint],
    *,
    fixed_load: dict[int, int] | None = None,
    tolerance: float = CASELOAD_TOLERANCE,
    continuity_km: float = CONTINUITY_PENALTY_KM,
) -> Solution:
    """Assign every patient to a nurse. With no feasible split, even after
    relaxing the tolerance, patients stay with their current nurse and the
    result says so."""
    fixed = dict(fixed_load or {})
    if not patients or not nurses:
        return Solution({}, 0, 0, True)

    centroids = {
        n.id: centroid([p.point for p in patients if p.current == n.id], n.hub) for n in nurses
    }
    assignment: dict[int, int] = {}
    relaxed = 0
    for iteration in range(1, CASELOAD_MAX_ITERATIONS + 1):
        result = None
        for step in range(CASELOAD_RELAX_STEPS + 1):
            result = _assign_once(patients, nurses, centroids, fixed, tolerance * (2**step), continuity_km)
            if result is not None:
                relaxed = max(relaxed, step)
                break
        if result is None:
            kept = {p.id: p.current for p in patients if p.current is not None}
            return Solution(
                kept, iteration, CASELOAD_RELAX_STEPS, False,
                notes=["No balanced assignment exists; patients stay with their current nurse."],
            )
        if result == assignment:
            return Solution(assignment, iteration, relaxed, True)
        assignment = result
        centroids = {
            n.id: centroid([p.point for p in patients if assignment[p.id] == n.id], n.hub) for n in nurses
        }
    return Solution(assignment, CASELOAD_MAX_ITERATIONS, relaxed, True, converged=False)


def evaluate(
    patients: list[PatientPoint],
    nurses: list[NursePoint],
    assignment: dict[int, int | None],
    *,
    fixed_load: dict[int, int] | None = None,
) -> dict[str, float | int]:
    """The comparison metrics for any assignment, ours or a baseline's."""
    fixed = fixed_load or {}
    by_nurse: dict[int, list[PatientPoint]] = {n.id: [] for n in nurses}
    unassigned = 0
    for p in patients:
        nurse = assignment.get(p.id)
        if nurse is None or nurse not in by_nurse:
            unassigned += 1
        else:
            by_nurse[nurse].append(p)
    travel = 0.0
    loads = []
    for n in nurses:
        group = by_nurse[n.id]
        centre = centroid([p.point for p in group], n.hub)
        # A round trip per visit from the middle of the caseload: a measure of
        # how spread out the nurse's patients are, comparable across methods.
        travel += sum(p.visits * 2 * road_km(p.point, centre) for p in group)
        loads.append(sum(p.minutes for p in group) + fixed.get(n.id, 0))
    with_nurse = [p for p in patients if p.current is not None]
    kept = sum(1 for p in with_nurse if assignment.get(p.id) == p.current)
    return {
        "travel_km_per_month": round(travel, 1),
        "workload_spread_min": (max(loads) - min(loads)) if loads else 0,
        "share_keeping_nurse": round(kept / len(with_nurse), 3) if with_nurse else 1.0,
        "unassigned": unassigned,
    }
