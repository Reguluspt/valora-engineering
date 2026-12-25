"""Exercise the private synthetic exchange with real proposal, custody and audit transactions."""

import hashlib
import json
import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.api import auth
from app.modules.document_workspace.application import document_storage_service as custody
from app.modules.document_workspace.infrastructure.local_filesystem_document_blob_store import LocalFilesystemDocumentBlobStore
from app.modules.document_workspace.models import DocumentRevisionCurrentHead
from app.modules.project_master_data.application import doc_q_commands as docq
from app.modules.project_master_data.application import price_work_recovery, price_work_transactions
from app.modules.project_master_data.application import rt_c_exchange as exchange
from app.modules.project_master_data.application import rt_c_recovery as recovery
from app.modules.project_master_data.application.case_cutover_authority import read_session
from app.modules.project_master_data.application.nccq_commands import prepare_quote_data_snapshot
from app.modules.project_master_data.application.supplier_quote_source import run_storage
from app.modules.project_master_data.models import AuditEvent, Project, ProjectAssetLine, Role, UserRole
from app.modules.project_master_data.nccq_proposal_schemas import ProposalToken
from tests.test_doc_q_quote_candidate import SyntheticTemplateRegistry, _fixture_bytes
from tests.test_rt_b2_history_postgresql import ORIGIN, RetainedQuotationFiles, build_scenario


@pytest.fixture
def local_roles():
    if "VALORA_RT_C_CI_BINDING" in os.environ:
        yield from ci_roles()
        return
    if os.environ.get("GITHUB_ACTIONS") == "true":
        pytest.fail("Full CI must provision the dedicated RT-C PostgreSQL fixture")
    if os.environ.get("VALORA_RT_C_LOCAL") != "1":
        pytest.skip("Requires the dedicated RT-C synthetic PostgreSQL fixture")
    engines = [
        create_engine(URL.create("postgresql+psycopg", host="127.0.0.1", port=45523, database="postgres",
                                 username=user, password=os.environ[password]), poolclass=NullPool)
        for user, password in (("rt_c_admin", "VALORA_RT_C_ADMIN_PASSWORD"), ("rt_c_app", "VALORA_RT_C_APP_PASSWORD"))
    ]
    try:
        for engine in engines:
            with engine.connect() as connection:
                assert connection.execute(text(
                    "SELECT shobj_description(oid, 'pg_database'), inet_server_port() "
                    "FROM pg_database WHERE datname=current_database()"
                )).one() == ("VALORA-252-RT-C-01/SYNTHETIC-ONLY", 45523)
        yield engines[0], engines[1], engines[0]
    finally:
        for engine in engines:
            engine.dispose()


def ci_roles():
    """Authenticate each connection against the exact dedicated runner database."""
    binding = json.loads(os.environ["VALORA_RT_C_CI_BINDING"])
    assert binding["database"] == "valora_rt_c_synthetic"
    assert binding["port"] == 5432
    assert binding["marker"] == f"VALORA-252-RT-C-01/SYNTHETIC-ONLY/{binding['system']}"
    assert os.environ.get("VALORA_RT_C_CHROMIUM"), "Full CI must exercise Chromium on both RT-C sizes"
    engines = []
    try:
        for role in ("rt_c_migrator", "rt_c_app", "rt_c_admission"):
            url = URL.create("postgresql+psycopg", host="127.0.0.1", port=binding["port"],
                             database=binding["database"], username=role,
                             password=os.environ[f"VALORA_{role.upper()}_PASSWORD"])
            engine = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5})
            engines.append(engine)

            @event.listens_for(engine, "checkout")
            def verify(raw, _record, _proxy, expected_role=role):
                with raw.cursor() as cursor:
                    cursor.execute("""
                        SELECT d.datname, current_user, session_user, d.oid, shobj_description(d.oid, 'pg_database'),
                               host(inet_server_addr()), inet_server_port(), pg_postmaster_start_time()::text,
                               current_setting('server_version_num')::int / 10000, current_setting('fsync'),
                               r.rolsuper, r.rolbypassrls, r.rolcreatedb, r.rolcreaterole, r.rolreplication, r.rolinherit,
                               EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
                        FROM pg_database d JOIN pg_roles r ON r.rolname = current_user
                        WHERE d.datname = current_database()
                    """)
                    assert cursor.fetchone() == (
                        binding["database"], expected_role, expected_role, binding["oid"], binding["marker"],
                        binding["address"], binding["port"], binding["started"], 16, "on",
                        False, False, False, False, False, False, False,
                    )
                    cursor.execute("SELECT version_num FROM public.alembic_version")
                    assert cursor.fetchall() == [("b2252c0f0001",)]
                raw.rollback()

        yield tuple(engines)
    finally:
        for engine in engines:
            engine.dispose()


