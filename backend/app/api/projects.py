import hashlib
import hmac
import uuid
import re
import json
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Request, Response
from sqlalchemy.orm import Session
from sqlalchemy import or_, func
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from app.api.auth import get_current_session, session_incarnation, validate_csrf
from app.modules.project_master_data.preliminary_project_create_schemas import (
    CreatePreliminaryRequest, PreliminaryCreateResponse, request_uuid,
)
from app.modules.project_master_data.application.case_policy import (
    enroll_dormant_case_policy,
    lock_case_project,
    require_v1_case_mutation,
)
from app.modules.project_master_data.application.preliminary_project_create_service import (
    Principal, create_preliminary_request, recover_preliminary_request,
)

from app.api.asset_review_lines import router as asset_review_lines_router
from app.api.asset_workbench import router as asset_workbench_router
from app.api.price_evidence import router as price_evidence_router
from app.api.supplier_quotes import router as supplier_quotes_router
from app.api.quotation_documents import router as quotation_documents_router
from app.db import get_db
from app.db.session import get_case_state_db
from app.core.rbac import get_current_user, require_permission
from app.core.audit import log_audit_event
from app.modules.project_master_data.models import (
    User,
    Customer,
    CustomerStatus,
    Currency,
    SignerProfile,
    Project,
    ProjectWorkflowStatus,
    KnowledgeUpdateStatus,
    ProjectAssetLine,
    AssetLineReviewStatus,
    AssetLineValidationStatus,
    ProjectFile,
    FileProcessingStatus,
    Unit,
    WorkbenchSession,
    WorkbenchSessionStatus,
    InlineEditDraft,
    InlineEditDraftStatus,
    UndoRedoStackEntry,
    UndoRedoActionType,
    ProjectAssetImportBatch,
    ProjectAssetImportStagingRow,
    ImportBatchStatus,
    ProjectOfficialIntakeCommit,
    PreliminaryAnalysisSnapshot,
    PreliminaryResultArtifact,
)
from app.modules.project_master_data.schemas import (
    ProjectCreate, ProjectUpdate, ProjectResponse,
    ProjectAssetLineCreate, ProjectAssetLineUpdate, ProjectAssetLineResponse,
    ProjectAssetLinePaginationResponse,
    ProjectFileCreate, ProjectFileResponse,
    ProjectResolutionResponse, CaseStateResponse,
    PreliminaryRequestManagementPage,
    PreliminaryCustomerBindRequest, PreliminaryBatchSwitchRequest,
    PreliminaryAnalysisAttemptClaim, PreliminaryAnalysisAttemptReconcile,
    PreliminaryAnalysisFinalizeRequest, PreliminaryAnalysisFinalizeV3, PreliminaryResultGenerateRequest,
    OfficialIntakeCommitRequest, PreliminaryLifecycleCommandResponse,
    PreliminaryAnalysisCommandResponse, PreliminaryAnalysisReadResponse,
    PreliminaryResultCommandResponse,
    PreliminaryResultReadResponse,
    OfficialIntakeCommitResponse,
    NccSelectionConfirmRequest, NccSelectionCurrentResponse, NccSelectionAggregateResponse,
)
from app.modules.project_master_data.application.ncc_selection_service import (
    build_current_selection_response,
    confirm_ncc_selection,
    get_ncc_selection_aggregate,
    is_ncc_selection_stale,
)
from app.modules.project_master_data.application.case_state_projection import (
    ProjectionError,
    get_case_state_projection,
)
from app.modules.project_master_data.application.preliminary_project_lifecycle_service import (
    bind_preliminary_project_customer,
    switch_current_preliminary_import_batch,
)
from app.modules.project_master_data.application.preliminary_analysis_service import (
    begin_preliminary_analysis_execution,
    claim_preliminary_analysis_attempt,
    finalize_preliminary_analysis,
    mark_preliminary_analysis_unknown,
    read_preliminary_analysis_attempts,
    reconcile_preliminary_analysis_attempt,
)
from app.modules.project_master_data.application.preliminary_result_service import (
    generate_preliminary_result_artifact,
)
from app.modules.project_master_data.application.official_intake_service import (
    commit_project_official_intake,
)
from app.modules.project_master_data.workbench_schemas import (
    ProjectDraftStateResponse,
    AssetLineDraftStateSchema,
    AssetLineDraftSaveRequest,
    AssetLineDraftSaveResponse,
    AssetLineDraftCommitRequest,
    AssetLineDraftCommitResponse,
    ProjectAssetImportBatchCreate,
    ProjectAssetImportBatchResponse,
    ProjectAssetImportBatchApplyRequest,
    ProjectAssetImportBatchValidateRequest,
    ProjectAssetImportBatchApplyResponse,
    ProjectAssetImportStagingRowPaginationResponse
)
from app.modules.project_master_data.commands.commit_asset_line_draft import execute_commit_asset_line_draft
from app.modules.excel_import.application.import_service import upload_excel_file_orchestrator
from app.modules.excel_import.application.source_artifact_service import (
    get_source_artifact,
    list_source_artifacts,
    upload_source_artifact,
)
from app.modules.excel_import.application.workbook_structure_service import (
    analyze_source_artifact_structure,
    get_structure_snapshot,
    list_structure_snapshots,
)
from app.modules.excel_import.application.column_mapping_service import (
    confirm_column_mapping,
    materialize_confirmed_mapping_to_staging,
    propose_column_mapping,
    reject_column_mapping,
    select_legacy_column_mapping,
)
from app.modules.excel_import.application.mapping_recovery_service import get_mapping_recovery_state
from app.modules.excel_import.models import ImportSourceArtifact
from app.modules.excel_import.infrastructure.object_storage import (
    ObjectNotFound, ObjectStorageError, _read_stream_bounded, get_object_storage,
)
from app.modules.excel_import.schemas import (
    ImportSourceArtifactResponse,
    MappingConfirmationRequest,
    MappingDecisionResponse,
    MappingMaterializationRequest,
    MappingMaterializationResponse,
    MappingLegacySelectionRequest,
    MappingLegacySelectionResponse,
    MappingProposalRequest,
    MappingProposalResponse,
    MappingRecoveryStateResponse,
    MappingRejectionRequest,
    WorkbookStructureSnapshotResponse,
)
from app.modules.excel_import.application.validate_staging import (
    validate_project_asset_import_batch,
)
from app.modules.excel_import.application.apply_staging import (
    apply_project_asset_import_batch,
)


def get_correlation_id(request: Request) -> str:
    return request.headers.get("X-Correlation-Id", "")


router = APIRouter(prefix="/api/v1/projects", tags=["projects"])
router.include_router(asset_review_lines_router)
router.include_router(asset_workbench_router)
router.include_router(price_evidence_router)
router.include_router(supplier_quotes_router)
router.include_router(quotation_documents_router)


# ==========================================
# PROJECT ENDPOINTS
# ==========================================

def _preliminary_json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON member")
        result[key] = value
    return result


