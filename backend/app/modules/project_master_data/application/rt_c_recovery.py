"""Receipt-first recovery for the isolated RT-C exchange."""

from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from app.db.mixins import utc_now
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import authorize, read_project
from app.modules.project_master_data.application.doc_q_commands import DOCQ_CONTAINER_NAME, DOCQ_DOCUMENT_TYPE, DOCQ_STORAGE_PROFILE_ID
from app.modules.project_master_data.application.nccq_authority import current_identity, load_handoffs, quote_material_sha256
from app.modules.project_master_data.application.nccq_commands import quote_data_snapshot
from app.modules.project_master_data.application.nccq_history_authority import admitted, require, scoped_one
from app.modules.project_master_data.application.nccq_history_transactions import PROJECT_EDIT, PROJECT_READ, fresh_session, lock_projects
from app.modules.project_master_data.application.nccq_transactions import ProposalLedger, resolve_proposal
from app.modules.project_master_data.application.price_work_authority import declare_inputs, read_authority, unavailable
from app.modules.project_master_data.application.rt_c_exchange import (
    Action, NextAction, RevisionRef, SyntheticPilot, _event, _check_approval, _check_command_id, _document_scope,
    _journal, _next_action, _read_return, _read_revision, pending_document_ids,
)
from app.modules.project_master_data.application.supplier_group_authority import (
    _line_semantics, group_state, require_admission, supplier_catalog,
)
from app.modules.project_master_data.models import AuditEvent, Customer
from app.modules.project_master_data.nccq_proposal_schemas import ClosedModel, Digest


READ_PERMISSION = "rt_c:read_exchange"
WITHDRAW_PERMISSION = "rt_c:withdraw_actual"
WITHDRAW_EVENT = "RT_C_SYNTHETIC_WithdrawActual"
WITHDRAW_SCHEMA = "rt-c-synthetic-withdrawal-v1"
RecoveryAction = Literal[
    "AcceptDocumentRevision", "REVIEW_CANDIDATE_CUSTODY", "REVIEW_RETURN_CUSTODY",
    "REFRESH_WORK_PROOF", "REGENERATE_CANDIDATE", "REVIEW_LINE_DEPENDENCIES", "REVIEW_SLOT", "EXCHANGE_WITHDRAWN",
]


class HistoricalReceipt(ClosedModel):
    command_id: UUID
    receipt_id: UUID
    receipt_sha256: Digest
    stage: Action | Literal["WithdrawActual"]
    original_actual_coverage: int
    data_class: Literal["synthetic"] = "synthetic"


class ExchangeView(ClosedModel):
    stage: Action | Literal["WithdrawActual"] | None = None
    next_action: NextAction | RecoveryAction
    actual_coverage: int = 0
    current_lines: tuple[UUID, ...] = ()
    held_lines: tuple[UUID, ...] = ()
    can_withdraw: bool = False
    holds: tuple[str, ...] = ()
    data_class: Literal["synthetic"] = "synthetic"


class WithdrawActual(ClosedModel):
    command_id: UUID
    confirmed_receipt_id: UUID
    acknowledged: Literal[True]


def _identity(db, request, pilot, *, required, exact=None, mutation=False):
    actor = authorize(db, request, pilot.project_id, workbench_id=pilot.workbench_session_id,
                      required=required, exact=exact, mutation=mutation, lock=mutation and exact is not None,
                      lock_organization_exclusive=mutation)
    if (actor.organization_id, actor.actor_user_id) != (pilot.organization_id, pilot.actor_user_id):
        unavailable("rt_c_actor_forbidden", 403)
    fresh_session(db, request, actor)
    read_project(db, pilot.organization_id, pilot.project_id)
    return actor


def _readonly(db, request, pilot, *, start_transaction=True):
    connection = db.connection()
    require(db.get_bind().dialect.name == "postgresql", "nccq_postgresql_required")
    if start_transaction:
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    return _identity(db, request, pilot, required=PROJECT_READ | {READ_PERMISSION})


def _withdraw_schema(pilot):
    return "rt-c-synthetic-withdrawal-v3" if pilot.source else WITHDRAW_SCHEMA


