"""Actual Group/Trio owners on the admitted B1 PostgreSQL lane."""

from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import UUID, uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import event, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.mixins import utc_now
from app.api import master_data
from app.modules.project_master_data.application import supplier_group_commands as groups, supplier_group_transactions
from app.modules.project_master_data.application.case_policy import lock_case_project
from app.modules.project_master_data.application.price_work_authority import declare_inputs, read_authority
from app.modules.project_master_data.application.price_work_transactions import _protected_state
from app.modules.project_master_data.asset_review_line_schemas import DecideAssetLineReviewV2, ValidateAssetLineV2
from app.modules.project_master_data.asset_workbench_schemas import ConfirmAssetWorkbenchV2
from app.modules.project_master_data.models import AuditEvent, OrganizationProfile, Project, ProjectAssetLine, ProjectCasePolicyJournal, Role, Supplier
from app.modules.project_master_data.models import User, UserRole
from app.modules.project_master_data.price_work_models import PriceWorkSelection
from app.modules.project_master_data.price_work_schemas import ApplyWorkingValue, PriceWorkAuthorityToken, SaveWorkingDraft
from app.modules.project_master_data.schemas import SupplierCreate, SupplierDeactivate, SupplierMerge, SupplierUpdate
from app.modules.project_master_data.supplier_group_models import GROUP_FACTS, SupplierGroupAdmission
from app.modules.project_master_data.supplier_group_schemas import (
    COHORT, CONTRACT, GroupReceiptQuery, ReplaceSlot, SetPartition,
)
from tests import test_rt_a2_cutover_postgresql as a2
from tests import test_rt_a3_price_work_postgresql as a3
from tests.rt_b1_pg_lanes import lane, supplier_writer
from tests.test_rt_a2_cutover_postgresql import roles as _roles


roles = _roles


def _prepare(case):
    return groups.prepare_group_trio(case["request"], case["project_id"], case["workbench_id"])


def _execute(case, command):
    return groups.execute_group_trio(case["request"], case["project_id"], command)


def _read(case, command):
    return groups.read_group_trio_receipt(case["request"], case["project_id"], GroupReceiptQuery(command_id=command.command_id))


def _admit(case):
    scope = case["organization_id"], case["project_id"]
    with Session(case["fixture"]) as db, db.begin():
        assert lock_case_project(db, organization_id=scope[0], project_id=scope[1]) is not None
        db.add(SupplierGroupAdmission(organization_id=scope[0], project_id=scope[1], epoch=1, created_at=utc_now(),
                                      cutover_receipt_id=case["cutover"], cohort_kind=COHORT))


def _wire(case, monkeypatch):
    for module in (groups, supplier_group_transactions):
        monkeypatch.setattr(module, "_open_guarded_case_session", lambda: Session(case["app"], autoflush=False))


def _add_suppliers(case):
    ids = [uuid4() for _ in range(7)]
    with Session(case["migrator"]) as db, db.begin():
        db.add_all([Supplier(id=key, organization_id=case["organization_id"], created_by=case["actor_id"],
                             legal_name=f"Synthetic supplier {i + 1}", tax_code=f"Test-{i + 1}")
                    for i, key in enumerate(ids)])
    case["suppliers"] = ids


def _confirm_price(case, stream_id, revision, *, selected=None, updated=None):
    if selected is None:
        selected = {line.line_id: a3._selection(case, line.line_id, stream_id, revision)
                    for line in a3._prepare(case).line_versions}
    prepared = a3._prepare(case)
    confirm = a3.commands.ConfirmPriceWork(
        **a3._token(case), contract_version="price-work-confirmation-v2",
        expected_predecessor_id=case.get("confirmation", {}).get("result_id"),
        expected_workbench_confirmation_id=prepared.workbench_confirmation_id,
        lines=[dict(line_id=line.line_id, row_version=line.row_version, official_p=(updated or {}).get(line.line_id, "125.00"),
                    currency_id=case["currencies"][line.line_id], selection_ids=[selected[line.line_id]],
                    attestation="Confirm current synthetic working price") for line in prepared.line_versions],
    )
    response = a3.commands.confirm_price_work(case["request"], case["project_id"], confirm)
    assert a3._prepare(case).status == "COMPLETE"
    return response


def prove_large_group_partition(case, confirmation, monkeypatch):
    _wire(case, monkeypatch)
    with Session(case["app"]) as db:
        case["cutover"] = db.get(ProjectCasePolicyJournal, (case["organization_id"], case["project_id"], 1)).receipt_id
    _admit(case)
    _add_suppliers(case)
    result = _execute(case, _partition(case))
    assert result["price_work_confirmation_id"] == confirmation["result_id"]
    counts = _facts(case)
    assert counts["project_supplier_group_members"] == 150
    assert counts["project_supplier_group_snapshots"] == 2 and counts["project_supplier_group_slots"] == 6
    assert _prepare(case)["status"] == "READY"


