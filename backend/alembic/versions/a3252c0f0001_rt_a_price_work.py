"""Add the RT-A.3 Price Work facts and version-discriminated A7/A8 receipts."""

from alembic import context, op
import sqlalchemy as sa

revision = "a3252c0f0001"
down_revision = "a2252c0f0001"
branch_labels = None
depends_on = None

_OWNERSHIP = "Owned by Alembic revision a3252c0f0001: internal Price Work"

_EXTENSION_COLUMNS = {
    "invocation_epoch": "BIGINT",
    "auth_session_id": "UUID",
    "auth_incarnation_sha256": "CHAR(64)",
    "invocation_binding": "JSONB",
    "audit_id": "UUID",
}

_LEGACY_CHECKS = {
    "asset_review_command_receipts": ("chk_ar_receipt_contract",
        "contract_version IN ('asset-line-validation-v1', 'asset-line-human-review-v1')"),
    "asset_workbench_command_receipts": ("chk_aw_receipt_contract",
        "contract_version IN ('asset-workbench-confirmation-v1', 'asset-workbench-withdrawal-v1')"),
    "project_asset_workbench_confirmations": ("chk_aw_confirmation_contract",
        "contract_version = 'asset-workbench-confirmation-v1' AND confirmation_version > 0"),
    "project_asset_workbench_withdrawals": ("chk_aw_withdrawal_contract",
        "contract_version = 'asset-workbench-withdrawal-v1' AND reason_note IS NOT NULL"),
}

_NEW_TABLES = (
    "price_work_business_command_receipts",
    "project_price_work_source_revisions",
    "project_price_work_source_inputs",
    "project_price_work_selections",
    "project_price_work_source_retirements",
    "project_price_work_confirmations",
    "project_price_work_confirmation_lines",
    "project_price_work_confirmation_pairs",
    "project_price_work_confirmation_withdrawals",
)

