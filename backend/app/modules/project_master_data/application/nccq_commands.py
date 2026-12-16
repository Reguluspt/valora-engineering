"""Private NCCQ preparation, mutation, historical receipt and DOC-Q inputs."""

from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter
from sqlalchemy import select

from app.core.audit import sanitize_payload
from app.db.mixins import utc_now
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import authorize, read_project
from app.modules.project_master_data.application.nccq_authority import ProposalValue, cell_sha256, projection, snapshot_sha256
from app.modules.project_master_data.application.nccq_history_authority import require, scoped_one
from app.modules.project_master_data.application.nccq_history_transactions import PROJECT_EDIT, PROJECT_READ, fresh_session
from app.modules.project_master_data.application.nccq_transactions import proposal_owner, read_proposal
from app.modules.project_master_data.application.price_work_authority import unavailable
from app.modules.project_master_data.application.supplier_group_authority import scoped_rows
from app.modules.project_master_data.models import AuditEvent, Customer, Supplier
from app.modules.project_master_data.nccq_proposal_models import NccqProposalCell, NccqProposalReceipt, NccqProposalRevision
from app.modules.project_master_data.nccq_proposal_schemas import FillProposal, PatchProposal, ProposalCommand, QuoteDataSnapshot, RefreshProposal, SetPrice, automatic_amounts


def prepare_nccq(session_factory, request, project_id: UUID, workbench_session_id: UUID, storage):
    with session_factory() as db, db.begin(), db.no_autoflush:
        try:
            actor, authority = read_proposal(db, request, project_id, workbench_session_id, storage)
        except HTTPException as conflict:
            if conflict.status_code != 409:
                raise
            reason = conflict.detail.get("error_code") if isinstance(conflict.detail, dict) else "nccq_preparation_held"
            return {"readiness": "HOLD", "reason": reason, "groups": [], "actual_coverage": 0}
        prepared = projection(authority)
        slots = [slot for group in prepared["groups"] for slot in group["slots"]]
        names = {
            str(issuer_id): (display_name or "").strip() or None
            for issuer_id, display_name in db.execute(select(Supplier.id, Supplier.display_name).where(
                Supplier.organization_id == actor.organization_id,
                Supplier.id.in_({UUID(slot["issuer_id"]) for slot in slots}),
            ))
        }
        for slot in slots:
            slot["display_name"] = names.get(slot["issuer_id"])
        return {**prepared, "writable": PROJECT_EDIT <= _permissions(actor)}


def _permissions(actor):
    active_roles = {role_id for _, role_id, active, revoked in actor.grants if active and revoked is None}
    return {permission for role_id, names in actor.roles if role_id in active_roles for permission in names}


def _edit(authority, values, command):
    for operation in command.edits:
        key = operation.position
        position = authority.cells.get(key)
        require(position is not None and cell_sha256(key, authority.values[key]) == operation.expected_cell_sha256,
                "nccq_proposal_cell_changed")
        if isinstance(operation, SetPrice):
            values[key] = ProposalValue("MANUAL", Decimal(operation.amount_vnd), provenance={"version": 1, "origin": "manual"}).saved(position)
        else:
            values[key] = ProposalValue("CLEARED", provenance={"version": 1, "origin": "cleared"}).saved(position)


def _fill(authority, values, command):
    order = next((group for group in authority.groups.groups if group.id == command.group_id), None)
    require(order is not None, "nccq_proposal_group_unavailable")
    slots = [slot.id for slot in order.slots]
    anchors = {entry.line_id: entry.slot_id for entry in command.anchors}
    require(set(anchors.values()) <= set(slots), "nccq_proposal_anchor_invalid")
    for cell in command.targets:
        key = cell.position
        position = authority.cells.get(key)
        require(position is not None and cell_sha256(key, authority.values[key]) == cell.expected_cell_sha256,
                "nccq_proposal_cell_changed")
        if not position.ready_to_fill or values[key].state not in {"EMPTY", "CLEARED"}:
            continue
        values[key] = _default_value(authority, position, slots, anchors.get(position.line_id))


