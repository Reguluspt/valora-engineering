"""Isolated DOC-Q quotation candidate regression proofs (DOC-Q-01/DOC-Q-02)."""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from lxml import etree
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.api import auth
from app.api.auth import hash_token, session_incarnation
from app.db import Base
from app.modules.document_workspace.domain.document_blob_store import (
    CreateImmutableResult,
    CreateImmutableStatus,
    InMemoryDocumentBlobStore,
)
from app.modules.document_workspace.models import (
    DocumentRecord, DocumentRevision, DocumentRevisionCurrentHead,
    DocumentStorageCandidate, DocumentStorageExecutionEvent, DocumentStorageExecutionIntent,
    DocumentStorageExecutionState, StorageObjectBinding,
)
from app.modules.project_master_data.application import doc_q_commands as docq
from app.modules.project_master_data.application.asset_review_authority import canonical_digest
from app.modules.project_master_data.nccq_proposal_schemas import QuoteDataSnapshot
from app.modules.project_master_data.models import (
    AuditEvent, Customer, CustomerStatus, OrganizationProfile, OrganizationStatus, Project,
    ProjectWorkflowStatus, Role, Supplier, SupplierStatus, User, UserRole, UserSession, UserStatus,
    WorkbenchSession, WorkbenchSessionStatus,
)

ORIGIN = "http://127.0.0.1:46720"
FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "doc_q" / "thien-thanh-pilot.docx"
SOURCE_REFERENCE_SHA256 = "7ad957f12fc6cda9dcc8791df0bb4640ed596cd67373cb0d75e6096a7745fe96"
FIXTURE_SHA256 = "3775ef119f263dff405a94a9ec71e7773d3096c53fa856a56037aaa9791c61d2"
COMPANY_CODE = "DOCQ-PILOT-THIEN-THANH"
SUPPLIER_A_ID = UUID("10c93201-34c7-4c31-8e62-d03e2401437a")
SUPPLIER_B_ID = UUID("a53fd0f2-9778-4ee4-884b-be361bacdb18")
TEMPLATE_A_VERSION_ID = UUID("11111111-1111-4111-8111-111111111111")
TEMPLATE_B_VERSION_ID = UUID("22222222-2222-4222-8222-222222222222")
TABLES = [
    OrganizationProfile.__table__, User.__table__, Role.__table__, UserRole.__table__,
    UserSession.__table__, Customer.__table__, Supplier.__table__, Project.__table__,
    WorkbenchSession.__table__, AuditEvent.__table__, DocumentRecord.__table__,
    DocumentRevision.__table__, DocumentRevisionCurrentHead.__table__,
    DocumentStorageExecutionIntent.__table__, DocumentStorageCandidate.__table__,
    DocumentStorageExecutionState.__table__, DocumentStorageExecutionEvent.__table__,
    StorageObjectBinding.__table__,
]
W_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


class SyntheticTemplateRegistry:
    """Explicit test-only registry/custody fake backed by the actual fixture bytes."""

    def __init__(self) -> None:
        self.records: dict[UUID, docq.ApprovedTemplateVersion] = {}
        self.contents: dict[UUID, bytes] = {}
        self.resolve_calls: list[tuple[UUID, UUID]] = []
        self.read_calls: list[UUID] = []

    def add(self, version: docq.ApprovedTemplateVersion, content: bytes) -> None:
        self.records[version.template_version_id] = version
        self.contents[version.template_version_id] = content

    def resolve_approved_template_version(
        self, *, organization_id: UUID, template_version_id: UUID
    ) -> docq.ApprovedTemplateVersion | None:
        self.resolve_calls.append((organization_id, template_version_id))
        return self.records.get(template_version_id)

    def read_template_bytes(self, *, version: docq.ApprovedTemplateVersion) -> bytes:
        self.read_calls.append(version.template_version_id)
        return self.contents[version.template_version_id]


