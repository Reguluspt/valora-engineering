"""RT-B.2 migration catalog, immutable boundaries and guarded downgrade."""

from pathlib import Path
import re
from uuid import uuid4

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationStep
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import sort_tables

from app.db.mixins import utc_now
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.models import Customer, OrganizationProfile, Project, User
from app.modules.project_master_data.nccq_history_models import HISTORY_FACTS, NccqAdmission
from app.modules.project_master_data.nccq_proposal_models import PROPOSAL_FACTS
from tests.rt_b2_pg_lanes import B2, guarded_engine
from tests.test_rt_a3_migration_postgresql import _revision
from tests.test_rt_b1_migration_postgresql import _ddl


MODELS = (*HISTORY_FACTS, *PROPOSAL_FACTS)
TABLES = {model.__tablename__ for model in MODELS}
B1 = "b1252c0f0001"


def isolate_empty_b2_successors(db, schema):
    """Remove only metadata-created NCCQ tables from a historical test's owned schema."""
    assert re.fullmatch(r"(?:g2|s13_pr004)_[0-9a-f]{32}", schema)
    assert db.dialect.name == "postgresql"
    assert db.execute(text("SELECT current_schemas(false), pg_my_temp_schema() = 0")).one() == ([schema], True)
    assert db.execute(text("""
        SELECT nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
        FROM pg_namespace WHERE nspname = :schema
    """), {"schema": schema}).scalar_one() is True
    tables = tuple(model.__table__ for model in MODELS)
    assert len(tables) == len(TABLES) == 9
    owned = db.execute(text("""
        SELECT c.relname, c.relkind, c.relowner = n.nspowner
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = :schema AND c.relname = ANY(:tables)
    """), {"schema": schema, "tables": sorted(TABLES)}).all()
    assert {tuple(row) for row in owned} == {(name, "r", True) for name in TABLES}
    quote = db.dialect.identifier_preparer.quote_identifier
    qualified = {name: f"{quote(schema)}.{quote(name)}" for name in sorted(TABLES)}
    db.exec_driver_sql(f"LOCK TABLE {', '.join(qualified.values())} IN ACCESS EXCLUSIVE MODE")

    foreign_keys = db.execute(text("""
        SELECT s.nspname, src.relname, fk.conname, t.nspname, dst.relname, fk.convalidated,
               fk.condeferrable, fk.condeferred, fk.confdeltype, fk.confupdtype
        FROM pg_constraint fk
        JOIN pg_class src ON src.oid = fk.conrelid JOIN pg_namespace s ON s.oid = src.relnamespace
        JOIN pg_class dst ON dst.oid = fk.confrelid JOIN pg_namespace t ON t.oid = dst.relnamespace
        WHERE fk.contype = 'f' AND ((s.nspname = :schema AND src.relname = ANY(:tables))
                                  OR (t.nspname = :schema AND dst.relname = ANY(:tables)))
    """), {"schema": schema, "tables": sorted(TABLES)}).all()
    actions = {None: "a", "RESTRICT": "r"}
    expected = {(schema, table.name, fk.name, schema, fk.referred_table.name, True, bool(fk.deferrable),
                 fk.initially == "DEFERRED", actions[fk.ondelete], actions[fk.onupdate])
                for table in tables for fk in table.foreign_key_constraints}
    assert {tuple(row) for row in foreign_keys} == expected, "B2 fixture FK drift or external dependency"
    inspector = inspect(db)
    for table in tables:
        assert {column["name"] for column in inspector.get_columns(table.name, schema=schema)} == set(table.columns.keys())
        assert inspector.get_pk_constraint(table.name, schema=schema)["constrained_columns"] == list(table.primary_key.columns.keys())
        observed = {fk["name"]: (fk["constrained_columns"], fk["referred_columns"])
                    for fk in inspector.get_foreign_keys(table.name, schema=schema)}
        assert observed == {fk.name: ([element.parent.name for element in fk.elements],
                                     [element.column.name for element in fk.elements])
                            for fk in table.foreign_key_constraints}
        assert db.exec_driver_sql(f"SELECT 1 FROM {qualified[table.name]} LIMIT 1").first() is None

    drop_order = list(reversed(sort_tables(tables)))
    positions = {table.name: position for position, table in enumerate(drop_order)}
    for table in tables:
        for fk in table.foreign_key_constraints:
            target = fk.referred_table.name
            if target in positions and target != table.name and not fk.use_alter:
                assert positions[table.name] < positions[target]
    for table in tables:
        for fk in sorted(table.foreign_key_constraints, key=lambda fk: fk.name):
            if fk.use_alter:
                assert fk.referred_table.name in TABLES
                db.exec_driver_sql(f"ALTER TABLE {qualified[table.name]} DROP CONSTRAINT {quote(fk.name)} RESTRICT")
    for table in drop_order:
        db.exec_driver_sql(f"DROP TABLE {qualified[table.name]} RESTRICT")


