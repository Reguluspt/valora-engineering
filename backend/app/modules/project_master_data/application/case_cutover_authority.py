"""No-touch identity and held Case State authority for the internal cutover."""

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import expiry_as_utc, get_cookie_keys, hash_token, session_incarnation, validate_csrf
from app.modules.project_master_data.application.asset_review_authority import AuthoritySnapshot, canonical_digest
from app.modules.project_master_data.case_cutover_schemas import (
    COHORT_KIND,
    NAMESPACE,
    CutoverCommand,
    CutoverPreview,
)
from app.modules.project_master_data.models import (
    OrganizationProfile,
    OrganizationStatus,
    Project,
    ProjectCaseCutoverAdmission,
    ProjectCasePolicy,
    ProjectWorkflowStatus,
    Role,
    User,
    UserRole,
    UserSession,
    UserStatus,
    WorkbenchSession,
    WorkbenchSessionStatus,
)

DORMANT_POLICY = ("V1", 0, 1, None)
INITIAL_TRANSITION = ("V2_ACTIVE", 1, 2, 1)
WRITE_PERMISSIONS = frozenset({"project:update", "workbench:edit"})
READ_PERMISSION = frozenset({"project:read"})
EMPTY_ADOPTION = canonical_digest([])


class CutoverError(HTTPException):
    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(status_code=status_code, detail={"error_code": code})


@dataclass(frozen=True)
class CutoverIdentity:
    organization_id: UUID
    actor_user_id: UUID
    auth_session_id: UUID
    auth_incarnation_sha256: str
    workbench_session_id: UUID | None
    workbench_row_version: int | None
    grants: tuple[tuple[UUID, UUID, bool, datetime | None], ...]
    roles: tuple[tuple[UUID, tuple[str, ...]], ...]


def _fresh(statement, model, *, lock: bool, shared: bool = True):
    if lock:
        statement = statement.with_for_update(of=model, read=shared, nowait=True)
    return statement.execution_options(populate_existing=True)


def read_session(db: Session, request: Request, *, exact: UserSession | CutoverIdentity | None = None,
                 lock: bool = False) -> UserSession:
    cookie = request.cookies.get(get_cookie_keys()[0])
    if not cookie:
        raise CutoverError(401, "cutover_auth_required")
    statement = select(UserSession).where(
        UserSession.access_token_hash == hash_token(cookie), UserSession.status == "active"
    )
    if exact is not None:
        session_id, user_id = ((exact.auth_session_id, exact.actor_user_id)
                               if isinstance(exact, CutoverIdentity) else (exact.id, exact.user_id))
        statement = statement.where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.organization_id == exact.organization_id,
        )
    session = db.execute(_fresh(statement, UserSession, lock=lock)).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if session is None or session.revoked_at is not None or any(
        expiry_as_utc(value) < now
        for value in (session.access_expires_at, session.idle_expires_at, session.absolute_expires_at)
    ):
        raise CutoverError(401, "cutover_auth_required")
    return session


def authorize(db: Session, request: Request, project_id: UUID, *,
              workbench_id: UUID | None, required: frozenset[str],
              exact: UserSession | CutoverIdentity | None = None, lock: bool = False,
              mutation: bool = False, lock_organization_exclusive: bool = False) -> CutoverIdentity:
    # After Project, keep the exact A29 order. User FOR UPDATE fences grant inserts.
    session = read_session(db, request, exact=exact, lock=lock)
    org_id, actor_id = session.organization_id, session.user_id
    if mutation:
        validate_csrf(request, session)
    workbench = None
    if workbench_id is not None:
        statement = select(WorkbenchSession).where(
            WorkbenchSession.id == workbench_id,
            WorkbenchSession.project_id == project_id,
            WorkbenchSession.user_id == actor_id,
        )
        workbench = db.scalar(_fresh(statement, WorkbenchSession, lock=lock))
        if workbench is None or workbench.status != WorkbenchSessionStatus.ACTIVE:
            raise CutoverError(404, "cutover_workbench_unavailable")
    org = db.scalar(_fresh(select(OrganizationProfile).where(OrganizationProfile.id == org_id),
                           OrganizationProfile, lock=lock, shared=not lock_organization_exclusive))
    user = db.scalar(_fresh(
        select(User).where(User.id == actor_id, User.organization_id == org_id),
        User, lock=lock, shared=False,
    ))
    if org is None or user is None or org.status != OrganizationStatus.ACTIVE or user.status != UserStatus.ACTIVE:
        raise CutoverError(401, "cutover_auth_required")
    grants = db.scalars(_fresh(
        select(UserRole).where(UserRole.user_id == actor_id).order_by(UserRole.id),
        UserRole, lock=lock,
    )).all()
    role_ids = {grant.role_id for grant in grants}
    roles = db.scalars(_fresh(
        select(Role).where(Role.id.in_(role_ids)).order_by(Role.id),
        Role, lock=lock,
    )).all()
    if {role.id for role in roles} != role_ids or any(
        not isinstance(role.permissions, list) or any(not isinstance(code, str) for code in role.permissions)
        for role in roles
    ):
        raise CutoverError(403, "cutover_permission_required")
    active_roles = {grant.role_id for grant in grants if grant.is_active and grant.revoked_at is None}
    permissions = {code for role in roles if role.id in active_roles for code in role.permissions}
    if not required <= permissions:
        raise CutoverError(403, "cutover_permission_required")
    return CutoverIdentity(
        organization_id=org_id,
        actor_user_id=actor_id,
        auth_session_id=session.id,
        auth_incarnation_sha256=session_incarnation(session),
        workbench_session_id=workbench_id,
        workbench_row_version=workbench.row_version if workbench is not None else None,
        grants=tuple((grant.id, grant.role_id, grant.is_active, grant.revoked_at) for grant in grants),
        roles=tuple((role.id, tuple(sorted(role.permissions))) for role in roles),
    )