@pytest.fixture
def admitted(roles, monkeypatch):
    assert lane() == "candidate"
    case, origin = a3.admitted_pair.__wrapped__(roles, monkeypatch)
    _wire(case, monkeypatch)
    with Session(case["app"]) as db:
        case["cutover"] = db.get(ProjectCasePolicyJournal, (case["organization_id"], case["project_id"], 1)).receipt_id
    assert _prepare(case)["reason"] == "supplier_group_admission_required"
    _admit(case)
    assert _prepare(case)["reason"] == "supplier_group_current_price_work_required"
    _add_suppliers(case)
    source, origin_revision = a3._local(origin)
    with a2._committed_witness(origin) as db:
        digest = db.scalar(text("SELECT material_sha256 FROM project_price_work_source_revisions WHERE id=:revision"),
                           {"revision": origin_revision})
    reuse = a3.commands.RegisterPriceWorkSource(
        **a3._token(case), contract_version="price-work-source-v2", operation="reuse", source_id=uuid4(),
        expected_predecessor_id=None, related_observation_id=None, material=None, provenance="MATCHED",
        correction_reason=None, origin=dict(project_id=origin["project_id"], source_id=source.source_id,
                                             revision_id=origin_revision, material_sha256=digest),
    )
    reused = a3.commands.register_price_work_source(case["request"], case["project_id"], reuse)
    case["confirmation"] = _confirm_price(case, reuse.source_id, reused["result_id"])
    case["origin"] = origin, source, origin_revision
    return case


def _partition(case, *, prepared=None):
    prepared = prepared or _prepare(case)
    first, *remaining = prepared["line_ids"]
    return SetPartition(**prepared["token"], contract_version=CONTRACT, command_id=uuid4(), confirm=True,
                        operation="set_partition", groups=[
        dict(group_id=uuid4(), group_name="First", line_ids=[first], new_supplier_ids=case["suppliers"][:3]),
        dict(group_id=uuid4(), group_name="Second", line_ids=remaining, new_supplier_ids=case["suppliers"][3:6]),
    ])


@contextmanager
def _denied(reason):
    with pytest.raises(HTTPException) as failure:
        yield
    assert failure.value.detail == {"error_code": reason}


def _facts(case):
    params = dict(org=case["organization_id"], project=case["project_id"])
    with a2._committed_witness(case) as db:
        counts = {m.__tablename__: db.scalar(text(f"SELECT count(*) FROM public.{m.__tablename__} "
            "WHERE organization_id=:org AND project_id=:project"), params) for m in GROUP_FACTS}
        counts["events"] = db.scalar(text("SELECT count(*) FROM public.audit_events WHERE organization_id=:org "
            "AND entity_id=:project AND event_name='ProjectSupplierGroupCommandCommitted'"), params)
        counts["project_version"] = db.scalar(text("SELECT row_version FROM public.projects WHERE id=:project"), params)
        return counts


def test_exact_partition_replacement_and_historic_replay(admitted):
    case = admitted
    before = _facts(case)
    command = _partition(case)
    result = _execute(case, command)
    assert result["revision_no"] == 1 and result["price_work_confirmation_id"] == case["confirmation"]["result_id"]
    assert _read(case, command)["result"] == {key: val for key, val in result.items() if key != "replayed"}
    assert _execute(case, command) == result | {"replayed": True}
    assert _facts(case) == before | dict(project_supplier_group_revisions=1, project_supplier_group_snapshots=2,
        project_supplier_group_members=3, project_supplier_group_slots=6, supplier_group_command_receipts=1, events=1)
    prep = _prepare(case)
    assert prep["status"] == "READY"
    first = prep["groups"][0]
    replacement = ReplaceSlot(**prep["token"], contract_version=CONTRACT, command_id=uuid4(), confirm=True,
                              operation="replace_slot", group_id=first["group_id"], slot_id=first["slots"][0]["slot_id"],
                              supplier_id=case["suppliers"][-1])
    revised = _execute(case, replacement)
    assert revised["revision_no"] == 2 and revised["partition_sha256"] == result["partition_sha256"]
    assert revised["grouping_sha256"] != result["grouping_sha256"]
    after = _prepare(case)
    changed = after["groups"][0]["slots"][0]
    assert changed == first["slots"][0] | {"supplier_id": str(case["suppliers"][-1])}
    assert after["groups"][0]["slots"][1:] == first["slots"][1:]
    assert after["groups"][1] == prep["groups"][1]
    with _denied("supplier_group_no_change"):
        _execute(case, ReplaceSlot.model_validate(replacement.model_dump() | after["token"] | {"command_id": uuid4()}))
    with _denied("supplier_group_command_reuse_conflict"):
        _execute(case, ReplaceSlot.model_validate(replacement.model_dump() | {"supplier_id": case["suppliers"][0]}))
    assert _execute(case, command) == result | {"replayed": True}


