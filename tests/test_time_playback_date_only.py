"""Playback does not place a record whose source gives no time of day at that day's midnight.

One synthetic table, three rows on one day: R2 writes only the date 2026-03-04
(A pays B 10.00), R3 writes 2026-03-04 00:00:00 (A pays C 20.00) and R4 writes
09:00:00 (A pays D 30.00). A point from 09:00 proves R4. R2 happened that day at
a time the table does not give, and so may R3: a written 00:00:00 without an
offset is mostly a dropped time of day that cannot be restored, and a transfer
at exactly midnight is rare. Both are proved only at the day's end, so a frame
waits to count them and never counts them wrongly. Expected values are written
by hand from these rows.
"""
import csv
import io
import json

import pytest

import playback_frames
from test_export_integrity import imported
from test_ledger_mirror_pairs import date_case, track_all
from test_mirror_pending_groups import decide
from test_source_ledger import HEADERS as SOURCE_HEADERS, complete
from test_time_playback_window import played_in_controller

HEADERS = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
ROWS = [["2026-03-04", "SYN-DAY-1", "SYN-A", "SYN-B", "10.00", "CNY"],
        ["2026-03-04 00:00:00", "SYN-DAY-2", "SYN-A", "SYN-C", "20.00", "CNY"],
        ["2026-03-04 09:00:00", "SYN-DAY-3", "SYN-A", "SYN-D", "30.00", "CNY"]]
DAY_END = "2026-03-04 23:59:59.999999"
SENTENCE = "确定 1 笔 · ¥30.00；另有时刻未知 2 笔 · ¥30.00（2026-03-04），未计入"


def cny(amount):
    return [{"currency": "CNY", "amount": amount}]


def tracked(client, make_case, rows, name="Synthetic date-only playback"):
    cid = make_case(name)
    imported(client, cid, HEADERS, rows)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    return cid, {row["trade_no"]: row["id"] for row in flows}


def scene(client, make_case):
    cid, ids = tracked(client, make_case, ROWS)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    # Precondition: R2 and R3 are stored at the same midnight; only their source cells differ.
    assert sorted((row["trade_no"], row["trade_time"]) for row in flows) == [
        ("SYN-DAY-1", "2026-03-04 00:00:00"), ("SYN-DAY-2", "2026-03-04 00:00:00"), ("SYN-DAY-3", "2026-03-04 09:00:00")]
    return cid, ids


def projection(client, cid, **window):
    response = playback_frames.read(client, {"case_id": cid, "include_undated": False, **window})
    assert response.status_code == 200, response.text
    return response.json()


def counted(value):
    """Counted transfers, their totals and relations, as the canvas shows them."""
    return (value["transaction_count"], value["summary"]["transactions"]["amount_totals"],
            sorted((edge["source"], edge["target"]) for edge in value["edges"]))


def unknown(value):
    item = value["summary"]["time_of_day_unknown"]
    return item["cnt"], item["amount_totals"]


def view_edges(client, cid, **window):
    response = client.post("/api/graph/view", json={"case_id": cid, "include_undated": False, **window})
    assert response.status_code == 200, response.text
    return sorted((edge["source"], edge["target"], edge["amount_totals"]) for edge in response.json()["edges"])


def html_title(client, time_window):
    response = client.post("/api/export/graph.html", json={"nodes": [], "edges": [], "view": {
        "scope": "visible", "mode": "filtered", "total_nodes": 1, "total_edges": 1,
        "visible_nodes": 0, "visible_edges": 0, "label_mode": "all", "time_window": time_window}})
    assert response.status_code == 200, response.text
    return response.text


THIRTY = (1, cny("30.00"), [("SYN-A", "SYN-D")])


@pytest.mark.parametrize("point,shown", [("2026-03-04 00:00:00", (0, [], [])), ("2026-03-04 06:00:00", (0, [], [])),
                                         ("2026-03-04 09:00:00", THIRTY)])
def test_a_point_inside_the_day_counts_neither_the_date_nor_the_written_midnight(client, make_case, point, shown):
    cid, ids = scene(client, make_case)
    frame = projection(client, cid, until=point)
    assert counted(frame) == shown
    assert frame["summary"]["time_of_day_unknown"] == {
        "date": "2026-03-04", "dates": ["2026-03-04"], "cnt": 2, "amount_totals": cny("30.00"),
        "ids": sorted([ids["SYN-DAY-1"], ids["SYN-DAY-2"]], key=int), "possible_same_count": 0, "source_ledger_count": 0}
    # The current view of the frame and its paths read the same records.
    assert view_edges(client, cid, until=point) == [(source, target, totals) for source, target in shown[2]
                                                    for totals in [shown[1]]]
    paths = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "include_undated": False, "until": point, "start_account": "SYN-A", "end_account": "SYN-C"})
    assert paths.status_code == 200, paths.text
    assert paths.json()["paths"] == []
    assert paths.json()["summary"]["time_of_day_unknown"]["cnt"] == 2


