"""Own the initial cutover transaction and the two internal no-touch reads."""

from contextlib import contextmanager
from datetime import datetime
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import event, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.session import _open_guarded_case_session
from app.db.mixins import utc_now
from app.core.audit import log_audit_event
from app.modules.project_master_data.application.asset_review_authority import (
    _declare_case_dependencies,
    _hold_case_dependencies,
    _resolve_held_case_authority,
    resolve_authority,
)
from app.modules.project_master_data.application.case_cutover_authority import (
    DORMANT_POLICY,
    EMPTY_ADOPTION,
    INITIAL_TRANSITION,
    READ_PERMISSION,
    WRITE_PERMISSIONS,
    CutoverError,
    CutoverIdentity,
    admission_binding,
    authorize,
    matching_admission,
    policy_state,
    preview_facts,
    read_policy,
    read_project,
    read_session,
    request_digest,
)
from app.modules.project_master_data.application.case_policy import _hold_case_project
from app.modules.project_master_data.application.price_work_receipts import (
    admission_consumed,
    receipt_outcome,
    scoped_cutover_receipt,
)
from app.modules.project_master_data.case_cutover_schemas import (
    CONTRACT_VERSION,
    NAMESPACE,
    CutoverCommand,
    CutoverExecution,
    CutoverExpectations,
    CutoverOutcome,
    CutoverPreview,
)
from app.modules.project_master_data.models import (
    AuditEvent,
    PriceWorkCommandReceipt,
    Project,
    ProjectCasePolicy,
    ProjectCasePolicyJournal,
)

AUDIT_NAME = "ProjectCasePolicyCutover"


def _configure_transaction(db: Session, *, readonly: bool) -> None:
    if db.get_bind().dialect.name != "postgresql":
        raise CutoverError(409, "cutover_postgresql_required")
    conn = db.connection()
    if readonly:
        conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    conn.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
    conn.exec_driver_sql("SET LOCAL statement_timeout = '20s'")


def _dormant_policy(db: Session, identity: CutoverIdentity, project_id: UUID) -> None:
    policy = read_policy(db, identity.organization_id, project_id)
    if policy_state(policy) != DORMANT_POLICY:
        raise CutoverError(409, "cutover_policy_unavailable")


def _cohort_preview(db: Session, identity: CutoverIdentity, project_id: UUID) -> CutoverPreview:
    """Read exact current prerequisites in the caller's consistent snapshot."""
    read_project(db, identity.organization_id, project_id)
    _dormant_policy(db, identity, project_id)
    _declare_case_dependencies(db, org_id=identity.organization_id, project_id=project_id)
    snapshot = resolve_authority(db, org_id=identity.organization_id, project_id=project_id)
    return preview_facts(snapshot, identity)


def preview_cutover(request: Request, project_id: UUID, workbench_id: UUID) -> CutoverPreview:
    with _open_guarded_case_session() as db, db.begin():
        _configure_transaction(db, readonly=True)
        identity = authorize(db, request, project_id, workbench_id=workbench_id,
                             required=WRITE_PERMISSIONS | READ_PERMISSION)
        preview = _cohort_preview(db, identity, project_id)
        admission = matching_admission(db, identity, preview)
        return preview.model_copy(update={"admission_id": admission.id if admission is not None else None})


def read_cutover_history(request: Request, project_id: UUID, command_id: UUID) -> CutoverOutcome:
    with _open_guarded_case_session() as db, db.begin():
        _configure_transaction(db, readonly=True)
        identity = authorize(db, request, project_id, workbench_id=None, required=READ_PERMISSION)
        read_project(db, identity.organization_id, project_id)
        receipt = scoped_cutover_receipt(db, identity, project_id, command_id)
        if receipt is None:
            raise CutoverError(404, "cutover_history_unavailable")
        return receipt_outcome(receipt)


