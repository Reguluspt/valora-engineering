"""Pure R2 proposal and handoff contract vectors."""

from decimal import Decimal
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError
import pytest

from app.modules.project_master_data.application.nccq_authority import (
    ProposalPosition, ProposalValue, cell_sha256, live_value, snapshot_sha256,
)
from app.modules.project_master_data.nccq_history_schemas import PriceWorkHandoff
from app.modules.project_master_data.nccq_proposal_schemas import ProposalCommand, automatic_amounts


@pytest.mark.parametrize(("amount", "outcome"), [
    ("0", None), ("6", None), ("7", (7, 8, 8)), ("100", (100, 105, 110)),
    ("123.01", None), ("123.00", (123, 129, 135)), ("9999999999999", (9999999999999, 10499999999998, 10999999999998)),
    ("10000000000000", None), ("Infinity", None), ("NaN", None),
])
def test_exact_automatic_price_vectors(amount, outcome):
    assert automatic_amounts(Decimal(amount)) == outcome


def invocation():
    group = uuid4()
    token = dict(auth_incarnation_sha256="1" * 64, session_id=uuid4(), session_row_version=1, epoch=1,
                 policy_row_version=2, project_row_version=2, seal_id=uuid4(), confirmation_id=uuid4(),
                 group_revision=dict(id=uuid4(), number=1), proposal_revision=dict(id=None, number=0),
                 supplier_sha256="2" * 64, material_sha256="3" * 64, handoff_sha256="4" * 64)
    cell = dict(group_id=group, line_id=uuid4(), slot_id=uuid4(), expected_cell_sha256="6" * 64)
    return dict(contract_version="nccq-proposal-v1", command_id=uuid4(), token=token, operation="patch", group_id=group,
                edits=[dict(**cell, action="set", amount_vnd="999999999999999999")])


@pytest.mark.parametrize("price", [7, "0", "007", "+7", "-7", "7.0", "7e0", "7.000", "1000000000000000000"])
def test_manual_wire_rejects_noncanonical_amounts(price):
    data = invocation()
    data["edits"][0]["amount_vnd"] = price
    with pytest.raises(ValidationError):
        TypeAdapter(ProposalCommand).validate_python(data)


def test_manual_outside_automatic_band_is_valid_and_clear_is_explicit():
    data = invocation()
    adapter = TypeAdapter(ProposalCommand)
    assert adapter.validate_python(data).edits[0].amount_vnd == "999999999999999999"
    data["edits"][0]["action"] = "clear"
    with pytest.raises(ValidationError):
        adapter.validate_python(data)
    del data["edits"][0]["amount_vnd"]
    assert adapter.validate_python(data).edits[0].action == "clear"


@pytest.mark.parametrize("change", ["duplicate", "cross-group", "nonempty-root", "extra"])
def test_closed_command_cas(change):
    data = invocation()
    if change == "duplicate":
        data["edits"] *= 2
    elif change == "cross-group":
        data["edits"][0]["group_id"] = uuid4()
    elif change == "nonempty-root":
        data["token"]["proposal_revision"]["number"] = 1
    else:
        data["actor_id"] = uuid4()
    with pytest.raises(ValidationError):
        TypeAdapter(ProposalCommand).validate_python(data)


def test_snapshot_digest_and_price_only_refresh_preserve_manual():
    group, line, slot, supplier = (uuid4() for _ in range(4))
    old = ProposalPosition(group, line, slot, supplier, "material", "price-1", "terms", Decimal(100), Decimal(100), Decimal(100),
                           "version", True, None, True, True, True)
    new = ProposalPosition(group, line, slot, supplier, "material", "price-2", "terms", Decimal(105), Decimal(100), Decimal(100),
                           "version", True, None, True, False, True)
    manual = ProposalValue("MANUAL", Decimal(600), provenance={"origin": "manual"}).saved(old)
    auto = ProposalValue("AUTO", Decimal(100), provenance={"origin": "auto"}).saved(old)
    assert live_value(new, manual) == manual
    assert live_value(new, auto).state == "STALE"
    assert snapshot_sha256({old.key: manual}) != snapshot_sha256({old.key: auto})
    assert cell_sha256(old.key, manual) != cell_sha256((group, line, uuid4()), manual)


def test_handoff_supports_exact_150_lines_and_rejects_duplicate_identity_keys():
    lines = [dict(line_id=uuid4(), outcome="NEW", review_note="Explicit synthetic classification") for _ in range(150)]
    assert len(PriceWorkHandoff(version=1, lines=lines).lines) == 150
    with pytest.raises(ValidationError):
        PriceWorkHandoff(version=1, lines=lines[:-1] + lines[:1])


def test_handoff_does_not_infer_historical_selection_for_new_line():
    line = dict(line_id=uuid4(), outcome="NEW", review_note="Explicit synthetic classification", result_id=uuid4())
    with pytest.raises(ValidationError):
        PriceWorkHandoff(version=1, lines=[line])
