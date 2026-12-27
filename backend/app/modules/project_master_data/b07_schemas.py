from typing import Literal
from uuid import UUID

from pydantic import Field

from .nccq_proposal_schemas import ClosedModel, Digest, ProposalToken


class PriceEdit(ClosedModel):
    line_id: UUID
    unit_price_vnd: str = Field(min_length=1, max_length=37)


class ConfirmSupplierPrices(ClosedModel):
    command_id: UUID
    token: ProposalToken
    group_id: UUID
    slot_id: UUID
    admitted_receipt_id: UUID
    expected_sent_snapshot_sha256: Digest
    expected_return_revision_id: UUID
    expected_grid_sha256: Digest
    acknowledged: Literal[True]
    edits: tuple[PriceEdit, ...] = Field(max_length=150)
