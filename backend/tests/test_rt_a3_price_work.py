"""Strict Price Work source and operator command inputs."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.project_master_data.application.price_work_commands import RetainedPriceSource


def _material():
    return {
        "category": "internet_survey", "origin": "Retained synthetic supplier-independent price catalog",
        "reference": "https://www.example.com/survey/retained-item", "locator": "page 4, item 8",
        "effective_date": None, "unknown_date_reason": "Publication date unknown",
        "captured_at": datetime(2026, 1, 1, tzinfo=timezone.utc), "capture_method": "manual_transcription",
        "retained_text": "Synthetic retained independent price source excerpt for testing.",
        "limitations": "Only applicable to the recorded condition", "explanation": None,
        "value": {"amount": "120.00", "range_upper": None, "currency": "VND", "unit_basis": "ea",
                  "quantity_basis": "1", "tax": "excluded", "delivery": "separate",
                  "condition": "recorded new condition", "locator": "page 4, item 8"},
    }


@pytest.mark.parametrize("change", [
    {"category": "prior_appraisal_result"},
    {"category": "supplier_quote"},
    {"category": "ai_generated"},
    {"retained_text": "https://www.example.com/no-material"},
    {"reference": "http://www.example.com/insecure"},
    {"reference": "https://127.0.0.1/private"},
    {"reference": "https://www.example.com/?secret=reject"},
    {"unknown_date_reason": None},
    {"effective_date": "2026-01-02"},
    {"review_due_at": "2026-01-02"},
    {"retained_text": "<script>untrusted input</script>"},
])
def test_rejects_out_of_contract_material(change):
    with pytest.raises(ValidationError):
        RetainedPriceSource.model_validate(_material() | change)


@pytest.mark.parametrize("amount", [120.0, "NaN", "-1", "1.000000001"])
def test_rejects_inexact_numeric(amount):
    raw = _material()
    raw["value"]["amount"] = amount
    with pytest.raises(ValidationError):
        RetainedPriceSource.model_validate(raw)


def test_exact_explanation_inputs_are_distinct_and_currency_bound():
    raw = _material()
    input_id = uuid4()
    raw.update({
        "category": "unit_price_explanation", "capture_method": "authored_explanation", "reference": None,
        "explanation": {"method": "sum_of_scaled_source_values", "units": "ea", "currency": "VND",
                        "proposed_basis_value": "120.00", "assumptions": "Exact basis",
                        "calculations": "One scaled condition", "inputs": [{"evidence_revision_id": input_id, "coefficient": "2"}]},
    })
    assert RetainedPriceSource.model_validate(raw).explanation.inputs[0].evidence_revision_id == input_id
    raw["explanation"]["inputs"] *= 2
    with pytest.raises(ValidationError):
        RetainedPriceSource.model_validate(raw)
