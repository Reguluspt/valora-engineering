"""PostgreSQL checks for the Project-first V1 writer and Case State reader seam."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app.api.projects import save_asset_line_draft
from app.api.workbench import create_session, execute_redo, execute_undo, save_inline_edit, save_selection
from app.core.config import get_settings
from app.db.session import engine
from app.modules.project_master_data.application.asset_review_authority import (
    _declare_case_dependencies,
    _hold_case_dependencies,
    _resolve_held_case_authority,
    resolve_authority,
)
from app.modules.project_master_data.application.case_policy import (
    _hold_case_project,
    enroll_dormant_case_policy,
)
from app.modules.project_master_data.application.case_state_projection import ProjectionIntegrityError
from app.modules.project_master_data.models import (
    InlineEditDraft, OrganizationProfile, Project, ProjectAssetLine, Role, Supplier, UndoRedoStackEntry, User, UserRole,
    WorkbenchSession, WorkbenchSelection,
)
from app.modules.project_master_data.workbench_schemas import (
    AssetLineDraftSaveRequest, InlineEditDraftCreate, WorkbenchSelectionSave, WorkbenchSessionCreate,
)
from tests.g2_asset_review_helpers import seed_guarded_entry
from tests.test_g2_authority import _apply, _ready


@pytest.fixture(scope="module")
def migrated():
    assert engine.dialect.name == "postgresql" and get_settings().valora_env == "test"
    assert os.environ.get("GITHUB_ACTIONS") == "true" or (
        engine.url.host == "127.0.0.1"
        and engine.url.port == 55417
        and engine.url.database == "valora_issue217_disposable_rt_a2_candidate"
    )
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "a2252c0f0001"


@pytest.fixture
def case(migrated):
    with Session(engine, expire_on_commit=False) as db:
        entry = seed_guarded_entry(db)
        scope = {"org_id": entry["org"].id, "project_id": entry["project"].id}
        enroll_dormant_case_policy(db, organization_id=scope["org_id"], project_id=scope["project_id"])
        db.commit()
        assert _apply(db, entry, _ready(db, entry))["created_count"] == 3
        scope["actor_id"] = entry["user"].id
        return scope


def _scope(case):
    return dict(org_id=case["org_id"], project_id=case["project_id"])


def _project_fence(db, case):
    return _hold_case_project(db, organization_id=case["org_id"], project_id=case["project_id"])


def test_held_reader_matches_canonical_and_rejects_other_transaction(case):
    with Session(engine) as setup:
        # A second organization-scoped supplier is outside the empty quote fact set.
        scope = _scope(case)
        setup.add(Supplier(organization_id=case["org_id"], legal_name="Synthetic unrelated supplier",
                           status="active", created_by=case["actor_id"]))
        setup.commit()

    with Session(engine.execution_options(isolation_level="REPEATABLE READ")) as canonical:
        expected = resolve_authority(canonical, **scope)

    with Session(engine) as db:
        declared = _declare_case_dependencies(db, **scope)
        project = _project_fence(db, case)
        with pytest.raises(HTTPException, match="dependency membership changed"):
            _hold_case_dependencies(db, project_fence=project, declared=replace(declared, line_ids=()))
        held = _hold_case_dependencies(db, project_fence=project, declared=declared)
        with pytest.raises(ProjectionIntegrityError):
            resolve_authority(db, **scope)

        sql_seen = []

        def capture(_conn, _cursor, statement, _parameters, _context, _many):
            sql_seen.append(statement)

        conn = db.connection()
        event.listen(conn, "before_cursor_execute", capture)
        try:
            actual = _resolve_held_case_authority(db, held=held)
        finally:
            event.remove(conn, "before_cursor_execute", capture)
        assert actual.case_version == expected.case_version
        assert actual.facts == expected.facts
        assert actual.seal_current and actual.lineage_current
        assert any("FROM suppliers" in sql for sql in sql_seen)
        assert all("FOR UPDATE" not in sql.upper() and "FOR SHARE" not in sql.upper() for sql in sql_seen)
        with Session(engine) as distinct:
            with pytest.raises(HTTPException, match="fence is no longer held"):
                _resolve_held_case_authority(distinct, held=held)
        with pytest.raises(HTTPException, match="fence is unavailable"):
            _resolve_held_case_authority(db, held=replace(held))
        db.rollback()
        with pytest.raises(HTTPException, match="fence is no longer held"):
            _resolve_held_case_authority(db, held=held)


def test_project_draft_waits_and_read_fence_observes_only_committed_draft(case):
    scope = _scope(case)
    entered = Event()
    waiter = {}

    def write_draft():
        with Session(engine) as db:
            actor = db.get(User, case["actor_id"])
            line = db.scalar(select(ProjectAssetLine).where(
                ProjectAssetLine.project_id == case["project_id"],
            ).order_by(ProjectAssetLine.id))
            waiter["pid"] = db.scalar(text("SELECT pg_backend_pid()"))
            entered.set()
            return save_asset_line_draft(
                line_id=line.id, project_id=case["project_id"], db=db, current_user=actor,
                payload=AssetLineDraftSaveRequest(
                    field_key="appraised_unit_price", draft_value="12.50",
                    version_token=str(line.row_version),
                ),
            )

    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as fixed, Session(engine) as observer:
        declared = _declare_case_dependencies(fixed, **scope)
        held = _hold_case_dependencies(fixed, project_fence=_project_fence(fixed, case), declared=declared)
        blocker = fixed.scalar(text("SELECT pg_backend_pid()"))
        writer = pool.submit(write_draft)
        try:
            assert entered.wait(5)
            limit = time.monotonic() + 8
            while time.monotonic() < limit:
                blockers = observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": waiter["pid"]})
                if blocker in blockers:
                    break
                time.sleep(0.02)
            else:
                pytest.fail("Project did not block the actual draft writer")
            assert not writer.done()
            assert _resolve_held_case_authority(fixed, held=held).seal_current
        finally:
            fixed.rollback()
        assert writer.result(timeout=10)["field_key"] == "appraised_unit_price"
        select_drafts = select(func.count()).select_from(InlineEditDraft).join(WorkbenchSession).where(
            WorkbenchSession.project_id == case["project_id"],
        )
        assert observer.scalar(select_drafts) == 1
        with Session(engine) as following:
            _project_fence(following, case)
            with pytest.raises(HTTPException, match="unsupported quote, document or draft dependency"):
                _declare_case_dependencies(following, **scope)


def test_workbench_v1_mutation_and_resume(case):
    with Session(engine, expire_on_commit=False) as db:
        actor = db.get(User, case["actor_id"])
        line = db.scalar(select(ProjectAssetLine).where(
            ProjectAssetLine.project_id == case["project_id"],
        ).order_by(ProjectAssetLine.id))
        new = Response()
        existing = Response()
        session = create_session(WorkbenchSessionCreate(project_id=case["project_id"]), new,
                                 db=db, current_user=actor)
        resumed = create_session(WorkbenchSessionCreate(project_id=case["project_id"]), existing,
                                 db=db, current_user=actor)
        assert (new.status_code, existing.status_code, session.id) == (201, 200, resumed.id)
        selection = save_selection(session.id, WorkbenchSelectionSave(
            selected_target_type="project_asset_line", selected_target_ids=[str(line.id)],
        ), db=db, current_user=actor)
        draft = save_inline_edit(session.id, InlineEditDraftCreate(
            target_type="project_asset_line", target_id=line.id, field_key="description",
            draft_value={"value": "Synthetic description"}, base_row_version=line.row_version,
        ), db=db, current_user=actor)
        assert draft.session_id == session.id
        undo = execute_undo(session.id, db=db, current_user=actor)
        assert undo.is_undone
        redo = execute_redo(session.id, db=db, current_user=actor)
        assert not redo.is_undone and redo.id == undo.id

    with Session(engine) as observer:
        assert observer.get(WorkbenchSelection, selection.id).session_id == session.id
        assert observer.get(UndoRedoStackEntry, redo.id).is_undone is False
        assert observer.get(InlineEditDraft, draft.id).target_id == line.id


def test_held_reader_excludes_draft_committed_by_earlier_owner(case):
    with Session(engine, expire_on_commit=False) as setup:
        session = WorkbenchSession(project_id=case["project_id"], user_id=case["actor_id"])
        setup.add(session)
        setup.commit()
        session_id = session.id
        line_id = setup.scalar(select(ProjectAssetLine.id).where(
            ProjectAssetLine.project_id == case["project_id"],
        ).order_by(ProjectAssetLine.id))

    writer_at_commit, permit_commit, fence_started = Event(), Event(), Event()
    pids = {}

    def write():
        with Session(engine) as db:
            actor = db.get(User, case["actor_id"])
            pids["writer"] = db.scalar(text("SELECT pg_backend_pid()"))

            @event.listens_for(db, "before_commit", once=True)
            def wait_to_commit(_):
                writer_at_commit.set()
                assert permit_commit.wait(8)

            draft = save_inline_edit(session_id, InlineEditDraftCreate(
                target_type="project_asset_line", target_id=line_id, field_key="description",
                draft_value={"value": uuid4().hex},
            ), db=db, current_user=actor)
            return draft.id

    def acquire_fence():
        with Session(engine) as db:
            pids["reader"] = db.scalar(text("SELECT pg_backend_pid()"))
            fence_started.set()
            _project_fence(db, case)
            with pytest.raises(HTTPException, match="unsupported quote, document or draft dependency"):
                _declare_case_dependencies(db, **_scope(case))

    with ThreadPoolExecutor(max_workers=2) as pool, Session(engine) as observer:
        writer = pool.submit(write)
        try:
            assert writer_at_commit.wait(5)
            fence = pool.submit(acquire_fence)
            assert fence_started.wait(5)
            limit = time.monotonic() + 5
            while time.monotonic() < limit:
                blockers = observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": pids["reader"]})
                if pids["writer"] in blockers:
                    break
                time.sleep(0.02)
            else:
                pytest.fail("The actual draft owner did not block the case reader")
            assert observer.scalar(select(func.count()).select_from(InlineEditDraft).where(
                InlineEditDraft.session_id == session_id,
            )) == 0
        finally:
            permit_commit.set()
        committed = writer.result(timeout=10)
        fence.result(timeout=10)
        assert observer.get(InlineEditDraft, committed).session_id == session_id


@pytest.mark.parametrize("owner", ["a7", "a8", "a10", "a13", "ncc", "draft_commit"])
def test_named_writer_waits_then_revalidates_at_project_boundary(case, owner):
    from app.modules.project_master_data.application import ncc_selection_service, supplier_quote_commands
    from app.modules.project_master_data.application.asset_review_line_commands import validate_project_asset_line
    from app.modules.project_master_data.application.asset_workbench_commands import confirm_project_asset_workbench
    from app.modules.project_master_data.application.price_evidence_commands import register_project_price_evidence
    from tests import test_g2_asset_workbench as workbench_requests
    from tests import test_g2_line_decisions as line_requests
    from app.modules.project_master_data.commands.commit_asset_line_draft import (
        execute_commit_asset_line_draft,
    )
    from tests.test_g2_price_evidence import material

    with Session(engine, expire_on_commit=False) as setup:
        actor = setup.get(User, case["actor_id"])
        actor.roles[0].role.permissions = sorted(set(actor.roles[0].role.permissions + ["project:update"]))
        session = WorkbenchSession(project_id=case["project_id"], user_id=case["actor_id"])
        setup.add(session)
        setup.commit()
        project = resolve_authority(setup, **_scope(case), locked=True).project
        line = setup.scalar(select(ProjectAssetLine).where(
            ProjectAssetLine.project_id == case["project_id"],
        ).order_by(ProjectAssetLine.id))
        line_id, version, session_id = line.id, line.row_version, session.id
        entry = {"user": actor, "org": actor.organization, "project": project, "line_id": line_id}
        if owner == "a7":
            request = line_requests.request_for(setup, entry)
        else:
            request = workbench_requests.request_for(setup, entry)
        request["expected_case_version"] = "f" * 64
        setup.rollback()

    def invoke(db):
        actor = db.get(User, case["actor_id"])
        scope = _scope(case)
        if owner == "a7":
            return validate_project_asset_line(db, actor=actor, **scope, line_id=line_id, request=request)
        if owner == "a8":
            return confirm_project_asset_workbench(db, actor=actor, **scope, request=request)
        if owner == "a10":
            envelope = {k: v for k, v in request.items() if k != "supersedes_confirmation_id"}
            envelope.update(contract_version="price-evidence-registration-v1",
                expected_workbench_confirmation_id=str(uuid4()), source_id=str(uuid4()),
                predecessor_revision_id=None, material=material())
            return register_project_price_evidence(db, actor=actor, **scope, request=envelope)
        if owner == "a13":
            envelope = {k: v for k, v in request.items() if k != "supersedes_confirmation_id"}
            envelope.update(contract_version="supplier-quote-confirmation-v1",
                expected_session_id=str(session_id), expected_price_evidence_confirmation_id=str(uuid4()),
                supplier_id=str(uuid4()), expected_supplier_row_version=1, quote_id=str(uuid4()),
                expected_revision_id=None, expected_quote_head_version=0, expected_source_generation=1)
            return supplier_quote_commands.execute(db, actor=actor, **scope, request=envelope)
        if owner == "ncc":
            return ncc_selection_service.confirm_ncc_selection(
                db, actor=actor, **scope, project_asset_line_id=line_id, quote_line_id=uuid4(),
                expected_selection_revision=0, acknowledged_warning_codes=[],
                idempotency_key=uuid4().hex, confirmed=True,
            )
        return execute_commit_asset_line_draft(db, actor=actor, project_id=scope["project_id"],
            line_id=line_id, field_keys=["appraised_unit_price"], confirm=True, version_token=str(version))

    entered, pids = Event(), {}

    def write():
        with Session(engine) as db:
            pids["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
            entered.set()
            try:
                invoke(db)
            except HTTPException as error:
                db.rollback()
                assert error.status_code in {400, 409}
            else:
                pytest.fail("The stale or incomplete command unexpectedly succeeded")

    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as reader, Session(engine) as observer:
        _project_fence(reader, case)
        holder = reader.scalar(text("SELECT pg_backend_pid()"))
        pending = pool.submit(write)
        try:
            assert entered.wait(5)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not pending.done():
                blocked = observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": pids["writer"]})
                if holder in blocked:
                    break
                time.sleep(0.02)
            else:
                if pending.done():
                    pending.result()
                pytest.fail(f"{owner} did not wait for the actual Project fence")
        finally:
            reader.rollback()
        pending.result(timeout=10)
        assert observer.get(ProjectAssetLine, line_id).row_version == version


@pytest.mark.parametrize("locked", [False, True])
def test_retained_quote_source_reads_immutable_history_after_the_scoped_head(case, locked):
    from app.modules.project_master_data.application.supplier_quote_source import retained_source
    from tests.test_g2_supplier_quotes import InMemoryDocumentBlobStore, retain

    scope = _scope(case)
    store = InMemoryDocumentBlobStore()
    with Session(engine, expire_on_commit=False) as setup:
        grant = setup.scalar(select(UserRole).where(UserRole.user_id == case["actor_id"]))
        role = setup.get(Role, grant.role_id)
        role.permissions = sorted(set(role.permissions) | {"project:update"})
        setup.commit()
        binding = retain(setup, {
            "org": setup.get(OrganizationProfile, scope["org_id"]),
            "project": setup.get(Project, scope["project_id"]),
            "user": setup.get(User, case["actor_id"]),
        }, store)
        source = dict(document_id=binding.document_id, revision_id=binding.document_revision_id)

    statements = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    with Session(engine) as db:
        db.info["supplier_quote_blob_store"] = store
        connection = db.connection()
        event.listen(connection, "before_cursor_execute", capture)
        try:
            proof, current = retained_source(db, **scope, **source, locked=locked)
        finally:
            event.remove(connection, "before_cursor_execute", capture)
        assert current and proof["verification"]["status"] == "MATCH"
        assert proof["current_revision_id"] == str(source["revision_id"])
        assert len(statements) == 3
        tables = ("document_revision_current_heads", "document_revisions", "storage_object_bindings")
        for statement, table in zip(statements, tables, strict=True):
            assert f"FROM {table}" in statement
            assert all(f"{table}.{column} =" in statement for column in (
                "organization_id", "project_id", "document_id",
            ))
        assert ("FOR SHARE" in statements[0]) is locked
        assert all("FOR SHARE" not in statement for statement in statements[1:])

        assert retained_source(db, **(scope | {"project_id": uuid4()}), **source, locked=locked) == (None, False)
        assert retained_source(db, **scope, **(source | {"revision_id": uuid4()}), locked=locked) == (None, False)
