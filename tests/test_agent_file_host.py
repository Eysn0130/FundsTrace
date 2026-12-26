"""The Agent's Word, Excel, PowerPoint and PDF files in the real case Host. Opt-in: FT_HARNESS_STAGE and FT_HARNESS_NODE
name the reviewed runtime and its Node. The model is scripted, the books are synthetic, everything is on loopback."""
import json
import os
import socket
import subprocess
from threading import Thread
from time import sleep

import pytest
from desktop_backend import DesktopBoundary
from test_agent_file_rows import export
from test_canvas_query import TOKEN, binding, desktop, register  # noqa: F401
from test_case_database_drill import books  # noqa: F401

NEEDED = ("FT_HARNESS_STAGE", "FT_HARNESS_NODE")


@pytest.mark.skipif(not all(os.environ.get(name) for name in NEEDED), reason="Requires the reviewed Harness runtime")
def test_files_in_the_case_host(books, client, desktop, tmp_path):  # noqa: F811
    import uvicorn
    scope, _ = books
    owner = binding(client, scope)
    grant = register(desktop, owner)
    sums = [line[-1] for line in export(desktop, grant, conditions={})["sums"]]
    lines = export(desktop, grant, conditions={"currency": "CNY", "payer": "SYN-A"})["sums"]
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(DesktopBoundary(client.app, TOKEN, port), lifespan="off",
                                               access_log=False, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            while not server.started:
                sleep(0.01)
            payload = {"port": port, "token": TOKEN, "caseId": str(scope["case_id"]), "canvasId": str(owner["canvasId"]),
                       "revision": owner["revision"], "sums": sums, "lines": lines}
            subprocess.run([os.environ["FT_HARNESS_NODE"], "desktop/harness/tests/office-files.mjs"], input=json.dumps(payload),
                           text=True, check=True, timeout=300, env={"PATH": os.environ["PATH"], "HOME": str(tmp_path),
                                                                    "TMPDIR": str(tmp_path), "FT_HARNESS_STAGE": os.environ["FT_HARNESS_STAGE"]})
        finally:
            server.should_exit = True
            thread.join(5)
