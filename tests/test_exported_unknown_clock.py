"""A payment whose time of day is unknown leaves the program with its day alone, in every file; a proved midnight stays.

Which midnight is proved is time_precision.of's ruling: only one whose original writes an offset."""
import json
import re

import pytest

from app import principal_routes, transaction_time
from app.services import imports
from test_export_integrity import imported, records, track, workbook
from test_row_direction_answer import line, opened, table  # noqa: F401

HEADERS = ["交易时间", "本方账号", "对方账号", "收支标志", "金额", "余额"]
OWN, PEER, THIRD = "SYN-OWN-1", "SYN-PEER-2", "SYN-PEER-3"
MIDNIGHT = re.compile(r"(?<![\d:+])00:00(?::00)?(?![\d:])")
TIMED = "2024-03-06 10:20:30"


def ledger(*stamps):
    rows, balance = [], 1000
    for number, stamp in enumerate(stamps):
        balance -= 10
        rows.append([stamp, OWN, (PEER, THIRD)[number % 2], "支出", "10.00", f"{balance}.00"])
    return rows


def brief(client, cid, source):
    base = f"/api/v1/cases/{cid}/imports/{source}/report"
    member = client.get(f"/api/v1/cases/{cid}/sources/{source}/report").json()["members"][0]["member_path"]
    view = client.get(base, params={"member_path": member}).json()
    page = client.get(base + "/document", params={"member_path": member, "expected_revision": view["analysis_revision"]})
    assert page.status_code == 200, page.text
    return view, page.text


def analysis(client, cid):
    page = client.post("/api/analysis/report", json={"case_id": cid, "params": {
        "algorithms": ["paths", "cycles", "fast_flows", "outliers"], "path_src": OWN, "path_dst": PEER, "path_order": "time"}})
    assert page.status_code == 200, page.text
    return page.text


def graph(client, cid):
    drawn = client.get("/api/graph", params={"case_id": cid}).json()
    page = client.post("/api/export/graph.html", json={
        "case_id": cid, "nodes": drawn["nodes"], "edges": drawn["edges"], "case_name": "Synthetic"})
    assert page.status_code == 200, page.text
    return drawn, json.loads(re.search(r"^var DATA = (.*);$", page.text, re.M)[1])


def test_every_file_states_the_day_alone(client, make_case):
    written = "2024-03-05"
    cid = make_case("Synthetic unknown clock")
    source = imported(client, cid, HEADERS, ledger(written, TIMED, "2024-03-07", TIMED.replace("06", "08")))["source_id"]
    track(client, cid)
    days = {"2024-03-05", "2024-03-07"}
    stamps = [*sorted([*days, TIMED, TIMED.replace("06", "08")])]

    book = workbook(client, cid)
    for name in ("追踪流水", "原始账簿观察"):
        listed = [row["交易时间"] for row in records(book[name])]
        assert listed == stamps == sorted(listed), name  # in time order, and as text Excel sorts them the same way
    pending = {row["账号"]: (row["首次交易"], row["末次交易"]) for row in records(book["待调取账号"])}
    assert pending == {PEER: ("2024-03-05", "2024-03-07"), THIRD: (TIMED, TIMED.replace("06", "08"))}
    assert not [cell.value for sheet in book for row in sheet for cell in row if MIDNIGHT.search(str(cell.value or ""))]

    report = client.get(f"/api/v1/cases/{cid}/sources/{source}/report").json()
    first = next(item for item in report["items"] if item["flow_id"] and written in json.dumps(item["details"]))["details"]
    assert json.loads(first["source_ledger_evidence"])["row"]["trade_time"] == "2024-03-05"
    # The original's own cell is quoted as it writes it.
    assert json.loads(first["source_time_evidence"])["values"][0]["raw"] == written
    assert not MIDNIGHT.search(re.sub(r'\\"(?:raw|wall_clock)\\":\\"[^"]*\\"', "", json.dumps(report["items"], ensure_ascii=False)))

    view, page = brief(client, cid, source)
    assert not MIDNIGHT.search(page.split('<script type="application/json"')[0])
    assert "<td>2024年3月5日</td>" in page and "<td>2024-03-05</td><td>2024-03-07</td>" in page and TIMED in page
    kept = json.loads(re.search(r'id="funds-report-data">(.*?)</script>', page)[1])["report"]
    assert kept["periods"][0]["first_time"] == "2024-03-05"
    assert kept["timeline"] == view["timeline"]  # calendar limits, no payment's time

    page = analysis(client, cid)
    assert not MIDNIGHT.search(page) and "（2024-03-05）" in page and "（2024-03-07）" in page

    drawn, data = graph(client, cid)
    assert {edge["tmin"] for edge in drawn["edges"]} == {"2024-03-05 00:00:00", TIMED}
    assert {(edge["tmin"], edge["tmax"]) for edge in data["edges"]} == {("2024-03-05", "2024-03-07"),
                                                                       (TIMED, TIMED.replace("06", "08"))}


