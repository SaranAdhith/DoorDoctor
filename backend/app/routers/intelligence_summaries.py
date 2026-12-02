"""The nurse brief and the admin clinical summary (Phase 12, Stage 3).

Both are new routes; the existing `/visits/{id}/brief` ("Before you knock") and
the family summary are untouched. The nurse brief is read through the same
`authorize_visit` as the visit itself, so a nurse sees it only for their own
visits; families never see either.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from ..core.dependencies import AdminUser, CurrentUser, DbSession, authorize_patient, authorize_visit
from ..core.exceptions import ForbiddenError
from ..core.intelligence import SUMMARY_DEFAULT_WINDOW
from ..intelligence.summaries import admin_summary, nurse_brief
from ..models import UserRole

router = APIRouter(tags=["summaries"])


@router.get("/visits/{visit_id}/ai-brief", response_model=dict, summary="Pre-visit brief (nurse, admin)")
def ai_brief(visit_id: int, db: DbSession, current_user: CurrentUser) -> dict[str, Any]:
    if current_user.role == UserRole.FAMILY:
        raise ForbiddenError("The visit brief is for the care team.")
    visit = authorize_visit(db, current_user, visit_id)
    return nurse_brief.build(db, visit)


@router.get(
    "/patients/{patient_id}/clinical-summary",
    response_model=dict,
    summary="Clinical summary of one patient (admin)",
)
def clinical_summary(
    patient_id: int,
    db: DbSession,
    current_user: AdminUser,
    window: str = Query(default=SUMMARY_DEFAULT_WINDOW),
) -> dict[str, Any]:
    patient = authorize_patient(db, current_user, patient_id)
    return admin_summary.build(db, patient, window=window)
