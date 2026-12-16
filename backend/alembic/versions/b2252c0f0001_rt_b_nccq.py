"""Add immutable synthetic NCCQ preparation and historical reuse facts."""

from hashlib import sha256
import json

from alembic import context, op
import sqlalchemy as sa

revision = "b2252c0f0001"
down_revision = "b1252c0f0001"
branch_labels = None
depends_on = None

_OWNERSHIP = "Owned by Alembic revision b2252c0f0001: internal NCCQ preparation"
_TABLES = (
    "project_nccq_admissions",
    "nccq_history_command_receipts",
    "nccq_proposal_command_receipts",
    "nccq_historical_results",
    "project_nccq_proposal_revisions",
    "nccq_historical_reuse_versions",
    "project_nccq_reuse_handoffs",
    "project_nccq_reuse_handoff_items",
    "project_nccq_proposal_cells",
)
_REVERSE_FKS = (
    ("nccq_history_command_receipts", "rt_b2_fk_history_result"),
    ("nccq_history_command_receipts", "rt_b2_fk_history_superseded"),
    ("nccq_history_command_receipts", "rt_b2_fk_history_version"),
    ("nccq_proposal_command_receipts", "rt_b2_fk_proposal_created_revision"),
    ("nccq_proposal_command_receipts", "rt_b2_fk_proposal_expected_revision"),
    ("nccq_proposal_command_receipts", "rt_b2_fk_proposal_result_revision"),
)

# Frozen definitions from PostgreSQL 16.
_FINGERPRINTS = {
    "nccq_historical_results": "970bfb79850f7f3b439129e6cd3c9a81ab3a9b0c9714d37987ba746beb2d63bc",
    "nccq_historical_reuse_versions": "54f5c1a50e65bae65460aeeaae4f8dafdee3684256d4ada06b2d5a7b76bdfe44",
    "nccq_history_command_receipts": "975eec083b2edd99be287aacc9626a518eb853d2f1536cd4c1c61d6a2cdddef2",
    "nccq_proposal_command_receipts": "0c680180e254c47a32997fdbf51c2d79da6e859d30d73606540bf41c602583b6",
    "project_nccq_admissions": "6633019b0fd48b86773419ef4df3a467e1f1a24f3835694875097bc78e8ecd99",
    "project_nccq_proposal_cells": "c683c8d12f3993bf5cfbf58b6e0fa69f3ea64dca384951e25748aba088291dde",
    "project_nccq_proposal_revisions": "618d55acbde3a1acf11bf02652bdd754e4ee7314bd27538e7e3d7179b48f565d",
    "project_nccq_reuse_handoff_items": "9be4a3fd6d50af7c3fccc3ad6a64a056b958e3dd106b6ff0cb18e8d87f849a1f",
    "project_nccq_reuse_handoffs": "a9347346a1198438aa34aa4708caec2936076a976c423523a12c953738cd5b35",
}

