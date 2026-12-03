"""A window starting inside a day may or may not hold that day's records of unknown time of day.

The table of test_time_playback_date_only: on 2026-03-04 R2 writes only the date
(A pays B 10.00), R3 writes 00:00:00 (A pays C 20.00) and R4 09:00:00 (A pays D
30.00). The window 06:00-12:00 holds R4 and not R3. R2 happened at a time of that
day the table does not give: before 06:00, inside the window or after 12:00. No
frame of the window proves it is inside, so every frame lists it apart and none
counts it. A window that is not played keeps selecting by the stored date.
Expected values are written by hand from these rows.
"""
from test_time_playback_date_only import (
    ROWS, cny, counted, html_title, projection, scene, source_postings, tracked, unknown, view_edges)
from test_time_playback_window import played_in_controller

WINDOW = {"start": "2026-03-04 06:00:00", "end": "2026-03-04 12:00:00"}
THIRTY = (1, cny("30.00"), [("SYN-A", "SYN-D")])
SENTENCE = "确定 1 笔 · ¥30.00；另有当日时刻未知 1 笔 · ¥10.00，未计入"


def source_row(client, cid, flow_id):
    """The uploaded file and its physical line a flow was read from."""
    [item] = client.get(f"/api/v1/cases/{cid}/flows/{flow_id}/sources").json()["items"]
    return item["filename"], item["member_row"]


def test_every_frame_lists_the_start_day_s_date_only_record_apart(client, make_case):
    cid, ids = scene(client, make_case)
    assert [source_row(client, cid, ids[number]) for number in ("SYN-DAY-1", "SYN-DAY-2", "SYN-DAY-3")] == [
        ("synthetic.csv", 2), ("synthetic.csv", 3), ("synthetic.csv", 4)]
    points = [item["time"] for item in projection(client, cid, **WINDOW)["timeline"]]
    assert points == ["2026-03-04 09:00:00"]
    for point in (*points, "2026-03-04 12:00:00"):
        frame = projection(client, cid, **WINDOW, until=point)
        assert counted(frame) == THIRTY
        assert [item["original_ids"] for item in frame["flows"]] == [[ids["SYN-DAY-3"]]]
        assert frame["summary"]["time_of_day_unknown"] == {
            "date": "2026-03-04", "cnt": 1, "amount_totals": cny("10.00"), "ids": [ids["SYN-DAY-1"]],
            "possible_same_count": 0, "source_ledger_count": 0}
        # The frame's view draws only what it counts.
        assert view_edges(client, cid, **WINDOW, until=point) == [("SYN-A", "SYN-D", cny("30.00"))]
        paths = client.post("/api/canvas/investigation/paths", json={
            "case_id": cid, "include_undated": False, **WINDOW, "until": point,
            "start_account": "SYN-A", "end_account": "SYN-B"})
        assert paths.status_code == 200, paths.text
        assert paths.json()["paths"] == []
        assert unknown(paths.json()) == (1, cny("10.00"))
        assert paths.json()["summary"]["time_of_day_unknown"]["ids"] == [ids["SYN-DAY-1"]]


def test_a_window_that_is_not_played_still_selects_by_the_stored_date(client, make_case):
    cid, _ = scene(client, make_case)
    window = projection(client, cid, **WINDOW)
    assert counted(window) == THIRTY
    assert "time_of_day_unknown" not in window["summary"]
    # A window starting at the day's midnight holds R2 by its date, and its frames count it only at the day's end.
    whole_day = {"start": "2026-03-04 00:00:00", "end": WINDOW["end"]}
    assert counted(projection(client, cid, **whole_day)) == (3, cny("60.00"), [
        ("SYN-A", "SYN-B"), ("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")])
    frame = projection(client, cid, **whole_day, until="2026-03-04 09:00:00")
    assert (counted(frame), unknown(frame)) == (
        (2, cny("50.00"), [("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")]), (1, cny("10.00")))