def _permissions(admin, actor_id, *, revoke=None):
    with Session(admin) as db, db.begin():
        role = db.scalars(select(Role).join(UserRole, UserRole.role_id == Role.id)
                          .where(UserRole.user_id == actor_id)).one()
        role.permissions = sorted((set(role.permissions) | set(exchange.PERMISSIONS.values())
                                   | {recovery.READ_PERMISSION, recovery.WITHDRAW_PERMISSION}) - {revoke})


def _retain_return(open_app, target, store, quotation, *, document_id=None):
    content = quotation if isinstance(quotation, bytes) else quotation.model_dump_json().encode()
    digest = hashlib.sha256(content).hexdigest()
    org, project, actor = target["org"].id, target["project"].id, target["user"]
    with open_app() as db:
        request = dict(
            actor=actor, organization_id=org, project_id=project, idempotency_key=f"rt-c-test-return-{uuid4()}",
            request_digest_sha256=digest, plan_digest_sha256=digest, decision_digest_sha256=digest,
        )
        if document_id is None:
            intent = custody.prepare_initial_storage_intent(
                db, document_type=exchange.RETURN_TYPE, title="Synthetic supplier return.json",
                expected_content_sha256=digest, data_snapshot_digest_sha256=digest, **request,
            )
        else:
            intent = custody.prepare_storage_intent(db, document_id=document_id, **request)
        intent_id = intent.id
        custody.record_storage_candidate(
            db, organization_id=org, intent_id=intent_id, content=content, provider_kind="local",
            storage_profile_id="exchange-local", container_name="valora-document-blobs",
            object_key=f"{org.hex}/{project.hex}/{intent_id.hex}.json", media_type="application/json",
            generator_version="rt-c-synthetic-return-v1",
        )
        run_storage(custody.create_or_recover_storage_object(
            db, organization_id=org, intent_id=intent_id, content=content, blob_store=store))
        now = datetime.now(timezone.utc)
        binding = custody.finalize_storage_revision(
            db, organization_id=org, intent_id=intent_id, retention_policy_code="rt-c-synthetic-retention",
            retention_anchor_at=now, minimum_retain_until=now + timedelta(days=3653),
        )
        return exchange.RevisionRef(document_id=binding.document_id, revision_id=binding.document_revision_id, sha256=digest)


