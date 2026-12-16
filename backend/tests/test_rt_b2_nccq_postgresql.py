"""Ordinary-role permissions and actual NCCQ transaction contention."""

from contextlib import contextmanager
from decimal import Decimal
import os
from uuid import UUID, uuid4

from fastapi import HTTPException, Response
from psycopg import errors, sql
import pytest
from sqlalchemy import event, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api import auth
from app.api.workbench import close_session, create_session
from app.modules.excel_import.models import RawAssetObservation
from app.modules.project_master_data.application.asset_review_authority import lock_project
from app.modules.project_master_data.application.case_cutover_authority import read_session
from app.modules.project_master_data.application.nccq_commands import (
    execute_nccq_proposal, prepare_nccq, prepare_quote_data_snapshot, read_nccq_proposal_receipt,
)
from app.modules.project_master_data.application.nccq_history_authority import ResultSourceEvidence
from app.modules.project_master_data.application.nccq_history_commands import _active_stream, _history_receipt, _registry_digest, execute_history
from app.modules.project_master_data.application.nccq_history_transactions import HistoryLedger
from app.modules.project_master_data.application.nccq_transactions import ProposalLedger
from app.modules.project_master_data.application import supplier_group_commands, supplier_group_transactions
from app.modules.project_master_data.models import (
    AuditEvent, KnowledgeLineage, KnowledgeVersion, OrganizationProfile, Project, Role, Supplier, User, UserRole, WorkbenchSession,
)
from app.modules.project_master_data.nccq_history_models import (
    HISTORY_FACTS, NccqAdmission, NccqHistoricalResult, NccqHistoricalVersion, NccqHistoryReceipt, NccqReuseHandoff,
)
from app.modules.project_master_data.nccq_history_schemas import AcceptHistoryResult, ChangeHistoryVersion, ProposeHistoryVersion
from app.modules.project_master_data.nccq_proposal_models import PROPOSAL_FACTS, NccqProposalReceipt, NccqProposalRevision
from app.modules.project_master_data.supplier_quote_models import SupplierQuoteFact
from app.modules.project_master_data.supplier_group_schemas import CONTRACT as GROUP_CONTRACT, ReplaceSlot
from app.modules.project_master_data.workbench_schemas import WorkbenchSessionCreate
from tests import test_g2_supplier_quotes as quotes
from tests.rt_b2_pg_lanes import opponent_engine, provision_opponent
from tests.test_rt_b2_history_postgresql import ORIGIN, authenticated_request, build_scenario, retain_quotation, snapshot
from tests.test_rt_b2_history_postgresql import candidate_roles as _candidate_roles
from tests.test_rt_b2_nccq_transport import proposal_patch


candidate_roles = _candidate_roles


@pytest.fixture
def prepared(candidate_roles, tmp_path, monkeypatch):
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    data = build_scenario(tmp_path, candidate_roles)
    data["target"] = data["roster"][0]
    data["observer"] = candidate_roles[3]
    data["ordinary"] = candidate_roles[1]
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


@contextmanager
def project_opponent(data):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        with provision_opponent() as password:
            writer = opponent_engine(password)
            try:
                yield writer
            finally:
                writer.dispose()
    else:
        # FIX-01 reuses the admitted ordinary role on F without creating or granting a role.
        yield data["ordinary"]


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
    with project_opponent(prepared) as writer:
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


