"""Closed NCCQ proposal commands and price calculations."""

from decimal import Decimal, ROUND_FLOOR
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Digest = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
Vnd = Annotated[str, StringConstraints(strict=True, pattern=r"^[1-9][0-9]{0,17}$")]
Version = Annotated[int, Field(strict=True, ge=1)]
MaximumVnd = Decimal("999999999999999999")


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RevisionKey(ClosedModel):
    id: UUID | None
    number: Annotated[int, Field(strict=True, ge=0)]

    @model_validator(mode="after")
    def exact_root(self):
        if (self.id is None) != (self.number == 0):
            raise ValueError("An empty proposal revision uses number zero")
        return self


class ProposalToken(ClosedModel):
    auth_incarnation_sha256: Digest
    session_id: UUID
    session_row_version: Version
    epoch: Literal[1]
    policy_row_version: Version
    project_row_version: Version
    seal_id: UUID
    confirmation_id: UUID
    group_revision: RevisionKey
    proposal_revision: RevisionKey
    supplier_sha256: Digest
    material_sha256: Digest
    handoff_sha256: Digest


class CellKey(ClosedModel):
    group_id: UUID
    line_id: UUID
    slot_id: UUID
    expected_cell_sha256: Digest

    @property
    def position(self):
        return self.group_id, self.line_id, self.slot_id


class SetPrice(CellKey):
    action: Literal["set"]
    amount_vnd: Vnd


class ClearPrice(CellKey):
    action: Literal["clear"]


CellEdit = Annotated[SetPrice | ClearPrice, Field(discriminator="action")]


def exact_group(group, cells):
    if any(cell.group_id != group for cell in cells) or len({cell.position for cell in cells}) != len(cells):
        raise ValueError("A command requires distinct cells in its selected group")


class ProposalInvocation(ClosedModel):
    contract_version: Literal["nccq-proposal-v1"]
    command_id: UUID
    token: ProposalToken


class PatchProposal(ProposalInvocation):
    operation: Literal["patch"]
    group_id: UUID
    edits: Annotated[tuple[CellEdit, ...], Field(min_length=1, max_length=450)]

    @model_validator(mode="after")
    def exact_cells(self):
        exact_group(self.group_id, self.edits)
        return self


class FillAnchor(ClosedModel):
    line_id: UUID
    slot_id: UUID


class FillProposal(ProposalInvocation):
    operation: Literal["fill"]
    group_id: UUID
    targets: Annotated[tuple[CellKey, ...], Field(min_length=1, max_length=450)]
    anchors: Annotated[tuple[FillAnchor, ...], Field(max_length=150)] = ()

    @model_validator(mode="after")
    def exact_cells(self):
        exact_group(self.group_id, self.targets)
        lines = {target.line_id for target in self.targets}
        if len({anchor.line_id for anchor in self.anchors}) != len(self.anchors) or any(
            anchor.line_id not in lines for anchor in self.anchors
        ):
            raise ValueError("At most one visible anchor is permitted per selected line")
        return self


class RefreshProposal(ProposalInvocation):
    operation: Literal["refresh"]


ProposalCommand = Annotated[PatchProposal | FillProposal | RefreshProposal, Field(discriminator="operation")]


class SnapshotParty(ClosedModel):
    id: UUID
    name: str
    version: Version


class SnapshotSupplier(SnapshotParty):
    display_name: str | None
    tax_code: str | None
    address: str | None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None


class SnapshotHistory(ClosedModel):
    origin_project_id: UUID
    version_id: UUID
    activation_receipt_id: UUID
    result_id: UUID
    material_sha256: Digest


class SnapshotLineage(ClosedModel):
    lookup: Literal["NEW", "MATCH"]
    handoff_sha256: Digest
    identity_sha256: Digest
    spec_sha256: Digest
    terms_sha256: Digest
    material_sha256: Digest
    price_sha256: Digest
    history: SnapshotHistory | None


class ManualProvenance(ClosedModel):
    version: Literal[1]
    origin: Literal["manual"]


class AutomaticProvenance(ClosedModel):
    version: Literal[1]
    origin: Literal["auto"]
    anchor_slot_id: UUID


class HistoryProvenance(ClosedModel):
    version: Literal[1]
    origin: Literal["history"]
    history_material_sha256: Digest


class SnapshotProposal(ClosedModel):
    slot_id: UUID
    supplier_id: UUID
    state: Literal["AUTO", "HISTORY", "MANUAL"]
    amount_vnd: Vnd
    sha256: Digest
    fillable: bool
    provenance: Annotated[ManualProvenance | AutomaticProvenance | HistoryProvenance, Field(discriminator="origin")]


class SnapshotLine(ClosedModel):
    id: UUID
    name: str
    specification: str
    unit: str
    quantity: str
    working_price: str
    proposal: SnapshotProposal
    lineage: SnapshotLineage
    workbook_stt: None


class QuoteDataSnapshot(ClosedModel):
    version: Literal[1]
    formatter_version: Literal[1]
    pricing_policy_version: Literal[1]
    organization_id: UUID
    project: SnapshotParty
    customer: SnapshotParty
    supplier: SnapshotSupplier
    group_id: UUID
    slot_id: UUID
    preparation: ProposalToken
    lines: Annotated[tuple[SnapshotLine, ...], Field(min_length=1, max_length=150)]
    field_availability: dict[str, Literal["AVAILABLE", "MISSING", "RESTRICTED", "UNPROVEN"]]
    actual_coverage: Literal[0]
    snapshot_sha256: Digest


def automatic_amounts(p: Decimal) -> tuple[Decimal, Decimal, Decimal] | None:
    """Return anchor and two bounded proposals on the exact one-dong lattice."""
    if not p.is_finite() or p <= 0 or p != p.to_integral_value() or p > Decimal("9999999999999.99"):
        return None
    anchor = p.quantize(Decimal(1))
    lower = anchor + 1
    upper = (p * Decimal("1.15")).to_integral_value(rounding=ROUND_FLOOR)
    if lower > upper:
        return None
    first = (p * Decimal("1.05")).to_integral_value(rounding=ROUND_FLOOR)
    second = (p * Decimal("1.10")).to_integral_value(rounding=ROUND_FLOOR)
    return anchor, min(upper, max(lower, first)), min(upper, max(lower, second))
