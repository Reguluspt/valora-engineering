"""Typed and canonical cutover inputs without service or database side effects."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.project_master_data.application.case_cutover_authority import CutoverIdentity, request_digest
from app.modules.project_master_data.case_cutover_schemas import CONTRACT_VERSION, CutoverCommand


@pytest.fixture
def envelope():
    return {
        "command_id": uuid4(),
        "contract_version": CONTRACT_VERSION,
        "confirm": True,
        "expected_policy_mode": "V1",
        "expected_policy_epoch": 0,
        "expected_policy_row_version": 1,
        "expected_project_row_version": 5,
        "session_id": uuid4(),
        "seal_id": uuid4(),
        "membership_version": 1,
        "authoritative_set_sha256": "a" * 64,
        "line_versions_sha256": "b" * 64,
        "case_sha256": "c" * 64,
        "preview_sha256": "d" * 64,
        "admission_id": uuid4(),
        "reason": "Synthetic cutover proof",
    }


@pytest.mark.parametrize(("field", "invalid"), [
    ("confirm", 1), ("confirm", "true"), ("confirm", False),
    ("expected_policy_mode", "V2_ACTIVE"), ("expected_policy_epoch", False),
    ("expected_policy_epoch", 1), ("expected_policy_row_version", "1"),
    ("expected_project_row_version", 0), ("membership_version", True),
    ("preview_sha256", "F" * 64), ("case_sha256", "c" * 64 + "\n"),
    ("authoritative_set_sha256", 0), ("line_versions_sha256", "short"),
    ("command_id", 1), ("reason", " "), ("reason", "a\x00b"), ("reason", "x" * 1001),
    ("contract_version", "unversioned"), ("organization_id", "injected"),
    ("actor_user_id", "injected"), ("request_sha256", "0" * 64),
])
def test_rejects_altered_envelopes(envelope, field, invalid):
    with pytest.raises(ValidationError):
        CutoverCommand.model_validate(envelope | {field: invalid})


def test_digest_binds_all_fields_to_scope_and_original_actor(envelope):
    identity = CutoverIdentity(uuid4(), uuid4(), uuid4(), "0" * 64, envelope["session_id"], 1, (), ())
    project = uuid4()
    command = CutoverCommand(**envelope)
    digest = request_digest(identity, project, command)
    assert digest == request_digest(identity, project, CutoverCommand(**dict(reversed(list(envelope.items())))))
    assert digest != request_digest(identity, uuid4(), command)
    another_actor = CutoverIdentity(identity.organization_id, uuid4(), uuid4(), "0" * 64,
                                    envelope["session_id"], 1, (), ())
    assert digest != request_digest(another_actor, project, command)
    for field in ("command_id", "admission_id", "session_id", "seal_id"):
        assert digest != request_digest(identity, project, CutoverCommand(**(envelope | {field: uuid4()})))
    assert digest != request_digest(identity, project, CutoverCommand(**(envelope | {"reason": "Other"})))