@pytest.mark.parametrize("dependency", ["supplier", "identity", "source-document", "role-grant", "auth-session"])
def test_ordinary_dependency_writer_and_proposal_serialize_in_both_orders(prepared, monkeypatch, dependency):
    target, origin = prepared["roster"]
    with prepared["app_factory"]() as db:
        sign_in = read_session(db, prepared["request"])
        handoff = db.scalar(select(NccqReuseHandoff).filter_by(
            organization_id=target.organization_id, project_id=target.project_id, lookup_state="MATCH"))
        version = db.scalar(select(NccqHistoricalVersion).filter_by(
            organization_id=origin.organization_id, project_id=origin.project_id, supplier_id=prepared["historical_supplier_id"]))
        quote = db.get(SupplierQuoteFact, version.quote_revision_id)
        grant = db.scalar(select(UserRole.id).filter_by(user_id=target.actor_id, is_active=True))
        dependencies = {
            "supplier": ("suppliers", "status", {"organization_id": target.organization_id, "id": version.supplier_id}),
            "identity": ("raw_asset_observations", "updated_at", {"organization_id": target.organization_id,
                "project_id": target.project_id, "id": handoff.observation_id}),
            "source-document": ("document_revision_current_heads", "document_revision", {"organization_id": origin.organization_id,
                "project_id": origin.project_id, "document_id": quote.quote_id}),
            "role-grant": ("user_roles", "is_active", {"user_id": target.actor_id, "id": grant}),
            "auth-session": ("user_sessions", "revoked_at", {"organization_id": target.organization_id,
                "user_id": target.actor_id, "id": sign_in.id}),
        }
    table, column, bindings = dependencies[dependency]
    where = sql.SQL(" AND ").join(sql.SQL("{} = %s").format(sql.Identifier(name)) for name in bindings)
    update = sql.SQL("UPDATE {} SET {} = {} WHERE {}").format(
        sql.Identifier("public", table), sql.Identifier(column), sql.Identifier(column), where).as_string()

    command = proposal_patch(prepared["initial"], ["381"])
    before = witness(prepared)
    # Each checkout is a separate ordinary PostgreSQL connection; no fixture grants are added.
    with prepared["ordinary"].connect() as writer, writer.begin() as transaction:
        assert writer.exec_driver_sql("SELECT current_user, session_user").one() == ("rt_b2_app", "rt_b2_app")
        assert writer.exec_driver_sql(update, tuple(bindings.values())).rowcount == 1
        with pytest.raises(HTTPException) as blocked:
            invoke(prepared, command)
        assert blocked.value.detail == {"error_code": "nccq_proposal_write_conflict"}
        assert witness(prepared) == before
        transaction.rollback()

    prove_rows = ProposalLedger.prove_rows

    def proposal_wins(ledger):
        with pytest.raises(DBAPIError) as blocked, prepared["ordinary"].begin() as writer:
            writer.exec_driver_sql("SET LOCAL lock_timeout = '150ms'")
            writer.exec_driver_sql(update, tuple(bindings.values()))
        assert isinstance(blocked.value.orig, errors.LockNotAvailable)
        prove_rows(ledger)

    with monkeypatch.context() as competing:
        competing.setattr(ProposalLedger, "prove_rows", proposal_wins)
        accepted = invoke(prepared, command)
    after = witness(prepared)
    assert accepted["outcome_kind"] == "CHANGE" and after[0] == before[0]
    assert [len(new) - len(old) for old, new in zip(before[1:], after[1:], strict=True)] == [1, 1, 1]
    assert after[2][0].audit_id == after[3][0]
    assert invoke(prepared, command) == {**accepted, "replayed": True}
    assert witness(prepared) == after


def history_actor(setup, origin, capability):
    suffix = uuid4().hex[:12]
    org = setup.get(OrganizationProfile, origin.organization_id)
    actor = User(organization_id=org.id, email=f"nccq-{suffix}@example.com", full_name="Synthetic NCCQ history actor", status="active")
    role = Role(code=f"nccq-{suffix}", display_name=f"Synthetic NCCQ {capability}", permissions=[
        "project:read", "project:update", "workbench:open", "workbench:edit", "knowledge:read", capability,
    ])
    setup.add_all((actor, role))
    setup.flush()
    setup.add(UserRole(user_id=actor.id, role_id=role.id, is_active=True))
    setup.commit()
    workbench = create_session(WorkbenchSessionCreate(project_id=origin.project_id), Response(), db=setup, current_user=actor)
    session_id = workbench.id
    request, _password = authenticated_request(setup, {"org": org, "user": actor})
    return request, session_id, actor.id


