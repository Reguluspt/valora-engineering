"""The migrated B1 tables do not activate public Supplier Quotes or derived selection."""

from fastapi.testclient import TestClient

from app.api.auth import get_cookie_keys
from app.db.session import engine
from app.main import app
from app.modules.document_workspace.domain.document_blob_store import InMemoryDocumentBlobStore
from tests.rt_b1_pg_lanes import B1, check_base
from tests.test_rt_b1_group_trio_postgresql import _execute, _partition, admitted as _admitted, roles as _roles


roles = _roles
admitted = _admitted


def test_b1_schema_keeps_v1_supplier_routes_and_coverage(admitted, monkeypatch):
    assert check_base(engine) == ("candidate", B1)
    routes = app.openapi()["paths"]
    assert any(route.endswith("/supplier-quotes/confirm") and "post" in operations for route, operations in routes.items())
    assert all("supplier-group" not in route and not route.startswith("/api/v2") for route in routes)

    base = f"/api/v1/projects/{admitted['project_id']}"
    monkeypatch.setattr(app.state, "document_blob_store", InMemoryDocumentBlobStore(), raising=False)
    with TestClient(app) as client:
        client.cookies.set(get_cookie_keys()[0], admitted["cookie"])
        before = {path: client.get(base + path) for path in ("/case-state", "/supplier-quotes", "/supplier-quotes/preparation")}
        for result in before.values():
            assert result.status_code == 200
        assert _execute(admitted, _partition(admitted))["revision_no"] == 1
        for path, result in before.items():
            after = client.get(base + path)
            assert after.status_code == 200 and after.json() == result.json()
