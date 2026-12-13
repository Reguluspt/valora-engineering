"""Exercise the real RT-A.3 recovery owners on a successor cohort."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4
import os

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.api.auth import logout, refresh
from app.api.workbench import close_session
from app.modules.project_master_data.application import price_work_commands as commands
from app.modules.project_master_data.application import price_work_history as history
from app.modules.project_master_data.application import price_work_recovery as recovery
from app.modules.project_master_data.application import price_work_transactions as transactions
from app.modules.project_master_data.models import OrganizationProfile, Project, Role, User, UserRole, UserSession
from app.modules.project_master_data.asset_review_line_schemas import DecideAssetLineReviewV2, ValidateAssetLineV2
from app.modules.project_master_data.asset_workbench_schemas import ConfirmAssetWorkbenchV2, WithdrawAssetWorkbenchV2
from app.modules.project_master_data.price_work_schemas import ApplyWorkingValue, OwnerHistoryRequest, SaveWorkingDraft
from tests import test_g2_asset_workbench as a8
from tests import test_rt_a2_cutover_postgresql as a2
from tests.test_rt_a2_cutover_postgresql import cohort as _cohort, roles as _roles

cohort = _cohort
roles = _roles


@pytest.fixture
def admitted(cohort, monkeypatch):
    with Session(cohort["app"], expire_on_commit=False) as db:
        entry = {
            "org": db.get(OrganizationProfile, cohort["organization_id"]),
            "project": db.get(Project, cohort["project_id"]),
            "user": db.get(User, cohort["actor_id"]),
            "line_id": cohort["line_id"],
        }
        a8.accept_all(db, entry)
        confirmed = a8.execute(db, entry, a8.request_for(db, entry), actor=entry["user"])
        db.commit()
        assert confirmed["result"]["confirmation_id"]
    assert a2._execute(cohort, a2._command(cohort)).outcome.epoch == 1
    for module in (recovery, transactions, history):
        monkeypatch.setattr(module, "_open_guarded_case_session",
                            lambda: Session(cohort["app"], autoflush=False))
    return cohort


def _prepared(case):
    return recovery.prepare_owner(case["request"], case["project_id"], case["workbench_id"])


def _invocation(snapshot):
    return snapshot.model_dump(exclude={"line_versions", "workbench_current"})


def _version(snapshot, line):
    return next(item.row_version for item in snapshot.line_versions if item.line_id == line)


def _committed_line(case):
    scope = {"org": case["organization_id"], "project": case["project_id"], "line": case["line_id"]}
    with a2._committed_witness(case) as witness:
        return witness.execute(text("""
            SELECT l.appraised_unit_price,l.row_version,p.row_version
            FROM public.project_asset_lines l JOIN public.projects p ON p.id=l.project_id
            WHERE p.organization_id=:org AND p.id=:project AND l.id=:line
        """), scope).one()


def test_saved_draft_and_apply_use_real_owner_and_preserve_existing_scope(admitted):
    case = admitted
    prepared = _prepared(case)
    before = _committed_line(case)
    assert prepared.workbench_current
    save = SaveWorkingDraft(
        **_invocation(prepared), contract_version="asset-line-draft-v2", line_id=case["line_id"],
        expected_row_version=_version(prepared, case["line_id"]), expected_draft_id=None,
        expected_draft_sha256=None, field_key="appraised_unit_price", draft_value="125.00",
    )
    stored = recovery.save_working_draft(case["request"], case["project_id"], save)
    assert _committed_line(case) == before
    assert _prepared(case).workbench_current

    apply = ApplyWorkingValue(
        **_invocation(_prepared(case)), contract_version="asset-line-apply-v2", line_id=case["line_id"],
        command_id=uuid4(), confirm=True, expected_row_version=save.expected_row_version,
        drafts=[{"id": stored["draft_id"], "field_key": save.field_key, "draft_sha256": stored["draft_sha256"]}],
    )
    result = recovery.apply_working_value(case["request"], case["project_id"], apply)
    after = _committed_line(case)
    assert str(after[0]) == "125.00" and after[1:] == (before[1] + 1, before[2] + 1)
    assert not _prepared(case).workbench_current
    assert recovery.apply_working_value(case["request"], case["project_id"], apply) == result | {"replayed": True}
    with pytest.raises(HTTPException) as conflict:
        recovery.apply_working_value(
            case["request"], case["project_id"], apply.model_copy(update={"expected_row_version": after[1]})
        )
    assert conflict.value.status_code == 409 and _committed_line(case) == after



    initial = _prepared(case)
    validate = ValidateAssetLineV2(
        **_invocation(initial), expected_row_version=_version(initial, case["line_id"]), confirm=True,
        command_id=uuid4(), contract_version="asset-line-validation-v2",
    )
    validation = commands.validate_asset_line_v2(case["request"], case["project_id"], case["line_id"], validate)
    assert validation["result"]["validation_outcome"] == "valid"
    assert validation["result"]["invocation_epoch"] == 1
    with a2._committed_witness(case) as witness:
        prior = witness.execute(text("""
            SELECT id FROM public.asset_line_human_decisions
            WHERE organization_id=:org AND project_id=:project AND line_id=:line ORDER BY decision_version DESC LIMIT 1
        """), {"org": case["organization_id"], "project": case["project_id"], "line": case["line_id"]}).scalar_one()
        earlier = witness.execute(text("""
            SELECT id FROM public.project_asset_workbench_confirmations
            WHERE organization_id=:org AND project_id=:project ORDER BY confirmation_version DESC LIMIT 1
        """), {"org": case["organization_id"], "project": case["project_id"]}).scalar_one()
    checked = _prepared(case)
    decision = DecideAssetLineReviewV2(
        **_invocation(checked), expected_row_version=_version(checked, case["line_id"]), confirm=True,
        command_id=uuid4(), contract_version="asset-line-human-review-v2", target_review_status="accepted",
        reason_note="Confirm after official price correction", supersedes_decision_id=prior,
    )
    assert commands.decide_asset_line_review_v2(case["request"], case["project_id"], case["line_id"], decision)[
        "result"
    ]["target_review_status"] == "accepted"
    acknowledged = _prepared(case)
    confirmation = ConfirmAssetWorkbenchV2(
        **_invocation(acknowledged), expected_line_versions=[item.model_dump() for item in acknowledged.line_versions],
        command_id=uuid4(), confirm=True, contract_version="asset-workbench-confirmation-v2",
        supersedes_confirmation_id=earlier, reason_note="Confirm changed official price and fresh review",
    )
    confirmed = commands.confirm_asset_workbench_v2(case["request"], case["project_id"], confirmation)
    assert _prepared(case).workbench_current
    history_request = OwnerHistoryRequest(namespace="asset-workbench", command_id=confirmation.command_id,
                                          expected_epoch=1, contract_version=confirmation.contract_version)
    assert history.read_command_history(case["request"], case["project_id"], history_request)["result"] == confirmed["result"]

    renewed = _prepared(case)
    withdraw = WithdrawAssetWorkbenchV2(
        **_invocation(renewed), expected_line_versions=[item.model_dump() for item in renewed.line_versions],
        command_id=uuid4(), confirm=True, contract_version="asset-workbench-withdrawal-v2",
        expected_confirmation_id=confirmed["result"]["confirmation_id"], reason_note="Withdraw confirmed preparation",
    )
    assert commands.withdraw_asset_workbench_v2(case["request"], case["project_id"], withdraw)["result"]["reversal_id"]
    assert not _prepared(case).workbench_current


def _draft_command(case):
    prepared = _prepared(case)
    return SaveWorkingDraft(
        **_invocation(prepared), contract_version="asset-line-draft-v2", line_id=case["line_id"],
        expected_row_version=_version(prepared, case["line_id"]), expected_draft_id=None,
        expected_draft_sha256=None, field_key="description", draft_value="Private recovery working description",
    )


def _draft_count(case, *, pids=()):
    with a2._committed_witness(case, writer_pids=pids) as conn:
        return conn.execute(text("""
            SELECT count(*) FROM public.inline_edit_drafts d JOIN public.workbench_sessions w ON w.id=d.session_id
            JOIN public.projects p ON p.id=w.project_id
            WHERE p.organization_id=:org AND p.id=:project AND w.user_id=:actor
              AND w.id=:session AND d.target_type='ProjectAssetLine' AND d.target_id=:line
        """), {"org": case["organization_id"], "actor": case["actor_id"], "project": case["project_id"],
               "session": case["workbench_id"], "line": case["line_id"]}).scalar_one()


def _hold_final_owner(monkeypatch, ready, release, pids, *, rollback=False):
    original = transactions._PriceWorkLedger.prove_rows

    def after_sql(ledger):
        original(ledger)
        pids["owner"] = ledger.db.connection().connection.driver_connection.info.backend_pid
        ready.set()
        assert release.wait(7)
        if rollback:
            raise RuntimeError("Controlled RT-A.3 recovery rollback")

    monkeypatch.setattr(transactions._PriceWorkLedger, "prove_rows", after_sql)


def _start_writer(db, pids, started):
    db.execute(text("SET LOCAL lock_timeout = '3s'"))
    db.execute(text("SET LOCAL statement_timeout = '12s'"))
    pids["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
    started.set()


@pytest.mark.parametrize("competitor", ["refresh", "logout", "workbench-close"])
@pytest.mark.parametrize("owner_first", [False, True])
def test_recovery_lifecycle_owner_serialization(admitted, monkeypatch, competitor, owner_first):
    case = admitted
    command = _draft_command(case)
    lineage_request = a2._refresh_request(case) if competitor in {"refresh", "logout"} else None
    ready, release, started = Event(), Event(), Event()
    pids = {}
    request = case["request"]

    def competing():
        with Session(case["app"]) as db:
            _start_writer(db, pids, started)
            if not owner_first:
                def before_writer_commit(_conn, _cursor, statement, _params, _context, _many):
                    statement = " ".join(statement.split()).lower()
                    holds = {
                        "refresh": "from user_sessions" in statement and "for update" in statement,
                        "logout": statement.startswith("update user_sessions"),
                        "workbench-close": statement.startswith("update workbench_sessions"),
                    }
                    if holds[competitor]:
                        ready.set()
                        assert release.wait(7)

                event.listen(db.connection(), "after_cursor_execute", before_writer_commit)
            if competitor == "refresh":
                return refresh(lineage_request, Response(), db=db).status_code
            if competitor == "logout":
                return logout(Response(), request, db=db, session=db.get(UserSession, case["auth_id"]))["status"]
            return close_session(case["workbench_id"], db=db, current_user=db.get(User, case["actor_id"])).status

    if not owner_first:
        with ThreadPoolExecutor(max_workers=1) as worker:
            competing_writer = worker.submit(competing)
            try:
                assert ready.wait(5)
                with pytest.raises(HTTPException) as contested:
                    recovery.save_working_draft(request, case["project_id"], command)
                assert contested.value.detail == {"error_code": "price_work_write_conflict"}
                assert contested.value.__context__.orig.sqlstate == "55P03"
                assert _draft_count(case, pids=pids.values()) == 0
            finally:
                release.set()
            assert competing_writer.result(timeout=7) == {"refresh": 200, "logout": "ok", "workbench-close": "closed"}[competitor]
        with pytest.raises(HTTPException) as denied:
            recovery.save_working_draft(request, case["project_id"], command)
        assert denied.value.status_code == (404 if competitor == "workbench-close" else 401)
        assert _draft_count(case) == 0
    else:
        _hold_final_owner(monkeypatch, ready, release, pids, rollback=competitor == "refresh")
        with ThreadPoolExecutor(max_workers=2) as workers, case["observer"].connect() as witness:
            owner = workers.submit(recovery.save_working_draft, request, case["project_id"], command)
            try:
                assert ready.wait(5)
                writer = workers.submit(competing)
                assert started.wait(5)
                a2._blocked(witness, pids["owner"], pids["writer"])
                assert _draft_count(case, pids=pids.values()) == 0
            finally:
                release.set()
            if competitor == "refresh":
                with pytest.raises(RuntimeError, match="Controlled RT-A.3 recovery rollback"):
                    owner.result(timeout=7)
            else:
                assert owner.result(timeout=7)["draft_id"]
            assert writer.result(timeout=7) == {"refresh": 200, "logout": "ok", "workbench-close": "closed"}[competitor]
        assert _draft_count(case) == (0 if competitor == "refresh" else 1)
    if competitor == "refresh":
        assert a2._auth_witness(case, writer_pids=pids.values()) == [("rotated", 1)]
    elif competitor == "logout":
        with case["observer"].connect() as witness:
            assert witness.execute(text("""
                SELECT s.status,r.status FROM public.user_sessions s JOIN public.refresh_token_records r
                ON r.user_session_id=s.id WHERE s.id=:session AND s.organization_id=:org AND s.user_id=:actor
            """), {"session": case["auth_id"], "org": case["organization_id"], "actor": case["actor_id"]}).one() == (
                "revoked", "revoked"
            )


@pytest.mark.parametrize("competitor", ["insert", "revoke", "role-permissions"])
@pytest.mark.parametrize("owner_first", [False, True])
def test_admin_competes_at_exact_user_and_grant_fences(admitted, monkeypatch, competitor, owner_first):
    case = admitted
    command = _draft_command(case)
    ready, release, started = Event(), Event(), Event()
    pids = {}
    actor, org = case["actor_id"], case["organization_id"]
    with Session(case["migrator"]) as setup, setup.begin():
        if competitor == "insert":
            role = Role(code=uuid4().hex, display_name="Synthetic empty recovery grant", permissions=[])
            setup.add(role)
            setup.flush()
            role_id, grant_id = role.id, uuid4()
        else:
            scoped = setup.execute(select(UserRole, Role).join(Role, Role.id == UserRole.role_id)
                                   .join(User, User.id == UserRole.user_id)
                                   .where(User.id == actor, User.organization_id == org)).all()
            grant, role = next((grant, role) for grant, role in scoped if "workbench:edit" in role.permissions)
            grant_id, role_id = grant.id, role.id

    def competing():
        with Session(case["migrator"]) as db, db.begin():
            _start_writer(db, pids, started)
            if competitor == "insert":
                db.add(UserRole(id=grant_id, role_id=role_id, user_id=actor, is_active=True))
            elif competitor == "revoke":
                row = db.get(UserRole, grant_id)
                row.revoked_at = recovery.utc_now()
                row.is_active = False
            else:
                row = db.get(Role, role_id)
                row.permissions = [code for code in row.permissions if code != "workbench:edit"]
            db.flush()
            if not owner_first:
                ready.set()
                assert release.wait(7)
        return grant_id

    if not owner_first:
        with ThreadPoolExecutor(max_workers=1) as workers:
            future = workers.submit(competing)
            try:
                assert ready.wait(5)
                with pytest.raises(HTTPException) as contested:
                    recovery.save_working_draft(case["request"], case["project_id"], command)
                assert contested.value.detail == {"error_code": "price_work_write_conflict"}
                assert contested.value.__context__.orig.sqlstate == "55P03"
                assert _draft_count(case, pids=pids.values()) == 0
            finally:
                release.set()
            assert future.result(timeout=7) == grant_id
        if competitor == "insert":
            assert recovery.save_working_draft(case["request"], case["project_id"], command)["draft_id"]
            assert _draft_count(case) == 1
        else:
            with pytest.raises(HTTPException) as denied:
                recovery.save_working_draft(case["request"], case["project_id"], command)
            assert denied.value.status_code == 403 and _draft_count(case) == 0
        return

    _hold_final_owner(monkeypatch, ready, release, pids)
    with ThreadPoolExecutor(max_workers=2) as workers, case["observer"].connect() as observer:
        owner = workers.submit(recovery.save_working_draft, case["request"], case["project_id"], command)
        try:
            assert ready.wait(5)
            future = workers.submit(competing)
            assert started.wait(5)
            a2._blocked(observer, pids["owner"], pids["writer"])
            assert _draft_count(case, pids=pids.values()) == 0
        finally:
            release.set()
        assert owner.result(timeout=7)["draft_id"]
        assert future.result(timeout=7) == grant_id
    assert _draft_count(case) == 1
    if competitor != "insert":
        with pytest.raises(HTTPException) as denied:
            recovery.save_working_draft(case["request"], case["project_id"], command)
        assert denied.value.status_code == 403


@pytest.mark.parametrize("resource", ["source", "reference", "line"])
def test_declared_mutable_input_lock_is_enforced(admitted, resource):
    case = admitted
    command = _draft_command(case)
    bindings = {"org": case["organization_id"], "project": case["project_id"], "line": case["line_id"]}
    query = {
        "source": """SELECT s.id FROM public.import_source_artifacts s JOIN public.project_asset_import_batches b
                     ON b.current_source_artifact_id=s.id AND b.project_id=s.project_id AND b.organization_id=s.organization_id
                     WHERE s.organization_id=:org AND s.project_id=:project FOR UPDATE OF s""",
        "reference": """SELECT u.id FROM public.units u JOIN public.project_asset_lines l ON l.unit_id=u.id
                       JOIN public.projects p ON p.id=l.project_id WHERE p.organization_id=:org
                         AND p.id=:project AND l.id=:line FOR UPDATE OF u""",
        "line": """SELECT l.id FROM public.project_asset_lines l JOIN public.projects p ON p.id=l.project_id
                   WHERE p.organization_id=:org AND p.id=:project AND l.id=:line FOR UPDATE OF l""",
    }[resource]
    with case["app"].begin() as prior:
        assert prior.execute(text(query), bindings).scalar_one()
        with pytest.raises(HTTPException) as conflict:
            recovery.save_working_draft(case["request"], case["project_id"], command)
        assert conflict.value.status_code == 409
        assert conflict.value.detail == {"error_code": "price_work_write_conflict"}
        assert conflict.value.__context__.orig.sqlstate == "55P03"
        assert _draft_count(case, pids=(prior.scalar(text("SELECT pg_backend_pid()")),)) == 0
    assert recovery.save_working_draft(case["request"], case["project_id"], command)["draft_id"]


def test_recovery_persisted_drift_aborts_entire_transaction(admitted, monkeypatch):
    case = admitted
    before = _committed_line(case)
    command = _draft_command(case)
    final = transactions._PriceWorkLedger.prove_rows

    def persisted_change(ledger):
        final(ledger)
        cursor = ledger.db.connection().connection.driver_connection.execute("""
            UPDATE public.projects SET row_version=row_version+1
            WHERE organization_id=%s AND id=%s RETURNING row_version
        """, (case["organization_id"], case["project_id"]))
        assert cursor.fetchall() == [(before[2] + 1,)]

    monkeypatch.setattr(transactions._PriceWorkLedger, "prove_rows", persisted_change)
    with pytest.raises(HTTPException) as rejected:
        recovery.save_working_draft(case["request"], case["project_id"], command)
    assert rejected.value.detail == {"error_code": "price_work_final_authority_changed"}
    assert _committed_line(case) == before and _draft_count(case) == 0


def test_recovery_rejects_out_of_contract_dml(admitted, monkeypatch):
    case = admitted
    before = _committed_line(case)
    final = transactions._PriceWorkLedger.prove_rows

    def unregistered(ledger):
        final(ledger)
        ledger.db.connection().exec_driver_sql(
            "UPDATE public.projects SET row_version=row_version+1 WHERE organization_id=%s AND id=%s",
            (case["organization_id"], case["project_id"]),
        )

    monkeypatch.setattr(transactions._PriceWorkLedger, "prove_rows", unregistered)
    with pytest.raises(HTTPException) as rejected:
        recovery.save_working_draft(case["request"], case["project_id"], _draft_command(case))
    assert rejected.value.detail == {"error_code": "price_work_write_unregistered"}
    assert _committed_line(case) == before and _draft_count(case) == 0



def test_stage_o_roles_cannot_write_immutable_tables_or_act_as_owner(admitted):
    case = admitted
    if case["app"].url.username in {"rt_a3_app", "rt_b1_app"}:
        family = case["app"].url.username.removesuffix("_app")
        bootstrap = "sec001_bootstrap" if os.environ.get("GITHUB_ACTIONS") == "true" else f"{family}_bootstrap"
        for name, expectations in (
            ("app", ("SELECT", "INSERT")),
            ("observer", ()),
            ("fixture", ()),
        ):
            with case[name].connect() as conn:
                assert conn.execute(text("""
                    SELECT current_user, session_user,
                           pg_has_role(current_user,:migrator,'SET'),
                           pg_has_role(current_user,:bootstrap,'SET'),
                           ARRAY(SELECT p FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE'])
                                 AS p WHERE has_table_privilege(current_user,'public.price_work_business_command_receipts',p))
                """), {"migrator": f"{family}_migrator", "bootstrap": bootstrap}).one() == (
                    case[name].url.username, case[name].url.username, False, False, list(expectations),
                )
    assert _draft_count(case) == 0
    assert recovery.save_working_draft(case["request"], case["project_id"], _draft_command(case))["draft_id"]
    assert _draft_count(case) == 1
