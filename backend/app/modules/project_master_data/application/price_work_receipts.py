"""Read the internal cutover receipt within its exact actor and Project scope."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.project_master_data.application.case_cutover_authority import CutoverIdentity
from app.modules.project_master_data.case_cutover_schemas import NAMESPACE, CutoverOutcome
from app.modules.project_master_data.price_work_receipt_models import PriceWorkCommandReceipt


def scoped_cutover_receipt(db: Session, identity: CutoverIdentity, project_id: UUID,
                    command_id: UUID) -> PriceWorkCommandReceipt | None:
    return db.scalar(select(PriceWorkCommandReceipt).filter_by(
        organization_id=identity.organization_id, project_id=project_id,
        actor_user_id=identity.actor_user_id, namespace=NAMESPACE, command_id=command_id,
    ).execution_options(populate_existing=True))


def receipt_outcome(receipt: PriceWorkCommandReceipt) -> CutoverOutcome:
    return CutoverOutcome(
        project_id=receipt.project_id, command_id=receipt.command_id,
        receipt_id=receipt.id, audit_id=receipt.audit_id,
        outcome_version=receipt.outcome_version, policy_mode=receipt.outcome_policy_mode,
        epoch=receipt.outcome_epoch, policy_row_version=receipt.outcome_policy_row_version,
        project_row_version=receipt.outcome_project_row_version, created_at=receipt.created_at,
    )


def admission_consumed(db: Session, *, organization_id: UUID, project_id: UUID, admission_id: UUID) -> bool:
    return db.scalar(select(PriceWorkCommandReceipt.id).filter_by(
        organization_id=organization_id, project_id=project_id, admission_id=admission_id,
    )) is not None
