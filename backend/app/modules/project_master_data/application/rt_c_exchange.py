"""Private synthetic exchange for an approved DOC-Q candidate and supplier slot."""

from datetime import datetime
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, ValidationError
from sqlalchemy import select

from app.db.mixins import utc_now
from app.modules.document_workspace.domain.document_blob_store import (
    BlobReadStatus, ObjectObservationStatus,
)
from app.modules.document_workspace.models import (
    DocumentRecord, DocumentRevision, DocumentRevisionCurrentHead, StorageObjectBinding,
)
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import authorize, read_project
from app.modules.project_master_data.application.doc_q_commands import (
    DOCQ_CANDIDATE_CONTRACT, DOCQ_CONTAINER_NAME, DOCQ_DOCUMENT_TYPE,
    DOCQ_STORAGE_PROFILE_ID, DOCQ_V3, DOCQ_V3_SOURCE, QuoteCandidateCommand, SyntheticSource,
    _replay_existing_candidate, _decimal_snapshot, _audit_mapping, _resolve_template, _read_template_bytes,
    canonical_decimal, decimal_quote, reported_decimal,
)
from app.modules.project_master_data.application.nccq_commands import quote_data_snapshot
from app.modules.project_master_data.application.nccq_history_authority import require
from app.modules.project_master_data.application.nccq_history_transactions import PROJECT_EDIT, fresh_session
from app.modules.project_master_data.application.nccq_transactions import proposal_owner
from app.modules.project_master_data.application.price_work_authority import unavailable
from app.modules.project_master_data.application.supplier_quote_source import run_storage
from app.modules.project_master_data.models import AuditEvent
from app.modules.project_master_data.nccq_proposal_schemas import ClosedModel, Digest, ProposalToken, QuoteDataSnapshot, Vnd


SCHEMA = "rt-c-synthetic-exchange-v1"
SCHEMA_V3 = "rt-c-synthetic-exchange-v3"
RETURN_TYPE = "rt_c_synthetic_quote_return"
TEMPLATE_CONTENT_SHA256 = "3775ef119f263dff405a94a9ec71e7773d3096c53fa856a56037aaa9791c61d2"
TEMPLATE_SOURCE_SHA256 = "7ad957f12fc6cda9dcc8791df0bb4640ed596cd67373cb0d75e6096a7745fe96"
Action = Literal["AcceptDocumentRevision", "RecordSent", "AdmitActual", "ConfirmActual"]
NextAction = Literal["RecordSent", "AdmitActual", "ConfirmActual", "REVIEW_GROUP_COVERAGE"]
STEPS: tuple[Action, ...] = ("AcceptDocumentRevision", "RecordSent", "AdmitActual", "ConfirmActual")
PERMISSIONS = {
    "AcceptDocumentRevision": "rt_c:accept_document_revision",
    "RecordSent": "rt_c:record_sent",
    "AdmitActual": "rt_c:admit_actual",
    "ConfirmActual": "rt_c:confirm_actual",
}
EVENTS = {action: f"RT_C_SYNTHETIC_{action}" for action in STEPS}


class RevisionRef(ClosedModel):
    document_id: UUID
    revision_id: UUID
    sha256: Digest


class SyntheticPilot(ClosedModel):
    """Trusted server configuration. Never construct this permit from a client payload."""

    organization_id: UUID
    project_id: UUID
    actor_user_id: UUID
    workbench_session_id: UUID
    group_id: UUID
    slot_id: UUID
    supplier_id: UUID
    template_version_id: UUID
    generation_command_id: UUID
    candidate: RevisionRef
    source: SyntheticSource | None = Field(default=None, exclude=True)


def _check_approval(pilot, registry, expected_digest=None):
    if not pilot.source:
        return
    case, slot, company = pilot.source.selection()
    require((str(pilot.organization_id), str(pilot.project_id), str(pilot.actor_user_id),
             str(pilot.workbench_session_id), str(pilot.group_id), str(pilot.slot_id),
             str(pilot.supplier_id), str(pilot.template_version_id)) ==
            (case["tenant_id"], case["project_id"], case["operator_id"], case["session_id"],
             case["group_id"], slot["slot_id"], slot["supplier_id"], company["template_version_id"]),
            "rt_c_synthetic_scope")
    require(registry is not None, "rt_c_template_registry_required")
    approved = _resolve_template(registry, organization_id=pilot.organization_id,
                                 template_version_id=pilot.template_version_id,
                                 supplier_id=pilot.supplier_id, source=pilot.source)
    require(expected_digest is None or approved.snapshot_sha256 == expected_digest, "rt_c_template_changed")
    _read_template_bytes(registry, approved)


