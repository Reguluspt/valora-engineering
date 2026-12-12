"""Persist the internal RT-B.1 Group/Trio facts and immutable command receipts."""

from hashlib import sha256
import json

from alembic import context, op
import sqlalchemy as sa

revision = "b1252c0f0001"
down_revision = "a3252c0f0001"
branch_labels = None
depends_on = None

_OWNERSHIP = "Owned by Alembic revision b1252c0f0001: internal Group/Trio"
_REVERSE_FKS = ("rt_b1_fk_receipt_expected", "rt_b1_fk_receipt_result")
_TABLES = (
    "project_supplier_group_admissions",
    "supplier_group_command_receipts",
    "project_supplier_group_revisions",
    "project_supplier_group_snapshots",
    "project_supplier_group_members",
    "project_supplier_group_slots",
)

_DDL = (
    """
    CREATE TABLE public.project_supplier_group_admissions (
        epoch BIGINT NOT NULL,
        cutover_receipt_id UUID NOT NULL,
        cohort_kind TEXT NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b1_pk_admission PRIMARY KEY (organization_id, project_id, epoch),
        CONSTRAINT rt_b1_fk_admission_cutover FOREIGN KEY(organization_id, project_id, epoch, cutover_receipt_id) REFERENCES public.project_case_policy_journal (organization_id, project_id, epoch, receipt_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_ck_admission_epoch CHECK (epoch = 1),
        CONSTRAINT rt_b1_ck_admission_cohort CHECK (cohort_kind = 'SYNTHETIC_NO_QUOTE_GROUP_TRIO')
    )
    """,
    """
    CREATE TABLE public.supplier_group_command_receipts (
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
        request_sha256 CHAR(64) NOT NULL,
        invocation_binding JSONB NOT NULL,
        expected_policy_row_version BIGINT NOT NULL,
        expected_project_row_version BIGINT NOT NULL,
        expected_group_revision_id UUID,
        expected_group_revision_no BIGINT NOT NULL,
        outcome_version BIGINT NOT NULL,
        result_revision_id UUID NOT NULL,
        outcome_binding JSONB NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        audit_id UUID NOT NULL,
        audit_entity_id UUID NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b1_pk_receipt PRIMARY KEY (id),
        CONSTRAINT rt_b1_uq_receipt_command UNIQUE (namespace, command_id),
        CONSTRAINT rt_b1_uq_receipt_scope UNIQUE (organization_id, project_id, id),
        CONSTRAINT rt_b1_uq_receipt_actor_session UNIQUE (organization_id, project_id, actor_user_id, session_id, id),
        CONSTRAINT rt_b1_uq_receipt_audit UNIQUE (audit_id),
        CONSTRAINT rt_b1_fk_receipt_project FOREIGN KEY(organization_id, project_id) REFERENCES public.projects (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_receipt_actor FOREIGN KEY(organization_id, actor_user_id) REFERENCES public.users (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_receipt_session FOREIGN KEY(project_id, actor_user_id, session_id) REFERENCES public.workbench_sessions (project_id, user_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_receipt_epoch FOREIGN KEY(organization_id, project_id, invocation_epoch) REFERENCES public.project_case_policy_journal (organization_id, project_id, epoch) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_receipt_audit FOREIGN KEY(organization_id, actor_user_id, audit_entity_id, audit_id) REFERENCES public.audit_events (organization_id, actor_user_id, entity_id, id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
        CONSTRAINT rt_b1_ck_receipt_audit_entity CHECK (audit_entity_id = project_id),
        CONSTRAINT rt_b1_ck_receipt_group_cas CHECK (expected_group_revision_no >= 0 AND (expected_group_revision_no = 0) = (expected_group_revision_id IS NULL)),
        CONSTRAINT rt_b1_ck_receipt_versions CHECK (invocation_epoch = 1 AND expected_policy_row_version = 2 AND expected_project_row_version > 0 AND outcome_version = 1),
        CONSTRAINT rt_b1_ck_receipt_operation CHECK (namespace = 'supplier-group' AND contract_version = 'supplier-group-v2' AND operation IN ('set_partition', 'replace_slot')),
        CONSTRAINT rt_b1_ck_receipt_bindings CHECK (jsonb_typeof(invocation_binding) = 'object' AND jsonb_typeof(outcome_binding) = 'object'),
        CONSTRAINT rt_b1_ck_receipt_auth_incarnation_sha256 CHECK (auth_incarnation_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b1_ck_receipt_request_sha256 CHECK (request_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_supplier_group_revisions (
        id UUID NOT NULL,
        epoch BIGINT NOT NULL,
        revision_no BIGINT NOT NULL,
        predecessor_id UUID,
        seal_id UUID NOT NULL,
        membership_version BIGINT NOT NULL,
        set_sha256 CHAR(64) NOT NULL,
        price_work_confirmation_id UUID NOT NULL,
        price_work_sha256 CHAR(64) NOT NULL,
        partition_sha256 CHAR(64) NOT NULL,
        grouping_sha256 CHAR(64) NOT NULL,
        actor_user_id UUID NOT NULL,
        session_id UUID NOT NULL,
        receipt_id UUID NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b1_pk_revision PRIMARY KEY (organization_id, project_id, id),
        CONSTRAINT rt_b1_uq_revision_number UNIQUE (organization_id, project_id, revision_no),
        CONSTRAINT rt_b1_uq_revision_predecessor UNIQUE (organization_id, project_id, predecessor_id),
        CONSTRAINT rt_b1_uq_revision_receipt UNIQUE (receipt_id),
        CONSTRAINT rt_b1_uq_revision_result UNIQUE (organization_id, project_id, id, receipt_id),
        CONSTRAINT rt_b1_uq_revision_confirmation UNIQUE (organization_id, project_id, id, price_work_confirmation_id),
        CONSTRAINT rt_b1_uq_revision_cas UNIQUE (organization_id, project_id, id, revision_no),
        CONSTRAINT rt_b1_fk_revision_project FOREIGN KEY(organization_id, project_id) REFERENCES public.projects (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_actor FOREIGN KEY(organization_id, actor_user_id) REFERENCES public.users (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_session FOREIGN KEY(project_id, actor_user_id, session_id) REFERENCES public.workbench_sessions (project_id, user_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_admission FOREIGN KEY(organization_id, project_id, epoch) REFERENCES public.project_supplier_group_admissions (organization_id, project_id, epoch) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_epoch FOREIGN KEY(organization_id, project_id, epoch) REFERENCES public.project_case_policy_journal (organization_id, project_id, epoch) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_predecessor FOREIGN KEY(organization_id, project_id, predecessor_id) REFERENCES public.project_supplier_group_revisions (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_seal FOREIGN KEY(organization_id, project_id, seal_id) REFERENCES public.project_asset_review_seals (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_confirmation FOREIGN KEY(organization_id, project_id, price_work_confirmation_id) REFERENCES public.project_price_work_confirmations (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_revision_receipt FOREIGN KEY(organization_id, project_id, actor_user_id, session_id, receipt_id) REFERENCES public.supplier_group_command_receipts (organization_id, project_id, actor_user_id, session_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_ck_revision_versions CHECK (epoch = 1 AND revision_no > 0 AND membership_version > 0),
        CONSTRAINT rt_b1_ck_revision_predecessor CHECK ((revision_no = 1) = (predecessor_id IS NULL) AND predecessor_id IS DISTINCT FROM id),
        CONSTRAINT rt_b1_ck_revision_set_sha256 CHECK (set_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b1_ck_revision_price_work_sha256 CHECK (price_work_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b1_ck_revision_partition_sha256 CHECK (partition_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b1_ck_revision_grouping_sha256 CHECK (grouping_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_supplier_group_snapshots (
        revision_id UUID NOT NULL,
        group_id UUID NOT NULL,
        group_ordinal BIGINT NOT NULL,
        group_name TEXT NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b1_pk_snapshot PRIMARY KEY (organization_id, project_id, revision_id, group_id),
        CONSTRAINT rt_b1_uq_snapshot_ordinal UNIQUE (organization_id, project_id, revision_id, group_ordinal),
        CONSTRAINT rt_b1_fk_snapshot_revision FOREIGN KEY(organization_id, project_id, revision_id) REFERENCES public.project_supplier_group_revisions (organization_id, project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_ck_snapshot_ordinal CHECK (group_ordinal > 0),
        CONSTRAINT rt_b1_ck_snapshot_name CHECK (group_name ~ '[^[:space:]]' AND char_length(group_name) <= 255)
    )
    """,
    """
    CREATE TABLE public.project_supplier_group_members (
        revision_id UUID NOT NULL,
        line_id UUID NOT NULL,
        group_id UUID NOT NULL,
        price_work_confirmation_id UUID NOT NULL,
        grouping_input_sha256 CHAR(64) NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b1_pk_member PRIMARY KEY (organization_id, project_id, revision_id, line_id),
        CONSTRAINT rt_b1_fk_member_snapshot FOREIGN KEY(organization_id, project_id, revision_id, group_id) REFERENCES public.project_supplier_group_snapshots (organization_id, project_id, revision_id, group_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_member_revision_confirmation FOREIGN KEY(organization_id, project_id, revision_id, price_work_confirmation_id) REFERENCES public.project_supplier_group_revisions (organization_id, project_id, id, price_work_confirmation_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_member_confirmation_line FOREIGN KEY(organization_id, project_id, price_work_confirmation_id, line_id) REFERENCES public.project_price_work_confirmation_lines (organization_id, project_id, confirmation_id, line_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_member_project_line FOREIGN KEY(project_id, line_id) REFERENCES public.project_asset_lines (project_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_ck_member_grouping_input_sha256 CHECK (grouping_input_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    CREATE TABLE public.project_supplier_group_slots (
        revision_id UUID NOT NULL,
        group_id UUID NOT NULL,
        slot_ordinal BIGINT NOT NULL,
        slot_id UUID NOT NULL,
        supplier_id UUID NOT NULL,
        supplier_row_version BIGINT NOT NULL,
        legal_key_sha256 CHAR(64) NOT NULL,
        issuer_sha256 CHAR(64) NOT NULL,
        legal_name_snapshot TEXT NOT NULL,
        organization_id UUID NOT NULL,
        project_id UUID NOT NULL,
        CONSTRAINT rt_b1_pk_slot PRIMARY KEY (organization_id, project_id, revision_id, group_id, slot_ordinal),
        CONSTRAINT rt_b1_uq_slot_identity UNIQUE (organization_id, project_id, revision_id, slot_id),
        CONSTRAINT rt_b1_uq_slot_supplier UNIQUE (organization_id, project_id, revision_id, group_id, supplier_id),
        CONSTRAINT rt_b1_uq_slot_legal_key UNIQUE (organization_id, project_id, revision_id, group_id, legal_key_sha256),
        CONSTRAINT rt_b1_fk_slot_snapshot FOREIGN KEY(organization_id, project_id, revision_id, group_id) REFERENCES public.project_supplier_group_snapshots (organization_id, project_id, revision_id, group_id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_fk_slot_supplier FOREIGN KEY(organization_id, supplier_id) REFERENCES public.suppliers (organization_id, id) ON DELETE RESTRICT,
        CONSTRAINT rt_b1_ck_slot_ordinal CHECK (slot_ordinal IN (1, 2, 3)),
        CONSTRAINT rt_b1_ck_slot_version CHECK (supplier_row_version > 0),
        CONSTRAINT rt_b1_ck_slot_legal_name CHECK (legal_name_snapshot ~ '[^[:space:]]'),
        CONSTRAINT rt_b1_ck_slot_legal_key_sha256 CHECK (legal_key_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT rt_b1_ck_slot_issuer_sha256 CHECK (issuer_sha256 ~ '^[0-9a-f]{64}$')
    )
    """,
    """
    ALTER TABLE public.supplier_group_command_receipts ADD CONSTRAINT rt_b1_fk_receipt_expected FOREIGN KEY(organization_id, project_id, expected_group_revision_id, expected_group_revision_no) REFERENCES public.project_supplier_group_revisions (organization_id, project_id, id, revision_no) ON DELETE RESTRICT
    """,
    """
    ALTER TABLE public.supplier_group_command_receipts ADD CONSTRAINT rt_b1_fk_receipt_result FOREIGN KEY(organization_id, project_id, result_revision_id, id) REFERENCES public.project_supplier_group_revisions (organization_id, project_id, id, receipt_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
    """,
    """
    CREATE INDEX rt_b1_ix_receipt_history ON public.supplier_group_command_receipts (organization_id, project_id, actor_user_id, namespace, command_id)
    """,
)