def _fixture_bytes() -> bytes:
    content = FIXTURE_PATH.read_bytes()
    assert hashlib.sha256(content).hexdigest() == FIXTURE_SHA256
    return content


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    db_path = tmp_path / "docq.sqlite3"
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def set_sqlite_foreign_keys(dbapi_connection, connection_record):
        del connection_record
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    tables = set(TABLES)
    while True:
        dependencies = {fk.column.table for table in tables for fk in table.foreign_keys}
        if dependencies.issubset(tables):
            break
        tables.update(dependencies)
    Base.metadata.create_all(engine, tables=list(tables))
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    access_token = "synthetic-docq-access"
    csrf_token = "synthetic-docq-csrf"
    with factory() as db:
        org = OrganizationProfile(
            legal_name="Synthetic DOC-Q Tenant",
            organization_slug=f"docq-{uuid4().hex[:8]}",
            status=OrganizationStatus.ACTIVE,
        )
        db.add(org)
        db.flush()
        actor = User(
            organization_id=org.id,
            email=f"docq-{uuid4().hex[:8]}@example.com",
            full_name="Synthetic DOC-Q Operator",
            status=UserStatus.ACTIVE,
        )
        role = Role(
            code=f"docq-{uuid4().hex[:8]}",
            display_name="Synthetic DOC-Q Operator",
            permissions=["project:read", "project:update", "workbench:edit"],
        )
        db.add_all((actor, role))
        db.flush()
        db.add(UserRole(user_id=actor.id, role_id=role.id, is_active=True))
        customer = Customer(
            organization_id=org.id,
            legal_name="Synthetic recipient customer",
            status=CustomerStatus.ACTIVE,
            created_by=actor.id,
        )
        supplier_a = Supplier(
            id=SUPPLIER_A_ID,
            organization_id=org.id,
            legal_name="Synthetic supplier A legal",
            display_name="Synthetic supplier A display",
            status=SupplierStatus.ACTIVE,
            created_by=actor.id,
        )
        supplier_b = Supplier(
            id=SUPPLIER_B_ID,
            organization_id=org.id,
            legal_name="Synthetic supplier B legal",
            display_name="Synthetic supplier B display",
            status=SupplierStatus.ACTIVE,
            created_by=actor.id,
        )
        db.add_all((customer, supplier_a, supplier_b))
        db.flush()
        project = Project(
            organization_id=org.id,
            customer_id=customer.id,
            code=f"DOCQ-{uuid4().hex[:8]}",
            name="Synthetic DOC-Q project",
            status=ProjectWorkflowStatus.DRAFT,
            created_by=actor.id,
        )
        db.add(project)
        db.flush()
        workbench = WorkbenchSession(
            user_id=actor.id, project_id=project.id, status=WorkbenchSessionStatus.ACTIVE
        )
        user_session = UserSession(
            user_id=actor.id,
            organization_id=org.id,
            access_token_hash=hash_token(access_token),
            csrf_token_hash=hash_token(csrf_token),
            status="active",
            access_expires_at=now + timedelta(minutes=15),
            idle_expires_at=now + timedelta(hours=1),
            absolute_expires_at=now + timedelta(hours=8),
        )
        db.add_all((workbench, user_session))
        db.flush()
        incarnation = session_incarnation(user_session)
        db.commit()
        data = {
            "engine": engine,
            "session_factory": factory,
            "org": org,
            "actor": actor,
            "customer": customer,
            "supplier_a": supplier_a,
            "supplier_b": supplier_b,
            "project": project,
            "workbench": workbench,
            "user_session": user_session,
            "incarnation": incarnation,
            "group_id": uuid4(),
            "slot_id": uuid4(),
            "source_storage": object(),
        }
    headers = [
        (b"origin", ORIGIN.encode()),
        (b"cookie", f"access_token={access_token}; XSRF-TOKEN={csrf_token}".encode()),
        (b"x-csrf-token", csrf_token.encode()),
    ]
    data["request"] = Request({"type": "http", "method": "POST", "path": "/", "headers": headers})
    try:
        yield data
    finally:
        engine.dispose()


def _snapshot(
    data: dict,
    *,
    line_count: int = 3,
    supplier: Supplier | None = None,
    quantities: list[str] | None = None,
    prices: list[str] | None = None,
) -> dict:
    supplier = supplier or data["supplier_a"]
    project = data["project"]
    customer = data["customer"]
    workbench = data["workbench"]
    group_id = data["group_id"]
    slot_id = data["slot_id"]
    if quantities is None:
        quantities = ["2"] * line_count
    if prices is None:
        prices = [str(1000 + index) for index in range(line_count)]
    assert len(quantities) == len(prices) == line_count
    lines = []
    for index in range(line_count):
        line_id = uuid4()
        price = prices[index]
        lines.append({
            "id": str(line_id),
            "name": f"Synthetic item {index + 1}",
            "specification": f"Synthetic specification {index + 1}",
            "unit": "Cái",
            "quantity": quantities[index],
            "working_price": price,
            "proposal": {
                "slot_id": str(slot_id),
                "supplier_id": str(supplier.id),
                "state": "MANUAL",
                "amount_vnd": price,
                "sha256": "5" * 64,
                "fillable": True,
                "provenance": {"version": 1, "origin": "manual"},
            },
            "lineage": {
                "lookup": "NEW",
                "handoff_sha256": "6" * 64,
                "identity_sha256": "7" * 64,
                "spec_sha256": "8" * 64,
                "terms_sha256": "9" * 64,
                "material_sha256": "a" * 64,
                "price_sha256": "b" * 64,
                "history": None,
            },
            "workbook_stt": None,
        })
    binding = {
        "version": 1,
        "formatter_version": 1,
        "pricing_policy_version": 1,
        "organization_id": str(data["org"].id),
        "project": {"id": str(project.id), "name": project.name, "version": project.row_version},
        "customer": {
            "id": str(customer.id), "name": customer.legal_name, "version": customer.row_version,
        },
        "supplier": {
            "id": str(supplier.id),
            "name": supplier.legal_name,
            "display_name": supplier.display_name,
            "tax_code": supplier.tax_code,
            "address": supplier.address,
            "version": supplier.row_version,
        },
        "group_id": str(group_id),
        "slot_id": str(slot_id),
        "preparation": {
            "auth_incarnation_sha256": data["incarnation"],
            "session_id": str(workbench.id),
            "session_row_version": workbench.row_version,
            "epoch": 1,
            "policy_row_version": 2,
            "project_row_version": project.row_version,
            "seal_id": str(uuid4()),
            "confirmation_id": str(uuid4()),
            "group_revision": {"id": str(uuid4()), "number": 1},
            "proposal_revision": {"id": str(uuid4()), "number": 1},
            "supplier_sha256": "2" * 64,
            "material_sha256": "3" * 64,
            "handoff_sha256": "4" * 64,
        },
        "lines": lines,
        "field_availability": {
            "workbook_stt": "UNPROVEN",
            "supplier.display_name": "AVAILABLE",
            "supplier.tax_code": "MISSING",
            "supplier.address": "MISSING",
            "supplier.contact_name": "RESTRICTED",
            "supplier.contact_phone": "RESTRICTED",
            "supplier.contact_email": "RESTRICTED",
        },
        "actual_coverage": 0,
    }
    snapshot = QuoteDataSnapshot(**binding, snapshot_sha256=canonical_digest(binding))
    return snapshot.model_dump(mode="json", exclude_unset=True)


