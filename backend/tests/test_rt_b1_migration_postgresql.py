"""Exact B1 catalog, rollback and migration ownership evidence."""

from pathlib import Path

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationStep
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import event, inspect, text

from app.db.mixins import utc_now
from app.modules.project_master_data.supplier_group_models import GROUP_FACTS
from app.modules.project_master_data.supplier_group_schemas import COHORT
from tests import test_rt_a2_cutover_postgresql as a2
from tests.rt_b1_pg_lanes import A3, B1, lane
from tests.rt_b2_pg_lanes import B2, verify_predecessor_prefix
from tests.test_rt_a2_cutover_postgresql import roles as _roles
from tests.test_rt_a3_migration_postgresql import _assert_legacy_receipt, _legacy_receipt, _revision


roles = _roles
TABLES = tuple(model.__tablename__ for model in GROUP_FACTS)


def _step(db, *, down=False):
    verify_predecessor_prefix()
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    candidate = scripts.get_revision(B1)
    assert scripts.get_heads() == [B2] and scripts.get_revision(B2).down_revision == B1
    assert candidate.down_revision == A3 and len(list(scripts.walk_revisions())) == 67
    step = MigrationStep.downgrade_from_script if down else MigrationStep.upgrade_from_script
    with EnvironmentContext(config, scripts, fn=lambda *_: [step(scripts.revision_map, candidate)]) as env:
        env.configure(connection=db)
        env.run_migrations()


def _ddl(db, *, oids=False):
    return db.exec_driver_sql("""SELECT t.relname, t.relkind, pg_get_userbyid(t.relowner), t.relacl::text,
           coalesce(pg_get_constraintdef(c.oid), ''), c.conname, CASE WHEN %s THEN t.oid::int END,
           CASE WHEN %s THEN c.oid::int END
       FROM pg_class t LEFT JOIN pg_constraint c ON c.conrelid=t.oid
       WHERE t.relnamespace='public'::regnamespace
       ORDER BY t.relname, c.conname""", (oids, oids)).all()


def test_catalog_matches_scoped_orm_and_immutable_acl(roles):
    assert lane() == "migration"
    owner, app, admission, observer = roles
    with owner.connect() as db:
        assert _revision(db) == B1
        inspector = inspect(db)
        for model in GROUP_FACTS:
            table = model.__table__
            assert inspector.get_pk_constraint(table.name)["constrained_columns"] == list(table.primary_key.columns.keys())
            assert {column["name"]: (str(column["type"].compile(dialect=db.dialect)), column["nullable"])
                    for column in inspector.get_columns(table.name)} == {
                col.name: (str(col.type.compile(dialect=db.dialect)), col.nullable) for col in table.columns
            }
            observed = {fk["name"]: (fk["constrained_columns"], fk["referred_table"], fk["referred_columns"],
                                      fk["options"].get("ondelete"), bool(fk["options"].get("deferrable")))
                        for fk in inspector.get_foreign_keys(table.name)}
            assert observed == {fk.name: ([part.parent.name for part in fk.elements], fk.referred_table.name,
                                           [part.column.name for part in fk.elements], fk.ondelete, bool(fk.deferrable))
                                for fk in table.foreign_key_constraints}
    for target in (app, admission, observer):
        role = target.url.username
        with target.connect() as db:
            for table in TABLES:
                actual = db.exec_driver_sql("SELECT has_table_privilege(current_user, %s, 'SELECT'), "
                    "has_table_privilege(current_user, %s, 'INSERT'), "
                    "has_table_privilege(current_user, %s, 'UPDATE, DELETE, TRUNCATE')", (table, table, table)).one()
                fixture = table == TABLES[0] and role == "rt_b1_admission"
                assert actual == (role == "rt_b1_app" or fixture, fixture or (role == "rt_b1_app" and table != TABLES[0]), False)


