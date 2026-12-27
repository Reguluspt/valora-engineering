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
def local_roles(request):
    if "VALORA_RT_C_CI_BINDINGS" in os.environ or "VALORA_RT_C_LOCAL_BINDINGS" in os.environ:
        yield from ci_roles(request.node.callspec.params["line_count"])
        return
    if os.environ.get("GITHUB_ACTIONS") == "true":
        pytest.fail("Full CI must provision the dedicated RT-C PostgreSQL fixture")
    if os.environ.get("VALORA_RT_C_LOCAL") != "1":
        pytest.skip("Requires the dedicated RT-C synthetic PostgreSQL fixture")
    assert not request.node.name.startswith("test_v3_three_slots"), "V3 requires dedicated per-size bindings"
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


def rt_c_binding(line_count, *, b07=False):
    """Select one size from the exact runner-owned pair of database bindings."""
    prefix = "B07" if b07 else "RT_C"
    marker = "B07" if b07 else "RT-C-THREE-SLOTS"
    local_key = f"VALORA_{prefix}_LOCAL_BINDINGS"
    ci_key = f"VALORA_{prefix}_CI_BINDINGS"
    local = local_key in os.environ
    if local:
        assert os.environ.get("GITHUB_ACTIONS") != "true" and ci_key not in os.environ
    else:
        assert os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("CI") == "true"
    bindings = json.loads(os.environ[local_key if local else ci_key])
    assert set(bindings) == {"3", "150"} and line_count in (3, 150)
    assert len({binding["oid"] for binding in bindings.values()}) == 2
    assert len({tuple(binding[key] for key in ("address", "port", "system", "started"))
                for binding in bindings.values()}) == 1
    for size, binding in bindings.items():
        assert binding["database"] == f"valora_{prefix.lower()}_synthetic_{size}" and binding["line_count"] == int(size)
        assert binding["address"] and binding["system"].isdecimal()
        if local:
            assert binding["address"] == "127.0.0.1"
            assert 1024 < binding["port"] <= 65535
        else:
            assert binding["port"] == 5432
        assert binding["marker"] == f"VALORA-252-{marker}/SYNTHETIC-ONLY/{binding['system']}/{size}"
    return bindings[str(line_count)]


def ci_roles(line_count):
    """Authenticate every checkout against the exact size-specific database and role."""
    binding = rt_c_binding(line_count)
    assert os.environ.get("VALORA_RT_C_CHROMIUM"), "Full CI must exercise Chromium on both RT-C sizes"
    engines = []
    try:
        for kind in ("migrator", "app", "admission"):
            role = f"rt_c_{line_count}_{kind}"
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
            generator_version=quotation.schema_version if isinstance(quotation, exchange.DecimalReturn) else "rt-c-synthetic-return-v1",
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


