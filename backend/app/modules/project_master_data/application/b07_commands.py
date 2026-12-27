"""Synthetic NCCQ confirmation. Never mutate the sent proposal revision."""
from uuid import UUID, uuid4

from sqlalchemy import select

from app.db.mixins import utc_now
from ..b07_models import ReferenceItem, ReferenceSet
from ..b07_schemas import ConfirmSupplierPrices
from . import rt_c_exchange as exchange
from . import rt_c_recovery as recovery
from .asset_review_authority import canonical_digest
from .b07_prices import confirmed_price_vnd
from .nccq_history_authority import require
from .case_cutover_authority import authorize
from .nccq_history_transactions import HISTORY_READ, fresh_session
from .nccq_transactions import _scope, proposal_owner
from .supplier_group_authority import authorize_origins, require_admission
from .price_work_authority import unavailable


def sent_prices(candidate, snapshot):
    if "decimal_snapshot" in candidate:
        return {r["line_id"]: r["unit_vnd"] for r in candidate["decimal_snapshot"]["lines"]}
    return {r["id"]: r["proposal"]["amount_vnd"] for r in snapshot["lines"]}


def grid_digest(pilot, revision, prices):
    return canonical_digest([str(pilot.organization_id), str(pilot.project_id), str(pilot.group_id),
                             str(pilot.slot_id), str(revision), sorted(prices.items())])


def _grid(pilot, command, admitted, snapshot):
    sent = admitted["basis"]["candidate"]
    prices = sent_prices(sent, snapshot)
    require(command.expected_sent_snapshot_sha256 == sent["snapshot_sha256"], "b07_stale")
    edited = set()
    for edit in command.edits:
        line = str(edit.line_id)
        require(line in prices and line not in edited, "b07_invalid_grid")
        edited.add(line)
        prices[line] = edit.unit_price_vnd
    actual = admitted["returned"]["quotation"]["lines"]
    require(len(actual) == len(prices) and set(prices) == {r["line_id"] for r in actual}, "b07_lines")
    result = {}
    for row in actual:
        key = row["line_id"]
        try:
            amount = confirmed_price_vnd(prices[key])
            require(amount == confirmed_price_vnd(row["unit_price_vnd"]), f"b07_mismatch_{key}")
        except ValueError:
            unavailable(f"b07_price_{key}")
        result[key] = str(amount)
    require(grid_digest(pilot, command.expected_return_revision_id, result) == command.expected_grid_sha256,
            "b07_stale")
    return result


def match_digest(handoff, unit, terms):
    return canonical_digest([handoff.identity_sha256, handoff.spec_sha256, unit, "VND", terms])


def _insert(owner, pilot, command, receipt, admitted, ref, prices, request_hash):
    db = owner.db
    scope = dict(organization_id=pilot.organization_id, project_id=pilot.project_id)
    header = ReferenceSet(**scope, id=uuid4(), group_id=pilot.group_id,
        group_revision=command.token.group_revision.id, slot_id=pilot.slot_id, supplier_id=pilot.supplier_id,
        document_id=ref.document_id, returned_revision_id=ref.revision_id,
        admitted_receipt_id=command.admitted_receipt_id, confirm_event_id=receipt.receipt_id,
        command_id=command.command_id, actor_id=owner.actor.actor_user_id, session_id=command.token.session_id,
        request_sha256=request_hash, sent_sha256=command.expected_sent_snapshot_sha256,
        grid_sha256=command.expected_grid_sha256, source_sha256=ref.sha256,
        receipt_sha256=receipt.receipt_sha256, line_count=len(prices), created_at=utc_now())
    owner.ledger.insert(header)
    db.flush()
    quotation = admitted["returned"]["quotation"]
    require(quotation["currency"] == "VND", "b07_currency")
    terms = canonical_digest(quotation["terms"])
    for row in quotation["lines"]:
        line = UUID(row["line_id"])
        binding = owner.authority.handoffs[line]
        owner.ledger.insert(ReferenceItem(**scope, set_id=header.id, line_id=line,
            match_sha256=match_digest(binding, row["unit"], terms), terms_sha256=terms,
            source_line_sha256=canonical_digest(row), canonical_asset_id=binding.canonical_asset_id,
            variant_id=binding.variant_id, technical_spec_version_id=binding.technical_spec_version_id,
            unit=row["unit"], currency="VND", unit_price_vnd=int(prices[str(line)])))
    db.flush()
    items = db.scalars(select(ReferenceItem).filter_by(**scope, set_id=header.id)).all()
    require({str(item.line_id): str(item.unit_price_vnd) for item in items} == prices, "b07_partial_write")
    return header


def _response(header, status, withdrawn=False):
    return dict(status=status, receipt_id=str(header.confirm_event_id), set_id=str(header.id),
                supplier_id=str(header.supplier_id), line_count=header.line_count,
                grid_sha256=header.grid_sha256, withdrawn=withdrawn)


