"""A source cell that writes a time of day, 00:00:00 included, is an exact time in every table format.

Synthetic rows on one day, A paying three accounts: R2 writes only the date
2026-03-04 (A pays B 10.00), R3 writes the midnight 2026-03-04 00:00:00 (A pays
C 20.00) and R4 writes 09:00:00 (A pays D 30.00). Only R2 leaves its time of day
unknown. R3 is a time whether its cell is text or a workbook date-time whose
number format shows the clock; R2 stays a date whether its cell is text or a
workbook date whose format shows only the date. Expected values are written by
hand from these rows.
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
TWENTY = (1, cny("20.00"), [("SYN-A", "SYN-C")])
FIFTY = (2, cny("50.00"), [("SYN-A", "SYN-C"), ("SYN-A", "SYN-D")])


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


def tracked(client, make_case, content, filename, count=3):
    cid = make_case("Synthetic explicit midnight " + filename)
    view = preview(client, cid, content, filename)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert job["result"]["ok"] == len(flows) == count, job
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    return cid, {row["trade_no"]: row["id"] for row in flows}


def origin(client, cid, flow_id):
    """The workbook row a flow was read from and its time cell as the import retained it."""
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


def test_a_workbook_text_cell_written_to_the_second_at_midnight_is_counted_from_midnight(client, make_case):
    """The single-row workbook: A2 is the text 2026-03-04 00:00:00, A pays C 20.00."""
    table = [["2026-03-04 00:00:00", "SYN-ONE", "SYN-A", "SYN-C", "20.00", "CNY"]]
    cid, ids = tracked(client, make_case, xlsx(table), "synthetic.xlsx", 1)
    # Read back: the flow comes from sheet row 2, whose cell is the written midnight.
    assert origin(client, cid, ids["SYN-ONE"]) == ("synthetic.xlsx", 2, "2026-03-04 00:00:00")
    assert [item["time"] for item in projection(client, cid)["timeline"]] == ["2026-03-04 00:00:00"]
    for point in ("2026-03-04 00:00:00", "2026-03-04 06:00:00"):
        frame = projection(client, cid, until=point)
        assert counted(frame) == TWENTY
        assert [item["original_ids"] for item in frame["flows"]] == [[ids["SYN-ONE"]]]
        assert unknown(frame) == (0, [])
        assert frame["summary"]["time_of_day_unknown"]["ids"] == []


# A BIFF8 cell holds a date serial, so a date value is the date_format case there.
@pytest.mark.parametrize("suffix,midnight_kind,day_kind", [
    (suffix, midnight, day) for suffix in ("xlsx", "xls") for midnight in sorted(MIDNIGHTS) for day in sorted(DATES)
    if not (suffix == "xls" and day == "date_value")])
def test_only_a_cell_with_just_a_date_is_of_unknown_time_in_a_workbook(client, make_case, suffix, midnight_kind, day_kind):
    content = (xlsx if suffix == "xlsx" else xls)(rows(DATES[day_kind], MIDNIGHTS[midnight_kind]))
    cid, ids = tracked(client, make_case, content, "synthetic." + suffix)
    # Read back: the import keeps each cell as the sheet shows it, the date cell as a date.
    assert [origin(client, cid, ids[number]) for number in ("SYN-DAY-1", "SYN-DAY-2", "SYN-DAY-3")] == [
        ("synthetic." + suffix, 2, "2026-03-04"), ("synthetic." + suffix, 3, "2026-03-04 00:00:00"),
        ("synthetic." + suffix, 4, "2026-03-04 09:00:00")]
    assert [item["time"] for item in projection(client, cid)["timeline"]] == [
        "2026-03-04 00:00:00", "2026-03-04 09:00:00", "2026-03-04 23:59:59.999999"]
    for point, expected in (("2026-03-04 00:00:00", TWENTY), ("2026-03-04 06:00:00", TWENTY),
                            ("2026-03-04 09:00:00", FIFTY)):
        frame = projection(client, cid, until=point)
        assert counted(frame) == expected
        assert rows_of(client, cid, [flow_id for item in frame["flows"] for flow_id in item["original_ids"]]) == (
            [3] if expected == TWENTY else [3, 4])
        assert unknown(frame) == (1, cny("10.00"))
        assert rows_of(client, cid, frame["summary"]["time_of_day_unknown"]["ids"]) == [2]


def test_the_controller_and_exports_state_the_workbook_frame_at_midnight(client, make_case, tmp_path):
    cid, _ = tracked(client, make_case, xlsx(rows(DATES["text"], MIDNIGHTS["text"])), "synthetic.xlsx")
    shown, answers = played_in_controller(client, cid, tmp_path, start="", end="")
    assert all(answer["status"] == 200 for answer in answers.values())
    assert shown["errors"] == []
    sentence = "确定 1 笔 · ¥20.00；另有当日时刻未知 1 笔 · ¥10.00，未计入"
    assert "累计至 2026-03-04 00:00:00 · 1/3 · " + sentence in shown["frame"], shown["frame"]
    assert "窗口内累计至 2026-03-04 00:00:00：" + sentence in shown["description"]
    assert "窗口内累计至 2026-03-04 00:00:00：" + sentence + "</" in html_title(client, shown["window"])
    assert shown["edges"] == [["SYN-A", "SYN-C", cny("20.00")]]


def test_an_explicit_offset_at_midnight_is_an_instant(client, make_case):
    """Zoned rows: R2 2026-03-04T00:00:00+08:00 A pays C 20.00, R3 09:00:00+08:00 A pays D 30.00."""
    table = [["2026-03-04T00:00:00+08:00", "SYN-ZONE-1", "SYN-A", "SYN-C", "20.00", "CNY"],
             ["2026-03-04T09:00:00+08:00", "SYN-ZONE-2", "SYN-A", "SYN-D", "30.00", "CNY"]]
    for suffix, content in (("xlsx", xlsx(table)), ("xls", xls(table))):
        cid, ids = tracked(client, make_case, content, "zoned." + suffix, 2)
        assert origin(client, cid, ids["SYN-ZONE-1"]) == ("zoned." + suffix, 2, "2026-03-04T00:00:00+08:00")
        assert [item["time"] for item in projection(client, cid)["timeline"]] == [
            "2026-03-03 16:00:00+00:00", "2026-03-04 01:00:00+00:00"]
        frame = projection(client, cid, until="2026-03-04T06:00:00+08:00")
        assert counted(frame) == TWENTY
        assert unknown(frame) == (0, [])


def test_an_import_from_before_the_cell_display_was_kept_still_reads_a_sheet_midnight_as_a_possible_date(client, make_case):
    """Time evidence written by source-time-roles-v1 rendered a date-formatted workbook cell as its midnight.

    Such a record cannot tell R3's written midnight from a date cell, so it stays of
    unknown time of day, as before. A new import keeps the cell display (above)."""
    cid, _ = tracked(client, make_case, xlsx(rows(DATES["date_format"], MIDNIGHTS["text"])), "synthetic.xlsx")
    as_v1_journal(cid)
    frame = projection(client, cid, until="2026-03-04 09:00:00")
    assert counted(frame) == (1, cny("30.00"), [("SYN-A", "SYN-D")])
    assert unknown(frame) == (2, cny("30.00"))
    assert rows_of(client, cid, frame["summary"]["time_of_day_unknown"]["ids"]) == [2, 3]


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
def test_a_case_package_keeps_the_cell_display_and_an_old_journal(client, make_case, legacy):
    cid, _ = tracked(client, make_case, xlsx(rows(DATES["date_format"], MIDNIGHTS["datetime_seconds"])), "synthetic.xlsx")
    if legacy:
        as_v1_journal(cid)
    expected = ((1, cny("30.00"), [("SYN-A", "SYN-D")]), (2, cny("30.00"))) if legacy else (FIFTY, (1, cny("10.00")))
    for case in (cid, restored(client, cid)):
        frame = projection(client, case, until="2026-03-04 09:00:00")
        assert (counted(frame), unknown(frame)) == expected
        assert rows_of(client, case, frame["summary"]["time_of_day_unknown"]["ids"]) == ([2, 3] if legacy else [2])
        policies = {json.loads(item["record_details"]["source_time_evidence"])["policy"]
                    for row in client.get(f"/api/v1/cases/{case}/flows").json()["items"]
                    for item in client.get(f"/api/v1/cases/{case}/flows/{row['id']}/sources").json()["items"]}
        assert policies == {"source-time-roles-v1" if legacy else "source-time-roles-v2"}
