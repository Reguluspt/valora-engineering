"""B07 runs only against explicitly provisioned, isolated RT-C databases."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import uuid4

from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationStep
from alembic.script import ScriptDirectory
import pytest
from fastapi import HTTPException
from sqlalchemy import event, inspect, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from app.modules.document_workspace.models import DocumentRevisionCurrentHead
from sqlalchemy.orm import Session

from app.modules.project_master_data.application import b07_commands as commands
from app.modules.project_master_data.application import rt_c_exchange as exchange
from app.modules.project_master_data.application import rt_c_recovery as recovery
from app.modules.project_master_data.application.b07_prices import confirmed_price_vnd
from app.modules.project_master_data.application.b07_references import ReferenceTarget, list_supplier_price_references
from app.modules.project_master_data.application.b07_report import ReportBinding, read_report_reference
from app.modules.project_master_data.application.case_cutover_authority import CutoverError, read_session
from app.modules.project_master_data.nccq_history_models import NccqHistoricalResult
from app.modules.project_master_data.b07_models import ReferenceItem, ReferenceSet
from app.modules.project_master_data.b07_schemas import ConfirmSupplierPrices
from app.modules.project_master_data.models import Project, Role, UserRole
from tests import test_rt_c_exchange_postgresql as rtc
from tests.b07_fixtures import b07_roles, prepare_v1, prepare_v3


def check_report(open_app, request, pilot, destination, storage):
    from app.modules.excel_import.models import DossierExtractedRow, DossierExtractedTable, DossierSourceFile
    from app.modules.project_master_data.models import ProjectAssetLine, Supplier, Unit

    with open_app() as db:
        result = db.scalars(select(NccqHistoricalResult).filter_by(organization_id=pilot.organization_id)).one()
        source = db.get(DossierSourceFile, result.report_source_id)
        row = db.get(DossierExtractedRow, result.final_result_row_id)
        table = db.get(DossierExtractedTable, row.extracted_table_id)
        issuer = db.scalars(select(Supplier).filter_by(organization_id=pilot.organization_id,
                            legal_name="Synthetic historical issuer 1")).one()
        line = db.get(ProjectAssetLine, result.origin_line_id)
        binding = ReportBinding(source.id, source.checksum_sha256, table.table_index, row.row_index,
                                row.content_fingerprint_sha256, line.id, issuer.id, issuer.legal_name,
                                db.get(Unit, line.unit_id).display_name)
        args = dict(storage=storage, bundle_id=result.bundle_id, snapshot_id=table.extraction_snapshot_id,
                    row_id=row.id)

    def read(value):
        return read_report_reference(open_app, request, destination, result.project_id, binding=value, **args)

    verified = read(binding)
    assert verified["unit_price_vnd"] == "15500" and verified["supplier_id"] == str(issuer.id)
    assert verified["line_id"] == str(line.id) and verified["source_sha256"] == source.checksum_sha256
    for bad in (replace(binding, column_heading="Đơn giá thẩm định"), replace(binding, line_id=uuid4()),
                replace(binding, row_fingerprint="0" * 64)):
        with pytest.raises(HTTPException):
            read(bad)
    print("B07 old DOCX aligned supplier read PASS", flush=True)


def check_acl(open_app):
    for table in ("b07_reference_set", "b07_reference_item"):
        for query in (f"UPDATE {table} SET project_id=project_id WHERE FALSE", f"DELETE FROM {table} WHERE FALSE"):
            with open_app() as db, pytest.raises(ProgrammingError) as denied:
                db.execute(text(query))
            assert denied.value.orig.sqlstate == "42501"


def threshold_return(quotation, case):
    prices = {str(row.line_id): row.unit_price_vnd for row in quotation.lines}
    prices.update(zip(list(prices)[:3], ("15500.4", "15500.5", "15500.6"), strict=True))
    actual = exchange.decimal_quote(case["lines"], prices)
    lines = tuple(row.model_copy(update={"unit_price_vnd": value["unit_vnd"], "amount_vnd": value["amount_vnd"]})
                  for row, value in zip(quotation.lines, actual["lines"], strict=True))
    return quotation.model_copy(update={"lines": lines, "reported_total_vnd": actual["total_vnd"]})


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


def _migration_step(db, *, down):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    scripts = ScriptDirectory.from_config(config)
    revision = scripts.get_revision("b2252c0f0002")
    assert revision.down_revision == "b2252c0f0001"
    step = MigrationStep.downgrade_from_script if down else MigrationStep.upgrade_from_script
    with EnvironmentContext(config, scripts, fn=lambda *_: [step(scripts.revision_map, revision)]) as env:
        env.configure(connection=db)
        env.run_migrations()


def _check_migration(owner, line_count, *, after_write):
    # Only the guarded disposable migrator connection can enter this rollback-only proof.
    with owner.connect() as db:
        version = text("SELECT version_num FROM public.alembic_version")
        counts = text("SELECT (SELECT count(*) FROM public.b07_reference_set), "
                      "(SELECT count(*) FROM public.b07_reference_item)")
        before = db.execute(counts).one()
        if after_write:
            assert min(before) > 0
        if any(before):
            with pytest.raises(RuntimeError, match="B07 retains history"):
                _migration_step(db, down=True)
            assert db.execute(counts).one() == before
            assert db.scalar(version) == "b2252c0f0002"
            print("B07 populated downgrade refused, history retained", flush=True)
            return

        with pytest.raises(RuntimeError, match="Unexpected B07 grants"):
            _migration_step(db, down=True)
        assert line_count in (3, 150)
        db.exec_driver_sql("REVOKE SELECT, INSERT ON public.b07_reference_set, "
                           f"public.b07_reference_item FROM b07_{line_count}_app")
        with db.begin_nested() as drift:
            db.exec_driver_sql("ALTER TABLE public.b07_reference_item ADD COLUMN unexpected text")
            with pytest.raises(RuntimeError, match="Unexpected B07 catalog"):
                _migration_step(db, down=True)
            drift.rollback()
        _migration_step(db, down=True)
        assert db.scalar(version) == "b2252c0f0001"
        for model in (ReferenceSet, ReferenceItem):
            assert not inspect(db).has_table(model.__tablename__, schema="public")
        _migration_step(db, down=False)
        assert db.scalar(version) == "b2252c0f0002"
        assert db.execute(counts).one() == before
        for model in (ReferenceSet, ReferenceItem):
            name = model.__tablename__
            columns = inspect(db).get_columns(name, schema="public")
            assert {c["name"]: c["nullable"] for c in columns} == {
                c.name: c.nullable for c in model.__table__.columns
            }
            assert inspect(db).get_pk_constraint(name)["constrained_columns"] == [
                c.name for c in model.__table__.primary_key
            ]
        print("B07 ACL and drift refusal, empty downgrade and upgrade PASS", flush=True)


@pytest.mark.parametrize("line_count", [3, 150])
@pytest.mark.parametrize("version", [1, 3])
def test_b07(tmp_path, monkeypatch, line_count, version):
    assert "VALORA_B07_CI_BINDINGS" in os.environ or "VALORA_B07_LOCAL_BINDINGS" in os.environ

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
        check_acl(open_app)
        if not case:
            check_report(open_app, request, pilots[0], destination_id, files)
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
            if case:
                quotation = threshold_return(quotation, case)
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
        observed_sets = set()
        for index, (pilot, cmd, prices, sent) in enumerate(scenarios):
            def save(c=None):
                c = c or cmd
                return commands.confirm_supplier_prices(open_app, request, pilot, c, **stores)

            def read(match=None):
                return list_supplier_price_references(open_app, request, pilot, destination_id, target=match, **stores)

            assert not read()
            if case:
                assert list(prices.values())[:3] == ["15500", "15501", "15501"]
            if index == 0:
                with pytest.raises(HTTPException) as denied:
                    commands.confirm_supplier_prices(open_app, request, pilot.model_copy(
                        update={"organization_id": uuid4()}), cmd, **stores)
                assert denied.value.status_code == 403
                with pytest.raises(CutoverError) as scope:
                    list_supplier_price_references(open_app, request, pilot.model_copy(
                        update={"organization_id": uuid4()}), destination_id, **stores)
                assert scope.value.status_code == 404
                grant(roles[0], pilot, "knowledge:read")
                if not case and line_count == 3:
                    with pytest.raises(HTTPException, match="cutover_permission_required"):
                        check_report(open_app, request, pilot, destination_id, files)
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
            from tests.b07_browser_harness import run_confirmation
            cmd = run_confirmation(tmp_path, monkeypatch, request, pilot, cmd, sent, prices, open_app, stores, destination_id)
            assert save()["status"] == "REPLAYED"
            assert save(cmd.model_copy(update={"command_id": uuid4()}))["status"] == "ALREADY_CONFIRMED"
            with pytest.raises(HTTPException, match="b07_conflict"):
                save(cmd.model_copy(update={"expected_grid_sha256": "0" * 64}))
            observed = read()
            assert {row["line_id"]: row["unit_price_vnd"] for row in observed} == prices
            assert {row["supplier_id"] for row in observed} == {str(pilot.supplier_id)}
            reference, = {row["reference_id"] for row in observed}
            assert reference not in observed_sets
            observed_sets.add(reference)
            with open_app() as db:
                assert len(db.scalars(select(ReferenceItem).filter_by(project_id=pilot.project_id)).all()) == (index+1)*line_count
            if line_count == 3:
                with open_app() as db:
                    set_id = db.scalars(select(ReferenceSet.id).filter_by(slot_id=pilot.slot_id,
                                                                         project_id=pilot.project_id)).one()
                    items = db.scalars(select(ReferenceItem).filter_by(set_id=set_id)).all()
                item = next((row for row in items if row.canonical_asset_id), items[0])
                match = ReferenceTarget(destination_id, pilot.supplier_id, item.canonical_asset_id, item.variant_id,
                                        item.technical_spec_version_id, item.unit, item.currency, item.terms_sha256)
                if case:
                    assert item.canonical_asset_id is None and not read(match)
                else:
                    assert item.canonical_asset_id and {r["line_id"] for r in read(match)} == {str(item.line_id)}
                assert not read(replace(match, supplier_id=uuid4()))
                assert not read(replace(match, terms_sha256="0" * 64))
                for permission in (["knowledge:update"] if case else ["knowledge:update", "knowledge:read"]):
                    grant(roles[0], pilot, permission)
                    with pytest.raises(HTTPException, match="cutover_permission_required"):
                        save()
                    grant(roles[0], pilot)
            print(f"B07 V{version} {line_count} slot {index+1}: rollback/replay and {len(observed)} prices", flush=True)
        if case:
            group = recovery.read_synthetic_group(open_app, request, pilots, **stores)
            assert group.complete and group.actual_coverage == 3 * line_count
        if case and line_count == 3:
            # Commit a replacement in a second session. A historical receipt remains valid,
            # but a distinct command against that same old admission must now fail.
            with open_app() as db:
                admission = exchange._journal(db, pilot)[2]
            old = recovery._return_ref(admission)
            replacement = exchange.DecimalReturn.model_validate(admission["returned"]["quotation"]).model_copy(
                update={"quotation_number": "Superseding supplier revision"})
            rtc._retain_return(open_app, target, returns, replacement, document_id=old.document_id)
            assert not read()
            assert save()["status"] == "REPLAYED"
            with pytest.raises(HTTPException, match="rt_c_current_revision_required"):
                save(cmd.model_copy(update={"command_id": uuid4()}))
            assert recovery.read_synthetic_group(open_app, request, pilots, **stores).actual_coverage == 6
        if line_count == 3:
            original = save()
            # A different session commits a new project version after the lost ACK.
            with Session(roles[0]) as writer, writer.begin():
                project = writer.get(Project, pilot.project_id)
                project.row_version += 1
            assert save() == original and not original["withdrawn"]
            with pytest.raises(HTTPException, match="nccq_proposal_token_changed"):
                save(cmd.model_copy(update={"command_id": uuid4()}))
        with open_app() as db:
            confirmed = exchange._journal(db, pilot)[3]
        recovery.withdraw_synthetic_actual(open_app, request, pilot, recovery.WithdrawActual(command_id=uuid4(),
                                            acknowledged=True, confirmed_receipt_id=confirmed["receipt_id"]))
        assert not read()
        assert save()["withdrawn"]
        with pytest.raises(HTTPException, match="nccq_proposal_token_changed" if line_count == 3 else "b07_withdrawn"):
            save(cmd.model_copy(update={"command_id": uuid4()}))
        if line_count == 3:
            with Session(roles[0]) as writer, writer.begin():
                read_session(writer, request).access_expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            with pytest.raises(CutoverError) as expired:
                save()
            assert expired.value.status_code == 401
            print("B07 replay after token change and expired-session denial PASS", flush=True)

    with contextmanager(b07_roles)(line_count) as roles:
        with roles[1].connect() as conn:
            assert conn.scalar(text("SELECT to_regclass('b07_reference_item')"))
        _check_migration(roles[0], line_count, after_write=False)
        (prepare_v3 if version == 3 else prepare_v1)(roles, tmp_path, monkeypatch, line_count, exercise)
        _check_migration(roles[0], line_count, after_write=True)
