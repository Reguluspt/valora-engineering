"""Scoped preparation and internal R004 draft recovery."""

from datetime import timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from sqlalchemy import select

from app.db.mixins import utc_now
from app.db.session import _open_guarded_case_session
from app.modules.project_master_data.application.asset_line_draft_service import stage_asset_line_draft
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import READ_PERMISSION, authorize
from app.modules.project_master_data.application.price_work_authority import (
    IntegratedPriceWork, declare_inputs, line_versions, read_authority, unavailable, verify_invocation,
)
from app.modules.project_master_data.application.price_work_transactions import (
    OwnerOperation, _project_graph, _values, owning_price_work,
)
from app.modules.project_master_data.commands.commit_asset_line_draft import FIELD_HANDLERS, MUTATION_REGISTRY
from app.modules.project_master_data.models import AuditEvent, InlineEditDraft, InlineEditDraftStatus
from app.modules.project_master_data.price_work_models import PriceWorkBusinessCommandReceipt
from app.modules.project_master_data.price_work_schemas import (
    ApplyWorkingValue, OwnerPreparation, PriceWorkPreparation, PriceWorkUnavailable, SaveWorkingDraft,
)


def _wire_value(value):
    return str(value) if isinstance(value, Decimal) else value


def draft_digest(draft):
    return canonical_digest({
        "draft_id": str(draft.id), "field": draft.field_key, "value": draft.draft_value,
        "base": draft.base_value, "base_row_version": draft.base_row_version, "status": draft.status,
        "updated_at": draft.updated_at.astimezone(timezone.utc).isoformat(),
    })


def _drafts(owner, line_id):
    return owner.db.scalars(select(InlineEditDraft).where(
        InlineEditDraft.session_id == owner.actor.workbench_session_id,
        InlineEditDraft.target_type == "ProjectAssetLine",
        InlineEditDraft.target_id == line_id,
    ).order_by(InlineEditDraft.id).execution_options(populate_existing=True)).all()


def _line(owner, line_id, version):
    item = next((row for row in owner.snapshot.lines if row.id == line_id), None)
    if item is None:
        unavailable("price_work_line_unavailable", 404)
    if item.row_version != version:
        unavailable("price_work_line_version_changed")
    return item


def prepare_owner(request: Request, project_id: UUID, workbench_session_id: UUID) -> OwnerPreparation:
    with _open_guarded_case_session() as db, db.begin(), db.no_autoflush:
        if db.get_bind().dialect.name != "postgresql":
            unavailable("price_work_postgresql_required")
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = authorize(db, request, project_id, workbench_id=workbench_session_id, required=READ_PERMISSION)
        inputs = declare_inputs(db, (actor.organization_id, project_id))
        snapshot = read_authority(db, inputs)
        return _owner_token(snapshot, workbench_session_id)


def _owner_token(snapshot, workbench_session_id):
    lines = line_versions(snapshot)
    return OwnerPreparation(
        workbench_session_id=workbench_session_id, expected_epoch=1, expected_policy_row_version=2,
        expected_project_row_version=snapshot.project.row_version, expected_case_version=snapshot.case_version,
        expected_seal_id=snapshot.seal.id, expected_authoritative_set_sha256=snapshot.seal.authoritative_set_sha256,
        expected_membership_version=snapshot.seal.membership_version, expected_line_versions_sha256=canonical_digest(lines),
        line_versions=lines, workbench_current=snapshot.workbench.content_current,
    )


