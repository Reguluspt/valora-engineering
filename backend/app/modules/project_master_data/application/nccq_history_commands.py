"""Owner commands for historical result acceptance and Knowledge registry transitions."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from uuid import UUID, uuid4

from sqlalchemy import select

from app.core.audit import sanitize_payload
from app.db.mixins import utc_now
from app.modules.excel_import.models import RawAssetObservation, WorkbookStructureSnapshot
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.nccq_history_authority import (
    observation_for_line, prove_actual_item, prove_result, require,
)
from app.modules.project_master_data.application.nccq_history_transactions import history_owner
from app.modules.project_master_data.application.price_work_transactions import _values
from app.modules.project_master_data.application.supplier_group_authority import scoped_rows, supplier_catalog
from app.modules.project_master_data.models import AuditEvent, KnowledgeLineage, KnowledgeVersion
from app.modules.project_master_data.nccq_history_models import NccqHistoricalResult, NccqHistoricalVersion, NccqHistoryReceipt
from app.modules.project_master_data.nccq_history_schemas import (
    AcceptHistoryResult, CaptureObservation, ChangeHistoryVersion, ProposeHistoryVersion,
)


@dataclass(frozen=True)
class HistoryOutcome:
    ref: str
    observation_id: UUID | None = None
    result_id: UUID | None = None
    version_id: UUID | None = None
    lineage_ids: tuple[UUID, ...] = ()
    expected_event_id: UUID | None = None
    superseded_origin_id: UUID | None = None
    superseded_version_id: UUID | None = None


def history_digest(scope, actor, command):
    parsed = command.model_dump(mode="json")
    return canonical_digest(dict(scope=list(map(str, scope)), actor=str(actor), request=parsed))


def _scope_values(owner):
    return dict(organization_id=owner.scope[0], project_id=owner.scope[1])


def _receipt(owner, command, receipt_id, digest, outcome, now):
    audit_id = uuid4()
    metadata = dict(operation=command.operation, receipt_id=str(receipt_id), outcome=outcome.ref)
    row = NccqHistoryReceipt(
        **_scope_values(owner), id=receipt_id, namespace="nccq-history", command_id=command.command_id,
        contract_version=command.contract_version, operation=command.operation, actor_user_id=owner.actor.actor_user_id,
        session_id=command.workbench_session_id, auth_incarnation_sha256=owner.actor.auth_incarnation_sha256,
        expected_event_id=outcome.expected_event_id, result_id=outcome.result_id, reuse_version_id=outcome.version_id,
        observation_id=outcome.observation_id, superseded_origin_project_id=outcome.superseded_origin_id,
        superseded_version_id=outcome.superseded_version_id, knowledge_lineage_ids=list(map(str, outcome.lineage_ids)),
        audit_id=audit_id, audit_entity_id=owner.project.id, request_sha256=digest,
        invocation_binding=command.model_dump(mode="json"), outcome_binding=metadata, created_at=now,
    )
    audit = AuditEvent(id=audit_id, organization_id=owner.scope[0], actor_user_id=owner.actor.actor_user_id,
                       entity_type="Project", entity_id=owner.project.id, command_name="NccqHistoricalReuse",
                       event_name="NccqHistoricalReuseRecorded", payload=sanitize_payload(metadata), created_at=now)
    owner.ledger.insert(row)
    owner.ledger.insert(audit)
    return metadata


def _capture(owner, command, _receipt_id, now, _storage):
    line, staging, observation = observation_for_line(owner.db, owner.snapshot, command.line_id)
    if observation is None:
        seal = owner.snapshot.seal
        structure = owner.db.get(WorkbookStructureSnapshot, seal.structure_snapshot_id, populate_existing=True)
        require(structure is not None and (structure.organization_id, structure.project_id) == owner.scope
                and structure.source_artifact_id == seal.source_artifact_id)
        candidates = structure.structure_payload.get("candidates", [])
        chosen = owner.snapshot.usage.mapping_snapshot.get("candidate", {})
        sheet = chosen.get("sheet_name")
        require(bool(sheet) and sum(candidate.get("sheet_name") == sheet for candidate in candidates) == 1)
        quantity = None
        if staging.proposed_quantity:
            try:
                recorded = Decimal(staging.proposed_quantity)
            except InvalidOperation:
                recorded = None
            if recorded is not None and recorded.is_finite() and abs(recorded) < Decimal("100000000000000"):
                if recorded == recorded.quantize(Decimal("0.0001")):
                    quantity = recorded.quantize(Decimal("0.0001"))
        observation = RawAssetObservation(**_scope_values(owner), id=uuid4(), customer_id=owner.project.customer_id,
            import_batch_id=line.source_import_batch_id, source_artifact_id=seal.source_artifact_id,
            structure_snapshot_id=seal.structure_snapshot_id, staging_row_id=staging.id, row_index=staging.source_row_number,
            sheet_name=sheet, raw_asset_name=staging.proposed_asset_name, raw_unit=staging.proposed_unit,
            raw_quantity=quantity, created_at=now, updated_at=now)
        owner.ledger.insert(observation)
    return HistoryOutcome(str(observation.id), observation_id=observation.id), None


def _accept(owner, command, receipt_id, now, storage):
    amount, identity, binding = prove_result(owner.db, owner.snapshot, command, storage)
    row = NccqHistoricalResult(**_scope_values(owner), id=uuid4(), admission_id=owner.admission_id,
        origin_line_id=command.origin_line_id, observation_id=identity.observation_id, identity_decision_id=identity.decision_id,
        canonical_asset_id=identity.canonical_id, variant_id=identity.variant_id, technical_spec_version_id=command.technical_spec_version_id,
        bundle_id=command.bundle_id, alignment_id=command.alignment_id, excel_row_id=command.excel_row_id,
        final_result_row_id=command.final_result_row_id, report_source_id=command.report_source_id,
        origin_price_confirmation_id=command.origin_price_confirmation_id, origin_seal_id=command.origin_seal_id,
        accepted_p=amount, currency_id=command.currency_id, result_date=command.result_date,
        identity_sha256=identity.identity_sha256, spec_sha256=identity.spec_sha256, source_sha256=canonical_digest(binding),
        source_binding=binding, receipt_id=receipt_id, created_at=now)
    owner.ledger.insert(row)
    def revalidate():
        require((amount, identity, binding) == prove_result(owner.db, owner.snapshot, command, storage),
                "nccq_history_source_changed")

    return HistoryOutcome(str(row.id), result_id=row.id), revalidate


def _owned_result(owner, result_id, storage):
    result = owner.db.get(NccqHistoricalResult, (*owner.scope, result_id), populate_existing=True)
    require(result is not None)
    receipt = owner.db.get(NccqHistoryReceipt, (*owner.scope, result.receipt_id), populate_existing=True)
    require(receipt is not None and receipt.operation == "accept_result" and receipt.result_id == result.id)
    command = AcceptHistoryResult.model_validate(receipt.invocation_binding)
    validate_receipt(owner.db, receipt, command)
    amount, identity, custody = prove_result(owner.db, owner.snapshot, command, storage)
    require((amount, identity.identity_sha256, identity.spec_sha256, custody, canonical_digest(custody)) == (
        result.accepted_p, result.identity_sha256, result.spec_sha256, result.source_binding, result.source_sha256))
    return result


def validate_receipt(db, receipt, command):
    scope = receipt.organization_id, receipt.project_id
    audit = db.get(AuditEvent, receipt.audit_id, populate_existing=True)
    require(receipt.command_id == command.command_id and receipt.operation == command.operation
            and receipt.request_sha256 == history_digest(scope, receipt.actor_user_id, command)
            and receipt.session_id == command.workbench_session_id)
    require(audit is not None and (audit.organization_id, audit.entity_id, audit.actor_user_id, audit.command_name,
            audit.event_name, audit.payload) == (*scope, receipt.actor_user_id, "NccqHistoricalReuse",
            "NccqHistoricalReuseRecorded", sanitize_payload(receipt.outcome_binding)))


def _registry_digest(current):
    return canonical_digest(dict(id=str(current.id), status=current.status, type=current.knowledge_type,
        target_id=str(current.target_id), concrete_id=str(current.concrete_version_id), version=current.version_number,
        source_project_id=str(current.source_project_id), evidence=current.source_evidence_ids,
        canonical_asset_id=str(current.canonical_asset_id), variant_id=str(current.asset_variant_id)))


def _registry(db, version, result):
    row = db.get(KnowledgeVersion, version.knowledge_version_id, populate_existing=True)
    require(row is not None and (row.knowledge_type, row.concrete_version_id, row.source_project_id, row.target_id,
            row.version_number, row.canonical_asset_id, row.asset_variant_id) == ("historical_supplier_price", version.id,
            result.project_id, UUID(version.stream_sha256[:32]), version.version_no, result.canonical_asset_id, result.variant_id))
    require(row.source_evidence_ids == [str(result.id), str(version.quote_confirmation_id), str(version.quote_item_id), str(version.storage_binding_id)])
    return row


def _lineage(owner, registry, operation, now):
    event = KnowledgeLineage(id=uuid4(), knowledge_type="historical_supplier_price", target_id=registry.target_id,
        concrete_version_id=registry.concrete_version_id, event_type=f"nccq_{operation}", source_project_id=registry.source_project_id,
        source_evidence_ids=list(registry.source_evidence_ids), actor_user_id=owner.actor.actor_user_id, created_at=now)
    owner.ledger.insert(event)
    return event.id


def _stream_rows(db, org, stream):
    return db.execute(select(NccqHistoricalVersion.project_id, NccqHistoricalVersion.id).where(
        NccqHistoricalVersion.organization_id == org, NccqHistoricalVersion.stream_sha256 == stream
    ).order_by(NccqHistoricalVersion.version_no.desc())).all()


def _version_material(issuer_key, revision, confirmed, item, custody):
    return dict(version=1, actual_quote_sha256=revision.content_sha256, confirmation_sha256=confirmed.content_sha256,
                quantity=format(item.quantity, "f"), unit=item.unit, issuer_key=issuer_key, binding_sha256=canonical_digest(custody),
                confirmed_price=format(item.unit_price, "f"))


def _stream_key(org, issuer_key, result, unit, terms):
    return canonical_digest([1, str(org), issuer_key, result.identity_sha256, result.spec_sha256,
                             unit, str(result.currency_id), terms.model_dump(mode="json")])


def _propose(owner, command, receipt_id, now, storage):
    result = _owned_result(owner, command.result_id, storage)
    revision, confirmed, exact_item, custody = prove_actual_item(owner.db, owner.snapshot, result, command, owner.terms)
    catalog = supplier_catalog(owner.db, owner.scope[0])
    issuer = catalog.issuers.get(revision.supplier_id)
    require(issuer is not None and custody.get("binding_id"))
    stream = _stream_key(owner.scope[0], issuer.legal_key, result, exact_item.unit, owner.terms)
    existing = _stream_rows(owner.db, owner.scope[0], stream)
    expected = (command.expected_predecessor_origin_id, command.expected_predecessor_id)
    require((tuple(existing[0]) if existing else (None, None)) == expected, "nccq_history_stream_changed")
    predecessor = owner.db.get(NccqHistoricalVersion, (owner.scope[0], *expected), populate_existing=True) if existing else None
    row_id = uuid4()
    registry_id = uuid4()
    material = _version_material(issuer.legal_key, revision, confirmed, exact_item, custody)
    row = NccqHistoricalVersion(**_scope_values(owner), id=row_id, result_id=result.id, knowledge_version_id=registry_id,
        supplier_id=revision.supplier_id, quote_revision_id=revision.id, quote_confirmation_id=confirmed.id,
        quote_item_id=exact_item.id, source_revision_id=revision.source_revision_id, storage_binding_id=UUID(custody["binding_id"]),
        stream_sha256=stream, version_no=predecessor.version_no + 1 if predecessor else 1,
        predecessor_origin_project_id=expected[0], predecessor_id=expected[1], actual_unit_price=exact_item.unit_price,
        currency_id=result.currency_id, identity_sha256=result.identity_sha256, spec_sha256=result.spec_sha256,
        terms_sha256=canonical_digest(owner.terms.model_dump(mode="json")), material_binding=material,
        material_sha256=canonical_digest(material), receipt_id=receipt_id, created_at=now)
    registry = KnowledgeVersion(id=registry_id, knowledge_type="historical_supplier_price", target_id=UUID(stream[:32]),
        concrete_version_id=row_id, version_number=row.version_no, canonical_asset_id=result.canonical_asset_id,
        asset_variant_id=result.variant_id, source_project_id=result.project_id, status="candidate",
        source_evidence_ids=[str(result.id), str(confirmed.id), str(exact_item.id), str(row.storage_binding_id)],
        created_at=now, updated_at=now)
    owner.ledger.insert(registry)
    owner.ledger.insert(row)
    lineage = _lineage(owner, registry, command.operation, now)
    def revalidate():
        current = _owned_result(owner, command.result_id, storage)
        _require_still_actual(owner, row, current)

    return HistoryOutcome(str(row.id), version_id=row.id, lineage_ids=(lineage,)), revalidate


def _history_receipt(db, version):
    scope = version.organization_id, version.project_id
    receipts = db.scalars(scoped_rows(NccqHistoryReceipt, scope).where(NccqHistoryReceipt.reuse_version_id == version.id)).all()
    by_id = {receipt.id: receipt for receipt in receipts}
    root = by_id.pop(version.receipt_id, None)
    require(root is not None and root.operation == "propose_version" and root.expected_event_id is None)
    root_request = ProposeHistoryVersion.model_validate(root.invocation_binding)
    require((root_request.result_id, root_request.quote_revision_id, root_request.quote_confirmation_id, root_request.quote_item_id,
             root_request.expected_predecessor_id, root_request.expected_predecessor_origin_id) ==
            (version.result_id, version.quote_revision_id, version.quote_confirmation_id, version.quote_item_id,
             version.predecessor_id, version.predecessor_origin_project_id))
    validate_receipt(db, root, root_request)
    _validate_lineage(db, root, version)
    latest = root
    while by_id:
        successors = [row for row in by_id.values() if row.expected_event_id == latest.id]
        require(len(successors) == 1)
        current = successors[0]
        expected = {"propose_version": {"review_approve", "review_reject"}, "review_approve": {"activate"},
                    "activate": {"withdraw"}}
        require(current.operation in expected.get(latest.operation, ()))
        command = ChangeHistoryVersion.model_validate(current.invocation_binding)
        require((command.version_id, command.expected_event_id, command.superseded_origin_id, command.superseded_version_id) ==
                (version.id, latest.id, current.superseded_origin_project_id, current.superseded_version_id))
        validate_receipt(db, current, command)
        _validate_lineage(db, current, version)
        del by_id[current.id]
        latest = current
    return latest


def _validate_lineage(db, receipt, version):
    expected = [(version, receipt.operation)]
    if receipt.superseded_version_id:
        prior = db.get(NccqHistoricalVersion, (version.organization_id, receipt.superseded_origin_project_id,
                                              receipt.superseded_version_id), populate_existing=True)
        require(prior is not None and prior.stream_sha256 == version.stream_sha256 and prior.version_no < version.version_no)
        expected.append((prior, "supersede"))
    keys = receipt.knowledge_lineage_ids
    require(isinstance(keys, list) and len(keys) == len(expected) and len(set(keys)) == len(keys))
    for key, (fact, operation) in zip(keys, expected, strict=True):
        row = db.get(KnowledgeLineage, UUID(key), populate_existing=True)
        require(row is not None and (row.knowledge_type, row.target_id, row.concrete_version_id, row.event_type,
                row.source_project_id, row.actor_user_id, row.source_evidence_ids, row.created_at) == (
                "historical_supplier_price", UUID(fact.stream_sha256[:32]), fact.id, f"nccq_{operation}", fact.project_id,
                receipt.actor_user_id, list(map(str, (fact.result_id, fact.quote_confirmation_id, fact.quote_item_id, fact.storage_binding_id))),
                receipt.created_at))


def _transition(owner, command, _receipt_id, now, storage):
    row = owner.db.get(NccqHistoricalVersion, (*owner.scope, command.version_id), populate_existing=True)
    require(row is not None)
    result = _owned_result(owner, row.result_id, storage)
    registry = _registry(owner.db, row, result)
    latest = _history_receipt(owner.db, row)
    require(latest.id == command.expected_event_id and _registry_digest(registry) == command.expected_registry_sha256,
            "nccq_history_lifecycle_changed")
    allowed = {"review_approve": ("propose_version", "candidate"), "review_reject": ("propose_version", "candidate"),
               "activate": ("review_approve", "candidate"), "withdraw": ("activate", "active")}
    require((latest.operation, registry.status) == allowed[command.operation], "nccq_history_lifecycle_changed")
    superseded = ()
    if command.operation == "activate":
        _require_still_actual(owner, row, result)
        old = _active_stream(owner.db, owner.scope[0], row.stream_sha256)
        expected_old = (command.superseded_origin_id, command.superseded_version_id)
        require(old == expected_old if old is not None else expected_old == (None, None), "nccq_history_stream_changed")
        if old:
            prior = owner.db.get(NccqHistoricalVersion, (owner.scope[0], *old), populate_existing=True)
            prior_result = owner.db.get(NccqHistoricalResult, (owner.scope[0], old[0], prior.result_id), populate_existing=True)
            require(prior_result is not None and prior.version_no < row.version_no and prior.id != row.id)
            previous_registry = _registry(owner.db, prior, prior_result)
            require(_history_receipt(owner.db, prior).operation == "activate")
            data = _values(previous_registry)
            previous_registry.status = "superseded"
            owner.ledger.update(previous_registry, data)
            # Keep ORM-generated timestamps out of a batched status update;
            # the ledger compares each flushed row to its own persisted values.
            owner.db.flush()
            superseded = (_lineage(owner, previous_registry, "supersede", now),)
        data = _values(registry)
        registry.status = "active"
        owner.ledger.update(registry, data)
    elif command.operation == "withdraw":
        data = _values(registry)
        registry.status = "superseded"
        owner.ledger.update(registry, data)
    lineage = _lineage(owner, registry, command.operation, now)
    def revalidate():
        current = _owned_result(owner, row.result_id, storage)
        require(_history_receipt(owner.db, row).operation == command.operation)
        if command.operation == "activate":
            _require_still_actual(owner, row, current)
            require(_active_stream(owner.db, owner.scope[0], row.stream_sha256) == (owner.scope[1], row.id))
        elif command.operation == "withdraw":
            require(_active_stream(owner.db, owner.scope[0], row.stream_sha256) is None)

    return HistoryOutcome(str(row.id), version_id=row.id, lineage_ids=(lineage, *superseded), expected_event_id=latest.id,
                          superseded_origin_id=command.superseded_origin_id,
                          superseded_version_id=command.superseded_version_id), revalidate


def _active_stream(db, org, stream):
    versions = NccqHistoricalVersion
    exact = db.execute(select(versions.project_id, versions.id).join(KnowledgeVersion,
        KnowledgeVersion.id == versions.knowledge_version_id).where(versions.organization_id == org,
        versions.stream_sha256 == stream, KnowledgeVersion.status == "active", KnowledgeVersion.knowledge_type == "historical_supplier_price")).all()
    require(len(exact) <= 1, "nccq_history_stream_changed")
    return tuple(exact[0]) if exact else None


def _require_still_actual(owner, row, result):
    revision, confirmed, item, source = prove_actual_item(owner.db, owner.snapshot, result, row, owner.terms)
    issuer = supplier_catalog(owner.db, owner.scope[0]).issuers.get(row.supplier_id)
    require(issuer is not None and row.supplier_id == revision.supplier_id and source.get("binding_id"))
    material = _version_material(issuer.legal_key, revision, confirmed, item, source)
    require((item.unit_price, UUID(source["binding_id"]), revision.source_revision_id, result.identity_sha256,
             result.spec_sha256, result.currency_id, canonical_digest(owner.terms.model_dump(mode="json")), material,
             canonical_digest(material), _stream_key(owner.scope[0], issuer.legal_key, result, item.unit, owner.terms)) ==
            (row.actual_unit_price, row.storage_binding_id, row.source_revision_id, row.identity_sha256,
             row.spec_sha256, row.currency_id, row.terms_sha256, row.material_binding, row.material_sha256, row.stream_sha256))


def execute_history(session_factory, request, project_id: UUID, command, storage, *, kind="HISTORY_V1"):
    with history_owner(session_factory, request, project_id, command, kind=kind) as owner:
        digest = history_digest(owner.scope, owner.actor.actor_user_id, command)
        receipt = owner.db.scalar(scoped_rows(NccqHistoryReceipt, owner.scope).where(NccqHistoryReceipt.command_id == command.command_id))
        if receipt is not None:
            require(receipt.request_sha256 == digest and receipt.actor_user_id == owner.actor.actor_user_id
                    and receipt.session_id == command.workbench_session_id
                    and receipt.auth_incarnation_sha256 == owner.actor.auth_incarnation_sha256,
                    "nccq_history_request_conflict")
            validate_receipt(owner.db, receipt, command)
            return {**receipt.outcome_binding, "replayed": True}
        handler = {CaptureObservation: _capture, AcceptHistoryResult: _accept,
                   ProposeHistoryVersion: _propose, ChangeHistoryVersion: _transition}[type(command)]
        receipt_id = uuid4()
        now = utc_now()
        outcome, final_proof = handler(owner, command, receipt_id, now, storage)
        metadata = _receipt(owner, command, receipt_id, digest, outcome, now)
        owner.db.flush()
        if final_proof is not None:
            final_proof()
        return {**metadata, "replayed": False}