def _document_scope(pilot, document_ids):
    if not pilot.source:
        require(not document_ids, "rt_c_synthetic_scope")
        return (pilot.candidate.document_id,)
    require(pilot.candidate.document_id in document_ids and len(set(document_ids)) == len(document_ids)
            and 3 <= len(document_ids) <= 6, "rt_c_synthetic_scope")
    return tuple(sorted(document_ids))


def _event(pilot, event):
    return f"{event}_V3_{pilot.slot_id.hex}" if pilot.source else event


def _template_sha(pilot):
    if pilot.source:
        return pilot.source.selection()[2]["template_sha256"]
    return TEMPLATE_CONTENT_SHA256


def _check_command_id(db, pilot, command_id):
    if pilot.source:
        existing = db.scalar(select(AuditEvent.id).where(
            AuditEvent.organization_id == pilot.organization_id, AuditEvent.entity_id == pilot.project_id,
            AuditEvent.correlation_id == str(command_id),
        ).limit(1))
        require(existing is None, "rt_c_command_conflict")


class AcceptDocumentRevision(ClosedModel):
    action: Literal["AcceptDocumentRevision"]
    command_id: UUID
    token: ProposalToken
    candidate: RevisionRef
    acknowledged: Literal[True]


class RecordSent(ClosedModel):
    action: Literal["RecordSent"]
    command_id: UUID
    token: ProposalToken
    accepted_receipt_id: UUID
    acknowledged: Literal[True]


class AdmitActual(ClosedModel):
    action: Literal["AdmitActual"]
    command_id: UUID
    token: ProposalToken
    sent_receipt_id: UUID
    returned: RevisionRef


class ConfirmActual(ClosedModel):
    action: Literal["ConfirmActual"]
    command_id: UUID
    token: ProposalToken
    admitted_receipt_id: UUID
    acknowledged: Literal[True]


class ReturnedLine(ClosedModel):
    line_id: UUID
    unit: Annotated[str, Field(min_length=1, max_length=128)]
    unit_price_vnd: Vnd


class SyntheticReturn(ClosedModel):
    schema_version: Literal["rt-c-synthetic-return-v1"]
    sent_receipt_id: UUID
    quotation_number: Annotated[str, Field(min_length=1, max_length=128)]
    issued_at: datetime
    issuer_id: UUID
    currency: Literal["VND"]
    terms: Annotated[str, Field(min_length=1, max_length=4000)]
    lines: Annotated[tuple[ReturnedLine, ...], Field(min_length=1, max_length=150)]


class DecimalReturnLine(ClosedModel):
    line_id: UUID
    unit: str
    quantity: str
    unit_price_vnd: str
    amount_vnd: str


class DecimalReturn(ClosedModel):
    schema_version: Literal["rt-c-synthetic-return-v3"]
    sent_receipt_id: UUID
    quotation_number: Annotated[str, Field(min_length=1, max_length=128)]
    issued_at: datetime
    issuer_id: UUID
    currency: Literal["VND"]
    terms: dict[str, str]
    lines: Annotated[tuple[DecimalReturnLine, ...], Field(min_length=1, max_length=150)]
    reported_total_vnd: str


