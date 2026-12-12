"""Actual migrated Price Work owners and independent committed-state outcomes."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from http.cookies import SimpleCookie
from threading import Event
from types import SimpleNamespace
from uuid import UUID, uuid4
from unittest.mock import patch

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.auth import get_cookie_keys, logout, refresh
from app.api.workbench import close_session
from app.db.mixins import utc_now
from app.main import app
from app.modules.project_master_data.application import price_work_commands as commands
from app.modules.project_master_data.application import price_work_history as history
from app.modules.project_master_data.application import price_work_recovery as recovery
from app.modules.project_master_data.application import price_work_transactions as transactions
from app.modules.project_master_data.application.price_work_authority import valid_price_work_receipt
from app.modules.project_master_data.models import (
    AuditEvent, Currency, InlineEditDraft, OrganizationProfile, Project, ProjectAssetLine, ReferenceStatus, Role,
    Unit, User, UserRole, UserSession, WorkbenchSession,
)
from app.modules.project_master_data.asset_review_line_schemas import DecideAssetLineReviewV2, ValidateAssetLineV2
from app.modules.project_master_data.asset_workbench_schemas import ConfirmAssetWorkbenchV2
from app.modules.project_master_data.price_work_models import PriceWorkBusinessCommandReceipt
from app.modules.project_master_data.price_work_schemas import (
    ApplyWorkingValue, OwnerHistoryRequest, PriceWorkAuthorityToken, SaveWorkingDraft,
)
from tests import g2_asset_review_helpers as helper
from tests import test_g2_asset_workbench as a8
from tests import test_rt_a2_cutover_postgresql as a2
from tests import test_rt_a3_owner_recovery_postgresql as stage_o
from tests.test_rt_a2_cutover_postgresql import roles as _roles

roles = _roles


@pytest.mark.parametrize("write_zone,read_zone", [("UTC", "Asia/Bangkok"), ("Asia/Bangkok", "UTC")])
def test_b1_price_work_receipt_round_trips_across_timezones(admitted_pair, write_zone, read_zone):
    case, _ = admitted_pair
    zone = write_zone

    def configure(connection, *_):
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('TimeZone', %s, false)", (zone,))
        connection.commit()

    engine = case["app"]
    engine.dispose()
    event.listen(engine, "checkout", configure)
    try:
        with engine.connect() as writer:
            assert writer.exec_driver_sql("SHOW TimeZone").scalar_one() == write_zone
        command, revision = _local(case)
        assert _prepare(case).status != "BLOCKED"
        query = OwnerHistoryRequest(namespace="price-work", command_id=command.command_id, expected_epoch=1,
                                    contract_version=command.contract_version)
        recorded = history.read_command_history(case["request"], case["project_id"], query)["result"]
        assert recorded["result_id"] == revision and recorded["committed_at"].endswith("+00:00")
        before = _case_lineage_and_receipts(case)
        assert _receipt_count(case, command) == 1
        zone = read_zone
        engine.dispose()
        with engine.connect() as reader:
            assert reader.exec_driver_sql("SHOW TimeZone").scalar_one() == read_zone
        assert history.read_command_history(case["request"], case["project_id"], query)["result"] == recorded
        assert commands.register_price_work_source(case["request"], case["project_id"], command) == recorded | {"replayed": True}
        assert _case_lineage_and_receipts(case) == before
        assert _receipt_count(case, command) == 1
        with Session(engine) as witness:
            row = witness.get(PriceWorkBusinessCommandReceipt, UUID(recorded["receipt_id"]))
            audit = witness.get(AuditEvent, row.audit_id)
            properties = {column.name: getattr(row, column.name) for column in row.__table__.columns}
            assert valid_price_work_receipt(row, audit)
            for bad_timestamp in (row.created_at.replace(tzinfo=None), row.created_at.isoformat(), None):
                assert not valid_price_work_receipt(SimpleNamespace(**(properties | {"created_at": bad_timestamp})), audit)
        with case["migrator"].begin() as witness:
            witness.execute(text("UPDATE public.price_work_business_command_receipts "
                                 "SET created_at=created_at + interval '1 second' WHERE id=:receipt"),
                            {"receipt": recorded["receipt_id"]})
        with pytest.raises(HTTPException) as fault:
            history.read_command_history(case["request"], case["project_id"], query)
        assert fault.value.detail == {"error_code": "price_work_receipt_integrity"}
    finally:
        event.remove(engine, "checkout", configure)
        engine.dispose()


def _case_lineage_and_receipts(case):
    tables = ("preliminary_result_artifacts", "project_asset_review_seals", "price_work_business_command_receipts",
              "project_price_work_source_revisions", "asset_workbench_command_receipts")
    params = {"org": case["organization_id"], "project": case["project_id"]}
    with a2._committed_witness(case) as witness:
        historics = {table: witness.execute(text(f"SELECT * FROM public.{table} "
            "WHERE organization_id=:org AND project_id=:project ORDER BY id"), params).all() for table in tables}
        historics["audit_events"] = witness.execute(text("SELECT * FROM public.audit_events "
            "WHERE organization_id=:org AND entity_id=:project ORDER BY id"), params).all()
    return historics


def _vnd_currency_id(db):
    lookup = select(Currency).where(Currency.code == "VND")
    currency = db.scalar(lookup)
    if currency is None:
        db.execute(
            insert(Currency).values(
                code="VND", display_name="Vietnamese dong", decimal_places=0, status=ReferenceStatus.ACTIVE,
            ).on_conflict_do_nothing(index_elements=[Currency.code])
        )
        currency = db.scalars(lookup).one()
    assert currency.status == ReferenceStatus.ACTIVE and currency.decimal_places == 0 and currency.display_name.strip(), (
        "Existing VND must be active with a display name and zero decimal places"
    )
    return currency.id


def _seed_prices(case):
    with Session(case["migrator"], expire_on_commit=False) as db:
        currency_id = _vnd_currency_id(db)
        db.commit()  # The V1 API uses a separate owner connection.
        project = db.get(Project, case["project_id"])
        lines = db.scalars(select(ProjectAssetLine).where(ProjectAssetLine.project_id == project.id)
                           .order_by(ProjectAssetLine.id)).all()
        with TestClient(app) as client:
            client.cookies.set(get_cookie_keys()[0], case["cookie"])
            for line in lines:
                response = client.patch(f"/api/v1/projects/{project.id}/asset-lines/{line.id}",
                    headers={"Origin": "http://localhost:5173", "X-CSRF-Token": case["csrf"]},
                    json={"row_version": line.row_version, "appraised_currency_id": str(currency_id)})
                assert response.status_code == 200
                assert response.json()["appraised_currency_id"] == str(currency_id)
        db.expire_all()
        entry = {"org": db.get(OrganizationProfile, case["organization_id"]), "project": project,
                 "user": db.get(User, case["actor_id"]), "session": db.get(WorkbenchSession, case["workbench_id"])}
        for line in lines:
            entry["line_id"] = line.id
            db.add(InlineEditDraft(
                session_id=entry["session"].id, target_type="ProjectAssetLine", target_id=line.id,
                field_key="appraised_unit_price", draft_value={"value": "125.00"}, base_row_version=line.row_version,
            ))
            db.commit()
            a8.commit_saved(db, entry, "appraised_unit_price", line.row_version)
            db.commit()
        unit = db.get(Unit, lines[0].unit_id)
        assert all(line.unit_id == unit.id for line in lines)
        details = {line.id: line.appraised_currency_id for line in lines}
        assert set(details.values()) == {currency_id}

    with Session(case["app"], expire_on_commit=False) as db:
        entry = {"org": db.get(OrganizationProfile, case["organization_id"]),
                 "project": db.get(Project, case["project_id"]), "user": db.get(User, case["actor_id"]),
                 "line_id": case["line_id"]}
        a8.accept_all(db, entry)
        assert a8.execute(db, entry, a8.request_for(db, entry), actor=entry["user"])["result"]["confirmation_id"]
        db.commit()
    assert a2._execute(case, a2._command(case)).outcome.epoch == 1
    return unit.code, details


@pytest.fixture
def admitted_pair(roles, monkeypatch):
    target = a2.cohort.__wrapped__(roles, monkeypatch)
    previous_seed = helper._seed

    def paired_seed(db, *, storage):
        return previous_seed(db, storage=storage, org=db.get(OrganizationProfile, target["organization_id"]))

    with patch.object(helper, "_seed", paired_seed):
        origin = a2.cohort.__wrapped__(roles, monkeypatch)
    assert origin["project_id"] != target["project_id"] and origin["organization_id"] == target["organization_id"]
    for case in (target, origin):
        case["unit"], case["currencies"] = _seed_prices(case)
    for module in (recovery, transactions, history):
        monkeypatch.setattr(module, "_open_guarded_case_session",
                            lambda: Session(target["app"], autoflush=False))
    return target, origin


def _prepare(case):
    return recovery.prepare_price_work(case["request"], case["project_id"], case["workbench_id"])


def _token(case):
    return _prepare(case).model_dump(include=PriceWorkAuthorityToken.model_fields.keys()) | {
        "confirm": True, "command_id": uuid4(),
    }


def _retained(case, amount="100.00"):
    return {
        "category": "internet_survey", "origin": "Synthetic public catalog fixture",
        "reference": "https://www.example.com/catalog/asset",
        "locator": "Item section", "effective_date": "2001-01-01", "unknown_date_reason": None,
        "captured_at": utc_now().isoformat(), "capture_method": "manual_transcription",
        "retained_text": "Synthetic retained catalog excerpt for this test asset.",
        "limitations": "Exact condition and unit in retained source", "explanation": None,
        "value": {"amount": amount, "range_upper": None, "currency": "VND",
                  "unit_basis": case["unit"], "quantity_basis": "1", "tax": "excluded",
                  "delivery": "specified in excerpt", "condition": "new", "locator": "Item section"},
    }


def _local(case, *, source_id=None, prior=None, material=None):
    command = commands.RegisterPriceWorkSource(
        **_token(case), contract_version="price-work-source-v2", operation="correct" if prior else "register",
        source_id=source_id or uuid4(), expected_predecessor_id=prior, related_observation_id=None,
        material=material or _retained(case), origin=None, provenance="MATCHED",
        correction_reason="Correct synthetic entry" if prior else None,
    )
    result = commands.register_price_work_source(case["request"], case["project_id"], command)
    return command, result["result_id"]


def _selection(case, line, stream, revision, *, operation="select", prior=None, concern=None):
    command = commands.ChangePriceWorkSelection(
        **_token(case), contract_version="price-work-selection-v2", operation=operation,
        line_id=line, source_id=stream, source_revision_id=revision, expected_predecessor_id=prior,
        resolved_concern_id=concern, rationale="Explicit synthetic operator choice", applicability_as_of=None,
        portion={"locator": "Item section", "amount": "100", "currency": "VND", "unit_basis": case["unit"],
                 "quantity_basis": "1", "limitations": "Exact retained location"} if operation == "select" else None,
    )
    return commands.change_price_work_selection(case["request"], case["project_id"], command)["result_id"]


def test_local_reuse_and_exact_working_confirmation(admitted_pair, monkeypatch):
    target, origin = admitted_pair
    origin_source, origin_revision = _local(origin)
    with a2._committed_witness(origin) as witness:
        original = witness.execute(text("""
            SELECT material_sha256, material_binding FROM public.project_price_work_source_revisions
            WHERE organization_id=:org AND project_id=:project AND id=:revision AND source_id=:source
        """), {"org": origin["organization_id"], "project": origin["project_id"],
               "revision": origin_revision, "source": origin_source.source_id}).one()

    stream = uuid4()
    command = commands.RegisterPriceWorkSource(
        **_token(target), contract_version="price-work-source-v2", operation="reuse", source_id=stream,
        expected_predecessor_id=None, related_observation_id=None, material=None, provenance="MATCHED",
        correction_reason=None, origin={"project_id": origin["project_id"], "source_id": origin_source.source_id,
                                        "revision_id": origin_revision, "material_sha256": original.material_sha256},
    )
    result = commands.register_price_work_source(target["request"], target["project_id"], command)
    revision = result["result_id"]
    with a2._committed_witness(target) as witness:
        linked = witness.execute(text("""
            SELECT origin_project_id, origin_revision_id, material_binding, material_sha256,
                   effective_date FROM public.project_price_work_source_revisions
            WHERE organization_id=:org AND project_id=:project AND id=:revision
        """), {"org": target["organization_id"], "project": target["project_id"], "revision": revision}).one()
    assert linked.origin_project_id == origin["project_id"] and str(linked.origin_revision_id) == origin_revision
    assert linked.material_binding is None and linked.material_sha256 == original.material_sha256
    assert linked.effective_date.isoformat() == "2001-01-01"
    assert commands.register_price_work_source(target["request"], target["project_id"], command) == result | {"replayed": True}
    locked = []
    lock_project = transactions.lock_case_project

    def capture_lock(db, *, organization_id, project_id):
        locked.append((organization_id, project_id))
        return lock_project(db, organization_id=organization_id, project_id=project_id)

    with monkeypatch.context() as probe:
        probe.setattr(transactions, "lock_case_project", capture_lock)
        _local(target)
    assert locked == [(target["organization_id"], target["project_id"])]
    selections = {line.line_id: _selection(target, line.line_id, stream, revision) for line in _prepare(target).line_versions}
    prepared = _prepare(target)
    assert prepared.covered_line_count == 3 and prepared.capabilities["confirm"]
    attestations = [{"line_id": line.line_id, "row_version": line.row_version, "official_p": "125.00",
                    "currency_id": target["currencies"][line.line_id], "selection_ids": [selections[line.line_id]],
                    "attestation": "Human accepts the current official working price for this synthetic line"}
                   for line in prepared.line_versions]
    confirm = commands.ConfirmPriceWork(
        **_token(target), contract_version="price-work-confirmation-v2", expected_predecessor_id=None,
        expected_workbench_confirmation_id=prepared.workbench_confirmation_id, lines=attestations,
    )
    with pytest.raises(HTTPException) as incomplete:
        commands.confirm_price_work(target["request"], target["project_id"], confirm.model_copy(update={"lines": confirm.lines[:-1]}))
    assert incomplete.value.detail == {"error_code": "price_work_confirmation_set_mismatch"}
    for invalid in (
        attestations + [attestations[0] | {"line_id": uuid4()}],
        [attestations[0] | {"selection_ids": [uuid4()]}, *attestations[1:]],
    ):
        with pytest.raises(HTTPException) as wrong_set:
            commands.confirm_price_work(
                target["request"], target["project_id"],
                commands.ConfirmPriceWork.model_validate(confirm.model_dump() | {"lines": invalid}),
            )
        assert wrong_set.value.detail == {"error_code": "price_work_confirmation_set_mismatch"}
    for invalid in (
        [attestations[0], *attestations],
        [attestations[0] | {"official_p": "0"}, *attestations[1:]],
    ):
        with pytest.raises(ValidationError):
            commands.ConfirmPriceWork.model_validate(confirm.model_dump() | {"lines": invalid})
    for index in (0, len(attestations) - 1):
        invalid = attestations.copy()
        invalid[index] = invalid[index] | {"row_version": invalid[index]["row_version"] + 1}
        with pytest.raises(HTTPException) as stale_line:
            commands.confirm_price_work(
                target["request"], target["project_id"],
                commands.ConfirmPriceWork.model_validate(confirm.model_dump() | {"lines": invalid}),
            )
        assert stale_line.value.detail == {"error_code": "price_work_confirmation_price_mismatch"}
    assert _receipt_count(target, confirm) == 0
    assert _prepare(target).expected_project_row_version == prepared.expected_project_row_version
    confirmed = commands.confirm_price_work(target["request"], target["project_id"], confirm)
    assert _prepare(target).status == "COMPLETE"
    line_id = prepared.line_versions[0].line_id
    concern = _selection(target, line_id, stream, revision, operation="raise_concern", prior=selections[line_id])
    assert _prepare(target).status == "BLOCKED"
    _selection(target, line_id, stream, revision, operation="resolve_concern", prior=concern, concern=concern)
    assert _prepare(target).status == "COMPLETE"
    _local(origin)
    assert _prepare(target).status == "COMPLETE"
    _local(origin, source_id=origin_source.source_id, prior=origin_revision)
    assert _prepare(target).status == "STALE"
    receipt = OwnerHistoryRequest(namespace="price-work", command_id=confirm.command_id, expected_epoch=1,
                                  contract_version=confirm.contract_version)
    assert history.read_command_history(target["request"], target["project_id"], receipt)["result"] == {
        key: value for key, value in confirmed.items() if key != "replayed"
    }


    withdrawal = commands.WithdrawPriceWorkConfirmation(
        **_token(target), contract_version="price-work-confirmation-withdrawal-v2",
        confirmation_id=confirmed["result_id"], reason="Withdraw the exact stale confirmation",
    )
    assert commands.withdraw_price_work_confirmation(target["request"], target["project_id"], withdrawal)[
        "result_id"
    ] == confirmed["result_id"]
    assert _prepare(target).status == "INCOMPLETE"


@pytest.fixture
def large_case(roles, monkeypatch):
    previous_seed = helper._seed

    def large_seed(db, *, storage):
        return previous_seed(db, storage=storage, asset_rows=150)

    with patch.object(helper, "_seed", large_seed):
        case = a2._build_cohort(roles, monkeypatch, line_count=150)
    case["unit"], case["currencies"] = _seed_prices(case)
    for module in (recovery, transactions, history):
        monkeypatch.setattr(module, "_open_guarded_case_session",
                            lambda: Session(case["app"], autoflush=False))
    return case


def test_working_confirmation_covers_exact_150_line_set(large_case, monkeypatch):
    case = large_case
    source, revision = _local(case)
    selections = {line.line_id: _selection(case, line.line_id, source.source_id, revision)
                  for line in _prepare(case).line_versions}
    prepared = _prepare(case)
    assert prepared.covered_line_count == prepared.selected_pair_count == 150
    command = commands.ConfirmPriceWork(
        **_token(case), contract_version="price-work-confirmation-v2", expected_predecessor_id=None,
        expected_workbench_confirmation_id=prepared.workbench_confirmation_id,
        lines=[{"line_id": line.line_id, "row_version": line.row_version, "official_p": "125",
                "currency_id": case["currencies"][line.line_id], "selection_ids": [selections[line.line_id]],
                "attestation": "Exact synthetic line working price confirmed"} for line in prepared.line_versions],
    )
    confirmed = commands.confirm_price_work(case["request"], case["project_id"], command)
    assert _prepare(case).status == "COMPLETE"
    with a2._committed_witness(case) as witness:
        exact = witness.execute(text("""
            SELECT a.line_id, a.p, b.selection_id FROM public.project_price_work_confirmation_lines a
            JOIN public.project_price_work_confirmation_pairs b
            ON (a.organization_id,a.project_id,a.confirmation_id,a.line_id)=
               (b.organization_id,b.project_id,b.confirmation_id,b.line_id)
            WHERE a.organization_id=:org AND a.project_id=:project AND a.confirmation_id=:confirmation
        """), {"org": case["organization_id"], "project": case["project_id"],
               "confirmation": confirmed["result_id"]}).all()
    assert len(exact) == 150
    assert {line: str(selection) for line, price, selection in exact if price == 125} == selections
    from tests.rt_b1_pg_lanes import lane

    if lane() == "candidate":
        from tests.test_rt_b1_group_trio_postgresql import prove_large_group_partition

        prove_large_group_partition(case, confirmed, monkeypatch)



def test_explanation_exact_inputs_and_scoped_origin(admitted_pair):
    target, origin = admitted_pair
    prior, revision = _local(origin)
    material = _retained(origin, amount="200")
    material.update({
        "category": "unit_price_explanation", "reference": None, "capture_method": "authored_explanation",
        "explanation": {"method": "sum_of_scaled_source_values",
                        "inputs": [{"evidence_revision_id": revision, "coefficient": "2"}],
                        "assumptions": "Synthetic comparable quantities", "calculations": "Two exact units",
                        "units": origin["unit"], "currency": "VND", "proposed_basis_value": "200"},
    })
    derived, explanation = _local(origin, material=material)
    assert explanation != revision and derived.material.explanation.inputs[0].coefficient == 2
    wrong = material | {"explanation": material["explanation"] | {
        "inputs": [{"evidence_revision_id": revision, "coefficient": "3"}],
    }}
    before = _prepare(origin)
    with pytest.raises(HTTPException) as value:
        _local(origin, material=wrong)
    assert value.value.detail == {"error_code": "price_work_explanation_value_mismatch"}
    assert _prepare(origin).expected_project_row_version == before.expected_project_row_version
    with a2._committed_witness(origin) as witness:
        material_digest = witness.execute(text("""
            SELECT material_sha256 FROM public.project_price_work_source_revisions
            WHERE organization_id=:org AND project_id=:project AND id=:revision
        """), {"org": origin["organization_id"], "project": origin["project_id"], "revision": revision}).scalar_one()
    command = commands.RegisterPriceWorkSource(
        **_token(target), contract_version="price-work-source-v2", operation="reuse", source_id=uuid4(),
        expected_predecessor_id=None, related_observation_id=None, material=None, provenance="MATCHED",
        correction_reason=None, origin={"project_id": origin["project_id"], "source_id": prior.source_id,
                                        "revision_id": revision, "material_sha256": material_digest},
    )
    prepared = _prepare(target)
    with pytest.raises(HTTPException):
        commands.register_price_work_source(target["request"], target["project_id"], command.model_copy(update={
            "origin": command.origin.model_copy(update={"project_id": uuid4()})
        }))
    assert _prepare(target).expected_project_row_version == prepared.expected_project_row_version
    retirement = commands.WithdrawPriceWorkSource(
        **_token(origin), contract_version="price-work-source-withdrawal-v2",
        source_revision_id=revision, reason="Retire the exact retained observation",
    )
    assert commands.withdraw_price_work_source(origin["request"], origin["project_id"], retirement)["result_id"] == revision
    with pytest.raises(HTTPException) as retired:
        commands.register_price_work_source(target["request"], target["project_id"], command)
    assert retired.value.detail == {"error_code": "price_work_origin_unavailable"}
    assert _prepare(target).expected_project_row_version == prepared.expected_project_row_version




def _register_command(case, *, source=None, prior=None):
    return commands.RegisterPriceWorkSource(
        **_token(case), contract_version="price-work-source-v2", operation="correct" if prior else "register",
        source_id=source or uuid4(), expected_predecessor_id=prior, related_observation_id=None,
        material=_retained(case), origin=None, provenance="MATCHED",
        correction_reason="Change the exact origin revision" if prior else None,
    )


def _receipt_count(case, command, *, pids=()):
    with a2._committed_witness(case, writer_pids=pids) as witness:
        return witness.execute(text("""
            SELECT count(*) FROM public.price_work_business_command_receipts
            WHERE namespace='price-work' AND organization_id=:org AND project_id=:project
              AND actor_user_id=:actor AND command_id=:command
        """), {"org": case["organization_id"], "project": case["project_id"],
              "actor": case["actor_id"], "command": command.command_id}).scalar_one()


def _assert_committed_lifecycle(case, competition, pids, *, response, workbench_version):
    scope = {"org": case["organization_id"], "project": case["project_id"], "actor": case["actor_id"],
             "auth": case["auth_id"], "workbench": case["workbench_id"]}
    with a2._committed_witness(case, writer_pids=pids) as witness:
        if competition == "refresh":
            assert witness.execute(text("""
                SELECT parent.status, child.status
                FROM public.user_sessions s
                JOIN public.refresh_token_records parent ON parent.user_session_id=s.id
                JOIN public.refresh_token_records child ON child.user_session_id=s.id
                    AND child.parent_token_id=parent.id AND child.id=parent.replaced_by_token_id
                    AND child.token_family_id=parent.token_family_id
                WHERE s.organization_id=:org AND s.user_id=:actor AND s.id=:auth
            """), scope).one() == ("rotated", "active")
        elif competition == "revoke":
            assert witness.execute(text("""
                SELECT s.status, token.status,
                    (SELECT count(*) FROM public.audit_events a
                     WHERE a.organization_id=s.organization_id AND a.actor_user_id=s.user_id
                        AND a.entity_id=s.id AND a.event_name='auth.session.revoked')
                FROM public.user_sessions s JOIN public.refresh_token_records token ON token.user_session_id=s.id
                WHERE s.organization_id=:org AND s.user_id=:actor AND s.id=:auth
            """), scope).one() == ("revoked", "revoked", 1)
        elif competition == "close":
            assert witness.execute(text("""
                SELECT w.status, w.row_version,
                    (SELECT count(*) FROM public.audit_events a
                     WHERE a.organization_id=p.organization_id AND a.actor_user_id=w.user_id
                        AND a.entity_id=w.id AND a.event_name='workbench.session.ended'),
                    (SELECT count(*) FROM public.user_action_logs a WHERE a.user_id=w.user_id
                        AND a.target_id=w.id AND a.target_type='workbench_session' AND a.action_type='session_close')
                FROM public.workbench_sessions w JOIN public.projects p ON p.id=w.project_id
                WHERE p.organization_id=:org AND p.id=:project AND w.id=:workbench AND w.user_id=:actor
            """), scope).one() == ("closed", workbench_version + 1, 1, 1)
    if competition == "refresh":
        assert a2._auth_witness(case, writer_pids=pids) == [("rotated", 1)]
        cookies = SimpleCookie()
        for name, value in response.raw_headers:
            if name == b"set-cookie":
                cookies.load(value.decode())
        fresh_request = a2._request(cookies[get_cookie_keys()[0]].value, cookies["XSRF-TOKEN"].value)
        fresh_case = case | {"request": fresh_request}
        assert commands.register_price_work_source(fresh_request, case["project_id"],
                                                   _register_command(fresh_case))["result_id"]


@pytest.mark.parametrize("competition", ["refresh", "revoke", "close", "grant"])
@pytest.mark.parametrize("integrated_first", [False, True])
def test_integrated_writer_holds_real_competing_transactions(admitted_pair, monkeypatch, competition, integrated_first):
    case, _ = admitted_pair
    command = _register_command(case)
    lineage = a2._refresh_request(case) if competition in {"refresh", "revoke"} else None
    workbench_version = None
    refresh_response = None
    if competition == "close":
        with a2._committed_witness(case) as before:
            workbench_version = before.execute(text("""
                SELECT row_version FROM public.workbench_sessions
                WHERE project_id=:project AND user_id=:actor AND id=:workbench
            """), {"project": case["project_id"], "actor": case["actor_id"],
                   "workbench": case["workbench_id"]}).scalar_one()
    if competition == "grant":
        with Session(case["migrator"]) as setup, setup.begin():
            role = Role(code=uuid4().hex, display_name="Synthetic integrated ordinary-opponent grant", permissions=[])
            setup.add(role)
            setup.flush()
            role_id = role.id
    ready, release, started = Event(), Event(), Event()
    pids = {}

    def writer():
        nonlocal refresh_response
        with Session(case["migrator" if competition == "grant" else "app"]) as db:
            stage_o._start_writer(db, pids, started)
            if not integrated_first:
                def after_lock(_conn, _cursor, statement, _params, _execution, _many):
                    sql = " ".join(statement.lower().split())
                    lock = {"refresh": "from user_sessions" in sql and "for update" in sql,
                            "revoke": sql.startswith("update user_sessions"),
                            "close": sql.startswith("update workbench_sessions"),
                            "grant": sql.startswith("insert into user_roles")}[competition]
                    if lock:
                        ready.set()
                        assert release.wait(7)

                event.listen(db.connection(), "after_cursor_execute", after_lock)
            if competition == "refresh":
                refresh_response = refresh(lineage, Response(), db=db)
                return refresh_response.status_code
            if competition == "revoke":
                return logout(Response(), case["request"], db=db, session=db.get(UserSession, case["auth_id"]))["status"]
            if competition == "close":
                return close_session(case["workbench_id"], db=db, current_user=db.get(User, case["actor_id"])).status
            db.add(UserRole(id=uuid4(), role_id=role_id, user_id=case["actor_id"], is_active=True))
            db.commit()
            return "granted"

    expected_response = {"refresh": 200, "revoke": "ok", "close": "closed", "grant": "granted"}[competition]
    if not integrated_first:
        with ThreadPoolExecutor(max_workers=1) as workers:
            contender = workers.submit(writer)
            try:
                assert ready.wait(5)
                with pytest.raises(HTTPException) as contested:
                    commands.register_price_work_source(case["request"], case["project_id"], command)
                assert contested.value.detail == {"error_code": "price_work_write_conflict"}
                assert contested.value.__context__.orig.sqlstate == "55P03"
                assert _receipt_count(case, command, pids=pids.values()) == 0
            finally:
                release.set()
            assert contender.result(timeout=7) == expected_response
        if competition == "grant":
            assert commands.register_price_work_source(case["request"], case["project_id"], command)["result_id"]
            assert _receipt_count(case, command) == 1
        else:
            with pytest.raises(HTTPException) as stale:
                commands.register_price_work_source(case["request"], case["project_id"], command)
            assert stale.value.status_code == (404 if competition == "close" else 401)
            assert _receipt_count(case, command) == 0
        _assert_committed_lifecycle(case, competition, pids.values(), response=refresh_response,
                                    workbench_version=workbench_version)
        return

    rollback = competition == "refresh"
    original_final = transactions._PriceWorkLedger.prove_rows
    stage_o._hold_final_owner(monkeypatch, ready, release, pids, rollback=rollback)
    with ThreadPoolExecutor(max_workers=2) as workers, case["observer"].connect() as observer:
        owner = workers.submit(commands.register_price_work_source, case["request"], case["project_id"], command)
        try:
            assert ready.wait(5)
            competitor = workers.submit(writer)
            assert started.wait(5)
            a2._blocked(observer, pids["owner"], pids["writer"])
            assert _receipt_count(case, command, pids=pids.values()) == 0
        finally:
            release.set()
        if rollback:
            with pytest.raises(RuntimeError, match="Controlled RT-A.3 recovery rollback"):
                owner.result(timeout=7)
        else:
            assert owner.result(timeout=7)["result_id"]
        assert competitor.result(timeout=7) == expected_response
    monkeypatch.setattr(transactions._PriceWorkLedger, "prove_rows", original_final)
    assert _receipt_count(case, command) == (0 if rollback else 1)
    if competition != "grant":
        with pytest.raises(HTTPException) as stale:
            commands.register_price_work_source(case["request"], case["project_id"], command)
        assert stale.value.status_code == (404 if competition == "close" else 401)
    _assert_committed_lifecycle(case, competition, pids.values(), response=refresh_response,
                                workbench_version=workbench_version)


@pytest.mark.parametrize("origin_first", [True, False])
def test_integrated_origin_and_target_obey_one_project_fence_order(admitted_pair, monkeypatch, origin_first):
    target, origin = admitted_pair
    source, revision = _local(origin)
    with a2._committed_witness(origin) as witness:
        material = witness.execute(text("""
            SELECT material_sha256 FROM public.project_price_work_source_revisions
            WHERE organization_id=:org AND project_id=:project AND id=:revision
        """), {"org": origin["organization_id"], "project": origin["project_id"], "revision": revision}).scalar_one()
    correction = _register_command(origin, source=source.source_id, prior=revision)
    reuse = commands.RegisterPriceWorkSource(
        **_token(target), contract_version="price-work-source-v2", operation="reuse", source_id=uuid4(),
        expected_predecessor_id=None, related_observation_id=None, material=None, provenance="MATCHED",
        correction_reason=None, origin={"project_id": origin["project_id"], "source_id": source.source_id,
                                        "revision_id": revision, "material_sha256": material},
    )
    lane = ContextVar("price_work_test_lane")
    pids, projects = {}, {"first": [], "second": []}
    ready, release, second_lock = Event(), Event(), Event()
    real_lock = transactions.lock_case_project
    prove_rows = transactions._PriceWorkLedger.prove_rows

    def record_lock(db, *, organization_id, project_id):
        connection = db.connection().connection.driver_connection
        key = lane.get()
        pids[key] = connection.info.backend_pid
        projects[key].append(project_id)
        if key == "second" and project_id == origin["project_id"]:
            second_lock.set()
        return real_lock(db, organization_id=organization_id, project_id=project_id)

    def pause_first(ledger):
        prove_rows(ledger)
        if lane.get() == "first":
            ready.set()
            assert release.wait(7)

    def produce(label, case, command):
        lane.set(label)
        return commands.register_price_work_source(case["request"], case["project_id"], command)

    monkeypatch.setattr(transactions, "lock_case_project", record_lock)
    monkeypatch.setattr(transactions._PriceWorkLedger, "prove_rows", pause_first)
    first, second = ((origin, correction), (target, reuse)) if origin_first else ((target, reuse), (origin, correction))
    with ThreadPoolExecutor(max_workers=2) as workers, target["observer"].connect() as observer:
        winner = workers.submit(produce, "first", *first)
        try:
            assert ready.wait(5)
            loser = workers.submit(produce, "second", *second)
            assert second_lock.wait(5)
            a2._blocked(observer, pids["first"], pids["second"])
            assert _receipt_count(target, reuse, pids=pids.values()) == 0
        finally:
            release.set()
        assert winner.result(timeout=8)["result_id"]
        if origin_first:
            with pytest.raises(HTTPException) as rejected:
                loser.result(timeout=8)
            assert rejected.value.detail == {"error_code": "price_work_origin_unavailable"}
        else:
            assert loser.result(timeout=8)["result_id"]
    assert _receipt_count(target, reuse) == (0 if origin_first else 1)
    target_order = projects["second" if origin_first else "first"]
    assert target_order == sorted((target["project_id"], origin["project_id"]))



def test_integrated_deferred_storage_failure_rolls_back_registered_facts(admitted_pair, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    case, _ = admitted_pair
    command = _register_command(case)
    before = _prepare(case).expected_project_row_version
    original = transactions._PriceWorkLedger._before_commit
    phantom_id, phantom_command, phantom_audit = uuid4(), uuid4(), uuid4()

    def defer_failure(ledger, db):
        original(ledger, db)
        if db.in_nested_transaction():
            return
        driver = db.connection().connection.driver_connection
        row = driver.execute("""
            INSERT INTO public.price_work_business_command_receipts
            (organization_id, project_id, id, namespace, command_id, contract_version, operation,
             invocation_epoch, actor_user_id, session_id, auth_session_id, auth_incarnation_sha256,
             expected_policy_row_version, expected_project_row_version, request_sha256, outcome_version,
             outcome_project_row_version, audit_id, audit_entity_id, created_at, invocation_binding,
             outcome_binding, result_source_revision_id)
            SELECT organization_id, project_id, %s, namespace, %s, contract_version, operation,
                   invocation_epoch, actor_user_id, session_id, auth_session_id, auth_incarnation_sha256,
                   expected_policy_row_version, expected_project_row_version, request_sha256, outcome_version,
                   outcome_project_row_version, %s, audit_entity_id, created_at, invocation_binding,
                   outcome_binding, result_source_revision_id
              FROM public.price_work_business_command_receipts
             WHERE organization_id=%s AND project_id=%s AND actor_user_id=%s AND command_id=%s
            RETURNING id
        """, (phantom_id, phantom_command, phantom_audit, case["organization_id"], case["project_id"],
              case["actor_id"], command.command_id)).fetchall()
        assert row == [(phantom_id,)]

    monkeypatch.setattr(transactions._PriceWorkLedger, "_before_commit", defer_failure)
    with pytest.raises(DBAPIError) as failed:
        commands.register_price_work_source(case["request"], case["project_id"], command)
    assert failed.value.orig.sqlstate == "23503"
    assert failed.value.orig.diag.constraint_name in {"rt_a3_fk_receipt_source_revision", "rt_a3_fk_receipt_audit"}
    assert _receipt_count(case, command) == 0
    assert _prepare(case).expected_project_row_version == before
    with a2._committed_witness(case) as witness:
        assert witness.execute(text("""
            SELECT count(*) FROM public.project_price_work_source_revisions
            WHERE organization_id=:org AND project_id=:project AND source_id=:stream
        """), {"org": case["organization_id"], "project": case["project_id"], "stream": command.source_id}).scalar_one() == 0


@pytest.mark.parametrize("commit_through", ["session", "connection"])
def test_integrated_early_commit_never_exposes_the_registered_result(admitted_pair, monkeypatch, commit_through):
    case, _ = admitted_pair
    command = _register_command(case)
    before = _prepare(case).expected_project_row_version
    verify = transactions._PriceWorkLedger.prove_rows

    def early_commit(ledger):
        verify(ledger)
        writer = ledger.db.connection().connection.driver_connection.info.backend_pid
        assert _receipt_count(case, command, pids=(writer,)) == 0
        boundary = ledger.db if commit_through == "session" else ledger.db.connection()
        boundary.commit()

    with monkeypatch.context() as fault:
        fault.setattr(transactions._PriceWorkLedger, "prove_rows", early_commit)
        with pytest.raises(HTTPException) as rejected:
            commands.register_price_work_source(case["request"], case["project_id"], command)
    assert rejected.value.detail == {"error_code": "price_work_final_validation_required"}
    assert _receipt_count(case, command) == 0
    assert _prepare(case).expected_project_row_version == before
    committed = commands.register_price_work_source(case["request"], case["project_id"], command)
    assert committed["replayed"] is False and _receipt_count(case, command) == 1
    assert commands.register_price_work_source(case["request"], case["project_id"], command) == (
        committed | {"replayed": True}
    )


def test_integrated_savepoint_discards_writes_and_allows_one_exact_replay(admitted_pair, monkeypatch):
    case, _ = admitted_pair
    command = _register_command(case)
    store = commands._store
    discarded_receipts = []

    class DiscardTestAttempt(Exception):
        pass

    def discard_first(owner, *args):
        with pytest.raises(DiscardTestAttempt), owner.ledger.reserve():
            discarded_receipts.append(store(owner, *args)["receipt_id"])
            raise DiscardTestAttempt
        assert _receipt_count(case, command) == 0
        return store(owner, *args)

    monkeypatch.setattr(commands, "_store", discard_first)
    committed = commands.register_price_work_source(case["request"], case["project_id"], command)
    assert len(discarded_receipts) == 1 and _receipt_count(case, command) == 1
    with a2._committed_witness(case) as witness:
        row = witness.execute(text("""
            SELECT receipt.invocation_binding::text, receipt.outcome_binding::text, event.payload::text
              FROM public.price_work_business_command_receipts receipt JOIN public.audit_events event
                ON event.organization_id=receipt.organization_id AND event.actor_user_id=receipt.actor_user_id
                    AND event.entity_id=receipt.project_id AND event.id=receipt.audit_id
              WHERE receipt.organization_id=:org AND receipt.project_id=:project AND receipt.actor_user_id=:actor
                AND receipt.command_id=:command AND receipt.namespace='price-work'
        """), {"org": case["organization_id"], "project": case["project_id"],
               "actor": case["actor_id"], "command": command.command_id}).one()
    assert all(case["cookie"] not in item and case["csrf"] not in item for item in row)
    assert commands.register_price_work_source(case["request"], case["project_id"], command) == (
        committed | {"replayed": True}
    )
    assert _receipt_count(case, command) == 1


def test_integrated_audit_insert_failure_aborts_before_receipt_becomes_visible(admitted_pair, monkeypatch):
    case, other = admitted_pair
    command = _register_command(case)
    before = tuple(_prepare(project).expected_project_row_version for project in (case, other))
    with a2._committed_witness(case) as witness:
        prior_audit = witness.scalars(text("""
            SELECT id FROM public.audit_events WHERE organization_id=:org AND actor_user_id=:actor AND entity_id=:project
            ORDER BY created_at, id LIMIT 1
        """), {"org": case["organization_id"], "actor": case["actor_id"], "project": case["project_id"]}).one()
    insert = transactions._PriceWorkLedger.insert

    def duplicate_audit(ledger, row, **kwargs):
        if isinstance(row, AuditEvent):
            row.id = prior_audit
        return insert(ledger, row, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(transactions._PriceWorkLedger, "insert", duplicate_audit)
        with pytest.raises(IntegrityError) as failed:
            commands.register_price_work_source(case["request"], case["project_id"], command)
    assert failed.value.orig.sqlstate == "23505"
    assert failed.value.orig.diag.table_name == "audit_events"
    assert _receipt_count(case, command) == 0
    assert tuple(_prepare(project).expected_project_row_version for project in (case, other)) == before
    assert commands.register_price_work_source(case["request"], case["project_id"], command)["result_id"]




def test_price_recovery_retains_source_identity_and_requires_fresh_proofs(admitted_pair):
    case, _ = admitted_pair
    stream, revision = _local(case)
    with pytest.raises(HTTPException) as collision:
        commands.register_price_work_source(case["request"], case["project_id"], stream.model_copy(update={
            "source_id": uuid4(),
        }))
    assert collision.value.detail == {"error_code": "price_work_command_reuse_conflict"}
    line_id = case["line_id"]
    prior_selection = _selection(case, line_id, stream.source_id, revision)
    prepared = _prepare(case)
    old_version = next(line.row_version for line in prepared.line_versions if line.line_id == line_id)
    save = SaveWorkingDraft(
        **prepared.model_dump(include=PriceWorkAuthorityToken.model_fields.keys()),
        contract_version="asset-line-draft-v2", line_id=line_id, expected_row_version=old_version,
        expected_draft_id=None, expected_draft_sha256=None, field_key="appraised_unit_price", draft_value="139.00",
    )
    draft = recovery.save_working_draft(case["request"], case["project_id"], save)
    assert _prepare(case).workbench_current and _prepare(case).selected_pair_count == 1
    apply = ApplyWorkingValue(
        **(_token(case) | {"command_id": stream.command_id}), contract_version="asset-line-apply-v2",
        line_id=line_id, expected_row_version=old_version,
        drafts=[{"id": draft["draft_id"], "field_key": "appraised_unit_price", "draft_sha256": draft["draft_sha256"]}],
    )
    after = recovery.apply_working_value(case["request"], case["project_id"], apply)
    assert _prepare(case).selected_pair_count == 0 and not _prepare(case).workbench_current
    validation = commands.validate_asset_line_v2(case["request"], case["project_id"], line_id, ValidateAssetLineV2(
        **_token(case), contract_version="asset-line-validation-v2", expected_row_version=after["line_row_version"],
    ))
    with a2._committed_witness(case) as witness:
        previous = witness.execute(text("""
            SELECT id FROM public.asset_line_human_decisions WHERE organization_id=:org AND project_id=:project
              AND line_id=:line ORDER BY decision_version DESC LIMIT 1
        """), {"org":case["organization_id"], "project":case["project_id"], "line":line_id}).scalar_one()
    commands.decide_asset_line_review_v2(case["request"], case["project_id"], line_id, DecideAssetLineReviewV2(
        **_token(case), contract_version="asset-line-human-review-v2", target_review_status="accepted",
        expected_row_version=validation["result"]["line_row_version"], supersedes_decision_id=previous,
        reason_note="Confirm updated official working price",
    ))
    remade = _prepare(case)
    commands.confirm_asset_workbench_v2(case["request"], case["project_id"], ConfirmAssetWorkbenchV2(
        **_token(case), contract_version="asset-workbench-confirmation-v2",
        expected_line_versions=[line.model_dump() for line in remade.line_versions],
        supersedes_confirmation_id=remade.workbench_confirmation_id, reason_note="Reconfirm repaired workbench",
    ))
    selected = {line_id: _selection(case, line_id, stream.source_id, revision, prior=prior_selection)}
    assert _prepare(case).selected_pair_count == 1
    alternate, alternate_revision = _local(case)
    for line in _prepare(case).line_versions:
        if line.line_id != line_id:
            selected[line.line_id] = _selection(case, line.line_id, alternate.source_id, alternate_revision)
    complete = _prepare(case)
    confirmed = commands.confirm_price_work(case["request"], case["project_id"], commands.ConfirmPriceWork(
        **_token(case), contract_version="price-work-confirmation-v2", expected_predecessor_id=None,
        expected_workbench_confirmation_id=complete.workbench_confirmation_id,
        lines=[{"line_id": line.line_id, "row_version": line.row_version,
                "official_p": "139" if line.line_id == line_id else "125",
                "currency_id": case["currencies"][line.line_id], "selection_ids": [selected[line.line_id]],
                "attestation": "Confirm exact recovered working prices"} for line in complete.line_versions],
    ))
    assert _prepare(case).status == "COMPLETE"
    with a2._committed_witness(case) as witness:
        assert witness.execute(text("""
            SELECT l.p, pair.source_revision_id
              FROM public.project_price_work_confirmation_lines l JOIN public.project_price_work_confirmation_pairs pair
                ON (pair.organization_id, pair.project_id, pair.confirmation_id, pair.line_id)
                   = (l.organization_id, l.project_id, l.confirmation_id, l.line_id)
            WHERE l.organization_id=:org AND l.project_id=:project AND l.confirmation_id=:result AND l.line_id=:line
        """), {"org": case["organization_id"], "project": case["project_id"], "result": confirmed["result_id"],
               "line": line_id}).one() == (139, UUID(revision))
        assert witness.scalars(text("""
            SELECT namespace FROM public.price_work_business_command_receipts
            WHERE organization_id=:org AND project_id=:project AND actor_user_id=:actor AND command_id=:command
            ORDER BY namespace
        """), {"org":case["organization_id"], "project":case["project_id"], "actor":case["actor_id"],
               "command":stream.command_id}).all() == ["asset-line-apply", "price-work"]
        assert witness.execute(text("""
            SELECT l.appraised_unit_price,
                   (SELECT count(*) FROM public.project_price_work_source_revisions WHERE organization_id=p.organization_id
                     AND project_id=p.id AND source_id=:source)
              FROM public.project_asset_lines l JOIN public.projects p ON p.id=l.project_id
             WHERE p.organization_id=:org AND p.id=:project AND l.id=:line
        """), {"org":case["organization_id"], "project":case["project_id"], "line":line_id,
               "source":stream.source_id}).one() == (139, 1)



def test_wrong_project_and_csrf_do_not_create_integrated_facts(admitted_pair):
    case, other = admitted_pair
    command = _register_command(case)
    before = _prepare(case).expected_project_row_version
    with pytest.raises(HTTPException) as cross:
        commands.register_price_work_source(case["request"], other["project_id"], command)
    assert cross.value.status_code == 404
    with pytest.raises(HTTPException) as csrf:
        commands.register_price_work_source(a2._request(case["cookie"]), case["project_id"], command)
    assert csrf.value.status_code == 403
    with pytest.raises(HTTPException) as wrong_owner:
        commands.register_price_work_source(other["request"], case["project_id"], command)
    assert wrong_owner.value.status_code == 404
    with pytest.raises(ValidationError):
        commands.RegisterPriceWorkSource.model_validate(command.model_dump() | {"expected_epoch": 2})
    assert _receipt_count(case, command) == 0
    assert _prepare(case).expected_project_row_version == before
    with case["app"].begin() as connection:
        assert connection.execute(text("""
            UPDATE public.user_sessions SET access_expires_at=clock_timestamp()-interval '1 second'
            WHERE organization_id=:org AND user_id=:actor AND id=:auth RETURNING id
        """), {"org": case["organization_id"], "actor": case["actor_id"], "auth": case["auth_id"]}).scalar_one() == (
            case["auth_id"]
        )
    with pytest.raises(HTTPException) as expired:
        commands.register_price_work_source(case["request"], case["project_id"], command)
    assert expired.value.status_code == 401
    assert _receipt_count(case, command) == 0
    with a2._committed_witness(case) as witness:
        assert witness.execute(text("""
            SELECT row_version FROM public.projects WHERE organization_id=:org AND id=:project
        """), {"org": case["organization_id"], "project": case["project_id"]}).scalar_one() == before


def test_cross_tenant_reuse_and_exact_receipt_constraints_fail_closed(admitted_pair, roles, monkeypatch):
    case, _ = admitted_pair
    other = a2._build_cohort(roles, monkeypatch, line_count=3)
    assert other["organization_id"] != case["organization_id"]
    other["unit"], other["currencies"] = _seed_prices(other)
    outside, revision = _local(other)
    with a2._committed_witness(other) as witness:
        digest = witness.execute(text("""
            SELECT material_sha256 FROM public.project_price_work_source_revisions
            WHERE organization_id=:org AND project_id=:project AND source_id=:stream AND id=:revision
        """), {"org": other["organization_id"], "project": other["project_id"],
               "stream": outside.source_id, "revision": revision}).scalar_one()
    reuse = commands.RegisterPriceWorkSource(
        **_token(case), contract_version="price-work-source-v2", operation="reuse", source_id=uuid4(),
        expected_predecessor_id=None, related_observation_id=None, material=None, provenance="MATCHED",
        correction_reason=None, origin={"project_id": other["project_id"], "source_id": outside.source_id,
                                        "revision_id": revision, "material_sha256": digest},
    )
    before = _prepare(case).expected_project_row_version
    with pytest.raises(HTTPException) as mismatch:
        commands.register_price_work_source(case["request"], case["project_id"], reuse)
    assert mismatch.value.status_code in {403, 404}
    assert _receipt_count(case, reuse) == 0 and _prepare(case).expected_project_row_version == before

    local, _ = _local(case)
    receipts = PriceWorkBusinessCommandReceipt.__table__
    with a2._committed_witness(case) as witness:
        receipt = dict(witness.execute(select(receipts).where(
            receipts.c.organization_id == case["organization_id"], receipts.c.project_id == case["project_id"],
            receipts.c.actor_user_id == case["actor_id"], receipts.c.command_id == local.command_id,
        )).mappings().one())
    attempts = (
        ({"command_id": local.command_id}, "23505", {"rt_a3_uq_receipt_namespace_command"}),
        ({"contract_version": "wrong-historical-contract"}, "23514", {"rt_a3_ck_receipt_operation_result"}),
        ({"invocation_epoch": 2}, "23514", {"rt_a3_ck_receipt_epoch"}),
        ({"organization_id": other["organization_id"]}, "23503",
         {"rt_a3_fk_receipt_project", "rt_a3_fk_receipt_actor", "rt_a3_fk_receipt_epoch"}),
    )
    with case["app"].begin() as db:
        for overrides, state, constraints in attempts:
            invalid = receipt | dict(id=uuid4(), command_id=uuid4(), audit_id=uuid4()) | overrides
            with pytest.raises(IntegrityError) as failure, db.begin_nested():
                db.execute(receipts.insert().values(**invalid))
            assert failure.value.orig.sqlstate == state
            assert failure.value.orig.diag.constraint_name in constraints
    assert _receipt_count(case, local) == 1 and _receipt_count(case, reuse) == 0
