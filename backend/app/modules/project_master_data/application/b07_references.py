"""Read an authorized reference set from one consistent source snapshot."""
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select

from ..b07_models import ReferenceItem, ReferenceSet
from . import rt_c_recovery as recovery
from .asset_review_authority import canonical_digest
from .b07_commands import grid_digest, match_digest
from .b07_prices import confirmed_price_vnd
from .case_cutover_authority import CutoverError, authorize, read_project
from .nccq_authority import load_handoffs
from .nccq_history_authority import require
from .nccq_history_transactions import HISTORY_READ, fresh_session
from .supplier_group_authority import authorize_origins


def read_confirmed(db, pilot, chain):
    confirmed = chain[-1]
    scope = dict(organization_id=pilot.organization_id, project_id=pilot.project_id)
    header = db.scalar(select(ReferenceSet).filter_by(**scope, confirm_event_id=UUID(confirmed["receipt_id"])))
    if header is None:
        return []
    ref = recovery._return_ref(confirmed)
    require(header.receipt_sha256 == confirmed["receipt_sha256"] and header.source_sha256 == ref.sha256
            and header.returned_revision_id == ref.revision_id and header.document_id == ref.document_id
            and header.supplier_id == pilot.supplier_id and header.slot_id == pilot.slot_id
            and header.group_id == pilot.group_id and str(header.command_id) == confirmed["command_id"]
            and str(header.admitted_receipt_id) == chain[2]["receipt_id"]
            and header.sent_sha256 == confirmed["basis"]["candidate"]["snapshot_sha256"], "b07_header")
    quotation = confirmed["returned"]["quotation"]
    lines = {row["line_id"]: row for row in quotation["lines"]}
    items = db.scalars(select(ReferenceItem).filter_by(**scope, set_id=header.id)
                       .order_by(ReferenceItem.line_id)).all()
    require(len(items) == header.line_count == len(lines)
            and set(lines) == {str(item.line_id) for item in items}, "b07_incomplete")
    bindings, _ = load_handoffs(db, tuple(scope.values()), UUID(confirmed["basis"]["work_confirmation_id"]))
    for item in items:
        row = lines[str(item.line_id)]
        binding = bindings[item.line_id]
        require(item.source_line_sha256 == canonical_digest(row) and item.unit == row["unit"]
                and item.unit_price_vnd == confirmed_price_vnd(row["unit_price_vnd"])
                and item.terms_sha256 == canonical_digest(quotation["terms"])
                and item.match_sha256 == match_digest(binding, item.unit, item.terms_sha256)
                and (item.canonical_asset_id, item.variant_id, item.technical_spec_version_id) ==
                (binding.canonical_asset_id, binding.variant_id, binding.technical_spec_version_id), "b07_item")
    require(header.grid_sha256 == grid_digest(pilot, ref.revision_id,
            {str(i.line_id): str(i.unit_price_vnd) for i in items}), "b07_grid")
    return items


@dataclass(frozen=True)
class ReferenceTarget:
    """Exact identity resolved by the destination owner, never a client-supplied name."""
    project_id: UUID
    supplier_id: UUID
    canonical_asset_id: UUID
    variant_id: UUID | None
    technical_spec_version_id: UUID | None
    unit: str
    currency: str
    terms_sha256: str

    def accepts(self, pilot, item):
        return (self.canonical_asset_id is not None and self.supplier_id == pilot.supplier_id
                and self.canonical_asset_id == item.canonical_asset_id and self.variant_id == item.variant_id
                and self.technical_spec_version_id == item.technical_spec_version_id
                and self.unit == item.unit and self.currency == item.currency and self.terms_sha256 == item.terms_sha256)


def list_supplier_price_references(open_app, request, pilot, destination_project_id, *,
                                   source_storage, candidate_store, return_store, document_ids=(),
                                   template_registry=None, target: ReferenceTarget | None = None):
    """pilot is resolved by the isolated server adapter. Never accept a permit from the browser."""
    with open_app() as db, db.begin():
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = authorize(db, request, destination_project_id, workbench_id=None, required=HISTORY_READ)
        if actor.organization_id != pilot.organization_id:
            raise CutoverError(404, "cutover_project_unavailable")
        read_project(db, actor.organization_id, destination_project_id)
        authorize_origins(db, request, actor, [pilot.project_id])
        chain, withdrawal = recovery._history(db, pilot)
        if withdrawal or len(chain) != 4:
            return []
        view = recovery._authorized_view(db, request, pilot, source_storage, candidate_store, return_store,
                                         document_ids, template_registry, actor)
        if view.stage != "ConfirmActual" or not view.actual_coverage or view.held_lines:
            return []
        items = read_confirmed(db, pilot, chain)
        # Explicit supplier history is visible for NEW lines. A line-specific suggestion
        # requires an independent exact target and never falls back to that history.
        if target is not None:
            require(target.project_id == destination_project_id, "b07_target")
            items = [item for item in items if target.accepts(pilot, item)]
        fresh_session(db, request, actor)
        return [dict(reference_id=str(item.set_id), line_id=str(item.line_id),
                     supplier_id=str(pilot.supplier_id), unit_price_vnd=str(item.unit_price_vnd),
                     unit=item.unit, source_kind="CONFIRMED_NCC", label="Giá NCC đã xác nhận")
                for item in items]