def prepare_price_work(
    request: Request, project_id: UUID, workbench_session_id: UUID,
) -> PriceWorkPreparation | PriceWorkUnavailable:
    with _open_guarded_case_session() as db, db.begin(), db.no_autoflush:
        if db.get_bind().dialect.name != "postgresql":
            unavailable("price_work_postgresql_required")
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = authorize(db, request, project_id, workbench_id=workbench_session_id, required=READ_PERMISSION)
        try:
            projects = _project_graph(db, actor.organization_id, project_id, (), request, actor)
            other = {}
            for project in projects:
                if project != project_id:
                    authorize(db, request, project, workbench_id=None, required=READ_PERMISSION, exact=actor)
                    other[project] = read_authority(db, declare_inputs(db, (actor.organization_id, project)))
            snapshot = read_authority(db, declare_inputs(db, (actor.organization_id, project_id)))
            state = IntegratedPriceWork(db, snapshot, other)
        except HTTPException as conflict:
            if conflict.status_code != 409:
                raise
            reason = conflict.detail["error_code"]
            return PriceWorkUnavailable(
                status="NOT_AVAILABLE" if reason == "price_work_epoch_unavailable" else "BLOCKED",
                reason=reason,
            )
        head = state.confirmation_heads.get(project_id)
        current = state.current_confirmation()
        pairs = state.eligible_pairs()
        covered = {line_id for line_id, _ in pairs}
        write_roles = {rid for rid, perms in actor.roles if "workbench:edit" in perms}
        can_edit = any(rid in write_roles and active and revoked is None for _, rid, active, revoked in actor.grants)
        positive = can_edit and not state.hold() and snapshot.workbench.content_current
        exact = covered == {line.id for line in snapshot.lines}
        valid_prices = all(line.appraised_unit_price is not None and line.appraised_unit_price > 0
                           and line.appraised_currency_id is not None for line in snapshot.lines)
        status = ("BLOCKED" if state.hold() else "COMPLETE" if current else
                  "STALE" if head and (project_id, head.id) not in state.withdrawn else "INCOMPLETE")
        latest = snapshot.workbench.latest
        return PriceWorkPreparation(
            **_owner_token(snapshot, workbench_session_id).model_dump(), status=status,
            workbench_confirmation_id=latest.id if latest else None,
            confirmation_id=head.id if head else None, current_confirmation_id=current.id if current else None,
            covered_line_count=len(covered), selected_pair_count=len(pairs),
            capabilities={
                "register_source": positive, "select": positive,
                "repair": can_edit, "confirm": positive and exact and valid_prices and current is None,
                "withdraw_confirmation": bool(can_edit and head and (project_id, head.id) not in state.withdrawn),
            },
        )


def save_working_draft(request: Request, project_id: UUID, command: SaveWorkingDraft) -> dict:
    command = SaveWorkingDraft.model_validate(command)
    locks = () if command.expected_draft_id is None else (command.expected_draft_id,)
    with owning_price_work(request, project_id, command, OwnerOperation.SAVE_DRAFT, draft_locks=locks) as owner:
        verify_invocation(command, owner.actor, owner.snapshot)
        line = _line(owner, command.line_id, command.expected_row_version)
        draft = next((row for row in _drafts(owner, line.id) if row.field_key == command.field_key), None)
        if ((draft.id if draft else None) != command.expected_draft_id
                or (draft_digest(draft) if draft else None) != command.expected_draft_sha256
                or (draft and draft.status != InlineEditDraftStatus.DRAFT)):
            unavailable("price_work_draft_target_changed")
        initial = _values(draft) if draft is not None else None
        canonical = FIELD_HANDLERS[command.field_key](command.draft_value)
        saved_at, draft, stack = stage_asset_line_draft(
            owner.db, session_id=owner.actor.workbench_session_id, line_id=line.id, field_key=command.field_key,
            draft_value=_wire_value(canonical), base_value=_wire_value(getattr(line, command.field_key)),
            base_version=line.row_version, draft=draft,
        )
        if initial is None:
            owner.ledger.insert(draft, add=False)
        else:
            owner.ledger.update(draft, initial)
        owner.ledger.insert(stack, add=False)
        owner.db.flush()
        result = {"draft_id": str(draft.id), "draft_sha256": draft_digest(draft),
                  "row_version": line.row_version, "saved_at": saved_at.isoformat()}
    return result


def _find_apply_receipt(owner, command, digest):
    receipt = owner.db.scalar(select(PriceWorkBusinessCommandReceipt).where(
        PriceWorkBusinessCommandReceipt.namespace == "asset-line-apply",
        PriceWorkBusinessCommandReceipt.command_id == command.command_id,
    ).execution_options(populate_existing=True))
    if receipt is None:
        return None
    if (receipt.organization_id != owner.actor.organization_id
            or receipt.project_id != owner.snapshot.project.id or receipt.actor_user_id != owner.actor.actor_user_id
            or receipt.contract_version != command.contract_version or receipt.invocation_epoch != 1
            or receipt.result_line_id != command.line_id or receipt.request_sha256 != digest):
        unavailable("price_work_command_reuse_conflict")
    return apply_receipt_outcome(owner.db, receipt) | {"replayed": True}


def _invocation_digest(owner, command):
    return canonical_digest({
        "organization_id": str(owner.actor.organization_id), "actor_user_id": str(owner.actor.actor_user_id),
        "project_id": str(owner.snapshot.project.id), "request": command.model_dump(mode="json"),
    })