@pytest.mark.parametrize("line_count", [3, 150])
def test_exchange_exact_candidate_and_single_return(local_roles, tmp_path, monkeypatch, line_count):
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)

    def consume(open_app, request, source_storage, snapshot, target, reconfirm_price, change_spec):
        org, project, actor = target["org"].id, target["project"].id, target["user"].id
        _permissions(local_roles[0], actor)
        template = docq.build_approved_template_version(
            organization_id=org, template_version_id=UUID("b34c2379-1e1d-4727-a51a-1a98fbf04cdb"),
            supplier_id=UUID(snapshot["supplier"]["id"]), status="approved", company_code=docq.DOCQ_PILOT_COMPANY_CODE,
            source_reference_sha256=exchange.TEMPLATE_SOURCE_SHA256,
            content_sha256=exchange.TEMPLATE_CONTENT_SHA256, byte_length=len(_fixture_bytes()),
        )
        registry = SyntheticTemplateRegistry()
        registry.add(template, _fixture_bytes())
        candidate_root = tmp_path / "candidates"
        return_root = tmp_path / "returns"
        if os.name == "nt":
            candidates = RetainedQuotationFiles(candidate_root)
            returns = RetainedQuotationFiles(return_root)
        else:
            candidate_root.mkdir()
            return_root.mkdir()
            candidates = LocalFilesystemDocumentBlobStore(root=candidate_root)
            returns = LocalFilesystemDocumentBlobStore(root=return_root)
        token = ProposalToken.model_validate(snapshot["preparation"])
        generation = docq.QuoteCandidateCommand(
            contract_version=docq.DOCQ_CANDIDATE_CONTRACT, command_id=uuid4(), workbench_session_id=token.session_id,
            group_id=UUID(snapshot["group_id"]), slot_id=UUID(snapshot["slot_id"]), template_version_id=template.template_version_id,
        )
        generated = docq.generate_quote_candidate(open_app, request, project, generation, source_storage, registry, candidates)
        ref = exchange.RevisionRef(document_id=UUID(generated["document_id"]), revision_id=UUID(generated["revision_id"]),
                                   sha256=generated["candidate_content_sha256"])
        pilot = exchange.SyntheticPilot(
            organization_id=org, project_id=project, actor_user_id=actor, workbench_session_id=token.session_id,
            group_id=generation.group_id, slot_id=generation.slot_id, supplier_id=template.supplier_id,
            template_version_id=template.template_version_id, generation_command_id=generation.command_id, candidate=ref,
        )
        with pytest.raises(HTTPException, match="price_work_unsupported_dependency"):
            prepare_quote_data_snapshot(open_app, request, project, token.session_id, pilot.group_id, pilot.slot_id, source_storage)

        def invoke(command, returned=None):
            return exchange.run_synthetic_exchange(open_app, request, pilot, command, source_storage=source_storage,
                                                   candidate_store=candidates, return_store=returns, retained_return=returned)

        accept = exchange.AcceptDocumentRevision(action="AcceptDocumentRevision", command_id=uuid4(),
                                                 token=token, candidate=ref, acknowledged=True)
        send = exchange.RecordSent(action="RecordSent", command_id=uuid4(), token=token, accepted_receipt_id=uuid4(),
                                   acknowledged=True)
        with pytest.raises(HTTPException, match="rt_c_predecessor_required"):
            invoke(send)
        with pytest.raises(HTTPException, match="rt_c_candidate_scope_mismatch"):
            invoke(accept.model_copy(update={"candidate": ref.model_copy(update={"sha256": "0" * 64})}))
        stale = token.model_copy(update={"project_row_version": token.project_row_version + 1})
        with pytest.raises(HTTPException, match="nccq_proposal_token_changed"):
            invoke(accept.model_copy(update={"token": stale}))
        _permissions(local_roles[0], actor, revoke=exchange.PERMISSIONS[accept.action])
        with pytest.raises(HTTPException, match="cutover_permission_required"):
            invoke(accept)
        _permissions(local_roles[0], actor)
        with Session(local_roles[1]) as contender, contender.begin():
            contender.scalar(select(Project.id).where(Project.id == project).with_for_update())
            with pytest.raises(HTTPException, match="nccq_proposal_write_conflict"):
                invoke(accept)
        if os.environ.get("VALORA_RT_C_CHROMIUM"):
            from tests.rt_c_browser_harness import run_browser

            def retain(sent_id, document_id=None):
                quotation = _quotation(pilot, sent_id, snapshot)
                if document_id is not None:
                    quotation = quotation.model_copy(update={"terms": "Replacement synthetic terms"})
                return _retain_return(open_app, target, returns, quotation, document_id=document_id)

            proof = run_browser(tmp_path, request, pilot, token, line_count, open_app, source_storage,
                                candidates, returns, retain, monkeypatch)
            with Session(local_roles[1]) as witness:
                events = witness.scalars(select(AuditEvent).where(
                    AuditEvent.organization_id == org, AuditEvent.entity_id == project,
                    AuditEvent.event_name.in_([*exchange.EVENTS.values(), recovery.WITHDRAW_EVENT]),
                ).order_by(AuditEvent.created_at)).all()
                assert [event.command_name for event in events] == [*exchange.STEPS, "WithdrawActual"]
                assert str(events[-2].id) == proof["confirmed_receipt"]
                assert str(events[-1].id) == proof["withdrawn_receipt"]
                assert events[-2].payload["actual_coverage"] == line_count
                assert {row["unit_price_vnd"] for row in events[-2].payload["returned"]["quotation"]["lines"]} == {"280"}
            return
        accepted = invoke(accept)
        assert accepted.next_action == "RecordSent" and accepted.actual_coverage == 0
        assert invoke(accept) == accepted.model_copy(update={"replayed": True})
        with pytest.raises(HTTPException, match="rt_c_acceptance_required"):
            invoke(send)
        sent = invoke(send.model_copy(update={"accepted_receipt_id": accepted.receipt_id}))
        assert sent.next_action == "AdmitActual" and sent.actual_coverage == 0

        def view():
            return recovery.read_synthetic_exchange(open_app, request, pilot, source_storage=source_storage,
                                                    candidate_store=candidates, return_store=returns)

        quotation = _quotation(pilot, sent.receipt_id, snapshot)
        if line_count == 3:
            invalid = _retain_return(open_app, target, returns, b"not a synthetic quotation")
            rejected = exchange.AdmitActual(action="AdmitActual", command_id=uuid4(), token=token,
                                            sent_receipt_id=sent.receipt_id, returned=invalid)
            with pytest.raises(HTTPException, match="rt_c_return_invalid"):
                invoke(rejected, invalid)
            wrong_issuer = _retain_return(open_app, target, returns, quotation.model_copy(update={"issuer_id": uuid4()}),
                                          document_id=invalid.document_id)
            with pytest.raises(HTTPException, match="rt_c_return_scope_mismatch"):
                invoke(rejected.model_copy(update={"returned": wrong_issuer}), wrong_issuer)
            returned = _retain_return(open_app, target, returns, quotation, document_id=invalid.document_id)
        else:
            returned = _retain_return(open_app, target, returns, quotation)
        assert view().next_action == "AdmitActual"
        assert invoke(accept) == accepted.model_copy(update={"replayed": True})
        original_send = send.model_copy(update={"accepted_receipt_id": accepted.receipt_id})
        assert invoke(original_send) == sent.model_copy(update={"replayed": True})
        with pytest.raises(HTTPException, match="rt_c_command_conflict"):
            invoke(send)
        admit = exchange.AdmitActual(action="AdmitActual", command_id=uuid4(), token=token,
                                     sent_receipt_id=sent.receipt_id, returned=returned)
        admitted = invoke(admit, returned)
        assert admitted.next_action == "ConfirmActual" and admitted.actual_coverage == 0
        confirm = exchange.ConfirmActual(action="ConfirmActual", command_id=uuid4(), token=token,
                                         admitted_receipt_id=admitted.receipt_id, acknowledged=True)
        if line_count == 3:
            with Session(local_roles[1]) as contender, contender.begin():
                contender.scalar(select(DocumentRevisionCurrentHead).where(
                    DocumentRevisionCurrentHead.document_id == returned.document_id).with_for_update())
                with pytest.raises(HTTPException, match="nccq_proposal_write_conflict"):
                    invoke(confirm, returned)
            _check_audit_rollback(local_roles[1], open_app, request, pilot, confirm, lambda: invoke(confirm, returned))
        confirmed = invoke(confirm, returned)
        assert confirmed.next_action == "REVIEW_GROUP_COVERAGE" and confirmed.actual_coverage == line_count
        assert invoke(confirm, returned) == confirmed.model_copy(update={"replayed": True})
        assert invoke(accept, returned) == accepted.model_copy(update={"replayed": True})
        with Session(local_roles[1]) as witness:
            entries = {row.command_name: row for row in witness.scalars(select(AuditEvent).where(
                AuditEvent.organization_id == org, AuditEvent.entity_id == project,
                AuditEvent.event_name.in_(exchange.EVENTS.values())))}
            assert len(entries) == 4 and entries["ConfirmActual"].id == confirmed.receipt_id
            assert entries["AdmitActual"].payload["returned"]["quotation"] == quotation.model_dump(mode="json")
            assert entries["RecordSent"].payload["predecessor_sha256"] == accepted.receipt_sha256
            assert all(row.payload["data_class"] == "synthetic" for row in entries.values())
        if line_count == 3:
            _check_recovery(open_app, request, pilot, confirmed, confirm, view, candidates, returns, target,
                            returned, reconfirm_price, change_spec, monkeypatch)

    build_scenario(tmp_path, local_roles, populate=True, line_count=line_count, consume_quote_snapshot=consume)


