"""Same-transaction historical reuse sidecar for the existing Price Work owner."""

from types import SimpleNamespace
from uuid import UUID

from sqlalchemy import select

from app.modules.document_workspace.models import DocumentRevisionCurrentHead
from app.modules.excel_import.models import AssetIdentityDecision, RawAssetObservation
from app.modules.project_master_data.application.asset_review_authority import canonical_digest, resolve_authority
from app.modules.project_master_data.application.nccq_history_authority import (
    admitted, identity_for_line, observation_for_line, require, scoped_one, source_line,
)
from app.modules.project_master_data.application.nccq_history_commands import _history_receipt, _owned_result, _registry, _require_still_actual
from app.modules.project_master_data.application.nccq_history_transactions import (
    HISTORY_READ, PROJECT_EDIT, _criteria, _lock_references, _result_rows, fresh_session,
)
from app.modules.project_master_data.application.supplier_group_authority import authorize_origins, require_admission, scoped_rows, supplier_catalog
from app.modules.project_master_data.models import AssetVariant, CanonicalAsset, Customer, KnowledgeVersion, TechnicalSpecificationVersion
from app.modules.project_master_data.nccq_history_models import (
    NccqAdmission, NccqHistoricalResult, NccqHistoricalVersion, NccqReuseHandoff, NccqReuseHandoffItem,
)
from app.modules.project_master_data.nccq_history_schemas import PriceWorkHandoff
from app.modules.project_master_data.supplier_quote_models import SupplierQuoteFact


def _historical_version(db, organization_id, item):
    row = db.get(NccqHistoricalVersion, (organization_id, item.origin_project_id, item.version_id), populate_existing=True)
    require(row is not None and row.supplier_id == item.supplier_id, "nccq_history_selection_unavailable")
    return row


def _source_model(db, target, choice, locked_projects):
    org = target.organization_id
    origin = locked_projects[choice.result_origin_project_id]
    admission, terms = admitted(db, origin, kind="HISTORY_V1")
    snapshot = resolve_authority(db, org_id=org, project_id=origin.id, locked=True)
    return SimpleNamespace(db=db, scope=(org, origin.id), project=origin, terms=terms, snapshot=snapshot,
                           admission_id=admission.id)


