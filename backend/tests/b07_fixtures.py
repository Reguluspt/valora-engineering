"""Exercise the private synthetic exchange with real proposal, custody and audit transactions."""
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool
from tests.test_rt_c_exchange_postgresql import rt_c_binding


import json
import os
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import auth
from app.modules.document_workspace.infrastructure.local_filesystem_document_blob_store import LocalFilesystemDocumentBlobStore
from app.modules.project_master_data.application import doc_q_commands as docq
from app.modules.project_master_data.application import rt_c_exchange as exchange
from app.modules.project_master_data.nccq_proposal_schemas import ProposalToken
from tests.test_doc_q_quote_candidate import SyntheticTemplateRegistry, _fixture_bytes
from tests.test_rt_b2_history_postgresql import ORIGIN, RetainedQuotationFiles, build_scenario


from tests.test_rt_c_exchange_postgresql import _permissions, _seed_v3


def prepare_v1(local_roles, tmp_path, monkeypatch, line_count, exercise):
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)

    def consume(open_app, request, source_storage, snapshot, target, reconfirm_price, change_spec):
        org, project, actor = target["org"].id, target["project"].id, target["user"].id
        _permissions(local_roles[0], actor)
        template = docq.build_approved_template_version(
            organization_id=org, template_version_id=UUID("b34c2379-1e1d-4727-a51a-1a98fbf04cdb"),
            supplier_id=UUID(snapshot["supplier"]["id"]), status="approved", company_code=docq.DOCQ_PILOT_COMPANY_CODE,
            source_reference_sha256=exchange.TEMPLATE_SOURCE_SHA256,
            content_sha256=exchange.TEMPLATE_CONTENT_SHA256, byte_length=len(_fixture_bytes()),
        )
        registry = SyntheticTemplateRegistry()
        registry.add(template, _fixture_bytes())
        candidate_root = tmp_path / "candidates"
        return_root = tmp_path / "returns"
        if os.name == "nt":
            candidates = RetainedQuotationFiles(candidate_root)
            returns = RetainedQuotationFiles(return_root)
        else:
            candidate_root.mkdir()
            return_root.mkdir()
            candidates = LocalFilesystemDocumentBlobStore(root=candidate_root)
            returns = LocalFilesystemDocumentBlobStore(root=return_root)
        token = ProposalToken.model_validate(snapshot["preparation"])
        generation = docq.QuoteCandidateCommand(
            contract_version=docq.DOCQ_CANDIDATE_CONTRACT, command_id=uuid4(), workbench_session_id=token.session_id,
            group_id=UUID(snapshot["group_id"]), slot_id=UUID(snapshot["slot_id"]), template_version_id=template.template_version_id,
        )
        generated = docq.generate_quote_candidate(open_app, request, project, generation, source_storage, registry, candidates)
        ref = exchange.RevisionRef(document_id=UUID(generated["document_id"]), revision_id=UUID(generated["revision_id"]),
                                   sha256=generated["candidate_content_sha256"])
        pilot = exchange.SyntheticPilot(
            organization_id=org, project_id=project, actor_user_id=actor, workbench_session_id=token.session_id,
            group_id=generation.group_id, slot_id=generation.slot_id, supplier_id=template.supplier_id,
            template_version_id=template.template_version_id, generation_command_id=generation.command_id, candidate=ref,
        )
        exercise([pilot], token, target, open_app, request, source_storage, candidates, returns,
                 [], None, None, snapshot)

    # Include an actual issuer column in the retained DOCX before hashing and extraction.
    from tests import test_rt_b2_history_postgresql as history

    add_table = history._add_table

    def with_supplier(document, title, rows):
        if "Đơn giá thẩm định" in rows[0]:
            rows = [[*rows[0], "Synthetic historical issuer 1"], *[[*row, "15.500"] for row in rows[1:]]]
        add_table(document, title, rows)

    with monkeypatch.context() as context:
        context.setattr(history, "_add_table", with_supplier)
        build_scenario(tmp_path, local_roles, populate=True, line_count=line_count, consume_quote_snapshot=consume)


