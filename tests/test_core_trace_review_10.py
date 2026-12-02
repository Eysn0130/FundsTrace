"""Core trace review item 10: a stale canvas must not export another membership.

A case holds SYN-A -> SYN-B 10.00 and SYN-A -> SYN-C 90.00. Window 1 shows the
canvas with only the 10.00 flow and keeps the analysis revision and membership
digest that the same /api/graph response carried. Window 2 changes the same
canvas. Window 1 then exports without refreshing. Nothing runs concurrently and
no time window, visible-scope filter or same-transfer judgment is involved.

The export request names the displayed revision and membership digest (the
digest is the one /api/graph already returns; a fix may choose the parameter
name, in which case align ``membership_digest`` below with it). An export of
different rows than window 1 displayed must be refused (409, refresh), never
returned as a successful workbook. A change on another canvas of the same case
leaves window 1's canvas unchanged, so its export must still succeed.
"""
import io

import openpyxl
import pytest

from test_export_integrity import imported, records

HEADERS = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
ROWS = [["2026-01-02 10:00:00", "SYN-R10-1", "SYN-A", "SYN-B", "10.00", "CNY"],
        ["2026-01-02 11:00:00", "SYN-R10-2", "SYN-A", "SYN-C", "90.00", "CNY"]]


def seeded(client, make_case):
    cid = make_case("Synthetic review 10 stale canvas export")
    imported(client, cid, HEADERS, ROWS)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    return cid, {row["trade_no"]: row["id"] for row in flows}


def track(client, cid, ids, canvas_id=0, method="post"):
    response = client.request(method.upper(), "/api/track", json={"case_id": cid, "canvas_id": canvas_id, "flow_ids": ids})
    assert response.status_code == 200, response.text


def shown(client, cid, canvas_id=0):
    graph = client.get("/api/graph", params={"case_id": cid, "canvas_id": canvas_id}).json()
    return graph["analysis_revision"], graph["membership_digest"]


def export(client, cid, revision, digest, canvas_id=0):
    return client.get("/api/export/tracked.xlsx", params={
        "case_id": cid, "canvas_id": canvas_id, "expected_revision": revision, "membership_digest": digest})


def exported_amounts(response):
    workbook = openpyxl.load_workbook(io.BytesIO(response.content))
    return sorted(row["交易金额"] for row in records(workbook["追踪流水"]))


def refused_or_as_displayed(response, displayed):
    """409 asks for a refresh; a 200 must contain exactly the displayed rows."""
    if response.status_code == 409:
        return
    assert response.status_code == 200, response.text
    assert exported_amounts(response) == displayed


def test_stale_window_cannot_export_a_member_added_elsewhere(client, make_case):
    cid, ids = seeded(client, make_case)
    track(client, cid, [ids["SYN-R10-1"]])
    revision, digest = shown(client, cid)            # window 1: 1 flow, 10.00
    track(client, cid, [ids["SYN-R10-2"]])           # window 2: same canvas, adds 90.00
    refused_or_as_displayed(export(client, cid, revision, digest), ["10.00"])


def test_stale_window_cannot_export_after_a_member_was_removed_elsewhere(client, make_case):
    cid, ids = seeded(client, make_case)
    track(client, cid, list(ids.values()))
    revision, digest = shown(client, cid)            # window 1: 2 flows, 100.00
    track(client, cid, [ids["SYN-R10-2"]], method="delete")
    refused_or_as_displayed(export(client, cid, revision, digest), ["10.00", "90.00"])


def test_another_canvas_change_does_not_refuse_the_unchanged_canvas(client, make_case):
    """Guard for the fix: only the exported canvas's own membership counts."""
    cid, ids = seeded(client, make_case)
    track(client, cid, [ids["SYN-R10-1"]])
    revision, digest = shown(client, cid)
    created = client.post("/api/canvases/save", json={"case_id": cid, "name": "Synthetic other canvas",
                                                      "snapshot": {"nodes": [], "edges": []}})
    assert created.status_code == 200, created.text
    other = created.json()["canvas_id"]
    track(client, cid, [ids["SYN-R10-2"]], canvas_id=other)
    response = export(client, cid, revision, digest)
    assert response.status_code == 200, response.text
    assert exported_amounts(response) == ["10.00"]


def test_graph_file_exports_check_the_same_displayed_membership(client, make_case):
    """HTML, PNG and PDF carry the digest too; the workbook is not a special case."""
    from test_graph_image_export import image_url, synthetic_image
    cid, ids = seeded(client, make_case)
    track(client, cid, [ids["SYN-R10-1"]])
    revision, digest = shown(client, cid)

    def responses():
        html = client.post("/api/export/graph.html", json={
            "case_name": "Synthetic", "case_id": cid, "canvas_id": 0, "membership_digest": digest, "nodes": [], "edges": [],
            "view": {"scope": "all", "mode": "overview", "total_nodes": 0, "total_edges": 0, "visible_nodes": 0,
                     "visible_edges": 0, "label_mode": "auto", "analysis_revision": revision}})
        image = {"image": image_url(synthetic_image()), "case_id": cid, "canvas_id": 0, "flow_ids": [ids["SYN-R10-1"]],
                 "expected_revision": revision, "membership_digest": digest}
        return [html.status_code, client.post("/api/export/graph.png", json=image).status_code,
                client.post("/api/export/graph.pdf", json=image).status_code]

    assert responses() == [200, 200, 200]
    track(client, cid, [ids["SYN-R10-2"]])
    assert responses() == [409, 409, 409]
    assert "membership_digest" not in client.post("/api/export/graph.html", json={
        "case_name": "Synthetic", "case_id": cid, "canvas_id": 0, "membership_digest": shown(client, cid)[1],
        "nodes": [], "edges": []}).text


def test_the_export_function_called_in_process_needs_no_digest(client, make_case):
    """Benchmarks call the route function directly; an omitted digest must be None, not a parameter object."""
    from app import main
    cid, ids = seeded(client, make_case)
    track(client, cid, [ids["SYN-R10-1"]])
    response = main.export_tracked(case_id=cid, canvas_id=0)
    assert response.status_code == 200 and exported_amounts(type("R", (), {"content": response.body})) == ["10.00"]
    revision, digest = shown(client, cid)
    assert export(client, cid, revision, "not-a-digest").status_code == 422
    assert export(client, cid, revision, "0" * 64).status_code == 409
    assert export(client, cid, revision, digest).status_code == 200
