"""Ordinary time spellings are read as written, through the public import flow.

Maintainer list F10 (2026-12-04): +0800 without a colon, 20240105 09:05:03,
2024年01月05日 09时05分03秒, 09.05.03, a clock Excel wrote as 90503 beside a
separate date column, and fractions of seven to nine digits (.NET ticks,
nanoseconds; kept to the existing microsecond precision, the original cell
retained) have one meaning. A
day/month order is read only when its own column proves it: one value whose
first part exceeds 12 proves day/month, one whose second part does proves
month/day. A column with no such value stays pending with its position and
reason. The midnight rule is unchanged: an unqualified 00:00:00 may be a
date; an explicit offset is an instant.
"""
import io
import json
import time

import pytest
from openpyxl import Workbook

from app import db, feedback_import, table_import, time_precision
from test_feedback_import_api import archive, complete, preview as package_preview, transaction


def _case(client, name):
    response = client.post("/api/v1/cases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _preview(client, cid, blob, name="times.csv"):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": (name, blob.encode() if isinstance(blob, str) else blob)})
    assert response.status_code == 200, response.text
    return response.json()


def _commit(client, cid, view):
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.05)
    return job


def _records(client, cid, job):
    base = f"/api/v1/cases/{cid}/imports/{job['import_id']}"
    [document] = job["result"]["table_summary"]["documents"]
    items = client.get(base + "/records", params={"member_path": document["member_path"], "include_preview": False,
                                                  "page_size": 100}).json()["items"]
    return {item["source_row"]: item for item in items}


