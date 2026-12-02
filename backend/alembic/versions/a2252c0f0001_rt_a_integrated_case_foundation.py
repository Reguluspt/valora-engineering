"""Install the additive initial Project case transition and its durable bindings."""

from hashlib import sha256
import json

import sqlalchemy as sa
from alembic import op

revision = "a2252c0f0001"
down_revision = "a1252d0f0001"
branch_labels = None
depends_on = None

POLICY = "project_case_policy"
DORMANT = "mode = 'V1' AND epoch = 0 AND row_version = 1 AND current_journal_epoch IS NULL"
OWNERSHIP = "Owned by Alembic revision a2252c0f0001: initial synthetic case cutover"
TABLES = (
    "project_case_cutover_admissions",
    "price_work_command_receipts",
    "project_case_policy_journal",
)
POLICY_OWNERSHIP = "Owned by Alembic revision a1252d0f0001: dormant V1 metadata"
# PostgreSQL 16 canonical constraint and index definitions emitted by this revision.
CATALOG_SHA256 = "4f121332f78ff425f3f5238056fbbee50a1e412e9e15d6d605d49436ae61a576"



def upgrade() -> None:
    if not op.get_context().as_sql:
        predecessor = op.get_bind().scalar(sa.text("SELECT version_num FROM alembic_version"))
        if predecessor != down_revision:
            raise RuntimeError("Expected the dormant case policy migration")
    op.create_unique_constraint("uq_rt_policy_scope_epoch", POLICY, ["organization_id", "project_id", "epoch"])
    op.create_table(
        "project_case_cutover_admissions",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("cohort_kind", sa.Text(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("auth_session_id", sa.Uuid(), nullable=False),
        sa.Column("auth_incarnation_sha256", sa.CHAR(64), nullable=False),
        sa.Column("expected_policy_row_version", sa.BigInteger(), nullable=False),
        sa.Column("expected_project_row_version", sa.BigInteger(), nullable=False),
        sa.Column("preview_sha256", sa.CHAR(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "project_id", "id", name="pk_rt_admission"),
        sa.UniqueConstraint(
            "organization_id", "project_id", "id", "actor_user_id", "session_id", "auth_session_id", "auth_incarnation_sha256", "expected_policy_row_version", "expected_project_row_version", "preview_sha256",
            name="uq_rt_admission_invocation",
        ),
        sa.CheckConstraint(
            "cohort_kind = 'SYNTHETIC_NO_QUOTE' AND expected_policy_row_version = 1 AND "
            "expected_project_row_version > 0",
            name="ck_rt_admission_initial",
        ),
        sa.CheckConstraint(
            "auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_admission_auth_incarnation_sha256",
        ),
        sa.CheckConstraint(
            "preview_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_admission_preview_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_admission_project", ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_rt_admission_actor", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "actor_user_id", "session_id"],
            ["workbench_sessions.project_id", "workbench_sessions.user_id", "workbench_sessions.id"],
            name="fk_rt_admission_session", ondelete="RESTRICT",
        ),
        comment=OWNERSHIP,
    )
    op.create_table(
        "price_work_command_receipts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("namespace", sa.Text(), nullable=False),
        sa.Column("command_id", sa.Uuid(), nullable=False),
        sa.Column("contract_version", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("target_kind", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("invocation_epoch", sa.BigInteger(), nullable=False),
        sa.Column("admission_id", sa.Uuid(), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("auth_session_id", sa.Uuid(), nullable=False),
        sa.Column("auth_incarnation_sha256", sa.CHAR(64), nullable=False),
        sa.Column("expected_policy_row_version", sa.BigInteger(), nullable=False),
        sa.Column("expected_project_row_version", sa.BigInteger(), nullable=False),
        sa.Column("preview_sha256", sa.CHAR(64), nullable=False),
        sa.Column("request_sha256", sa.CHAR(64), nullable=False),
        sa.Column("outcome_version", sa.BigInteger(), nullable=False),
        sa.Column("outcome_policy_mode", sa.Text(), nullable=False),
        sa.Column("outcome_epoch", sa.BigInteger(), nullable=False),
        sa.Column("outcome_policy_row_version", sa.BigInteger(), nullable=False),
        sa.Column("outcome_project_row_version", sa.BigInteger(), nullable=False),
        sa.Column("audit_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_rt_receipt"),
        sa.UniqueConstraint(
            "namespace", "command_id",
            name="uq_rt_receipt_command",
        ),
        sa.UniqueConstraint(
            "organization_id", "project_id", "id",
            name="uq_rt_receipt_scope",
        ),
        sa.UniqueConstraint(
            "organization_id", "project_id", "actor_user_id", "session_id", "id",
            name="uq_rt_receipt_actor_session",
        ),
        sa.UniqueConstraint(
            "organization_id", "project_id", "admission_id",
            name="uq_rt_receipt_admission",
        ),
        sa.UniqueConstraint(
            "audit_id",
            name="uq_rt_receipt_audit",
        ),
        sa.CheckConstraint(
            "namespace = 'dossier-policy-cutover' AND contract_version = "
            "'dossier-policy-cutover-v1' AND operation = 'cutover' AND target_kind = 'Project' "
            "AND target_id = project_id AND invocation_epoch = 0 AND "
            "expected_policy_row_version = 1 AND expected_project_row_version > 0 AND "
            "outcome_version = 1 AND outcome_policy_mode = 'V2_ACTIVE' AND outcome_epoch = 1 "
            "AND outcome_policy_row_version = 2 AND outcome_project_row_version = "
            "expected_project_row_version + 1",
            name="ck_rt_receipt_initial",
        ),
        sa.CheckConstraint(
            "auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_receipt_auth_incarnation_sha256",
        ),
        sa.CheckConstraint(
            "preview_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_receipt_preview_sha256",
        ),
        sa.CheckConstraint(
            "request_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_receipt_request_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_receipt_project", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_user_id"],
            ["users.organization_id", "users.id"],
            name="fk_rt_receipt_actor", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["project_id", "actor_user_id", "session_id"],
            ["workbench_sessions.project_id", "workbench_sessions.user_id", "workbench_sessions.id"],
            name="fk_rt_receipt_session", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id", "admission_id", "actor_user_id", "session_id", "auth_session_id", "auth_incarnation_sha256", "expected_policy_row_version", "expected_project_row_version", "preview_sha256"],
            ["project_case_cutover_admissions.organization_id", "project_case_cutover_admissions.project_id", "project_case_cutover_admissions.id", "project_case_cutover_admissions.actor_user_id", "project_case_cutover_admissions.session_id", "project_case_cutover_admissions.auth_session_id", "project_case_cutover_admissions.auth_incarnation_sha256", "project_case_cutover_admissions.expected_policy_row_version", "project_case_cutover_admissions.expected_project_row_version", "project_case_cutover_admissions.preview_sha256"],
            name="fk_rt_receipt_admission", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "actor_user_id", "project_id", "audit_id"],
            ["audit_events.organization_id", "audit_events.actor_user_id", "audit_events.entity_id", "audit_events.id"],
            name="fk_rt_receipt_audit", ondelete="RESTRICT",
        ),
        comment=OWNERSHIP,
    )
    op.create_table(
        "project_case_policy_journal",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("epoch", sa.BigInteger(), nullable=False),
        sa.Column("from_epoch", sa.BigInteger(), nullable=False),
        sa.Column("from_mode", sa.Text(), nullable=False),
        sa.Column("to_mode", sa.Text(), nullable=False),
        sa.Column("previous_journal_epoch", sa.BigInteger(), nullable=True),
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("seal_id", sa.Uuid(), nullable=False),
        sa.Column("membership_version", sa.BigInteger(), nullable=False),
        sa.Column("set_sha256", sa.CHAR(64), nullable=False),
        sa.Column("line_versions_sha256", sa.CHAR(64), nullable=False),
        sa.Column("case_sha256", sa.CHAR(64), nullable=False),
        sa.Column("preview_sha256", sa.CHAR(64), nullable=False),
        sa.Column("adoption_sha256", sa.CHAR(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "project_id", "epoch", name="pk_rt_journal"),
        sa.UniqueConstraint(
            "organization_id", "project_id", "epoch", "receipt_id",
            name="uq_rt_journal_epoch_receipt",
        ),
        sa.UniqueConstraint(
            "receipt_id",
            name="uq_rt_journal_receipt",
        ),
        sa.CheckConstraint(
            "epoch = 1 AND from_epoch = 0 AND from_mode = 'V1' AND to_mode = 'V2_ACTIVE' AND "
            "previous_journal_epoch IS NULL AND membership_version > 0 AND adoption_sha256 = "
            "'4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945'",
            name="ck_rt_journal_initial",
        ),
        sa.CheckConstraint(
            "set_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_set_sha256",
        ),
        sa.CheckConstraint(
            "line_versions_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_line_versions_sha256",
        ),
        sa.CheckConstraint(
            "case_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_case_sha256",
        ),
        sa.CheckConstraint(
            "preview_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_preview_sha256",
        ),
        sa.CheckConstraint(
            "adoption_sha256 ~ '^[0-9a-f]{64}$'", name="ck_rt_journal_adoption_sha256",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_journal_project", ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id", "seal_id"],
            ["project_asset_review_seals.organization_id", "project_asset_review_seals.project_id", "project_asset_review_seals.id"],
            name="fk_rt_journal_seal", ondelete="RESTRICT",
        ),
        comment=OWNERSHIP,
    )
    op.create_index("ix_rt_receipt_actor_command", "price_work_command_receipts",
                    ["organization_id", "project_id", "actor_user_id", "namespace", "command_id"])
    op.create_foreign_key(
        "fk_rt_policy_current_journal", POLICY, "project_case_policy_journal",
        ["organization_id", "project_id", "current_journal_epoch"],
        ["organization_id", "project_id", "epoch"],
        deferrable=True, initially="DEFERRED",
    )
    op.create_foreign_key(
        "fk_rt_receipt_journal", "price_work_command_receipts", "project_case_policy_journal",
        ["organization_id", "project_id", "outcome_epoch", "id"],
        ["organization_id", "project_id", "epoch", "receipt_id"],
        deferrable=True, initially="DEFERRED",
    )
    op.create_foreign_key(
        "fk_rt_journal_policy", "project_case_policy_journal", "project_case_policy",
        ["organization_id", "project_id", "epoch"],
        ["organization_id", "project_id", "epoch"],
        deferrable=True, initially="DEFERRED",
    )
    op.create_foreign_key(
        "fk_rt_journal_receipt", "project_case_policy_journal", "price_work_command_receipts",
        ["organization_id", "project_id", "receipt_id"],
        ["organization_id", "project_id", "id"],
        deferrable=True, initially="DEFERRED",
    )
    op.drop_constraint("ck_rt_case_policy_dormant", POLICY, type_="check")
    op.create_check_constraint(
        "ck_rt_case_policy_initial_transition", POLICY,
        "(mode = 'V1' AND epoch = 0 AND row_version = 1 AND current_journal_epoch IS NULL) "
        "OR (mode = 'V2_ACTIVE' AND epoch = 1 AND row_version = 2 AND current_journal_epoch "
        "IS NOT NULL AND current_journal_epoch = 1)",
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT version_num FROM alembic_version")) != revision:
        raise RuntimeError("Expected the initial integrated case migration")
    for table in (POLICY, *TABLES):
        connection.execute(sa.text(f"LOCK TABLE ONLY {table} IN ACCESS EXCLUSIVE MODE"))
    _require_owned_pristine_schema(connection)
    if connection.scalar(sa.text(f"SELECT EXISTS (SELECT FROM {POLICY} WHERE ({DORMANT}) IS NOT TRUE)")):
        raise RuntimeError("Case policy retains a durable transition")
    for table in TABLES:
        if connection.scalar(sa.text(f"SELECT EXISTS (SELECT FROM {table})")):
            raise RuntimeError("Case cutover tables are not pristine")
    op.drop_constraint("ck_rt_case_policy_initial_transition", POLICY, type_="check")
    op.drop_constraint("fk_rt_journal_receipt", "project_case_policy_journal", type_="foreignkey")
    op.drop_constraint("fk_rt_journal_policy", "project_case_policy_journal", type_="foreignkey")
    op.drop_constraint("fk_rt_receipt_journal", "price_work_command_receipts", type_="foreignkey")
    op.drop_constraint("fk_rt_policy_current_journal", POLICY, type_="foreignkey")
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_constraint("uq_rt_policy_scope_epoch", POLICY, type_="unique")
    op.create_check_constraint("ck_rt_case_policy_dormant", POLICY, DORMANT)


# The revision owns only these exact catalog objects.
EXPECTED_CONSTRAINTS = {
    "project_case_policy": {
        "ck_rt_case_policy_initial_transition",
        "fk_rt_case_policy_project",
        "fk_rt_policy_current_journal",
        "pk_rt_case_policy",
        "uq_rt_policy_scope_epoch",
    },
    "project_case_cutover_admissions": {
        "ck_rt_admission_auth_incarnation_sha256",
        "ck_rt_admission_initial",
        "ck_rt_admission_preview_sha256",
        "fk_rt_admission_actor",
        "fk_rt_admission_project",
        "fk_rt_admission_session",
        "pk_rt_admission",
        "uq_rt_admission_invocation",
    },
    "price_work_command_receipts": {
        "ck_rt_receipt_auth_incarnation_sha256",
        "ck_rt_receipt_initial",
        "ck_rt_receipt_preview_sha256",
        "ck_rt_receipt_request_sha256",
        "fk_rt_receipt_actor",
        "fk_rt_receipt_admission",
        "fk_rt_receipt_audit",
        "fk_rt_receipt_journal",
        "fk_rt_receipt_project",
        "fk_rt_receipt_session",
        "pk_rt_receipt",
        "uq_rt_receipt_actor_session",
        "uq_rt_receipt_admission",
        "uq_rt_receipt_audit",
        "uq_rt_receipt_command",
        "uq_rt_receipt_scope",
    },
    "project_case_policy_journal": {
        "ck_rt_journal_adoption_sha256",
        "ck_rt_journal_case_sha256",
        "ck_rt_journal_initial",
        "ck_rt_journal_line_versions_sha256",
        "ck_rt_journal_preview_sha256",
        "ck_rt_journal_set_sha256",
        "fk_rt_journal_policy",
        "fk_rt_journal_project",
        "fk_rt_journal_receipt",
        "fk_rt_journal_seal",
        "pk_rt_journal",
        "uq_rt_journal_epoch_receipt",
        "uq_rt_journal_receipt",
    },
}
EXPECTED_COLUMNS = {
    "project_case_policy": (
        ("organization_id", "uuid", True, False),
        ("project_id", "uuid", True, False),
        ("mode", "text", True, False),
        ("epoch", "bigint", True, False),
        ("row_version", "bigint", True, False),
        ("current_journal_epoch", "bigint", False, False),
        ("updated_at", "timestamp with time zone", True, False),
    ),
    "project_case_cutover_admissions": (
        ("organization_id", "uuid", True, False),
        ("project_id", "uuid", True, False),
        ("id", "uuid", True, False),
        ("cohort_kind", "text", True, False),
        ("actor_user_id", "uuid", True, False),
        ("session_id", "uuid", True, False),
        ("auth_session_id", "uuid", True, False),
        ("auth_incarnation_sha256", "character(64)", True, False),
        ("expected_policy_row_version", "bigint", True, False),
        ("expected_project_row_version", "bigint", True, False),
        ("preview_sha256", "character(64)", True, False),
        ("created_at", "timestamp with time zone", True, False),
    ),
    "price_work_command_receipts": (
        ("id", "uuid", True, False),
        ("organization_id", "uuid", True, False),
        ("project_id", "uuid", True, False),
        ("namespace", "text", True, False),
        ("command_id", "uuid", True, False),
        ("contract_version", "text", True, False),
        ("operation", "text", True, False),
        ("target_kind", "text", True, False),
        ("target_id", "uuid", True, False),
        ("invocation_epoch", "bigint", True, False),
        ("admission_id", "uuid", True, False),
        ("actor_user_id", "uuid", True, False),
        ("session_id", "uuid", True, False),
        ("auth_session_id", "uuid", True, False),
        ("auth_incarnation_sha256", "character(64)", True, False),
        ("expected_policy_row_version", "bigint", True, False),
        ("expected_project_row_version", "bigint", True, False),
        ("preview_sha256", "character(64)", True, False),
        ("request_sha256", "character(64)", True, False),
        ("outcome_version", "bigint", True, False),
        ("outcome_policy_mode", "text", True, False),
        ("outcome_epoch", "bigint", True, False),
        ("outcome_policy_row_version", "bigint", True, False),
        ("outcome_project_row_version", "bigint", True, False),
        ("audit_id", "uuid", True, False),
        ("created_at", "timestamp with time zone", True, False),
    ),
    "project_case_policy_journal": (
        ("organization_id", "uuid", True, False),
        ("project_id", "uuid", True, False),
        ("epoch", "bigint", True, False),
        ("from_epoch", "bigint", True, False),
        ("from_mode", "text", True, False),
        ("to_mode", "text", True, False),
        ("previous_journal_epoch", "bigint", False, False),
        ("receipt_id", "uuid", True, False),
        ("seal_id", "uuid", True, False),
        ("membership_version", "bigint", True, False),
        ("set_sha256", "character(64)", True, False),
        ("line_versions_sha256", "character(64)", True, False),
        ("case_sha256", "character(64)", True, False),
        ("preview_sha256", "character(64)", True, False),
        ("adoption_sha256", "character(64)", True, False),
        ("created_at", "timestamp with time zone", True, False),
    ),
}


def _require_owned_pristine_schema(connection) -> None:
    definitions = {}
    for table, constraints in EXPECTED_CONSTRAINTS.items():
        ownership = POLICY_OWNERSHIP if table == POLICY else OWNERSHIP
        params = {"table": f"public.{table}", "ownership": ownership}
        owned = connection.execute(sa.text("""
            SELECT c.relkind = 'r' AND NOT c.relispartition AND NOT c.relrowsecurity
              AND pg_get_userbyid(relowner) = current_user
              AND obj_description(oid, 'pg_class') = :ownership
              AND NOT EXISTS (SELECT FROM pg_inherits WHERE c.oid IN (inhrelid, inhparent))
              AND NOT EXISTS (SELECT FROM pg_trigger WHERE tgrelid = c.oid AND NOT tgisinternal)
            FROM pg_class c WHERE c.oid = to_regclass(:table)
        """), params).scalar_one_or_none()
        actual = connection.execute(sa.text("""
            SELECT conname, convalidated, pg_get_constraintdef(oid)
            FROM pg_constraint WHERE conrelid = to_regclass(:table) ORDER BY conname
        """), params).all()
        columns = connection.execute(sa.text("""
            SELECT attname, format_type(atttypid, atttypmod), attnotnull, atthasdef
            FROM pg_attribute
            WHERE attrelid = to_regclass(:table) AND attnum > 0 AND NOT attisdropped
            ORDER BY attnum
        """), params).all()
        indexes = connection.execute(sa.text("""
            SELECT c.relname, pg_get_indexdef(c.oid), i.indisvalid, i.indisready, i.indisunique
            FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid
            WHERE i.indrelid = to_regclass(:table) ORDER BY c.relname
        """), params).all()
        expected_indexes = {name for name in constraints if name.startswith(("pk_", "uq_"))}
        if table == "price_work_command_receipts":
            expected_indexes.add("ix_rt_receipt_actor_command")
        if (not owned or {(name, valid) for name, valid, _ in actual} != {(name, True) for name in constraints}
                or tuple(columns) != EXPECTED_COLUMNS[table] or {row[0] for row in indexes} != expected_indexes):
            raise RuntimeError(f"Unexpected owned case cutover catalog on {table}")
        definitions[table] = {
            "constraints": [(name, definition) for name, _, definition in actual],
            "indexes": [tuple(row) for row in indexes],
        }
    actual_digest = sha256(json.dumps(definitions, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if actual_digest != CATALOG_SHA256:
        raise RuntimeError("Case cutover constraint or index definitions were altered")