def retain_replacement(setup, origin, request, holder, line_id, store, *, ordinal=4, terms_change=None, disposition=None):
    setup.info["supplier_quote_blob_store"] = store
    entry = {"org": setup.get(OrganizationProfile, origin.organization_id), "project": setup.get(Project, origin.project_id),
             "user": setup.get(User, origin.actor_id), "session": setup.get(WorkbenchSession, origin.workbench_id),
             "quote_supplier": setup.get(Supplier, holder)}
    entry["quote_binding"] = retain_quotation(setup, entry, request, store, ordinal, "177")
    terms = dict(quotes.terms(), comparison_basis="same_working_unit_basis", quotation_number=f"Q-{ordinal}")
    if terms_change:
        terms.update(terms_change)
    quotes.execute(setup, entry, quotes.request_for(setup, entry, "registration", terms=terms))
    setup.commit()
    for line in snapshot(setup, entry).lines:
        quotes.execute(setup, entry, quotes.request_for(setup, entry, "line-registration", item=quotes.item_for(line, "177")))
        setup.commit()
    quotes.execute(setup, entry, quotes.request_for(setup, entry, "confirmation"))
    setup.commit()
    lock_project(setup, org_id=origin.organization_id, project_id=origin.project_id)
    state = snapshot(setup, entry).supplier_quotes
    revision = state.confirmed_heads[entry["quote_binding"].document_id]
    confirmation = next(row for row in state.records.values() if row.kind == "confirmation" and row.revision_id == revision.id)
    item = state.items[revision.id][line_id]
    exact = dict(quote_revision_id=revision.id, quote_confirmation_id=confirmation.id, quote_item_id=item.id)
    disposed_id = revision.id
    if disposition == "rejection":
        # Reject a real successor draft and prove the old confirmed quote cannot be used as a fallback.
        quotes.execute(setup, entry, quotes.request_for(setup, entry, "revision", terms=terms))
        setup.commit()
        successor = snapshot(setup, entry).supplier_quotes.heads[revision.quote_id]
        assert successor.id != revision.id
        disposed_id = successor.id
    if disposition:
        quotes.execute(setup, entry, quotes.request_for(setup, entry, disposition))
        setup.commit()
        after = snapshot(setup, entry).supplier_quotes
        assert after.status[disposed_id] == {"withdrawal": "withdrawn", "rejection": "rejected"}[disposition]
    return exact


def history_change(factory, scope, version_id, session, operation, **additional):
    with factory() as db:
        version = db.get(NccqHistoricalVersion, (*scope, version_id))
        registry = db.get(KnowledgeVersion, version.knowledge_version_id)
        latest = _history_receipt(db, version)
        return ChangeHistoryVersion(contract_version="nccq-history-v1", command_id=uuid4(),
            workbench_session_id=session, operation=operation, confirm=True, version_id=version_id,
            expected_event_id=latest.id, expected_registry_sha256=_registry_digest(registry),
            rationale="Synthetic lifecycle proof", **additional)


