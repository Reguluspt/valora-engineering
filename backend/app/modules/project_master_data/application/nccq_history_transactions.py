"""Ordinary-role historical NCCQ owner with declared locks and an append ledger."""

from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.db.mixins import utc_now
from app.modules.document_workspace.models import DocumentRevisionCurrentHead
from app.modules.excel_import.models import DossierBundle, DossierExtractedRow, DossierRowAlignment, DossierSourceFile, RawAssetObservation
from app.modules.project_master_data.application.asset_review_authority import resolve_authority
from app.modules.project_master_data.application.case_cutover_authority import CutoverIdentity, authorize, read_session
from app.modules.project_master_data.application.nccq_history_authority import admitted, require, scoped_one
from app.modules.project_master_data.application.price_work_authority import unavailable
from app.modules.project_master_data.application.price_work_transactions import _PriceWorkLedger, _values
from app.modules.project_master_data.application.supplier_group_authority import authorize_origins, supplier_catalog
from app.modules.project_master_data.models import (
    AssetVariant, AuditEvent, CanonicalAsset, Currency, Customer, KnowledgeLineage, KnowledgeVersion, Project,
    TechnicalSpecificationVersion,
)
from app.modules.project_master_data.nccq_history_models import NccqHistoricalResult, NccqHistoricalVersion, NccqHistoryReceipt
from app.modules.project_master_data.nccq_history_schemas import (
    AcceptHistoryResult, ChangeHistoryVersion, ComparisonTerms, ProposeHistoryVersion,
)
from app.modules.project_master_data.supplier_quote_models import SupplierQuoteFact


PROJECT_EDIT = frozenset({"project:read", "project:update", "workbench:edit"})
PROJECT_READ = frozenset({"project:read"})
HISTORY_READ = frozenset({"project:read", "knowledge:read"})
HISTORY_APPROVE = PROJECT_EDIT | {"knowledge:approve"}
HISTORY_UPDATE = PROJECT_EDIT | {"knowledge:update"}
_HISTORY_INSERTS = {
    "capture_observation": {RawAssetObservation, NccqHistoryReceipt, AuditEvent},
    "accept_result": {NccqHistoricalResult, NccqHistoryReceipt, AuditEvent},
    "propose_version": {NccqHistoricalVersion, KnowledgeVersion, KnowledgeLineage, NccqHistoryReceipt, AuditEvent},
}
_LIFECYCLE_INSERTS = {KnowledgeLineage, NccqHistoryReceipt, AuditEvent}


class HistoryLedger(_PriceWorkLedger):
    """Apply the registered ORM write rule to history's independent operation set."""

    def insert(self, row, *, add=True):
        require(type(row) in _HISTORY_INSERTS.get(self.operation, _LIFECYCLE_INSERTS), "nccq_history_unregistered_write")
        if add:
            self.db.add(row)
        self._remember(row, "insert", {})

    def update(self, row, initial):
        require(self.operation in {"activate", "withdraw"} and type(row) is KnowledgeVersion
                and row.knowledge_type == "historical_supplier_price", "nccq_history_unregistered_write")
        changed = {key for key, value in _values(row).items() if value != initial[key]}
        require(changed == {"status"}, "nccq_history_unregistered_write")
        self._remember(row, "update", initial)


def fresh_session(db, request, identity):
    session = read_session(db, request, exact=identity)
    now = utc_now()
    bounds = (session.access_expires_at, session.idle_expires_at, session.absolute_expires_at)
    if session.revoked_at is not None or any(now >= deadline for deadline in bounds):
        unavailable("nccq_auth_expired", 401)
    return session


def lock_projects(db, organization_id, project_ids):
    ordered = sorted(set(project_ids))
    rows = db.scalars(select(Project).where(Project.organization_id == organization_id, Project.id.in_(ordered))
                      .order_by(Project.id).with_for_update(of=Project, nowait=True)
                      .execution_options(populate_existing=True)).all()
    if [row.id for row in rows] != ordered:
        unavailable("nccq_project_unavailable", 404)
    return {row.id: row for row in rows}