_TABLE_CONSTRAINTS = {
    "price_work_business_command_receipts": {
        "rt_a3_pk_receipt",
        "rt_a3_fk_receipt_project",
        "rt_a3_fk_receipt_actor",
        "rt_a3_fk_receipt_session",
        "rt_a3_fk_receipt_epoch",
        "rt_a3_ck_receipt_epoch",
        "rt_a3_uq_receipt_namespace_command",
        "rt_a3_uq_receipt_scope",
        "rt_a3_uq_receipt_actor_session",
        "rt_a3_uq_receipt_audit",
        "rt_a3_fk_receipt_audit",
        "rt_a3_fk_receipt_apply_line",
        "rt_a3_ck_receipt_row_versions",
        "rt_a3_ck_receipt_operation_result",
        "rt_a3_ck_receipt_auth_incarnation_sha256",
        "rt_a3_ck_receipt_request_sha256",
        "rt_a3_ck_receipt_invocation_binding",
        "rt_a3_ck_receipt_outcome_binding",
        "rt_a3_fk_receipt_source_revision",
        "rt_a3_fk_receipt_selection",
        "rt_a3_fk_receipt_retired_source_revision",
        "rt_a3_fk_receipt_confirmation",
        "rt_a3_fk_receipt_withdrawn_confirmation",
    },
    "project_price_work_source_revisions": {
        "rt_a3_pk_src",
        "rt_a3_fk_src_project",
        "rt_a3_fk_src_actor",
        "rt_a3_fk_src_session",
        "rt_a3_fk_src_epoch",
        "rt_a3_ck_src_epoch",
        "rt_a3_uq_src_receipt",
        "rt_a3_fk_src_receipt",
        "rt_a3_uq_src_result_reciprocal",
        "rt_a3_uq_src_version",
        "rt_a3_uq_src_stream",
        "rt_a3_uq_src_predecessor",
        "rt_a3_fk_src_predecessor",
        "rt_a3_fk_src_related",
        "rt_a3_fk_src_origin",
        "rt_a3_ck_src_lineage",
        "rt_a3_ck_src_category",
        "rt_a3_ck_src_dates",
        "rt_a3_ck_src_origin",
        "rt_a3_ck_src_material_binding",
        "rt_a3_ck_src_material_sha256",
        "rt_a3_ck_src_origin_material_sha256",
    },
    "project_price_work_source_inputs": {
        "rt_a3_pk_inp",
        "rt_a3_fk_inp_project",
        "rt_a3_fk_inp_parent",
        "rt_a3_fk_inp_input",
        "rt_a3_ck_inp_coefficient",
    },
    "project_price_work_selections": {
        "rt_a3_pk_sel",
        "rt_a3_fk_sel_project",
        "rt_a3_fk_sel_actor",
        "rt_a3_fk_sel_session",
        "rt_a3_fk_sel_epoch",
        "rt_a3_ck_sel_epoch",
        "rt_a3_uq_sel_receipt",
        "rt_a3_fk_sel_receipt",
        "rt_a3_uq_sel_result_reciprocal",
        "rt_a3_uq_sel_version",
        "rt_a3_uq_sel_stream",
        "rt_a3_uq_sel_pair",
        "rt_a3_uq_sel_predecessor",
        "rt_a3_uq_sel_resolution",
        "rt_a3_fk_sel_seal",
        "rt_a3_fk_sel_line",
        "rt_a3_fk_sel_source",
        "rt_a3_fk_sel_predecessor",
        "rt_a3_fk_sel_concern",
        "rt_a3_ck_sel_structure",
        "rt_a3_ck_sel_type",
        "rt_a3_ck_sel_portion_binding",
        "rt_a3_ck_sel_portion_sha256",
        "rt_a3_ck_sel_line_semantic_sha256",
        "rt_a3_ck_sel_selection_sha256",
    },
    "project_price_work_source_retirements": {
        "rt_a3_pk_ret",
        "rt_a3_fk_ret_project",
        "rt_a3_fk_ret_actor",
        "rt_a3_fk_ret_session",
        "rt_a3_fk_ret_epoch",
        "rt_a3_ck_ret_epoch",
        "rt_a3_uq_ret_receipt",
        "rt_a3_fk_ret_receipt",
        "rt_a3_uq_ret_result_reciprocal",
        "rt_a3_fk_ret_source",
        "rt_a3_ck_ret_reason",
    },
    "project_price_work_confirmations": {
        "rt_a3_pk_con",
        "rt_a3_fk_con_project",
        "rt_a3_fk_con_actor",
        "rt_a3_fk_con_session",
        "rt_a3_fk_con_epoch",
        "rt_a3_ck_con_epoch",
        "rt_a3_uq_con_receipt",
        "rt_a3_fk_con_receipt",
        "rt_a3_uq_con_result_reciprocal",
        "rt_a3_uq_con_version",
        "rt_a3_uq_con_predecessor",
        "rt_a3_ck_con_version",
        "rt_a3_fk_con_predecessor",
        "rt_a3_fk_con_seal",
        "rt_a3_fk_con_a8",
        "rt_a3_ck_con_set_sha256",
        "rt_a3_ck_con_semantic_sha256",
    },
    "project_price_work_confirmation_lines": {
        "rt_a3_pk_line",
        "rt_a3_fk_line_project",
        "rt_a3_fk_line_confirmation",
        "rt_a3_fk_line_line",
        "rt_a3_fk_line_generation",
        "rt_a3_fk_line_decision",
        "rt_a3_fk_line_currency",
        "rt_a3_ck_line_price",
        "rt_a3_ck_line_official_input_sha256",
        "rt_a3_ck_line_reference_sha256",
        "rt_a3_ck_line_rule_sha256",
        "rt_a3_ck_line_line_semantic_sha256",
        "rt_a3_ck_line_attestation_binding",
    },
    "project_price_work_confirmation_pairs": {
        "rt_a3_pk_pair",
        "rt_a3_fk_pair_project",
        "rt_a3_fk_pair_line",
        "rt_a3_fk_pair_selection",
        "rt_a3_fk_pair_source",
        "rt_a3_ck_pair_selected_material_sha256",
        "rt_a3_ck_pair_closure_sha256",
    },
    "project_price_work_confirmation_withdrawals": {
        "rt_a3_pk_wd",
        "rt_a3_fk_wd_project",
        "rt_a3_fk_wd_actor",
        "rt_a3_fk_wd_session",
        "rt_a3_fk_wd_epoch",
        "rt_a3_ck_wd_epoch",
        "rt_a3_uq_wd_receipt",
        "rt_a3_fk_wd_receipt",
        "rt_a3_uq_wd_result_reciprocal",
        "rt_a3_fk_wd_confirmation",
        "rt_a3_ck_wd_reason",
    },
}

_EXTENSION_CONSTRAINTS = {
    "asset_review_command_receipts": (
        "rt_a3_uq_ar_audit",
        "chk_ar_receipt_contract",
        "rt_a3_fk_ar_epoch",
        "rt_a3_fk_ar_audit",
    ),
    "asset_workbench_command_receipts": (
        "rt_a3_uq_aw_audit",
        "chk_aw_receipt_contract",
        "rt_a3_fk_aw_epoch",
        "rt_a3_fk_aw_audit",
        "rt_a3_uq_aw_contract_scope",
    ),
    "project_asset_workbench_confirmations": (
        "chk_aw_confirmation_contract",
        "rt_a3_fk_a8c_receipt_contract",
    ),
    "project_asset_workbench_withdrawals": (
        "chk_aw_withdrawal_contract",
        "rt_a3_fk_a8w_receipt_contract",
    ),
}

_RECIPROCAL_CONSTRAINTS = (
    "rt_a3_fk_receipt_source_revision",
    "rt_a3_fk_receipt_selection",
    "rt_a3_fk_receipt_retired_source_revision",
    "rt_a3_fk_receipt_confirmation",
    "rt_a3_fk_receipt_withdrawn_confirmation",
)

