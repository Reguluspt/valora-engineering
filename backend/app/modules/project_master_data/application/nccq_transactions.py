"""Exact scope locks and write accounting for NCCQ proposal commands."""

from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy.exc import DBAPIError

from app.modules.document_workspace.models import DocumentRevisionCurrentHead
from app.modules.excel_import.models import RawAssetObservation
from app.modules.project_master_data.application.case_cutover_authority import authorize, read_session
from app.modules.project_master_data.application.nccq_authority import declared_history_origins, load_handoffs, prepare_authority
from app.modules.project_master_data.application.nccq_history_authority import require, scoped_one
from app.modules.project_master_data.application.nccq_history_transactions import (
    HISTORY_READ, PROJECT_EDIT, PROJECT_READ, _criteria, _lock_references, _result_rows, fresh_session, lock_projects,
)
from app.modules.project_master_data.application.price_work_authority import declare_inputs, lock_inputs, read_authority, unavailable
from app.modules.project_master_data.application.price_work_transactions import OwnerOperation, _PriceWorkLedger, _project_graph, _protected_state
from app.modules.project_master_data.application.supplier_group_authority import authorize_origins, price_proof, require_admission, supplier_catalog
from app.modules.project_master_data.models import AssetVariant, AuditEvent, CanonicalAsset, Customer, TechnicalSpecificationVersion
from app.modules.project_master_data.nccq_history_models import NccqHistoricalResult, NccqHistoricalVersion
from app.modules.project_master_data.nccq_proposal_models import NccqProposalCell, NccqProposalReceipt, NccqProposalRevision
from app.modules.project_master_data.supplier_quote_models import SupplierQuoteFact


class ProposalLedger(_PriceWorkLedger):
    def __init__(self, db, *, audit_only=False):
        super().__init__(db, OwnerOperation.CONFIRM)
        self.allowed_inserts = {AuditEvent}
        if not audit_only:
            self.allowed_inserts.update({NccqProposalCell, NccqProposalReceipt, NccqProposalRevision})

    def update(self, row, initial):
        unavailable("nccq_unregistered_write")

    def delete(self, row):
        unavailable("nccq_unregistered_write")


@dataclass(frozen=True)
class ProposalOwner:
    db: object
    actor: object
    authority: object
    ledger: ProposalLedger


def _scope(db, request, actor, project, confirmation_id):
    organization_id = actor.organization_id
    scope = organization_id, project
    independent = _project_graph(db, organization_id, project, (), request, actor)
    parents, items = load_handoffs(db, scope, confirmation_id)
    historical = declared_history_origins(parents, items)
    require(not set(independent).intersection(historical), "nccq_history_scope_conflict")
    return independent, historical


def _references(db, scope, confirmation_id, projects):
    org, project = scope
    handoffs, items = load_handoffs(db, scope, confirmation_id)
    rows = {Customer: [_criteria(organization_id=org, id=row.customer_id) for row in projects.values()]}
    for handoff in handoffs.values():
        for model, key in ((CanonicalAsset, handoff.canonical_asset_id), (AssetVariant, handoff.variant_id),
                           (TechnicalSpecificationVersion, handoff.technical_spec_version_id)):
            if key:
                rows.setdefault(model, []).append(_criteria(id=key))
        if handoff.observation_id:
            rows.setdefault(RawAssetObservation, []).append(_criteria(organization_id=org, project_id=project,
                                                                      id=handoff.observation_id))
        if handoff.historical_result_id:
            origin = handoff.historical_origin_project_id
            result = db.get(NccqHistoricalResult, (org, origin, handoff.historical_result_id), populate_existing=True)
            require(result is not None)
            for model, references in _result_rows(db, org, origin, result).items():
                rows.setdefault(model, []).extend(references)
    for item in items.values():
        version = db.get(NccqHistoricalVersion, (org, item.origin_project_id, item.reuse_version_id), populate_existing=True)
        require(version is not None)
        fact = scoped_one(db, SupplierQuoteFact, organization_id=org, project_id=item.origin_project_id, id=version.quote_revision_id)
        require(fact is not None)
        rows.setdefault(DocumentRevisionCurrentHead, []).append(_criteria(organization_id=org, project_id=item.origin_project_id,
                                                                         document_id=fact.quote_id))
    return rows


def read_proposal(db, request, project_id, workbench_id, storage):
    db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    identity = authorize(db, request, project_id, workbench_id=workbench_id, required=PROJECT_READ)
    return identity, resolve_proposal(db, request, project_id, identity, storage)


def resolve_proposal(db, request, project_id, identity, storage, *, document_ids=()):
    workbench_id = identity.workbench_session_id
    scope = identity.organization_id, project_id
    fresh_session(db, request, identity)
    require_admission(db, scope)
    projects = _project_graph(db, scope[0], project_id, (), request, identity)
    authorize_origins(db, request, identity, set(projects) - {project_id})
    snapshots = {key: read_authority(db, declare_inputs(db, (scope[0], key),
                               document_ids=document_ids if key == project_id else ())) for key in projects}
    target = snapshots.pop(project_id)
    price = price_proof(db, target, snapshots)
    parents, items = load_handoffs(db, scope, price.confirmation.id)
    origins = declared_history_origins(parents, items)
    if origins:
        authorize(db, request, project_id, workbench_id=workbench_id, exact=identity, required=HISTORY_READ)
        authorize_origins(db, request, identity, origins)
    catalog = supplier_catalog(db, scope[0])
    return prepare_authority(db, identity, target, snapshots, catalog, storage)