def _default_value(authority, position, slots, anchor=None):
    if position.reuse_history:
        proof = {"version": 1, "origin": "history", "history_material_sha256": position.history_material_sha256}
        return ProposalValue("HISTORY", position.history_amount.quantize(Decimal(1)), history_supplier_id=position.supplier_id,
                             provenance=proof).saved(position)
    amounts = automatic_amounts(position.value)
    require(amounts is not None, "nccq_proposal_automatic_price_unavailable")
    if anchor is None:
        positions = [authority.cells[position.group_id, position.line_id, slot] for slot in slots]
        aligned = [cell.slot_id for cell in positions if cell.history_amount is not None and cell.history_amount == cell.historical_p]
        anchor = aligned[0] if len(aligned) == 1 else slots[0]
    ordered = [anchor, *(slot for slot in slots if slot != anchor)]
    proof = {"version": 1, "origin": "auto", "anchor_slot_id": str(anchor)}
    return ProposalValue("AUTO", amounts[ordered.index(position.slot_id)], provenance=proof).saved(position)


def _refresh(authority, values):
    slot_order = {group.id: [slot.id for slot in group.slots] for group in authority.groups.groups}
    for key, position in authority.cells.items():
        if authority.values[key].state != "STALE" or not position.ready_to_fill:
            continue
        original = values[key]
        if original.state in {"AUTO", "HISTORY"}:
            slots = slot_order[position.group_id]
            stored_anchor = (original.provenance or {}).get("anchor_slot_id")
            anchor = next((slot for slot in slots if str(slot) == stored_anchor), None)
            values[key] = _default_value(authority, position, slots, anchor)


def _values_for_write(authority):
    values = {}
    for key, value in authority.values.items():
        position = authority.cells[key]
        if value.state == "STALE":
            stored = authority.stored[key]
            values[key] = stored if stored.state != "HISTORY" or position.history_handoff else ProposalValue().saved(position)
        else:
            values[key] = value.saved(position)
    return values


def _digest(org, project, actor, command):
    return canonical_digest([1, str(org), str(project), str(actor), command.model_dump(mode="json")])


def _receipt(db, request, project_id, command_id, session_id, command=None):
    actor = authorize(db, request, project_id, workbench_id=None, required=PROJECT_READ)
    fresh_session(db, request, actor)
    scope = (actor.organization_id, project_id)
    read_project(db, *scope)
    prior = db.scalar(scoped_rows(NccqProposalReceipt, scope).where(NccqProposalReceipt.command_id == command_id,
                      NccqProposalReceipt.actor_user_id == actor.actor_user_id))
    if prior is None:
        return None
    require(prior.session_id == session_id and prior.auth_incarnation_sha256 == actor.auth_incarnation_sha256,
            "nccq_proposal_replay_session_changed")
    parsed = TypeAdapter(ProposalCommand).validate_python(prior.invocation_binding)
    require((command is None or parsed == command) and prior.request_sha256 == _digest(*scope, actor.actor_user_id, parsed),
            "nccq_proposal_replay_conflict")
    audit = db.get(AuditEvent, prior.audit_id, populate_existing=True)
    require(audit is not None and (audit.organization_id, audit.entity_id, audit.actor_user_id, audit.event_name, audit.payload) == (
        *scope, actor.actor_user_id, "NccqProposalCommandRecorded", sanitize_payload(prior.outcome_binding)))
    if prior.result_revision_id is not None:
        revision = db.get(NccqProposalRevision, (*scope, prior.result_revision_id), populate_existing=True)
        require(revision is not None and (prior.created_revision_id is None or revision.receipt_id == prior.id))
    return prior.outcome_binding


