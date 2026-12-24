"""Time playback keeps the user's window and cumulates within it on the selection's clock.

Every row names its zone. A paid B 10.00 at 2026-03-04 09:00:00Z; X paid Y 90.00
at 2026-03-04 12:00:00+09:00, which is 03:00Z. A bare end of 2026-03-04 10:00:00
selects by source wall clock, so only A paying B. Playback points are UTC
instants, and each frame must still hold only what that window selected, with or
without a bare start. Expected values are written by hand from these rows.
"""
import base64
import json
import os
from pathlib import Path
import subprocess

import pytest

import playback_frames
from test_cross_source_support import register
from test_export_integrity import imported
from test_ledger_mirror_pairs import ledger, listing
from test_source_ledger import imported as source_postings

ROOT = Path(__file__).resolve().parents[1]
HEADERS = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
ROWS = [["2026-03-04 09:00:00Z", "SYN-P9-1", "SYN-A", "SYN-B", "10.00", "CNY"],
        ["2026-03-04 12:00:00+09:00", "SYN-P9-2", "SYN-X", "SYN-Y", "90.00", "CNY"]]
# Wall clock 09:30 is inside the bare window; as an instant, 01:30Z, it comes first.
EARLIER = ["2026-03-04 09:30:00+08:00", "SYN-P9-3", "SYN-C", "SYN-D", "5.00", "CNY"]
END = "2026-03-04 10:00:00"


def scene(client, make_case, rows=ROWS):
    cid = make_case("Synthetic playback source wall clock")
    imported(client, cid, HEADERS, rows)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    # Precondition: each row keeps its written zone as a UTC instant.
    assert {row["trade_no"]: row["trade_time_utc"] for row in flows} == {
        "SYN-P9-1": "2026-03-04T09:00:00Z", "SYN-P9-2": "2026-03-04T03:00:00Z",
        **({"SYN-P9-3": "2026-03-04T01:30:00Z"} if len(rows) > 2 else {})}
    return cid


def projection(client, cid, **window):
    response = playback_frames.read(client, {"case_id": cid, **window})
    assert response.status_code == 200, response.text
    return response.json()


def held(value):
    """Counted transfers, their totals and relations, as the canvas shows them."""
    return (value["transaction_count"], value["summary"]["transactions"]["amount_totals"],
            sorted((edge["source"], edge["target"]) for edge in value["edges"]))


TEN = (1, [{"currency": "CNY", "amount": "10.00"}], [("SYN-A", "SYN-B")])


@pytest.mark.parametrize("start", [None, "2026-03-04 08:00:00"])
def test_each_frame_holds_only_what_the_source_wall_clock_window_selected(client, make_case, start):
    cid = scene(client, make_case)
    window = {"end": END, **({"start": start} if start else {})}
    assert held(projection(client, cid, **window)) == TEN
    played = projection(client, cid, **window, include_undated=False)
    assert [item["time"] for item in played["timeline"]] == ["2026-03-04 09:00:00+00:00"]
    for point in [item["time"] for item in played["timeline"]]:
        frame = projection(client, cid, **window, include_undated=False, until=point)
        assert held(frame) == TEN
        assert frame["window"]["until"] == point
        # The current view of a frame reads the same records.
        view = client.post("/api/graph/view", json={"case_id": cid, **window, "include_undated": False, "until": point})
        assert view.status_code == 200, view.text
        assert [(edge["source"], edge["target"], edge["amount_totals"]) for edge in view.json()["edges"]] == [
            ("SYN-A", "SYN-B", [{"currency": "CNY", "amount": "10.00"}])]


