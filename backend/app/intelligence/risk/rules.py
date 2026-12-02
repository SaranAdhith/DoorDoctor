"""The transparent fallback scorer: a hand-weighted logistic over the same features.

Used when there is no trained model file (or no `lightgbm`). Every row it writes
is stamped `rules-v1`, so a score from here is never mistaken for the trained
model's. The weights are `ASSUMED` and live in `core/intelligence.py`.
"""

from __future__ import annotations

import math

from ...core.intelligence import (
    RULES_ADHERENCE_TARGET,
    RULES_INTERCEPT,
    RULES_LOW_SAFETY_SCORE,
    RULES_POSITIVE_MOOD_TOTAL,
    RULES_RECENT_ALERT_DAYS,
    RULES_WEIGHTS,
)

#: Which feature each weighted term is explained by, for the plain-words list.
TERM_FEATURE: dict[str, str] = {
    "out_of_range_share_7": "out_of_range_share_7",
    "out_of_range_share_30": "out_of_range_share_30",
    "adherence_change_drop": "adherence_change",
    "adherence_low_7": "adherence_7",
    "alerts_7": "alerts_7",
    "critical_alerts_30": "critical_alerts_30",
    "recent_alert": "days_since_alert",
    "missed_visits_30": "missed_visits_30",
    "systolic_slope_30": "systolic_bp_slope_30",
    "glucose_slope_30": "blood_glucose_slope_30",
    "spo2_vs_baseline_drop": "spo2_vs_baseline",
    "low_safety_score": "safety_score",
    "positive_mood_screen": "mood_screen",
    "flagged_document_facts": "flagged_document_facts",
}


def _terms(f: dict[str, float]) -> dict[str, float]:
    safety = f["safety_score"]
    return {
        "out_of_range_share_7": f["out_of_range_share_7"],
        "out_of_range_share_30": f["out_of_range_share_30"],
        "adherence_change_drop": max(0.0, -f["adherence_change"]),
        "adherence_low_7": max(0.0, RULES_ADHERENCE_TARGET - f["adherence_7"]),
        "alerts_7": f["alerts_7"],
        "critical_alerts_30": f["critical_alerts_30"],
        "recent_alert": 1.0 if f["days_since_alert"] <= RULES_RECENT_ALERT_DAYS else 0.0,
        "missed_visits_30": f["missed_visits_30"],
        "systolic_slope_30": max(0.0, f["systolic_bp_slope_30"]),
        "glucose_slope_30": max(0.0, f["blood_glucose_slope_30"]),
        "spo2_vs_baseline_drop": max(0.0, -f["spo2_vs_baseline"]),
        "low_safety_score": 1.0 if 0 <= safety < RULES_LOW_SAFETY_SCORE else 0.0,
        "positive_mood_screen": 1.0 if f["mood_screen"] >= RULES_POSITIVE_MOOD_TOTAL else 0.0,
        "flagged_document_facts": min(f["flagged_document_facts"], 5.0),
    }


def score(features: dict[str, float]) -> tuple[float, dict[str, float]]:
    """Probability and per-feature contributions (log-odds, positive = riskier)."""
    contributions: dict[str, float] = {}
    total = RULES_INTERCEPT
    for term, value in _terms(features).items():
        part = RULES_WEIGHTS[term] * value
        total += part
        feature = TERM_FEATURE[term]
        contributions[feature] = contributions.get(feature, 0.0) + part
    return 1.0 / (1.0 + math.exp(-total)), contributions
