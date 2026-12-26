"""B07 runs only against explicitly provisioned, isolated RT-C databases."""
from contextlib import contextmanager
import os
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event, select, text
from sqlalchemy.exc import OperationalError
from app.modules.document_workspace.models import DocumentRevisionCurrentHead
from sqlalchemy.orm import Session

from app.modules.project_master_data.application import b07_commands as commands
from app.modules.project_master_data.application import rt_c_exchange as exchange
from app.modules.project_master_data.application import rt_c_recovery as recovery
from app.modules.project_master_data.application.b07_prices import confirmed_price_vnd
from app.modules.project_master_data.application.b07_references import list_supplier_price_references
from app.modules.project_master_data.b07_models import ReferenceItem, ReferenceSet
from app.modules.project_master_data.b07_schemas import ConfirmSupplierPrices
from app.modules.project_master_data.models import Project, Role, UserRole
from tests import test_rt_c_exchange_postgresql as rtc
from tests.b07_fixtures import b07_roles, prepare_v1, prepare_v3


def grant(engine, pilot, remove=None):
    with Session(engine) as db, db.begin():
        role = db.scalars(select(Role).join(UserRole, UserRole.role_id == Role.id)
                          .where(UserRole.user_id == pilot.actor_user_id)).one()
        role.permissions = sorted((set(role.permissions) | {"knowledge:update", "knowledge:read",
                                   recovery.WITHDRAW_PERMISSION}) - {remove})


def fail_write(engine, table, invoke):
    def abort(conn, cursor, statement, params, context, many):
        if statement.lower().startswith("insert into " + table):
            raise RuntimeError("injected rollback")
    event.listen(engine, "after_cursor_execute", abort)
    try:
        with pytest.raises(RuntimeError, match="injected rollback"):
            invoke()
    finally:
        event.remove(engine, "after_cursor_execute", abort)


def probe_interleaving(roles, open_app, pilot, command, save):
    """While the first save is uncommitted, run competing statements on fresh connections."""
    reached = []

    def at_items(conn, cursor, statement, params, context, many):
        if reached or not statement.lower().startswith("insert into b07_reference_item"):
            return
        reached.append(True)
        with open_app() as observer:
            assert len(exchange._journal(observer, pilot)) == 3
            assert observer.scalar(select(ReferenceSet.id).filter_by(project_id=pilot.project_id)) is None
        with pytest.raises(HTTPException, match="write_conflict"):
            save(command.model_copy(update={"command_id": uuid4()}))
        for query in (
            select(DocumentRevisionCurrentHead).filter_by(current_revision_id=command.expected_return_revision_id),
            select(Role).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == pilot.actor_user_id),
        ):
            with Session(roles[0]) as writer, pytest.raises(OperationalError) as blocked:
                writer.execute(query.with_for_update(nowait=True))
            assert blocked.value.orig.sqlstate == "55P03"
        raise RuntimeError("late failure")

    event.listen(roles[1], "after_cursor_execute", at_items)
    try:
        with pytest.raises(RuntimeError, match="late failure"):
            save()
    finally:
        event.remove(roles[1], "after_cursor_execute", at_items)
    assert reached
    with open_app() as observer:
        assert len(exchange._journal(observer, pilot)) == 3
        assert not observer.scalar(select(ReferenceItem.line_id).filter_by(project_id=pilot.project_id))