@pytest.fixture(scope="module")
def owner():
    engine = guarded_engine("migration")
    try:
        yield engine
    finally:
        engine.dispose()


def migrate(db, *, down=False):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    revision = scripts.get_revision(B2)
    assert scripts.get_heads() == [B2] and revision.down_revision == B1
    assert len(list(scripts.walk_revisions())) == 67
    direction = MigrationStep.downgrade_from_script if down else MigrationStep.upgrade_from_script
    with EnvironmentContext(config, scripts, fn=lambda *_: [direction(scripts.revision_map, revision)]) as env:
        env.configure(connection=db)
        env.run_migrations()


def test_nccq_exact_catalog_and_empty_roundtrip(owner):
    assert len(TABLES) == 9
    with owner.connect() as db, db.begin() as rollback:
        assert _revision(db) == B2
        frozen = _ddl(db, oids=True)
        inspector = inspect(db)
        for model in MODELS:
            table = model.__table__
            assert inspector.get_pk_constraint(table.name)["constrained_columns"] == list(table.primary_key.columns.keys())
            assert {column["name"]: (str(column["type"].compile(dialect=db.dialect)), column["nullable"])
                    for column in inspector.get_columns(table.name)} == {
                column.name: (str(column.type.compile(dialect=db.dialect)), column.nullable) for column in table.columns
            }
            actual = {fk["name"]: (fk["constrained_columns"], fk["referred_table"], fk["referred_columns"], fk["options"].get("ondelete"))
                      for fk in inspector.get_foreign_keys(table.name)}
            assert actual == {fk.name: ([part.parent.name for part in fk.elements], fk.referred_table.name,
                                       [part.column.name for part in fk.elements], "RESTRICT") for fk in table.foreign_key_constraints}
        migrate(db, down=True)
        assert _revision(db) == B1 and TABLES.isdisjoint(inspect(db).get_table_names(schema="public"))
        prior = _ddl(db, oids=True)
        migrate(db)
        assert _revision(db) == B2 and TABLES <= set(inspect(db).get_table_names(schema="public"))
        migrate(db, down=True)
        assert _revision(db) == B1 and _ddl(db, oids=True) == prior
        rollback.rollback()
    with owner.connect() as db:
        assert _revision(db) == B2 and _ddl(db, oids=True) == frozen


@pytest.mark.parametrize(("definition", "error"), [
    ("ALTER TABLE project_nccq_proposal_cells ADD COLUMN out_of_contract text", "catalog definition"),
    ("CREATE INDEX out_of_contract ON nccq_history_command_receipts (created_at)", "catalog definition"),
    ("CREATE VIEW out_of_contract AS SELECT id FROM project_nccq_admissions", "catalog dependency"),
    ("GRANT SELECT ON public.project_nccq_admissions TO PUBLIC", "table ACL"),
    ("GRANT SELECT (id) ON public.project_nccq_admissions TO PUBLIC", "column ACL"),
])
def test_nccq_downgrade_refuses_catalog_drift(owner, definition, error):
    with owner.connect() as db, db.begin() as rollback:
        db.exec_driver_sql(definition)
        frozen = _ddl(db, oids=True)
        with pytest.raises(RuntimeError, match=error), db.begin_nested():
            migrate(db, down=True)
        assert _revision(db) == B2 and _ddl(db, oids=True) == frozen
        rollback.rollback()


def test_nccq_downgrade_refuses_retained_admission(owner):
    with owner.connect() as db, db.begin() as rollback, Session(bind=db) as fixture:
        org = OrganizationProfile(organization_slug=f"r2-migration-{uuid4().hex}", legal_name="Synthetic migration owner", status="active")
        fixture.add(org)
        fixture.flush()
        actor = User(organization_id=org.id, email="r2-migration@example.invalid", full_name="Synthetic R2 owner", status="active")
        fixture.add(actor)
        fixture.flush()
        customer = Customer(organization_id=org.id, legal_name="Synthetic migration customer", created_by=actor.id, status="active")
        fixture.add(customer)
        fixture.flush()
        project = Project(organization_id=org.id, customer_id=customer.id, created_by=actor.id, name="Synthetic history", code="R2-MIGRATION",
                          status="draft")
        fixture.add(project)
        fixture.flush()
        terms = dict(version=1, currency="VND", tax="exclusive", delivery="excluded", condition="new", warranty="none", payment="cash",
                     limitations="synthetic", comparison_basis="same_working_unit_basis")
        admission = NccqAdmission(organization_id=org.id, project_id=project.id, id=uuid4(), kind="HISTORY_V1", terms_version=1,
                                  comparison_terms=terms, terms_sha256=canonical_digest(terms), admitted_by_user_id=actor.id, created_at=utc_now())
        fixture.add(admission)
        fixture.flush()
        with pytest.raises(RuntimeError, match="retains admission or history: project_nccq_admissions"), db.begin_nested():
            migrate(db, down=True)
        assert _revision(db) == B2 and fixture.get(NccqAdmission, (org.id, project.id)).id == admission.id
        rollback.rollback()