@contextmanager
def proposal_owner(session_factory, request, project_id, command, storage, *,
                   document_ids=(), additional_permissions=frozenset(), b07=False):
    document_handoff = bool(document_ids)

    def declare(db, org, target):
        return declare_inputs(db, (org, target), document_ids=document_ids if target == project_id else ())

    try:
        with session_factory() as db, db.begin(), db.no_autoflush:
            conn = db.connection()
            require(db.get_bind().dialect.name == "postgresql" and conn.get_isolation_level() == "READ COMMITTED",
                    "nccq_postgresql_required")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
            conn.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
            session = read_session(db, request)
            org, workbench_id = session.organization_id, command.token.session_id
            base_permissions = PROJECT_EDIT | additional_permissions
            preliminary = authorize(db, request, project_id, workbench_id=workbench_id,
                                    required=base_permissions, exact=session, mutation=True)
            independent, historical = _scope(db, request, preliminary, project_id, command.token.confirmation_id)
            declarations = {project: declare(db, org, project) for project in independent}
            projects = lock_projects(db, org, (*independent, *historical))
            required = base_permissions | (HISTORY_READ if historical else frozenset())
            actor = authorize(db, request, project_id, workbench_id=workbench_id, required=required, exact=preliminary,
                              lock=True, mutation=True, lock_organization_exclusive=True)
            fresh_session(db, request, actor)
            authorize_origins(db, request, actor, (set(independent) | historical) - {project_id})
            require_admission(db, (org, project_id))
            require(_scope(db, request, actor, project_id, command.token.confirmation_id) == (independent, historical),
                    "nccq_proposal_dependencies_changed")
            for declaration in declarations.values():
                require(declare(db, *declaration.scope) == declaration, "nccq_proposal_dependencies_changed")
                lock_inputs(db, declaration, draft_ids=())
            snapshots = {key: read_authority(db, state) for key, state in declarations.items()}
            before = {key: _protected_state(db, snapshots[key], state, integrated=True) for key, state in declarations.items()}
            target = snapshots.pop(project_id)
            catalog = supplier_catalog(db, org, lock=True)
            references = _references(db, (org, project_id), command.token.confirmation_id, projects)
            _lock_references(db, references)
            require(references == _references(db, (org, project_id), command.token.confirmation_id, projects),
                    "nccq_proposal_dependencies_changed")
            authority = prepare_authority(db, actor, target, snapshots, catalog, storage, locked=True)
            require(authority.token == command.token, "nccq_proposal_token_changed")
            ledger = ProposalLedger(db, audit_only=document_handoff)
            if b07:
                from ..b07_models import ReferenceItem, ReferenceSet
                require(document_handoff and {"knowledge:update", "rt_c:confirm_actual"} <= required)
                ledger.allowed_inserts = {AuditEvent, ReferenceItem, ReferenceSet}
            yield ProposalOwner(db, actor, authority, ledger)
            ledger.prove_rows()
            audits = [written for written, row in ledger.flushed if isinstance(written.row, AuditEvent)]
            require(len(audits) == 1 or (document_handoff and not audits), "nccq_proposal_unregistered_audit")
            if audits:
                audit = audits[0].row
                before[project_id][AuditEvent, (audit.id,)] = next(row for write, row in ledger.flushed if write.row is audit)
            fresh_session(db, request, actor)
            require(authorize(db, request, project_id, workbench_id=workbench_id, required=required,
                              exact=actor, mutation=True) == actor)
            authorize_origins(db, request, actor, (set(independent) | historical) - {project_id})
            require(_scope(db, request, actor, project_id, command.token.confirmation_id) == (independent, historical))
            if document_handoff:
                require(all(declare(db, org, key) == state for key, state in declarations.items()),
                        "nccq_proposal_dependencies_changed")
            final = {key: read_authority(db, state) for key, state in declarations.items()}
            require(all(_protected_state(db, final[key], state, integrated=True) == before[key]
                        for key, state in declarations.items()), "nccq_proposal_protected_rows_changed")
            target_after = final.pop(project_id)
            latest = prepare_authority(db, actor, target_after, final, supplier_catalog(db, org), storage, locked=True)
            fields = set(type(command.token).model_fields)
            if not document_handoff:
                fields.remove("proposal_revision")
            require(latest.token.model_dump(include=fields) == authority.token.model_dump(include=fields), "nccq_proposal_basis_changed")
            ledger.ready = True
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"55P03", "57014", "23505", "40001"}:
            unavailable("nccq_proposal_write_conflict")
        raise
