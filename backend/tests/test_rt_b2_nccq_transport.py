"""Real synthetic NCCQ application transport and production route isolation."""

import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
import uvicorn

from app.api import auth
from app.main import app as production_app
from tests.rt_b2_nccq_browser_app import PREFIX, create_browser_app
from tests.test_rt_b2_history_postgresql import ORIGIN, build_scenario, candidate_roles as _candidate_roles


candidate_roles = _candidate_roles


def test_nccq_routes_absent_from_production():
    assert all(not getattr(route, "path", "").startswith("/_nccq") for route in production_app.routes)
    assert all(not path.startswith("/_nccq") for path in production_app.openapi()["paths"])
    with TestClient(production_app) as client:
        assert client.get("/_nccq/").status_code == 404
        assert client.get(f"{PREFIX}/cases").status_code == 404


def proposal_patch(projection, prices):
    group = projection["groups"][0]
    cells = [(line["id"], cell) for line in group["lines"] for cell in line["cells"]]
    return dict(contract_version="nccq-proposal-v1", operation="patch", command_id=str(uuid4()), token=projection["token"],
                group_id=group["id"], edits=[dict(action="set", group_id=group["id"], line_id=line_id, slot_id=cell["slot_id"],
                    expected_cell_sha256=cell["sha256"], amount_vnd=amount) for (line_id, cell), amount in zip(cells, prices)])


@pytest.fixture(scope="module")
def scenario(candidate_roles, tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
        data = build_scenario(tmp_path_factory.mktemp("nccq-transport"), candidate_roles)
        app = create_browser_app(origin=ORIGIN, roster=data["roster"], result_sources=data["storage"],
                                 quotation_store=data["quotation_store"])
        yield data, app


def test_nccq_transport_enforces_auth_csrf_scope_and_exact_receipt(scenario):
    data, app = scenario
    target, historical = data["roster"]
    path = f"{PREFIX}/{target.project_id}"
    session = {"session": str(target.workbench_id)}
    headers = {"Origin": ORIGIN}
    credentials = dict(organization_slug=target.organization_slug, email=target.actor_email, password=data["password"])

    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 50000)) as client:
        assert client.get(f"{path}/preparation", params=session).status_code == 401
        assert client.post("/api/v1/auth/login", headers={"Origin": "http://localhost:46720"}, json=credentials).status_code == 403
        login = client.post("/api/v1/auth/login", headers=headers, json=credentials)
        assert login.status_code == 200
        csrf = client.cookies.get("XSRF-TOKEN")
        assert csrf and any("HttpOnly" in entry for entry in login.headers.get_list("set-cookie"))
        cases = client.get(f"{PREFIX}/cases").json()["cases"]
        assert {row["project_id"] for row in cases} == {str(target.project_id), str(historical.project_id)}
        assert client.get(f"{path}/preparation", params=session, headers={"Host": "localhost:46720"}).status_code == 403
        assert client.get(f"{path}/preparation", params={"session": str(uuid4())}).status_code == 404
        assert client.get(f"{PREFIX}/{uuid4()}/preparation", params=session).status_code == 404

        loaded = client.get(f"{path}/preparation", params=session)
        assert loaded.status_code == 200
        preparation = loaded.json()
        assert preparation["readiness"] == "HOLD" and preparation["writable"] and preparation["actual_coverage"] == 0
        assert len(preparation["groups"][0]["lines"]) == 3
        slots = preparation["groups"][0]["slots"]
        assert {(slot["name"], slot["display_name"]) for slot in slots} == {
            (f"Synthetic historical issuer {index}", f"Synthetic materials {index}") for index in range(1, 4)
        }
        patch = proposal_patch(preparation, [str(251 + index) for index in range(9)])
        destination = f"{path}/proposals"
        assert client.post(destination, headers=headers, json=patch).status_code == 403
        authorized = {**headers, "X-CSRF-Token": csrf}
        rejected = client.post(destination, headers=authorized, json={**patch, "unsupported": "synthetic-hidden-value"})
        assert rejected.status_code == 422 and rejected.json() == {"detail": {"error_code": "nccq_request_invalid"}}
        receipt_path = f'{path}/receipts/{patch["command_id"]}'
        assert client.get(receipt_path, params=session).status_code == 404
        attempt = client.post(destination, headers=authorized, json=patch)
        assert attempt.status_code == 200, attempt.json()
        result = attempt.json()
        assert result["replayed"] is False and result["outcome_kind"] == "CHANGE"
        assert client.post(destination, headers=authorized, json=patch).json() == {**result, "replayed": True}
        assert client.get(receipt_path, params=session).json() == {"result": {key: value for key, value in result.items() if key != "replayed"}}
        assert client.post(destination, headers=authorized, json={**patch, "command_id": str(uuid4())}).status_code == 409

        reloaded = client.get(f"{path}/preparation", params=session).json()
        assert reloaded["readiness"] == "PREPARATION_READY"
        group = reloaded["groups"][0]
        slot = group["slots"][0]["id"]
        snapshot = client.get(f'{path}/snapshot/{group["id"]}/{slot}', params=session).json()
        assert snapshot["actual_coverage"] == 0 and len(snapshot["snapshot_sha256"]) == 64
        assert snapshot["preparation"]["proposal_revision"] == reloaded["token"]["proposal_revision"]
        assert [line["proposal"]["amount_vnd"] for line in snapshot["lines"]] == ["251", "254", "257"]
        assert all(line["proposal"]["provenance"]["origin"] == "manual" for line in snapshot["lines"])
        assert all(line["workbook_stt"] is None for line in snapshot["lines"])