def _registry(data: dict, template_bytes: bytes) -> SyntheticTemplateRegistry:
    registry = SyntheticTemplateRegistry()
    for template_version_id, supplier_id in (
        (TEMPLATE_A_VERSION_ID, SUPPLIER_A_ID),
        (TEMPLATE_B_VERSION_ID, SUPPLIER_B_ID),
    ):
        version = docq.build_approved_template_version(
            organization_id=data["org"].id,
            template_version_id=template_version_id,
            supplier_id=supplier_id,
            status=docq.DOCQ_TEMPLATE_STATUS_APPROVED,
            company_code=COMPANY_CODE,
            source_reference_sha256=SOURCE_REFERENCE_SHA256,
            content_sha256=FIXTURE_SHA256,
            byte_length=len(template_bytes),
        )
        registry.add(version, template_bytes)
    return registry


def _command(data: dict, *, template_version_id: UUID = TEMPLATE_A_VERSION_ID, **overrides) -> dict:
    command = {
        "contract_version": docq.DOCQ_CANDIDATE_CONTRACT,
        "command_id": uuid4(),
        "workbench_session_id": data["workbench"].id,
        "group_id": data["group_id"],
        "slot_id": data["slot_id"],
        "template_version_id": template_version_id,
    }
    command.update(overrides)
    return command


def _install_producer(monkeypatch, data: dict, snapshot: dict) -> list[dict]:
    calls: list[dict] = []

    def producer(
        session_factory, request, project_id, workbench_session_id, group_id, slot_id, storage
    ):
        calls.append({
            "session_factory": session_factory,
            "request": request,
            "project_id": project_id,
            "workbench_session_id": workbench_session_id,
            "group_id": group_id,
            "slot_id": slot_id,
            "storage": storage,
        })
        return copy.deepcopy(snapshot)

    monkeypatch.setattr(docq, "prepare_quote_data_snapshot", producer)
    return calls