class _WriteBoundary:
    """Guard the registered writes and outer commit on this private connection."""

    def __init__(self, db: Session) -> None:
        self._session = db
        self._expected: dict[tuple[type, tuple], dict] = {}
        self._written: set[tuple[type, tuple]] = set()
        self._cas_tables: set = set()
        self._cas_statement = None
        self._flushing_facts = False
        self._ready = False
        self._in_fact_savepoint = False
        event.listen(db, "before_flush", self._before_flush)
        event.listen(db, "before_commit", self._before_commit)
        event.listen(db, "do_orm_execute", self._before_execute)
        event.listen(db, "after_flush", self._after_flush)
        connection = db.connection()
        event.listen(connection, "before_execute", self._guard_connection_statement)
        event.listen(connection, "before_cursor_execute", self._guard_driver_statement)
        event.listen(connection, "commit", self._guard_connection_commit)

    @staticmethod
    def _key(model, fields) -> tuple[type, tuple]:
        return model, tuple(fields[column.key] for column in model.__table__.primary_key)

    def register(self, model, fields: dict) -> None:
        key = self._key(model, fields)
        if self._ready or not self._in_fact_savepoint or key in self._expected:
            raise CutoverError(409, "cutover_write_unregistered")
        self._expected[key] = fields.copy()

    def write_cas(self, statement) -> int:
        target = statement.table
        if (self._ready or self._in_fact_savepoint or target in self._cas_tables
                or target not in (Project.__table__, ProjectCasePolicy.__table__)):
            raise CutoverError(409, "cutover_write_unregistered")
        self._cas_statement = statement
        try:
            affected = self._session.connection().execute(statement).rowcount
        finally:
            self._cas_statement = None
        self._cas_tables.add(target)
        return affected

    @contextmanager
    def facts(self):
        prior_expected = self._expected.copy()
        prior_written = self._written.copy()
        self._in_fact_savepoint = True
        try:
            with self._session.begin_nested():
                yield
        except BaseException:
            self._expected, self._written = prior_expected, prior_written
            raise
        finally:
            self._in_fact_savepoint = False
            self._flushing_facts = False

    def _guard_connection_statement(self, _conn, statement, _multi, _params, _options) -> None:
        if statement.is_select or statement is self._cas_statement:
            return
        if self._in_fact_savepoint and statement.__visit_name__ in {
            "savepoint", "release_savepoint", "rollback_to_savepoint",
        }:
            return
        if self._flushing_facts and statement.is_insert and statement.table in (
            AuditEvent.__table__, PriceWorkCommandReceipt.__table__, ProjectCasePolicyJournal.__table__,
        ):
            return
        raise CutoverError(409, "cutover_write_unregistered")

    @staticmethod
    def _guard_driver_statement(_conn, _cursor, _statement, _parameters, context, _many) -> None:
        if context.compiled is None:
            raise CutoverError(409, "cutover_write_unregistered")

    def _guard_connection_commit(self, _conn) -> None:
        if not self._ready:
            raise CutoverError(409, "cutover_final_validation_required")

    def _before_flush(self, db, _flush_context, _instances) -> None:
        if self._ready or db.dirty or db.deleted:
            raise CutoverError(409, "cutover_write_unregistered")
        for row in db.new:
            model = type(row)
            if model not in (AuditEvent, PriceWorkCommandReceipt, ProjectCasePolicyJournal):
                raise CutoverError(409, "cutover_write_unregistered")
            key = self._key(model, vars(row))
            expected = self._expected.get(key)
            if expected is None or key in self._written or any(
                getattr(row, name) != value for name, value in expected.items()
            ):
                raise CutoverError(409, "cutover_write_unregistered")
            self._written.add(key)
        self._flushing_facts = True

    def _after_flush(self, _db, _flush_context) -> None:
        self._flushing_facts = False

    def _before_execute(self, state) -> None:
        if not state.is_select:
            raise CutoverError(409, "cutover_write_unregistered")

    def _before_commit(self, db) -> None:
        if db.in_nested_transaction():
            if self._in_fact_savepoint:
                return
        elif self._ready and not (db.new or db.dirty or db.deleted):
            return
        raise CutoverError(409, "cutover_final_validation_required")

    def complete(self, *, transition: bool) -> None:
        tables = {Project.__table__, ProjectCasePolicy.__table__} if transition else set()
        facts = {AuditEvent, PriceWorkCommandReceipt, ProjectCasePolicyJournal} if transition else set()
        if (self._session.in_nested_transaction() or self._session.new or self._session.dirty
                or self._session.deleted or self._written != self._expected.keys()
                or self._cas_tables != tables or set(model for model, _ in self._expected) != facts
                or len(self._expected) != len(facts)):
            raise CutoverError(409, "cutover_final_validation_required")
        for (model, key), expected in self._expected.items():
            value = self._session.get(model, key, populate_existing=True)
            if value is None or any(getattr(value, name) != field for name, field in expected.items()):
                raise CutoverError(409, "cutover_final_fact_changed")
        self._ready = True


