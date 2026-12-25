"""Real V1 producer and R2 history-to-proposal acceptance on PostgreSQL."""

import io
import hashlib
import os
from contextlib import ExitStack
from unittest.mock import patch
import stat
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from uuid import UUID, uuid4

from docx import Document
from fastapi import HTTPException, Request, Response, UploadFile
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.workbench import create_session
from app.api.asset_identity import create_canonical_asset, update_canonical_asset
from app.api.auth import LoginRequest, login
from app.api.projects import update_project_asset_line
from app.core.rbac import require_permission
from app.core.security import hash_password
from app.modules.document_engine_intelligence.application.dossier_bundle_service import (
    DossierSourceSpec, create_paired_dossier_bundle,
)
from app.modules.excel_import.application.column_mapping_service import (
    confirm_column_mapping, materialize_confirmed_mapping_to_staging, propose_column_mapping,
)
from app.modules.excel_import.application.mapping_authority import authority_slot
from app.modules.excel_import.application.source_artifact_service import upload_source_artifact
from app.modules.excel_import.application.workbook_structure_service import analyze_source_artifact_structure
from app.modules.excel_import.infrastructure.object_storage import ObjectNotFound, ObjectStat
from app.modules.excel_import.models import DossierExtractedRow, DossierRowAlignment, LearningFeedbackEvent
from app.modules.document_workspace.domain.document_blob_store import (
    BlobReadStatus, ChecksumVerification, ChecksumVerificationStatus, CreateImmutableResult,
    CreateImmutableStatus, ObjectObservation, ObjectObservationStatus, VerifiedBlobRead,
)
from app.modules.document_workspace.application import quotation_document_import_service as quotation_import
from app.modules.document_workspace.models import StorageObjectBinding
from app.modules.document_workspace.quotation_document_import_schemas import ImportCommand, validate_original
from app.modules.project_master_data.application.asset_review_authority import canonical_digest, lock_project
from app.modules.project_master_data.application.case_cutover_authority import read_session
from app.modules.project_master_data.application.nccq_history_authority import ResultSourceEvidence
from app.modules.project_master_data.application.nccq_history_commands import execute_history, _registry_digest
from app.modules.project_master_data.application import preliminary_result_service as result_service
from app.modules.project_master_data.application.official_intake_service import commit_project_official_intake
from app.modules.project_master_data.application.preliminary_analysis_service import finalize_preliminary_analysis
from app.modules.project_master_data.models import (
    AssetFamily, AssetLineHumanDecision, AuditEvent, Customer, KnowledgeVersion, OrganizationProfile, Project, ProjectAssetImportBatch, ProjectAssetImportStagingRow,
    Role, TaxonomyNode, Unit, User, UserRole,
)
from app.modules.project_master_data.asset_identity_schemas import CanonicalAssetCreate, CanonicalAssetUpdate
from app.modules.project_master_data.nccq_history_models import NccqAdmission, NccqHistoricalVersion, NccqReuseHandoff
from app.modules.project_master_data.nccq_history_schemas import AcceptHistoryResult, CaptureObservation, ChangeHistoryVersion, ProposeHistoryVersion
from app.modules.project_master_data.schemas import ProjectAssetLineUpdate
from app.modules.project_master_data.workbench_schemas import WorkbenchSessionCreate
from tests import test_g2_asset_workbench as workbench
from tests import test_g2_price_evidence as price_evidence
from tests import test_g2_supplier_quotes as quotes
from tests.test_g2_authority import _apply, _ready
from tests.test_g2_line_decisions import snapshot
from tests.test_s13_pr_004_column_mapping import _xlsx_bytes
from tests.test_s15_pr_003_docx_extraction import SourceBackedSeed, _add_table, _extract_and_complete
from tests.test_s15_pr_004_paired_alignment import _generate_and_complete
from tests.rt_b2_nccq_browser_app import AdmittedCase, DecideIdentity, run_identity_decision
from tests.rt_b2_pg_lanes import ROLES, guarded_engine


ORIGIN = "http://127.0.0.1:46720"


class RetainedSyntheticFiles:
    """Bounded byte store for real predecessor import reads on the owned F volume."""

    def __init__(self, folder):
        self.folder = folder
        self.folder.mkdir(exist_ok=False)

    def _path(self, key):
        return self.folder / hashlib.sha256(key.encode()).hexdigest()

    def put_stream(self, key, stream, *, content_type, expected_size=None):
        value = stream.read(10 * 1024 * 1024 + 1)
        if len(value) > 10 * 1024 * 1024 or (expected_size is not None and len(value) != expected_size):
            raise ValueError("Fixture size mismatch")
        with self._path(key).open("xb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        return ObjectStat(len(value), hashlib.md5(value, usedforsecurity=False).hexdigest(), content_type)

    def head(self, key):
        try:
            with self._path(key).open("rb") as handle:
                value = handle.read(10 * 1024 * 1024 + 1)
        except FileNotFoundError:
            return None
        if len(value) > 10 * 1024 * 1024:
            raise ValueError("Fixture size mismatch")
        return ObjectStat(len(value), hashlib.md5(value, usedforsecurity=False).hexdigest())

    def open_stream(self, key):
        try:
            return self._path(key).open("rb")
        except FileNotFoundError as exc:
            raise ObjectNotFound from exc

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)

    def ensure_bucket(self):
        assert self.folder.is_dir()


