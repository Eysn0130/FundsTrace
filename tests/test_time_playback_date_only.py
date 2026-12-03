"""Playback does not place a record that writes only its date at that day's midnight.

One synthetic table, three rows on one day: R2 writes only the date 2026-03-04
(A pays B 10.00), R3 writes 2026-03-04 00:00:00 (A pays C 20.00) and R4 writes
09:00:00 (A pays D 30.00). A point inside the day, midnight included, proves R3
and, from 09:00, R4. R2 happened that day at a time the table does not give, so
it is proved only at the day's end. Expected values are written by hand from
these rows.
"""
import pytest

from test_export_integrity import imported
from test_time_playback_window import played_in_controller

HEADERS = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
ROWS = [["2026-03-04", "SYN-DAY-1", "SYN-A", "SYN-B", "10.00", "CNY"],
        ["2026-03-04 00:00:00", "SYN-DAY-2", "SYN-A", "SYN-C", "20.00", "CNY"],
        ["2026-03-04 09:00:00", "SYN-DAY-3", "SYN-A", "SYN-D", "30.00", "CNY"]]
DAY_END = "2026-03-04 23:59:59.999999"


def cny(amount):
    return [{"currency": "CNY", "amount": amount}]


def scene(client, make_case):
    cid = make_case("Synthetic date-only playback")
    imported(client, cid, HEADERS, ROWS)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    ids = {row["trade_no"]: row["id"] for row in flows}
    # Precondition: R2 and R3 are stored at the same midnight; only their source cells differ.
    assert sorted((row["trade_no"], row["trade_time"]) for row in flows) == [
        ("SYN-DAY-1", "2026-03-04 00:00:00"), ("SYN-DAY-2", "2026-03-04 00:00:00"), ("SYN-DAY-3", "2026-03-04 09:00:00")]
    return cid, ids


def projection(client, cid, **window):
    response = client.post("/api/canvas/investigation/time", json={"case_id": cid, "include_undated": False, **window})
    assert response.status_code == 200, response.text
    return response.json()


def counted(value):
    """Counted transfers, their totals and relations, as the canvas shows them."""
    return (value["transaction_count"], value["summary"]["transactions"]["amount_totals"],
            sorted((edge["source"], edge["target"]) for edge in value["edges"]))


def view_edges(client, cid, **window):
    response = client.post("/api/graph/view", json={"case_id": cid, "include_undated": False, **window})
    assert response.status_code == 200, response.text
    return sorted((edge["source"], edge["target"], edge["amount_totals"]) for edge in response.json()["edges"])


TWENTY = (1, cny("20.00"), [("SYN-A", "SYN-C")])


@pytest.mark.parametrize("point", ["2026-03-04 00:00:00", "2026-03-04 06:00:00"])
def test_a_point_inside_the_day_does_not_count_the_date_only_record(client, make_case, point):
    cid, ids = scene(client, make_case)
    frame = projection(client, cid, until=point)
    assert counted(frame) == TWENTY
    assert frame["summary"]["time_of_day_unknown"] == {
        "date": "2026-03-04", "cnt": 1, "amount_totals": cny("10.00"), "ids": [ids["SYN-DAY-1"]]}
    # The current view of the frame and its paths read the same records.
    assert view_edges(client, cid, until=point) == [("SYN-A", "SYN-C", cny("20.00"))]
    paths = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "include_undated": False, "until": point, "start_account": "SYN-A", "end_account": "SYN-B"})
    assert paths.status_code == 200, paths.text
    assert paths.json()["paths"] == []
    assert paths.json()["summary"]["time_of_day_unknown"]["cnt"] == 1


