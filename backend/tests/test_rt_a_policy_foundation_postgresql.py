"""Test the dormant case policy and internal owner against migrated PostgreSQL."""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import delete, event, func, inspect, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api import projects as project_api
from app.api.auth import get_cookie_keys, hash_token
from app.core.config import get_settings
from app.core.rbac import get_current_user
from app.db.session import SessionLocal, engine
from app.modules.project_master_data.application.case_policy import enroll_dormant_case_policy
from app.modules.project_master_data.application.preliminary_project_create_service import Principal
from app.modules.project_master_data.application.guarded_case_transaction import (
    CaseLine,
    GuardedCaseError,
    guarded_case_transaction,
)
from app.modules.project_master_data.models import (
    AuditEvent,
    OrganizationProfile,
    Project,
    ProjectAssetLine,
    ProjectCasePolicy,
    Role,
    User,
    UserRole,
    UserSession,
    WorkbenchSession,
)
from app.main import app
from app.modules.project_master_data.price_evidence_models import PriceEvidenceReceipt
from app.modules.project_master_data.supplier_quote_models import SupplierQuoteItem
from tests import g2_asset_review_helpers as seed
from tests import test_g2_asset_workbench as wa
from tests import test_g2_line_decisions as a7
from tests import test_g2_price_evidence as pe
from tests import test_g2_supplier_quotes as quotes
from tests import test_s13_pr_004_column_mapping as mapping
from tests.test_g2_authority import _apply, _ready
from tests.test_preliminary_project_create_api import client as _client
from tests.test_preliminary_project_create_postgresql import principal as _legacy_principal  # noqa: F401, used by pytest
from tests.test_rt_a2_cutover_postgresql import _migrated_rt_a_connection, _rt_a_database_lane

client = _client



