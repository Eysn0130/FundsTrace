"""Explicit browser acceptance through the real service and scripts/test.py.

Install the locked desktop/harness/tests dependencies. Point FT_BROWSER at
a Chromium executable and optionally FT_OUT at a new screenshot directory.
Ordinary Python tests prove the same service bindings without a browser.
"""
import base64
from hashlib import sha256
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from test_flow_original import _boundary, _matrix, _missing_ends


@pytest.fixture(autouse=True)
def browser_environment(tmp_path, monkeypatch):
    if not Path(os.environ.get("FT_BROWSER", "")).is_file():
        pytest.fail("Set FT_BROWSER to the Chromium executable for this acceptance run")
    if not os.environ.get("FT_OUT"):
        monkeypatch.setenv("FT_OUT", str(tmp_path))


def browser(client, cid, count, ids, canvas=0):
    """Pipe every HTTP request to the same test client. No listener or live origin."""
    command = ['node', 'tests/drawer_browser.mjs', str(cid), str(count), str(canvas)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          encoding='utf-8') as child:
        child.stdin.write(json.dumps(ids) + '\n')
        child.stdin.flush()
        for message in child.stdout:
            request = json.loads(message)
            path = request['path']
            assert path.startswith('/') and not path.startswith('//')
            if os.environ.get('FT_TRACE_PIPE') and (request["key"] <= 3 or request["key"] % 20 == 0):
                print("Synthetic browser request",request["key"],flush=True)
            start = time.perf_counter()
            res = client.request(request['method'], path, content=request.get('body'),
                                 headers={'content-type': request.get('type') or 'application/json'})
            elapsed = (time.perf_counter() - start) * 1000
            if path.endswith('/edge-page') or 'edge_order=true' in path or '/original/table' in path:
                print('FT19 TestClient ms', request['key'], res.status_code, round(elapsed, 3), flush=True)
            data = dict(key=request['key'], status=res.status_code,
                        type=res.headers.get('content-type', ''), body=base64.b64encode(res.content).decode())
            if path.endswith("/file"):
                from app import db
                source = path.split("/")[-2]
                [registered] = db.q_raw("select sha256 from import_sources where case_id=? and source_id=?",
                                        [cid, source])
                assert res.status_code == 200 and sha256(res.content).hexdigest() == registered["sha256"]
                data["disposition"] = res.headers["content-disposition"]
            try:
                child.stdin.write(json.dumps(data) + '\n')
                child.stdin.flush()
                if os.environ.get('FT_TRACE_PIPE') and (request["key"] <= 3 or request["key"] % 20 == 0):
                    print("Synthetic browser response",request["key"],res.status_code,flush=True)
            except BrokenPipeError:
                break
        assert child.wait(timeout=10) == 0


def test_missing_ends(client, make_case, flow_row):
    cid, ids = _missing_ends(client, make_case, flow_row)
    browser(client, cid, 0, ids)


def test_boundary(client, make_case, flow_row):
    cid, ids = _boundary(client, make_case, flow_row)
    browser(client, cid, 501, ids)


def test_matrix(client, make_case):
    for cid, count, ids, canvas in _matrix(client, make_case):
        browser(client, cid, count, ids, canvas)


def test_two_real_layouts_on_the_same_sheet(client, make_case):
    from test_sheet_placements import _regions
    cid, items, records = _regions(client, make_case)
    ids = [str(items[53])]
    canvas = client.post("/api/canvases/from-flows",json={"case_id":cid, "name":"SYN 两个表头",
        "flow_ids":[int(ids[0])], "snapshot":{}}).raise_for_status().json()["canvas_id"]
    browser(client,cid,1,ids,canvas)
