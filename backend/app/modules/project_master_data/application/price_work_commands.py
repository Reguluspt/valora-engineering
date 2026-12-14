"""Internal typed Price Work and recovery commands."""

from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Request
from sqlalchemy import select
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.project_master_data.price_work_schemas import Digest, OwnerInvocation, Version

from app.modules.project_master_data.application.asset_review_line_commands import execute_line_v2
from app.modules.project_master_data.application.asset_workbench_commands import execute_workbench_v2
from app.db.mixins import utc_now
from app.modules.project_master_data.application.price_evidence_authority import scaled_sum
from app.modules.project_master_data.application.price_work_authority import (
    IntegratedPriceWork, canonical_digest, confirmation_digest, integrated_request_digest, portion_matches, semantic_line,
    unavailable, valid_price_work_receipt, verify_invocation,
)
from app.modules.project_master_data.application.price_work_transactions import OwnerOperation, _values, owning_price_work
from app.modules.project_master_data.models import AuditEvent
from app.modules.project_master_data.price_work_models import (
    PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair,
    PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput, PriceWorkSourceRetirement, PriceWorkSourceRevision,
)
from app.modules.project_master_data.asset_review_line_schemas import DecideAssetLineReviewV2, ValidateAssetLineV2
from app.modules.project_master_data.asset_workbench_schemas import ConfirmAssetWorkbenchV2, WithdrawAssetWorkbenchV2


def validate_asset_line_v2(
    request: Request, project_id: UUID, line_id: UUID, command: ValidateAssetLineV2,
) -> dict:
    command = ValidateAssetLineV2.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.VALIDATE) as owner:
        result = execute_line_v2(owner, command, line_id)
    return result


def decide_asset_line_review_v2(
    request: Request, project_id: UUID, line_id: UUID, command: DecideAssetLineReviewV2,
) -> dict:
    command = DecideAssetLineReviewV2.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.DECIDE) as owner:
        result = execute_line_v2(owner, command, line_id)
    return result


def confirm_asset_workbench_v2(request: Request, project_id: UUID, command: ConfirmAssetWorkbenchV2) -> dict:
    command = ConfirmAssetWorkbenchV2.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.CONFIRM_WORKBENCH) as owner:
        result = execute_workbench_v2(owner, command)
    return result


def withdraw_asset_workbench_v2(request: Request, project_id: UUID, command: WithdrawAssetWorkbenchV2) -> dict:
    command = WithdrawAssetWorkbenchV2.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.WITHDRAW_WORKBENCH) as owner:
        result = execute_workbench_v2(owner, command)
    return result



# A10 shares the typed canonical material primitives; V2 has its own admission
# envelope and does not inherit the legacy review scheduling fields.
from app.modules.project_master_data.price_evidence_schemas import (  # noqa: E402
    Amount, Date, Material, ObservedValue, Reference, Text, UTC, UnitPriceExplanation,
)


class RetainedPriceSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["internet_survey", "unit_price_explanation"]
    origin: Text
    reference: Reference | None
    locator: Text
    effective_date: Date | None
    unknown_date_reason: Text | None
    captured_at: UTC
    capture_method: Literal["manual_transcription", "authored_explanation"]
    retained_text: Material
    limitations: Text
    value: ObservedValue
    explanation: UnitPriceExplanation | None

    @model_validator(mode="after")
    def validate_material(self):
        import re

        if (self.effective_date is None) != (self.unknown_date_reason is not None) or re.fullmatch(
            r"https?://\S+|[\d\s.,]+", self.retained_text
        ):
            raise ValueError("Retained material and a factual date or unknown-date reason are required")
        if self.category == "internet_survey":
            if self.reference is None or self.explanation is not None or self.capture_method != "manual_transcription":
                raise ValueError("Internet survey provenance is incomplete")
        elif (self.explanation is None or self.capture_method != "authored_explanation"
                or self.value.amount != self.explanation.proposed_basis_value or self.value.range_upper is not None
                or self.value.currency != self.explanation.currency or self.value.unit_basis != self.explanation.units):
            raise ValueError("Explanation value, currency and units must agree")
        return self


class SourceOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    source_id: UUID
    revision_id: UUID
    material_sha256: Digest


class RegisterPriceWorkSource(OwnerInvocation):
    contract_version: Literal["price-work-source-v2"]
    operation: Literal["register", "correct", "reuse"]
    source_id: UUID
    expected_predecessor_id: UUID | None
    related_observation_id: UUID | None
    material: RetainedPriceSource | None
    origin: SourceOrigin | None
    provenance: Literal["MATCHED", "NO_MATCH", "ATTENTION"]
    correction_reason: Text | None

    @model_validator(mode="after")
    def exact_operation(self):
        if self.operation == "reuse":
            if (self.origin is None or self.material is not None or self.expected_predecessor_id is not None
                    or self.correction_reason is not None or self.related_observation_id is not None):
                raise ValueError("Reuse requires an exact origin and a new target stream")
        elif self.material is None or self.origin is not None:
            raise ValueError("Authored material is required for local source revisions")
        elif self.operation == "correct":
            if self.expected_predecessor_id is None or self.correction_reason is None or self.related_observation_id is not None:
                raise ValueError("Correction requires the current revision and a reason")
        elif self.expected_predecessor_id is not None or self.correction_reason is not None:
            raise ValueError("A new observation starts a new stream")
        return self


class SelectedPortion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locator: Text
    amount: Amount
    currency: str = Field(pattern=r"^[A-Z]{3}$", strict=True)
    unit_basis: Text
    quantity_basis: Amount
    limitations: Text


class ChangePriceWorkSelection(OwnerInvocation):
    contract_version: Literal["price-work-selection-v2"]
    operation: Literal["select", "exclude", "raise_concern", "resolve_concern"]
    line_id: UUID
    source_id: UUID
    source_revision_id: UUID
    expected_predecessor_id: UUID | None
    resolved_concern_id: UUID | None
    portion: SelectedPortion | None
    applicability_as_of: Date | None
    rationale: Text

    @model_validator(mode="after")
    def exact_operation(self):
        if (self.portion is not None) != (self.operation == "select"):
            raise ValueError("Only selection records an exact selected portion")
        if (self.resolved_concern_id is not None) != (self.operation == "resolve_concern"):
            raise ValueError("Resolution requires the exact unresolved concern")
        return self


class WithdrawPriceWorkSource(OwnerInvocation):
    contract_version: Literal["price-work-source-withdrawal-v2"]
    source_revision_id: UUID
    reason: Text


class HumanPriceAttestation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_id: UUID
    row_version: Version
    official_p: Amount
    currency_id: UUID | None
    selection_ids: Annotated[list[UUID], Field(strict=True, min_length=1)]
    attestation: Text

    @model_validator(mode="after")
    def positive_distinct(self):
        if self.official_p <= Decimal(0) or len(self.selection_ids) != len(set(self.selection_ids)):
            raise ValueError("Attest a positive price and distinct exact source relationships")
        return self


class ConfirmPriceWork(OwnerInvocation):
    contract_version: Literal["price-work-confirmation-v2"]
    expected_predecessor_id: UUID | None
    expected_workbench_confirmation_id: UUID
    lines: Annotated[list[HumanPriceAttestation], Field(strict=True, min_length=1)]

    @field_validator("lines")
    @classmethod
    def exact_membership(cls, lines):
        if len({line.line_id for line in lines}) != len(lines):
            raise ValueError("Duplicate sealed member")
        return lines


class WithdrawPriceWorkConfirmation(OwnerInvocation):
    contract_version: Literal["price-work-confirmation-withdrawal-v2"]
    confirmation_id: UUID
    reason: Text


def _subject(owner, receipt_id, now):
    return {"organization_id": owner.actor.organization_id, "project_id": owner.snapshot.project.id,
            "actor_user_id": owner.actor.actor_user_id, "session_id": owner.actor.workbench_session_id,
            "epoch": 1, "receipt_id": receipt_id, "created_at": now}