def _seed_v3(roles, root, case, monkeypatch):
    import io

    from openpyxl import load_workbook
    from sqlalchemy.dialects.postgresql import insert

    from app.modules.project_master_data.application import (
        nccq_commands, supplier_group_authority, supplier_group_commands, supplier_group_transactions,
    )
    from app.modules.project_master_data.application.case_policy import enroll_dormant_case_policy
    from app.modules.project_master_data.application.nccq_reuse_handoff import confirm_price_work_with_reuse
    from app.modules.project_master_data.models import Currency, ProjectCasePolicyJournal, Supplier, WorkbenchSession
    from app.modules.project_master_data.supplier_group_schemas import CONTRACT, SetPartition
    from tests import test_rt_a2_cutover_postgresql as a2
    from tests import test_rt_a3_price_work_postgresql as a3
    from tests import test_rt_b1_group_trio_postgresql as b1
    from tests import test_rt_b2_history_postgresql as fixtures

    migrator, app, admission = roles
    files = fixtures.RetainedSyntheticFiles(root / "intake")
    lines = {row["name"]: row for row in case["lines"]}
    slots = case["slots"]
    workbook = load_workbook(io.BytesIO(fixtures._xlsx_bytes(asset_rows=len(lines))))
    for index, row in enumerate(lines.values(), 7):
        for column, field in enumerate(("name", "spec", "unit", "quantity"), 2):
            workbook.active.cell(index, column, row[field])
    data = io.BytesIO()
    workbook.save(data)

    def assign_fixture_ids(db, *_):
        for row in db.new:
            if isinstance(row, fixtures.OrganizationProfile):
                row.id = UUID(case["tenant_id"])
            elif isinstance(row, fixtures.User):
                row.id = UUID(case["operator_id"])
            elif isinstance(row, Project):
                row.id = UUID(case["project_id"])
            elif isinstance(row, WorkbenchSession):
                row.id = UUID(case["session_id"])
            elif isinstance(row, ProjectAssetLine):
                row.id = UUID(lines[row.asset_name]["line_id"])

    with Session(migrator, expire_on_commit=False) as db:
        event.listen(db, "before_flush", assign_fixture_ids)
        with monkeypatch.context() as seed:
            seed.setattr(fixtures, "_xlsx_bytes", lambda *, asset_rows: data.getvalue())
            target = fixtures.origin_intake(db, files, line_count=len(lines))
        project, org, actor = target["project"], target["org"], target["user"]
        target["role"].permissions = sorted({"project:read", "project:update", "workbench:open", "workbench:edit",
                                              *exchange.PERMISSIONS.values(), recovery.READ_PERMISSION})
        enroll_dormant_case_policy(db, organization_id=org.id, project_id=project.id)
        db.commit()
        fixtures._apply(db, target, fixtures._ready(db, target))
        target["session"] = fixtures.create_session(fixtures.WorkbenchSessionCreate(project_id=project.id),
                                                     Response(), db=db, current_user=actor)
        event.remove(db, "before_flush", assign_fixture_ids)
        db.execute(insert(Currency).values(code="VND", display_name="Vietnamese dong", status="active", decimal_places=0)
                   .on_conflict_do_nothing(index_elements=[Currency.code]))
        currency = db.query(Currency).filter_by(code="VND").one()
        for line in fixtures.snapshot(db, target).lines:
            target["line_id"] = line.id
            fixtures.update_project_asset_line(
                project.id, line.id, fixtures.ProjectAssetLineUpdate(row_version=line.row_version,
                                                                     appraised_currency_id=currency.id),
                db=db, current_user=actor)
            for field, value in (("description", lines[line.asset_name]["spec"]), ("appraised_unit_price", "100")):
                version = fixtures.workbench.human_commit(db, target, field, value)
                fixtures.workbench.commit_saved(db, target, field, version)
                db.commit()
        fixtures.workbench.accept_all(db, target)
        fixtures.workbench.execute(db, target, fixtures.workbench.request_for(db, target))
        db.commit()
        current = fixtures.snapshot(db, target)
        assert {str(row.id) for row in current.lines} == {row["line_id"] for row in lines.values()}
        db.add_all([Supplier(id=UUID(slot["supplier_id"]), organization_id=org.id, created_by=actor.id,
                             legal_name=f"Synthetic issuer {slot['slot_order']}", tax_code=uuid4().hex,
                             status="active") for slot in slots])
        db.commit()
        request, _ = fixtures.authenticated_request(db, target)
        db.commit()

        def open_app():
            return Session(app, autoflush=False)

        cohort = dict(migrator=migrator, app=app, fixture=admission, organization_id=org.id, actor_id=actor.id,
                      project_id=project.id, workbench_id=target["session"].id, request=request,
                      currencies={line.id: currency.id for line in current.lines}, unit=current.lines[0].unit.code)
        for module in (a2.cutover, price_work_recovery, price_work_transactions, supplier_group_commands,
                       supplier_group_transactions):
            monkeypatch.setattr(module, "_open_guarded_case_session", open_app)
        assert a2._execute(cohort, a2._command(cohort)).outcome.epoch == 1
        with open_app() as witness:
            cohort["cutover"] = witness.get(ProjectCasePolicyJournal, (org.id, project.id, 1)).receipt_id
        b1._admit(cohort)
        terms = dict(version=1, comparison_basis="same_working_unit_basis", currency="VND", tax="exclusive",
                     delivery="excluded", condition="new", warranty="Synthetic warranty", payment="Cash",
                     limitations="Synthetic comparison")
        with Session(admission) as owner, owner.begin():
            fixtures.lock_project(owner, org_id=org.id, project_id=project.id)
            owner.add(fixtures.NccqAdmission(organization_id=org.id, project_id=project.id, id=uuid4(), kind="TARGET_B2",
                epoch=1, cutover_receipt_id=cohort["cutover"], terms_version=1, comparison_terms=terms,
                terms_sha256=fixtures.canonical_digest(terms), admitted_by_user_id=actor.id,
                created_at=datetime.now(timezone.utc)))
        source, revision = a3._local(cohort)
        selected = {line.line_id: a3._selection(cohort, line.line_id, source.source_id, revision)
                    for line in a3._prepare(cohort).line_versions}
        prepared = a3._prepare(cohort)
        command = a3.commands.ConfirmPriceWork(**a3._token(cohort), contract_version="price-work-confirmation-v2",
            expected_predecessor_id=None, expected_workbench_confirmation_id=prepared.workbench_confirmation_id,
            lines=[dict(line_id=line.line_id, row_version=line.row_version, official_p="100", currency_id=currency.id,
                        selection_ids=[selected[line.line_id]], attestation="Confirm exact synthetic evidence")
                   for line in prepared.line_versions])
        handoff = {"version": 1, "lines": [dict(line_id=line.line_id, outcome="NEW",
                                                review_note="Reviewed new synthetic asset")
                                            for line in prepared.line_versions]}
        confirm_price_work_with_reuse(open_app, request, project.id, command, handoff, files)
        group_id = UUID(case["group_id"])
        partition = SetPartition(**b1._prepare(cohort)["token"], contract_version=CONTRACT, command_id=uuid4(),
            confirm=True, operation="set_partition", groups=[dict(group_id=group_id, group_name="Synthetic trio",
                line_ids=list(selected), new_supplier_ids=[UUID(slot["supplier_id"]) for slot in slots])])
        with monkeypatch.context() as seed:
            slot_ids = iter(UUID(slot["slot_id"]) for slot in slots)
            seed.setattr(supplier_group_authority, "uuid4", lambda: next(slot_ids))
            b1._execute(cohort, partition)
        projection = nccq_commands.prepare_nccq(open_app, request, project.id, target["session"].id, files)
        group = projection["groups"][0]
        edits = [dict(action="set", amount_vnd="109", group_id=group["id"], line_id=line["id"],
                      slot_id=cell["slot_id"], expected_cell_sha256=cell["sha256"])
                 for line in group["lines"] for cell in line["cells"]]
        nccq_commands.execute_nccq_proposal(open_app, request, project.id, dict(contract_version="nccq-proposal-v1",
            operation="patch", command_id=uuid4(), token=projection["token"], group_id=group["id"], edits=edits), files)
        snapshot = prepare_quote_data_snapshot(open_app, request, project.id, target["session"].id, group_id,
                                               UUID(slots[0]["slot_id"]), files)
        return target, open_app, request, files, ProposalToken.model_validate(snapshot["preparation"])