def test_ordinary_publication_and_supersession_serialize_with_proposal(prepared, candidate_roles, monkeypatch):
    target, origin = prepared["roster"]
    factory, request, store = (prepared[key] for key in ("app_factory", "request", "storage"))
    scope = origin.organization_id, origin.project_id
    holder = prepared["historical_supplier_id"]
    with factory() as db:
        old = db.scalar(select(NccqHistoricalVersion).filter_by(organization_id=scope[0], project_id=scope[1], supplier_id=holder))
        assert _history_receipt(db, old).operation == "activate"
        old_id, result_id, stream, old_amount = old.id, old.result_id, old.stream_sha256, old.actual_unit_price
        line_id = db.get(NccqHistoricalResult, (*scope, result_id)).origin_line_id
    with Session(candidate_roles[0], expire_on_commit=False) as setup:
        exact = retain_replacement(setup, origin, request, holder, line_id, prepared["quotation_store"])
        propose_request, propose_session, proposer = history_actor(setup, origin, "knowledge:update")
        review_request, review_session, approver = history_actor(setup, origin, "knowledge:approve")
    assert proposer != approver and propose_session != review_session

    def publish(actor_request, command):
        return execute_history(factory, actor_request, origin.project_id, command, store)

    proposal = ProposeHistoryVersion(contract_version="nccq-history-v1", operation="propose_version", command_id=uuid4(),
        workbench_session_id=propose_session, result_id=result_id, **exact, expected_predecessor_id=old_id,
        expected_predecessor_origin_id=origin.project_id)
    candidate = publish(propose_request, proposal)
    version_id = UUID(candidate["outcome"])
    with pytest.raises(HTTPException) as unapproved:
        publish(propose_request, history_change(factory, scope, version_id, propose_session, "review_approve"))
    assert unapproved.value.status_code == 403
    prior = {"superseded_origin_id": origin.project_id, "superseded_version_id": old_id}
    with pytest.raises(HTTPException) as premature:
        publish(review_request, history_change(factory, scope, version_id, review_session, "activate", **prior))
    assert premature.value.detail == {"error_code": "nccq_history_lifecycle_changed"}
    publish(review_request, history_change(factory, scope, version_id, review_session, "review_approve"))
    activation = history_change(factory, scope, version_id, review_session, "activate", **prior)
    with factory() as db:
        previous_registry_id = db.get(NccqHistoricalVersion, (*scope, old_id)).knowledge_version_id
        candidate_registry_id = db.get(NccqHistoricalVersion, (*scope, version_id)).knowledge_version_id

    def history_witness():
        with factory() as db:
            versions = db.execute(select(KnowledgeVersion.id, KnowledgeVersion.status, KnowledgeVersion.updated_at).where(
                KnowledgeVersion.id.in_((previous_registry_id, candidate_registry_id))).order_by(KnowledgeVersion.id)).all()
            receipts = db.scalars(select(NccqHistoryReceipt.id).filter_by(
                organization_id=scope[0], project_id=scope[1]).order_by(NccqHistoryReceipt.id)).all()
            events = db.scalars(select(KnowledgeLineage.id).where(
                KnowledgeLineage.concrete_version_id.in_((old_id, version_id))).order_by(KnowledgeLineage.id)).all()
            audits = db.scalars(select(AuditEvent.id).filter_by(
                organization_id=scope[0], entity_id=scope[1], event_name="NccqHistoricalReuseRecorded").order_by(AuditEvent.id)).all()
            return versions, receipts, events, audits

    before_activation = history_witness()

    original_proposal_proof = ProposalLedger.prove_rows

    def proposal_wins(ledger):
        with pytest.raises(HTTPException) as blocked:
            publish(review_request, activation)
        assert blocked.value.detail == {"error_code": "nccq_history_write_conflict"}
        original_proposal_proof(ledger)

    with monkeypatch.context() as first:
        first.setattr(ProposalLedger, "prove_rows", proposal_wins)
        assert invoke(prepared, proposal_patch(prepared["initial"], ["280"]))["outcome_kind"] == "CHANGE"
    with factory() as reader:
        assert _active_stream(reader, scope[0], stream) == (origin.project_id, old_id)
        assert reader.scalar(select(NccqHistoryReceipt.id).filter_by(command_id=activation.command_id)) is None
    assert history_witness() == before_activation
    pending = proposal_patch(prepare_nccq(factory, request, target.project_id, target.workbench_id, store), ["281"])
    before = witness(prepared)
    original_history_proof = HistoryLedger.prove_rows

    def attempt_unregistered_write(ledger):
        assert {str(values["status"]) for write, values in ledger.flushed if type(write.row) is KnowledgeVersion} == {
            "active", "superseded",
        }
        ledger.db.execute(update(KnowledgeVersion).where(KnowledgeVersion.id == candidate_registry_id).values(status="candidate"))

    with monkeypatch.context() as rejected:
        rejected.setattr(HistoryLedger, "prove_rows", attempt_unregistered_write)
        with pytest.raises(HTTPException) as extra_write:
            publish(review_request, activation)
    assert extra_write.value.detail == {"error_code": "price_work_write_unregistered"}
    assert history_witness() == before_activation and witness(prepared) == before

    def activation_wins(ledger):
        with pytest.raises(HTTPException) as blocked:
            invoke(prepared, pending)
        assert blocked.value.detail == {"error_code": "nccq_proposal_write_conflict"}
        assert history_witness() == before_activation
        original_history_proof(ledger)

    registry_batches = []

    def capture_registry_batch(_conn, _cursor, _statement, _params, context, _executemany):
        statement = context.compiled.statement if context.compiled else None
        if statement is not None and statement.is_update and statement.table is KnowledgeVersion.__table__:
            registry_batches.append(len(context.compiled_parameters))

    engine = prepared["ordinary"]
    event.listen(engine, "before_cursor_execute", capture_registry_batch)
    try:
        with monkeypatch.context() as second:
            second.setattr(HistoryLedger, "prove_rows", activation_wins)
            activated = publish(review_request, activation)
    finally:
        event.remove(engine, "before_cursor_execute", capture_registry_batch)
    assert registry_batches == [1, 1]
    with pytest.raises(HTTPException) as stale:
        invoke(prepared, pending)
    assert stale.value.detail == {"error_code": "nccq_proposal_token_changed"}
    assert witness(prepared) == before
    after_activation = history_witness()
    assert [len(new) - len(old) for old, new in zip(before_activation[1:], after_activation[1:], strict=True)] == [1, 2, 1]
    assert publish(review_request, activation) == {**activated, "replayed": True}
    assert history_witness() == after_activation
    with factory() as db:
        old = db.get(NccqHistoricalVersion, (*scope, old_id))
        new = db.get(NccqHistoricalVersion, (*scope, version_id))
        assert (old.actual_unit_price, new.actual_unit_price) == (old_amount, Decimal(177))
        assert db.get(KnowledgeVersion, old.knowledge_version_id).status == "superseded"
        assert db.get(KnowledgeVersion, new.knowledge_version_id).status == "active"
        assert _active_stream(db, scope[0], stream) == (origin.project_id, version_id)
        receipt = _history_receipt(db, new)
        assert receipt.id == UUID(activated["receipt_id"]) and receipt.superseded_version_id == old_id
        assert receipt.actor_user_id == approver and receipt.session_id == review_session
        audit = db.get(AuditEvent, receipt.audit_id)
        assert (audit.organization_id, audit.entity_id, audit.actor_user_id, audit.event_name) == (
            scope[0], scope[1], approver, "NccqHistoricalReuseRecorded",
        )
        assert [db.get(KnowledgeLineage, UUID(key)).event_type for key in receipt.knowledge_lineage_ids] == [
            "nccq_activate", "nccq_supersede",
        ]