def _compare_return(pilot, quotation):
    case, slot, _ = pilot.source.selection()
    expected = {row["line_id"]: row for row in case["lines"]}
    prices = {str(row.line_id): row.unit_price_vnd for row in quotation.lines}
    require(len(prices) == len(quotation.lines) and set(prices) <= set(expected), "rt_c_return_scope_mismatch")
    require(set(quotation.terms) <= set(slot["terms"]), "rt_c_return_scope_mismatch")
    holds = []
    if set(prices) != set(expected):
        holds.append("MISSING_LINES")
    if any(quotation.terms.get(key) != value for key, value in slot["terms"].items()):
        holds.append("Cần xác nhận")
    for row in quotation.lines:
        source = expected[str(row.line_id)]
        require(row.unit == source["unit"] and row.quantity == source["quantity"], "rt_c_return_scope_mismatch")
        reported_decimal(row.amount_vnd)
    actual = decimal_quote([row for row in case["lines"] if row["line_id"] in prices], prices)
    amounts = {row["line_id"]: row["amount_vnd"] for row in actual["lines"]}
    if any(amounts[str(row.line_id)] != row.amount_vnd for row in quotation.lines):
        holds.append("LINE_AMOUNT_MISMATCH")
    reported = reported_decimal(quotation.reported_total_vnd)
    if reported != Decimal(actual["total_vnd"]):
        holds.append("TOTAL_MISMATCH")
    with localcontext() as context:
        context.prec = 96
        delta = canonical_decimal(reported - Decimal(actual["total_vnd"]))
        displayed_sum = sum(int(row["amount_display"].replace(".", "")) for row in actual["lines"])
    return {"calculation": actual, "holds": holds, "rounding": "ROUND_HALF_UP",
            "reported_delta_vnd": delta, "displayed_line_sum_vnd": str(displayed_sum)}


class ExchangeReceipt(ClosedModel):
    receipt_id: UUID
    receipt_sha256: Digest
    stage: Action
    next_action: NextAction
    actual_coverage: int
    replayed: bool
    coverage_basis: Literal["ORIGINAL_OUTCOME"] = "ORIGINAL_OUTCOME"


def _read_revision(db, pilot, ref, store, *, document_type, profile, container, max_bytes, locked=True):
    scope = dict(organization_id=pilot.organization_id, project_id=pilot.project_id, document_id=ref.document_id)
    document = db.get(DocumentRecord, ref.document_id, populate_existing=True)
    require(document is not None and document.document_type == document_type
            and (document.organization_id, document.project_id) == (pilot.organization_id, pilot.project_id),
            "rt_c_document_type")
    head_query = db.query(DocumentRevisionCurrentHead).filter_by(**scope).populate_existing()
    head = (head_query.with_for_update(read=True, nowait=True) if locked else head_query).one_or_none()
    revision = db.query(DocumentRevision).filter_by(**scope, id=ref.revision_id).populate_existing().one_or_none()
    binding = db.query(StorageObjectBinding).filter_by(
        **scope, document_revision_id=ref.revision_id).populate_existing().one_or_none()
    require(head is not None and revision is not None and binding is not None
            and head.current_revision_id == ref.revision_id and head.document_revision == revision.document_revision
            and ref.sha256 == revision.content_checksum_sha256 == binding.content_sha256
            and (binding.storage_profile_id, binding.container_name, binding.provider_kind)
            == (profile, container, store.provider_kind) and binding.provider_object_version
            and 0 < binding.byte_length <= max_bytes, "rt_c_current_revision_required")

    def matches(observed):
        return (observed.status == ObjectObservationStatus.PRESENT
                and observed.byte_length == binding.byte_length
                and observed.provider_object_version == binding.provider_object_version
                and observed.object_created_at == binding.object_created_at)

    try:
        require(matches(run_storage(store.observe(object_key=binding.object_key))), "rt_c_blob_custody")
        verified = run_storage(store.read_verified(object_key=binding.object_key, expected_sha256=ref.sha256,
                                                    expected_byte_length=binding.byte_length, max_bytes=max_bytes))
        after = run_storage(store.observe(object_key=binding.object_key))
    except (OSError, RuntimeError):
        unavailable("rt_c_blob_unavailable", 503)
    require(verified.status == BlobReadStatus.MATCH and isinstance(verified.content, bytes)
            and verified.observed_sha256 == ref.sha256 and verified.observed_byte_length == binding.byte_length
            and len(verified.content) == binding.byte_length and sha256(verified.content).hexdigest() == ref.sha256
            and matches(after), "rt_c_blob_custody")
    return verified.content, {"binding_id": str(binding.id), "generation": revision.document_revision,
                              "byte_length": binding.byte_length, "provider_version": binding.provider_object_version}


