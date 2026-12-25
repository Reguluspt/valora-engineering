"""Server projections and exact cell-currentness for NCCQ proposals."""

from dataclasses import dataclass, replace
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

from app.modules.project_master_data.application.asset_review_authority import canonical_digest, resolve_authority
from fastapi import HTTPException

from app.modules.project_master_data.application.nccq_history_authority import admitted, identity_for_line, observation_for_line, require
from app.modules.project_master_data.application.nccq_history_commands import _history_receipt, _owned_result, _registry, _require_still_actual
from app.modules.project_master_data.application.supplier_group_authority import group_readiness, group_state, price_proof, scoped_rows
from app.modules.project_master_data.nccq_history_models import NccqHistoricalVersion, NccqReuseHandoff, NccqReuseHandoffItem
from app.modules.project_master_data.nccq_proposal_models import NccqProposalCell, NccqProposalRevision
from app.modules.project_master_data.nccq_proposal_schemas import ProposalToken, RevisionKey, automatic_amounts


@dataclass(frozen=True)
class ProposalPosition:
    group_id: UUID
    line_id: UUID
    slot_id: UUID
    supplier_id: UUID
    material_sha256: str
    price_sha256: str
    terms_sha256: str
    value: Decimal
    history_amount: Decimal | None
    historical_p: Decimal | None
    history_material_sha256: str | None
    history_handoff: bool
    history_reference: dict | None
    identity_current: bool
    reuse_history: bool
    ready_to_fill: bool

    @property
    def key(self):
        return self.group_id, self.line_id, self.slot_id


@dataclass(frozen=True)
class ProposalValue:
    state: str = "EMPTY"
    amount: Decimal | None = None
    material_sha256: str | None = None
    price_sha256: str | None = None
    terms_sha256: str | None = None
    history_supplier_id: UUID | None = None
    provenance: dict | None = None

    def saved(self, position):
        return replace(self, material_sha256=position.material_sha256,
                       price_sha256=position.price_sha256, terms_sha256=position.terms_sha256)

    @property
    def binding(self):
        return [self.state, format(self.amount, "f") if self.amount is not None else None, self.material_sha256,
                self.price_sha256, self.terms_sha256, str(self.history_supplier_id) if self.history_supplier_id else None,
                self.provenance or {"version": 1}]


@dataclass(frozen=True)
class ProposalAuthority:
    price: object
    groups: object
    token: ProposalToken
    head: NccqProposalRevision | None
    cells: dict
    values: dict
    handoffs: dict
    stored: dict


def cell_sha256(key, value):
    return canonical_digest([1, list(map(str, key)), value.binding])


def snapshot_sha256(values):
    return canonical_digest([[list(map(str, key)), value.binding] for key, value in sorted(values.items())])


def cell_value(row):
    return ProposalValue(row.state, row.amount_vnd, row.material_sha256, row.price_sha256,
                         row.terms_sha256, row.history_supplier_id, row.provenance)


def live_value(position, stored):
    same_material = (stored.material_sha256, stored.terms_sha256) == (position.material_sha256, position.terms_sha256)
    if not same_material or stored.state == "EMPTY":
        return ProposalValue().saved(position)
    if stored.state in {"AUTO", "HISTORY"} and stored.price_sha256 != position.price_sha256:
        return replace(stored, amount=None, state="STALE")
    if stored.state == "HISTORY" and (not position.reuse_history
                                      or (stored.provenance or {}).get("history_material_sha256") != position.history_material_sha256
                                      or stored.amount != position.history_amount):
        return replace(stored, amount=None, state="STALE")
    return stored


def load_handoffs(db, scope, confirmation_id):
    parents = db.scalars(scoped_rows(NccqReuseHandoff, scope).where(NccqReuseHandoff.confirmation_id == confirmation_id)).all()
    selections = db.scalars(scoped_rows(NccqReuseHandoffItem, scope).where(NccqReuseHandoffItem.confirmation_id == confirmation_id)).all()
    return {row.line_id: row for row in parents}, {(row.line_id, row.supplier_id): row for row in selections}


def declared_history_origins(parents, items):
    return {p.historical_origin_project_id for p in parents.values() if p.historical_origin_project_id} | {
        i.origin_project_id for i in items.values()
    }


