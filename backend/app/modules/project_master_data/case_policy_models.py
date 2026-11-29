"""Dormant, tenant-scoped V1 policy metadata."""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class ProjectCasePolicy(Base):
    __tablename__ = "project_case_policy"
    __table_args__ = (
        PrimaryKeyConstraint("organization_id", "project_id", name="pk_rt_case_policy"),
        ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_case_policy_project",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "mode = 'V1' AND epoch = 0 AND row_version = 1 AND current_journal_epoch IS NULL",
            name="ck_rt_case_policy_dormant",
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
