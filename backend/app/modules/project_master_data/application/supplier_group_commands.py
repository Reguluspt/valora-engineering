"""Private prepare, execute and historical read entry points for Group/Trio."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException, Request

from app.db.session import _open_guarded_case_session
from app.modules.project_master_data.application.case_cutover_authority import READ_PERMISSION, authorize, read_project
from app.modules.project_master_data.application.price_work_authority import (
    declare_inputs, integrated_request_digest, read_authority, unavailable,
)
from app.modules.project_master_data.application.price_work_transactions import _project_graph
from app.modules.project_master_data.application.supplier_group_authority import (
    AUDIT_EVENT, authorize_origins, group_readiness, group_state, group_token, price_proof, receipt_audit,
    receipt_outcome, require_admission, revised_groups, snapshot_digests, supplier_catalog,
)
from app.modules.project_master_data.application.supplier_group_transactions import lookup_receipt, owning_group_trio
from app.modules.project_master_data.models import AuditEvent
from app.modules.project_master_data.supplier_group_models import (
    SupplierGroupCommandReceipt, SupplierGroupMember, SupplierGroupRevision, SupplierGroupSlot, SupplierGroupSnapshot,
)
from app.modules.project_master_data.supplier_group_schemas import COMMAND, NAMESPACE, GroupInvocationBinding, GroupReceiptQuery


def _open_read_snapshot(db):
    if db.get_bind().dialect.name != "postgresql":
        unavailable("supplier_group_postgresql_required")
    db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")


def prepare_group_trio(request: Request, project_id: UUID, workbench_session_id: UUID) -> dict:
    with _open_guarded_case_session() as db, db.begin(), db.no_autoflush:
        _open_read_snapshot(db)
        actor = authorize(db, request, project_id, workbench_id=workbench_session_id, required=READ_PERMISSION)
        scope = actor.organization_id, project_id
        try:
            admission = require_admission(db, scope)
            projects = _project_graph(db, scope[0], project_id, (), request, actor)
            snapshots = {key: read_authority(db, declare_inputs(db, (scope[0], key))) for key in projects}
            snapshot = snapshots.pop(project_id)
            proof = price_proof(db, snapshot, snapshots)
            catalog = supplier_catalog(db, scope[0])
            state = group_state(db, scope)
        except HTTPException as conflict:
            if conflict.status_code != 409:
                raise
            return {"status": "HOLD", "reason": conflict.detail["error_code"]}
        action = group_readiness(proof, catalog, state)
        return {
            "status": "READY" if action == "READY" else "HOLD", "next_action": action,
            "token": group_token(actor, admission, proof, catalog, state).model_dump(mode="json"),
            "line_ids": [str(key) for key in sorted(proof.line_digests)],
            "groups": [{"group_id": str(group.id), "group_name": group.name,
                        "line_ids": [str(key) for key, _ in group.lines],
                        "slots": [{"slot_id": str(slot.id), "supplier_id": str(slot.issuer.supplier_id)}
                                  for slot in group.slots]} for group in state.groups],
            "eligible_suppliers": [{"supplier_id": str(issuer.supplier_id), "legal_name": issuer.legal_name}
                                   for issuer in catalog.issuers.values()],
        }


def _authorized_result(db, request, actor, receipt, *, command=None):
    scope = actor.organization_id, receipt.project_id
    replay = group_state(db, scope).history.get(receipt.id)
    if replay is None:
        unavailable("supplier_group_receipt_integrity")
    binding, outcome = replay
    if command is not None and command != binding.command:
        unavailable("supplier_group_command_reuse_conflict")
    authorize_origins(db, request, actor, binding.origin_project_ids)
    return outcome.model_dump(mode="json")


def read_group_trio_receipt(request: Request, project_id: UUID, query: GroupReceiptQuery) -> dict:
    query = GroupReceiptQuery.model_validate(query)
    with _open_guarded_case_session() as db, db.begin(), db.no_autoflush:
        _open_read_snapshot(db)
        actor = authorize(db, request, project_id, workbench_id=None, required=READ_PERMISSION)
        read_project(db, actor.organization_id, project_id)
        receipt = lookup_receipt(db, (actor.organization_id, project_id), actor.actor_user_id, query.command_id)
        if receipt is None:
            unavailable("supplier_group_history_unavailable", 404)
        return {"result": _authorized_result(db, request, actor, receipt)}


def _append_group_trio(owner, command, groups):
    org, project = owner.scope
    scope = {"organization_id": org, "project_id": project}
    receipt_id, audit_id, revision_id = uuid4(), uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    actor = owner.actor
    subject = {**scope, "actor_user_id": actor.actor_user_id, "session_id": actor.workbench_session_id, "created_at": now}
    prior, prior_no = owner.state.revision_identity
    proof = owner.proof
    confirmation = proof.confirmation
    partition_sha, grouping_sha = snapshot_digests(groups)
    revision = SupplierGroupRevision(
        **subject, id=revision_id, epoch=1, predecessor_id=prior, revision_no=prior_no + 1, receipt_id=receipt_id,
        seal_id=confirmation.seal_id, membership_version=confirmation.membership_version, set_sha256=confirmation.set_sha256,
        price_work_confirmation_id=confirmation.id, price_work_sha256=confirmation.semantic_sha256,
        partition_sha256=partition_sha, grouping_sha256=grouping_sha,
    )
    binding = GroupInvocationBinding(command=command, origin_project_ids=list(proof.origins)).model_dump(mode="json")
    receipt = SupplierGroupCommandReceipt(
        **subject, id=receipt_id, namespace=NAMESPACE, command_id=command.command_id,
        contract_version=command.contract_version, operation=command.operation, invocation_epoch=1,
        auth_session_id=actor.auth_session_id, auth_incarnation_sha256=actor.auth_incarnation_sha256,
        request_sha256=integrated_request_digest((org, project, actor.actor_user_id), binding), invocation_binding=binding,
        expected_policy_row_version=2, expected_project_row_version=command.expected_project_row_version,
        expected_group_revision_id=prior, expected_group_revision_no=prior_no, outcome_version=1,
        result_revision_id=revision_id, audit_id=audit_id, audit_entity_id=project,
    )
    outcome = receipt_outcome(receipt, revision, groups).model_dump(mode="json")
    receipt.outcome_binding = outcome
    owner.ledger.insert(receipt)
    owner.db.flush()
    owner.ledger.insert(revision)
    owner.db.flush()
    for ordinal, group in enumerate(groups, 1):
        group_scope = {**scope, "revision_id": revision_id, "group_id": group.id}
        owner.ledger.insert(SupplierGroupSnapshot(**group_scope, group_ordinal=ordinal, group_name=group.name))
    owner.db.flush()
    for group in groups:
        group_scope = {**scope, "revision_id": revision_id, "group_id": group.id}
        for line_id, digest in group.lines:
            owner.ledger.insert(SupplierGroupMember(**group_scope, line_id=line_id,
                price_work_confirmation_id=confirmation.id, grouping_input_sha256=digest))
        for ordinal, slot in enumerate(group.slots, 1):
            issuer = slot.issuer
            owner.ledger.insert(SupplierGroupSlot(**group_scope, slot_ordinal=ordinal, slot_id=slot.id,
                supplier_id=issuer.supplier_id, supplier_row_version=issuer.row_version, legal_key_sha256=issuer.legal_key,
                issuer_sha256=issuer.digest, legal_name_snapshot=issuer.legal_name))
    owner.ledger.insert(AuditEvent(
        id=audit_id, created_at=now, organization_id=org, actor_user_id=actor.actor_user_id, entity_id=project,
        entity_type="Project", command_name=command.operation, event_name=AUDIT_EVENT, payload=receipt_audit(receipt),
    ))
    owner.db.flush()
    return outcome


def execute_group_trio(request: Request, project_id: UUID, command) -> dict:
    command = COMMAND.validate_python(command)
    with owning_group_trio(request, project_id, command) as (db, actor, receipt, owner):
        if receipt is not None:
            return _authorized_result(db, request, actor, receipt, command=command) | {"replayed": True}
        groups = revised_groups(command, owner.proof, owner.catalog, owner.state)
        return _append_group_trio(owner, command, groups) | {"replayed": False}
