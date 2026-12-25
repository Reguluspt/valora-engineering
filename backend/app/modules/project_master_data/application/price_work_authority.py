"""Resolve exact epoch-one authority for the private Price Work owners."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.modules.document_workspace.models import DocumentRecord, QuotationDocumentImportRequest
from app.modules.excel_import.models import ImportSourceArtifact, ProjectColumnMappingAuthority
from app.modules.project_master_data.application.asset_line_proofs import REFERENCE_MODELS
from app.modules.project_master_data.application.asset_line_validation_rules import REFERENCE_FIELDS
from app.modules.project_master_data.application.asset_review_authority import (
    AuthoritySnapshot, _case_issue_scope, _resolve_case_facts, canonical_digest,
)
from app.modules.project_master_data.application.case_cutover_authority import (
    INITIAL_TRANSITION, CutoverIdentity, policy_state, read_policy,
)
from app.modules.project_master_data.application.preliminary_analysis_currentness import CurrentnessIntegrityError, current_batch
from app.modules.project_master_data.models import (
    AuditEvent, InlineEditDraft, NccSelectionCurrentHead, NccSelectionRevision, PriceWorkCommandReceipt,
    Project, ProjectAssetImportBatch, ProjectAssetImportStagingRow, ProjectAssetLine,
    ProjectCaseCutoverAdmission, ProjectCasePolicyJournal, ProjectWorkflowStatus, ValidationIssue,
    WorkbenchSelection, WorkbenchSession,
)
from app.modules.project_master_data.price_evidence_models import (
    PriceEvidenceReceipt, ProjectPriceEvidenceConfirmation, ProjectPriceEvidenceDecision,
    ProjectPriceEvidenceSource, ProjectPriceEvidenceWithdrawal,
)
from app.modules.project_master_data.price_work_schemas import PriceWorkAuthorityToken
from app.modules.project_master_data.supplier_quote_models import SupplierQuoteFact, SupplierQuoteItem, SupplierQuoteReceipt


_SCOPE = tuple[UUID, UUID]
_UNSUPPORTED = (
    SupplierQuoteFact, SupplierQuoteReceipt, SupplierQuoteItem, PriceEvidenceReceipt,
    ProjectPriceEvidenceSource, ProjectPriceEvidenceDecision, ProjectPriceEvidenceConfirmation,
    ProjectPriceEvidenceWithdrawal, NccSelectionRevision, NccSelectionCurrentHead,
    QuotationDocumentImportRequest,
)


def unavailable(code: str, status: int = 409):
    raise HTTPException(status_code=status, detail={"error_code": code})


@dataclass(frozen=True)
class CaseInputs:
    scope: _SCOPE
    batch: UUID
    source_ids: tuple[UUID, ...]
    mapping_ids: tuple[UUID, ...]
    staging_ids: tuple[UUID, ...]
    line_ids: tuple[UUID, ...]
    references: tuple[tuple[str, tuple[UUID, ...]], ...]
    issue_ids: tuple[UUID, ...]
    session_ids: tuple[UUID, ...]
    draft_ids: tuple[UUID, ...]
    document_ids: tuple[UUID, ...]


def _ids(db, statement):
    return tuple(db.scalars(statement).all())


def _scoped(model, organization_id, project_id):
    return and_(model.organization_id == organization_id, model.project_id == project_id)


def declare_inputs(db: Session, scope: _SCOPE, *, document_ids: tuple[UUID, ...] = ()) -> CaseInputs:
    org, project = scope
    if db.scalar(select(Project.id).where(Project.id == project, Project.organization_id == org)) is None:
        unavailable("price_work_project_unavailable", 404)
    try:
        batch = current_batch(db, org_id=org, project_id=project)
    except CurrentnessIntegrityError:
        unavailable("price_work_lineage_unavailable")
    if batch is None or batch.current_source_artifact_id is None:
        unavailable("price_work_lineage_unavailable")
    lines = db.scalars(select(ProjectAssetLine).where(ProjectAssetLine.project_id == project)
                       .order_by(ProjectAssetLine.id).execution_options(populate_existing=True)).all()
    sessions = db.execute(select(WorkbenchSession.id, WorkbenchSession.current_selection)
                          .where(WorkbenchSession.project_id == project).order_by(WorkbenchSession.id)).all()
    if any(selection for _, selection in sessions) or any(
        line.approved_asset_variant_id or line.approved_canonical_asset_id for line in lines
    ):
        unavailable("price_work_unsupported_dependency")
    session_ids = tuple(session_id for session_id, _ in sessions)
    documents = _ids(db, select(DocumentRecord.id).where(_scoped(DocumentRecord, org, project))
                     .order_by(DocumentRecord.id).limit(len(document_ids) + 1))
    if documents != document_ids:
        unavailable("price_work_unsupported_dependency")
    if any(db.scalar(select(select(1).select_from(model).where(_scoped(model, org, project)).exists()))
           for model in _UNSUPPORTED) or db.scalar(select(
               select(1).select_from(WorkbenchSelection).where(WorkbenchSelection.session_id.in_(session_ids)).exists()
           )):
        unavailable("price_work_unsupported_dependency")
    line_ids = tuple(line.id for line in lines)
    references = tuple((kind, tuple(sorted({getattr(line, field) for line in lines for field in fields
                                           if getattr(line, field) is not None})))
                       for kind, fields in REFERENCE_FIELDS.items())
    drafts = db.scalars(select(InlineEditDraft).where(InlineEditDraft.session_id.in_(session_ids))
                        .order_by(InlineEditDraft.id).execution_options(populate_existing=True)).all()
    keys = {(draft.session_id, draft.target_id, draft.field_key) for draft in drafts}
    if len(keys) != len(drafts) or any(
        draft.target_type != "ProjectAssetLine" or draft.target_id not in line_ids
        or draft.field_key not in {"description", "appraised_unit_price"} for draft in drafts
    ):
        unavailable("price_work_unowned_draft")
    return CaseInputs(
        scope, batch.id,
        _ids(db, select(ImportSourceArtifact.id).where(
            _scoped(ImportSourceArtifact, org, project), ImportSourceArtifact.import_batch_id == batch.id
        ).order_by(ImportSourceArtifact.id)),
        _ids(db, select(ProjectColumnMappingAuthority.id).where(
            _scoped(ProjectColumnMappingAuthority, org, project)
        ).order_by(ProjectColumnMappingAuthority.id)),
        _ids(db, select(ProjectAssetImportStagingRow.id).where(
            _scoped(ProjectAssetImportStagingRow, org, project), ProjectAssetImportStagingRow.import_batch_id == batch.id
        ).order_by(ProjectAssetImportStagingRow.id)),
        line_ids, references,
        _ids(db, select(ValidationIssue.id).where(_case_issue_scope(project, line_ids)).order_by(ValidationIssue.id)),
        session_ids, tuple(draft.id for draft in drafts), documents,
    )


def lock_inputs(db: Session, inputs: CaseInputs, *, draft_ids: tuple[UUID, ...]) -> None:
    org, project = inputs.scope

    def lock(model, ids, predicate, *, shared=False):
        if ids and _ids(db, select(model.id).where(model.id.in_(ids), predicate).order_by(model.id)
                        .with_for_update(of=model, read=shared, nowait=True)) != ids:
            unavailable("price_work_case_inputs_changed")

    lock(ProjectAssetImportBatch, (inputs.batch,), _scoped(ProjectAssetImportBatch, org, project))
    lock(ImportSourceArtifact, inputs.source_ids, _scoped(ImportSourceArtifact, org, project), shared=True)
    lock(ProjectColumnMappingAuthority, inputs.mapping_ids,
         _scoped(ProjectColumnMappingAuthority, org, project), shared=True)
    lock(ProjectAssetImportStagingRow, inputs.staging_ids, _scoped(ProjectAssetImportStagingRow, org, project))
    lock(ProjectAssetLine, inputs.line_ids, ProjectAssetLine.project_id == project)
    for kind, ids in inputs.references:
        model = REFERENCE_MODELS[kind]
        lock(model, ids, model.id.is_not(None), shared=True)
    lock(ValidationIssue, inputs.issue_ids, _case_issue_scope(project, inputs.line_ids), shared=True)
    lock(DocumentRecord, inputs.document_ids, _scoped(DocumentRecord, org, project), shared=True)
    if not set(draft_ids) <= set(inputs.draft_ids):
        unavailable("price_work_draft_target_changed")
    lock(InlineEditDraft, draft_ids, InlineEditDraft.session_id.in_(inputs.session_ids))


def _cutover_anchor(db: Session, org: UUID, project: UUID):
    if policy_state(read_policy(db, org, project)) != INITIAL_TRANSITION:
        unavailable("price_work_epoch_unavailable")
    journal = db.get(ProjectCasePolicyJournal, (org, project, 1), populate_existing=True)
    if journal is None:
        unavailable("price_work_epoch_unavailable")
    receipt = db.scalar(select(PriceWorkCommandReceipt).where(
        _scoped(PriceWorkCommandReceipt, org, project), PriceWorkCommandReceipt.id == journal.receipt_id
    ).execution_options(populate_existing=True))
    if receipt is None:
        unavailable("price_work_cutover_integrity")
    admission = db.get(ProjectCaseCutoverAdmission, (org, project, receipt.admission_id), populate_existing=True)
    audit = db.scalar(select(AuditEvent).where(
        AuditEvent.id == receipt.audit_id, AuditEvent.entity_id == project, AuditEvent.organization_id == org,
        AuditEvent.actor_user_id == receipt.actor_user_id, AuditEvent.event_name == "ProjectCasePolicyCutover"
    ).execution_options(populate_existing=True))
    if (admission is None or audit is None or not isinstance(audit.payload, dict)
            or admission.actor_user_id != receipt.actor_user_id or admission.session_id != receipt.session_id
            or admission.auth_session_id != receipt.auth_session_id
            or admission.preview_sha256 != journal.preview_sha256 or journal.preview_sha256 != receipt.preview_sha256
            or audit.payload.get("receipt_id") != str(receipt.id)
            or audit.payload.get("request_digest") != receipt.request_sha256
            or audit.created_at != receipt.created_at or receipt.created_at != journal.created_at):
        unavailable("price_work_cutover_integrity")
    return journal, receipt


def read_authority(db: Session, inputs: CaseInputs) -> AuthoritySnapshot:
    org, project = inputs.scope
    journal, receipt = _cutover_anchor(db, org, project)
    snapshot = _resolve_case_facts(db, org_id=org, project_id=project, locked=False)
    if (snapshot.project.status != ProjectWorkflowStatus.DRAFT or not snapshot.seal_current
            or not snapshot.lineage_current or not snapshot.lines
            or snapshot.seal.id != journal.seal_id or not snapshot.workbench.intact
            or not snapshot.price_evidence.intact or not snapshot.supplier_quotes.intact
            or tuple(sorted(line.id for line in snapshot.lines)) != inputs.line_ids
            or set(snapshot.references) != {(kind, item) for kind, ids in inputs.references for item in ids}):
        unavailable("price_work_authority_unavailable")
    anchor = next((rec for rec in snapshot.workbench.records.values()
                   if rec.post_row_version == receipt.expected_project_row_version
                   and rec.contract_version == "asset-workbench-confirmation-v1"
                   and rec.seal_id == journal.seal_id), None)
    if anchor is None:
        unavailable("price_work_inheritance_unavailable")
    return snapshot


def line_versions(snapshot: AuthoritySnapshot) -> list[dict]:
    return [{"line_id": str(line.id), "row_version": line.row_version}
            for line in sorted(snapshot.lines, key=lambda member: member.id)]


def verify_invocation(token: PriceWorkAuthorityToken, actor: CutoverIdentity, snapshot: AuthoritySnapshot) -> None:
    if (token.workbench_session_id != actor.workbench_session_id
            or token.expected_project_row_version != snapshot.project.row_version
            or token.expected_case_version != snapshot.case_version
            or token.expected_seal_id != snapshot.seal.id
            or token.expected_authoritative_set_sha256 != snapshot.seal.authoritative_set_sha256
            or token.expected_membership_version != snapshot.seal.membership_version
            or token.expected_line_versions_sha256 != canonical_digest(line_versions(snapshot))):
        unavailable("price_work_authority_changed")



@dataclass(frozen=True)
class SourceProof:
    material: object
    closure_sha256: str


def _price_work_rows(db: Session, model, org: UUID, projects: tuple[UUID, ...]):
    return db.scalars(select(model).where(
        model.organization_id == org, model.project_id.in_(projects),
    ).execution_options(populate_existing=True)).all()


class IntegratedPriceWork:
    """Fresh scoped data and exact eligible relationships from existing owner facts."""

    def __init__(self, db: Session, snapshot: AuthoritySnapshot, origins: dict[UUID, AuthoritySnapshot]):
        from app.modules.project_master_data.price_work_models import (
            PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine,
            PriceWorkConfirmationPair, PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput,
            PriceWorkSourceRetirement, PriceWorkSourceRevision,
        )

        self.db = db
        self.snapshot = snapshot
        self.org = snapshot.project.organization_id
        self.project = snapshot.project.id
        self.snapshots = {self.project: snapshot, **origins}
        projects = tuple(sorted(self.snapshots))

        def rows(model):
            return _price_work_rows(db, model, self.org, projects)

        self.sources = {(source.project_id, source.id): source for source in rows(PriceWorkSourceRevision)}
        self.source_heads = {}
        for source in sorted(self.sources.values(), key=lambda row: row.source_version):
            key = (source.project_id, source.source_id)
            prior = self.source_heads.get(key)
            if (source.source_version != (prior.source_version + 1 if prior else 1)
                    or source.predecessor_id != (prior.id if prior else None)):
                unavailable("price_work_source_integrity")
            self.source_heads[key] = source
        self.inputs = {}
        for item in rows(PriceWorkSourceInput):
            self.inputs.setdefault((item.project_id, item.source_revision_id), {})[item.input_revision_id] = item.coefficient
        self.retirements = {(fact.project_id, fact.source_revision_id): fact
                            for fact in rows(PriceWorkSourceRetirement)}
        self.selections = {(fact.project_id, fact.id): fact for fact in rows(PriceWorkSelection)}
        self.selection_heads = {}
        self.choice_heads = {}
        self.concerns = {}
        self.resolved = {}
        for item in sorted(self.selections.values(), key=lambda row: row.selection_version):
            key = item.project_id, item.line_id, item.source_id
            prior = self.selection_heads.get(key)
            if (item.selection_version != (prior.selection_version + 1 if prior else 1)
                    or item.predecessor_id != (prior.id if prior else None)):
                unavailable("price_work_selection_integrity")
            self.selection_heads[key] = item
            if item.kind in {"SELECTED", "EXCLUDED"}:
                self.choice_heads[key] = item
            if item.kind == "CONCERN":
                self.concerns[item.project_id, item.id] = item
            elif item.kind == "RESOLVED":
                self.resolved[item.project_id, item.resolved_concern_id] = item
        for key, resolution in self.resolved.items():
            concern = self.concerns.get(key)
            if concern is None or concern.source_id != resolution.source_id or concern.line_id != resolution.line_id:
                unavailable("price_work_concern_integrity")
        self.confirmations = {(item.project_id, item.id): item for item in rows(PriceWorkConfirmation)}
        self.confirmation_heads = {}
        for item in sorted(self.confirmations.values(), key=lambda row: row.confirmation_version):
            prior = self.confirmation_heads.get(item.project_id)
            if (item.confirmation_version != (prior.confirmation_version + 1 if prior else 1)
                    or item.predecessor_id != (prior.id if prior else None)):
                unavailable("price_work_confirmation_integrity")
            self.confirmation_heads[item.project_id] = item
        self.confirmation_lines = {}
        self.confirmation_pairs = {}
        for item in rows(PriceWorkConfirmationLine):
            self.confirmation_lines.setdefault((item.project_id, item.confirmation_id), {})[item.line_id] = item
        for item in rows(PriceWorkConfirmationPair):
            self.confirmation_pairs.setdefault((item.project_id, item.confirmation_id), {})[
                item.line_id, item.selection_id
            ] = item
        self.withdrawn = {(item.project_id, item.confirmation_id): item for item in rows(PriceWorkConfirmationWithdrawal)}
        self.receipts = {item.id: item for item in rows(PriceWorkBusinessCommandReceipt)}
        self._check_receipts()
        self._source_cache = {}

    def _check_receipts(self):
        kinds = (
            (self.sources, "result_source_revision_id", "id", {"register", "correct", "reuse"}),
            (self.selections, "result_selection_id", "id", {"select", "exclude", "raise_concern", "resolve_concern"}),
            (self.retirements, "result_retired_source_revision_id", "source_revision_id", {"withdraw_source"}),
            (self.confirmations, "result_confirmation_id", "id", {"confirm"}),
            (self.withdrawn, "result_withdrawn_confirmation_id", "confirmation_id", {"withdraw_confirmation"}),
        )
        receipts = {key: receipt for key, receipt in self.receipts.items() if receipt.namespace == "price-work"}
        audits = {audit.id: audit for audit in self.db.scalars(select(AuditEvent).where(
            AuditEvent.organization_id == self.org, AuditEvent.id.in_([receipt.audit_id for receipt in receipts.values()])
        ))}
        used = set()
        for records, result_field, item_field, operations in kinds:
            for row in records.values():
                receipt = receipts.get(row.receipt_id)
                if (receipt is None or row.receipt_id in used or receipt.operation not in operations
                        or getattr(receipt, result_field) != getattr(row, item_field)
                        or receipt.project_id != row.project_id or receipt.actor_user_id != row.actor_user_id
                        or receipt.session_id != row.session_id or receipt.created_at != row.created_at
                        or not valid_price_work_receipt(receipt, audits.get(receipt.audit_id))
                        or not self._matches_invocation(row, receipt, result_field)):
                    unavailable("price_work_receipt_integrity")
                used.add(row.receipt_id)
        if used != receipts.keys():
            unavailable("price_work_receipt_integrity")


    def _matches_invocation(self, row, receipt, result_field):
        from app.modules.project_master_data.application.price_work_commands import (
            ChangePriceWorkSelection, ConfirmPriceWork, RegisterPriceWorkSource, WithdrawPriceWorkConfirmation,
            WithdrawPriceWorkSource,
        )

        schema = {
            "result_source_revision_id": RegisterPriceWorkSource,
            "result_selection_id": ChangePriceWorkSelection,
            "result_retired_source_revision_id": WithdrawPriceWorkSource,
            "result_confirmation_id": ConfirmPriceWork,
            "result_withdrawn_confirmation_id": WithdrawPriceWorkConfirmation,
        }[result_field]
        try:
            command = schema.model_validate(receipt.invocation_binding)
        except ValueError:
            return False
        if (command.command_id != receipt.command_id or command.contract_version != receipt.contract_version
                or command.workbench_session_id != receipt.session_id or command.expected_epoch != receipt.invocation_epoch
                or command.expected_project_row_version != receipt.expected_project_row_version):
            return False
        if isinstance(command, RegisterPriceWorkSource):
            if (command.operation != receipt.operation or command.source_id != row.source_id
                    or command.expected_predecessor_id != row.predecessor_id or command.provenance != row.provenance
                    or command.related_observation_id != row.related_observation_id
                    or command.correction_reason != row.correction_reason):
                return False
            if command.origin is not None:
                return (row.origin_kind, row.origin_project_id, row.origin_source_id, row.origin_revision_id,
                        row.origin_material_sha256) == (
                    "REUSE", command.origin.project_id, command.origin.source_id, command.origin.revision_id,
                    command.origin.material_sha256)
            return row.origin_kind == "LOCAL" and row.material_binding == command.material.model_dump(mode="json")
        if isinstance(command, ChangePriceWorkSelection):
            kind = {"select": "SELECTED", "exclude": "EXCLUDED", "raise_concern": "CONCERN",
                    "resolve_concern": "RESOLVED"}[command.operation]
            portion = command.portion.model_dump(mode="json") if command.portion else None
            return (command.operation == receipt.operation and row.kind == kind and row.line_id == command.line_id
                    and row.source_id == command.source_id and row.source_revision_id == command.source_revision_id
                    and row.predecessor_id == command.expected_predecessor_id and row.rationale == command.rationale
                    and row.seal_id == command.expected_seal_id and row.resolved_concern_id == command.resolved_concern_id
                    and row.applicability_as_of == command.applicability_as_of and row.portion_binding == portion
                    and row.selection_sha256 == canonical_digest({"invocation": receipt.invocation_binding,
                                                                 "line_semantic": row.line_semantic_sha256}))
        if isinstance(command, ConfirmPriceWork):
            lines = self.confirmation_lines.get((row.project_id, row.id), {})
            pairs = self.confirmation_pairs.get((row.project_id, row.id), {})
            return (command.expected_predecessor_id == row.predecessor_id and command.expected_seal_id == row.seal_id
                    and command.expected_membership_version == row.membership_version
                    and command.expected_authoritative_set_sha256 == row.set_sha256
                    and command.expected_workbench_confirmation_id == row.a8_confirmation_id
                    and set(lines) == {item.line_id for item in command.lines}
                    and pairs.keys() == {(item.line_id, selection) for item in command.lines for selection in item.selection_ids}
                    and all(lines[item.line_id].attestation_binding == item.model_dump(mode="json") for item in command.lines))
        if isinstance(command, WithdrawPriceWorkSource):
            return row.source_revision_id == command.source_revision_id and row.reason == command.reason
        return row.confirmation_id == command.confirmation_id and row.reason == command.reason

    def hold(self) -> bool:
        return any(key[0] == self.project and key not in self.resolved for key in self.concerns) or any(
            item["negative_hold"] for item in self.snapshot.line_proofs.values()
        )

    def require_positive_owner_proof(self):
        if (self.hold() or not self.snapshot.workbench.content_current
                or not all(item["positive_current"] for item in self.snapshot.line_proofs.values())):
            unavailable("price_work_current_owner_proof_required")

    def source(self, project: UUID, revision: UUID):
        return self.sources.get((project, revision))

    def source_proof(self, project: UUID, revision: UUID, visiting=frozenset()) -> SourceProof | None:
        from app.modules.project_master_data.application.price_evidence_authority import scaled_sum
        from app.modules.project_master_data.application.price_work_commands import RetainedPriceSource

        key = project, revision
        if key in visiting:
            return None
        if key in self._source_cache:
            return self._source_cache[key]
        source = self.sources.get(key)
        case = self.snapshots.get(project)
        if (source is None or case is None or key in self.retirements
                or self.source_heads.get((project, source.source_id)) is not source
                or source.provenance == "ATTENTION" or (project != self.project and not case.workbench.content_current)):
            return None
        dependencies = self.inputs.get(key, {})
        if source.origin_kind == "REUSE":
            root = self.source(source.origin_project_id, source.origin_revision_id)
            clean = self.source_proof(source.origin_project_id, source.origin_revision_id, visiting | {key})
            if (root is None or clean is None or root.source_id != source.origin_source_id or dependencies
                    or source.material_binding is not None or root.category != source.category
                    or root.material_sha256 != source.material_sha256 or source.origin_material_sha256 != root.material_sha256
                    or root.effective_date != source.effective_date or root.captured_at != source.captured_at
                    or root.unknown_date_reason != source.unknown_date_reason):
                return None
            proof = SourceProof(clean.material, canonical_digest([str(source.id), clean.closure_sha256]))
        else:
            try:
                material = RetainedPriceSource.model_validate(source.material_binding)
            except ValueError:
                return None
            if (canonical_digest(material.model_dump(mode="json")) != source.material_sha256
                    or material.category != source.category or material.captured_at != source.captured_at
                    or material.effective_date != source.effective_date
                    or material.unknown_date_reason != source.unknown_date_reason):
                return None
            closure = []
            if material.explanation:
                if dependencies != {item.evidence_revision_id: item.coefficient for item in material.explanation.inputs}:
                    return None
                terms = []
                for child_id, coefficient in sorted(dependencies.items()):
                    child = self.source_proof(project, child_id, visiting | {key})
                    if (child is None or child.material.value.range_upper is not None
                            or child.material.value.currency != material.value.currency
                            or child.material.value.unit_basis != material.value.unit_basis):
                        return None
                    terms.append((child.material.value.amount, coefficient))
                    closure.append((str(child_id), str(coefficient.normalize()), child.closure_sha256))
                if scaled_sum(terms) != material.explanation.proposed_basis_value:
                    return None
            elif dependencies:
                return None
            proof = SourceProof(material, canonical_digest([str(source.id), source.material_sha256, closure]))
        self._source_cache[key] = proof
        return proof

    def eligible_pairs(self) -> dict:
        from app.modules.project_master_data.application.price_work_commands import SelectedPortion

        official = {line.id: line for line in self.snapshot.lines}
        pairs = {}
        for item in self.choice_heads.values():
            if item.project_id != self.project or item.kind != "SELECTED":
                continue
            source = self.source(item.project_id, item.source_revision_id)
            current = self.source_proof(item.project_id, item.source_revision_id)
            line = official.get(item.line_id)
            if (source is None or source.source_id != item.source_id or current is None
                    or line is None or item.line_semantic_sha256 != semantic_line(self.snapshot, line)):
                continue
            try:
                portion = SelectedPortion.model_validate(item.portion_binding)
            except ValueError:
                continue
            if (canonical_digest(portion.model_dump(mode="json")) != item.portion_sha256
                    or not portion_matches(self.snapshot, line, current.material.value, portion)):
                continue
            pairs[item.line_id, item.id] = (item, source.material_sha256, current.closure_sha256)
        return pairs

    def current_confirmation(self):
        head = self.confirmation_heads.get(self.project)
        if head is None or (self.project, head.id) in self.withdrawn or self.hold() or not self.snapshot.workbench.content_current:
            return None
        rows = self.confirmation_lines.get((self.project, head.id), {})
        selected = self.confirmation_pairs.get((self.project, head.id), {})
        pairs = self.eligible_pairs()
        lines = {line.id: line for line in self.snapshot.lines}
        if (head.seal_id != self.snapshot.seal.id or head.membership_version != self.snapshot.seal.membership_version
                or head.set_sha256 != self.snapshot.seal.authoritative_set_sha256
                or head.a8_confirmation_id != self.snapshot.workbench.latest.id
                or set(lines) != rows.keys() or selected.keys() != pairs.keys()
                or set(lines) != {line_id for line_id, _ in pairs}):
            return None
        for line_id, row in rows.items():
            line = lines[line_id]
            state = self.snapshot.line_proofs[line_id]
            if (not state["positive_current"] or row.generation_id != state["generation"].id
                    or row.decision_id != state["decision"].id or row.p != line.appraised_unit_price
                    or row.currency_id != line.appraised_currency_id
                    or row.line_semantic_sha256 != semantic_line(self.snapshot, line)
                    or any(getattr(row, name) != state[name] for name in
                           ("official_input_sha256", "reference_sha256", "rule_sha256"))):
                return None
        for key, actual in selected.items():
            choice, material, closure = pairs[key]
            if (actual.source_revision_id, actual.selected_material_sha256, actual.closure_sha256) != (
                choice.source_revision_id, material, closure):
                return None
        return head if head.semantic_sha256 == confirmation_digest(self.snapshot, pairs) else None


def semantic_line(snapshot, line):
    proof = snapshot.line_proofs[line.id]
    return canonical_digest({
        "line_id": str(line.id), "official": proof["official_input_sha256"],
        "reference": proof["reference_sha256"], "rule": proof["rule_sha256"],
        "generation_id": str(proof["generation"].id) if proof["generation"] else None,
        "decision_id": str(proof["decision"].id) if proof["decision"] else None,
    })


def portion_matches(snapshot, line, observed, portion):
    unit = snapshot.references.get(("Unit", line.unit_id))
    currency = snapshot.references.get(("Currency", line.appraised_currency_id))
    return bool(unit and currency and unit.status == currency.status == "active"
                and portion.unit_basis == observed.unit_basis == unit.code
                and portion.currency == observed.currency == currency.code
                and portion.locator == observed.locator and portion.quantity_basis == observed.quantity_basis
                and observed.amount <= portion.amount <= (observed.range_upper if observed.range_upper is not None else observed.amount))


def confirmation_digest(snapshot, pairs):
    return canonical_digest({
        "project_id": str(snapshot.project.id), "seal": str(snapshot.seal.id),
        "set": snapshot.seal.authoritative_set_sha256,
        "workbench": str(snapshot.workbench.latest.id),
        "lines": [(str(line.id), semantic_line(snapshot, line), str(line.appraised_unit_price),
                   str(line.appraised_currency_id)) for line in sorted(snapshot.lines, key=lambda line: line.id)],
        "pairs": [(str(line_id), str(selection), material, closure)
                  for (line_id, selection), (_, material, closure) in sorted(pairs.items())],
    })


def integrated_request_digest(receipt_scope: tuple[UUID, UUID, UUID], invocation: dict) -> str:
    org, project, actor = receipt_scope
    return canonical_digest({"organization_id": str(org), "project_id": str(project),
                             "actor_user_id": str(actor), "request": invocation})


def valid_price_work_receipt(receipt, audit):
    created_at = receipt.created_at
    if not isinstance(created_at, datetime) or created_at.utcoffset() is None:
        return False
    return bool(
        audit and isinstance(audit.payload, dict)
        and receipt.invocation_epoch == 1 and receipt.outcome_version == 1
        and receipt.audit_id == audit.id and receipt.created_at == audit.created_at
        and receipt.organization_id == audit.organization_id and receipt.actor_user_id == audit.actor_user_id
        and receipt.audit_entity_id == audit.entity_id == receipt.project_id and audit.entity_type == "Project"
        and audit.event_name == "ProjectPriceWorkCommandCommitted" and audit.command_name == receipt.operation
        and isinstance(receipt.invocation_binding, dict) and isinstance(receipt.outcome_binding, dict)
        and receipt.outcome_binding == {
            "project_id": str(receipt.project_id), "command_id": str(receipt.command_id), "receipt_id": str(receipt.id),
            "contract_version": receipt.contract_version, "operation": receipt.operation, "epoch": 1,
            "result_id": str(receipt.result_source_revision_id or receipt.result_selection_id
                             or receipt.result_retired_source_revision_id or receipt.result_confirmation_id
                             or receipt.result_withdrawn_confirmation_id),
            "project_row_version": receipt.outcome_project_row_version,
            "committed_at": created_at.astimezone(timezone.utc).isoformat(),
        }
        and receipt.request_sha256 == integrated_request_digest(
            (receipt.organization_id, receipt.project_id, receipt.actor_user_id), receipt.invocation_binding)
        and audit.payload == {
            "receipt_id": str(receipt.id), "invocation_digest": receipt.request_sha256,
            "invocation_epoch": 1, "auth_incarnation_sha256": receipt.auth_incarnation_sha256,
            "outcome_digest": canonical_digest(receipt.outcome_binding), "contract_version": receipt.contract_version,
        }
    )