def read_nccq_proposal_receipt(session_factory, request, project_id, command_id, session_id):
    with session_factory() as db, db.begin():
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        result = _receipt(db, request, project_id, command_id, session_id)
        if result is None:
            unavailable("nccq_proposal_receipt_unavailable", 404)
        return {"result": result}


def execute_nccq_proposal(session_factory, request, project_id, command, storage):
    command = TypeAdapter(ProposalCommand).validate_python(command)
    with session_factory() as db, db.begin():
        replay = _receipt(db, request, project_id, command.command_id, command.token.session_id, command)
        if replay is not None:
            return {**replay, "replayed": True}
    with proposal_owner(session_factory, request, project_id, command, storage) as owner:
        authority = owner.authority
        values = _values_for_write(authority)
        if isinstance(command, PatchProposal):
            _edit(authority, values, command)
        elif isinstance(command, FillProposal):
            _fill(authority, values, command)
        else:
            _refresh(authority, values)
        digest = snapshot_sha256(values)
        prior = authority.head
        changed = digest != prior.snapshot_sha256 if prior else any(value.state != "EMPTY" for value in values.values())
        if isinstance(command, RefreshProposal) and prior is not None:
            changed = changed or prior.current_confirmation_id != authority.token.confirmation_id or prior.group_revision_id != authority.token.group_revision.id
        result = _append(owner, command, values, digest, changed)
        return {**result, "replayed": False}


def _append(owner, command, values, snapshot_digest, changed):
    authority, db = owner.authority, owner.db
    org, project = owner.actor.organization_id, authority.price.snapshot.project.id
    scope = dict(organization_id=org, project_id=project)
    now = utc_now()
    receipt_id, audit_id = uuid4(), uuid4()
    prior_key = authority.token.proposal_revision
    revision_id = uuid4() if changed else prior_key.id
    user_id = owner.actor.actor_user_id
    session_id = owner.actor.workbench_session_id
    outcome = dict(receipt_id=str(receipt_id), command_id=str(command.command_id), operation=command.operation,
                   outcome_kind="CHANGE" if changed else "NOOP", revision_id=str(revision_id) if revision_id else None,
                   revision_no=prior_key.number + int(changed))
    receipt = NccqProposalReceipt(**scope, id=receipt_id, namespace="nccq-proposal", command_id=command.command_id,
        operation=command.operation, contract_version=command.contract_version, actor_user_id=user_id, session_id=session_id,
        auth_incarnation_sha256=owner.actor.auth_incarnation_sha256, epoch=1, expected_revision_id=prior_key.id,
        expected_revision_no=prior_key.number, result_revision_id=revision_id, created_revision_id=revision_id if changed else None,
        outcome_kind=outcome["outcome_kind"], audit_id=audit_id, audit_entity_id=project, request_sha256=_digest(org, project, user_id, command),
        invocation_binding=command.model_dump(mode="json"), outcome_binding=outcome, created_at=now)
    audit = AuditEvent(id=audit_id, organization_id=org, actor_user_id=user_id, entity_type="Project", entity_id=project,
                       event_name="NccqProposalCommandRecorded", command_name="ExecuteNccqProposal",
                       payload=sanitize_payload(outcome), created_at=now)
    owner.ledger.insert(receipt)
    owner.ledger.insert(audit)
    db.flush()
    if changed:
        revision = NccqProposalRevision(**scope, id=revision_id, revision_no=prior_key.number + 1, predecessor_id=prior_key.id,
            predecessor_no=prior_key.number if prior_key.id else None, epoch=1, group_revision_id=authority.token.group_revision.id,
            current_confirmation_id=authority.token.confirmation_id, policy_version=1, snapshot_sha256=snapshot_digest,
            actor_user_id=user_id, session_id=session_id, receipt_id=receipt_id, created_at=now)
        owner.ledger.insert(revision)
        db.flush()
        for (group_id, line_id, slot_id), value in sorted(values.items()):
            position = authority.cells[(group_id, line_id, slot_id)]
            row = NccqProposalCell(**scope, revision_id=revision.id, line_id=line_id, slot_id=slot_id, group_id=group_id,
                group_revision_id=revision.group_revision_id, current_confirmation_id=revision.current_confirmation_id,
                supplier_id=position.supplier_id, state=value.state, amount_vnd=value.amount,
                material_sha256=value.material_sha256, price_sha256=value.price_sha256, terms_sha256=value.terms_sha256,
                history_supplier_id=value.history_supplier_id, provenance=value.provenance or {"version": 1})
            owner.ledger.insert(row)
        db.flush()
    return outcome