def _quotation(pilot, sent_receipt_id, snapshot):
    return exchange.SyntheticReturn(
        schema_version="rt-c-synthetic-return-v1", issuer_id=pilot.supplier_id, sent_receipt_id=sent_receipt_id,
        quotation_number="SYNTHETIC-RT-C-1", issued_at=datetime.now(timezone.utc), currency="VND",
        terms="Synthetic actual terms, including price above the proposal cap",
        lines=[exchange.ReturnedLine(line_id=UUID(line["id"]), unit=line["unit"], unit_price_vnd="280")
               for line in snapshot["lines"]],
    )


def _check_audit_rollback(engine, open_app, request, pilot, command, invoke):
    def fail_after_insert(_conn, _cursor, statement, *args):
        if statement.lstrip().startswith("INSERT INTO audit_events"):
            raise RuntimeError("synthetic audit failure after PostgreSQL accepted INSERT")

    event.listen(engine, "after_cursor_execute", fail_after_insert)
    try:
        with pytest.raises(RuntimeError, match="synthetic audit failure"):
            invoke()
    finally:
        event.remove(engine, "after_cursor_execute", fail_after_insert)
    with pytest.raises(HTTPException, match="rt_c_receipt_not_found"):
        recovery.read_synthetic_receipt(open_app, request, pilot, command.command_id)


