"""Isolated, synthetic-only NCCQ transport using the actual owners and auth cookies."""

from dataclasses import dataclass
from pathlib import Path
import re
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api import auth
from app.modules.excel_import.models import RawAssetObservation
from app.modules.project_master_data.application.asset_review_authority import resolve_authority
from app.modules.project_master_data.application.case_cutover_authority import authorize, read_session
from app.modules.project_master_data.application.nccq_commands import (
    execute_nccq_proposal, prepare_nccq, prepare_quote_data_snapshot, read_nccq_proposal_receipt,
)
from app.modules.project_master_data.application.nccq_history_authority import admitted, identity_for_line, require
from app.modules.project_master_data.application.nccq_history_commands import (
    _history_receipt, _registry, _registry_digest, execute_history,
)
from app.modules.project_master_data.application.nccq_history_transactions import PROJECT_EDIT, fresh_session, lock_projects
from app.modules.project_master_data.application.nccq_reuse_handoff import confirm_price_work_with_reuse
from app.modules.project_master_data.application.price_work_commands import ConfirmPriceWork
from app.modules.project_master_data.models import AssetVariant, CanonicalAsset, Customer, Project, User
from app.modules.project_master_data.nccq_history_models import NccqHistoricalResult, NccqHistoricalVersion
from app.modules.project_master_data.nccq_history_schemas import HistoryCommand, PriceWorkHandoff
from app.modules.project_master_data.nccq_proposal_schemas import ClosedModel, ProposalCommand
from app.modules.taxonomy_asset_identity.application.identity_decision_service import confirm_identity_decision
from tests.rt_b2_pg_lanes import ROLES, guarded_engine


PREFIX = "/_nccq/api"


@dataclass(frozen=True)
class AdmittedCase:
    organization_id: UUID
    organization_slug: str
    actor_id: UUID
    actor_email: str
    project_id: UUID
    workbench_id: UUID
    kind: str


class ConfirmWithHandoff(ClosedModel):
    price_work: ConfirmPriceWork
    handoff: PriceWorkHandoff


class DecideIdentity(ClosedModel):
    workbench_session_id: UUID
    observation_id: UUID
    canonical_id: UUID | None = None
    variant_id: UUID | None = None
    command_id: UUID


def denial(status, code):
    return HTTPException(status, detail={"error_code": code})


def run_identity_decision(session_factory, request, case, body):
    if (body.canonical_id is None) == (body.variant_id is None):
        raise denial(422, "nccq_identity_target_invalid")
    org, project_id = case.organization_id, case.project_id
    with session_factory() as db:
        conn = db.connection()
        conn.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
        conn.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
        auth_session = read_session(db, request)
        permissions = PROJECT_EDIT | {"asset_identity:approve"}
        preliminary = authorize(db, request, project_id, workbench_id=case.workbench_id, required=permissions,
                                exact=auth_session, mutation=True)
        project = lock_projects(db, org, [project_id])[project_id]
        actor = authorize(db, request, project_id, workbench_id=case.workbench_id, required=permissions,
                          exact=preliminary, lock=True, mutation=True, lock_organization_exclusive=True)
        require(actor.actor_user_id == case.actor_id and actor.organization_id == org and body.workbench_session_id == case.workbench_id)
        fresh_session(db, request, actor)
        admitted(db, project, kind=case.kind)
        row_lock = {"read": True, "nowait": True}
        variant = db.get(AssetVariant, body.variant_id, with_for_update=row_lock) if body.variant_id else None
        target_key = variant.canonical_asset_id if variant is not None else body.canonical_id
        canonical = db.get(CanonicalAsset, target_key, with_for_update=row_lock) if target_key else None
        customer = db.scalar(select(Customer).filter_by(id=project.customer_id, organization_id=org).with_for_update(**row_lock))
        observation = db.scalar(select(RawAssetObservation).filter_by(organization_id=org, project_id=project_id,
                                                                       id=body.observation_id).with_for_update(nowait=True))
        require(canonical is not None and canonical.status == "active" and (not body.variant_id or variant is not None)
                and customer is not None and observation is not None and observation.customer_id == customer.id,
                "nccq_identity_target_unavailable")
        snapshot = resolve_authority(db, org_id=org, project_id=project_id, locked=True)
        line = next((line for line in snapshot.lines if line.source_staging_row_id == observation.staging_row_id), None)
        require(line is not None, "nccq_identity_source_unavailable")

        def before_commit(transaction):
            fresh_session(transaction, request, actor)
            require(authorize(transaction, request, project_id, workbench_id=case.workbench_id, required=permissions,
                              exact=actor, mutation=True) == actor, "nccq_identity_auth_changed")
            latest = resolve_authority(transaction, org_id=org, project_id=project_id, locked=True)
            require(latest.facts == snapshot.facts, "nccq_identity_source_changed")
            from app.modules.excel_import.models import AssetIdentityDecision

            decision = transaction.scalar(select(AssetIdentityDecision).filter_by(organization_id=org, project_id=project_id,
                                          command_id=body.command_id).execution_options(populate_existing=True))
            require(decision is not None)
            identity_for_line(transaction, latest, line.id, body.observation_id, decision.id, None)

        decision, _ = confirm_identity_decision(db, actor=db.get(User, actor.actor_user_id), org_id=org,
            project_id=project_id, raw_observation_id=body.observation_id, decision_type="accepted",
            chosen_canonical_asset_id=body.canonical_id, chosen_asset_variant_id=body.variant_id, command_id=body.command_id,
            b2_precommit=before_commit)
        return decision.id