def _candidate(owner, pilot, request, store):
    command = QuoteCandidateCommand(
        contract_version=DOCQ_V3 if pilot.source else DOCQ_CANDIDATE_CONTRACT, command_id=pilot.generation_command_id,
        workbench_session_id=pilot.workbench_session_id, group_id=pilot.group_id,
        slot_id=pilot.slot_id, template_version_id=pilot.template_version_id,
    )
    source = _replay_existing_candidate(owner.db, request=request, project_id=pilot.project_id,
                                        command=command, identity=owner.actor, source=pilot.source)
    require(source is not None, "rt_c_docq_receipt_required")
    current = quote_data_snapshot(owner.db, owner.actor, owner.authority, pilot.group_id, pilot.slot_id)
    require(source["document_id"] == str(pilot.candidate.document_id)
            and source["revision_id"] == str(pilot.candidate.revision_id)
            and source["candidate_content_sha256"] == pilot.candidate.sha256
            and source["template_content_sha256"] == _template_sha(pilot)
            and source["template_source_reference_sha256"] == (DOCQ_V3_SOURCE if pilot.source else TEMPLATE_SOURCE_SHA256)
            and source["supplier_id"] == current["supplier"]["id"] == str(pilot.supplier_id)
            and source["data_snapshot_sha256"] == current["snapshot_sha256"]
            and source["line_count"] == len(current["lines"])
            and source["preparation_digest_sha256"] == canonical_digest(current["preparation"]),
            "rt_c_candidate_basis_changed")
    if pilot.source:
        require(source["decimal_snapshot"] == _decimal_snapshot(pilot.source, QuoteDataSnapshot.model_validate(current)),
                "rt_c_candidate_basis_changed")
    _, custody = _read_revision(
        owner.db, pilot, pilot.candidate, store, document_type=DOCQ_DOCUMENT_TYPE,
        profile=DOCQ_STORAGE_PROFILE_ID, container=DOCQ_CONTAINER_NAME,
        max_bytes=32_000_000,
    )
    return {"docq_receipt_id": source["receipt_id"], "docq_receipt_sha256": source["receipt_sha256"],
            "template_version_id": source["template_version_id"], "template_sha256": _template_sha(pilot),
            **({"decimal_snapshot": source["decimal_snapshot"]} if pilot.source else {}),
            "template_snapshot_sha256": source["template_snapshot_sha256"],
            "snapshot_sha256": current["snapshot_sha256"], "candidate": pilot.candidate.model_dump(mode="json"),
            "custody": custody}, current


def _pilot_binding(pilot):
    return {key: str(getattr(pilot, key)) for key in (
        "group_id", "slot_id", "supplier_id", "workbench_session_id", "organization_id", "project_id",
    )}