def test_origin_currentness_and_independent_history(admitted):
    case = admitted
    command = _partition(case)
    origin, source, prior = case["origin"]
    a3._local(origin, source_id=source.source_id, prior=prior)
    assert _prepare(case)["reason"] == "supplier_group_current_price_work_required"
    before = _facts(case)
    with _denied("supplier_group_current_price_work_required"):
        _execute(case, command)
    assert _facts(case) == before


def test_conflicting_inactive_supplier_and_stale_invocation(admitted):
    case = admitted
    command = _partition(case)
    before = _facts(case)
    with Session(case["migrator"]) as db, db.begin():
        supplier = db.get(Supplier, case["suppliers"][-1])
        supplier.tax_code, supplier.status = " teSt - 1 ", "inactive"
        supplier.row_version += 1
    with _denied("supplier_group_stale_invocation"):
        _execute(case, command)
    with _denied("supplier_group_issuer_unresolved"):
        _execute(case, SetPartition.model_validate(command.model_dump() | _prepare(case)["token"]))
    assert _facts(case) == before


def test_admission_is_explicit_and_denies_v1_and_non_draft(roles, monkeypatch):
    case = a2._build_cohort(roles, monkeypatch, line_count=3)
    _wire(case, monkeypatch)
    assert _prepare(case)["reason"] == "supplier_group_cohort_unavailable"
    case["cutover"] = a2._execute(case, a2._command(case)).outcome.receipt_id
    assert _prepare(case)["reason"] == "supplier_group_admission_required"
    _admit(case)
    with Session(case["migrator"]) as fixture, fixture.begin():
        fixture.get(Project, case["project_id"]).status = "archived"
    assert _prepare(case)["reason"] == "supplier_group_cohort_unavailable"
    assert all(value == 0 for key, value in _facts(case).items()
               if key not in {"project_supplier_group_admissions", "project_version"})


def test_partition_denies_missing_extra_and_cross_project_lines(admitted):
    case = admitted
    before = _facts(case)
    command = _partition(case)
    foreign = str(case["origin"][0]["line_id"])
    for lines in ([str(command.groups[1].line_ids[0])],
                  [str(line) for line in command.groups[1].line_ids] + [foreign],
                  [str(command.groups[1].line_ids[0]), foreign]):
        changed = command.model_dump(mode="json")
        changed["groups"][1]["line_ids"] = lines
        with _denied("supplier_group_partition_mismatch"):
            _execute(case, SetPartition.model_validate(changed))
    assert _facts(case) == before


def test_supplier_bound_rejects_without_truncated_scan(admitted):
    case = admitted
    before = _facts(case)
    command = _partition(case)
    with Session(case["migrator"]) as fixture, fixture.begin():
        fixture.add_all([Supplier(organization_id=case["organization_id"], created_by=case["actor_id"],
                                 legal_name=f"Synthetic bound {n}", tax_code=f"Bound-{n}") for n in range(506)])
    assert _prepare(case)["reason"] == "supplier_group_supplier_bound"
    with _denied("supplier_group_supplier_bound"):
        _execute(case, command)
    assert _facts(case) == before


def test_unresolved_identity_and_invalid_merge_chain_hold(admitted):
    case = admitted
    command = _partition(case)
    before = _facts(case)
    with Session(case["migrator"]) as fixture, fixture.begin():
        fixture.get(Supplier, case["suppliers"][0]).tax_code = None
    current = _prepare(case)["token"]
    with _denied("supplier_group_issuer_unresolved"):
        _execute(case, SetPartition.model_validate(command.model_dump() | current))
    with Session(case["migrator"]) as fixture, fixture.begin():
        broken = fixture.get(Supplier, case["suppliers"][-1])
        broken.status, broken.merged_into_supplier_id = "merged", broken.id
    assert _prepare(case)["reason"] == "supplier_group_supplier_merge_integrity"
    assert _facts(case) == before


def test_unselected_optional_source_preserves_group_semantics(admitted):
    case = admitted
    command = _partition(case)
    result = _execute(case, command)
    before = _prepare(case)
    a3._local(case)
    after = _prepare(case)
    assert after["status"] == "READY" and after["groups"] == before["groups"]
    assert after["token"]["expected_project_row_version"] > before["token"]["expected_project_row_version"]
    assert _read(case, command)["result"]["grouping_sha256"] == result["grouping_sha256"]