def _vnd(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _body_paragraphs(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    return [
        "".join(element.text or "" for element in paragraph.findall(".//w:t", W_NS))
        for paragraph in root.findall("w:body/w:p", W_NS)
    ]


def _table_rows(data: bytes) -> list:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    table = root.find("w:body/w:tbl", W_NS)
    assert table is not None
    return root, table.findall("w:tr", W_NS)


def _row_texts(row) -> list[str]:
    return [
        "".join(element.text or "" for element in cell.findall(".//w:t", W_NS))
        for cell in row.findall("w:tc", W_NS)
    ]


def _row_format_signature(row) -> list[list[str]]:
    cells = []
    for cell in row.findall("w:tc", W_NS):
        properties = etree.tostring(cell.find("w:tcPr", W_NS))
        run_properties = [
            etree.tostring(run_property)
            for run_property in cell.findall(".//w:r/w:rPr", W_NS)
        ]
        cells.append([properties.decode()] + [item.decode() for item in run_properties])
    return cells


def _assert_no_custody_writes(data: dict, blob_store: InMemoryDocumentBlobStore) -> None:
    assert all(count == 0 for count in blob_store.calls.values())
    assert blob_store._objects == {}
    _assert_no_document_rows(data)


def _assert_no_document_rows(data: dict) -> None:
    with data["session_factory"]() as db:
        for model in (
            DocumentRecord, DocumentRevision, DocumentRevisionCurrentHead,
            DocumentStorageExecutionIntent, DocumentStorageCandidate,
            DocumentStorageExecutionState, DocumentStorageExecutionEvent, StorageObjectBinding,
            AuditEvent,
        ):
            assert db.query(model).count() == 0


@pytest.mark.parametrize(
    ("line_count", "quantities", "prices"),
    [
        (3, ["2", "3", "1"], ["1234567", "1000", "999"]),
        (150, ["2"] * 150, [str(1000 + index) for index in range(150)]),
    ],
    ids=["DOC-Q-01-3", "DOC-Q-01-150"],
)
def test_doc_q_01_exact_3_and_150_line_candidate(
    harness, monkeypatch, line_count, quantities, prices
):
    """DOC-Q-01: actual fixture bytes, exact line cloning, totals and custody proof."""
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(
        harness, line_count=line_count, quantities=quantities, prices=prices
    )
    producer_calls = _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    command = _command(harness)

    result = docq.generate_quote_candidate(
        harness["session_factory"], harness["request"], harness["project"].id,
        command, harness["source_storage"], registry, blob_store,
    )

    assert len(producer_calls) == 2
    assert producer_calls[0] == producer_calls[1]
    assert producer_calls[0]["project_id"] == harness["project"].id
    assert producer_calls[0]["workbench_session_id"] == harness["workbench"].id
    assert producer_calls[0]["group_id"] == harness["group_id"]
    assert producer_calls[0]["slot_id"] == harness["slot_id"]
    assert producer_calls[0]["storage"] is harness["source_storage"]
    assert registry.resolve_calls == [(harness["org"].id, TEMPLATE_A_VERSION_ID)] * 2
    assert registry.read_calls == [TEMPLATE_A_VERSION_ID]
    assert result["replayed"] is False
    assert result["actual_coverage"] == 0
    assert result["auto_sent"] is False
    assert result["auto_accepted"] is False
    assert result["status"] == "CANDIDATE_RECORDED"
    assert result["confirmation_status"] == "PREPARED_FOR_COMPANY_CONFIRMATION"
    assert result["company_code"] == COMPANY_CODE
    assert result["line_count"] == line_count
    assert result["supplier_id"] == str(SUPPLIER_A_ID)
    assert result["template_version_id"] == str(TEMPLATE_A_VERSION_ID)
    assert result["template_source_reference_sha256"] == SOURCE_REFERENCE_SHA256
    assert result["template_content_sha256"] == FIXTURE_SHA256
    receipt_sha = result.pop("receipt_sha256")
    replayed = result.pop("replayed")
    assert replayed is False
    assert receipt_sha == canonical_digest(result)
    result["receipt_sha256"] = receipt_sha
    result["replayed"] = False

    binding = None
    with harness["session_factory"]() as db:
        document = db.get(DocumentRecord, UUID(result["document_id"]))
        revision = db.get(DocumentRevision, UUID(result["revision_id"]))
        head = db.query(DocumentRevisionCurrentHead).filter_by(
            organization_id=harness["org"].id,
            project_id=harness["project"].id,
            document_id=document.id,
        ).one()
        binding = db.get(StorageObjectBinding, UUID(result["binding_id"]))
        audit = db.get(AuditEvent, UUID(result["receipt_id"]))
        assert document.document_type == docq.DOCQ_DOCUMENT_TYPE
        assert document.created_by_user_id == harness["actor"].id
        assert revision.document_revision == 1
        assert revision.content_checksum_sha256 == result["candidate_content_sha256"]
        assert revision.data_snapshot_digest_sha256 == result["data_snapshot_sha256"]
        assert head.current_revision_id == revision.id and head.document_revision == 1
        assert binding.content_sha256 == result["candidate_content_sha256"]
        assert binding.byte_length == result["candidate_byte_length"]
        assert binding.provider_kind == "fake"
        assert binding.storage_profile_id == docq.DOCQ_STORAGE_PROFILE_ID
        assert binding.container_name == docq.DOCQ_CONTAINER_NAME
        assert audit.event_name == docq.DOCQ_RECEIPT_EVENT
        assert audit.entity_id == revision.id
        assert audit.payload == {
            key: value for key, value in result.items() if key != "replayed"
        }
        row_version = db.get(Project, harness["project"].id).row_version
        assert row_version == 1

    rendered = blob_store.object_bytes(object_key=binding.object_key)
    assert rendered is not None
    assert hashlib.sha256(rendered).hexdigest() == result["candidate_content_sha256"]
    assert len(rendered) == result["candidate_byte_length"]

    with zipfile.ZipFile(io.BytesIO(template_bytes)) as source, zipfile.ZipFile(
        io.BytesIO(rendered)
    ) as target:
        assert target.namelist() == source.namelist()
        for name in source.namelist():
            if name != "word/document.xml":
                assert target.read(name) == source.read(name)
    template_paragraphs = _body_paragraphs(template_bytes)
    rendered_paragraphs = _body_paragraphs(rendered)
    assert rendered_paragraphs[0] == "ĐƠN VỊ BÁO GIÁ: Synthetic supplier A display"
    assert rendered_paragraphs[1] == template_paragraphs[1]
    assert rendered_paragraphs[2] == "Kính gửi: Synthetic recipient customer"
    assert rendered_paragraphs[3:] == template_paragraphs[3:]
    assert rendered_paragraphs[4] == "Ngày …… tháng …… năm ……"

    _template_root, template_rows = _table_rows(template_bytes)
    rendered_root, rows = _table_rows(rendered)
    assert len(rows) == line_count + 2
    assert rows[0].find("w:trPr/w:tblHeader", W_NS) is not None
    assert _row_texts(rows[0]) == _row_texts(template_rows[0])
    template_format = _row_format_signature(template_rows[1])
    expected_total = 0
    for index in range(line_count):
        quantity = Decimal(quantities[index])
        price = Decimal(prices[index])
        line_total = quantity * price
        expected_total += int(line_total)
        expected_row = [
            str(index + 1),
            f"Synthetic item {index + 1}",
            f"Synthetic specification {index + 1}",
            "Cái",
            quantities[index],
            _vnd(int(price)),
            _vnd(int(line_total)),
        ]
        assert _row_texts(rows[index + 1]) == expected_row
        assert _row_format_signature(rows[index + 1]) == template_format
    assert _row_texts(rows[-1])[-1] == _vnd(expected_total)
    assert _row_texts(rows[-1])[0] == "Tổng cộng"
    assert not any(
        "{{" in (element.text or "") or "}}" in (element.text or "")
        for element in rendered_root.findall(".//w:t", W_NS)
    )

    export_dir = os.environ.get("VALORA_DOCQ_EXPORT_DIR")
    if export_dir:
        target_dir = Path(export_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / f"DOC-Q-01-{line_count}.docx").write_bytes(rendered)
        (target_dir / f"DOC-Q-01-{line_count}-receipt.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def test_doc_q_02_valid_b_template_different_supplier_denied_before_render(
    harness, monkeypatch
):
    """DOC-Q-02: same command input, approved B template for wrong supplier, no writes."""
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3, supplier=harness["supplier_a"])
    producer_calls = _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    render_calls = []

    def forbidden_renderer(*args, **kwargs):
        render_calls.append((args, kwargs))
        raise AssertionError("renderer must not be invoked before supplier authorization")

    monkeypatch.setattr(docq, "render_quote_candidate_docx", forbidden_renderer)
    command = _command(harness, template_version_id=TEMPLATE_B_VERSION_ID)

    with pytest.raises(HTTPException) as denied:
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            command, harness["source_storage"], registry, blob_store,
        )

    assert denied.value.status_code == 409
    assert denied.value.detail == {"error_code": "docq_template_supplier_mismatch"}
    assert len(producer_calls) == 1
    assert registry.resolve_calls == [(harness["org"].id, TEMPLATE_B_VERSION_ID)]
    assert registry.read_calls == []
    assert render_calls == []
    _assert_no_custody_writes(harness, blob_store)
    export_dir = os.environ.get("VALORA_DOCQ_EXPORT_DIR")
    if export_dir:
        target_dir = Path(export_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "DOC-Q-02-no-write.json").write_text(
            json.dumps({
                "http_status": denied.value.status_code,
                "error": denied.value.detail["error_code"],
                "snapshot_supplier_id": str(SUPPLIER_A_ID),
                "registered_template_supplier_id": str(SUPPLIER_B_ID),
                "template_version_id": str(TEMPLATE_B_VERSION_ID),
                "renderer_calls": len(render_calls),
                "template_byte_reads": len(registry.read_calls),
                "blob_calls": dict(blob_store.calls),
                "custody_and_audit_tables_empty": True,
            }, indent=2), encoding="utf-8"
        )