def _journal(db, pilot):
    rows = db.scalars(select(AuditEvent).where(
        AuditEvent.organization_id == pilot.organization_id, AuditEvent.entity_id == pilot.project_id,
        AuditEvent.event_name.in_([_event(pilot, name) for name in EVENTS.values()]),
    ).limit(len(STEPS) + 1)).all()
    by_action = {row.command_name: row for row in rows}
    require(len(by_action) == len(rows) <= len(STEPS)
            and set(by_action) == set(STEPS[:len(rows)]), "rt_c_journal_integrity")
    chain = []
    previous = None
    basis = None
    line_count = None
    command_ids = set()
    for index, action in enumerate(STEPS[:len(rows)]):
        row = by_action[action]
        payload = row.payload
        require(isinstance(payload, dict), "rt_c_journal_integrity")
        unsigned = {key: value for key, value in payload.items() if key != "receipt_sha256"}
        if index == 0:
            basis = payload.get("basis")
            require(isinstance(basis, dict) and all(basis.get(k) == v for k, v in _pilot_binding(pilot).items()),
                    "rt_c_journal_integrity")
            candidate = basis.get("candidate")
            require(isinstance(candidate, dict)
                    and candidate.get("candidate") == pilot.candidate.model_dump(mode="json")
                    and candidate.get("template_version_id") == str(pilot.template_version_id)
                    and candidate.get("template_sha256") == _template_sha(pilot), "rt_c_journal_integrity")
            if pilot.source:
                case, slot, company = pilot.source.selection()
                exact = candidate.get("decimal_snapshot")
                require(isinstance(exact, dict) and exact.get("source_sha256") == DOCQ_V3_SOURCE
                        and exact.get("mapping") == _audit_mapping(company) and exact.get("case_id") == case["case_id"]
                        and slot["supplier_id"] == str(pilot.supplier_id)
                        and len(case["lines"]) == basis.get("line_count"), "rt_c_journal_integrity")
            # Older local receipts have no eligibility proof. They remain readable as history.
            line_count = basis.get("line_count")
            require(line_count is None or (type(line_count) is int and 1 <= line_count <= 150), "rt_c_journal_integrity")
            if line_count is not None:
                proof = basis.get("actual_dependencies")
                require(isinstance(proof, dict) and len(proof) == line_count
                        and isinstance(basis.get("work_confirmation_id"), str), "rt_c_journal_integrity")
        observed_count = payload.get("actual_coverage")
        if action == "ConfirmActual":
            coverage_ok = (type(observed_count) is int and 1 <= observed_count <= 150
                           and (line_count is None or observed_count == line_count))
        else:
            coverage_ok = observed_count == 0
        require(row.event_name == _event(pilot, EVENTS[action]) and row.entity_type == "Project"
                and row.actor_user_id == pilot.actor_user_id and payload.get("schema") == (SCHEMA_V3 if pilot.source else SCHEMA)
                and payload.get("stage") == action and payload.get("receipt_id") == str(row.id)
                and payload.get("command_id") == row.correlation_id
                and row.correlation_id not in command_ids and bool(row.correlation_id)
                and payload.get("actor_user_id") == str(row.actor_user_id)
                and payload.get("predecessor_sha256") == previous and payload.get("basis") == basis
                and payload.get("data_class") == "synthetic"
                and payload.get("next_action") == _next_action(index)
                and coverage_ok
                and (isinstance(payload.get("returned"), dict) if index >= 2 else payload.get("returned") is None)
                and (index != 3 or payload.get("returned") == chain[2]["returned"])
                and payload.get("receipt_sha256") == canonical_digest(unsigned), "rt_c_journal_integrity")
        command_ids.add(row.correlation_id)
        previous = payload["receipt_sha256"]
        chain.append(payload)
    return chain


def pending_document_ids(db, pilot):
    """Recognize one retained return during RecordSent → AdmitActual without admitting it."""
    documents = dict(db.execute(select(DocumentRecord.id, DocumentRecord.document_type).where(
        DocumentRecord.organization_id == pilot.organization_id, DocumentRecord.project_id == pilot.project_id,
    ).order_by(DocumentRecord.id).limit(3)).all())
    require(documents.pop(pilot.candidate.document_id, None) == DOCQ_DOCUMENT_TYPE
            and len(documents) <= 1 and all(kind == RETURN_TYPE for kind in documents.values()),
            "rt_c_document_scope_changed")
    return tuple(sorted((pilot.candidate.document_id, *documents)))


def _early_replay(session_factory, request, pilot, action, command_id, request_sha):
    """The committed send/accept receipt has no dependency on a later return."""
    with session_factory() as db, db.begin(), db.no_autoflush:
        connection = db.connection()
        require(db.get_bind().dialect.name == "postgresql", "nccq_postgresql_required")
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = authorize(db, request, pilot.project_id, workbench_id=pilot.workbench_session_id,
                          required=PROJECT_EDIT | {PERMISSIONS[action]}, mutation=True)
        if (actor.organization_id, actor.actor_user_id) != (pilot.organization_id, pilot.actor_user_id):
            unavailable("rt_c_actor_forbidden", 403)
        read_project(db, pilot.organization_id, pilot.project_id)
        fresh_session(db, request, actor)
        return _replay(_journal(db, pilot), action, command_id, request_sha)


def _replay(chain, action, command_id, request_sha):
    index = STEPS.index(action)
    if index >= len(chain):
        return None
    receipt = chain[index]
    require(receipt["command_id"] == str(command_id) and receipt["request_sha256"] == request_sha,
            "rt_c_command_conflict")
    return receipt