@pytest.mark.parametrize("field", ["quantity", "unit_id"])
def test_material_line_changes_hold_group_readiness(admitted, field):
    case = admitted
    value_column = getattr(ProjectAssetLine, field)
    in_project = ProjectAssetLine.project_id == case["project_id"]
    # Exercise the seeded quantity that made the old assignment of 3 a no-op.
    target = ProjectAssetLine.quantity == 3 if field == "quantity" else ProjectAssetLine.id == case["line_id"]
    with a2._committed_witness(case) as witness:
        line_id, previous_value = witness.execute(
            select(ProjectAssetLine.id, value_column).where(in_project, target)
        ).one()
    assert previous_value is not None
    new_value = previous_value + 1 if field == "quantity" else None

    command = _partition(case)
    assert _execute(case, command)["revision_no"] == 1
    prepared = _prepare(case)
    assert prepared["status"] == "READY"
    assert str(line_id) in prepared["line_ids"]
    before = _facts(case)
    receipt = _read(case, command)
    selected_line = ProjectAssetLine.id == line_id
    with Session(case["migrator"]) as fixture, fixture.begin():
        line = fixture.scalars(select(ProjectAssetLine).where(in_project, selected_line)).one()
        assert getattr(line, field) == previous_value
        setattr(line, field, new_value)
    with a2._committed_witness(case) as witness:
        committed = witness.execute(select(value_column).where(in_project, selected_line)).scalar_one()
    assert committed == new_value and committed != previous_value

    held = _prepare(case)
    assert held["status"] == "HOLD"
    assert held["reason"] == "supplier_group_current_price_work_required"
    assert _facts(case) == before
    assert _read(case, command) == receipt


def test_fresh_csrf_grants_and_actor_scoped_history(admitted):
    case = admitted
    command = _partition(case)
    before = _facts(case)
    incorrect = a2._request(case["cookie"], "invalid-csrf")
    with pytest.raises(HTTPException) as denied:
        groups.execute_group_trio(incorrect, case["project_id"], command)
    assert denied.value.status_code == 403
    assert _facts(case) == before
    with Session(case["migrator"]) as fixture, fixture.begin():
        permissions = {role.id: role.permissions for role in fixture.scalars(
            select(Role).join(UserRole).where(UserRole.user_id == case["actor_id"])
        )}
        assert {"project:read", "workbench:edit"} <= {code for codes in permissions.values() for code in codes}
        for role_id, codes in permissions.items():
            fixture.get(Role, role_id).permissions = [code for code in codes if code != "project:read"]
    with _denied("cutover_permission_required"):
        _execute(case, command)
    assert _facts(case) == before
    with Session(case["migrator"]) as fixture, fixture.begin():
        for role_id, codes in permissions.items():
            fixture.get(Role, role_id).permissions = codes
    assert _execute(case, command)["revision_no"] == 1
    independent_actor = case["origin"][0]["request"]
    with _denied("supplier_group_history_unavailable"):
        groups.read_group_trio_receipt(independent_actor, case["project_id"], GroupReceiptQuery(command_id=command.command_id))
    before_revoke = _facts(case)
    with Session(case["migrator"]) as fixture, fixture.begin():
        fixture.execute(update(UserRole).where(UserRole.user_id == case["actor_id"]).values(is_active=False))
    with _denied("cutover_permission_required"):
        _execute(case, command)
    with _denied("cutover_permission_required"):
        _read(case, command)
    assert _facts(case) == before_revoke


def test_retired_group_id_cannot_be_resurrected(admitted):
    case = admitted
    original = _partition(case)
    _execute(case, original)
    original_groups = original.model_dump(mode="json")["groups"]
    retained, retired = original_groups
    replacement = retired | {"group_id": str(uuid4()), "group_name": "Replacement grouping"}
    change = original.model_dump() | _prepare(case)["token"] | {"command_id": uuid4(), "groups": [
        retained | {"new_supplier_ids": None}, replacement,
    ]}
    appended = _execute(case, SetPartition.model_validate(change))
    assert appended["revision_no"] == 2
    before = _facts(case)
    with _denied("supplier_group_group_identity"):
        _execute(case, SetPartition.model_validate(change | _prepare(case)["token"] | {"command_id": uuid4(), "groups": [
            retained | {"new_supplier_ids": None}, retired,
        ]}))
    assert _facts(case) == before