def test_a_column_of_midnights_states_its_days_alone(client, make_case):
    cid = make_case("Synthetic column of midnights")
    imported(client, cid, HEADERS, ledger("2024-03-05 00:00:00", "2024-03-06 00:00:00", "2024-03-07 00:00:00"))
    track(client, cid)
    book = workbook(client, cid)
    for name in ("追踪流水", "原始账簿观察"):
        assert [row["交易时间"] for row in records(book[name])] == ["2024-03-05", "2024-03-06", "2024-03-07"]
    assert not MIDNIGHT.search(analysis(client, cid))
    drawn, data = graph(client, cid)
    assert not any(edge.get("written_midnights") for edge in drawn["edges"]) and not MIDNIGHT.search(json.dumps(data["edges"]))


def test_a_midnight_written_beside_other_clocks_stands_in_every_file(client, make_case):
    cid = make_case("Synthetic written midnight")
    midnight = "2024-03-05 00:00:00"
    imported(client, cid, HEADERS, ledger(midnight, TIMED, "2024-03-07", TIMED.replace("06", "08")))
    track(client, cid)
    book = workbook(client, cid)
    for name in ("追踪流水", "原始账簿观察"):
        assert [row["交易时间"] for row in records(book[name])] == [midnight, TIMED, "2024-03-07", TIMED.replace("06", "08")], name
    page = analysis(client, cid)
    assert midnight in page and "（2024-03-07）" in page and "2024-03-07 00:00" not in page
    drawn, data = graph(client, cid)
    assert {edge["target"]: edge.get("written_midnights") for edge in drawn["edges"]} == {PEER: ["2024-03-05"], THIRD: None}
    assert {(edge["tmin"], edge["tmax"]) for edge in data["edges"]} == {(midnight, "2024-03-07"), (TIMED, TIMED.replace("06", "08"))}


def test_a_midnight_written_with_its_offset_stays(client, make_case):
    cid = make_case("Synthetic proved midnight")
    proved = "2024-03-05T00:00:00+08:00"
    source = imported(client, cid, HEADERS, ledger(proved, "2024-03-06T08:00:00+08:00"))["source_id"]
    track(client, cid)
    book = workbook(client, cid)
    for name in ("追踪流水", "原始账簿观察"):
        rows = records(book[name])
        assert [row["交易时间"] for row in rows] == [proved, "2024-03-06T08:00:00+08:00"]
        assert rows[0]["来源壁钟"] == "2024-03-05 00:00:00" and rows[1]["UTC瞬间"] == "2024-03-06T00:00:00Z"
    assert {row["账号"]: row["首次交易"] for row in records(book["待调取账号"])} == {
        PEER: "2024-03-04 16:00:00Z", THIRD: "2024-03-06 00:00:00Z"}
    report = client.get(f"/api/v1/cases/{cid}/sources/{source}/report").json()
    kept = json.loads(next(item for item in report["items"] if item["flow_id"])["details"]["source_ledger_evidence"])["row"]
    assert (kept["trade_time"], kept["trade_time_original"]) == ("2024-03-05 00:00:00", proved)
    assert "2024-03-06 00:00:00Z" in brief(client, cid, source)[1]
    assert {edge["tmin"] for edge in graph(client, cid)[1]["edges"]} == {"2024-03-04 16:00:00Z", "2024-03-06 00:00:00Z"}


def test_a_proved_midnight_stays_beside_an_unknown_time_of_the_same_day(client, make_case):
    cid = make_case("Synthetic two midnights")
    day, proved, instant = "2024-03-05", "2024-03-05T00:00:00+00:00", "2024-03-05 00:00:00Z"
    source = imported(client, cid, HEADERS, ledger(day, proved))["source_id"]
    track(client, cid)

    book = workbook(client, cid)
    for name in ("追踪流水", "原始账簿观察"):
        assert {row["收款账号"]: row["交易时间"] for row in records(book[name])} == {PEER: day, THIRD: proved}, name
    assert {row["账号"]: row["首次交易"] for row in records(book["待调取账号"])} == {PEER: day, THIRD: instant}

    items = client.get(f"/api/v1/cases/{cid}/sources/{source}/report").json()["items"]
    kept = [json.loads(item["details"]["source_ledger_evidence"])["row"] for item in items if item["flow_id"]]
    assert sorted((row["trade_time"], row["trade_time_original"]) for row in kept) == [(day, None), ("2024-03-05 00:00:00", proved)]

    page = brief(client, cid, source)[1]
    assert f"<td>{day}</td>" in page and instant in page
    page = analysis(client, cid)  # its path goes to the payment without a clock
    assert f"（{day}）" in page and f"（{day} 00:00" not in page
    page = client.post("/api/analysis/report", json={"case_id": cid, "params": {
        "algorithms": ["paths"], "path_src": OWN, "path_dst": THIRD, "path_order": "time"}}).text
    assert re.search(r"（2024-03-05[T ]00:00:00Z）", page)
    assert {edge["target"]: edge["tmin"] for edge in graph(client, cid)[1]["edges"]} == {PEER: day, THIRD: instant}


