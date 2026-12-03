"""Plain-words reasons for a score: the top few factors pushing it up."""

from __future__ import annotations

from typing import Any

from ...core.intelligence import RISK_FEATURE_WORDS, RISK_TOP_FACTORS

_PERCENT = {"out_of_range_share_7", "out_of_range_share_30", "adherence_7", "adherence_30"}


def _detail(feature: str, value: float) -> str:
    if feature in _PERCENT:
        return f" ({value * 100:.0f}%)"
    if feature == "adherence_change":
        return f" ({value * 100:+.0f} points)"
    if feature in {"days_since_alert", "days_since_visit"}:
        return f" ({value:.0f} days)"
    if "_slope_" in feature:
        return f" ({value:+.2f}/day)"
    if feature.endswith("_vs_baseline"):
        return f" ({value:+.1f})"
    if feature.endswith("_std_30"):
        return f" ({value:.1f})"
    return f" ({value:g})"


def top_factors(contributions: dict[str, float], features: dict[str, float]) -> list[dict[str, Any]]:
    """Only factors that *raise* risk are named: an explanation of why somebody
    is flagged should not list the things that count in their favour."""
    ranked = sorted((item for item in contributions.items() if item[1] > 0), key=lambda i: -i[1])
    out: list[dict[str, Any]] = []
    for feature, weight in ranked[:RISK_TOP_FACTORS]:
        words = RISK_FEATURE_WORDS.get(feature, feature.replace("_", " "))
        out.append(
            {
                "feature": feature,
                "text": words[:1].upper() + words[1:] + _detail(feature, features.get(feature, 0.0)),
                "contribution": round(weight, 3),
            }
        )
    return out