@pytest.mark.parametrize("line_count", [3, 150])
@pytest.mark.parametrize("version", [1, 3])
def test_b07(tmp_path, monkeypatch, line_count, version):
    if not os.environ.get("VALORA_RT_C_LOCAL_BINDINGS"):
        pytest.skip("Requires isolated local B07 schema and app ACL")

    def exercise(pilots, token, target, open_app, request, files, candidates, returns, ids, registry, case, snapshot):
        grant(roles[0], pilots[0])
        with Session(roles[0]) as fixture, fixture.begin():
            destination = Project(organization_id=pilots[0].organization_id,
                                  customer_id=target["project"].customer_id,
                                  created_by=pilots[0].actor_user_id, name="B07 destination",
                                  code=f"B07-{uuid4().hex[:12]}", status="draft")
            fixture.add(destination)
            fixture.flush()
            destination_id = destination.id
        stores = dict(source_storage=files, candidate_store=candidates, return_store=returns, template_registry=registry)
        scenarios = []
        for index, pilot in enumerate(pilots):
            def invoke(cmd, returned=None):
                return exchange.run_synthetic_exchange(open_app, request, pilot, cmd, retained_return=returned,
                                                       document_ids=tuple(ids), **stores)
            accepted = invoke(exchange.AcceptDocumentRevision(action="AcceptDocumentRevision", command_id=uuid4(),
                              token=token, candidate=pilot.candidate, acknowledged=True))
            sent = invoke(exchange.RecordSent(action="RecordSent", command_id=uuid4(), token=token,
                          accepted_receipt_id=accepted.receipt_id, acknowledged=True))
            quotation = (rtc._v3_return(case["slots"][index], case["lines"], sent.receipt_id) if case else
                         rtc._quotation(pilot, sent.receipt_id, snapshot))
            ref = rtc._retain_return(open_app, target, returns, quotation)
            if case:
                ids.append(ref.document_id)
            admitted = invoke(exchange.AdmitActual(action="AdmitActual", command_id=uuid4(), token=token,
                              sent_receipt_id=sent.receipt_id, returned=ref), ref)
            with open_app() as db:
                candidate = exchange._journal(db, pilot)[2]["basis"]["candidate"]
            prices = {str(row.line_id): str(confirmed_price_vnd(row.unit_price_vnd)) for row in quotation.lines}
            cmd = ConfirmSupplierPrices(command_id=uuid4(), token=token, group_id=pilot.group_id, slot_id=pilot.slot_id,
                    admitted_receipt_id=admitted.receipt_id, expected_sent_snapshot_sha256=candidate["snapshot_sha256"],
                    expected_return_revision_id=ref.revision_id, acknowledged=True,
                    expected_grid_sha256=commands.grid_digest(pilot, ref.revision_id, prices),
                    edits=[dict(line_id=k, unit_price_vnd=v) for k, v in prices.items()])
            scenarios.append((pilot, cmd, prices, commands.sent_prices(candidate, snapshot)))
        stores["document_ids"] = tuple(ids)
        for index, (pilot, cmd, prices, sent) in enumerate(scenarios):
            def save(c=None):
                c = c or cmd
                return commands.confirm_supplier_prices(open_app, request, pilot, c, **stores)

            def read():
                return list_supplier_price_references(open_app, request, pilot, destination_id, **stores)

            assert not read()
            if index == 0:
                grant(roles[0], pilot, "knowledge:read")
                with pytest.raises(HTTPException, match="cutover_permission_required"):
                    read()
                grant(roles[0], pilot)
                with pytest.raises(HTTPException, match="cutover_project_unavailable"):
                    list_supplier_price_references(open_app, request, pilot, uuid4(), **stores)
                with pytest.raises(HTTPException):
                    save(cmd.model_copy(update={"slot_id": uuid4()}))
                with pytest.raises(HTTPException):
                    save(cmd.model_copy(update={"edits": cmd.edits + cmd.edits[:1]}))
                grant(roles[0], pilot, "knowledge:update")
                with pytest.raises(HTTPException, match="cutover_permission_required"):
                    save()
                grant(roles[0], pilot)
                with open_app() as other, other.begin():
                    other.scalar(select(Project.id).where(Project.id == pilot.project_id).with_for_update())
                    with pytest.raises(HTTPException, match="write_conflict"):
                        save()
                with Session(roles[0]) as writer, writer.begin():
                    assert writer.scalar(select(DocumentRevisionCurrentHead).filter_by(
                        current_revision_id=cmd.expected_return_revision_id).with_for_update())
                    with pytest.raises(HTTPException, match="write_conflict"):
                        save()
                with pytest.raises(HTTPException, match="b07_mismatch"):
                    wrong = cmd.edits[0].model_copy(update={"unit_price_vnd": "999999999999999999"})
                    save(cmd.model_copy(update={"edits": (wrong, *cmd.edits[1:])}))
                probe_interleaving(roles, open_app, pilot, cmd, save)
                for table in ("audit_events", "b07_reference_item"):
                    fail_write(roles[1], table, save)
                    with open_app() as db:
                        assert len(exchange._journal(db, pilot)) == 3
                        assert not db.scalar(select(ReferenceSet.id).filter_by(project_id=pilot.project_id))
                        assert not db.scalar(select(ReferenceItem.line_id).filter_by(project_id=pilot.project_id))
            if os.environ.get("B07_BROWSER") == "1":
                from tests.b07_browser_harness import run_confirmation
                cmd = run_confirmation(tmp_path, monkeypatch, request, pilot, cmd, sent, prices, open_app, stores, destination_id)
            else:
                assert save()["status"] == "CONFIRMED"
            assert save()["status"] == "REPLAYED"
            assert save(cmd.model_copy(update={"command_id": uuid4()}))["status"] == "ALREADY_CONFIRMED"
            with pytest.raises(HTTPException, match="b07_conflict"):
                save(cmd.model_copy(update={"expected_grid_sha256": "0" * 64}))
            observed = read()
            assert {row["line_id"]: row["unit_price_vnd"] for row in observed} == prices
            with open_app() as db:
                assert len(db.scalars(select(ReferenceItem).filter_by(project_id=pilot.project_id)).all()) == (index+1)*line_count
            print(f"B07 V{version} {line_count} slot {index+1}: rollback/replay and {len(observed)} prices", flush=True)
        if case:
            group = recovery.read_synthetic_group(open_app, request, pilots, **stores)
            assert group.complete and group.actual_coverage == 3 * line_count
        with open_app() as db:
            confirmed = exchange._journal(db, pilot)[3]
        recovery.withdraw_synthetic_actual(open_app, request, pilot, recovery.WithdrawActual(command_id=uuid4(),
                                            acknowledged=True, confirmed_receipt_id=confirmed["receipt_id"]))
        assert not read()
        assert save()["withdrawn"]
        with pytest.raises(HTTPException, match="b07_withdrawn"):
            save(cmd.model_copy(update={"command_id": uuid4()}))

    with contextmanager(b07_roles)(line_count) as roles:
        with roles[1].connect() as conn:
            if not conn.scalar(text("SELECT to_regclass('b07_reference_item')")):
                pytest.skip("B07 migration not provisioned")
        (prepare_v3 if version == 3 else prepare_v1)(roles, tmp_path, monkeypatch, line_count, exercise)