def test_empty_round_trip_preserves_history_and_catalog(roles):
    assert lane() == "migration"
    owner, *_ = roles
    with owner.connect() as db, db.begin() as transaction:
        assert _revision(db) == B1
        initial = _ddl(db, oids=True)
        for table in TABLES:
            assert db.exec_driver_sql(f"SELECT count(*) FROM public.{table}").scalar_one() == 0
        _step(db, down=True)
        assert _revision(db) == A3
        receipt = _legacy_receipt(db)
        prior = _ddl(db)
        _step(db)
        assert _revision(db) == B1
        successor = _ddl(db)
        _step(db, down=True)
        assert _revision(db) == A3 and _ddl(db) == prior
        _assert_legacy_receipt(db, receipt)
        _step(db)
        assert _revision(db) == B1 and _ddl(db) == successor
        _assert_legacy_receipt(db, receipt)
        transaction.rollback()
    with owner.connect() as db:
        assert _revision(db) == B1 and _ddl(db, oids=True) == initial


@pytest.mark.parametrize("definition", [
    "CREATE INDEX b1_unexpected ON project_supplier_group_revisions (project_id)",
    "CREATE RULE b1_unexpected AS ON UPDATE TO project_supplier_group_members DO INSTEAD NOTHING",
    "ALTER TABLE project_supplier_group_slots ADD CHECK (slot_ordinal >= 0)",
    "ALTER TABLE project_supplier_group_admissions ADD COLUMN unregistered integer",
])
def test_catalog_drift_refusal_preserves_the_full_state(roles, definition):
    assert lane() == "migration"
    owner, *_ = roles
    with owner.connect() as db, db.begin() as transaction:
        db.exec_driver_sql(definition)
        before = _ddl(db, oids=True)
        statements = []

        def collect(_db, _cursor, sql, *_):
            statements.append(sql.lstrip().upper())

        event.listen(db, "before_cursor_execute", collect)
        try:
            with pytest.raises(RuntimeError, match="Unexpected RT-B.1 catalog"), db.begin_nested():
                _step(db, down=True)
        finally:
            event.remove(db, "before_cursor_execute", collect)
        assert _revision(db) == B1 and _ddl(db, oids=True) == before
        assert any(sql.startswith("LOCK TABLE") and "ACCESS EXCLUSIVE" in sql for sql in statements)
        assert not any(sql.startswith(("DROP ", "ALTER ", "CREATE ", "UPDATE ")) for sql in statements)
        transaction.rollback()


def test_downgrade_refuses_admitted_history_before_dropping_objects(roles, monkeypatch):
    assert lane() == "migration"
    owner, *_ = roles
    case = a2._build_cohort(roles, monkeypatch, line_count=3)
    cutover = a2._execute(case, a2._command(case)).outcome
    params = {"org": case["organization_id"], "project": case["project_id"], "receipt": cutover.receipt_id,
              "cohort": COHORT, "now": utc_now()}
    with owner.connect() as db, db.begin() as transaction:
        db.execute(text("""INSERT INTO public.project_supplier_group_admissions
            (organization_id,project_id,epoch,cutover_receipt_id,cohort_kind,created_at)
            VALUES (:org,:project,1,:receipt,:cohort,:now)"""), params)
        before = _ddl(db, oids=True)
        with pytest.raises(RuntimeError, match="retains Group/Trio history: project_supplier_group_admissions"), db.begin_nested():
            _step(db, down=True)
        assert _revision(db) == B1 and _ddl(db, oids=True) == before
        assert db.execute(text("SELECT cutover_receipt_id FROM public.project_supplier_group_admissions "
                               "WHERE organization_id=:org AND project_id=:project"), params).scalar_one() == cutover.receipt_id
        transaction.rollback()
    with a2._committed_witness(case) as witness:
        assert witness.execute(text("SELECT receipt_id FROM public.project_case_policy_journal "
                                    "WHERE organization_id=:org AND project_id=:project"), params).scalar_one() == cutover.receipt_id
        assert not witness.execute(text("SELECT 1 FROM public.project_supplier_group_admissions "
                                        "WHERE organization_id=:org AND project_id=:project"), params).first()