@pytest.fixture
def principal(request, monkeypatch):
    lane, _ = _rt_a_database_lane(engine)
    if lane not in {"a3", "candidate"}:
        return request.getfixturevalue("_legacy_principal")

    # The Issue217 fixture retains its own local endpoint pin. Seed its same
    # real creator identity here after independently qualifying the A3 lane.
    with _migrated_rt_a_connection(engine):
        pass
    monkeypatch.setenv("VALORA_PRELIMINARY_CREATE_ENABLED", "true")
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        org = OrganizationProfile(legal_name="Synthetic issue217", organization_slug=f"i217-{uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        actor = User(organization_id=org.id, email="synthetic@example.invalid", full_name="Synthetic actor")
        role = Role(code=f"i217-{uuid.uuid4().hex}", display_name="Synthetic owner",
                    permissions=["project:create", "project:read"])
        db.add_all([actor, role])
        db.flush()
        db.add(UserRole(user_id=actor.id, role_id=role.id))
        sid = uuid.uuid4()
        db.add(UserSession(
            id=sid,
            user_id=actor.id,
            organization_id=org.id,
            access_token_hash=hash_token(str(sid)),
            csrf_token_hash=hash_token("issue217-synthetic-csrf"),
            access_expires_at=now + timedelta(hours=1),
            idle_expires_at=now + timedelta(hours=1),
            absolute_expires_at=now + timedelta(hours=2),
        ))
        principal = Principal(org.id, actor.id, sid)
        db.commit()
        return principal


@pytest.fixture(autouse=True)
def migrated_schema():
    with _migrated_rt_a_connection(engine):
        pass


@pytest.fixture
def owned_lines():
    with SessionLocal.begin() as db:
        organization = OrganizationProfile(
            legal_name="RT-A synthetic", organization_slug=uuid.uuid4().hex
        )
        db.add(organization)
        db.flush()
        organization_id = organization.id
        actor = User(
            organization_id=organization_id, email="rt-a@example.invalid", full_name="Synthetic"
        )
        db.add(actor)
        db.flush()
        actor_id = actor.id
        projects, lines = [], []
        for _ in range(2):
            project = Project(
                organization_id=organization_id,
                code=uuid.uuid4().hex,
                name="Synthetic",
                created_by=actor_id,
            )
            db.add(project)
            db.flush()
            projects.append(project.id)
            enroll_dormant_case_policy(db, organization_id=organization_id, project_id=project.id)
            for _ in range(2):
                line = ProjectAssetLine(project_id=project.id, asset_name="Original")
                db.add(line)
                db.flush()
                lines.append(CaseLine(organization_id, project.id, line.id))
    try:
        yield sorted(lines)
    finally:
        with SessionLocal.begin() as db:
            db.execute(delete(Project).where(Project.id.in_(projects)))
            db.execute(delete(User).where(User.id == actor_id))
            db.execute(delete(OrganizationProfile).where(OrganizationProfile.id == organization_id))


def committed_lines(keys):
    with SessionLocal.begin() as db:
        return {
            key: (value.asset_name, value.row_version)
            for key in keys
            if (value := db.get(ProjectAssetLine, key.line_id)) is not None
        }


def stage(owner, key, name="Changed"):
    owner.register_asset_name(key, name)
    owner.stage_asset_name(key, name)


def test_dormant_catalog_and_project_cascade(owned_lines):
    primary = owned_lines[0]
    with engine.connect() as conn:
        schema = inspect(conn)
        actual = [
            (col["name"], str(col["type"]), col["nullable"], col["default"])
            for col in schema.get_columns("project_case_policy")
        ]
        assert actual == [
            ("organization_id", "UUID", False, None),
            ("project_id", "UUID", False, None),
            ("mode", "TEXT", False, None),
            ("epoch", "BIGINT", False, None),
            ("row_version", "BIGINT", False, None),
            ("current_journal_epoch", "BIGINT", True, None),
            ("updated_at", "TIMESTAMP", False, None),
        ]
        assert schema.get_columns("project_case_policy")[-1]["type"].timezone
        pk = schema.get_pk_constraint("project_case_policy")
        assert pk["name"] == "pk_rt_case_policy"
        assert pk["constrained_columns"] == ["organization_id", "project_id"]
        fks = {item["name"]: item for item in schema.get_foreign_keys("project_case_policy")}
        assert set(fks) == {"fk_rt_case_policy_project", "fk_rt_policy_current_journal"}
        fk = fks["fk_rt_case_policy_project"]
        journal_link = fks["fk_rt_policy_current_journal"]
        assert journal_link["constrained_columns"] == ["organization_id", "project_id", "current_journal_epoch"]
        assert journal_link["referred_table"] == "project_case_policy_journal"
        assert journal_link["referred_columns"] == ["organization_id", "project_id", "epoch"]
        assert journal_link["options"] == {"deferrable": True, "initially": "DEFERRED"}
        assert fk["constrained_columns"] == ["organization_id", "project_id"]
        assert fk["referred_table"] == "projects" and fk["referred_columns"] == [
            "organization_id",
            "id",
        ]
        assert fk["options"] == {"ondelete": "CASCADE"}
        (check,) = schema.get_check_constraints("project_case_policy")
        assert check["name"] == "ck_rt_case_policy_initial_transition"
        assert set(ProjectCasePolicy.__table__.columns.keys()) == {col[0] for col in actual}
        assert {
            "project_case_cutover_admissions", "project_case_policy_journal", "price_work_command_receipts",
        } <= set(schema.get_table_names())

    with SessionLocal.begin() as db:
        db.execute(delete(Project).where(Project.id == primary.project_id))
    with SessionLocal.begin() as db:
        assert db.get(ProjectCasePolicy, primary.project_scope) is None
        assert db.get(ProjectCasePolicy, owned_lines[-1].project_scope) is not None


@pytest.mark.parametrize(
    ("assignment", "expected"),
    [
        ("mode = 'V2_ACTIVE'", "23514"),
        ("mode = 'V2_DISABLED'", "23514"),
        ("mode = 'unknown'", "23514"),
        ("epoch = 1", "23514"),
        ("epoch = -1", "23514"),
        ("row_version = 0", "23514"),
        ("row_version = 2", "23514"),
        ("current_journal_epoch = 0", "23514"),
        ("mode = NULL", "23502"),
        ("epoch = NULL", "23502"),
        ("row_version = NULL", "23502"),
        ("updated_at = NULL", "23502"),
    ],
)
def test_postgresql_rejects_every_non_dormant_state(owned_lines, assignment, expected):
    organization_id, project_id = owned_lines[0].project_scope
    with pytest.raises(IntegrityError) as rejected, engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE project_case_policy SET {assignment} WHERE organization_id=:org AND project_id=:project"
            ),
            {"org": organization_id, "project": project_id},
        )
    assert rejected.value.orig.sqlstate == expected
    with SessionLocal.begin() as db:
        policy = db.get(ProjectCasePolicy, (organization_id, project_id))
        assert (policy.mode, policy.epoch, policy.row_version, policy.current_journal_epoch) == (
            "V1",
            0,
            1,
            None,
        )


