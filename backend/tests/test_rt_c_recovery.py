"""Coverage depends on the confirmed supplier's material, independently of working price."""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.project_master_data.application import rt_c_recovery as recovery
from app.modules.project_master_data.application.nccq_authority import quote_material_sha256
from app.modules.project_master_data.application.supplier_group_authority import _line_semantics


def test_actual_eligibility_preserves_price_only_change_and_holds_changed_line(monkeypatch):
    org, project, group_id, slot_id, supplier_id, currency_id, unit_id = (uuid4() for _ in range(7))
    pilot = SimpleNamespace(organization_id=org, project_id=project, group_id=group_id,
                            slot_id=slot_id, supplier_id=supplier_id)
    issuer = SimpleNamespace(supplier_id=supplier_id, digest="issuer")
    slot = SimpleNamespace(id=slot_id, issuer=issuer)
    lines = [
        SimpleNamespace(id=uuid4(), asset_name=name, description="Synthetic specification", quantity=Decimal("1"),
                        unit_id=unit_id, brand_id=None, manufacturer_id=None, appraised_currency_id=currency_id,
                        appraised_unit_price=Decimal("100"))
        for name in ("Asset A", "Asset B")
    ]
    recipient = SimpleNamespace(id=uuid4(), status="active", legal_name="Synthetic recipient")
    snapshot = SimpleNamespace(project=SimpleNamespace(id=project, customer_id=recipient.id), lines=lines, references={
        ("Unit", unit_id): SimpleNamespace(code="item", unit_type="count", status="active"),
        ("Currency", currency_id): SimpleNamespace(code="VND", status="active"),
    })
    terms = SimpleNamespace(currency="VND")
    admission = SimpleNamespace(terms_sha256="terms")
    handoffs = {line.id: SimpleNamespace(terms_sha256="terms", spec_sha256="spec", identity_sha256="identity")
                for line in lines}
    membership = SimpleNamespace(id=group_id, lines=[(line.id, "prior") for line in lines], slots=[slot])
    basis = {"work_confirmation_id": str(uuid4()), "recipient": {"id": str(recipient.id), "name": recipient.legal_name},
             "actual_dependencies": {
        str(line.id): quote_material_sha256(group_id, slot_id, issuer, _line_semantics(snapshot, line),
                                            currency_id, handoffs[line.id], admission.terms_sha256)
        for line in lines
    }}
    monkeypatch.setattr(recovery, "declare_inputs", lambda *args, **kwargs: None)
    monkeypatch.setattr(recovery, "read_authority", lambda *args: snapshot)
    monkeypatch.setattr(recovery, "admitted", lambda *args, **kwargs: (admission, terms))
    monkeypatch.setattr(recovery, "scoped_one", lambda *args, **kwargs: recipient)
    monkeypatch.setattr(recovery, "group_state", lambda *args: SimpleNamespace(groups=[membership]))
    monkeypatch.setattr(recovery, "supplier_catalog", lambda *args: SimpleNamespace(issuers={supplier_id: issuer}))
    monkeypatch.setattr(recovery, "load_handoffs", lambda *args: (handoffs, {}))
    monkeypatch.setattr(recovery, "current_identity", lambda *args: True)

    lines[0].appraised_unit_price = Decimal("175")
    assert recovery._eligible_lines(None, pilot, basis, ()) == (tuple(sorted(str(line.id) for line in lines)), ())
    lines[1].quantity = Decimal("2")
    assert recovery._eligible_lines(None, pilot, basis, ()) == ((str(lines[0].id),), (str(lines[1].id),))
    recipient.legal_name = "Changed synthetic recipient"
    with pytest.raises(HTTPException, match="rt_c_recipient_changed"):
        recovery._eligible_lines(None, pilot, basis, ())