def test_t09_noop_and_original_receipt_survive_workbench_close(prepared, candidate_roles):
    target, origin = prepared["roster"]
    factory, request, store = (prepared[key] for key in ("app_factory", "request", "storage"))
    first = proposal_patch(prepared["initial"], ["290"])
    accepted = invoke(prepared, first)
    fresh = prepare_nccq(factory, request, target.project_id, target.workbench_id, store)
    noop = proposal_patch(fresh, ["290"])
    before = witness(prepared)
    unchanged = invoke(prepared, noop)
    after = witness(prepared)
    assert unchanged["outcome_kind"] == "NOOP" and unchanged["revision_id"] == accepted["revision_id"]
    assert after[0:2] == before[0:2] and len(after[2]) == len(after[3]) == 2
    assert invoke(prepared, noop) == {**unchanged, "replayed": True}
    assert witness(prepared) == after

    with factory() as user_db:
        original_auth = read_session(user_db, request).id
        close_session(target.workbench_id, db=user_db, current_user=user_db.get(User, target.actor_id))
    with Session(candidate_roles[0], expire_on_commit=False) as setup:
        other_request, other_session, _ = history_actor(setup, origin, "knowledge:read")
    identifier = UUID(noop["command_id"])
    expected = {key: value for key, value in unchanged.items() if key != "replayed"}
    assert read_nccq_proposal_receipt(factory, request, target.project_id, identifier, target.workbench_id) == {"result": expected}
    with pytest.raises(HTTPException) as session_changed:
        read_nccq_proposal_receipt(factory, request, target.project_id, identifier, origin.workbench_id)
    assert session_changed.value.detail == {"error_code": "nccq_proposal_replay_session_changed"}
    with pytest.raises(HTTPException) as wrong_actor:
        read_nccq_proposal_receipt(factory, other_request, target.project_id, identifier, other_session)
    assert wrong_actor.value.status_code == 404
    with pytest.raises(HTTPException) as wrong_replay:
        invoke(prepared, {**noop, "token": {**noop["token"], "session_id": str(origin.workbench_id)}})
    assert wrong_replay.value.detail == {"error_code": "nccq_proposal_replay_session_changed"}
    with pytest.raises(HTTPException) as closed:
        invoke(prepared, {**noop, "command_id": str(uuid4())})
    assert closed.value.status_code == 404
    with prepared["ordinary"].begin() as revoked:
        assert revoked.exec_driver_sql("UPDATE public.user_sessions SET revoked_at = now() WHERE id=%s", (original_auth,)).rowcount == 1
    with pytest.raises(HTTPException) as denied:
        read_nccq_proposal_receipt(factory, request, target.project_id, identifier, target.workbench_id)
    assert denied.value.status_code == 401
    assert witness(prepared) == after