_CREATE_FACTS = (
    """
    CREATE TABLE price_work_business_command_receipts (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        id UUID NOT NULL,
        namespace TEXT NOT NULL,
        command_id UUID NOT NULL,
        contract_version TEXT NOT NULL,
        operation TEXT NOT NULL,
        invocation_epoch BIGINT NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        auth_session_id UUID NOT NULL,
        auth_incarnation_sha256 CHAR(64) NOT NULL,
        expected_policy_row_version BIGINT NOT NULL,
        expected_project_row_version BIGINT NOT NULL,
        request_sha256 CHAR(64) NOT NULL,
        outcome_version BIGINT NOT NULL,
        outcome_project_row_version BIGINT NOT NULL,
        audit_id UUID NOT NULL,
        audit_entity_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        invocation_binding JSONB NOT NULL,
        outcome_binding JSONB NOT NULL,
        result_source_revision_id UUID,
        result_selection_id UUID,
        result_retired_source_revision_id UUID,
        result_confirmation_id UUID,
        result_withdrawn_confirmation_id UUID,
        result_line_id UUID,
        CONSTRAINT rt_a3_pk_receipt PRIMARY KEY (id),
        CONSTRAINT rt_a3_fk_receipt_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_receipt_actor
         FOREIGN KEY(organization_id, actor_user_id)
         REFERENCES users (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_receipt_session
         FOREIGN KEY(project_id, actor_user_id, session_id)
         REFERENCES workbench_sessions (project_id, user_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_receipt_epoch
         FOREIGN KEY(organization_id, project_id, invocation_epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_receipt_epoch CHECK (invocation_epoch = 1),
        CONSTRAINT rt_a3_uq_receipt_namespace_command UNIQUE (namespace, command_id),
        CONSTRAINT rt_a3_uq_receipt_scope UNIQUE (organization_id, project_id, id),
        CONSTRAINT rt_a3_uq_receipt_actor_session UNIQUE (organization_id, project_id, actor_user_id, session_id, id),
        CONSTRAINT rt_a3_uq_receipt_audit UNIQUE (audit_id),
        CONSTRAINT rt_a3_fk_receipt_audit
         FOREIGN KEY(organization_id, actor_user_id, audit_entity_id, audit_id)
         REFERENCES audit_events (organization_id, actor_user_id, entity_id, id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED,
        CONSTRAINT rt_a3_fk_receipt_apply_line
         FOREIGN KEY(project_id, result_line_id)
         REFERENCES project_asset_lines (project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_receipt_row_versions CHECK (expected_policy_row_version = 2
          AND expected_project_row_version > 0
          AND outcome_version = 1
          AND outcome_project_row_version > 0),
        CONSTRAINT rt_a3_ck_receipt_operation_result CHECK (num_nonnulls(result_source_revision_id, result_selection_id, result_retired_source_revision_id, result_confirmation_id, result_withdrawn_confirmation_id, result_line_id) = 1
          AND ((namespace = 'price-work'
          AND contract_version = 'price-work-source-v2'
          AND operation IN ('register', 'correct', 'reuse')
          AND result_source_revision_id IS NOT NULL
          AND audit_entity_id = project_id)
          OR (namespace = 'price-work'
          AND contract_version = 'price-work-selection-v2'
          AND operation IN ('select', 'exclude', 'raise_concern', 'resolve_concern')
          AND result_selection_id IS NOT NULL
          AND audit_entity_id = project_id)
          OR (namespace = 'price-work'
          AND contract_version = 'price-work-source-withdrawal-v2'
          AND operation IN ('withdraw_source')
          AND result_retired_source_revision_id IS NOT NULL
          AND audit_entity_id = project_id)
          OR (namespace = 'price-work'
          AND contract_version = 'price-work-confirmation-v2'
          AND operation IN ('confirm')
          AND result_confirmation_id IS NOT NULL
          AND audit_entity_id = project_id)
          OR (namespace = 'price-work'
          AND contract_version = 'price-work-confirmation-withdrawal-v2'
          AND operation IN ('withdraw_confirmation')
          AND result_withdrawn_confirmation_id IS NOT NULL
          AND audit_entity_id = project_id)
          OR (namespace = 'asset-line-apply'
          AND contract_version = 'asset-line-apply-v2'
          AND operation IN ('apply')
          AND result_line_id IS NOT NULL
          AND audit_entity_id = result_line_id))),
        CONSTRAINT rt_a3_ck_receipt_auth_incarnation_sha256 CHECK (auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_receipt_request_sha256 CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_receipt_invocation_binding CHECK (jsonb_typeof(invocation_binding) = 'object'),
        CONSTRAINT rt_a3_ck_receipt_outcome_binding CHECK (jsonb_typeof(outcome_binding) = 'object')
    )
    """,
    """
    CREATE TABLE project_price_work_source_revisions (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        id UUID NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        epoch BIGINT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        source_id UUID NOT NULL,
        source_version BIGINT NOT NULL,
        predecessor_id UUID,
        related_observation_id UUID,
        category TEXT NOT NULL,
        origin_kind TEXT NOT NULL,
        material_binding JSONB,
        material_sha256 CHAR(64) NOT NULL,
        captured_at TIMESTAMP WITH TIME ZONE NOT NULL,
        effective_date DATE,
        unknown_date_reason TEXT,
        origin_project_id UUID,
        origin_source_id UUID,
        origin_revision_id UUID,
        origin_material_sha256 CHAR(64),
        provenance TEXT NOT NULL,
        correction_reason TEXT,
        CONSTRAINT rt_a3_pk_src PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_a3_fk_src_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_src_actor
         FOREIGN KEY(organization_id, actor_user_id)
         REFERENCES users (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_src_session
         FOREIGN KEY(project_id, actor_user_id, session_id)
         REFERENCES workbench_sessions (project_id, user_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_src_epoch
         FOREIGN KEY(organization_id, project_id, epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_src_epoch CHECK (epoch = 1),
        CONSTRAINT rt_a3_uq_src_receipt UNIQUE (receipt_id),
        CONSTRAINT rt_a3_fk_src_receipt
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id)
         REFERENCES price_work_business_command_receipts (organization_id, project_id, actor_user_id, session_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_uq_src_result_reciprocal UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_a3_uq_src_version UNIQUE (organization_id, project_id, source_id, source_version),
        CONSTRAINT rt_a3_uq_src_stream UNIQUE (organization_id, project_id, source_id, id),
        CONSTRAINT rt_a3_uq_src_predecessor UNIQUE (organization_id, project_id, predecessor_id),
        CONSTRAINT rt_a3_fk_src_predecessor
         FOREIGN KEY(organization_id, project_id, source_id, predecessor_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, source_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_src_related
         FOREIGN KEY(organization_id, project_id, related_observation_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_src_origin
         FOREIGN KEY(organization_id, origin_project_id, origin_source_id, origin_revision_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, source_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_src_lineage CHECK (source_version > 0
          AND ((source_version = 1) = (predecessor_id IS NULL))
          AND predecessor_id IS DISTINCT FROM id
          AND related_observation_id IS DISTINCT FROM id
          AND (predecessor_id IS NULL
          OR coalesce(btrim(correction_reason), '') <> '')),
        CONSTRAINT rt_a3_ck_src_category CHECK (category IN ('internet_survey','unit_price_explanation')
          AND provenance IN ('MATCHED','NO_MATCH','ATTENTION')),
        CONSTRAINT rt_a3_ck_src_dates CHECK ((effective_date IS NOT NULL
          AND unknown_date_reason IS NULL)
          OR (effective_date IS NULL
          AND coalesce(btrim(unknown_date_reason), '') <> '')),
        CONSTRAINT rt_a3_ck_src_origin CHECK ((origin_kind = 'LOCAL'
          AND material_binding IS NOT NULL
          AND num_nonnulls(origin_project_id,origin_source_id,origin_revision_id,origin_material_sha256) = 0)
          OR (origin_kind = 'REUSE'
          AND material_binding IS NULL
          AND num_nonnulls(origin_project_id,origin_source_id,origin_revision_id,origin_material_sha256) = 4
          AND origin_project_id <> project_id
          AND origin_material_sha256 = material_sha256)),
        CONSTRAINT rt_a3_ck_src_material_binding CHECK (jsonb_typeof(material_binding) = 'object'),
        CONSTRAINT rt_a3_ck_src_material_sha256 CHECK (material_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_src_origin_material_sha256 CHECK (origin_material_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE project_price_work_source_inputs (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        source_revision_id UUID NOT NULL,
        input_revision_id UUID NOT NULL,
        coefficient NUMERIC(26, 8) NOT NULL,
        CONSTRAINT rt_a3_pk_inp PRIMARY KEY (organization_id, project_id, source_revision_id, input_revision_id),
        CONSTRAINT rt_a3_fk_inp_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_inp_parent
         FOREIGN KEY(organization_id, project_id, source_revision_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_inp_input
         FOREIGN KEY(organization_id, project_id, input_revision_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_inp_coefficient CHECK (source_revision_id <> input_revision_id
          AND coefficient >= 0
          AND coefficient NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric))
    )
    """,
    """
    CREATE TABLE project_price_work_selections (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        id UUID NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        epoch BIGINT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        seal_id UUID NOT NULL,
        line_id UUID NOT NULL,
        source_id UUID NOT NULL,
        source_revision_id UUID NOT NULL,
        selection_version BIGINT NOT NULL,
        predecessor_id UUID,
        kind TEXT NOT NULL,
        resolved_concern_id UUID,
        portion_binding JSONB,
        portion_sha256 CHAR(64),
        rationale TEXT NOT NULL,
        applicability_as_of DATE,
        line_semantic_sha256 CHAR(64) NOT NULL,
        selection_sha256 CHAR(64) NOT NULL,
        CONSTRAINT rt_a3_pk_sel PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_a3_fk_sel_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_actor
         FOREIGN KEY(organization_id, actor_user_id)
         REFERENCES users (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_session
         FOREIGN KEY(project_id, actor_user_id, session_id)
         REFERENCES workbench_sessions (project_id, user_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_epoch
         FOREIGN KEY(organization_id, project_id, epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_sel_epoch CHECK (epoch = 1),
        CONSTRAINT rt_a3_uq_sel_receipt UNIQUE (receipt_id),
        CONSTRAINT rt_a3_fk_sel_receipt
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id)
         REFERENCES price_work_business_command_receipts (organization_id, project_id, actor_user_id, session_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_uq_sel_result_reciprocal UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_a3_uq_sel_version UNIQUE (organization_id, project_id, line_id, source_id, selection_version),
        CONSTRAINT rt_a3_uq_sel_stream UNIQUE (organization_id, project_id, line_id, source_id, id),
        CONSTRAINT rt_a3_uq_sel_pair UNIQUE (organization_id, project_id, line_id, source_revision_id, id),
        CONSTRAINT rt_a3_uq_sel_predecessor UNIQUE (organization_id, project_id, predecessor_id),
        CONSTRAINT rt_a3_uq_sel_resolution UNIQUE (organization_id, project_id, resolved_concern_id),
        CONSTRAINT rt_a3_fk_sel_seal
         FOREIGN KEY(organization_id, project_id, seal_id)
         REFERENCES project_asset_review_seals (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_line FOREIGN KEY(project_id, line_id) REFERENCES project_asset_lines (project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_source
         FOREIGN KEY(organization_id, project_id, source_id, source_revision_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, source_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_predecessor
         FOREIGN KEY(organization_id, project_id, line_id, source_id, predecessor_id)
         REFERENCES project_price_work_selections (organization_id, project_id, line_id, source_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_sel_concern
         FOREIGN KEY(organization_id, project_id, line_id, source_id, resolved_concern_id)
         REFERENCES project_price_work_selections (organization_id, project_id, line_id, source_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_sel_structure CHECK (selection_version > 0
          AND ((selection_version = 1) = (predecessor_id IS NULL))
          AND predecessor_id IS DISTINCT FROM id
          AND resolved_concern_id IS DISTINCT FROM id
          AND btrim(rationale) <> ''),
        CONSTRAINT rt_a3_ck_sel_type CHECK (kind IN ('SELECTED','EXCLUDED','CONCERN','RESOLVED')
          AND ((kind = 'RESOLVED') = (resolved_concern_id IS NOT NULL))
          AND ((kind = 'SELECTED'
          AND portion_binding IS NOT NULL
          AND portion_sha256 IS NOT NULL)
          OR (kind <> 'SELECTED'
          AND portion_binding IS NULL
          AND portion_sha256 IS NULL))),
        CONSTRAINT rt_a3_ck_sel_portion_binding CHECK (jsonb_typeof(portion_binding) = 'object'),
        CONSTRAINT rt_a3_ck_sel_portion_sha256 CHECK (portion_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_sel_line_semantic_sha256 CHECK (line_semantic_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_sel_selection_sha256 CHECK (selection_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE project_price_work_source_retirements (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        epoch BIGINT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        source_revision_id UUID NOT NULL,
        reason TEXT NOT NULL,
        CONSTRAINT rt_a3_pk_ret PRIMARY KEY (organization_id, project_id, source_revision_id),
        CONSTRAINT rt_a3_fk_ret_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_ret_actor
         FOREIGN KEY(organization_id, actor_user_id)
         REFERENCES users (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_ret_session
         FOREIGN KEY(project_id, actor_user_id, session_id)
         REFERENCES workbench_sessions (project_id, user_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_ret_epoch
         FOREIGN KEY(organization_id, project_id, epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_ret_epoch CHECK (epoch = 1),
        CONSTRAINT rt_a3_uq_ret_receipt UNIQUE (receipt_id),
        CONSTRAINT rt_a3_fk_ret_receipt
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id)
         REFERENCES price_work_business_command_receipts (organization_id, project_id, actor_user_id, session_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_uq_ret_result_reciprocal UNIQUE (organization_id, project_id, source_revision_id, receipt_id),
        CONSTRAINT rt_a3_fk_ret_source
         FOREIGN KEY(organization_id, project_id, source_revision_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_ret_reason CHECK (btrim(reason) <> '')
    )
    """,
    """
    CREATE TABLE project_price_work_confirmations (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        id UUID NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        epoch BIGINT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        confirmation_version BIGINT NOT NULL,
        predecessor_id UUID,
        seal_id UUID NOT NULL,
        membership_version BIGINT NOT NULL,
        set_sha256 CHAR(64) NOT NULL,
        a8_confirmation_id UUID NOT NULL,
        semantic_sha256 CHAR(64) NOT NULL,
        CONSTRAINT rt_a3_pk_con PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_a3_fk_con_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_con_actor
         FOREIGN KEY(organization_id, actor_user_id)
         REFERENCES users (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_con_session
         FOREIGN KEY(project_id, actor_user_id, session_id)
         REFERENCES workbench_sessions (project_id, user_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_con_epoch
         FOREIGN KEY(organization_id, project_id, epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_con_epoch CHECK (epoch = 1),
        CONSTRAINT rt_a3_uq_con_receipt UNIQUE (receipt_id),
        CONSTRAINT rt_a3_fk_con_receipt
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id)
         REFERENCES price_work_business_command_receipts (organization_id, project_id, actor_user_id, session_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_uq_con_result_reciprocal UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_a3_uq_con_version UNIQUE (organization_id, project_id, confirmation_version),
        CONSTRAINT rt_a3_uq_con_predecessor UNIQUE (organization_id, project_id, predecessor_id),
        CONSTRAINT rt_a3_ck_con_version CHECK (confirmation_version > 0
          AND membership_version > 0
          AND ((confirmation_version = 1) = (predecessor_id IS NULL))
          AND predecessor_id IS DISTINCT FROM id),
        CONSTRAINT rt_a3_fk_con_predecessor
         FOREIGN KEY(organization_id, project_id, predecessor_id)
         REFERENCES project_price_work_confirmations (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_con_seal
         FOREIGN KEY(organization_id, project_id, seal_id)
         REFERENCES project_asset_review_seals (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_con_a8
         FOREIGN KEY(organization_id, project_id, a8_confirmation_id)
         REFERENCES project_asset_workbench_confirmations (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_con_set_sha256 CHECK (set_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_con_semantic_sha256 CHECK (semantic_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE project_price_work_confirmation_lines (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        confirmation_id UUID NOT NULL,
        line_id UUID NOT NULL,
        generation_id UUID NOT NULL,
        decision_id UUID NOT NULL,
        p NUMERIC(15, 2) NOT NULL,
        currency_id UUID,
        official_input_sha256 CHAR(64) NOT NULL,
        reference_sha256 CHAR(64) NOT NULL,
        rule_sha256 CHAR(64) NOT NULL,
        line_semantic_sha256 CHAR(64) NOT NULL,
        line_row_version BIGINT NOT NULL,
        attestation_binding JSONB NOT NULL,
        CONSTRAINT rt_a3_pk_line PRIMARY KEY (organization_id, project_id, confirmation_id, line_id),
        CONSTRAINT rt_a3_fk_line_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_line_confirmation
         FOREIGN KEY(organization_id, project_id, confirmation_id)
         REFERENCES project_price_work_confirmations (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_line_line FOREIGN KEY(project_id, line_id) REFERENCES project_asset_lines (project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_line_generation
         FOREIGN KEY(organization_id, project_id, line_id, generation_id)
         REFERENCES asset_line_validation_generations (organization_id, project_id, line_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_line_decision
         FOREIGN KEY(organization_id, project_id, line_id, decision_id)
         REFERENCES asset_line_human_decisions (organization_id, project_id, line_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_line_currency FOREIGN KEY(currency_id) REFERENCES currencies (id) ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_line_price CHECK (line_row_version > 0
          AND p > 0
          AND p NOT IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)),
        CONSTRAINT rt_a3_ck_line_official_input_sha256 CHECK (official_input_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_line_reference_sha256 CHECK (reference_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_line_rule_sha256 CHECK (rule_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_line_line_semantic_sha256 CHECK (line_semantic_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_line_attestation_binding CHECK (jsonb_typeof(attestation_binding) = 'object')
    )
    """,
    """
    CREATE TABLE project_price_work_confirmation_pairs (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        confirmation_id UUID NOT NULL,
        line_id UUID NOT NULL,
        selection_id UUID NOT NULL,
        source_revision_id UUID NOT NULL,
        selected_material_sha256 CHAR(64) NOT NULL,
        closure_sha256 CHAR(64) NOT NULL,
        CONSTRAINT rt_a3_pk_pair PRIMARY KEY (organization_id, project_id, confirmation_id, line_id, selection_id),
        CONSTRAINT rt_a3_fk_pair_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_pair_line
         FOREIGN KEY(organization_id, project_id, confirmation_id, line_id)
         REFERENCES project_price_work_confirmation_lines (organization_id, project_id, confirmation_id, line_id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_pair_selection
         FOREIGN KEY(organization_id, project_id, line_id, source_revision_id, selection_id)
         REFERENCES project_price_work_selections (organization_id, project_id, line_id, source_revision_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_pair_source
         FOREIGN KEY(organization_id, project_id, source_revision_id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_pair_selected_material_sha256 CHECK (selected_material_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_a3_ck_pair_closure_sha256 CHECK (closure_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE project_price_work_confirmation_withdrawals (
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        epoch BIGINT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        confirmation_id UUID NOT NULL,
        reason TEXT NOT NULL,
        CONSTRAINT rt_a3_pk_wd PRIMARY KEY (organization_id, project_id, confirmation_id),
        CONSTRAINT rt_a3_fk_wd_project
         FOREIGN KEY(organization_id, project_id)
         REFERENCES projects (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_wd_actor
         FOREIGN KEY(organization_id, actor_user_id)
         REFERENCES users (organization_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_wd_session
         FOREIGN KEY(project_id, actor_user_id, session_id)
         REFERENCES workbench_sessions (project_id, user_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_fk_wd_epoch
         FOREIGN KEY(organization_id, project_id, epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_wd_epoch CHECK (epoch = 1),
        CONSTRAINT rt_a3_uq_wd_receipt UNIQUE (receipt_id),
        CONSTRAINT rt_a3_fk_wd_receipt
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id)
         REFERENCES price_work_business_command_receipts (organization_id, project_id, actor_user_id, session_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_uq_wd_result_reciprocal UNIQUE (organization_id, project_id, confirmation_id, receipt_id),
        CONSTRAINT rt_a3_fk_wd_confirmation
         FOREIGN KEY(organization_id, project_id, confirmation_id)
         REFERENCES project_price_work_confirmations (organization_id, project_id, id)
         ON DELETE RESTRICT,
        CONSTRAINT rt_a3_ck_wd_reason CHECK (btrim(reason) <> '')
    )
    """,
    """
    ALTER TABLE price_work_business_command_receipts ADD CONSTRAINT rt_a3_fk_receipt_source_revision
         FOREIGN KEY(organization_id, project_id, result_source_revision_id, id)
         REFERENCES project_price_work_source_revisions (organization_id, project_id, id, receipt_id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE price_work_business_command_receipts ADD CONSTRAINT rt_a3_fk_receipt_selection
         FOREIGN KEY(organization_id, project_id, result_selection_id, id)
         REFERENCES project_price_work_selections (organization_id, project_id, id, receipt_id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE price_work_business_command_receipts ADD CONSTRAINT rt_a3_fk_receipt_retired_source_revision
         FOREIGN KEY(organization_id, project_id, result_retired_source_revision_id, id)
         REFERENCES project_price_work_source_retirements (organization_id, project_id, source_revision_id, receipt_id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE price_work_business_command_receipts ADD CONSTRAINT rt_a3_fk_receipt_confirmation
         FOREIGN KEY(organization_id, project_id, result_confirmation_id, id)
         REFERENCES project_price_work_confirmations (organization_id, project_id, id, receipt_id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE price_work_business_command_receipts ADD CONSTRAINT rt_a3_fk_receipt_withdrawn_confirmation
         FOREIGN KEY(organization_id, project_id, result_withdrawn_confirmation_id, id)
         REFERENCES project_price_work_confirmation_withdrawals (organization_id, project_id, confirmation_id, receipt_id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    CREATE INDEX rt_a3_ix_receipt_history ON price_work_business_command_receipts (organization_id, project_id, actor_user_id, namespace, command_id)
    """,
)

