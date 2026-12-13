"""Internal append-only Group/Trio facts for the explicitly admitted cohort."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CHAR, CheckConstraint, DateTime, ForeignKeyConstraint, Index, JSON, PrimaryKeyConstraint
from sqlalchemy import Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base_class import Base


_SCOPE = ("organization_id", "project_id")
_SCOPE_FKS = (
    ("project", _SCOPE, ("projects.organization_id", "projects.id")),
    ("actor", ("organization_id", "actor_user_id"), ("users.organization_id", "users.id")),
    ("session", ("project_id", "actor_user_id", "session_id"),
     ("workbench_sessions.project_id", "workbench_sessions.user_id", "workbench_sessions.id")),
)


def _fk(name, columns, table, remote, **kwargs):
    return ForeignKeyConstraint(columns, tuple(f"{table}.{column}" for column in remote),
                                name=f"rt_b1_fk_{name}", ondelete="RESTRICT", **kwargs)


def _scope_fks(kind):
    return tuple(ForeignKeyConstraint(columns, target, name=f"rt_b1_fk_{kind}_{name}", ondelete="RESTRICT")
                 for name, columns, target in _SCOPE_FKS)


def _digests(kind, *names):
    return tuple(CheckConstraint(f"{name} ~ '^[0-9a-f]{{64}}$'", name=f"rt_b1_ck_{kind}_{name}").ddl_if(dialect="postgresql")
                 for name in names)


class _GroupScope:
    organization_id: Mapped[UUID]
    project_id: Mapped[UUID]


class SupplierGroupAdmission(_GroupScope, Base):
    __tablename__ = "project_supplier_group_admissions"

    epoch: Mapped[int] = mapped_column(BigInteger)
    cutover_receipt_id: Mapped[UUID]
    cohort_kind: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        PrimaryKeyConstraint(*_SCOPE, "epoch", name="rt_b1_pk_admission"),
        _fk("admission_cutover", (*_SCOPE, "epoch", "cutover_receipt_id"),
            "project_case_policy_journal", (*_SCOPE, "epoch", "receipt_id")),
        CheckConstraint("epoch = 1", name="rt_b1_ck_admission_epoch"),
        CheckConstraint("cohort_kind = 'SYNTHETIC_NO_QUOTE_GROUP_TRIO'", name="rt_b1_ck_admission_cohort"),
    )


class SupplierGroupRevision(_GroupScope, Base):
    __tablename__ = "project_supplier_group_revisions"

    id: Mapped[UUID]
    epoch: Mapped[int] = mapped_column(BigInteger)
    revision_no: Mapped[int] = mapped_column(BigInteger)
    predecessor_id: Mapped[UUID | None]
    seal_id: Mapped[UUID]
    membership_version: Mapped[int] = mapped_column(BigInteger)
    set_sha256: Mapped[str] = mapped_column(CHAR(64))
    price_work_confirmation_id: Mapped[UUID]
    price_work_sha256: Mapped[str] = mapped_column(CHAR(64))
    partition_sha256: Mapped[str] = mapped_column(CHAR(64))
    grouping_sha256: Mapped[str] = mapped_column(CHAR(64))
    actor_user_id: Mapped[UUID]
    session_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        PrimaryKeyConstraint(*_SCOPE, "id", name="rt_b1_pk_revision"),
        UniqueConstraint(*_SCOPE, "revision_no", name="rt_b1_uq_revision_number"),
        UniqueConstraint(*_SCOPE, "predecessor_id", name="rt_b1_uq_revision_predecessor"),
        UniqueConstraint("receipt_id", name="rt_b1_uq_revision_receipt"),
        UniqueConstraint(*_SCOPE, "id", "receipt_id", name="rt_b1_uq_revision_result"),
        UniqueConstraint(*_SCOPE, "id", "price_work_confirmation_id", name="rt_b1_uq_revision_confirmation"),
        UniqueConstraint(*_SCOPE, "id", "revision_no", name="rt_b1_uq_revision_cas"),
        *_scope_fks("revision"),
        _fk("revision_admission", (*_SCOPE, "epoch"), "project_supplier_group_admissions", (*_SCOPE, "epoch")),
        _fk("revision_epoch", (*_SCOPE, "epoch"), "project_case_policy_journal", (*_SCOPE, "epoch")),
        _fk("revision_predecessor", (*_SCOPE, "predecessor_id"), __tablename__, (*_SCOPE, "id")),
        _fk("revision_seal", (*_SCOPE, "seal_id"), "project_asset_review_seals", (*_SCOPE, "id")),
        _fk("revision_confirmation", (*_SCOPE, "price_work_confirmation_id"),
            "project_price_work_confirmations", (*_SCOPE, "id")),
        _fk("revision_receipt", (*_SCOPE, "actor_user_id", "session_id", "receipt_id"),
            "supplier_group_command_receipts", (*_SCOPE, "actor_user_id", "session_id", "id")),
        CheckConstraint("epoch = 1 AND revision_no > 0 AND membership_version > 0", name="rt_b1_ck_revision_versions"),
        CheckConstraint("(revision_no = 1) = (predecessor_id IS NULL) AND predecessor_id IS DISTINCT FROM id",
                        name="rt_b1_ck_revision_predecessor"),
        *_digests("revision", "set_sha256", "price_work_sha256", "partition_sha256", "grouping_sha256"),
    )


class SupplierGroupSnapshot(_GroupScope, Base):
    __tablename__ = "project_supplier_group_snapshots"

    revision_id: Mapped[UUID]
    group_id: Mapped[UUID]
    group_ordinal: Mapped[int] = mapped_column(BigInteger)
    group_name: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        PrimaryKeyConstraint(*_SCOPE, "revision_id", "group_id", name="rt_b1_pk_snapshot"),
        UniqueConstraint(*_SCOPE, "revision_id", "group_ordinal", name="rt_b1_uq_snapshot_ordinal"),
        _fk("snapshot_revision", (*_SCOPE, "revision_id"), "project_supplier_group_revisions", (*_SCOPE, "id")),
        CheckConstraint("group_ordinal > 0", name="rt_b1_ck_snapshot_ordinal"),
        CheckConstraint("group_name ~ '[^[:space:]]' AND char_length(group_name) <= 255",
                        name="rt_b1_ck_snapshot_name").ddl_if(dialect="postgresql"),
    )


class SupplierGroupMember(_GroupScope, Base):
    __tablename__ = "project_supplier_group_members"

    revision_id: Mapped[UUID]
    line_id: Mapped[UUID]
    group_id: Mapped[UUID]
    price_work_confirmation_id: Mapped[UUID]
    grouping_input_sha256: Mapped[str] = mapped_column(CHAR(64))

    __table_args__ = (
        PrimaryKeyConstraint(*_SCOPE, "revision_id", "line_id", name="rt_b1_pk_member"),
        _fk("member_snapshot", (*_SCOPE, "revision_id", "group_id"),
            "project_supplier_group_snapshots", (*_SCOPE, "revision_id", "group_id")),
        _fk("member_revision_confirmation", (*_SCOPE, "revision_id", "price_work_confirmation_id"),
            "project_supplier_group_revisions", (*_SCOPE, "id", "price_work_confirmation_id")),
        _fk("member_confirmation_line", (*_SCOPE, "price_work_confirmation_id", "line_id"),
            "project_price_work_confirmation_lines", (*_SCOPE, "confirmation_id", "line_id")),
        _fk("member_project_line", ("project_id", "line_id"), "project_asset_lines", ("project_id", "id")),
        *_digests("member", "grouping_input_sha256"),
    )


class SupplierGroupSlot(_GroupScope, Base):
    __tablename__ = "project_supplier_group_slots"

    revision_id: Mapped[UUID]
    group_id: Mapped[UUID]
    slot_ordinal: Mapped[int] = mapped_column(BigInteger)
    slot_id: Mapped[UUID]
    supplier_id: Mapped[UUID]
    supplier_row_version: Mapped[int] = mapped_column(BigInteger)
    legal_key_sha256: Mapped[str] = mapped_column(CHAR(64))
    issuer_sha256: Mapped[str] = mapped_column(CHAR(64))
    legal_name_snapshot: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        PrimaryKeyConstraint(*_SCOPE, "revision_id", "group_id", "slot_ordinal", name="rt_b1_pk_slot"),
        UniqueConstraint(*_SCOPE, "revision_id", "slot_id", name="rt_b1_uq_slot_identity"),
        UniqueConstraint(*_SCOPE, "revision_id", "group_id", "supplier_id", name="rt_b1_uq_slot_supplier"),
        UniqueConstraint(*_SCOPE, "revision_id", "group_id", "legal_key_sha256", name="rt_b1_uq_slot_legal_key"),
        _fk("slot_snapshot", (*_SCOPE, "revision_id", "group_id"),
            "project_supplier_group_snapshots", (*_SCOPE, "revision_id", "group_id")),
        _fk("slot_supplier", ("organization_id", "supplier_id"), "suppliers", ("organization_id", "id")),
        CheckConstraint("slot_ordinal IN (1, 2, 3)", name="rt_b1_ck_slot_ordinal"),
        CheckConstraint("supplier_row_version > 0", name="rt_b1_ck_slot_version"),
        CheckConstraint("legal_name_snapshot ~ '[^[:space:]]'", name="rt_b1_ck_slot_legal_name").ddl_if(dialect="postgresql"),
        *_digests("slot", "legal_key_sha256", "issuer_sha256"),
    )


class SupplierGroupCommandReceipt(_GroupScope, Base):
    __tablename__ = "supplier_group_command_receipts"

    id: Mapped[UUID]
    namespace: Mapped[str] = mapped_column(Text)
    command_id: Mapped[UUID]
    contract_version: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    invocation_epoch: Mapped[int] = mapped_column(BigInteger)
    actor_user_id: Mapped[UUID]
    session_id: Mapped[UUID]
    auth_session_id: Mapped[UUID]
    auth_incarnation_sha256: Mapped[str] = mapped_column(CHAR(64))
    request_sha256: Mapped[str] = mapped_column(CHAR(64))
    invocation_binding: Mapped[dict] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    expected_policy_row_version: Mapped[int] = mapped_column(BigInteger)
    expected_project_row_version: Mapped[int] = mapped_column(BigInteger)
    expected_group_revision_id: Mapped[UUID | None]
    expected_group_revision_no: Mapped[int] = mapped_column(BigInteger)
    outcome_version: Mapped[int] = mapped_column(BigInteger)
    result_revision_id: Mapped[UUID]
    outcome_binding: Mapped[dict] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    audit_id: Mapped[UUID]
    audit_entity_id: Mapped[UUID]

    __table_args__ = (
        PrimaryKeyConstraint("id", name="rt_b1_pk_receipt"),
        UniqueConstraint("namespace", "command_id", name="rt_b1_uq_receipt_command"),
        UniqueConstraint(*_SCOPE, "id", name="rt_b1_uq_receipt_scope"),
        UniqueConstraint(*_SCOPE, "actor_user_id", "session_id", "id", name="rt_b1_uq_receipt_actor_session"),
        UniqueConstraint("audit_id", name="rt_b1_uq_receipt_audit"),
        Index("rt_b1_ix_receipt_history", *_SCOPE, "actor_user_id", "namespace", "command_id"),
        *_scope_fks("receipt"),
        _fk("receipt_epoch", (*_SCOPE, "invocation_epoch"), "project_case_policy_journal", (*_SCOPE, "epoch")),
        _fk("receipt_expected", (*_SCOPE, "expected_group_revision_id", "expected_group_revision_no"),
            "project_supplier_group_revisions", (*_SCOPE, "id", "revision_no"), use_alter=True),
        _fk("receipt_result", (*_SCOPE, "result_revision_id", "id"),
            "project_supplier_group_revisions", (*_SCOPE, "id", "receipt_id"),
            use_alter=True, deferrable=True, initially="DEFERRED"),
        _fk("receipt_audit", ("organization_id", "actor_user_id", "audit_entity_id", "audit_id"),
            "audit_events", ("organization_id", "actor_user_id", "entity_id", "id"),
            deferrable=True, initially="DEFERRED"),
        CheckConstraint("audit_entity_id = project_id", name="rt_b1_ck_receipt_audit_entity"),
        CheckConstraint("expected_group_revision_no >= 0 AND "
                        "(expected_group_revision_no = 0) = (expected_group_revision_id IS NULL)",
                        name="rt_b1_ck_receipt_group_cas"),
        CheckConstraint("invocation_epoch = 1 AND expected_policy_row_version = 2 AND "
                        "expected_project_row_version > 0 AND outcome_version = 1", name="rt_b1_ck_receipt_versions"),
        CheckConstraint("namespace = 'supplier-group' AND contract_version = 'supplier-group-v2' AND "
                        "operation IN ('set_partition', 'replace_slot')", name="rt_b1_ck_receipt_operation"),
        CheckConstraint("jsonb_typeof(invocation_binding) = 'object' AND jsonb_typeof(outcome_binding) = 'object'",
                        name="rt_b1_ck_receipt_bindings").ddl_if(dialect="postgresql"),
        *_digests("receipt", "auth_incarnation_sha256", "request_sha256"),
    )


GROUP_FACTS = (
    SupplierGroupAdmission, SupplierGroupCommandReceipt, SupplierGroupRevision,
    SupplierGroupSnapshot, SupplierGroupMember, SupplierGroupSlot,
)
