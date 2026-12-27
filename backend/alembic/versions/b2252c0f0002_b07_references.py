"""Append-only supplier reference snapshots. Application grants belong to provisioning."""
from hashlib import sha256

from alembic import op

revision = "b2252c0f0002"
down_revision = "b2252c0f0001"


_TABLES = ("b07_reference_set", "b07_reference_item")


def _catalog_marker(db, table):
    # Record the definitions created by this migration, before provisioning grants.
    definition = db.exec_driver_sql("""
        SELECT jsonb_build_array(
            c.oid, c.relowner, c.relkind, c.relpersistence, c.relrowsecurity, c.relforcerowsecurity,
            c.reloptions, c.relhasrules, c.relispartition,
            ARRAY(SELECT jsonb_build_array(a.attname, a.atttypid, a.atttypmod, a.attnotnull, a.attcollation,
                             a.attidentity, a.attgenerated, a.attisdropped, a.attacl,
                             pg_get_expr(d.adbin, d.adrelid))
                  FROM pg_attribute a LEFT JOIN pg_attrdef d
                    ON (a.attrelid, a.attnum) = (d.adrelid, d.adnum)
                  WHERE a.attrelid = c.oid AND a.attnum > 0 ORDER BY a.attnum),
            ARRAY(SELECT jsonb_build_array(conname, pg_get_constraintdef(oid), convalidated)
                  FROM pg_constraint WHERE conrelid = c.oid ORDER BY conname),
            ARRAY(SELECT jsonb_build_array(pg_get_indexdef(indexrelid), indisvalid, indisready)
                  FROM pg_index WHERE indrelid = c.oid ORDER BY indexrelid),
            ARRAY(SELECT pg_get_triggerdef(oid) FROM pg_trigger
                  WHERE tgrelid = c.oid AND NOT tgisinternal ORDER BY oid),
            ARRAY(SELECT polname FROM pg_policy WHERE polrelid = c.oid ORDER BY oid),
            ARRAY(SELECT inhrelid FROM pg_inherits WHERE inhparent = c.oid ORDER BY inhrelid)
        )::text FROM pg_class c WHERE c.oid = to_regclass(%s)
    """, ("public." + table,)).scalar_one()
    return revision + ":" + sha256(definition.encode()).hexdigest()


def upgrade():
    op.execute("""
CREATE TABLE public.b07_reference_set (
    organization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    group_id uuid NOT NULL,
    group_revision uuid NOT NULL,
    slot_id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    document_id uuid NOT NULL,
    returned_revision_id uuid NOT NULL,
    admitted_receipt_id uuid NOT NULL,
    confirm_event_id uuid NOT NULL,
    command_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    session_id uuid NOT NULL,
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    sent_sha256 text NOT NULL CHECK (sent_sha256 ~ '^[0-9a-f]{64}$'),
    grid_sha256 text NOT NULL CHECK (grid_sha256 ~ '^[0-9a-f]{64}$'),
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    receipt_sha256 text NOT NULL CHECK (receipt_sha256 ~ '^[0-9a-f]{64}$'),
    line_count integer NOT NULL CHECK (line_count BETWEEN 1 AND 150),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (organization_id, project_id, id),
    UNIQUE (organization_id, project_id, group_id, slot_id, document_id, returned_revision_id),
    UNIQUE (organization_id, project_id, command_id),
    UNIQUE (confirm_event_id),
    FOREIGN KEY (organization_id, project_id, document_id, returned_revision_id)
        REFERENCES document_revisions(organization_id, project_id, document_id, id),
    FOREIGN KEY (organization_id, actor_id, project_id, confirm_event_id)
        REFERENCES audit_events(organization_id, actor_user_id, entity_id, id),
    FOREIGN KEY (organization_id, actor_id, project_id, admitted_receipt_id)
        REFERENCES audit_events(organization_id, actor_user_id, entity_id, id)
)
""")
    op.execute("""
CREATE TABLE public.b07_reference_item (
    organization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    set_id uuid NOT NULL,
    line_id uuid NOT NULL,
    match_sha256 text NOT NULL CHECK (match_sha256 ~ '^[0-9a-f]{64}$'),
    terms_sha256 text NOT NULL CHECK (terms_sha256 ~ '^[0-9a-f]{64}$'),
    source_line_sha256 text NOT NULL CHECK (source_line_sha256 ~ '^[0-9a-f]{64}$'),
    canonical_asset_id uuid, variant_id uuid, technical_spec_version_id uuid,
    unit text NOT NULL CHECK (length(unit) > 0),
    currency text NOT NULL CHECK (currency = 'VND'),
    unit_price_vnd bigint NOT NULL CHECK (unit_price_vnd BETWEEN 1 AND 999999999999999999),
    PRIMARY KEY (organization_id, project_id, set_id, line_id),
    FOREIGN KEY (organization_id, project_id, set_id) REFERENCES public.b07_reference_set(organization_id, project_id, id),
    FOREIGN KEY (project_id, line_id) REFERENCES project_asset_lines(project_id, id)
)
""")
    op.execute("""
CREATE INDEX ix_b07_match ON public.b07_reference_item (organization_id, match_sha256)
""")
    if not op.get_context().as_sql:
        db = op.get_bind()
        for table in _TABLES:
            marker = _catalog_marker(db, table)
            db.exec_driver_sql(f"COMMENT ON TABLE public.{table} IS '{marker}'")


def downgrade():
    if op.get_context().as_sql:
        raise RuntimeError("B07 downgrade requires a live catalog")
    db = op.get_bind()
    if (db.dialect.name != "postgresql" or db.dialect.server_version_info[0] != 16
            or db.get_isolation_level() != "READ COMMITTED"):
        raise RuntimeError("B07 downgrade requires PostgreSQL 16 READ COMMITTED")
    db.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
    db.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
    versions = db.exec_driver_sql("SELECT version_num FROM public.alembic_version FOR UPDATE")
    if versions.scalars().all() != [revision]:
        raise RuntimeError("Unexpected B07 revision")
    db.exec_driver_sql("LOCK TABLE ONLY public.b07_reference_set, ONLY public.b07_reference_item "
                       "IN ACCESS EXCLUSIVE MODE")
    for table in _TABLES:
        marker, grants = db.exec_driver_sql("""
            SELECT obj_description(c.oid, 'pg_class'),
                   EXISTS (SELECT FROM aclexplode(c.relacl) a WHERE a.grantee <> c.relowner)
            FROM pg_class c WHERE c.oid = to_regclass(%s)
              AND c.relowner = current_user::regrole AND NOT c.relrowsecurity
        """, ("public." + table,)).one_or_none() or (None, False)
        if not marker or marker != _catalog_marker(db, table):
            raise RuntimeError(f"Unexpected B07 catalog: {table}")
        if db.exec_driver_sql(f"SELECT EXISTS (SELECT FROM ONLY public.{table})").scalar_one():
            raise RuntimeError(f"B07 retains history: {table}")
        if grants:
            raise RuntimeError(f"Unexpected B07 grants: {table}")
    op.execute("DROP TABLE public.b07_reference_item")
    op.execute("DROP TABLE public.b07_reference_set")
