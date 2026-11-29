"""Explicit V1 enrollment by the owning Project creator."""

import uuid

from sqlalchemy.orm import Session

from app.db.mixins import utc_now
from app.modules.project_master_data.case_policy_models import ProjectCasePolicy


def enroll_dormant_case_policy(
    db: Session, *, organization_id: uuid.UUID, project_id: uuid.UUID
) -> None:
    db.add(
        ProjectCasePolicy(
            organization_id=organization_id,
            project_id=project_id,
            mode="V1",
            epoch=0,
            row_version=1,
            current_journal_epoch=None,
            updated_at=utc_now(),
        )
    )