_DDL = (
    """
    CREATE TABLE public.project_nccq_admissions (
        id UUID NOT NULL,
        kind TEXT NOT NULL,
        epoch BIGINT,
        cutover_receipt_id UUID,
        terms_version BIGINT NOT NULL,
        comparison_terms JSONB NOT NULL,
        terms_sha256 CHAR(64) NOT NULL,
        admitted_by_user_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_admission PRIMARY KEY (organization_id, project_id),
        CONSTRAINT rt_b2_uq_admission_id UNIQUE (id),
        CONSTRAINT rt_b2_uq_admission_scope UNIQUE (organization_id, project_id, id),
        CONSTRAINT rt_b2_fk_admission_project FOREIGN KEY(organization_id, project_id) REFERENCES public.projects (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_admission_actor FOREIGN KEY(organization_id, admitted_by_user_id) REFERENCES public.users (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_admission_b1 FOREIGN KEY(organization_id, project_id, epoch) REFERENCES public.project_supplier_group_admissions (organization_id, project_id, epoch) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_admission_journal FOREIGN KEY(organization_id, project_id, epoch, cutover_receipt_id) REFERENCES public.project_case_policy_journal (organization_id, project_id, epoch, receipt_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_admission_kind CHECK ((kind = 'TARGET_B2' AND epoch IS NOT NULL AND epoch = 1 AND cutover_receipt_id IS NOT NULL) OR (kind = 'HISTORY_V1' AND epoch IS NULL AND cutover_receipt_id IS NULL)),
        CONSTRAINT rt_b2_ck_admission_version CHECK (terms_version = 1),
        CONSTRAINT rt_b2_ck_admission_terms CHECK (jsonb_typeof(comparison_terms) = 'object'),
        CONSTRAINT rt_b2_ck_admission_terms_sha256 CHECK (terms_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.nccq_history_command_receipts (
        id UUID NOT NULL,
        namespace TEXT NOT NULL,
        command_id UUID NOT NULL,
        contract_version TEXT NOT NULL,
        operation TEXT NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        auth_incarnation_sha256 CHAR(64) NOT NULL,
        expected_event_id UUID,
        result_id UUID,
        reuse_version_id UUID,
        observation_id UUID,
        superseded_origin_project_id UUID,
        superseded_version_id UUID,
        knowledge_lineage_ids JSONB NOT NULL,
        audit_id UUID NOT NULL,
        audit_entity_id UUID NOT NULL,
        request_sha256 CHAR(64) NOT NULL,
        invocation_binding JSONB NOT NULL,
        outcome_binding JSONB NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_history_receipt PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_b2_uq_history_command UNIQUE (namespace, command_id),
        CONSTRAINT rt_b2_uq_history_audit UNIQUE (audit_id),
        CONSTRAINT rt_b2_uq_history_actor_session UNIQUE (organization_id, project_id, actor_user_id, session_id, id),
        CONSTRAINT rt_b2_fk_history_receipt_project FOREIGN KEY(organization_id, project_id) REFERENCES public.projects (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_history_receipt_actor FOREIGN KEY(organization_id, actor_user_id) REFERENCES public.users (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_history_receipt_session FOREIGN KEY(project_id, actor_user_id, session_id) REFERENCES public.workbench_sessions (project_id, user_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_history_receipt_audit FOREIGN KEY(organization_id, actor_user_id, audit_entity_id, audit_id) REFERENCES public.audit_events (organization_id, actor_user_id, entity_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
        CONSTRAINT rt_b2_fk_history_expected_event FOREIGN KEY(organization_id, project_id, expected_event_id) REFERENCES public.nccq_history_command_receipts (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_history_observation FOREIGN KEY(organization_id, project_id, observation_id) REFERENCES public.raw_asset_observations (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_history_receipt_contract CHECK (namespace = 'nccq-history' AND contract_version = 'nccq-history-v1' AND audit_entity_id = project_id),
        CONSTRAINT rt_b2_ck_history_receipt_operation CHECK ((operation = 'capture_observation' AND observation_id IS NOT NULL AND result_id IS NULL AND reuse_version_id IS NULL AND expected_event_id IS NULL) OR (operation = 'accept_result' AND result_id IS NOT NULL AND observation_id IS NULL AND reuse_version_id IS NULL AND expected_event_id IS NULL) OR (operation = 'propose_version' AND reuse_version_id IS NOT NULL AND result_id IS NULL AND observation_id IS NULL AND expected_event_id IS NULL) OR (operation IN ('review_approve','review_reject','activate','withdraw') AND reuse_version_id IS NOT NULL AND expected_event_id IS NOT NULL AND expected_event_id <> id AND result_id IS NULL AND observation_id IS NULL)),
        CONSTRAINT rt_b2_ck_history_receipt_supersession CHECK ((superseded_origin_project_id IS NULL AND superseded_version_id IS NULL) OR (operation = 'activate' AND superseded_origin_project_id IS NOT NULL AND superseded_version_id IS NOT NULL)),
        CONSTRAINT rt_b2_ck_history_receipt_bindings CHECK (jsonb_typeof(invocation_binding) = 'object' AND jsonb_typeof(outcome_binding) = 'object'),
        CONSTRAINT rt_b2_ck_history_receipt_lineage CHECK (CASE WHEN jsonb_typeof(knowledge_lineage_ids) = 'array' THEN jsonb_array_length(knowledge_lineage_ids) = CASE WHEN operation IN ('capture_observation','accept_result') THEN 0 WHEN superseded_version_id IS NOT NULL THEN 2 ELSE 1 END ELSE false END),
        CONSTRAINT rt_b2_ck_history_receipt_auth_incarnation_sha256 CHECK (auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_history_receipt_request_sha256 CHECK (request_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE INDEX rt_b2_ix_history_command ON public.nccq_history_command_receipts (organization_id, project_id, actor_user_id, namespace, command_id)
    """,
    """
    CREATE INDEX rt_b2_ix_history_lifecycle ON public.nccq_history_command_receipts (organization_id, project_id, reuse_version_id, created_at, id)
    """,
    """
    CREATE TABLE public.nccq_proposal_command_receipts (
        id UUID NOT NULL,
        namespace TEXT NOT NULL,
        command_id UUID NOT NULL,
        operation TEXT NOT NULL,
        contract_version TEXT NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        auth_incarnation_sha256 CHAR(64) NOT NULL,
        epoch BIGINT NOT NULL,
        expected_revision_id UUID,
        expected_revision_no BIGINT NOT NULL,
        result_revision_id UUID,
        created_revision_id UUID,
        outcome_kind TEXT NOT NULL,
        audit_id UUID NOT NULL,
        audit_entity_id UUID NOT NULL,
        request_sha256 CHAR(64) NOT NULL,
        invocation_binding JSONB NOT NULL,
        outcome_binding JSONB NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_proposal_receipt PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_b2_uq_proposal_command UNIQUE (namespace, command_id),
        CONSTRAINT rt_b2_uq_proposal_actor_session UNIQUE (organization_id, project_id, actor_user_id, session_id, id),
        CONSTRAINT rt_b2_uq_proposal_audit UNIQUE (audit_id),
        CONSTRAINT rt_b2_fk_proposal_receipt_project FOREIGN KEY(organization_id, project_id) REFERENCES public.projects (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_receipt_actor FOREIGN KEY(organization_id, actor_user_id) REFERENCES public.users (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_receipt_session FOREIGN KEY(project_id, actor_user_id, session_id) REFERENCES public.workbench_sessions (project_id, user_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_receipt_audit FOREIGN KEY(organization_id, actor_user_id, audit_entity_id, audit_id) REFERENCES public.audit_events (organization_id, actor_user_id, entity_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
        CONSTRAINT rt_b2_fk_proposal_receipt_epoch FOREIGN KEY(organization_id, project_id, epoch) REFERENCES public.project_case_policy_journal (organization_id, project_id, epoch) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_proposal_receipt_contract CHECK (namespace = 'nccq-proposal' AND contract_version = 'nccq-proposal-v1' AND operation IN ('patch','fill','refresh') AND epoch = 1 AND audit_entity_id = project_id),
        CONSTRAINT rt_b2_ck_proposal_receipt_cas CHECK (expected_revision_no >= 0 AND (expected_revision_no = 0) = (expected_revision_id IS NULL)),
        CONSTRAINT rt_b2_ck_proposal_receipt_outcome CHECK ((outcome_kind = 'CHANGE' AND created_revision_id IS NOT NULL AND result_revision_id = created_revision_id AND result_revision_id IS NOT NULL AND result_revision_id IS DISTINCT FROM expected_revision_id) OR (outcome_kind = 'NOOP' AND created_revision_id IS NULL AND result_revision_id IS NOT DISTINCT FROM expected_revision_id)),
        CONSTRAINT rt_b2_ck_proposal_receipt_bindings CHECK (jsonb_typeof(invocation_binding) = 'object' AND jsonb_typeof(outcome_binding) = 'object'),
        CONSTRAINT rt_b2_ck_proposal_receipt_auth_incarnation_sha256 CHECK (auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_proposal_receipt_request_sha256 CHECK (request_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE INDEX rt_b2_ix_proposal_command ON public.nccq_proposal_command_receipts (organization_id, project_id, actor_user_id, namespace, command_id)
    """,
    """
    CREATE TABLE public.nccq_historical_results (
        id UUID NOT NULL,
        admission_id UUID NOT NULL,
        origin_line_id UUID NOT NULL,
        observation_id UUID NOT NULL,
        identity_decision_id UUID NOT NULL,
        canonical_asset_id UUID NOT NULL,
        variant_id UUID,
        technical_spec_version_id UUID,
        bundle_id UUID NOT NULL,
        alignment_id UUID NOT NULL,
        excel_row_id UUID NOT NULL,
        final_result_row_id UUID NOT NULL,
        report_source_id UUID NOT NULL,
        origin_price_confirmation_id UUID NOT NULL,
        origin_seal_id UUID NOT NULL,
        accepted_p NUMERIC NOT NULL,
        currency_id UUID NOT NULL,
        result_date DATE NOT NULL,
        identity_sha256 CHAR(64) NOT NULL,
        spec_sha256 CHAR(64) NOT NULL,
        source_sha256 CHAR(64) NOT NULL,
        source_binding JSONB NOT NULL,
        receipt_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_history_result PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_b2_uq_result_report UNIQUE (organization_id, project_id, bundle_id, final_result_row_id),
        CONSTRAINT rt_b2_uq_result_line UNIQUE (organization_id, project_id, bundle_id, origin_line_id),
        CONSTRAINT rt_b2_uq_result_reciprocal UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_b2_uq_result_receipt UNIQUE (organization_id, project_id, receipt_id),
        CONSTRAINT rt_b2_fk_result_admission FOREIGN KEY(organization_id, project_id, admission_id) REFERENCES public.project_nccq_admissions (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_line FOREIGN KEY(project_id, origin_line_id) REFERENCES public.project_asset_lines (project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_observation FOREIGN KEY(organization_id, project_id, observation_id) REFERENCES public.raw_asset_observations (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_decision FOREIGN KEY(organization_id, identity_decision_id) REFERENCES public.asset_identity_decisions (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_canonical FOREIGN KEY(canonical_asset_id) REFERENCES public.canonical_assets (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_variant FOREIGN KEY(variant_id) REFERENCES public.asset_variants (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_spec FOREIGN KEY(technical_spec_version_id) REFERENCES public.technical_specification_versions (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_bundle FOREIGN KEY(organization_id, bundle_id) REFERENCES public.dossier_bundles (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_alignment FOREIGN KEY(alignment_id) REFERENCES public.dossier_row_alignments (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_excel_row FOREIGN KEY(organization_id, bundle_id, excel_row_id) REFERENCES public.dossier_extracted_rows (organization_id, dossier_bundle_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_report_row FOREIGN KEY(organization_id, bundle_id, final_result_row_id) REFERENCES public.dossier_extracted_rows (organization_id, dossier_bundle_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_report_source FOREIGN KEY(organization_id, bundle_id, report_source_id) REFERENCES public.dossier_source_files (organization_id, dossier_bundle_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_confirmation FOREIGN KEY(organization_id, project_id, origin_price_confirmation_id) REFERENCES public.project_price_evidence_confirmations (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_seal FOREIGN KEY(organization_id, project_id, origin_seal_id) REFERENCES public.project_asset_review_seals (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_currency FOREIGN KEY(currency_id) REFERENCES public.currencies (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_result_receipt FOREIGN KEY(organization_id, project_id, receipt_id) REFERENCES public.nccq_history_command_receipts (organization_id, project_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
        CONSTRAINT rt_b2_ck_result_amount CHECK (accepted_p > 0 AND accepted_p <= 9999999999999.99 AND scale(accepted_p) <= 2),
        CONSTRAINT rt_b2_ck_result_binding CHECK (jsonb_typeof(source_binding) = 'object'),
        CONSTRAINT rt_b2_ck_result_identity_sha256 CHECK (identity_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_result_spec_sha256 CHECK (spec_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_result_source_sha256 CHECK (source_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_nccq_proposal_revisions (
        id UUID NOT NULL,
        revision_no BIGINT NOT NULL,
        predecessor_id UUID,
        predecessor_no BIGINT,
        epoch BIGINT NOT NULL,
        group_revision_id UUID NOT NULL,
        current_confirmation_id UUID NOT NULL,
        policy_version BIGINT NOT NULL,
        snapshot_sha256 CHAR(64) NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_proposal_revision PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_b2_uq_proposal_number UNIQUE (organization_id, project_id, revision_no),
        CONSTRAINT rt_b2_uq_proposal_successor UNIQUE (organization_id, project_id, predecessor_id),
        CONSTRAINT rt_b2_uq_proposal_cas UNIQUE (organization_id, project_id, id, revision_no),
        CONSTRAINT rt_b2_uq_proposal_basis UNIQUE (organization_id, project_id, id, group_revision_id, current_confirmation_id),
        CONSTRAINT rt_b2_uq_proposal_receipt UNIQUE (organization_id, project_id, receipt_id),
        CONSTRAINT rt_b2_uq_proposal_reciprocal UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_b2_fk_proposal_project FOREIGN KEY(organization_id, project_id) REFERENCES public.projects (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_actor FOREIGN KEY(organization_id, actor_user_id) REFERENCES public.users (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_session FOREIGN KEY(project_id, actor_user_id, session_id) REFERENCES public.workbench_sessions (project_id, user_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_admission FOREIGN KEY(organization_id, project_id) REFERENCES public.project_nccq_admissions (organization_id, project_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_epoch FOREIGN KEY(organization_id, project_id, epoch) REFERENCES public.project_case_policy_journal (organization_id, project_id, epoch) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_group_revision FOREIGN KEY(organization_id, project_id, group_revision_id) REFERENCES public.project_supplier_group_revisions (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_confirmation FOREIGN KEY(organization_id, project_id, current_confirmation_id) REFERENCES public.project_price_work_confirmations (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_predecessor FOREIGN KEY(organization_id, project_id, predecessor_id, predecessor_no) REFERENCES public.project_nccq_proposal_revisions (organization_id, project_id, id, revision_no) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_proposal_created_by_receipt FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id) REFERENCES public.nccq_proposal_command_receipts (organization_id, project_id, actor_user_id, session_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_proposal_versions CHECK (epoch = 1 AND policy_version = 1),
        CONSTRAINT rt_b2_ck_proposal_predecessor CHECK ((revision_no = 1 AND predecessor_id IS NULL AND predecessor_no IS NULL) OR (revision_no > 1 AND predecessor_id IS NOT NULL AND predecessor_id <> id AND predecessor_no IS NOT NULL AND predecessor_no = revision_no - 1)),
        CONSTRAINT rt_b2_ck_proposal_snapshot_sha256 CHECK (snapshot_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.nccq_historical_reuse_versions (
        id UUID NOT NULL,
        result_id UUID NOT NULL,
        knowledge_version_id UUID NOT NULL,
        supplier_id UUID NOT NULL,
        quote_revision_id UUID NOT NULL,
        quote_confirmation_id UUID NOT NULL,
        quote_item_id UUID NOT NULL,
        source_revision_id UUID NOT NULL,
        storage_binding_id UUID NOT NULL,
        stream_sha256 CHAR(64) NOT NULL,
        version_no BIGINT NOT NULL,
        predecessor_origin_project_id UUID,
        predecessor_id UUID,
        actual_unit_price NUMERIC NOT NULL,
        currency_id UUID NOT NULL,
        identity_sha256 CHAR(64) NOT NULL,
        spec_sha256 CHAR(64) NOT NULL,
        terms_sha256 CHAR(64) NOT NULL,
        material_binding JSONB NOT NULL,
        material_sha256 CHAR(64) NOT NULL,
        receipt_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_history_version PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_b2_uq_version_registry UNIQUE (knowledge_version_id),
        CONSTRAINT rt_b2_uq_version_number UNIQUE (organization_id, stream_sha256, version_no),
        CONSTRAINT rt_b2_uq_version_successor UNIQUE (organization_id, stream_sha256, predecessor_id),
        CONSTRAINT rt_b2_uq_version_issuer UNIQUE (organization_id, project_id, id, supplier_id),
        CONSTRAINT rt_b2_uq_version_stream UNIQUE (organization_id, stream_sha256, project_id, id),
        CONSTRAINT rt_b2_uq_version_inputs UNIQUE (organization_id, project_id, result_id, quote_confirmation_id, quote_item_id, terms_sha256),
        CONSTRAINT rt_b2_uq_version_reciprocal UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_b2_uq_version_receipt UNIQUE (organization_id, project_id, receipt_id),
        CONSTRAINT rt_b2_fk_version_result FOREIGN KEY(organization_id, project_id, result_id) REFERENCES public.nccq_historical_results (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_registry FOREIGN KEY(knowledge_version_id) REFERENCES public.knowledge_versions (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_supplier FOREIGN KEY(organization_id, supplier_id) REFERENCES public.suppliers (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_quote_revision FOREIGN KEY(organization_id, project_id, quote_revision_id) REFERENCES public.supplier_quote_facts (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_quote_confirmation FOREIGN KEY(organization_id, project_id, quote_confirmation_id) REFERENCES public.supplier_quote_facts (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_item FOREIGN KEY(quote_item_id) REFERENCES public.supplier_quote_items (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_source FOREIGN KEY(source_revision_id) REFERENCES public.document_revisions (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_binding FOREIGN KEY(storage_binding_id) REFERENCES public.storage_object_bindings (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_currency FOREIGN KEY(currency_id) REFERENCES public.currencies (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_predecessor FOREIGN KEY(organization_id, stream_sha256, predecessor_origin_project_id, predecessor_id) REFERENCES public.nccq_historical_reuse_versions (organization_id, stream_sha256, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_version_receipt FOREIGN KEY(organization_id, project_id, receipt_id) REFERENCES public.nccq_history_command_receipts (organization_id, project_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
        CONSTRAINT rt_b2_ck_version_shape CHECK ((version_no = 1 AND predecessor_id IS NULL AND predecessor_origin_project_id IS NULL) OR (version_no > 1 AND predecessor_id IS NOT NULL AND predecessor_origin_project_id IS NOT NULL AND (predecessor_origin_project_id <> project_id OR predecessor_id <> id))),
        CONSTRAINT rt_b2_ck_version_amount CHECK (actual_unit_price > 0 AND actual_unit_price <= 999999999999999999.99999999 AND scale(actual_unit_price) <= 8),
        CONSTRAINT rt_b2_ck_version_binding CHECK (jsonb_typeof(material_binding) = 'object'),
        CONSTRAINT rt_b2_ck_version_stream_sha256 CHECK (stream_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_version_identity_sha256 CHECK (identity_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_version_spec_sha256 CHECK (spec_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_version_terms_sha256 CHECK (terms_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_version_material_sha256 CHECK (material_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_nccq_reuse_handoffs (
        confirmation_id UUID NOT NULL,
        line_id UUID NOT NULL,
        lookup_state TEXT NOT NULL,
        observation_id UUID,
        identity_decision_id UUID,
        canonical_asset_id UUID,
        variant_id UUID,
        technical_spec_version_id UUID,
        historical_origin_project_id UUID,
        historical_result_id UUID,
        identity_sha256 CHAR(64) NOT NULL,
        spec_sha256 CHAR(64) NOT NULL,
        terms_sha256 CHAR(64) NOT NULL,
        lookup_binding JSONB NOT NULL,
        handoff_request_sha256 CHAR(64) NOT NULL,
        handoff_sha256 CHAR(64) NOT NULL,
        price_work_receipt_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_handoff PRIMARY KEY (organization_id, project_id, confirmation_id, line_id),
        CONSTRAINT rt_b2_fk_handoff_line FOREIGN KEY(organization_id, project_id, confirmation_id, line_id) REFERENCES public.project_price_work_confirmation_lines (organization_id, project_id, confirmation_id, line_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_confirm_receipt FOREIGN KEY(organization_id, project_id, confirmation_id, price_work_receipt_id) REFERENCES public.project_price_work_confirmations (organization_id, project_id, id, receipt_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_observation FOREIGN KEY(organization_id, project_id, observation_id) REFERENCES public.raw_asset_observations (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_decision FOREIGN KEY(organization_id, identity_decision_id) REFERENCES public.asset_identity_decisions (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_canonical FOREIGN KEY(canonical_asset_id) REFERENCES public.canonical_assets (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_variant FOREIGN KEY(variant_id) REFERENCES public.asset_variants (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_spec FOREIGN KEY(technical_spec_version_id) REFERENCES public.technical_specification_versions (id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_handoff_origin FOREIGN KEY(organization_id, historical_origin_project_id, historical_result_id) REFERENCES public.nccq_historical_results (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_handoff_lookup CHECK ((lookup_state = 'MATCH' AND observation_id IS NOT NULL AND identity_decision_id IS NOT NULL AND canonical_asset_id IS NOT NULL AND historical_origin_project_id IS NOT NULL AND historical_result_id IS NOT NULL) OR (lookup_state IN ('NEW','NO_MATCH','AMBIGUOUS','MISSING_PROOF') AND historical_origin_project_id IS NULL AND historical_result_id IS NULL)),
        CONSTRAINT rt_b2_ck_handoff_binding CHECK (jsonb_typeof(lookup_binding) = 'object'),
        CONSTRAINT rt_b2_ck_handoff_identity_sha256 CHECK (identity_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_handoff_spec_sha256 CHECK (spec_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_handoff_terms_sha256 CHECK (terms_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_handoff_handoff_request_sha256 CHECK (handoff_request_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_handoff_handoff_sha256 CHECK (handoff_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_nccq_reuse_handoff_items (
        confirmation_id UUID NOT NULL,
        line_id UUID NOT NULL,
        supplier_id UUID NOT NULL,
        origin_project_id UUID NOT NULL,
        reuse_version_id UUID NOT NULL,
        activation_receipt_id UUID NOT NULL,
        material_sha256 CHAR(64) NOT NULL,
        terms_sha256 CHAR(64) NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_handoff_item PRIMARY KEY (organization_id, project_id, confirmation_id, line_id, supplier_id),
        CONSTRAINT rt_b2_fk_item_handoff FOREIGN KEY(organization_id, project_id, confirmation_id, line_id) REFERENCES public.project_nccq_reuse_handoffs (organization_id, project_id, confirmation_id, line_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_item_version FOREIGN KEY(organization_id, origin_project_id, reuse_version_id, supplier_id) REFERENCES public.nccq_historical_reuse_versions (organization_id, project_id, id, supplier_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_item_activation FOREIGN KEY(organization_id, origin_project_id, activation_receipt_id) REFERENCES public.nccq_history_command_receipts (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_item_supplier FOREIGN KEY(organization_id, supplier_id) REFERENCES public.suppliers (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_item_material_sha256 CHECK (material_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_item_terms_sha256 CHECK (terms_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_nccq_proposal_cells (
        revision_id UUID NOT NULL,
        line_id UUID NOT NULL,
        slot_id UUID NOT NULL,
        group_revision_id UUID NOT NULL,
        current_confirmation_id UUID NOT NULL,
        group_id UUID NOT NULL,
        supplier_id UUID NOT NULL,
        state TEXT NOT NULL,
        amount_vnd NUMERIC,
        material_sha256 CHAR(64) NOT NULL,
        price_sha256 CHAR(64) NOT NULL,
        terms_sha256 CHAR(64) NOT NULL,
        history_supplier_id UUID,
        provenance JSONB NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b2_pk_proposal_cell PRIMARY KEY (organization_id, project_id, revision_id, line_id, slot_id),
        CONSTRAINT rt_b2_fk_cell_parent FOREIGN KEY(organization_id, project_id, revision_id, group_revision_id, current_confirmation_id) REFERENCES public.project_nccq_proposal_revisions (organization_id, project_id, id, group_revision_id, current_confirmation_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_cell_group FOREIGN KEY(organization_id, project_id, group_revision_id, group_id) REFERENCES public.project_supplier_group_snapshots (organization_id, project_id, revision_id, group_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_cell_member FOREIGN KEY(organization_id, project_id, group_revision_id, line_id) REFERENCES public.project_supplier_group_members (organization_id, project_id, revision_id, line_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_cell_slot FOREIGN KEY(organization_id, project_id, group_revision_id, slot_id) REFERENCES public.project_supplier_group_slots (organization_id, project_id, revision_id, slot_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_cell_supplier FOREIGN KEY(organization_id, supplier_id) REFERENCES public.suppliers (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_cell_confirmation_line FOREIGN KEY(organization_id, project_id, current_confirmation_id, line_id) REFERENCES public.project_price_work_confirmation_lines (organization_id, project_id, confirmation_id, line_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_fk_cell_history FOREIGN KEY(organization_id, project_id, current_confirmation_id, line_id, history_supplier_id) REFERENCES public.project_nccq_reuse_handoff_items (organization_id, project_id, confirmation_id, line_id, supplier_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b2_ck_cell_amount_state CHECK ((state IN ('EMPTY','CLEARED') AND amount_vnd IS NULL) OR (state IN ('AUTO','HISTORY','MANUAL') AND amount_vnd IS NOT NULL)),
        CONSTRAINT rt_b2_ck_cell_history CHECK ((state = 'HISTORY' AND history_supplier_id IS NOT NULL AND history_supplier_id = supplier_id) OR (state <> 'HISTORY' AND history_supplier_id IS NULL)),
        CONSTRAINT rt_b2_ck_cell_amount_range CHECK (amount_vnd BETWEEN 1 AND 999999999999999999 AND scale(amount_vnd) = 0),
        CONSTRAINT rt_b2_ck_cell_provenance CHECK (jsonb_typeof(provenance) = 'object'),
        CONSTRAINT rt_b2_ck_cell_material_sha256 CHECK (material_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_cell_price_sha256 CHECK (price_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b2_ck_cell_terms_sha256 CHECK (terms_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE INDEX rt_b2_ix_proposal_cell_group ON public.project_nccq_proposal_cells (organization_id, project_id, revision_id, group_id, slot_id, line_id)
    """,
    """
    ALTER TABLE public.nccq_history_command_receipts ADD CONSTRAINT rt_b2_fk_history_result FOREIGN KEY(organization_id, project_id, result_id) REFERENCES public.nccq_historical_results (organization_id, project_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE public.nccq_history_command_receipts ADD CONSTRAINT rt_b2_fk_history_superseded FOREIGN KEY(organization_id, superseded_origin_project_id, superseded_version_id) REFERENCES public.nccq_historical_reuse_versions (organization_id, project_id, id) ON DELETE RESTRICT
    """,
    """
    ALTER TABLE public.nccq_history_command_receipts ADD CONSTRAINT rt_b2_fk_history_version FOREIGN KEY(organization_id, project_id, reuse_version_id) REFERENCES public.nccq_historical_reuse_versions (organization_id, project_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE public.nccq_proposal_command_receipts ADD CONSTRAINT rt_b2_fk_proposal_created_revision FOREIGN KEY(organization_id, project_id, created_revision_id, id) REFERENCES public.project_nccq_proposal_revisions (organization_id, project_id, id, receipt_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE public.nccq_proposal_command_receipts ADD CONSTRAINT rt_b2_fk_proposal_expected_revision FOREIGN KEY(organization_id, project_id, expected_revision_id, expected_revision_no) REFERENCES public.project_nccq_proposal_revisions (organization_id, project_id, id, revision_no) ON DELETE RESTRICT
    """,
    """
    ALTER TABLE public.nccq_proposal_command_receipts ADD CONSTRAINT rt_b2_fk_proposal_result_revision FOREIGN KEY(organization_id, project_id, result_revision_id) REFERENCES public.project_nccq_proposal_revisions (organization_id, project_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
    """,
)

