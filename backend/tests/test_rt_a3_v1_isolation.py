"""The bounded internal owner leaves the public V1 contract unchanged."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.main import app
from app.modules.project_master_data.asset_review_line_schemas import ValidateProjectAssetLineRequest
from app.modules.project_master_data.asset_workbench_schemas import ConfirmProjectAssetWorkbenchRequest


def test_internal_price_work_routes_are_not_registered():
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any("/price-work" in path or "/v2/" in path and "/projects" in path for path in paths)


def test_v1_line_command_discriminator_remains_closed():
    command = {"command_id": uuid4(), "confirm": True, "expected_row_version": 1, "expected_case_version": "0" * 64}
    assert ValidateProjectAssetLineRequest.model_validate(
        command | {"contract_version": "asset-line-validation-v1"}
    ).expected_row_version == 1
    with pytest.raises(ValidationError):
        ValidateProjectAssetLineRequest.model_validate(command | {"contract_version": "asset-line-validation-v2"})


def test_v1_workbench_discriminator_remains_closed():
    command = {"command_id": uuid4(), "confirm": True, "expected_project_row_version": 1,
               "expected_case_version": "0" * 64, "expected_seal_id": uuid4(), "expected_authoritative_set_sha256": "1" * 64,
               "expected_membership_version": 1, "expected_line_versions": [{"line_id": uuid4(), "row_version": 1}],
               "reason_note": None, "supersedes_confirmation_id": None}
    assert ConfirmProjectAssetWorkbenchRequest.model_validate(
        command | {"contract_version": "asset-workbench-confirmation-v1"}
    ).expected_project_row_version == 1
    with pytest.raises(ValidationError):
        ConfirmProjectAssetWorkbenchRequest.model_validate(command | {"contract_version": "asset-workbench-confirmation-v2"})
