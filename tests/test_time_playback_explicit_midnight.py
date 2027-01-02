"""A written 00:00:00 without an offset is of unknown time of day in every table format.

A system that loses the time of a record often writes it as YYYY-MM-DD 00:00:00,
and the lost time cannot be restored; a transfer at exactly midnight is rare. So
a midnight with no explicit offset may be a date (date_or_midnight), whether the
table is CSV, XLSX or XLS and whether the cell is text or a workbook date-time,
and whatever the rest of its column writes. A frame then counts it only at the
day's end: it waits, and no amount is counted wrongly. An explicit offset is an
instant. The import still keeps each workbook cell as the sheet shows it
(source-time-roles-v2), so a date cell reads as a date, not a midnight.

Synthetic rows on one day, A paying three accounts: R2 writes only the date
2026-03-04 (A pays B 10.00), R3 writes the midnight 2026-03-04 00:00:00 (A pays
C 20.00) and R4 writes 09:00:00 (A pays D 30.00). Only R4 has a known time of
day. Expected values are written by hand from these rows.
"""
from dataclasses import dataclass
from datetime import date, datetime
import io
import json

import pytest

from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_time_playback_date_only import HEADERS, counted, cny, html_title, projection, unknown
from test_time_playback_window import played_in_controller
from xls_fixtures import Cell, workbook as xls_workbook

DAY = datetime(2026, 3, 4)
DAY_END = "2026-03-04 23:59:59.999999"
NONE = (0, [], [])
TWENTY = (1, cny("20.00"), [("SYN-A", "SYN-C")])
THIRTY = (1, cny("30.00"), [("SYN-A", "SYN-D")])
SIXTY = (3, cny("60.00"), [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")])


@dataclass(frozen=True)
class Typed:
    """A workbook cell written as a date value with this number format."""
    value: object
    number_format: str


MIDNIGHTS = {
    "text": "2026-03-04 00:00:00",
    "datetime_seconds": Typed(DAY, "yyyy-mm-dd hh:mm:ss"),
    "datetime_minutes": Typed(DAY, "yyyy-mm-dd hh:mm"),
}
DATES = {
    "text": "2026-03-04",
    "date_format": Typed(DAY, "yyyy-mm-dd"),
    "date_value": Typed(date(2026, 3, 4), "yyyy-mm-dd"),
}


def rows(day_cell, midnight_cell):
    return [[day_cell, "SYN-DAY-1", "SYN-A", "SYN-B", "10.00", "CNY"],
            [midnight_cell, "SYN-DAY-2", "SYN-A", "SYN-C", "20.00", "CNY"],
            ["2026-03-04 09:00:00", "SYN-DAY-3", "SYN-A", "SYN-D", "30.00", "CNY"]]


def xlsx(table):
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.append(HEADERS)
    for line, values in enumerate(table, 2):
        sheet.append([value.value if isinstance(value, Typed) else value for value in values])
        for column, value in enumerate(values, 1):
            if isinstance(value, Typed):
                sheet.cell(row=line, column=column).number_format = value.number_format
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def xls(table):
    return xls_workbook([("Synthetic", [HEADERS, *[
        [Cell(value.value, value.number_format) if isinstance(value, Typed) else value for value in values]
        for values in table]])])


def csv_bytes(table):
    return "\n".join(",".join(values) for values in (HEADERS, *table)).encode() + b"\n"


CONTENT = {"csv": csv_bytes, "xlsx": xlsx, "xls": xls}


def tracked(client, make_case, content, filename, count=3):
    cid = make_case("Synthetic written midnight " + filename)
    view = preview(client, cid, content, filename)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert job["result"]["ok"] == len(flows) == count, job
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    return cid, {row["trade_no"]: row["id"] for row in flows}


def origin(client, cid, flow_id):
    """The file and row a flow was read from and its time cell as the import retained it."""
    [item] = client.get(f"/api/v1/cases/{cid}/flows/{flow_id}/sources").json()["items"]
    [cell] = json.loads(item["record_details"]["source_time_evidence"])["values"]
    return item["filename"], item["member_row"], cell["raw"]


def rows_of(client, cid, ids):
    return sorted(origin(client, cid, flow_id)[1] for flow_id in ids)


def as_v1_journal(cid):
    """Rewrite a case's retained time cells as a source-time-roles-v1 import wrote them:
    a workbook date cell whose format shows only the date became its midnight text."""
    from app import db
    with db.transaction() as con:
        for record_no, details in con.execute("select record_no,details_json from import_records where case_id=?", [cid]).fetchall():
            details = json.loads(details)
            evidence = json.loads(details["source_time_evidence"])
            evidence["policy"] = "source-time-roles-v1"
            for value in evidence["values"]:
                if value["raw"] == "2026-03-04":
                    value.update(raw="2026-03-04 00:00:00", wall_clock="2026-03-04 00:00:00")
            details["source_time_evidence"] = json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))
            con.execute("update import_records set details_json=? where case_id=? and record_no=?",
                        [json.dumps(details, ensure_ascii=False), cid, record_no])