def _read_return(db, pilot, ref, store, sent, expected_units, *, locked=True):
    content, custody = _read_revision(
        db, pilot, ref, store, document_type=RETURN_TYPE,
        profile=f"exchange-{store.provider_kind}", container="valora-document-blobs",
        max_bytes=2_000_000, locked=locked,
    )
    try:
        model = DecimalReturn if pilot.source else SyntheticReturn
        quotation = model.model_validate_json(content)
    except ValidationError:
        unavailable("rt_c_return_invalid")
    if pilot.source:
        require(quotation.sent_receipt_id == UUID(sent["receipt_id"]) and quotation.issuer_id == pilot.supplier_id
                and quotation.quotation_number.strip() and quotation.issued_at.utcoffset() is not None,
                "rt_c_return_scope_mismatch")
        return {"revision": ref.model_dump(mode="json"), "custody": custody,
                "quotation": quotation.model_dump(mode="json"), **_compare_return(pilot, quotation)}
    returned = {str(line.line_id): line.unit for line in quotation.lines}
    require(quotation.sent_receipt_id == UUID(sent["receipt_id"]) and quotation.issuer_id == pilot.supplier_id
            and len(returned) == len(quotation.lines) and returned == expected_units
            and quotation.terms.strip() and quotation.quotation_number.strip()
            and quotation.issued_at.utcoffset() is not None, "rt_c_return_scope_mismatch")
    return {"revision": ref.model_dump(mode="json"), "custody": custody,
            "quotation": quotation.model_dump(mode="json")}


def run_synthetic_exchange(session_factory, request, pilot: SyntheticPilot,
                           command: AcceptDocumentRevision | RecordSent | AdmitActual | ConfirmActual,
                           *, source_storage, candidate_store, return_store=None, retained_return=None,
                           document_ids=(), template_registry=None) -> ExchangeReceipt:
    """One transactional transition. This seam is called only by the isolated synthetic consumer."""
    action = command.action
    index = STEPS.index(action)
    require(command.token.session_id == pilot.workbench_session_id and candidate_store.provider_kind in {"fake", "local"},
            "rt_c_synthetic_scope")
    request_sha = canonical_digest(command.model_dump(mode="json"))
    if index < 2 and not pilot.source:
        receipt = _early_replay(session_factory, request, pilot, action, command.command_id, request_sha)
        if receipt is not None:
            return _result(receipt, replayed=True)
    document_ids = _document_scope(pilot, document_ids)
    if index >= 2 and retained_return is not None:
        require(return_store is not None and return_store.provider_kind in {"fake", "local"}
                and retained_return.document_id != pilot.candidate.document_id, "rt_c_synthetic_scope")
        if pilot.source:
            require(retained_return.document_id in document_ids, "rt_c_synthetic_scope")
        else:
            document_ids = tuple(sorted((*document_ids, retained_return.document_id)))
    with proposal_owner(session_factory, request, pilot.project_id, command, source_storage,
                        document_ids=document_ids, additional_permissions=frozenset({PERMISSIONS[action]})) as owner:
        return _apply_exchange(owner, request, pilot, command, candidate_store, return_store,
                               retained_return, template_registry)