def _recovered_receipt(owner, command, digest):
    receipt = owner.db.scalar(select(PriceWorkBusinessCommandReceipt).where(
        PriceWorkBusinessCommandReceipt.namespace == "price-work",
        PriceWorkBusinessCommandReceipt.command_id == command.command_id,
    ))
    if receipt is None:
        return None
    if (receipt.organization_id != owner.actor.organization_id or receipt.project_id != owner.snapshot.project.id
            or receipt.actor_user_id != owner.actor.actor_user_id or receipt.request_sha256 != digest
            or receipt.contract_version != command.contract_version or receipt.invocation_epoch != 1):
        unavailable("price_work_command_reuse_conflict")
    audit = owner.db.scalar(select(AuditEvent).where(AuditEvent.id == receipt.audit_id,
        AuditEvent.organization_id == receipt.organization_id, AuditEvent.entity_id == receipt.project_id))
    if not valid_price_work_receipt(receipt, audit):
        unavailable("price_work_receipt_integrity")
    return dict(receipt.outcome_binding) | {"replayed": True}


def _store(owner, command, operation, outcome_column, outcome_id, records, receipt_id, now):
    project = owner.snapshot.project
    invocation = command.model_dump(mode="json")
    digest = integrated_request_digest((owner.actor.organization_id, project.id, owner.actor.actor_user_id), invocation)
    audit_id = uuid4()
    result = {"project_id": str(project.id), "command_id": str(command.command_id), "receipt_id": str(receipt_id),
              "contract_version": command.contract_version, "operation": operation, "epoch": 1,
              "result_id": str(outcome_id), "project_row_version": project.row_version + 1, "committed_at": now.isoformat()}
    receipt = PriceWorkBusinessCommandReceipt(
        id=receipt_id, organization_id=owner.actor.organization_id, project_id=project.id,
        namespace="price-work", command_id=command.command_id, contract_version=command.contract_version,
        operation=operation, invocation_epoch=1, actor_user_id=owner.actor.actor_user_id,
        session_id=owner.actor.workbench_session_id, auth_session_id=owner.actor.auth_session_id,
        auth_incarnation_sha256=owner.actor.auth_incarnation_sha256, expected_policy_row_version=2,
        expected_project_row_version=project.row_version, request_sha256=digest, outcome_version=1,
        outcome_project_row_version=project.row_version + 1, audit_id=audit_id, audit_entity_id=project.id,
        created_at=now, invocation_binding=invocation, outcome_binding=result, **{outcome_column: outcome_id},
    )
    with owner.ledger.reserve():
        owner.ledger.insert(receipt)
        owner.db.flush()
    initial = _values(project)
    project.row_version += 1
    owner.ledger.update(project, initial)
    owner.ledger.insert(AuditEvent(
        id=audit_id, created_at=now, organization_id=owner.actor.organization_id, actor_user_id=owner.actor.actor_user_id,
        entity_id=project.id, entity_type="Project", command_name=operation, event_name="ProjectPriceWorkCommandCommitted",
        payload={"receipt_id": str(receipt_id), "invocation_digest": digest, "invocation_epoch": 1,
                 "outcome_digest": canonical_digest(result), "contract_version": command.contract_version,
                 "auth_incarnation_sha256": owner.actor.auth_incarnation_sha256},
    ))
    # Parents are flushed first for the exact immutable child foreign keys.
    for batch in records:
        for row in batch:
            owner.ledger.insert(row)
        owner.db.flush()
    return result | {"replayed": False}


def _authoring_state(owner, command):
    owner.check()
    digest = integrated_request_digest(
        (owner.actor.organization_id, owner.snapshot.project.id, owner.actor.actor_user_id),
        command.model_dump(mode="json"),
    )
    outcome = _recovered_receipt(owner, command, digest)
    if outcome is not None:
        return None, outcome
    verify_invocation(command, owner.actor, owner.snapshot)
    return IntegratedPriceWork(owner.db, owner.snapshot, owner.origins), None


