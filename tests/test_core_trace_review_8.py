"""Core trace review item 8: colliding frontend edge keys in the HTML export.

Two ordinary CNY transfers use importable account texts whose "source=>target"
concatenations coincide: SYN-A=>SYN-B pays SYN-C 12.00 and SYN-A pays
SYN-B=>SYN-C 8.00. The public graph returns two edges with distinct flow IDs.
The real static/app.js render, current-view snapshot and HTML export command run
in tests/core_trace_review_8_harness.mjs; the exact request it posts is replayed
against /api/export/graph.html and its embedded DATA is read back.

Expected facts are written by hand from the synthetic CSV below.
"""
import base64
import json
import os
from pathlib import Path
import subprocess

import pytest

from test_export_integrity import imported
from test_graph_view_export import export_data

ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
ROWS = [["2026-01-02 10:00:00", "SYN-R8-1", "SYN-A=>SYN-B", "SYN-C", "12.00", "CNY"],
        ["2026-01-02 11:00:00", "SYN-R8-2", "SYN-A", "SYN-B=>SYN-C", "8.00", "CNY"]]


def tracked_graph(client, make_case):
    cid = make_case("Synthetic review 8 colliding edge keys")
    imported(client, cid, HEADERS, ROWS)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    ids = {row["trade_no"]: row["id"] for row in flows}
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": list(ids.values())}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    # Precondition: the backend keeps two edges with their own IDs.
    assert sorted((edge["source"], edge["target"], [str(i) for i in edge["ids"]]) for edge in graph["edges"]) == sorted([
        ("SYN-A=>SYN-B", "SYN-C", [ids["SYN-R8-1"]]), ("SYN-A", "SYN-B=>SYN-C", [ids["SYN-R8-2"]])])
    return cid, ids, graph


@pytest.mark.xfail(strict=True, reason="待修复，审查条号 8：前端边键 source=>target 可碰撞，HTML 导出重复一条边并丢失另一条")
def test_html_export_keeps_both_edges_whose_frontend_keys_collide(client, make_case):
    cid, ids, graph = tracked_graph(client, make_case)
    result = subprocess.run(
        ["node", "--test", "--test-name-pattern=core trace review 8", str(ROOT / "tests/core_trace_review_8_harness.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=90,
        env={**os.environ, "FT_REVIEW8_GRAPH": json.dumps(graph), "FT_REVIEW8_CASE": str(cid)})
    marker = "FT_REVIEW8_HTML_REQUEST="
    requests = [line.split(marker, 1)[1] for line in result.stdout.splitlines() if marker in line]
    assert len(requests) == 1, result.stdout + result.stderr
    body = json.loads(base64.b64decode(requests[0].strip()))
    assert body["case_id"] == cid
    response = client.post("/api/export/graph.html", json=body)
    assert response.status_code == 200, response.text
    exported = export_data(response.text)
    facts = sorted((edge["source"], edge["target"], [str(i) for i in edge["data"]["ids"]], edge["data"]["total"])
                   for edge in exported["edges"])
    assert facts == sorted([("SYN-A=>SYN-B", "SYN-C", [ids["SYN-R8-1"]], "12.00"),
                            ("SYN-A", "SYN-B=>SYN-C", [ids["SYN-R8-2"]], "8.00")])
    assert result.returncode == 0, result.stdout + result.stderr