def create_browser_app(*, origin, roster, result_sources, quotation_store, browser_assets: Path | None = None):
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", origin)
    if not match or int(match[1]) > 65535:
        raise ValueError("Use an exact NCCQ HTTP IPv4 loopback origin")
    if auth.settings.parsed_cors_origins != [origin] or auth.settings.valora_env not in {"local", "test"}:
        raise ValueError("Configure only the admitted NCCQ origin before loading auth")
    host = origin.removeprefix("http://")
    cases = {case.project_id: case for case in roster}
    if not cases or len(cases) != len(roster) or not {case.kind for case in roster} <= {"TARGET_B2", "HISTORY_V1"}:
        raise ValueError("An explicit synthetic roster is required")
    ordinary = guarded_engine("candidate", role=ROLES[1])
    login_owner = guarded_engine("candidate", role=ROLES[0])
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    def session_factory():
        db = Session(ordinary, autoflush=False)
        db.info["supplier_quote_blob_store"] = quotation_store
        return db

    @app.middleware("http")
    async def admission_boundary(request: Request, call_next):
        headers = request.headers
        origins = headers.getlist("origin")
        if (headers.getlist("host") != [host] or request.client is None or request.client.host != "127.0.0.1"
                or (origins and origins != [origin]) or (request.method not in {"GET", "HEAD"} and origins != [origin])):
            return JSONResponse({"detail": {"error_code": "nccq_origin_denied"}}, status_code=403)
        if request.method == "POST":
            sizes = headers.getlist("content-length")
            if len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdecimal() or len(sizes[0]) > 6 or int(sizes[0]) > 250_000:
                return JSONResponse({"detail": {"error_code": "nccq_request_size_invalid"}}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return JSONResponse({"detail": {"error_code": "nccq_request_invalid"}}, status_code=422)

    @app.exception_handler(DBAPIError)
    async def database_error(_request, error):
        if getattr(error.orig, "sqlstate", None) in {"55P03", "57014", "23505", "40001"}:
            return JSONResponse({"detail": {"error_code": "nccq_write_conflict"}}, status_code=409)
        return JSONResponse({"detail": {"error_code": "nccq_database_unavailable"}}, status_code=503)

    def check(db, project_id, identity, workbench_id=None, *, kind=None):
        case = cases.get(project_id)
        if (case is None or (case.organization_id, case.actor_id) != (identity.organization_id, identity.user_id)
                or workbench_id is not None and workbench_id != case.workbench_id or kind and kind != case.kind):
            raise denial(404, "nccq_case_unavailable")
        project = db.get(Project, project_id)
        if project is None or project.organization_id != case.organization_id:
            raise denial(404, "nccq_case_unavailable")
        admitted(db, project, kind=case.kind)
        return case

    def gate(request, project_id, workbench_id=None, *, kind=None, origins=()):
        with session_factory() as db:
            identity = read_session(db, request)
            case = check(db, project_id, identity, workbench_id, kind=kind)
            for key in origins:
                check(db, key, identity, kind="HISTORY_V1")
            return case

    @app.post("/api/v1/auth/login")
    def login(payload: auth.LoginRequest, response: Response, request: Request):
        if not any((row.organization_slug, row.actor_email) == (payload.organization_slug, payload.email) for row in roster):
            raise denial(401, "nccq_login_denied")
        # Legacy auth setup owns the new UserSession. Proposal and history requests use the ordinary lane.
        with Session(login_owner) as db:
            return auth.login(payload, response, request, db)

    @app.post("/api/v1/auth/logout")
    def logout(response: Response, request: Request):
        with session_factory() as db:
            session = read_session(db, request)
            if not any((case.organization_id, case.actor_id) == (session.organization_id, session.user_id) for case in roster):
                raise denial(401, "nccq_login_denied")
            return auth.logout(response, request, db, session)

    @app.get(f"{PREFIX}/cases")
    def list_cases(request: Request):
        with session_factory() as db:
            session = read_session(db, request)
            fresh_session(db, request, session)
            visible = []
            for case in roster:
                if (session.organization_id, session.user_id) != (case.organization_id, case.actor_id):
                    continue
                authorize(db, request, case.project_id, workbench_id=None, required={"project:read"}, exact=session)
                check(db, case.project_id, session)
                visible.append({"organization_id": case.organization_id, "actor_id": case.actor_id,
                                "project_id": case.project_id, "workbench_id": case.workbench_id,
                                "kind": case.kind, "name": db.get(Project, case.project_id).name})
            return {"cases": visible}

    @app.get(f"{PREFIX}/{{project_id}}/preparation")
    def prepare(request: Request, project_id: UUID, session: UUID):
        gate(request, project_id, session, kind="TARGET_B2")
        return prepare_nccq(session_factory, request, project_id, session, result_sources)

    @app.post(f"{PREFIX}/{{project_id}}/proposals")
    def execute(request: Request, project_id: UUID, command: ProposalCommand):
        gate(request, project_id, command.token.session_id, kind="TARGET_B2")
        return execute_nccq_proposal(session_factory, request, project_id, command, result_sources)

    @app.get(f"{PREFIX}/{{project_id}}/receipts/{{command_id}}")
    def receipt(request: Request, project_id: UUID, command_id: UUID, session: UUID):
        gate(request, project_id, session, kind="TARGET_B2")
        return read_nccq_proposal_receipt(session_factory, request, project_id, command_id, session)

    @app.get(f"{PREFIX}/{{project_id}}/snapshot/{{group_id}}/{{slot_id}}")
    def snapshot(request: Request, project_id: UUID, group_id: UUID, slot_id: UUID, session: UUID):
        gate(request, project_id, session, kind="TARGET_B2")
        return prepare_quote_data_snapshot(session_factory, request, project_id, session, group_id, slot_id, result_sources)

    @app.post(f"{PREFIX}/{{project_id}}/history")
    def history(request: Request, project_id: UUID, command: HistoryCommand):
        origins = {key for field in ("expected_predecessor_origin_id", "superseded_origin_id") if (key := getattr(command, field, None))}
        case = gate(request, project_id, command.workbench_session_id, origins=origins)
        return execute_history(session_factory, request, project_id, command, result_sources, kind=case.kind)

    @app.get(f"{PREFIX}/{{project_id}}/history")
    def history_versions(request: Request, project_id: UUID, session: UUID):
        case = gate(request, project_id, session, kind="HISTORY_V1")
        with session_factory() as db:
            db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            actor = authorize(db, request, project_id, workbench_id=session, required={"project:read", "knowledge:read"})
            fresh_session(db, request, actor)
            roles = {key for _, key, active, revoked in actor.grants if active and revoked is None}
            may_approve = (PROJECT_EDIT | {"knowledge:approve"}) <= {
                name for key, names in actor.roles if key in roles for name in names
            }
            versions = db.scalars(select(NccqHistoricalVersion).filter_by(organization_id=case.organization_id, project_id=project_id)
                                  .order_by(NccqHistoricalVersion.created_at, NccqHistoricalVersion.id).limit(450))
            exposed = []
            for version in versions:
                result = db.get(NccqHistoricalResult, (case.organization_id, project_id, version.result_id))
                registry = _registry(db, version, result)
                actual = _history_receipt(db, version)
                allowed = {("propose_version", "candidate"): ["review_approve", "review_reject"],
                           ("review_approve", "candidate"): ["activate"], ("activate", "active"): ["withdraw"]}
                exposed.append({"id": version.id, "result_id": result.id, "supplier_id": version.supplier_id, "number": version.version_no,
                                "observed_price": format(version.actual_unit_price, "f"), "status": registry.status, "event": actual.operation,
                                "event_id": actual.id, "registry_digest": _registry_digest(registry),
                                "actions": allowed.get((actual.operation, registry.status), []) if may_approve else []})
            return {"versions": exposed}

    @app.post(f"{PREFIX}/{{project_id}}/price-work-confirmation")
    def confirm(request: Request, project_id: UUID, body: ConfirmWithHandoff):
        origins = {line.result_origin_project_id for line in body.handoff.lines if line.result_origin_project_id}
        origins.update(item.origin_project_id for line in body.handoff.lines for item in line.selections)
        gate(request, project_id, body.price_work.workbench_session_id, kind="TARGET_B2", origins=origins)
        return confirm_price_work_with_reuse(session_factory, request, project_id, body.price_work, body.handoff, result_sources)

    @app.post(f"{PREFIX}/{{project_id}}/identity-decision")
    def identity_decision(request: Request, project_id: UUID, body: DecideIdentity):
        case = gate(request, project_id, body.workbench_session_id)
        return {"decision_id": run_identity_decision(session_factory, request, case, body)}

    if browser_assets is not None:
        if not browser_assets.is_dir() or not (browser_assets / "index.html").is_file():
            raise ValueError("Build the separate NCCQ browser entry before serving it")
        app.mount("/_nccq", StaticFiles(directory=browser_assets, html=True), name="nccq-browser")
    return app