def test_docq_snapshot_holds_and_projects_only_authorized_contact_fields(prepared, candidate_roles):
    target = prepared["target"]
    factory, request, store = (prepared[key] for key in ("app_factory", "request", "storage"))
    group = prepared["initial"]["groups"][0]
    slot = group["slots"][0]
    group_id, slot_id = UUID(group["id"]), UUID(slot["id"])

    def project(actor_request, session_id, group_key=group_id, slot_key=slot_id):
        return prepare_quote_data_snapshot(factory, actor_request, target.project_id, session_id, group_key, slot_key, store)

    with pytest.raises(HTTPException) as held:
        project(request, target.workbench_id)
    assert held.value.detail == {"error_code": "nccq_snapshot_proposal_held"}
    invoke(prepared, proposal_patch(prepared["initial"], [str(price) for price in range(300, 309)]))
    with Session(candidate_roles[0], expire_on_commit=False) as setup:
        supplier = setup.get(Supplier, UUID(slot["issuer_id"]))
        supplier.contact_name = "Synthetic authorized contact"
        assert supplier.contact_email is None
        setup.commit()

    restricted = project(request, target.workbench_id)
    assert restricted["field_availability"]["supplier.contact_name"] == "RESTRICTED"
    assert "contact_name" not in restricted["supplier"]
    with Session(candidate_roles[0]) as setup, setup.begin():
        grant = setup.scalar(select(UserRole).filter_by(user_id=target.actor_id, is_active=True))
        role = setup.get(Role, grant.role_id)
        role.permissions = [*role.permissions, "master_data:supplier:read"]
    allowed = project(request, target.workbench_id)
    assert allowed["field_availability"]["supplier.contact_name"] == "AVAILABLE"
    assert allowed["field_availability"]["supplier.contact_email"] == "MISSING"
    assert allowed["supplier"]["contact_name"] == "Synthetic authorized contact"
    assert [line["lineage"]["terms_sha256"] for line in allowed["lines"]] == [
        line["lineage"]["terms_sha256"] for line in restricted["lines"]
    ]
    assert all(len(line["lineage"]["terms_sha256"]) == 64 for line in allowed["lines"])
    assert [line["proposal"]["amount_vnd"] for line in allowed["lines"]] == ["300", "303", "306"]
    assert allowed["actual_coverage"] == 0 and allowed["snapshot_sha256"] != restricted["snapshot_sha256"]
    with pytest.raises(HTTPException) as wrong_slot:
        project(request, target.workbench_id, slot_key=uuid4())
    assert wrong_slot.value.detail == {"error_code": "nccq_snapshot_slot_unavailable"}


