"""PostgreSQL-only S13-PR-004 concurrency and migration evidence."""
from __future__ import annotations

import importlib.util
import os
import re
import threading
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base
import app.modules.excel_import.models  # noqa: F401
from tests.mapping_revision_helpers import (
    confirm_column_mapping,
    materialize_confirmed_mapping_to_staging,
)
from app.modules.excel_import.infrastructure.object_storage import FakeObjectStorage
from app.modules.excel_import.models import (
    ColumnMappingDecision,
    ColumnMappingField,
    ColumnMappingLegacySelectionReceipt,
    ColumnMappingProfile,
    ColumnMappingProfileUsage,
    ProjectColumnMappingAuthority,
    ImportSourceArtifact,
    WorkbookStructureSnapshot,
)
from app.modules.project_master_data.models import (
    AuditEvent,
    Customer,
    OrganizationProfile,
    Project,
    ProjectAssetImportBatch,
    ProjectAssetImportStagingRow,
    User,
)
from tests.test_s13_pr_004_column_mapping import _propose, _seed
from tests.test_rt_b2_migration_postgresql import isolate_empty_b2_successors


def _postgres_engine_or_skip():
    url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url or not url.startswith("postgres"):
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires PostgreSQL TEST_DATABASE_URL for S13-PR-004")
        pytest.skip("PostgreSQL is required for S13-PR-004 concurrency/migration proof")
    engine = create_engine(url, connect_args={"connect_timeout": 5}, pool_pre_ping=True)
    with engine.connect() as connection:
        exists = connection.execute(
            text("SELECT to_regclass('column_mapping_profile_usages')")
        ).scalar_one()
    if exists is None:
        engine.dispose()
        if os.getenv("CI") == "true":
            pytest.fail("CI PostgreSQL is not migrated to the S13-PR-004 head")
        pytest.skip("PostgreSQL schema is not migrated to the S13-PR-004 head")
    return engine