def _flows(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    return {item["trade_no"]: item for item in items}


def _locator(record):
    """The stored time evidence of a record, as the precision reader selects it."""
    return {"time_evidence": record["details"].get("source_time_evidence"),
            "time_evidence_limited": record["details"].get("source_time_evidence_limited")}


def _workbook(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


HEAD = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额"]
# (cell as written, wall clock booked)
WALL_SPELLINGS = [
    ("20240105 09:05:03", "2024-01-05 09:05:03"),
    ("2024年01月05日 09时05分03秒", "2024-01-05 09:05:03"),
    ("2024年1月5日9时5分3秒", "2024-01-05 09:05:03"),
    ("2024-01-05 09.05.03", "2024-01-05 09:05:03"),
    ("2024/01/05 09.05.03", "2024-01-05 09:05:03"),
    ("2024-01-05 09:05:03.123456789", "2024-01-05 09:05:03.123456"),
    ("2024-01-05 09:05:03.1234567", "2024-01-05 09:05:03.123456"),
    ("2024-01-05 09:05:03.12345678", "2024-01-05 09:05:03.123456"),
]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_each_ordinary_time_spelling_is_accepted_at_its_wall_clock(client, suffix):
    cid = _case(client, f"Synthetic time spellings {suffix}")
    rows = [HEAD, *([f"SYN-{n}", cell, "SYN-A", "SYN-B", "1.00"] for n, (cell, _) in enumerate(WALL_SPELLINGS))]
    blob = "\n".join(",".join(row) for row in rows) + "\n" if suffix == ".csv" else _workbook(rows)
    view = _preview(client, cid, blob, "times" + suffix)
    assert view["stats"]["reason_counts"] == {"transaction_valid": len(WALL_SPELLINGS)}, view["stats"]
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    flows = _flows(client, cid)
    assert {f"SYN-{n}": wall for n, (_, wall) in enumerate(WALL_SPELLINGS)} == {
        trade_no: flow["trade_time"] for trade_no, flow in flows.items()}
    # The nanosecond cell is kept as written in the record's time evidence.
    evidence = json.loads(_records(client, cid, job)[7]["details"]["source_time_evidence"])
    assert [value["raw"] for value in evidence["values"]] == ["2024-01-05 09:05:03.123456789"]


def test_an_offset_without_a_colon_or_minutes_reads_as_the_same_instant_as_with_one(client):
    cid = _case(client, "Synthetic compact offset")
    text = ("交易流水号,交易时间,付款账号,收款账号,交易金额\n"
            "SYN-1,2024-01-05T09:05:03+0800,SYN-A,SYN-B,1.00\n"
            "SYN-2,2024-01-05T09:05:03+08:00,SYN-C,SYN-D,2.00\n"
            "SYN-3,2024-01-05 09:05:03-0530,SYN-E,SYN-F,3.00\n"
            "SYN-4,2024-01-05 09:05:03+08,SYN-G,SYN-H,4.00\n")
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 4}, view["stats"]
    assert _commit(client, cid, view)["stage"] == "done"
    flows = _flows(client, cid)
    assert [(flows[key]["trade_time_utc"], flows[key]["trade_time_offset"], flows[key]["trade_time_original"])
            for key in ("SYN-1", "SYN-2", "SYN-3", "SYN-4")] == [
        ("2024-01-05T01:05:03Z", "+08:00", "2024-01-05T09:05:03+0800"),
        ("2024-01-05T01:05:03Z", "+08:00", "2024-01-05T09:05:03+08:00"),
        ("2024-01-05T14:35:03Z", "-05:30", "2024-01-05 09:05:03-0530"),
        ("2024-01-05T01:05:03Z", "+08:00", "2024-01-05 09:05:03+08")]


@pytest.mark.parametrize("day,clock,wall", [("20240105", "90503", "2024-01-05 09:05:03"),
                                            ("2024-01-05", "90503", "2024-01-05 09:05:03"),
                                            ("2024-01-05", "09.05.03", "2024-01-05 09:05:03"),
                                            ("2024-01-05", "09:05:03.123456789", "2024-01-05 09:05:03.123456"),
                                            ("2024-01-05", "09:05:03.1234567", "2024-01-05 09:05:03.123456")])
def test_a_clock_column_beside_a_date_column_reads_its_spellings(client, day, clock, wall):
    cid = _case(client, f"Synthetic split clock {clock}")
    view = _preview(client, cid, f"交易流水号,交易日期,交易时间,付款账号,收款账号,交易金额\nSYN-1,{day},{clock},SYN-A,SYN-B,1.00\n")
    assert view["stats"]["reason_counts"] == {"transaction_valid": 1}, view["stats"]
    assert _commit(client, cid, view)["stage"] == "done"
    assert _flows(client, cid)["SYN-1"]["trade_time"] == wall


def test_a_workbook_number_clock_beside_a_date_column_reads_as_hmmss(client):
    cid = _case(client, "Synthetic workbook number clock")
    blob = _workbook([["交易流水号", "交易日期", "交易时间", "付款账号", "收款账号", "交易金额"],
                      ["SYN-1", "20240105", 90503, "SYN-A", "SYN-B", "1.00"]])
    view = _preview(client, cid, blob, "clock.xlsx")
    assert view["stats"]["reason_counts"] == {"transaction_valid": 1}, view["stats"]
    assert _commit(client, cid, view)["stage"] == "done"
    assert _flows(client, cid)["SYN-1"]["trade_time"] == "2024-01-05 09:05:03"


@pytest.mark.parametrize("cell", ["2024-01-05 09:05:03.1234567891", "2024-01-05 25:05:03.1234567", "2024-01-05 9.5.3",
                                  "2024-01-05 25.05.03", "20240105 256080", "2024年01月05日 25时05分03秒",
                                  "2024年1月5日25:05:03", "2024-01-05 25时05分"])
def test_a_day_that_reads_counts_where_its_clock_does_not(client, cell):
    """Ruling of 2026-12-24: the row counts on its day, and its clock is not guessed at."""
    cid = _case(client, f"Synthetic unreadable clock {cell}")
    view = _preview(client, cid, f"交易流水号,交易时间,付款账号,收款账号,交易金额\nSYN-1,{cell},SYN-A,SYN-B,1.00\n")
    assert view["stats"]["reason_counts"] == {"transaction_valid": 1}, view["stats"]
    job = _commit(client, cid, view)
    assert job["stage"] == "done"
    flow = _flows(client, cid)["SYN-1"]
    assert (flow["trade_time"], flow["amount"]) == ("2024-01-05 00:00:00", "1.00")
    # The cell stays as written, so nobody takes midnight for its clock.
    assert cell in _records(client, cid, job)[2]["details"]["source_time_evidence"]


@pytest.mark.parametrize("cell", ["09.05.03", "90503", "05/01/24", "2024-13-05 09:05:03", "20241305 09:05:03",
                                  "2024年13月05日 09时05分03秒", "2024-1-112时05分", "2024/1/125时05分", "2024-10-112时05分",
                                  "2024-1-112:05:03", "2024/1/112:05", "2024年1月112:05:03", "2024年1-112:05", "2024-1-11.05.03",
                                  "2024年1月5日20240106", "2024年1月5日2024.1.6", "2024-01-05 20240106", "20240105.20240106",
                                  "2024-01-05 10:002024.01.06", "2024-01-05 12:1234567890123"])
def test_a_time_with_another_or_no_meaning_stays_pending(client, cell):
    cid = _case(client, f"Synthetic unreadable time {cell}")
    view = _preview(client, cid, f"交易流水号,交易时间,付款账号,收款账号,交易金额\nSYN-1,{cell},SYN-A,SYN-B,1.00\n")
    assert view["stats"]["accepted"] == 0
    assert view["stats"]["reason_counts"] == {"invalid_time": 1}, view["stats"]


@pytest.mark.parametrize("cell, wall", [
    ("2024年1月1日12:05:03", "2024-01-01 12:05:03"), ("2024年1月11日2:05:03", "2024-01-11 02:05:03"),
    ("2024-01-059:05:03", "2024-01-05 09:05:03"), ("2024-1-176:08:55", "2024-01-17 06:08:55"),
    ("2024-01-05 09时05分03秒", "2024-01-05 09:05:03"), ("20240105 9时05分", "2024-01-05 09:05:00"),
    ("2024年1月5日9点05分", "2024-01-05 09:05:00"),
    # A dot before a clock with colons parts in one way: the day is sure, the clock is not guessed.
    ("2024-01-11.09:05:03", "2024-01-11 00:00:00"), ("2024-11-28.15:38:15", "2024-11-28 00:00:00")])
def test_a_clock_right_behind_the_day_never_lends_it_a_figure(client, cell, wall):
    """2024年1月1日12:05:03 was read as the 11th at 02:05:03, without a word."""
    from app import importer
    cid = _case(client, f"Synthetic joined clock {cell}")
    view = _preview(client, cid, f"交易流水号,交易时间,付款账号,收款账号,交易金额\nSYN-1,{cell},SYN-A,SYN-B,1.00\n")
    assert view["stats"]["reason_counts"] == {"transaction_valid": 1}, view["stats"]
    assert _commit(client, cid, view)["stage"] == "done"
    assert _flows(client, cid)["SYN-1"]["trade_time"] == wall
    if ":" in cell and "." not in cell:  # the older importer reads no dotted day-and-clock at all
        assert str(importer.parse_time(cell)) == wall


def test_a_five_digit_clock_without_a_date_column_stays_pending(client):
    cid = _case(client, "Synthetic five digit clock alone")
    view = _preview(client, cid, "交易流水号,交易日期,交易时间,付款账号,收款账号,交易金额\nSYN-1,,90503,SYN-A,SYN-B,1.00\n")
    assert view["stats"]["accepted"] == 0


DAY_MONTH = "交易流水号,交易日期,付款账号,收款账号,交易金额\n"


def test_one_value_over_twelve_proves_the_whole_column_day_month(client):
    cid = _case(client, "Synthetic day month column")
    text = DAY_MONTH + "SYN-1,05/01/2024,SYN-A,SYN-B,1.00\nSYN-2,13/01/2024,SYN-A,SYN-B,2.00\nSYN-3,02.03.2024,SYN-A,SYN-B,3.00\n"
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 3}, view["stats"]
    job = _commit(client, cid, view)
    flows = _flows(client, cid)
    assert [flows[key]["trade_time"] for key in ("SYN-1", "SYN-2", "SYN-3")] == [
        "2024-01-05 00:00:00", "2024-01-13 00:00:00", "2024-03-02 00:00:00"]
    # A written date is a date for the midnight rule, as before.
    records = _records(client, cid, job)
    assert {time_precision.of(flows[f"SYN-{row - 1}"]["trade_time"], _locator(records[row]))[0]
            for row in (2, 3, 4)} == {"date"}


