from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from docx import Document
from fastapi import HTTPException

from app.modules.project_master_data.application.b07_report import (
    ReportBinding, displayed_supplier_price, parse_docx_bytes,
)


def sample(headings, values):
    doc = Document()
    doc.core_properties.comments = "15500.99"
    table = doc.add_table(rows=2, cols=len(headings)+2)
    for row, data in zip(table.rows, (["ĐVT", "Tiền tệ", *headings], ["kg", "VND", *values]), strict=True):
        for cell, text in zip(row.cells, data, strict=True):
            cell.text = text
    buf = BytesIO()
    doc.save(buf)
    raw = buf.getvalue()
    first = parse_docx_bytes(raw).tables[0]
    fingerprint = first.rows[1].content_fingerprint_sha256
    return raw, ReportBinding(uuid4(), sha256(raw).hexdigest(), first.table_index, 1, fingerprint,
                              uuid4(), uuid4(), "NCC A", "kg")


@pytest.mark.parametrize("reverse", [False, True])
def test_report_display(reverse):
    pairs = [("NCC B", "16.000"), ("NCC A", "15.500"), ("Đơn giá thẩm định", "10.000")]
    raw, binding = sample(*zip(*(pairs[::-1] if reverse else pairs)))
    result = displayed_supplier_price(raw, binding)
    assert result["unit_price_vnd"] == "15500"
    for bad in (replace(binding, checksum="x"), replace(binding, row_fingerprint="x"),
                replace(binding, column_heading="Đơn giá thẩm định"), replace(binding, unit="m")):
        with pytest.raises(HTTPException):
            displayed_supplier_price(raw, bad)


@pytest.mark.parametrize(("headers", "values"), [
    (["NCC A", "NCC A"], ["1", "2"]), (["NCC A", "ncc a"], ["1", "2"]), (["Đơn giá thẩm định"], ["1"]), (["NCC A"], ["15.500,9"]),
])
def test_report_hold(headers, values):
    with pytest.raises(HTTPException):
        displayed_supplier_price(*sample(headers, values))


@pytest.mark.parametrize("heading", ["Đơn giá thẩm định (VND)", "DON GIA THAM DINH", "Giá trị thẩm-định"])
def test_appraisal_columns_are_never_supplier_prices(heading):
    raw, binding = sample([heading], ["15.500"])
    with pytest.raises(HTTPException, match="b07_report_issuer"):
        displayed_supplier_price(raw, replace(binding, column_heading=heading))


def test_reference_match_is_exact_and_new_has_no_automatic_match():
    from types import SimpleNamespace

    from app.modules.project_master_data.application.b07_references import ReferenceTarget

    target = ReferenceTarget(uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), "kg", "VND", "a" * 64)
    pilot = SimpleNamespace(supplier_id=target.supplier_id)
    item = SimpleNamespace(**vars(target))
    assert target.accepts(pilot, item)
    for field in ("canonical_asset_id", "variant_id", "technical_spec_version_id", "unit", "currency", "terms_sha256"):
        assert not replace(target, **{field: None}).accepts(pilot, item)
    assert not replace(target, supplier_id=uuid4()).accepts(pilot, item)
    item.canonical_asset_id = None
    assert not replace(target, canonical_asset_id=None).accepts(pilot, item)


def test_grid_no_edits_keeps_sent_amount_and_rejects_stale_input():
    from types import SimpleNamespace

    from app.modules.project_master_data.application.b07_commands import _grid, grid_digest

    pilot = SimpleNamespace(organization_id=uuid4(), project_id=uuid4(), group_id=uuid4(), slot_id=uuid4())
    revision = uuid4()
    line = str(uuid4())
    snapshot = {"lines": [{"id": line, "proposal": {"amount_vnd": "15501"}}]}
    admission = {"basis": {"candidate": {"snapshot_sha256": "a" * 64}},
                 "returned": {"quotation": {"lines": [{"line_id": line, "unit_price_vnd": "15500.5"}]}}}
    prices = {line: "15501"}
    cmd = SimpleNamespace(edits=[], expected_sent_snapshot_sha256="a" * 64,
                          expected_return_revision_id=revision, expected_grid_sha256=grid_digest(pilot, revision, prices))
    assert _grid(pilot, cmd, admission, snapshot) == prices
    cmd.expected_return_revision_id = uuid4()
    with pytest.raises(HTTPException, match="b07_stale"):
        _grid(pilot, cmd, admission, snapshot)