@router.post("/preliminary-create", response_model=PreliminaryCreateResponse, status_code=201)
async def preliminary_create(
    request: Request, response: Response,
    current_user: User = Depends(require_permission("project:create")),
    current_session=Depends(get_current_session),
):
    try:
        data = json.loads(await request.body(), object_pairs_hook=_preliminary_json_pairs,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Invalid JSON number")))
        payload = CreatePreliminaryRequest.model_validate(data)
    except ValidationError as exc:
        raise RequestValidationError([{"loc": ("body", *error["loc"]), "msg": error["msg"],
                                       "type": error["type"]} for error in exc.errors()]) from None
    except (ValueError, UnicodeError):
        raise RequestValidationError([{"loc": ("body",), "msg": "Invalid JSON object", "type": "json_invalid"}]) from None
    principal = Principal(current_user.organization_id, current_user.id, current_session.id)
    result, response.status_code = await run_in_threadpool(create_preliminary_request, principal, payload)
    return result


@router.get("/preliminary-create-requests/{request_id}", response_model=PreliminaryCreateResponse)
def preliminary_create_recovery(
    request_id: str,
    current_user: User = Depends(require_permission("project:read")),
    current_session=Depends(get_current_session),
):
    try:
        nonce = request_uuid(request_id)
    except ValueError:
        raise RequestValidationError([{"loc": ("path", "request_id"), "msg": "Invalid UUIDv4", "type": "value_error"}]) from None
    return recover_preliminary_request(Principal(current_user.organization_id, current_user.id, current_session.id), nonce)


@router.post("", response_model=ProjectResponse, status_code=201)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:create"))
):
    org_id = current_user.organization_id

    # 1. Enforce project code uniqueness per organization
    dup = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.code == payload.code
    ).first()
    if dup:
        raise HTTPException(status_code=409, detail="Duplicate project code (code already exists in organization)")

    # 2. Enforce customer relationship within same organization
    if payload.customer_id is not None:
        customer = db.query(Customer).filter(
            Customer.organization_id == org_id,
            Customer.id == payload.customer_id
        ).first()
        if not customer:
            raise HTTPException(status_code=404, detail="Customer not found")
        if customer.status != CustomerStatus.ACTIVE:
            raise HTTPException(status_code=422, detail="Customer inactive")

    # 3. Currency lookup (if provided)
    if payload.fee_currency_id:
        curr = db.query(Currency).filter(Currency.id == payload.fee_currency_id).first()
        if not curr:
            raise HTTPException(status_code=404, detail="Currency not found")

    # 4. Signer lookup (if provided)
    if payload.signer_profile_id:
        signer = db.query(SignerProfile).filter(
            SignerProfile.organization_id == org_id,
            SignerProfile.id == payload.signer_profile_id
        ).first()
        if not signer:
            raise HTTPException(status_code=404, detail="Signer profile not found")

    # 5. Create project
    project = Project(
        organization_id=org_id,
        customer_id=payload.customer_id,
        code=payload.code,
        name=payload.name,
        description=payload.description,
        status=ProjectWorkflowStatus.DRAFT,
        knowledge_status=KnowledgeUpdateStatus.PENDING,
        fee_amount=payload.fee_amount,
        fee_currency_id=payload.fee_currency_id,
        signer_profile_id=payload.signer_profile_id,
        created_by=current_user.id
    )
    try:
        db.add(project)
        db.flush()
        enroll_dormant_case_policy(db, organization_id=org_id, project_id=project.id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(project)

    # 6. Audit log
    log_audit_event(
        db=db,
        event_name="ProjectCreated",
        entity_type="Project",
        entity_id=project.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="CreateProject",
        payload={"code": project.code}
    )
    db.commit()

    return project


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r'[^a-z0-9\-]+', '-', text)
    text = re.sub(r'-+', '-', text)
    return text.strip('-')


@router.get("/resolve", response_model=ProjectResolutionResponse)
def resolve_project(
    ref: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id

    # 1. Check if ref is a valid UUID
    try:
        ref_uuid = uuid.UUID(ref)
        project = db.query(Project).filter(
            Project.organization_id == org_id,
            Project.id == ref_uuid
        ).first()
        if project:
            return {
                "project_id": project.id,
                "display_name": project.name,
                "matched_by": "id"
            }
    except ValueError:
        pass

    # 2. Try exact match on code (case-insensitive)
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        func.lower(Project.code) == ref.lower()
    ).first()
    if project:
        return {
            "project_id": project.id,
            "display_name": project.name,
            "matched_by": "code"
        }

    # 3. Try exact match on name (case-insensitive)
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        func.lower(Project.name) == ref.lower()
    ).first()
    if project:
        return {
            "project_id": project.id,
            "display_name": project.name,
            "matched_by": "name"
        }

    # 4. Try slugified comparison in Python on all org projects
    projects = db.query(Project).filter(Project.organization_id == org_id).all()
    target_slug = slugify(ref)
    
    matches = []
    for p in projects:
        if slugify(p.code) == target_slug:
            matches.append((p, "code_slug"))
        elif slugify(p.name) == target_slug:
            matches.append((p, "name_slug"))
            
    if len(matches) == 1:
        p, match_type = matches[0]
        return {
            "project_id": p.id,
            "display_name": p.name,
            "matched_by": match_type
        }
    elif len(matches) > 1:
        raise HTTPException(
            status_code=409,
            detail="Multiple projects matched this reference. Please specify exact project ID."
        )

    raise HTTPException(status_code=404, detail="Project not found")