def prepare_quote_data_snapshot(session_factory, request, project_id, workbench_session_id, group_id, slot_id, storage):
    with session_factory() as db, db.begin(), db.no_autoflush:
        actor, authority = read_proposal(db, request, project_id, workbench_session_id, storage)
        prepared = projection(authority)
        require(prepared["readiness"] == "PREPARATION_READY", "nccq_snapshot_proposal_held")
        group = next((row for row in prepared["groups"] if row["id"] == str(group_id)), None)
        require(group is not None, "nccq_snapshot_group_unavailable")
        slot = next((row for row in group["slots"] if row["id"] == str(slot_id)), None)
        require(slot is not None, "nccq_snapshot_slot_unavailable")
        project = authority.price.snapshot.project
        customer = scoped_one(db, Customer, id=project.customer_id, organization_id=actor.organization_id)
        supplier = scoped_one(db, Supplier, id=UUID(slot["issuer_id"]), organization_id=actor.organization_id)
        require(customer is not None and customer.status == "active" and supplier is not None and supplier.status == "active")
        available = {"workbook_stt": "UNPROVEN"}
        supplier_contact = {}
        may_read_contact = "master_data:supplier:read" in _permissions(actor)
        for name in ("contact_name", "contact_phone", "contact_email"):
            if may_read_contact:
                supplier_contact[name] = getattr(supplier, name)
            available[f"supplier.{name}"] = ("AVAILABLE" if supplier_contact.get(name) else "MISSING") if may_read_contact else "RESTRICTED"
        details = []
        for line in group["lines"]:
            cell = next(row for row in line["cells"] if row["slot_id"] == str(slot_id))
            line_id = UUID(line["id"])
            position = authority.cells[group_id, line_id, slot_id]
            saved = authority.values[group_id, line_id, slot_id]
            handoff = authority.handoffs[line_id]
            lineage = dict(lookup=handoff.lookup_state, handoff_sha256=handoff.handoff_sha256, identity_sha256=handoff.identity_sha256,
                           spec_sha256=handoff.spec_sha256, terms_sha256=handoff.terms_sha256,
                           material_sha256=position.material_sha256, price_sha256=position.price_sha256,
                           history=position.history_reference if saved.state in {"AUTO", "HISTORY"} else None)
            details.append({**{key: value for key, value in line.items() if key != "cells"},
                            "proposal": {**cell, "provenance": saved.provenance}, "lineage": lineage, "workbook_stt": None})
        for name in ("display_name", "tax_code", "address"):
            available[f"supplier.{name}"] = "AVAILABLE" if getattr(supplier, name) else "MISSING"
        binding = dict(version=1, formatter_version=1, pricing_policy_version=1, organization_id=str(actor.organization_id),
            project=dict(id=str(project.id), name=project.name, version=project.row_version),
            customer=dict(id=str(customer.id), name=customer.legal_name, version=customer.row_version),
            supplier=dict(id=str(supplier.id), name=supplier.legal_name, display_name=supplier.display_name, tax_code=supplier.tax_code,
                          address=supplier.address, version=supplier.row_version, **supplier_contact),
            group_id=str(group_id), slot_id=str(slot_id), preparation=prepared["token"], lines=details,
            field_availability=available, actual_coverage=0)
        return QuoteDataSnapshot(**binding, snapshot_sha256=canonical_digest(binding)).model_dump(mode="json", exclude_unset=True)