def _cleanup(SessionLocal, org_id: uuid.UUID) -> None:
    db: Session = SessionLocal()
    try:
        db.query(ColumnMappingLegacySelectionReceipt).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(ProjectColumnMappingAuthority).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(ColumnMappingProfileUsage).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(ProjectAssetImportStagingRow).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(AuditEvent).filter_by(organization_id=org_id).delete(synchronize_session=False)
        db.query(ColumnMappingDecision).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        profile_ids = [
            row[0]
            for row in db.query(ColumnMappingProfile.id)
            .filter_by(organization_id=org_id)
            .all()
        ]
        if profile_ids:
            db.query(ColumnMappingField).filter(ColumnMappingField.profile_id.in_(profile_ids)).delete(
                synchronize_session=False
            )
        db.query(ColumnMappingProfile).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(WorkbookStructureSnapshot).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(ProjectAssetImportBatch).filter_by(organization_id=org_id).update(
            {ProjectAssetImportBatch.current_source_artifact_id: None},
            synchronize_session=False,
        )
        db.flush()
        db.query(ImportSourceArtifact).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(Project).filter_by(organization_id=org_id).update(
            {Project.current_preliminary_import_batch_id: None},
            synchronize_session=False,
        )
        db.flush()
        db.query(ProjectAssetImportBatch).filter_by(organization_id=org_id).delete(
            synchronize_session=False
        )
        db.query(Project).filter_by(organization_id=org_id).delete(synchronize_session=False)
        db.query(Customer).filter_by(organization_id=org_id).delete(synchronize_session=False)
        db.query(User).filter_by(organization_id=org_id).delete(synchronize_session=False)
        db.query(OrganizationProfile).filter_by(id=org_id).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def test_postgresql_concurrent_materialization_creates_at_most_one_usage_and_audit():
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    storage = FakeObjectStorage()
    setup = SessionLocal()
    try:
        seeded = _seed(setup, storage=storage, asset_rows=8)
        proposal = _propose(setup, seeded).decision
        confirmation = confirm_column_mapping(
            setup,
            actor=seeded["user"],
            org_id=seeded["org"].id,
            project_id=seeded["project"].id,
            batch_id=seeded["batch"].id,
            proposal_decision_id=proposal.id,
            mapping_snapshot=proposal.mapping_snapshot,
            memory_scope="none",
            command_id=uuid.uuid4(),
        )
        ids = {
            "org": seeded["org"].id,
            "user": seeded["user"].id,
            "project": seeded["project"].id,
            "batch": seeded["batch"].id,
            "confirmation": confirmation.id,
        }
    finally:
        setup.close()

    barrier = threading.Barrier(2, timeout=30)
    command_ids = [uuid.uuid4(), uuid.uuid4()]
    results: list[uuid.UUID] = []
    errors: list[BaseException] = []

    def worker(command_id: uuid.UUID) -> None:
        db = SessionLocal()
        try:
            actor = db.get(User, ids["user"])
            barrier.wait(timeout=30)
            usage = materialize_confirmed_mapping_to_staging(
                db,
                actor=actor,
                org_id=ids["org"],
                project_id=ids["project"],
                batch_id=ids["batch"],
                confirmation_decision_id=ids["confirmation"],
                command_id=command_id,
                storage=storage,
            )
            results.append(usage.id)
        except BaseException as exc:  # thread transports evidence to parent assertion
            errors.append(exc)
        finally:
            db.close()

    threads = [
        threading.Thread(target=worker, args=(command_id,), daemon=True)
        for command_id in command_ids
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    try:
        assert all(not thread.is_alive() for thread in threads)
        assert len(results) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], HTTPException)
        assert errors[0].detail["error_code"] == "mapping_usage_conflict"
        verify = SessionLocal()
        try:
            assert verify.query(ColumnMappingProfileUsage).filter_by(
                organization_id=ids["org"], import_batch_id=ids["batch"]
            ).count() == 1
            assert verify.query(AuditEvent).filter_by(
                organization_id=ids["org"], event_name="ConfirmedMappingMaterialized"
            ).count() == 1
            assert verify.query(ProjectAssetImportStagingRow).filter_by(
                organization_id=ids["org"], import_batch_id=ids["batch"]
            ).count() == 8
        finally:
            verify.close()
    finally:
        _cleanup(SessionLocal, ids["org"])
        engine.dispose()


def test_postgresql_concurrent_customer_confirmation_has_one_active_profile():
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup = SessionLocal()
    try:
        seeded = _seed(setup)
        proposal = _propose(setup, seeded).decision
        ids = {
            "org": seeded["org"].id,
            "user": seeded["user"].id,
            "project": seeded["project"].id,
            "batch": seeded["batch"].id,
            "proposal": proposal.id,
            "snapshot": proposal.mapping_snapshot,
        }
    finally:
        setup.close()
    barrier = threading.Barrier(2, timeout=30)
    results: list[uuid.UUID] = []
    errors: list[BaseException] = []

    def worker() -> None:
        db = SessionLocal()
        try:
            actor = db.get(User, ids["user"])
            barrier.wait(timeout=30)
            decision = confirm_column_mapping(
                db,
                actor=actor,
                org_id=ids["org"],
                project_id=ids["project"],
                batch_id=ids["batch"],
                proposal_decision_id=ids["proposal"],
                mapping_snapshot=ids["snapshot"],
                memory_scope="customer",
                command_id=uuid.uuid4(),
            )
            results.append(decision.profile_id)
        except BaseException as exc:
            errors.append(exc)
        finally:
            db.close()

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    try:
        assert all(not thread.is_alive() for thread in threads)
        assert len(results) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], HTTPException)
        assert errors[0].status_code == 409
        assert errors[0].detail["error_code"] in {
            "mapping_selection_revision_conflict", "mapping_proposal_resolved",
        }
        verify = SessionLocal()
        try:
            active = verify.query(ColumnMappingProfile).filter_by(
                organization_id=ids["org"], status="active", scope_type="customer"
            ).all()
            assert len(active) == 1
            assert verify.query(ColumnMappingDecision).filter_by(
                organization_id=ids["org"], decision_kind="confirmation",
            ).count() == 1
        finally:
            verify.close()
    finally:
        _cleanup(SessionLocal, ids["org"])
        engine.dispose()


