"""An inverted flag is a source label on the canvas, never an extra posting."""
import io
import json
import os
import subprocess
import sys
from decimal import Decimal

import pytest
from PIL import Image

from app import graph_transfer, table_amount_sign
from test_canvas_management import create_canvas
from test_cross_source_support import cold_reopen
from test_export_pending_note import image_url, raw_graph_snapshot, read_pdf_info, synthetic_image, view_scope
from test_flag_inverted_segment import HEADING, book, imported, rows
from test_folder_evidence import archive
from test_signed_amount_direction import _graph_edges, _import, _observations, _records, _stats, _totals, _xlsx


def _lines(account="SYN-A", peer="SYN-P"):
    return [line.rsplit(",", 1)[0] + f",{peer}{n}"
            for n, line in enumerate(rows(account, count=26, blank_at=10))]


def _graph(client, case, canvas=0, **view):
    scope = {"case_id": case, "canvas_id": canvas}
    response = (client.post("/api/graph/view", json={**scope, **view}) if view
                else client.get("/api/graph", params=scope))
    return response.raise_for_status().json()


def _dots(graph):
    return {(edge["source"], edge["target"]): edge["direction_question"]
            for edge in graph["edges"] if "direction_question" in edge}


def test_explicit_empty_edge_ids_never_fall_back_to_case_flows(client, make_case, database):
    from test_funds_projection import flow
    case = make_case("SYN-empty-edge")
    flow(database, case, 17)
    flow(database, case, 18, currency="USD")

    def read(**params):
        return client.get("/api/flows", params={"case_id": case, **params}).raise_for_status().json()

    assert read()["total"] == 2
    assert [row["id"] for row in read(ids=" 17, ")["rows"]] == [17]
    for ids in ("", "   ", ",,", "invalid"):
        for granularity in ("observations", "events"):
            page = read(ids=ids, granularity=granularity)
            assert page["total"] == page["funds"]["observation_count"] == 0
            assert not page["rows"] and not page["funds"]["totals"]


