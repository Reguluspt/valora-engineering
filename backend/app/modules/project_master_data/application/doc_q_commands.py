"""Isolated DOC-Q quotation candidate command with injected template custody."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, Inexact, InvalidOperation, ROUND_HALF_UP, Rounded, localcontext
from typing import Literal, Protocol
from uuid import UUID

from fastapi import HTTPException
from lxml import etree
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import log_audit_event, sanitize_payload
from app.db.mixins import utc_now
from app.modules.document_workspace.application import document_storage_service as storage_service
from app.modules.document_workspace.domain.document_blob_store import (
    BlobReadStatus,
    ChecksumVerificationStatus,
    CleanupStatus,
    CreateImmutableStatus,
    DocumentBlobStore,
    ObjectObservationStatus,
)
from app.modules.document_workspace.models import (
    DocumentRecord,
    DocumentRevision,
    DocumentRevisionCurrentHead,
    DocumentStorageCandidate,
    DocumentStorageExecutionIntent,
    DocumentStorageExecutionState,
    StorageObjectBinding,
)
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.application.case_cutover_authority import CutoverIdentity, authorize
from app.modules.project_master_data.application.nccq_commands import prepare_quote_data_snapshot, quote_data_snapshot
from app.modules.project_master_data.application.nccq_transactions import resolve_proposal
from app.modules.project_master_data.application.nccq_history_transactions import PROJECT_EDIT
from app.modules.project_master_data.application.supplier_quote_source import run_storage
from app.modules.project_master_data.models import AuditEvent, Project, User
from app.modules.project_master_data.nccq_proposal_schemas import ClosedModel, QuoteDataSnapshot

DOCQ_CANDIDATE_CONTRACT = "doc-q-quote-candidate-v1"
DOCQ_V3 = "doc-q-quote-candidate-v3"
DOCQ_V3_RECEIPT = "docq-quote-candidate-receipt-v3"
DOCQ_V3_SOURCE = "312c104f35121abb8d41d34d2deee309045607df73f60af0bc18fb0742367331"
DOCQ_RECEIPT_SCHEMA = "docq-quote-candidate-receipt-v1"
DOCQ_RECEIPT_EVENT = "DOCQ_QUOTE_CANDIDATE_RECORDED"
DOCQ_DOCUMENT_TYPE = "supplier_quote_candidate"
DOCQ_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCQ_GENERATOR_VERSION = "docq-thien-thanh-candidate-v1"
DOCQ_STORAGE_PROFILE_ID = "docq-isolated"
DOCQ_CONTAINER_NAME = "valora-docq-candidates"
DOCQ_RETENTION_POLICY_CODE = "docq-quote-candidate-10y-v1"
DOCQ_TEMPLATE_STATUS_APPROVED = "approved"
DOCQ_PILOT_COMPANY_CODE = "DOCQ-PILOT-THIEN-THANH"
DOCQ_MAX_TEMPLATE_BYTES = 10 * 1024 * 1024
DOCQ_PLACEHOLDER_KEYS = (
    "SUPPLIER", "RECIPIENT", "STT", "NAME", "SPEC", "UNIT", "QTY", "PRICE", "AMOUNT", "TOTAL",
)
DOCQ_FIELD_MAPPING = {
    "SUPPLIER": "snapshot.supplier.display_name or snapshot.supplier.name",
    "RECIPIENT": "snapshot.customer.name",
    "STT": "one-based line ordinal",
    "NAME": "snapshot.lines[].name",
    "SPEC": "snapshot.lines[].specification",
    "UNIT": "snapshot.lines[].unit",
    "QTY": "exact Decimal snapshot.lines[].quantity",
    "PRICE": "dot-grouped VND snapshot.lines[].proposal.amount_vnd",
    "AMOUNT": "exact Decimal quantity * price, dot-grouped VND",
    "TOTAL": "sum of exact line totals, dot-grouped VND",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _reject(code: str, status: int = 409):
    raise HTTPException(status_code=status, detail={"error_code": code})


def _require(condition, code: str, status: int = 409):
    if not condition:
        _reject(code, status)


class QuoteCandidateCommand(ClosedModel):
    """Closed caller input: identifiers only, never mapping or company binding."""

    contract_version: Literal["doc-q-quote-candidate-v1", "doc-q-quote-candidate-v3"]
    command_id: UUID
    workbench_session_id: UUID
    group_id: UUID
    slot_id: UUID
    template_version_id: UUID


@dataclass(frozen=True)
class ApprovedTemplateVersion:
    organization_id: UUID
    template_version_id: UUID
    supplier_id: UUID
    status: str
    company_code: str
    source_reference_sha256: str
    content_sha256: str
    byte_length: int
    media_type: str
    snapshot_sha256: str


def template_version_snapshot(version: ApprovedTemplateVersion) -> dict:
    return {
        "version": 1,
        "organization_id": str(version.organization_id),
        "template_version_id": str(version.template_version_id),
        "supplier_id": str(version.supplier_id),
        "status": version.status,
        "company_code": version.company_code,
        "media_type": version.media_type,
        "source_reference_sha256": version.source_reference_sha256,
        "content_sha256": version.content_sha256,
        "byte_length": version.byte_length,
    }


def template_version_snapshot_sha256(version: ApprovedTemplateVersion) -> str:
    return canonical_digest(template_version_snapshot(version))


def build_approved_template_version(
    *,
    organization_id: UUID,
    template_version_id: UUID,
    supplier_id: UUID,
    status: str,
    company_code: str,
    source_reference_sha256: str,
    content_sha256: str,
    byte_length: int,
    media_type: str = DOCQ_MEDIA_TYPE,
) -> ApprovedTemplateVersion:
    unsigned = ApprovedTemplateVersion(
        organization_id=organization_id,
        template_version_id=template_version_id,
        supplier_id=supplier_id,
        status=status,
        company_code=company_code,
        source_reference_sha256=source_reference_sha256,
        content_sha256=content_sha256,
        byte_length=byte_length,
        media_type=media_type,
        snapshot_sha256="",
    )
    return ApprovedTemplateVersion(
        organization_id=organization_id,
        template_version_id=template_version_id,
        supplier_id=supplier_id,
        status=status,
        company_code=company_code,
        source_reference_sha256=source_reference_sha256,
        content_sha256=content_sha256,
        byte_length=byte_length,
        media_type=media_type,
        snapshot_sha256=template_version_snapshot_sha256(unsigned),
    )


class TemplateVersionRegistry(Protocol):
    """Trusted injected tenant registry and template-byte custody boundary."""

    def resolve_approved_template_version(
        self, *, organization_id: UUID, template_version_id: UUID
    ) -> ApprovedTemplateVersion | None: ...

    def read_template_bytes(self, *, version: ApprovedTemplateVersion) -> bytes: ...


@dataclass(frozen=True)
class QuoteRenderRow:
    serial: int
    name: str
    specification: str
    unit: str
    quantity: str
    price: str
    amount: str


@dataclass(frozen=True)
class QuoteRenderValues:
    supplier: str
    recipient: str
    rows: tuple[QuoteRenderRow, ...]
    total: str


@dataclass(frozen=True)
class QuoteRenderManifest:
    values: QuoteRenderValues
    line_count: int
    preparation_digest_sha256: str
    decimal_snapshot: dict | None = None


@dataclass(frozen=True)
class SyntheticSource:
    """Server-owned, hash-pinned fixture. The command carries only identifiers."""

    content: bytes
    case_id: str
    slot_id: UUID

    def selection(self):
        _require(hashlib.sha256(self.content).hexdigest() == DOCQ_V3_SOURCE, "docq_source_changed")
        source = json.loads(self.content)
        case = next((item for item in source["cases"] if item["case_id"] == self.case_id), None)
        _require(case is not None, "docq_case_unavailable")
        slot = next((item for item in case["slots"] if item["slot_id"] == str(self.slot_id)), None)
        _require(slot is not None, "docq_slot_unavailable")
        company = next(item for item in source["companies"] if item["supplier_id"] == slot["supplier_id"])
        _require(all(slot[k] == company[k] for k in ("template_version_id", "template_sha256")),
                 "docq_template_identity_mismatch")
        return case, slot, company

    def check_scope(self, identity, project_id, command):
        case, slot, company = self.selection()
        _require((str(identity.organization_id), str(identity.actor_user_id), str(project_id),
                  str(command.workbench_session_id), str(command.group_id), str(command.slot_id),
                  str(command.template_version_id)) ==
                 (case["tenant_id"], case["operator_id"], case["project_id"], case["session_id"],
                  case["group_id"], slot["slot_id"], company["template_version_id"]), "docq_source_scope_mismatch")


_POSITIVE = re.compile(r"(?:[1-9][0-9]{0,17}|(?:0|[1-9][0-9]{0,17})\.[0-9]{0,17}[1-9])")


def positive_decimal(value):
    _require(isinstance(value, str) and _POSITIVE.fullmatch(value), "docq_decimal_invalid")
    return Decimal(value)


def reported_decimal(value):
    # A product of two 18+18 inputs can have 36 fractional digits.
    # Summing 150 such products can add three integer digits.
    _require(isinstance(value, str) and re.fullmatch(
        r"(?:[1-9][0-9]{0,38}|(?:0|[1-9][0-9]{0,38})\.[0-9]{0,35}[1-9])", value), "docq_decimal_invalid")
    return Decimal(value)


def canonical_decimal(value):
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def display_vnd(value):
    return _format_vnd(int(value.to_integral_value(rounding=ROUND_HALF_UP)))


def display_stt(value):
    return f"{value:02d}"


def display_quantity(value):
    text = canonical_decimal(value)
    integer, dot, fraction = text.partition(".")
    grouped = f"{int(integer):,}".replace(",", ".")
    return f"{grouped},{fraction}" if dot else grouped


def decimal_quote(lines, prices):
    """Keep exact products and total separate from their printed representations."""
    _require(1 <= len(lines) <= 150 and len(prices) == len(lines)
             and set(prices) == {row["line_id"] for row in lines}, "docq_decimal_line_set")
    rows = []
    with localcontext() as context:
        context.prec = 96
        context.traps[Inexact] = context.traps[Rounded] = True
        total = Decimal(0)
        for line in lines:
            price = positive_decimal(prices[line["line_id"]])
            quantity = positive_decimal(line["quantity"])
            amount = price * quantity
            total += amount
            row = {**line, "unit_vnd": canonical_decimal(price), "amount_vnd": canonical_decimal(amount),
                   "quantity_display": display_quantity(quantity), "unit_display": display_vnd(price),
                   "amount_display": display_vnd(amount)}
            if "stt" in line:
                row["stt_display"] = display_stt(line["stt"])
            rows.append(row)
    return {"lines": rows, "total_vnd": canonical_decimal(total), "total_display": display_vnd(total)}


def _audit_mapping(company):
    # The common audit sanitizer reserves every field containing "key".
    return {("company_code" if field == "issuer_key" else field): value for field, value in company.items()}


def _decimal_snapshot(source, snapshot):
    case, slot, company = source.selection()
    _require(str(snapshot.supplier.id) == slot["supplier_id"] and snapshot.preparation.epoch == case["policy_epoch"],
             "docq_source_scope_mismatch")
    official = {str(row.id): row for row in snapshot.lines}
    _require(set(official) == {row["line_id"] for row in case["lines"]}, "docq_decimal_line_set")
    for row in case["lines"]:
        line = official[row["line_id"]]
        _require((line.name, line.specification, line.unit, canonical_decimal(Decimal(line.quantity))) ==
                 (row["name"], row["spec"], row["unit"], row["quantity"]), "docq_source_line_changed")
    quote = decimal_quote(case["lines"], {row["line_id"]: row["proposal_unit_vnd"] for row in slot["lines"]})
    return {"schema": "docq-decimal-snapshot-v3", "case_id": case["case_id"], "source_sha256": DOCQ_V3_SOURCE,
            "source_revision": 3, "mapping": _audit_mapping(company), "terms": slot["terms"], "rounding": "ROUND_HALF_UP",
            "preparation": snapshot.preparation.model_dump(mode="json"), **quote}


def _required_text(value: str | None, code: str) -> str:
    _require(isinstance(value, str) and bool(value.strip()), code)
    result = value.strip()
    _require("{{" not in result and "}}" not in result, code + "_invalid")
    return result


def _format_vnd(value: int) -> str:
    _require(isinstance(value, int) and value >= 0, "docq_vnd_invalid")
    return f"{value:,}".replace(",", ".")


def _format_quantity(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _exact_decimal(value: str, code: str) -> Decimal:
    _require(isinstance(value, str) and value == value.strip() and bool(value), code)
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        _reject(code)
    _require(parsed.is_finite() and parsed > 0, code)
    return parsed


def _prepare_render_manifest(snapshot: QuoteDataSnapshot) -> QuoteRenderManifest:
    _require(snapshot.actual_coverage == 0, "docq_coverage_invalid")
    display = snapshot.supplier.display_name
    supplier = (
        _required_text(display, "docq_required_supplier")
        if isinstance(display, str) and display.strip()
        else _required_text(snapshot.supplier.name, "docq_required_supplier")
    )
    recipient = _required_text(snapshot.customer.name, "docq_required_recipient")
    rows: list[QuoteRenderRow] = []
    total = 0
    for serial, line in enumerate(snapshot.lines, start=1):
        _require(line.proposal.slot_id == snapshot.slot_id, "docq_line_slot_mismatch")
        _require(line.proposal.supplier_id == snapshot.supplier.id, "docq_line_supplier_mismatch")
        _require(line.proposal.fillable is True, "docq_line_not_fillable")
        name = _required_text(line.name, "docq_required_line_name")
        specification = _required_text(line.specification, "docq_required_line_specification")
        unit = _required_text(line.unit, "docq_required_line_unit")
        quantity = _exact_decimal(line.quantity, "docq_invalid_quantity")
        price = _exact_decimal(line.proposal.amount_vnd, "docq_invalid_unit_price")
        _require(price == price.to_integral_value(), "docq_fractional_vnd")
        precision = max(50, len(quantity.as_tuple().digits) + len(price.as_tuple().digits) + 10)
        with localcontext() as context:
            context.prec = precision
            amount = quantity * price
        _require(amount.is_finite() and amount > 0, "docq_invalid_line_total")
        _require(amount == amount.to_integral_value(), "docq_fractional_vnd")
        line_total = int(amount)
        total += line_total
        rows.append(
            QuoteRenderRow(
                serial=serial,
                name=name,
                specification=specification,
                unit=unit,
                quantity=_format_quantity(quantity),
                price=_format_vnd(int(price)),
                amount=_format_vnd(line_total),
            )
        )
    _require(bool(rows), "docq_lines_required")
    return QuoteRenderManifest(
        values=QuoteRenderValues(
            supplier=supplier,
            recipient=recipient,
            rows=tuple(rows),
            total=_format_vnd(total),
        ),
        line_count=len(rows),
        preparation_digest_sha256=canonical_digest(snapshot.preparation.model_dump(mode="json")),
    )


def _w(tag: str) -> str:
    return f"{{{_W_NS}}}{tag}"


def _all_text_elements(root) -> list:
    return list(root.findall(f".//{_w('t')}"))


def _replace_in_text_elements(elements, replacements: dict[str, str]):
    for element in elements:
        if element.text is None:
            continue
        text = element.text
        for key, value in replacements.items():
            text = text.replace("{{" + key + "}}", value)
        element.text = text


def _template_placeholders(root) -> tuple[str, ...]:
    texts = "".join(element.text or "" for element in _all_text_elements(root))
    return tuple(match.group(1) for match in _PLACEHOLDER_RE.finditer(texts))


def _parse_docx_document(template_bytes: bytes, *, template_shape: bool = False):
    try:
        with zipfile.ZipFile(io.BytesIO(template_bytes)) as archive:
            names = archive.namelist()
            _require("word/document.xml" in names, "docq_template_structure_invalid")
            xml_bytes = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError):
        _reject("docq_template_structure_invalid")
    try:
        root = etree.fromstring(xml_bytes)
    except etree.XMLSyntaxError:
        _reject("docq_template_structure_invalid")
    _require(root.tag == _w("document"), "docq_template_structure_invalid")
    body = root.find(_w("body"))
    _require(body is not None, "docq_template_structure_invalid")
    tables = body.findall(_w("tbl"))
    _require(len(tables) == 1, "docq_template_structure_invalid")
    rows = tables[0].findall(_w("tr"))
    if template_shape:
        _require(len(rows) == 3, "docq_template_structure_invalid")
    return root, body, tables[0], rows


def _ensure_repeat_header(header_row):
    tr_pr = header_row.find(_w("trPr"))
    if tr_pr is None:
        tr_pr = etree.Element(_w("trPr"))
        header_row.insert(0, tr_pr)
    if tr_pr.find(_w("tblHeader")) is None:
        tr_pr.append(etree.Element(_w("tblHeader")))


def _rewrite_document_zip(template_bytes: bytes, document_xml: bytes) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(template_bytes)) as source:
        with zipfile.ZipFile(output, "w") as target:
            for info in source.infolist():
                content = document_xml if info.filename == "word/document.xml" else source.read(info.filename)
                clone = zipfile.ZipInfo(filename=info.filename, date_time=info.date_time)
                clone.compress_type = info.compress_type
                clone.external_attr = info.external_attr
                clone.internal_attr = info.internal_attr
                clone.create_system = info.create_system
                clone.comment = info.comment
                clone.extra = info.extra
                target.writestr(clone, content)
    return output.getvalue()


def render_quote_candidate_docx(template_bytes: bytes, values: QuoteRenderValues) -> bytes:
    """Deterministic DOCX fill: clone the fixture row, repeat header, preserve layout."""
    root, _body, table, template_rows = _parse_docx_document(template_bytes, template_shape=True)
    _require(
        tuple(_template_placeholders(root)) == DOCQ_PLACEHOLDER_KEYS,
        "docq_template_placeholders_invalid",
    )
    header_row, data_row, _total_row = template_rows
    data_template = copy.deepcopy(data_row)
    data_index = list(table).index(data_row)
    table.remove(data_row)
    for offset, row in enumerate(values.rows):
        clone = copy.deepcopy(data_template)
        replacements = {
            "STT": str(row.serial),
            "NAME": row.name,
            "SPEC": row.specification,
            "UNIT": row.unit,
            "QTY": row.quantity,
            "PRICE": row.price,
            "AMOUNT": row.amount,
        }
        _replace_in_text_elements(_all_text_elements(clone), replacements)
        table.insert(data_index + offset, clone)
    _replace_in_text_elements(
        _all_text_elements(root),
        {"SUPPLIER": values.supplier, "RECIPIENT": values.recipient, "TOTAL": values.total},
    )
    _ensure_repeat_header(header_row)
    _require(not any("{{" in (element.text or "") or "}}" in (element.text or "")
                     for element in _all_text_elements(root)), "docq_placeholder_unresolved")
    document_xml = etree.tostring(
        root, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    output = _rewrite_document_zip(template_bytes, document_xml)
    verify_rendered_quote_docx(template_bytes, output, values)
    return output


def verify_rendered_quote_docx(
    template_bytes: bytes, rendered_bytes: bytes, values: QuoteRenderValues
) -> None:
    root, _body, _table, rows = _parse_docx_document(rendered_bytes)
    _require(len(rows) == len(values.rows) + 2, "docq_render_row_count_invalid")
    header_row, *data_and_total = rows
    total_row = data_and_total[-1]
    data_rows = data_and_total[:-1]
    tr_pr = header_row.find(_w("trPr"))
    _require(tr_pr is not None and tr_pr.find(_w("tblHeader")) is not None,
             "docq_header_repeat_missing")
    _require(not any("{{" in (element.text or "") or "}}" in (element.text or "")
                     for element in _all_text_elements(root)), "docq_placeholder_unresolved")
    for expected, row in zip(values.rows, data_rows, strict=True):
        texts = [
            "".join(element.text or "" for element in cell.findall(f".//{_w('t')}"))
            for cell in row.findall(_w("tc"))
        ]
        _require(
            texts == [
                str(expected.serial), expected.name, expected.specification, expected.unit,
                expected.quantity, expected.price, expected.amount,
            ],
            "docq_render_row_invalid",
        )
    total_texts = [
        "".join(element.text or "" for element in cell.findall(f".//{_w('t')}"))
        for cell in total_row.findall(_w("tc"))
    ]
    _require(total_texts[-1] == values.total, "docq_render_total_invalid")
    with zipfile.ZipFile(io.BytesIO(template_bytes)) as source, zipfile.ZipFile(
        io.BytesIO(rendered_bytes)
    ) as rendered:
        source_names = source.namelist()
        _require(rendered.namelist() == source_names, "docq_render_package_changed")
        for name in source_names:
            if name != "word/document.xml":
                _require(rendered.read(name) == source.read(name), "docq_render_package_changed")


def render_synthetic_docx(template_bytes, quote):
    company = quote["mapping"]
    _require(hashlib.sha256(template_bytes).hexdigest() == company["template_sha256"], "docq_template_byte_hash_mismatch")
    with zipfile.ZipFile(io.BytesIO(template_bytes)) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    body = root.find(_w("body"))
    table = body.findall(_w("tbl"))[company["table_index"]]
    rows = table.findall(_w("tr"))
    prototypes = [rows[index] for index in company["repeat_rows"]]
    fields = {"STT", "NAME", "SPEC", "UNIT", "QTY", "PRICE", "AMOUNT"}
    terms = quote["terms"]
    _require(set(terms) == {"TAX", "TRANSPORT", "INSTALLATION"} and all(value.strip() for value in terms.values()),
             "docq_conditions_required")
    mapped = set()
    for locator in company["locators"]:
        field = locator["field"]
        element = _all_text_elements(body[locator["body_index"]])[locator["text_index"]]
        _require(element.text.count("{{" + field + "}}") == 1, "docq_mapping_invalid")
        mapped.add((element, field))
    _require(len(mapped) == 18 and len(_template_placeholders(root)) == 18,
             "docq_mapping_invalid")
    _require(_template_placeholders(rows[company["total_row_index"]]) == ("TOTAL",), "docq_mapping_invalid")
    _ensure_repeat_header(rows[0])
    for section, prototype in enumerate(prototypes):
        _require(set(_template_placeholders(prototype)) == fields, "docq_mapping_invalid")
        for line in quote["lines"]:
            if line["section"] != section:
                continue
            clone = copy.deepcopy(prototype)
            values = {"STT": line["stt_display"], "NAME": line["name"], "SPEC": line["spec"],
                      "UNIT": line["unit"], "QTY": line["quantity_display"], "PRICE": line["unit_display"],
                      "AMOUNT": line["amount_display"]}
            _replace_in_text_elements(_all_text_elements(clone), values)
            for element in _all_text_elements(clone):
                if element.text and "\n" in element.text:
                    first, *rest = element.text.split("\n")
                    element.text = first
                    for part in rest:
                        element.addnext(etree.Element(_w("br")))
                        element = element.getnext()
                        element.addnext(etree.Element(_w("t")))
                        element = element.getnext()
                        element.text = part
            prototype.addprevious(clone)
        table.remove(prototype)
    _replace_in_text_elements(_all_text_elements(root), {**terms, "TOTAL": quote["total_display"]})
    _require(not _template_placeholders(root) and len(table.findall(_w("tr"))) == 4 + len(quote["lines"]),
             "docq_render_invalid")
    return _rewrite_document_zip(template_bytes, etree.tostring(root, encoding="UTF-8", xml_declaration=True))


def _bind_snapshot(
    snapshot_data: dict, command: QuoteCandidateCommand, identity: CutoverIdentity, project: Project
) -> QuoteDataSnapshot:
    try:
        snapshot = QuoteDataSnapshot.model_validate(snapshot_data)
    except ValidationError:
        _reject("docq_snapshot_invalid")
    dumped = snapshot.model_dump(mode="json", exclude_unset=True)
    claimed = dumped.pop("snapshot_sha256", None)
    _require(claimed == snapshot.snapshot_sha256, "docq_snapshot_digest_mismatch")
    _require(canonical_digest(dumped) == claimed, "docq_snapshot_digest_mismatch")
    _require(snapshot.organization_id == identity.organization_id, "docq_snapshot_tenant_mismatch")
    _require(
        snapshot.project.id == project.id
        and snapshot.project.version == project.row_version,
        "docq_snapshot_project_stale",
    )
    _require(
        project.customer_id is not None and snapshot.customer.id == project.customer_id,
        "docq_snapshot_customer_mismatch",
    )
    _require(
        snapshot.group_id == command.group_id and snapshot.slot_id == command.slot_id,
        "docq_snapshot_selection_mismatch",
    )
    token = snapshot.preparation
    _require(
        token.session_id == command.workbench_session_id == identity.workbench_session_id,
        "docq_preparation_session_mismatch",
    )
    _require(
        token.auth_incarnation_sha256 == identity.auth_incarnation_sha256,
        "docq_preparation_auth_mismatch",
    )
    _require(
        token.session_row_version == identity.workbench_row_version,
        "docq_preparation_session_stale",
    )
    _require(
        token.project_row_version == project.row_version == snapshot.project.version,
        "docq_preparation_project_stale",
    )
    _require(snapshot.actual_coverage == 0, "docq_coverage_invalid")
    for line in snapshot.lines:
        _require(line.proposal.slot_id == snapshot.slot_id, "docq_line_slot_mismatch")
        _require(line.proposal.supplier_id == snapshot.supplier.id, "docq_line_supplier_mismatch")
        _require(line.proposal.fillable is True, "docq_line_not_fillable")
    return snapshot


def _resolve_template(
    registry: TemplateVersionRegistry,
    *,
    organization_id: UUID,
    template_version_id: UUID,
    supplier_id: UUID,
    source: SyntheticSource | None = None,
) -> ApprovedTemplateVersion:
    version = registry.resolve_approved_template_version(
        organization_id=organization_id, template_version_id=template_version_id
    )
    _require(version is not None, "docq_template_version_unavailable", 404)
    _require(version.organization_id == organization_id, "docq_template_tenant_mismatch")
    _require(version.template_version_id == template_version_id, "docq_template_identity_mismatch")
    _require(version.status == DOCQ_TEMPLATE_STATUS_APPROVED, "docq_template_not_approved")
    _require(version.supplier_id == supplier_id, "docq_template_supplier_mismatch")
    if source:
        _, _, company = source.selection()
        _require(version.company_code == company["issuer_key"] and version.content_sha256 == company["template_sha256"]
                 and version.source_reference_sha256 == DOCQ_V3_SOURCE, "docq_template_company_mismatch")
    else:
        _require(version.company_code == DOCQ_PILOT_COMPANY_CODE, "docq_template_company_mismatch")
    _require(version.media_type == DOCQ_MEDIA_TYPE, "docq_template_media_invalid")
    _require(
        isinstance(version.source_reference_sha256, str)
        and bool(_SHA256_RE.fullmatch(version.source_reference_sha256))
        and isinstance(version.content_sha256, str)
        and bool(_SHA256_RE.fullmatch(version.content_sha256)),
        "docq_template_hash_invalid",
    )
    _require(
        version.snapshot_sha256 == template_version_snapshot_sha256(version),
        "docq_template_snapshot_mismatch",
    )
    _require(0 < version.byte_length <= DOCQ_MAX_TEMPLATE_BYTES, "docq_template_size_invalid")
    return version


def _read_template_bytes(
    registry: TemplateVersionRegistry, version: ApprovedTemplateVersion
) -> bytes:
    content = registry.read_template_bytes(version=version)
    _require(
        isinstance(content, bytes) and len(content) == version.byte_length,
        "docq_template_byte_length_mismatch",
    )
    _require(
        hashlib.sha256(content).hexdigest() == version.content_sha256,
        "docq_template_byte_hash_mismatch",
    )
    return content


def _ten_year_floor(value: datetime) -> datetime:
    try:
        return value.replace(year=value.year + 10)
    except ValueError:
        return value.replace(year=value.year + 10, day=28)


def _receipt_body(
    *,
    command: QuoteCandidateCommand,
    identity: CutoverIdentity,
    snapshot: QuoteDataSnapshot,
    template: ApprovedTemplateVersion,
    manifest: QuoteRenderManifest,
    content_sha256: str,
    content_byte_length: int,
    revision_id: UUID,
    document_id: UUID,
    document_revision: int,
    intent_id: UUID,
    binding_id: UUID,
    receipt_id: UUID,
    request_sha256: str,
    plan_sha256: str,
    decision_sha256: str,
) -> dict:
    return {
        "schema": DOCQ_V3_RECEIPT if manifest.decimal_snapshot else DOCQ_RECEIPT_SCHEMA,
        **({"decimal_snapshot": manifest.decimal_snapshot,
            "decimal_snapshot_sha256": canonical_digest(manifest.decimal_snapshot)} if manifest.decimal_snapshot else {}),
        "contract_version": command.contract_version,
        "command_id": str(command.command_id),
        "organization_id": str(snapshot.organization_id),
        "project_id": str(snapshot.project.id),
        "group_id": str(snapshot.group_id),
        "slot_id": str(snapshot.slot_id),
        "supplier_id": str(snapshot.supplier.id),
        "actor_user_id": str(identity.actor_user_id),
        "document_id": str(document_id),
        "document_revision": document_revision,
        "revision_id": str(revision_id),
        "execution_intent_id": str(intent_id),
        "binding_id": str(binding_id),
        "receipt_id": str(receipt_id),
        "preparation_digest_sha256": manifest.preparation_digest_sha256,
        "data_snapshot_sha256": snapshot.snapshot_sha256,
        "template_version_id": str(template.template_version_id),
        "template_snapshot_sha256": template.snapshot_sha256,
        "template_source_reference_sha256": template.source_reference_sha256,
        "template_content_sha256": template.content_sha256,
        "candidate_content_sha256": content_sha256,
        "candidate_byte_length": content_byte_length,
        "line_count": manifest.line_count,
        "request_sha256": request_sha256,
        "plan_sha256": plan_sha256,
        "decision_sha256": decision_sha256,
        "actual_coverage": 0,
        "auto_sent": False,
        "auto_accepted": False,
        "status": "CANDIDATE_RECORDED",
        "confirmation_status": "PREPARED_FOR_COMPANY_CONFIRMATION",
        "company_code": template.company_code,
    }


def _idempotency_key(command: QuoteCandidateCommand) -> str:
    return f"docq-quote-candidate:{command.command_id}"


def _request_sha256(
    command: QuoteCandidateCommand,
    *,
    decision_sha256: str,
    plan_sha256: str,
    candidate_content_sha256: str,
) -> str:
    return canonical_digest({
        "schema": "docq-quote-candidate-request-v1",
        "contract_version": command.contract_version,
        "command": command.model_dump(mode="json"),
        "decision_sha256": decision_sha256,
        "plan_sha256": plan_sha256,
        "candidate_content_sha256": candidate_content_sha256,
    })


@dataclass(frozen=True)
class _OwnedCreatedObject:
    object_key: str
    content_sha256: str
    byte_length: int
    provider_object_version: str | None


class _CreatedObjectWatcher:
    """Narrow provider wrapper tracking only an object this command confirmed created."""

    def __init__(self, blob_store: DocumentBlobStore) -> None:
        self.blob_store = blob_store
        self.provider_kind = blob_store.provider_kind
        self.created: _OwnedCreatedObject | None = None

    async def create_immutable(
        self,
        *,
        object_key: str,
        content,
        byte_length: int,
        expected_sha256: str,
    ):
        result = await self.blob_store.create_immutable(
            object_key=object_key,
            content=content,
            byte_length=byte_length,
            expected_sha256=expected_sha256,
        )
        if result.status == CreateImmutableStatus.CREATED and self.created is None:
            self.created = _OwnedCreatedObject(
                object_key=object_key,
                content_sha256=expected_sha256,
                byte_length=byte_length,
                provider_object_version=result.provider_object_version,
            )
        return result

    async def observe(self, *, object_key: str):
        return await self.blob_store.observe(object_key=object_key)

    async def verify_checksum(
        self, *, object_key: str, expected_sha256: str, expected_byte_length: int
    ):
        return await self.blob_store.verify_checksum(
            object_key=object_key,
            expected_sha256=expected_sha256,
            expected_byte_length=expected_byte_length,
        )

    async def delete_uncommitted_or_expire(self, *, object_key: str, expected_sha256: str):
        return await self.blob_store.delete_uncommitted_or_expire(
            object_key=object_key, expected_sha256=expected_sha256
        )


def _replay_existing_candidate(
    db: Session,
    *,
    request,
    project_id: UUID,
    command: QuoteCandidateCommand,
    identity: CutoverIdentity | None = None,
    source: SyntheticSource | None = None,
) -> dict | None:
    if identity is None:
        identity = authorize(
            db, request, project_id, workbench_id=command.workbench_session_id,
            required=PROJECT_EDIT, mutation=True,
        )
    _require((command.contract_version == DOCQ_V3) == (source is not None), "docq_contract_mismatch")
    if source:
        source.check_scope(identity, project_id, command)
    org_id = identity.organization_id
    _require(identity.workbench_session_id == command.workbench_session_id, "docq_replay_conflict")
    project = db.scalar(
        select(Project)
        .where(Project.id == project_id, Project.organization_id == org_id)
        .execution_options(populate_existing=True)
    )
    _require(project is not None, "docq_project_unavailable", 404)
    intent = db.scalar(
        select(DocumentStorageExecutionIntent)
        .where(
            DocumentStorageExecutionIntent.organization_id == org_id,
            DocumentStorageExecutionIntent.idempotency_key == _idempotency_key(command),
        )
        .execution_options(populate_existing=True)
    )
    if intent is None:
        return None
    _require(intent.project_id == project_id, "docq_replay_scope_mismatch")
    _require(
        intent.requested_by_user_id == identity.actor_user_id,
        "docq_replay_actor_mismatch",
    )
    _require(
        intent.intent_kind == "INITIAL_REVISION"
        and intent.expected_revision_id is None
        and intent.expected_document_revision == 0,
        "docq_replay_integrity_failed",
    )
    candidate = db.scalar(
        select(DocumentStorageCandidate)
        .where(
            DocumentStorageCandidate.organization_id == org_id,
            DocumentStorageCandidate.execution_intent_id == intent.id,
        )
        .execution_options(populate_existing=True)
    )
    _require(candidate is not None, "docq_replay_incomplete")
    expected_request_sha256 = _request_sha256(
        command,
        decision_sha256=intent.decision_digest_sha256,
        plan_sha256=intent.plan_digest_sha256,
        candidate_content_sha256=candidate.content_sha256,
    )
    _require(
        expected_request_sha256 == intent.request_digest_sha256,
        "idempotency_key_reused",
    )
    expected_object_key = (
        f"{org_id.hex}/{project_id.hex}/{intent.document_id.hex}/{intent.id.hex}.docx"
    )
    _require(
        candidate.content_sha256 == intent.expected_content_sha256
        and candidate.byte_length > 0
        and candidate.provider_kind in {"fake", "local"}
        and candidate.storage_profile_id == DOCQ_STORAGE_PROFILE_ID
        and candidate.container_name == DOCQ_CONTAINER_NAME
        and candidate.media_type == DOCQ_MEDIA_TYPE
        and candidate.generator_version == (DOCQ_V3 if source else DOCQ_GENERATOR_VERSION)
        and candidate.object_key == expected_object_key,
        "docq_replay_integrity_failed",
    )
    state = db.scalar(
        select(DocumentStorageExecutionState)
        .where(
            DocumentStorageExecutionState.organization_id == org_id,
            DocumentStorageExecutionState.execution_intent_id == intent.id,
        )
        .execution_options(populate_existing=True)
    )
    _require(
        state is not None
        and state.current_state == "FINALIZED"
        and state.project_id == project_id
        and state.document_id == intent.document_id,
        "docq_replay_incomplete",
    )
    binding = db.scalar(
        select(StorageObjectBinding)
        .where(
            StorageObjectBinding.organization_id == org_id,
            StorageObjectBinding.execution_intent_id == intent.id,
        )
        .execution_options(populate_existing=True)
    )
    _require(binding is not None, "docq_replay_incomplete")
    _require(
        (
            binding.project_id,
            binding.document_id,
            binding.storage_candidate_id,
            binding.storage_profile_id,
            binding.container_name,
            binding.provider_kind,
            binding.object_key,
            binding.content_sha256,
            binding.byte_length,
            binding.checksum_algorithm,
            binding.retention_policy_code,
        )
        == (
            project_id,
            intent.document_id,
            candidate.id,
            candidate.storage_profile_id,
            candidate.container_name,
            candidate.provider_kind,
            candidate.object_key,
            candidate.content_sha256,
            candidate.byte_length,
            "SHA256",
            DOCQ_RETENTION_POLICY_CODE,
        ),
        "docq_replay_integrity_failed",
    )
    document = db.get(
        DocumentRecord, intent.document_id, populate_existing=True
    )
    _require(
        document is not None
        and document.organization_id == org_id
        and document.project_id == project_id
        and document.document_type == DOCQ_DOCUMENT_TYPE
        and document.created_by_user_id == identity.actor_user_id,
        "docq_replay_integrity_failed",
    )
    revision = db.get(
        DocumentRevision, binding.document_revision_id, populate_existing=True
    )
    _require(
        revision is not None
        and revision.organization_id == org_id
        and revision.project_id == project_id
        and revision.document_id == intent.document_id
        and revision.document_revision == 1
        and revision.content_checksum_sha256 == binding.content_sha256
        and revision.data_snapshot_digest_sha256
        == intent.initial_data_snapshot_digest_sha256
        and revision.idempotency_key == intent.idempotency_key
        and revision.request_digest_sha256 == intent.request_digest_sha256
        and revision.created_by_user_id == identity.actor_user_id,
        "docq_replay_integrity_failed",
    )
    head = db.scalar(
        select(DocumentRevisionCurrentHead)
        .where(
            DocumentRevisionCurrentHead.organization_id == org_id,
            DocumentRevisionCurrentHead.project_id == project_id,
            DocumentRevisionCurrentHead.document_id == intent.document_id,
        )
        .execution_options(populate_existing=True)
    )
    _require(
        head is not None
        and head.current_revision_id == revision.id
        and head.document_revision == 1,
        "docq_replay_integrity_failed",
    )
    audits = db.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.organization_id == org_id,
            AuditEvent.entity_id == revision.id,
            AuditEvent.event_name == DOCQ_RECEIPT_EVENT,
        )
        .execution_options(populate_existing=True)
    ).all()
    _require(len(audits) == 1, "docq_receipt_unavailable")
    audit = audits[0]
    _require(
        audit.organization_id == org_id
        and audit.actor_user_id == identity.actor_user_id
        and audit.entity_type == "DocumentRevision"
        and audit.entity_id == revision.id
        and audit.event_name == DOCQ_RECEIPT_EVENT
        and audit.command_name == "GenerateQuoteCandidate"
        and audit.correlation_id == str(command.command_id)
        and isinstance(audit.payload, dict),
        "docq_receipt_integrity_failed",
    )
    receipt = dict(audit.payload)
    claimed = receipt.pop("receipt_sha256", None)
    _require(
        isinstance(claimed, str) and claimed == canonical_digest(receipt),
        "docq_receipt_integrity_failed",
    )
    _require(
        receipt.get("schema") == (DOCQ_V3_RECEIPT if source else DOCQ_RECEIPT_SCHEMA)
        and receipt.get("contract_version") == command.contract_version
        and receipt.get("command_id") == str(command.command_id)
        and receipt.get("organization_id") == str(org_id)
        and receipt.get("project_id") == str(project_id)
        and receipt.get("group_id") == str(command.group_id)
        and receipt.get("slot_id") == str(command.slot_id)
        and receipt.get("template_version_id") == str(command.template_version_id)
        and receipt.get("actor_user_id") == str(identity.actor_user_id)
        and receipt.get("document_id") == str(intent.document_id)
        and receipt.get("document_revision") == 1
        and receipt.get("revision_id") == str(revision.id)
        and receipt.get("execution_intent_id") == str(intent.id)
        and receipt.get("binding_id") == str(binding.id)
        and receipt.get("receipt_id") == str(audit.id)
        and receipt.get("data_snapshot_sha256")
        == intent.initial_data_snapshot_digest_sha256
        and receipt.get("candidate_content_sha256") == candidate.content_sha256
        and receipt.get("candidate_byte_length") == candidate.byte_length
        and receipt.get("plan_sha256") == intent.plan_digest_sha256
        and receipt.get("decision_sha256") == intent.decision_digest_sha256
        and receipt.get("request_sha256") == intent.request_digest_sha256
        and receipt.get("request_sha256") == expected_request_sha256
        and type(receipt.get("line_count")) is int
        and receipt["line_count"] > 0
        and receipt.get("actual_coverage") == 0
        and receipt.get("auto_sent") is False
        and receipt.get("auto_accepted") is False
        and receipt.get("status") == "CANDIDATE_RECORDED"
        and receipt.get("confirmation_status") == "PREPARED_FOR_COMPANY_CONFIRMATION"
        and receipt.get("company_code") == (source.selection()[2]["issuer_key"] if source else DOCQ_PILOT_COMPANY_CODE),
        "docq_receipt_integrity_failed",
    )
    _require(
        _request_sha256(
            command,
            decision_sha256=receipt["decision_sha256"],
            plan_sha256=receipt["plan_sha256"],
            candidate_content_sha256=receipt["candidate_content_sha256"],
        )
        == receipt["request_sha256"],
        "docq_receipt_integrity_failed",
    )
    if source:
        case, slot, company = source.selection()
        exact = receipt.get("decimal_snapshot")
        _require(isinstance(exact, dict) and canonical_digest(exact) == receipt.get("decimal_snapshot_sha256")
                 and exact.get("case_id") == case["case_id"] and exact.get("source_sha256") == DOCQ_V3_SOURCE
                 and exact.get("mapping") == _audit_mapping(company) and receipt.get("supplier_id") == slot["supplier_id"]
                 and receipt.get("template_content_sha256") == company["template_sha256"]
                 and receipt.get("template_source_reference_sha256") == DOCQ_V3_SOURCE, "docq_replay_conflict")
    return {**receipt, "receipt_sha256": claimed, "replayed": True}


def _session_factory_engine(session_factory):
    bind = getattr(session_factory, "kw", {}).get("bind")
    if bind is None:
        with session_factory() as probe:
            bind = probe.get_bind()
    _require(bind is not None and hasattr(bind, "connect"), "docq_session_factory_invalid", 500)
    return bind


def _cleanup_unverified(reason: str) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "error_code": "docq_rollback_cleanup_unverified",
            "cleanup_verified": False,
            "reason": reason,
        },
    )


def _cleanup_created_object(
    session_factory,
    watcher: _CreatedObjectWatcher,
) -> HTTPException | None:
    owned = watcher.created
    if owned is None:
        return None
    try:
        with session_factory() as db:
            binding = db.scalar(
                select(StorageObjectBinding.id)
                .where(
                    StorageObjectBinding.storage_profile_id == DOCQ_STORAGE_PROFILE_ID,
                    StorageObjectBinding.container_name == DOCQ_CONTAINER_NAME,
                    StorageObjectBinding.object_key == owned.object_key,
                )
                .execution_options(populate_existing=True)
            )
            if binding is not None:
                return _cleanup_unverified("binding_present")
    except Exception:
        return _cleanup_unverified("binding_check_unavailable")
    try:
        observation = run_storage(watcher.blob_store.observe(object_key=owned.object_key))
        if observation.status == ObjectObservationStatus.ABSENT:
            verification = run_storage(
                watcher.blob_store.verify_checksum(
                    object_key=owned.object_key,
                    expected_sha256=owned.content_sha256,
                    expected_byte_length=owned.byte_length,
                )
            )
            if verification.status == ChecksumVerificationStatus.ABSENT:
                return None
            return _cleanup_unverified("object_verification_unavailable")
        if observation.status != ObjectObservationStatus.PRESENT:
            return _cleanup_unverified("object_observation_unavailable")
        if (
            observation.byte_length != owned.byte_length
            or (
                owned.provider_object_version is not None
                and observation.provider_object_version != owned.provider_object_version
            )
        ):
            return _cleanup_unverified("object_identity_changed")
        verification = run_storage(
            watcher.blob_store.verify_checksum(
                object_key=owned.object_key,
                expected_sha256=owned.content_sha256,
                expected_byte_length=owned.byte_length,
            )
        )
        if (
            verification.status != ChecksumVerificationStatus.MATCH
            or verification.observed_sha256 != owned.content_sha256
            or verification.observed_byte_length != owned.byte_length
        ):
            return _cleanup_unverified("object_hash_unverified")
    except Exception:
        return _cleanup_unverified("object_verification_unavailable")
    try:
        cleanup = run_storage(
            watcher.blob_store.delete_uncommitted_or_expire(
                object_key=owned.object_key,
                expected_sha256=owned.content_sha256,
            )
        )
    except Exception:
        return _cleanup_unverified("cleanup_outcome_unknown")
    if cleanup.status not in {CleanupStatus.DELETED, CleanupStatus.ABSENT}:
        return _cleanup_unverified("cleanup_rejected_or_unavailable")
    return None


def generate_quote_candidate(
    session_factory,
    request,
    project_id: UUID,
    command,
    storage,
    template_registry: TemplateVersionRegistry,
    blob_store: DocumentBlobStore,
    *,
    source: SyntheticSource | None = None,
    document_ids: tuple[UUID, ...] = (),
) -> dict:
    """One isolated internal DOC-Q command around the existing snapshot producer."""
    command = QuoteCandidateCommand.model_validate(command)
    _require(source is not None or not document_ids, "docq_contract_mismatch")
    _require(len(document_ids) <= 2 and len(set(document_ids)) == len(document_ids), "docq_document_scope")
    document_ids = tuple(sorted(document_ids))

    def prepare():
        if source is None:
            return prepare_quote_data_snapshot(
                session_factory, request, project_id, command.workbench_session_id,
                command.group_id, command.slot_id, storage,
            )
        with session_factory() as db, db.begin(), db.no_autoflush:
            actor = authorize(db, request, project_id, workbench_id=command.workbench_session_id,
                              required=PROJECT_EDIT, mutation=True)
            source.check_scope(actor, project_id, command)
            authority = resolve_proposal(db, request, project_id, actor, storage, document_ids=document_ids)
            return quote_data_snapshot(db, actor, authority, command.group_id, command.slot_id)

    with session_factory() as db:
        replay = _replay_existing_candidate(
            db, request=request, project_id=project_id, command=command, source=source
        )
    if replay is not None:
        if source:
            version = _resolve_template(template_registry, organization_id=UUID(replay["organization_id"]),
                                        template_version_id=command.template_version_id,
                                        supplier_id=UUID(replay["supplier_id"]), source=source)
            _require(version.snapshot_sha256 == replay["template_snapshot_sha256"], "docq_template_changed")
            _read_template_bytes(template_registry, version)
            verified = run_storage(blob_store.read_verified(
                object_key=f"{UUID(replay['organization_id']).hex}/{project_id.hex}/"
                           f"{UUID(replay['document_id']).hex}/{UUID(replay['execution_intent_id']).hex}.docx",
                expected_sha256=replay["candidate_content_sha256"],
                expected_byte_length=replay["candidate_byte_length"], max_bytes=32_000_000))
            _require(verified.status == BlobReadStatus.MATCH and isinstance(verified.content, bytes)
                     and hashlib.sha256(verified.content).hexdigest() == replay["candidate_content_sha256"],
                     "docq_replay_integrity_failed")
        return replay
    snapshot_data = prepare()
    with session_factory() as db:
        identity = authorize(
            db, request, project_id, workbench_id=command.workbench_session_id,
            required=PROJECT_EDIT, mutation=True,
        )
        project = db.scalar(
            select(Project)
            .where(Project.id == project_id, Project.organization_id == identity.organization_id)
            .execution_options(populate_existing=True)
        )
        _require(project is not None, "docq_project_unavailable", 404)
        snapshot = _bind_snapshot(snapshot_data, command, identity, project)
    template = _resolve_template(
        template_registry,
        organization_id=snapshot.organization_id,
        template_version_id=command.template_version_id,
        supplier_id=snapshot.supplier.id, source=source,
    )
    template_bytes = _read_template_bytes(template_registry, template)
    if source:
        exact = _decimal_snapshot(source, snapshot)
        values = QuoteRenderValues(supplier=snapshot.supplier.name, recipient=snapshot.customer.name,
                                   rows=(), total=exact["total_display"])
        manifest = QuoteRenderManifest(values, len(snapshot.lines), canonical_digest(exact["preparation"]), exact)
        candidate_bytes = render_synthetic_docx(template_bytes, exact)
    else:
        manifest = _prepare_render_manifest(snapshot)
        candidate_bytes = render_quote_candidate_docx(template_bytes, manifest.values)
    candidate_sha256 = hashlib.sha256(candidate_bytes).hexdigest()
    plan = {
        "schema": "docq-quote-candidate-plan-v1",
        "contract_version": command.contract_version,
        "mapping_version": 1,
        "formatter_version": 1,
        "document_type": DOCQ_DOCUMENT_TYPE,
        "media_type": DOCQ_MEDIA_TYPE,
        "generator_version": DOCQ_V3 if source else DOCQ_GENERATOR_VERSION,
        "template_version_id": str(template.template_version_id),
        "template_snapshot_sha256": template.snapshot_sha256,
        "template_content_sha256": template.content_sha256,
        "field_mapping": exact["mapping"] if source else DOCQ_FIELD_MAPPING,
    }
    if source:
        plan.update(schema="docq-quote-candidate-plan-v3", mapping_version=3, formatter_version=3,
                    decimal_snapshot_sha256=canonical_digest(exact))
    plan_sha256 = canonical_digest(plan)
    decision = {
        "schema": "docq-quote-candidate-decision-v3" if source else "docq-quote-candidate-decision-v1",
        "contract_version": command.contract_version,
        "command_id": str(command.command_id),
        "organization_id": str(snapshot.organization_id),
        "project_id": str(snapshot.project.id),
        "group_id": str(snapshot.group_id),
        "slot_id": str(snapshot.slot_id),
        "supplier_id": str(snapshot.supplier.id),
        "supplier_version": snapshot.supplier.version,
        "actor_user_id": str(identity.actor_user_id),
        "workbench_session_id": str(command.workbench_session_id),
        "auth_incarnation_sha256": identity.auth_incarnation_sha256,
        "preparation_digest_sha256": manifest.preparation_digest_sha256,
        "data_snapshot_sha256": snapshot.snapshot_sha256,
        "template_version_id": str(template.template_version_id),
        "template_snapshot_sha256": template.snapshot_sha256,
        "template_source_reference_sha256": template.source_reference_sha256,
        "template_content_sha256": template.content_sha256,
        "candidate_content_sha256": candidate_sha256,
        "candidate_byte_length": len(candidate_bytes),
        "line_count": manifest.line_count,
        "plan_sha256": plan_sha256,
    }
    decision_sha256 = canonical_digest(decision)
    request_sha256 = _request_sha256(
        command,
        decision_sha256=decision_sha256,
        plan_sha256=plan_sha256,
        candidate_content_sha256=candidate_sha256,
    )
    org_id = snapshot.organization_id
    idempotency_key = _idempotency_key(command)
    receipt_id = uuid.uuid4()
    receipt_holder: dict[str, dict] = {}
    anchor = utc_now()
    minimum_retain_until = _ten_year_floor(anchor)
    watcher = _CreatedObjectWatcher(blob_store)
    engine = _session_factory_engine(session_factory)
    connection = engine.connect()
    transaction = None
    db = None
    commit_attempted = False
    committed = False
    try:
        transaction = connection.begin()
        if hasattr(session_factory, "kw"):
            db = session_factory(
                bind=connection,
                join_transaction_mode="rollback_only",
                autoflush=False,
                expire_on_commit=False,
            )
        else:
            db = Session(
                bind=connection,
                autoflush=False,
                expire_on_commit=False,
                join_transaction_mode="rollback_only",
            )
        current_identity = authorize(
            db, request, project_id, workbench_id=command.workbench_session_id,
            required=PROJECT_EDIT, mutation=True,
        )
        _require(current_identity == identity, "docq_authorization_changed")
        current_project = db.scalar(
            select(Project)
            .where(Project.id == project_id, Project.organization_id == org_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        _require(current_project is not None, "docq_project_unavailable", 404)
        _require(current_project.row_version == snapshot.project.version, "docq_project_stale")
        replay = _replay_existing_candidate(
            db, request=request, project_id=project_id, command=command,
            identity=current_identity, source=source,
        )
        if replay is not None:
            transaction.rollback()
            return replay
        actor = db.scalar(
            select(User)
            .where(User.id == identity.actor_user_id, User.organization_id == org_id)
            .execution_options(populate_existing=True)
        )
        _require(actor is not None, "docq_actor_unavailable", 401)
        title = f"Báo giá - {manifest.values.supplier}"[:255].strip()
        intent = storage_service.prepare_initial_storage_intent(
            db,
            actor=actor,
            organization_id=org_id,
            project_id=project_id,
            document_type=DOCQ_DOCUMENT_TYPE,
            title=title,
            expected_content_sha256=candidate_sha256,
            data_snapshot_digest_sha256=snapshot.snapshot_sha256,
            idempotency_key=idempotency_key,
            request_digest_sha256=request_sha256,
            plan_digest_sha256=plan_sha256,
            decision_digest_sha256=decision_sha256,
            correlation_id=str(command.command_id),
        )
        object_key = f"{org_id.hex}/{project_id.hex}/{intent.document_id.hex}/{intent.id.hex}.docx"
        storage_service.record_storage_candidate(
            db,
            organization_id=org_id,
            intent_id=intent.id,
            content=candidate_bytes,
            provider_kind=blob_store.provider_kind,
            storage_profile_id=DOCQ_STORAGE_PROFILE_ID,
            container_name=DOCQ_CONTAINER_NAME,
            object_key=object_key,
            media_type=DOCQ_MEDIA_TYPE,
            generator_version=DOCQ_V3 if source else DOCQ_GENERATOR_VERSION,
        )
        state = run_storage(
            storage_service.create_or_recover_storage_object(
                db,
                organization_id=org_id,
                intent_id=intent.id,
                content=candidate_bytes,
                blob_store=watcher,
            )
        )
        _require(
            state.current_state in {"OBJECT_VERIFIED", "FINALIZED"},
            "docq_storage_verification_failed", 503,
        )

        def pre_finalization_guard(session):
            fresh_identity = authorize(
                session, request, project_id, workbench_id=command.workbench_session_id,
                required=PROJECT_EDIT, mutation=True,
            )
            _require(fresh_identity == identity, "docq_authorization_changed")
            current_project = session.scalar(
                select(Project)
                .where(Project.id == project_id, Project.organization_id == org_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            _require(
                current_project is not None
                and current_project.row_version == snapshot.project.version,
                "docq_project_stale",
            )
            fresh_data = prepare()
            fresh_snapshot = _bind_snapshot(fresh_data, command, fresh_identity, current_project)
            _require(fresh_snapshot.snapshot_sha256 == snapshot.snapshot_sha256, "docq_snapshot_stale")
            fresh_template = _resolve_template(
                template_registry,
                organization_id=org_id,
                template_version_id=command.template_version_id,
                supplier_id=fresh_snapshot.supplier.id, source=source,
            )
            _require(fresh_template == template, "docq_template_changed")
            if source:
                _require(_decimal_snapshot(source, fresh_snapshot) == exact
                         and _read_template_bytes(template_registry, fresh_template) == template_bytes,
                         "docq_source_changed")

        def finalize_callback(session, revision, binding):
            _require(
                (
                    binding.organization_id,
                    binding.project_id,
                    binding.document_id,
                    binding.document_revision_id,
                    binding.content_sha256,
                    binding.byte_length,
                ) == (
                    org_id, project_id, intent.document_id, revision.id,
                    candidate_sha256, len(candidate_bytes),
                ),
                "docq_binding_mismatch",
            )
            _require(
                revision.document_revision == 1
                and revision.content_checksum_sha256 == candidate_sha256
                and revision.data_snapshot_digest_sha256 == snapshot.snapshot_sha256
                and revision.created_by_user_id == identity.actor_user_id,
                "docq_revision_mismatch",
            )
            session.flush()
            body = _receipt_body(
                command=command,
                identity=identity,
                snapshot=snapshot,
                template=template,
                manifest=manifest,
                content_sha256=candidate_sha256,
                content_byte_length=len(candidate_bytes),
                revision_id=revision.id,
                document_id=revision.document_id,
                document_revision=revision.document_revision,
                intent_id=intent.id,
                binding_id=binding.id,
                receipt_id=receipt_id,
                request_sha256=request_sha256,
                plan_sha256=plan_sha256,
                decision_sha256=decision_sha256,
            )
            receipt_sha256 = canonical_digest(body)
            receipt = {**body, "receipt_sha256": receipt_sha256}
            if source:
                _require(sanitize_payload(receipt) == receipt, "docq_receipt_integrity_failed")
            log_audit_event(
                session,
                event_name=DOCQ_RECEIPT_EVENT,
                entity_type="DocumentRevision",
                entity_id=revision.id,
                organization_id=org_id,
                actor_user_id=identity.actor_user_id,
                command_name="GenerateQuoteCandidate",
                correlation_id=str(command.command_id),
                audit_event_id=receipt_id,
                payload=receipt,
            )
            receipt_holder["receipt"] = receipt

        storage_service.finalize_storage_revision(
            db,
            organization_id=org_id,
            intent_id=intent.id,
            retention_policy_code=DOCQ_RETENTION_POLICY_CODE,
            retention_anchor_at=anchor,
            minimum_retain_until=minimum_retain_until,
            pre_finalization_guard=pre_finalization_guard,
            finalization_callback=finalize_callback,
        )
        _require("receipt" in receipt_holder, "docq_receipt_unavailable")
        result = {**receipt_holder["receipt"], "replayed": False}
        commit_attempted = True
        try:
            transaction.commit()
        except BaseException as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error_code": "docq_commit_outcome_unknown",
                    "commit_outcome": "UNKNOWN",
                },
            ) from exc
        committed = True
        return result
    except BaseException as exc:
        if commit_attempted and not committed:
            raise
        try:
            if transaction is not None and transaction.is_active:
                transaction.rollback()
        except BaseException as rollback_exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error_code": "docq_rollback_outcome_unknown",
                    "rollback_outcome": "UNKNOWN",
                },
            ) from rollback_exc
        cleanup_error = _cleanup_created_object(session_factory, watcher)
        if cleanup_error is not None:
            raise cleanup_error from exc
        raise
    finally:
        if db is not None:
            try:
                db.close()
            except Exception:
                pass
        try:
            connection.close()
        except Exception:
            pass
