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