def test_the_day_s_end_counts_the_date_and_the_written_midnight(client, make_case):
    cid, _ = scene(client, make_case)
    points = [item["time"] for item in projection(client, cid)["timeline"]]
    assert points == ["2026-03-04 09:00:00", DAY_END]
    frames = [projection(client, cid, until=point) for point in points]
    assert [counted(frame) for frame in frames] == [
        THIRTY, (3, cny("60.00"), [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")])]
    assert [unknown(frame) for frame in frames] == [(2, cny("30.00")), (0, [])]
    # A later day's midnight lies after the whole of 2026-03-04.
    assert counted(projection(client, cid, until="2026-03-05 00:00:00")) == counted(frames[-1])
    assert view_edges(client, cid, until=DAY_END) == [
        ("SYN-A", "SYN-B", cny("10.00")), ("SYN-A", "SYN-C", cny("20.00")), ("SYN-A", "SYN-D", cny("30.00"))]


def test_a_window_still_selects_the_date_only_record_by_its_date(client, make_case):
    cid, _ = scene(client, make_case)
    window = {"end": "2026-03-04 06:00:00"}
    # The window rule is unchanged: the record of 2026-03-04 lies in a window ending that day.
    assert counted(projection(client, cid, **window)) == (2, cny("30.00"), [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C")])
    # Their day ends after the window: the window's end is their point, which does not prove them.
    points = [item["time"] for item in projection(client, cid, **window)["timeline"]]
    assert points == ["2026-03-04 06:00:00"]
    frame = projection(client, cid, **window, until=points[0])
    assert (counted(frame), unknown(frame)) == ((0, [], []), (2, cny("30.00")))


def test_a_window_ending_inside_the_only_day_of_a_record_keeps_it_in_the_last_frame(client, make_case):
    """R1 2026-03-03 10:00 A pays C 20.00; R2 writes only 2026-03-04, A pays B 10.00."""
    cid, _ = tracked(client, make_case, [["2026-03-03 10:00:00", "SYN-END-1", "SYN-A", "SYN-C", "20.00", "CNY"],
                                         ["2026-03-04", "SYN-END-2", "SYN-A", "SYN-B", "10.00", "CNY"]])
    window = {"end": "2026-03-04 23:59:59"}
    points = [item["time"] for item in projection(client, cid, **window)["timeline"]]
    assert points == ["2026-03-03 10:00:00", "2026-03-04 23:59:59"]
    last = projection(client, cid, **window, until=points[-1])
    assert (counted(last), unknown(last)) == ((1, cny("20.00"), [("SYN-A", "SYN-C")]), (1, cny("10.00")))


def test_both_ledgers_of_one_transfer_before_and_after_it_is_judged_the_same(client, make_case):
    """A's ledger writes only 2026-01-05 for its 100.00 and 2.00 to B; B's ledger has the 100.00 at 15:00.

    Both ledgers end on 2026-01-05, so the 100.00 pair is not folded by date but
    registered for judgment (test_ledger_mirror_pairs.date_case)."""
    cid = date_case(client, make_case, "2026-01-05", "2026-01-05 15:00:00")
    track_all(client, cid)
    point = {"until": "2026-01-05 16:00:00"}
    before = projection(client, cid, **point)["summary"]["time_of_day_unknown"]
    # B's 15:00 entry is counted; A's two date-only entries are not, one of them possibly the same transfer.
    assert (before["cnt"], before["amount_totals"], before["possible_same_count"]) == (2, cny("102.00"), 1)
    assert ("另有时刻未知 2 笔 · ¥102.00（2026-01-05），未计入，其中 1 条可能与已计入记录为同一笔（待认定）"
            in html_title(client, {"until": point["until"], "include_undated": False, "preview": True,
                                   "settled_transactions": {"cnt": 4, "amount_totals": cny("108.00")},
                                   "time_of_day_unknown": {key: before[key] for key in (
                                       "date", "dates", "cnt", "amount_totals", "possible_same_count", "source_ledger_count")}}))
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    # Judged the same, B's counted entry proves the transfer; only A's 2.00 stays unknown.
    after = projection(client, cid, **point)["summary"]["time_of_day_unknown"]
    assert (after["cnt"], after["amount_totals"], after["possible_same_count"]) == (1, cny("2.00"), 0)


CURRENCIES = [["2026-03-04", "SYN-FX-1", "SYN-A", "SYN-B", "10.00", "CNY"],
              ["2026-03-04", "SYN-FX-2", "SYN-A", "SYN-E", "5.50", "USD"],
              ["2026-03-04 09:00:00", "SYN-FX-3", "SYN-A", "SYN-D", "30.00", "CNY"]]


def test_unknown_amounts_stay_apart_by_currency_and_follow_a_path_s_currency(client, make_case):
    cid, _ = tracked(client, make_case, CURRENCIES)
    frame = projection(client, cid, until="2026-03-04 09:00:00")
    assert unknown(frame) == (2, [{"currency": "CNY", "amount": "10.00"}, {"currency": "USD", "amount": "5.50"}])

    def path_unknown(currency):
        response = client.post("/api/canvas/investigation/paths", json={
            "case_id": cid, "include_undated": False, "until": "2026-03-04 09:00:00",
            "start_account": "SYN-A", "end_account": "SYN-E", "currency": currency})
        assert response.status_code == 200, response.text
        return unknown(response.json())
    assert path_unknown("USD") == (1, [{"currency": "USD", "amount": "5.50"}])
    assert path_unknown("CNY") == (1, cny("10.00"))


def source_postings(client, make_case, timed=0):
    """000A's own statement: pays 000B 10.00 at 2037-02-03 09:00:00 and books -5.00 with only the date.

    ``timed`` more refunds of -1.00 from 000B follow, each a source posting with its own time.
    """
    cid = make_case("SYN date-only source posting")
    rows = []
    for number, stamp, value, balance, label in [("SYN-WITNESS1", "2037-02-03 09:00:00", "10.00", "100.00", "转账"),
                                                ("SYN-NEGATIVE1", "2037-02-03", "-5.00", "105.00", "退费"),
                                                *((f"SYN-REFUND-{n}", f"2037-02-03 10:00:{n:02d}", "-1.00", f"{105 + n}.00", "退费")
                                                  for n in range(1, timed + 1))]:
        values = {"交易账号": "000A", "交易方户名": "SYN owner", "交易时间": stamp, "交易金额": value, "交易余额": balance,
                  "收付标志": "出", "交易对手账卡号": "000B", "交易流水号": number, "凭证号": "SYN voucher1",
                  "交易币种": "CNY", "交易是否成功": "成功", "交易类型": label, "摘要说明": "SYN " + label}
        rows.append([values.get(header, "") for header in SOURCE_HEADERS])
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    writer.writerow(SOURCE_HEADERS)
    writer.writerows(rows)
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("source.csv", stream.getvalue().encode("utf-8-sig"))})
    assert view.status_code == 200, view.text
    assert complete(client, cid, view.json())["stage"] == "done"
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return cid


@pytest.mark.usefixtures("former_amount_sign_reading")  # Source observations of negatives (cases before 2026-12-04).
def test_a_date_only_source_posting_is_named_by_the_frame_that_leaves_it_out(client, make_case):
    cid = source_postings(client, make_case)
    for point, (shown, left_out) in [("2037-02-03 09:00:00", (0, 1)), ("2037-02-03 23:59:59.999999", (1, 0))]:
        graph = client.post("/api/graph/view", json={"case_id": cid, "include_undated": False, "until": point})
        assert graph.status_code == 200, graph.text
        assert graph.json()["source_ledger"]["count"] == shown
        summary = projection(client, cid, until=point)["summary"]["time_of_day_unknown"]
        assert (summary["cnt"], summary["source_ledger_count"]) == (0, left_out)
    frame = {"until": "2037-02-03 09:00:00", "include_undated": False, "preview": True,
             "settled_transactions": {"cnt": 1, "amount_totals": cny("10.00")},
             "time_of_day_unknown": {"date": "2037-02-03", "cnt": 0, "amount_totals": [], "source_ledger_count": 1}}
    # Only a narrower view draws source postings (/api/graph/view); the whole-canvas frame draws none at any point.
    assert ("全画布本帧：确定 1 笔 · ¥10.00；另有时刻未知的来源记账 1 条，未计入（可能大于当前可见子图）"
            in html_title(client, {**frame, "narrower_view": True}))
    whole = html_title(client, frame)
    assert "窗口内累计至 2037-02-03 09:00:00</" in whole and "来源记账 1 条" not in whole


@pytest.mark.usefixtures("former_amount_sign_reading")  # Source observations of negatives (cases before 2026-12-04).
def test_a_frame_reads_only_the_source_postings_its_point_leaves_open(client, make_case, monkeypatch):
    from app import source_ledger
    cid = source_postings(client, make_case, timed=6)
    flows = {row["trade_no"]: int(row["id"]) for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]}
    # Precondition: seven source postings on the canvas, one of them with only its date.
    assert len(source_ledger.selected_rows(cid, canvas_id=0)) == 7
    reads = {"canvas": 0, "information": []}
    selected_rows, information = source_ledger.selected_rows, source_ledger.information

    def counted_rows(*args, **kwargs):
        reads["canvas"] += 1
        return selected_rows(*args, **kwargs)

    def counted_information(case_id, ids):
        reads["information"].append(sorted(int(value) for value in ids))
        return information(case_id, ids)
    monkeypatch.setattr(source_ledger, "selected_rows", counted_rows)
    monkeypatch.setattr(source_ledger, "information", counted_information)
    monkeypatch.setattr(playback_frames, "read", lambda client, body: client.post("/api/canvas/investigation/time", json=body))
    # The day's end leaves nothing open: no source posting is read.
    assert projection(client, cid, until="2037-02-03 23:59:59.999999")["summary"]["time_of_day_unknown"]["source_ledger_count"] == 0
    assert reads == {"canvas": 0, "information": []}
    # Inside the day only the midnight record whose time is unproved is read, however many postings the canvas holds.
    assert projection(client, cid, until="2037-02-03 09:00:00")["summary"]["time_of_day_unknown"]["source_ledger_count"] == 1
    assert reads == {"canvas": 0, "information": [[flows["SYN-NEGATIVE1"]]]}


def test_an_exported_day_end_frame_names_the_day(client):
    assert "窗口内累计至 2026-03-04 当日结束" in html_title(client, {"until": DAY_END, "include_undated": False, "preview": True})


def frame_sentences(client, shown):
    """The sentence after the point in the play bar, the PNG/PDF description and the HTML title from the same frame."""
    html = html_title(client, shown["window"])
    return shown["frame"], shown["description"], html


def test_the_controller_and_every_export_state_the_same_first_frame(client, make_case, tmp_path):
    cid, ids = scene(client, make_case)
    shown, answers = played_in_controller(client, cid, tmp_path, start="", end="")
    assert all(answer["status"] == 200 for answer in answers.values())
    assert shown["errors"] == []
    frame, description, html = frame_sentences(client, shown)
    assert "累计至 2026-03-04 09:00:00 · 1/2 · " + SENTENCE + " · 临时预览" in frame, frame
    assert "窗口内累计至 2026-03-04 09:00:00：" + SENTENCE + " · 排除无时间记录" in description, description
    assert "窗口内累计至 2026-03-04 09:00:00：" + SENTENCE + "</" in html
    assert shown["edges"] == [["SYN-A", "SYN-D", cny("30.00")]]
    # Saved as a window, the frame would count the records by their date again.
    assert shown["keep_disabled"] is True
    assert "不能应用此帧" in frame


def test_a_narrower_view_names_its_frame_figures_as_the_whole_canvas(client, make_case, tmp_path):
    cid, _ = scene(client, make_case)
    # The first frame draws A paying D; the view keeps A alone, as a neighborhood can.
    shown, answers = played_in_controller(client, cid, tmp_path, start="", end="", scope_accounts=["SYN-A"])
    # The narrower view was asked for on its own, and its frame equals that moment read from the database.
    frames = [json.loads(body) for path, body in (key.split("\n", 1) for key in answers) if path.endswith("/frame")]
    [narrower] = [body for body in frames if body.get("scope") == "visible"]
    assert (narrower["visible_accounts"], narrower["until"]) == (["SYN-A"], "2026-03-04 09:00:00")
    assert playback_frames.view(client, narrower).status_code == 200
    assert shown["errors"] == []
    sentence = "全画布本帧：" + SENTENCE + "（可能大于当前可见子图）"
    frame, description, html = frame_sentences(client, shown)
    assert sentence in frame, frame
    assert "窗口内累计至 2026-03-04 09:00:00，" + sentence + " · 排除无时间记录" in description, description
    assert "窗口内累计至 2026-03-04 09:00:00，" + sentence + "</" in html


def test_two_currencies_read_the_same_in_the_play_bar_and_the_exports(client, make_case, tmp_path):
    cid, _ = tracked(client, make_case, CURRENCIES)
    shown, _ = played_in_controller(client, cid, tmp_path, start="", end="")
    assert shown["errors"] == []
    # The first point is 09:00; both date-only records are unknown in it, each in its currency.
    sentence = "确定 1 笔 · ¥30.00；另有时刻未知 2 笔 · ¥10.00 / USD 5.50（2026-03-04），未计入"
    frame, description, html = frame_sentences(client, shown)
    assert "累计至 2026-03-04 09:00:00 · 1/2 · " + sentence in frame, frame
    assert "窗口内累计至 2026-03-04 09:00:00：" + sentence in description
    assert "窗口内累计至 2026-03-04 09:00:00：" + sentence + "</" in html
