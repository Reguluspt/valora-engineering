"""Private READ COMMITTED writer and registered after-state proof for Price Work."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, replace
from enum import Enum
from uuid import UUID

from fastapi import Request
from sqlalchemy import event, func, inspect, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, undefer
from sqlalchemy.orm.exc import StaleDataError

from app.db.session import _open_guarded_case_session
from app.modules.project_master_data.application.asset_review_authority import AuthoritySnapshot
from app.modules.project_master_data.application.case_cutover_authority import READ_PERMISSION, CutoverIdentity, authorize, read_session
from app.modules.project_master_data.application.case_policy import lock_case_project
from app.modules.project_master_data.application.price_work_authority import (
    CaseInputs, declare_inputs, lock_inputs, read_authority, unavailable,
)
from app.modules.project_master_data.models import (
    AssetLineDecisionReversal, AssetLineHumanDecision, AssetLineValidationGeneration,
    AssetReviewCommandReceipt, AssetWorkbenchCommandReceipt, AuditEvent, InlineEditDraft, Project,
    ProjectCasePolicyJournal, PriceWorkCommandReceipt,
    ProjectAssetLine, ProjectAssetWorkbenchConfirmation, ProjectAssetWorkbenchWithdrawal, UndoRedoStackEntry,
)
from app.modules.project_master_data.price_work_models import (
    PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair,
    PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput, PriceWorkSourceRetirement,
    PriceWorkSourceRevision,
)
from app.modules.project_master_data.price_work_schemas import PriceWorkAuthorityToken


class OwnerOperation(Enum):
    SAVE_DRAFT = "save_draft"
    APPLY = "apply"
    VALIDATE = "validate"
    DECIDE = "decide"
    CONFIRM_WORKBENCH = "confirm_workbench"
    WITHDRAW_WORKBENCH = "withdraw_workbench"
    SOURCE = "source"
    SELECTION = "selection"
    REPAIR_SELECTION = "repair_selection"
    RETIRE_SOURCE = "retire_source"
    CONFIRM = "confirm"
    WITHDRAW_CONFIRMATION = "withdraw_confirmation"


_PRICE_WORK_FACTS = {
    PriceWorkSourceRevision, PriceWorkSourceInput, PriceWorkSelection, PriceWorkSourceRetirement,
    PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair, PriceWorkConfirmationWithdrawal,
}
_PRICE_WORK_OPERATIONS = {
    OwnerOperation.SOURCE: {PriceWorkSourceRevision, PriceWorkSourceInput},
    OwnerOperation.SELECTION: {PriceWorkSelection},
    OwnerOperation.REPAIR_SELECTION: {PriceWorkSelection},
    OwnerOperation.RETIRE_SOURCE: {PriceWorkSourceRetirement},
    OwnerOperation.CONFIRM: {PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair},
    OwnerOperation.WITHDRAW_CONFIRMATION: {PriceWorkConfirmationWithdrawal},
}


_INSERTS = {
    OwnerOperation.SAVE_DRAFT: {InlineEditDraft, UndoRedoStackEntry},
    OwnerOperation.APPLY: {PriceWorkBusinessCommandReceipt, AuditEvent},
    OwnerOperation.VALIDATE: {AssetReviewCommandReceipt, AssetLineValidationGeneration, AuditEvent},
    OwnerOperation.DECIDE: {AssetReviewCommandReceipt, AssetLineHumanDecision, AssetLineDecisionReversal, AuditEvent},
    OwnerOperation.CONFIRM_WORKBENCH: {AssetWorkbenchCommandReceipt, ProjectAssetWorkbenchConfirmation, AuditEvent},
    OwnerOperation.WITHDRAW_WORKBENCH: {AssetWorkbenchCommandReceipt, ProjectAssetWorkbenchWithdrawal, AuditEvent},
    **{operation: models | {PriceWorkBusinessCommandReceipt, AuditEvent}
       for operation, models in _PRICE_WORK_OPERATIONS.items()},
}
_UPDATES = {
    OwnerOperation.SAVE_DRAFT: {InlineEditDraft: {"draft_value", "base_value", "base_row_version", "updated_at"}},
    OwnerOperation.APPLY: {
        ProjectAssetLine: {"description", "appraised_unit_price", "row_version", "updated_at"},
        Project: {"row_version", "updated_at"},
    },
    OwnerOperation.VALIDATE: {
        ProjectAssetLine: {"validation_status", "review_status", "row_version", "updated_at"},
    },
    OwnerOperation.DECIDE: {ProjectAssetLine: {"review_status", "row_version", "updated_at"}},
    OwnerOperation.CONFIRM_WORKBENCH: {Project: {"row_version", "updated_at"}},
    OwnerOperation.WITHDRAW_WORKBENCH: {Project: {"row_version", "updated_at"}},
    **{operation: {Project: {"row_version", "updated_at"}} for operation in _PRICE_WORK_OPERATIONS},
}
_MUTATION_CONFLICTS = {
    "rt_a3_uq_receipt_namespace_command", "uq_ar_receipt_command", "uq_aw_receipt_command",
}


def _values(row):
    return deepcopy({column.key: getattr(row, column.key) for column in inspect(type(row)).columns})


def _key(row):
    return tuple(getattr(row, col.key) for col in inspect(type(row)).primary_key)


@dataclass(frozen=True)
class RegisteredWrite:
    row: object
    action: str
    initial: dict
    before_flush: dict


class _PriceWorkLedger:
    def __init__(self, db: Session, operation: OwnerOperation, *, handoff=False):
        self.db = db
        self.operation = operation
        self.allowed_inserts = _INSERTS.get(operation, set())
        if handoff:
            from app.modules.project_master_data.nccq_history_models import NccqReuseHandoff, NccqReuseHandoffItem

            if operation is not OwnerOperation.CONFIRM:
                unavailable("price_work_handoff_operation_invalid")
            self.allowed_inserts = self.allowed_inserts | {NccqReuseHandoff, NccqReuseHandoffItem}
        self.transaction = db.get_transaction()
        self.pending: dict[int, RegisteredWrite] = {}
        self.flushed: list[tuple[RegisteredWrite, dict]] = []
        self.flushing = False
        self.ready = False
        self.nested = 0
        connection = db.connection()
        event.listen(db, "before_flush", self._before_flush)
        event.listen(db, "after_flush_postexec", self._after_flush)
        event.listen(db, "do_orm_execute", self._before_orm)
        event.listen(db, "before_commit", self._before_commit)
        event.listen(connection, "before_execute", self._before_statement)
        event.listen(connection, "before_cursor_execute", self._before_cursor)
        event.listen(connection, "commit", self._before_connection_commit)

    def _remember(self, row, action: str, initial: dict):
        if self.ready or self.transaction is not self.db.get_transaction() or id(row) in self.pending:
            unavailable("price_work_write_unregistered")
        self.pending[id(row)] = RegisteredWrite(row, action, initial, _values(row))

    def insert(self, row, *, add=True):
        if type(row) not in self.allowed_inserts:
            unavailable("price_work_write_unregistered")
        if add:
            self.db.add(row)
        self._remember(row, "insert", {})

    def update(self, row, initial):
        allowed = _UPDATES[self.operation].get(type(row), set())
        changed = {name for name, value in _values(row).items() if initial[name] != value}
        if not changed or not changed <= allowed:
            unavailable("price_work_write_unregistered")
        self._remember(row, "update", initial)

    def delete(self, row):
        if type(row) is not InlineEditDraft or self.operation is not OwnerOperation.APPLY:
            unavailable("price_work_write_unregistered")
        self.db.delete(row)
        self._remember(row, "delete", _values(row))

    @contextmanager
    def reserve(self):
        if self.ready or self.pending:
            unavailable("price_work_savepoint_unavailable")
        before = len(self.flushed)
        pending = self.pending.copy()
        self.nested += 1
        try:
            with self.db.begin_nested():
                yield
        except BaseException:
            self.pending = pending
            self.flushed = self.flushed[:before]
            self.flushing = False
            raise
        finally:
            self.nested -= 1

    def _before_flush(self, db, _flush_context, _objects):
        actions = {id(row): "insert" for row in db.new}
        actions.update({id(row): "update" for row in db.dirty})
        actions.update({id(row): "delete" for row in db.deleted})
        if (self.ready or set(actions) != set(self.pending)
                or any(self.pending[row].action != action or
                       _values(self.pending[row].row) != self.pending[row].before_flush for row, action in actions.items())):
            unavailable("price_work_write_unregistered")
        self.flushing = True

    def _after_flush(self, _db, _flush_context):
        self.flushing = False
        self.flushed.extend((write, _values(write.row)) for write in self.pending.values())
        self.pending.clear()

    @staticmethod
    def _before_orm(state):
        if not state.is_select:
            unavailable("price_work_write_unregistered")

    def _before_statement(self, _conn, statement, _multi, _params, _options):
        if statement.is_select and not getattr(statement, "_independent_ctes", ()) and (
            not self.ready or getattr(statement, "_for_update_arg", None) is None
        ):
            return
        verb = statement.__visit_name__
        if self.nested and verb in {"savepoint", "release_savepoint", "rollback_to_savepoint"}:
            return
        if self.flushing and any(
            verb == item.action and statement.table is item.row.__table__ for item in self.pending.values()
        ):
            return
        unavailable("price_work_write_unregistered")

    @staticmethod
    def _before_cursor(_conn, _cursor, _statement, _params, execution, _many):
        if execution.compiled is None:
            unavailable("price_work_write_unregistered")

    def _before_commit(self, db):
        if db.in_nested_transaction() and self.nested:
            return
        if not self.ready or db.new or db.dirty or db.deleted:
            unavailable("price_work_final_validation_required")

    def _before_connection_commit(self, _conn):
        if not self.ready:
            unavailable("price_work_final_validation_required")

    def prove_rows(self):
        if self.pending or self.db.new or self.db.dirty or self.db.deleted or self.db.in_nested_transaction():
            unavailable("price_work_final_validation_required")
        self.db.expire_all()
        for write, expected in self.flushed:
            record = self.db.get(type(write.row), _key(write.row), options=(undefer("*"),), populate_existing=True)
            if write.action == "delete":
                if record is not None:
                    unavailable("price_work_final_authority_changed")
            elif record is None or _values(record) != expected:
                unavailable("price_work_final_authority_changed")


@dataclass(frozen=True)
class _Owner:
    db: Session
    actor: CutoverIdentity
    inputs: CaseInputs
    snapshot: AuthoritySnapshot
    ledger: _PriceWorkLedger
    origins: dict[UUID, AuthoritySnapshot]
    history_projects: dict | None = None

    def check(self):
        if (self.db.get_transaction() is not self.ledger.transaction or self.ledger.ready
                or self.db.info.get(_Owner) is not self):
            unavailable("price_work_owner_unavailable")


def _expected_after(owner: _Owner, state: dict):
    expected = state.copy()
    allowed_drafts = set(owner.inputs.draft_ids)
    for write, values in owner.ledger.flushed:
        model = type(write.row)
        if model is InlineEditDraft:
            if write.action == "delete":
                allowed_drafts.remove(values["id"])
            elif write.action == "insert":
                allowed_drafts.add(values["id"])
        key = model, tuple(values[column.key] for column in inspect(model).primary_key)
        if write.action == "delete":
            expected.pop(key, None)
        elif key in expected or model in _OWNED_ROWS | _PRICE_WORK_FACTS:
            expected[key] = values
    return replace(owner.inputs, draft_ids=tuple(sorted(allowed_drafts))), expected


_OWNED_ROWS = {
    InlineEditDraft, UndoRedoStackEntry, PriceWorkBusinessCommandReceipt, AuditEvent,
    AssetReviewCommandReceipt, AssetLineValidationGeneration, AssetLineHumanDecision, AssetLineDecisionReversal,
    AssetWorkbenchCommandReceipt, ProjectAssetWorkbenchConfirmation, ProjectAssetWorkbenchWithdrawal,
}


def _protected_state(db, snapshot, inputs, *, integrated=False):
    org, project = inputs.scope
    rows = [snapshot.project, snapshot.batch, snapshot.source, snapshot.analysis, snapshot.result, snapshot.intake,
            snapshot.usage, snapshot.seal, *snapshot.rows, *snapshot.lines, *snapshot.references.values(), *snapshot.issues]
    for model in (InlineEditDraft, UndoRedoStackEntry):
        rows.extend(db.scalars(select(model).where(model.session_id.in_(inputs.session_ids))
                               .execution_options(populate_existing=True)))
    scoped_models = (_OWNED_ROWS | (_PRICE_WORK_FACTS if integrated else set())) - {InlineEditDraft, UndoRedoStackEntry, AuditEvent}
    for model in sorted(scoped_models | {PriceWorkCommandReceipt}, key=lambda item: item.__tablename__):
        statement = select(model).where(model.organization_id == org, model.project_id == project)
        rows.extend(db.scalars(statement.options(undefer("*")).execution_options(populate_existing=True)))
    rows.extend(db.scalars(select(ProjectCasePolicyJournal).where(
        ProjectCasePolicyJournal.organization_id == org, ProjectCasePolicyJournal.project_id == project
    ).execution_options(populate_existing=True)))
    entities = (*inputs.line_ids, *inputs.session_ids, project, inputs.batch)
    rows.extend(db.scalars(select(AuditEvent).where(AuditEvent.organization_id == org, AuditEvent.entity_id.in_(entities))
                           .execution_options(populate_existing=True)))
    state = {}
    for row in rows:
        if row is None:
            continue
        # Legacy ORM rows on the successor schema have deferred nullable receipt extensions.
        state[type(row), _key(row)] = _values(row)
    return state


def _project_graph(db, org: UUID, target: UUID, required: tuple[tuple[UUID, UUID], ...], request: Request, identity):
    selection = PriceWorkSelection
    choice = select(
        selection.source_revision_id.label("revision"), selection.kind.label("kind"),
        func.row_number().over(partition_by=(selection.line_id, selection.source_id),
                              order_by=selection.selection_version.desc()).label("position"),
    ).where(selection.organization_id == org, selection.project_id == target,
            selection.kind.in_(("SELECTED", "EXCLUDED"))).subquery()
    selected = set(db.scalars(select(choice.c.revision).where(choice.c.position == 1, choice.c.kind == "SELECTED")))
    found = {target}
    visited = set()
    pending = {(target, revision) for revision in selected} | set(required)
    while pending:
        scope = min(project for project, _ in pending)
        revisions = {revision for project, revision in pending if project == scope}
        wave = {(scope, revision) for revision in revisions}
        pending.difference_update(wave)
        visited.update(wave)
        if scope not in found:
            authorize(db, request, scope, workbench_id=None, required=READ_PERMISSION, exact=identity)
            found.add(scope)
        source = PriceWorkSourceRevision
        origins = db.execute(select(source.origin_project_id, source.origin_revision_id).where(
            source.organization_id == org, source.project_id == scope, source.id.in_(revisions),
            source.origin_project_id.is_not(None),
        ))
        inputs = db.scalars(select(PriceWorkSourceInput.input_revision_id).where(
            PriceWorkSourceInput.organization_id == org, PriceWorkSourceInput.project_id == scope,
            PriceWorkSourceInput.source_revision_id.in_(revisions),
        ))
        pending.update(({(project, revision) for project, revision in origins}
                        | {(scope, revision) for revision in inputs}) - visited)
    return tuple(sorted(found))


@contextmanager
def owning_price_work(
    request: Request, project_id: UUID, token: PriceWorkAuthorityToken, operation: OwnerOperation,
    *, draft_locks: tuple[UUID, ...] = (), source_dependencies: tuple[tuple[UUID, UUID], ...] = (),
    handoff=None,
):
    try:
        make_session = _open_guarded_case_session if handoff is None else handoff.session_factory
        with make_session() as db, db.begin(), db.no_autoflush:
            conn = db.connection()
            if db.get_bind().dialect.name != "postgresql" or conn.get_isolation_level() != "READ COMMITTED":
                unavailable("price_work_postgresql_required")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
            conn.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
            auth = read_session(db, request)
            scope = (auth.organization_id, project_id)
            required = frozenset({"workbench:edit"})
            if handoff is not None:
                from app.modules.project_master_data.application.supplier_group_authority import authorize_origins

                required = handoff.permissions
                auth = authorize(db, request, project_id, workbench_id=token.workbench_session_id, required=required,
                                 exact=auth, mutation=True)
                authorize_origins(db, request, auth, sorted(handoff.origins))
            integrated = operation in _PRICE_WORK_OPERATIONS
            needs_origin = operation in {OwnerOperation.SOURCE, OwnerOperation.SELECTION, OwnerOperation.CONFIRM}
            projects = (_project_graph(db, scope[0], project_id, source_dependencies, request, auth)
                        if needs_origin else (project_id,))
            declarations = {project: declare_inputs(db, (scope[0], project)) for project in projects}
            inputs = declarations[project_id]
            history_projects = None
            if handoff is None:
                for project in projects:
                    if lock_case_project(db, organization_id=scope[0], project_id=project) is None:
                        unavailable("price_work_project_unavailable", 404)
            else:
                from app.modules.project_master_data.application.nccq_history_transactions import lock_projects

                if set(projects).intersection(handoff.origins):
                    unavailable("nccq_historical_and_independent_origins_overlap")
                history_projects = lock_projects(db, scope[0], (*projects, *handoff.origins))
            actor = authorize(db, request, project_id, workbench_id=token.workbench_session_id,
                              required=required, exact=auth, lock=True, mutation=True,
                              lock_organization_exclusive=handoff is not None)
            for project in projects:
                if project != project_id:
                    authorize(db, request, project, workbench_id=None, required=READ_PERMISSION, exact=actor)
            if needs_origin and _project_graph(db, scope[0], project_id, source_dependencies, request, actor) != projects:
                unavailable("price_work_origin_scope_changed")
            for project, declaration in declarations.items():
                if declare_inputs(db, declaration.scope) != declaration:
                    unavailable("price_work_case_inputs_changed")
                exact_drafts = tuple(key for key in draft_locks if key in inputs.draft_ids) if project == project_id else ()
                lock_inputs(db, declaration, draft_ids=exact_drafts)
            snapshots = {}
            states = {}
            for project, declaration in declarations.items():
                if declare_inputs(db, declaration.scope) != declaration:
                    unavailable("price_work_case_inputs_changed")
                previous = read_authority(db, declaration)
                states[project] = _protected_state(db, previous, declaration, integrated=integrated)
                snapshots[project] = previous
            snapshot = snapshots.pop(project_id)
            state = states.pop(project_id)
            if handoff is not None:
                handoff.hold(db, request, actor, snapshot, history_projects)
            ledger = _PriceWorkLedger(db, operation, handoff=handoff is not None)
            owner = _Owner(db, actor, inputs, snapshot, ledger, snapshots, history_projects)
            db.info[_Owner] = owner
            yield owner
            ledger.prove_rows()
            if authorize(db, request, project_id, workbench_id=token.workbench_session_id,
                         required=required, exact=actor, mutation=True) != actor:
                unavailable("price_work_final_authority_changed")
            expected_inputs, expected_state = _expected_after(owner, state)
            if declare_inputs(db, scope) != expected_inputs:
                unavailable("price_work_final_authority_changed")
            after = read_authority(db, expected_inputs)
            if _protected_state(db, after, expected_inputs, integrated=integrated) != expected_state:
                unavailable("price_work_final_authority_changed")
            if integrated:
                if needs_origin and not set(_project_graph(
                    db, scope[0], project_id, source_dependencies, request, actor
                )).issubset(projects):
                    unavailable("price_work_final_authority_changed")
                for project, before in states.items():
                    authorize(db, request, project, workbench_id=None, required=READ_PERMISSION, exact=actor)
                    declaration = declarations[project]
                    if declare_inputs(db, declaration.scope) != declaration or _protected_state(
                        db, read_authority(db, declaration), declaration, integrated=True
                    ) != before:
                        unavailable("price_work_final_authority_changed")
            if handoff is not None:
                handoff.finish(db, request, actor, after, history_projects)
            ledger.ready = True
    except StaleDataError:
        unavailable("price_work_write_conflict")
    except IntegrityError as exc:
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) in _MUTATION_CONFLICTS:
            unavailable("price_work_command_reuse_conflict")
        raise
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"55P03", "57014"}:
            unavailable("price_work_write_conflict")
        raise