_EXTEND_OWNERS = (
    """
    ALTER TABLE asset_review_command_receipts ADD CONSTRAINT rt_a3_uq_ar_audit UNIQUE (audit_id)
    """,
    """
    ALTER TABLE asset_review_command_receipts ADD CONSTRAINT chk_ar_receipt_contract CHECK ((contract_version IN ('asset-line-validation-v1','asset-line-human-review-v1') AND
            num_nonnulls(invocation_epoch,auth_session_id,auth_incarnation_sha256,invocation_binding,audit_id) = 0)
            OR (contract_version IN ('asset-line-validation-v2','asset-line-human-review-v2') AND
            num_nonnulls(invocation_epoch,auth_session_id,auth_incarnation_sha256,invocation_binding,audit_id) = 5 AND invocation_epoch = 1
            AND request_sha256 ~ '^[0-9a-f]{64}$' AND auth_incarnation_sha256 ~ '^[0-9a-f]{64}$' AND jsonb_typeof(invocation_binding) = 'object'))
    """,
    """
    ALTER TABLE asset_review_command_receipts ADD CONSTRAINT rt_a3_fk_ar_epoch
         FOREIGN KEY(organization_id, project_id, invocation_epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT
    """,
    """
    ALTER TABLE asset_review_command_receipts ADD CONSTRAINT rt_a3_fk_ar_audit
         FOREIGN KEY(organization_id, actor_user_id, line_id, audit_id)
         REFERENCES audit_events (organization_id, actor_user_id, entity_id, id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE asset_workbench_command_receipts ADD CONSTRAINT rt_a3_uq_aw_audit UNIQUE (audit_id)
    """,
    """
    ALTER TABLE asset_workbench_command_receipts ADD CONSTRAINT chk_aw_receipt_contract CHECK ((contract_version IN ('asset-workbench-confirmation-v1','asset-workbench-withdrawal-v1') AND
            num_nonnulls(invocation_epoch,auth_session_id,auth_incarnation_sha256,invocation_binding,audit_id) = 0)
            OR (contract_version IN ('asset-workbench-confirmation-v2','asset-workbench-withdrawal-v2') AND
            num_nonnulls(invocation_epoch,auth_session_id,auth_incarnation_sha256,invocation_binding,audit_id) = 5 AND invocation_epoch = 1
            AND request_sha256 ~ '^[0-9a-f]{64}$' AND auth_incarnation_sha256 ~ '^[0-9a-f]{64}$' AND jsonb_typeof(invocation_binding) = 'object'))
    """,
    """
    ALTER TABLE asset_workbench_command_receipts ADD CONSTRAINT rt_a3_fk_aw_epoch
         FOREIGN KEY(organization_id, project_id, invocation_epoch)
         REFERENCES project_case_policy_journal (organization_id, project_id, epoch)
         ON DELETE RESTRICT
    """,
    """
    ALTER TABLE asset_workbench_command_receipts ADD CONSTRAINT rt_a3_fk_aw_audit
         FOREIGN KEY(organization_id, actor_user_id, project_id, audit_id)
         REFERENCES audit_events (organization_id, actor_user_id, entity_id, id)
         ON DELETE RESTRICT
         DEFERRABLE INITIALLY DEFERRED
    """,
    """
    ALTER TABLE asset_workbench_command_receipts ADD CONSTRAINT rt_a3_uq_aw_contract_scope UNIQUE (organization_id, project_id, actor_user_id, session_id, id, contract_version)
    """,
    """
    ALTER TABLE project_asset_workbench_confirmations ADD CONSTRAINT chk_aw_confirmation_contract CHECK (contract_version IN ('asset-workbench-confirmation-v1','asset-workbench-confirmation-v2')
          AND confirmation_version > 0)
    """,
    """
    ALTER TABLE project_asset_workbench_confirmations ADD CONSTRAINT rt_a3_fk_a8c_receipt_contract
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id, contract_version)
         REFERENCES asset_workbench_command_receipts (organization_id, project_id, actor_user_id, session_id, id, contract_version)
         ON DELETE RESTRICT
    """,
    """
    ALTER TABLE project_asset_workbench_withdrawals ADD CONSTRAINT chk_aw_withdrawal_contract CHECK (contract_version IN ('asset-workbench-withdrawal-v1','asset-workbench-withdrawal-v2')
          AND reason_note IS NOT NULL)
    """,
    """
    ALTER TABLE project_asset_workbench_withdrawals ADD CONSTRAINT rt_a3_fk_a8w_receipt_contract
         FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id, contract_version)
         REFERENCES asset_workbench_command_receipts (organization_id, project_id, actor_user_id, session_id, id, contract_version)
         ON DELETE RESTRICT
    """,
)


