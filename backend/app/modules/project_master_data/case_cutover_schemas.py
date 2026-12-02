"""Internal request and result types for the initial Project case cutover."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

NAMESPACE = "dossier-policy-cutover"
CONTRACT_VERSION = "dossier-policy-cutover-v1"
COHORT_KIND = "SYNTHETIC_NO_QUOTE"

Digest = Annotated[str, Field(strict=True, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class CutoverExpectations(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    expected_policy_mode: Literal["V1"]
    expected_policy_epoch: Annotated[int, Field(strict=True, ge=0, le=0)]
    expected_policy_row_version: Annotated[int, Field(strict=True, ge=1, le=1)]
    expected_project_row_version: Version
    session_id: UUID
    seal_id: UUID
    membership_version: Version
    authoritative_set_sha256: Digest
    line_versions_sha256: Digest
    case_sha256: Digest
    preview_sha256: Digest


class CutoverCommand(CutoverExpectations):
    command_id: UUID
    contract_version: Literal["dossier-policy-cutover-v1"]
    confirm: Literal[True]
    admission_id: UUID
    reason: str = Field(strict=True, min_length=1, max_length=1000)

    @field_validator("confirm", mode="before")
    @classmethod
    def require_explicit_confirmation(cls, value: object) -> object:
        if value is not True:
            raise ValueError("Explicit confirmation is required")
        return value

    @field_validator("reason")
    @classmethod
    def require_plain_reason(cls, value: str) -> str:
        if not value.strip() or not value.isprintable():
            raise ValueError("A plain-text reason is required")
        return value


class CutoverPreview(CutoverExpectations):
    project_id: UUID
    line_versions: tuple[tuple[UUID, Version], ...]
    adoption_sha256: Digest
    cohort_kind: Literal["SYNTHETIC_NO_QUOTE"]
    admission_id: UUID | None


class CutoverOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    project_id: UUID
    command_id: UUID
    receipt_id: UUID
    audit_id: UUID
    outcome_version: Literal[1]
    policy_mode: Literal["V2_ACTIVE"]
    epoch: Literal[1]
    policy_row_version: Literal[2]
    project_row_version: Version
    created_at: datetime


class CutoverExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: CutoverOutcome
    replayed: bool
