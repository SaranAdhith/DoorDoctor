"""Deterioration-risk scores (Phase 12, Layer 3).

One row per patient per calculation; history is kept so the admin page can draw
how a patient's risk has moved. `model_version` is stored on every row because
a score from the transparent fallback (`rules-v1`) and one from the trained
model are not the same kind of number, and nobody should have to guess which
they are reading.

`features_json` stores the exact feature vector the score was computed from, so
any row can be re-explained later without re-deriving history that may since
have changed.
"""

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import DateTime, Enum as SAEnum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base, now
from .enums import RiskTier

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .patient import Patient


class RiskScore(Base):
    __tablename__ = "risk_scores"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True, nullable=False)
    calculated_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True, nullable=False)
    horizon_days: Mapped[int] = mapped_column(Integer, nullable=False)
    probability: Mapped[float] = mapped_column(Float, nullable=False)
    tier: Mapped[RiskTier] = mapped_column(
        SAEnum(RiskTier, values_callable=lambda e: [m.value for m in e]), nullable=False
    )
    model_version: Mapped[str] = mapped_column(String(40), nullable=False)
    factors_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    features_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)

    patient: Mapped["Patient"] = relationship()

    @property
    def factors(self) -> list[dict[str, Any]]:
        try:
            return json.loads(self.factors_json or "[]")
        except json.JSONDecodeError:  # pragma: no cover - defensive
            return []

    @property
    def features(self) -> dict[str, float]:
        try:
            return json.loads(self.features_json or "{}")
        except json.JSONDecodeError:  # pragma: no cover - defensive
            return {}