def test_nccq_replaced_b1_issuer_cannot_inherit_the_previous_proposal(prepared, candidate_roles, monkeypatch):
    target = prepared["target"]
    factory, request, store = (prepared[key] for key in ("app_factory", "request", "storage"))
    original_patch = proposal_patch(prepared["initial"], [str(price) for price in range(410, 419)])
    saved = invoke(prepared, original_patch)
    with Session(candidate_roles[0], expire_on_commit=False) as setup, setup.begin():
        replacement = Supplier(organization_id=target.organization_id, legal_name="Synthetic B1 replacement issuer",
                               tax_code=uuid4().hex, status="active", created_by=target.actor_id)
        setup.add(replacement)
        setup.flush()
        replacement_id = replacement.id
    for module in (supplier_group_commands, supplier_group_transactions):
        monkeypatch.setattr(module, "_open_guarded_case_session", factory)
    before = supplier_group_commands.prepare_group_trio(request, target.project_id, target.workbench_id)
    group, slot = before["groups"][0], before["groups"][0]["slots"][0]
    command = ReplaceSlot(**before["token"], contract_version=GROUP_CONTRACT, command_id=uuid4(), confirm=True,
                          operation="replace_slot", group_id=group["group_id"], slot_id=slot["slot_id"], supplier_id=replacement_id)
    supplier_group_commands.execute_group_trio(request, target.project_id, command)
    next_view = prepare_nccq(factory, request, target.project_id, target.workbench_id, store)
    assert next_view["readiness"] == "HOLD"
    assert next_view["groups"][0]["slots"][0] == {
        "id": slot["slot_id"], "issuer_id": str(replacement_id), "name": "Synthetic B1 replacement issuer", "display_name": None,
    }
    for index, line in enumerate(next_view["groups"][0]["lines"]):
        changed, *unaffected = line["cells"]
        assert changed["supplier_id"] == str(replacement_id) and changed["slot_id"] == slot["slot_id"]
        assert changed["amount_vnd"] is None
        assert [cell["amount_vnd"] for cell in unaffected] == [str(411 + 3 * index), str(412 + 3 * index)]
    assert read_nccq_proposal_receipt(factory, request, target.project_id, UUID(original_patch["command_id"]),
                                     target.workbench_id)["result"]["receipt_id"] == saved["receipt_id"]