def test_one_value_over_twelve_in_the_second_part_proves_month_day(client):
    cid = _case(client, "Synthetic month day column")
    text = DAY_MONTH + "SYN-1,01/13/2024 09:05:03,SYN-A,SYN-B,1.00\nSYN-2,01/05/2024 10:00:00,SYN-A,SYN-B,2.00\n"
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 2}, view["stats"]
    _commit(client, cid, view)
    flows = _flows(client, cid)
    assert [flows[key]["trade_time"] for key in ("SYN-1", "SYN-2")] == ["2024-01-13 09:05:03", "2024-01-05 10:00:00"]


@pytest.mark.parametrize("cells", [("05/01/2024", "03/02/2024"), ("13/01/2024", "01/13/2024")])
def test_a_column_that_does_not_prove_its_order_keeps_every_row_pending(client, cells):
    # All values at most 12 in both parts, or both orders proved by different rows.
    cid = _case(client, "Synthetic undecided day month")
    text = DAY_MONTH + "".join(f"SYN-{n},{cell},SYN-A,SYN-B,1.00\n" for n, cell in enumerate(cells))
    view = _preview(client, cid, text)
    assert view["stats"]["accepted"] == 0
    assert view["stats"]["reason_counts"] == {"invalid_time": 2}
    job = _commit(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 0
    reasons = {row: record["details"]["reason"] for row, record in _records(client, cid, job).items()}
    assert reasons == {2: "原表第 2 列日期的日、月顺序不能由整列确定，待决。",
                       3: "原表第 2 列日期的日、月顺序不能由整列确定，待决。"}


def test_each_table_region_of_a_sheet_proves_its_own_order(client):
    # Three header blocks of one sheet with different header text, as from
    # three exports: d/m, m/d, unproved.
    cid = _case(client, "Synthetic day month per region")
    text = (DAY_MONTH + "SYN-1,05/01/2024,SYN-A,SYN-B,1.00\nSYN-2,13/01/2024,SYN-A,SYN-B,2.00\n"
            + "流水号,交易日期,付款账号,收款账号,交易金额\n"
            + "SYN-3,01/05/2024,SYN-A,SYN-B,3.00\nSYN-4,01/13/2024,SYN-A,SYN-B,4.00\n"
            + "交易流水号,交易日期,付款账号,收款账号,金额\n" + "SYN-5,03/04/2024,SYN-A,SYN-B,5.00\n")
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 4, "repeated_header": 2, "invalid_time": 1}, view["stats"]
    job = _commit(client, cid, view)
    flows = _flows(client, cid)
    assert {key: flows[key]["trade_time"] for key in flows} == {
        "SYN-1": "2024-01-05 00:00:00", "SYN-2": "2024-01-13 00:00:00",
        "SYN-3": "2024-01-05 00:00:00", "SYN-4": "2024-01-13 00:00:00"}
    record = _records(client, cid, job)[8]
    assert (record["reason_code"], record["details"]["reason"]) == (
        "invalid_time", "原表第 2 列日期的日、月顺序不能由整列确定，待决。")


