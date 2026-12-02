"""The methods the proposal is compared against. Evaluation only: nothing here
ever feeds a live proposal.

* **current** -- today's assignment, as it stands.
* **k-means** -- plain k-means on the coordinates; clusters are matched to
  nurses to keep as many patients with their nurse as possible. Ignores load.
* **DBSCAN** -- density clusters; patients in no cluster are left unassigned,
  and so are clusters beyond the number of nurses.
"""

from __future__ import annotations

import math

from ...core.intelligence import DBSCAN_EPS_KM, DBSCAN_MIN_SAMPLES
from .caseload import NursePoint, PatientPoint

_EARTH_KM = 6371.0088


def current(patients: list[PatientPoint]) -> dict[int, int | None]:
    return {p.id: p.current for p in patients}


def _match(
    patients: list[PatientPoint], nurses: list[NursePoint], labels: list[int]
) -> dict[int, int | None]:
    """Give each cluster to a nurse, maximising patients who keep their own."""
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    clusters = sorted({lab for lab in labels if lab >= 0}, key=lambda c: -labels.count(c))
    out: dict[int, int | None] = {p.id: None for p in patients}
    if not clusters or not nurses:
        return out
    overlap = np.zeros((len(clusters), len(nurses)))
    for p, lab in zip(patients, labels):
        if lab >= 0 and p.current is not None:
            for j, n in enumerate(nurses):
                if n.id == p.current:
                    overlap[clusters.index(lab), j] += 1
    rows, cols = linear_sum_assignment(-overlap)
    owner = {clusters[r]: nurses[c].id for r, c in zip(rows, cols)}
    for p, lab in zip(patients, labels):
        out[p.id] = owner.get(lab)
    return out


def kmeans(patients: list[PatientPoint], nurses: list[NursePoint], *, seed: int = 12) -> dict[int, int | None]:
    import numpy as np
    from sklearn.cluster import KMeans

    if len(patients) < len(nurses) or not nurses:
        return current(patients)
    mid = sum(p.point[0] for p in patients) / len(patients)
    scale = math.cos(math.radians(mid))
    x = np.array([[p.point[0], p.point[1] * scale] for p in patients])
    labels = KMeans(n_clusters=len(nurses), n_init=10, random_state=seed).fit_predict(x)
    return _match(patients, nurses, [int(v) for v in labels])


def dbscan(patients: list[PatientPoint], nurses: list[NursePoint]) -> dict[int, int | None]:
    import numpy as np
    from sklearn.cluster import DBSCAN

    if not patients:
        return {}
    x = np.radians(np.array([[p.point[0], p.point[1]] for p in patients]))
    labels = DBSCAN(
        eps=DBSCAN_EPS_KM / _EARTH_KM, min_samples=DBSCAN_MIN_SAMPLES, metric="haversine"
    ).fit_predict(x)
    return _match(patients, nurses, [int(v) for v in labels])