def _lock_references(db, rows):
    for model, references in sorted(rows.items(), key=lambda item: item[0].__tablename__):
        for key in sorted(set(references)):
            query = select(model).filter_by(**dict(key)).with_for_update(of=model, read=True, nowait=True)
            require(db.scalar(query.execution_options(populate_existing=True)) is not None)


def _criteria(**criteria):
    return tuple(sorted(criteria.items()))


def _result_rows(db, org, project, result):
    org_scope = {"organization_id": org}
    excel = scoped_one(db, DossierExtractedRow, **org_scope, dossier_bundle_id=result.bundle_id, id=result.excel_row_id)
    require(excel is not None)
    definitions = {
        Customer: [], CanonicalAsset: [_criteria(id=result.canonical_asset_id)],
        Currency: [_criteria(id=result.currency_id)],
        RawAssetObservation: [_criteria(**org_scope, project_id=project, id=result.observation_id)],
        DossierBundle: [_criteria(**org_scope, project_id=project, id=result.bundle_id)],
        DossierRowAlignment: [_criteria(**org_scope, dossier_bundle_id=result.bundle_id, id=result.alignment_id)],
        DossierSourceFile: [_criteria(**org_scope, dossier_bundle_id=result.bundle_id, id=source)
                            for source in (excel.source_file_id, result.report_source_id)],
    }
    if result.variant_id:
        definitions[AssetVariant] = [_criteria(id=result.variant_id)]
    if result.technical_spec_version_id:
        definitions[TechnicalSpecificationVersion] = [_criteria(id=result.technical_spec_version_id)]
    return definitions


def _historical_origins(project_id, command):
    if isinstance(command, ProposeHistoryVersion):
        additional = command.expected_predecessor_origin_id
    elif isinstance(command, ChangeHistoryVersion):
        additional = command.superseded_origin_id
    else:
        additional = None
    return tuple(sorted({project_id, additional} - {None}))


def _locks_for_command(db, project, command):
    org, project_id = project.organization_id, project.id
    rows = {Customer: [_criteria(organization_id=org, id=project.customer_id)]}
    if isinstance(command, AcceptHistoryResult):
        rows[Currency] = [_criteria(id=command.currency_id)]
        rows[RawAssetObservation] = [_criteria(organization_id=org, project_id=project_id, id=command.observation_id)]
        rows[DossierBundle] = [_criteria(organization_id=org, project_id=project_id, id=command.bundle_id)]
        source_scope = {"organization_id": org, "dossier_bundle_id": command.bundle_id}
        rows[DossierRowAlignment] = [_criteria(**source_scope, id=command.alignment_id)]
        sources = db.scalars(select(DossierSourceFile.id).filter_by(**source_scope)).all()
        require(len(sources) <= 32)
        rows[DossierSourceFile] = [_criteria(**source_scope, id=source_id) for source_id in sources]
        from app.modules.excel_import.models import AssetIdentityDecision

        decision = scoped_one(db, AssetIdentityDecision, organization_id=org, project_id=project_id, id=command.identity_decision_id)
        require(decision is not None)
        if decision.chosen_canonical_asset_id:
            rows[CanonicalAsset] = [_criteria(id=decision.chosen_canonical_asset_id)]
        if decision.chosen_asset_variant_id:
            variant = db.get(AssetVariant, decision.chosen_asset_variant_id, populate_existing=True)
            require(variant is not None)
            rows[AssetVariant] = [_criteria(id=variant.id)]
            rows[CanonicalAsset] = [_criteria(id=variant.canonical_asset_id)]
        if command.technical_spec_version_id:
            rows[TechnicalSpecificationVersion] = [_criteria(id=command.technical_spec_version_id)]
    elif isinstance(command, (ProposeHistoryVersion, ChangeHistoryVersion)):
        version = None
        if isinstance(command, ChangeHistoryVersion):
            version = db.get(NccqHistoricalVersion, (org, project_id, command.version_id), populate_existing=True)
            require(version is not None)
        result_id = version.result_id if version else command.result_id
        result = db.get(NccqHistoricalResult, (org, project_id, result_id), populate_existing=True)
        require(result is not None)
        for model, references in _result_rows(db, org, project_id, result).items():
            rows.setdefault(model, []).extend(references)
        revision_id = version.quote_revision_id if version else command.quote_revision_id
        revision = scoped_one(db, SupplierQuoteFact, organization_id=org, project_id=project_id, id=revision_id)
        require(revision is not None)
        rows[DocumentRevisionCurrentHead] = [_criteria(organization_id=org, project_id=project_id, document_id=revision.quote_id)]
    return rows