def test_postgresql_rejects_duplicate_and_wrong_tenant(owned_lines):
    organization_id, project_id = owned_lines[0].project_scope
    for org, expected in ((organization_id, "23505"), (uuid.uuid4(), "23503")):
        with pytest.raises(IntegrityError) as rejected, SessionLocal.begin() as db:
            enroll_dormant_case_policy(db, organization_id=org, project_id=project_id)
            db.flush()
        assert rejected.value.orig.sqlstate == expected


@pytest.mark.parametrize("fault", [None, "enrollment", "audit"])
def test_standard_creator_transaction_boundary(client, principal, monkeypatch, fault):
    code = uuid.uuid4().hex

    def fail(*args, **kwargs):
        raise SQLAlchemyError("Injected RT-A creator fault")

    if fault:
        owner_method = "enroll_dormant_case_policy" if fault == "enrollment" else "log_audit_event"
        monkeypatch.setattr(project_api, owner_method, fail)
        with pytest.raises(SQLAlchemyError, match="Injected RT-A creator fault"):
            client.post("/api/v1/projects", json={"code": code, "name": "Synthetic"})
    else:
        result = client.post("/api/v1/projects", json={"code": code, "name": "Synthetic"})
        assert result.status_code == 201, result.text

    with SessionLocal.begin() as db:
        project = db.scalar(
            select(Project).where(
                Project.organization_id == principal.organization_id, Project.code == code
            )
        )
        if fault == "enrollment":
            assert project is None
            assert (
                db.scalar(
                    select(AuditEvent).where(
                        AuditEvent.organization_id == principal.organization_id
                    )
                )
                is None
            )
        else:
            policy = db.get(ProjectCasePolicy, (principal.organization_id, project.id))
            assert (
                policy.mode,
                policy.epoch,
                policy.row_version,
                policy.current_journal_epoch,
            ) == ("V1", 0, 1, None)
            audit = db.scalar(select(AuditEvent).where(AuditEvent.entity_id == project.id))
            assert (audit is None) == (fault == "audit")


def test_outer_owner_handles_same_and_multiple_projects(owned_lines):
    line_a, line_b, line_c, dependency = owned_lines
    projects = []

    def order(_conn, _cursor, statement, parameters, *_):
        if "FROM projects" in statement and "FOR UPDATE" in statement:
            projects.append(tuple(parameters[key] for key in ("organization_id_1", "id_1")))

    event.listen(engine, "before_cursor_execute", order)
    try:
        with guarded_case_transaction(
            targets={line_c: 1, line_b: 1, line_a: 1}, dependencies={dependency: 1}
        ) as owner:
            for line in (line_a, line_b, line_c):
                stage(owner, line)
            assert owner.read_line(dependency).asset_name == "Original"
    finally:
        event.remove(engine, "before_cursor_execute", order)
    assert projects == sorted({line.project_scope for line in owned_lines})
    assert committed_lines(owned_lines) == {
        line_a: ("Changed", 2),
        line_b: ("Changed", 2),
        line_c: ("Changed", 2),
        dependency: ("Original", 1),
    }
    with pytest.raises(GuardedCaseError, match="closed"):
        owner.read_line(line_a)


