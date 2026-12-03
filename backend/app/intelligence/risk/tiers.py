"""Tiers by capacity, not by a fixed cutoff.

If the admin team can follow up on N patients this week, "high" has to mean N
patients, however the probabilities happen to sit. So the population is ranked
and sliced: the top `RISK_HIGH_SHARE` is high, the next `RISK_MEDIUM_SHARE`
medium, the rest low -- except that nobody is called high (or medium) on a
probability below the floor, because the top slice of a healthy population is
still healthy. At least one patient is in the high slice whenever anyone
clears the floor.
"""

from __future__ import annotations

import math

from ...core.intelligence import (
    RISK_HIGH_MIN_PROBABILITY,
    RISK_HIGH_SHARE,
    RISK_MEDIUM_MIN_PROBABILITY,
    RISK_MEDIUM_SHARE,
)
from ...models import RiskTier


def assign(probabilities: dict[int, float]) -> dict[int, RiskTier]:
    """patient_id -> tier. Ties break on patient id so the result is stable."""
    ranked = sorted(probabilities, key=lambda pid: (-probabilities[pid], pid))
    n = len(ranked)
    high_n = max(1, math.floor(n * RISK_HIGH_SHARE)) if n else 0
    medium_n = math.floor(n * RISK_MEDIUM_SHARE)
    out: dict[int, RiskTier] = {}
    for rank, pid in enumerate(ranked):
        p = probabilities[pid]
        if rank < high_n and p >= RISK_HIGH_MIN_PROBABILITY:
            out[pid] = RiskTier.HIGH
        elif rank < high_n + medium_n and p >= RISK_MEDIUM_MIN_PROBABILITY:
            out[pid] = RiskTier.MEDIUM
        else:
            out[pid] = RiskTier.LOW
    return out
