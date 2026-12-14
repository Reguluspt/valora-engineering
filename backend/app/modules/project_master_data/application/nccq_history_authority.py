"""Resolve exact committed identity, report and quotation evidence for NCCQ."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import re
from uuid import UUID

from sqlalchemy import select

from app.modules.document_engine_intelligence.application.dossier_extraction_service import parse_docx_bytes
from app.modules.excel_import.models import (
    AssetIdentityDecision, DossierAlignmentRun, DossierBundle, DossierExtractedRow, DossierExtractedTable,
    DossierExtractionSnapshot, DossierRowAlignment, DossierSourceFile, RawAssetObservation,
)
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import read_policy
from app.modules.project_master_data.application.case_policy import allows_v1_case_mutation
from app.modules.project_master_data.application.price_evidence_provider import evaluate_price_evidence_provider
from app.modules.project_master_data.application.price_work_authority import unavailable
from app.modules.project_master_data.application.supplier_group_authority import scoped_rows
from app.modules.project_master_data.application.supplier_quote_source import retained_source
from app.modules.project_master_data.models import (
    AssetVariant, AuditEvent, CanonicalAsset, Currency, TechnicalSpecification, TechnicalSpecificationVersion,
)
from app.modules.project_master_data.nccq_history_models import NccqAdmission
from app.modules.project_master_data.nccq_history_schemas import ComparisonTerms


def require(condition, code="nccq_historical_proof_unavailable"):
    if not condition:
        unavailable(code)


def scoped_one(db, model, **where):
    return db.scalars(select(model).filter_by(**where).execution_options(populate_existing=True)).one_or_none()


def admitted(db, project, *, kind):
    scope = project.organization_id, project.id
    admission = db.get(NccqAdmission, scope, populate_existing=True)
    require(admission is not None and admission.kind == kind and project.status == "draft", "nccq_admission_required")
    if kind == "HISTORY_V1":
        policy = read_policy(db, *scope)
        require(allows_v1_case_mutation(db, project) and (policy is None or policy.mode == "V1"))
        require(admission.epoch is None and admission.cutover_receipt_id is None)
    else:
        from app.modules.project_master_data.application.supplier_group_authority import require_admission

        b1 = require_admission(db, scope)
        require((admission.epoch, admission.cutover_receipt_id) == (1, b1.cutover_receipt_id))
    terms = ComparisonTerms.model_validate(admission.comparison_terms)
    require(admission.terms_version == 1 and canonical_digest(terms.model_dump(mode="json")) == admission.terms_sha256)
    return admission, terms


def source_line(snapshot, line_id):
    line = next((line for line in snapshot.lines if line.id == line_id), None)
    require(snapshot.lineage_current and snapshot.seal_current and line is not None and line.source_staging_row_id)
    row = next((row for row in snapshot.rows if row.id == line.source_staging_row_id), None)
    source, seal = snapshot.source, snapshot.seal
    require(row is not None and row.import_batch_id == snapshot.batch.id == line.source_import_batch_id)
    expected = {"staging_row_id": str(row.id), "source_row_number": row.source_row_number, "line_id": str(line.id)}
    require(sum(item == expected for item in seal.correspondence) == 1)
    require(seal.import_batch_id == row.import_batch_id and seal.source_artifact_id == source.id)
    generation = snapshot.line_proofs.get(line.id, {}).get("generation")
    decision = snapshot.line_proofs.get(line.id, {}).get("decision")
    return line, row, generation, decision


@dataclass(frozen=True)
class IdentityProof:
    observation_id: UUID
    decision_id: UUID
    canonical_id: UUID
    variant_id: UUID | None
    identity_sha256: str
    spec_sha256: str


def observation_for_line(db, snapshot, line_id):
    line, row, _, _ = source_line(snapshot, line_id)
    project, seal = snapshot.project, snapshot.seal
    observations = db.scalars(scoped_rows(RawAssetObservation, (project.organization_id, project.id)).where(
        RawAssetObservation.staging_row_id == row.id)).all()
    require(len(observations) <= 1, "nccq_identity_ambiguous")
    result = observations[0] if observations else None
    if result is not None:
        sheet = snapshot.usage.mapping_snapshot.get("candidate", {}).get("sheet_name")
        require((result.customer_id, result.import_batch_id, result.source_artifact_id, result.structure_snapshot_id,
                 result.row_index, result.raw_asset_name, result.sheet_name) == (project.customer_id, row.import_batch_id,
                 seal.source_artifact_id, seal.structure_snapshot_id, row.source_row_number, row.proposed_asset_name, sheet))
    return line, row, result


def identity_for_line(db, snapshot, line_id, observation_id, decision_id, spec_version_id):
    line, _, observation = observation_for_line(db, snapshot, line_id)
    _, _, generation, line_decision = source_line(snapshot, line_id)
    require(observation is not None and observation.id == observation_id and generation is not None
            and line_decision is not None and bool(line.description and line.description.strip()))
    scope = snapshot.project.organization_id, snapshot.project.id
    decisions = db.scalars(scoped_rows(AssetIdentityDecision, scope).where(
        AssetIdentityDecision.raw_observation_id == observation.id)).all()
    require(len(decisions) == 1, "nccq_identity_ambiguous")
    decision = decisions[0]
    require(decision.id == decision_id and decision.customer_id == snapshot.project.customer_id
            and decision.decision_type in {"accepted", "corrected"} and decision.chosen_alias_id is None)
    variant = db.get(AssetVariant, decision.chosen_asset_variant_id, populate_existing=True) if decision.chosen_asset_variant_id else None
    if decision.chosen_asset_variant_id:
        require(variant is not None and variant.status == "active" and decision.chosen_canonical_asset_id is None)
    canonical_id = variant.canonical_asset_id if variant else decision.chosen_canonical_asset_id
    require(canonical_id is not None)
    canonical = db.get(CanonicalAsset, canonical_id, populate_existing=True)
    require(canonical is not None and canonical.status == "active" and canonical.merged_into_asset_id is None)
    audit = scoped_one(db, AuditEvent, organization_id=scope[0], actor_user_id=decision.actor_user_id,
                       entity_id=decision.id, entity_type="AssetIdentityDecision",
                       event_name="AssetIdentityDecisionConfirmed", command_name="ConfirmAssetIdentityDecision")
    target_id = variant.id if variant else canonical.id
    expected_target = "AssetVariant" if variant else "CanonicalAsset"
    require(audit is not None and audit.payload == {
        "organization_id": str(scope[0]), "customer_id": str(observation.customer_id), "project_id": str(scope[1]),
        "raw_observation_id": str(observation.id), "decision_type": decision.decision_type,
        "target_type": expected_target, "target_id": str(target_id), "created_contextual_alias": False,
    })
    spec_binding = {"version": 1, "approved_description": line.description}
    if spec_version_id is not None:
        spec = db.get(TechnicalSpecificationVersion, spec_version_id, populate_existing=True)
        require(spec is not None and spec.status == "active" and spec.approved_by and spec.approved_at)
        parent = db.get(TechnicalSpecification, spec.technical_specification_id, populate_existing=True)
        require(parent is not None and (parent.canonical_asset_id, parent.asset_variant_id)
                == ((None, variant.id) if variant else (canonical.id, None)))
        require(spec.attribute_values == {"description": line.description})
        spec_binding["catalog_version_id"] = str(spec.id)
        spec_binding["catalog_version_number"] = spec.version_number
    identity = canonical_digest([1, str(canonical.id), str(variant.id) if variant else None])
    return IdentityProof(observation.id, decision.id, canonical.id, variant.id if variant else None,
                         identity, canonical_digest(spec_binding))


class ResultSourceEvidence:
    """Read paired source bytes through the task-bound storage port, without exposing locators."""

    def __init__(self, read_object):
        self._read_object = read_object

    def read(self, source):
        data, version = self._read_object(source)
        require(isinstance(data, bytes) and isinstance(version, str) and version and 0 < len(data) <= 10 * 1024 * 1024)
        require(len(data) == source.file_size_bytes and sha256(data).hexdigest() == source.checksum_sha256)
        return data, {"id": str(source.id), "version": version, "byte_length": len(data), "sha256": source.checksum_sha256}


def prove_result(db, snapshot, command, storage):
    line, staging, _, _ = source_line(snapshot, command.origin_line_id)
    project = snapshot.project
    scope = project.organization_id, project.id
    identity = identity_for_line(db, snapshot, line.id, command.observation_id, command.identity_decision_id,
                                 command.technical_spec_version_id)
    observation = db.get(RawAssetObservation, identity.observation_id, populate_existing=True)
    require(snapshot.seal.id == command.origin_seal_id and snapshot.price_evidence.latest is not None
            and snapshot.price_evidence.latest.id == command.origin_price_confirmation_id)
    require(evaluate_price_evidence_provider(snapshot, effective_permissions={"workbench:edit"}, has_active_session=True).result == "COMPLETE")
    bundle = scoped_one(db, DossierBundle, organization_id=scope[0], project_id=scope[1],
                        customer_id=project.customer_id, id=command.bundle_id)
    require(bundle is not None)
    dossier = {"organization_id": scope[0], "dossier_bundle_id": bundle.id}
    alignment = scoped_one(db, DossierRowAlignment, **dossier, alignment_run_id=command.alignment_run_id,
                           id=command.alignment_id, excel_row_id=command.excel_row_id,
                           final_result_row_id=command.final_result_row_id)
    run = scoped_one(db, DossierAlignmentRun, **dossier, id=command.alignment_run_id)
    require(alignment is not None and run is not None and alignment.state in {"candidate", "review_required", "confirmed"})
    require(not alignment.conflicts)
    excel_row = scoped_one(db, DossierExtractedRow, **dossier, id=alignment.excel_row_id)
    report_row = scoped_one(db, DossierExtractedRow, **dossier, id=alignment.final_result_row_id,
                            source_file_id=command.report_source_id)
    require(excel_row is not None and report_row is not None and not excel_row.is_header and not report_row.is_header)
    excel = _source_chain(db, dossier, excel_row, run.excel_snapshot_id, "customer_asset_list")
    report = _source_chain(db, dossier, report_row, run.report_snapshot_id, "final_appraisal_report")
    require(excel[0].checksum_sha256 == snapshot.source.checksum_sha256
            and excel[0].file_size_bytes == snapshot.source.file_size_bytes
            and excel_row.locator_json.get("source_row_number") == staging.source_row_number
            and excel_row.locator_json.get("sheet_name") == observation.sheet_name)
    _, excel_custody = storage.read(excel[0])
    raw_report, report_custody = storage.read(report[0])
    extracted = parse_docx_bytes(raw_report)
    require(report[1].extraction_digest_sha256 == extracted.extraction_digest_sha256)
    amount = _report_amount(extracted, report[2], report_row, command.amount_column, line, snapshot.references,
                            command.currency_id)
    require(amount == line.appraised_unit_price and command.currency_id == line.appraised_currency_id)
    binding = dict(version=1, excel=excel_custody, report=report_custody, source_row=staging.source_row_number,
                   report_locator=report_row.locator_json, amount_column=command.amount_column,
                   alignment_run_id=str(run.id), row_fingerprint=report_row.content_fingerprint_sha256)
    return amount, identity, binding


def _source_chain(db, dossier, row, snapshot_id, role):
    source = scoped_one(db, DossierSourceFile, **dossier, id=row.source_file_id, file_role=role)
    extracted = scoped_one(db, DossierExtractionSnapshot, **dossier, id=snapshot_id, source_file_id=row.source_file_id)
    table = scoped_one(db, DossierExtractedTable, **dossier, id=row.extracted_table_id,
                       source_file_id=row.source_file_id, extraction_snapshot_id=snapshot_id)
    require(source is not None and extracted is not None and table is not None
            and extracted.source_checksum_sha256 == source.checksum_sha256)
    return source, extracted, table


def _report_amount(extracted, table, stored, amount_column, line, references, currency_id):
    require(table.table_role_candidate == "word_final_result_table")
    parsed_table = next((item for item in extracted.tables if item.table_index == table.table_index), None)
    require(parsed_table is not None and parsed_table.table_role_candidate == table.table_role_candidate)
    parsed = next((row for row in parsed_table.rows if row.row_index == stored.row_index), None)
    header = next((row for row in parsed_table.rows if row.is_header), None)
    require(parsed is not None and header is not None and parsed.locator == stored.locator_json
            and parsed.content_fingerprint_sha256 == stored.content_fingerprint_sha256)
    headers = [cell.get("value") for cell in header.cells]
    values = [cell.get("value") for cell in parsed.cells]
    expected_headings = ("Tên tài sản", "Thông số kỹ thuật", "ĐVT", "Số lượng", "Tiền tệ", "Đơn giá thẩm định")
    require(all(headers.count(name) == 1 for name in expected_headings) and headers.index(expected_headings[-1]) == amount_column)
    require(len(headers) == len(values) and all(isinstance(value, str) for value in values))
    name, spec, unit, quantity, currency, amount = (values[headers.index(name)] for name in expected_headings)
    unit_ref = references.get(("Unit", line.unit_id))
    currency_ref = references.get(("Currency", currency_id))
    require(unit_ref is not None and currency_ref is not None and name == line.asset_name and spec == line.description
            and unit in (unit_ref.code, unit_ref.display_name) and currency == currency_ref.code)
    try:
        require(Decimal(quantity) == line.quantity)
    except InvalidOperation:
        unavailable("nccq_result_quantity_invalid")
    require(re.fullmatch(r"[1-9][0-9]{0,12}(?:\.[0-9]{1,2})?|0\.[0-9]{1,2}", amount) is not None)
    amount = Decimal(amount)
    require(0 < amount <= Decimal("9999999999999.99"))
    return amount


def prove_actual_item(db, snapshot, result, command, terms):
    state = snapshot.supplier_quotes
    revision = state.revisions.get(command.quote_revision_id)
    confirmation = state.records.get(command.quote_confirmation_id)
    require(state.intact and revision is not None and confirmation is not None and confirmation.kind == "confirmation"
            and confirmation.revision_id == revision.id and state.confirmed_heads.get(revision.quote_id) == revision
            and state.heads.get(revision.quote_id) == revision and state.status.get(revision.id) == "confirmed")
    reasons = set(state.reasons.get(revision.id, ())) - {"quote_expired"}
    if "supplier_not_current" in reasons:
        from app.modules.project_master_data.application.supplier_quote_authority import supplier_binding

        supplier = state.suppliers.get(revision.supplier_id)
        require(supplier is not None and supplier.status == "active" and supplier.merged_into_supplier_id is None)
        current = supplier_binding(supplier)
        prior = revision.content_binding["supplier"]
        require(all(current[key] == prior[key] for key in ("id", "organization_id", "status", "merged_into", "identity_sha256")))
        reasons.remove("supplier_not_current")
    require(not reasons)
    require(not any(item.quote_id == revision.quote_id for item in state.concerns.values()))
    item = state.items.get(revision.id, {}).get(result.origin_line_id)
    require(item is not None and item.id == command.quote_item_id
            and str(item.id) in confirmation.content_binding.get("confirmed_items", []))
    quote_terms = revision.content_binding["terms"]
    require(all(quote_terms.get(key) == value for key, value in terms.model_dump().items() if key != "version"))
    currency = db.get(Currency, result.currency_id, populate_existing=True)
    require(currency is not None and currency.code == terms.currency)
    source, available = retained_source(db, org_id=result.organization_id, project_id=result.project_id,
                                        document_id=revision.quote_id, revision_id=revision.source_revision_id)
    require(available and source == revision.content_binding["source"])
    return revision, confirmation, item, source
