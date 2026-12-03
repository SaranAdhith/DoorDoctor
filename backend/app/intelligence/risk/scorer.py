"""Scores one feature vector: the trained model if there is one, else the rules.

`lightgbm` is imported inside the loader so the app starts (and the suite
collects) without it; a missing package or a missing/corrupt model file both
degrade to the transparent rules scorer rather than failing.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...config import settings
from ...core.intelligence import (
    RISK_MODEL_CARD_FILENAME,
    RISK_MODEL_FILENAME,
    RISK_MODEL_VERSION,
    RULES_MODEL_VERSION,
)
from . import rules
from .features import FEATURE_NAMES

logger = logging.getLogger("doordoctor.risk")

ARTIFACTS = Path(__file__).resolve().parent / "artifacts"
_cache: dict[str, Any] = {}


@dataclass
class Scored:
    probability: float
    contributions: dict[str, float]
    model_version: str


def model_path() -> Path:
    configured = settings.risk_model_path.strip()
    return Path(configured) if configured else ARTIFACTS / RISK_MODEL_FILENAME


def _load():
    """The booster, or None. Cached per file path and modification time."""
    path = model_path()
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
    except OSError:
        _cache.clear()
        return None
    if _cache.get("stamp") == stamp:
        return _cache.get("model")
    model = None
    try:
        import lightgbm as lgb  # lazy: a heavy import, and optional

        # Loaded from a string with line endings normalised, never from the
        # file path: a Windows checkout with core.autocrlf rewrites this text
        # file to CRLF, and LightGBM's C++ parser then *aborts the process*
        # (a crash, not an exception this `except` could catch).
        text = path.read_bytes().decode("utf-8").replace(chr(13), "")
        model = lgb.Booster(model_str=text)
        if list(model.feature_name()) != list(FEATURE_NAMES):
            logger.warning("Risk model features do not match this build; using the rules scorer")
            model = None
    except Exception as exc:  # noqa: BLE001 - any failure means "no model"
        logger.warning("Could not load risk model (%s); using the rules scorer", type(exc).__name__)
        model = None
    _cache.update(stamp=stamp, model=model)
    return model


def reset() -> None:
    _cache.clear()


def active_version() -> str:
    if not settings.risk_enabled:
        return RULES_MODEL_VERSION
    return RISK_MODEL_VERSION if _load() is not None else RULES_MODEL_VERSION


def score(features: dict[str, float]) -> Scored:
    model = _load()
    if model is None:
        p, contributions = rules.score(features)
        return Scored(p, contributions, RULES_MODEL_VERSION)
    row = [[features[name] for name in FEATURE_NAMES]]
    p = float(model.predict(row)[0])
    contrib = model.predict(row, pred_contrib=True)[0]
    contributions = {name: float(contrib[i]) for i, name in enumerate(FEATURE_NAMES)}
    return Scored(p, contributions, RISK_MODEL_VERSION)


def model_card() -> dict[str, Any]:
    """The committed card describing the trained model, or a note that the
    rules scorer is what is running."""
    card_path = model_path().with_name(RISK_MODEL_CARD_FILENAME)
    active = active_version()
    card: dict[str, Any] = {
        "active_version": active,
        "trained_model_loaded": active == RISK_MODEL_VERSION,
    }
    try:
        card["card"] = json.loads(card_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        card["card"] = None
    return card