def current_history(db, snapshot, attached, handoff, terms, storage, *, locked):
    if attached is None:
        return None, None, None
    source_project = attached.origin_project_id
    org = snapshot.project.organization_id
    try:
        origin = resolve_authority(db, org_id=org, project_id=source_project, locked=locked)
        admission, origin_terms = admitted(db, origin.project, kind="HISTORY_V1")
        source = SimpleNamespace(db=db, scope=(org, source_project), snapshot=origin, terms=origin_terms, admission_id=admission.id)
        row = db.get(NccqHistoricalVersion, (org, source_project, attached.reuse_version_id), populate_existing=True)
        require(row is not None and row.supplier_id == attached.supplier_id and row.result_id == handoff.historical_result_id
                and row.project_id == handoff.historical_origin_project_id and row.material_sha256 == attached.material_sha256
                and row.terms_sha256 == attached.terms_sha256 == canonical_digest(terms.model_dump(mode="json")))
        result = _owned_result(source, row.result_id, storage)
        registry = _registry(db, row, result)
        latest = _history_receipt(db, row)
        require(registry.status == "active" and latest.operation == "activate" and latest.id == attached.activation_receipt_id)
        _require_still_actual(source, row, result)
        return row.actual_unit_price, result.accepted_p, row.material_sha256
    except HTTPException:
        return None, None, None


def current_identity(db, snapshot, handoff):
    try:
        if handoff.lookup_state == "NEW" and handoff.observation_id is None:
            return observation_for_line(db, snapshot, handoff.line_id)[2] is None
        if handoff.lookup_state not in {"NEW", "MATCH"} or handoff.observation_id is None:
            return False
        identity = identity_for_line(db, snapshot, handoff.line_id, handoff.observation_id,
                                     handoff.identity_decision_id, handoff.technical_spec_version_id)
    except HTTPException:
        return False
    return (identity.canonical_id, identity.variant_id, identity.identity_sha256, identity.spec_sha256) == (
        handoff.canonical_asset_id, handoff.variant_id, handoff.identity_sha256, handoff.spec_sha256)


def quote_material_sha256(group_id, slot_id, issuer, line_sha256, currency_id, handoff, terms_sha256):
    return canonical_digest([1, str(group_id), str(slot_id), str(issuer.supplier_id), issuer.digest,
                             line_sha256, str(currency_id), handoff.spec_sha256, handoff.identity_sha256, terms_sha256])