@pytest.mark.parametrize("stale_slot", [0, -1])
def test_outer_owner_rejects_stale_first_and_last_target(owned_lines, stale_slot):
    expected = dict.fromkeys(owned_lines, 1)
    expected[owned_lines[stale_slot]] = 2
    with (
        pytest.raises(GuardedCaseError, match="version changed"),
        guarded_case_transaction(targets=expected),
    ):
        pytest.fail("stale scope must fail before a write")
    assert committed_lines(owned_lines) == dict.fromkeys(owned_lines, ("Original", 1))


def test_savepoint_rollback_retains_parent_and_merges_successful_child(owned_lines):
    parent, aborted, released, _ = owned_lines
    with guarded_case_transaction(targets={parent: 1, aborted: 1, released: 1}) as owner:
        stage(owner, parent)
        with pytest.raises(RuntimeError, match="synthetic abort"), owner.begin_nested():
            stage(owner, aborted, "Child abort")
            raise RuntimeError("synthetic abort")
        with owner.begin_nested():
            stage(owner, released, "Child release")
        assert committed_lines((parent, aborted, released)) == dict.fromkeys(
            (parent, aborted, released), ("Original", 1)
        )
    assert committed_lines((parent, aborted, released)) == {
        parent: ("Changed", 2),
        aborted: ("Original", 1),
        released: ("Child release", 2),
    }


@pytest.mark.parametrize(
    "fault", ["missing", "premature_validation", "changed", "unregistered", "flush"]
)
def test_outer_validation_failures_prevent_partial_business_success(owned_lines, fault):
    first, last, unregistered, _ = owned_lines
    with pytest.raises((GuardedCaseError, SQLAlchemyError)):
        with guarded_case_transaction(targets={first: 1, last: 1}) as owner:
            stage(owner, first)
            if fault == "missing":
                owner.stage_asset_name(last, "Omitted registration")
            elif fault == "premature_validation":
                owner._validate_after_flush()
                owner.stage_asset_name(last, "Mutation after validation")
            elif fault == "changed":
                owner.register_asset_name(last, "Expected after-state")
                owner.stage_asset_name(last, "Changed after registration")
            elif fault == "unregistered":
                owner.stage_asset_name(unregistered, "Outside declared scope")
            else:
                stage(owner, last, "X" * 256)
    assert committed_lines(owned_lines) == dict.fromkeys(owned_lines, ("Original", 1))
    with pytest.raises(GuardedCaseError, match="closed"):
        owner.read_line(first)


@pytest.mark.parametrize(
    "method",
    ["commit", "begin", "connection", "get_transaction", "execute", "bulk_update_mappings"],
)
def test_supported_seam_has_no_session_or_connection_bypass(owned_lines, method):
    first = owned_lines[0]
    with pytest.raises(AttributeError), guarded_case_transaction(targets={first: 1}) as owner:
        stage(owner, first)
        getattr(owner, method)
    assert committed_lines((first,)) == {first: ("Original", 1)}


def test_preliminary_creator_policy_fault_and_replay(principal, monkeypatch):
    from app.modules.project_master_data.application import (
        preliminary_project_create_service as service,
    )
    from app.modules.project_master_data.models import PreliminaryProjectCreateReceipt
    from tests.test_preliminary_project_create import command

    payload = command(name="Synthetic enrollment fault")

    def fail(*args, **kwargs):
        raise SQLAlchemyError("Injected enrollment fault")

    with monkeypatch.context() as patch:
        patch.setattr(service, "enroll_dormant_case_policy", fail)
        with pytest.raises(HTTPException) as caught:
            service.create_preliminary_request(principal, payload)
        assert (
            caught.value.status_code == 503 and caught.value.detail["code"] == "CREATE_UNRESOLVED"
        )
    with SessionLocal.begin() as db:
        for model in (Project, ProjectCasePolicy, AuditEvent, PreliminaryProjectCreateReceipt):
            assert (
                db.scalar(select(model).where(model.organization_id == principal.organization_id))
                is None
            )

    created, status = service.create_preliminary_request(principal, payload)
    assert status == 201
    assert service.create_preliminary_request(principal, payload) == (created, 200)
    with SessionLocal.begin() as db:
        policy = db.scalar(
            select(ProjectCasePolicy).where(
                ProjectCasePolicy.organization_id == principal.organization_id
            )
        )
        assert (
            str(policy.project_id),
            policy.mode,
            policy.epoch,
            policy.row_version,
            policy.current_journal_epoch,
        ) == (created["project"]["id"], "V1", 0, 1, None)
        assert (
            len(
                db.scalars(
                    select(AuditEvent).where(
                        AuditEvent.organization_id == principal.organization_id
                    )
                ).all()
            )
            == 1
        )
        assert (
            len(
                db.scalars(
                    select(PreliminaryProjectCreateReceipt).where(
                        PreliminaryProjectCreateReceipt.organization_id == principal.organization_id
                    )
                ).all()
            )
            == 1
        )