def test_doc_q_command_replay_returns_same_receipt_without_duplicate_custody(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    producer_calls = _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    command = _command(harness)

    first = docq.generate_quote_candidate(
        harness["session_factory"], harness["request"], harness["project"].id,
        command, harness["source_storage"], registry, blob_store,
    )
    assert len(producer_calls) == 2

    def forbidden_replay_producer(*args, **kwargs):
        raise AssertionError("replay must not reread the RT-B.2 snapshot producer")

    monkeypatch.setattr(docq, "prepare_quote_data_snapshot", forbidden_replay_producer)
    second = docq.generate_quote_candidate(
        harness["session_factory"], harness["request"], harness["project"].id,
        command, harness["source_storage"], registry, blob_store,
    )

    assert first["replayed"] is False
    assert second == {**first, "replayed": True}
    assert blob_store.calls["create"] == 1
    with harness["session_factory"]() as db:
        assert db.query(DocumentRecord).count() == 1
        assert db.query(DocumentRevision).count() == 1
        assert db.query(StorageObjectBinding).count() == 1
        assert db.query(AuditEvent).filter_by(event_name=docq.DOCQ_RECEIPT_EVENT).count() == 1


def test_doc_q_rejects_fractional_vnd_before_renderer_and_writes(harness, monkeypatch):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(
        harness, line_count=1, quantities=["0.5"], prices=["101"]
    )
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    render_calls = []

    def forbidden_renderer(*args, **kwargs):
        render_calls.append((args, kwargs))
        raise AssertionError("renderer must not be invoked for fractional VND")

    monkeypatch.setattr(docq, "render_quote_candidate_docx", forbidden_renderer)
    with pytest.raises(HTTPException) as denied:
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            _command(harness), harness["source_storage"], registry, blob_store,
        )
    assert denied.value.status_code == 409
    assert denied.value.detail == {"error_code": "docq_fractional_vnd"}
    assert registry.read_calls == [TEMPLATE_A_VERSION_ID]
    assert render_calls == []
    _assert_no_custody_writes(harness, blob_store)


