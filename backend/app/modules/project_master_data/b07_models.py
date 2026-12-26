from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base_class import Base


class ReferenceSet(Base):
    __tablename__ = "b07_reference_set"

    organization_id: Mapped[UUID]
    project_id: Mapped[UUID]
    id: Mapped[UUID] = mapped_column(primary_key=True)
    group_id: Mapped[UUID]
    group_revision: Mapped[UUID]
    slot_id: Mapped[UUID]
    supplier_id: Mapped[UUID]
    document_id: Mapped[UUID]
    returned_revision_id: Mapped[UUID]
    admitted_receipt_id: Mapped[UUID]
    confirm_event_id: Mapped[UUID]
    command_id: Mapped[UUID]
    actor_id: Mapped[UUID]
    session_id: Mapped[UUID]
    request_sha256: Mapped[str]
    sent_sha256: Mapped[str]
    grid_sha256: Mapped[str]
    source_sha256: Mapped[str]
    receipt_sha256: Mapped[str]
    line_count: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReferenceItem(Base):
    __tablename__ = "b07_reference_item"

    organization_id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(primary_key=True)
    set_id: Mapped[UUID] = mapped_column(primary_key=True)
    line_id: Mapped[UUID] = mapped_column(primary_key=True)
    match_sha256: Mapped[str]
    terms_sha256: Mapped[str]
    source_line_sha256: Mapped[str]
    canonical_asset_id: Mapped[UUID | None]
    variant_id: Mapped[UUID | None]
    technical_spec_version_id: Mapped[UUID | None]
    unit: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text)
    unit_price_vnd: Mapped[int] = mapped_column(BigInteger)
