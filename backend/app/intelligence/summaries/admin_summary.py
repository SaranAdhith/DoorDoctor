"""The admin's clinical summary of one patient (Stage 3).

The same fact list and grounding as the nurse brief, over a chosen window,
**with unverified document facts included and marked `[unverified]`** — an
admin is the person who verifies them, so they need to see what's pending.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from ...core.exceptions import BadRequestError
from ...core.intelligence import SUMMARY_MAX_BULLETS, SUMMARY_WINDOWS_DAYS
from ...database import now
from ...models import Patient
from . import facts as fact_list
from . import writer


def build(db: Session, patient: Patient, *, window: str) -> dict[str, Any]:
    days = SUMMARY_WINDOWS_DAYS.get(window)
    if days is None:
        raise BadRequestError(f"Window must be one of: {', '.join(SUMMARY_WINDOWS_DAYS)}.")
    facts = fact_list.gather(
        db,
        patient,
        since=now() - timedelta(days=days),
        since_label=f"the last {days} days",
        include_unverified=True,
        last_visit=fact_list.last_completed_visit(db, patient.id),
    )
    bullets, engine = writer.write(
        facts, system=writer.ADMIN_SYSTEM, max_bullets=SUMMARY_MAX_BULLETS, audience="admin"
    )
    body = writer.payload(facts, bullets, engine)
    body.update(patient_id=patient.id, window=window)
    return body
