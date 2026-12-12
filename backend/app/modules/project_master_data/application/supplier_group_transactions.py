"""One READ COMMITTED Group/Trio transaction with registered append-only writes."""

from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.db.session import _open_guarded_case_session
from app.modules.project_master_data.application.case_cutover_authority import CutoverIdentity, authorize, read_session
from app.modules.project_master_data.application.price_work_authority import declare_inputs, lock_inputs, read_authority, unavailable
from app.modules.project_master_data.application.price_work_transactions import (
    _PriceWorkLedger, _key, _project_graph, _protected_state, _values,
)
from app.modules.project_master_data.application.supplier_group_authority import (
    GroupPriceProof, GroupState, SupplierCatalog, authorize_origins, group_state, group_token, price_proof,
    require_admission, scoped_rows, supplier_catalog,
)
from app.modules.project_master_data.models import AuditEvent, Project
from app.modules.project_master_data.supplier_group_models import GROUP_FACTS, SupplierGroupAdmission, SupplierGroupCommandReceipt
from app.modules.project_master_data.supplier_group_schemas import NAMESPACE, GroupTrioToken


EDIT_PERMISSION = frozenset({"workbench:edit"})
_APPEND_TYPES = (set(GROUP_FACTS) - {SupplierGroupAdmission}) | {AuditEvent}


class _GroupLedger(_PriceWorkLedger):
    def __init__(self, db, scope, actor):
        super().__init__(db, operation=None)
        self.scope = scope
        self.actor = actor

    def insert(self, row, *, add=True):
        scope = row.organization_id, row.entity_id if isinstance(row, AuditEvent) else row.project_id
        if type(row) not in _APPEND_TYPES or scope != self.scope or (
            isinstance(row, AuditEvent) and row.actor_user_id != self.actor
        ):
            unavailable("supplier_group_write_unregistered")
        if add:
            self.db.add(row)
        self._remember(row, "insert", {})


@dataclass(frozen=True)
class GroupOwner:
    db: Session
    actor: CutoverIdentity
    proof: GroupPriceProof
    catalog: SupplierCatalog
    state: GroupState
    ledger: _GroupLedger
    scope: tuple[UUID, UUID]


def lookup_receipt(db, scope, user_id, command_id):
    receipt = SupplierGroupCommandReceipt
    return db.scalar(scoped_rows(receipt, scope).where(
        receipt.actor_user_id == user_id, receipt.namespace == NAMESPACE, receipt.command_id == command_id,
    ))


def _group_rows(db, scope):
    return {(model, _key(row)): _values(row) for model in GROUP_FACTS for row in db.scalars(scoped_rows(model, scope))}


def _lock_projects(db, organization_id, projects):
    for project in projects:
        statement = (
            select(Project)
            .where(Project.organization_id == organization_id, Project.id == project)
            .with_for_update(of=Project, nowait=True)
            .execution_options(populate_existing=True)
        )
        if db.scalar(statement) is None:
            unavailable("price_work_project_unavailable", 404)


def _scoped_price_facts(db, declarations):
    snapshots, inherited = {}, {}
    for project, declaration in declarations.items():
        if declare_inputs(db, declaration.scope) != declaration:
            unavailable("price_work_case_inputs_changed")
        snapshots[project] = read_authority(db, declaration)
        inherited[project] = _protected_state(db, snapshots[project], declaration, integrated=True)
    return snapshots, inherited