@router.get("", response_model=List[ProjectResponse])
def list_projects(
    q: Optional[str] = None,
    customer_id: Optional[uuid.UUID] = None,
    status: Optional[str] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    query = db.query(Project).filter(Project.organization_id == org_id)

    if q:
        query = query.filter(
            or_(
                Project.code.ilike(f"%{q}%"),
                Project.name.ilike(f"%{q}%"),
                Project.description.ilike(f"%{q}%")
            )
        )
    if customer_id:
        query = query.filter(Project.customer_id == customer_id)
    if status:
        query = query.filter(Project.status == status)

    offset = (page - 1) * page_size
    projects = query.offset(offset).limit(page_size).all()
    return projects


@router.get("/preliminary-requests", response_model=PreliminaryRequestManagementPage)
def list_preliminary_requests(
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    org_id = current_user.organization_id
    committed = db.query(ProjectOfficialIntakeCommit.id).filter(
        ProjectOfficialIntakeCommit.organization_id == org_id,
        ProjectOfficialIntakeCommit.project_id == Project.id,
    ).exists()
    query = db.query(Project).filter(Project.organization_id == org_id, ~committed)
    total = query.count()
    projects = query.order_by(Project.created_at.desc(), Project.id.desc()).offset(
        (page - 1) * page_size
    ).limit(page_size).all()
    if not projects:
        return {"items": [], "total": total, "page": page, "page_size": page_size}

    project_ids = [project.id for project in projects]
    retained_batch_projects = {
        project_id for (project_id,) in db.query(ProjectAssetImportBatch.project_id).filter(
            ProjectAssetImportBatch.organization_id == org_id,
            ProjectAssetImportBatch.project_id.in_(project_ids),
        ).distinct().all()
    }
    current_batch_ids = [
        project.current_preliminary_import_batch_id for project in projects
        if project.current_preliminary_import_batch_id is not None
    ]
    current_batches = {
        batch.id: batch for batch in db.query(ProjectAssetImportBatch).filter(
            ProjectAssetImportBatch.organization_id == org_id,
            ProjectAssetImportBatch.project_id.in_(project_ids),
            ProjectAssetImportBatch.id.in_(current_batch_ids),
        ).all()
    } if current_batch_ids else {}
    source_ids = [
        batch.current_source_artifact_id for batch in current_batches.values()
        if batch.current_source_artifact_id is not None
    ]
    current_sources = {
        source.id: source for source in db.query(ImportSourceArtifact).filter(
            ImportSourceArtifact.organization_id == org_id,
            ImportSourceArtifact.project_id.in_(project_ids),
            ImportSourceArtifact.id.in_(source_ids),
        ).all()
    } if source_ids else {}

    items = []
    for project in projects:
        batch = current_batches.get(project.current_preliminary_import_batch_id)
        if batch is not None and batch.project_id != project.id:
            batch = None
        source = current_sources.get(batch.current_source_artifact_id) if batch else None
        if source is not None and (
            source.project_id != project.id or source.import_batch_id != batch.id
        ):
            source = None
        items.append({
            "project_id": project.id,
            "code": project.code,
            "name": project.name,
            "customer_id": project.customer_id,
            "current_batch_id": project.current_preliminary_import_batch_id,
            "has_retained_batches": project.id in retained_batch_projects,
            "current_source_artifact_id": batch.current_source_artifact_id if batch else None,
            "current_source_state": source.state if source else None,
        })
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    return project


@router.get("/{project_id}/case-state", response_model=CaseStateResponse)
def get_project_case_state(
    project_id: uuid.UUID,
    db: Session = Depends(get_case_state_db),
    current_user: User = Depends(get_current_user),
):
    try:
        projection = get_case_state_projection(
            db,
            actor=current_user,
            org_id=current_user.organization_id,
            project_id=project_id,
        )
    except ProjectionError as exc:
        raise HTTPException(
            status_code=500,
            detail={
                "error_code": "case_state_projection_failed",
                "detail": "Không thể tải trạng thái hồ sơ.",
            },
        ) from exc

    return {
        "case_version": projection.case_version,
        "current_stage": projection.current_stage,
        "next_action": None if projection.next_action is None else {
            "kind": projection.next_action.kind,
            "stage": projection.next_action.stage,
            "semantic_route_key": projection.next_action.semantic_route_key,
            "validation_issue_id": projection.next_action.validation_issue_id,
            "context": projection.next_action.context,
        },
        "stages": [
            {
                "stage": stage.stage,
                "result": stage.result,
                "provider_key": stage.provider_key,
                "diagnostics": stage.diagnostics,
            }
            for stage in projection.stages
        ],
        "blockers": projection.blockers,
        "warnings": projection.warnings,
        "stale": projection.stale,
        "capabilities": [
            {
                "stage": capability.stage,
                "available": capability.available,
                "provider_key": capability.provider_key,
                "version": capability.version,
            }
            for capability in projection.capabilities
        ],
        "preliminary": projection.preliminary,
    }


@router.post(
    "/{project_id}/preliminary-customer",
    response_model=PreliminaryLifecycleCommandResponse,
    status_code=201,
)
def bind_project_preliminary_customer(
    project_id: uuid.UUID,
    payload: PreliminaryCustomerBindRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    receipt = bind_preliminary_project_customer(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, customer_id=payload.customer_id,
        expected_project_version=payload.expected_project_version,
        idempotency_key=payload.idempotency_key,
        correlation_id=get_correlation_id(request),
    )
    return {"receipt_id": receipt.id, "project_id": receipt.project_id,
            "expected_project_version": receipt.expected_project_version,
            "committed_project_version": receipt.committed_project_version,
            "target_customer_id": receipt.target_customer_id,
            "previous_import_batch_id": receipt.previous_import_batch_id,
            "target_import_batch_id": receipt.target_import_batch_id}


@router.post(
    "/{project_id}/preliminary-import-batch/current",
    response_model=PreliminaryLifecycleCommandResponse,
    status_code=201,
)
def switch_project_current_preliminary_batch(
    project_id: uuid.UUID,
    payload: PreliminaryBatchSwitchRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    receipt = switch_current_preliminary_import_batch(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id,
        target_import_batch_id=payload.target_import_batch_id,
        expected_current_import_batch_id=payload.expected_current_import_batch_id,
        expected_project_version=payload.expected_project_version,
        idempotency_key=payload.idempotency_key,
        correlation_id=get_correlation_id(request),
    )
    return {"receipt_id": receipt.id, "project_id": receipt.project_id,
            "expected_project_version": receipt.expected_project_version,
            "committed_project_version": receipt.committed_project_version,
            "target_customer_id": receipt.target_customer_id,
            "previous_import_batch_id": receipt.previous_import_batch_id,
            "target_import_batch_id": receipt.target_import_batch_id}


def _assert_analysis_session(request: Request, session) -> None:
    if request.method == "POST":
        validate_csrf(request, session)
    expected = request.headers.get("X-Valora-Session-Incarnation", "")
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or not hmac.compare_digest(expected, session_incarnation(session)):
        raise HTTPException(status_code=401, detail="Phiên làm việc đã thay đổi.")


@router.post("/{project_id}/preliminary-analysis-attempts", status_code=201)
def claim_project_preliminary_analysis(
    project_id: uuid.UUID, payload: PreliminaryAnalysisAttemptClaim, request: Request, response: Response,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
    current_session=Depends(get_current_session),
):
    _assert_analysis_session(request, current_session)
    response.headers["Cache-Control"] = "no-store"
    return claim_preliminary_analysis_attempt(
        db, actor=current_user, session_id=current_session.id, project_id=project_id, claim=payload,
    )


@router.get("/{project_id}/preliminary-analysis-attempts")
@router.get("/{project_id}/preliminary-analysis-attempts/{attempt_id}")
def get_project_preliminary_analysis_attempts(
    project_id: uuid.UUID, request: Request, response: Response, attempt_id: uuid.UUID | None = None,
    db: Session = Depends(get_db), current_user: User = Depends(require_permission("project:read")),
    current_session=Depends(get_current_session),
):
    _assert_analysis_session(request, current_session)
    response.headers["Cache-Control"] = "no-store"
    return read_preliminary_analysis_attempts(
        db, actor=current_user, session_id=current_session.id, project_id=project_id, attempt_id=attempt_id,
    )


@router.post("/{project_id}/preliminary-analysis-attempts/{attempt_id}/reconcile")
def reconcile_project_preliminary_analysis_attempt(
    project_id: uuid.UUID, attempt_id: uuid.UUID, payload: PreliminaryAnalysisAttemptReconcile,
    request: Request, response: Response,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
    current_session=Depends(get_current_session),
):
    _assert_analysis_session(request, current_session)
    response.headers["Cache-Control"] = "no-store"
    return reconcile_preliminary_analysis_attempt(
        db, actor=current_user, session_id=current_session.id, project_id=project_id, attempt_id=attempt_id,
        correlation_id=get_correlation_id(request), **payload.model_dump(),
    )


def _execute_preliminary_analysis(
    project_id: uuid.UUID, payload: PreliminaryAnalysisFinalizeRequest, request: Request,
    db: Session, current_user: User, current_session,
):
    params = payload.model_dump(exclude={"line_manifest", "attempt_id", "expected_analysis_version"})
    line_manifest = [line.model_dump(exclude={"staging_row_id"}) for line in payload.line_manifest]
    binding = None
    attempt_id = None
    analysis_version = None
    generation = None
    if isinstance(payload, PreliminaryAnalysisFinalizeV3):
        _assert_analysis_session(request, current_session)
        attempt_id = payload.attempt_id
        analysis_version = payload.expected_analysis_version
        binding = sorted(
            [{"source_row_number": line.source_row_number, "staging_row_id": str(line.staging_row_id)}
             for line in payload.line_manifest], key=lambda row: row["source_row_number"],
        )
        if not payload.confirmed or not payload.line_manifest:
            raise HTTPException(status_code=422, detail="Thiếu xác nhận hoặc dòng phân tích.")
        generation = begin_preliminary_analysis_execution(
            db, actor=current_user, session_id=current_session.id, project_id=project_id,
            attempt_id=attempt_id, command_id=payload.idempotency_key, line_manifest=line_manifest,
        )
    org_id = current_user.organization_id
    try:
        snapshot = finalize_preliminary_analysis(
            db, actor=current_user, org_id=org_id, project_id=project_id, **params,
            line_manifest=line_manifest,
            legacy_replay_only=True, session_id=current_session.id, attempt_id=attempt_id, execution_generation=generation,
            expected_analysis_version=analysis_version, row_binding=binding,
            correlation_id=get_correlation_id(request),
        )
        return {"id": snapshot.id, "project_id": snapshot.project_id, "version": snapshot.version,
                "expected_project_version": payload.expected_project_version,
                "import_batch_id": snapshot.import_batch_id, "source_artifact_id": snapshot.source_artifact_id}
    except Exception as error:
        if attempt_id is not None and generation is not None:
            try:
                mark_preliminary_analysis_unknown(
                    db, org_id=org_id, project_id=project_id, attempt_id=attempt_id, generation=generation,
                )
            except Exception:
                raise HTTPException(status_code=503, detail="Chưa xác minh được kết quả chốt.") from None
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(status_code=503, detail="Chưa xác minh được kết quả chốt.") from None


@router.post(
    "/{project_id}/preliminary-analyses", response_model=PreliminaryAnalysisCommandResponse, status_code=201,
)
async def finalize_project_preliminary_analysis(
    project_id: uuid.UUID, request: Request, response: Response,
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user),
    current_session=Depends(get_current_session),
):
    try:
        data = json.loads(await request.body(), object_pairs_hook=_preliminary_json_pairs)
        schema = PreliminaryAnalysisFinalizeV3 if isinstance(data, dict) and "attempt_id" in data else PreliminaryAnalysisFinalizeRequest
        payload = schema.model_validate(data)
    except (ValueError, UnicodeError):
        raise HTTPException(status_code=422, detail="Dữ liệu chốt phân tích không hợp lệ.") from None
    response.headers["Cache-Control"] = "no-store"
    return await run_in_threadpool(_execute_preliminary_analysis, project_id, payload, request, db, current_user, current_session)


@router.get(
    "/{project_id}/preliminary-analyses/{analysis_id}",
    response_model=PreliminaryAnalysisReadResponse,
)
def get_project_preliminary_analysis(
    project_id: uuid.UUID,
    analysis_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    snapshot = db.query(PreliminaryAnalysisSnapshot).filter(
        PreliminaryAnalysisSnapshot.organization_id == current_user.organization_id,
        PreliminaryAnalysisSnapshot.project_id == project_id,
        PreliminaryAnalysisSnapshot.id == analysis_id,
    ).first()
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy phân tích sơ bộ.")
    return snapshot


@router.post(
    "/{project_id}/preliminary-results",
    response_model=PreliminaryResultCommandResponse,
    status_code=201,
)
def generate_project_preliminary_result(
    project_id: uuid.UUID,
    payload: PreliminaryResultGenerateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    artifact = generate_preliminary_result_artifact(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id,
        preliminary_analysis_snapshot_id=payload.preliminary_analysis_snapshot_id,
        expected_project_version=payload.expected_project_version,
        idempotency_key=payload.idempotency_key, confirmed=payload.confirmed,
        correlation_id=get_correlation_id(request),
    )
    return {"id": artifact.id, "project_id": artifact.project_id,
            "version": artifact.version,
            "expected_project_version": payload.expected_project_version,
            "preliminary_analysis_snapshot_id": payload.preliminary_analysis_snapshot_id,
            "content_checksum_sha256": artifact.content_checksum_sha256}


def _scoped_preliminary_result(
    db: Session, *, organization_id: uuid.UUID, project_id: uuid.UUID,
    artifact_id: uuid.UUID,
) -> PreliminaryResultArtifact:
    artifact = db.query(PreliminaryResultArtifact).filter(
        PreliminaryResultArtifact.organization_id == organization_id,
        PreliminaryResultArtifact.project_id == project_id,
        PreliminaryResultArtifact.id == artifact_id,
    ).first()
    if artifact is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy kết quả sơ bộ.")
    return artifact


@router.get(
    "/{project_id}/preliminary-results/{artifact_id}",
    response_model=PreliminaryResultReadResponse,
)
def get_project_preliminary_result(
    project_id: uuid.UUID,
    artifact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    return _scoped_preliminary_result(
        db, organization_id=current_user.organization_id,
        project_id=project_id, artifact_id=artifact_id,
    )


@router.get("/{project_id}/preliminary-results/{artifact_id}/content")
def download_project_preliminary_result(
    project_id: uuid.UUID,
    artifact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    artifact = _scoped_preliminary_result(
        db, organization_id=current_user.organization_id,
        project_id=project_id, artifact_id=artifact_id,
    )
    content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if artifact.file_size_bytes < 1 or artifact.file_size_bytes > 10 * 1024 * 1024 or artifact.content_type != content_type:
        raise HTTPException(status_code=503, detail="Tệp kết quả sơ bộ chưa khả dụng.")
    try:
        with get_object_storage().open_stream(artifact.storage_object_key) as stream:
            content = _read_stream_bounded(
                stream, max_bytes=10 * 1024 * 1024,
                expected_size=artifact.file_size_bytes,
            )
    except (ObjectNotFound, ObjectStorageError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Tệp kết quả sơ bộ chưa khả dụng.") from exc
    if hashlib.sha256(content).hexdigest() != artifact.content_checksum_sha256:
        raise HTTPException(status_code=503, detail="Tệp kết quả sơ bộ chưa khả dụng.")
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="ket-qua-so-bo-v{artifact.version}.xlsx"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/{project_id}/official-intake",
    response_model=OfficialIntakeCommitResponse,
    status_code=201,
)
def commit_project_official_intake_endpoint(
    project_id: uuid.UUID,
    payload: OfficialIntakeCommitRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    commit = commit_project_official_intake(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id,
        preliminary_result_artifact_id=payload.preliminary_result_artifact_id,
        expected_project_version=payload.expected_project_version,
        expected_preliminary_result_version=payload.expected_preliminary_result_version,
        idempotency_key=payload.idempotency_key, confirmed=payload.confirmed,
        correlation_id=get_correlation_id(request),
    )
    return {"id": commit.id, "project_id": commit.project_id,
            "customer_id": commit.customer_id,
            "preliminary_result_artifact_id": commit.preliminary_result_artifact_id,
            "preliminary_result_version": commit.preliminary_result_version,
            "project_version_before": commit.project_version_before}


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:update"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).with_for_update().populate_existing().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    require_v1_case_mutation(db, project)

    # Enforce optimistic locking / row_version validation
    if project.row_version != payload.row_version:
        raise HTTPException(status_code=409, detail="Optimistic lock error: Record version mismatch")

    if payload.fee_currency_id:
        curr = db.query(Currency).filter(Currency.id == payload.fee_currency_id).first()
        if not curr:
            raise HTTPException(status_code=404, detail="Currency not found")

    if payload.signer_profile_id:
        signer = db.query(SignerProfile).filter(
            SignerProfile.organization_id == org_id,
            SignerProfile.id == payload.signer_profile_id
        ).first()
        if not signer:
            raise HTTPException(status_code=404, detail="Signer profile not found")

    # Update fields
    if payload.name is not None:
        project.name = payload.name
    if payload.description is not None:
        project.description = payload.description
    if payload.fee_amount is not None:
        project.fee_amount = payload.fee_amount
    if payload.fee_currency_id is not None:
        project.fee_currency_id = payload.fee_currency_id
    if payload.signer_profile_id is not None:
        project.signer_profile_id = payload.signer_profile_id
    project.updated_by = current_user.id

    db.flush()

    log_audit_event(
        db=db,
        event_name="ProjectUpdated",
        entity_type="Project",
        entity_id=project.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="UpdateProject"
    )
    db.commit()
    db.refresh(project)

    return project


@router.post("/{project_id}/archive", response_model=ProjectResponse)
def archive_project(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:archive"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).with_for_update().populate_existing().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    require_v1_case_mutation(db, project)

    project.status = ProjectWorkflowStatus.ARCHIVED
    db.flush()

    log_audit_event(
        db=db,
        event_name="ProjectArchived",
        entity_type="Project",
        entity_id=project.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="ArchiveProject"
    )
    db.commit()
    db.refresh(project)

    return project


@router.post("/{project_id}/cancel", response_model=ProjectResponse)
def cancel_project(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:cancel"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).with_for_update().populate_existing().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    require_v1_case_mutation(db, project)

    project.status = ProjectWorkflowStatus.CANCELLED
    db.flush()

    log_audit_event(
        db=db,
        event_name="ProjectCancelled",
        entity_type="Project",
        entity_id=project.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="CancelProject"
    )
    db.commit()
    db.refresh(project)

    return project


# ==========================================
# PROJECT ASSET LINE ENDPOINTS
# ==========================================

@router.post("/{project_id}/asset-lines", response_model=ProjectAssetLineResponse, status_code=201)
def create_project_asset_line(
    project_id: uuid.UUID,
    payload: ProjectAssetLineCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:update"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).with_for_update().populate_existing().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    require_v1_case_mutation(db, project)

    if db.query(ProjectOfficialIntakeCommit.id).filter(
        ProjectOfficialIntakeCommit.organization_id == org_id,
        ProjectOfficialIntakeCommit.project_id == project_id,
    ).first() is not None:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "asset_line_membership_closed",
                "detail": "Không thể thêm dòng tài sản sau khi tiếp nhận hồ sơ chính thức.",
            },
        )

    # Check unit
    if payload.unit_id:
        unit = db.query(Unit).filter(Unit.id == payload.unit_id).first()
        if not unit:
            raise HTTPException(status_code=404, detail="Unit not found")

    line = ProjectAssetLine(
        project_id=project_id,
        asset_name=payload.asset_name,
        description=payload.description,
        quantity=payload.quantity,
        unit_id=payload.unit_id,
        raw_price=payload.raw_price,
        raw_price_currency_id=payload.raw_price_currency_id,
        appraised_unit_price=payload.appraised_unit_price,
        appraised_currency_id=payload.appraised_currency_id,
        review_status=AssetLineReviewStatus.PENDING,
        validation_status=AssetLineValidationStatus.UNVALIDATED,
        brand_id=payload.brand_id,
        manufacturer_id=payload.manufacturer_id
    )
    db.add(line)
    db.flush()

    log_audit_event(
        db=db,
        event_name="ProjectAssetLineCreated",
        entity_type="ProjectAssetLine",
        entity_id=line.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="CreateProjectAssetLine"
    )
    db.commit()
    db.refresh(line)

    return line


@router.get("/{project_id}/asset-lines", response_model=ProjectAssetLinePaginationResponse)
def list_project_asset_lines(
    project_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    search: Optional[str] = None,
    validation_status: Optional[str] = None,
    valuation_status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    query = db.query(ProjectAssetLine).filter(ProjectAssetLine.project_id == project_id)

    if search:
        query = query.filter(
            or_(
                ProjectAssetLine.asset_name.ilike(f"%{search}%"),
                ProjectAssetLine.description.ilike(f"%{search}%")
            )
        )
    if validation_status:
        query = query.filter(ProjectAssetLine.validation_status == validation_status)
    if valuation_status:
        query = query.filter(ProjectAssetLine.review_status == valuation_status)

    total = query.count()
    items = (
        query.order_by(ProjectAssetLine.asset_name.asc(), ProjectAssetLine.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    return {
        "project_id": project_id,
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset
    }


@router.post("/{project_id}/asset-imports", response_model=ProjectAssetImportBatchResponse, status_code=201)
def create_project_asset_import(
    project_id: uuid.UUID,
    payload: ProjectAssetImportBatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).with_for_update().populate_existing().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    first_batch = not db.query(ProjectAssetImportBatch.id).filter(
        ProjectAssetImportBatch.organization_id == org_id,
        ProjectAssetImportBatch.project_id == project_id,
    ).first()
    batch = ProjectAssetImportBatch(
        organization_id=org_id,
        project_id=project_id,
        source_filename=payload.source_filename,
        source_sheet_name=payload.source_sheet_name,
        status=ImportBatchStatus.CREATED,
        total_rows=0,
        valid_rows=0,
        invalid_rows=0,
        warning_rows=0,
        created_by_user_id=current_user.id
    )
    try:
        db.add(batch)
        db.flush()
        # Ambiguous legacy Projects need explicit remediation, not an implicit switch.
        if first_batch and project.current_preliminary_import_batch_id is None:
            project.current_preliminary_import_batch_id = batch.id
            db.flush()
        log_audit_event(
            db=db,
            event_name="ProjectAssetImportBatchCreated",
            entity_type="ProjectAssetImportBatch",
            entity_id=batch.id,
            organization_id=org_id,
            actor_user_id=current_user.id,
            command_name="CreateProjectAssetImportBatch",
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(batch)

    return batch


@router.get("/{project_id}/asset-imports", response_model=List[ProjectAssetImportBatchResponse])
def list_project_asset_imports(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    batches = db.query(ProjectAssetImportBatch).filter(
        ProjectAssetImportBatch.project_id == project_id,
        ProjectAssetImportBatch.organization_id == org_id
    ).all()

    return batches


@router.get("/{project_id}/asset-imports/{batch_id}/rows", response_model=ProjectAssetImportStagingRowPaginationResponse)
def list_project_asset_import_rows(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    validation_status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    batch = db.query(ProjectAssetImportBatch).filter(
        ProjectAssetImportBatch.organization_id == org_id,
        ProjectAssetImportBatch.project_id == project_id,
        ProjectAssetImportBatch.id == batch_id
    ).first()
    if not batch:
        raise HTTPException(status_code=404, detail="Import batch not found")

    query = db.query(ProjectAssetImportStagingRow).filter(
        ProjectAssetImportStagingRow.import_batch_id == batch_id,
        ProjectAssetImportStagingRow.organization_id == org_id,
        ProjectAssetImportStagingRow.project_id == project_id
    )

    if validation_status:
        query = query.filter(ProjectAssetImportStagingRow.validation_status == validation_status)

    total = query.count()
    items = query.order_by(
        ProjectAssetImportStagingRow.source_row_number,
        ProjectAssetImportStagingRow.id,
    ).offset(offset).limit(limit).all()

    return {
        "project_id": project_id,
        "import_batch_id": batch_id,
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset
    }


@router.post("/{project_id}/asset-imports/{batch_id}/upload", response_model=ProjectAssetImportBatchResponse)
def upload_project_asset_import_file(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    file: UploadFile = File(...),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    correlation_id = get_correlation_id(request) if request else None
    return upload_excel_file_orchestrator(
        db=db,
        org_id=org_id,
        project_id=project_id,
        batch_id=batch_id,
        file=file,
        request=request,
        current_user=current_user,
        correlation_id=correlation_id
    )


@router.post(
    "/{project_id}/asset-imports/{batch_id}/source-artifacts",
    response_model=ImportSourceArtifactResponse,
    status_code=201,
)
def upload_project_asset_import_source_artifact(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    file: UploadFile = File(...),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    """S13-PR-002: Adaptive Intake v2 source artifact intake (.xls/.xlsx). No staging mutation."""
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id,
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    correlation_id = get_correlation_id(request) if request else None
    art = upload_source_artifact(
        db=db,
        org_id=org_id,
        project_id=project_id,
        batch_id=batch_id,
        file=file,
        request=request,
        current_user=current_user,
        correlation_id=correlation_id,
    )
    return art


@router.get(
    "/{project_id}/asset-imports/{batch_id}/source-artifacts",
    response_model=list[ImportSourceArtifactResponse],
)
def list_project_asset_import_source_artifacts(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    org_id = current_user.organization_id
    return list_source_artifacts(
        db,
        org_id=org_id,
        project_id=project_id,
        batch_id=batch_id,
    )


@router.get(
    "/{project_id}/asset-imports/{batch_id}/source-artifacts/{artifact_id}",
    response_model=ImportSourceArtifactResponse,
)
def get_project_asset_import_source_artifact(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    artifact_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    org_id = current_user.organization_id
    return get_source_artifact(
        db,
        org_id=org_id,
        project_id=project_id,
        batch_id=batch_id,
        artifact_id=artifact_id,
    )


@router.post(
    "/{project_id}/asset-imports/{batch_id}/source-artifacts/"
    "{artifact_id}/structure-snapshots",
    response_model=WorkbookStructureSnapshotResponse,
    status_code=201,
)
def analyze_project_asset_import_source_structure(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    artifact_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    """S13-PR-003: append deterministic structure evidence; never mutate staging."""
    return analyze_source_artifact_structure(
        db,
        org_id=current_user.organization_id,
        project_id=project_id,
        batch_id=batch_id,
        artifact_id=artifact_id,
        current_user=current_user,
        correlation_id=get_correlation_id(request),
    )


@router.get(
    "/{project_id}/asset-imports/{batch_id}/source-artifacts/"
    "{artifact_id}/structure-snapshots",
    response_model=list[WorkbookStructureSnapshotResponse],
    responses={
        200: {
            "headers": {
                "X-Valora-Page-Limit": {
                    "description": "Effective snapshot page size (1-50).",
                    "schema": {"type": "integer"},
                },
                "X-Valora-Next-Cursor": {
                    "description": (
                        "Last returned snapshot_version when another page exists."
                    ),
                    "schema": {"type": "integer"},
                },
            }
        }
    },
)
def list_project_asset_import_source_structure_snapshots(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    artifact_id: uuid.UUID,
    response: Response,
    limit: int = Query(20, ge=1, le=50),
    cursor: int | None = Query(None, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    snapshots, next_cursor = list_structure_snapshots(
        db,
        org_id=current_user.organization_id,
        project_id=project_id,
        batch_id=batch_id,
        artifact_id=artifact_id,
        limit=limit,
        cursor=cursor,
    )
    response.headers["X-Valora-Page-Limit"] = str(limit)
    if next_cursor is not None:
        response.headers["X-Valora-Next-Cursor"] = str(next_cursor)
    return snapshots


@router.get(
    "/{project_id}/asset-imports/{batch_id}/source-artifacts/"
    "{artifact_id}/structure-snapshots/{snapshot_id}",
    response_model=WorkbookStructureSnapshotResponse,
)
def get_project_asset_import_source_structure_snapshot(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    artifact_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    return get_structure_snapshot(
        db,
        org_id=current_user.organization_id,
        project_id=project_id,
        batch_id=batch_id,
        artifact_id=artifact_id,
        snapshot_id=snapshot_id,
    )


@router.get(
    "/{project_id}/asset-imports/{batch_id}/column-mapping/state",
    response_model=MappingRecoveryStateResponse,
)
def get_project_asset_column_mapping_state(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read")),
):
    return get_mapping_recovery_state(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, batch_id=batch_id,
    )


@router.post(
    "/{project_id}/asset-imports/{batch_id}/column-mapping/proposals",
    response_model=MappingProposalResponse,
    status_code=201,
)
def propose_project_asset_column_mapping(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: MappingProposalRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    result = propose_column_mapping(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, batch_id=batch_id,
        artifact_id=payload.source_artifact_id,
        snapshot_id=payload.structure_snapshot_id,
        candidate_index=payload.candidate_index, command_id=payload.command_id,
        correlation_id=get_correlation_id(request),
    )
    decision = result.decision
    return {
        "decision_id": decision.id,
        "source_artifact_id": decision.source_artifact_id,
        "structure_snapshot_id": decision.structure_snapshot_id,
        "mapping_snapshot": decision.mapping_snapshot,
        "mapping_digest_sha256": decision.mapping_digest_sha256,
        "review_required": result.review_required,
        "review_reasons": result.review_reasons,
        "exact_profile_id": result.exact_profile_id,
        "similar_profile_ids": result.similar_profile_ids,
        "organization_template_id": result.organization_template_id,
    }


@router.post(
    "/{project_id}/asset-imports/{batch_id}/column-mapping/confirmations",
    response_model=MappingDecisionResponse,
    status_code=201,
)
def confirm_project_asset_column_mapping(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: MappingConfirmationRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    decision = confirm_column_mapping(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, batch_id=batch_id,
        proposal_decision_id=payload.proposal_decision_id,
        mapping_snapshot=payload.mapping_snapshot,
        memory_scope=payload.memory_scope,
        supersedes_profile_id=payload.supersedes_profile_id,
        command_id=payload.command_id,
        expected_selection_revision=payload.expected_selection_revision,
        correlation_id=get_correlation_id(request),
    )
    return _mapping_decision_response(decision)


@router.post(
    "/{project_id}/asset-imports/{batch_id}/column-mapping/legacy-selections",
    response_model=MappingLegacySelectionResponse,
    status_code=201,
)
def select_legacy_project_asset_column_mapping(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: MappingLegacySelectionRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    receipt = select_legacy_column_mapping(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, batch_id=batch_id,
        confirmation_decision_id=payload.confirmation_decision_id,
        expected_selection_revision=payload.expected_selection_revision,
        command_id=payload.command_id, correlation_id=get_correlation_id(request),
    )
    return {
        "confirmation_decision_id": receipt.confirmation_decision_id,
        "selection_revision": receipt.resulting_selection_revision,
    }


@router.post(
    "/{project_id}/asset-imports/{batch_id}/column-mapping/rejections",
    response_model=MappingDecisionResponse,
    status_code=201,
)
def reject_project_asset_column_mapping(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: MappingRejectionRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    decision = reject_column_mapping(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, batch_id=batch_id,
        proposal_decision_id=payload.proposal_decision_id,
        command_id=payload.command_id,
        reason_code=payload.reason_code, reason_text=payload.reason_text,
        correlation_id=get_correlation_id(request),
    )
    return _mapping_decision_response(decision)


def _mapping_decision_response(decision):
    return {
        "decision_id": decision.id,
        "proposal_decision_id": decision.proposal_decision_id,
        "outcome": decision.outcome,
        "mapping_digest_sha256": decision.mapping_digest_sha256,
        "memory_scope": decision.memory_scope,
        "profile_id": decision.profile_id,
        "source_artifact_id": decision.source_artifact_id,
        "structure_snapshot_id": decision.structure_snapshot_id,
        "selection_revision": (decision.after_summary or {}).get("selection_revision"),
    }


@router.post(
    "/{project_id}/asset-imports/{batch_id}/column-mapping/materializations",
    response_model=MappingMaterializationResponse,
    status_code=201,
)
def materialize_project_asset_column_mapping(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: MappingMaterializationRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    usage = materialize_confirmed_mapping_to_staging(
        db, actor=current_user, org_id=current_user.organization_id,
        project_id=project_id, batch_id=batch_id,
        confirmation_decision_id=payload.confirmation_decision_id,
        command_id=payload.command_id,
        expected_selection_revision=payload.expected_selection_revision,
        correlation_id=get_correlation_id(request),
    )
    return {
        "usage_id": usage.id,
        "confirmation_decision_id": usage.confirmation_decision_id,
        "mapping_digest_sha256": usage.mapping_digest_sha256,
        "materialized_asset_row_count": usage.materialized_asset_row_count,
        "source_artifact_id": usage.source_artifact_id,
        "structure_snapshot_id": usage.structure_snapshot_id,
        "selection_revision": (
            usage.expected_selection_revision + 1
            if usage.expected_selection_revision is not None else None
        ),
    }


@router.post(
    "/{project_id}/asset-imports/{batch_id}/validate",
    response_model=ProjectAssetImportBatchResponse,
)
def validate_project_asset_import_batch_endpoint(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: Optional[ProjectAssetImportBatchValidateRequest] = None,
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    """S12-PR-003: deterministic staging validation (staging-only, no ProjectAssetLine)."""
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id,
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    correlation_id = get_correlation_id(request) if request else None
    return validate_project_asset_import_batch(
        db=db,
        org_id=org_id,
        project_id=project_id,
        batch_id=batch_id,
        current_user=current_user,
        correlation_id=correlation_id,
        expected_case_version=payload.expected_case_version if payload else None,
    )


@router.post(
    "/{project_id}/asset-imports/{batch_id}/apply",
    response_model=ProjectAssetImportBatchApplyResponse,
)
def apply_project_asset_import_batch_endpoint(
    project_id: uuid.UUID,
    batch_id: uuid.UUID,
    payload: ProjectAssetImportBatchApplyRequest,
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit")),
):
    """S12-PR-004: apply validated staging to official ProjectAssetLine with lineage."""
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id,
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    correlation_id = get_correlation_id(request) if request else None
    result = apply_project_asset_import_batch(
        db=db,
        org_id=org_id,
        project_id=project_id,
        batch_id=batch_id,
        current_user=current_user,
        confirm=payload.confirm,
        correlation_id=correlation_id,
        contract_version=payload.contract_version,
        expected_case_version=payload.expected_case_version,
    )
    return ProjectAssetImportBatchApplyResponse(**result)


@router.get("/{project_id}/asset-lines/draft-state", response_model=ProjectDraftStateResponse)
def get_project_asset_lines_draft_state(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    session = db.query(WorkbenchSession).filter(
        WorkbenchSession.project_id == project_id,
        WorkbenchSession.user_id == current_user.id,
        WorkbenchSession.status == WorkbenchSessionStatus.ACTIVE
    ).first()

    if not session:
        return {
            "project_id": project_id,
            "items": [],
            "total": 0
        }

    drafts = db.query(InlineEditDraft).filter(
        InlineEditDraft.session_id == session.id
    ).all()

    from collections import defaultdict
    drafts_by_line = defaultdict(list)
    for d in drafts:
        if d.target_type == "ProjectAssetLine":
            drafts_by_line[d.target_id].append(d)

    items = []
    for line_id, d_list in drafts_by_line.items():
        line = db.query(ProjectAssetLine).filter(
            ProjectAssetLine.project_id == project_id,
            ProjectAssetLine.id == line_id
        ).first()
        if not line:
            continue

        changed_fields = [d.field_key for d in d_list]
        is_stale = any(d.base_row_version is not None and d.base_row_version < line.row_version for d in d_list)
        draft_status = "stale" if is_stale else "saved_draft"
        last_saved = max(d.updated_at for d in d_list) if d_list else None

        items.append(
            AssetLineDraftStateSchema(
                asset_line_id=line_id,
                has_saved_draft=True,
                has_unsaved_changes=False,
                is_locked=False,
                is_stale=is_stale,
                draft_status=draft_status,
                changed_fields=changed_fields,
                last_saved_at=last_saved,
                last_saved_by=current_user.id
            )
        )

    return {
        "project_id": project_id,
        "items": items,
        "total": len(items)
    }


@router.patch("/{project_id}/asset-lines/{line_id}/draft", response_model=AssetLineDraftSaveResponse)
def save_asset_line_draft(
    project_id: uuid.UUID,
    line_id: uuid.UUID,
    payload: AssetLineDraftSaveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit"))
):
    org_id = current_user.organization_id
    project = lock_case_project(db, organization_id=org_id, project_id=project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    require_v1_case_mutation(db, project)

    line = db.query(ProjectAssetLine).filter(
        ProjectAssetLine.project_id == project_id,
        ProjectAssetLine.id == line_id
    ).populate_existing().first()
    if not line:
        raise HTTPException(status_code=404, detail="Asset line not found")

    # Validate field allowlist (minimal safe fields)
    ALLOWED_FIELDS = {"description", "appraised_unit_price"}
    if payload.field_key not in ALLOWED_FIELDS:
        raise HTTPException(status_code=400, detail="Field not supported for draft editing")

    try:
        base_version = int(payload.version_token)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid version token format")

    if base_version < (line.row_version or 1):
        raise HTTPException(status_code=409, detail="Stale row version: Conflict detected")

    active_session = db.query(WorkbenchSession).filter(
        WorkbenchSession.project_id == project_id,
        WorkbenchSession.user_id == current_user.id,
        WorkbenchSession.status == WorkbenchSessionStatus.ACTIVE,
    ).populate_existing().with_for_update(of=WorkbenchSession)
    session = active_session.first()

    if not session:
        session = WorkbenchSession(
            user_id=current_user.id,
            project_id=project_id,
            status=WorkbenchSessionStatus.ACTIVE
        )
        db.add(session)
        db.flush()
        session_id = session.id
        db.commit()

        # The original session-creation commit releases the Project fence.
        project = lock_case_project(db, organization_id=org_id, project_id=project_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        require_v1_case_mutation(db, project)
        session = active_session.filter(WorkbenchSession.id == session_id).first()
        if not session:
            raise HTTPException(status_code=409, detail="Workbench session is no longer active")
        line = db.query(ProjectAssetLine).filter(
            ProjectAssetLine.project_id == project_id,
            ProjectAssetLine.id == line_id,
        ).populate_existing().first()
        if not line:
            raise HTTPException(status_code=404, detail="Asset line not found")
        if base_version < (line.row_version or 1):
            raise HTTPException(status_code=409, detail="Stale row version: Conflict detected")

    draft = db.query(InlineEditDraft).filter(
        InlineEditDraft.session_id == session.id,
        InlineEditDraft.target_id == line_id,
        InlineEditDraft.field_key == payload.field_key
    ).first()

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)

    draft_val_dict = {"value": payload.draft_value}
    base_val_dict = {"value": payload.base_value} if payload.base_value is not None else None

    if draft:
        draft.draft_value = draft_val_dict
        draft.base_value = base_val_dict
        draft.base_row_version = base_version
        draft.updated_at = now
    else:
        draft = InlineEditDraft(
            session_id=session.id,
            target_type="ProjectAssetLine",
            target_id=line_id,
            field_key=payload.field_key,
            draft_value=draft_val_dict,
            base_value=base_val_dict,
            base_row_version=base_version,
            status=InlineEditDraftStatus.DRAFT,
            updated_at=now
        )
        db.add(draft)

    max_seq = db.query(func.max(UndoRedoStackEntry.sequence_no)).filter(UndoRedoStackEntry.session_id == session.id).scalar() or 0
    stack = UndoRedoStackEntry(
        session_id=session.id,
        sequence_no=max_seq + 1,
        target_type="ProjectAssetLine",
        target_id=line_id,
        field_key=payload.field_key,
        after_value=draft_val_dict,
        before_value=base_val_dict,
        action_type=UndoRedoActionType.EDIT
    )
    db.add(stack)
    db.commit()

    all_drafts = db.query(InlineEditDraft).filter(
        InlineEditDraft.session_id == session.id,
        InlineEditDraft.target_id == line_id
    ).all()
    changed_fields = [d.field_key for d in all_drafts]

    return {
        "project_id": project_id,
        "asset_line_id": line_id,
        "draft_status": "saved_draft",
        "field_key": payload.field_key,
        "has_saved_draft": True,
        "has_unsaved_changes": False,
        "is_stale": False,
        "changed_fields": changed_fields,
        "saved_at": now
    }


@router.post("/{project_id}/asset-lines/{line_id}/draft/commit", response_model=AssetLineDraftCommitResponse)
def commit_asset_line_draft(
    project_id: uuid.UUID,
    line_id: uuid.UUID,
    payload: AssetLineDraftCommitRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("workbench:edit"))
):
    correlation_id = get_correlation_id(request)
    try:
        res = execute_commit_asset_line_draft(
            db=db,
            actor=current_user,
            project_id=project_id,
            line_id=line_id,
            field_keys=payload.field_keys,
            confirm=payload.confirm,
            version_token=payload.version_token,
            correlation_id=correlation_id,
        )
        db.commit()
        return res
    except Exception:
        db.rollback()
        raise


@router.patch("/{project_id}/asset-lines/{line_id}", response_model=ProjectAssetLineResponse)
def update_project_asset_line(
    project_id: uuid.UUID,
    line_id: uuid.UUID,
    payload: ProjectAssetLineUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:update"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).with_for_update().populate_existing().first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    require_v1_case_mutation(db, project)

    line = db.query(ProjectAssetLine).filter(
        ProjectAssetLine.project_id == project_id,
        ProjectAssetLine.id == line_id
    ).with_for_update().populate_existing().first()
    if not line:
        raise HTTPException(status_code=404, detail="Asset line not found")

    # Reject direct mutations of workbench-gated fields — check field presence not value
    FORBIDDEN_PATCH_FIELDS = {"description", "appraised_unit_price", "review_status", "validation_status"}
    forbidden_in_payload = FORBIDDEN_PATCH_FIELDS & payload.model_fields_set
    if forbidden_in_payload:
        raise HTTPException(
            status_code=400,
            detail={
                "title": "Trường dữ liệu bị hạn chế",
                "message": "Trường description, appraised_unit_price, review_status, và validation_status chỉ có thể cập nhật thông qua áp dụng bản nháp.",
                "nextAction": "Vui lòng sử dụng tính năng áp dụng bản nháp của Workbench.",
                "severity": "error",
                "retryable": False,
            },
        )

    # Optimistic lock check
    if line.row_version != payload.row_version:
        raise HTTPException(status_code=409, detail="Optimistic lock error: Record version mismatch")

    if payload.unit_id:
        unit = db.query(Unit).filter(Unit.id == payload.unit_id).first()
        if not unit:
            raise HTTPException(status_code=404, detail="Unit not found")

    # Update line fields
    if payload.asset_name is not None:
        line.asset_name = payload.asset_name
    if payload.description is not None:
        line.description = payload.description
    if payload.quantity is not None:
        line.quantity = payload.quantity
    if payload.unit_id is not None:
        line.unit_id = payload.unit_id
    if payload.raw_price is not None:
        line.raw_price = payload.raw_price
    if payload.raw_price_currency_id is not None:
        line.raw_price_currency_id = payload.raw_price_currency_id
    if payload.appraised_unit_price is not None:
        line.appraised_unit_price = payload.appraised_unit_price
    if payload.appraised_currency_id is not None:
        line.appraised_currency_id = payload.appraised_currency_id
    if payload.brand_id is not None:
        line.brand_id = payload.brand_id
    if payload.manufacturer_id is not None:
        line.manufacturer_id = payload.manufacturer_id
    if payload.review_status is not None:
        line.review_status = payload.review_status
    if payload.validation_status is not None:
        line.validation_status = payload.validation_status

    db.flush()

    log_audit_event(
        db=db,
        event_name="ProjectAssetLineUpdated",
        entity_type="ProjectAssetLine",
        entity_id=line.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="UpdateProjectAssetLine"
    )
    db.commit()
    db.refresh(line)

    return line


# ==========================================
# NCC SELECTION ENDPOINTS (PR-04)
# ==========================================

@router.get("/{project_id}/ncc-selections", response_model=NccSelectionAggregateResponse)
def get_project_ncc_selections(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    return get_ncc_selection_aggregate(db, org_id=org_id, project_id=project_id)


@router.post(
    "/{project_id}/asset-lines/{line_id}/ncc-selection",
    response_model=NccSelectionCurrentResponse,
)
def confirm_project_asset_line_ncc_selection(
    project_id: uuid.UUID,
    line_id: uuid.UUID,
    payload: NccSelectionConfirmRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:update"))
):
    revision = confirm_ncc_selection(
        db,
        actor=current_user,
        org_id=current_user.organization_id,
        project_id=project_id,
        project_asset_line_id=line_id,
        quote_line_id=payload.quote_line_id,
        expected_selection_revision=payload.expected_selection_revision,
        acknowledged_warning_codes=payload.acknowledged_warning_codes,
        idempotency_key=payload.idempotency_key,
        confirmed=payload.confirmed,
        correlation_id=get_correlation_id(request),
    )
    stale = is_ncc_selection_stale(db, revision=revision)
    return build_current_selection_response(revision, stale=stale)


# ==========================================
# PROJECT FILE METADATA ENDPOINTS
# ==========================================

@router.post("/{project_id}/files", response_model=ProjectFileResponse, status_code=201)
def create_project_file_metadata(
    project_id: uuid.UUID,
    payload: ProjectFileCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:file:upload"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    pfile = ProjectFile(
        project_id=project_id,
        file_name=payload.file_name,
        file_category=payload.file_category,
        file_size=payload.file_size,
        mime_type=payload.mime_type,
        storage_object_key=payload.storage_object_key,
        checksum_sha256=payload.checksum_sha256,
        processing_status=FileProcessingStatus.PENDING,
        extracted_metadata=payload.extracted_metadata,
        uploaded_by=current_user.id
    )
    db.add(pfile)
    db.commit()
    db.refresh(pfile)

    log_audit_event(
        db=db,
        event_name="ProjectFileUploaded",
        entity_type="ProjectFile",
        entity_id=pfile.id,
        organization_id=org_id,
        actor_user_id=current_user.id,
        command_name="UploadProjectFile"
    )
    db.commit()

    return pfile


@router.get("/{project_id}/files", response_model=List[ProjectFileResponse])
def list_project_files(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("project:read"))
):
    org_id = current_user.organization_id
    project = db.query(Project).filter(
        Project.organization_id == org_id,
        Project.id == project_id
    ).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    return db.query(ProjectFile).filter(ProjectFile.project_id == project_id).all()
