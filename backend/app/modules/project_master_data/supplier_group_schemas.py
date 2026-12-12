"""Closed internal command, projection and receipt contracts for Group/Trio."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, TypeAdapter, model_validator

from app.modules.project_master_data.price_work_schemas import Digest, Version


NAMESPACE = "supplier-group"
CONTRACT = "supplier-group-v2"
COHORT = "SYNTHETIC_NO_QUOTE_GROUP_TRIO"
MAX_LINES = 150
MAX_SUPPLIERS = 512
Operation = Literal["set_partition", "replace_slot"]


class _ClosedBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")


class GroupTrioToken(_ClosedBinding):
    expected_epoch: Annotated[int, Field(strict=True, ge=1, le=1)]
    expected_policy_row_version: Annotated[int, Field(strict=True, ge=2, le=2)]
    expected_project_row_version: Version
    expected_group_revision_id: UUID | None
    expected_group_revision_no: Annotated[int, Field(strict=True, ge=0)]
    workbench_session_id: UUID
    expected_invocation_sha256: Digest

    @model_validator(mode="after")
    def coherent_revision(self):
        if (self.expected_group_revision_no == 0) != (self.expected_group_revision_id is None):
            raise ValueError("Expected a complete Group revision identity")
        return self


class _GroupCommand(GroupTrioToken):
    contract_version: Literal["supplier-group-v2"]
    command_id: UUID
    confirm: StrictBool

    @model_validator(mode="after")
    def explicitly_confirmed(self):
        if not self.confirm:
            raise ValueError("Explicit operator confirmation is required")
        return self


class GroupAssignment(_ClosedBinding):
    group_id: UUID
    group_name: Annotated[str, Field(strict=True, min_length=1, max_length=255)]
    line_ids: Annotated[list[UUID], Field(strict=True, min_length=1, max_length=MAX_LINES)]
    # Only new groups receive an explicit ordered trio. Existing slots are retained by identity.
    new_supplier_ids: Annotated[list[UUID], Field(strict=True, min_length=3, max_length=3)] | None

    @model_validator(mode="after")
    def validate_assignment(self):
        if not self.group_name.strip() or len(set(self.line_ids)) != len(self.line_ids):
            raise ValueError("A named group requires distinct official lines")
        if self.new_supplier_ids is not None and len(set(self.new_supplier_ids)) != 3:
            raise ValueError("A new group requires three distinct suppliers")
        return self


class SetPartition(_GroupCommand):
    operation: Literal["set_partition"]
    groups: Annotated[list[GroupAssignment], Field(strict=True, min_length=1, max_length=MAX_LINES)]

    @model_validator(mode="after")
    def bound_partition(self):
        lines = [line for group in self.groups for line in group.line_ids]
        if len(lines) > MAX_LINES or len(set(lines)) != len(lines):
            raise ValueError("The partition requires at most 150 distinct official lines")
        if len({group.group_id for group in self.groups}) != len(self.groups):
            raise ValueError("A group can appear only once in a partition")
        return self


class ReplaceSlot(_GroupCommand):
    operation: Literal["replace_slot"]
    group_id: UUID
    slot_id: UUID
    supplier_id: UUID


GroupTrioCommand = Annotated[SetPartition | ReplaceSlot, Field(discriminator="operation")]
COMMAND = TypeAdapter(GroupTrioCommand)


class GroupReceiptQuery(_ClosedBinding):
    command_id: UUID


class GroupInvocationBinding(_ClosedBinding):
    command: GroupTrioCommand
    origin_project_ids: list[UUID]

    @model_validator(mode="after")
    def canonical_origins(self):
        if self.origin_project_ids != sorted(set(self.origin_project_ids)):
            raise ValueError("Expected a sorted unique set of origin projects")
        return self


class GroupOutcome(_ClosedBinding):
    project_id: UUID
    command_id: UUID
    receipt_id: UUID
    contract_version: Literal["supplier-group-v2"]
    operation: Operation
    epoch: Annotated[int, Field(strict=True, ge=1, le=1)]
    revision_id: UUID
    revision_no: Version
    seal_id: UUID
    membership_version: Version
    set_sha256: Digest
    price_work_confirmation_id: UUID
    price_work_sha256: Digest
    partition_sha256: Digest
    grouping_sha256: Digest
    snapshot_sha256: Digest
    committed_at: str