@pytest.mark.parametrize("field,new_value", [("appraised_unit_price", "139.00"), ("description", "New scope and material")])
def test_actual_a3_recovery_keeps_group_history_and_updates_readiness(admitted, field, new_value):
    case = admitted
    group_command = _partition(case)
    stored = _execute(case, group_command)
    previous = _prepare(case)
    line_id = case["line_id"]
    with Session(case["app"]) as db:
        selections = {item.line_id: item for item in db.query(PriceWorkSelection).filter_by(
            organization_id=case["organization_id"], project_id=case["project_id"], kind="SELECTED"
        ).all()}
        old_selection = selections[line_id].id
        source_id = selections[line_id].source_id
        source_revision = selections[line_id].source_revision_id
        selected = {line: item.id for line, item in selections.items()}
    prepared = a3._prepare(case)
    line_version = next(line.row_version for line in prepared.line_versions if line.line_id == line_id)
    token = prepared.model_dump(include=PriceWorkAuthorityToken.model_fields.keys())
    saved = a3.recovery.save_working_draft(case["request"], case["project_id"], SaveWorkingDraft(
        **token, contract_version="asset-line-draft-v2", line_id=line_id, expected_row_version=line_version,
        expected_draft_id=None, expected_draft_sha256=None, field_key=field, draft_value=new_value,
    ))
    applied = a3.recovery.apply_working_value(case["request"], case["project_id"], ApplyWorkingValue(
        **a3._token(case), contract_version="asset-line-apply-v2", line_id=line_id, expected_row_version=line_version,
        drafts=[dict(id=saved["draft_id"], field_key=field, draft_sha256=saved["draft_sha256"])],
    ))
    assert _prepare(case)["reason"] == "supplier_group_current_price_work_required"
    validated = a3.commands.validate_asset_line_v2(case["request"], case["project_id"], line_id, ValidateAssetLineV2(
        **a3._token(case), contract_version="asset-line-validation-v2", expected_row_version=applied["line_row_version"],
    ))
    with a2._committed_witness(case) as db:
        decision = db.scalar(text("SELECT id FROM public.asset_line_human_decisions WHERE organization_id=:org "
            "AND project_id=:project AND line_id=:line ORDER BY decision_version DESC LIMIT 1"),
            dict(org=case["organization_id"], project=case["project_id"], line=line_id))
    a3.commands.decide_asset_line_review_v2(case["request"], case["project_id"], line_id, DecideAssetLineReviewV2(
        **a3._token(case), contract_version="asset-line-human-review-v2", target_review_status="accepted",
        expected_row_version=validated["result"]["line_row_version"], supersedes_decision_id=decision,
        reason_note="Reassess the edited synthetic line",
    ))
    ready = a3._prepare(case)
    a3.commands.confirm_asset_workbench_v2(case["request"], case["project_id"], ConfirmAssetWorkbenchV2(
        **a3._token(case), contract_version="asset-workbench-confirmation-v2",
        expected_line_versions=[line.model_dump() for line in ready.line_versions],
        supersedes_confirmation_id=ready.workbench_confirmation_id, reason_note="Confirm recovered workbench",
    ))
    selected[line_id] = a3._selection(case, line_id, source_id, source_revision, prior=old_selection)
    new_proof = _confirm_price(case, source_id, source_revision, selected=selected,
                               updated={line_id: new_value} if field == "appraised_unit_price" else None)
    assert new_proof["result_id"] != stored["price_work_confirmation_id"]
    expected = "READY" if field == "appraised_unit_price" else "REASSESS_GROUP"
    current = _prepare(case)
    assert current["next_action"] == expected
    assert current["groups"] == previous["groups"]
    assert _facts(case)["project_supplier_group_revisions"] == 1
    assert _execute(case, group_command) == stored | {"replayed": True}
    if expected == "REASSESS_GROUP":
        command = SetPartition(**current["token"], contract_version=CONTRACT, command_id=uuid4(), confirm=True,
            operation="set_partition", groups=[{key: group[key] for key in ("group_id", "group_name", "line_ids")}
                | {"new_supplier_ids": None} for group in current["groups"]])
        result = _execute(case, command)
        assert result["revision_no"] == 2 and result["grouping_sha256"] != stored["grouping_sha256"]
        assert _prepare(case)["status"] == "READY"


def _committed_predecessor(case):
    scope = case["organization_id"], case["project_id"]
    with a2._committed_witness(case) as witness, Session(witness) as db:
        inputs = declare_inputs(db, scope)
        return _protected_state(db, read_authority(db, inputs), inputs, integrated=True)


@pytest.mark.parametrize("fault", ["audit", "receipt", "receipt_insert", "confirmation_fk", "orm", "raw_sql",
                                  "extra_audit", "early_commit", "early_connection_commit"])