def _require_preview(command: CutoverCommand, preview: CutoverPreview) -> None:
    fields = CutoverExpectations.model_fields.keys()
    if any(getattr(command, field) != getattr(preview, field) for field in fields):
        raise CutoverError(409, "cutover_preview_changed")


def _require_admission(db: Session, identity: CutoverIdentity, preview: CutoverPreview, admission_id: UUID) -> None:
    admission = matching_admission(db, identity, preview)
    if admission is None or admission.id != admission_id:
        raise CutoverError(409, "cutover_admission_unavailable")
    if admission_consumed(db, organization_id=identity.organization_id,
                          project_id=preview.project_id, admission_id=admission_id):
        raise CutoverError(409, "cutover_admission_unavailable")


def _cas(boundary: _WriteBoundary, identity: CutoverIdentity, preview: CutoverPreview, now: datetime) -> int:
    project = Project.__table__
    policy = ProjectCasePolicy.__table__
    org_id, project_id = identity.organization_id, preview.project_id
    next_version = preview.expected_project_row_version + 1
    written_project = boundary.write_cas(update(project).where(
        project.c.organization_id == org_id, project.c.id == project_id,
        project.c.status == "draft", project.c.row_version == preview.expected_project_row_version,
    ).values(row_version=next_version, updated_at=now))
    written_policy = boundary.write_cas(update(policy).where(
        policy.c.organization_id == org_id, policy.c.project_id == project_id,
        policy.c.mode == "V1", policy.c.epoch == 0, policy.c.row_version == 1,
        policy.c.current_journal_epoch.is_(None),
    ).values(mode="V2_ACTIVE", epoch=1, row_version=2, current_journal_epoch=1, updated_at=now))
    if (written_project, written_policy) != (1, 1):
        raise CutoverError(409, "cutover_version_changed")
    return next_version


def _record_transition(db: Session, boundary: _WriteBoundary, identity: CutoverIdentity,
                       preview: CutoverPreview, command: CutoverCommand,
                       digest: str, version: int, now: datetime) -> PriceWorkCommandReceipt:
    receipt_id, audit_id = uuid4(), uuid4()
    receipt_fields = {
        **admission_binding(identity, preview),
        "id": receipt_id,
        "namespace": NAMESPACE,
        "command_id": command.command_id,
        "contract_version": CONTRACT_VERSION,
        "operation": "cutover",
        "target_kind": "Project",
        "target_id": preview.project_id,
        "invocation_epoch": 0,
        "admission_id": command.admission_id,
        "request_sha256": digest,
        "outcome_version": 1,
        "outcome_policy_mode": "V2_ACTIVE",
        "outcome_epoch": 1,
        "outcome_policy_row_version": 2,
        "outcome_project_row_version": version,
        "audit_id": audit_id,
        "created_at": now,
    }
    audit_fields = {
        "id": audit_id,
        "event_name": AUDIT_NAME,
        "command_name": CONTRACT_VERSION,
        "entity_type": "Project",
        "entity_id": preview.project_id,
        "organization_id": identity.organization_id,
        "actor_user_id": identity.actor_user_id,
        "created_at": now,
        "payload": {
            "receipt_id": str(receipt_id),
            "admission_id": str(command.admission_id),
            "preview_digest": preview.preview_sha256,
            "request_digest": digest,
            "reason": command.reason,
            "mode": "V2_ACTIVE",
            "epoch": 1,
            "policy_row_version": 2,
            "project_row_version": version,
        },
    }
    journal_fields = {
        "organization_id": identity.organization_id,
        "project_id": preview.project_id,
        "epoch": 1,
        "from_epoch": 0,
        "from_mode": "V1",
        "to_mode": "V2_ACTIVE",
        "previous_journal_epoch": None,
        "receipt_id": receipt_id,
        "seal_id": preview.seal_id,
        "membership_version": preview.membership_version,
        "set_sha256": preview.authoritative_set_sha256,
        "line_versions_sha256": preview.line_versions_sha256,
        "case_sha256": preview.case_sha256,
        "preview_sha256": preview.preview_sha256,
        "adoption_sha256": EMPTY_ADOPTION,
        "created_at": now,
    }
    receipt = PriceWorkCommandReceipt(**receipt_fields)
    with boundary.facts():
        boundary.register(AuditEvent, audit_fields)
        log_audit_event(db, **{name: value for name, value in audit_fields.items() if name != "id"},
                        audit_event_id=audit_id)
        boundary.register(PriceWorkCommandReceipt, receipt_fields)
        boundary.register(ProjectCasePolicyJournal, journal_fields)
        db.add_all((receipt, ProjectCasePolicyJournal(**journal_fields)))
        db.flush()
    return receipt


