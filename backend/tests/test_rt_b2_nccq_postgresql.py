"""Ordinary-role permissions and actual NCCQ transaction contention."""

from uuid import UUID, uuid4

from fastapi import HTTPException
from psycopg import errors
import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api import auth
from app.modules.project_master_data.application.nccq_commands import execute_nccq_proposal, prepare_nccq, read_nccq_proposal_receipt
from app.modules.project_master_data.application.nccq_history_commands import _history_receipt, _registry_digest, execute_history
from app.modules.project_master_data.application.nccq_transactions import ProposalLedger
from app.modules.project_master_data.models import AuditEvent, KnowledgeVersion, Project
from app.modules.project_master_data.nccq_history_models import HISTORY_FACTS, NccqAdmission, NccqHistoricalVersion
from app.modules.project_master_data.nccq_history_schemas import ChangeHistoryVersion
from app.modules.project_master_data.nccq_proposal_models import PROPOSAL_FACTS, NccqProposalReceipt, NccqProposalRevision
from tests.rt_b2_pg_lanes import opponent_engine, provision_opponent
from tests.test_rt_b2_history_postgresql import ORIGIN, build_scenario, candidate_roles as _candidate_roles
from tests.test_rt_b2_nccq_transport import proposal_patch


candidate_roles = _candidate_roles


@pytest.fixture
def prepared(candidate_roles, tmp_path, monkeypatch):
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    data = build_scenario(tmp_path, candidate_roles)
    data["target"] = data["roster"][0]
    data["observer"] = candidate_roles[3]
    return data


def invoke(data, command):
    return execute_nccq_proposal(data["app_factory"], data["request"], data["target"].project_id, command, data["storage"])


def witness(data):
    target = data["target"]
    scope = {"organization_id": target.organization_id, "project_id": target.project_id}
    with Session(data["observer"]) as db:
        return (
            db.scalar(select(Project.row_version).filter_by(id=target.project_id, organization_id=target.organization_id)),
            db.execute(select(NccqProposalRevision.id, NccqProposalRevision.snapshot_sha256).filter_by(**scope)).all(),
            db.execute(select(NccqProposalReceipt.id, NccqProposalReceipt.audit_id).filter_by(**scope)).all(),
            db.scalars(select(AuditEvent.id).filter_by(organization_id=target.organization_id, entity_id=target.project_id,
                                                     event_name="NccqProposalCommandRecorded")).all(),
        )


def test_ordinary_roles_have_only_declared_nccq_acl(candidate_roles):
    _, app, admission, observer = candidate_roles
    for engine in (app, admission, observer):
        with engine.connect() as db:
            for model in (*HISTORY_FACTS, *PROPOSAL_FACTS):
                table = model.__tablename__
                admitted = model is NccqAdmission
                permitted = db.exec_driver_sql("SELECT has_table_privilege(current_user, %s, 'SELECT'), "
                    "has_table_privilege(current_user, %s, 'INSERT'), "
                    "has_table_privilege(current_user, %s, 'UPDATE, DELETE, TRUNCATE'), "
                    "has_any_column_privilege(current_user, %s, 'UPDATE')", (table,) * 4).one()
                expected = {app: (True, not admitted, False, False), admission: (admitted, admitted, False, False),
                            observer: (True, False, False, False)}
                assert permitted == expected[engine]
    with observer.connect() as db:
        assert db.exec_driver_sql("SELECT has_any_column_privilege(current_user,'users','SELECT'), "
            "has_column_privilege(current_user,'user_sessions','access_token_hash','SELECT'), "
            "has_column_privilege(current_user,'audit_events','payload','SELECT')").one() == (False, False, False)
    with app.connect() as db:
        assert db.exec_driver_sql("SELECT has_column_privilege(current_user,'knowledge_versions','status','UPDATE'), "
            "has_column_privilege(current_user,'knowledge_versions','source_evidence_ids','UPDATE'), "
            "has_table_privilege(current_user,'supplier_quote_facts','INSERT,UPDATE,DELETE,TRUNCATE')").one() == (True, False, False)
        with pytest.raises(DBAPIError) as denied:
            db.exec_driver_sql("UPDATE public.nccq_proposal_command_receipts SET operation = operation WHERE false")
        assert isinstance(denied.value.orig, errors.InsufficientPrivilege)


