"""Read a verified Vietnamese report snapshot. The caller owns row and issuer resolution."""
from dataclasses import dataclass
from hashlib import sha256
import re
import unicodedata
from uuid import UUID

from app.modules.document_engine_intelligence.application.dossier_extraction_service import parse_docx_bytes
from app.modules.excel_import.models import DossierBundle, DossierExtractedRow
from ..nccq_history_models import NccqHistoricalResult
from .b07_prices import report_display_vnd
from .case_cutover_authority import authorize, read_project
from ..models import ProjectAssetLine, Supplier, Unit
from .nccq_history_authority import _source_chain, require, scoped_one
from .nccq_history_transactions import HISTORY_READ, fresh_session
from .price_work_authority import unavailable


@dataclass(frozen=True)
class ReportBinding:
    revision_id: UUID
    checksum: str
    table_index: int
    row_index: int
    row_fingerprint: str
    line_id: UUID
    issuer_id: UUID
    column_heading: str
    unit: str


def displayed_supplier_price(data: bytes, binding: ReportBinding):
    """Accept only an exact column selected from an authorized supplier mapping."""
    require(sha256(data).hexdigest() == binding.checksum, "b07_report_changed")
    return _displayed(parse_docx_bytes(data), binding)


def _heading(value):
    decomposed = unicodedata.normalize("NFKD", str(value).casefold().replace("đ", "d"))
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in decomposed if not unicodedata.combining(c))))


def _displayed(parsed, binding):
    table = next((t for t in parsed.tables if t.table_index == binding.table_index), None)
    require(table is not None and table.rows and table.rows[0].is_header, "b07_report_table")
    row = next((r for r in table.rows if r.row_index == binding.row_index and not r.is_header), None)
    require(row is not None and row.content_fingerprint_sha256 == binding.row_fingerprint, "b07_report_row")
    headings = [cell["value"] for cell in table.rows[0].cells]
    key = binding.column_heading
    normalized = _heading(key)
    require(normalized not in {"", "dvt", "so luong", "tien te", "stt", "thanh tien"}
            and " tham dinh " not in f" {normalized} "
            and sum(_heading(h) == normalized for h in headings) == 1
            and headings.count(key) == 1 and len(row.cells) == len(headings), "b07_report_issuer")
    for column, expected in (("ĐVT", binding.unit), ("Tiền tệ", "VND")):
        require(headings.count(column) == 1 and row.cells[headings.index(column)]["value"] == expected,
                "b07_report_unit")
    cell = row.cells[headings.index(key)]
    try:
        amount = report_display_vnd(cell["value"])
    except ValueError:
        unavailable("b07_report_display_required")
    return dict(reference_id=str(binding.revision_id), line_id=str(binding.line_id),
                supplier_id=str(binding.issuer_id), unit_price_vnd=str(amount), unit=binding.unit,
                source_kind="REPORT", label="Giá hiển thị trên Báo cáo cũ", locator=cell["locator"],
                source_sha256=binding.checksum, row_fingerprint=binding.row_fingerprint)


def read_report_reference(open_app, request, destination_id, source_id, *, storage,
                          bundle_id, snapshot_id, row_id, binding: ReportBinding):
    """Only the server's approved alignment supplies the issuer and line binding."""
    with open_app() as db, db.begin():
        db.connection().exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        actor = authorize(db, request, destination_id, workbench_id=None, required=HISTORY_READ)
        read_project(db, actor.organization_id, destination_id)
        authorize(db, request, source_id, workbench_id=None, required=HISTORY_READ, exact=actor)
        project = read_project(db, actor.organization_id, source_id)
        supplier = scoped_one(db, Supplier, id=binding.issuer_id, organization_id=actor.organization_id)
        line = scoped_one(db, ProjectAssetLine, project_id=source_id, id=binding.line_id)
        require(supplier is not None and line is not None and line.unit_id is not None,
                "b07_report_mapping")
        # The accepted result binds the aligned DOCX row to the project line.
        # Its appraisal amount is never used as a supplier quote.
        mapping = scoped_one(db, NccqHistoricalResult, organization_id=actor.organization_id,
                             project_id=source_id, origin_line_id=line.id, bundle_id=bundle_id,
                             final_result_row_id=row_id, report_source_id=binding.revision_id)
        require(mapping is not None and binding.column_heading in (supplier.legal_name, supplier.display_name),
                "b07_report_mapping")
        unit = db.get(Unit, line.unit_id)
        require(unit is not None and binding.unit in (unit.code, unit.display_name), "b07_report_unit")
        bundle = scoped_one(db, DossierBundle, id=bundle_id, project_id=source_id,
                            organization_id=actor.organization_id, customer_id=project.customer_id)
        require(bundle is not None, "b07_report_scope")
        scope = dict(organization_id=actor.organization_id, dossier_bundle_id=bundle.id)
        row = scoped_one(db, DossierExtractedRow, **scope, id=row_id)
        require(row is not None and not row.is_header and row.row_index == binding.row_index
                and row.content_fingerprint_sha256 == binding.row_fingerprint, "b07_report_row")
        source, extraction, table = _source_chain(db, scope, row, snapshot_id, "final_appraisal_report")
        require(source.id == binding.revision_id and source.checksum_sha256 == binding.checksum
                and table.table_index == binding.table_index, "b07_report_changed")
        data, _ = storage.read(source)
        parsed = parse_docx_bytes(data)
        require(parsed.extraction_digest_sha256 == extraction.extraction_digest_sha256, "b07_report_changed")
        require(sha256(data).hexdigest() == binding.checksum, "b07_report_changed")
        result = _displayed(parsed, binding)
        fresh_session(db, request, actor)
        return result