def _validate_transition(db: Session, boundary: _WriteBoundary, request: Request,
                         identity: CutoverIdentity, held, preview: CutoverPreview,
                         command: CutoverCommand, expected_project: dict, now: datetime) -> None:
    current = authorize(db, request, preview.project_id, workbench_id=command.session_id,
                        required=WRITE_PERMISSIONS, exact=identity, mutation=True)
    policy = read_policy(db, current.organization_id, preview.project_id)
    project = read_project(db, current.organization_id, preview.project_id)
    if (current != identity or policy_state(policy) != INITIAL_TRANSITION or policy.updated_at != now
            or any(getattr(project, name) != value for name, value in expected_project.items())):
        raise CutoverError(409, "cutover_final_authority_changed")
    # The canonical reader includes Project row_version in its digest. Validate the
    # exact increment above, then compare all other authority against the original digest.
    snapshot = _resolve_held_case_authority(
        db, held=held, pre_cutover_project_version=preview.expected_project_row_version,
    )
    _require_preview(command, preview_facts(snapshot, current,
                                            expected_project_version=preview.expected_project_row_version))
    admission = matching_admission(db, current, preview)
    if admission is None or admission.id != command.admission_id:
        raise CutoverError(409, "cutover_final_authority_changed")
    boundary.complete(transition=True)


def _execute(db: Session, request: Request, project_id: UUID, command: CutoverCommand) -> CutoverExecution:
    session = read_session(db, request)
    scope = {"org_id": session.organization_id, "project_id": project_id}
    try:
        declared = _declare_case_dependencies(db, **scope)
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        # A prior exact outcome can still be recovered after current facts change.
        declared = None

    fence = _hold_case_project(db, organization_id=session.organization_id, project_id=project_id)
    policy = read_policy(db, session.organization_id, project_id)
    identity = authorize(db, request, project_id, workbench_id=command.session_id,
                         required=WRITE_PERMISSIONS, exact=session, lock=True, mutation=True)
    boundary = _WriteBoundary(db)
    digest = request_digest(identity, project_id, command)
    prior = scoped_cutover_receipt(db, identity, project_id, command.command_id)
    if prior is not None:
        if (prior.request_sha256 != digest or prior.contract_version != CONTRACT_VERSION
                or prior.admission_id != command.admission_id or prior.auth_session_id != identity.auth_session_id
                or prior.auth_incarnation_sha256 != identity.auth_incarnation_sha256
                or prior.session_id != command.session_id):
            raise CutoverError(409, "cutover_command_conflict")
        result = receipt_outcome(prior)
        boundary.complete(transition=False)
        return CutoverExecution(outcome=result, replayed=True)

    if policy_state(policy) != DORMANT_POLICY or declared is None:
        raise CutoverError(409, "cutover_policy_or_cohort_unavailable")
    held = _hold_case_dependencies(db, project_fence=fence, declared=declared)
    preview = preview_facts(_resolve_held_case_authority(db, held=held), identity)
    _require_preview(command, preview)
    _require_admission(db, identity, preview, command.admission_id)

    now = utc_now()
    project = fence.project
    expected_project = {column.key: getattr(project, column.key) for column in Project.__table__.columns}
    version = _cas(boundary, identity, preview, now)
    expected_project.update(row_version=version, updated_at=now)
    receipt = _record_transition(db, boundary, identity, preview, command, digest, version, now)
    result = receipt_outcome(receipt)
    _validate_transition(db, boundary, request, identity, held, preview, command, expected_project, now)
    return CutoverExecution(outcome=result, replayed=False)


def execute_cutover(request: Request, project_id: UUID, command: CutoverCommand) -> CutoverExecution:
    """Bind a fresh command or exact replay, then return only after outer commit."""
    try:
        command = CutoverCommand.model_validate(command)
    except ValidationError as exc:
        raise CutoverError(400, "cutover_command_invalid") from exc
    try:
        with _open_guarded_case_session() as db, db.begin():
            _configure_transaction(db, readonly=False)
            result = _execute(db, request, project_id, command)
        return result
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"55P03", "57014", "23505"}:
            raise CutoverError(409, "cutover_conflict") from exc
        raise