def _check_recovery(open_app, request, pilot, confirmed, confirm, view, candidates, returns, target,
                    returned, reconfirm_price, change_spec, monkeypatch):
    for key in ("organization_id", "actor_user_id"):
        with pytest.raises(HTTPException, match="rt_c_actor_forbidden"):
            recovery.read_synthetic_receipt(open_app, request, pilot.model_copy(update={key: uuid4()}), confirm.command_id)

    read_verified = returns.read_verified

    async def mismatched_bytes(**kwargs):
        return replace(await read_verified(**kwargs), content=b"corrupt synthetic bytes")

    with monkeypatch.context() as fault:
        fault.setattr(returns, "read_verified", mismatched_bytes)
        assert view().next_action == "REVIEW_RETURN_CUSTODY" and view().actual_coverage == 0

    initial = view()
    assert initial.actual_coverage == 3
    scope = (pilot.organization_id, pilot.project_id)
    document_ids = tuple(sorted((pilot.candidate.document_id, returned.document_id)))
    declare = price_work_transactions.declare_inputs

    def declare_for_fixture(db, case_scope):
        # Exercise the real A7/A8/Price Work owners for this synthetic fixture. Preserve
        # the exact document allowlist and leave the default owner guard unmodified.
        return declare(db, case_scope, document_ids=document_ids if case_scope == scope else ())

    with monkeypatch.context() as fixture_scope:
        for owner in (price_work_recovery, price_work_transactions):
            fixture_scope.setattr(owner, "declare_inputs", declare_for_fixture)
        reconfirm_price()
        assert view().actual_coverage == 3
        with open_app() as witness:
            priced_line = witness.scalar(select(ProjectAssetLine.id).where(
                ProjectAssetLine.project_id == pilot.project_id, ProjectAssetLine.appraised_unit_price == 200))
            assert priced_line is not None
        edited = next(line for line in initial.current_lines if line != priced_line)
        change_spec(edited)
        changed = view()
        assert changed.actual_coverage == 2 and changed.held_lines == (edited,)

    replacement = _retain_return(open_app, target, candidates, _fixture_bytes(), document_id=pilot.candidate.document_id)
    assert replacement.revision_id != pilot.candidate.revision_id
    held = view()
    assert held.next_action == "REVIEW_CANDIDATE_CUSTODY" and held.actual_coverage == 0
    original = recovery.read_synthetic_receipt(open_app, request, pilot, confirm.command_id)
    assert original.receipt_id == confirmed.receipt_id and original.original_actual_coverage == 3

    command = recovery.WithdrawActual(command_id=uuid4(), confirmed_receipt_id=confirmed.receipt_id, acknowledged=True)
    withdrawn = recovery.withdraw_synthetic_actual(open_app, request, pilot, command)
    assert recovery.withdraw_synthetic_actual(open_app, request, pilot, command) == withdrawn
    with pytest.raises(HTTPException, match="rt_c_command_conflict"):
        recovery.withdraw_synthetic_actual(open_app, request, pilot, command.model_copy(update={"command_id": uuid4()}))
    assert view().next_action == "EXCHANGE_WITHDRAWN"
    with open_app() as db:
        auth.logout(Response(), request, db=db, session=read_session(db, request))
    with pytest.raises(HTTPException, match="cutover_auth_required"):
        recovery.read_synthetic_receipt(open_app, request, pilot, confirm.command_id)
    print("Synthetic negatives: actor/tenant and revoked session, invalid return and bytes, "
          "audit rollback, Project and DocumentRevision locks, P-only and one-line scope, stale candidate, withdrawal replay")