def test_waiting_owner_reloads_line_version_after_real_postgresql_lock(owned_lines):
    first = owned_lines[0]
    waiter_pid = []
    requested = threading.Event()

    def capture_waiter(conn, _cursor, statement, _parameters, *_):
        if threading.current_thread().name.startswith("rt-a-waiter") and (
            "FROM project_asset_lines" in statement and "FOR UPDATE" in statement
        ):
            waiter_pid.append(conn.connection.driver_connection.info.backend_pid)
            requested.set()

    def enter():
        with guarded_case_transaction(targets={first: 1}):
            pytest.fail("Stale target was admitted after waiting for a row lock")

    event.listen(engine, "before_cursor_execute", capture_waiter)
    try:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="rt-a-waiter") as pool:
            with engine.begin() as holder:
                blocker_pid = holder.scalar(text("SELECT pg_backend_pid()"))
                holder.execute(
                    text("""UPDATE project_asset_lines SET row_version = 2, asset_name = 'External writer'
                            WHERE id = :id"""),
                    {"id": first.line_id},
                )
                result = pool.submit(enter)
                assert requested.wait(timeout=8)
                with engine.connect() as observer:
                    expires = time.monotonic() + 6
                    while time.monotonic() < expires:
                        blockers = observer.scalar(
                            text("SELECT pg_blocking_pids(:pid)"), {"pid": waiter_pid[0]}
                        )
                        if blocker_pid in blockers:
                            print(
                                f"waiter={waiter_pid[0]} holder={blocker_pid} blockers={blockers}"
                            )
                            break
                        observer.rollback()
                        threading.Event().wait(0.01)
                    else:
                        pytest.fail("PostgreSQL did not report the scoped row lock")
            with pytest.raises(GuardedCaseError, match="version changed"):
                result.result(timeout=8)
    finally:
        event.remove(engine, "before_cursor_execute", capture_waiter)
    assert committed_lines((first,)) == {first: ("External writer", 2)}


def _golden_http(client, path, *, method="GET", payload=None, expected=200):
    response = client.request(method, path, json=payload)
    assert response.status_code == expected, response.text[:500]
    return response.json()


def _seed_golden_workbench(db, size):
    def seeded(session, *, storage):
        return mapping._seed(session, storage=storage, asset_rows=size)

    with patch.object(seed, "_seed", seeded):
        entry = seed.seed_guarded_entry(db)
    assert len(entry["staging_rows"]) == size
    assert _apply(db, entry, _ready(db, entry))["created_count"] == size
    entry["session"] = WorkbenchSession(project_id=entry["project"].id, user_id=entry["user"].id)
    db.add(entry["session"])
    db.commit()
    initial = a7.snapshot(db, entry)
    entry["line_id"] = initial.lines[0].id
    for index, line in enumerate(initial.lines):
        line.description = f"Prepared synthetic asset {index + 1}"
    db.commit()
    version = wa.human_commit(db, entry, "appraised_unit_price", "52.50")
    wa.commit_saved(db, entry, "appraised_unit_price", version)
    db.commit()
    wa.accept_all(db, entry)
    assert a7.provider(db, entry).result == "COMPLETE"
    wa.execute(db, entry, wa.request_for(db, entry))
    db.commit()
    assert wa.provider(db, entry).result == "COMPLETE"
    return entry