def test_a_reprinted_identical_header_shares_the_proof_of_its_column(client):
    # A page header printed again mid-table: the proving date of the later
    # block decides the earlier block too.
    cid = _case(client, "Synthetic reprinted header")
    text = (DAY_MONTH + "SYN-1,05/01/2024,SYN-A,SYN-B,1.00\nSYN-2,03/02/2024,SYN-A,SYN-B,2.00\n"
            + DAY_MONTH + "SYN-3,13/01/2024,SYN-A,SYN-B,3.00\n")
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 3, "repeated_header": 1}, view["stats"]
    _commit(client, cid, view)
    flows = _flows(client, cid)
    assert {key: flows[key]["trade_time"] for key in flows} == {
        "SYN-1": "2024-01-05 00:00:00", "SYN-2": "2024-02-03 00:00:00", "SYN-3": "2024-01-13 00:00:00"}


def test_a_proof_in_another_column_does_not_decide_this_one(client):
    cid = _case(client, "Synthetic day month per column")
    text = ("交易流水号,交易日期,记账日期,付款账号,收款账号,交易金额\n"
            "SYN-1,05/01/2024,13/01/2024,SYN-A,SYN-B,1.00\n")
    view = _preview(client, cid, text)
    assert view["stats"]["accepted"] == 0


def test_spelled_midnights_feed_the_same_precision_reading(client):
    cid = _case(client, "Synthetic spelled midnights")
    text = ("交易流水号,交易时间,付款账号,收款账号,交易金额\n"
            "SYN-1,2024年01月05日 00时00分00秒,SYN-A,SYN-B,1.00\n"
            "SYN-2,2024-01-05T00:00:00+0800,SYN-A,SYN-B,2.00\n"
            "SYN-3,20240105 00:00:00,SYN-A,SYN-B,3.00\n")
    view = _preview(client, cid, text)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 3}, view["stats"]
    job = _commit(client, cid, view)
    flows, records = _flows(client, cid), _records(client, cid, job)
    precision = [time_precision.of(flows[f"SYN-{row - 1}"]["trade_time_wall"] or flows[f"SYN-{row - 1}"]["trade_time"],
                                   _locator(records[row]))[0] for row in (2, 3, 4)]
    # An unqualified written midnight may be a date; an explicit offset is an instant.
    assert precision == ["date_or_midnight", "time", "date_or_midnight"]