def test_registered_owner_faults_leave_no_facts(admitted, monkeypatch, fault):
    case = admitted
    origin, _, _ = case["origin"]
    before = _facts(case)
    origin_before = _facts(origin)
    predecessor_before = _committed_predecessor(case), _committed_predecessor(origin)
    appender = groups._append_group_trio

    def fail(owner, command, rows):
        original = owner.ledger.insert

        def insert(row, **kwargs):
            name = getattr(row, "__tablename__", "")
            if fault == "audit" and name == "audit_events":
                row.event_name = None
            if fault == "receipt" and name == "supplier_group_command_receipts":
                row.result_revision_id = uuid4()
            if fault == "receipt_insert" and name == "supplier_group_command_receipts":
                row.request_sha256 = "invalid"
            if fault == "confirmation_fk" and name == "project_supplier_group_members":
                row.price_work_confirmation_id = uuid4()
            original(row, **kwargs)

        owner.ledger.insert = insert
        if fault == "orm":
            owner.db.add(Supplier(id=uuid4(), organization_id=case["organization_id"], created_by=case["actor_id"],
                                  legal_name="Undeclared synthetic row"))
        if fault == "raw_sql":
            owner.db.connection().exec_driver_sql("UPDATE public.projects SET row_version=row_version WHERE FALSE")
        result = appender(owner, command, rows)
        if fault == "extra_audit":
            owner.ledger.insert(AuditEvent(
                id=uuid4(), created_at=utc_now(), organization_id=owner.scope[0],
                actor_user_id=owner.actor.actor_user_id, entity_id=owner.scope[1], entity_type="Project",
                event_name=groups.AUDIT_EVENT, command_name=command.operation, payload={},
            ))
            owner.db.flush()
        if fault == "early_commit":
            owner.db.commit()
        if fault == "early_connection_commit":
            owner.db.connection().commit()
        return result

    monkeypatch.setattr(groups, "_append_group_trio", fail)
    if fault in {"audit", "receipt_insert", "confirmation_fk"}:
        with pytest.raises(DBAPIError) as failure:
            _execute(case, _partition(case))
        assert failure.value.orig.sqlstate == {"audit": "23502", "receipt_insert": "23514", "confirmation_fk": "23503"}[fault]
    else:
        reason = {"receipt": "supplier_group_receipt_integrity", "orm": "price_work_write_unregistered",
                  "raw_sql": "price_work_write_unregistered",
                  "extra_audit": "supplier_group_final_write_set",
                  "early_commit": "price_work_final_validation_required",
                  "early_connection_commit": "price_work_final_validation_required"}[fault]
        with _denied(reason):
            _execute(case, _partition(case))
    assert _facts(case) == before
    assert _facts(origin) == origin_before
    assert (_committed_predecessor(case), _committed_predecessor(origin)) == predecessor_before


def test_ordinary_roles_cannot_rewrite_group_history(admitted):
    case = admitted
    command = _partition(case)
    outcome = _execute(case, command)
    for table in GROUP_FACTS:
        name = table.__tablename__
        for statement in (f"DELETE FROM public.{name} WHERE FALSE", f"TRUNCATE public.{name}",
                          f"UPDATE public.{name} SET project_id=project_id WHERE FALSE"):
            with pytest.raises(DBAPIError) as denied, case["app"].begin() as db:
                db.execute(text(statement))
            assert denied.value.orig.sqlstate == "42501"
    assert UUID(outcome["receipt_id"]) == UUID(_read(case, command)["result"]["receipt_id"])


@pytest.mark.parametrize("held_project", ["target", "origin"])
def test_project_graph_locks_use_nowait(admitted, held_project):
    case = admitted
    held = case if held_project == "target" else case["origin"][0]
    command = _partition(case)
    before = _facts(case)
    with Session(case["app"]) as holder, holder.begin():
        assert lock_case_project(holder, organization_id=held["organization_id"], project_id=held["project_id"])
        with pytest.raises(HTTPException) as failure:
            _execute(case, command)
        assert failure.value.status_code == 409
        assert failure.value.detail == {"error_code": "supplier_group_write_conflict"}
        rejected = failure.value.__context__
        assert isinstance(rejected, DBAPIError) and rejected.orig.sqlstate == "55P03"
        assert "FOR UPDATE OF PROJECTS NOWAIT" in rejected.statement.upper()
    assert _facts(case) == before
    assert _execute(case, command)["revision_no"] == 1


def _handle_supplier(case, writer, operation, after_commit):
    with Session(case["migrator"], expire_on_commit=False) as fixture:
        actor = fixture.get(User, case["actor_id"])
    with Session(writer) as db:
        event.listen(db, "after_commit", after_commit)
        if operation == "create":
            return master_data.create_supplier(SupplierCreate(legal_name="Proof opponent", tax_code=" tEst -1 "), db, actor).id
        if operation == "deactivate":
            return master_data.deactivate_supplier(case["suppliers"][0], SupplierDeactivate(reason="Synthetic proof"), db, actor).id
        return master_data.merge_suppliers(SupplierMerge(source_supplier_id=case["suppliers"][0],
            target_supplier_id=case["suppliers"][-1], reason="Synthetic proof"), db, actor).id