@pytest.mark.parametrize("tamper", ["snapshot", "bytes"])
def test_doc_q_template_integrity_denied_before_renderer_and_writes(
    harness, monkeypatch, tamper
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    if tamper == "snapshot":
        version = registry.records[TEMPLATE_A_VERSION_ID]
        registry.records[TEMPLATE_A_VERSION_ID] = docq.ApprovedTemplateVersion(
            **{**version.__dict__, "snapshot_sha256": "0" * 64}
        )
        expected = {"error_code": "docq_template_snapshot_mismatch"}
    else:
        altered = template_bytes[:-1] + bytes([template_bytes[-1] ^ 0xFF])
        registry.contents[TEMPLATE_A_VERSION_ID] = altered
        expected = {"error_code": "docq_template_byte_hash_mismatch"}
    blob_store = InMemoryDocumentBlobStore()
    render_calls = []

    def forbidden_renderer(*args, **kwargs):
        render_calls.append((args, kwargs))
        raise AssertionError("renderer must not be invoked for tampered template")

    monkeypatch.setattr(docq, "render_quote_candidate_docx", forbidden_renderer)
    with pytest.raises(HTTPException) as denied:
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            _command(harness), harness["source_storage"], registry, blob_store,
        )
    assert denied.value.status_code == 409
    assert denied.value.detail == expected
    assert render_calls == []
    _assert_no_custody_writes(harness, blob_store)