def _history(db, pilot):
    chain = _journal(db, pilot)
    rows = db.scalars(select(AuditEvent).where(
        AuditEvent.organization_id == pilot.organization_id, AuditEvent.entity_id == pilot.project_id,
        AuditEvent.event_name == _event(pilot, WITHDRAW_EVENT),
    ).limit(2)).all()
    if not rows:
        return chain, None
    require(len(rows) == 1 and len(chain) == 4, "rt_c_journal_integrity")
    row = rows[0]
    payload = row.payload
    require(isinstance(payload, dict), "rt_c_journal_integrity")
    unsigned = {key: value for key, value in payload.items() if key != "receipt_sha256"}
    confirmed = chain[-1]
    require(row.actor_user_id == pilot.actor_user_id and row.entity_type == "Project"
            and row.command_name == "WithdrawActual" and row.correlation_id == payload.get("command_id")
            and all(row.correlation_id != fact["command_id"] for fact in chain)
            and payload.get("schema") == _withdraw_schema(pilot) and payload.get("stage") == row.command_name
            and payload.get("receipt_id") == str(row.id) and payload.get("data_class") == "synthetic"
            and payload.get("confirmed_receipt_id") == confirmed["receipt_id"]
            and payload.get("predecessor_sha256") == confirmed["receipt_sha256"]
            and payload.get("receipt_sha256") == canonical_digest(unsigned), "rt_c_journal_integrity")
    return chain, payload


def _historical(payload):
    return HistoricalReceipt(command_id=payload["command_id"], receipt_id=payload["receipt_id"],
                             receipt_sha256=payload["receipt_sha256"], stage=payload["stage"],
                             original_actual_coverage=payload.get("actual_coverage", 0))


def read_synthetic_receipt(session_factory, request, pilot: SyntheticPilot, command_id: UUID) -> HistoricalReceipt:
    """Read a committed result even when the current source cannot authorize a new write."""
    with session_factory() as db, db.begin(), db.no_autoflush:
        _readonly(db, request, pilot)
        chain, withdrawal = _history(db, pilot)
        for payload in (*chain, withdrawal):
            if payload is not None and payload["command_id"] == str(command_id):
                return _historical(payload)
        unavailable("rt_c_receipt_not_found", 404)


def _return_ref(admission):
    try:
        return RevisionRef.model_validate(admission["returned"]["revision"])
    except (KeyError, ValidationError):
        unavailable("rt_c_journal_integrity")


def _eligible_lines(db, pilot, basis, document_ids):
    scope = pilot.organization_id, pilot.project_id
    snapshot = read_authority(db, declare_inputs(db, scope, document_ids=document_ids))
    admission, terms = admitted(db, snapshot.project, kind="TARGET_B2")
    recipient = scoped_one(db, Customer, organization_id=pilot.organization_id, id=snapshot.project.customer_id)
    require(recipient is not None and recipient.status == "active"
            and basis.get("recipient") == {"id": str(recipient.id), "name": recipient.legal_name}, "rt_c_recipient_changed")
    group = next((group for group in group_state(db, scope).groups if group.id == pilot.group_id), None)
    require(group is not None, "rt_c_selected_group_changed")
    if getattr(pilot, "source", None):
        expected = {row["line_id"] for row in pilot.source.selection()[0]["lines"]}
        require({str(line_id) for line_id, _ in group.lines} == expected, "rt_c_selected_group_changed")
    slot = next((slot for slot in group.slots if slot.id == pilot.slot_id), None)
    issuer = supplier_catalog(db, pilot.organization_id).issuers.get(pilot.supplier_id)
    require(slot is not None and issuer is not None and slot.issuer.digest == issuer.digest,
            "rt_c_selected_slot_changed")
    handoffs, _ = load_handoffs(db, scope, UUID(basis["work_confirmation_id"]))
    group_lines = {line_id for line_id, _ in group.lines}
    original = basis["actual_dependencies"]
    current = set()
    for line in snapshot.lines:
        handoff = handoffs.get(line.id)
        currency = snapshot.references.get(("Currency", line.appraised_currency_id))
        if (line.id not in group_lines or handoff is None or handoff.terms_sha256 != admission.terms_sha256
                or currency is None or currency.code != terms.currency or currency.status != "active"):
            continue
        try:
            digest = quote_material_sha256(group.id, slot.id, issuer, _line_semantics(snapshot, line),
                                           line.appraised_currency_id, handoff, admission.terms_sha256)
            if original.get(str(line.id)) == digest and current_identity(db, snapshot, handoff):
                current.add(str(line.id))
        except HTTPException as error:
            if error.status_code != 409:
                raise
    return tuple(sorted(current)), tuple(sorted((set(original) | {str(line) for line in group_lines}) - current))


def read_synthetic_exchange(session_factory, request, pilot: SyntheticPilot, *,
                            source_storage, candidate_store, return_store=None, document_ids=(),
                            template_registry=None) -> ExchangeView:
    with session_factory() as db, db.begin(), db.no_autoflush:
        return _exchange_view(db, request, pilot, source_storage, candidate_store, return_store, document_ids,
                              template_registry)


class GroupCoverage(ClosedModel):
    group_id: UUID
    expected_coverage: int
    actual_coverage: int
    complete: bool
    slots: dict[UUID, ExchangeView]