def _replay(db, sets, pilot, command, digest, chain, withdrawn):
    """A committed receipt is historical. Never restore a withdrawn confirmation."""
    previous = db.scalar(sets.filter_by(command_id=command.command_id))
    if previous:
        require(previous.request_sha256 == digest and previous.actor_id == pilot.actor_user_id
                and previous.session_id == command.token.session_id and len(chain) == 4
                and str(previous.confirm_event_id) == chain[-1]["receipt_id"]
                and str(previous.command_id) == chain[-1]["command_id"]
                and previous.receipt_sha256 == chain[-1]["receipt_sha256"], "b07_conflict")
        return _response(previous, "REPLAYED", bool(withdrawn))
    return None


def confirm_supplier_prices(open_app, request, pilot, command: ConfirmSupplierPrices, *,
                            source_storage, candidate_store, return_store, document_ids=(), template_registry=None):
    require(isinstance(command, ConfirmSupplierPrices) and command.acknowledged is True
            and (command.token.session_id, command.group_id, command.slot_id)
            == (pilot.workbench_session_id, pilot.group_id, pilot.slot_id), "b07_scope")
    require(candidate_store.provider_kind in {"fake", "local"} and return_store.provider_kind in {"fake", "local"},
            "rt_c_synthetic_scope")
    required = frozenset({"rt_c:confirm_actual", "knowledge:update"})
    digest = canonical_digest(command.model_dump(mode="json"))
    ids = exchange._document_scope(pilot, document_ids)
    sets = select(ReferenceSet).filter_by(organization_id=pilot.organization_id, project_id=pilot.project_id)
    # Authenticate against current grants before looking up a lost acknowledgement.
    # New writes still require the full locked proposal CAS and a second replay check.
    with open_app() as db, db.begin():
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = recovery._identity(db, request, pilot, required=exchange.PROJECT_EDIT | required, mutation=True)
        chain, withdrawn = recovery._history(db, pilot)
        replay = _replay(db, sets, pilot, command, digest, chain, withdrawn)
        if replay:
            require_admission(db, (pilot.organization_id, pilot.project_id))
            independent, historical = _scope(db, request, actor, pilot.project_id, command.token.confirmation_id)
            if historical:
                authorize(db, request, pilot.project_id, workbench_id=pilot.workbench_session_id,
                          exact=actor, required=HISTORY_READ)
            authorize_origins(db, request, actor, (set(independent) | historical) - {pilot.project_id})
            fresh_session(db, request, actor)
            return replay
        require(len(chain) >= 3, "b07_admission")
        ref = recovery._return_ref(chain[2])
    if not pilot.source:
        ids = tuple(sorted((*ids, ref.document_id)))
    require(ref.revision_id == command.expected_return_revision_id and ref.document_id in ids
            and ref.document_id != pilot.candidate.document_id, "b07_revision")
    with proposal_owner(open_app, request, pilot.project_id, command, source_storage,
                        document_ids=ids, additional_permissions=required, b07=True) as owner:
        db = owner.db
        require((owner.actor.organization_id, owner.actor.actor_user_id) ==
                (pilot.organization_id, pilot.actor_user_id), "b07_actor")
        chain, withdrawn = recovery._history(db, pilot)
        require(len(chain) >= 3 and recovery._return_ref(chain[2]) == ref
                and chain[2]["receipt_id"] == str(command.admitted_receipt_id), "b07_stale")
        replay = _replay(db, sets, pilot, command, digest, chain, withdrawn)
        if replay:
            return replay
        require(not withdrawn, "b07_withdrawn")
        candidate, snapshot = exchange._candidate(owner, pilot, request, candidate_store)
        require(candidate == chain[2]["basis"]["candidate"], "b07_stale")
        prices = _grid(pilot, command, chain[2], snapshot)
        previous = db.scalar(sets.filter_by(group_id=pilot.group_id, slot_id=pilot.slot_id,
                             document_id=ref.document_id, returned_revision_id=ref.revision_id))
        if previous:
            require(previous.grid_sha256 == command.expected_grid_sha256 and len(chain) == 4
                    and previous.receipt_sha256 == chain[-1]["receipt_sha256"], "b07_conflict")
            # A new command cannot claim a current confirmation for a superseded return.
            units = {row["id"]: row["unit"] for row in snapshot["lines"]}
            require(exchange._read_return(db, pilot, ref, return_store, chain[1], units) == chain[2]["returned"],
                    "b07_stale")
            return _response(previous, "ALREADY_CONFIRMED")
        require(len(chain) == 3, "b07_legacy_confirmation")
        actual = exchange.ConfirmActual(action="ConfirmActual", command_id=command.command_id,
            token=command.token, admitted_receipt_id=command.admitted_receipt_id, acknowledged=True)
        receipt = exchange._apply_exchange(owner, request, pilot, actual, candidate_store, return_store,
                                           ref, template_registry)
        header = _insert(owner, pilot, command, receipt, chain[2], ref, prices, digest)
        units = {row["id"]: row["unit"] for row in snapshot["lines"]}
        require(exchange._read_return(db, pilot, ref, return_store, chain[1], units) == chain[2]["returned"]
                and exchange._candidate(owner, pilot, request, candidate_store)[0] == candidate, "b07_stale")
        return _response(header, "CONFIRMED")