@pytest.mark.parametrize("written, stated", [
    ("2026-03-02 00:00:00", "2026-03-02 00:00:00"), ("2026/03/02 00:00:00", "2026/03/02 00:00:00"), ("2026-03-02", "2026-03-02"),
    ("20260302000000", "20260302000000"), ("2026年3月2日10:00:00", "2026年3月2日10:00:00"),
    ("2026年3月2日00:00:00", "2026年3月2日00:00:00"), ("2026/03/02 10:00:00", "2026/03/02 10:00:00"),
    ("2026-03-02T00:00:00+08:00", "2026-03-02T00:00:00")])
def test_a_row_that_waits_for_its_direction_is_listed_the_same_way(client, database, opened, written, stated):
    case = opened(table(line(2, "", "50.00").replace("2026-03-02 10:00:00", written)))
    flows = [row["id"] for row in database.q_raw("select id from effective_flows where case_id=?", [case])]
    assert client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": flows}).status_code == 200
    [row] = records(workbook(client, case)["收付待定"])
    assert row["交易时间"].replace("T", " ") == stated.replace("T", " ")
    [listed] = client.get(f"/api/v1/cases/{case}/row-directions").json()["items"]
    assert "written_time" not in listed and (listed["trade_time"] == written or "+08:00" in written)  # the screen has its own words


def test_a_row_that_waits_in_a_table_of_midnights_is_listed_by_its_day(client, database, opened):
    case = opened(table(line(2, "", "50.00")).replace(b" 10:00:00", b" 00:00:00"))
    flows = [row["id"] for row in database.q_raw("select id from effective_flows where case_id=?", [case])]
    assert client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": flows}).status_code == 200
    [row] = records(workbook(client, case)["收付待定"])
    assert row["交易时间"] == "2026-03-02"


def test_the_source_share_file_and_a_marked_posting():
    midnight = "2024-03-05 00:00:00"
    page = principal_routes.export_snapshot({"status": "unknown", "revision": "r", "targets": [], "opening_record": {
        "trade_time": midnight, "trade_time_utc": None}, "start": midnight}).body.decode()
    assert "trade_time&quot;:&quot;2024-03-05&quot;" in page and f"start&quot;:&quot;{midnight}&quot;" in page
    posting = json.dumps({"time": midnight, "midnight": False}), json.dumps({"time": midnight, "midnight": True})
    shown = imports._written_record({"details": {"proved": posting[0], "unknown": posting[1], "cell": "{00:00}"}})["details"]
    assert (json.loads(shown["proved"])["time"], json.loads(shown["unknown"])["time"], shown["cell"]) == (midnight, "2024-03-05", "{00:00}")


def test_the_time_of_an_original_cell_the_program_cannot_read():
    assert transaction_time.written_cell("05/03/2024 00:00:00", None) == "05/03/2024"
    assert transaction_time.written_cell("05.03.2024 00.00.00", None) == "05.03.2024"
    for timed in ("05/03/2024 10:00", "05.03.2024 10.00.00", "05.03.2024 00.00.01"):
        assert transaction_time.written_cell(timed, None) == timed


@pytest.mark.parametrize("value, utc, shown", [
    ("2024-03-05 00:00:00", None, "2024-03-05"), ("2024-03-05T00:00:00", None, "2024-03-05"),
    ("2024-03-05 00:00:00.000000", None, "2024-03-05"), ("2024-03-05 00:00", None, "2024-03-05"),
    ("2024-03-05 00:00:00", "2024-03-04 16:00:00", "2024-03-05 00:00:00"),
    ("2024-03-05 00:00:00Z", None, "2024-03-05 00:00:00Z"), ("2024-03-05T00:00:00+08:00", None, "2024-03-05T00:00:00+08:00"),
    ("2024-03-05 00:00:00.000001", None, "2024-03-05 00:00:00.000001"), ("2024-03-05 00:00:01", None, "2024-03-05 00:00:01"),
    ("2024-03-05", None, "2024-03-05"), (None, None, None)])
def test_which_time_a_file_states(value, utc, shown):
    assert transaction_time.written(value, utc) == shown


def test_bounds_a_user_chose_are_no_payment_times():
    chosen = {"start": "2024-03-05 00:00:00", "end": "2024-03-06 00:00:00", "steps": [{"time": "2024-03-05 00:00:00"}]}
    assert transaction_time.written_times(chosen) == {**chosen, "steps": [{"time": "2024-03-05"}]}
