"""Typed inputs for historical admission proof and the Price Work handoff."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from app.modules.project_master_data.nccq_proposal_schemas import ClosedModel, Digest


TermsText = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500, strip_whitespace=True)]


class ComparisonTerms(ClosedModel):
    version: Literal[1]
    currency: Annotated[str, StringConstraints(strict=True, pattern=r"^[A-Z]{3}$")]
    tax: TermsText
    delivery: TermsText
    condition: TermsText
    warranty: TermsText
    payment: TermsText
    limitations: TermsText
    comparison_basis: Literal["same_working_unit_basis"]


class HistoryInvocation(ClosedModel):
    contract_version: Literal["nccq-history-v1"]
    command_id: UUID
    workbench_session_id: UUID


class CaptureObservation(HistoryInvocation):
    operation: Literal["capture_observation"]
    line_id: UUID


class AcceptHistoryResult(HistoryInvocation):
    operation: Literal["accept_result"]
    confirm: Literal[True]
    origin_line_id: UUID
    observation_id: UUID
    identity_decision_id: UUID
    technical_spec_version_id: UUID | None = None
    bundle_id: UUID
    alignment_run_id: UUID
    alignment_id: UUID
    excel_row_id: UUID
    final_result_row_id: UUID
    report_source_id: UUID
    origin_price_confirmation_id: UUID
    origin_seal_id: UUID
    currency_id: UUID
    result_date: date
    amount_column: Annotated[int, Field(strict=True, ge=0, le=100)]


class ProposeHistoryVersion(HistoryInvocation):
    operation: Literal["propose_version"]
    result_id: UUID
    quote_revision_id: UUID
    quote_confirmation_id: UUID
    quote_item_id: UUID
    expected_predecessor_id: UUID | None
    expected_predecessor_origin_id: UUID | None

    @model_validator(mode="after")
    def exact_predecessor(self):
        if (self.expected_predecessor_id is None) != (self.expected_predecessor_origin_id is None):
            raise ValueError("Supply both predecessor identifiers or neither")
        return self


class ChangeHistoryVersion(HistoryInvocation):
    operation: Literal["review_approve", "review_reject", "activate", "withdraw"]
    confirm: Literal[True]
    version_id: UUID
    expected_event_id: UUID
    expected_registry_sha256: Digest
    rationale: TermsText
    superseded_version_id: UUID | None = None
    superseded_origin_id: UUID | None = None

    @model_validator(mode="after")
    def exact_supersession(self):
        if (self.superseded_version_id is None) != (self.superseded_origin_id is None):
            raise ValueError("Supply both superseded identifiers or neither")
        if self.superseded_version_id is not None and self.operation != "activate":
            raise ValueError("Only activation can supersede a previous version")
        return self


HistoryCommand = Annotated[CaptureObservation | AcceptHistoryResult | ProposeHistoryVersion | ChangeHistoryVersion,
                           Field(discriminator="operation")]


class HistorySelection(ClosedModel):
    supplier_id: UUID
    origin_project_id: UUID
    version_id: UUID
    activation_receipt_id: UUID


class HandoffLine(ClosedModel):
    line_id: UUID
    outcome: Literal["MATCH", "NEW", "NO_MATCH", "AMBIGUOUS", "MISSING_PROOF"]
    review_note: TermsText
    observation_id: UUID | None = None
    identity_decision_id: UUID | None = None
    technical_spec_version_id: UUID | None = None
    result_origin_project_id: UUID | None = None
    result_id: UUID | None = None
    selections: Annotated[tuple[HistorySelection, ...], Field(max_length=3)] = ()

    @model_validator(mode="after")
    def exact_lookup(self):
        if self.outcome == "MATCH":
            if None in (self.observation_id, self.identity_decision_id, self.result_origin_project_id, self.result_id):
                raise ValueError("A match requires exact target identity and historic result")
        elif self.result_origin_project_id is not None or self.result_id is not None or self.selections:
            raise ValueError("Only an exact match can bind a historical source")
        if (self.observation_id is None) != (self.identity_decision_id is None):
            raise ValueError("Target observation and identity decision must be supplied together")
        if len({item.supplier_id for item in self.selections}) != len(self.selections):
            raise ValueError("A handoff line can bind a supplier only once")
        return self


class PriceWorkHandoff(ClosedModel):
    version: Literal[1]
    lines: Annotated[tuple[HandoffLine, ...], Field(min_length=1, max_length=150)]

    @model_validator(mode="after")
    def exact_scope(self):
        origins = {item.origin_project_id for line in self.lines for item in line.selections}
        origins.update(line.result_origin_project_id for line in self.lines if line.result_origin_project_id is not None)
        if len({line.line_id for line in self.lines}) != len(self.lines) or len(origins) > 150:
            raise ValueError("The handoff must contain distinct lines and at most 150 historical origins")
        return self
