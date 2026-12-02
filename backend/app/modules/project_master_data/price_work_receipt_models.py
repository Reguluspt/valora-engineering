"""Typed receipt for the initial Project dossier-policy cutover."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class PriceWorkCommandReceipt(Base):
    __tablename__ = "price_work_command_receipts"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_rt_receipt"),
        UniqueConstraint(
            "namespace", "command_id",
            name="uq_rt_receipt_command",
        ),
        UniqueConstraint(
            "organization_id", "project_id", "id",
            name="uq_rt_receipt_scope",
        ),
        UniqueConstraint(
            "organization_id", "project_id", "actor_user_id", "session_id", "id",
            name="uq_rt_receipt_actor_session",
        ),
        UniqueConstraint(
            "organization_id", "project_id", "admission_id",
            name="uq_rt_receipt_admission",
        ),
        UniqueConstraint(
            "audit_id",
            name="uq_rt_receipt_audit",
        ),
        CheckConstraint(
            "namespace = 'dossier-policy-cutover' AND contract_version = "
            "'dossier-policy-cutover-v1' AND operation = 'cutover' AND target_kind = 'Project' "
            "AND target_id = project_id AND invocation_epoch = 0 AND "
            "expected_policy_row_version = 1 AND expected_project_row_version > 0 AND "
            "outcome_version = 1 AND outcome_policy_mode = 'V2_ACTIVE' AND outcome_epoch = 1 "
            "AND outcome_policy_row_version = 2 AND outcome_project_row_version = "
            "expected_project_row_version + 1",
            name="ck_rt_receipt_initial",
        ),
        CheckConstraint(
            "auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_receipt_auth_incarnation_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "preview_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_receipt_preview_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "request_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_receipt_request_sha256",
        ).ddl_if(dialect="postgresql"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_receipt_project", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_rt_receipt_actor", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "actor_user_id", "session_id"],
            ["workbench_sessions.project_id", "workbench_sessions.user_id", "workbench_sessions.id"],
            name="fk_rt_receipt_session", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "admission_id", "actor_user_id", "session_id", "auth_session_id", "auth_incarnation_sha256", "expected_policy_row_version", "expected_project_row_version", "preview_sha256"],
            ["project_case_cutover_admissions.organization_id", "project_case_cutover_admissions.project_id", "project_case_cutover_admissions.id", "project_case_cutover_admissions.actor_user_id", "project_case_cutover_admissions.session_id", "project_case_cutover_admissions.auth_session_id", "project_case_cutover_admissions.auth_incarnation_sha256", "project_case_cutover_admissions.expected_policy_row_version", "project_case_cutover_admissions.expected_project_row_version", "project_case_cutover_admissions.preview_sha256"],
            name="fk_rt_receipt_admission", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id", "project_id", "audit_id"],
            ["audit_events.organization_id", "audit_events.actor_user_id", "audit_events.entity_id", "audit_events.id"],
            name="fk_rt_receipt_audit", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "outcome_epoch", "id"],
            ["project_case_policy_journal.organization_id", "project_case_policy_journal.project_id", "project_case_policy_journal.epoch", "project_case_policy_journal.receipt_id"],
            name="fk_rt_receipt_journal", deferrable=True, initially="DEFERRED", use_alter=True,
        ),
        Index(
            "ix_rt_receipt_actor_command",
            "organization_id", "project_id", "actor_user_id", "namespace", "command_id",
        ),
        {"comment": "Owned by Alembic revision a2252c0f0001: initial synthetic case cutover"},
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    namespace: Mapped[str] = mapped_column(Text, nullable=False)
    command_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    contract_version: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    target_kind: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    invocation_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    admission_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    auth_session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    auth_incarnation_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    expected_policy_row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expected_project_row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    preview_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    request_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    outcome_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    outcome_policy_mode: Mapped[str] = mapped_column(Text, nullable=False)
    outcome_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    outcome_policy_row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    outcome_project_row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    audit_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