def test_unposted_flags_open_the_original_cells_even_after_a_cold_start(client, database, make_case):
    lines = _lines()
    case, view, job = imported(client, "SYN-dots", book(lines))
    source = view["import_id"]
    expected = {("SYN-A", "SYN-P0"): 2, ("SYN-A", "SYN-P10"): 12, ("SYN-P11", "SYN-A"): 13}
    assert view["table_summary"]["unresolved"] == 3 and job["result"]["ok"] == 23
    records = _records(client, case, view)
    assert {n for n, r in records.items() if r["flow_id"] is None} == set(expected.values())
    assert not _dots(_graph(client, case))
    _graph_edges(client, case)
    graph = _graph(client, case)
    assert _dots(graph).keys() == expected.keys()
    assert graph["transaction_count"] == graph["funds"]["observation_count"] == 23
    assert len(graph["tracked_ids"]) == len(_observations(client, case)) == 23
    # Three eight-row cycles plus 100.25 and 22.50, less 100.25, 3.00 and 48.10.
    assert _totals(_stats(client, case)) == {"CNY": "1510.13"}
    assert sum(Decimal(e["total"]) for e in graph["edges"] if e["total"] is not None) == Decimal("1510.13")
    for edge in graph["edges"]:
        if "direction_question" in edge:
            assert edge["kind"] == "source_ledger" and edge["cnt"] == 0 and edge["ids"] == []
            assert edge["total"] is None and edge["amount_totals"] == []

    # Start a fresh application process over this test's closed, isolated DuckDB.
    cold_reopen(database)
    subprocess.run([sys.executable, "-c", """
import json, sys
from fastapi.testclient import TestClient
from app.main import app
with TestClient(app) as c:
    graph = c.get('/api/graph', params={'case_id': sys.argv[1]}).raise_for_status().json()
    dots = [edge['direction_question'] for edge in graph['edges'] if 'direction_question' in edge]
    assert dots == json.load(sys.stdin)
    assert graph['transaction_count'] == 23
""", str(case)], input=json.dumps(list(_dots(graph).values())), text=True,
                   env={**os.environ, "FUND_DATA_DIR": str(database.DATA_DIR)}, check=True, timeout=60)
    other = make_case("SYN-other")
    reopened = _dots(_graph(client, case))
    assert reopened == _dots(graph)
    for pair, dot in reopened.items():
        n = expected[pair]
        assert dot["count"] == 1 and not dot["ids"]
        [locator] = dot["records"]
        assert locator["source_id"] == source and locator["source_row"] == n
        assert locator["record_no"] == records[n]["record_no"]
        assert locator["issue_index"] == {2: 1, 12: 2, 13: 3}[n]
        assert locator["header_row"] == 1
        url = locator["review_url"]
        assert client.get(url.replace(f"/cases/{case}/", f"/cases/{other}/")).status_code == 404
        [record] = client.get(url).raise_for_status().json()["items"]
        assert record["record_key"] == locator["record_key"] == records[n]["record_key"]
        assert record["flow_id"] is None and record["disposition"] == "unresolved"
        assert [cell["value"] for cell in record["original"]] == lines[n - 2].split(",")
        question = json.loads(record["details"][table_amount_sign.QUESTION])
        assert question["field"] == "direction" and question["reason"] == "标志与余额链整段相反"
        assert [(c["column"], c["raw"]) for c in question["cells"]] == list(enumerate(lines[n - 2].split(",")[1:4], 2))
    client.delete(f"/api/v1/cases/{case}/sources/{source}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    cold_reopen(database)
    assert not _graph(client, case)["edges"] and not _observations(client, case)


def test_complete_member_tracking_and_view_boundaries(client, make_case):
    case = make_case("SYN-members")
    data = archive([("first.csv", book(_lines("SYN-B", "SYN-Q"))),
                    ("next & last.csv", book(_lines()))])
    view, job = _import(client, case, "synthetic.zip", data)
    assert job["result"]["ok"] == 46
    ids = [int(row["id"]) for row in _observations(client, case)
           if "SYN-A" in (row["payer_account"], row["payee_account"])]
    assert len(ids) == 23
    canvas = create_canvas(client, case, "SYN-selected")
    scope = {"case_id": case, "canvas_id": canvas}
    client.post("/api/track", json={**scope, "flow_ids": ids[:-1]}).raise_for_status()
    assert not _dots(_graph(client, case, canvas))
    client.post("/api/track", json={**scope, "flow_ids": ids[-1:]}).raise_for_status()
    graph = _graph(client, case, canvas)
    assert len(_dots(graph)) == 3 and not _dots(_graph(client, case))
    assert all(not n["account"].startswith("SYN-Q") for n in graph["nodes"])
    # Replaying the former drawer request must not show the 23 other rows,
    # nor any of the 23 posted rows on this canvas.
    edge = next(e for e in graph["edges"] if "direction_question" in e)
    response = client.get("/api/flows", params={"case_id": case, "ids": ",".join(map(str, edge["ids"])),
                                                "size": 500, "granularity": "events"}).raise_for_status().json()
    assert response["total"] == 0 and not response["rows"]
    [locator] = _dots(graph)["SYN-P11", "SYN-A"]["records"]
    assert locator["source_id"] == view["import_id"] and locator["member_path"] == "next & last.csv"
    [row] = client.get(locator["review_url"]).raise_for_status().json()["items"]
    assert row["record_no"] == locator["record_no"] and row["source_row"] == 13
    assert row["original"][-1]["value"] == "SYN-P11"
    frame = _graph(client, case, canvas, start="2026-01-01T10:09:00", until="2026-01-01T10:10:00")
    assert set(_dots(frame)) == {("SYN-A", "SYN-P10")}
    visible = _graph(client, case, canvas, scope="visible", visible_accounts=["SYN-A", "SYN-P0", "SYN-P11"],
                     visible_edges=[{"source": "SYN-P11", "target": "SYN-A"}])
    assert set(_dots(visible)) == {("SYN-P11", "SYN-A")}
    assert {n["account"] for n in visible["nodes"]} == {"SYN-P11", "SYN-A"}
    client.delete(f"/api/canvases/{canvas}", params={"case_id": case}).raise_for_status()
    assert not _dots(_graph(client, case, canvas))


def test_unusable_peers_stay_in_journal_and_shared_money_edge_keeps_its_amount(client):
    lines = _lines()
    lines[0] = lines[0].replace("SYN-P0", "SYN-P2")  # Same pair as a real 3.00 payment.
    lines[10] = lines[10].replace("SYN-P10", "")
    lines[11] = lines[11].replace("SYN-P11", "000-000")
    case, view, _ = imported(client, "SYN-peer", book(lines))
    records = _records(client, case, view)
    assert all(records[n]["flow_id"] is None for n in (2, 12, 13))
    _graph_edges(client, case)
    graph = _graph(client, case)
    assert set(_dots(graph)) == {("SYN-A", "SYN-P2")}
    [edge] = [e for e in graph["edges"] if e["target"] == "SYN-P2"]
    assert edge.get("kind") != "source_ledger" and edge["cnt"] == 1 and edge["total"] == "3.00"
    assert edge["ids"] == [int(records[4]["flow_id"])]
    assert edge["direction_question"]["records"][0]["source_row"] == 2
    assert all(n["account"] != "000-000" for n in graph["nodes"])


def test_frame_refresh_rechecks_unposted_pairs_on_last_add_and_first_removal(client, monkeypatch):
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    case, _, _ = imported(client, "SYN-frame", book(_lines()))
    ids = [int(r["id"]) for r in _observations(client, case)]
    client.post("/api/track", json={"case_id": case, "flow_ids": ids[:-1]}).raise_for_status()

    def load(previous=None):
        header = "rows-v1" + (":" + previous["_frame"]["id"] if previous else "")
        frame = client.get("/api/graph", params={"case_id": case},
                           headers={"X-FundsTrace-Graph": header}).raise_for_status().json()
        if frame["_frame"]["base"]:
            for key in ("nodes", "edges"):
                frame[key] = [previous[key][r] if isinstance(r, int) else r for r in frame[key]]
        return frame

    before = load()
    assert not _dots(before)
    edit = {"case_id": case, "flow_ids": ids[-1:]}
    client.post("/api/track", json=edit).raise_for_status()
    full = load(before)
    assert len(_dots(full)) == 3
    client.request("DELETE", "/api/track", json=edit).raise_for_status()
    after = load(full)
    assert not _dots(after)
    assert {n["account"] for n in after["nodes"]} == {n["account"] for n in before["nodes"]}


def test_multiple_held_records_and_an_existing_question_keep_separate_locators(client):
    lines = _lines()
    lines[10] = lines[10].replace("SYN-P10", "SYN-P0")
    case, view, job = imported(client, "SYN-shared", book(lines))
    # An ordinary sign conflict already has a selectable no-money observation.
    conflict, _ = _import(client, case, "conflict.csv", (
        "交易时间,本方账号,对方账号,交易金额,收付标志,交易币种\n"
        "2026-02-01 10:00:00,SYN-A,SYN-P11,-7.00,收,CNY\n").encode())
    existing = _records(client, case, conflict)[2]["flow_id"]
    assert existing
    _graph_edges(client, case)
    dots = _dots(_graph(client, case))
    pair = dots["SYN-A", "SYN-P0"]
    assert pair["count"] == 2 and [r["source_row"] for r in pair["records"]] == [2, 12]
    mixed = dots["SYN-P11", "SYN-A"]
    assert mixed["count"] == 2 and mixed["ids"] == [existing]
    assert [r["source_row"] for r in mixed["records"]] == [13]
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert _dots(_graph(client, case)) == {("SYN-P11", "SYN-A"): {"count": 1, "ids": [existing]}}


@pytest.mark.parametrize("carrier", ["zip", "xlsx"])
def test_direction_dot_click_uses_the_real_scoped_graph_and_original_pages(client, make_case, carrier):
    case = make_case("SYN-dot-ui")
    lines = _lines()
    lines[10] = lines[10].replace("SYN-P10", "SYN-P0")
    data = (archive([("a + b & c.csv", book(lines))]) if carrier == "zip"
            else _xlsx(HEADING.strip().split(","), [line.split(",") for line in lines], text=True))
    _import(client, case, "SYN-original." + carrier, data)
    canvas = create_canvas(client, case, "SYN-UI")
    scope = {"case_id": case, "canvas_id": canvas}
    ids = [int(r["id"]) for r in _observations(client, case)]
    client.post("/api/track", json={**scope, "flow_ids": ids}).raise_for_status()
    graph = _graph(client, case, canvas, scope="visible", visible_accounts=["SYN-A", "SYN-P0"],
                   visible_edges=[{"source": "SYN-A", "target": "SYN-P0"}])
    [edge] = graph["edges"]
    locators = edge["direction_question"]["records"]
    assert [r["source_row"] for r in locators] == [2, 12]
    pages = [client.get(r["review_url"]).raise_for_status().json() for r in locators]
    fixture = {**scope, "edge": edge, "pages": pages, "analysis_revision": graph["analysis_revision"],
               "membership_digest": graph["membership_digest"]}
    result = subprocess.run(["node", "--test", "--test-name-pattern=direction original",
                             "tests/edge_workspace_harness.mjs"], capture_output=True, text=True, timeout=45,
                            env={**os.environ, "FT_DIRECTION_ORIGINAL": json.dumps(fixture)})
    assert result.returncode == 0 and "direction original opens" in result.stdout, result.stdout + result.stderr


def _export_inputs(case, graph, *, window=None, canvas=0, legacy=False):
    # The drawn money IDs and the selected source questions have different
    # scopes, especially for a window showing only one unposted original.
    html = raw_graph_snapshot(case, graph)
    html.update(canvas_id=canvas, membership_digest=graph["membership_digest"])
    image = dict(case_id=case, canvas_id=canvas, expected_revision=graph["analysis_revision"],
                 membership_digest=graph["membership_digest"], image=image_url(synthetic_image()),
                 flow_ids=graph["tracked_ids"])
    if not legacy:
        image["flow_ids"] = [i for e in graph["edges"] if e.get("kind") != "source_ledger" for i in e["ids"]]
        image["direction_edges"] = [{"source": e["source"], "target": e["target"], **e["direction_question"]}
                                    for e in graph["edges"] if "direction_question" in e]
        html["edges"] = [{"source": e["source"], "target": e["target"], "data": e} for e in graph["edges"]]
        html["view"].update(scope="visible", mode="filtered")
    if window:
        image["time_window"] = html["view"]["time_window"] = window
    return html, image


def _export_labels(client, case, graph, *, window=None, canvas=0, legacy=False):
    html, image = _export_inputs(case, graph, window=window, canvas=canvas, legacy=legacy)

    def export(kind, data):
        return client.post("/api/export/graph." + kind, json=data).raise_for_status()

    document = export("html", html).text
    assert "review_url" not in document and "record_key" not in document
    with Image.open(io.BytesIO(export("png", image).content)) as png:
        return png.info.get("Description", ""), read_pdf_info(export("pdf", image).content).get("Subject", ""), view_scope(document)


def _mixed_case(client, case):
    lines = [line.replace(":00,", ":00+08:00,", 1) for line in _lines()]
    lines[0] = lines[0].replace("SYN-P0", "SYN-P2")
    _import(client, case, "inverse.csv", book(lines))
    peer, job = _import(client, case, "other.csv", (
        "交易时间,本方账号,对方账号,交易金额,收付标志,交易币种\n"
        "2026-02-01 10:00:00+08:00,SYN-P2,SYN-A,-7.00,收,CNY\n").encode())
    _graph_edges(client, case)
    return peer, job


def test_shared_payment_dots_and_visible_downloads(client, make_case):
    case = make_case("SYN-exports")
    peer, job = _mixed_case(client, case)
    full = _graph(client, case)
    [edge] = [e for e in full["edges"] if e["target"] == "SYN-P2"]
    assert (edge["cnt"], edge["total"]) == (1, "3.00")
    question = edge["direction_question"]
    assert question["count"] == 2 and question["ids"] == [_records(client, case, peer)[2]["flow_id"]]
    assert [r["source_row"] for r in question["records"]] == [2]
    assert _totals(_stats(client, case)) == {"CNY": "1510.13"}
    for legacy in (True, False):
        assert all("4 条记录收付方向未能认定" in note for note in _export_labels(client, case, full, legacy=legacy))

    for target, count in [("SYN-P2", 2), ("SYN-P10", 1), ("SYN-P3", 0)]:
        scoped = _graph(client, case, scope="visible", visible_accounts=["SYN-A", target],
                        visible_edges=[{"source": "SYN-A", "target": target}])
        labels = _export_labels(client, case, scoped)
        if count:
            assert all(f"{count} 条记录收付方向未能认定" in note for note in labels)
        else:
            assert all("收付方向未能认定" not in note for note in labels)

    client.delete(f"/api/v1/cases/{case}/sources/{peer['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert client.post("/api/export/graph.html", json=raw_graph_snapshot(case, full)).status_code == 409
    assert all("3 条记录收付方向未能认定" in note for note in _export_labels(client, case, _graph(client, case)))


def test_only_unposted_utc_question_can_be_selected_without_expanding_funds(client, make_case):
    case = make_case("SYN-UTC")
    _mixed_case(client, case)
    window = {"start": "2026-01-01T02:10:00Z", "end": "2026-01-01T02:10:30Z"}
    limits = dict(scope="visible", visible_accounts=["SYN-A", "SYN-P10"],
                  visible_edges=[{"source": "SYN-A", "target": "SYN-P10"}])
    graph = _graph(client, case, **limits, **window)
    assert set(_dots(graph)) == {("SYN-A", "SYN-P10")}
    assert graph["funds"]["observation_count"] == graph["transaction_count"] == 0
    time = client.post("/api/canvas/investigation/time", json={"case_id": case, **window}).raise_for_status().json()
    assert _dots(time) == _dots(graph) and time["transaction_count"] == 0 and not time["flows"]
    visible = {"case_id": case, **limits, **window}
    scoped = client.post("/api/canvas/investigation/time", json=visible).raise_for_status().json()
    assert _dots(scoped) == _dots(graph)
    assert not scoped["flows"] and scoped["transaction_count"] == 0
    assert scoped["summary"]["selected_count"] == 0 and not scoped["summary"]["amount_totals"]
    # An unposted direction question is not a money path and cannot
    # lend its time basis to the opposite relation or another canvas.
    path = {**visible, "start_account": "SYN-A", "end_account": "SYN-P10"}
    assert client.post("/api/canvas/investigation/paths", json=path).status_code == 422
    wrong = {**visible, "visible_edges": [{"source": "SYN-P10", "target": "SYN-A"}]}
    assert client.post("/api/canvas/investigation/time", json=wrong).status_code == 422
    labels = _export_labels(client, case, graph, window=window)
    assert all("1 条记录收付方向未能认定" in note for note in labels)
    assert "UTC 绝对时刻" in labels[2]
    # A picture of the original full canvas cannot be labelled with a
    # narrower interval. The real filtered picture above remains usable.
    def refused(cid, snapshot, **scope):
        html, image = _export_inputs(cid, snapshot, **scope)
        statuses = {kind: client.post("/api/export/graph." + kind, json=payload).status_code
                    for kind, payload in (("html", html), ("png", image), ("pdf", image))}
        assert statuses == {"html": 409, "png": 409, "pdf": 409}

    full = _graph(client, case)
    refused(case, full, window=window)
    assert all("4 条记录收付方向未能认定" in note for note in _export_labels(client, case, full))
    empty = create_canvas(client, case, "SYN-empty")
    other = make_case("SYN-other")
    for cid, canvas in [(case, empty), (other, 0)]:
        bad_scope = {**visible, "case_id": cid, "canvas_id": canvas}
        assert client.post("/api/canvas/investigation/time", json=bad_scope).status_code == 422
        clean = _graph(client, cid, canvas)
        snapshot = {**clean, "edges": graph["edges"], "nodes": graph["nodes"]}
        refused(cid, snapshot, canvas=canvas)
        assert all("收付方向未能认定" not in note for note in _export_labels(client, cid, clean, canvas=canvas))
    bad = client.post("/api/graph/view", json={"case_id": case, "canvas_id": empty, **limits, **window})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "time_basis_incomparable"