def read_synthetic_group(session_factory, request, pilots, *, source_storage, candidate_store,
                         return_store, document_ids, template_registry) -> GroupCoverage:
    """One read-only snapshot for all three slots, with no cross-revision aggregation."""
    require(len(pilots) == 3 and all(pilot.source for pilot in pilots), "rt_c_group_scope")
    first = pilots[0]
    case, _, _ = first.source.selection()
    expected = {(row["slot_id"], row["supplier_id"], row["template_version_id"]) for row in case["slots"]}
    observed = {(str(p.slot_id), str(p.supplier_id), str(p.template_version_id)) for p in pilots}
    require(observed == expected and len({p.candidate.document_id for p in pilots}) == 3
            and all((p.organization_id, p.project_id, p.actor_user_id, p.group_id, p.workbench_session_id,
                     p.source.case_id, p.source.slot_id) ==
                    (first.organization_id, first.project_id, first.actor_user_id, first.group_id,
                     first.workbench_session_id, first.source.case_id, p.slot_id) for p in pilots),
            "rt_c_group_scope")
    with session_factory() as db, db.begin(), db.no_autoflush:
        views = {p.slot_id: _exchange_view(db, request, p, source_storage, candidate_store, return_store,
                                           document_ids, template_registry, start_transaction=index == 0)
                 for index, p in enumerate(pilots)}
        count = sum(view.actual_coverage for view in views.values())
        expected_count = len(case["lines"]) * len(expected)
        return GroupCoverage(group_id=first.group_id, expected_coverage=expected_count, actual_coverage=count,
                             complete=count == expected_count, slots=views)


def _exchange_view(db, request, pilot, source_storage, candidate_store, return_store, document_ids, template_registry, *,
                   start_transaction=True):
    require(candidate_store.provider_kind in {"local", "fake"}, "rt_c_synthetic_scope")
    actor = _readonly(db, request, pilot, start_transaction=start_transaction)
    return _authorized_view(db, request, pilot, source_storage, candidate_store, return_store,
                            document_ids, template_registry, actor)


def _authorized_view(db, request, pilot, source_storage, candidate_store, return_store,
                     document_ids, template_registry, actor):
    """The caller has authenticated the reader and authorized the source project."""
    require(actor.organization_id == pilot.organization_id and candidate_store.provider_kind in {"local", "fake"},
            "rt_c_synthetic_scope")
    chain, withdrawal = _history(db, pilot)
    if withdrawal:
        return ExchangeView(stage="WithdrawActual", next_action="EXCHANGE_WITHDRAWN")
    stage = chain[-1]["stage"] if chain else None
    scope = pilot.organization_id, pilot.project_id
    try:
        require_admission(db, scope)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return ExchangeView(stage=stage, next_action="REVIEW_SLOT")
    active_roles = {role for _, role, active, revoked in actor.grants if active and revoked is None}
    permissions = {code for role, codes in actor.roles if role in active_roles for code in codes}
    can_withdraw = stage == "ConfirmActual" and (PROJECT_EDIT | {WITHDRAW_PERMISSION}) <= permissions
    try:
        expected = chain[0]["basis"]["candidate"]["template_snapshot_sha256"] if pilot.source and chain else None
        _check_approval(pilot, template_registry, expected)
        _, candidate_custody = _read_revision(
            db, pilot, pilot.candidate, candidate_store, document_type=DOCQ_DOCUMENT_TYPE,
            profile=DOCQ_STORAGE_PROFILE_ID, container=DOCQ_CONTAINER_NAME, max_bytes=32_000_000, locked=False,
        )
        if chain:
            require(candidate_custody == chain[0]["basis"]["candidate"]["custody"], "rt_c_candidate_custody_changed")
    except HTTPException as error:
        if error.status_code not in (404, 409, 503):
            raise
        return ExchangeView(stage=stage, next_action="REVIEW_CANDIDATE_CUSTODY", can_withdraw=can_withdraw)
    document_ids = _document_scope(pilot, document_ids)
    if stage == "RecordSent" and not pilot.source:
        try:
            document_ids = pending_document_ids(db, pilot)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            return ExchangeView(stage=stage, next_action="REVIEW_SLOT")
    if len(chain) >= 3:
        returned = _return_ref(chain[2])
        if pilot.source:
            require(returned.document_id in document_ids, "rt_c_synthetic_scope")
        else:
            document_ids = tuple(sorted((*document_ids, returned.document_id)))
        saved = chain[2]["returned"]
        try:
            require(return_store is not None and return_store.provider_kind in {"fake", "local"}, "rt_c_return_store_required")
            units = {line["line_id"]: line["unit"] for line in saved["quotation"]["lines"]}
            require(_read_return(db, pilot, returned, return_store, chain[1], units, locked=False) == saved,
                    "rt_c_return_changed")
        except HTTPException as error:
            if error.status_code not in (409, 503):
                raise
            return ExchangeView(stage=stage, next_action="REVIEW_RETURN_CUSTODY", can_withdraw=can_withdraw)
        if saved.get("holds"):
            return ExchangeView(stage=stage, next_action="REVIEW_SLOT", holds=tuple(saved["holds"]))
    if stage == "ConfirmActual":
        basis = chain[-1]["basis"]
        try:
            require("actual_dependencies" in basis, "rt_c_current_proof_required")
            current, held = _eligible_lines(db, pilot, basis, document_ids)
        except HTTPException as error:
            if error.status_code != 409:
                raise
            return ExchangeView(stage=stage, next_action="REVIEW_SLOT", can_withdraw=can_withdraw)
        return ExchangeView(stage=stage, actual_coverage=len(current), current_lines=current, held_lines=held,
                            next_action="REVIEW_LINE_DEPENDENCIES" if held else "REVIEW_GROUP_COVERAGE",
                            can_withdraw=can_withdraw)
    try:
        authority = resolve_proposal(db, request, pilot.project_id, actor, source_storage, document_ids=document_ids)
        current = quote_data_snapshot(db, actor, authority, pilot.group_id, pilot.slot_id)
    except HTTPException as error:
        if error.status_code != 409:
            raise
        return ExchangeView(stage=stage, next_action="REFRESH_WORK_PROOF")
    if chain and current["snapshot_sha256"] != chain[0]["basis"]["candidate"]["snapshot_sha256"]:
        return ExchangeView(stage=stage, next_action="REGENERATE_CANDIDATE")
    return ExchangeView(stage=stage, next_action=_next_action(len(chain) - 1) if chain else "AcceptDocumentRevision")


