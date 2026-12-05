"""Closed internal contracts for Price Work owner invocation and recovery."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

Digest = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(strict=True, gt=0)]
DraftField = Literal["description", "appraised_unit_price"]


class PriceWorkAuthorityToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_epoch: Annotated[int, Field(strict=True, ge=1, le=1)]
    expected_policy_row_version: Annotated[int, Field(strict=True, ge=2, le=2)]
    expected_project_row_version: Version
    expected_case_version: Digest
    expected_seal_id: UUID
    expected_authoritative_set_sha256: Digest
    expected_membership_version: Version
    expected_line_versions_sha256: Digest
    workbench_session_id: UUID


class OwnerInvocation(PriceWorkAuthorityToken):
    command_id: UUID
    confirm: StrictBool

    @field_validator("confirm")
    @classmethod
    def require_human_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Explicit human confirmation is required")
        return value


class SaveWorkingDraft(PriceWorkAuthorityToken):
    contract_version: Literal["asset-line-draft-v2"]
    line_id: UUID
    expected_row_version: Version
    expected_draft_id: UUID | None
    expected_draft_sha256: Digest | None
    field_key: DraftField
    draft_value: str | None = Field(strict=True, max_length=5000)

    @field_validator("expected_draft_sha256")
    @classmethod
    def match_existing_draft(cls, value, info):
        if (info.data.get("expected_draft_id") is None) != (value is None):
            raise ValueError("Expected draft identity and digest are required together")
        return value


class DraftTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    field_key: DraftField
    draft_sha256: Digest


class ApplyWorkingValue(OwnerInvocation):
    contract_version: Literal["asset-line-apply-v2"]
    line_id: UUID
    expected_row_version: Version
    drafts: Annotated[list[DraftTarget], Field(strict=True, min_length=1, max_length=2)]

    @field_validator("drafts")
    @classmethod
    def distinct_drafts(cls, drafts):
        if len({draft.id for draft in drafts}) != len(drafts) or (
            len({draft.field_key for draft in drafts}) != len(drafts)
        ):
            raise ValueError("Draft IDs and fields must be unique")
        return drafts


class OwnerHistoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: Literal["asset-line-review", "asset-workbench", "asset-line-apply", "price-work"]
    command_id: UUID
    contract_version: Literal[
        "asset-line-validation-v2", "asset-line-human-review-v2",
        "asset-workbench-confirmation-v2", "asset-workbench-withdrawal-v2", "asset-line-apply-v2",
        "price-work-source-v2", "price-work-selection-v2", "price-work-source-withdrawal-v2",
        "price-work-confirmation-v2", "price-work-confirmation-withdrawal-v2",
    ]
    expected_epoch: Annotated[int, Field(strict=True, ge=1, le=1)]


class PreparedLineVersion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_id: UUID
    row_version: Version


class OwnerPreparation(PriceWorkAuthorityToken):
    line_versions: list[PreparedLineVersion]
    workbench_current: bool



class PriceWorkPreparation(OwnerPreparation):
    status: Literal["COMPLETE", "INCOMPLETE", "STALE", "BLOCKED"]
    workbench_confirmation_id: UUID | None
    confirmation_id: UUID | None
    current_confirmation_id: UUID | None
    covered_line_count: int
    selected_pair_count: int
    capabilities: dict[str, bool]



class PriceWorkUnavailable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["NOT_AVAILABLE", "BLOCKED"]
    reason: str