def test_nccq_postgresql_rolls_back_after_flushed_receipt_and_audit(prepared, monkeypatch):
    command = proposal_patch(prepared["initial"], ["444"])
    before = witness(prepared)

    def abort(ledger):
        assert len(ledger.flushed) == 12
        ledger.prove_rows_original()
        raise RuntimeError("synthetic final validation interruption")

    with monkeypatch.context() as injection:
        injection.setattr(ProposalLedger, "prove_rows_original", ProposalLedger.prove_rows, raising=False)
        injection.setattr(ProposalLedger, "prove_rows", abort)
        with pytest.raises(RuntimeError, match="synthetic final validation interruption"):
            invoke(prepared, command)
    assert witness(prepared) == before
    target = prepared["target"]
    with pytest.raises(HTTPException) as absent:
        read_nccq_proposal_receipt(prepared["app_factory"], prepared["request"], target.project_id,
                                   UUID(command["command_id"]), target.workbench_id)
    assert absent.value.status_code == 404
    accepted = invoke(prepared, command)
    assert accepted["outcome_kind"] == "CHANGE"
    assert invoke(prepared, command) == {**accepted, "replayed": True}
    with pytest.raises(HTTPException) as conflict:
        invoke(prepared, {**command, "edits": [{**command["edits"][0], "amount_vnd": "445"}]})
    assert conflict.value.status_code == 409


def test_project_lock_serializes_nccq_opponent(prepared, monkeypatch):
    target = prepared["target"]
    change = "UPDATE public.projects SET row_version = row_version WHERE organization_id=%s AND id=%s"
    bindings = (target.organization_id, target.project_id)
    command = proposal_patch(prepared["initial"], ["676"])
    before = witness(prepared)
    with provision_opponent() as password:
        writer = opponent_engine(password)
        try:
            with writer.begin() as db:
                assert db.exec_driver_sql(change, bindings).rowcount == 1
                with pytest.raises(HTTPException) as blocked:
                    invoke(prepared, command)
                assert blocked.value.detail == {"error_code": "nccq_proposal_write_conflict"}
                assert witness(prepared) == before

            original = ProposalLedger.prove_rows

            def contend(ledger):
                with pytest.raises(DBAPIError) as blocked, writer.begin() as db:
                    db.exec_driver_sql("SET LOCAL lock_timeout = '150ms'")
                    db.exec_driver_sql(change, bindings)
                assert isinstance(blocked.value.orig, errors.LockNotAvailable)
                original(ledger)

            with monkeypatch.context() as second_order:
                second_order.setattr(ProposalLedger, "prove_rows", contend)
                assert invoke(prepared, command)["outcome_kind"] == "CHANGE"
            after = witness(prepared)
            assert after[0] == before[0] and len(after[1]) == len(after[2]) == len(after[3]) == 1
            assert after[2][0].audit_id == after[3][0]
            with pytest.raises(HTTPException) as stale:
                invoke(prepared, {**command, "command_id": str(uuid4())})
            assert stale.value.detail == {"error_code": "nccq_proposal_token_changed"}
            assert witness(prepared) == after
        finally:
            writer.dispose()


def test_nccq_and_historical_withdrawal_serialize_at_the_origin(prepared, monkeypatch):
    target, source = prepared["roster"]
    factory, request, storage = (prepared[name] for name in ("app_factory", "request", "storage"))
    with factory() as db:
        version = db.scalar(select(NccqHistoricalVersion).filter_by(organization_id=source.organization_id, project_id=source.project_id,
                                                                   supplier_id=prepared["historical_supplier_id"]))
        registry = db.get(KnowledgeVersion, version.knowledge_version_id)
        event = _history_receipt(db, version)
        withdraw = ChangeHistoryVersion(contract_version="nccq-history-v1", command_id=uuid4(), operation="withdraw", confirm=True,
            workbench_session_id=source.workbench_id, version_id=version.id, expected_event_id=event.id,
            expected_registry_sha256=_registry_digest(registry), rationale="Synthetic history race test")
    initial = proposal_patch(prepared["initial"], ["500"])
    original = ProposalLedger.prove_rows

    def source_contends(ledger):
        with pytest.raises(HTTPException) as blocked:
            execute_history(factory, request, source.project_id, withdraw, storage)
        assert blocked.value.detail == {"error_code": "nccq_history_write_conflict"}
        original(ledger)

    with monkeypatch.context() as first_order:
        first_order.setattr(ProposalLedger, "prove_rows", source_contends)
        assert invoke(prepared, initial)["outcome_kind"] == "CHANGE"
    current = prepare_nccq(factory, request, target.project_id, target.workbench_id, storage)
    before = witness(prepared)
    pending = proposal_patch(current, ["501"])
    assert execute_history(factory, request, source.project_id, withdraw, storage)["operation"] == "withdraw"
    with pytest.raises(HTTPException) as stale:
        invoke(prepared, pending)
    assert stale.value.detail == {"error_code": "nccq_proposal_token_changed"}
    assert witness(prepared) == before
