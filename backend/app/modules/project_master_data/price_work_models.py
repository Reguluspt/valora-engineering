"""Immutable owner records for internal RT-A.3 Price Work."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (BigInteger, CHAR, CheckConstraint, Date, DateTime, ForeignKeyConstraint,
                        Index, JSON, Numeric, PrimaryKeyConstraint, Text, UniqueConstraint, Uuid, event)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base_class import Base


class _ProjectScope:
    organization_id: Mapped[UUID] = mapped_column(Uuid)
    project_id: Mapped[UUID] = mapped_column(Uuid)


class PriceWorkBusinessCommandReceipt(_ProjectScope, Base):
    __tablename__ = "price_work_business_command_receipts"
    id: Mapped[UUID] = mapped_column(Uuid)
    namespace: Mapped[str] = mapped_column(Text)
    command_id: Mapped[UUID] = mapped_column(Uuid)
    contract_version: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    invocation_epoch: Mapped[int] = mapped_column(BigInteger)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    auth_session_id: Mapped[UUID] = mapped_column(Uuid)
    auth_incarnation_sha256: Mapped[str] = mapped_column(CHAR(64))
    expected_policy_row_version: Mapped[int] = mapped_column(BigInteger)
    expected_project_row_version: Mapped[int] = mapped_column(BigInteger)
    request_sha256: Mapped[str] = mapped_column(CHAR(64))
    outcome_version: Mapped[int] = mapped_column(BigInteger)
    outcome_project_row_version: Mapped[int] = mapped_column(BigInteger)
    audit_id: Mapped[UUID] = mapped_column(Uuid)
    audit_entity_id: Mapped[UUID] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    invocation_binding: Mapped[dict] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    outcome_binding: Mapped[dict] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    result_source_revision_id: Mapped[UUID | None] = mapped_column(Uuid)
    result_selection_id: Mapped[UUID | None] = mapped_column(Uuid)
    result_retired_source_revision_id: Mapped[UUID | None] = mapped_column(Uuid)
    result_confirmation_id: Mapped[UUID | None] = mapped_column(Uuid)
    result_withdrawn_confirmation_id: Mapped[UUID | None] = mapped_column(Uuid)
    result_line_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (
        PrimaryKeyConstraint('id', name="rt_a3_pk_receipt"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_receipt_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id'),
            ('users.organization_id', 'users.id'),
            name="rt_a3_fk_receipt_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'actor_user_id', 'session_id'),
            ('workbench_sessions.project_id', 'workbench_sessions.user_id', 'workbench_sessions.id'),
            name="rt_a3_fk_receipt_session", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'invocation_epoch'),
            ('project_case_policy_journal.organization_id', 'project_case_policy_journal.project_id', 'project_case_policy_journal.epoch'),
            name="rt_a3_fk_receipt_epoch", ondelete="RESTRICT"),
        CheckConstraint('invocation_epoch = 1', name='rt_a3_ck_receipt_epoch').ddl_if(dialect="postgresql"),
        UniqueConstraint('namespace', 'command_id', name="rt_a3_uq_receipt_namespace_command"),
        UniqueConstraint('organization_id', 'project_id', 'id', name="rt_a3_uq_receipt_scope"),
        UniqueConstraint('organization_id', 'project_id', 'actor_user_id', 'session_id', 'id', name="rt_a3_uq_receipt_actor_session"),
        UniqueConstraint('audit_id', name="rt_a3_uq_receipt_audit"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id', 'audit_entity_id', 'audit_id'),
            ('audit_events.organization_id', 'audit_events.actor_user_id', 'audit_events.entity_id', 'audit_events.id'),
            name="rt_a3_fk_receipt_audit", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"),
        ForeignKeyConstraint(('project_id', 'result_line_id'),
            ('project_asset_lines.project_id', 'project_asset_lines.id'),
            name="rt_a3_fk_receipt_apply_line", ondelete="RESTRICT"),
        CheckConstraint('expected_policy_row_version = 2 AND expected_project_row_version > 0 AND outcome_version = 1 AND outcome_project_row_version > 0', name='rt_a3_ck_receipt_row_versions').ddl_if(dialect="postgresql"),
        CheckConstraint("num_nonnulls(result_source_revision_id, result_selection_id, result_retired_source_revision_id, result_confirmation_id, result_withdrawn_confirmation_id, result_line_id) = 1 AND ((namespace = 'price-work' AND contract_version = 'price-work-source-v2' AND operation IN ('register', 'correct', 'reuse') AND result_source_revision_id IS NOT NULL AND audit_entity_id = project_id) OR (namespace = 'price-work' AND contract_version = 'price-work-selection-v2' AND operation IN ('select', 'exclude', 'raise_concern', 'resolve_concern') AND result_selection_id IS NOT NULL AND audit_entity_id = project_id) OR (namespace = 'price-work' AND contract_version = 'price-work-source-withdrawal-v2' AND operation IN ('withdraw_source') AND result_retired_source_revision_id IS NOT NULL AND audit_entity_id = project_id) OR (namespace = 'price-work' AND contract_version = 'price-work-confirmation-v2' AND operation IN ('confirm') AND result_confirmation_id IS NOT NULL AND audit_entity_id = project_id) OR (namespace = 'price-work' AND contract_version = 'price-work-confirmation-withdrawal-v2' AND operation IN ('withdraw_confirmation') AND result_withdrawn_confirmation_id IS NOT NULL AND audit_entity_id = project_id) OR (namespace = 'asset-line-apply' AND contract_version = 'asset-line-apply-v2' AND operation IN ('apply') AND result_line_id IS NOT NULL AND audit_entity_id = result_line_id))", name='rt_a3_ck_receipt_operation_result').ddl_if(dialect="postgresql"),
        CheckConstraint("auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_receipt_auth_incarnation_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("request_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_receipt_request_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(invocation_binding) = 'object'", name='rt_a3_ck_receipt_invocation_binding').ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(outcome_binding) = 'object'", name='rt_a3_ck_receipt_outcome_binding').ddl_if(dialect="postgresql"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'result_source_revision_id', 'id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.id', 'project_price_work_source_revisions.receipt_id'),
            name="rt_a3_fk_receipt_source_revision", ondelete="RESTRICT", deferrable=True, initially="DEFERRED", use_alter=True),
        ForeignKeyConstraint(('organization_id', 'project_id', 'result_selection_id', 'id'),
            ('project_price_work_selections.organization_id', 'project_price_work_selections.project_id', 'project_price_work_selections.id', 'project_price_work_selections.receipt_id'),
            name="rt_a3_fk_receipt_selection", ondelete="RESTRICT", deferrable=True, initially="DEFERRED", use_alter=True),
        ForeignKeyConstraint(('organization_id', 'project_id', 'result_retired_source_revision_id', 'id'),
            ('project_price_work_source_retirements.organization_id', 'project_price_work_source_retirements.project_id', 'project_price_work_source_retirements.source_revision_id', 'project_price_work_source_retirements.receipt_id'),
            name="rt_a3_fk_receipt_retired_source_revision", ondelete="RESTRICT", deferrable=True, initially="DEFERRED", use_alter=True),
        ForeignKeyConstraint(('organization_id', 'project_id', 'result_confirmation_id', 'id'),
            ('project_price_work_confirmations.organization_id', 'project_price_work_confirmations.project_id', 'project_price_work_confirmations.id', 'project_price_work_confirmations.receipt_id'),
            name="rt_a3_fk_receipt_confirmation", ondelete="RESTRICT", deferrable=True, initially="DEFERRED", use_alter=True),
        ForeignKeyConstraint(('organization_id', 'project_id', 'result_withdrawn_confirmation_id', 'id'),
            ('project_price_work_confirmation_withdrawals.organization_id', 'project_price_work_confirmation_withdrawals.project_id', 'project_price_work_confirmation_withdrawals.confirmation_id', 'project_price_work_confirmation_withdrawals.receipt_id'),
            name="rt_a3_fk_receipt_withdrawn_confirmation", ondelete="RESTRICT", deferrable=True, initially="DEFERRED", use_alter=True),
        Index("rt_a3_ix_receipt_history", "organization_id", "project_id", "actor_user_id",
              "namespace", "command_id"),
    )


class PriceWorkSourceRevision(_ProjectScope, Base):
    __tablename__ = "project_price_work_source_revisions"
    id: Mapped[UUID] = mapped_column(Uuid)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    receipt_id: Mapped[UUID] = mapped_column(Uuid)
    epoch: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_id: Mapped[UUID] = mapped_column(Uuid)
    source_version: Mapped[int] = mapped_column(BigInteger)
    predecessor_id: Mapped[UUID | None] = mapped_column(Uuid)
    related_observation_id: Mapped[UUID | None] = mapped_column(Uuid)
    category: Mapped[str] = mapped_column(Text)
    origin_kind: Mapped[str] = mapped_column(Text)
    material_binding: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    material_sha256: Mapped[str] = mapped_column(CHAR(64))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_date: Mapped[date | None] = mapped_column(Date)
    unknown_date_reason: Mapped[str | None] = mapped_column(Text)
    origin_project_id: Mapped[UUID | None] = mapped_column(Uuid)
    origin_source_id: Mapped[UUID | None] = mapped_column(Uuid)
    origin_revision_id: Mapped[UUID | None] = mapped_column(Uuid)
    origin_material_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    provenance: Mapped[str] = mapped_column(Text)
    correction_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'id', name="rt_a3_pk_src"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_src_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id'),
            ('users.organization_id', 'users.id'),
            name="rt_a3_fk_src_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'actor_user_id', 'session_id'),
            ('workbench_sessions.project_id', 'workbench_sessions.user_id', 'workbench_sessions.id'),
            name="rt_a3_fk_src_session", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'epoch'),
            ('project_case_policy_journal.organization_id', 'project_case_policy_journal.project_id', 'project_case_policy_journal.epoch'),
            name="rt_a3_fk_src_epoch", ondelete="RESTRICT"),
        CheckConstraint('epoch = 1', name='rt_a3_ck_src_epoch').ddl_if(dialect="postgresql"),
        UniqueConstraint('receipt_id', name="rt_a3_uq_src_receipt"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'actor_user_id', 'session_id', 'receipt_id'),
            ('price_work_business_command_receipts.organization_id', 'price_work_business_command_receipts.project_id', 'price_work_business_command_receipts.actor_user_id', 'price_work_business_command_receipts.session_id', 'price_work_business_command_receipts.id'),
            name="rt_a3_fk_src_receipt", ondelete="RESTRICT"),
        UniqueConstraint('organization_id', 'project_id', 'id', 'receipt_id', name="rt_a3_uq_src_result_reciprocal"),
        UniqueConstraint('organization_id', 'project_id', 'source_id', 'source_version', name="rt_a3_uq_src_version"),
        UniqueConstraint('organization_id', 'project_id', 'source_id', 'id', name="rt_a3_uq_src_stream"),
        UniqueConstraint('organization_id', 'project_id', 'predecessor_id', name="rt_a3_uq_src_predecessor"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'source_id', 'predecessor_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.source_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_src_predecessor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'related_observation_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_src_related", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'origin_project_id', 'origin_source_id', 'origin_revision_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.source_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_src_origin", ondelete="RESTRICT"),
        CheckConstraint("source_version > 0 AND ((source_version = 1) = (predecessor_id IS NULL)) AND predecessor_id IS DISTINCT FROM id AND related_observation_id IS DISTINCT FROM id AND (predecessor_id IS NULL OR coalesce(btrim(correction_reason), '') <> '')", name='rt_a3_ck_src_lineage').ddl_if(dialect="postgresql"),
        CheckConstraint("category IN ('internet_survey','unit_price_explanation') AND provenance IN ('MATCHED','NO_MATCH','ATTENTION')", name='rt_a3_ck_src_category').ddl_if(dialect="postgresql"),
        CheckConstraint("(effective_date IS NOT NULL AND unknown_date_reason IS NULL) OR (effective_date IS NULL AND coalesce(btrim(unknown_date_reason), '') <> '')", name='rt_a3_ck_src_dates').ddl_if(dialect="postgresql"),
        CheckConstraint("(origin_kind = 'LOCAL' AND material_binding IS NOT NULL AND num_nonnulls(origin_project_id,origin_source_id,origin_revision_id,origin_material_sha256) = 0) OR (origin_kind = 'REUSE' AND material_binding IS NULL AND num_nonnulls(origin_project_id,origin_source_id,origin_revision_id,origin_material_sha256) = 4 AND origin_project_id <> project_id AND origin_material_sha256 = material_sha256)", name='rt_a3_ck_src_origin').ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(material_binding) = 'object'", name='rt_a3_ck_src_material_binding').ddl_if(dialect="postgresql"),
        CheckConstraint("material_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_src_material_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("origin_material_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_src_origin_material_sha256').ddl_if(dialect="postgresql"),
    )


class PriceWorkSourceInput(_ProjectScope, Base):
    __tablename__ = "project_price_work_source_inputs"
    source_revision_id: Mapped[UUID] = mapped_column(Uuid)
    input_revision_id: Mapped[UUID] = mapped_column(Uuid)
    coefficient: Mapped[Decimal] = mapped_column(Numeric(26, 8))
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'source_revision_id', 'input_revision_id', name="rt_a3_pk_inp"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_inp_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'source_revision_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_inp_parent", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'input_revision_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_inp_input", ondelete="RESTRICT"),
        CheckConstraint("source_revision_id <> input_revision_id AND coefficient >= 0 AND coefficient NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)", name='rt_a3_ck_inp_coefficient').ddl_if(dialect="postgresql"),
    )


class PriceWorkSelection(_ProjectScope, Base):
    __tablename__ = "project_price_work_selections"
    id: Mapped[UUID] = mapped_column(Uuid)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    receipt_id: Mapped[UUID] = mapped_column(Uuid)
    epoch: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    seal_id: Mapped[UUID] = mapped_column(Uuid)
    line_id: Mapped[UUID] = mapped_column(Uuid)
    source_id: Mapped[UUID] = mapped_column(Uuid)
    source_revision_id: Mapped[UUID] = mapped_column(Uuid)
    selection_version: Mapped[int] = mapped_column(BigInteger)
    predecessor_id: Mapped[UUID | None] = mapped_column(Uuid)
    kind: Mapped[str] = mapped_column(Text)
    resolved_concern_id: Mapped[UUID | None] = mapped_column(Uuid)
    portion_binding: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    portion_sha256: Mapped[str | None] = mapped_column(CHAR(64))
    rationale: Mapped[str] = mapped_column(Text)
    applicability_as_of: Mapped[date | None] = mapped_column(Date)
    line_semantic_sha256: Mapped[str] = mapped_column(CHAR(64))
    selection_sha256: Mapped[str] = mapped_column(CHAR(64))
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'id', name="rt_a3_pk_sel"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_sel_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id'),
            ('users.organization_id', 'users.id'),
            name="rt_a3_fk_sel_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'actor_user_id', 'session_id'),
            ('workbench_sessions.project_id', 'workbench_sessions.user_id', 'workbench_sessions.id'),
            name="rt_a3_fk_sel_session", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'epoch'),
            ('project_case_policy_journal.organization_id', 'project_case_policy_journal.project_id', 'project_case_policy_journal.epoch'),
            name="rt_a3_fk_sel_epoch", ondelete="RESTRICT"),
        CheckConstraint('epoch = 1', name='rt_a3_ck_sel_epoch').ddl_if(dialect="postgresql"),
        UniqueConstraint('receipt_id', name="rt_a3_uq_sel_receipt"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'actor_user_id', 'session_id', 'receipt_id'),
            ('price_work_business_command_receipts.organization_id', 'price_work_business_command_receipts.project_id', 'price_work_business_command_receipts.actor_user_id', 'price_work_business_command_receipts.session_id', 'price_work_business_command_receipts.id'),
            name="rt_a3_fk_sel_receipt", ondelete="RESTRICT"),
        UniqueConstraint('organization_id', 'project_id', 'id', 'receipt_id', name="rt_a3_uq_sel_result_reciprocal"),
        UniqueConstraint('organization_id', 'project_id', 'line_id', 'source_id', 'selection_version', name="rt_a3_uq_sel_version"),
        UniqueConstraint('organization_id', 'project_id', 'line_id', 'source_id', 'id', name="rt_a3_uq_sel_stream"),
        UniqueConstraint('organization_id', 'project_id', 'line_id', 'source_revision_id', 'id', name="rt_a3_uq_sel_pair"),
        UniqueConstraint('organization_id', 'project_id', 'predecessor_id', name="rt_a3_uq_sel_predecessor"),
        UniqueConstraint('organization_id', 'project_id', 'resolved_concern_id', name="rt_a3_uq_sel_resolution"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'seal_id'),
            ('project_asset_review_seals.organization_id', 'project_asset_review_seals.project_id', 'project_asset_review_seals.id'),
            name="rt_a3_fk_sel_seal", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'line_id'),
            ('project_asset_lines.project_id', 'project_asset_lines.id'),
            name="rt_a3_fk_sel_line", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'source_id', 'source_revision_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.source_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_sel_source", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'line_id', 'source_id', 'predecessor_id'),
            ('project_price_work_selections.organization_id', 'project_price_work_selections.project_id', 'project_price_work_selections.line_id', 'project_price_work_selections.source_id', 'project_price_work_selections.id'),
            name="rt_a3_fk_sel_predecessor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'line_id', 'source_id', 'resolved_concern_id'),
            ('project_price_work_selections.organization_id', 'project_price_work_selections.project_id', 'project_price_work_selections.line_id', 'project_price_work_selections.source_id', 'project_price_work_selections.id'),
            name="rt_a3_fk_sel_concern", ondelete="RESTRICT"),
        CheckConstraint("selection_version > 0 AND ((selection_version = 1) = (predecessor_id IS NULL)) AND predecessor_id IS DISTINCT FROM id AND resolved_concern_id IS DISTINCT FROM id AND btrim(rationale) <> ''", name='rt_a3_ck_sel_structure').ddl_if(dialect="postgresql"),
        CheckConstraint("kind IN ('SELECTED','EXCLUDED','CONCERN','RESOLVED') AND ((kind = 'RESOLVED') = (resolved_concern_id IS NOT NULL)) AND ((kind = 'SELECTED' AND portion_binding IS NOT NULL AND portion_sha256 IS NOT NULL) OR (kind <> 'SELECTED' AND portion_binding IS NULL AND portion_sha256 IS NULL))", name='rt_a3_ck_sel_type').ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(portion_binding) = 'object'", name='rt_a3_ck_sel_portion_binding').ddl_if(dialect="postgresql"),
        CheckConstraint("portion_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_sel_portion_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("line_semantic_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_sel_line_semantic_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("selection_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_sel_selection_sha256').ddl_if(dialect="postgresql"),
    )


class PriceWorkSourceRetirement(_ProjectScope, Base):
    __tablename__ = "project_price_work_source_retirements"
    actor_user_id: Mapped[UUID] = mapped_column(Uuid)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    receipt_id: Mapped[UUID] = mapped_column(Uuid)
    epoch: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_revision_id: Mapped[UUID] = mapped_column(Uuid)
    reason: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'source_revision_id', name="rt_a3_pk_ret"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_ret_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id'),
            ('users.organization_id', 'users.id'),
            name="rt_a3_fk_ret_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'actor_user_id', 'session_id'),
            ('workbench_sessions.project_id', 'workbench_sessions.user_id', 'workbench_sessions.id'),
            name="rt_a3_fk_ret_session", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'epoch'),
            ('project_case_policy_journal.organization_id', 'project_case_policy_journal.project_id', 'project_case_policy_journal.epoch'),
            name="rt_a3_fk_ret_epoch", ondelete="RESTRICT"),
        CheckConstraint('epoch = 1', name='rt_a3_ck_ret_epoch').ddl_if(dialect="postgresql"),
        UniqueConstraint('receipt_id', name="rt_a3_uq_ret_receipt"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'actor_user_id', 'session_id', 'receipt_id'),
            ('price_work_business_command_receipts.organization_id', 'price_work_business_command_receipts.project_id', 'price_work_business_command_receipts.actor_user_id', 'price_work_business_command_receipts.session_id', 'price_work_business_command_receipts.id'),
            name="rt_a3_fk_ret_receipt", ondelete="RESTRICT"),
        UniqueConstraint('organization_id', 'project_id', 'source_revision_id', 'receipt_id', name="rt_a3_uq_ret_result_reciprocal"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'source_revision_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_ret_source", ondelete="RESTRICT"),
        CheckConstraint("btrim(reason) <> ''", name='rt_a3_ck_ret_reason').ddl_if(dialect="postgresql"),
    )


class PriceWorkConfirmation(_ProjectScope, Base):
    __tablename__ = "project_price_work_confirmations"
    id: Mapped[UUID] = mapped_column(Uuid)
    actor_user_id: Mapped[UUID] = mapped_column(Uuid)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    receipt_id: Mapped[UUID] = mapped_column(Uuid)
    epoch: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmation_version: Mapped[int] = mapped_column(BigInteger)
    predecessor_id: Mapped[UUID | None] = mapped_column(Uuid)
    seal_id: Mapped[UUID] = mapped_column(Uuid)
    membership_version: Mapped[int] = mapped_column(BigInteger)
    set_sha256: Mapped[str] = mapped_column(CHAR(64))
    a8_confirmation_id: Mapped[UUID] = mapped_column(Uuid)
    semantic_sha256: Mapped[str] = mapped_column(CHAR(64))
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'id', name="rt_a3_pk_con"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_con_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id'),
            ('users.organization_id', 'users.id'),
            name="rt_a3_fk_con_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'actor_user_id', 'session_id'),
            ('workbench_sessions.project_id', 'workbench_sessions.user_id', 'workbench_sessions.id'),
            name="rt_a3_fk_con_session", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'epoch'),
            ('project_case_policy_journal.organization_id', 'project_case_policy_journal.project_id', 'project_case_policy_journal.epoch'),
            name="rt_a3_fk_con_epoch", ondelete="RESTRICT"),
        CheckConstraint('epoch = 1', name='rt_a3_ck_con_epoch').ddl_if(dialect="postgresql"),
        UniqueConstraint('receipt_id', name="rt_a3_uq_con_receipt"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'actor_user_id', 'session_id', 'receipt_id'),
            ('price_work_business_command_receipts.organization_id', 'price_work_business_command_receipts.project_id', 'price_work_business_command_receipts.actor_user_id', 'price_work_business_command_receipts.session_id', 'price_work_business_command_receipts.id'),
            name="rt_a3_fk_con_receipt", ondelete="RESTRICT"),
        UniqueConstraint('organization_id', 'project_id', 'id', 'receipt_id', name="rt_a3_uq_con_result_reciprocal"),
        UniqueConstraint('organization_id', 'project_id', 'confirmation_version', name="rt_a3_uq_con_version"),
        UniqueConstraint('organization_id', 'project_id', 'predecessor_id', name="rt_a3_uq_con_predecessor"),
        CheckConstraint('confirmation_version > 0 AND membership_version > 0 AND ((confirmation_version = 1) = (predecessor_id IS NULL)) AND predecessor_id IS DISTINCT FROM id', name='rt_a3_ck_con_version').ddl_if(dialect="postgresql"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'predecessor_id'),
            ('project_price_work_confirmations.organization_id', 'project_price_work_confirmations.project_id', 'project_price_work_confirmations.id'),
            name="rt_a3_fk_con_predecessor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'seal_id'),
            ('project_asset_review_seals.organization_id', 'project_asset_review_seals.project_id', 'project_asset_review_seals.id'),
            name="rt_a3_fk_con_seal", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'a8_confirmation_id'),
            ('project_asset_workbench_confirmations.organization_id', 'project_asset_workbench_confirmations.project_id', 'project_asset_workbench_confirmations.id'),
            name="rt_a3_fk_con_a8", ondelete="RESTRICT"),
        CheckConstraint("set_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_con_set_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("semantic_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_con_semantic_sha256').ddl_if(dialect="postgresql"),
    )


class PriceWorkConfirmationLine(_ProjectScope, Base):
    __tablename__ = "project_price_work_confirmation_lines"
    confirmation_id: Mapped[UUID] = mapped_column(Uuid)
    line_id: Mapped[UUID] = mapped_column(Uuid)
    generation_id: Mapped[UUID] = mapped_column(Uuid)
    decision_id: Mapped[UUID] = mapped_column(Uuid)
    p: Mapped[Decimal] = mapped_column(Numeric(15, 2))
    currency_id: Mapped[UUID | None] = mapped_column(Uuid)
    official_input_sha256: Mapped[str] = mapped_column(CHAR(64))
    reference_sha256: Mapped[str] = mapped_column(CHAR(64))
    rule_sha256: Mapped[str] = mapped_column(CHAR(64))
    line_semantic_sha256: Mapped[str] = mapped_column(CHAR(64))
    line_row_version: Mapped[int] = mapped_column(BigInteger)
    attestation_binding: Mapped[dict] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'confirmation_id', 'line_id', name="rt_a3_pk_line"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_line_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'confirmation_id'),
            ('project_price_work_confirmations.organization_id', 'project_price_work_confirmations.project_id', 'project_price_work_confirmations.id'),
            name="rt_a3_fk_line_confirmation", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'line_id'),
            ('project_asset_lines.project_id', 'project_asset_lines.id'),
            name="rt_a3_fk_line_line", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'line_id', 'generation_id'),
            ('asset_line_validation_generations.organization_id', 'asset_line_validation_generations.project_id', 'asset_line_validation_generations.line_id', 'asset_line_validation_generations.id'),
            name="rt_a3_fk_line_generation", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'line_id', 'decision_id'),
            ('asset_line_human_decisions.organization_id', 'asset_line_human_decisions.project_id', 'asset_line_human_decisions.line_id', 'asset_line_human_decisions.id'),
            name="rt_a3_fk_line_decision", ondelete="RESTRICT"),
        ForeignKeyConstraint(('currency_id',),
            ('currencies.id',),
            name="rt_a3_fk_line_currency", ondelete="RESTRICT"),
        CheckConstraint("line_row_version > 0 AND p > 0 AND p NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)", name='rt_a3_ck_line_price').ddl_if(dialect="postgresql"),
        CheckConstraint("official_input_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_line_official_input_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("reference_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_line_reference_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("rule_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_line_rule_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("line_semantic_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_line_line_semantic_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("jsonb_typeof(attestation_binding) = 'object'", name='rt_a3_ck_line_attestation_binding').ddl_if(dialect="postgresql"),
    )


class PriceWorkConfirmationPair(_ProjectScope, Base):
    __tablename__ = "project_price_work_confirmation_pairs"
    confirmation_id: Mapped[UUID] = mapped_column(Uuid)
    line_id: Mapped[UUID] = mapped_column(Uuid)
    selection_id: Mapped[UUID] = mapped_column(Uuid)
    source_revision_id: Mapped[UUID] = mapped_column(Uuid)
    selected_material_sha256: Mapped[str] = mapped_column(CHAR(64))
    closure_sha256: Mapped[str] = mapped_column(CHAR(64))
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'confirmation_id', 'line_id', 'selection_id', name="rt_a3_pk_pair"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_pair_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'confirmation_id', 'line_id'),
            ('project_price_work_confirmation_lines.organization_id', 'project_price_work_confirmation_lines.project_id', 'project_price_work_confirmation_lines.confirmation_id', 'project_price_work_confirmation_lines.line_id'),
            name="rt_a3_fk_pair_line", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'line_id', 'source_revision_id', 'selection_id'),
            ('project_price_work_selections.organization_id', 'project_price_work_selections.project_id', 'project_price_work_selections.line_id', 'project_price_work_selections.source_revision_id', 'project_price_work_selections.id'),
            name="rt_a3_fk_pair_selection", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'source_revision_id'),
            ('project_price_work_source_revisions.organization_id', 'project_price_work_source_revisions.project_id', 'project_price_work_source_revisions.id'),
            name="rt_a3_fk_pair_source", ondelete="RESTRICT"),
        CheckConstraint("selected_material_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_pair_selected_material_sha256').ddl_if(dialect="postgresql"),
        CheckConstraint("closure_sha256 ~ '^[0-9a-f]{64}$'", name='rt_a3_ck_pair_closure_sha256').ddl_if(dialect="postgresql"),
    )


class PriceWorkConfirmationWithdrawal(_ProjectScope, Base):
    __tablename__ = "project_price_work_confirmation_withdrawals"
    actor_user_id: Mapped[UUID] = mapped_column(Uuid)
    session_id: Mapped[UUID] = mapped_column(Uuid)
    receipt_id: Mapped[UUID] = mapped_column(Uuid)
    epoch: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmation_id: Mapped[UUID] = mapped_column(Uuid)
    reason: Mapped[str] = mapped_column(Text)
    __table_args__ = (
        PrimaryKeyConstraint('organization_id', 'project_id', 'confirmation_id', name="rt_a3_pk_wd"),
        ForeignKeyConstraint(('organization_id', 'project_id'),
            ('projects.organization_id', 'projects.id'),
            name="rt_a3_fk_wd_project", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'actor_user_id'),
            ('users.organization_id', 'users.id'),
            name="rt_a3_fk_wd_actor", ondelete="RESTRICT"),
        ForeignKeyConstraint(('project_id', 'actor_user_id', 'session_id'),
            ('workbench_sessions.project_id', 'workbench_sessions.user_id', 'workbench_sessions.id'),
            name="rt_a3_fk_wd_session", ondelete="RESTRICT"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'epoch'),
            ('project_case_policy_journal.organization_id', 'project_case_policy_journal.project_id', 'project_case_policy_journal.epoch'),
            name="rt_a3_fk_wd_epoch", ondelete="RESTRICT"),
        CheckConstraint('epoch = 1', name='rt_a3_ck_wd_epoch').ddl_if(dialect="postgresql"),
        UniqueConstraint('receipt_id', name="rt_a3_uq_wd_receipt"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'actor_user_id', 'session_id', 'receipt_id'),
            ('price_work_business_command_receipts.organization_id', 'price_work_business_command_receipts.project_id', 'price_work_business_command_receipts.actor_user_id', 'price_work_business_command_receipts.session_id', 'price_work_business_command_receipts.id'),
            name="rt_a3_fk_wd_receipt", ondelete="RESTRICT"),
        UniqueConstraint('organization_id', 'project_id', 'confirmation_id', 'receipt_id', name="rt_a3_uq_wd_result_reciprocal"),
        ForeignKeyConstraint(('organization_id', 'project_id', 'confirmation_id'),
            ('project_price_work_confirmations.organization_id', 'project_price_work_confirmations.project_id', 'project_price_work_confirmations.id'),
            name="rt_a3_fk_wd_confirmation", ondelete="RESTRICT"),
        CheckConstraint("btrim(reason) <> ''", name='rt_a3_ck_wd_reason').ddl_if(dialect="postgresql"),
    )


def _immutable(_mapper, _connection, _target):
    raise ValueError("Price Work facts are append-only")


for _model in (
    PriceWorkBusinessCommandReceipt,
    PriceWorkSourceRevision,
    PriceWorkSourceInput,
    PriceWorkSelection,
    PriceWorkSourceRetirement,
    PriceWorkConfirmation,
    PriceWorkConfirmationLine,
    PriceWorkConfirmationPair,
    PriceWorkConfirmationWithdrawal,
):
    event.listen(_model, "before_update", _immutable)
    event.listen(_model, "before_delete", _immutable)