def test_frames_cumulate_the_window_in_instant_order(client, make_case):
    cid = scene(client, make_case, ROWS + [EARLIER])
    window = {"end": END, "include_undated": False}
    played = projection(client, cid, **window)
    assert held(played) == (2, [{"currency": "CNY", "amount": "15.00"}], [("SYN-A", "SYN-B"), ("SYN-C", "SYN-D")])
    points = [item["time"] for item in played["timeline"]]
    assert points == ["2026-03-04 01:30:00+00:00", "2026-03-04 09:00:00+00:00"]
    # X paying Y at 03:00Z lies between the two points but outside the window: no frame holds it.
    assert [held(projection(client, cid, **window, until=point)) for point in points] == [
        (1, [{"currency": "CNY", "amount": "5.00"}], [("SYN-C", "SYN-D")]),
        (2, [{"currency": "CNY", "amount": "15.00"}], [("SYN-A", "SYN-B"), ("SYN-C", "SYN-D")])]
    first = {"case_id": cid, **window, "until": points[0]}
    for mode in ("topological", "chronological"):
        paths = client.post("/api/canvas/investigation/paths", json={**first, "mode": mode,
                            "start_account": "SYN-A", "end_account": "SYN-B"})
        assert paths.status_code == 200, paths.text
        assert paths.json()["paths"] == []


def test_a_frame_s_path_source_share_interval_ends_at_its_point(client, make_case):
    """B's own ledger: credited 100.00 by A at 09:00Z, pays C 60.00 at 09:05Z and 30.00 at 09:10Z."""
    cid = make_case("Synthetic playback source share interval")
    register(client, cid, ledger("b.csv", ["2026-01-02T09:00:00Z,SYN-B,SYN-A,贷,100.00,100.00",
                                           "2026-01-02T09:05:00Z,SYN-B,SYN-C,借,60.00,40.00",
                                           "2026-01-02T09:10:00Z,SYN-B,SYN-C,借,30.00,10.00"]))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    point = "2026-01-02 09:05:00+00:00"

    def principal(**window):
        response = client.post("/api/canvas/investigation/paths", json={
            "case_id": cid, "start_account": "SYN-A", "end_account": "SYN-C", "include_undated": False, **window})
        assert response.status_code == 200, response.text
        [path] = response.json()["paths"]
        return path["principal"]
    framed = principal(until=point)
    # The frame without bounds is the window ending at its point, for the source share as for the steps.
    assert framed == principal(end=point)
    assert {candidate["interval"]["end"] for candidate in framed["source_candidates"]} == {"2026-01-02T09:05:00+00:00"}


def view_edges(client, cid, **body):
    response = client.post("/api/graph/view", json={"case_id": cid, **body})
    assert response.status_code == 200, response.text
    return [(edge["source"], edge["target"], edge["amount_totals"]) for edge in response.json()["edges"]]


def test_a_one_sided_record_of_the_other_clock_does_not_refuse_a_frame(client, make_case):
    """A paid B 10.00 at 09:00Z; A's ledger also pays 7.00 at 09:30 to no named account, with no zone."""
    cid = make_case("Synthetic playback one-sided record")
    register(client, cid, ledger("a.csv", ["2026-03-04T09:00:00Z,SYN-A,SYN-B,借,10.00,990.00",
                                           "2026-03-04 09:30:00,SYN-A,,借,7.00,983.00"]))
    items = listing(client, cid)["items"]
    # Precondition: the 7.00 names one account and no zone.
    assert sorted((row["amount"], row["payer_account"], row["payee_account"], row["trade_time_utc"]) for row in items) == [
        ("10.00", "SYN-A", "SYN-B", "2026-03-04T09:00:00Z"), ("7.00", "SYN-A", "", None)]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [int(row["id"]) for row in items]}).status_code == 200
    window = {"end": END, "include_undated": False}
    # The timeline places records with both accounts; the 7.00 is not one of them.
    [point] = [item["time"] for item in projection(client, cid, **window)["timeline"]]
    assert point == "2026-03-04 09:00:00+00:00"
    assert held(projection(client, cid, **window, until=point)) == TEN
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    visible = {"scope": "visible", "visible_accounts": [node["account"] for node in graph["nodes"]],
               "visible_edges": [{"source": edge["source"], "target": edge["target"]} for edge in graph["edges"]]}
    for scope in ({}, visible):
        assert view_edges(client, cid, **window, **scope, until=point) == [
            ("SYN-A", "SYN-B", [{"currency": "CNY", "amount": "10.00"}])]