def register_price_work_source(request: Request, project_id: UUID, command: RegisterPriceWorkSource) -> dict:
    command = RegisterPriceWorkSource.model_validate(command)
    if command.origin is not None:
        deps = ((command.origin.project_id, command.origin.revision_id),)
    elif command.material is not None and command.material.explanation is not None:
        deps = tuple((project_id, item.evidence_revision_id) for item in command.material.explanation.inputs)
    else:
        deps = ()
    with owning_price_work(request, project_id, command, OwnerOperation.SOURCE, source_dependencies=deps) as owner:
        state, replay = _authoring_state(owner, command)
        if replay is not None:
            return replay
        state.require_positive_owner_proof()
        head = state.source_heads.get((project_id, command.source_id))
        if command.expected_predecessor_id != (head.id if head else None):
            unavailable("price_work_source_version_changed")
        if command.related_observation_id is not None:
            related = state.source(project_id, command.related_observation_id)
            if related is None or related.source_id == command.source_id or related.category != command.material.category:
                unavailable("price_work_related_observation_unavailable")
        now, receipt_id, revision_id = utc_now(), uuid4(), uuid4()
        material_binding, origin = None, {}
        inputs = []
        if command.origin is not None:
            if command.origin.project_id == project_id:
                unavailable("price_work_origin_scope_unavailable")
            source = state.source(command.origin.project_id, command.origin.revision_id)
            proof = state.source_proof(command.origin.project_id, command.origin.revision_id)
            if (source is None or proof is None or source.source_id != command.origin.source_id
                    or source.material_sha256 != command.origin.material_sha256
                    or command.provenance != "MATCHED"):
                unavailable("price_work_origin_unavailable")
            material = proof.material
            digest = source.material_sha256
            origin = {"origin_project_id": source.project_id, "origin_source_id": source.source_id,
                      "origin_revision_id": source.id, "origin_material_sha256": source.material_sha256}
        else:
            material = command.material
            if head is not None and ((project_id, head.id) in state.retirements or head.category != material.category):
                unavailable("price_work_source_version_changed")
            material_binding = material.model_dump(mode="json")
            digest = canonical_digest(material_binding)
            if material.explanation:
                terms = []
                for term in material.explanation.inputs:
                    proof = state.source_proof(project_id, term.evidence_revision_id)
                    if (proof is None or proof.material.value.currency != material.value.currency
                            or proof.material.value.unit_basis != material.value.unit_basis
                            or proof.material.value.range_upper is not None):
                        unavailable("price_work_source_input_unavailable")
                    terms.append((proof.material.value.amount, term.coefficient))
                    inputs.append(PriceWorkSourceInput(
                        organization_id=owner.actor.organization_id, project_id=project_id,
                        source_revision_id=revision_id, input_revision_id=term.evidence_revision_id,
                        coefficient=term.coefficient,
                    ))
                if scaled_sum(terms) != material.explanation.proposed_basis_value:
                    unavailable("price_work_explanation_value_mismatch")
        row = PriceWorkSourceRevision(
            **_subject(owner, receipt_id, now), id=revision_id, source_id=command.source_id,
            source_version=head.source_version + 1 if head else 1, predecessor_id=head.id if head else None,
            related_observation_id=command.related_observation_id, category=material.category,
            origin_kind="REUSE" if origin else "LOCAL", material_binding=material_binding,
            material_sha256=digest, captured_at=material.captured_at, effective_date=material.effective_date,
            unknown_date_reason=material.unknown_date_reason, provenance=command.provenance,
            correction_reason=command.correction_reason, **origin,
        )
        result = _store(owner, command, command.operation, "result_source_revision_id", revision_id,
                        ([row], inputs), receipt_id, now)
        after = IntegratedPriceWork(owner.db, owner.snapshot, owner.origins)
        if command.provenance != "ATTENTION" and after.source_proof(project_id, revision_id) is None:
            unavailable("price_work_source_integrity")
    return result


