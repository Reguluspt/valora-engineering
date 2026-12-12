"""Scoped A3, Supplier and immutable Group state used by the internal Group/Trio owner."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import timezone
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.project_master_data.application.asset_line_validation_rules import canonical_value, exact_numeric
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import (
    INITIAL_TRANSITION, READ_PERMISSION, authorize, policy_state, read_policy, read_project,
)
from app.modules.project_master_data.application.price_work_authority import (
    IntegratedPriceWork, integrated_request_digest, unavailable,
)
from app.modules.project_master_data.models import AuditEvent, ProjectCasePolicyJournal, ProjectWorkflowStatus
from app.modules.project_master_data.models import Supplier, SupplierStatus
from app.modules.project_master_data.price_work_models import PriceWorkConfirmation, PriceWorkConfirmationLine
from app.modules.project_master_data.supplier_group_models import (
    SupplierGroupAdmission, SupplierGroupCommandReceipt, SupplierGroupMember, SupplierGroupRevision,
    SupplierGroupSlot, SupplierGroupSnapshot,
)
from app.modules.project_master_data.supplier_group_schemas import (
    COHORT, CONTRACT, MAX_LINES, MAX_SUPPLIERS, NAMESPACE, GroupInvocationBinding, GroupOutcome, GroupTrioToken,
    SetPartition,
)


AUDIT_EVENT = "ProjectSupplierGroupCommandCommitted"


def scoped_rows(model, scope):
    return select(model).where(model.organization_id == scope[0], model.project_id == scope[1]).execution_options(
        populate_existing=True
    )


def require_admission(db, scope):
    project = read_project(db, *scope)
    if (project.status != ProjectWorkflowStatus.DRAFT
            or policy_state(read_policy(db, *scope)) != INITIAL_TRANSITION):
        unavailable("supplier_group_cohort_unavailable")
    admission = db.get(SupplierGroupAdmission, (*scope, 1), populate_existing=True)
    journal = db.get(ProjectCasePolicyJournal, (*scope, 1), populate_existing=True)
    if admission is None or admission.cohort_kind != COHORT or journal is None or journal.receipt_id != admission.cutover_receipt_id:
        unavailable("supplier_group_admission_required")
    return admission


def authorize_origins(db, request, actor, origins):
    for project in origins:
        authorize(db, request, project, workbench_id=None, required=READ_PERMISSION, exact=actor)
        read_project(db, actor.organization_id, project)


def _line_semantics(snapshot, line):
    if not exact_numeric(line.quantity, 4, positive=True) or line.unit_id is None:
        unavailable("supplier_group_line_semantics_unavailable")
    refs = (
        ("Unit", line.unit_id, ("code", "unit_type", "status")),
        ("Brand", line.brand_id, ("name", "manufacturer_id", "country_id", "status")),
        ("Manufacturer", line.manufacturer_id, ("legal_name", "country_id", "status")),
    )
    bound = {}
    for kind, key, fields in refs:
        if key is None:
            continue
        record = snapshot.references.get((kind, key))
        if record is None or record.status != "active":
            unavailable("supplier_group_line_semantics_unavailable")
        bound[kind] = [str(key), *(canonical_value(getattr(record, field)) for field in fields)]
    return canonical_digest([str(line.id), line.asset_name, line.description, canonical_value(line.quantity), bound])


@dataclass(frozen=True)
class GroupPriceProof:
    snapshot: object
    confirmation: object
    line_digests: dict[UUID, str]
    origins: tuple[UUID, ...]


def price_proof(db, snapshot, origins):
    if not 1 <= len(snapshot.lines) <= MAX_LINES:
        unavailable("supplier_group_line_bound")
    confirmation = IntegratedPriceWork(db, snapshot, origins).current_confirmation()
    if confirmation is None:
        unavailable("supplier_group_current_price_work_required")
    return GroupPriceProof(snapshot, confirmation, {line.id: _line_semantics(snapshot, line) for line in snapshot.lines},
                           tuple(sorted(origins)))


@dataclass(frozen=True)
class Issuer:
    supplier_id: UUID
    row_version: int
    legal_key: str
    digest: str
    legal_name: str


@dataclass(frozen=True)
class SupplierCatalog:
    issuers: dict[UUID, Issuer]
    invocation_sha256: str


def supplier_catalog(db, organization_id, *, lock=False):
    query = select(Supplier).where(Supplier.organization_id == organization_id).order_by(Supplier.id).limit(MAX_SUPPLIERS + 1)
    if lock:
        query = query.with_for_update(of=Supplier, read=True, nowait=True)
    rows = db.scalars(query.execution_options(populate_existing=True)).all()
    if len(rows) > MAX_SUPPLIERS:
        unavailable("supplier_group_supplier_bound")
    suppliers = {row.id: row for row in rows}
    keys = {row.id: "".join((row.tax_code or "").split()).upper() for row in rows}
    counts = Counter(keys[row.id] for row in rows if row.merged_into_supplier_id is None)
    issuers = {}
    facts = []
    for row in rows:
        visited = set()
        target = row
        while target is not None and target.status == SupplierStatus.MERGED and target.id not in visited:
            visited.add(target.id)
            target = suppliers.get(target.merged_into_supplier_id)
        if (target is None or target.id in visited or target.merged_into_supplier_id is not None
                or target.status not in {SupplierStatus.ACTIVE, SupplierStatus.INACTIVE}):
            unavailable("supplier_group_supplier_merge_integrity")
        key = keys[row.id]
        legal_name = row.legal_name.strip()
        if row.status == SupplierStatus.ACTIVE and key and counts[key] == 1 and legal_name:
            legal_key = canonical_digest(key)
            digest = canonical_digest([str(organization_id), str(row.id), legal_key, legal_name])
            issuers[row.id] = Issuer(row.id, row.row_version, legal_key, digest, legal_name)
        facts.append([str(row.id), row.row_version, row.status, str(row.merged_into_supplier_id), key, legal_name])
    return SupplierCatalog(issuers, canonical_digest(facts))


@dataclass(frozen=True)
class Slot:
    id: UUID
    issuer: Issuer


@dataclass(frozen=True)
class Group:
    id: UUID
    name: str
    lines: tuple[tuple[UUID, str], ...]
    slots: tuple[Slot, ...]


def snapshot_digests(groups):
    return (
        canonical_digest([[str(group.id), group.name, [str(key) for key, _ in group.lines]] for group in groups]),
        canonical_digest([[str(group.id), [(str(key), digest) for key, digest in group.lines],
                           [[str(slot.id), slot.issuer.digest] for slot in group.slots]] for group in groups]),
    )


@dataclass(frozen=True)
class GroupState:
    head: SupplierGroupRevision | None
    groups: tuple[Group, ...]
    retired_groups: frozenset[UUID]
    history: dict[UUID, tuple[GroupInvocationBinding, GroupOutcome]]

    @property
    def revision_identity(self):
        return (self.head.id, self.head.revision_no) if self.head else (None, 0)


def _utc_time(timestamp):
    if timestamp.utcoffset() is None:
        unavailable("supplier_group_receipt_integrity")
    return timestamp.astimezone(timezone.utc).isoformat()


def receipt_outcome(receipt, revision, groups):
    return GroupOutcome(project_id=receipt.project_id, command_id=receipt.command_id, receipt_id=receipt.id,
                        contract_version=CONTRACT, operation=receipt.operation, epoch=1, revision_id=revision.id,
                        revision_no=revision.revision_no, seal_id=revision.seal_id,
                        membership_version=revision.membership_version, set_sha256=revision.set_sha256,
                        price_work_confirmation_id=revision.price_work_confirmation_id,
                        price_work_sha256=revision.price_work_sha256, partition_sha256=revision.partition_sha256,
                        grouping_sha256=revision.grouping_sha256, committed_at=_utc_time(receipt.created_at),
                        snapshot_sha256=canonical_digest([
                            [str(group.id), [(str(slot.id), str(slot.issuer.supplier_id), slot.issuer.row_version,
                                             slot.issuer.legal_key, slot.issuer.legal_name) for slot in group.slots]]
                            for group in groups
                        ]))


def receipt_audit(receipt):
    return {
        "receipt_id": str(receipt.id), "invocation_digest": receipt.request_sha256, "invocation_epoch": 1,
        "auth_incarnation_sha256": receipt.auth_incarnation_sha256,
        "outcome_digest": canonical_digest(receipt.outcome_binding), "contract_version": CONTRACT,
    }


def verify_receipt(receipt, revision, audit, groups):
    try:
        binding = GroupInvocationBinding.model_validate(receipt.invocation_binding)
        outcome = GroupOutcome.model_validate(receipt.outcome_binding)
        expected = receipt_outcome(receipt, revision, groups)
    except (ValueError, TypeError, AttributeError):
        unavailable("supplier_group_receipt_integrity")
    command = binding.command
    if (
        audit is None or receipt.namespace != NAMESPACE or receipt.contract_version != CONTRACT
        or receipt.invocation_epoch != 1 or receipt.outcome_version != 1
        or receipt.operation != command.operation or receipt.command_id != command.command_id
        or receipt.result_revision_id != revision.id or revision.receipt_id != receipt.id
        or receipt.expected_group_revision_no + 1 != revision.revision_no
        or receipt.expected_group_revision_id != revision.predecessor_id
        or (receipt.expected_group_revision_id, receipt.expected_group_revision_no, receipt.session_id,
            receipt.expected_policy_row_version, receipt.expected_project_row_version)
        != (command.expected_group_revision_id, command.expected_group_revision_no, command.workbench_session_id,
            command.expected_policy_row_version, command.expected_project_row_version)
        or receipt.audit_id != audit.id or audit.entity_type != "Project" or audit.event_name != AUDIT_EVENT
        or audit.command_name != command.operation or audit.entity_id != receipt.audit_entity_id
        or receipt.project_id in binding.origin_project_ids
        or (receipt.organization_id, receipt.project_id, receipt.actor_user_id, receipt.session_id, receipt.created_at)
        != (revision.organization_id, revision.project_id, revision.actor_user_id, revision.session_id, revision.created_at)
        or (receipt.organization_id, receipt.project_id, receipt.actor_user_id, receipt.created_at)
        != (audit.organization_id, audit.entity_id, audit.actor_user_id, audit.created_at)
        or binding.model_dump(mode="json") != receipt.invocation_binding
        or outcome != expected or outcome.model_dump(mode="json") != receipt.outcome_binding
        or receipt.request_sha256 != integrated_request_digest(
            (receipt.organization_id, receipt.project_id, receipt.actor_user_id), receipt.invocation_binding)
        or audit.payload != receipt_audit(receipt)
    ):
        unavailable("supplier_group_receipt_integrity")
    return binding, outcome


def _revision_groups(revision, snapshots, members, slots):
    names = {group.group_id: group.group_name for group in snapshots}
    grouped_lines, grouped_slots = defaultdict(list), defaultdict(list)
    for member in members:
        if member.group_id not in names or member.price_work_confirmation_id != revision.price_work_confirmation_id:
            unavailable("supplier_group_history_integrity")
        grouped_lines[member.group_id].append((member.line_id, member.grouping_input_sha256))
    for row in slots:
        if row.group_id not in names:
            unavailable("supplier_group_history_integrity")
        grouped_slots[row.group_id].append((row.slot_ordinal, Slot(row.slot_id, Issuer(
            row.supplier_id, row.supplier_row_version, row.legal_key_sha256, row.issuer_sha256, row.legal_name_snapshot,
        ))))
    result = []
    if not names or not 1 <= len(members) <= MAX_LINES or len({item.line_id for item in members}) != len(members):
        unavailable("supplier_group_history_integrity")
    for ordinal, group in enumerate(sorted(snapshots, key=lambda row: row.group_ordinal), 1):
        ordered = sorted(grouped_slots[group.group_id], key=lambda item: item[0])
        if (group.group_ordinal != ordinal or not grouped_lines[group.group_id]
                or [pos for pos, _ in ordered] != [1, 2, 3]
                or len({slot.issuer.legal_key for _, slot in ordered}) != 3
                or len({slot.issuer.supplier_id for _, slot in ordered}) != 3):
            unavailable("supplier_group_history_integrity")
        result.append(Group(group.group_id, group.group_name, tuple(sorted(grouped_lines[group.group_id])),
                            tuple(slot for _, slot in ordered)))
    if len({slot.id for group in result for slot in group.slots}) != len(result) * 3:
        unavailable("supplier_group_history_integrity")
    return tuple(result)


def group_state(db, scope):
    revisions = tuple(db.scalars(scoped_rows(SupplierGroupRevision, scope).order_by(SupplierGroupRevision.revision_no)))
    confirmation_ids = {revision.price_work_confirmation_id for revision in revisions}
    confirmations, confirmed_lines = {}, defaultdict(set)
    if confirmation_ids:
        confirmations = {row.id: row for row in db.scalars(scoped_rows(PriceWorkConfirmation, scope).where(
            PriceWorkConfirmation.id.in_(confirmation_ids),
        ))}
        for row in db.scalars(scoped_rows(PriceWorkConfirmationLine, scope).where(
            PriceWorkConfirmationLine.confirmation_id.in_(confirmation_ids),
        )):
            confirmed_lines[row.confirmation_id].add(row.line_id)
    receipts = {row.id: row for row in db.scalars(scoped_rows(SupplierGroupCommandReceipt, scope))}
    audits = {row.id: row for row in db.scalars(select(AuditEvent).where(
        AuditEvent.organization_id == scope[0], AuditEvent.entity_id == scope[1], AuditEvent.event_name == AUDIT_EVENT,
    ).execution_options(populate_existing=True))}
    buckets = []
    for model in (SupplierGroupSnapshot, SupplierGroupMember, SupplierGroupSlot):
        grouped = defaultdict(list)
        for row in db.scalars(scoped_rows(model, scope)):
            grouped[row.revision_id].append(row)
        buckets.append(grouped)
    head, groups, history = None, (), {}
    retired_groups, retired_slots = set(), set()
    for number, revision in enumerate(revisions, 1):
        receipt = receipts.pop(revision.receipt_id, None)
        if receipt is None or revision.revision_no != number or revision.predecessor_id != (head.id if head else None):
            unavailable("supplier_group_history_integrity")
        current = _revision_groups(revision, *(bucket.pop(revision.id, ()) for bucket in buckets))
        confirmation = confirmations.get(revision.price_work_confirmation_id)
        if (snapshot_digests(current) != (revision.partition_sha256, revision.grouping_sha256)
                or confirmation is None or _anchor(confirmation) != _anchor(revision)
                or confirmation.semantic_sha256 != revision.price_work_sha256
                or {line for group in current for line, _ in group.lines} != confirmed_lines[confirmation.id]):
            unavailable("supplier_group_history_integrity")
        binding, outcome = verify_receipt(receipt, revision, audits.pop(receipt.audit_id, None), current)
        history[receipt.id] = binding, outcome
        current_ids = {group.id for group in current}
        current_slots = {slot.id for group in current for slot in group.slots}
        if retired_groups & current_ids or retired_slots & current_slots:
            unavailable("supplier_group_history_integrity")
        _verify_transition(groups, current, binding.command, anchor_changed=head is not None and _anchor(head) != _anchor(revision))
        retired_groups.update({group.id for group in groups} - current_ids)
        retired_slots.update({slot.id for group in groups for slot in group.slots} - current_slots)
        head, groups = revision, current
    if receipts or audits or any(buckets):
        unavailable("supplier_group_history_integrity")
    return GroupState(head, groups, frozenset(retired_groups), history)


def _anchor(fact):
    return fact.seal_id, fact.membership_version, fact.set_sha256


def _positions(group):
    return tuple((slot.id, slot.issuer.supplier_id, slot.issuer.digest) for slot in group.slots)


def _verify_transition(previous, current, command, *, anchor_changed=False):
    if not anchor_changed and snapshot_digests(previous) == snapshot_digests(current):
        unavailable("supplier_group_no_change")
    prior = {group.id: group for group in previous}
    if isinstance(command, SetPartition):
        if len(command.groups) != len(current):
            unavailable("supplier_group_history_integrity")
        used_slots = {slot.id for group in previous for slot in group.slots}
        for assignment, group in zip(command.groups, current, strict=True):
            old = prior.get(group.id)
            if (assignment.group_id, assignment.group_name, sorted(assignment.line_ids)) != (
                group.id, group.name, [line_id for line_id, _ in group.lines]
            ) or (old is not None and (assignment.new_supplier_ids is not None or _positions(old) != _positions(group))):
                unavailable("supplier_group_history_integrity")
            if old is None and (assignment.new_supplier_ids != [slot.issuer.supplier_id for slot in group.slots]
                                or any(slot.id in used_slots for slot in group.slots)):
                unavailable("supplier_group_history_integrity")
    else:
        if anchor_changed or len(previous) != len(current):
            unavailable("supplier_group_history_integrity")
        changes = []
        for old, group in zip(previous, current, strict=True):
            if (old.id, old.name, old.lines) != (group.id, group.name, group.lines):
                unavailable("supplier_group_history_integrity")
            for before, after in zip(_positions(old), _positions(group), strict=True):
                if before[0] != after[0]:
                    unavailable("supplier_group_history_integrity")
                if before != after:
                    changes.append((group.id, after[0], after[1]))
        if changes != [(command.group_id, command.slot_id, command.supplier_id)]:
            unavailable("supplier_group_history_integrity")
def group_token(actor, admission, proof, catalog, state):
    snapshot = proof.snapshot
    head_id, head_no = state.revision_identity
    return GroupTrioToken(
        expected_epoch=1, expected_policy_row_version=2, expected_project_row_version=snapshot.project.row_version,
        expected_group_revision_id=head_id, expected_group_revision_no=head_no,
        workbench_session_id=actor.workbench_session_id,
        expected_invocation_sha256=canonical_digest([
            str(actor.organization_id), str(snapshot.project.id), str(actor.actor_user_id), str(actor.auth_session_id),
            actor.auth_incarnation_sha256, str(actor.workbench_session_id), actor.workbench_row_version,
            [(str(grant), str(role), active, _utc_time(revoked) if revoked else None)
             for grant, role, active, revoked in actor.grants], [(str(role), codes) for role, codes in actor.roles],
            str(admission.cutover_receipt_id), str(snapshot.seal.id), snapshot.seal.membership_version,
            snapshot.seal.authoritative_set_sha256, str(proof.confirmation.id), proof.confirmation.semantic_sha256,
            [str(origin) for origin in proof.origins], catalog.invocation_sha256,
            [(str(key), digest) for key, digest in sorted(proof.line_digests.items())],
        ]),
    )


def _issuer(catalog, supplier_id):
    issuer = catalog.issuers.get(supplier_id)
    if issuer is None:
        unavailable("supplier_group_issuer_unresolved")
    return issuer


def group_readiness(proof, catalog, state):
    if state.head is None:
        return "SET_PARTITION"
    previous = {key: digest for group in state.groups for key, digest in group.lines}
    if (set(previous) != set(proof.line_digests) or state.head.seal_id != proof.snapshot.seal.id
            or state.head.membership_version != proof.snapshot.seal.membership_version
            or state.head.set_sha256 != proof.snapshot.seal.authoritative_set_sha256):
        return "REVISE_PARTITION"
    if previous != proof.line_digests:
        return "REASSESS_GROUP"
    if any((current := catalog.issuers.get(slot.issuer.supplier_id)) is None or current.digest != slot.issuer.digest
           for group in state.groups for slot in group.slots):
        return "REPLACE_SLOT"
    return "READY"


def revised_groups(command, proof, catalog, state):
    prior = {group.id: group for group in state.groups}
    groups = []
    if isinstance(command, SetPartition):
        assigned = {line for group in command.groups for line in group.line_ids}
        if assigned != set(proof.line_digests):
            unavailable("supplier_group_partition_mismatch")
        for requested in command.groups:
            old = prior.get(requested.group_id)
            if requested.group_id in state.retired_groups or (old is None) != (requested.new_supplier_ids is not None):
                unavailable("supplier_group_group_identity")
            slots = old.slots if old else tuple(Slot(uuid4(), _issuer(catalog, key)) for key in requested.new_supplier_ids)
            lines = tuple((key, proof.line_digests[key]) for key in sorted(requested.line_ids))
            groups.append(Group(requested.group_id, requested.group_name, lines, slots))
    else:
        if group_readiness(proof, catalog, state) not in {"READY", "REPLACE_SLOT"}:
            unavailable("supplier_group_partition_reassessment_required")
        selected = prior.get(command.group_id)
        if selected is None or command.slot_id not in {slot.id for slot in selected.slots}:
            unavailable("supplier_group_slot_unavailable")
        issuer = _issuer(catalog, command.supplier_id)
        for group in state.groups:
            groups.append(replace(group, slots=tuple(
                replace(slot, issuer=issuer) if group.id == command.group_id and slot.id == command.slot_id else slot
                for slot in group.slots
            )))
    result = []
    for group in groups:
        slots = []
        for slot in group.slots:
            current = _issuer(catalog, slot.issuer.supplier_id)
            if slot.issuer.digest != current.digest:
                unavailable("supplier_group_issuer_changed")
            slots.append(replace(slot, issuer=current))
        if len({slot.issuer.legal_key for slot in slots}) != 3:
            unavailable("supplier_group_distinct_issuers_required")
        result.append(replace(group, slots=tuple(slots)))
    revised = tuple(result)
    _verify_transition(state.groups, revised, command,
                       anchor_changed=state.head is not None and _anchor(state.head) != _anchor(proof.confirmation))
    return revised
