"""Exact A7 migration round trip, SQL/ORM immutability and tenant FK enforcement."""
import importlib.util
import json
import re
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.modules.project_master_data.models import (
    AssetWorkbenchCommandReceipt, AuditEvent, ProjectAssetWorkbenchConfirmation, ProjectAssetWorkbenchWithdrawal,
)
from tests.test_g2_asset_workbench import (
    entry_db as _entry_db, line_db as _line_db, workbench_db as _workbench_db,
    request_for, execute, counts, provider,
)

entry_db, line_db, workbench_db = _entry_db, _line_db, _workbench_db


def revision():
    path = Path(__file__).parents[1] / "alembic/versions/c6d7e8f9a0b1_asset_workbench_confirmation.py"
    spec = importlib.util.spec_from_file_location("a7_revision", path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def _a3_workbench_fk(db, schema):
    row = db.execute(text("""
        SELECT n.nspname AS source_schema, s.relname AS source_table,
            t_n.nspname AS target_schema, t.relname AS target_table,
            pg_get_userbyid(s.relowner) AS source_owner, pg_get_userbyid(t.relowner) AS target_owner,
            ARRAY(SELECT a.attname::text FROM unnest(f.conkey) WITH ORDINALITY AS cols(num, pos)
                  JOIN pg_attribute a ON a.attrelid = s.oid AND a.attnum = cols.num ORDER BY cols.pos) AS source_columns,
            ARRAY(SELECT a.attname::text FROM unnest(f.confkey) WITH ORDINALITY AS cols(num, pos)
                  JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = cols.num ORDER BY cols.pos) AS target_columns,
            k.conname AS target_key, f.confmatchtype AS match_type,
            f.confupdtype AS update_action, f.confdeltype AS delete_action,
            f.convalidated AS validated, f.condeferrable AS deferrable, f.condeferred AS deferred,
            pg_get_constraintdef(f.oid) AS definition
        FROM pg_constraint f
        JOIN pg_namespace n ON n.oid = f.connamespace
        JOIN pg_class s ON s.oid = f.conrelid AND s.relnamespace = n.oid
        JOIN pg_class t ON t.oid = f.confrelid
        JOIN pg_namespace t_n ON t_n.oid = t.relnamespace
        JOIN pg_constraint k ON k.conrelid = t.oid AND k.conindid = f.conindid
            AND k.conkey = f.confkey AND k.contype = 'u' AND k.convalidated AND NOT k.condeferrable
        WHERE f.contype = 'f' AND n.nspname = :schema AND f.conname = 'rt_a3_fk_con_a8'
    """), {"schema": schema}).mappings().one()
    return dict(row)


def _historical_counts(db):
    # Count rows directly so the ORM does not project receipt columns added after this revision.
    facts = (ProjectAssetWorkbenchConfirmation, ProjectAssetWorkbenchWithdrawal, AssetWorkbenchCommandReceipt)
    events = ("ProjectAssetWorkbenchConfirmed", "ProjectAssetWorkbenchConfirmationWithdrawn")
    return tuple(db.scalar(select(func.count()).select_from(model)) for model in facts) + (
        db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_name.in_(events))),
    )