def _v3_return(slot, lines, sent_id):
    return exchange.DecimalReturn(
        schema_version="rt-c-synthetic-return-v3", sent_receipt_id=sent_id, quotation_number=f"Q-{slot['slot_order']}",
        issued_at=datetime.now(timezone.utc), issuer_id=UUID(slot["supplier_id"]), currency="VND", terms=slot["terms"],
        lines=tuple(exchange.DecimalReturnLine(line_id=UUID(row["line_id"]), unit=line["unit"], quantity=line["quantity"],
                    unit_price_vnd=row["actual_unit_vnd"], amount_vnd=row["actual_amount_vnd"])
                    for row, line in zip(slot["lines"], lines, strict=True)),
        reported_total_vnd=slot["totals"]["actual_exact"])


@pytest.mark.parametrize("line_count", [3, 150])
def test_v3_three_slots(local_roles, tmp_path, monkeypatch, line_count):
    from tests.test_doc_q_quote_candidate import V3_FIXTURES, read_v3_manifest_bytes

    # Both cases deliberately use the same supplier UUIDs and different tenants.
    # local_roles binds each size to its own verified database before seeding.
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    raw = read_v3_manifest_bytes()
    case = next(row for row in json.loads(raw)["cases"] if row["case_id"] == f"anon-{line_count}")
    with Session(local_roles[1]) as witness:
        from app.modules.project_master_data.models import Supplier
        assert not witness.scalar(select(Supplier.id).where(
            Supplier.id.in_([UUID(slot["supplier_id"]) for slot in case["slots"]])).limit(1)), (
                "Each three-slot case needs an isolated database")
    target, open_app, request, files, token = _seed_v3(local_roles, tmp_path, case, monkeypatch)
    org, project, actor = target["org"].id, target["project"].id, target["user"].id
    registry = SyntheticTemplateRegistry()
    candidates = RetainedQuotationFiles(tmp_path / "candidates")
    returns = RetainedQuotationFiles(tmp_path / "returns")
    pilots = []
    document_ids = []
    for slot in case["slots"]:
        source = docq.SyntheticSource(raw, case["case_id"], UUID(slot["slot_id"]))
        _, _, company = source.selection()
        content = (V3_FIXTURES / company["template_file"]).read_bytes()
        version = docq.build_approved_template_version(
            organization_id=org, template_version_id=UUID(slot["template_version_id"]),
            supplier_id=UUID(slot["supplier_id"]), status="approved", company_code=company["issuer_key"],
            source_reference_sha256=docq.DOCQ_V3_SOURCE, content_sha256=company["template_sha256"],
            byte_length=len(content))
        registry.add(version, content)
        generation = docq.QuoteCandidateCommand(contract_version=docq.DOCQ_V3, command_id=uuid4(),
            workbench_session_id=token.session_id, group_id=UUID(case["group_id"]), slot_id=source.slot_id,
            template_version_id=version.template_version_id)
        if not pilots:
            wrong = UUID(case["slots"][1]["template_version_id"])
            with pytest.raises(HTTPException, match="docq_source_scope_mismatch"):
                docq.generate_quote_candidate(open_app, request, project, generation.model_copy(
                    update={"template_version_id": wrong}), files, registry, candidates, source=source)
        result = docq.generate_quote_candidate(open_app, request, project, generation, files, registry, candidates,
                                               source=source, document_ids=tuple(document_ids))
        replay = docq.generate_quote_candidate(open_app, request, project, generation, files, registry, candidates,
                                               source=source, document_ids=tuple(document_ids))
        assert replay == {**result, "replayed": True}
        exact = result["decimal_snapshot"]
        assert exact["total_vnd"] == slot["totals"]["proposal_exact"]
        assert exact["total_display"] == slot["totals"]["proposal_display"]
        ref = exchange.RevisionRef(document_id=UUID(result["document_id"]), revision_id=UUID(result["revision_id"]),
                                   sha256=result["candidate_content_sha256"])
        document_ids.append(ref.document_id)
        pilots.append(exchange.SyntheticPilot(
            organization_id=org, project_id=project, actor_user_id=actor, workbench_session_id=token.session_id,
            group_id=generation.group_id, slot_id=source.slot_id, supplier_id=version.supplier_id,
            template_version_id=version.template_version_id, generation_command_id=generation.command_id,
            candidate=ref, source=source))
    print(f"V3 generation PASS: {line_count} lines, 3 candidates", flush=True)
    _exercise_v3(tmp_path, monkeypatch, local_roles, case, pilots, document_ids, token, target, open_app, request,
                 files, candidates, returns, registry)