def _apply_exchange(owner, request, pilot, command, candidate_store, return_store,
                    retained_return, template_registry):
    """Run under the caller's already authorized and locked transaction."""
    action = command.action
    index = STEPS.index(action)
    request_sha = canonical_digest(command.model_dump(mode="json"))
    if (owner.actor.organization_id, owner.actor.actor_user_id) != (pilot.organization_id, pilot.actor_user_id):
        unavailable("rt_c_actor_forbidden", 403)
    candidate, current = _candidate(owner, pilot, request, candidate_store)
    _check_approval(pilot, template_registry, candidate["template_snapshot_sha256"])
    proof = actual_dependencies(owner.authority, pilot)
    require(len(proof) == len(current["lines"]), "rt_c_line_proof_required")
    units = {line["id"]: line["unit"] for line in current["lines"]}
    basis = {"candidate": candidate, **_pilot_binding(pilot), "line_count": len(current["lines"]),
             "actual_dependencies": proof, "work_confirmation_id": str(owner.authority.token.confirmation_id),
             "recipient": {name: current["customer"][name] for name in ("id", "name")}}
    chain = _journal(owner.db, pilot)
    if chain:
        stored_basis = chain[0]["basis"]
        if "actual_dependencies" not in stored_basis:
            basis = {key: value for key, value in basis.items()
                     if key not in {"actual_dependencies", "line_count", "work_confirmation_id", "recipient"}}
        require(basis == stored_basis, "rt_c_candidate_basis_changed")
    receipt = _replay(chain, action, command.command_id, request_sha)
    if receipt is not None:
        if index >= 2:
            require(retained_return is not None and receipt["returned"].get("revision") == retained_return.model_dump(mode="json")
                    and receipt["returned"] == _read_return(owner.db, pilot, retained_return, return_store, chain[1], units),
                    "rt_c_return_changed")
        return _result(receipt, replayed=True)
    _check_command_id(owner.db, pilot, command.command_id)
    require(index == len(chain) and all(row["command_id"] != str(command.command_id) for row in chain),
            "rt_c_predecessor_required")
    previous = chain[-1] if chain else None
    returned = None
    if isinstance(command, AcceptDocumentRevision):
        require(command.candidate == pilot.candidate, "rt_c_candidate_scope_mismatch")
    elif isinstance(command, RecordSent):
        require(str(command.accepted_receipt_id) == previous["receipt_id"], "rt_c_acceptance_required")
    else:
        require(retained_return is not None, "rt_c_retained_return_required")
        returned = _read_return(owner.db, pilot, retained_return, return_store, chain[1], units)
        if isinstance(command, AdmitActual):
            require(command.returned == retained_return and str(command.sent_receipt_id) == previous["receipt_id"],
                    "rt_c_sent_scope_mismatch")
        else:
            require(str(command.admitted_receipt_id) == previous["receipt_id"] and returned == previous["returned"],
                    "rt_c_admission_changed")
            require(not returned.get("holds"), "rt_c_return_held")
    receipt_id = uuid4()
    receipt = {"schema": SCHEMA_V3 if pilot.source else SCHEMA, "stage": action, "receipt_id": str(receipt_id),
               "command_id": str(command.command_id), "actor_user_id": str(owner.actor.actor_user_id),
               "request_sha256": request_sha, "basis": basis, "returned": returned,
               "predecessor_sha256": previous["receipt_sha256"] if previous else None,
               "next_action": _next_action(index),
               "actual_coverage": len(current["lines"]) if action == "ConfirmActual" else 0, "data_class": "synthetic"}
    receipt["receipt_sha256"] = canonical_digest(receipt)
    owner.ledger.insert(AuditEvent(
        id=receipt_id, organization_id=pilot.organization_id, actor_user_id=pilot.actor_user_id,
        entity_type="Project", entity_id=pilot.project_id, event_name=_event(pilot, EVENTS[action]), command_name=action,
        correlation_id=str(command.command_id), created_at=utc_now(), payload=receipt,
    ))
    owner.db.flush()
    if pilot.source:
        _check_approval(pilot, template_registry, candidate["template_snapshot_sha256"])
        require(_candidate(owner, pilot, request, candidate_store)[0] == candidate, "rt_c_candidate_basis_changed")
        if returned is not None:
            require(_read_return(owner.db, pilot, retained_return, return_store, chain[1], units) == returned,
                    "rt_c_return_changed")
    return _result(receipt, replayed=False)


def _next_action(index) -> NextAction:
    return ("RecordSent", "AdmitActual", "ConfirmActual", "REVIEW_GROUP_COVERAGE")[index]


def _result(receipt, *, replayed):
    return ExchangeReceipt(receipt_id=receipt["receipt_id"], receipt_sha256=receipt["receipt_sha256"],
                           stage=receipt["stage"], next_action=receipt["next_action"],
                           actual_coverage=receipt["actual_coverage"], replayed=replayed)


def actual_dependencies(authority, pilot):
    """An actual quote uses material, identity and terms, independent of proposal/P."""
    return {str(line): cell.material_sha256 for (group, line, slot), cell in authority.cells.items()
            if (group, slot, cell.supplier_id) == (pilot.group_id, pilot.slot_id, pilot.supplier_id)
            and cell.identity_current}