class RetainedQuotationFiles(RetainedSyntheticFiles):
    provider_kind = "local"

    @staticmethod
    def _identity(meta):
        if not stat.S_ISREG(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 1024:
            raise ValueError("Unsafe fixture object file")
        created = getattr(meta, "st_birthtime_ns", meta.st_ctime_ns)
        version = hashlib.sha256(f"{meta.st_dev}:{meta.st_ino}:{created}:{meta.st_mtime_ns}".encode()).hexdigest()
        return version, datetime.fromtimestamp(created / 1_000_000_000, timezone.utc)

    async def observe(self, *, object_key):
        try:
            meta = self._path(object_key).lstat()
            version, created = self._identity(meta)
            return ObjectObservation(ObjectObservationStatus.PRESENT, meta.st_size, version, None, created)
        except FileNotFoundError:
            return ObjectObservation(ObjectObservationStatus.ABSENT)
        except (OSError, ValueError):
            return ObjectObservation(ObjectObservationStatus.UNAVAILABLE)

    async def create_immutable(self, *, object_key, content, byte_length, expected_sha256):
        if not 0 < byte_length <= 32_000_000:
            return CreateImmutableResult(CreateImmutableStatus.REJECTED)
        stage = self.folder / f"{uuid4().hex}.stage"
        destination = self._path(object_key)
        digest = hashlib.sha256()
        length = 0
        try:
            with stage.open("xb") as handle:
                async for chunk in content:
                    length += len(chunk)
                    if length > byte_length:
                        return CreateImmutableResult(CreateImmutableStatus.REJECTED)
                    digest.update(chunk)
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            if length != byte_length or digest.hexdigest() != expected_sha256:
                return CreateImmutableResult(CreateImmutableStatus.REJECTED)
            try:
                os.link(stage, destination)
                status = CreateImmutableStatus.CREATED
            except FileExistsError:
                status = CreateImmutableStatus.ALREADY_EXISTS
            observed = await self.observe(object_key=object_key)
            return CreateImmutableResult(status, provider_object_version=observed.provider_object_version)
        finally:
            stage.unlink(missing_ok=True)

    async def read_verified(self, *, object_key, expected_sha256, expected_byte_length, max_bytes):
        if not 0 < expected_byte_length <= min(max_bytes, 32_000_000):
            return VerifiedBlobRead(BlobReadStatus.REJECTED)
        path = self._path(object_key)
        try:
            identity = self._identity(path.lstat())
            with path.open("rb") as handle:
                initial = self._identity(os.fstat(handle.fileno()))
                content = handle.read(expected_byte_length + 1)
                final = self._identity(os.fstat(handle.fileno()))
            if initial != identity or final != identity or self._identity(path.lstat()) != identity:
                return VerifiedBlobRead(BlobReadStatus.UNAVAILABLE)
        except FileNotFoundError:
            return VerifiedBlobRead(BlobReadStatus.ABSENT)
        except (OSError, ValueError):
            return VerifiedBlobRead(BlobReadStatus.UNAVAILABLE)
        digest = hashlib.sha256(content).hexdigest()
        if len(content) != expected_byte_length or digest != expected_sha256:
            return VerifiedBlobRead(BlobReadStatus.MISMATCH, None, digest, len(content))
        return VerifiedBlobRead(BlobReadStatus.MATCH, content, digest, len(content))

    async def verify_checksum(self, *, object_key, expected_sha256, expected_byte_length):
        result = await self.read_verified(object_key=object_key, expected_sha256=expected_sha256,
                                          expected_byte_length=expected_byte_length, max_bytes=32_000_000)
        state = {BlobReadStatus.REJECTED: ChecksumVerificationStatus.UNVERIFIABLE}.get(result.status)
        return ChecksumVerification(state or ChecksumVerificationStatus(result.status.value),
                                    result.observed_sha256, result.observed_byte_length)


def origin_intake(db, files, shared=None, *, line_count=3):
    suffix = uuid4().hex[:12]
    if shared is None:
        org = OrganizationProfile(legal_name="Synthetic R2 origin", organization_slug=f"rt-b2-{suffix}", status="active")
        db.add(org)
        db.flush()
        actor = User(organization_id=org.id, email=f"rt-b2-{suffix}@example.com", full_name="Synthetic R2 reviewer", status="active")
        db.add(actor)
        db.flush()
        customer = Customer(organization_id=org.id, legal_name="Synthetic R2 customer", created_by=actor.id, status="active")
        role = Role(code=f"rt-b2-{suffix}", display_name="Synthetic R2 origin operator", permissions=[
            "project:read", "project:update", "workbench:open", "workbench:edit",
            "project:preliminary_analysis:finalize", "project:preliminary_result:generate", "project:official_intake:commit",
            "document_intelligence:job:create", "asset_identity:asset:create", "asset_identity:asset:update", "asset_identity:approve",
            "knowledge:update", "knowledge:approve", "knowledge:read",
        ])
        db.add_all((customer, role))
        db.flush()
        db.add(UserRole(user_id=actor.id, role_id=role.id, is_active=True))
    else:
        org, actor, customer, role = (shared[key] for key in ("org", "user", "customer", "role"))
    project = Project(organization_id=org.id, customer_id=customer.id, name="Synthetic R2 V1 origin", code=f"RTB2-{suffix}",
                      status="draft", created_by=actor.id)
    db.add(project)
    db.flush()
    batch = ProjectAssetImportBatch(organization_id=org.id, project_id=project.id, source_filename="history.xlsx",
                                    status="created", created_by_user_id=actor.id)
    db.add(batch)
    db.flush()
    project.current_preliminary_import_batch_id = batch.id
    db.commit()
    scope = dict(org_id=org.id, project_id=project.id, batch_id=batch.id)
    data = _xlsx_bytes(asset_rows=line_count)
    upload = UploadFile(file=io.BytesIO(data), filename="history.xlsx")
    artifact = upload_source_artifact(db, **scope, file=upload, request=Request({"type": "http", "headers": []}),
                                      current_user=actor, storage=files)
    structure = analyze_source_artifact_structure(db, **scope, artifact_id=artifact.id, current_user=actor, storage=files)
    print(f"Existing upload and workbook analyzer PASS, candidates={structure.candidate_count}", flush=True)
    proposal = propose_column_mapping(db, **scope, actor=actor, artifact_id=artifact.id, snapshot_id=structure.id,
                                      candidate_index=0, command_id=uuid4()).decision
    project_scope = dict(org_id=org.id, project_id=project.id)
    slot = authority_slot(db, **project_scope)
    decision = confirm_column_mapping(db, **scope, actor=actor, proposal_decision_id=proposal.id,
                                      mapping_snapshot=proposal.mapping_snapshot, memory_scope="none", command_id=uuid4(),
                                      expected_selection_revision=slot.selection_revision if slot else 0)
    slot = authority_slot(db, **project_scope)
    usage = materialize_confirmed_mapping_to_staging(db, **scope, actor=actor, confirmation_decision_id=decision.id,
                                                    expected_selection_revision=slot.selection_revision, command_id=uuid4(), storage=files)
    rows = db.query(ProjectAssetImportStagingRow).filter_by(organization_id=org.id, project_id=project.id,
                                                           import_batch_id=batch.id).all()
    assert len(rows) == line_count
    if not db.query(Unit).filter_by(display_name=rows[0].proposed_unit, status="active").first():
        db.add(Unit(code=f"rtb2-{suffix[:6]}", display_name=rows[0].proposed_unit, status="active"))
        db.commit()
    line_manifest = [{"identity": row.proposed_asset_name, "accepted_price_basis": "Independent synthetic price",
                      "confirmed_reference_price": 100.0, "transport_percentage": 0.0, "proposed_unit_price": 100.0,
                      "human_line_confirmed": True, "has_unresolved_blocking_line": False,
                      "source_row_number": row.source_row_number, "quantity": float(row.proposed_quantity)} for row in rows]
    analysis = finalize_preliminary_analysis(db, **project_scope, actor=actor, expected_project_version=project.row_version,
                                            import_batch_id=batch.id, source_artifact_id=artifact.id, structure_snapshot_id=structure.id,
                                            mapping_decision_id=decision.id, mapping_profile_usage_id=usage.id,
                                            mapping_decision_digest_sha256=decision.mapping_digest_sha256,
                                            profile_usage_mapping_digest_sha256=usage.mapping_digest_sha256,
                                            line_manifest=line_manifest, idempotency_key=f"rt-b2-analysis-{suffix}", confirmed=True)
    with patch.object(result_service, "get_object_storage", return_value=files):
        result = result_service.generate_preliminary_result_artifact(db, **project_scope, actor=actor,
                    preliminary_analysis_snapshot_id=analysis.id, expected_project_version=project.row_version,
                    idempotency_key=f"rt-b2-result-{suffix}", confirmed=True)
    commit_project_official_intake(db, **project_scope, actor=actor, preliminary_result_artifact_id=result.id,
            expected_project_version=project.row_version, expected_preliminary_result_version=result.version,
            idempotency_key=f"rt-b2-intake-{suffix}", confirmed=True)
    return dict(org=org, project=project, user=actor, role=role, batch=batch, source=artifact,
                structure=structure, staging_rows=rows, customer=customer)


def source_pair(db, entry, files):
    document = Document()
    document.add_heading("BÁO CÁO THẨM ĐỊNH GIÁ – DỮ LIỆU KIỂM THỬ", level=1)
    lines = sorted(snapshot(db, entry).lines, key=lambda row: row.asset_name)
    _add_table(document, "Bảng tổng hợp kết quả định giá", [
        ["STT", "Tên tài sản", "ĐVT", "Số lượng", "Thông số kỹ thuật", "Tiền tệ", "Đơn giá thẩm định", "Giá trị thẩm định"],
        *[[i, line.asset_name, line.unit.display_name, str(int(line.quantity)), line.description,
           "VND", "100", str(int(line.quantity) * 100)] for i, line in enumerate(lines, 1)],
    ])
    report_buffer = io.BytesIO()
    document.save(report_buffer)
    report = report_buffer.getvalue()
    report_key = f"dossier/{uuid4().hex}.docx"
    files.put_stream(report_key, io.BytesIO(report), content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    artifact = entry["source"]
    with files.open_stream(artifact.storage_object_key) as handle:
        excel = handle.read(10 * 1024 * 1024 + 1)
    assert hashlib.sha256(excel).hexdigest() == artifact.checksum_sha256
    bundle, source_files = create_paired_dossier_bundle(db, actor=entry["user"], org_id=entry["org"].id,
        customer_id=entry["customer"].id, project_id=entry["project"].id, bundle_code=f"RTB2-{uuid4().hex[:10]}", files=[
            DossierSourceSpec("customer_asset_list", "history.xlsx", len(excel), artifact.checksum_sha256, artifact.storage_object_key),
            DossierSourceSpec("final_appraisal_report", "report.docx", len(report), hashlib.sha256(report).hexdigest(), report_key),
        ])
    source_by_role = {row.file_role: row for row in source_files}
    seed = SourceBackedSeed(actor=entry["user"], bundle_id=bundle.id,
        excel_source=source_by_role["customer_asset_list"], report_source=source_by_role["final_appraisal_report"],
        storage=files, excel_bytes=excel, docx_bytes=report)
    excel_snapshot = _extract_and_complete(db, seed, seed.excel_source, key=f"extract-{bundle.id}-xlsx")
    report_snapshot = _extract_and_complete(db, seed, seed.report_source, key=f"extract-{bundle.id}-docx")
    alignment = _generate_and_complete(db, seed, excel_snapshot_id=excel_snapshot.id,
                                       report_snapshot_id=report_snapshot.id, key=f"align-{bundle.id}")
    rows = db.query(DossierRowAlignment).filter_by(alignment_run_id=alignment.id).all()
    official_rows = {staging.source_row_number for staging in entry["staging_rows"]}
    matched = {}
    for row in rows:
        excel_row = db.get(DossierExtractedRow, row.excel_row_id)
        row_no = excel_row.locator_json.get("source_row_number")
        if excel_row.locator_json.get("sheet_name") != "PD-001" or row_no not in official_rows:
            continue
        assert row_no not in matched and row.final_result_row_id and row.state in {"candidate", "review_required"}
        result_row = db.get(DossierExtractedRow, row.final_result_row_id)
        matched[row_no] = (row.id, excel_row.id, result_row.id)
        print(f"Paired extraction alignment: {row.state}, Excel locator={excel_row.locator_json}, "
              f"DOCX locator={result_row.locator_json}", flush=True)
    assert set(matched) == official_rows and len(set(matched.values())) == 3
    return bundle.id, alignment.id, matched, seed.report_source.id


def capture_observation(open_app, request, project_id, session_id, line_id, storage, *, kind="HISTORY_V1"):
    command = CaptureObservation(contract_version="nccq-history-v1", workbench_session_id=session_id, command_id=uuid4(),
                                 operation="capture_observation", line_id=line_id)
    capture = execute_history(open_app, request, project_id, command, storage, kind=kind)
    assert capture["operation"] == "capture_observation"
    return UUID(capture["outcome"])


def identity_owner(db, ordinary, entry, open_app, request, storage):
    # Fixture-owned draft masters only. Canonical creation and activation use existing owners.
    actor = entry["user"]
    suffix = uuid4().hex[:12]
    node = TaxonomyNode(level="category", code=f"rtb2-{suffix}", name_vi="Synthetic R2 category", created_by=actor.id)
    db.add(node)
    db.flush()
    family = AssetFamily(taxonomy_node_id=node.id, code=f"rtb2-{suffix}", name_vi="Synthetic R2 family")
    db.add(family)
    db.commit()
    case = snapshot(db, entry)
    line = case.lines[0]
    staging = next(row for row in case.rows if row.id == line.source_staging_row_id)
    canonical = create_canonical_asset(CanonicalAssetCreate(asset_family_id=family.id, primary_taxonomy_node_id=node.id,
        standard_name=line.asset_name), db=db, current_user=require_permission("asset_identity:asset:create")(actor, db))
    canonical = update_canonical_asset(canonical.id, CanonicalAssetUpdate(status="active"),
        db=db, current_user=require_permission("asset_identity:asset:update")(actor, db))
    db.commit()
    org_id, project_id = entry["org"].id, entry["project"].id
    actor_id, canonical_id = actor.id, canonical.id
    observation_id = capture_observation(open_app, request, project_id, entry["session"].id, line.id, storage)
    case = AdmittedCase(org_id, entry["org"].organization_slug, actor_id, actor.email, project_id, entry["session"].id, "HISTORY_V1")
    body = DecideIdentity(workbench_session_id=case.workbench_id, observation_id=observation_id, canonical_id=canonical_id, command_id=uuid4())
    decision_id = run_identity_decision(open_app, request, case, body)
    with Session(ordinary, expire_on_commit=False) as writer:
        feedback = writer.query(LearningFeedbackEvent).filter_by(organization_id=org_id, source_decision_id=decision_id).one()
        assert feedback.target_id == canonical_id
        audit = writer.query(AuditEvent).filter_by(entity_id=decision_id, event_name="AssetIdentityDecisionConfirmed").one()
        assert audit.organization_id == org_id and audit.actor_user_id == actor_id
        print("Legacy human identity owner wrote decision, feedback and scoped audit as rt_b2_app", flush=True)
        return line.id, staging.source_row_number, observation_id, decision_id, canonical.id


def authenticated_request(db, entry):
    password = uuid4().hex + uuid4().hex
    actor = entry["user"]
    actor.password_hash = hash_password(password)
    db.commit()
    response = Response()
    login(LoginRequest(organization_slug=entry["org"].organization_slug, email=actor.email, password=password),
          response, Request({"type": "http", "headers": []}), db=db)
    cookies = SimpleCookie()
    for value in response.headers.getlist("set-cookie"):
        cookies.load(value)
    headers = [(b"origin", ORIGIN.encode()),
               (b"cookie", "; ".join(f"{key}={value.value}" for key, value in cookies.items()).encode()),
               (b"x-csrf-token", cookies["XSRF-TOKEN"].value.encode())]
    return Request({"type": "http", "headers": headers}), password


def retain_quotation(db, entry, request, store, ordinal, amount):
    auth = read_session(db, request)
    scope = dict(org_id=auth.organization_id, project_id=entry["project"].id, actor_id=auth.user_id, session_id=auth.id)
    original = validate_original(f"quote-{ordinal}.txt", "text/plain", f"Synthetic issuer {ordinal}, VND {amount}/item.\n".encode())
    bind = db.get_bind()
    db.commit()
    with patch.object(quotation_import, "engine", bind), patch.object(quotation_import, "SessionLocal", sessionmaker(bind=bind)):
        context = quotation_import.import_context(**scope, blob_store=store)
        assert context["can_import"]
        command = ImportCommand(contract_version=quotation_import.CONTRACT, command_id=uuid4(), confirm=True,
            expected_case_version=context["case_version"], expected_project_row_version=context["project_row_version"],
            expected_sha256=original.sha256, expected_byte_length=len(original.content))
        receipt, created = quotation_import.import_original(**scope, command=command, original=original, blob_store=store)
    assert created and receipt["outcome"] == "finalized" and receipt["source"]["available"] and receipt["generation"] == 1
    db.expire_all()
    binding = db.get(StorageObjectBinding, UUID(receipt["binding_id"]))
    assert binding.content_sha256 == original.sha256 and binding.byte_length == len(original.content)
    return binding


def b2_historical_commands(db, roles, entry, paired, files, quote_state, request, raw_password):
    from datetime import date
    from app.modules.project_master_data.application.nccq_history_commands import _history_receipt
    actor = entry["user"]
    project = entry["project"]
    checked = snapshot(db, entry)
    quotes_by_issuer = sorted(quote_state.confirmed_heads.values(), key=lambda row: row.supplier_id)
    assert len(quotes_by_issuer) == 3
    quote = quotes_by_issuer[0]
    terms = {name: quote.content_binding["terms"][name] for name in (
        "currency", "tax", "delivery", "condition", "warranty", "payment", "limitations", "comparison_basis"
    )}
    terms = {"version": 1, **terms}
    lock_project(db, org_id=entry["org"].id, project_id=project.id)
    with Session(roles[2]) as provisioner:
        db.commit()
        lock_project(provisioner, org_id=entry["org"].id, project_id=project.id)
        provisioner.add(NccqAdmission(organization_id=entry["org"].id, project_id=project.id, id=uuid4(), kind="HISTORY_V1",
            epoch=None, cutover_receipt_id=None, terms_version=1, comparison_terms=terms, terms_sha256=canonical_digest(terms),
            admitted_by_user_id=actor.id, created_at=datetime.now(timezone.utc)))
        provisioner.commit()
    immutable = {"contract_version": "nccq-history-v1", "workbench_session_id": entry["session"].id}

    def read_object(source):
        path = files._path(source.storage_object_key)
        before = RetainedQuotationFiles._identity(path.lstat())
        with files.open_stream(source.storage_object_key) as opened:
            data = opened.read(10 * 1024 * 1024 + 1)
        assert RetainedQuotationFiles._identity(path.lstat()) == before
        return data, before[0]

    retained = db.info["supplier_quote_blob_store"]
    storage = ResultSourceEvidence(read_object)

    def open_app():
        conn = Session(roles[1])
        conn.info["supplier_quote_blob_store"] = retained
        return conn

    identity = identity_owner(db, roles[1], entry, open_app, request, storage)
    bundle, run, alignment_by_row, report = paired
    line_id, row_no, observation_id, identity_id, _ = identity
    alignment, excel_row, result_row = alignment_by_row[row_no]
    currency = next(line.appraised_currency_id for line in checked.lines if line.id == line_id)
    result = execute_history(open_app, request, project.id, AcceptHistoryResult(**immutable, command_id=uuid4(),
        operation="accept_result", confirm=True, origin_line_id=line_id, observation_id=observation_id, identity_decision_id=identity_id,
        bundle_id=bundle, alignment_run_id=run, alignment_id=alignment, excel_row_id=excel_row, final_result_row_id=result_row,
        report_source_id=report, origin_price_confirmation_id=checked.price_evidence.latest.id,
        origin_seal_id=checked.seal.id, currency_id=currency, result_date=date.today(), amount_column=6), storage)
    result_id = UUID(result["outcome"])
    scope = entry["org"].id, project.id
    published = []
    for quote in quotes_by_issuer:
        confirmation = next(row for row in quote_state.records.values()
                            if row.kind == "confirmation" and row.revision_id == quote.id)
        item = quote_state.items[quote.id][line_id]
        candidate = execute_history(open_app, request, project.id, ProposeHistoryVersion(**immutable, command_id=uuid4(),
            operation="propose_version", result_id=result_id, quote_revision_id=quote.id, quote_confirmation_id=confirmation.id,
            quote_item_id=item.id, expected_predecessor_id=None, expected_predecessor_origin_id=None), storage)
        version_id = UUID(candidate["outcome"])
        for action in ("review_approve", "activate"):
            with open_app() as reader:
                version = reader.get(NccqHistoricalVersion, (*scope, version_id))
                registry = reader.get(KnowledgeVersion, version.knowledge_version_id)
                latest = _history_receipt(reader, version)
                invocation = ChangeHistoryVersion(**immutable, command_id=uuid4(), operation=action, confirm=True,
                    version_id=version_id, expected_event_id=latest.id, expected_registry_sha256=_registry_digest(registry),
                    rationale="Explicit synthetic exact evidence review")
            execute_history(open_app, request, project.id, invocation, storage)
        with open_app() as reader:
            version = reader.get(NccqHistoricalVersion, (*scope, version_id))
            registry = reader.get(KnowledgeVersion, version.knowledge_version_id)
            latest = _history_receipt(reader, version)
            assert registry.status == "active" and latest.operation == "activate"
            assert version.actual_unit_price == item.unit_price
            published.append((quote.supplier_id, version.id, latest.id, format(item.unit_price.normalize(), "f")))
    return identity, (request, terms, storage, result_id, tuple(published), raw_password)


def target_tracer(db, roles, entry, files, identity, historical, *, populate=False, line_count=3, split=False,
                  consume_quote_snapshot=None):
    migrator, ordinary, provisioner = roles[:3]
    from tests import test_rt_a2_cutover_postgresql as a2
    from tests import test_rt_a3_price_work_postgresql as a3
    from tests import test_rt_b1_group_trio_postgresql as b1
    from app.modules.project_master_data.application import price_work_recovery, price_work_transactions, supplier_group_commands, supplier_group_transactions
    from app.modules.project_master_data.application.case_policy import enroll_dormant_case_policy
    from app.modules.project_master_data.application.nccq_commands import (
        execute_nccq_proposal, prepare_nccq, prepare_quote_data_snapshot, read_nccq_proposal_receipt,
    )
    from app.modules.project_master_data.application.nccq_history_commands import _history_receipt
    from app.modules.project_master_data.application.nccq_reuse_handoff import confirm_price_work_with_reuse
    from app.modules.project_master_data.models import Currency, Supplier
    from app.modules.project_master_data.supplier_group_schemas import CONTRACT, SetPartition

    request, terms, storage, result_id, published, password = historical
    target = origin_intake(db, files, entry, line_count=line_count)
    project, org, actor = target["project"], target["org"], target["user"]
    enroll_dormant_case_policy(db, organization_id=org.id, project_id=project.id)
    db.commit()
    _apply(db, target, _ready(db, target))
    target["session"] = create_session(WorkbenchSessionCreate(project_id=project.id), Response(), db=db,
        current_user=require_permission("workbench:open")(actor, db))
    currency = db.query(Currency).filter_by(code="VND").one()
    for line in snapshot(db, target).lines:
        target["line_id"] = line.id
        update_project_asset_line(project.id, line.id, ProjectAssetLineUpdate(row_version=line.row_version,
                                  appraised_currency_id=currency.id), db=db, current_user=require_permission("project:update")(actor, db))
        for field, value in (("description", f"Verified specification for {line.asset_name}"), ("appraised_unit_price", "100")):
            version = workbench.human_commit(db, target, field, value)
            workbench.commit_saved(db, target, field, version)
            db.commit()
    workbench.accept_all(db, target)
    workbench.execute(db, target, workbench.request_for(db, target))
    db.commit()
    source_line_id, _, _, _, canonical_id = identity
    source_line = next(row for row in snapshot(db, entry).lines if row.id == source_line_id)
    target_snapshot = snapshot(db, target)
    selected_line = next(row for row in target_snapshot.lines if row.asset_name == source_line.asset_name)
    db.commit()

    def open_app():
        conn = Session(ordinary, autoflush=False)
        conn.info["supplier_quote_blob_store"] = db.info["supplier_quote_blob_store"]
        return conn

    case = dict(migrator=migrator, app=ordinary, fixture=provisioner, organization_id=org.id, actor_id=actor.id,
                project_id=project.id, workbench_id=target["session"].id, request=request,
                currencies={line.id: currency.id for line in target_snapshot.lines}, unit=selected_line.unit.code)
    with ExitStack() as stack:
        for module in (a2.cutover, price_work_recovery, price_work_transactions, supplier_group_commands, supplier_group_transactions):
            stack.enter_context(patch.object(module, "_open_guarded_case_session", open_app))
        result = a2._execute(case, a2._command(case))
        assert result.outcome.epoch == 1
        with open_app() as witness:
            from app.modules.project_master_data.models import ProjectCasePolicyJournal
            case["cutover"] = witness.get(ProjectCasePolicyJournal, (org.id, project.id, 1)).receipt_id
        b1._admit(case)
        with pytest.raises(HTTPException) as missing_admission:
            capture_observation(open_app, request, project.id, target["session"].id, selected_line.id, storage, kind="TARGET_B2")
        assert missing_admission.value.detail == {"error_code": "nccq_admission_required"}
        with Session(provisioner) as owner, owner.begin():
            lock_project(owner, org_id=org.id, project_id=project.id)
            owner.add(NccqAdmission(organization_id=org.id, project_id=project.id, id=uuid4(), kind="TARGET_B2",
                epoch=1, cutover_receipt_id=case["cutover"], terms_version=1, comparison_terms=terms,
                terms_sha256=canonical_digest(terms), admitted_by_user_id=actor.id, created_at=datetime.now(timezone.utc)))
        assert prepare_nccq(open_app, request, project.id, target["session"].id, storage) == {
            "readiness": "HOLD", "reason": "supplier_group_current_price_work_required", "groups": [], "actual_coverage": 0,
        }
        observation_id = capture_observation(open_app, request, project.id, target["session"].id, selected_line.id, storage, kind="TARGET_B2")
        target_case = AdmittedCase(org.id, org.organization_slug, actor.id, actor.email, project.id, target["session"].id, "TARGET_B2")
        body = DecideIdentity(workbench_session_id=target_case.workbench_id, observation_id=observation_id,
                             canonical_id=canonical_id, command_id=uuid4())
        selection_identity = observation_id, run_identity_decision(open_app, request, target_case, body)
        source, revision = a3._local(case)
        selected = {line.line_id: a3._selection(case, line.line_id, source.source_id, revision) for line in a3._prepare(case).line_versions}
        prepared = a3._prepare(case)
        command = a3.commands.ConfirmPriceWork(**a3._token(case), contract_version="price-work-confirmation-v2",
            expected_predecessor_id=None, expected_workbench_confirmation_id=prepared.workbench_confirmation_id,
            lines=[dict(line_id=line.line_id, row_version=line.row_version, official_p="100", currency_id=currency.id,
                        selection_ids=[selected[line.line_id]], attestation="Confirm exact independent synthetic evidence") for line in prepared.line_versions])
        history_supplier_id = published[0][0]
        handoff = {"version": 1, "lines": [
            dict(line_id=line.line_id, outcome="MATCH", review_note="Exact approved historical identity", observation_id=selection_identity[0],
                identity_decision_id=selection_identity[1], result_origin_project_id=entry["project"].id, result_id=result_id,
                selections=[dict(supplier_id=supplier, origin_project_id=entry["project"].id, version_id=version,
                                 activation_receipt_id=activation) for supplier, version, activation, _ in published]) if line.line_id == selected_line.id else
            dict(line_id=line.line_id, outcome="NEW", review_note="Explicitly reviewed new synthetic asset") for line in prepared.line_versions
        ]}
        if split:
            matched = next(line for line in handoff["lines"] if line["outcome"] == "MATCH")
            other = next(line for line in handoff["lines"] if line["outcome"] == "NEW")
            first, second, last = matched["selections"]
            invalid = (
                (matched | {"observation_id": identity[2]}, other, "nccq_historical_proof_unavailable"),
                (matched | {"technical_spec_version_id": uuid4()}, other, "nccq_historical_proof_unavailable"),
                (matched | {"line_id": other["line_id"]}, other | {"line_id": matched["line_id"], "outcome": "MISSING_PROOF"},
                 "nccq_historical_proof_unavailable"),
                (matched | {"selections": [first | {"supplier_id": second["supplier_id"]}, last]}, other, "nccq_history_selection_unavailable"),
                (matched | {"selections": [first | {"activation_receipt_id": second["activation_receipt_id"]}, second, last]}, other,
                 "nccq_historical_proof_unavailable"),
            )
            for altered_match, altered_other, code in invalid:
                replay_lines = [altered_match if line is matched else altered_other if line is other else line for line in handoff["lines"]]
                orders = [replay_lines] if altered_match["line_id"] == matched["line_id"] else [replay_lines, list(reversed(replay_lines))]
                for ordered_lines in orders:
                    with pytest.raises(HTTPException) as blocked:
                        confirm_price_work_with_reuse(open_app, request, project.id, command, {"version": 1, "lines": ordered_lines}, storage)
                    assert blocked.value.detail == {"error_code": code}
                    assert a3._prepare(case).status != "COMPLETE"
                    with open_app() as observer:
                        assert observer.scalar(select(NccqReuseHandoff.line_id).filter_by(organization_id=org.id, project_id=project.id)) is None
        confirmation = confirm_price_work_with_reuse(open_app, request, project.id, command, handoff, storage)
        assert a3._prepare(case).status == "COMPLETE"
        print("Actual A3 confirmation and atomic B2 reuse handoff PASS", flush=True)
        if confirm_price_work_with_reuse(open_app, request, project.id, command, handoff, storage)["replayed"] is not True:
            raise AssertionError("Expected exact handoff replay")
        prepared = b1._prepare(case)
        group_id = uuid4()
        issuer_order = [supplier for supplier, _, _, _ in reversed(published)]
        active_lines = prepared["line_ids"]
        groups = []
        if split:
            extra = [Supplier(organization_id=org.id, legal_name=f"Synthetic second group issuer {index}",
                              display_name=f"Synthetic trees {index + 1}",
                              tax_code=uuid4().hex, status="active", created_by=actor.id) for index in range(3)]
            db.add_all(extra)
            db.commit()
            second_id = next(line_id for line_id in active_lines if UUID(str(line_id)) != selected_line.id)
            active_lines = [line_id for line_id in active_lines if line_id != second_id]
            groups = [dict(group_id=uuid4(), group_name="NCCQ second group", line_ids=[second_id],
                           new_supplier_ids=[issuer.id for issuer in extra])]
            prepared = b1._prepare(case)
        b1._execute(case, SetPartition(**prepared["token"], contract_version=CONTRACT, command_id=uuid4(), confirm=True,
            operation="set_partition", groups=[dict(group_id=group_id, group_name="NCCQ tracer", line_ids=active_lines,
            new_supplier_ids=issuer_order), *groups]))
        projection = prepare_nccq(open_app, request, project.id, target["session"].id, storage)
        group = next(group for group in projection["groups"] if group["id"] == str(group_id))
        roster = tuple(AdmittedCase(org.id, org.organization_slug, actor.id, actor.email,
                                    cohort["project"].id, cohort["session"].id, kind)
                       for cohort, kind in ((target, "TARGET_B2"), (entry, "HISTORY_V1")))
        if not populate:
            return dict(roster=roster, storage=storage, quotation_store=db.info["supplier_quote_blob_store"],
                        password=password, request=request, initial=projection, app_factory=open_app,
                        historical_supplier_id=history_supplier_id, history_line=selected_line.id)
        fill_targets = []
        for line in group["lines"]:
            for cell in line["cells"]:
                if cell["fillable"]:
                    fill_targets.append(dict(group_id=group["id"], line_id=line["id"], slot_id=cell["slot_id"], expected_cell_sha256=cell["sha256"]))
        fill_id = uuid4()
        recorded = execute_nccq_proposal(open_app, request, project.id, dict(contract_version="nccq-proposal-v1", operation="fill",
            command_id=fill_id, token=projection["token"], group_id=group["id"], targets=fill_targets), storage)
        projection = prepare_nccq(open_app, request, project.id, target["session"].id, storage)
        group = projection["groups"][0]
        historical_cells = next(line["cells"] for line in group["lines"] if line["id"] == str(selected_line.id))
        assert [UUID(cell["supplier_id"]) for cell in historical_cells] == issuer_order
        assert all(cell["state"] == "HISTORY" for cell in historical_cells)
        assert {cell["supplier_id"]: cell["amount_vnd"] for cell in historical_cells} == {
            str(supplier): amount for supplier, _, _, amount in published
        }
        edits = [dict(action="set", amount_vnd="109", group_id=group["id"], line_id=line["id"], slot_id=cell["slot_id"],
                      expected_cell_sha256=cell["sha256"]) for line in group["lines"] for cell in line["cells"] if cell["amount_vnd"] is None]
        if edits:
            execute_nccq_proposal(open_app, request, project.id, dict(contract_version="nccq-proposal-v1", operation="patch",
                command_id=uuid4(), token=projection["token"], group_id=group["id"], edits=edits), storage)
        final = prepare_quote_data_snapshot(open_app, request, project.id, target["session"].id, group_id,
                                           UUID(historical_cells[0]["slot_id"]), storage)
        assert final["actual_coverage"] == 0 and len(final["lines"]) == line_count
        if consume_quote_snapshot is not None:
            def reconfirm_target_price():
                reconfirm_price(case, open_app, command, handoff, confirmation["result_id"], selected_line.id, selected,
                                source.source_id, revision, storage)

            def change_target_spec(line_id):
                return apply_working_change(case, line_id, "description", "Revised synthetic specification")

            return consume_quote_snapshot(open_app, request, storage, final, target, reconfirm_target_price, change_target_spec)
        assert all(line["proposal"]["amount_vnd"] in {"100", "105", "110", "109", "101", "102"} for line in final["lines"])
        from app.modules.project_master_data.application import supplier_quote_authority

        with patch.object(supplier_quote_authority, "utc_now", return_value=datetime.now(timezone.utc) + timedelta(days=30)):
            aged = prepare_quote_data_snapshot(open_app, request, project.id, target["session"].id, group_id,
                                              UUID(historical_cells[0]["slot_id"]), storage)
        assert aged == final
        manual = next(cell for cell in historical_cells if cell["supplier_id"] != str(history_supplier_id))
        latest = prepare_nccq(open_app, request, project.id, target["session"].id, storage)
        execute_nccq_proposal(open_app, request, project.id, dict(contract_version="nccq-proposal-v1", operation="patch", command_id=uuid4(),
            token=latest["token"], group_id=group["id"], edits=[dict(action="set", group_id=group["id"], line_id=str(selected_line.id),
            slot_id=manual["slot_id"], expected_cell_sha256=manual["sha256"], amount_vnd="177")]), storage)
        reconfirm_price(case, open_app, command, handoff, confirmation["result_id"], selected_line.id, selected, source.source_id, revision, storage)
        pending = prepare_nccq(open_app, request, project.id, target["session"].id, storage)
        assert pending["readiness"] == "HOLD"
        pending_line = next(row for row in pending["groups"][0]["lines"] if row["id"] == str(selected_line.id))
        assert {cell["state"] for cell in pending_line["cells"]} == {"MANUAL", "STALE"}
        execute_nccq_proposal(open_app, request, project.id, dict(contract_version="nccq-proposal-v1", operation="refresh", command_id=uuid4(),
            token=pending["token"]), storage)
        refreshed = prepare_nccq(open_app, request, project.id, target["session"].id, storage)
        assert refreshed["readiness"] == "PREPARATION_READY"
        current_line = next(row for row in refreshed["groups"][0]["lines"] if row["id"] == str(selected_line.id))
        anchor = next(supplier for supplier, _, _, amount in published if amount == "100")
        price_order = [anchor, *(supplier for supplier in issuer_order if supplier != anchor)]
        assert {UUID(cell["supplier_id"]): cell["amount_vnd"] for cell in current_line["cells"]} == {
            supplier: ("177" if str(supplier) == manual["supplier_id"] else ("200", "210", "220")[index])
            for index, supplier in enumerate(price_order)
        }
        source_project = entry["project"].id
        _, version_id, _, amount = published[0]
        with open_app() as ordinary_reader:
            version = ordinary_reader.get(NccqHistoricalVersion, (org.id, source_project, version_id))
            registry = ordinary_reader.get(KnowledgeVersion, version.knowledge_version_id)
            event = _history_receipt(ordinary_reader, version)
            withdraw = ChangeHistoryVersion(contract_version="nccq-history-v1", command_id=uuid4(), operation="withdraw",
                confirm=True, workbench_session_id=entry["session"].id, version_id=version_id, expected_event_id=event.id,
                expected_registry_sha256=_registry_digest(registry), rationale="Explicit withdrawal of synthetic reuse")
        execute_history(open_app, request, source_project, withdraw, storage)
        held = prepare_nccq(open_app, request, project.id, target["session"].id, storage)
        assert held["readiness"] == "HOLD"
        affected = next(row["cells"] for row in held["groups"][0]["lines"] if row["id"] == str(selected_line.id))
        assert [(cell["state"], cell["amount_vnd"], cell["fillable"]) for cell in affected if cell["supplier_id"] == str(history_supplier_id)] == [
            ("STALE", None, False)]
        prior = read_nccq_proposal_receipt(open_app, request, project.id, fill_id, target["session"].id)
        assert prior["result"]["receipt_id"] == recorded["receipt_id"]
        with open_app() as ordinary_reader:
            retained = ordinary_reader.get(NccqHistoricalVersion, (org.id, source_project, version_id))
            assert format(retained.actual_unit_price.normalize(), "f") == amount
            assert _history_receipt(ordinary_reader, retained).operation == "withdraw"
        return final


def apply_working_change(case, line_id, field_key, draft_value):
    from tests import test_rt_a3_price_work_postgresql as a3
    from app.modules.project_master_data.price_work_schemas import ApplyWorkingValue, PriceWorkAuthorityToken, SaveWorkingDraft

    request, project_id = case["request"], case["project_id"]
    prepared = a3._prepare(case)
    line_version = next(line.row_version for line in prepared.line_versions if line.line_id == line_id)
    saved = a3.recovery.save_working_draft(request, project_id, SaveWorkingDraft(
        **prepared.model_dump(include=PriceWorkAuthorityToken.model_fields.keys()), contract_version="asset-line-draft-v2",
        line_id=line_id, expected_row_version=line_version,
        expected_draft_id=None, expected_draft_sha256=None, field_key=field_key, draft_value=draft_value))
    return a3.recovery.apply_working_value(request, project_id, ApplyWorkingValue(
        **a3._token(case), contract_version="asset-line-apply-v2", line_id=line_id, expected_row_version=line_version,
        drafts=[dict(id=saved["draft_id"], field_key=field_key, draft_sha256=saved["draft_sha256"])]))


def reconfirm_price(case, open_app, command, handoff, prior, line_id, selections, source_id, revision, storage):
    from tests import test_rt_a3_price_work_postgresql as a3
    from app.modules.project_master_data.application.nccq_reuse_handoff import confirm_price_work_with_reuse
    from app.modules.project_master_data.asset_review_line_schemas import DecideAssetLineReviewV2, ValidateAssetLineV2
    from app.modules.project_master_data.asset_workbench_schemas import ConfirmAssetWorkbenchV2

    request, project_id = case["request"], case["project_id"]
    applied = apply_working_change(case, line_id, "appraised_unit_price", "200")
    checked = a3.commands.validate_asset_line_v2(request, project_id, line_id, ValidateAssetLineV2(
        **a3._token(case), contract_version="asset-line-validation-v2", expected_row_version=applied["line_row_version"]))
    with open_app() as db:
        old = db.query(AssetLineHumanDecision).filter_by(organization_id=case["organization_id"], project_id=project_id,
                                                       line_id=line_id).order_by(AssetLineHumanDecision.decision_version.desc()).first()
        assert old is not None
        prior_decision = old.id
    a3.commands.decide_asset_line_review_v2(request, project_id, line_id, DecideAssetLineReviewV2(
        **a3._token(case), contract_version="asset-line-human-review-v2", target_review_status="accepted",
        expected_row_version=checked["result"]["line_row_version"], supersedes_decision_id=prior_decision,
        reason_note="Reconfirm changed synthetic appraisal price"))
    ready = a3._prepare(case)
    a3.commands.confirm_asset_workbench_v2(request, project_id, ConfirmAssetWorkbenchV2(
        **a3._token(case), contract_version="asset-workbench-confirmation-v2", expected_line_versions=[line.model_dump() for line in ready.line_versions],
        supersedes_confirmation_id=ready.workbench_confirmation_id, reason_note="Reconfirm exact modified workbench"))
    replacement = a3._selection(case, line_id, source_id, revision, prior=selections[line_id])
    ready = a3._prepare(case)
    versions = {line.line_id: line.row_version for line in ready.line_versions}
    attestations = [line.model_dump() | {"row_version": versions[line.line_id], "official_p": format(line.official_p, "f")}
                    for line in command.lines]
    for line in attestations:
        if line["line_id"] == line_id:
            line.update(official_p="200", selection_ids=[replacement])
    new_command = a3.commands.ConfirmPriceWork(**a3._token(case), contract_version="price-work-confirmation-v2",
        expected_predecessor_id=prior, expected_workbench_confirmation_id=ready.workbench_confirmation_id, lines=attestations)
    recorded = confirm_price_work_with_reuse(open_app, request, project_id, new_command, handoff, storage)
    assert recorded["result_id"] != prior and a3._prepare(case).status == "COMPLETE"


def build_scenario(root, roles, *, populate=False, line_count=3, split=False, consume_quote_snapshot=None):
    migrator, ordinary = roles[:2]
    files = RetainedSyntheticFiles(root / f"origin-files-{uuid4().hex}")
    retained = RetainedQuotationFiles(root / f"retained-quotes-{uuid4().hex}")

    with Session(migrator, expire_on_commit=False) as db:
        entry = origin_intake(db, files)
        _apply(db, entry, _ready(db, entry))
        entry["session"] = create_session(WorkbenchSessionCreate(project_id=entry["project"].id),
                                          Response(), db=db, current_user=entry["user"])
        current = snapshot(db, entry)
        assert current.seal_current and len(current.lines) == 3
        for line in current.lines:
            assert line.source_staging_row_id is not None
        org_id, project_id = entry["org"].id, entry["project"].id
        print("Existing official intake, Apply, exact staging correspondence and Workbench owner PASS", flush=True)
        db.commit()

        with Session(ordinary) as readback:
            lock_project(readback, org_id=org_id, project_id=project_id)
            current = snapshot(readback, entry)
            assert current.seal_current and len(current.lines) == 3
            print("Ordinary-role existing V1 origin projection PASS", flush=True)

        from app.modules.project_master_data.models import Currency, Supplier
        from sqlalchemy.dialects.postgresql import insert

        db.info["supplier_quote_blob_store"] = retained
        currency = db.query(Currency).filter_by(code="VND").first()
        if currency is None:
            db.execute(insert(Currency).values(code="VND", display_name="Vietnamese dong", status="active", decimal_places=0)
                       .on_conflict_do_nothing(index_elements=[Currency.code]))
            db.commit()
            currency = db.query(Currency).filter_by(code="VND").one()
        for line in snapshot(db, entry).lines:
            entry["line_id"] = line.id
            update_project_asset_line(project_id, line.id, ProjectAssetLineUpdate(row_version=line.row_version,
                                      appraised_currency_id=currency.id), db=db,
                                      current_user=require_permission("project:update")(entry["user"], db))
            for field, value in (("description", f"Verified specification for {line.asset_name}"),
                                 ("appraised_unit_price", "100")):
                version = workbench.human_commit(db, entry, field, value)
                workbench.commit_saved(db, entry, field, version)
                db.commit()
        workbench.accept_all(db, entry)
        workbench.execute(db, entry, workbench.request_for(db, entry))
        db.commit()
        price_evidence.execute(db, entry, price_evidence.request_for(db, entry))
        db.commit()
        price_evidence.cover_all(db, entry)
        price_evidence.execute(db, entry, price_evidence.request_for(db, entry, "confirmation"))
        db.commit()
        print("Real A7/A8 and independent V1 Price Evidence confirmation PASS", flush=True)

        request, password = authenticated_request(db, entry)
        for counter, amount in enumerate(("100", "101", "102"), 1):
            supplier = Supplier(organization_id=org_id, legal_name=f"Synthetic historical issuer {counter}", tax_code=uuid4().hex,
                                display_name=f"Synthetic materials {counter}",
                                status="active", created_by=entry["user"].id)
            db.add(supplier)
            db.commit()
            entry["quote_supplier"] = supplier
            entry["quote_binding"] = retain_quotation(db, entry, request, retained, counter, amount)
            terms = dict(quotes.terms(), comparison_basis="same_working_unit_basis", quotation_number=f"Q-{counter}")
            quotes.execute(db, entry, quotes.request_for(db, entry, "registration", terms=terms))
            db.commit()
            for line in snapshot(db, entry).lines:
                quotes.execute(db, entry, quotes.request_for(db, entry, "line-registration", item=quotes.item_for(line, amount)))
                db.commit()
            quotes.execute(db, entry, quotes.request_for(db, entry, "confirmation"))
            db.commit()
        print("Real authenticated V1 TXT import, custody receipt and A13 confirmation for three issuers PASS", flush=True)
        with Session(ordinary) as readback:
            readback.info["supplier_quote_blob_store"] = retained
            lock_project(readback, org_id=org_id, project_id=project_id)
            current = snapshot(readback, entry)
            assert current.supplier_quotes.intact and len(current.supplier_quotes.confirmed_heads) == 3
            assert all(len(current.supplier_quotes.items[quote.id]) == 3 for quote in current.supplier_quotes.confirmed_heads.values())
        pair = source_pair(db, entry, files)
        identity, historical = b2_historical_commands(db, roles, entry, pair, files, current.supplier_quotes, request, password)
        return target_tracer(db, roles, entry, files, identity, historical, populate=populate, line_count=line_count,
                             split=split, consume_quote_snapshot=consume_quote_snapshot)


@pytest.fixture(scope="module")
def candidate_roles():
    engines = tuple(guarded_engine("candidate", role=role) for role in ROLES)
    try:
        yield engines
    finally:
        for engine in engines:
            engine.dispose()


def test_genuine_historical_price_reaches_docq(candidate_roles, tmp_path, monkeypatch):
    from app.api import auth

    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    assert os.environ["VALORA_RT_B2_LANE"] == "candidate"
    proof = build_scenario(tmp_path, candidate_roles, populate=True)
    assert len(proof["lines"]) == 3
    assert proof["actual_coverage"] == 0
    assert any(line["proposal"]["state"] == "HISTORY" for line in proof["lines"])


def test_genuine_partition_keeps_six_issuers_in_two_groups(candidate_roles, tmp_path, monkeypatch):
    from app.api import auth

    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    preparation = build_scenario(tmp_path, candidate_roles, split=True)["initial"]
    assert len(preparation["groups"]) == 2 and preparation["actual_coverage"] == 0
    assert len({line["id"] for group in preparation["groups"] for line in group["lines"]}) == 3
    assert len({slot["issuer_id"] for group in preparation["groups"] for slot in group["slots"]}) == 6
    assert all(len(group["slots"]) == 3 for group in preparation["groups"])