def test_postgresql_concurrent_materialization_of_different_batches_is_independent():
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    storage = FakeObjectStorage()
    setup = SessionLocal()
    try:
        first = _seed(setup, storage=storage, asset_rows=4)
        second = _seed(
            setup,
            storage=storage,
            asset_rows=5,
            org=first["org"],
            user=first["user"],
            customer=first["customer"],
        )
        work: list[dict[str, uuid.UUID]] = []
        for seeded in (first, second):
            proposal = _propose(setup, seeded).decision
            confirmation = confirm_column_mapping(
                setup,
                actor=seeded["user"],
                org_id=seeded["org"].id,
                project_id=seeded["project"].id,
                batch_id=seeded["batch"].id,
                proposal_decision_id=proposal.id,
                mapping_snapshot=proposal.mapping_snapshot,
                command_id=uuid.uuid4(),
            )
            work.append(
                {
                    "org": seeded["org"].id,
                    "user": seeded["user"].id,
                    "project": seeded["project"].id,
                    "batch": seeded["batch"].id,
                    "confirmation": confirmation.id,
                    "command": uuid.uuid4(),
                }
            )
        org_id = first["org"].id
    finally:
        setup.close()

    barrier = threading.Barrier(2, timeout=30)
    results: list[tuple[uuid.UUID, int]] = []
    errors: list[BaseException] = []

    def worker(item: dict[str, uuid.UUID]) -> None:
        db = SessionLocal()
        try:
            actor = db.get(User, item["user"])
            barrier.wait(timeout=30)
            usage = materialize_confirmed_mapping_to_staging(
                db,
                actor=actor,
                org_id=item["org"],
                project_id=item["project"],
                batch_id=item["batch"],
                confirmation_decision_id=item["confirmation"],
                command_id=item["command"],
                storage=storage,
            )
            results.append((usage.import_batch_id, usage.materialized_asset_row_count))
        except BaseException as exc:
            errors.append(exc)
        finally:
            db.close()

    threads = [
        threading.Thread(target=worker, args=(item,), daemon=True) for item in work
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    try:
        assert all(not thread.is_alive() for thread in threads)
        assert errors == []
        assert sorted(count for _, count in results) == [4, 5]
        assert len({batch_id for batch_id, _ in results}) == 2
        verify = SessionLocal()
        try:
            assert verify.query(ColumnMappingProfileUsage).filter_by(
                organization_id=org_id
            ).count() == 2
            assert verify.query(AuditEvent).filter_by(
                organization_id=org_id, event_name="ConfirmedMappingMaterialized"
            ).count() == 2
        finally:
            verify.close()
    finally:
        _cleanup(SessionLocal, org_id)
        engine.dispose()


def _table_signature(connection, table_name: str) -> dict:
    inspector = inspect(connection)

    def normalized_sql(value) -> str | None:
        return " ".join(str(value).split()) if value is not None else None

    return {
        "columns": tuple(
            (
                column["name"],
                str(column["type"]),
                column["nullable"],
                normalized_sql(column.get("default")),
            )
            for column in inspector.get_columns(table_name)
        ),
        "foreign_keys": tuple(
            sorted(
                (
                    foreign_key.get("name"),
                    tuple(foreign_key["constrained_columns"]),
                    foreign_key.get("referred_schema"),
                    foreign_key["referred_table"],
                    tuple(foreign_key["referred_columns"]),
                    tuple(
                        sorted(
                            (key, str(value))
                            for key, value in (foreign_key.get("options") or {}).items()
                        )
                    ),
                )
                for foreign_key in inspector.get_foreign_keys(table_name)
            )
        ),
        "checks": tuple(
            sorted(
                (check.get("name"), normalized_sql(check.get("sqltext")))
                for check in inspector.get_check_constraints(table_name)
            )
        ),
        "unique_constraints": tuple(
            sorted(
                (constraint.get("name"), tuple(constraint["column_names"]))
                for constraint in inspector.get_unique_constraints(table_name)
            )
        ),
        "indexes": tuple(
            sorted(
                (
                    index.get("name"),
                    bool(index.get("unique")),
                    tuple(index.get("column_names") or ()),
                    normalized_sql(
                        (index.get("dialect_options") or {}).get("postgresql_where")
                    ),
                )
                for index in inspector.get_indexes(table_name)
                if not index.get("duplicates_constraint")
            )
        ),
    }


def _historical_schema_owner(connection, schema):
    return connection.execute(text("""
        SELECT nspowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
        FROM pg_namespace WHERE nspname = :schema
    """), {"schema": schema}).scalar_one_or_none()


def _use_historical_schema(connection, schema):
    assert re.fullmatch(r"s13_pr004_[0-9a-f]{32}", schema)
    assert _historical_schema_owner(connection, schema) is True
    connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
    assert connection.execute(text(
        "SELECT current_schemas(false), pg_my_temp_schema() = 0"
    )).one() == ([schema], True)


def _historical_foreign_keys(connection, schema):
    return connection.execute(text("""
        SELECT src_ns.nspname AS source_schema, src.relname AS source_table, fk.conname AS name,
               dst_ns.nspname AS target_schema, dst.relname AS target_table,
               pg_get_constraintdef(fk.oid) AS definition, fk.convalidated AS validated
        FROM pg_constraint AS fk
        JOIN pg_class AS src ON src.oid = fk.conrelid
        JOIN pg_namespace AS src_ns ON src_ns.oid = src.relnamespace
        JOIN pg_class AS dst ON dst.oid = fk.confrelid
        JOIN pg_namespace AS dst_ns ON dst_ns.oid = dst.relnamespace
        WHERE fk.contype = 'f' AND :schema IN (src_ns.nspname, dst_ns.nspname)
    """), {"schema": schema}).mappings().all()


def _isolate_price_work_successors(connection, operations, schema, later_tables, parity_tables):
    from app.modules.project_master_data.supplier_group_models import GROUP_FACTS

    groups = tuple(model.__table__ for model in GROUP_FACTS)
    group_names = {table.name for table in groups}
    present = group_names & set(inspect(connection).get_table_names(schema=schema))
    if present:
        assert present == group_names
        foreign_keys = _historical_foreign_keys(connection, schema)
        assert all(row["source_schema"] == row["target_schema"] == schema for row in foreign_keys)
        expected = {(table.name, fk.name, fk.referred_table.name) for table in groups for fk in table.foreign_key_constraints}
        assert {(row["source_table"], row["name"], row["target_table"]) for row in foreign_keys
                if row["source_table"] in present and row["validated"]} == expected
        assert all(row["source_table"] in present for row in foreign_keys if row["target_table"] in present)
        for table in groups:
            assert not connection.execute(text(f'SELECT 1 FROM "{schema}"."{table.name}" LIMIT 1')).first()
            for fk in sorted(table.foreign_key_constraints, key=lambda fk: fk.name):
                if fk.use_alter:
                    operations.drop_constraint(fk.name, table.name, schema=schema, type_="foreignkey")
        for table in reversed(groups):
            operations.drop_table(table.name, schema=schema)
        assert group_names.isdisjoint(inspect(connection).get_table_names(schema=schema))

    successor_tables = (
        "project_price_work_confirmation_withdrawals",
        "project_price_work_confirmation_pairs",
        "project_price_work_confirmation_lines",
        "project_price_work_confirmations",
        "project_price_work_source_retirements",
        "project_price_work_selections",
        "project_price_work_source_inputs",
        "project_price_work_source_revisions",
        "price_work_business_command_receipts",
    )
    receipt_table = "price_work_business_command_receipts"
    reciprocal = {
        "rt_a3_fk_receipt_source_revision": (
            "project_price_work_source_revisions", "result_source_revision_id", "id",
        ),
        "rt_a3_fk_receipt_selection": (
            "project_price_work_selections", "result_selection_id", "id",
        ),
        "rt_a3_fk_receipt_retired_source_revision": (
            "project_price_work_source_retirements", "result_retired_source_revision_id", "source_revision_id",
        ),
        "rt_a3_fk_receipt_confirmation": (
            "project_price_work_confirmations", "result_confirmation_id", "id",
        ),
        "rt_a3_fk_receipt_withdrawn_confirmation": (
            "project_price_work_confirmation_withdrawals", "result_withdrawn_confirmation_id", "confirmation_id",
        ),
    }
    isolated_edges = {
        (receipt_table, name): (
            target,
            f"FOREIGN KEY (organization_id, project_id, {result_column}, id) REFERENCES "
            f"{target}(organization_id, project_id, {target_column}, receipt_id) "
            "ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED",
        )
        for name, (target, result_column, target_column) in reciprocal.items()
    }
    journal = "project_case_policy_journal"
    isolated_edges.update({
        (source, name): (
            journal,
            "FOREIGN KEY (organization_id, project_id, invocation_epoch) REFERENCES "
            "project_case_policy_journal(organization_id, project_id, epoch) ON DELETE RESTRICT",
        )
        for source, name in (
            ("asset_review_command_receipts", "rt_a3_fk_ar_epoch"),
            ("asset_workbench_command_receipts", "rt_a3_fk_aw_epoch"),
        )
    })
    owned_tables = set(connection.execute(text("""
        SELECT relname FROM pg_class
        WHERE relnamespace = to_regnamespace(:schema) AND relkind = 'r' AND NOT relispartition
          AND relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
    """), {"schema": schema}).scalars())
    assert set(successor_tables + later_tables) | parity_tables <= owned_tables
    for table in (*successor_tables, journal, "asset_review_command_receipts", "asset_workbench_command_receipts"):
        assert not connection.execute(text(f'SELECT 1 FROM "{schema}"."{table}" LIMIT 1')).first(), table

    foreign_keys = _historical_foreign_keys(connection, schema)
    assert all(fk["source_schema"] == fk["target_schema"] == schema for fk in foreign_keys)
    assert {
        (fk["source_table"], fk["name"]): (fk["target_table"], fk["definition"])
        for fk in foreign_keys
        if (fk["source_table"], fk["name"]) in isolated_edges and fk["validated"]
    } == isolated_edges
    predecessor_cycles = {
        ("project_case_policy", "fk_rt_policy_current_journal"),
        ("price_work_command_receipts", "fk_rt_receipt_journal"),
        ("project_asset_workbench_confirmations", "fk_aw_confirmation_reversal"),
    }
    order = {table: index for index, table in enumerate(successor_tables + later_tables)}
    removed_edges = isolated_edges.keys() | predecessor_cycles
    for fk in foreign_keys:
        source, target = fk["source_table"], fk["target_table"]
        if target in order and source != target and (source, fk["name"]) not in removed_edges:
            assert source in order and order[source] < order[target], fk

    for table, name in isolated_edges:
        operations.drop_constraint(name, table, schema=schema, type_="foreignkey")
    for table in successor_tables:
        operations.drop_table(table, schema=schema)

    assert set(successor_tables).isdisjoint(inspect(connection).get_table_names(schema=schema))
    assert not any(
        fk["source_table"] in successor_tables or fk["target_table"] in successor_tables
        or (fk["source_table"], fk["name"]) in isolated_edges
        for fk in _historical_foreign_keys(connection, schema)
    )


def test_postgresql_prior_head_upgrade_downgrade_upgrade_historical_parity():
    engine = _postgres_engine_or_skip()
    schema = f"s13_pr004_{uuid.uuid4().hex}"
    migration_path = (
        Path(__file__).parents[1]
        / "alembic"
        / "versions"
        / "b4c5d6e7f8a9_create_column_mapping_memory.py"
    )
    spec = importlib.util.spec_from_file_location("s13_pr004_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    mapping_tables = {
        "column_mapping_profiles",
        "column_mapping_fields",
        "column_mapping_decisions",
        "column_mapping_profile_usages",
    }
    lineage_parent_tables = {
        "users",
        "customers",
        "projects",
        "import_source_artifacts",
        "workbook_structure_snapshots",
    }
    parity_tables = mapping_tables | lineage_parent_tables
    owned_parent_constraints = {
        "uq_s13_pr004_user_tenant_id",
        "uq_s13_pr004_customer_tenant_id",
        "uq_s13_pr004_project_tenant_customer_id",
        "uq_workbook_structure_tenant_source_id",
        "fk_source_artifact_creator_tenant",
        "fk_workbook_structure_creator_tenant",
    }
    rt_a_tables = (
        "project_case_policy_journal",
        "price_work_command_receipts",
        "project_case_cutover_admissions",
        "project_case_policy",
    )
    later_tables = (
        *rt_a_tables,
        "preliminary_project_create_receipts",
        "quotation_document_import_receipts",
        "quotation_document_import_requests",
        "supplier_quote_items",
        "supplier_quote_facts",
        "supplier_quote_receipts",
        "project_price_evidence_withdrawals",
        "project_price_evidence_confirmations",
        "project_price_evidence_decisions",
        "project_price_evidence_sources",
        "price_evidence_receipts",
        "project_asset_workbench_withdrawals",
        "project_asset_workbench_confirmations",
        "asset_workbench_command_receipts",
        "asset_line_decision_reversals",
        "asset_line_human_decisions",
        "asset_line_validation_generations",
        "asset_review_command_receipts",
        "project_asset_review_seals",
            "column_mapping_legacy_selection_receipts",
            "project_column_mapping_authorities",
        "preliminary_project_lifecycle_command_receipts",
        "preliminary_analysis_finalize_attempts",
        "preliminary_analysis_snapshots",
        "project_official_intake_commits",
        "preliminary_result_artifacts",
        "dossier_row_alignments",
        "dossier_alignment_runs",
        "dossier_extracted_rows",
        "dossier_extracted_tables",
        "dossier_extraction_snapshots",
        "task_job_attempts",
        "task_jobs",
        "dossier_source_files",
        "dossier_bundles",
        "learning_feedback_events",
        "contextual_asset_aliases",
        "asset_identity_decisions",
        "raw_asset_observations",
        "tenant_boundary_checks",
        "security_audit_logs",
        "security_events",
        "m365_exchange_operations",
        "m365_exchange_artifacts",
        "m365_connection_capabilities",
        "m365_connection_granted_scopes",
        "m365_revalidation_observations",
        "m365_managed_region_baselines",
        "m365_managed_content_baselines",
        "m365_revision_bindings",
        "m365_oauth_states",
        "onedrive_connections",
        "m365_encrypted_credentials",
        "storage_object_bindings",
        "document_storage_execution_states",
        "document_storage_execution_events",
        "document_storage_candidates",
        "document_storage_execution_intents",
        "document_revision_current_heads",
        "document_revisions",
        "document_records",
    )
    created_schema = False
    try:
        with engine.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            created_schema = True
            _use_historical_schema(connection, schema)
            Base.metadata.create_all(connection)
            isolate_empty_b2_successors(connection, schema)
            operations = Operations(MigrationContext.configure(connection))
            inspector = inspect(connection)
            rt_a_targets = {*rt_a_tables, "project_asset_review_seals"}
            assert {
                (table, fk["name"], fk["referred_table"])
                for table in rt_a_tables
                for fk in inspector.get_foreign_keys(table)
                if fk["referred_table"] in rt_a_targets
            } == {
                ("project_case_policy", "fk_rt_policy_current_journal", "project_case_policy_journal"),
                ("project_case_policy_journal", "fk_rt_journal_policy", "project_case_policy"),
                ("project_case_policy_journal", "fk_rt_journal_receipt", "price_work_command_receipts"),
                ("project_case_policy_journal", "fk_rt_journal_seal", "project_asset_review_seals"),
                ("price_work_command_receipts", "fk_rt_receipt_journal", "project_case_policy_journal"),
                ("price_work_command_receipts", "fk_rt_receipt_admission", "project_case_cutover_admissions"),
            }
            _isolate_price_work_successors(connection, operations, schema, later_tables, parity_tables)
            # Break both cycles so the journal can be dropped before its referenced tables.
            operations.drop_constraint(
                "fk_rt_policy_current_journal", "project_case_policy", schema=schema, type_="foreignkey"
            )
            operations.drop_constraint(
                "fk_rt_receipt_journal", "price_work_command_receipts", schema=schema, type_="foreignkey"
            )
            operations.drop_constraint(
                "fk_aw_confirmation_reversal", "project_asset_workbench_confirmations", schema=schema, type_="foreignkey"
            )
            for table_name in later_tables:
                operations.drop_table(table_name, schema=schema)
            assert set(later_tables).isdisjoint(inspect(connection).get_table_names())
            # This historical migration owns the Customer unique target; the
            # later G1.1A Project FK is outside its schema slice.
            operations.drop_constraint(
                "fk_project_customer_tenant", "projects", schema=schema, type_="foreignkey"
            )
            operations.drop_constraint(
                "uq_mapping_usage_generation_id",
                "column_mapping_profile_usages",
                schema=schema,
                type_="unique",
            )
            migration.op = operations
            migration.downgrade()
            assert mapping_tables.isdisjoint(inspect(connection).get_table_names())
            migration.upgrade()
            reference = {
                table_name: _table_signature(connection, table_name)
                for table_name in parity_tables
            }
            assert {
                "uq_mapping_decision_tenant_lineage_id",
                "fk_mapping_decision_project_customer_tenant",
            } <= {
                constraint.get("name")
                for constraint in (
                    inspect(connection).get_unique_constraints("column_mapping_decisions")
                    + inspect(connection).get_foreign_keys("column_mapping_decisions")
                )
            }
            migration.downgrade()

        for _cycle in range(2):
            with engine.begin() as connection:
                _use_historical_schema(connection, schema)
                operations = Operations(MigrationContext.configure(connection))
                migration.op = operations
                migration.upgrade()
                restored = set(inspect(connection).get_table_names())
                assert mapping_tables.issubset(restored)
                assert {
                    table_name: _table_signature(connection, table_name)
                    for table_name in parity_tables
                } == reference
                migration.downgrade()
                remaining = set(inspect(connection).get_table_names())
                assert mapping_tables.isdisjoint(remaining)
                remaining_constraint_names = {
                    constraint.get("name")
                    for table_name in lineage_parent_tables
                    for constraint in (
                        inspect(connection).get_unique_constraints(table_name)
                        + inspect(connection).get_foreign_keys(table_name)
                    )
                }
                assert owned_parent_constraints.isdisjoint(remaining_constraint_names)

        with engine.begin() as connection:
            _use_historical_schema(connection, schema)
            operations = Operations(MigrationContext.configure(connection))
            migration.op = operations
            migration.upgrade()
            assert {
                table_name: _table_signature(connection, table_name)
                for table_name in parity_tables
            } == reference
    finally:
        try:
            if created_schema:
                with engine.begin() as connection:
                    assert _historical_schema_owner(connection, schema) in (None, True)
                    assert all(fk["source_schema"] == fk["target_schema"] == schema
                               for fk in _historical_foreign_keys(connection, schema))
                    connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        finally:
            engine.dispose()
