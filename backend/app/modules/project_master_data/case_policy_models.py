"""Tenant-scoped policy and append-only cutover admission and journal."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CHAR,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ProjectCasePolicy(Base):
    __tablename__ = "project_case_policy"
    __table_args__ = (
        PrimaryKeyConstraint("organization_id", "project_id", name="pk_rt_case_policy"),
        UniqueConstraint("organization_id", "project_id", "epoch", name="uq_rt_policy_scope_epoch"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_case_policy_project", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "current_journal_epoch"],
            ["project_case_policy_journal.organization_id", "project_case_policy_journal.project_id", "project_case_policy_journal.epoch"],
            name="fk_rt_policy_current_journal", deferrable=True, initially="DEFERRED", use_alter=True,
        ),
        CheckConstraint(
            "(mode = 'V1' AND epoch = 0 AND row_version = 1 AND current_journal_epoch IS NULL) "
            "OR (mode = 'V2_ACTIVE' AND epoch = 1 AND row_version = 2 AND current_journal_epoch "
            "IS NOT NULL AND current_journal_epoch = 1)",
            name="ck_rt_case_policy_initial_transition",
        ),
        {"comment": "Owned by Alembic revision a1252d0f0001: dormant V1 metadata"},
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    current_journal_epoch: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProjectCaseCutoverAdmission(Base):
    __tablename__ = "project_case_cutover_admissions"
    __table_args__ = (
        PrimaryKeyConstraint("organization_id", "project_id", "id", name="pk_rt_admission"),
        UniqueConstraint(
            "organization_id", "project_id", "id", "actor_user_id", "session_id", "auth_session_id", "auth_incarnation_sha256", "expected_policy_row_version", "expected_project_row_version", "preview_sha256",
            name="uq_rt_admission_invocation",
        ),
        CheckConstraint(
            "cohort_kind = 'SYNTHETIC_NO_QUOTE' AND expected_policy_row_version = 1 AND "
            "expected_project_row_version > 0",
            name="ck_rt_admission_initial",
        ),
        CheckConstraint(
            "auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_admission_auth_incarnation_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "preview_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_admission_preview_sha256",
        ).ddl_if(dialect="postgresql"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_admission_project", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_rt_admission_actor", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["project_id", "actor_user_id", "session_id"],
            ["workbench_sessions.project_id", "workbench_sessions.user_id", "workbench_sessions.id"],
            name="fk_rt_admission_session", ondelete="RESTRICT",
        ),
        {"comment": "Owned by Alembic revision a2252c0f0001: initial synthetic case cutover"},
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    cohort_kind: Mapped[str] = mapped_column(Text, nullable=False)
    actor_user_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    auth_session_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    auth_incarnation_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    expected_policy_row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expected_project_row_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    preview_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ProjectCasePolicyJournal(Base):
    __tablename__ = "project_case_policy_journal"
    __table_args__ = (
        PrimaryKeyConstraint("organization_id", "project_id", "epoch", name="pk_rt_journal"),
        UniqueConstraint(
            "organization_id", "project_id", "epoch", "receipt_id",
            name="uq_rt_journal_epoch_receipt",
        ),
        UniqueConstraint(
            "receipt_id",
            name="uq_rt_journal_receipt",
        ),
        CheckConstraint(
            "epoch = 1 AND from_epoch = 0 AND from_mode = 'V1' AND to_mode = 'V2_ACTIVE' AND "
            "previous_journal_epoch IS NULL AND membership_version > 0 AND adoption_sha256 = "
            "'4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945'",
            name="ck_rt_journal_initial",
        ),
        CheckConstraint(
            "set_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_set_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "line_versions_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_line_versions_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "case_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_case_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "preview_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_preview_sha256",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "adoption_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_adoption_sha256",
        ).ddl_if(dialect="postgresql"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_journal_project", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "seal_id"],
            ["project_asset_review_seals.organization_id", "project_asset_review_seals.project_id", "project_asset_review_seals.id"],
            name="fk_rt_journal_seal", ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "epoch"],
            ["project_case_policy.organization_id", "project_case_policy.project_id", "project_case_policy.epoch"],
            name="fk_rt_journal_policy", deferrable=True, initially="DEFERRED", use_alter=True,
        ),
        ForeignKeyConstraint(
            ["organization_id", "project_id", "receipt_id"],
            ["price_work_command_receipts.organization_id", "price_work_command_receipts.project_id", "price_work_command_receipts.id"],
            name="fk_rt_journal_receipt", deferrable=True, initially="DEFERRED", use_alter=True,
        ),
        {"comment": "Owned by Alembic revision a2252c0f0001: initial synthetic case cutover"},
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    from_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    from_mode: Mapped[str] = mapped_column(Text, nullable=False)
    to_mode: Mapped[str] = mapped_column(Text, nullable=False)
    previous_journal_epoch: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    receipt_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    seal_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    membership_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    set_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    line_versions_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    case_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    preview_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    adoption_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
