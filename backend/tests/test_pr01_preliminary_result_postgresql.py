"""PostgreSQL-only concurrency and lock-order proof for PR-01 preliminary result generation."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import os
import threading
import uuid

import pytest
from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.modules.excel_import.infrastructure.object_storage import (
    FakeObjectStorage,
    set_object_storage_override,
)
from app.modules.excel_import.models import (
    ColumnMappingDecision,
    ColumnMappingDecisionKind,
    ColumnMappingDecisionOutcome,
    ColumnMappingMemoryScope,
    ColumnMappingProfileUsage,
    ColumnMappingProposalSourceKind,
    ImportSourceArtifact,
    ImportSourceArtifactState,
    WorkbookStructureDisposition,
    WorkbookStructureSnapshot,
)
from app.modules.project_master_data.application.official_intake_service import (
    commit_project_official_intake,
)
from app.modules.project_master_data.application.preliminary_result_service import (
    generate_preliminary_result_artifact,
)
import app.modules.project_master_data.application.preliminary_result_service as result_service
from app.modules.project_master_data.application.preliminary_result_currentness import (
    CurrentResultCorruption, select_current_result,
)
from app.modules.project_master_data.models import (
    AuditEvent,
    Customer,
    CustomerStatus,
    ImportBatchStatus,
    OrganizationProfile,
    OrganizationStatus,
    PreliminaryAnalysisSnapshot,
    PreliminaryResultArtifact,
    Project,
    ProjectAssetImportBatch,
    ProjectOfficialIntakeCommit,
    ProjectWorkflowStatus,
    Role,
    User,
    UserRole,
    UserStatus,
)


RESULT_PERMISSION = "project:preliminary_result:generate"
OFFICIAL_INTAKE_PERMISSION = "project:official_intake:commit"


def _postgres_engine_or_skip():
    url = os.getenv("TEST_DATABASE_URL")
    if not url or not url.startswith("postgres"):
        if os.getenv("CI") == "true":
            pytest.fail("CI=true requires PostgreSQL TEST_DATABASE_URL for PR-01 preliminary result")
        pytest.skip("PR-01 preliminary result concurrency proof requires PostgreSQL TEST_DATABASE_URL")
    engine = create_engine(url, connect_args={"connect_timeout": 5}, pool_pre_ping=True)
    with engine.connect() as connection:
        exists = connection.execute(
            text("SELECT to_regclass('preliminary_result_artifacts')")
        ).scalar_one()
    if exists is None:
        engine.dispose()
        if os.getenv("CI") == "true":
            pytest.fail("CI PostgreSQL is not migrated to the PR-01 preliminary result head")
        pytest.skip("PostgreSQL is not migrated to the PR-01 preliminary result head")
    return engine


def _make_xlsx_bytes(*, rows: list[tuple[str, float]]) -> bytes:
    import io

    wb = Workbook()
    ws = wb.active
    ws.title = "Assets"
    ws.cell(row=1, column=1, value="Tên tài sản")
    ws.cell(row=2, column=1, value="Tên tài sản")
    ws.cell(row=1, column=2, value="Số lượng")
    ws.cell(row=2, column=2, value="Số lượng")
    ws.cell(row=1, column=3, value="Ghi chú")
    ws.cell(row=2, column=3, value="Ghi chú")
    for index, (name, qty) in enumerate(rows, start=3):
        ws.cell(row=index, column=1, value=name)
        ws.cell(row=index, column=2, value=qty)
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output.read()


def _mapping_snapshot(*, artifact_id, generation, source_checksum, structure_id, max_row: int):
    return {
        "contract_version": "s13-pr-004-v1",
        "source": {
            "source_artifact_id": str(artifact_id),
            "generation": generation,
            "checksum_sha256": source_checksum,
        },
        "structure": {
            "structure_snapshot_id": str(structure_id),
            "snapshot_version": 1,
            "rule_version": "s13-pr-003-v3",
            "analysis_digest_sha256": "b" * 64,
        },
        "template_fingerprint_sha256": "c" * 64,
        "candidate": {
            "candidate_index": 0,
            "sheet_name": "Assets",
            "header_start_row": 1,
            "header_end_row": 2,
            "data_start_row": 3,
            "min_row": 1,
            "max_row": max_row,
            "min_column": 1,
            "max_column": 3,
        },
        "fields": [
            {
                "source_column_index": 1,
                "source_column_letter": "A",
                "original_header": "Tên tài sản",
                "semantic_role": "raw_asset_name",
            },
            {
                "source_column_index": 2,
                "source_column_letter": "B",
                "original_header": "Số lượng",
                "semantic_role": "quantity",
            },
            {
                "source_column_index": 3,
                "source_column_letter": "C",
                "original_header": "Ghi chú",
                "semantic_role": "ignore",
            },
        ],
    }


def _seed(setup: Session, *, suffix: str):
    rows = [("Máy bơm 10HP", 2.0)]
    source_data = _make_xlsx_bytes(rows=rows)
    import hashlib

    source_checksum = hashlib.sha256(source_data).hexdigest()

    org = OrganizationProfile(
        legal_name=f"PG Preliminary Result Org {suffix}",
        organization_slug=f"pg-preliminary-result-{suffix}-{uuid.uuid4().hex[:8]}",
        status=OrganizationStatus.ACTIVE,
    )
    setup.add(org)
    setup.flush()
    actor = User(
        organization_id=org.id,
        email=f"pg-preliminary-result-{suffix}-{uuid.uuid4().hex[:8]}@example.com",
        full_name="PG Preliminary Result Human",
        status=UserStatus.ACTIVE,
    )
    setup.add(actor)
    setup.flush()
    role = Role(
        code=f"pg-preliminary-result-{suffix}-{uuid.uuid4().hex[:8]}",
        display_name="PG Preliminary Result Fixture",
        permissions=[RESULT_PERMISSION, OFFICIAL_INTAKE_PERMISSION],
    )
    setup.add(role)
    setup.flush()
    setup.add(UserRole(user_id=actor.id, role_id=role.id, is_active=True))
    customer = Customer(
        organization_id=org.id,
        legal_name=f"PG Preliminary Result Customer {suffix}",
        status=CustomerStatus.ACTIVE,
        created_by=actor.id,
    )
    setup.add(customer)
    setup.flush()
    project = Project(
        organization_id=org.id,
        customer_id=customer.id,
        code=f"PG-PR-{suffix}-{uuid.uuid4().hex[:6]}",
        name=f"PG Preliminary Result Project {suffix}",
        status=ProjectWorkflowStatus.DRAFT,
        created_by=actor.id,
    )
    setup.add(project)
    setup.flush()
    batch = ProjectAssetImportBatch(
        organization_id=org.id,
        project_id=project.id,
        source_filename="danh-muc-v1.xlsx",
        status=ImportBatchStatus.PARSED.value,
        total_rows=1,
        valid_rows=1,
        created_by_user_id=actor.id,
    )
    setup.add(batch)
    setup.flush()
    artifact = ImportSourceArtifact(
        organization_id=org.id,
        project_id=project.id,
        import_batch_id=batch.id,
        generation=1,
        original_filename="danh-muc-v1.xlsx",
        detected_format="xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        file_size_bytes=len(source_data),
        checksum_sha256=source_checksum,
        storage_object_key=f"import-sources/{project.id}/v1.xlsx",
        state=ImportSourceArtifactState.AVAILABLE.value,
        created_by_user_id=actor.id,
    )
    setup.add(artifact)
    setup.flush()
    batch.current_source_artifact_id = artifact.id
    project.current_preliminary_import_batch_id = batch.id
    setup.flush()
    structure = WorkbookStructureSnapshot(
        organization_id=org.id,
        project_id=project.id,
        import_batch_id=batch.id,
        source_artifact_id=artifact.id,
        snapshot_version=1,
        source_checksum_sha256=source_checksum,
        rule_version="s13-pr-003-v3",
        adapter_name="excel",
        adapter_version="1.0",
        disposition=WorkbookStructureDisposition.PROPOSED.value,
        candidate_count=1,
        structure_payload={"sheet": "Assets"},
        analysis_digest_sha256="b" * 64,
        created_by_user_id=actor.id,
    )
    setup.add(structure)
    setup.flush()
    proposal_decision = ColumnMappingDecision(
        organization_id=org.id,
        customer_id=customer.id,
        project_id=project.id,
        import_batch_id=batch.id,
        source_artifact_id=artifact.id,
        structure_snapshot_id=structure.id,
        decision_kind=ColumnMappingDecisionKind.PROPOSAL.value,
        outcome=ColumnMappingDecisionOutcome.PROPOSED.value,
        memory_scope=ColumnMappingMemoryScope.NONE.value,
        actor_user_id=actor.id,
        command_id=uuid.uuid4(),
        proposal_source_kind=ColumnMappingProposalSourceKind.HUMAN.value,
        proposal_source_version="1.0",
        mapping_contract_version="v1",
        template_fingerprint_sha256="c" * 64,
        mapping_snapshot={"roles": []},
        mapping_digest_sha256="d" * 64,
        before_summary={},
        after_summary={},
    )
    setup.add(proposal_decision)
    setup.flush()
    decision = ColumnMappingDecision(
        organization_id=org.id,
        customer_id=customer.id,
        project_id=project.id,
        import_batch_id=batch.id,
        source_artifact_id=artifact.id,
        structure_snapshot_id=structure.id,
        decision_kind=ColumnMappingDecisionKind.CONFIRMATION.value,
        outcome=ColumnMappingDecisionOutcome.ACCEPTED.value,
        memory_scope=ColumnMappingMemoryScope.NONE.value,
        proposal_decision_id=proposal_decision.id,
        actor_user_id=actor.id,
        command_id=uuid.uuid4(),
        proposal_source_kind=ColumnMappingProposalSourceKind.HUMAN.value,
        proposal_source_version="1.0",
        mapping_contract_version="v1",
        template_fingerprint_sha256="c" * 64,
        mapping_snapshot=_mapping_snapshot(
            artifact_id=artifact.id,
            generation=1,
            source_checksum=source_checksum,
            structure_id=structure.id,
            max_row=2 + len(rows),
        ),
        mapping_digest_sha256="d" * 64,
        before_summary={},
        after_summary={},
    )
    setup.add(decision)
    setup.flush()
    usage = ColumnMappingProfileUsage(
        organization_id=org.id,
        customer_id=customer.id,
        project_id=project.id,
        import_batch_id=batch.id,
        source_artifact_id=artifact.id,
        structure_snapshot_id=structure.id,
        confirmation_decision_id=decision.id,
        command_id=uuid.uuid4(),
        materialization_contract_version="v1",
        mapping_contract_version="v1",
        template_fingerprint_sha256="c" * 64,
        mapping_snapshot=decision.mapping_snapshot,
        mapping_digest_sha256="d" * 64,
        source_checksum_sha256=source_checksum,
        structure_digest_sha256="b" * 64,
        materialized_asset_row_count=1,
        created_by_user_id=actor.id,
    )
    setup.add(usage)
    setup.flush()

    line_manifest = [
        {
            "identity": "Máy bơm 10HP",
            "accepted_price_basis": "internet_survey",
            "confirmed_reference_price": 1_000_000.0,
            "transport_percentage": 5.0,
            "proposed_unit_price": 1_050_000.0,
            "human_line_confirmed": True,
            "has_unresolved_blocking_line": False,
            "source_row_number": 3,
            "quantity": 2.0,
        }
    ]
    snapshot = PreliminaryAnalysisSnapshot(
        organization_id=org.id,
        customer_id=customer.id,
        project_id=project.id,
        version=1,
        import_batch_id=batch.id,
        source_artifact_id=artifact.id,
        structure_snapshot_id=structure.id,
        mapping_decision_id=decision.id,
        mapping_profile_usage_id=usage.id,
        source_artifact_generation=artifact.generation,
        mapping_decision_digest_sha256=decision.mapping_digest_sha256,
        profile_usage_mapping_digest_sha256=usage.mapping_digest_sha256,
        line_manifest=line_manifest,
        line_manifest_digest_sha256=result_service._sha256_hex(
            result_service._canonical_json(line_manifest)
        ),
        finalized_by_user_id=actor.id,
        idempotency_key=f"pg-preliminary-analysis-{suffix}",
        request_digest_sha256="e" * 64,
    )
    setup.add(snapshot)
    setup.commit()

    fake_storage = FakeObjectStorage()
    fake_storage._objects[artifact.storage_object_key] = source_data
    fake_storage._content_types[artifact.storage_object_key] = artifact.content_type

    snapshot_digest = result_service._snapshot_canonical_digest(snapshot)
    request_digest = result_service._request_digest(
        actor_id=actor.id,
        project_id=project.id,
        snapshot_id=snapshot.id,
        snapshot_digest=snapshot_digest,
        expected_project_version=project.row_version,
    )
    expected_artifact_id = result_service._artifact_id(
        org_id=org.id,
        normalized_key="pg-preliminary-result-key",
        request_digest=request_digest,
    )

    return {
        "org_id": org.id,
        "customer_id": customer.id,
        "actor_id": actor.id,
        "project_id": project.id,
        "project_version": project.row_version,
        "snapshot_id": snapshot.id,
        "usage_id": usage.id,
        "expected_artifact_id": expected_artifact_id,
        "fake_storage": fake_storage,
    }


@pytest.mark.parametrize("write_zone,read_zone", [("Asia/Bangkok", "UTC"), ("UTC", "Asia/Bangkok")])
@pytest.mark.parametrize("switch_at_t2", [False, True], ids=["retained-currentness", "t2-switch-after-object-io"])
def test_postgresql_lineage_survives_session_timezone_changes(monkeypatch, write_zone, read_zone, switch_at_t2):
    engine = _postgres_engine_or_skip()
    zone = read_zone if switch_at_t2 else write_zone
    phases = []

    @event.listens_for(engine, "checkout")
    def zone_on_checkout(connection, *_):
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('TimeZone', %s, false)", (zone,))
        connection.commit()

    def fingerprint(db, ids):
        return db.execute(text("""SELECT r.id, r.version, r.lineage_manifest, r.content_checksum_sha256,
                                    r.source_snapshot_sha256, r.request_digest_sha256, a.id, a.payload
            FROM preliminary_result_artifacts r JOIN audit_events a ON a.organization_id=r.organization_id
                AND a.entity_id=r.id AND a.event_name='PreliminaryResultArtifactGenerated'
            WHERE r.organization_id=:org_id AND r.project_id=:project_id ORDER BY r.version"""), ids).all()

    try:
        with Session(engine, expire_on_commit=False) as owner:
            ids = _seed(owner, suffix="pm-b1-14")
            assert owner.scalar(text("SHOW TimeZone")) == zone
            initial_pid = owner.scalar(text("SELECT pg_backend_pid()"))
            initial_zone = zone
            set_object_storage_override(ids["fake_storage"])
            build = result_service._t1_build_and_put_object
            insert = result_service._t2_insert_artifact

            def capture_after_io(ctx, storage):
                nonlocal zone
                output = build(ctx, storage)
                phases.append(datetime.fromisoformat(ctx.lineage_manifest["analysis_snapshot"]["finalized_at"]))
                assert not owner.in_transaction()
                if switch_at_t2:
                    zone = write_zone
                    engine.dispose()
                return output

            def observe_t2(db, **kwargs):
                assert db.scalar(text("SHOW TimeZone")) == write_zone
                if switch_at_t2:
                    assert db.scalar(text("SELECT pg_backend_pid()")) != initial_pid
                return insert(db, **kwargs)

            monkeypatch.setattr(result_service, "_t1_build_and_put_object", capture_after_io)
            monkeypatch.setattr(result_service, "_t2_insert_artifact", observe_t2)
            artifact = generate_preliminary_result_artifact(
                owner, actor=owner.get(User, ids["actor_id"]), org_id=ids["org_id"], project_id=ids["project_id"],
                preliminary_analysis_snapshot_id=ids["snapshot_id"], expected_project_version=ids["project_version"],
                idempotency_key="pg-preliminary-result-key", confirmed=True,
            )
            assert artifact.id == ids["expected_artifact_id"]
            timestamp = datetime.fromisoformat(artifact.lineage_manifest["analysis_snapshot"]["finalized_at"])
            assert phases == [timestamp]
            assert timestamp.utcoffset() == timedelta(hours=7 if write_zone == "Asia/Bangkok" else 0)
            if switch_at_t2:
                assert phases[0].utcoffset() == timedelta(hours=7 if initial_zone == "Asia/Bangkok" else 0)
            assert ids["fake_storage"].head(artifact.storage_object_key).size == artifact.file_size_bytes
            before = fingerprint(owner, ids)
            assert len(before) == 1
        zone = read_zone
        engine.dispose()
        with Session(engine) as witness:
            assert witness.scalar(text("SHOW TimeZone")) == read_zone
            analysis = witness.get(PreliminaryAnalysisSnapshot, ids["snapshot_id"])
            retained = select_current_result(witness, org_id=ids["org_id"], project_id=ids["project_id"], current_analysis=analysis)
            assert retained.id == artifact.id and retained.lineage_manifest == artifact.lineage_manifest
            assert fingerprint(witness, ids) == before
            if not switch_at_t2:
                _assert_lineage_tampering_rejected(witness, ids, analysis, retained)
                assert fingerprint(witness, ids) == before
    finally:
        set_object_storage_override(None)
        engine.dispose()


def _assert_lineage_tampering_rejected(db, ids, analysis, retained):
    original = retained.lineage_manifest
    timestamp = datetime.fromisoformat(original["analysis_snapshot"]["finalized_at"])
    changed_at = (timestamp + timedelta(microseconds=1)).isoformat()
    for block, field, replacement in [
        ("analysis_snapshot", "finalized_at", changed_at),
        ("analysis_snapshot", "finalized_at", timestamp.replace(tzinfo=None).isoformat()),
        ("analysis_snapshot", "finalized_at", "invalid"),
        ("analysis_snapshot", "finalized_at", timestamp.strftime("%Y-%m-%dT%H:%M:%S.%f") + "1+00:00"),
        ("analysis_snapshot", "finalized_at", None),
        ("analysis_snapshot", "version", True),
        ("analysis_snapshot", "canonical_digest_sha256", "0" * 64),
        ("source_workbook", "checksum_sha256", "0" * 64),
        ("mapping", "decision_digest_sha256", "0" * 64),
        ("output_layout", "extra", 1),
        (None, "project_id", str(uuid.uuid4())),
    ]:
        candidate = deepcopy(original)
        section = candidate if block is None else candidate[block]
        if replacement is None:
            section.pop(field)
        else:
            section[field] = replacement
        rollback = db.begin_nested()
        try:
            retained.lineage_manifest = candidate
            db.flush()
            with pytest.raises(CurrentResultCorruption):
                select_current_result(db, org_id=ids["org_id"], project_id=ids["project_id"], current_analysis=analysis)
        finally:
            rollback.rollback()
    assert retained.lineage_manifest == original


def test_lineage_comparator_rejects_invalid_identical_values_and_keeps_exact_sqlite_naive_match():
    match = result_service._lineage_manifests_match
    aware = "2026-08-18T10:00:00.123456+07:00"
    manifest = {"analysis_snapshot": {"finalized_at": aware, "version": 1}, "layout": {"version": 1}}
    copy = deepcopy(manifest)
    copy["analysis_snapshot"]["finalized_at"] = "2026-08-18T03:00:00.123456Z"
    assert match(manifest, copy)
    assert manifest["analysis_snapshot"]["finalized_at"] == aware
    assert copy["analysis_snapshot"]["finalized_at"].endswith("Z")
    for malformed in (None, 0, "invalid", "2026-02-30T10:00:00+07:00", "2026-08-18T10:00:00+00:60",
                      "2026-08-18T10:00:00.1234567+07:00", "2026-08-18T10:00:00.123456+00:00:00.000001"):
        copy["analysis_snapshot"]["finalized_at"] = malformed
        assert not match(copy, copy, allow_naive=True)
    for missing in ({}, {"analysis_snapshot": None}, {"analysis_snapshot": {}}):
        assert not match(missing, missing, allow_naive=True)
    copy["analysis_snapshot"]["finalized_at"] = "2026-08-18T10:00:00.123456"
    assert not match(copy, copy)
    assert match(copy, copy, allow_naive=True)
    assert not match(copy, manifest, allow_naive=True)
    naive_alternate = deepcopy(copy)
    copy["analysis_snapshot"]["finalized_at"] = "2026-08-18T10:00:00.120000"
    naive_alternate["analysis_snapshot"]["finalized_at"] = "2026-08-18T10:00:00.12"
    assert not match(copy, naive_alternate, allow_naive=True)
    naive_alternate["analysis_snapshot"]["finalized_at"] = copy["analysis_snapshot"]["finalized_at"]
    naive_alternate["analysis_snapshot"]["version"] = True
    assert not match(copy, naive_alternate, allow_naive=True)


def test_postgresql_generation_refuses_one_microsecond_drift_after_object_io(monkeypatch):
    engine = _postgres_engine_or_skip()
    try:
        with Session(engine, expire_on_commit=False) as owner:
            ids = _seed(owner, suffix="pm-b1-14-instant-drift")
            storage = ids["fake_storage"]
            set_object_storage_override(storage)
            build = result_service._t1_build_and_put_object
            observed = []

            def drift_after_object_io(ctx, backend):
                output = build(ctx, backend)
                observed.append(ctx.storage_key)
                assert storage.head(ctx.storage_key) is not None
                with engine.begin() as other:
                    assert other.execute(text("UPDATE preliminary_analysis_snapshots SET "
                        "finalized_at=finalized_at + interval '1 microsecond' WHERE id=:snapshot_id"), ids).rowcount == 1
                return output

            monkeypatch.setattr(result_service, "_t1_build_and_put_object", drift_after_object_io)
            with pytest.raises(HTTPException) as failure:
                generate_preliminary_result_artifact(owner, actor=owner.get(User, ids["actor_id"]), org_id=ids["org_id"],
                    project_id=ids["project_id"], preliminary_analysis_snapshot_id=ids["snapshot_id"],
                    expected_project_version=ids["project_version"], idempotency_key="pg-preliminary-result-key", confirmed=True)
            assert failure.value.detail["error_code"] == "preliminary_result_lineage_changed"
            assert len(observed) == 1 and storage.head(observed[0]) is None
        with engine.connect() as witness:
            assert witness.scalar(text("SELECT count(*) FROM preliminary_result_artifacts WHERE project_id=:project_id"), ids) == 0
            assert witness.scalar(text("SELECT count(*) FROM audit_events WHERE organization_id=:org_id "
                                       "AND event_name='PreliminaryResultArtifactGenerated'"), ids) == 0
    finally:
        set_object_storage_override(None)
        engine.dispose()


def _run_pair(SessionLocal, *, work: list[tuple]):
    barrier = threading.Barrier(2, timeout=30)
    results: list[uuid.UUID] = []
    errors: list[BaseException] = []

    def worker(callable, *args):
        db: Session = SessionLocal()
        try:
            barrier.wait(timeout=30)
            result = callable(db, *args)
            results.append(result.id if hasattr(result, "id") else result)
        except BaseException as exc:
            errors.append(exc)
        finally:
            db.close()

    threads = [
        threading.Thread(target=worker, args=item, name=f"pr01-result-worker-{index}", daemon=True)
        for index, item in enumerate(work)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert all(not thread.is_alive() for thread in threads)
    return results, errors


def test_postgresql_snapshot_usage_fk_rejects_mismatched_usage_identity() -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    try:
        first = _seed(setup, suffix=f"pg-usage-fk-first-{uuid.uuid4().hex[:8]}")
        second = _seed(setup, suffix=f"pg-usage-fk-second-{uuid.uuid4().hex[:8]}")
        snapshot = setup.get(PreliminaryAnalysisSnapshot, first["snapshot_id"])
        assert snapshot is not None
        snapshot.mapping_profile_usage_id = second["usage_id"]

        with pytest.raises(IntegrityError):
            setup.commit()
        setup.rollback()
    finally:
        setup.close()
        engine.dispose()


def test_postgresql_concurrent_same_request_replays_with_one_artifact() -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    ids = None
    try:
        ids = _seed(setup, suffix=f"pg-same-{uuid.uuid4().hex[:8]}")
        set_object_storage_override(ids["fake_storage"])
        setup.close()

        def generate(db: Session, actor_id: uuid.UUID):
            actor = db.get(User, actor_id)
            return generate_preliminary_result_artifact(
                db,
                actor=actor,
                org_id=ids["org_id"],
                project_id=ids["project_id"],
                preliminary_analysis_snapshot_id=ids["snapshot_id"],
                expected_project_version=ids["project_version"],
                idempotency_key="pg-preliminary-result-key",
                confirmed=True,
                correlation_id="pg-same",
            )

        results, errors = _run_pair(
            SessionLocal,
            work=[
                (generate, ids["actor_id"]),
                (generate, ids["actor_id"]),
            ],
        )

        assert errors == []
        assert len(results) == 2
        assert results[0] == results[1]
        verify: Session = SessionLocal()
        try:
            assert verify.query(PreliminaryResultArtifact).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"]
            ).count() == 1
            assert verify.query(AuditEvent).filter_by(
                organization_id=ids["org_id"], event_name="PreliminaryResultArtifactGenerated"
            ).count() == 1
        finally:
            verify.close()
    finally:
        setup.close()
        engine.dispose()


def test_postgresql_concurrent_same_key_different_digest_is_typed_reuse() -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    ids = None
    try:
        ids = _seed(setup, suffix=f"pg-reuse-{uuid.uuid4().hex[:8]}")
        second_actor = User(
            organization_id=ids["org_id"],
            email=f"pg-reuse-peer-{uuid.uuid4().hex[:8]}@example.com",
            full_name="PG Preliminary Result Peer",
        )
        setup.add(second_actor)
        setup.flush()
        role = setup.query(Role).filter(Role.code.like("pg-preliminary-result-%")).first()
        setup.add(UserRole(user_id=second_actor.id, role_id=role.id, is_active=True))
        setup.commit()
        second_actor_id = second_actor.id
        set_object_storage_override(ids["fake_storage"])
        setup.close()

        def generate(db: Session, actor_id: uuid.UUID):
            actor = db.get(User, actor_id)
            return generate_preliminary_result_artifact(
                db,
                actor=actor,
                org_id=ids["org_id"],
                project_id=ids["project_id"],
                preliminary_analysis_snapshot_id=ids["snapshot_id"],
                expected_project_version=ids["project_version"],
                idempotency_key="pg-preliminary-result-key",
                confirmed=True,
                correlation_id="pg-reuse",
            )

        results, errors = _run_pair(
            SessionLocal,
            work=[
                (generate, ids["actor_id"]),
                (generate, second_actor_id),
            ],
        )

        assert len(results) == 1
        assert len(errors) == 1
        assert isinstance(errors[0], HTTPException)
        assert errors[0].status_code == 409
        assert errors[0].detail["error_code"] == "preliminary_result_idempotency_key_reused"
    finally:
        setup.close()
        engine.dispose()


def test_postgresql_concurrent_different_keys_allocate_distinct_versions() -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    ids = None
    try:
        ids = _seed(setup, suffix=f"pg-project-{uuid.uuid4().hex[:8]}")
        set_object_storage_override(ids["fake_storage"])
        setup.close()

        def generate(db: Session, actor_id: uuid.UUID, key: str):
            actor = db.get(User, actor_id)
            return generate_preliminary_result_artifact(
                db,
                actor=actor,
                org_id=ids["org_id"],
                project_id=ids["project_id"],
                preliminary_analysis_snapshot_id=ids["snapshot_id"],
                expected_project_version=ids["project_version"],
                idempotency_key=key,
                confirmed=True,
                correlation_id="pg-project",
            )

        results, errors = _run_pair(
            SessionLocal,
            work=[
                (generate, ids["actor_id"], "pg-project-key-a"),
                (generate, ids["actor_id"], "pg-project-key-b"),
            ],
        )

        assert len(results) == 2
        assert errors == []
        verify: Session = SessionLocal()
        try:
            versions = verify.query(PreliminaryResultArtifact.version).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"],
            ).all()
            assert sorted(version for (version,) in versions) == [1, 2]
            assert verify.query(AuditEvent).filter_by(
                organization_id=ids["org_id"],
                event_name="PreliminaryResultArtifactGenerated",
            ).count() == 2
        finally:
            verify.close()
    finally:
        setup.close()
        engine.dispose()


def test_postgresql_source_switch_during_object_io_cannot_publish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    ready = threading.Event()
    resume = threading.Event()
    results: list[PreliminaryResultArtifact] = []
    errors: list[BaseException] = []
    try:
        ids = _seed(setup, suffix=f"pg-source-race-{uuid.uuid4().hex[:8]}")
        set_object_storage_override(ids["fake_storage"])
        setup.close()
        original = result_service._t1_build_and_put_object

        def pause_after_object(ctx, storage):
            outcome = original(ctx, storage)
            ready.set()
            assert resume.wait(timeout=30)
            return outcome

        monkeypatch.setattr(result_service, "_t1_build_and_put_object", pause_after_object)

        def generate() -> None:
            db = SessionLocal()
            try:
                results.append(generate_preliminary_result_artifact(
                    db, actor=db.get(User, ids["actor_id"]), org_id=ids["org_id"],
                    project_id=ids["project_id"],
                    preliminary_analysis_snapshot_id=ids["snapshot_id"],
                    expected_project_version=ids["project_version"],
                    idempotency_key="pg-source-race-key", confirmed=True,
                ))
            except BaseException as exc:
                errors.append(exc)
            finally:
                db.close()

        worker = threading.Thread(target=generate, daemon=True)
        worker.start()
        assert ready.wait(timeout=30)
        with SessionLocal() as mutate:
            batch = mutate.query(ProjectAssetImportBatch).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"],
            ).with_for_update().one()
            batch.current_source_artifact_id = None
            mutate.commit()
        resume.set()
        worker.join(timeout=30)
        assert not worker.is_alive()
        assert results == []
        assert len(errors) == 1
        assert isinstance(errors[0], HTTPException)
        assert errors[0].detail["error_code"] == "preliminary_analysis_not_current"
        with SessionLocal() as verify:
            assert verify.query(PreliminaryResultArtifact).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"],
            ).count() == 0
            assert verify.query(AuditEvent).filter_by(
                organization_id=ids["org_id"], event_name="PreliminaryResultArtifactGenerated",
            ).count() == 0
    finally:
        resume.set()
        setup.close()
        engine.dispose()


def test_postgresql_candidate_read_does_not_hold_project_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    try:
        ids = _seed(setup, suffix=f"pg-object-lock-{uuid.uuid4().hex[:8]}")
        storage = ids["fake_storage"]
        set_object_storage_override(storage)
        original_open = storage.open_stream
        candidate_reads = []

        def inspect_candidate_lock(object_key: str):
            if "/preliminary-results/" in object_key:
                with SessionLocal() as probe:
                    project = probe.query(Project).filter_by(
                        id=ids["project_id"], organization_id=ids["org_id"],
                    ).with_for_update(nowait=True).one()
                    assert project.id == ids["project_id"]
                    probe.rollback()
                candidate_reads.append(object_key)
            return original_open(object_key)

        monkeypatch.setattr(storage, "open_stream", inspect_candidate_lock)
        result = generate_preliminary_result_artifact(
            setup, actor=setup.get(User, ids["actor_id"]), org_id=ids["org_id"],
            project_id=ids["project_id"], preliminary_analysis_snapshot_id=ids["snapshot_id"],
            expected_project_version=ids["project_version"],
            idempotency_key="pg-object-lock-key", confirmed=True,
        )
        assert result.version == 1
        assert candidate_reads == [result.storage_object_key]
    finally:
        setup.close()
        engine.dispose()


def test_postgresql_intake_during_regeneration_closes_t2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    ready = threading.Event()
    resume = threading.Event()
    errors: list[BaseException] = []
    try:
        ids = _seed(setup, suffix=f"pg-intake-race-{uuid.uuid4().hex[:8]}")
        set_object_storage_override(ids["fake_storage"])
        first = generate_preliminary_result_artifact(
            setup, actor=setup.get(User, ids["actor_id"]), org_id=ids["org_id"],
            project_id=ids["project_id"], preliminary_analysis_snapshot_id=ids["snapshot_id"],
            expected_project_version=ids["project_version"],
            idempotency_key="pg-preliminary-result-key", confirmed=True,
        )
        first_id = first.id
        setup.close()
        original = result_service._t1_build_and_put_object

        def pause_after_object(ctx, storage):
            outcome = original(ctx, storage)
            ready.set()
            assert resume.wait(timeout=30)
            return outcome

        monkeypatch.setattr(result_service, "_t1_build_and_put_object", pause_after_object)

        def regenerate() -> None:
            db = SessionLocal()
            try:
                generate_preliminary_result_artifact(
                    db, actor=db.get(User, ids["actor_id"]), org_id=ids["org_id"],
                    project_id=ids["project_id"], preliminary_analysis_snapshot_id=ids["snapshot_id"],
                    expected_project_version=ids["project_version"],
                    idempotency_key="pg-result-v2-race", confirmed=True,
                )
            except BaseException as exc:
                errors.append(exc)
            finally:
                db.close()

        worker = threading.Thread(target=regenerate, daemon=True)
        worker.start()
        assert ready.wait(timeout=30)
        with SessionLocal() as intake_db:
            committed = commit_project_official_intake(
                intake_db, actor=intake_db.get(User, ids["actor_id"]),
                org_id=ids["org_id"], project_id=ids["project_id"],
                preliminary_result_artifact_id=first_id,
                expected_project_version=ids["project_version"],
                expected_preliminary_result_version=1,
                idempotency_key="pg-intake-during-v2", confirmed=True,
            )
            assert committed.preliminary_result_artifact_id == first_id
        resume.set()
        worker.join(timeout=30)
        assert not worker.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], HTTPException)
        assert errors[0].detail["error_code"] == "official_intake_already_committed"
        with SessionLocal() as verify:
            assert verify.query(PreliminaryResultArtifact).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"],
            ).count() == 1
            assert verify.query(AuditEvent).filter_by(
                organization_id=ids["org_id"], event_name="PreliminaryResultArtifactGenerated",
            ).count() == 1
    finally:
        resume.set()
        setup.close()
        engine.dispose()


def test_postgresql_concurrent_generate_vs_official_intake_interleave() -> None:
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    ids = None
    try:
        ids = _seed(setup, suffix=f"pg-interleave-{uuid.uuid4().hex[:8]}")
        set_object_storage_override(ids["fake_storage"])
        setup.close()

        def generate(db: Session, actor_id: uuid.UUID):
            actor = db.get(User, actor_id)
            return generate_preliminary_result_artifact(
                db,
                actor=actor,
                org_id=ids["org_id"],
                project_id=ids["project_id"],
                preliminary_analysis_snapshot_id=ids["snapshot_id"],
                expected_project_version=ids["project_version"],
                idempotency_key="pg-preliminary-result-key",
                confirmed=True,
                correlation_id="pg-interleave-gen",
            )

        def commit(db: Session, actor_id: uuid.UUID):
            actor = db.get(User, actor_id)
            return commit_project_official_intake(
                db,
                actor=actor,
                org_id=ids["org_id"],
                project_id=ids["project_id"],
                preliminary_result_artifact_id=ids["expected_artifact_id"],
                expected_project_version=ids["project_version"],
                expected_preliminary_result_version=1,
                idempotency_key="pg-official-intake-key",
                confirmed=True,
                correlation_id="pg-interleave-commit",
            )

        results, errors = _run_pair(
            SessionLocal,
            work=[
                (generate, ids["actor_id"]),
                (commit, ids["actor_id"]),
            ],
        )

        # One succeeds, the other either succeeds or fails with not_found/race.
        assert len(results) >= 1
        assert len(errors) <= 1
        if errors:
            assert isinstance(errors[0], HTTPException)
            assert errors[0].status_code in (404, 409)
        verify: Session = SessionLocal()
        try:
            assert verify.query(PreliminaryResultArtifact).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"]
            ).count() == 1
            # Official intake commits exactly once when it wins the race.
            commit_count = verify.query(ProjectOfficialIntakeCommit).filter_by(
                organization_id=ids["org_id"], project_id=ids["project_id"]
            ).count()
            assert commit_count in (0, 1)
        finally:
            verify.close()
    finally:
        setup.close()
        engine.dispose()


@pytest.mark.parametrize(
    ("idempotency_key", "request_digest_sha256"),
    [
        ("unpaired-key", None),
        (None, "a" * 64),
    ],
)
def test_postgresql_unpaired_idempotency_key_and_digest_is_rejected_by_orm(
    idempotency_key: str | None,
    request_digest_sha256: str | None,
) -> None:
    """Pairing CHECK rejects key without digest and digest without key on migrated PostgreSQL."""
    engine = _postgres_engine_or_skip()
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    setup: Session = SessionLocal()
    try:
        ids = _seed(setup, suffix=f"pg-unpaired-{uuid.uuid4().hex[:8]}")
        artifact = PreliminaryResultArtifact(
            organization_id=ids["org_id"],
            customer_id=ids["customer_id"],
            project_id=ids["project_id"],
            version=1,
            original_filename="unpaired.xlsx",
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            file_size_bytes=1,
            content_checksum_sha256="a" * 64,
            storage_object_key=f"unpaired/{ids['project_id']}.xlsx",
            source_snapshot_sha256="b" * 64,
            lineage_manifest={"contract": "unpaired"},
            created_by_user_id=ids["actor_id"],
            idempotency_key=idempotency_key,
            request_digest_sha256=request_digest_sha256,
        )
        setup.add(artifact)
        with pytest.raises(IntegrityError):
            setup.commit()
        setup.rollback()
    finally:
        setup.close()
        engine.dispose()