def apply_receipt_outcome(db, receipt) -> dict:
    audit = db.scalar(select(AuditEvent).where(
        AuditEvent.id == receipt.audit_id, AuditEvent.organization_id == receipt.organization_id,
        AuditEvent.actor_user_id == receipt.actor_user_id, AuditEvent.entity_id == receipt.result_line_id,
        AuditEvent.event_name == "project.asset_line.draft_committed", AuditEvent.entity_type == "ProjectAssetLine",
        AuditEvent.command_name == "CommitProjectAssetLineDraft",
    ).execution_options(populate_existing=True))
    if (audit is None or audit.created_at != receipt.created_at or not isinstance(audit.payload, dict)
            or audit.payload.get("receipt_id") != str(receipt.id)
            or audit.payload.get("invocation_digest") != receipt.request_sha256
            or audit.payload.get("outcome_digest") != canonical_digest(receipt.outcome_binding)
            or audit.payload.get("auth_incarnation_sha256") != receipt.auth_incarnation_sha256):
        unavailable("price_work_receipt_integrity")
    return dict(receipt.outcome_binding)


def apply_working_value(request: Request, project_id: UUID, command: ApplyWorkingValue) -> dict:
    command = ApplyWorkingValue.model_validate(command)
    locks = tuple(sorted(item.id for item in command.drafts))
    with owning_price_work(request, project_id, command, OwnerOperation.APPLY, draft_locks=locks) as owner:
        digest = _invocation_digest(owner, command)
        recovered = _find_apply_receipt(owner, command, digest)
        if recovered is not None:
            return recovered

        verify_invocation(command, owner.actor, owner.snapshot)
        line = _line(owner, command.line_id, command.expected_row_version)
        drafts = {row.id: row for row in _drafts(owner, line.id)}
        selected = []
        for item in command.drafts:
            draft = drafts.get(item.id)
            if (draft is None or draft.field_key != item.field_key or draft.status != InlineEditDraftStatus.DRAFT
                    or draft.base_row_version != line.row_version or draft_digest(draft) != item.draft_sha256):
                unavailable("price_work_draft_target_changed")
            selected.append(draft)

        before_line, before_project = _values(line), _values(owner.snapshot.project)
        before_values, after_values = {}, {}
        for draft in selected:
            field = draft.field_key
            before_values[field] = _wire_value(getattr(line, field))
            value = FIELD_HANDLERS[field](draft.draft_value["value"])
            MUTATION_REGISTRY[field](line, value)
            after_values[field] = _wire_value(value)

        now, receipt_id, audit_id = utc_now(), uuid4(), uuid4()
        line.row_version += 1
        owner.snapshot.project.row_version += 1
        result = {
            "command_id": str(command.command_id), "receipt_id": str(receipt_id), "line_id": str(line.id),
            "line_row_version": line.row_version, "project_row_version": owner.snapshot.project.row_version,
            "committed_fields": [draft.field_key for draft in selected], "committed_at": now.isoformat(),
        }
        actor = owner.actor
        owner.ledger.update(line, before_line)
        owner.ledger.update(owner.snapshot.project, before_project)
        for draft in selected:
            owner.ledger.delete(draft)
        owner.ledger.insert(AuditEvent(
            id=audit_id, created_at=now, organization_id=actor.organization_id, actor_user_id=actor.actor_user_id,
            command_name="CommitProjectAssetLineDraft", event_name="project.asset_line.draft_committed",
            entity_type="ProjectAssetLine", entity_id=line.id,
            payload={
                "receipt_id": str(receipt_id), "invocation_digest": digest,
                "auth_incarnation_sha256": actor.auth_incarnation_sha256, "outcome_digest": canonical_digest(result),
                "project_id": str(project_id), "session_id": str(actor.workbench_session_id), "invocation_epoch": 1,
                "before_values": before_values, "after_values": after_values,
                "official_current_version": before_line["row_version"], "official_new_version": line.row_version,
            },
        ))
        receipt = PriceWorkBusinessCommandReceipt(
            id=receipt_id, organization_id=actor.organization_id, project_id=project_id,
            namespace="asset-line-apply", command_id=command.command_id, contract_version=command.contract_version,
            operation="apply", invocation_epoch=1, actor_user_id=actor.actor_user_id,
            session_id=actor.workbench_session_id, auth_session_id=actor.auth_session_id,
            auth_incarnation_sha256=actor.auth_incarnation_sha256, expected_policy_row_version=2,
            expected_project_row_version=before_project["row_version"], request_sha256=digest, outcome_version=1,
            outcome_project_row_version=owner.snapshot.project.row_version, audit_id=audit_id, audit_entity_id=line.id,
            created_at=now, invocation_binding=command.model_dump(mode="json"), outcome_binding=result,
            result_line_id=line.id,
        )
        owner.ledger.insert(receipt)
        owner.db.flush()
        result = apply_receipt_outcome(owner.db, receipt)
    return result | {"replayed": False}