def test_the_day_s_end_counts_the_date_only_record(client, make_case):
    cid, _ = scene(client, make_case)
    points = [item["time"] for item in projection(client, cid)["timeline"]]
    assert points == ["2026-03-04 00:00:00", "2026-03-04 09:00:00", DAY_END]
    frames = [projection(client, cid, until=point) for point in points]
    assert [counted(frame) for frame in frames] == [
        TWENTY, (2, cny("50.00"), [("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")]),
        (3, cny("60.00"), [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")])]
    assert [(frame["summary"]["time_of_day_unknown"]["cnt"], frame["summary"]["time_of_day_unknown"]["amount_totals"])
            for frame in frames] == [(1, cny("10.00")), (1, cny("10.00")), (0, [])]
    # A later day's midnight lies after the whole of 2026-03-04.
    assert counted(projection(client, cid, until="2026-03-05 00:00:00")) == counted(frames[-1])
    assert view_edges(client, cid, until=DAY_END) == [
        ("SYN-A", "SYN-B", cny("10.00")), ("SYN-A", "SYN-C", cny("20.00")), ("SYN-A", "SYN-D", cny("30.00"))]


def test_a_window_still_selects_the_date_only_record_by_its_date(client, make_case):
    cid, _ = scene(client, make_case)
    window = {"end": "2026-03-04 06:00:00"}
    # The window rule is unchanged: the record of 2026-03-04 lies in a window ending that day.
    assert counted(projection(client, cid, **window)) == (2, cny("30.00"), [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C")])
    # Its day ends after the window, so playback never reaches the point that proves it.
    [point] = [item["time"] for item in projection(client, cid, **window)["timeline"]]
    assert point == "2026-03-04 00:00:00"
    frame = projection(client, cid, **window, until=point)
    assert counted(frame) == TWENTY
    assert frame["summary"]["time_of_day_unknown"]["amount_totals"] == cny("10.00")


def test_an_exported_frame_states_what_its_point_proves(client):
    response = client.post("/api/export/graph.html", json={"nodes": [], "edges": [], "view": {
        "scope": "visible", "mode": "filtered", "total_nodes": 1, "total_edges": 1,
        "visible_nodes": 0, "visible_edges": 0, "label_mode": "all",
        "time_window": {"start": None, "end": None, "until": "2026-03-04 00:00:00", "include_undated": False, "preview": True,
                        "settled_transactions": {"cnt": 1, "amount_totals": cny("20.00")},
                        "time_of_day_unknown": {"date": "2026-03-04", "cnt": 1, "amount_totals": cny("10.00")}}}})
    assert response.status_code == 200, response.text
    assert ("窗口内累计至 2026-03-04 00:00:00：确定 1 笔 · ¥20.00；另有当日时刻未知 1 笔 · ¥10.00，只写日期，未计入"
            in response.text)
    end = client.post("/api/export/graph.html", json={"nodes": [], "edges": [], "view": {
        "scope": "visible", "mode": "filtered", "total_nodes": 1, "total_edges": 1,
        "visible_nodes": 0, "visible_edges": 0, "label_mode": "all",
        "time_window": {"until": DAY_END, "include_undated": False, "preview": True}}})
    assert "窗口内累计至 2026-03-04 当日结束" in end.text


def test_the_controller_states_the_unknown_part_of_its_first_frame(client, make_case, tmp_path):
    cid, ids = scene(client, make_case)
    shown, answers = played_in_controller(client, cid, tmp_path, start="", end="")
    assert all(answer["status"] == 200 for answer in answers.values())
    assert shown["errors"] == []
    expected = "确定 1 笔 · CNY 20.00；另有当日时刻未知 1 笔 · CNY 10.00，只写日期，未计入"
    assert "累计至 2026-03-04 00:00:00 · 1/3 · " + expected in shown["frame"], shown["frame"]
    assert shown["edges"] == [["SYN-A", "SYN-C", cny("20.00")]]
    # The PNG and PDF description and the HTML window state the same frame.
    assert "窗口内累计至 2026-03-04 00:00:00：" + expected in shown["description"], shown["description"]
    assert shown["window"]["settled_transactions"] == {"cnt": 1, "amount_totals": cny("20.00")}
    assert shown["window"]["time_of_day_unknown"] == {"date": "2026-03-04", "cnt": 1, "amount_totals": cny("10.00")}
    # Saved as a window, the frame would count the record by its date again.
    assert shown["keep_disabled"] is True
    assert "不能应用此帧" in shown["frame"]