def test_a_ready_saved_before_the_time_spellings_asks_for_a_new_preview(client):
    cid = _case(client, "Synthetic former time ready")
    text = "交易流水号,交易时间,付款账号,收款账号,交易金额\nSYN-1,2024年01月05日 09时05分03秒,SYN-A,SYN-B,1.00\n"
    view = _preview(client, cid, text)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request["_readings"]["cell_reading"] == table_import.CELL_READING_VERSION
    request["_readings"]["cell_reading"] = 2  # saved when amounts and currencies were read
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job
    assert _flows(client, cid) == {}


def test_the_native_feedback_package_reads_the_time_spellings(client):
    cid = _case(client, "Synthetic native package times")
    rows = [transaction(**{"交易流水号": f"SYN-T{n}", "交易时间": cell}) for n, (cell, _) in enumerate(WALL_SPELLINGS)]
    view = package_preview(client, cid, archive(rows))
    assert view["stats"]["reason_counts"]["transaction_valid"] == len(WALL_SPELLINGS), view["stats"]


LEGACY_TIMES = [("20240105 09:05:03", "2024-01-05 09:05:03"),
                ("2024年01月05日 09时05分03秒", "2024-01-05 09:05:03"),
                ("2024-01-05 09.05.03", "2024-01-05 09:05:03"),
                ("2024-01-05 09:05:03.123456789", "2024-01-05 09:05:03.123456"),
                ("2024-01-05 09:05:03.1234567", "2024-01-05 09:05:03.123456")]


def test_the_frozen_legacy_feedback_profiles_keep_their_time_reading():
    rows = [transaction(**{"交易时间": cell}) for cell, _ in LEGACY_TIMES]
    for version in sorted(feedback_import.SUPPORTED_PROFILES - feedback_import.SPELLING_PROFILES):
        plan = feedback_import.parse(io.BytesIO(archive(rows, account=False)), profile=version)
        assert plan["rows"] == [], version


@pytest.mark.usefixtures("legacy_feedback_reader")
def test_the_legacy_feedback_package_reads_the_time_spellings(client):
    cid = _case(client, "Synthetic legacy package times")
    rows = [transaction(**{"交易流水号": f"SYN-L{n}", "交易时间": cell}) for n, (cell, _) in enumerate(LEGACY_TIMES)]
    rows.append(transaction(**{"交易流水号": "SYN-LX1", "交易时间": "2024-01-05 09:05:03+0800"}))
    view = package_preview(client, cid, archive(rows))
    assert view["feedback"]["reason_counts"]["transaction_valid"] == len(LEGACY_TIMES)
    assert view["feedback"]["reason_counts"]["invalid_time"] == 1
    assert complete(client, cid, view)["stage"] == "done"
    assert sorted(flow["trade_time"] for flow in _flows(client, cid).values()) == sorted(wall for _, wall in LEGACY_TIMES)