_CATALOG_OBJECTS = """
    WITH tables AS (
        SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relname IN :tables
    ), columns AS (
        SELECT a.* FROM pg_attribute a JOIN tables t ON t.oid = a.attrelid WHERE a.attnum > 0
    ), constraints AS (
        SELECT c.* FROM pg_constraint c JOIN tables t ON t.oid = c.conrelid
    ), indexes AS (
        SELECT i.* FROM pg_index i JOIN tables t ON t.oid = i.indrelid
    )
"""

_DEFINITIONS = _CATALOG_OBJECTS + """
    SELECT t.relname::text, 'table' AS kind, t.relname::text AS name,
           jsonb_build_array(t.relkind, t.relpersistence, am.amname, t.relispartition,
                            t.relrowsecurity, t.relforcerowsecurity, t.relreplident, t.reloptions,
                            t.reltablespace <> 0,
                            t.relowner = (SELECT relowner FROM pg_class
                                          WHERE oid = 'public.knowledge_versions'::regclass),
                            obj_description(t.oid, 'pg_class')) AS definition
    FROM tables t LEFT JOIN pg_am am ON am.oid = t.relam
    UNION ALL
    SELECT t.relname::text, 'column', a.attname::text,
           jsonb_build_array(a.attnum, format_type(a.atttypid, a.atttypmod), a.attnotnull, a.atthasdef,
                            a.attidentity, a.attgenerated, a.attisdropped, a.attinhcount,
                            a.attcollation::regcollation::text)
    FROM columns a JOIN tables t ON t.oid = a.attrelid
    UNION ALL
    SELECT t.relname::text, 'constraint', c.conname::text,
           jsonb_build_array(pg_get_constraintdef(c.oid), c.contype, c.convalidated,
                            c.condeferrable, c.condeferred, c.conislocal, c.coninhcount, c.connoinherit,
                            (SELECT jsonb_agg(jsonb_build_array(g.tgrelid::regclass::text,
                                        g.tgfoid::regproc::text, g.tgtype, g.tgenabled, g.tgisinternal,
                                        g.tgdeferrable, g.tginitdeferred)
                                        ORDER BY g.tgtype, g.tgfoid, g.tgrelid::regclass::text)
                             FROM pg_trigger g WHERE g.tgconstraint = c.oid))
    FROM constraints c JOIN tables t ON t.oid = c.conrelid
    UNION ALL
    SELECT t.relname::text, 'index', c.relname::text,
           jsonb_build_array(pg_get_indexdef(i.indexrelid), c.reloptions, c.reltablespace <> 0,
                            i.indisunique, i.indisprimary, i.indisexclusion, i.indimmediate,
                            i.indisvalid, i.indisready, i.indislive, i.indisclustered, i.indisreplident,
                            i.indnullsnotdistinct)
    FROM indexes i JOIN pg_class c ON c.oid = i.indexrelid JOIN tables t ON t.oid = i.indrelid
"""