@pytest.mark.parametrize("suffix", ["csv", "xlsx", "xls"])
def test_a_lone_written_midnight_waits_for_the_day_end_as_its_time_may_have_been_dropped(client, make_case, suffix):
    """The single-row table: A2 is the text 2026-03-04 00:00:00, A pays C 20.00."""
    table = [["2026-03-04 00:00:00", "SYN-ONE1", "SYN-A", "SYN-C", "20.00", "CNY"]]
    cid, ids = tracked(client, make_case, CONTENT[suffix](table), "synthetic." + suffix, 1)
    assert origin(client, cid, ids["SYN-ONE1"]) == ("synthetic." + suffix, 2, "2026-03-04 00:00:00")
    assert [item["time"] for item in projection(client, cid)["timeline"]] == [DAY_END]
    for point in ("2026-03-04 00:00:00", "2026-03-04 06:00:00"):
        frame = projection(client, cid, until=point)
        assert (counted(frame), unknown(frame)) == (NONE, (1, cny("20.00")))
        assert frame["summary"]["time_of_day_unknown"]["ids"] == [ids["SYN-ONE1"]]
    assert counted(projection(client, cid, until=DAY_END)) == TWENTY


# A BIFF8 cell holds a date serial, so a date value is the date_format case there.
@pytest.mark.parametrize("suffix,midnight_kind,day_kind", [
    (suffix, midnight, day) for suffix in ("xlsx", "xls") for midnight in sorted(MIDNIGHTS) for day in sorted(DATES)
    if not (suffix == "xls" and day == "date_value")] + [("csv", "text", "text")])
def test_a_written_midnight_waits_for_the_day_end_beside_a_timed_record(client, make_case, suffix, midnight_kind, day_kind):
    """R4's 09:00 in the same column does not make R3's midnight a time of day."""
    cid, ids = tracked(client, make_case, CONTENT[suffix](rows(DATES[day_kind], MIDNIGHTS[midnight_kind])), "synthetic." + suffix)
    # Read back: the import keeps each cell as the sheet shows it, the date cell as a date.
    assert [origin(client, cid, ids[number]) for number in ("SYN-DAY-1", "SYN-DAY-2", "SYN-DAY-3")] == [
        ("synthetic." + suffix, 2, "2026-03-04"), ("synthetic." + suffix, 3, "2026-03-04 00:00:00"),
        ("synthetic." + suffix, 4, "2026-03-04 09:00:00")]
    assert [item["time"] for item in projection(client, cid)["timeline"]] == ["2026-03-04 09:00:00", DAY_END]
    for point, expected in (("2026-03-04 00:00:00", NONE), ("2026-03-04 06:00:00", NONE), ("2026-03-04 09:00:00", THIRTY)):
        frame = projection(client, cid, until=point)
        assert counted(frame) == expected
        assert rows_of(client, cid, [flow_id for item in frame["flows"] for flow_id in item["original_ids"]]) == (
            [] if expected == NONE else [4])
        assert unknown(frame) == (2, cny("30.00"))
        assert rows_of(client, cid, frame["summary"]["time_of_day_unknown"]["ids"]) == [2, 3]
    end = projection(client, cid, until=DAY_END)
    assert (counted(end), unknown(end)) == (SIXTY, (0, []))


@pytest.mark.parametrize("suffix,kind", [("csv", "text"), ("xlsx", "text"), ("xlsx", "datetime_seconds"),
                                         ("xls", "text"), ("xls", "datetime_seconds")])
def test_a_column_of_midnights_only_is_read_as_dates(client, make_case, suffix, kind):
    """R2 2026-03-04 A pays B 10.00, R3 2026-03-04 A pays C 20.00, R4 2026-03-05 A pays D 30.00, each at 00:00:00."""
    cell = {"text": lambda day: f"2026-03-0{day} 00:00:00",
            "datetime_seconds": lambda day: Typed(datetime(2026, 3, day), "yyyy-mm-dd hh:mm:ss")}[kind]
    table = [[cell(4), "SYN-PAD-1", "SYN-A", "SYN-B", "10.00", "CNY"],
             [cell(4), "SYN-PAD-2", "SYN-A", "SYN-C", "20.00", "CNY"],
             [cell(5), "SYN-PAD-3", "SYN-A", "SYN-D", "30.00", "CNY"]]
    cid, ids = tracked(client, make_case, CONTENT[suffix](table), "padded." + suffix)
    assert [origin(client, cid, ids[f"SYN-PAD-{n}"]) for n in (1, 2, 3)] == [
        ("padded." + suffix, 2, "2026-03-04 00:00:00"), ("padded." + suffix, 3, "2026-03-04 00:00:00"),
        ("padded." + suffix, 4, "2026-03-05 00:00:00")]
    assert [item["time"] for item in projection(client, cid)["timeline"]] == [DAY_END, "2026-03-05 23:59:59.999999"]
    inside = projection(client, cid, until="2026-03-04 06:00:00")
    assert (counted(inside), unknown(inside)) == (NONE, (2, cny("30.00")))
    assert rows_of(client, cid, inside["summary"]["time_of_day_unknown"]["ids"]) == [2, 3]
    later = projection(client, cid, until="2026-03-05 00:00:00")
    assert counted(later) == (2, cny("30.00"), [("SYN-A", "SYN-B"), ("SYN-A", "SYN-C")])
    assert (unknown(later), rows_of(client, cid, later["summary"]["time_of_day_unknown"]["ids"])) == ((1, cny("30.00")), [4])