@pytest.mark.parametrize("stamp,wall,resolution", [
    ("2037-02-01 11:12:13", "2037-02-01 11:12:13", "second"),
    ("20370201111213", "2037-02-01 11:12:13", "second"),
    ("20370201 111213", "2037-02-01 11:12:13", "second"),
    ("2037-02-01 11:12:00", "2037-02-01 11:12:00", "second"),
    ("20370201111200", "2037-02-01 11:12:00", "second"),
    ("2037-02-01 11:12", "2037-02-01 11:12:00", "minute"),
    ("20370201000000", "2037-02-01 00:00:00", "day"),
    ("20370201", "2037-02-01 00:00:00", "day"),
])
def test_reciprocal_cards_use_the_seconds_written_on_both_originals(client, stamp, wall, resolution):
    from test_folder_evidence import table
    from test_mirror_second_review import flows, state

    # Unique reciprocal cards, same serial, both successful, no independent voucher.
    # A minute, an unqualified midnight or a date cannot prove a shared second.
    cid = _case(client, "Synthetic reciprocal clocks")
    raw = table("transaction", [
        transaction(交易账号=own, 交易卡号=card, 交易对手账卡号=other, 收付标志=side, 交易时间=stamp,
                    交易金额="18.73", 交易余额=balance, 交易流水号="SYN-REF-729", 交易是否成功="成功", 备注="20370201111213")
        for own, card, other, side, balance in [
            ("000007101", "000009111", "000009112", "出", "60.01"),
            ("000007102", "000009112", "000009111", "入", "35.80")]])
    view = _preview(client, cid, raw)
    base = f"/api/v1/cases/{cid}"
    source = view["import_id"]
    ready = view.get("ready_evidence") or view["layout_review"]
    clock = client.post(f"{base}/imports/{source}/ready-evidence/recorded-clock", json={
        "revision": ready["revision"], "member_path": "table.csv", "source_row": 2}).raise_for_status().json()
    assert clock["resolution"] == resolution
    assert [(w["column"], w["raw"]) for w in clock["witnesses"]] == [(3, stamp)]
    job = _commit(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert client.get(f"{base}/sources/{source}/file").raise_for_status().content == raw
    records = _records(client, cid, job)
    for number in (2, 3):
        [entry] = json.loads(records[number]["details"]["source_time_evidence"])["values"]
        assert (entry["role"], entry["column_index"], entry["raw"]) == ("transaction", 3, stamp)
    assert [row["trade_time"] for row in flows(client, cid)] == [wall, wall]
    assert state(client, cid) == ((1, "18.73", 0) if resolution == "second" else (2, "37.46", 1))


def test_compact_seconds_need_a_valid_untruncated_transaction_clock(client):
    from test_direction_recheck import csv_bytes

    cid = _case(client, "Synthetic clock scope")
    raw = csv_bytes(
        ["交易流水号", "交易时间", *(["记账时间"] * 10), "付款账号", "收款账号", "交易金额", "交易币种"],
        ["SYN-MIN", "2037-02-01 11:12", "20370201111213", *([""] * 9), "SYN-A", "SYN-B", "1.00", "CNY"],
        ["SYN-LIMIT", "20370201111213", *(["20370201111213"] * 10), "SYN-A", "SYN-B", "2.00", "CNY"],
        ["SYN-DAY", "20370230111213", *([""] * 10), "SYN-A", "SYN-B", "3.00", "CNY"],
        ["SYN-TIME1", "20370201 256080", *([""] * 10), "SYN-A", "SYN-B", "4.00", "CNY"])
    job = _commit(client, cid, _preview(client, cid, raw))
    # SYN-TIME1 counts on its day: only its clock cannot be read (ruling of 2026-12-24).
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    records = _records(client, cid, job)
    assert [r["role"] for r in json.loads(_locator(records[2])["time_evidence"])["values"]] == ["transaction", "posting"]
    assert _locator(records[3])["time_evidence_limited"] == "true"
    assert [records[n]["reason_code"] for n in (4, 5)] == ["invalid_time", "transaction_valid"]
    assert _flows(client, cid)["SYN-TIME1"]["trade_time"] == "2037-02-01 00:00:00"
    for n in (2, 3, 4, 5):
        assert not time_precision.writes_seconds(_locator(records[n]))


def test_numeric_seconds_must_equal_one_frozen_wall_clock():
    from app import table_time_formats as formats

    def entry(text, role="transaction"):
        return {"role": role, "column": "交易时间", "column_index": 2, "raw": text,
                **formats.source_time_value(text)}

    def records(*cells, role="transaction"):
        return {"time_evidence": json.dumps({"policy": formats.LEGACY_SOURCE_TIME_POLICY,
                                             "ordinary_time_role": role, "values": list(cells)})}

    wall = "2032-02-29 10:00:00"
    valid = entry("20320229100000")
    assert time_precision.writes_seconds(records(valid), stamp=wall)
    assert time_precision.writes_seconds(records(entry("20320229 100000")), stamp=wall)
    assert not time_precision.writes_seconds(records(valid))
    for evidence in (records(valid, valid), records(valid, role="unspecified"),
                     records(entry("20320229100000", "posting")), records(entry("203202291000")),
                     records(entry("20320229100001")), records(entry("20320230100000")),
                     records({**valid, "wall_clock": "20320229100001"}), records({**valid, "column_index": 0}),
                     {**records(valid), "time_evidence_limited": True}):
        assert not time_precision.writes_seconds(evidence, stamp=wall)
    assert not time_precision.writes_seconds(records(valid), stamp=wall + ".5")
    assert not time_precision.writes_seconds(records(valid), stamp=wall + "+08:00")
    assert not time_precision.writes_seconds(records(entry("20320229000000")), stamp="2032-02-29 00:00:00")
