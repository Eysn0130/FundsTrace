"""Canvas MCP through the desktop sidecar. All ledger inputs come from synthetic imports."""
import json
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from desktop_backend import DesktopBoundary
from test_canvas_management import create_canvas
from test_case_database_drill import books, EXPECTED, RIVALS, SUMMARY
from test_cross_source_support import withdraw
from test_desktop_backend import TOKEN, HEADER


PATH = "/__desktop/canvas-query"
MAIN = {**HEADER, "X-FT-Canvas-Owner": "desktop-main"}


@pytest.fixture
def desktop(client):
    return TestClient(DesktopBoundary(client.app, TOKEN, 14321), base_url="http://127.0.0.1:14321", headers=MAIN)


def binding(client, scope, canvas=0):
    case = next(c for c in client.get("/api/cases").json() if c["id"] == scope["case_id"])
    return {"caseKey": str(case["id"]) + "-" + case["created_at"], "canvasId": str(canvas),
            "sessionId": str(uuid4()), "generation": 1, "revision": scope["analysis_revision"]}


def send(desktop, payload, status=200):
    response = desktop.post(PATH, json=payload)
    assert response.status_code == status, response.text
    return response.json()


def register(desktop, owner):
    result = send(desktop, {"method": "tools/list", **owner})
    assert [t["name"] for t in result["tools"]] == [
        "case_db_schema", "case_db_query", "case_db_summary", "case_db_drill"]
    assert all(t["inputSchema"]["additionalProperties"] is False for t in result["tools"])
    return result["grant"]


def call(desktop, grant, tool, status=200, **args):
    result = send(desktop, {"method": "tools/call", "grant": grant,
                            "params": {"name": "case_db_" + tool, "arguments": args}}, status)
    if status != 200:
        assert "content" not in result
        return
    return result["content"][0]["text"]


def test_canvas_desktop_registration(books, client, desktop, make_case):
    scope, batch = books
    cid = scope["case_id"]
    owner = binding(client, scope)
    for extra in ({"sec-fetch-mode": "cors"}, {"origin": "http://127.0.0.1:14321"}):
        assert desktop.post(PATH, json={"method": "tools/list", **owner}, headers=extra).status_code == 403
    other = create_canvas(client, make_case("Other"), "Other")
    for change in ({"caseKey": str(cid) + "-prior"}, {"canvasId": str(other)}, {"revision": "a" * 32}):
        send(desktop, {"method": "tools/list", **owner, **change}, 409)
    grant = register(desktop, owner)
    assert "先用" in call(desktop, grant, "query", sql=RIVALS)
    assert "source_records" in call(desktop, grant, "schema")
    call(desktop, grant, "query", 400, sql=RIVALS, case_id=cid + 1)
    assert "SYN-Q1" in call(desktop, grant, "query", sql=RIVALS)
    summary = call(desktop, grant, "summary", **SUMMARY).splitlines()[1:-1]
    assert [line.split(" | ", 1)[1] for line in summary] == EXPECTED
    group = summary[1].split()[0]
    fresh = register(desktop, {**owner, "generation": 2})
    call(desktop, fresh, "schema")
    assert "没有此下钻位置" in call(desktop, fresh, "drill", handle=group)
    send(desktop, {"method": "revoke", "grant": grant})
    call(desktop, grant, "schema", 409)
    assert withdraw(client, cid, batch) == 200
    call(desktop, fresh, "query", 409, sql=RIVALS)
    send(desktop, {"method": "tools/list", **owner}, 409)


def test_revoke_during_query(books, desktop, client, monkeypatch):
    from app.services import case_database
    scope, _ = books
    grant = register(desktop, binding(client, scope))
    call(desktop, grant, "schema")
    query = case_database.query

    def revoke_after_read(*args, **kwargs):
        result = query(*args, **kwargs)
        send(desktop, {"method": "revoke", "grant": grant})
        return result

    monkeypatch.setattr(case_database, "query", revoke_after_read)
    call(desktop, grant, "query", 409, sql=RIVALS)


@pytest.mark.skipif(not os.environ.get("FT_HARNESS_STAGE"), reason="Requires local DSH runtime modules")
def test_dsh_local_canvas(books, client, database):
    """Opt-in official DSH modules, synthetic completions and a disposable desktop on loopback."""
    import socket
    import subprocess
    from pathlib import Path
    from threading import Thread
    from time import sleep

    import uvicorn

    runtime = os.environ["FT_HARNESS_STAGE"]
    scope, _ = books
    cid = scope["case_id"]
    canvas = create_canvas(client, cid, "Synthetic query")
    owner = binding(client, scope, canvas)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        boundary = DesktopBoundary(client.app, TOKEN, port)
        server = uvicorn.Server(uvicorn.Config(boundary, lifespan="off", access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(500):
                if server.started:
                    break
                sleep(0.01)
            assert server.started
            payload = dict(port=port, caseId=str(cid), owner=owner, rivals=RIVALS,
                           summary=SUMMARY, expected=EXPECTED)
            subprocess.run([os.environ.get("FT_HARNESS_NODE", "node"), "desktop/harness/tests/canvas-query.mjs"],
                           input=json.dumps(payload), text=True, check=True, timeout=60,
                           env={"PATH": os.environ["PATH"], "HOME": str(database.DATA_DIR),
                                "FT_HARNESS_STAGE": str(Path(runtime).resolve())})
        finally:
            server.should_exit = True
            thread.join(5)
        assert not thread.is_alive()
        assert not boundary.canvas_queries.tasks