def withdraw_synthetic_actual(session_factory, request, pilot: SyntheticPilot, command: WithdrawActual) -> HistoricalReceipt:
    """Append one authorized withdrawal against the confirmed receipt, independently of live custody."""
    required = PROJECT_EDIT | {WITHDRAW_PERMISSION}
    try:
        with session_factory() as db, db.begin(), db.no_autoflush:
            conn = db.connection()
            require(db.get_bind().dialect.name == "postgresql" and conn.get_isolation_level() == "READ COMMITTED",
                    "nccq_postgresql_required")
            conn.exec_driver_sql("SET LOCAL lock_timeout = '3s'")
            preliminary = authorize(db, request, pilot.project_id, workbench_id=pilot.workbench_session_id,
                                    required=required, mutation=True)
            if (preliminary.organization_id, preliminary.actor_user_id) != (pilot.organization_id, pilot.actor_user_id):
                unavailable("rt_c_actor_forbidden", 403)
            lock_projects(db, pilot.organization_id, (pilot.project_id,))
            actor = _identity(db, request, pilot, required=required, exact=preliminary, mutation=True)
            scope = pilot.organization_id, pilot.project_id
            require_admission(db, scope)
            chain, prior = _history(db, pilot)
            require(len(chain) == 4 and chain[-1]["receipt_id"] == str(command.confirmed_receipt_id),
                    "rt_c_confirmation_required")
            request_sha256 = canonical_digest(command.model_dump(mode="json"))
            if prior:
                require(prior.get("request_sha256") == request_sha256, "rt_c_command_conflict")
                return _historical(prior)
            require(all(fact["command_id"] != str(command.command_id) for fact in chain), "rt_c_command_conflict")
            _check_command_id(db, pilot, command.command_id)
            ledger = ProposalLedger(db, audit_only=True)
            receipt_id = uuid4()
            payload = {"schema": _withdraw_schema(pilot), "receipt_id": str(receipt_id), "stage": "WithdrawActual",
                       "command_id": str(command.command_id), "request_sha256": request_sha256, "data_class": "synthetic",
                       "confirmed_receipt_id": str(command.confirmed_receipt_id), "predecessor_sha256": chain[-1]["receipt_sha256"]}
            payload["receipt_sha256"] = canonical_digest(payload)
            ledger.insert(AuditEvent(
                id=receipt_id, organization_id=scope[0], actor_user_id=actor.actor_user_id, entity_id=scope[1],
                entity_type="Project", event_name=_event(pilot, WITHDRAW_EVENT), command_name="WithdrawActual",
                correlation_id=str(command.command_id), payload=payload, created_at=utc_now(),
            ))
            db.flush()
            ledger.prove_rows()
            fresh_session(db, request, actor)
            require_admission(db, scope)
            require(_history(db, pilot) == (chain, payload), "rt_c_journal_integrity")
            ledger.ready = True
            return _historical(payload)
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) in {"55P03", "57014", "23505", "40001"}:
            unavailable("nccq_proposal_write_conflict")
        raise
