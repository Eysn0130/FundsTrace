"""Only live original rows can support a rendered no-money relation."""
from copy import deepcopy

from test_export_pending_note import models_handed_to_g6, raw_graph_snapshot, view_scope
from test_flag_inverted_dots import _graph, _graph_edges, _import, _lines, archive, book, create_canvas


EXPORT = "/api/export/graph.html"
PAIR = ("SYN-A", "SYN-P0")


def _selection(client, cid):
    graph = _graph(client, cid, scope="visible", visible_accounts=list(PAIR),
                   visible_edges=[dict(zip(("source", "target"), PAIR))])
    [edge] = graph["edges"]
    assert edge["ids"] == [] and edge["direction_question"]["count"] == 1
    body = raw_graph_snapshot(cid, graph)
    body["view"].update(scope="visible", mode="filtered")
    body["membership_digest"] = graph["membership_digest"]
    return body


def _read_back(client, body, path):
    path.write_bytes(client.post(EXPORT, json=body).raise_for_status().content)
    html = path.read_text(encoding="utf-8")
    assert "1 条记录收付方向未能认定" in view_scope(html)
    assert "record_key" not in html and "review_url" not in html
    drawn = models_handed_to_g6(html)
    assert {node["id"] for node in drawn["nodes"]} == set(PAIR)
    [edge] = drawn["edges"]
    assert (edge["source"], edge["target"]) == PAIR
    data = edge["data"]
    assert (data["kind"], data["ids"], data["cnt"], data["total"]) == ("source_ledger", [], 0, None)


def test_filtered_html_rechecks_source_even_with_a_fresh_digest_or_no_digest(client, make_case, tmp_path):
    cid = make_case("SYN-source")
    _import(client, cid, "rows.csv", book(_lines()))
    _graph_edges(client, cid)
    body = _selection(client, cid)
    _read_back(client, body, tmp_path / "filtered.html")
    # An older default-canvas snapshot with the exact original remains usable.
    old = {k: v for k, v in body.items() if k not in ("canvas_id", "membership_digest", "view")}
    _read_back(client, old, tmp_path / "legacy.html")
    for case, canvas in [(cid, create_canvas(client, cid, "SYN-empty")), (make_case("SYN-other"), 0)]:
        current = _graph(client, case, canvas)
        rebound = {**body, "case_id": case, "canvas_id": canvas, "membership_digest": current["membership_digest"],
                   "view": {**body["view"], "analysis_revision": current["analysis_revision"]}}
        assert client.post(EXPORT, json=rebound).status_code == 409
    cut = _graph(client, cid)["tracked_ids"][0]
    client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [cut]}).raise_for_status()
    changed = _graph(client, cid)
    assert changed["analysis_revision"] == body["view"]["analysis_revision"]
    assert client.post(EXPORT, json=old).status_code == 409
    assert client.post(EXPORT, json={**body, "membership_digest": changed["membership_digest"]}).status_code == 409


def test_g6_uses_the_actual_endpoints_and_each_active_member_locator(client, make_case, tmp_path):
    cid = make_case("SYN-members")
    data = archive([("first.csv", book(_lines("SYN-B", "SYN-Q"))), ("second.csv", book(_lines()))])
    view, job = _import(client, cid, "two.zip", data)
    _graph_edges(client, cid)
    body = _selection(client, cid)
    [raw] = body["edges"]
    [record] = raw["direction_question"]["records"]
    assert record["member_path"] == "second.csv" and record["record_no"] != record["source_row"]
    # The workbench supplies only the scoped IDs beside G6's nested data.
    locator = {key: record[key] for key in ("source_id", "record_no", "record_key")}
    edge = {"source": PAIR[0], "target": PAIR[1], "direction_question": {"records": [locator]},
            "data": {key: raw[key] for key in ("kind", "cnt", "total", "ids", "amount_totals")}}
    body["edges"] = [edge]
    _read_back(client, body, tmp_path / "g6.html")
    assert client.post(EXPORT, json={**body, "edges": [{**edge, "target": "SYN-P10"}]}).status_code == 409
    assert client.post(EXPORT, json={**body, "edges": [{**edge, "direction_question": {}}]}).status_code == 409
    stripped = {"source": PAIR[0], "target": PAIR[1], "cnt": 0, "total": None, "ids": []}
    assert client.post(EXPORT, json={**body, "edges": [stripped]}).status_code == 409
    money = {**edge, "data": {**edge["data"], "cnt": 1, "total": "100.25"}}
    assert client.post(EXPORT, json={**body, "edges": [money]}).status_code == 409
    assert client.post(EXPORT, json={"nodes": body["nodes"], "edges": [edge]}).status_code == 422
    for change in ({"record_key": "0" * 64}, {"record_no": record["source_row"]}, {"source_id": "a" * 32}):
        wrong = deepcopy(body)
        wrong["edges"][0]["direction_question"]["records"].append({**locator, **change})
        assert client.post(EXPORT, json=wrong).status_code == 409
    client.delete(f"/api/v1/cases/{cid}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    _import(client, cid, "again.zip", data)
    _graph_edges(client, cid)
    fresh = _selection(client, cid)
    [replacement] = fresh["edges"][0]["direction_question"]["records"]
    assert replacement["record_key"] == record["record_key"] and replacement["source_id"] != record["source_id"]
    assert client.post(EXPORT, json={**fresh, "edges": [edge]}).status_code == 409
    _read_back(client, fresh, tmp_path / "replacement.html")
