"""Scoped, append-only facts for admitted NCCQ cases and historical reuse."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, CHAR, CheckConstraint, DateTime, ForeignKeyConstraint
from sqlalchemy import Index, JSON, Numeric, PrimaryKeyConstraint, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base_class import Base


SCOPE = ("organization_id", "project_id")
UTC = DateTime(timezone=True)
BINDING = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
ADMISSIONS = "project_nccq_admissions"
RESULTS = "nccq_historical_results"
VERSIONS = "nccq_historical_reuse_versions"
HISTORY_RECEIPTS = "nccq_history_command_receipts"
HANDOFFS = "project_nccq_reuse_handoffs"
HANDOFF_ITEMS = "project_nccq_reuse_handoff_items"


class NccqScope:
    organization_id: Mapped[UUID]
    project_id: Mapped[UUID]


def fk(name, local, table, remote, **options):
    return ForeignKeyConstraint(local, tuple(f"{table}.{column}" for column in remote),
                                name=f"rt_b2_fk_{name}", ondelete="RESTRICT", **options)


def scoped_fk(name, field, table, remote="id", **options):
    return fk(name, (*SCOPE, field), table, (*SCOPE, remote), **options)


def checks(prefix, **expressions):
    return tuple(CheckConstraint(expression, name=f"rt_b2_ck_{prefix}_{name}")
                 for name, expression in expressions.items())


def pg_checks(prefix, **expressions):
    return tuple(check.ddl_if(dialect="postgresql") for check in checks(prefix, **expressions))


def digests(prefix, *fields):
    return pg_checks(prefix, **{field: f"{field} ~ '^[0-9a-f]{{64}}$'" for field in fields})


def receipt_scope(prefix):
    return (
        fk(f"{prefix}_project", SCOPE, "projects", ("organization_id", "id")),
        fk(f"{prefix}_actor", ("organization_id", "actor_user_id"), "users", ("organization_id", "id")),
        fk(f"{prefix}_session", ("project_id", "actor_user_id", "session_id"),
           "workbench_sessions", ("project_id", "user_id", "id")),
        fk(f"{prefix}_audit", ("organization_id", "actor_user_id", "audit_entity_id", "audit_id"),
           "audit_events", ("organization_id", "actor_user_id", "entity_id", "id"),
           deferrable=True, initially="DEFERRED"),
    )


def identity_fks(prefix):
    return (
        scoped_fk(f"{prefix}_observation", "observation_id", "raw_asset_observations"),
        fk(f"{prefix}_decision", ("organization_id", "identity_decision_id"),
           "asset_identity_decisions", ("organization_id", "id")),
        fk(f"{prefix}_canonical", ("canonical_asset_id",), "canonical_assets", ("id",)),
        fk(f"{prefix}_variant", ("variant_id",), "asset_variants", ("id",)),
        fk(f"{prefix}_spec", ("technical_spec_version_id",), "technical_specification_versions", ("id",)),
    )


class NccqAdmission(NccqScope, Base):
    __tablename__ = ADMISSIONS

    id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(Text)
    epoch: Mapped[int | None] = mapped_column(BigInteger)
    cutover_receipt_id: Mapped[UUID | None]
    terms_version: Mapped[int] = mapped_column(BigInteger)
    comparison_terms: Mapped[dict] = mapped_column(BINDING)
    terms_sha256: Mapped[str] = mapped_column(CHAR(64))
    admitted_by_user_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, name="rt_b2_pk_admission"),
        UniqueConstraint("id", name="rt_b2_uq_admission_id"),
        UniqueConstraint(*SCOPE, "id", name="rt_b2_uq_admission_scope"),
        fk("admission_project", SCOPE, "projects", ("organization_id", "id")),
        fk("admission_actor", ("organization_id", "admitted_by_user_id"), "users", ("organization_id", "id")),
        fk("admission_b1", (*SCOPE, "epoch"), "project_supplier_group_admissions", (*SCOPE, "epoch")),
        fk("admission_journal", (*SCOPE, "epoch", "cutover_receipt_id"),
           "project_case_policy_journal", (*SCOPE, "epoch", "receipt_id")),
        *checks("admission", kind="(kind = 'TARGET_B2' AND epoch IS NOT NULL AND epoch = 1 "
                "AND cutover_receipt_id IS NOT NULL) OR "
                "(kind = 'HISTORY_V1' AND epoch IS NULL AND cutover_receipt_id IS NULL)", version="terms_version = 1"),
        *pg_checks("admission", terms="jsonb_typeof(comparison_terms) = 'object'"),
        *digests("admission", "terms_sha256"),
    )


class NccqHistoricalResult(NccqScope, Base):
    __tablename__ = RESULTS

    id: Mapped[UUID]
    admission_id: Mapped[UUID]
    origin_line_id: Mapped[UUID]
    observation_id: Mapped[UUID]
    identity_decision_id: Mapped[UUID]
    canonical_asset_id: Mapped[UUID]
    variant_id: Mapped[UUID | None]
    technical_spec_version_id: Mapped[UUID | None]
    bundle_id: Mapped[UUID]
    alignment_id: Mapped[UUID]
    excel_row_id: Mapped[UUID]
    final_result_row_id: Mapped[UUID]
    report_source_id: Mapped[UUID]
    origin_price_confirmation_id: Mapped[UUID]
    origin_seal_id: Mapped[UUID]
    accepted_p: Mapped[Decimal] = mapped_column(Numeric)
    currency_id: Mapped[UUID]
    result_date: Mapped[date]
    identity_sha256: Mapped[str] = mapped_column(CHAR(64))
    spec_sha256: Mapped[str] = mapped_column(CHAR(64))
    source_sha256: Mapped[str] = mapped_column(CHAR(64))
    source_binding: Mapped[dict] = mapped_column(BINDING)
    receipt_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "id", name="rt_b2_pk_history_result"),
        UniqueConstraint(*SCOPE, "bundle_id", "final_result_row_id", name="rt_b2_uq_result_report"),
        UniqueConstraint(*SCOPE, "bundle_id", "origin_line_id", name="rt_b2_uq_result_line"),
        UniqueConstraint(*SCOPE, "id", "receipt_id", name="rt_b2_uq_result_reciprocal"),
        UniqueConstraint(*SCOPE, "receipt_id", name="rt_b2_uq_result_receipt"),
        scoped_fk("result_admission", "admission_id", ADMISSIONS),
        fk("result_line", ("project_id", "origin_line_id"), "project_asset_lines", ("project_id", "id")),
        *identity_fks("result"),
        fk("result_bundle", ("organization_id", "bundle_id"), "dossier_bundles", ("organization_id", "id")),
        fk("result_alignment", ("alignment_id",), "dossier_row_alignments", ("id",)),
        fk("result_excel_row", ("organization_id", "bundle_id", "excel_row_id"),
           "dossier_extracted_rows", ("organization_id", "dossier_bundle_id", "id")),
        fk("result_report_row", ("organization_id", "bundle_id", "final_result_row_id"),
           "dossier_extracted_rows", ("organization_id", "dossier_bundle_id", "id")),
        fk("result_report_source", ("organization_id", "bundle_id", "report_source_id"),
           "dossier_source_files", ("organization_id", "dossier_bundle_id", "id")),
        scoped_fk("result_confirmation", "origin_price_confirmation_id", "project_price_evidence_confirmations"),
        scoped_fk("result_seal", "origin_seal_id", "project_asset_review_seals"),
        fk("result_currency", ("currency_id",), "currencies", ("id",)),
        scoped_fk("result_receipt", "receipt_id", HISTORY_RECEIPTS, deferrable=True, initially="DEFERRED"),
        *pg_checks("result", amount="accepted_p > 0 AND accepted_p <= 9999999999999.99 AND scale(accepted_p) <= 2",
                   binding="jsonb_typeof(source_binding) = 'object'"),
        *digests("result", "identity_sha256", "spec_sha256", "source_sha256"),
    )


class NccqHistoricalVersion(NccqScope, Base):
    __tablename__ = VERSIONS

    id: Mapped[UUID]
    result_id: Mapped[UUID]
    knowledge_version_id: Mapped[UUID]
    supplier_id: Mapped[UUID]
    quote_revision_id: Mapped[UUID]
    quote_confirmation_id: Mapped[UUID]
    quote_item_id: Mapped[UUID]
    source_revision_id: Mapped[UUID]
    storage_binding_id: Mapped[UUID]
    stream_sha256: Mapped[str] = mapped_column(CHAR(64))
    version_no: Mapped[int] = mapped_column(BigInteger)
    predecessor_origin_project_id: Mapped[UUID | None]
    predecessor_id: Mapped[UUID | None]
    actual_unit_price: Mapped[Decimal] = mapped_column(Numeric)
    currency_id: Mapped[UUID]
    identity_sha256: Mapped[str] = mapped_column(CHAR(64))
    spec_sha256: Mapped[str] = mapped_column(CHAR(64))
    terms_sha256: Mapped[str] = mapped_column(CHAR(64))
    material_binding: Mapped[dict] = mapped_column(BINDING)
    material_sha256: Mapped[str] = mapped_column(CHAR(64))
    receipt_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "id", name="rt_b2_pk_history_version"),
        UniqueConstraint("knowledge_version_id", name="rt_b2_uq_version_registry"),
        UniqueConstraint("organization_id", "stream_sha256", "version_no", name="rt_b2_uq_version_number"),
        UniqueConstraint("organization_id", "stream_sha256", "predecessor_id", name="rt_b2_uq_version_successor"),
        UniqueConstraint(*SCOPE, "id", "supplier_id", name="rt_b2_uq_version_issuer"),
        UniqueConstraint("organization_id", "stream_sha256", "project_id", "id", name="rt_b2_uq_version_stream"),
        UniqueConstraint(*SCOPE, "result_id", "quote_confirmation_id", "quote_item_id", "terms_sha256",
                         name="rt_b2_uq_version_inputs"),
        UniqueConstraint(*SCOPE, "id", "receipt_id", name="rt_b2_uq_version_reciprocal"),
        UniqueConstraint(*SCOPE, "receipt_id", name="rt_b2_uq_version_receipt"),
        scoped_fk("version_result", "result_id", RESULTS),
        fk("version_registry", ("knowledge_version_id",), "knowledge_versions", ("id",)),
        fk("version_supplier", ("organization_id", "supplier_id"), "suppliers", ("organization_id", "id")),
        scoped_fk("version_quote_revision", "quote_revision_id", "supplier_quote_facts"),
        scoped_fk("version_quote_confirmation", "quote_confirmation_id", "supplier_quote_facts"),
        fk("version_item", ("quote_item_id",), "supplier_quote_items", ("id",)),
        fk("version_source", ("source_revision_id",), "document_revisions", ("id",)),
        fk("version_binding", ("storage_binding_id",), "storage_object_bindings", ("id",)),
        fk("version_currency", ("currency_id",), "currencies", ("id",)),
        fk("version_predecessor", ("organization_id", "stream_sha256", "predecessor_origin_project_id", "predecessor_id"),
           VERSIONS, ("organization_id", "stream_sha256", "project_id", "id")),
        scoped_fk("version_receipt", "receipt_id", HISTORY_RECEIPTS, deferrable=True, initially="DEFERRED"),
        *checks("version", shape="(version_no = 1 AND predecessor_id IS NULL AND predecessor_origin_project_id IS NULL) OR "
                "(version_no > 1 AND predecessor_id IS NOT NULL AND predecessor_origin_project_id IS NOT NULL "
                "AND (predecessor_origin_project_id <> project_id OR predecessor_id <> id))"),
        *pg_checks("version", amount="actual_unit_price > 0 AND actual_unit_price <= 999999999999999999.99999999 "
                   "AND scale(actual_unit_price) <= 8", binding="jsonb_typeof(material_binding) = 'object'"),
        *digests("version", "stream_sha256", "identity_sha256", "spec_sha256", "terms_sha256", "material_sha256"),
    )


class NccqHistoryReceipt(NccqScope, Base):
    __tablename__ = HISTORY_RECEIPTS

    id: Mapped[UUID]
    namespace: Mapped[str] = mapped_column(Text)
    command_id: Mapped[UUID]
    contract_version: Mapped[str] = mapped_column(Text)
    operation: Mapped[str] = mapped_column(Text)
    actor_user_id: Mapped[UUID]
    session_id: Mapped[UUID]
    auth_incarnation_sha256: Mapped[str] = mapped_column(CHAR(64))
    expected_event_id: Mapped[UUID | None]
    result_id: Mapped[UUID | None]
    reuse_version_id: Mapped[UUID | None]
    observation_id: Mapped[UUID | None]
    superseded_origin_project_id: Mapped[UUID | None]
    superseded_version_id: Mapped[UUID | None]
    knowledge_lineage_ids: Mapped[list] = mapped_column(BINDING)
    audit_id: Mapped[UUID]
    audit_entity_id: Mapped[UUID]
    request_sha256: Mapped[str] = mapped_column(CHAR(64))
    invocation_binding: Mapped[dict] = mapped_column(BINDING)
    outcome_binding: Mapped[dict] = mapped_column(BINDING)
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "id", name="rt_b2_pk_history_receipt"),
        UniqueConstraint("namespace", "command_id", name="rt_b2_uq_history_command"),
        UniqueConstraint("audit_id", name="rt_b2_uq_history_audit"),
        UniqueConstraint(*SCOPE, "actor_user_id", "session_id", "id", name="rt_b2_uq_history_actor_session"),
        Index("rt_b2_ix_history_command", *SCOPE, "actor_user_id", "namespace", "command_id"),
        Index("rt_b2_ix_history_lifecycle", *SCOPE, "reuse_version_id", "created_at", "id"),
        *receipt_scope("history_receipt"),
        scoped_fk("history_expected_event", "expected_event_id", HISTORY_RECEIPTS),
        scoped_fk("history_result", "result_id", RESULTS, use_alter=True, deferrable=True, initially="DEFERRED"),
        scoped_fk("history_version", "reuse_version_id", VERSIONS, use_alter=True, deferrable=True, initially="DEFERRED"),
        scoped_fk("history_observation", "observation_id", "raw_asset_observations"),
        fk("history_superseded", ("organization_id", "superseded_origin_project_id", "superseded_version_id"),
           VERSIONS, SCOPE + ("id",), use_alter=True),
        *checks("history_receipt", contract="namespace = 'nccq-history' AND contract_version = 'nccq-history-v1' "
                "AND audit_entity_id = project_id", operation="(operation = 'capture_observation' AND observation_id IS NOT NULL "
                "AND result_id IS NULL AND reuse_version_id IS NULL AND expected_event_id IS NULL) OR "
                "(operation = 'accept_result' AND result_id IS NOT NULL AND observation_id IS NULL "
                "AND reuse_version_id IS NULL AND expected_event_id IS NULL) OR "
                "(operation = 'propose_version' AND reuse_version_id IS NOT NULL AND result_id IS NULL "
                "AND observation_id IS NULL AND expected_event_id IS NULL) OR "
                "(operation IN ('review_approve','review_reject','activate','withdraw') AND reuse_version_id IS NOT NULL "
                "AND expected_event_id IS NOT NULL AND expected_event_id <> id AND result_id IS NULL AND observation_id IS NULL)",
                supersession="(superseded_origin_project_id IS NULL AND superseded_version_id IS NULL) OR "
                "(operation = 'activate' AND superseded_origin_project_id IS NOT NULL AND superseded_version_id IS NOT NULL)"),
        *pg_checks("history_receipt", bindings="jsonb_typeof(invocation_binding) = 'object' AND jsonb_typeof(outcome_binding) = 'object'",
                   lineage="CASE WHEN jsonb_typeof(knowledge_lineage_ids) = 'array' THEN "
                   "jsonb_array_length(knowledge_lineage_ids) = CASE WHEN operation IN ('capture_observation','accept_result') "
                   "THEN 0 WHEN superseded_version_id IS NOT NULL THEN 2 ELSE 1 END ELSE false END"),
        *digests("history_receipt", "auth_incarnation_sha256", "request_sha256"),
    )


class NccqReuseHandoff(NccqScope, Base):
    __tablename__ = HANDOFFS

    confirmation_id: Mapped[UUID]
    line_id: Mapped[UUID]
    lookup_state: Mapped[str] = mapped_column(Text)
    observation_id: Mapped[UUID | None]
    identity_decision_id: Mapped[UUID | None]
    canonical_asset_id: Mapped[UUID | None]
    variant_id: Mapped[UUID | None]
    technical_spec_version_id: Mapped[UUID | None]
    historical_origin_project_id: Mapped[UUID | None]
    historical_result_id: Mapped[UUID | None]
    identity_sha256: Mapped[str] = mapped_column(CHAR(64))
    spec_sha256: Mapped[str] = mapped_column(CHAR(64))
    terms_sha256: Mapped[str] = mapped_column(CHAR(64))
    lookup_binding: Mapped[dict] = mapped_column(BINDING)
    handoff_request_sha256: Mapped[str] = mapped_column(CHAR(64))
    handoff_sha256: Mapped[str] = mapped_column(CHAR(64))
    price_work_receipt_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "confirmation_id", "line_id", name="rt_b2_pk_handoff"),
        fk("handoff_line", (*SCOPE, "confirmation_id", "line_id"),
           "project_price_work_confirmation_lines", (*SCOPE, "confirmation_id", "line_id")),
        fk("handoff_confirm_receipt", (*SCOPE, "confirmation_id", "price_work_receipt_id"),
           "project_price_work_confirmations", (*SCOPE, "id", "receipt_id")),
        *identity_fks("handoff"),
        fk("handoff_origin", ("organization_id", "historical_origin_project_id", "historical_result_id"),
           RESULTS, (*SCOPE, "id")),
        *checks("handoff", lookup="(lookup_state = 'MATCH' AND observation_id IS NOT NULL "
                "AND identity_decision_id IS NOT NULL AND canonical_asset_id IS NOT NULL "
                "AND historical_origin_project_id IS NOT NULL AND historical_result_id IS NOT NULL) OR "
                "(lookup_state IN ('NEW','NO_MATCH','AMBIGUOUS','MISSING_PROOF') "
                "AND historical_origin_project_id IS NULL AND historical_result_id IS NULL)"),
        *pg_checks("handoff", binding="jsonb_typeof(lookup_binding) = 'object'"),
        *digests("handoff", "identity_sha256", "spec_sha256", "terms_sha256", "handoff_request_sha256", "handoff_sha256"),
    )


class NccqReuseHandoffItem(NccqScope, Base):
    __tablename__ = HANDOFF_ITEMS

    confirmation_id: Mapped[UUID]
    line_id: Mapped[UUID]
    supplier_id: Mapped[UUID]
    origin_project_id: Mapped[UUID]
    reuse_version_id: Mapped[UUID]
    activation_receipt_id: Mapped[UUID]
    material_sha256: Mapped[str] = mapped_column(CHAR(64))
    terms_sha256: Mapped[str] = mapped_column(CHAR(64))

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "confirmation_id", "line_id", "supplier_id", name="rt_b2_pk_handoff_item"),
        fk("item_handoff", (*SCOPE, "confirmation_id", "line_id"), HANDOFFS, (*SCOPE, "confirmation_id", "line_id")),
        fk("item_version", ("organization_id", "origin_project_id", "reuse_version_id", "supplier_id"),
           VERSIONS, (*SCOPE, "id", "supplier_id")),
        fk("item_activation", ("organization_id", "origin_project_id", "activation_receipt_id"),
           HISTORY_RECEIPTS, (*SCOPE, "id")),
        fk("item_supplier", ("organization_id", "supplier_id"), "suppliers", ("organization_id", "id")),
        *digests("item", "material_sha256", "terms_sha256"),
    )


HISTORY_FACTS = (NccqAdmission, NccqHistoricalResult, NccqHistoricalVersion, NccqHistoryReceipt,
                 NccqReuseHandoff, NccqReuseHandoffItem)
