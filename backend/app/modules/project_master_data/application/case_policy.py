"""Project-scoped case policy for the existing transaction owners."""

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, SessionTransaction

from app.db.mixins import utc_now
from app.modules.project_master_data.case_policy_models import ProjectCasePolicy
from app.modules.project_master_data.models import Project


V1_MUTATION_BLOCKED = "case_policy_v1_mutation_blocked"


def lock_case_project(
    db: Session, *, organization_id: uuid.UUID, project_id: uuid.UUID,
) -> Project | None:
    with db.no_autoflush:
        return db.scalar(
            select(Project)
            .where(Project.organization_id == organization_id, Project.id == project_id)
            .with_for_update(of=Project)
            .execution_options(populate_existing=True)
        )


def allows_v1_case_mutation(db: Session, project: Project) -> bool:
    # Call under the scoped Project row lock in the writer transaction.
    with db.no_autoflush:
        policy = db.execute(
            select(
                ProjectCasePolicy.mode,
                ProjectCasePolicy.epoch,
                ProjectCasePolicy.row_version,
                ProjectCasePolicy.current_journal_epoch,
            ).where(
                ProjectCasePolicy.organization_id == project.organization_id,
                ProjectCasePolicy.project_id == project.id,
            )
        ).one_or_none()
    return policy is None or tuple(policy) == ("V1", 0, 1, None)


def require_v1_case_mutation(db: Session, project: Project) -> None:
    if not allows_v1_case_mutation(db, project):
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": V1_MUTATION_BLOCKED,
                "detail": "Hồ sơ không cho phép thao tác theo chính sách V1.",
            },
        )


@dataclass(frozen=True)
class _HeldCaseProject:
    session: Session
    transaction: SessionTransaction
    project: Project
    organization_id: uuid.UUID
    project_id: uuid.UUID

    def check(self, db: Session) -> None:
        if (
            self.session is not db
            or self.transaction is not db.get_transaction()
            or not self.transaction.is_active
            or db.in_nested_transaction()
            or db.info.get(_HeldCaseProject) is not self
        ):
            raise HTTPException(409, detail="Case Project fence is no longer held")


def _hold_case_project(
    db: Session, *, organization_id: uuid.UUID, project_id: uuid.UUID,
) -> _HeldCaseProject:
    if db.in_nested_transaction() or db.get_bind().dialect.name != "postgresql":
        raise HTTPException(409, detail="Case Project fence requires an owning PostgreSQL transaction")
    if db.connection().get_isolation_level() != "READ COMMITTED" or db.new or db.dirty or db.deleted:
        raise HTTPException(409, detail="Case Project fence requires a clean READ COMMITTED transaction")
    if (prior := db.info.get(_HeldCaseProject)) and prior.transaction is db.get_transaction():
        raise HTTPException(409, detail="Case Project fence is already held")
    project = lock_case_project(db, organization_id=organization_id, project_id=project_id)
    if project is None:
        raise HTTPException(404, detail="Project not found")
    transaction = db.get_transaction()
    assert transaction is not None
    fence = _HeldCaseProject(db, transaction, project, organization_id, project_id)
    db.info[_HeldCaseProject] = fence
    return fence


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
