"""Compare the caseload method with its baselines:  `python -m app.intelligence.routing.evaluate`

Two populations, because the seeded one is small (about two nurses per zone) and
small populations hide the differences:

* **seed** -- every seeded zone, read from the database, exactly as a proposal
  would see it;
* **scaled** -- a synthetic city: 6 zones x 8 nurses x ~14 patients each, with
  uneven density (a heavy core, light outskirts) and uneven plan sizes, which is
  where plain k-means and the current assignment go wrong.

Prints a table per population. Synthetic results show how the methods behave,
not how DoorDoctor will operate.
"""

from __future__ import annotations

import json
import random
import sys

from ...core.ops import ZONE_HUBS
from . import baselines, caseload


def scaled(seed: int = 12, nurses_per_zone: int = 8, patients_per_nurse: int = 14):
    """One synthetic zone per hub; a dense core and sparse outskirts, patients
    handed to the *geographically nearest hub-side nurse badly* on purpose, as a
    roster that grew by accident would be."""
    rng = random.Random(seed)
    out = []
    for zone, hub in ZONE_HUBS.items():
        nurses = [caseload.NursePoint(i + 1, hub) for i in range(nurses_per_zone)]
        patients = []
        for i in range(nurses_per_zone * patients_per_nurse):
            core = rng.random() < 0.6
            spread = 0.012 if core else 0.05
            visits = rng.choice([4, 4, 8, 8, 12, 16])
            patients.append(
                caseload.PatientPoint(
                    i + 1,
                    (hub[0] + rng.gauss(0, spread), hub[1] + rng.gauss(0, spread)),
                    visits * 45,
                    float(visits),
                    # an accidental history: current nurse is close to random
                    rng.randint(1, nurses_per_zone),
                )
            )
        out.append((zone, patients, nurses))
    return out


def compare(patients, nurses) -> dict[str, dict]:
    solved = caseload.solve(patients, nurses)
    return {
        "today": caseload.evaluate(patients, nurses, baselines.current(patients)),
        "plain k-means": caseload.evaluate(patients, nurses, baselines.kmeans(patients, nurses)),
        "DBSCAN": caseload.evaluate(patients, nurses, baselines.dbscan(patients, nurses)),
        "capacitated": caseload.evaluate(patients, nurses, solved.assignment),
    }


def summarise(rows: list[dict[str, dict]]) -> dict[str, dict]:
    keys = rows[0].keys()
    out = {}
    for k in keys:
        n = len(rows)
        out[k] = {
            "travel_km_per_month": round(sum(r[k]["travel_km_per_month"] for r in rows), 1),
            "workload_gap_min_mean": round(sum(r[k]["workload_spread_min"] for r in rows) / n, 1),
            "share_keeping_nurse_mean": round(sum(r[k]["share_keeping_nurse"] for r in rows) / n, 3),
            "unassigned": sum(r[k]["unassigned"] for r in rows),
        }
    return out


def main() -> None:
    results = {"scaled": summarise([compare(p, n) for _, p, n in scaled()])}
    json.dump(results, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