def test_nccq_chromium_clipboard_persists_exact_snapshot(candidate_roles, tmp_path, monkeypatch, record_property):
    browser = Path(os.environ["VALORA_NCCQ_CHROMIUM"])
    assets = Path(os.environ["VALORA_NCCQ_ASSETS"])
    rows = int(os.environ.get("VALORA_NCCQ_BROWSER_ROWS", "3"))
    assert browser.is_file() and assets.is_dir() and rows in {3, 150}
    monkeypatch.setattr(auth.settings, "backend_cors_origins", ORIGIN)
    data = build_scenario(tmp_path, candidate_roles, line_count=rows)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setattr(auth.settings, "backend_cors_origins", origin)
        app = create_browser_app(origin=origin, roster=data["roster"], result_sources=data["storage"],
                                 quotation_store=data["quotation_store"], browser_assets=assets)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", access_log=False, log_level="warning", proxy_headers=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.05)
            assert server.started
            target = data["roster"][0]
            script = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "run_rt_b2_nccq.mjs"
            tree_command = ["git", "rev-parse", "HEAD^{tree}"] if os.environ.get("GITHUB_ACTIONS") == "true" else ["git", "write-tree"]
            source_tree = subprocess.check_output(tree_command, cwd=script.parents[2], text=True).strip()
            assert subprocess.run(["git", "diff", "--quiet"], cwd=script.parents[2], check=False).returncode == 0
            profile = TemporaryDirectory(prefix="chromium-", dir=tmp_path)
            try:
                assert Path(profile.name).resolve().parent == tmp_path.resolve()
                request = dict(origin=origin, browser=str(browser), profile=profile.name,
                               sha=os.environ["VALORA_EXPECTED_SOURCE_SHA"], tree=source_tree, office=os.environ.get("VALORA_NCCQ_NATIVE_OFFICE"),
                               target=dict(project=str(target.project_id), session=str(target.workbench_id), rows=rows, historical=["100", "101", "102"]),
                               login=dict(organization_slug=target.organization_slug, email=target.actor_email, password=data["password"]))
                result = subprocess.run(["node", str(script)], input=json.dumps(request), encoding="utf-8",
                                        capture_output=True, timeout=120, check=False)
                assert result.returncode == 0, result.stderr
                receipt = json.loads(result.stdout)
                assert receipt["persisted_cells"] == rows * 3 and receipt["source"] == request["sha"] and receipt["tree"] == source_tree
                assert subprocess.run(["git", "diff", "--quiet"], cwd=script.parents[2], check=False).returncode == 0
                assert subprocess.check_output(tree_command, cwd=script.parents[2], text=True).strip() == source_tree
                record_property("rt_b2_chromium", receipt)
                print(json.dumps(receipt), flush=True)
            finally:
                for attempt in range(5):
                    try:
                        profile.cleanup()
                        break
                    except OSError as error:
                        if getattr(error, "winerror", None) not in {5, 32, 145} or attempt == 4:
                            raise
                        sleep(0.25 * (attempt + 1))
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