def _exercise_v3(tmp_path, monkeypatch, roles, case, pilots, document_ids, token, target, open_app, request,
                 files, candidates, returns, registry):
    from tests.rt_c_browser_harness import run_browser

    first = pilots[0]
    count = len(case["lines"])
    stores = dict(source_storage=files, candidate_store=candidates, return_store=returns, template_registry=registry)
    accept = exchange.AcceptDocumentRevision(action="AcceptDocumentRevision", command_id=uuid4(),
                                             token=token, candidate=first.candidate, acknowledged=True)

    def invoke():
        return exchange.run_synthetic_exchange(open_app, request, first, accept, document_ids=tuple(document_ids),
                                               **stores)

    def group():
        return recovery.read_synthetic_group(open_app, request, pilots, document_ids=tuple(document_ids), **stores)

    def retain(pilot, sent_id):
        slot = next(item for item in case["slots"] if item["slot_id"] == str(pilot.slot_id))
        return _retain_return(open_app, target, returns, _v3_return(slot, case["lines"], sent_id))

    assert group().actual_coverage == 0
    for key in ("organization_id", "actor_user_id", "project_id", "supplier_id"):
        with pytest.raises(HTTPException):
            exchange.run_synthetic_exchange(open_app, request, first.model_copy(update={key: uuid4()}),
                                            accept, document_ids=tuple(document_ids), **stores)
    with pytest.raises(HTTPException, match="nccq_proposal_token_changed"):
        stale = token.model_copy(update={"project_row_version": token.project_row_version + 1})
        exchange.run_synthetic_exchange(open_app, request, first, accept.model_copy(update={"token": stale}),
                                        document_ids=tuple(document_ids), **stores)
    approved = registry.records[first.template_version_id]
    registry.records[first.template_version_id] = replace(approved, status="revoked")
    with pytest.raises(HTTPException, match="docq_template_not_approved"):
        invoke()
    assert group().slots[first.slot_id].next_action == "REVIEW_CANDIDATE_CUSTODY"
    registry.records[first.template_version_id] = approved
    with Session(roles[0]) as db, db.begin():
        role = db.get(Role, target["role"].id)
        permissions = role.permissions
        role.permissions = [key for key in permissions if key != exchange.PERMISSIONS[accept.action]]
    with pytest.raises(HTTPException, match="cutover_permission_required"):
        invoke()
    with Session(roles[0]) as db, db.begin():
        db.get(Role, target["role"].id).permissions = permissions
    _check_audit_rollback(roles[1], open_app, request, first, accept, invoke)

    def revoke_before_commit(_conn, _cursor, statement, *args):
        if statement.lstrip().startswith("INSERT INTO audit_events"):
            registry.records[first.template_version_id] = replace(approved, status="revoked")

    event.listen(roles[1], "after_cursor_execute", revoke_before_commit)
    try:
        with pytest.raises(HTTPException, match="docq_template_not_approved"):
            invoke()
    finally:
        event.remove(roles[1], "after_cursor_execute", revoke_before_commit)
        registry.records[first.template_version_id] = approved
    with pytest.raises(HTTPException, match="rt_c_receipt_not_found"):
        recovery.read_synthetic_receipt(open_app, request, first, accept.command_id)
    with pytest.raises(HTTPException, match="rt_c_group_scope"):
        recovery.read_synthetic_group(open_app, request, [first, first, pilots[2]],
                                      document_ids=tuple(document_ids), **stores)
    assert group().actual_coverage == 0
    proof = run_browser(tmp_path, request, first, token, count, open_app, files, candidates, returns,
                        retain, monkeypatch, pilots=pilots, document_ids=document_ids, template_registry=registry)
    coverage = group()
    assert coverage.complete and coverage.actual_coverage == case["expected_coverage"]
    with open_app() as witness:
        for pilot, slot, browser in zip(pilots, case["slots"], proof["confirmed_receipts"], strict=True):
            chain = exchange._journal(witness, pilot)
            assert len(chain) == 4 and chain[-1]["receipt_sha256"] == browser["receipt_sha256"]
            for ref, store in ((pilot.candidate, candidates),
                               (exchange.RevisionRef.model_validate(chain[-1]["returned"]["revision"]), returns)):
                head = witness.scalar(select(DocumentRevisionCurrentHead).where(
                    DocumentRevisionCurrentHead.document_id == ref.document_id))
                assert head.current_revision_id == ref.revision_id
                from app.modules.document_workspace.models import StorageObjectBinding
                binding = witness.scalar(select(StorageObjectBinding).where(
                    StorageObjectBinding.document_revision_id == ref.revision_id))
                with store.open_stream(binding.object_key) as stream:
                    assert hashlib.sha256(stream.read()).hexdigest() == binding.content_sha256 == ref.sha256
            candidate = chain[0]["basis"]["candidate"]
            audit = witness.get(AuditEvent, UUID(candidate["docq_receipt_id"]))
            assert audit.payload["decimal_snapshot"] == candidate["decimal_snapshot"]
            actual = chain[-1]["returned"]
            assert not actual["holds"] and actual["calculation"]["total_vnd"] == slot["totals"]["actual_exact"]
            assert [line["unit_vnd"] for line in actual["calculation"]["lines"]] == [
                line["actual_unit_vnd"] for line in slot["lines"]]
            assert [line["unit_vnd"] for line in candidate["decimal_snapshot"]["lines"]] == [
                line["proposal_unit_vnd"] for line in slot["lines"]]
        print(f"Committed witness: {coverage.actual_coverage}/{coverage.expected_coverage}, "
              "3 DOCQ receipts, 12 exchange receipts, exact proposal and actual", flush=True)
    last = pilots[-1]
    with open_app() as db:
        admitted = exchange._journal(db, last)[2]
    original = exchange.RevisionRef.model_validate(admitted["returned"]["revision"])
    replacement = exchange.DecimalReturn.model_validate(admitted["returned"]["quotation"]).model_copy(
        update={"quotation_number": "Replacement synthetic revision"})
    _retain_return(open_app, target, returns, replacement, document_id=original.document_id)
    held = group()
    assert not held.complete and held.actual_coverage == 2 * count
    assert held.slots[last.slot_id].next_action == "REVIEW_RETURN_CUSTODY"
    print(f"Revision hold: {held.actual_coverage}/{held.expected_coverage}", flush=True)
    with Session(roles[0]) as db, db.begin():
        db.get(Role, target["role"].id).permissions = []
    with pytest.raises(HTTPException, match="cutover_permission_required"):
        group()