@pytest.mark.parametrize("operation,reverse", [("create", False), ("deactivate", False), ("merge", False), ("merge", True)])
@pytest.mark.parametrize("writer_first", [True, False], ids=["supplier-first", "group-first"])
def test_supplier_handler_serializes(admitted, monkeypatch, operation, reverse, writer_first):
    case = admitted
    if operation == "merge":
        case["suppliers"].sort(reverse=reverse)
    command = _partition(case)
    before = _facts(case)
    reached, release = Event(), Event()
    backend = {}
    after_commit = []
    event_name = {"create": "SupplierCreated", "deactivate": "SupplierDeactivated", "merge": "SupplierMerged"}[operation]

    def original_business_write(_conn, _cursor, statement, *_):
        if statement.lstrip().upper().startswith(("INSERT INTO SUPPLIERS", "UPDATE SUPPLIERS")):
            backend["supplier"] = _conn.connection.driver_connection.info.backend_pid
            if writer_first:
                reached.set()
                assert release.wait(8)

    def supplier_wait(_conn, _cursor, statement, *_):
        if not writer_first and statement.lstrip().upper().startswith(("INSERT INTO SUPPLIERS", "UPDATE SUPPLIERS")):
            backend["supplier"] = _conn.connection.driver_connection.info.backend_pid
            reached.set()

    def supplier_commits(_conn):
        read = "SELECT count(*) FROM public.audit_events WHERE organization_id=:org AND event_name=:event"
        with a2._committed_witness(case, writer_pids=backend.values()) as witness:
            after_commit.append(witness.scalar(text(read), {"org": case["organization_id"], "event": event_name}))

    with supplier_writer(case, operation) as writer, ThreadPoolExecutor(max_workers=2) as pool:
        event.listen(writer, "after_cursor_execute", original_business_write)
        event.listen(writer, "before_cursor_execute", supplier_wait)
        # The second commit must make the audit visible in an independent transaction.
        def invoke():
            return _handle_supplier(case, writer, operation, supplier_commits)

        if writer_first:
            job = pool.submit(invoke)
            try:
                assert reached.wait(8)
                with _denied("supplier_group_write_conflict"):
                    _execute(case, command)
                assert _facts(case) == before
            finally:
                release.set()
            assert job.result(timeout=10)
            with _denied("supplier_group_stale_invocation"):
                _execute(case, command)
        else:
            commit = groups._append_group_trio

            def after_append(owner, invocation, partition):
                result = commit(owner, invocation, partition)
                backend["group"] = owner.db.connection().connection.driver_connection.info.backend_pid
                reached.set()
                assert release.wait(8)
                return result

            monkeypatch.setattr(groups, "_append_group_trio", after_append)
            owner = pool.submit(_execute, case, command)
            try:
                assert reached.wait(8)
                reached.clear()
                opponent = pool.submit(invoke)
                assert reached.wait(2)
                with case["observer"].connect() as witness:
                    a2._blocked(witness, backend["group"], backend["supplier"])
            finally:
                release.set()
            assert owner.result(timeout=10)["revision_no"] == 1
            assert opponent.result(timeout=10)
            assert _prepare(case)["next_action"] == "REPLACE_SLOT"
    assert after_commit == [0, 1]


def test_supplier_handler_rollback_leaves_the_group_token_current(admitted):
    case = admitted
    command = _partition(case)
    paused, release = Event(), Event()

    class RollbackOpponent(Exception):
        pass

    def rollback_insert(_conn, _cursor, statement, *_):
        if statement.upper().startswith("INSERT INTO SUPPLIERS"):
            paused.set()
            assert release.wait(8)
            raise RollbackOpponent()

    with supplier_writer(case, "create") as writer, ThreadPoolExecutor(max_workers=1) as thread:
        event.listen(writer, "after_cursor_execute", rollback_insert)
        opponent = thread.submit(_handle_supplier, case, writer, "create", lambda _: pytest.fail("Unexpected writer commit"))
        try:
            assert paused.wait(8)
            with _denied("supplier_group_write_conflict"):
                _execute(case, command)
        finally:
            release.set()
        with pytest.raises(RollbackOpponent):
            opponent.result(timeout=8)
    with a2._committed_witness(case) as witness:
        assert witness.scalar(text("SELECT count(*) FROM suppliers WHERE organization_id=:org"), {"org": case["organization_id"]}) == 7
    assert _execute(case, command)["revision_no"] == 1


