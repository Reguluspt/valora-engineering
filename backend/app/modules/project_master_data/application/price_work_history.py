"""No-touch history for exact internal owner family, actor, scope and command."""

from uuid import UUID

from fastapi import Request
from sqlalchemy import select

from app.db.session import _open_guarded_case_session
from app.modules.project_master_data.application.asset_line_proofs import receipt_integrity as line_integrity
from app.modules.project_master_data.application.asset_workbench_authority import receipt_integrity as workbench_integrity
from app.modules.project_master_data.application.case_cutover_authority import READ_PERMISSION, authorize, read_project
from app.modules.project_master_data.application.price_work_authority import unavailable, valid_price_work_receipt
from app.modules.project_master_data.application.price_work_recovery import apply_receipt_outcome
from app.modules.project_master_data.asset_review_line_schemas import LineCommandResultV2
from app.modules.project_master_data.asset_workbench_schemas import WorkbenchCommandResultV2
from app.modules.project_master_data.models import (
    AssetLineDecisionReversal, AssetLineHumanDecision, AssetLineValidationGeneration, AssetReviewCommandReceipt,
    AssetWorkbenchCommandReceipt, AuditEvent, ProjectAssetWorkbenchConfirmation, ProjectAssetWorkbenchWithdrawal,
)
from app.modules.project_master_data.price_work_models import PriceWorkBusinessCommandReceipt
from app.modules.project_master_data.price_work_schemas import OwnerHistoryRequest


def _read_audit(db, receipt, subject):
    return db.scalars(select(AuditEvent).where(
        AuditEvent.id == receipt.audit_id, AuditEvent.entity_id == subject,
        AuditEvent.organization_id == receipt.organization_id, AuditEvent.actor_user_id == receipt.actor_user_id,
    )).all()


def _line_result(db, receipt):
    model = AssetLineValidationGeneration if receipt.contract_version == "asset-line-validation-v2" else AssetLineHumanDecision
    proof = db.scalar(select(model).where(
        model.organization_id == receipt.organization_id, model.project_id == receipt.project_id,
        model.line_id == receipt.line_id, model.receipt_id == receipt.id,
    ))
    if proof is None or not line_integrity(receipt, proof, _read_audit(db, receipt, receipt.line_id)):
        unavailable("price_work_receipt_integrity")
    result = LineCommandResultV2.model_validate(receipt.response_metadata)
    if result.reversal_id is not None and db.scalar(select(AssetLineDecisionReversal.id).where(
        AssetLineDecisionReversal.id == result.reversal_id, AssetLineDecisionReversal.line_id == receipt.line_id,
        AssetLineDecisionReversal.organization_id == receipt.organization_id,
        AssetLineDecisionReversal.project_id == receipt.project_id,
        AssetLineDecisionReversal.successor_decision_id == proof.id,
        AssetLineDecisionReversal.session_id == receipt.session_id,
        AssetLineDecisionReversal.actor_user_id == receipt.actor_user_id,
    )) is None:
        unavailable("price_work_receipt_integrity")
    return result.model_dump(mode="json")


def _workbench_result(db, receipt):
    model = (ProjectAssetWorkbenchConfirmation if receipt.contract_version == "asset-workbench-confirmation-v2"
             else ProjectAssetWorkbenchWithdrawal)
    record = db.scalar(select(model).where(
        model.organization_id == receipt.organization_id, model.project_id == receipt.project_id,
        model.receipt_id == receipt.id,
    ))
    if record is None or not workbench_integrity(record, receipt, _read_audit(db, receipt, receipt.project_id)):
        unavailable("price_work_receipt_integrity")
    return WorkbenchCommandResultV2.model_validate(receipt.response_metadata).model_dump(mode="json")


def read_command_history(request: Request, project_id: UUID, command: OwnerHistoryRequest) -> dict:
    command = OwnerHistoryRequest.model_validate(command)
    model = {"asset-line-review": AssetReviewCommandReceipt, "asset-workbench": AssetWorkbenchCommandReceipt,
             "asset-line-apply": PriceWorkBusinessCommandReceipt, "price-work": PriceWorkBusinessCommandReceipt}.get(command.namespace)
    if model is None:
        unavailable("price_work_history_unavailable", 404)
    with _open_guarded_case_session() as db, db.begin(), db.no_autoflush:
        if db.get_bind().dialect.name != "postgresql":
            unavailable("price_work_postgresql_required")
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = authorize(db, request, project_id, workbench_id=None, required=READ_PERMISSION)
        read_project(db, actor.organization_id, project_id)
        read = select(model).where(
            model.organization_id == actor.organization_id, model.project_id == project_id,
            model.actor_user_id == actor.actor_user_id, model.command_id == command.command_id,
            model.contract_version == command.contract_version, model.invocation_epoch == command.expected_epoch,
        )
        if model is PriceWorkBusinessCommandReceipt:
            read = read.where(model.namespace == command.namespace)
        receipt = db.scalar(read)
        if receipt is None or receipt.invocation_epoch != 1:
            unavailable("price_work_history_unavailable", 404)
        if model is PriceWorkBusinessCommandReceipt:
            if command.namespace == "asset-line-apply":
                return {"result": apply_receipt_outcome(db, receipt)}
            audits = _read_audit(db, receipt, receipt.project_id)
            if len(audits) != 1 or not valid_price_work_receipt(receipt, audits[0]):
                unavailable("price_work_receipt_integrity")
            return {"result": dict(receipt.outcome_binding)}

        if model is AssetReviewCommandReceipt:
            return {"result": _line_result(db, receipt)}
        return {"result": _workbench_result(db, receipt)}