class HandoffOwner:
    def __init__(self, session_factory, command, storage):
        self.session_factory = session_factory
        self.command = PriceWorkHandoff.model_validate(command)
        self.storage = storage
        self.origins = frozenset(line.result_origin_project_id for line in self.command.lines if line.result_origin_project_id) | {
            selection.origin_project_id for line in self.command.lines for selection in line.selections
        }
        needs_history = self.origins or any(line.outcome == "NEW" and line.observation_id for line in self.command.lines)
        self.permissions = PROJECT_EDIT | (HISTORY_READ if needs_history else frozenset())
        self.request_sha256 = canonical_digest(self.command.model_dump(mode="json"))
        self.bindings = None

    def hold(self, db, request, actor, snapshot, historical):
        fresh_session(db, request, actor)
        authorize_origins(db, request, actor, self.origins)
        require_admission(db, (actor.organization_id, snapshot.project.id))
        admitted(db, snapshot.project, kind="TARGET_B2")
        supplier_catalog(db, actor.organization_id, lock=True)
        rows = self._declarations(db, snapshot)
        _lock_references(db, rows)
        require(rows == self._declarations(db, snapshot), "nccq_handoff_scope_changed")

    def _declarations(self, db, snapshot):
        rows = {}
        org, target = snapshot.project.organization_id, snapshot.project.id
        rows[Customer] = [_criteria(organization_id=org, id=snapshot.project.customer_id)]
        for choice in self.command.lines:
            if choice.observation_id is not None:
                rows.setdefault(RawAssetObservation, []).append(_criteria(organization_id=org, project_id=target, id=choice.observation_id))
                decision = scoped_one(db, AssetIdentityDecision, organization_id=org, project_id=target, id=choice.identity_decision_id)
                require(decision is not None)
                canonical_id = decision.chosen_canonical_asset_id
                if decision.chosen_asset_variant_id:
                    variant = db.get(AssetVariant, decision.chosen_asset_variant_id, populate_existing=True)
                    require(variant is not None)
                    rows.setdefault(AssetVariant, []).append(_criteria(id=variant.id))
                    canonical_id = variant.canonical_asset_id
                require(canonical_id is not None)
                rows.setdefault(CanonicalAsset, []).append(_criteria(id=canonical_id))
                if choice.technical_spec_version_id is not None:
                    rows.setdefault(TechnicalSpecificationVersion, []).append(_criteria(id=choice.technical_spec_version_id))
            if choice.outcome != "MATCH":
                continue
            result = db.get(NccqHistoricalResult, (org, choice.result_origin_project_id, choice.result_id), populate_existing=True)
            require(result is not None)
            for model, declared in _result_rows(db, org, result.project_id, result).items():
                rows.setdefault(model, []).extend(declared)
            for item in choice.selections:
                version = _historical_version(db, org, item)
                quote = scoped_one(db, SupplierQuoteFact, organization_id=org, project_id=item.origin_project_id, id=version.quote_revision_id)
                require(quote is not None)
                rows.setdefault(DocumentRevisionCurrentHead, []).append(_criteria(organization_id=org, project_id=item.origin_project_id,
                                                                                 document_id=quote.quote_id))
        return rows

    def _resolve(self, db, snapshot, projects):
        require({line.line_id for line in self.command.lines} == {line.id for line in snapshot.lines}, "nccq_handoff_line_set_changed")
        admission, _ = admitted(db, snapshot.project, kind="TARGET_B2")
        material = {}
        for choice in self.command.lines:
            line, _, _, _ = source_line(snapshot, choice.line_id)
            identity = (identity_for_line(db, snapshot, line.id, choice.observation_id, choice.identity_decision_id, choice.technical_spec_version_id)
                        if choice.observation_id is not None else None)
            if choice.outcome == "NEW":
                if identity is None:
                    require(observation_for_line(db, snapshot, line.id)[2] is None, "nccq_new_classification_needs_review")
                else:
                    version = NccqHistoricalVersion
                    found = db.scalar(select(version.id).join(KnowledgeVersion, KnowledgeVersion.id == version.knowledge_version_id)
                        .join(NccqAdmission, (NccqAdmission.organization_id == version.organization_id) &
                              (NccqAdmission.project_id == version.project_id)).where(
                            version.organization_id == snapshot.project.organization_id, version.identity_sha256 == identity.identity_sha256,
                            version.spec_sha256 == identity.spec_sha256, version.terms_sha256 == admission.terms_sha256,
                            KnowledgeVersion.knowledge_type == "historical_supplier_price", KnowledgeVersion.status == "active",
                            NccqAdmission.kind == "HISTORY_V1").limit(1))
                    require(found is None, "nccq_new_classification_needs_review")
            fixed = dict(version=1, outcome=choice.outcome, note=choice.review_note, terms_sha256=admission.terms_sha256)
            selection_rows = []
            if choice.outcome == "MATCH":
                historical = _source_model(db, snapshot.project, choice, projects)
                source = _owned_result(historical, choice.result_id, self.storage)
                require(identity is not None and (source.identity_sha256, source.spec_sha256) == (identity.identity_sha256, identity.spec_sha256))
                for selected in choice.selections:
                    version = _historical_version(db, snapshot.project.organization_id, selected)
                    require(version.project_id == source.project_id and version.result_id == source.id
                            and version.identity_sha256 == identity.identity_sha256 and version.spec_sha256 == identity.spec_sha256
                            and version.terms_sha256 == admission.terms_sha256 and version.currency_id == line.appraised_currency_id)
                    registry = _registry(db, version, source)
                    latest = _history_receipt(db, version)
                    require(registry.status == "active" and latest.operation == "activate" and latest.id == selected.activation_receipt_id)
                    _require_still_actual(historical, version, source)
                    from decimal import Decimal

                    unit = snapshot.references[("Unit", line.unit_id)]
                    require(Decimal(version.material_binding["quantity"]) == line.quantity and version.material_binding["unit"] == unit.code)
                    selection_rows.append((selected, version.material_sha256))
            material[line.id] = (choice, identity, fixed, tuple(selection_rows))
        return material

    def build(self, owner, confirmation_id, receipt_id, now):
        self.bindings = self._resolve(owner.db, owner.snapshot, owner.history_projects)
        scope = dict(organization_id=owner.actor.organization_id, project_id=owner.snapshot.project.id, confirmation_id=confirmation_id)
        handoffs, items = [], []
        for line_id, (choice, identity, binding, references) in sorted(self.bindings.items()):
            base = dict(**scope, line_id=line_id)
            blank = canonical_digest([1, str(line_id), choice.outcome])
            identity_digest = identity.identity_sha256 if identity else blank
            spec_digest = identity.spec_sha256 if identity else blank
            bound_lookup = dict(binding, line_id=str(line_id), observation_id=str(identity.observation_id) if identity else None,
                identity_decision_id=str(identity.decision_id) if identity else None, identity_sha256=identity_digest,
                spec_sha256=spec_digest, result_id=str(choice.result_id) if choice.result_id else None,
                result_origin_project_id=str(choice.result_origin_project_id) if choice.result_origin_project_id else None,
                selections=[dict(selection=selection.model_dump(mode="json"), material_sha256=digest) for selection, digest in references])
            handoffs.append(NccqReuseHandoff(**base, lookup_state=choice.outcome, observation_id=choice.observation_id,
                identity_decision_id=choice.identity_decision_id, canonical_asset_id=identity.canonical_id if identity else None,
                variant_id=identity.variant_id if identity else None, technical_spec_version_id=choice.technical_spec_version_id,
                historical_origin_project_id=choice.result_origin_project_id, historical_result_id=choice.result_id,
                identity_sha256=identity_digest, spec_sha256=spec_digest,
                terms_sha256=binding["terms_sha256"], lookup_binding=bound_lookup, handoff_request_sha256=self.request_sha256,
                handoff_sha256=canonical_digest(bound_lookup), price_work_receipt_id=receipt_id, created_at=now))
            items.extend(NccqReuseHandoffItem(**base, supplier_id=selection.supplier_id, origin_project_id=selection.origin_project_id,
                reuse_version_id=selection.version_id, activation_receipt_id=selection.activation_receipt_id,
                material_sha256=digest, terms_sha256=binding["terms_sha256"]) for selection, digest in references)
        return handoffs, items

    def check_replay(self, owner, result):
        scope = owner.actor.organization_id, owner.snapshot.project.id
        handoffs = owner.db.scalars(scoped_rows(NccqReuseHandoff, scope).where(
            NccqReuseHandoff.confirmation_id == UUID(result["result_id"]))).all()
        require({row.line_id for row in handoffs} == {line.line_id for line in self.command.lines}
                and all(row.handoff_request_sha256 == self.request_sha256 and row.price_work_receipt_id == UUID(result["receipt_id"])
                        for row in handoffs), "nccq_handoff_replay_conflict")

    def finish(self, db, request, actor, snapshot, projects):
        fresh_session(db, request, actor)
        authorize_origins(db, request, actor, self.origins)
        if self.bindings is not None:
            require(self.bindings == self._resolve(db, snapshot, projects), "nccq_handoff_source_changed")


def confirm_price_work_with_reuse(session_factory, request, project_id, price_work, handoff, storage):
    from app.modules.project_master_data.application.price_work_commands import _confirm_price_work

    return _confirm_price_work(request, project_id, price_work, handoff=HandoffOwner(session_factory, handoff, storage))