def change_price_work_selection(request: Request, project_id: UUID, command: ChangePriceWorkSelection) -> dict:
    command = ChangePriceWorkSelection.model_validate(command)
    operation = OwnerOperation.SELECTION if command.operation == "select" else OwnerOperation.REPAIR_SELECTION
    dependencies = ((project_id, command.source_revision_id),) if command.operation == "select" else ()
    with owning_price_work(request, project_id, command, operation, source_dependencies=dependencies) as owner:
        state, replay = _authoring_state(owner, command)
        if replay is not None:
            return replay
        line = next((line for line in owner.snapshot.lines if line.id == command.line_id), None)
        source = state.source(project_id, command.source_revision_id)
        if line is None or source is None or source.source_id != command.source_id:
            unavailable("price_work_selection_target_unavailable", 404)
        prior = state.selection_heads.get((project_id, line.id, source.source_id))
        if (prior.id if prior else None) != command.expected_predecessor_id:
            unavailable("price_work_selection_version_changed")
        if command.operation == "resolve_concern":
            key = project_id, command.resolved_concern_id
            concern = state.concerns.get(key)
            if (concern is None or key in state.resolved or concern.line_id != line.id
                    or concern.source_id != source.source_id or concern.source_revision_id != source.id):
                unavailable("price_work_concern_target_changed")
        if command.operation == "select":
            state.require_positive_owner_proof()
            proof = state.source_proof(project_id, source.id)
            if proof is None or not portion_matches(owner.snapshot, line, proof.material.value, command.portion):
                unavailable("price_work_selection_ineligible")
        now, receipt_id, selection_id = utc_now(), uuid4(), uuid4()
        portion = command.portion.model_dump(mode="json") if command.portion else None
        semantic = semantic_line(owner.snapshot, line)
        row = PriceWorkSelection(
            **_subject(owner, receipt_id, now), id=selection_id, seal_id=owner.snapshot.seal.id,
            line_id=line.id, source_id=source.source_id, source_revision_id=source.id,
            selection_version=prior.selection_version + 1 if prior else 1, predecessor_id=prior.id if prior else None,
            kind={"select": "SELECTED", "exclude": "EXCLUDED", "raise_concern": "CONCERN",
                  "resolve_concern": "RESOLVED"}[command.operation],
            resolved_concern_id=command.resolved_concern_id, portion_binding=portion,
            portion_sha256=canonical_digest(portion) if portion else None, rationale=command.rationale,
            applicability_as_of=command.applicability_as_of, line_semantic_sha256=semantic,
            selection_sha256=canonical_digest({"invocation": command.model_dump(mode="json"), "line_semantic": semantic}),
        )
        result = _store(owner, command, command.operation, "result_selection_id", selection_id, ([row],), receipt_id, now)
        IntegratedPriceWork(owner.db, owner.snapshot, owner.origins)
    return result


def withdraw_price_work_source(request: Request, project_id: UUID, command: WithdrawPriceWorkSource) -> dict:
    command = WithdrawPriceWorkSource.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.RETIRE_SOURCE) as owner:
        state, replay = _authoring_state(owner, command)
        if replay is not None:
            return replay
        target = state.source(project_id, command.source_revision_id)
        if (target is None or state.source_heads.get((project_id, target.source_id)) is not target
                or (project_id, target.id) in state.retirements):
            unavailable("price_work_source_target_changed")
        now, receipt_id = utc_now(), uuid4()
        row = PriceWorkSourceRetirement(
            **_subject(owner, receipt_id, now), source_revision_id=target.id, reason=command.reason,
        )
        result = _store(owner, command, "withdraw_source", "result_retired_source_revision_id", target.id,
                        ([row],), receipt_id, now)
        IntegratedPriceWork(owner.db, owner.snapshot, owner.origins)
    return result


def confirm_price_work(request: Request, project_id: UUID, command: ConfirmPriceWork) -> dict:
    return _confirm_price_work(request, project_id, command)


