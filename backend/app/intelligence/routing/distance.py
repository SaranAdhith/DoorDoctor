"""Distances between homes, in kilometres.

Straight-line (haversine) distance times a detour factor stands in for roads. If
`OSRM_BASE_URL` points at a routing server, real road distances are used
instead, and any failure there falls back to the straight-line figure rather
than failing the proposal: a proposal built on estimated distances is still
useful, and the metrics say how it was measured.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence

import httpx

from ...config import settings
from ...core.intelligence import DETOUR_FACTOR

logger = logging.getLogger("doordoctor.routing")

Point = tuple[float, float]  # (lat, lng)
_EARTH_KM = 6371.0088
_OSRM_TIMEOUT_S = 10.0


def haversine_km(a: Point, b: Point) -> float:
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * _EARTH_KM * math.asin(min(1.0, math.sqrt(h)))


def road_km(a: Point, b: Point) -> float:
    return haversine_km(a, b) * DETOUR_FACTOR


def matrix_km(points: Sequence[Point]) -> tuple[list[list[float]], str]:
    """Square distance matrix and the method used (`osrm` or `straight_line`)."""
    base = settings.osrm_base_url.strip().rstrip("/")
    if base and points:
        try:
            coords = ";".join(f"{lng},{lat}" for lat, lng in points)
            response = httpx.get(
                f"{base}/table/v1/driving/{coords}", params={"annotations": "distance"}, timeout=_OSRM_TIMEOUT_S
            )
            response.raise_for_status()
            rows = response.json()["distances"]
            if len(rows) == len(points) and all(v is not None for r in rows for v in r):
                return [[v / 1000.0 for v in row] for row in rows], "osrm"
        except Exception as exc:  # noqa: BLE001 - any failure means "estimate instead"
            logger.warning("OSRM unavailable (%s); using straight-line distances", type(exc).__name__)
    return [[road_km(a, b) for b in points] for a in points], "straight_line"