@pytest.mark.parametrize("size", [3, 150])
def test_v1_golden_on_migrated_catalog(size):
    with Session(engine, expire_on_commit=False) as db, pytest.MonkeyPatch.context() as monkeypatch:
        head = db.scalar(text("SELECT version_num FROM alembic_version"))
        assert head == _rt_a_database_lane(engine)[1]
        assert get_settings().valora_env == "test"
        entry = _seed_golden_workbench(db, size)

        pe.execute(db, entry, pe.request_for(db, entry))
        db.commit()
        missing = pe.request_for(db, entry, "relevance")
        del missing["review_due_at"]
        with pytest.raises(HTTPException) as required:
            pe.execute(db, entry, missing)
        assert required.value.status_code == 400, required.value.detail
        db.rollback()
        source = next(iter(a7.snapshot(db, entry).price_evidence.source_heads.values()))
        for line in a7.snapshot(db, entry).lines:
            fresh = a7.snapshot(db, entry)
            with (
                patch.object(pe, "snapshot", return_value=fresh),
                patch.object(wa, "snapshot", return_value=fresh),
            ):
                relevance = pe.request_for(
                    db,
                    entry,
                    "relevance",
                    line_id=str(line.id),
                    evidence_revision_id=str(source.id),
                    expected_line_proof_sha256=pe.canonical_digest(pe.line_binding(fresh, line.id)),
                )
            pe.execute(db, entry, relevance)
            db.commit()
        assert pe.provider(db, entry).result == "INCOMPLETE"
        pe_request = pe.request_for(db, entry, "confirmation")
        pe_result = pe.execute(db, entry, pe_request)
        db.commit()
        assert pe.provider(db, entry).result == "COMPLETE"
        assert pe.execute(db, entry, pe_request)["result"] == pe_result["result"]
        db.commit()

        store = quotes.InMemoryDocumentBlobStore()
        monkeypatch.setattr(quotes.supplier_quote_source, "runtime_store", lambda: store)
        monkeypatch.setattr(app.state, "document_blob_store", store, raising=False)
        db.info["supplier_quote_blob_store"] = store
        entry["role"].permissions = sorted(set(entry["role"].permissions + ["project:update"]))
        if not db.scalar(select(quotes.Currency).where(quotes.Currency.code == "VND")):
            db.add(
                quotes.Currency(
                    code="VND", display_name="Vietnamese dong", status="active", decimal_places=0
                )
            )
        db.commit()
        binding = quotes.retain(db, entry, store)
        supplier = quotes.Supplier(
            organization_id=entry["org"].id,
            legal_name="Synthetic supplier",
            tax_code=uuid.uuid4().hex,
            status="active",
            created_by=entry["user"].id,
        )
        db.add(supplier)
        db.commit()
        entry.update(quote_binding=binding, quote_supplier=supplier, quote_store=store)
        quotes.execute(db, entry, quotes.request_for(db, entry))
        db.commit()
        revision = quotes.request_for(db, entry, "revision")
        quotes.execute(db, entry, revision)
        db.commit()
        assert quotes.provider(db, entry).result == "INCOMPLETE"
        final_request = quotes.request_for(db, entry, "confirmation")
        too_early = dict(final_request, expected_quote_head_version=0)
        before = quotes.counts(db)
        with pytest.raises(HTTPException) as stale:
            quotes.execute(db, entry, too_early)
        assert stale.value.status_code == 409
        db.rollback()
        assert quotes.counts(db) == before
        db.rollback()
        user = entry["user"]
        now = datetime.now(timezone.utc)
        auth = UserSession(
            user_id=user.id,
            organization_id=entry["org"].id,
            access_token_hash=hash_token(uuid.uuid4().hex),
            csrf_token_hash=hash_token("synthetic-rt-a1"),
            access_expires_at=now + timedelta(hours=1),
            idle_expires_at=now + timedelta(hours=1),
            absolute_expires_at=now + timedelta(hours=2),
        )
        token = uuid.uuid4().hex
        auth.access_token_hash = hash_token(token)
        db.add(auth)
        db.commit()
        monkeypatch.delitem(app.dependency_overrides, get_current_user, raising=False)
        assert not app.dependency_overrides
        base = f'/api/v1/projects/{entry["project"].id}'
        with TestClient(app) as client:
            client.cookies.set(get_cookie_keys()[0], token)
            client.headers.update(
                {"Origin": "http://localhost:5173", "X-CSRF-Token": "synthetic-rt-a1"}
            )
            initial = _golden_http(client, base + "/case-state")
            assert initial["current_stage"] == "SUPPLIER_QUOTES"
            prepared = _golden_http(client, base + "/supplier-quotes/preparation")
            assert prepared["writable"]
            confirmed = _golden_http(
                client, base + "/supplier-quotes/confirm", method="POST", payload=final_request
            )
            replay = _golden_http(
                client, base + "/supplier-quotes/confirm", method="POST", payload=final_request
            )
            assert replay["replayed"] and confirmed["result"] == replay["result"]
            receipt = _golden_http(
                client, base + "/supplier-quotes/command-receipts/" + final_request["command_id"]
            )
            assert receipt["result"] == confirmed["result"]
            final_state = _golden_http(client, base + "/case-state")
            projection = _golden_http(client, base + "/supplier-quotes")
            assert final_state["stages"][7]["result"] == "COMPLETE"
            assert final_state["next_action"]["kind"] == "NO_AUTHORIZED_DOWNSTREAM_ACTION"
            assert all(stage["result"] == "NOT_AVAILABLE" for stage in final_state["stages"][8:])
            eligible = [
                item for item in projection["items"] if item["current_head"] and item["eligible"]
            ]
            assert len(eligible) == 1 and len(eligible[0]["items"]) == size
            assert eligible[0]["revision_id"] == confirmed["result"]["revision_id"]
        refreshed = a7.snapshot(db, entry)
        coverage = {
            str(line.id): len(refreshed.supplier_quotes.coverage.get(line.id, ()))
            for line in refreshed.lines
        }
        assert list(coverage.values()) == [1] * size
        assert db.get(
            ProjectAssetLine, entry["line_id"], populate_existing=True
        ).appraised_unit_price == Decimal("52.50")
        prices = tuple(
            db.scalars(
                select(SupplierQuoteItem.unit_price).where(
                    SupplierQuoteItem.organization_id == entry["org"].id,
                    SupplierQuoteItem.project_id == entry["project"].id,
                )
            )
        )
        assert prices and all(value == Decimal("123456789012345678.12345678") for value in prices)
        evidence_receipts = db.scalar(
            select(func.count())
            .select_from(PriceEvidenceReceipt)
            .where(PriceEvidenceReceipt.project_id == entry["project"].id)
        )
        assert evidence_receipts == size + 2
        descriptor = db.scalar(
            text("""SELECT pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint
                      WHERE conname='uq_pe_command' AND conrelid='price_evidence_receipts'::regclass""")
        )
        assert descriptor == "UNIQUE (command_id)"
        assert set(coverage) == set(eligible[0]["coverage_line_ids"])
        assert receipt["current_case_version"] == final_state["case_version"]
        assert initial["case_version"] != final_state["case_version"]
        assert receipt["historical"]


def test_legacy_project_cannot_enter_guarded_seam(owned_lines):
    line = owned_lines[0]
    with SessionLocal.begin() as db:
        db.delete(db.get(ProjectCasePolicy, line.project_scope))
    with (
        pytest.raises(GuardedCaseError, match="Explicit dormant V1 policy required"),
        guarded_case_transaction(targets={line: 1}),
    ):
        pytest.fail("A Project with no policy entered the guarded seam")
    assert committed_lines((line,)) == {line: ("Original", 1)}


def test_open_child_cannot_be_finalized_at_outer_boundary(owned_lines):
    parent, child, *_ = owned_lines
    nested = None
    try:
        with (
            pytest.raises(GuardedCaseError, match="Close all savepoints"),
            guarded_case_transaction(targets={parent: 1, child: 1}) as owner,
        ):
            stage(owner, parent)
            nested = owner.begin_nested()
            nested.__enter__()
            stage(owner, child)
    finally:
        if nested is not None:
            nested.__exit__(None, None, None)
    assert committed_lines((parent, child)) == {parent: ("Original", 1), child: ("Original", 1)}