@dataclass(frozen=True)
class HistoryOwner:
    db: object
    actor: CutoverIdentity
    project: Project
    terms: ComparisonTerms
    admission_id: UUID
    snapshot: object
    ledger: HistoryLedger

    @property
    def scope(self):
        return self.actor.organization_id, self.project.id


@contextmanager
def history_owner(session_factory, request, project_id: UUID, command, *, kind="HISTORY_V1"):
    """Only the synthetic adapter supplies the guarded ordinary-role session factory."""
    try:
        with session_factory() as db, db.begin():
            connection = db.connection()
            require(db.get_bind().dialect.name == "postgresql" and connection.get_isolation_level() == "READ COMMITTED",
                    "nccq_postgresql_required")
            connection.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
            connection.exec_driver_sql("SET LOCAL statement_timeout = '20s'")
            session = read_session(db, request)
            org = session.organization_id
            require(kind == "HISTORY_V1" or (kind == "TARGET_B2" and command.operation == "capture_observation"),
                    "nccq_history_scope_invalid")
            project_ids = _historical_origins(project_id, command)
            required = HISTORY_APPROVE if isinstance(command, (AcceptHistoryResult, ChangeHistoryVersion)) else (
                HISTORY_UPDATE if isinstance(command, ProposeHistoryVersion) else PROJECT_EDIT
            )
            preliminary = authorize(db, request, project_id, workbench_id=command.workbench_session_id, required=required,
                                    exact=session, mutation=True)
            authorize_origins(db, request, preliminary, set(project_ids) - {project_id})
            projects = lock_projects(db, org, project_ids)
            project = projects[project_id]
            actor = authorize(db, request, project_id, workbench_id=command.workbench_session_id, required=required,
                              exact=preliminary, lock=True, mutation=True, lock_organization_exclusive=True)
            authorize_origins(db, request, actor, set(projects) - {project_id})
            fresh_session(db, request, actor)
            admissions = {key: admitted(db, record, kind=kind) for key, record in projects.items()}
            admission, terms = admissions[project_id]
            catalog = supplier_catalog(db, org, lock=True)
            declarations = _locks_for_command(db, project, command)
            _lock_references(db, declarations)
            require(_locks_for_command(db, project, command) == declarations, "nccq_history_dependencies_changed")
            snapshots = {key: resolve_authority(db, org_id=org, project_id=key, locked=True) for key in projects}
            snapshot = snapshots[project_id]
            ledger = HistoryLedger(db, command.operation)
            yield HistoryOwner(db, actor, project, terms, admission.id, snapshot, ledger)
            ledger.prove_rows()
            fresh_session(db, request, actor)
            require(authorize(db, request, project_id, workbench_id=command.workbench_session_id,
                              required=required, exact=actor, mutation=True) == actor, "nccq_history_authority_changed")
            authorize_origins(db, request, actor, set(projects) - {project_id})
            require(all(admitted(db, record, kind=kind)[0].id == admissions[key][0].id
                        for key, record in projects.items()))
            require(all(resolve_authority(db, org_id=org, project_id=key, locked=True).facts == before.facts
                        for key, before in snapshots.items()), "nccq_history_protected_rows_changed")
            require(supplier_catalog(db, org).invocation_sha256 == catalog.invocation_sha256 and admission.id is not None)
            ledger.ready = True
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) in {"55P03", "57014", "23505", "40001"}:
            unavailable("nccq_history_write_conflict")
        raise