def test_supplier_handler_different_tenant_commits_while_group_owner_holds(admitted, monkeypatch):
    case = admitted
    cid, actor_id = uuid4(), uuid4()
    with Session(case["migrator"]) as fixture, fixture.begin():
        fixture.add(OrganizationProfile(id=cid, legal_name="Synthetic B1 peer", organization_slug=f"b1-race-{cid.hex}"))
        fixture.flush()
        fixture.add(User(id=actor_id, organization_id=cid, email=f"{actor_id.hex}@example.invalid", full_name="Synthetic peer"))
    peer = case | {"actor_id": actor_id, "organization_id": cid}
    command = _partition(case)
    paused, release = Event(), Event()
    append = groups._append_group_trio

    def hold(owner, invocation, partition):
        result = append(owner, invocation, partition)
        paused.set()
        assert release.wait(8)
        return result

    monkeypatch.setattr(groups, "_append_group_trio", hold)
    with supplier_writer(case, "create") as writer, ThreadPoolExecutor(max_workers=2) as threads:
        work = threads.submit(_execute, case, command)
        try:
            assert paused.wait(8)
            opponent = threads.submit(_handle_supplier, peer, writer, "create", lambda _: None)
            peer_supplier = opponent.result(timeout=3)
            assert not work.done()
            with a2._committed_witness(case) as witness:
                assert witness.scalar(text("SELECT organization_id FROM suppliers WHERE id=:id"), {"id": peer_supplier}) == cid
        finally:
            release.set()
        assert work.result(timeout=8)["revision_no"] == 1
    assert _prepare(case)["status"] == "READY"


def test_supplier_handler_display_change_refreshes_cas_without_semantic_change(admitted):
    case = admitted
    first = _partition(case)
    result = _execute(case, first)
    before = _prepare(case)
    group = before["groups"][0]
    change = ReplaceSlot(**before["token"], operation="replace_slot", contract_version=CONTRACT, command_id=uuid4(),
                         confirm=True, group_id=group["group_id"], slot_id=group["slots"][0]["slot_id"],
                         supplier_id=case["suppliers"][-1])
    with supplier_writer(case, "display") as writer:
        with Session(case["migrator"], expire_on_commit=False) as fixture:
            actor = fixture.get(User, case["actor_id"])
        with Session(writer) as db:
            updated = master_data.update_supplier(case["suppliers"][0],
                SupplierUpdate(display_name="Display only", reliability_score=0.8), db, actor)
            assert updated.display_name == "Display only"
    with _denied("supplier_group_stale_invocation"):
        _execute(case, change)
    fresh = _prepare(case)
    assert fresh["status"] == "READY" and fresh["groups"] == before["groups"]
    assert _read(case, first)["result"]["grouping_sha256"] == result["grouping_sha256"]


def test_group_grant_insertion_waits_for_fresh_actor_proof(admitted, monkeypatch):
    case = admitted
    command = _partition(case)
    role_id, grant_id = uuid4(), uuid4()
    with Session(case["migrator"]) as fixture, fixture.begin():
        fixture.add(Role(id=role_id, code=role_id.hex, display_name="Synthetic grant opponent", permissions=["project:read"]))
    append = groups._append_group_trio
    held, inserting, release = Event(), Event(), Event()
    pids = {}

    def hold(owner, invocation, partition):
        result = append(owner, invocation, partition)
        pids["group"] = owner.db.connection().connection.driver_connection.info.backend_pid
        held.set()
        assert release.wait(8)
        return result

    monkeypatch.setattr(groups, "_append_group_trio", hold)
    with supplier_writer(case, "grant") as writer, ThreadPoolExecutor(max_workers=2) as threads:
        def insert():
            with writer.begin() as db:
                pids["grant"] = db.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()
                inserting.set()
                db.execute(text("INSERT INTO public.user_roles (id,user_id,role_id,assigned_at,is_active) "
                    "VALUES (:id,:user,:role,:at,true)"), dict(id=grant_id, user=case["actor_id"], role=role_id, at=utc_now()))

        group = threads.submit(_execute, case, command)
        try:
            assert held.wait(8)
            grant = threads.submit(insert)
            assert inserting.wait(2)
            with case["observer"].connect() as db:
                a2._blocked(db, pids["group"], pids["grant"])
            with a2._committed_witness(case, writer_pids=pids.values()) as db:
                assert db.scalar(text("SELECT id FROM public.user_roles WHERE id=:id"), {"id": grant_id}) is None
        finally:
            release.set()
        result = group.result(timeout=8)
        grant.result(timeout=8)
    with a2._committed_witness(case, writer_pids=pids.values()) as db:
        assert db.scalar(text("SELECT id FROM public.user_roles WHERE id=:id"), {"id": grant_id}) == grant_id
    assert result["revision_no"] == 1
    assert _prepare(case)["token"]["expected_invocation_sha256"] != command.expected_invocation_sha256