@pytest.mark.usefixtures("former_amount_sign_reading")  # Source observations of negatives (cases before 2026-12-04).
@pytest.mark.parametrize(("point", "expected"), [("2037-02-03 09:00:00", (0, 1)), ("2037-02-03 09:00:01", (1, 2))])
def test_source_ledger_rows_join_a_frame_only_up_to_its_point(client, make_case, point, expected):
    """Source postings at 09:00:00 (10.00), 09:00:01 (-5.00) and 09:00:02 (0.00), all from 000A."""
    cid, _, _ = source_postings(client, make_case)
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200

    def shown(**window):
        response = client.post("/api/graph/view", json={"case_id": cid, "include_undated": False, **window})
        assert response.status_code == 200, response.text
        graph = response.json()
        [edge] = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == ("000A", "000B")]
        return graph["source_ledger"]["count"], len(edge["ids"])
    # The frame of a wider window holds what the window ending at its point holds.
    assert shown(end="2037-02-03 09:00:05", until=point) == shown(end=point) == expected


def test_a_playback_point_of_the_other_clock_is_refused(client, make_case):
    cid = scene(client, make_case)
    # These records are zoned: a bare point names no instant to cumulate them by.
    for route in ("/api/canvas/investigation/time", "/api/graph/view"):
        response = client.post(route, json={"case_id": cid, "end": END, "until": "2026-03-04 09:00:00"})
        assert response.status_code == 422 and "time_basis_incomparable" in response.text, response.text


def test_an_exported_frame_names_its_playback_point(client):
    response = client.post("/api/export/graph.html", json={"nodes": [], "edges": [], "view": {
        "scope": "visible", "mode": "filtered", "total_nodes": 1, "total_edges": 1,
        "visible_nodes": 0, "visible_edges": 0, "label_mode": "all",
        "time_window": {"start": None, "end": END, "until": "2026-03-04 09:00:00+00:00",
                        "include_undated": False, "preview": True}}})
    assert response.status_code == 200, response.text
    assert "不限起点 至 2026-03-04 10:00:00" in response.text
    assert "时间回放预览帧，窗口内累计至 2026-03-04 09:00:00+00:00" in response.text


def marked(stdout, marker):
    return [json.loads(base64.b64decode(line.split(marker, 1)[1].strip()))
            for line in stdout.splitlines() if marker in line]


def played_in_controller(client, cid, tmp_path, **window):
    """Run the production playback controller, answering each request it makes from the public API.

    The harness stops at the first request it has no answer for; the answer is added and it runs again.
    """
    scenario = {"case_id": cid, "graph": client.get("/api/graph", params={"case_id": cid}).json(), **window}
    answers, carrier = {}, tmp_path / "playback.json"
    for _ in range(10):
        carrier.write_text(json.dumps({"scenario": scenario, "answers": answers}), encoding="utf-8")
        result = subprocess.run(
            ["node", "--test", "--test-name-pattern=time playback over public responses", str(ROOT / "tests/time_playback_harness.mjs")],
            cwd=ROOT, capture_output=True, text=True, timeout=60, env={**os.environ, "FT_PLAYBACK_FILE": str(carrier)})
        assert result.returncode == 0, result.stdout + result.stderr
        if requests := marked(result.stdout, "FT_PLAYBACK_REQUEST="):
            [request] = requests
            response = client.post(request["path"], content=request["body"], headers={"Content-Type": "application/json"})
            answers[request["path"] + "\n" + request["body"]] = {"status": response.status_code, "body": response.json()}
            continue
        [shown] = marked(result.stdout, "FT_PLAYBACK_RESULT=")
        return shown, answers
    raise AssertionError("the controller kept requesting")


@pytest.mark.parametrize("start", ["", "2026-03-04 08:00:00"])
def test_the_controller_shows_only_the_window_s_ten_yuan_in_the_first_frame(client, make_case, tmp_path, start):
    cid = scene(client, make_case)
    shown, answers = played_in_controller(client, cid, tmp_path, start=start, end=END)
    assert "1 笔 · ¥10.00" in shown["preview"]
    assert shown["errors"] == []
    assert "1/1 · 1 笔 · ¥10.00" in shown["frame"], shown["frame"]
    assert shown["edges"] == [["SYN-A", "SYN-B", [{"currency": "CNY", "amount": "10.00"}]]]
    # The frame kept the user's bounds as written.
    assert (shown["window"]["start"] or "", shown["window"]["end"]) == (start, END)
    assert all(answer["status"] == 200 for answer in answers.values())
