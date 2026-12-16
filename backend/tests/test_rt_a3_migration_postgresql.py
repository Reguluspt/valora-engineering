"""RT-A.3 catalog, downgrade ownership and ordinary append-only rights."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationStep
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import create_engine, event, insert, inspect, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.modules.project_master_data.models import OrganizationProfile, Project, User, WorkbenchSession
from app.modules.project_master_data.price_work_models import (
    PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair,
    PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput, PriceWorkSourceRetirement,
    PriceWorkSourceRevision,
)
from tests.test_rt_a2_cutover_postgresql import _a3_guard, _verify_a3_connection, roles as _roles
from tests.rt_b1_pg_lanes import A3, B1, lane
from tests.rt_b2_pg_lanes import B2, predecessor_migration_bytes, verify_predecessor_prefix

roles = _roles


def test_successor_catalog_matches_mapped_price_work_facts(roles):
    with roles[0].connect() as connection:
        assert connection.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one() == "a3252c0f0001"
        catalog = inspect(connection)
        for model in (
            PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair,
            PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput, PriceWorkSourceRetirement,
            PriceWorkSourceRevision,
        ):
            table = model.__table__
            columns = catalog.get_columns(table.name, schema="public")
            assert {column["name"]: column["nullable"] for column in columns} == {
                column.name: column.nullable for column in table.columns
            }
            assert catalog.get_pk_constraint(table.name, schema="public")["constrained_columns"] == list(
                table.primary_key.columns.keys()
            )
            actual = {fk["name"]: (fk["constrained_columns"], fk["referred_columns"], fk["referred_table"],
                                   fk["options"].get("ondelete"), fk["options"].get("deferrable", False))
                      for fk in catalog.get_foreign_keys(table.name, schema="public")}
            expected = {fk.name: ([element.parent.name for element in fk.elements],
                                  [element.column.name for element in fk.elements], fk.referred_table.name,
                                  fk.ondelete, bool(fk.deferrable))
                        for fk in table.foreign_key_constraints}
            assert actual == expected
        for name in ("asset_review_command_receipts", "asset_workbench_command_receipts"):
            columns = {column["name"]: column["nullable"] for column in catalog.get_columns(name, schema="public")}
            assert all(columns[field] for field in (
                "invocation_epoch", "auth_session_id", "auth_incarnation_sha256", "invocation_binding", "audit_id"
            ))


def test_successor_ordinary_price_work_tables_remain_append_only(roles):
    _, app, fixture, observer = roles
    statements = ("UPDATE public.project_price_work_source_revisions SET source_version=2 WHERE false",
                  "DELETE FROM public.project_price_work_source_revisions WHERE false",
                  "TRUNCATE public.project_price_work_source_revisions")
    if app.url.username in {"rt_a3_app", "rt_b1_app"}:
        for statement in statements:
            with pytest.raises(DBAPIError) as denied, app.begin() as conn:
                conn.execute(text(statement))
            assert denied.value.orig.sqlstate == "42501"
        for candidate in (fixture, observer):
            with pytest.raises(DBAPIError) as denied, candidate.begin() as conn:
                conn.execute(text("SELECT id FROM public.project_price_work_source_revisions WHERE false"))
            assert denied.value.orig.sqlstate == "42501"
    with app.connect() as conn:
        conn.execute(text("SELECT id FROM public.project_price_work_source_revisions WHERE false")).all()


_PARENT = "a2252c0f0001"
_SUCCESSOR = "a3252c0f0001"
_HISTORY_INDEX_DDL = (
    "CREATE INDEX rt_a3_ix_receipt_history ON public.price_work_business_command_receipts "
    "USING btree (organization_id, project_id, actor_user_id, namespace, command_id)"
)


@pytest.fixture(scope="module")
def migration_scripts(tmp_path_factory):
    config = Config()
    source = Path(__file__).resolve().parents[1] / "alembic"
    config.set_main_option("script_location", str(source))
    if lane() is not None:
        assert lane() == "a3"
        verify_predecessor_prefix()
        original = ScriptDirectory.from_config(config)
        assert original.get_heads() == [B2]
        assert original.get_revision(B2).down_revision == B1 and original.get_revision(B1).down_revision == A3
        assert len(list(original.walk_revisions())) == 67
        prefix = tmp_path_factory.mktemp("rt-a3-alembic")
        scripts = [Path(step.path) for step in original.iterate_revisions(A3, "base")]
        assert len(scripts) == 65
        for script in scripts:
            (prefix / script.name).write_bytes(predecessor_migration_bytes(script))
        config.set_main_option("path_separator", "os")
        config.set_main_option("version_locations", str(prefix))
    scripts = ScriptDirectory.from_config(config)
    revision = scripts.get_revision(_SUCCESSOR)
    assert scripts.get_heads() == [_SUCCESSOR] and revision.down_revision == _PARENT
    return config, scripts, revision


def _migrate(connection, migration_scripts, *, downgrade=False):
    config, scripts, revision = migration_scripts
    step = MigrationStep.downgrade_from_script if downgrade else MigrationStep.upgrade_from_script
    with EnvironmentContext(config, scripts, fn=lambda *_: [step(scripts.revision_map, revision)]) as env:
        env.configure(connection=connection)
        env.run_migrations()


@contextmanager
def _roundtrip_connection(migrator):
    if migrator.url.username != "rt_a3_migrator":
        with migrator.connect() as connection:
            yield connection
        return

    # The approved predecessor database has no A3 facts. The existing D11
    # roundtrip database retains its committed owner proof and is never reset.
    guard = _a3_guard(migrator)
    base = guard[0].DBS["base"]
    engine = create_engine(migrator.url.set(database=base), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            _verify_a3_connection(connection.connection.driver_connection, guard, base, migrator.url.username)
            yield connection
    finally:
        engine.dispose()


def _revision(connection):
    return connection.exec_driver_sql("SELECT version_num FROM public.alembic_version").scalar_one()


def _legacy_receipt(connection):
    org, actor, project, session, receipt = (uuid4() for _ in range(5))
    for model, values in (
        (OrganizationProfile, dict(id=org, organization_slug=org.hex, legal_name="Synthetic downgrade proof")),
        (User, dict(id=actor, organization_id=org, email=f"{actor.hex}@example.invalid", full_name="Synthetic actor")),
        (Project, dict(id=project, organization_id=org, code=project.hex, name="Synthetic project", created_by=actor)),
        (WorkbenchSession, dict(id=session, project_id=project, user_id=actor)),
    ):
        connection.execute(insert(model.__table__).values(**values))
    connection.execute(text("""
        INSERT INTO public.asset_workbench_command_receipts
            (id, command_id, contract_version, request_sha256, response_metadata,
             organization_id, project_id, actor_user_id, session_id)
        VALUES (:receipt, :receipt, 'asset-workbench-confirmation-v1', repeat('0', 64), '{}',
                :org, :project, :actor, :session)
    """), dict(receipt=receipt, org=org, project=project, actor=actor, session=session))
    return receipt


def _catalog(connection, *, include_oids=False):
    # Compare logical definitions for a roundtrip. On refusal also compare OIDs
    # and dependency addresses to detect replacement of an object with a lookalike.
    return connection.execute(text("""
        WITH relations AS (
            SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
        ), objects AS (
            SELECT 'relation' AS kind, c.relname::text AS relation, '' AS name, c.oid,
                   jsonb_build_array(c.relkind, c.relacl, obj_description(c.oid, 'pg_class'),
                                     pg_get_userbyid(c.relowner)) AS definition FROM relations c
            UNION ALL SELECT 'column', c.relname::text, a.attname::text, c.oid,
                   jsonb_build_array(format_type(a.atttypid,a.atttypmod), a.attnotnull, a.attacl,
                                     pg_get_expr(d.adbin,d.adrelid), a.attgenerated, a.attidentity)
            FROM relations c JOIN pg_attribute a ON a.attrelid=c.oid
            LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
            WHERE a.attnum>0 AND NOT a.attisdropped AND c.relkind IN ('r','p')
            UNION ALL SELECT 'index', c.relname::text, i.relname::text, i.oid,
                   jsonb_build_array(pg_get_indexdef(i.oid), i.reloptions, x.indisvalid)
            FROM pg_index x JOIN relations c ON c.oid=x.indrelid JOIN pg_class i ON i.oid=x.indexrelid
            UNION ALL SELECT 'constraint', c.relname::text, k.conname::text, k.oid,
                   jsonb_build_array(pg_get_constraintdef(k.oid), k.convalidated)
            FROM pg_constraint k JOIN relations c ON c.oid=k.conrelid
            UNION ALL SELECT 'trigger', c.relname::text, g.tgname::text, g.oid,
                   jsonb_build_array(pg_get_triggerdef(g.oid), g.tgenabled)
            FROM pg_trigger g JOIN relations c ON c.oid=g.tgrelid WHERE :include_oids OR NOT g.tgisinternal
            UNION ALL SELECT 'rule', c.relname::text, r.rulename::text, r.oid, jsonb_build_array(pg_get_ruledef(r.oid))
            FROM pg_rewrite r JOIN relations c ON c.oid=r.ev_class
            UNION ALL SELECT 'dependency', c.relname::text, d.deptype::text, c.oid,
                   jsonb_build_array(d.classid, d.objid, d.objsubid, d.refclassid, d.refobjid, d.refobjsubid)
            FROM pg_depend d JOIN relations c ON (d.classid='pg_class'::regclass AND d.objid=c.oid)
                OR (d.refclassid='pg_class'::regclass AND d.refobjid=c.oid) WHERE :include_oids
        )
        SELECT kind, relation, name, CASE WHEN :include_oids THEN oid END, definition::text
        FROM objects ORDER BY 1,2,3,4,5
    """), {"include_oids": include_oids}).all()


def _assert_legacy_receipt(connection, receipt):
    assert connection.execute(text("""
        SELECT contract_version, request_sha256, response_metadata
        FROM public.asset_workbench_command_receipts WHERE id=:receipt
    """), {"receipt": receipt}).one() == ("asset-workbench-confirmation-v1", "0" * 64, {})


def test_dg01_pristine_downgrade_and_reupgrade(roles, migration_scripts):
    with _roundtrip_connection(roles[0]) as connection, connection.begin() as transaction:
        start = _revision(connection)
        if start == _SUCCESSOR:
            _migrate(connection, migration_scripts, downgrade=True)
        assert _revision(connection) == _PARENT
        receipt = _legacy_receipt(connection)
        connection.exec_driver_sql("""
            CREATE INDEX d13_retained_receipt_index ON public.asset_workbench_command_receipts (contract_version)
        """)
        predecessor = _catalog(connection)
        _migrate(connection, migration_scripts)
        assert _revision(connection) == _SUCCESSOR
        successor = _catalog(connection)
        assert connection.exec_driver_sql("""
            SELECT pg_get_indexdef('public.rt_a3_ix_receipt_history'::regclass)
        """).scalar_one() == _HISTORY_INDEX_DDL
        _migrate(connection, migration_scripts, downgrade=True)
        assert _revision(connection) == _PARENT
        assert _catalog(connection) == predecessor
        _assert_legacy_receipt(connection, receipt)
        _migrate(connection, migration_scripts)
        assert _revision(connection) == _SUCCESSOR
        assert _catalog(connection) == successor
        _assert_legacy_receipt(connection, receipt)
        transaction.rollback()

    with _roundtrip_connection(roles[0]) as witness:
        assert _revision(witness) == start
        assert witness.exec_driver_sql("SELECT to_regclass('public.d13_retained_receipt_index')").scalar_one() is None


def _committed_snapshot(migrator, app, writer_pid):
    # The migrator witnesses the complete catalog and retained history. The
    # ordinary application connection independently witnesses its permitted rows.
    tables = (
        "projects", "asset_review_command_receipts", "asset_workbench_command_receipts",
        "project_asset_workbench_confirmations", "project_asset_workbench_withdrawals",
        "price_work_command_receipts", "price_work_business_command_receipts",
        "project_price_work_source_revisions", "project_price_work_source_inputs", "project_price_work_selections",
        "project_price_work_source_retirements", "project_price_work_confirmations",
        "project_price_work_confirmation_lines", "project_price_work_confirmation_pairs",
        "project_price_work_confirmation_withdrawals",
    )
    with migrator.connect() as witness, app.connect() as ordinary:
        for connection in (witness, ordinary):
            connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            role, login, database, pid = connection.exec_driver_sql("""
                SELECT current_user, session_user, current_database(), pg_backend_pid()
            """).one()
            assert role == login == connection.engine.url.username
            assert database == connection.engine.url.database and pid != writer_pid
        history = [witness.exec_driver_sql(f"""
            SELECT count(*), md5(coalesce(string_agg(payload, '' ORDER BY payload COLLATE "C"), ''))
            FROM (SELECT to_jsonb(row_data)::text AS payload FROM public.{table} row_data) AS rows
        """).one() for table in tables]
        ordinary_rows = ordinary.exec_driver_sql("""
            SELECT id FROM public.price_work_business_command_receipts ORDER BY id
        """).all()
        return _revision(witness), _catalog(witness, include_oids=True), history, ordinary_rows


@pytest.mark.parametrize(("install", "restore", "expected"), [
    pytest.param(
        "CREATE INDEX d13_unexpected_idx ON public.price_work_business_command_receipts (command_id)",
        "DROP INDEX public.d13_unexpected_idx", "catalog dependency: .*d13_unexpected_idx", id="dg02-new-table-index",
    ),
    pytest.param(
        "CREATE INDEX d13_unexpected_idx ON public.asset_review_command_receipts (id) INCLUDE (invocation_epoch)",
        "DROP INDEX public.d13_unexpected_idx", "catalog dependency: .*d13_unexpected_idx", id="dg03-a7-index",
    ),
    pytest.param(
        "CREATE INDEX d13_unexpected_idx ON public.asset_workbench_command_receipts (id) WHERE audit_id IS NOT NULL",
        "DROP INDEX public.d13_unexpected_idx", "catalog dependency: .*d13_unexpected_idx", id="dg03-a8-index",
    ),
    pytest.param(
        "ALTER INDEX public.rt_a3_ix_receipt_history SET (fillfactor=70)",
        "ALTER INDEX public.rt_a3_ix_receipt_history RESET (fillfactor)",
        "catalog definition: price_work_business_command_receipts", id="dg04-altered-history-index",
    ),
    pytest.param(
        ("ALTER INDEX public.rt_a3_ix_receipt_history RENAME TO d13_saved_history_idx",
         "CREATE INDEX rt_a3_ix_receipt_history ON public.price_work_business_command_receipts "
         "(project_id, organization_id, actor_user_id, namespace, command_id)"),
        ("DROP INDEX public.rt_a3_ix_receipt_history",
         "ALTER INDEX public.d13_saved_history_idx RENAME TO rt_a3_ix_receipt_history"),
        "catalog definition: price_work_business_command_receipts", id="dg04-reordered-history-index",
    ),
    pytest.param(
        "ALTER TABLE public.price_work_business_command_receipts "
        "ALTER CONSTRAINT rt_a3_fk_receipt_selection DEFERRABLE INITIALLY IMMEDIATE",
        "ALTER TABLE public.price_work_business_command_receipts "
        "ALTER CONSTRAINT rt_a3_fk_receipt_selection DEFERRABLE INITIALLY DEFERRED",
        "catalog definition: price_work_business_command_receipts", id="dg04-altered-constraint",
    ),
    pytest.param(
        "CREATE TRIGGER d13_unexpected_trigger BEFORE UPDATE ON public.project_price_work_source_revisions "
        "FOR EACH ROW EXECUTE FUNCTION pg_catalog.suppress_redundant_updates_trigger()",
        "DROP TRIGGER d13_unexpected_trigger ON public.project_price_work_source_revisions",
        "catalog dependency: .*d13_unexpected_trigger", id="dg04-table-trigger",
    ),
    pytest.param(
        "CREATE RULE d13_unexpected_rule AS ON UPDATE TO public.asset_workbench_command_receipts "
        "WHERE NEW.invocation_epoch IS NOT NULL DO ALSO NOTHING",
        "DROP RULE d13_unexpected_rule ON public.asset_workbench_command_receipts",
        "catalog dependency: .*d13_unexpected_rule", id="dg04-extension-rule",
    ),
    pytest.param(
        "CREATE TABLE public.d13_unexpected_child () INHERITS (public.asset_review_command_receipts)",
        "DROP TABLE public.d13_unexpected_child",
        "catalog dependency: .*d13_unexpected_child|catalog definition: asset_review_command_receipts",
        id="dg04-inherited-extension-columns",
    ),
])
def test_dg05_downgrade_refuses_catalog_drift_atomically(roles, migration_scripts, install, restore, expected):
    migrator, app, _, _ = roles
    statements = []
    with migrator.connect() as writer:
        with writer.begin():
            assert _revision(writer) == _SUCCESSOR
            pid = writer.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
            clean = _committed_snapshot(migrator, app, pid)
            for sql in (install,) if isinstance(install, str) else install:
                writer.exec_driver_sql(sql)

        def observe(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement.lstrip().upper())

        try:
            before = _committed_snapshot(migrator, app, pid)
            assert before != clean
            event.listen(writer, "before_cursor_execute", observe)
            try:
                with pytest.raises(RuntimeError, match=expected), writer.begin():
                    _migrate(writer, migration_scripts, downgrade=True)
            finally:
                event.remove(writer, "before_cursor_execute", observe)
            assert any(sql.startswith("LOCK TABLE") and "ACCESS EXCLUSIVE" in sql for sql in statements)
            assert not any(sql.startswith(("DROP ", "ALTER ", "CREATE ", "UPDATE ")) for sql in statements)
            assert _committed_snapshot(migrator, app, pid) == before
        finally:
            with writer.begin():
                for sql in (restore,) if isinstance(restore, str) else restore:
                    writer.exec_driver_sql(sql)
        assert _committed_snapshot(migrator, app, pid) == clean