# Folded PostgreSQL 16 definitions of the six owned tables, excluding ACLs granted by provisioning.
_FINGERPRINTS = {
    "project_supplier_group_admissions": "85f0816fc31e6cad43478941ef37cfea9e25bea0084938752be1f5dd59efb343",
    "supplier_group_command_receipts": "47f9d714488fad8f9751ca82eb66bf32c9d487896233fc3521775f76b4cee7cd",
    "project_supplier_group_revisions": "b47a614805d75562df41785d8834bb48f3fefea8cf60aebfd3c1f454c97f5863",
    "project_supplier_group_snapshots": "8d15d584c018b78a1ae52eea2c24c6ea76b6dc2ea0b7b55e34dfec82969ff1e6",
    "project_supplier_group_members": "3b2006697a99d5eb89769dfdf8347c03baa8972262fbccb71a38b86ba02ec2a2",
    "project_supplier_group_slots": "203f18f6e91399524523e7fa601209c1d5b89d51e31ef5e962642f0d3949715d",
}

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
                                          WHERE oid = 'public.project_price_work_confirmations'::regclass),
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
        raise RuntimeError("RT-B.1 requires PostgreSQL 16")
    if db.execute(sa.text("SELECT version_num FROM public.alembic_version")).scalars().all() != [expected]:
        raise RuntimeError("RT-B.1 requires its exact Alembic revision boundary")
    return db