def prepare_v3(local_roles, tmp_path, monkeypatch, line_count, exercise):
    from tests.test_doc_q_quote_candidate import V3_FIXTURES, read_v3_manifest_bytes

    # Both cases deliberately use the same supplier UUIDs and different tenants.
    # local_roles binds each size to its own verified database before seeding.
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    raw = read_v3_manifest_bytes()
    case = next(row for row in json.loads(raw)["cases"] if row["case_id"] == f"anon-{line_count}")
    with Session(local_roles[1]) as witness:
        from app.modules.project_master_data.models import Supplier
        assert not witness.scalar(select(Supplier.id).where(
            Supplier.id.in_([UUID(slot["supplier_id"]) for slot in case["slots"]])).limit(1)), (
                "Each three-slot case needs an isolated database")
    target, open_app, request, files, token = _seed_v3(local_roles, tmp_path, case, monkeypatch)
    org, project, actor = target["org"].id, target["project"].id, target["user"].id
    registry = SyntheticTemplateRegistry()
    candidates = RetainedQuotationFiles(tmp_path / "candidates")
    returns = RetainedQuotationFiles(tmp_path / "returns")
    pilots = []
    document_ids = []
    for slot in case["slots"]:
        source = docq.SyntheticSource(raw, case["case_id"], UUID(slot["slot_id"]))
        _, _, company = source.selection()
        content = (V3_FIXTURES / company["template_file"]).read_bytes()
        version = docq.build_approved_template_version(
            organization_id=org, template_version_id=UUID(slot["template_version_id"]),
            supplier_id=UUID(slot["supplier_id"]), status="approved", company_code=company["issuer_key"],
            source_reference_sha256=docq.DOCQ_V3_SOURCE, content_sha256=company["template_sha256"],
            byte_length=len(content))
        registry.add(version, content)
        generation = docq.QuoteCandidateCommand(contract_version=docq.DOCQ_V3, command_id=uuid4(),
            workbench_session_id=token.session_id, group_id=UUID(case["group_id"]), slot_id=source.slot_id,
            template_version_id=version.template_version_id)
        if not pilots:
            wrong = UUID(case["slots"][1]["template_version_id"])
            with pytest.raises(HTTPException, match="docq_source_scope_mismatch"):
                docq.generate_quote_candidate(open_app, request, project, generation.model_copy(
                    update={"template_version_id": wrong}), files, registry, candidates, source=source)
        result = docq.generate_quote_candidate(open_app, request, project, generation, files, registry, candidates,
                                               source=source, document_ids=tuple(document_ids))
        replay = docq.generate_quote_candidate(open_app, request, project, generation, files, registry, candidates,
                                               source=source, document_ids=tuple(document_ids))
        assert replay == {**result, "replayed": True}
        exact = result["decimal_snapshot"]
        assert exact["total_vnd"] == slot["totals"]["proposal_exact"]
        assert exact["total_display"] == slot["totals"]["proposal_display"]
        ref = exchange.RevisionRef(document_id=UUID(result["document_id"]), revision_id=UUID(result["revision_id"]),
                                   sha256=result["candidate_content_sha256"])
        document_ids.append(ref.document_id)
        pilots.append(exchange.SyntheticPilot(
            organization_id=org, project_id=project, actor_user_id=actor, workbench_session_id=token.session_id,
            group_id=generation.group_id, slot_id=source.slot_id, supplier_id=version.supplier_id,
            template_version_id=version.template_version_id, generation_command_id=generation.command_id,
            candidate=ref, source=source))
    print(f"V3 generation PASS: {line_count} lines, 3 candidates", flush=True)
    exercise(pilots, token, target, open_app, request, files, candidates, returns, document_ids,
             registry, case, None)

def b07_roles(line_count):
    """Authenticate every checkout against the exact size-specific database and role."""
    binding = rt_c_binding(line_count, b07=True)
    assert os.environ.get("VALORA_RT_C_CHROMIUM"), "Full CI must exercise Chromium on both RT-C sizes"
    engines = []
    try:
        for kind in ("migrator", "app", "admission"):
            role = f"b07_{line_count}_{kind}"
            url = URL.create("postgresql+psycopg", host="127.0.0.1", port=binding["port"],
                             database=binding["database"], username=role,
                             password=os.environ[f"VALORA_{role.upper()}_PASSWORD"])
            engine = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5})
            engines.append(engine)

            @event.listens_for(engine, "checkout")
            def verify(raw, _record, _proxy, expected_role=role):
                with raw.cursor() as cursor:
                    cursor.execute("""
                        SELECT d.datname, current_user, session_user, d.oid, shobj_description(d.oid, 'pg_database'),
                               host(inet_server_addr()), inet_server_port(), pg_postmaster_start_time()::text,
                               current_setting('server_version_num')::int / 10000, current_setting('fsync'),
                               r.rolsuper, r.rolbypassrls, r.rolcreatedb, r.rolcreaterole, r.rolreplication, r.rolinherit,
                               EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
                        FROM pg_database d JOIN pg_roles r ON r.rolname = current_user
                        WHERE d.datname = current_database()
                    """)
                    assert cursor.fetchone() == (
                        binding["database"], expected_role, expected_role, binding["oid"], binding["marker"],
                        binding["address"], binding["port"], binding["started"], 16, "on",
                        False, False, False, False, False, False, False,
                    )
                    cursor.execute("SELECT version_num FROM public.alembic_version")
                    assert cursor.fetchall() == [("b2252c0f0002",)]
                raw.rollback()

        yield tuple(engines)
    finally:
        for engine in engines:
            engine.dispose()