def test_exact_migration_round_trip_only_owned_tables_and_append_only(workbench_db, record_property):
    db, entry = workbench_db
    migration = revision()
    assert migration.down_revision == "b5c6d7e8f9a0"
    bound = db.get_bind()
    schema = bound.get_execution_options()["schema_translate_map"][None]
    assert bound.dialect.name == "postgresql" and re.fullmatch(r"g2_[0-9a-f]{32}", schema)
    db.execute(text(f'SET LOCAL search_path TO "{schema}"'))
    assert db.execute(text("""
        SELECT current_database(), current_user, session_user, current_schema(),
            pg_get_userbyid(nspowner)
        FROM pg_namespace WHERE nspname = :schema
    """), {"schema": schema}).one() == (
        bound.url.database, bound.url.username, bound.url.username, schema, bound.url.username,
    )
    source_table = "project_price_work_confirmations"
    target_table = "project_asset_workbench_confirmations"
    source_columns = ["organization_id", "project_id", "a8_confirmation_id"]
    target_columns = ["organization_id", "project_id", "id"]
    original_fk = _a3_workbench_fk(db, schema)
    definition = (
        "FOREIGN KEY (organization_id, project_id, a8_confirmation_id) "
        "REFERENCES project_asset_workbench_confirmations(organization_id, project_id, id) ON DELETE RESTRICT"
    )
    assert original_fk == {
        "source_schema": schema, "source_table": source_table, "source_owner": bound.url.username,
        "target_schema": schema, "target_table": target_table, "target_owner": bound.url.username,
        "source_columns": source_columns, "target_columns": target_columns,
        "target_key": "uq_aw_confirmation_scope", "match_type": "s",
        "update_action": "a", "delete_action": "r",
        "validated": True, "deferrable": False, "deferred": False, "definition": definition,
    }
    for table in (source_table, "project_price_work_confirmation_lines", "project_price_work_confirmation_pairs"):
        assert not db.execute(text(f'SELECT EXISTS (SELECT 1 FROM "{schema}"."{table}")')).scalar_one()
    record_property("rt_a3_fk_con_a8_before", json.dumps(original_fk, sort_keys=True))
    # Base.metadata fixture includes candidate tables: remove those three before exact upgrade.
    with Operations.context(MigrationContext.configure(db.connection())):
        from alembic import op
        op.drop_constraint("rt_a3_fk_con_a8", source_table, schema=schema, type_="foreignkey")
        # The successor's empty table references this predecessor migration.
        op.drop_constraint("fk_pe_confirmation_upstream", "project_price_evidence_confirmations", type_="foreignkey")
        op.drop_constraint("fk_aw_confirmation_reversal", migration.TABLES[1], type_="foreignkey")
        for table in reversed(migration.TABLES):
            op.drop_table(table)
        migration.upgrade()
    db.commit()
    assert _historical_counts(db) == (0, 0, 0, 0)
    execute(db, entry, request_for(db, entry))
    db.commit()
    execute(db, entry, request_for(db, entry, withdraw=True))
    db.commit()
    assert _historical_counts(db) == (1, 1, 2, 2)
    for table in migration.TABLES:
        for statement in (f'UPDATE "{schema}".{table} SET id=id', f'DELETE FROM "{schema}".{table}'):
            with pytest.raises(DBAPIError, match="append-only"):
                with db.begin_nested():
                    db.execute(text(statement))
    db.execute(text(f'SET LOCAL search_path TO "{schema}"'))
    with Operations.context(MigrationContext.configure(db.connection())):
        migration.downgrade()
    db.commit()
    tables = inspect(db.get_bind()).get_table_names(schema=schema)
    assert all(table not in tables for table in migration.TABLES)
    assert "asset_line_human_decisions" in tables and "project_asset_review_seals" in tables
    db.execute(text(f'SET LOCAL search_path TO "{schema}"'))
    with Operations.context(MigrationContext.configure(db.connection())):
        migration.upgrade()
        op.create_foreign_key("fk_pe_confirmation_upstream", "project_price_evidence_confirmations",
            "project_asset_workbench_confirmations", ["organization_id", "project_id", "workbench_confirmation_id"],
            ["organization_id", "project_id", "id"], ondelete="RESTRICT")
        op.create_foreign_key(
            "rt_a3_fk_con_a8", source_table, target_table, source_columns, target_columns,
            source_schema=schema, referent_schema=schema, ondelete="RESTRICT",
        )
        restored_fk = _a3_workbench_fk(db, schema)
        assert restored_fk == original_fk
        record_property("rt_a3_fk_con_a8_restored", json.dumps(restored_fk, sort_keys=True))
    db.commit()
    # Historical audits survive downgrade: unsupported evidence can never manufacture COMPLETE.
    assert provider(db, entry).result == "STALE"


def test_orm_and_database_scope_constraints_reject_evidence_mutation(workbench_db):
    import uuid
    db, entry = workbench_db
    execute(db, entry, request_for(db, entry))
    db.commit()
    proof = db.query(ProjectAssetWorkbenchConfirmation).one()
    receipt = db.query(AssetWorkbenchCommandReceipt).one()
    receipt_values = {c.name: getattr(receipt, c.name) for c in receipt.__table__.columns}
    receipt_values.update(id=uuid.uuid4(), command_id=uuid.uuid4())
    proof_values = {c.name: getattr(proof, c.name) for c in proof.__table__.columns}
    proof_values.update(id=uuid.uuid4(), receipt_id=receipt_values["id"], confirmation_version=2,
        supersedes_confirmation_id=proof.id, reason_note="Superseding", actor_user_id=uuid.uuid4())
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.execute(AssetWorkbenchCommandReceipt.__table__.insert().values(**receipt_values))
            db.execute(ProjectAssetWorkbenchConfirmation.__table__.insert().values(**proof_values))
    assert counts(db) == (1, 0, 1, 1)
    proof.reason_note = "Unauthorized overwrite"
    with pytest.raises(ValueError, match="append-only"):
        db.flush()
    db.rollback()
