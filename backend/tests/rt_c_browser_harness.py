"""Loopback-only browser adapter for the RT-C synthetic PostgreSQL lanes."""

import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread
from time import monotonic, sleep
from typing import Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import Field
import uvicorn

from app.api import auth
from app.modules.project_master_data.application import rt_c_exchange as exchange
from app.modules.project_master_data.application import rt_c_recovery as recovery
from app.modules.project_master_data.application.case_cutover_authority import authorize, get_cookie_keys


Command = Annotated[exchange.AcceptDocumentRevision | exchange.RecordSent | exchange.AdmitActual | exchange.ConfirmActual,
                    Field(discriminator="action")]
PAGE = """<!doctype html>
<html lang="en"><meta charset="UTF-8"><title>RT-C synthetic exchange</title>
<h1>RT-C synthetic exchange</h1>
<form><label>Attempt <textarea id="attempt" required></textarea></label>
<button type="submit">Run exchange step</button></form>
<output id="outcome" aria-live="polite"></output>
<script>
  const form = document.querySelector("form");
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const target = document.querySelector("#outcome");
    target.textContent = "";
    const {path, body, csrf} = JSON.parse(document.querySelector("#attempt").value);
    const settings = body === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json",
      ...(csrf ? {"X-CSRF-Token": document.cookie.split("; ").find(part => part.startsWith("XSRF-TOKEN="))
        ?.split("=")[1]} : {})}, body:JSON.stringify(body)};
    const response = await fetch(path, settings);
    const bodyText = await response.text();
    const bodyValue = response.headers.get("content-type")?.includes("application/json") ? JSON.parse(bodyText) : bodyText;
    target.textContent = JSON.stringify({status:response.status, body:bodyValue});
  });
</script></html>"""


def run_browser(tmp_path, synthetic_request, pilot, token, line_count, open_app, source_storage,
                candidates, returns, retain, monkeypatch):
    browser = Path(os.environ["VALORA_RT_C_CHROMIUM"])
    assert browser.is_file()
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    suppliers = dict(source_storage=source_storage, candidate_store=candidates, return_store=returns)
    retained = {}
    lost_response = False

    @api.middleware("http")
    async def loopback(request, call_next):
        origins = request.headers.getlist("origin")
        if (request.client is None or request.client.host != "127.0.0.1"
                or request.headers.getlist("host") != [origin.removeprefix("http://")]
                or (origins and origins != [origin]) or (request.method == "POST" and origins != [origin])):
            return JSONResponse({"detail": "synthetic loopback required"}, status_code=403)
        return await call_next(request)

    @api.get("/", response_class=HTMLResponse)
    def page():
        return PAGE

    @api.get("/exchange")
    def view(request: Request):
        return recovery.read_synthetic_exchange(open_app, request, pilot, **suppliers)

    @api.get("/receipts/{command_id}")
    def receipt(request: Request, command_id: UUID):
        return recovery.read_synthetic_receipt(open_app, request, pilot, command_id)

    @api.post("/commands")
    def submit(request: Request, command: Command):
        nonlocal lost_response
        returned = retained.get("original") if isinstance(command, (exchange.AdmitActual, exchange.ConfirmActual)) else None
        result = exchange.run_synthetic_exchange(open_app, request, pilot, command,
                                                 retained_return=returned, **suppliers)
        if command.action == "ConfirmActual" and not lost_response:
            lost_response = True
            raise HTTPException(503, detail={"error_code": "synthetic_response_lost_after_commit"})
        return result

    def fixture_authority(request):
        with open_app() as db:
            actor = authorize(db, request, pilot.project_id, workbench_id=pilot.workbench_session_id,
                              required=frozenset({exchange.PERMISSIONS["AdmitActual"]}), mutation=True)
            if (actor.organization_id, actor.actor_user_id) != (pilot.organization_id, pilot.actor_user_id):
                raise HTTPException(403)

    @api.post("/fixture-return/{sent_command_id}")
    def retain_original(request: Request, sent_command_id: UUID):
        fixture_authority(request)
        sent = recovery.read_synthetic_receipt(open_app, request, pilot, sent_command_id)
        assert sent.stage == "RecordSent" and not retained
        retained["sent"] = sent.receipt_id
        retained["original"] = retain(sent.receipt_id)
        return retained["original"]

    @api.post("/fixture-advance")
    def advance(request: Request):
        fixture_authority(request)
        original = retained["original"]
        assert "replacement" not in retained
        retained["replacement"] = retain(retained["sent"], original.document_id)
        return retained["replacement"]

    @api.post("/withdraw")
    def withdraw(request: Request, command: recovery.WithdrawActual):
        return recovery.withdraw_synthetic_actual(open_app, request, pilot, command)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setattr(auth.settings, "backend_cors_origins", origin)
        server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", access_log=False, log_level="warning", proxy_headers=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.05)
            assert server.started
            script = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "run_rt_c_exchange.mjs"
            access = get_cookie_keys()[0]
            profile = tmp_path / "chromium"
            profile.mkdir()
            config = dict(origin=origin, browser=str(browser), profile=str(profile), rows=line_count,
                          cookies=[{"name": name, "value": synthetic_request.cookies[name], "httpOnly": name == access}
                                   for name in (access, "XSRF-TOKEN")],
                          candidate=pilot.candidate.model_dump(mode="json"), token=token.model_dump(mode="json"))
            result = subprocess.run(["node", str(script)], input=json.dumps(config), encoding="utf-8",
                                    capture_output=True, timeout=120, check=False)
            assert result.returncode == 0, result.stderr
            proof = json.loads(result.stdout)
            assert proof["rows"] == line_count and proof["confirmed_coverage"] == line_count
            assert retained["original"].revision_id != retained["replacement"].revision_id
            print(json.dumps(proof, sort_keys=True), flush=True)
            return proof
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
