"""Loopback-only React adapter, never mounted by the application."""
import json
import os
import socket
import subprocess
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from uuid import UUID

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from app.api import auth
from app.modules.project_master_data.application import b07_commands as commands
from app.modules.project_master_data.application import rt_c_recovery as recovery
from app.modules.project_master_data.application.b07_references import list_supplier_price_references
from app.modules.project_master_data.application.case_cutover_authority import get_cookie_keys
from app.modules.project_master_data.b07_models import ReferenceSet
from app.modules.project_master_data.b07_schemas import ConfirmSupplierPrices


def run_confirmation(tmp_path, monkeypatch, synthetic_request, pilot, cmd, sent, prices, open_app, stores, destination_id):
    browser = Path(os.environ["VALORA_RT_C_CHROMIUM"])
    assert browser.is_file()
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    submissions = []
    bundle = Path(os.environ["VALORA_NCCQ_ASSETS"])
    assert bundle.is_absolute() and (bundle / "index.html").is_file()
    api.mount("/_nccq", StaticFiles(directory=bundle, html=True))

    @api.middleware("http")
    async def loopback(request, call_next):
        origins = request.headers.getlist("origin")
        if (request.client is None or request.client.host != "127.0.0.1"
                or request.headers.getlist("host") != [origin.removeprefix("http://")]
                or (origins and origins != [origin]) or (request.method == "POST" and origins != [origin])):
            return JSONResponse({"detail": "synthetic loopback required"}, status_code=403)
        return await call_next(request)

    @api.get("/")
    def page():
        return RedirectResponse("/_nccq/?b07")

    @api.get("/b07/sheet")
    def sheet(request: Request):
        with open_app() as db:
            recovery._identity(db, request, pilot, required=recovery.PROJECT_EDIT |
                               {"knowledge:update", "rt_c:confirm_actual"})
        return dict(name="Nhà cung cấp thử nghiệm", writable=True,
                    scope=[str(x) for x in (pilot.organization_id, pilot.project_id, pilot.group_id,
                                           pilot.slot_id, cmd.expected_return_revision_id)],
                    lines=[dict(id=k, name=f"Vật tư {i+1}", price=v.replace(".", ","))
                           for i, (k, v) in enumerate(sent.items())],
                    fields=cmd.model_dump(mode="json", exclude={"edits", "expected_grid_sha256", "command_id"}))

    rejected = []

    @api.post("/b07/confirm")
    def confirm(request: Request, body: ConfirmSupplierPrices):
        try:
            saved = commands.confirm_supplier_prices(open_app, request, pilot, body, **stores)
        except HTTPException as exc:
            rejected.append((exc.status_code, exc.detail))
            raise
        submissions.append(body)
        # Simulate a lost acknowledgment after commit.
        return JSONResponse({}, status_code=503) if len(submissions) == 1 else saved

    @api.get("/b07/receipt/{command_id}")
    def receipt(request: Request, command_id: UUID):
        with open_app() as db:
            recovery._identity(db, request, pilot, required=recovery.PROJECT_EDIT |
                               {"knowledge:update", "rt_c:confirm_actual"})
            header = db.scalar(select(ReferenceSet).filter_by(organization_id=pilot.organization_id,
                project_id=pilot.project_id, actor_id=pilot.actor_user_id, session_id=pilot.workbench_session_id,
                slot_id=pilot.slot_id, command_id=command_id))
            return commands._response(header, "REPLAYED", bool(recovery._history(db, pilot)[1])) if header else None

    @api.get("/b07/references")
    def references(request: Request):
        return list_supplier_price_references(open_app, request, pilot, destination_id, **stores)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        previous_origin = auth.settings.backend_cors_origins
        monkeypatch.setattr(auth.settings, "backend_cors_origins", origin)
        server = uvicorn.Server(uvicorn.Config(api, host="127.0.0.1", access_log=False, log_level="warning", proxy_headers=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.05)
            assert server.started
            script = Path(__file__).resolve().parents[2] / "tests" / "e2e" / "run_b07.mjs"
            access = get_cookie_keys()[0]
            profile = tmp_path / pilot.slot_id.hex
            profile.mkdir()
            config = dict(origin=origin, browser=str(browser), profile=str(profile), rows=len(sent),
                          cookies=[{"name": name, "value": synthetic_request.cookies[name], "httpOnly": name == access}
                                   for name in (access, "XSRF-TOKEN")],
                          candidate=pilot.candidate.model_dump(mode="json"), prices=prices,
                          thresholds=dict(zip(list(prices)[:3], ("15.500,4", "15.500,5", "15.500,6"), strict=True))
                          if pilot.source else {})
            result = subprocess.run(["node", str(script)], input=json.dumps(config), encoding="utf-8",
                                    capture_output=True, timeout=300, check=False)
            assert result.returncode == 0, result.stderr
            assert rejected == [(409, {"error_code": "b07_mismatch_" + next(iter(sent))})]
            assert len(submissions) == 1
            print(result.stdout, flush=True)
            return submissions[0]
        finally:
            monkeypatch.setattr(auth.settings, "backend_cors_origins", previous_origin)
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
