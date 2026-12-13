"""Integrated cutover assertions over the actual migrated PostgreSQL catalog."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
import os
from pathlib import Path
import re
from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request, Response
from sqlalchemy import create_engine, delete, event, func, inspect, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.api.auth import get_cookie_keys, hash_token, refresh
from app.api.projects import save_asset_line_draft
from app.api.workbench import close_session
from app.db.mixins import utc_now
from app.db.session import engine
from app.modules.project_master_data.application import case_cutover_service as cutover
from app.modules.project_master_data.application.asset_review_authority import (
    _declare_case_dependencies,
    _resolve_case_facts,
)
from app.modules.project_master_data.application.case_cutover_authority import (
    DORMANT_POLICY,
    EMPTY_ADOPTION,
    INITIAL_TRANSITION,
    WRITE_PERMISSIONS,
    admission_binding,
    authorize,
    policy_state,
    preview_facts,
    read_policy,
)
from app.modules.project_master_data.application.case_policy import (
    enroll_dormant_case_policy,
    lock_case_project,
)
from app.modules.project_master_data.case_cutover_schemas import (
    COHORT_KIND,
    CONTRACT_VERSION,
    CutoverCommand,
    CutoverExpectations,
)
from app.modules.project_master_data.models import (
    AuditEvent,
    OrganizationProfile,
    PriceWorkCommandReceipt,
    Project,
    ProjectAssetLine,
    ProjectCaseCutoverAdmission,
    ProjectCasePolicy,
    ProjectCasePolicyJournal,
    RefreshTokenRecord,
    Role,
    User,
    UserRole,
    UserSession,
    WorkbenchSession,
)
from app.modules.project_master_data.workbench_schemas import AssetLineDraftSaveRequest
from tests.g2_asset_review_helpers import seed_guarded_entry
from tests import rt_b1_pg_lanes as b1_lanes
from tests.test_g2_authority import _apply, _ready


_A2_REVISION = "a2252c0f0001"
_A3_REVISION = "a3252c0f0001"
_A2_ENDPOINT = ("127.0.0.1", 55417, "valora_issue217_disposable_rt_a2_candidate", "rt_a2_migrator")
_A3_ENDPOINT = ("127.0.0.1", 55418, "valora_issue217_disposable_rt_a3_candidate", "rt_a3_migrator")
_A3_ROUNDTRIP_ENDPOINT = (
    "127.0.0.1", 55418, "valora_issue217_disposable_rt_a3_roundtrip", "rt_a3_migrator",
)


def _rt_a_database_lane(test_engine):
    assert test_engine.dialect.name == "postgresql" and os.environ.get("VALORA_ENV") == "test"
    if b1_lanes.lane() is not None:
        assert not os.environ.get("VALORA_RT_A2_GUARD") and not os.environ.get("VALORA_RT_A3_GUARD")
        return b1_lanes.check_base(test_engine)
    url = test_engine.url
    endpoint = (url.host, url.port, url.database, url.username)
    a2 = os.environ.get("VALORA_RT_A2_GUARD")
    a3 = os.environ.get("VALORA_RT_A3_GUARD")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        assert a2 is None and a3 is None
        assert os.environ.get("CI") == "true" and re.fullmatch(
            r"[0-9a-f]{40}", os.environ.get("VALORA_EXPECTED_SOURCE_SHA", "")
        )
        assert endpoint in {
            ("localhost", 5432, "valora", "valora"),
            ("127.0.0.1", 5432, "valora", "valora"),
        }
        return "ci", _A3_REVISION
    assert os.environ.get("VALORA_EXPECTED_SOURCE_SHA") is None
    if endpoint in {_A3_ENDPOINT, _A3_ROUNDTRIP_ENDPOINT}:
        assert a3 == "yes" and a2 is None
        return "a3", _A3_REVISION
    assert endpoint == _A2_ENDPOINT and a2 == "yes" and a3 is None
    return "a2", _A2_REVISION


def _a3_guard(test_engine):
    import pg_owned

    worktree = Path(__file__).resolve().parents[2]
    root = worktree.parent
    assert worktree == root / "worktree" and root.name == "VALORA_252_RT_A3_PRICE_WORK"
    assert pg_owned.ROOT == root and Path(pg_owned.__file__).resolve() == root / "run" / "pg_owned.py"
    pg_owned.owned_path(worktree)
    identity = pg_owned.read_record(root / "evidence" / "edb" / "rt-a3-live-instance.json")
    credentials = pg_owned.read_record(root / "credentials" / "runtime.json")["db"]
    assert identity["status"] == "PASS" and set(identity["databases"]) == set(pg_owned.DBS.values())
    assert set(credentials) == {"rt_a3_migrator", "rt_a3_app", "rt_a3_fixture", "rt_a3_observer"}
    assert test_engine.url.password == credentials["rt_a3_migrator"]
    pg_owned.check_instance(identity)
    return pg_owned, identity, credentials


def _verify_a3_connection(dbapi_connection, guard, database, role):
    owner, identity, _ = guard
    owner.check_db(dbapi_connection, identity, database, role)
    with dbapi_connection.cursor() as cursor:
        cursor.execute("""SELECT rolsuper, rolcreaterole, rolbypassrls,
                            (SELECT count(*) FROM pg_auth_members WHERE member=oid)
                          FROM pg_roles WHERE rolname=current_user""")
        assert cursor.fetchone() == (False, False, False, 0)
    if not dbapi_connection.autocommit:
        dbapi_connection.rollback()


@contextmanager
def _migrated_rt_a_connection(test_engine):
    lane, revision = _rt_a_database_lane(test_engine)
    guard = _a3_guard(test_engine) if lane == "a3" and b1_lanes.lane() is None else None
    with test_engine.connect() as conn:
        if guard is not None:
            _verify_a3_connection(conn.connection.driver_connection, guard,
                                  test_engine.url.database, test_engine.url.username)
        assert conn.execute(text("""
            SELECT current_user, session_user, version_num FROM public.alembic_version
        """)).one() == (test_engine.url.username, test_engine.url.username, revision)
        yield conn, revision


@pytest.fixture(scope="module")
def roles():
    if b1_lanes.lane() is not None:
        selected = b1_lanes.roles_for(engine)
        try:
            yield selected
        finally:
            for role_engine in selected:
                role_engine.dispose()
        return
    lane, revision = _rt_a_database_lane(engine)
    if lane == "ci":
        # CI shares the existing regression engine for behavior.
        selected = (engine,) * 4
    else:
        guard = _a3_guard(engine) if lane == "a3" else None
        if guard is None:
            from pg_owned import ROOT, read_record

            credentials = read_record(ROOT / "credentials" / "runtime.json")["db"]
        else:
            credentials = guard[2]
        names = ("migrator", "app", "fixture", "observer")
        selected = tuple(
            create_engine(engine.url.set(username=f"rt_{lane}_{name}", password=credentials[f"rt_{lane}_{name}"]))
            for name in names
        )
        if guard is not None:
            for role_engine in selected:
                def check_checkout(dbapi_connection, _record, _proxy, target=role_engine.url):
                    _verify_a3_connection(dbapi_connection, guard, target.database, target.username)

                event.listen(role_engine, "checkout", check_checkout)
    try:
        for role_engine in selected:
            with role_engine.connect() as conn:
                username = role_engine.url.username
                if lane == "a3" and username != "rt_a3_migrator":
                    # Each ordinary connection has already matched the migrator's exact DB OID and marker.
                    assert conn.execute(text("SELECT current_user, session_user")).one() == (username, username)
                else:
                    assert conn.execute(text("""
                        SELECT current_user, session_user, version_num FROM public.alembic_version
                    """)).one() == (username, username, revision)
        yield selected
    finally:
        if lane != "ci":
            for role_engine in selected:
                role_engine.dispose()


@contextmanager
def _committed_witness(case, *, writer_pids=()):
    if case["app"].url.username == "rt_b1_app":
        with case["app"].connect() as conn:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            current, login, pid = conn.execute(text("SELECT current_user, session_user, pg_backend_pid()")).one()
            assert current == login == "rt_b1_app" and pid not in writer_pids
            yield conn
        return
    if case["app"].url.username != "rt_a3_app":
        with case["observer"].connect() as conn:
            yield conn
        return

    guard = _a3_guard(engine)
    app_url = case["app"].url
    assert app_url == engine.url.set(username="rt_a3_app", password=guard[2]["rt_a3_app"])
    independent = create_engine(app_url, poolclass=NullPool, isolation_level="REPEATABLE READ")
    try:
        with independent.connect() as conn:
            _verify_a3_connection(conn.connection.driver_connection, guard, app_url.database, "rt_a3_app")
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            current, login, database, pid, isolation, read_only = conn.execute(text("""
                SELECT current_user, session_user, current_database(), pg_backend_pid(),
                       current_setting('transaction_isolation'), current_setting('transaction_read_only')
            """)).one()
            assert (current, login, database, isolation, read_only) == (
                "rt_a3_app", "rt_a3_app", app_url.database, "repeatable read", "on"
            )
            assert pid not in writer_pids
            yield conn
    finally:
        independent.dispose()


def _request(cookie=None, csrf=None):
    headers = [(b"origin", b"http://localhost:5173")]
    if cookie is not None:
        headers.append((b"cookie", f"{get_cookie_keys()[0]}={cookie}".encode()))
    if csrf is not None:
        headers.append((b"x-csrf-token", csrf.encode()))
    return Request({"type": "http", "method": "POST", "path": "/", "headers": headers})


@pytest.fixture
def cohort(roles, monkeypatch):
    return _build_cohort(roles, monkeypatch, line_count=3)


def _build_cohort(roles, monkeypatch, *, line_count):
    migrator, app, fixture, observer = roles
    monkeypatch.setattr(cutover, "_open_guarded_case_session", lambda: Session(app, autoflush=False))
    with Session(migrator, expire_on_commit=False) as db:
        entry = seed_guarded_entry(db)
        org, project, actor = entry["org"], entry["project"], entry["user"]
        enroll_dormant_case_policy(db, organization_id=org.id, project_id=project.id)
        write_role = Role(code=uuid4().hex, display_name="Synthetic cutover proof",
                          permissions=["project:update"])
        db.add(write_role)
        db.flush()
        grant = UserRole(user_id=actor.id, role_id=write_role.id)
        db.add(grant)
        db.commit()
        assert _apply(db, entry, _ready(db, entry))["created_count"] == line_count
        bench = WorkbenchSession(project_id=project.id, user_id=actor.id)
        cookie, csrf = uuid4().hex, uuid4().hex
        now = utc_now()
        auth = UserSession(
            user_id=actor.id, organization_id=org.id, access_token_hash=hash_token(cookie),
            csrf_token_hash=hash_token(csrf), access_expires_at=now + timedelta(minutes=20),
            idle_expires_at=now + timedelta(minutes=20), absolute_expires_at=now + timedelta(hours=1),
        )
        db.add_all((bench, auth))
        db.commit()
        line = db.scalar(select(ProjectAssetLine.id).where(ProjectAssetLine.project_id == project.id)
                         .order_by(ProjectAssetLine.id).limit(1))
        return {
            "migrator": migrator, "app": app, "fixture": fixture, "observer": observer,
            "organization_id": org.id, "project_id": project.id, "actor_id": actor.id,
            "workbench_id": bench.id, "auth_id": auth.id, "grant_id": grant.id, "line_id": line,
            "request": _request(cookie, csrf), "cookie": cookie, "csrf": csrf,
        }


def _preview(case, request=None):
    return cutover.preview_cutover(request or case["request"], case["project_id"], case["workbench_id"])


def _provision(db, case, admission_id, *, write=True):
    org, project = case["organization_id"], case["project_id"]
    locked = lock_case_project(db, organization_id=org, project_id=project)
    assert locked is not None
    identity = authorize(db, case["request"], project, workbench_id=case["workbench_id"], required=WRITE_PERMISSIONS)
    if policy_state(read_policy(db, org, project)) != DORMANT_POLICY:
        raise HTTPException(409, "Synthetic Project has already transitioned")
    _declare_case_dependencies(db, org_id=org, project_id=project)
    preview = preview_facts(_resolve_case_facts(db, org_id=org, project_id=project, locked=False), identity)
    if write:
        db.add(ProjectCaseCutoverAdmission(
            id=admission_id, cohort_kind=COHORT_KIND, created_at=utc_now(),
            **admission_binding(identity, preview),
        ))
        db.flush()
    return preview


def _command(cohort, *, admit=True):
    preview = _preview(cohort)
    assert preview.admission_id is None
    admission_id = uuid4()
    if admit:
        with Session(cohort["fixture"]) as db, db.begin():
            assert _provision(db, cohort, admission_id) == preview
        assert _preview(cohort).admission_id == admission_id
    return CutoverCommand(
        **preview.model_dump(include=CutoverExpectations.model_fields.keys()),
        command_id=uuid4(), contract_version=CONTRACT_VERSION, confirm=True, admission_id=admission_id,
        reason="Synthetic initial transition",
    )


def _a3_observed(case, *, writer_pids):
    params = {
        "org": case["organization_id"], "project": case["project_id"],
        "actor": case["actor_id"], "auth": case["auth_id"], "event": cutover.AUDIT_NAME,
    }
    with _committed_witness(case, writer_pids=writer_pids) as conn:
        project = conn.execute(text("""SELECT name, row_version FROM public.projects
            WHERE organization_id=:org AND id=:project"""), params).one()
        policy = conn.execute(text("""SELECT mode, epoch, row_version, current_journal_epoch
            FROM public.project_case_policy WHERE organization_id=:org AND project_id=:project"""), params).one_or_none()
        lines = conn.execute(text("""SELECT l.id, l.row_version FROM public.project_asset_lines l
            JOIN public.projects p ON p.id=l.project_id
            WHERE p.organization_id=:org AND p.id=:project ORDER BY l.id"""), params).all()
        admissions = conn.scalars(text("""SELECT id FROM public.project_case_cutover_admissions
            WHERE organization_id=:org AND project_id=:project ORDER BY id"""), params).all()
        receipts = conn.scalars(text("""SELECT id FROM public.price_work_command_receipts
            WHERE organization_id=:org AND project_id=:project ORDER BY id"""), params).all()
        journal = conn.scalars(text("""SELECT epoch FROM public.project_case_policy_journal
            WHERE organization_id=:org AND project_id=:project ORDER BY epoch"""), params).all()
        audits = conn.scalars(text("""SELECT id FROM public.audit_events
            WHERE organization_id=:org AND entity_id=:project AND event_name=:event ORDER BY id"""), params).all()
        auth = conn.execute(text("""SELECT last_seen_at, idle_expires_at FROM public.user_sessions
            WHERE organization_id=:org AND user_id=:actor AND id=:auth"""), params).one()
    return {"version": project.row_version, "policy": tuple(policy) if policy is not None else None,
            "project_name": project.name, "line_versions": tuple(lines), "admissions": tuple(admissions),
            "receipts": tuple(receipts), "journal": tuple(journal), "audits": tuple(audits),
            "last_seen_at": auth.last_seen_at, "idle_expires_at": auth.idle_expires_at}


def _observed(case, *, writer_pids=()):
    if case["app"].url.username in {"rt_a3_app", "rt_b1_app"}:
        return _a3_observed(case, writer_pids=writer_pids)
    scope = case["organization_id"], case["project_id"]
    with Session(case["observer"]) as db:
        assert db.scalar(text("SELECT current_user")) == case["observer"].url.username
        project = db.get(Project, case["project_id"])
        auth = db.get(UserSession, case["auth_id"])
        return {
            "version": project.row_version,
            "policy": policy_state(db.get(ProjectCasePolicy, scope)),
            "project_name": project.name,
            "line_versions": tuple(db.execute(select(
                ProjectAssetLine.id, ProjectAssetLine.row_version,
            ).where(ProjectAssetLine.project_id == scope[1]).order_by(ProjectAssetLine.id))),
            "admissions": tuple(db.scalars(select(ProjectCaseCutoverAdmission.id).filter_by(
                organization_id=scope[0], project_id=scope[1],
            ).order_by(ProjectCaseCutoverAdmission.id))),
            "receipts": tuple(db.scalars(select(PriceWorkCommandReceipt.id).filter_by(
                organization_id=scope[0], project_id=scope[1],
            ))),
            "journal": tuple(db.scalars(select(ProjectCasePolicyJournal.epoch).filter_by(
                organization_id=scope[0], project_id=scope[1],
            ))),
            "audits": tuple(db.scalars(select(AuditEvent.id).filter_by(
                entity_id=scope[1], organization_id=scope[0], event_name=cutover.AUDIT_NAME,
            ))),
            "last_seen_at": auth.last_seen_at,
            "idle_expires_at": auth.idle_expires_at,
        }


def _execute(case, command, request=None):
    return cutover.execute_cutover(request or case["request"], case["project_id"], command)


def test_actual_migrated_catalog_and_deferred_rejection(cohort):
    app, owner = cohort["app"], cohort["migrator"]
    with owner.connect() as db:
        schema = inspect(db)
        for model in (ProjectCasePolicy, ProjectCaseCutoverAdmission, PriceWorkCommandReceipt, ProjectCasePolicyJournal):
            table = model.__table__
            assert {column["name"] for column in schema.get_columns(table.name)} == set(table.columns.keys())
            actual = {row["name"]: row for row in schema.get_foreign_keys(table.name)}
            assert set(actual) == {key.name for key in table.foreign_key_constraints}
            for constraint in table.foreign_key_constraints:
                reflected = actual[constraint.name]
                assert reflected["constrained_columns"] == [element.parent.name for element in constraint.elements]
                assert reflected["referred_columns"] == [element.column.name for element in constraint.elements]
                assert reflected["options"] == {
                    key: value for key, value in (
                        ("deferrable", constraint.deferrable), ("initially", constraint.initially),
                        ("ondelete", constraint.ondelete),
                    ) if value is not None
                }
        constraint = db.execute(text("""
            SELECT condeferrable, condeferred FROM pg_constraint WHERE conname='fk_rt_receipt_journal'
        """)).one()
        assert constraint == (True, True)
    before = _observed(cohort)
    for version, expected in ((None, "23514"), (1, "23503")):
        with pytest.raises(IntegrityError) as rejected, app.begin() as db:
            db.execute(update(ProjectCasePolicy).filter_by(
                organization_id=cohort["organization_id"], project_id=cohort["project_id"],
            ).values(mode="V2_ACTIVE", epoch=1, row_version=2, current_journal_epoch=version))
        assert rejected.value.orig.sqlstate == expected
        assert _observed(cohort) == before


def test_atomic_cutover_and_original_outcome(cohort):
    before_preview = _observed(cohort)
    command = _command(cohort)
    before = _observed(cohort)
    assert before["version"] == before_preview["version"] == command.expected_project_row_version
    assert before["last_seen_at"] == before_preview["last_seen_at"]
    assert before["idle_expires_at"] == before_preview["idle_expires_at"]
    first = _execute(cohort, command)
    after = _observed(cohort)
    assert first.replayed is False
    assert after == before | {
        "version": before["version"] + 1, "policy": INITIAL_TRANSITION,
        "receipts": (first.outcome.receipt_id,), "journal": (1,), "audits": (first.outcome.audit_id,),
    }
    if cohort["app"].url.username in {"rt_a3_app", "rt_b1_app"}:
        with _committed_witness(cohort) as db:
            facts = db.execute(text("""
                SELECT j.receipt_id, j.preview_sha256, j.case_sha256, j.adoption_sha256,
                       j.created_at, r.preview_sha256, r.created_at, a.created_at,
                       a.payload->>'preview_digest', a.payload->>'request_digest', r.request_sha256
                FROM public.project_case_policy_journal j
                JOIN public.price_work_command_receipts r
                  ON (r.organization_id,r.project_id,r.id)=(j.organization_id,j.project_id,j.receipt_id)
                JOIN public.audit_events a ON a.id=r.audit_id AND a.organization_id=r.organization_id
                  AND a.entity_id=r.project_id AND a.actor_user_id=r.actor_user_id
                WHERE j.organization_id=:org AND j.project_id=:project AND j.epoch=1
                  AND r.id=:receipt AND r.actor_user_id=:actor AND a.event_name=:event
            """), {"org": cohort["organization_id"], "project": cohort["project_id"],
                   "receipt": first.outcome.receipt_id, "actor": cohort["actor_id"], "event": cutover.AUDIT_NAME}).one()
            assert facts[:4] == (first.outcome.receipt_id, command.preview_sha256, command.case_sha256, EMPTY_ADOPTION)
            assert facts[4] == facts[6] == facts[7]
            assert facts[5] == facts[8] == command.preview_sha256
            assert facts[9] == facts[10]
    else:
        with Session(cohort["observer"]) as db:
            journal = db.get(ProjectCasePolicyJournal, (cohort["organization_id"], cohort["project_id"], 1))
            receipt = db.get(PriceWorkCommandReceipt, first.outcome.receipt_id)
            audit = db.get(AuditEvent, receipt.audit_id)
            assert journal.receipt_id == receipt.id and journal.preview_sha256 == receipt.preview_sha256 == command.preview_sha256
            assert journal.case_sha256 == command.case_sha256 and journal.adoption_sha256 == EMPTY_ADOPTION
            assert journal.created_at == receipt.created_at == audit.created_at
            assert audit.payload["preview_digest"] == command.preview_sha256
            assert audit.payload["request_digest"] == receipt.request_sha256
    replay = _execute(cohort, command)
    assert replay.replayed and replay.outcome == first.outcome
    assert _observed(cohort) == after
    with pytest.raises(HTTPException) as mismatch:
        _execute(cohort, command.model_copy(update={"reason": "Different"}))
    assert mismatch.value.status_code == 409
    with pytest.raises(HTTPException) as fresh:
        _execute(cohort, command.model_copy(update={"command_id": uuid4()}))
    assert fresh.value.status_code == 409
    assert _observed(cohort) == after
    with cohort["migrator"].begin() as db:
        db.execute(update(WorkbenchSession).where(WorkbenchSession.id == cohort["workbench_id"]).values(status="closed"))
    assert cutover.read_cutover_history(cohort["request"], cohort["project_id"], command.command_id) == first.outcome
    with pytest.raises(HTTPException) as foreign:
        cutover.read_cutover_history(cohort["request"], uuid4(), command.command_id)
    assert foreign.value.status_code == 404
    assert _observed(cohort) == after


@pytest.mark.parametrize(("field", "value"), [
    ("preview_sha256", "0" * 64), ("line_versions_sha256", "0" * 64),
    ("case_sha256", "0" * 64), ("membership_version", 2),
    ("expected_project_row_version", 99), ("admission_id", None),
])
def test_mismatch_leaves_no_success_fact(cohort, field, value):
    command = _command(cohort)
    before = _observed(cohort)
    with pytest.raises(HTTPException) as rejected:
        _execute(cohort, command.model_copy(update={field: value if value is not None else uuid4()}))
    assert rejected.value.status_code == 409
    assert _observed(cohort) == before


def test_no_touch_auth_csrf_and_current_write_grants(cohort):
    command = _command(cohort)
    for request, expected in [(_request(), 401), (_request(cohort["cookie"]), 403),
                              (_request(cohort["cookie"], "bad"), 403)]:
        before = _observed(cohort)
        with pytest.raises(HTTPException) as rejected:
            _execute(cohort, command, request=request)
        assert rejected.value.status_code == expected
        assert _observed(cohort) == before
    with cohort["migrator"].begin() as db:
        db.execute(update(UserRole).where(UserRole.id == cohort["grant_id"])
                   .values(is_active=False, revoked_at=utc_now()))
    before = _observed(cohort)
    with pytest.raises(HTTPException) as revoked:
        _execute(cohort, command)
    assert revoked.value.status_code == 403
    assert _observed(cohort) == before
    with cohort["migrator"].begin() as db:
        db.execute(update(UserSession).where(UserSession.id == cohort["auth_id"])
                   .values(idle_expires_at=utc_now() - timedelta(seconds=1)))
    before = _observed(cohort)
    with pytest.raises(HTTPException) as expired:
        _preview(cohort)
    assert expired.value.status_code == 401
    assert _observed(cohort) == before


def test_missing_admission_and_ordinary_role_denials(cohort):
    missing = _command(cohort, admit=False)
    before = _observed(cohort)
    with pytest.raises(HTTPException) as rejected:
        _execute(cohort, missing)
    assert rejected.value.status_code == 409
    assert _observed(cohort) == before
    command = _command(cohort)
    if cohort["app"].url.username in {"rt_a2_app", "rt_a3_app", "rt_b1_app"}:
        bind = {"id": command.admission_id}
        select_admission = "SELECT id FROM project_case_cutover_admissions WHERE id=:id"
        with cohort["app"].connect() as conn:
            assert conn.scalar(text(select_admission), bind) == command.admission_id
        attempts = [
            f"{select_admission} FOR {mode}" for mode in ("UPDATE", "NO KEY UPDATE", "SHARE", "KEY SHARE")
        ] + [
            "INSERT INTO project_case_cutover_admissions (id) VALUES (:id)",
            "UPDATE project_case_cutover_admissions SET cohort_kind=cohort_kind WHERE id=:id",
            "DELETE FROM project_case_cutover_admissions WHERE id=:id",
            "TRUNCATE project_case_cutover_admissions",
            "ALTER TABLE project_case_cutover_admissions ADD COLUMN synthetic_probe int",
        ]
        for statement in attempts:
            with pytest.raises(DBAPIError) as denied, cohort["app"].begin() as conn:
                conn.execute(text(statement), bind)
            assert denied.value.orig.sqlstate == "42501"
        for statement in attempts[-4:] + ["UPDATE projects SET name=name"]:
            with pytest.raises(DBAPIError) as denied, cohort["fixture"].begin() as conn:
                conn.execute(text(statement), bind)
            assert denied.value.orig.sqlstate == "42501"
    assert _execute(cohort, command).outcome.epoch == 1
    with pytest.raises(HTTPException, match="already transitioned"), Session(cohort["fixture"]) as db, db.begin():
        _provision(db, cohort, uuid4())


@pytest.mark.parametrize("fault", ["omitted_validation", "audit", "journal", "receipt", "wrong_project", "late_write"])
def test_actual_transaction_faults_leave_no_success(cohort, monkeypatch, fault):
    command = _command(cohort)
    before = _observed(cohort)
    failure = "injected cutover failure"
    validator = cutover._validate_transition
    flush = cutover._WriteBoundary._before_flush

    def fail_flush(boundary, session, *args):
        flush(boundary, session, *args)
        target = {"audit": AuditEvent, "journal": ProjectCasePolicyJournal, "receipt": PriceWorkCommandReceipt}[fault]
        if any(isinstance(row, target) for row in session.new):
            raise RuntimeError(failure)

    def mutate_then_check(db, *args):
        if fault == "omitted_validation":
            return
        if fault == "wrong_project":
            # Mutate the exact target below the supported owner seam to exercise
            # the persisted after-state comparison independently of statement guards.
            connection = db.connection().connection.driver_connection
            if cohort["app"].url.username in {"rt_a3_app", "rt_b1_app"}:
                changed = connection.execute(
                    """UPDATE public.projects SET row_version=row_version+1
                       WHERE organization_id=%s AND id=%s RETURNING row_version""",
                    (cohort["organization_id"], cohort["project_id"]),
                )
                assert changed.rowcount == 1
                assert changed.fetchone() == (before["version"] + 2,)
            else:
                connection.execute(
                    "UPDATE projects SET name=%s WHERE id=%s",
                    ("Unexpected Project write", cohort["project_id"]),
                )
        validator(db, *args)
        if fault == "late_write":
            db.execute(delete(Project).where(Project.id == cohort["project_id"]))

    if fault in {"audit", "journal", "receipt"}:
        monkeypatch.setattr(cutover._WriteBoundary, "_before_flush", fail_flush)
        expected = RuntimeError
    else:
        monkeypatch.setattr(cutover, "_validate_transition", mutate_then_check)
        expected = HTTPException
    with pytest.raises(expected) as rejected:
        _execute(cohort, command)
    if fault == "wrong_project" and cohort["app"].url.username in {"rt_a3_app", "rt_b1_app"}:
        assert rejected.value.status_code == 409
        assert rejected.value.detail == {"error_code": "cutover_final_authority_changed"}
    assert _observed(cohort) == before


def _blocked(observer, holder, waiter):
    deadline = monotonic() + 2
    while monotonic() < deadline:
        if holder in observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": waiter}):
            print(f"POSTGRESQL_WAIT holder={holder} waiter={waiter}")
            return
        sleep(0.01)
    raise AssertionError(f"PostgreSQL lock wait not witnessed: holder={holder}, waiter={waiter}")


@pytest.mark.parametrize("commit", [True, False])
def test_waiting_v1_owner_rechecks_after_cutover_ends(cohort, monkeypatch, commit):
    command = _command(cohort)
    before = _observed(cohort)
    ready, release, writer_ready = Event(), Event(), Event()
    pids = {}
    validator = cutover._validate_transition

    def hold(db, *args):
        validator(db, *args)
        pids["cutover"] = db.connection().scalar(select(func.pg_backend_pid()))
        ready.set()
        assert release.wait(5)
        if not commit:
            raise RuntimeError("Rollback cutover after final validation")

    def writer():
        with Session(cohort["app"]) as db:
            actor = db.get(User, cohort["actor_id"])
            line = db.get(ProjectAssetLine, cohort["line_id"])
            pids["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
            writer_ready.set()
            return save_asset_line_draft(
                cohort["project_id"], cohort["line_id"],
                AssetLineDraftSaveRequest(field_key="description", draft_value="Synthetic waiting writer",
                                          version_token=str(line.row_version)),
                db=db, current_user=actor,
            )

    monkeypatch.setattr(cutover, "_validate_transition", hold)
    with ThreadPoolExecutor(max_workers=2) as executor, cohort["observer"].connect() as observer:
        transition = executor.submit(_execute, cohort, command)
        try:
            assert ready.wait(5), transition.exception(timeout=0) if transition.done() else "Cutover barrier missing"
            pending = executor.submit(writer)
            assert writer_ready.wait(4)
            _blocked(observer, pids["cutover"], pids["writer"])
            assert _observed(cohort, writer_pids=pids.values()) == before
        finally:
            release.set()
        if commit:
            assert transition.result(timeout=5).outcome.epoch == 1
            with pytest.raises(HTTPException) as denied:
                pending.result(timeout=5)
            assert denied.value.status_code == 409
            assert denied.value.detail["error_code"] == "case_policy_v1_mutation_blocked"
        else:
            with pytest.raises(RuntimeError, match="Rollback cutover"):
                transition.result(timeout=5)
            assert pending.result(timeout=5)["field_key"] == "description"
            assert _observed(cohort) == before



def _pause_cutover(monkeypatch, ready, release, pids, *, rollback=False):
    final = cutover._validate_transition

    def pause(db, *args):
        final(db, *args)
        pids["cutover"] = db.connection().scalar(select(func.pg_backend_pid()))
        ready.set()
        assert release.wait(8)
        if rollback:
            raise RuntimeError("Controlled cutover rollback")

    monkeypatch.setattr(cutover, "_validate_transition", pause)


def _refresh_request(case):
    refresh_cookie = uuid4().hex
    with Session(case["migrator"]) as db, db.begin():
        db.add(RefreshTokenRecord(
            user_session_id=case["auth_id"], token_hash=hash_token(refresh_cookie),
            expires_at=utc_now() + timedelta(minutes=20),
        ))
    return Request({"type": "http", "headers": [
        (b"cookie", f"{get_cookie_keys()[1]}={refresh_cookie}".encode()),
        (b"origin", b"http://localhost:5173"),
        (b"x-csrf-token", case["csrf"].encode()),
    ]})


def _auth_witness(case, *, writer_pids=()):
    if case["app"].url.username in {"rt_a3_app", "rt_b1_app"}:
        scope = {"org": case["organization_id"], "actor": case["actor_id"], "sid": case["auth_id"]}
        with _committed_witness(case, writer_pids=writer_pids) as witness:
            facts = witness.execute(text("""
                SELECT r.status, (SELECT count(*) FROM public.audit_events a
                                  WHERE a.entity_id=s.id AND a.organization_id=s.organization_id
                                    AND a.actor_user_id=s.user_id AND a.event_name='auth.session.refreshed')
                FROM public.refresh_token_records r JOIN public.user_sessions s ON s.id=r.user_session_id
                WHERE s.id=:sid AND s.organization_id=:org AND s.user_id=:actor AND r.status!='active'
                ORDER BY r.id
            """), scope).all()
        with case["observer"].connect() as observer:
            lifecycle = observer.scalars(text("""
                SELECT r.status FROM public.refresh_token_records r JOIN public.user_sessions s ON s.id=r.user_session_id
                WHERE s.id=:sid AND s.organization_id=:org AND s.user_id=:actor AND r.status!='active'
                ORDER BY r.id
            """), scope).all()
        assert lifecycle == [status for status, _ in facts]
        return facts
    with case["observer"].connect() as observer:
        return observer.execute(text("""
            SELECT r.status,
              (SELECT count(*) FROM audit_events
               WHERE entity_id=:sid AND event_name='auth.session.refreshed')
            FROM refresh_token_records r WHERE r.user_session_id=:sid AND r.status!='active'
        """), {"sid": case["auth_id"]}).all()


@pytest.mark.parametrize("first", ["refresh", "cutover-commit", "cutover-rollback"])
def test_real_refresh_and_cutover_lock_orders(cohort, monkeypatch, first):
    command = _command(cohort)
    refresh_request = _refresh_request(cohort)
    before = _observed(cohort)
    ready, release, refresh_started = Event(), Event(), Event()
    pids = {}

    def refresh_owner():
        with Session(cohort["app"]) as db:
            conn = db.connection()
            pids["refresh"] = conn.scalar(select(func.pg_backend_pid()))
            if first == "refresh":
                def after_lock(_conn, _cursor, statement, _params, _context, _many):
                    if "FROM user_sessions" in statement and "FOR UPDATE" in statement:
                        ready.set()
                        assert release.wait(8)
                event.listen(conn, "after_cursor_execute", after_lock)
            refresh_started.set()
            return refresh(refresh_request, Response(), db=db)

    if first != "refresh":
        _pause_cutover(monkeypatch, ready, release, pids, rollback=first == "cutover-rollback")

    with ThreadPoolExecutor(max_workers=2) as workers, cohort["observer"].connect() as observer:
        if first == "refresh":
            refresh_result = workers.submit(refresh_owner)
            try:
                assert ready.wait(6)
                with pytest.raises(HTTPException) as conflict:
                    _execute(cohort, command)
                assert conflict.value.status_code == 409
                assert conflict.value.__cause__.orig.sqlstate == "55P03"
                assert _observed(cohort, writer_pids=pids.values()) == before and _auth_witness(cohort, writer_pids=pids.values()) == []
            finally:
                release.set()
        else:
            transition = workers.submit(_execute, cohort, command)
            try:
                assert ready.wait(6)
                refresh_result = workers.submit(refresh_owner)
                assert refresh_started.wait(5)
                _blocked(observer, pids["cutover"], pids["refresh"])
                assert _observed(cohort, writer_pids=pids.values()) == before and _auth_witness(cohort, writer_pids=pids.values()) == []
            finally:
                release.set()
            if first == "cutover-rollback":
                with pytest.raises(RuntimeError, match="Controlled cutover rollback"):
                    transition.result(timeout=8)
                assert _observed(cohort)["policy"] == DORMANT_POLICY
            else:
                assert transition.result(timeout=8).outcome.epoch == 1
        assert refresh_result.result(timeout=8).status_code == 200
    assert _auth_witness(cohort, writer_pids=pids.values()) == [("rotated", 1)]
    with pytest.raises(HTTPException) as stale_cookie:
        _execute(cohort, command)
    assert stale_cookie.value.status_code == 401


@pytest.mark.parametrize("close_first", [True, False])
def test_actual_workbench_close_cutover_orders(cohort, monkeypatch, close_first):
    command = _command(cohort)
    before = _observed(cohort)
    ready, release, close_started = Event(), Event(), Event()
    pids = {}

    def close_owner():
        with Session(cohort["app"]) as db:
            actor = db.get(User, cohort["actor_id"])
            pids["close"] = db.scalar(select(func.pg_backend_pid()))
            close_started.set()
            return close_session(cohort["workbench_id"], db=db, current_user=actor).status

    if close_first:
        assert close_owner() == "closed"
        with pytest.raises(HTTPException) as denied:
            _execute(cohort, command)
        assert denied.value.status_code == 404
        assert _observed(cohort) == before
        return

    _pause_cutover(monkeypatch, ready, release, pids)
    with ThreadPoolExecutor(max_workers=2) as workers, cohort["observer"].connect() as observer:
        transition = workers.submit(_execute, cohort, command)
        try:
            assert ready.wait(6)
            close_result = workers.submit(close_owner)
            assert close_started.wait(5)
            _blocked(observer, pids["cutover"], pids["close"])
            assert observer.scalar(select(WorkbenchSession.status).where(
                WorkbenchSession.id == cohort["workbench_id"],
            )) == "active"
            assert _observed(cohort, writer_pids=pids.values()) == before
        finally:
            release.set()
        assert transition.result(timeout=8).outcome.epoch == 1
        assert close_result.result(timeout=8) == "closed"
    assert cutover.read_cutover_history(cohort["request"], cohort["project_id"], command.command_id).epoch == 1


@pytest.mark.parametrize("prior_writer", ["grant", "role", "organization", "user", "project"])
def test_conflicting_owner_lock_fails_without_success(cohort, prior_writer):
    command = _command(cohort)
    before = _observed(cohort)
    with cohort["migrator"].connect() as writer:
        if prior_writer == "grant":
            row = select(UserRole.id).where(UserRole.id == cohort["grant_id"])
        elif prior_writer == "role":
            row = select(Role.id).where(Role.id == select(UserRole.role_id).where(
                UserRole.id == cohort["grant_id"],
            ).scalar_subquery())
        elif prior_writer == "organization":
            row = select(OrganizationProfile.id).where(OrganizationProfile.id == cohort["organization_id"])
        elif prior_writer == "user":
            row = select(User.id).where(User.id == cohort["actor_id"])
        else:
            row = select(Project.id).where(Project.id == cohort["project_id"])
        assert writer.scalar(row.with_for_update()) is not None
        started = monotonic()
        with pytest.raises(HTTPException) as wait_failure:
            _execute(cohort, command)
        assert wait_failure.value.status_code == 409
        assert wait_failure.value.__cause__.orig.sqlstate == "55P03"
        elapsed = monotonic() - started
        assert elapsed < 8
        if prior_writer == "project":
            assert elapsed >= 2.5
        assert _observed(cohort) == before
    assert _execute(cohort, command).outcome.epoch == 1


def test_grant_insertion_waits_on_actual_user_fence(cohort, monkeypatch):
    command = _command(cohort)
    ready, release, writer_ready = Event(), Event(), Event()
    pids = {}
    with Session(cohort["migrator"], expire_on_commit=False) as db, db.begin():
        role = Role(code=uuid4().hex, display_name="Synthetic concurrent grant", permissions=[])
        db.add(role)
        db.flush()
        role_id = role.id
    grant_id = uuid4()
    _pause_cutover(monkeypatch, ready, release, pids)

    def insert_grant():
        with Session(cohort["migrator"]) as db, db.begin():
            pids["grant"] = db.scalar(select(func.pg_backend_pid()))
            writer_ready.set()
            db.add(UserRole(id=grant_id, user_id=cohort["actor_id"], role_id=role_id))

    def visible_grant(observer):
        if cohort["app"].url.username not in {"rt_a3_app", "rt_b1_app"}:
            return observer.scalar(select(UserRole.id).where(UserRole.id == grant_id))
        with _committed_witness(cohort, writer_pids=pids.values()) as witness:
            return witness.execute(text("""
                SELECT g.id FROM public.user_roles g JOIN public.users u ON u.id=g.user_id
                WHERE g.id=:grant AND g.role_id=:role AND u.id=:actor AND u.organization_id=:org
            """), {"grant": grant_id, "role": role_id, "actor": cohort["actor_id"],
                   "org": cohort["organization_id"]}).scalar_one_or_none()

    with ThreadPoolExecutor(max_workers=2) as workers, cohort["observer"].connect() as observer:
        transition = workers.submit(_execute, cohort, command)
        try:
            assert ready.wait(6)
            pending = workers.submit(insert_grant)
            assert writer_ready.wait(5)
            _blocked(observer, pids["cutover"], pids["grant"])
            assert visible_grant(observer) is None
        finally:
            release.set()
        assert transition.result(timeout=8).outcome.epoch == 1
        pending.result(timeout=8)
        assert visible_grant(observer) == grant_id


def test_provisioner_first_commits_admission_across_the_project_fence(cohort, monkeypatch):
    command = _command(cohort, admit=False)
    launcher = Event()
    hold_project = cutover._hold_case_project
    writer = {}

    def observe_project_lock(db, **scope):
        writer["pid"] = db.scalar(select(func.pg_backend_pid()))
        launcher.set()
        return hold_project(db, **scope)

    monkeypatch.setattr(cutover, "_hold_case_project", observe_project_lock)
    with Session(cohort["fixture"]) as provisioner, cohort["observer"].connect() as observer:
        _provision(provisioner, cohort, command.admission_id)
        holder = provisioner.scalar(select(func.pg_backend_pid()))
        before = _observed(cohort)
        assert before["admissions"] == ()

        def transition():
            return _execute(cohort, command)

        with ThreadPoolExecutor(max_workers=1) as workers:
            waiting = workers.submit(transition)
            try:
                assert launcher.wait(5)
                assert writer["pid"] != holder
                _blocked(observer, holder, writer["pid"])
                assert _observed(cohort) == before and not waiting.done()
            finally:
                provisioner.commit()
            assert waiting.result(timeout=8).outcome.epoch == 1


@pytest.mark.parametrize("rollback", [False, True])
def test_admission_owner_rechecks_after_cutover_project_fence(cohort, monkeypatch, rollback):
    command = _command(cohort)
    ready, release, provision_started = Event(), Event(), Event()
    pids = {}
    _pause_cutover(monkeypatch, ready, release, pids, rollback=rollback)
    late = uuid4()

    def provision():
        with Session(cohort["fixture"]) as db, db.begin():
            pids["provisioner"] = db.scalar(select(func.pg_backend_pid()))
            provision_started.set()
            _provision(db, cohort, late)

    before = _observed(cohort)
    with ThreadPoolExecutor(max_workers=2) as workers, cohort["observer"].connect() as observer:
        transition = workers.submit(_execute, cohort, command)
        try:
            assert ready.wait(6)
            pending = workers.submit(provision)
            assert provision_started.wait(5)
            _blocked(observer, pids["cutover"], pids["provisioner"])
            assert _observed(cohort, writer_pids=pids.values()) == before
        finally:
            release.set()
        if rollback:
            with pytest.raises(RuntimeError, match="Controlled cutover rollback"):
                transition.result(timeout=8)
            pending.result(timeout=8)
            expected = tuple(sorted((*before["admissions"], late)))
            assert _observed(cohort) == before | {"admissions": expected}
        else:
            assert transition.result(timeout=8).outcome.epoch == 1
            with pytest.raises(HTTPException, match="already transitioned"):
                pending.result(timeout=8)
            assert _observed(cohort)["admissions"] == before["admissions"]


@pytest.mark.parametrize("after_cutover", [False, True])
def test_actual_project_lifecycle_preserves_existing_restrictions(cohort, after_cutover):
    command = _command(cohort)
    if after_cutover:
        _execute(cohort, command)
    before = _observed(cohort)
    with pytest.raises(IntegrityError) as restricted, cohort["migrator"].begin() as db:
        db.execute(delete(Project).where(Project.id == cohort["project_id"]))
    assert restricted.value.orig.sqlstate == "23503"
    assert _observed(cohort) == before
    with cohort["observer"].connect() as db:
        owners = db.execute(text("""
            SELECT conname,confdeltype FROM pg_constraint WHERE conname IN (
                'fk_rt_case_policy_project','fk_rt_admission_project','fk_rt_receipt_admission',
                'fk_rt_receipt_project','fk_rt_journal_project','fk_rt_journal_seal',
                'fk_asset_review_seal_project'
            )
        """)).all()
        assert dict(owners) == {
            "fk_rt_case_policy_project": "c", "fk_rt_admission_project": "c",
            "fk_rt_receipt_admission": "r", "fk_rt_receipt_project": "r",
            "fk_rt_journal_project": "r", "fk_rt_journal_seal": "r",
            "fk_asset_review_seal_project": "r",
        }



def test_write_requires_its_two_grants_without_preview_read(cohort):
    command = _command(cohort)
    permissions = cohort["migrator"]
    with permissions.begin() as db:
        for role_id, codes in db.execute(select(Role.id, Role.permissions).join(UserRole).where(
            UserRole.user_id == cohort["actor_id"],
        )).all():
            retained = [code for code in codes if code != "project:read"]
            db.execute(update(Role).where(Role.id == role_id).values(permissions=retained))
    with pytest.raises(HTTPException) as denied_preview:
        _preview(cohort)
    assert denied_preview.value.status_code == 403
    assert _execute(cohort, command).outcome.epoch == 1
    with pytest.raises(HTTPException) as denied_history:
        cutover.read_cutover_history(cohort["request"], cohort["project_id"], command.command_id)
    assert denied_history.value.status_code == 403


def test_late_direct_sql_is_rejected_and_deferred_commit_failure_is_atomic(cohort, monkeypatch):
    command = _command(cohort)
    before = _observed(cohort)
    validate = cutover._validate_transition

    def late_sql(db, *args):
        validate(db, *args)
        db.connection().exec_driver_sql("UPDATE project_case_policy SET row_version=row_version")

    monkeypatch.setattr(cutover, "_validate_transition", late_sql)
    with pytest.raises(HTTPException) as late:
        _execute(cohort, command)
    assert late.value.detail == {"error_code": "cutover_write_unregistered"}
    assert _observed(cohort) == before

    def deferred_failure(db, *args):
        validate(db, *args)
        # Inject a storage-layer failure at the actual commit. The ordinary
        # session keeps its role; the supported owner has already prohibited this SQL.
        db.connection().connection.driver_connection.execute(
            """UPDATE project_case_policy SET mode='V1', epoch=0, row_version=1, current_journal_epoch=NULL
            WHERE organization_id=%s AND project_id=%s""",
            (cohort["organization_id"], cohort["project_id"]),
        )

    monkeypatch.setattr(cutover, "_validate_transition", deferred_failure)
    with pytest.raises(IntegrityError) as committed:
        _execute(cohort, command)
    assert committed.value.orig.sqlstate == "23503"
    assert committed.value.orig.diag.constraint_name == "fk_rt_journal_policy"
    assert _observed(cohort) == before


@pytest.mark.parametrize("last", [False, True])
def test_outer_final_validation_checks_first_and_last_declared_line(cohort, monkeypatch, last):
    command = _command(cohort)
    before = _observed(cohort)
    validate = cutover._validate_transition

    def with_changed_line(db, *args):
        conn = db.connection()
        order = ProjectAssetLine.id.desc() if last else ProjectAssetLine.id
        line = conn.scalar(select(ProjectAssetLine.id).where(
            ProjectAssetLine.project_id == cohort["project_id"]
        ).order_by(order).limit(1))
        conn.connection.driver_connection.execute(
            "UPDATE project_asset_lines SET row_version=row_version + 1 WHERE id=%s", (line,),
        )
        validate(db, *args)

    monkeypatch.setattr(cutover, "_validate_transition", with_changed_line)
    with pytest.raises(HTTPException) as drift:
        _execute(cohort, command)
    assert drift.value.detail == {"error_code": "cutover_preview_changed"}
    assert _observed(cohort) == before


def test_nested_rollback_preserves_parent_and_discards_child_registration(cohort, monkeypatch):
    command = _command(cohort)
    record = cutover._record_transition
    rolled_back_id = uuid4()

    def with_rolled_back_child(db, boundary, identity, preview, *args):
        fields = {
            "id": rolled_back_id,
            "organization_id": identity.organization_id,
            "actor_user_id": identity.actor_user_id,
            "entity_id": preview.project_id,
            "entity_type": "Project",
            "event_name": cutover.AUDIT_NAME,
            "command_name": CONTRACT_VERSION,
            "created_at": utc_now(),
        }
        with pytest.raises(RuntimeError, match="Rollback child"), boundary.facts():
            boundary.register(AuditEvent, fields)
            db.add(AuditEvent(**fields))
            db.flush()
            assert db.get(AuditEvent, rolled_back_id) is not None
            raise RuntimeError("Rollback child")
        assert db.get(AuditEvent, rolled_back_id) is None
        assert policy_state(read_policy(db, identity.organization_id, preview.project_id)) == INITIAL_TRANSITION
        return record(db, boundary, identity, preview, *args)

    monkeypatch.setattr(cutover, "_record_transition", with_rolled_back_child)
    result = _execute(cohort, command)
    after = _observed(cohort)
    assert after["audits"] == (result.outcome.audit_id,)
    assert after["version"] == command.expected_project_row_version + 1


def test_real_v1_draft_owner_invalidates_no_quote_admission(cohort):
    command = _command(cohort)
    with Session(cohort["app"]) as db:
        actor = db.get(User, cohort["actor_id"])
        line = db.get(ProjectAssetLine, cohort["line_id"])
        response = save_asset_line_draft(
            cohort["project_id"], line.id,
            AssetLineDraftSaveRequest(field_key="description", draft_value="Draft entered before cutover",
                                      version_token=str(line.row_version)),
            db=db, current_user=actor,
        )
        assert response["field_key"] == "description"
    before = _observed(cohort)
    for invoke in (_preview, lambda case: _execute(case, command)):
        with pytest.raises(HTTPException) as held:
            invoke(cohort)
        assert held.value.status_code == 409
        assert _observed(cohort) == before