def test_ordinary_history_refuses_mismatched_custody_and_quote_proofs(prepared, candidate_roles):
    _, origin = prepared["roster"]
    factory, request, store = (prepared[key] for key in ("app_factory", "request", "storage"))
    scope = {"organization_id": origin.organization_id, "project_id": origin.project_id}
    holder = prepared["historical_supplier_id"]
    with factory() as db:
        result = db.scalar(select(NccqHistoricalResult).filter_by(**scope))
        receipt = db.scalar(select(NccqHistoryReceipt).filter_by(**scope, operation="accept_result", result_id=result.id))
        accepted = AcceptHistoryResult.model_validate(receipt.invocation_binding)
        old = db.scalar(select(NccqHistoricalVersion).filter_by(**scope, supplier_id=holder))
        prior_id, line_id, result_id = old.id, result.origin_line_id, result.id
        before = set(db.scalars(select(NccqHistoryReceipt.id).filter_by(**scope)))
        conflicting = db.scalar(select(NccqHistoricalVersion).filter_by(**scope).where(NccqHistoricalVersion.supplier_id != holder))
        other_item = conflicting.quote_item_id

    def deny(command, *, evidence=store, actor=request, status=409, code="nccq_historical_proof_unavailable"):
        with pytest.raises(HTTPException) as rejected:
            execute_history(factory, actor, origin.project_id, command, evidence)
        assert rejected.value.status_code == status
        if code:
            assert rejected.value.detail == {"error_code": code}
        with factory() as reader:
            assert set(reader.scalars(select(NccqHistoryReceipt.id).filter_by(**scope))) == before
            assert reader.scalar(select(NccqHistoricalResult.id).filter_by(**scope)) == result_id

    for change in ({"origin_line_id": uuid4()}, {"observation_id": uuid4()}, {"identity_decision_id": uuid4()},
                   {"technical_spec_version_id": uuid4()}, {"alignment_id": uuid4()}, {"final_result_row_id": uuid4()},
                   {"report_source_id": uuid4()}, {"amount_column": accepted.amount_column - 1}, {"currency_id": uuid4()},
                   {"origin_price_confirmation_id": uuid4()}, {"origin_seal_id": uuid4()}):
        deny(accepted.model_copy(update={"command_id": uuid4(), **change}))

    def broken_report(source):
        data, receipt = store.read(source)
        return (data + b"synthetic-drift" if source.id == accepted.report_source_id else data), receipt["version"]

    deny(accepted.model_copy(update={"command_id": uuid4()}), evidence=ResultSourceEvidence(broken_report))
    with Session(candidate_roles[0], expire_on_commit=False) as setup:
        genuine = retain_replacement(setup, origin, request, holder, line_id, prepared["quotation_store"])
        incompatible = retain_replacement(setup, origin, request, holder, line_id, prepared["quotation_store"],
                                          ordinal=5, terms_change={"payment": "Synthetic different terms"})
        withdrawn = retain_replacement(setup, origin, request, holder, line_id, prepared["quotation_store"],
                                       ordinal=6, disposition="withdrawal")
        rejected = retain_replacement(setup, origin, request, holder, line_id, prepared["quotation_store"],
                                      ordinal=7, disposition="rejection")
        actor_org = OrganizationProfile(legal_name="Synthetic unrelated tenant", organization_slug=f"rt-b2-other-{uuid4().hex}", status="active")
        setup.add(actor_org)
        setup.flush()
        actor = User(organization_id=actor_org.id, email=f"nccq-{uuid4().hex}@example.com", full_name="Synthetic other actor", status="active")
        setup.add(actor)
        setup.commit()
        wrong_tenant, _password = authenticated_request(setup, {"org": actor_org, "user": actor})

    def propose(**bindings):
        return ProposeHistoryVersion(contract_version="nccq-history-v1", operation="propose_version", command_id=uuid4(),
            workbench_session_id=origin.workbench_id, result_id=result_id, expected_predecessor_id=prior_id,
            expected_predecessor_origin_id=origin.project_id, **bindings)

    deny(propose(**genuine), actor=wrong_tenant, status=404, code="cutover_workbench_unavailable")
    deny(propose(**{**genuine, "quote_item_id": other_item}))
    deny(propose(**{**genuine, "quote_confirmation_id": uuid4()}))
    deny(propose(**incompatible))
    deny(propose(**withdrawn))
    deny(propose(**rejected))

    candidate = execute_history(factory, request, origin.project_id, propose(**genuine), store)
    candidate_id = UUID(candidate["outcome"])
    execute_history(factory, request, origin.project_id,
                    history_change(factory, (origin.organization_id, origin.project_id), candidate_id,
                                   origin.workbench_id, "review_reject"), store)
    with factory() as reader:
        row = reader.get(NccqHistoricalVersion, (origin.organization_id, origin.project_id, candidate_id))
        assert _history_receipt(reader, row).operation == "review_reject"
        registry_id = row.knowledge_version_id
        before = set(reader.scalars(select(NccqHistoryReceipt.id).filter_by(**scope)))
    # A registry flag alone cannot manufacture the approved/activated B2 receipt chain.
    with prepared["ordinary"].begin() as writer:
        assert writer.exec_driver_sql("UPDATE public.knowledge_versions SET status='active' WHERE id=%s", (registry_id,)).rowcount == 1
    deny(history_change(factory, (origin.organization_id, origin.project_id), candidate_id, origin.workbench_id, "activate",
                         superseded_origin_id=origin.project_id, superseded_version_id=prior_id),
        code="nccq_history_lifecycle_changed")
    with prepared["ordinary"].begin() as writer:
        assert writer.exec_driver_sql("UPDATE public.knowledge_versions SET status='candidate' WHERE id=%s", (registry_id,)).rowcount == 1

    # Duplicate only a raw intake input in this isolated fixture. The real owner must refuse to publish a result.
    with Session(candidate_roles[0]) as setup, setup.begin():
        observation = setup.get(RawAssetObservation, accepted.observation_id)
        fields = {column.name: getattr(observation, column.name) for column in observation.__table__.columns if column.name != "id"}
        setup.add(RawAssetObservation(id=uuid4(), **fields))
    deny(accepted.model_copy(update={"command_id": uuid4()}), code="nccq_identity_ambiguous")