_DEPENDENCIES = _CATALOG_OBJECTS + """
    , owned AS (
        SELECT 'pg_class'::regclass AS classid, oid AS objid, 0 AS objsubid FROM tables
        UNION ALL SELECT 'pg_class'::regclass, attrelid, attnum FROM columns
        UNION ALL SELECT 'pg_constraint'::regclass, oid, 0 FROM constraints
        UNION ALL SELECT 'pg_class'::regclass, indexrelid, 0 FROM indexes
        UNION ALL SELECT 'pg_trigger'::regclass, g.oid, 0
            FROM pg_trigger g JOIN constraints c ON c.oid = g.tgconstraint WHERE g.tgisinternal
        UNION ALL SELECT 'pg_type'::regclass, reltype, 0 FROM tables
        UNION ALL SELECT 'pg_type'::regclass, p.typarray, 0 FROM pg_type p JOIN tables t ON t.reltype = p.oid
        UNION ALL SELECT 'pg_class'::regclass, reltoastrelid, 0 FROM tables WHERE reltoastrelid <> 0
        UNION ALL SELECT 'pg_class'::regclass, i.indexrelid, 0
            FROM pg_index i JOIN tables t ON t.reltoastrelid = i.indrelid
            JOIN pg_class c ON c.oid = i.indexrelid
            WHERE c.relname = 'pg_toast_' || t.oid::text || '_index' AND i.indisunique
              AND i.indkey::text = '1 2' AND i.indnkeyatts = 2 AND i.indexprs IS NULL AND i.indpred IS NULL
    )
    SELECT pg_describe_object(d.classid, d.objid, d.objsubid)
    FROM pg_depend d JOIN owned t ON t.classid = d.refclassid AND t.objid = d.refobjid
        AND (t.objsubid = 0 OR t.objsubid = d.refobjsubid)
    WHERE NOT EXISTS (
        SELECT 1 FROM owned o WHERE o.classid = d.classid AND o.objid = d.objid
            AND (o.objsubid = 0 OR o.objsubid = d.objsubid)
    )
    UNION ALL
    SELECT pg_describe_object(d.refclassid, d.refobjid, d.refobjsubid)
    FROM pg_depend d JOIN owned t ON t.classid = d.classid AND t.objid = d.objid
        AND (t.objsubid = 0 OR t.objsubid = d.objsubid)
    WHERE d.deptype IN ('e', 'x', 'P', 'S') OR (d.deptype = 'i' AND NOT EXISTS (
        SELECT 1 FROM owned o WHERE o.classid = d.refclassid AND o.objid = d.refobjid
            AND (o.objsubid = 0 OR o.objsubid = d.refobjsubid)
    ))
    LIMIT 1
"""