@pytest.mark.parametrize("case_index,slot_index,change,hold", [
    (0, 0, "delta", "TOTAL_MISMATCH"),
    (0, 1, "condition", "Cần xác nhận"),
    (1, 2, "missing", "MISSING_LINES"),
    (0, 0, "line", "LINE_AMOUNT_MISMATCH"),
])
def test_v3_preserve_return_discrepancies(case_index, slot_index, change, hold):
    import json
    from uuid import UUID

    from app.modules.project_master_data.application import doc_q_commands as docq
    from app.modules.project_master_data.application import rt_c_exchange as exchange
    from tests.test_doc_q_quote_candidate import read_v3_manifest_bytes
    from tests.test_rt_c_exchange_postgresql import _v3_return

    content = read_v3_manifest_bytes()
    case = json.loads(content)["cases"][case_index]
    slot = case["slots"][slot_index]
    pilot = SimpleNamespace(source=docq.SyntheticSource(content, case["case_id"], UUID(slot["slot_id"])))
    returned = _v3_return(slot, case["lines"], uuid4())
    assert not exchange._compare_return(pilot, returned)["holds"]
    if change == "delta":
        returned = returned.model_copy(update={"reported_total_vnd": str(Decimal(returned.reported_total_vnd) + 10)})
    elif change == "condition":
        returned = returned.model_copy(update={"terms": {k: v for k, v in returned.terms.items() if k != "INSTALLATION"}})
    elif change == "missing":
        returned = returned.model_copy(update={"lines": returned.lines[:-1]})
    else:
        wrong = returned.lines[0].model_copy(update={"amount_vnd": "1"})
        returned = returned.model_copy(update={"lines": (wrong, *returned.lines[1:])})
    original = returned.model_dump_json()
    comparison = exchange._compare_return(pilot, returned)
    assert hold in comparison["holds"]
    assert original == returned.model_dump_json()
    if change == "delta":
        assert Decimal(returned.reported_total_vnd) - Decimal(comparison["calculation"]["total_vnd"]) == 10
    if change == "missing":
        assert len(comparison["calculation"]["lines"]) == 149
    with pytest.raises(HTTPException, match="rt_c_return_scope_mismatch"):
        exchange._compare_return(pilot, returned.model_copy(update={"lines": (*returned.lines, returned.lines[0])}))


@pytest.mark.parametrize("local", [True, False])
def test_rt_c_size_binding_rejects_mixed_or_reused_database(monkeypatch, local):
    import json

    from tests.test_rt_c_exchange_postgresql import rt_c_binding

    for key in ("VALORA_RT_C_CI_BINDINGS", "VALORA_RT_C_LOCAL_BINDINGS", "GITHUB_ACTIONS", "CI"):
        monkeypatch.delenv(key, raising=False)
    if not local:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
        monkeypatch.setenv("CI", "true")
    key = "VALORA_RT_C_LOCAL_BINDINGS" if local else "VALORA_RT_C_CI_BINDINGS"
    system = "7723253071457140632"
    bindings = {
        str(size): {
            "database": f"valora_rt_c_synthetic_{size}", "line_count": size,
            "oid": 16000 + size, "system": system, "address": "127.0.0.1" if local else "172.18.0.2",
            "port": 55432 if local else 5432, "started": "2026-01-01 00:00:00+00",
            "marker": f"VALORA-252-RT-C-THREE-SLOTS/SYNTHETIC-ONLY/{system}/{size}",
        }
        for size in (3, 150)
    }
    monkeypatch.setenv(key, json.dumps(bindings))
    assert rt_c_binding(3) == bindings["3"]
    assert rt_c_binding(150) == bindings["150"]
    for change in (
        {"oid": bindings["3"]["oid"]},
        {"database": bindings["3"]["database"]},
        {"line_count": 3},
        {"marker": bindings["3"]["marker"]},
        {"system": "1"},
        {"port": 55433},
        {"address": "192.0.2.1"},
    ):
        monkeypatch.setenv(key, json.dumps({**bindings, "150": {**bindings["150"], **change}}))
        with pytest.raises(AssertionError):
            rt_c_binding(150)
    monkeypatch.setenv(key, json.dumps({"3": bindings["3"]}))
    with pytest.raises(AssertionError):
        rt_c_binding(3)