def test_the_controller_and_exports_state_the_workbook_frame(client, make_case, tmp_path):
    cid, _ = tracked(client, make_case, xlsx(rows(DATES["text"], MIDNIGHTS["text"])), "synthetic.xlsx")
    shown, answers = played_in_controller(client, cid, tmp_path, start="", end="")
    assert all(answer["status"] == 200 for answer in answers.values())
    assert shown["errors"] == []
    sentence = "确定 1 笔 · ¥30.00；另有时刻未知 2 笔 · ¥30.00（2026-03-04），未计入"
    assert "累计至 2026-03-04 09:00:00 · 1/2 · " + sentence in shown["frame"], shown["frame"]
    assert "窗口内累计至 2026-03-04 09:00:00：" + sentence in shown["description"]
    assert "窗口内累计至 2026-03-04 09:00:00：" + sentence + "</" in html_title(client, shown["window"])
    assert shown["edges"] == [["SYN-A", "SYN-D", cny("30.00")]]


def test_an_explicit_offset_at_midnight_is_an_instant(client, make_case):
    """Zoned rows: R2 2026-03-04T00:00:00+08:00 A pays C 20.00, R3 09:00:00+08:00 A pays D 30.00."""
    table = [["2026-03-04T00:00:00+08:00", "SYN-ZONE-1", "SYN-A", "SYN-C", "20.00", "CNY"],
             ["2026-03-04T09:00:00+08:00", "SYN-ZONE-2", "SYN-A", "SYN-D", "30.00", "CNY"]]
    for suffix in ("csv", "xlsx", "xls"):
        cid, ids = tracked(client, make_case, CONTENT[suffix](table), "zoned." + suffix, 2)
        assert origin(client, cid, ids["SYN-ZONE-1"]) == ("zoned." + suffix, 2, "2026-03-04T00:00:00+08:00")
        assert [item["time"] for item in projection(client, cid)["timeline"]] == [
            "2026-03-03 16:00:00+00:00", "2026-03-04 01:00:00+00:00"]
        frame = projection(client, cid, until="2026-03-04T06:00:00+08:00")
        assert counted(frame) == TWENTY
        assert unknown(frame) == (0, [])


def restored(client, cid):
    packed = client.get(f"/api/cases/{cid}/export")
    assert packed.status_code == 200, packed.text
    response = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", packed.content)})
    assert response.status_code == 200, response.text
    copy = response.json()["case_id"]
    flows = client.get(f"/api/v1/cases/{copy}/flows").json()["items"]
    assert client.post("/api/track", json={"case_id": copy, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    return copy


@pytest.mark.parametrize("legacy", [False, True])
def test_a_case_package_keeps_the_cell_display_and_an_old_journal_reads_alike(client, make_case, legacy):
    """A source-time-roles-v1 journal wrote the date cell as midnight text; both give the same frame."""
    cid, _ = tracked(client, make_case, xlsx(rows(DATES["date_format"], MIDNIGHTS["datetime_seconds"])), "synthetic.xlsx")
    if legacy:
        as_v1_journal(cid)
    for case in (cid, restored(client, cid)):
        frame = projection(client, case, until="2026-03-04 09:00:00")
        assert (counted(frame), unknown(frame)) == (THIRTY, (2, cny("30.00")))
        assert rows_of(client, case, frame["summary"]["time_of_day_unknown"]["ids"]) == [2, 3]
        flows = sorted(client.get(f"/api/v1/cases/{case}/flows").json()["items"], key=lambda row: row["trade_no"])
        assert [origin(client, case, row["id"])[2] for row in flows] == [
            "2026-03-04 00:00:00" if legacy else "2026-03-04", "2026-03-04 00:00:00", "2026-03-04 09:00:00"]
        policies = {json.loads(item["record_details"]["source_time_evidence"])["policy"]
                    for row in flows for item in client.get(f"/api/v1/cases/{case}/flows/{row['id']}/sources").json()["items"]}
        # Only the record whose date cell was written as its date is v2 (test_time_evidence_policy).
        assert policies == ({"source-time-roles-v1"} if legacy else {"source-time-roles-v1", "source-time-roles-v2"})