def test_later_days_and_their_day_ends_keep_the_start_day_record_apart(client, make_case):
    """Adds R5, which writes only 2026-03-05 (A pays E 5.00), to the table; the window starts 2026-03-04 06:00."""
    cid, ids = tracked(client, make_case, [*ROWS, ["2026-03-05", "SYN-DAY-5", "SYN-A", "SYN-E", "5.00", "CNY"]])
    start = {"start": WINDOW["start"]}
    points = [item["time"] for item in projection(client, cid, **start)["timeline"]]
    assert points == ["2026-03-04 09:00:00", "2026-03-05 23:59:59.999999"]
    inside = projection(client, cid, **start, until="2026-03-05 10:00:00")
    assert counted(inside) == THIRTY
    assert (unknown(inside), inside["summary"]["time_of_day_unknown"]["ids"]) == (
        (2, cny("15.00")), sorted([ids["SYN-DAY-1"], ids["SYN-DAY-5"]], key=int))
    end = projection(client, cid, **start, until=points[-1])
    assert counted(end) == (2, cny("35.00"), [("SYN-A", "SYN-D"), ("SYN-A", "SYN-E")])
    opened = end["summary"]["time_of_day_unknown"]
    assert (opened["date"], unknown(end), opened["ids"]) == (None, (1, cny("10.00")), [ids["SYN-DAY-1"]])
    # The day-end frame's export states the same figures; that frame names no day of its own.
    title = html_title(client, {**start, "end": None, "until": points[-1], "include_undated": False, "preview": True,
                                "settled_transactions": {"cnt": 2, "amount_totals": cny("35.00")},
                                "time_of_day_unknown": {key: opened[key] for key in (
                                    "date", "cnt", "amount_totals", "possible_same_count", "source_ledger_count")}})
    assert "窗口内累计至 2026-03-05 当日结束：确定 2 笔 · ¥35.00；另有当日时刻未知 1 笔 · ¥10.00，未计入</" in title


def test_the_controller_and_every_export_state_the_start_day_record(client, make_case, tmp_path):
    cid, _ = scene(client, make_case)
    shown, answers = played_in_controller(client, cid, tmp_path, **WINDOW)
    assert all(answer["status"] == 200 for answer in answers.values())
    assert shown["errors"] == []
    assert "累计至 2026-03-04 09:00:00 · 1/1 · " + SENTENCE + " · 临时预览" in shown["frame"], shown["frame"]
    assert "窗口内累计至 2026-03-04 09:00:00：" + SENTENCE + " · 排除无时间记录" in shown["description"]
    assert "窗口内累计至 2026-03-04 09:00:00：" + SENTENCE + "</" in html_title(client, shown["window"])
    assert shown["edges"] == [["SYN-A", "SYN-D", cny("30.00")]]
    # Saved as a window, the frame would leave the record out by its stored date.
    assert shown["keep_disabled"] is True
    assert "不能应用此帧" in shown["frame"]


def test_a_date_only_source_posting_of_the_start_day_is_named_by_every_frame(client, make_case):
    """000A's statement: pays 000B 10.00 at 2037-02-03 09:00:00 and books -5.00 with only the date.

    The window starts 2037-02-03 06:00; the -5.00 may lie before it or inside it."""
    cid = source_postings(client, make_case)
    start = {"start": "2037-02-03 06:00:00"}
    for point in ("2037-02-03 09:00:00", "2037-02-03 23:59:59.999999"):
        graph = client.post("/api/graph/view", json={"case_id": cid, "include_undated": False, **start, "until": point})
        assert graph.status_code == 200, graph.text
        assert graph.json()["source_ledger"]["count"] == 0
        summary = projection(client, cid, **start, until=point)["summary"]["time_of_day_unknown"]
        assert (summary["cnt"], summary["source_ledger_count"]) == (0, 1)
    # From the day's midnight the window holds it, and the day's end counts it.
    whole = {"start": "2037-02-03 00:00:00"}
    assert projection(client, cid, **whole, until="2037-02-03 23:59:59.999999")["summary"]["time_of_day_unknown"]["source_ledger_count"] == 0