def prepare_authority(db, actor, snapshot, independent_origins, catalog, storage, *, locked=False):
    scope = snapshot.project.organization_id, snapshot.project.id
    admission, terms = admitted(db, snapshot.project, kind="TARGET_B2")
    price = price_proof(db, snapshot, independent_origins)
    groups = group_state(db, scope)
    require(group_readiness(price, catalog, groups) == "READY", "nccq_group_currentness_required")
    handoffs, selections = load_handoffs(db, scope, price.confirmation.id)
    require(set(handoffs) == {line.id for line in snapshot.lines}, "nccq_price_work_handoff_required")
    lines = {line.id: line for line in snapshot.lines}
    upper = db.scalars(scoped_rows(NccqProposalRevision, scope).order_by(NccqProposalRevision.revision_no.desc()).limit(1)).one_or_none()
    if upper:
        prior_rows = db.scalars(scoped_rows(NccqProposalCell, scope).where(NccqProposalCell.revision_id == upper.id)).all()
        before = {(row.group_id, row.line_id, row.slot_id): cell_value(row) for row in prior_rows}
        require(len(before) == len(prior_rows) and snapshot_sha256(before) == upper.snapshot_sha256)
    else:
        before = {}
    positions = {}
    for group in groups.groups:
        for line_id, _ in group.lines:
            line = lines[line_id]
            handoff = handoffs[line_id]
            require(handoff.terms_sha256 == admission.terms_sha256 and handoff.price_work_receipt_id == price.confirmation.receipt_id
                    and canonical_digest(handoff.lookup_binding) == handoff.handoff_sha256)
            require((handoff.lookup_binding.get("line_id"), handoff.lookup_binding.get("outcome"), handoff.lookup_binding.get("identity_sha256"),
                     handoff.lookup_binding.get("spec_sha256"), handoff.lookup_binding.get("terms_sha256")) ==
                    (str(line_id), handoff.lookup_state, handoff.identity_sha256, handoff.spec_sha256, handoff.terms_sha256))
            currency = snapshot.references.get(("Currency", line.appraised_currency_id))
            identity_current = (currency is not None and currency.code == terms.currency == "VND" and currency.status == "active"
                                and bool(line.description and line.description.strip()) and current_identity(db, snapshot, handoff))
            for slot in group.slots:
                issuer = catalog.issuers[slot.issuer.supplier_id]
                attached = selections.get((line_id, issuer.supplier_id))
                actual, historical_p, history_material = (current_history(db, snapshot, attached, handoff, terms, storage, locked=locked)
                                                          if identity_current else (None, None, None))
                history_reference = dict(origin_project_id=str(attached.origin_project_id),
                    version_id=str(attached.reuse_version_id), activation_receipt_id=str(attached.activation_receipt_id),
                    result_id=str(handoff.historical_result_id), material_sha256=history_material) if actual is not None else None
                material = quote_material_sha256(group.id, slot.id, issuer, price.line_digests[line_id],
                                                 line.appraised_currency_id, handoff, admission.terms_sha256)
                price_dependency = canonical_digest([1, str(price.confirmation.id), format(line.appraised_unit_price, "f"),
                                                     history_material, format(historical_p, "f") if historical_p is not None else None,
                                                     handoff.lookup_state, identity_current])
                key = (group.id, line_id, slot.id)
                reuse = (actual is not None and historical_p == line.appraised_unit_price and actual == actual.to_integral_value())
                automatic = automatic_amounts(line.appraised_unit_price) is not None and (
                    handoff.lookup_state == "NEW" or (actual is not None and historical_p != line.appraised_unit_price))
                positions[key] = ProposalPosition(*key, issuer.supplier_id, material, price_dependency,
                    admission.terms_sha256, line.appraised_unit_price, actual, historical_p, history_material, attached is not None,
                    history_reference, identity_current, reuse, identity_current and (reuse or automatic))
    values = {key: live_value(position, before.get(key, ProposalValue())) for key, position in positions.items()}
    token = ProposalToken(auth_incarnation_sha256=actor.auth_incarnation_sha256,
        session_id=actor.workbench_session_id, session_row_version=actor.workbench_row_version, epoch=1, policy_row_version=2,
        project_row_version=snapshot.project.row_version, seal_id=snapshot.seal.id, confirmation_id=price.confirmation.id,
        group_revision=RevisionKey(id=groups.head.id, number=groups.head.revision_no),
        proposal_revision=RevisionKey(id=upper.id if upper else None, number=upper.revision_no if upper else 0),
        supplier_sha256=catalog.invocation_sha256,
        material_sha256=canonical_digest([[list(map(str, key)), cell.material_sha256, cell.price_sha256, cell.ready_to_fill]
                                           for key, cell in sorted(positions.items())]),
        handoff_sha256=canonical_digest([[str(key), row.handoff_sha256] for key, row in sorted(handoffs.items())]))
    return ProposalAuthority(price, groups, token, upper, positions, values, handoffs, before)


def projection(authority):
    snapshot = authority.price.snapshot
    source_order = {row.id: row.source_row_number for row in snapshot.rows}
    lines = {line.id: line for line in sorted(snapshot.lines, key=lambda line: (source_order[line.source_staging_row_id], line.id))}
    groups = []
    for group in authority.groups.groups:
        report = []
        members = {line_id for line_id, _ in group.lines}
        for line_id in (line_id for line_id in lines if line_id in members):
            line = lines[line_id]
            official = dict(id=str(line_id), name=line.asset_name, specification=line.description,
                            unit=line.unit.display_name, quantity=format(line.quantity, "f"),
                            working_price=format(line.appraised_unit_price, "f"))
            cells = []
            for slot in group.slots:
                key = (group.id, line_id, slot.id)
                value = authority.values[key]
                cells.append(dict(slot_id=str(slot.id), supplier_id=str(slot.issuer.supplier_id), state=value.state,
                                  amount_vnd=format(value.amount, "f") if value.amount is not None else None,
                                  sha256=cell_sha256(key, value), fillable=authority.cells[key].ready_to_fill))
            report.append(dict(**official, cells=cells))
        groups.append(dict(id=str(group.id), name=group.name, lines=report,
                           slots=[dict(id=str(slot.id), issuer_id=str(slot.issuer.supplier_id), name=slot.issuer.legal_name) for slot in group.slots]))
    ready = bool(authority.head and authority.head.current_confirmation_id == authority.token.confirmation_id
                 and authority.head.group_revision_id == authority.token.group_revision.id and authority.values
                 and all(value.amount is not None and authority.cells[key].identity_current for key, value in authority.values.items()))
    return dict(token=authority.token.model_dump(mode="json"), groups=groups,
                readiness="PREPARATION_READY" if ready else "HOLD", actual_coverage=0)