def test_doc_q_guard_producer_sees_no_uncommitted_document_until_commit(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    observations: list[int] = []

    def producer(
        session_factory, request, project_id, workbench_session_id, group_id, slot_id, storage
    ):
        del request, project_id, workbench_session_id, group_id, slot_id, storage
        with session_factory() as check:
            observations.append(check.query(DocumentRecord).count())
        return copy.deepcopy(snapshot)

    monkeypatch.setattr(docq, "prepare_quote_data_snapshot", producer)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()

    result = docq.generate_quote_candidate(
        harness["session_factory"], harness["request"], harness["project"].id,
        _command(harness), harness["source_storage"], registry, blob_store,
    )

    assert observations == [0, 0]
    assert result["replayed"] is False
    with harness["session_factory"]() as db:
        assert db.query(DocumentRecord).count() == 1


def test_doc_q_finalize_fault_rolls_back_all_and_cleans_own_object_then_retries(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    command = _command(harness)
    real_log_audit_event = docq.log_audit_event
    fail = {"active": True}

    def failing_log_audit_event(session, **kwargs):
        if fail["active"] and kwargs.get("event_name") == docq.DOCQ_RECEIPT_EVENT:
            raise RuntimeError("injected finalize receipt failure")
        return real_log_audit_event(session, **kwargs)

    monkeypatch.setattr(docq, "log_audit_event", failing_log_audit_event)

    with pytest.raises(RuntimeError, match="injected finalize receipt failure"):
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            command, harness["source_storage"], registry, blob_store,
        )

    assert blob_store.calls["create"] == 1
    assert blob_store.calls["cleanup"] == 1
    assert blob_store._objects == {}
    _assert_no_document_rows(harness)

    fail["active"] = False
    result = docq.generate_quote_candidate(
        harness["session_factory"], harness["request"], harness["project"].id,
        command, harness["source_storage"], registry, blob_store,
    )
    assert result["replayed"] is False
    assert blob_store.calls["create"] == 2
    assert blob_store.calls["cleanup"] == 1
    assert len(blob_store._objects) == 1
    with harness["session_factory"]() as db:
        binding = db.get(StorageObjectBinding, UUID(result["binding_id"]))
        assert binding is not None
        assert hashlib.sha256(
            blob_store.object_bytes(object_key=binding.object_key)
        ).hexdigest() == result["candidate_content_sha256"]
        assert db.query(DocumentRecord).count() == 1
        assert db.query(DocumentRevision).count() == 1
        assert db.query(StorageObjectBinding).count() == 1
        assert db.query(AuditEvent).filter_by(
            event_name=docq.DOCQ_RECEIPT_EVENT
        ).count() == 1
        assert db.get(Project, harness["project"].id).row_version == 1


def test_doc_q_fault_after_finalize_returns_rolls_back_and_cleans_own_object(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    real_finalize = docq.storage_service.finalize_storage_revision

    def fail_after_finalize(*args, **kwargs):
        binding = real_finalize(*args, **kwargs)
        assert binding is not None
        raise RuntimeError("injected failure after finalize returned")

    monkeypatch.setattr(
        docq.storage_service, "finalize_storage_revision", fail_after_finalize
    )
    with pytest.raises(RuntimeError, match="injected failure after finalize returned"):
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            _command(harness), harness["source_storage"], registry, blob_store,
        )

    assert blob_store.calls["create"] == 1
    assert blob_store.calls["cleanup"] == 1
    assert blob_store._objects == {}
    _assert_no_document_rows(harness)


def test_doc_q_unverified_cleanup_fails_closed_and_preserves_object(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    blob_store.set_fault("cleanup", "unavailable")
    real_log_audit_event = docq.log_audit_event

    def failing_log_audit_event(session, **kwargs):
        if kwargs.get("event_name") == docq.DOCQ_RECEIPT_EVENT:
            raise RuntimeError("injected finalize receipt failure")
        return real_log_audit_event(session, **kwargs)

    monkeypatch.setattr(docq, "log_audit_event", failing_log_audit_event)
    with pytest.raises(HTTPException) as failed:
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            _command(harness), harness["source_storage"], registry, blob_store,
        )

    assert failed.value.status_code == 503
    assert failed.value.detail["error_code"] == "docq_rollback_cleanup_unverified"
    assert failed.value.detail["cleanup_verified"] is False
    assert blob_store.calls["create"] == 1
    assert blob_store.calls["cleanup"] == 1
    assert len(blob_store._objects) == 1
    _assert_no_document_rows(harness)


def test_doc_q_finalize_fault_preserves_preexisting_object_not_created_by_command(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()

    async def preexisting_create(*, object_key, content, byte_length, expected_sha256):
        del byte_length
        data = b"".join([chunk async for chunk in content])
        assert hashlib.sha256(data).hexdigest() == expected_sha256
        blob_store.seed_object(object_key=object_key, content=data)
        return CreateImmutableResult(CreateImmutableStatus.ALREADY_EXISTS)

    monkeypatch.setattr(blob_store, "create_immutable", preexisting_create)
    real_log_audit_event = docq.log_audit_event

    def failing_log_audit_event(session, **kwargs):
        if kwargs.get("event_name") == docq.DOCQ_RECEIPT_EVENT:
            raise RuntimeError("injected finalize receipt failure")
        return real_log_audit_event(session, **kwargs)

    monkeypatch.setattr(docq, "log_audit_event", failing_log_audit_event)
    with pytest.raises(RuntimeError, match="injected finalize receipt failure"):
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            _command(harness), harness["source_storage"], registry, blob_store,
        )

    assert blob_store.calls["cleanup"] == 0
    assert len(blob_store._objects) == 1
    _assert_no_document_rows(harness)


def test_doc_q_unknown_commit_outcome_is_reported_without_cleanup(
    harness, monkeypatch
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()

    def fail_commit(connection):
        del connection
        raise RuntimeError("injected unknown commit failure")

    event.listen(harness["engine"], "commit", fail_commit)
    try:
        with pytest.raises(HTTPException) as failed:
            docq.generate_quote_candidate(
                harness["session_factory"], harness["request"], harness["project"].id,
                _command(harness), harness["source_storage"], registry, blob_store,
            )
    finally:
        event.remove(harness["engine"], "commit", fail_commit)
    assert failed.value.status_code == 503
    assert failed.value.detail["error_code"] == "docq_commit_outcome_unknown"
    assert blob_store.calls["create"] == 1
    assert blob_store.calls["cleanup"] == 0
    assert len(blob_store._objects) == 1


@pytest.mark.parametrize("tamper", ["changed_command", "receipt"])
def test_doc_q_replay_rejects_changed_request_or_tampered_receipt(
    harness, monkeypatch, tamper
):
    template_bytes = _fixture_bytes()
    snapshot = _snapshot(harness, line_count=3)
    _install_producer(monkeypatch, harness, snapshot)
    registry = _registry(harness, template_bytes)
    blob_store = InMemoryDocumentBlobStore()
    command = _command(harness)
    first = docq.generate_quote_candidate(
        harness["session_factory"], harness["request"], harness["project"].id,
        command, harness["source_storage"], registry, blob_store,
    )
    assert first["replayed"] is False
    if tamper == "changed_command":
        replay_command = dict(command, slot_id=uuid4())
        expected = "idempotency_key_reused"
    else:
        with harness["session_factory"]() as db:
            audit = db.get(AuditEvent, UUID(first["receipt_id"]))
            audit.payload = {**audit.payload, "status": "SENT"}
            db.commit()
        replay_command = command
        expected = "docq_receipt_integrity_failed"

    with pytest.raises(HTTPException) as denied:
        docq.generate_quote_candidate(
            harness["session_factory"], harness["request"], harness["project"].id,
            replay_command, harness["source_storage"], registry, blob_store,
        )

    assert denied.value.status_code == 409
    assert denied.value.detail == {"error_code": expected}
    assert blob_store.calls["create"] == 1
    with harness["session_factory"]() as db:
        assert db.query(DocumentRecord).count() == 1
        assert db.query(DocumentRevision).count() == 1
        assert db.query(StorageObjectBinding).count() == 1
        assert db.query(AuditEvent).filter_by(
            event_name=docq.DOCQ_RECEIPT_EVENT
        ).count() == 1

V3_FIXTURES = FIXTURE_PATH.parent
V3_MANIFEST = V3_FIXTURES / "rt-c-three-company-synthetic-manifest.json"
V3_EXPECTED_QUANTITY_DISPLAY = {
    "3604.32": "3.604,32",
    "0.01": "0,01",
    "2.5": "2,5",
    "19.125": "19,125",
}


def read_v3_manifest_bytes():
    """Read the checked-in fixture with its canonical LF line endings."""
    return V3_MANIFEST.read_bytes().replace(b"\r\n", b"\n")


@pytest.mark.parametrize("token", ["1e3", "1,25", "1.0000000000000000001", 0.5, "NaN", "Infinity", "0",
                                    " 1", "1 ", "01", "1.0", "1.", ".5", "+1", "-1", "0.0", "1_000",
                                    "1000000000000000000", 1, True, None])
def test_v3_reject_noncanonical_money(token):
    with pytest.raises(HTTPException):
        docq.positive_decimal(token)


def test_v3_exact_products_and_total():
    from decimal import Decimal

    value = "999999999999999999.999999999999999999"
    lines = [{"line_id": str(i), "quantity": value} for i in range(150)]
    quote = docq.decimal_quote(lines, {row["line_id"]: value for row in lines})
    exact = 150 * (10**36 - 1)**2
    assert Decimal(quote["total_vnd"]) == Decimal(f"{exact // 10**36}.{exact % 10**36:036d}")
    assert docq.display_vnd(Decimal("0.5")) == "1"
    assert docq.display_vnd(Decimal("0.4999")) == "0"


@pytest.mark.parametrize("case_id", ["anon-3", "anon-150"])
def test_v3_six_documents_and_exact_values(case_id):
    from docx import Document

    raw = read_v3_manifest_bytes()
    manifest = json.loads(raw)
    case = next(item for item in manifest["cases"] if item["case_id"] == case_id)
    companies = {company["supplier_id"]: company for company in manifest["companies"]}
    lines_by_id = {line["line_id"]: line for line in case["lines"]}
    for line in case["lines"]:
        assert type(line["stt"]) is int
        assert line["stt_display"] == f"{line['stt']:02d}"
        assert line["quantity_display"] == V3_EXPECTED_QUANTITY_DISPLAY[line["quantity"]]
    if case_id == "anon-3":
        assert [
            (line["stt"], line["stt_display"], line["quantity"], line["quantity_display"])
            for line in case["lines"]
        ] == [
            (1, "01", "3604.32", "3.604,32"),
            (2, "02", "0.01", "0,01"),
            (1, "01", "2.5", "2,5"),
        ]
    # Display formatting must come from canonical line values, not fixture expectations.
    source_lines = [
        {key: value for key, value in line.items() if key not in {"stt_display", "quantity_display"}}
        for line in case["lines"]
    ]
    for slot in case["slots"]:
        company = companies[slot["supplier_id"]]
        slot_lines_by_id = {line["line_id"]: line for line in slot["lines"]}
        for kind in ("proposal", "actual"):
            prices = {line["line_id"]: line[kind + "_unit_vnd"] for line in slot["lines"]}
            quote = docq.decimal_quote(source_lines, prices)
            assert quote["total_vnd"] == slot["totals"][kind + "_exact"]
            assert quote["total_display"] == slot["totals"][kind + "_display"]
            for row, expected in zip(quote["lines"], slot["lines"], strict=True):
                for field in ("unit_vnd", "amount_vnd", "unit_display", "amount_display"):
                    assert row[field] == expected[kind + "_" + field]
            if kind == "actual":
                for row in quote["lines"]:
                    manifest_line = lines_by_id[row["line_id"]]
                    assert row["line_id"] == manifest_line["line_id"]
                    assert type(row["stt"]) is int and row["stt"] == manifest_line["stt"]
                    assert row["quantity"] == manifest_line["quantity"]
                    assert row["stt_display"] == manifest_line["stt_display"]
                    assert row["quantity_display"] == manifest_line["quantity_display"]
                continue
            template = (V3_FIXTURES / company["template_file"]).read_bytes()
            quote.update(mapping=company, terms=slot["terms"])
            document = Document(io.BytesIO(docq.render_synthetic_docx(template, quote)))
            table = document.tables[company["table_index"]]
            assert table.rows[-1].cells[-1].text == slot["totals"]["proposal_display"]
            assert len(table.rows) == len(case["lines"]) + 4
            for index, row in enumerate(quote["lines"]):
                manifest_line = lines_by_id[row["line_id"]]
                slot_line = slot_lines_by_id[row["line_id"]]
                values = [cell.text for cell in table.rows[index + 2 + row["section"]].cells]
                numbers = [
                    manifest_line["unit"],
                    manifest_line["quantity_display"],
                    slot_line["proposal_unit_display"],
                    slot_line["proposal_amount_display"],
                ]
                expected = [manifest_line["stt_display"], manifest_line["name"], manifest_line["spec"], *numbers]
                if company["issuer_key"] == "ANON-02":
                    expected = [manifest_line["stt_display"], manifest_line["name"] + "\n" + manifest_line["spec"], *numbers]
                if company["issuer_key"] == "ANON-03":
                    expected = [manifest_line["stt_display"], manifest_line["name"], *numbers, manifest_line["spec"]]
                assert values == expected
                assert row["line_id"] == manifest_line["line_id"]
                assert type(row["stt"]) is int and row["stt"] == manifest_line["stt"]
                assert row["quantity"] == manifest_line["quantity"]
                assert row["stt_display"] == manifest_line["stt_display"]
                assert row["quantity_display"] == manifest_line["quantity_display"]
            body = document.element.body.xml
            assert "{{" not in body and all(value in body for value in slot["terms"].values())
            with pytest.raises(HTTPException):
                docq.render_synthetic_docx(template, {**quote, "terms": {"TAX": "unknown"}})
    assert hashlib.sha256(raw).hexdigest() == docq.DOCQ_V3_SOURCE
    for slot in case["slots"]:
        case_selected, slot_selected, company_selected = docq.SyntheticSource(
            raw, case_id, UUID(slot["slot_id"])
        ).selection()
        assert case_selected["case_id"] == case_id
        assert slot_selected["slot_id"] == slot["slot_id"]
        assert company_selected["supplier_id"] == slot["supplier_id"]
    with pytest.raises(HTTPException) as denied:
        docq.SyntheticSource(
            raw + b" ", case_id, UUID(case["slots"][0]["slot_id"])
        ).selection()
    assert denied.value.status_code == 409
    assert denied.value.detail == {"error_code": "docq_source_changed"}