def read_project(db: Session, organization_id: UUID, project_id: UUID) -> Project:
    project = db.scalar(select(Project).where(
        Project.organization_id == organization_id, Project.id == project_id,
    ).execution_options(populate_existing=True))
    if project is None:
        raise CutoverError(404, "cutover_project_unavailable")
    return project


def read_policy(db: Session, organization_id: UUID, project_id: UUID) -> ProjectCasePolicy | None:
    return db.get(ProjectCasePolicy, (organization_id, project_id), populate_existing=True)


def policy_state(policy: ProjectCasePolicy | None) -> tuple | None:
    if policy is None:
        return None
    return policy.mode, policy.epoch, policy.row_version, policy.current_journal_epoch


def preview_facts(snapshot: AuthoritySnapshot, identity: CutoverIdentity, *,
                  expected_project_version: int | None = None) -> CutoverPreview:
    project = snapshot.project
    if (project.status != ProjectWorkflowStatus.DRAFT or not snapshot.lineage_current or not snapshot.seal_current
            or not snapshot.lines or not snapshot.workbench.intact or not snapshot.price_evidence.intact
            or not snapshot.supplier_quotes.intact or identity.workbench_session_id is None):
        raise CutoverError(409, "cutover_cohort_unavailable")
    seal = snapshot.seal
    line_versions = tuple(sorted((line.id, line.row_version) for line in snapshot.lines))
    facts = {
        "expected_policy_mode": "V1",
        "expected_policy_epoch": 0,
        "expected_policy_row_version": 1,
        "expected_project_row_version": project.row_version if expected_project_version is None else expected_project_version,
        "session_id": identity.workbench_session_id,
        "seal_id": seal.id,
        "membership_version": seal.membership_version,
        "authoritative_set_sha256": seal.authoritative_set_sha256,
        "line_versions_sha256": canonical_digest([(str(key), version) for key, version in line_versions]),
        "case_sha256": snapshot.case_version,
    }
    digest = canonical_digest({
        "namespace": NAMESPACE,
        "organization_id": str(identity.organization_id),
        "project_id": str(project.id),
        "actor_user_id": str(identity.actor_user_id),
        "auth_session_id": str(identity.auth_session_id),
        "auth_incarnation_sha256": identity.auth_incarnation_sha256,
        "workbench_row_version": identity.workbench_row_version,
        "cohort_kind": COHORT_KIND,
        "adoption_sha256": EMPTY_ADOPTION,
        **{key: str(value) if isinstance(value, UUID) else value for key, value in facts.items()},
    })
    return CutoverPreview(
        **facts, project_id=project.id, line_versions=line_versions,
        preview_sha256=digest, adoption_sha256=EMPTY_ADOPTION, cohort_kind=COHORT_KIND,
        admission_id=None,
    )


def admission_binding(identity: CutoverIdentity, preview: CutoverPreview) -> dict:
    return {
        "organization_id": identity.organization_id,
        "project_id": preview.project_id,
        "actor_user_id": identity.actor_user_id,
        "session_id": preview.session_id,
        "auth_session_id": identity.auth_session_id,
        "auth_incarnation_sha256": identity.auth_incarnation_sha256,
        "expected_policy_row_version": preview.expected_policy_row_version,
        "expected_project_row_version": preview.expected_project_row_version,
        "preview_sha256": preview.preview_sha256,
    }


def matching_admission(db: Session, identity: CutoverIdentity, preview: CutoverPreview) -> ProjectCaseCutoverAdmission | None:
    rows = db.scalars(select(ProjectCaseCutoverAdmission).filter_by(
        **admission_binding(identity, preview), cohort_kind=COHORT_KIND,
    ).limit(2).execution_options(populate_existing=True)).all()
    if len(rows) > 1:
        raise CutoverError(409, "cutover_admission_unavailable")
    return rows[0] if rows else None


def request_digest(identity: CutoverIdentity, project_id: UUID, command: CutoverCommand) -> str:
    return canonical_digest({
        "namespace": NAMESPACE,
        "organization_id": str(identity.organization_id),
        "project_id": str(project_id),
        "actor_user_id": str(identity.actor_user_id),
        "command": command.model_dump(mode="json"),
    })