@contextmanager
def owning_group_trio(request, project_id, command):
    try:
        with _open_guarded_case_session() as db, db.begin(), db.no_autoflush:
            conn = db.connection()
            if db.get_bind().dialect.name != "postgresql" or conn.get_isolation_level() != "READ COMMITTED":
                unavailable("supplier_group_postgresql_required")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
            conn.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
            identity = read_session(db, request)
            scope = (identity.organization_id, project_id)
            prior_receipt = lookup_receipt(db, scope, identity.user_id, command.command_id)
            if prior_receipt is None:
                projects = _project_graph(db, scope[0], project_id, (), request, identity)
                declarations = {project: declare_inputs(db, (scope[0], project)) for project in projects}
            else:
                # Historical replay requires fresh authorization even when current Price Work is held.
                projects, declarations = (project_id,), {}
            _lock_projects(db, scope[0], projects)
            actor = authorize(db, request, project_id, workbench_id=command.workbench_session_id,
                              required=EDIT_PERMISSION, exact=identity, lock=True, mutation=True,
                              lock_organization_exclusive=True)
            receipt = lookup_receipt(db, scope, actor.actor_user_id, command.command_id)
            if receipt is not None:
                ledger = _GroupLedger(db, scope, actor.actor_user_id)
                yield db, actor, receipt, None
                ledger.prove_rows()
                if ledger.flushed:
                    unavailable("supplier_group_unexpected_replay_write")
                ledger.ready = True
                return
            if not declarations or _project_graph(db, scope[0], project_id, (), request, actor) != projects:
                unavailable("price_work_origin_scope_changed")
            origins = tuple(project for project in projects if project != project_id)
            authorize_origins(db, request, actor, origins)
            for declaration in declarations.values():
                if declare_inputs(db, declaration.scope) != declaration:
                    unavailable("price_work_case_inputs_changed")
                lock_inputs(db, declaration, draft_ids=())
            snapshots, inherited = _scoped_price_facts(db, declarations)
            proof = price_proof(db, snapshots[project_id], {project: snapshots[project] for project in origins})
            catalog = supplier_catalog(db, scope[0], lock=True)
            admission = require_admission(db, scope)
            state = group_state(db, scope)
            before = _group_rows(db, scope)
            if group_token(actor, admission, proof, catalog, state) != GroupTrioToken.model_validate(
                command.model_dump(include=set(GroupTrioToken.model_fields))
            ):
                unavailable("supplier_group_stale_invocation")
            ledger = _GroupLedger(db, scope, actor.actor_user_id)
            yield db, actor, None, GroupOwner(db, actor, proof, catalog, state, ledger, scope)
            ledger.prove_rows()
            if authorize(db, request, project_id, workbench_id=command.workbench_session_id, required=EDIT_PERMISSION,
                         exact=actor, mutation=True) != actor:
                unavailable("supplier_group_final_authority_changed")
            authorize_origins(db, request, actor, origins)
            if _project_graph(db, scope[0], project_id, (), request, actor) != projects:
                unavailable("price_work_origin_scope_changed")
            new_rows, new_audits = {}, {}
            for write, values in ledger.flushed:
                row = write.row
                key = type(row), _key(row)
                (new_audits if isinstance(row, AuditEvent) else new_rows)[key] = values
            if len(new_audits) != 1 or not new_rows or before.keys() & new_rows.keys():
                unavailable("supplier_group_final_write_set")
            inherited[project_id].update(new_audits)
            latest, actual = _scoped_price_facts(db, declarations)
            if actual != inherited or _group_rows(db, scope) != before | new_rows:
                unavailable("supplier_group_final_write_set")
            final = price_proof(db, latest[project_id], {project: latest[project] for project in origins})
            after = group_state(db, scope)
            if (final.confirmation.id != proof.confirmation.id or final.line_digests != proof.line_digests
                    or supplier_catalog(db, scope[0]).invocation_sha256 != catalog.invocation_sha256
                    or after.head is None or after.head.revision_no != state.revision_identity[1] + 1
                    or after.head.price_work_confirmation_id != proof.confirmation.id):
                unavailable("supplier_group_final_authority_changed")
            ledger.ready = True
    except IntegrityError as error:
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) == "rt_b1_uq_receipt_command":
            unavailable("supplier_group_command_reuse_conflict")
        raise
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) in {"55P03", "57014"}:
            unavailable("supplier_group_write_conflict")
        raise