def upgrade():
    if not context.is_offline_mode():
        _require_revision(down_revision)
    for statement in _DDL:
        op.execute(statement.strip())
    for table in _TABLES:
        op.execute(f"COMMENT ON TABLE public.{table} IS '{_OWNERSHIP}'")


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("RT-B.1 downgrade requires a live catalog and history proof")
    db = _require_revision(revision)
    if db.get_isolation_level() != "READ COMMITTED":
        raise RuntimeError("RT-B.1 downgrade requires a fresh read-committed catalog snapshot after locking")
    db.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
    db.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
    locked = ", ".join(f"ONLY public.{table}" for table in sorted(_TABLES))
    db.exec_driver_sql(f"LOCK TABLE {locked} IN ACCESS EXCLUSIVE MODE")
    search_path, quote_identifiers = db.exec_driver_sql(
        "SELECT current_setting('search_path'), current_setting('quote_all_identifiers')"
    ).one()
    db.exec_driver_sql("SET LOCAL search_path TO pg_catalog, pg_temp")
    db.exec_driver_sql("SET LOCAL quote_all_identifiers TO off")
    for table, actual in _catalog_fingerprints(db).items():
        if actual != _FINGERPRINTS.get(table):
            raise RuntimeError(f"Unexpected RT-B.1 catalog definition: {table}")
    dependency = _catalog_query(db, _DEPENDENCIES).scalar()
    if dependency is not None:
        raise RuntimeError(f"Unexpected RT-B.1 catalog dependency: {dependency}")
    for table in _TABLES:
        if db.exec_driver_sql(f"SELECT EXISTS (SELECT 1 FROM ONLY public.{table})").scalar_one():
            raise RuntimeError(f"RT-B.1 retains Group/Trio history: {table}")
    db.execute(sa.text("SELECT set_config('search_path', :path, true), "
                       "set_config('quote_all_identifiers', :quote, true)"),
               {"path": search_path, "quote": quote_identifiers})
    for name in _REVERSE_FKS:
        op.drop_constraint(name, _TABLES[1], schema="public", type_="foreignkey")
    for table in reversed(_TABLES):
        op.drop_table(table, schema="public")
