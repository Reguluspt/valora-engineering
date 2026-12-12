"""Strict internal binding schema and semantic digest regression tests."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.project_master_data.supplier_group_schemas import COMMAND


def _request():
    return dict(
        expected_epoch=1, expected_policy_row_version=2, expected_project_row_version=7,
        expected_group_revision_id=None, expected_group_revision_no=0, expected_invocation_sha256="1" * 64,
        workbench_session_id=uuid4(), contract_version="supplier-group-v2", confirm=True,
        operation="set_partition", command_id=uuid4(),
        groups=[dict(group_id=uuid4(), group_name="Synthetic group", line_ids=[uuid4()],
                     new_supplier_ids=[uuid4(), uuid4(), uuid4()])],
    )


@pytest.mark.parametrize("mutation", [
    {"organization_id": str(uuid4())}, {"actor_user_id": str(uuid4())}, {"expected_epoch": 0},
    {"expected_epoch": True}, {"expected_policy_row_version": "2"},
    {"confirm": False}, {"confirm": "true"}, {"expected_policy_row_version": 1},
    {"expected_group_revision_no": 1}, {"contract_version": "supplier-group-v1"}, {"operation": "merge"},
])
def test_authority_and_operation_fields_are_closed(mutation):
    with pytest.raises(ValidationError):
        COMMAND.validate_python(_request() | mutation)


@pytest.mark.parametrize("fault", ["duplicate-line", "duplicate-supplier", "too-many-lines", "empty-name"])
def test_partition_is_bounded_and_unambiguous(fault):
    payload = _request()
    group, = payload["groups"]
    if fault == "duplicate-line":
        group["line_ids"] *= 2
    elif fault == "duplicate-supplier":
        group["new_supplier_ids"][0] = group["new_supplier_ids"][1]
    elif fault == "too-many-lines":
        group["line_ids"] = [uuid4() for _ in range(151)]
    else:
        group["group_name"] = "\t\n"
    with pytest.raises(ValidationError):
        COMMAND.validate_python(payload)