def _require_revision(expected):
    if context.is_offline_mode():
        return
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT version_num FROM public.alembic_version")).scalars().all()
    if connection.dialect.name != "postgresql" or rows != [expected]:
        raise RuntimeError("RT-A.3 requires its exact PostgreSQL migration boundary")


def upgrade():
    _require_revision(down_revision)
    for table in ("asset_review_command_receipts", "asset_workbench_command_receipts"):
        for column, type_sql in _EXTENSION_COLUMNS.items():
            op.execute(f"ALTER TABLE public.{table} ADD COLUMN {column} {type_sql}")
    for table, (name, _) in _LEGACY_CHECKS.items():
        op.drop_constraint(name, table, schema="public", type_="check")
    for statement in (*_CREATE_FACTS, *_EXTEND_OWNERS):
        op.execute(sa.DDL(statement))
    for table in _NEW_TABLES:
        op.execute(f"COMMENT ON TABLE public.{table} IS '{_OWNERSHIP}'")


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("RT-A.3 downgrade requires a live pristine-state check")
    _require_revision(revision)
    db = op.get_bind()
    tables = sorted((*_NEW_TABLES, *_LEGACY_CHECKS))
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '20s'")
    op.execute("LOCK TABLE " + ", ".join(f"public.{table}" for table in tables) + " IN ACCESS EXCLUSIVE MODE")
    catalog = sa.inspect(db)
    for table in _NEW_TABLES:
        if catalog.get_table_comment(table, schema="public")["text"] != _OWNERSHIP:
            raise RuntimeError(f"Unexpected RT-A.3 table ownership: {table}")
        constraints = set(db.execute(sa.text("""
            SELECT conname FROM pg_constraint WHERE conrelid=CAST(:relation AS regclass)
        """), {"relation": f"public.{table}"}).scalars())
        if constraints != _TABLE_CONSTRAINTS[table]:
            raise RuntimeError(f"Unexpected RT-A.3 constraints: {table}")
        if db.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM public.{table})")).scalar_one():
            raise RuntimeError(f"RT-A.3 retains Price Work history: {table}")
    for table, names in _EXTENSION_CONSTRAINTS.items():
        actual = set(db.execute(sa.text("""
            SELECT conname FROM pg_constraint WHERE conrelid=CAST(:relation AS regclass)
        """), {"relation": f"public.{table}"}).scalars())
        if not set(names).issubset(actual) or {name for name in actual if name.startswith("rt_a3_")} != (
            set(names) - {_LEGACY_CHECKS[table][0]}
        ):
            raise RuntimeError(f"Unexpected RT-A.3 receipt constraints: {table}")
        if db.execute(sa.text(f"""
            SELECT EXISTS (SELECT 1 FROM public.{table} WHERE contract_version NOT LIKE '%-v1')
        """)).scalar_one():
            raise RuntimeError(f"RT-A.3 retains V2 owner history: {table}")
    for table in ("asset_review_command_receipts", "asset_workbench_command_receipts"):
        columns = {col["name"]: col for col in catalog.get_columns(table, schema="public")}
        for column, type_sql in _EXTENSION_COLUMNS.items():
            actual = columns.get(column)
            if actual is None or not actual["nullable"] or actual["default"] is not None or (
                actual["type"].compile(dialect=db.dialect) != type_sql
            ):
                raise RuntimeError(f"Unexpected RT-A.3 extension column: {table}.{column}")
        if db.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM public.{table} WHERE "
                              f"num_nonnulls({', '.join(_EXTENSION_COLUMNS)}) <> 0)")).scalar_one():
            raise RuntimeError(f"RT-A.3 retains V2 receipt metadata: {table}")
    for name in _RECIPROCAL_CONSTRAINTS:
        op.drop_constraint(name, _NEW_TABLES[0], schema="public", type_="foreignkey")
    for table in reversed(_NEW_TABLES):
        op.drop_table(table, schema="public")
    for table, names in reversed(tuple(_EXTENSION_CONSTRAINTS.items())):
        for name in reversed(names):
            op.drop_constraint(name, table, schema="public")
        name, check = _LEGACY_CHECKS[table]
        op.create_check_constraint(name, table, check, schema="public")
    for table in ("asset_review_command_receipts", "asset_workbench_command_receipts"):
        for column in _EXTENSION_COLUMNS:
            op.drop_column(table, column, schema="public")