def _catalog_query(db, query):
    return db.execute(sa.text(query).bindparams(sa.bindparam("tables", expanding=True)), {"tables": _TABLES})


def _catalog_fingerprints(db):
    definitions = {table: [] for table in _TABLES}
    for table, kind, name, definition in _catalog_query(db, _DEFINITIONS):
        definitions[table].append((kind, name, definition))
    return {table: sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).hexdigest()
            for table, rows in definitions.items()}


def _require_revision(expected):
    db = op.get_bind()
    if db.dialect.name != "postgresql" or db.dialect.server_version_info[0] != 16:
        raise RuntimeError("RT-B.2 requires PostgreSQL 16")
    if db.execute(sa.text("SELECT version_num FROM public.alembic_version")).scalars().all() != [expected]:
        raise RuntimeError("RT-B.2 requires its exact Alembic revision boundary")
    return db


def upgrade():
    if not context.is_offline_mode():
        _require_revision(down_revision)
    for statement in _DDL:
        op.execute(statement.strip())
    for table in _TABLES:
        op.execute(f"COMMENT ON TABLE public.{table} IS '{_OWNERSHIP}'")


def _check_owned_acl(db):
    for table in _TABLES:
        grants = db.execute(sa.text("""
            SELECT a.grantee, a.privilege_type, a.is_grantable FROM pg_class c
            CROSS JOIN LATERAL aclexplode(c.relacl) a
            WHERE c.oid = to_regclass(:table) AND a.grantee <> c.relowner
        """), {"table": f"public.{table}"}).all()
        if grants:
            raise RuntimeError(f"Unexpected RT-B.2 table ACL: {table}")
        if db.execute(sa.text("""
            SELECT EXISTS (SELECT 1 FROM pg_attribute
                WHERE attrelid = to_regclass(:table) AND attnum > 0 AND attacl IS NOT NULL)
        """), {"table": f"public.{table}"}).scalar_one():
            raise RuntimeError(f"Unexpected RT-B.2 column ACL: {table}")


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("RT-B.2 downgrade requires a live catalog and history proof")
    db = _require_revision(revision)
    if db.get_isolation_level() != "READ COMMITTED":
        raise RuntimeError("RT-B.2 downgrade requires a fresh read-committed catalog snapshot after locking")
    db.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
    db.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
    locked = ", ".join(f"ONLY public.{table}" for table in sorted(_TABLES))
    db.exec_driver_sql(f"LOCK TABLE {locked} IN ACCESS EXCLUSIVE MODE")
    db.exec_driver_sql("LOCK TABLE ONLY public.knowledge_versions, ONLY public.knowledge_lineage IN SHARE MODE")
    search_path, quote_identifiers = db.exec_driver_sql(
        "SELECT current_setting('search_path'), current_setting('quote_all_identifiers')"
    ).one()
    db.exec_driver_sql("SET LOCAL search_path TO pg_catalog, pg_temp")
    db.exec_driver_sql("SET LOCAL quote_all_identifiers TO off")
    for table, actual in _catalog_fingerprints(db).items():
        if actual != _FINGERPRINTS.get(table):
            raise RuntimeError(f"Unexpected RT-B.2 catalog definition: {table}")
    dependency = _catalog_query(db, _DEPENDENCIES).scalar()
    if dependency is not None:
        raise RuntimeError(f"Unexpected RT-B.2 catalog dependency: {dependency}")
    _check_owned_acl(db)
    for table in (*_TABLES, "knowledge_versions", "knowledge_lineage"):
        predicate = " WHERE knowledge_type = 'historical_supplier_price'" if table not in _TABLES else ""
        if db.exec_driver_sql(f"SELECT EXISTS (SELECT 1 FROM ONLY public.{table}{predicate})").scalar_one():
            raise RuntimeError(f"RT-B.2 retains admission or history: {table}")
    db.execute(sa.text("SELECT set_config('search_path', :path, true), "
                       "set_config('quote_all_identifiers', :quote, true)"),
               {"path": search_path, "quote": quote_identifiers})
    for table, constraint in _REVERSE_FKS:
        op.drop_constraint(constraint, table, schema="public", type_="foreignkey")
    for table in reversed(_TABLES):
        op.drop_table(table, schema="public")