def _confirm_price_work(request: Request, project_id: UUID, command: ConfirmPriceWork, *, handoff=None) -> dict:
    command = ConfirmPriceWork.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.CONFIRM, handoff=handoff) as owner:
        state, replay = _authoring_state(owner, command)
        if replay is not None:
            if handoff is not None:
                handoff.check_replay(owner, replay)
            return replay
        state.require_positive_owner_proof()
        snap = owner.snapshot
        head = state.confirmation_heads.get(project_id)
        if (command.expected_predecessor_id != (head.id if head else None)
                or command.expected_workbench_confirmation_id != snap.workbench.latest.id
                or state.current_confirmation() is not None):
            unavailable("price_work_confirmation_target_changed")
        exact = {item.line_id: item for item in command.lines}
        pairs = state.eligible_pairs()
        if (set(exact) != {item.id for item in snap.lines} or set(exact) != {line_id for line_id, _ in pairs}
                or pairs.keys() != {(item.line_id, chosen) for item in command.lines for chosen in item.selection_ids}):
            unavailable("price_work_confirmation_set_mismatch")
        now, receipt_id, confirmation_id = utc_now(), uuid4(), uuid4()
        selected_parts = []
        rows = []
        for line in snap.lines:
            attested = exact[line.id]
            proof = snap.line_proofs[line.id]
            if (line.row_version != attested.row_version or line.appraised_unit_price != attested.official_p
                    or line.appraised_currency_id is None or line.appraised_currency_id != attested.currency_id):
                unavailable("price_work_confirmation_price_mismatch")
            rows.append(PriceWorkConfirmationLine(
                organization_id=owner.actor.organization_id, project_id=project_id, confirmation_id=confirmation_id,
                line_id=line.id, generation_id=proof["generation"].id, decision_id=proof["decision"].id,
                p=attested.official_p, currency_id=attested.currency_id, line_row_version=line.row_version,
                line_semantic_sha256=semantic_line(snap, line), attestation_binding=attested.model_dump(mode="json"),
                **{name: proof[name] for name in ("official_input_sha256", "reference_sha256", "rule_sha256")},
            ))
            for key in attested.selection_ids:
                selected, material, closure = pairs[line.id, key]
                selected_parts.append(PriceWorkConfirmationPair(
                    organization_id=owner.actor.organization_id, project_id=project_id, confirmation_id=confirmation_id,
                    line_id=line.id, selection_id=selected.id, source_revision_id=selected.source_revision_id,
                    selected_material_sha256=material, closure_sha256=closure,
                ))
        confirmation = PriceWorkConfirmation(
            **_subject(owner, receipt_id, now), id=confirmation_id, confirmation_version=head.confirmation_version + 1 if head else 1,
            predecessor_id=head.id if head else None, seal_id=snap.seal.id,
            membership_version=snap.seal.membership_version, set_sha256=snap.seal.authoritative_set_sha256,
            a8_confirmation_id=snap.workbench.latest.id, semantic_sha256=confirmation_digest(snap, pairs),
        )
        batches = ([confirmation], rows, selected_parts)
        if handoff is not None:
            batches += handoff.build(owner, confirmation_id, receipt_id, now)
        result = _store(owner, command, "confirm", "result_confirmation_id", confirmation_id, batches, receipt_id, now)
        after = IntegratedPriceWork(owner.db, owner.snapshot, owner.origins)
        if after.current_confirmation() is None:
            unavailable("price_work_final_confirmation_changed")
    return result


def withdraw_price_work_confirmation(request: Request, project_id: UUID, command: WithdrawPriceWorkConfirmation) -> dict:
    command = WithdrawPriceWorkConfirmation.model_validate(command)
    with owning_price_work(request, project_id, command, OwnerOperation.WITHDRAW_CONFIRMATION) as owner:
        state, replay = _authoring_state(owner, command)
        if replay is not None:
            return replay
        target = state.confirmation_heads.get(project_id)
        if target is None or target.id != command.confirmation_id or (project_id, target.id) in state.withdrawn:
            unavailable("price_work_confirmation_target_changed")
        now, receipt_id = utc_now(), uuid4()
        row = PriceWorkConfirmationWithdrawal(
            **_subject(owner, receipt_id, now), confirmation_id=target.id, reason=command.reason,
        )
        result = _store(owner, command, "withdraw_confirmation", "result_withdrawn_confirmation_id", target.id,
                        ([row],), receipt_id, now)
        IntegratedPriceWork(owner.db, owner.snapshot, owner.origins)
    return result
