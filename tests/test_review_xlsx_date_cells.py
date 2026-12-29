"""Looking a workbook row up again shows a date cell as the sheet shows it.

All rows are synthetic. An .xlsx keeps a date as a serial number under a date
format; the review read returned that serial (46024.41672453703, kind number)
where the same .xls returned 2026-01-02 10:00:05, kind date. The transaction was
always read correctly: only the looked-up original cell was wrong. A number
under the General format, an elapsed-time cell and a text cell stay as stored.
"""
import datetime as dt
import io
import re
import time
import zipfile

import pytest
from openpyxl import Workbook

from app import import_originals

HEAD = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额", "交易余额", "记账日期", "记账时刻", "常规数字", "耗时"]
STAMP, DAY, CLOCK = dt.datetime(2026, 1, 2, 10, 0, 5), dt.date(2026, 1, 3), dt.time(9, 30)


def _workbook(*, date1904=False):
    book = Workbook()
    book.epoch = dt.datetime(1904, 1, 1) if date1904 else book.epoch
    sheet = book.active
    sheet.append(HEAD)
    sheet.append(["SYN-1", STAMP, "SYN-A", "SYN-B", 100, 900, DAY, CLOCK, 46024.5, dt.timedelta(hours=30)])
    sheet.append(["SYN-2", "2026-01-02 11:00:00", "SYN-A", "SYN-B", 50, 850, "2026/1/3", "09:31", 7, ""])
    sheet["B2"].number_format, sheet["G2"].number_format = "yyyy-mm-dd hh:mm:ss", "yyyy/m/d"
    sheet["H2"].number_format, sheet["I2"].number_format, sheet["J2"].number_format = "h:mm", "General", "[h]:mm"
    blob = io.BytesIO()
    book.save(blob)
    return blob.getvalue()


@pytest.mark.parametrize("date1904", [False, True])
def test_date_cells_read_as_shown_only_when_asked_and_other_cells_keep_their_stored_text(date1904):
    blob = _workbook(date1904=date1904)
    stored, stored_kinds = import_originals._xlsx_rows(io.BytesIO(blob), 1, "", {2, 3})
    rows, kinds = import_originals._xlsx_rows(io.BytesIO(blob), 1, "", {2, 3}, shown_dates=True)
    # Proof readers keep the stored scalars either way: the serial, typed as a number.
    assert rows == stored and dict(kinds) == dict(stored_kinds) and not getattr(stored_kinds, "shown", None)
    assert all(stored_kinds[2, column] == "number" for column in (2, 7, 8, 9, 10))
    assert float(stored[2][1]) == pytest.approx(44562.416724537 if date1904 else 46024.416724537)
    # Beside them: what a person reads on the sheet. General numbers, elapsed
    # time, amounts and text cells are not dates and have no entry.
    assert kinds.shown == {(2, 2): "2026-01-02 10:00:05", (2, 7): "2026-01-03", (2, 8): "09:30:00"}
    assert stored[2][8] == "46024.5" and (stored[2][4], stored[2][5]) == ("100", "900")
    assert stored[3][1] == "2026-01-02 11:00:00" and kinds[3, 2] == "text"


def test_a_serial_outside_the_calendar_keeps_its_stored_number():
    book = Workbook()
    sheet = book.active
    sheet.append(["时间"])
    sheet.append([1])
    sheet["A2"].number_format = "yyyy-mm-dd"
    sheet["A2"].value = -5
    blob = io.BytesIO()
    book.save(blob)
    rows, kinds = import_originals._xlsx_rows(io.BytesIO(blob.getvalue()), 1, "", {2}, shown_dates=True)
    assert rows[2] == ["-5"] and kinds[2, 1] == "number" and kinds.shown == {}


def test_the_review_shows_the_date_the_import_read(client):
    cid = client.post("/api/v1/cases", json={"name": "Synthetic review date cells"}).json()["id"]
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("dates.xlsx", _workbook())})
    assert view.status_code == 200, view.text
    view = view.json()
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(base + "/review", params={"member_path": document["member_path"], "view": "all"})
    assert review.status_code == 200, review.text
    rows = {item["source_row"]: {cell["header"]: cell for cell in item["original"]} for item in review.json()["items"]}
    assert (rows[2]["交易时间"]["value"], rows[2]["交易时间"]["kind"]) == ("2026-01-02 10:00:05", "date")
    assert (rows[2]["记账日期"]["value"], rows[2]["记账时刻"]["value"]) == ("2026-01-03", "09:30:00")
    assert (rows[2]["常规数字"]["value"], rows[2]["常规数字"]["kind"]) == ("46024.5", "number")
    assert rows[2]["交易金额"]["value"] == "100"
    # The looked-up cell agrees with the transaction that was read from it.
    flows = {item["trade_no"]: item for item in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]}
    assert flows["SYN-1"]["trade_time"] == rows[2]["交易时间"]["value"]


def _rewritten(blob, change):
    """The same workbook with xl/styles.xml passed through ``change``."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(blob)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            target.writestr(info, change(data.decode("utf-8")).encode("utf-8") if info.filename == "xl/styles.xml" else data)
    return out.getvalue()


def _midnights(first, second):
    book = Workbook()
    sheet = book.active
    sheet.append(["甲", "乙"])
    sheet.append([dt.datetime(2026, 1, 3), dt.datetime(2026, 1, 3)])
    sheet["A2"].number_format, sheet["B2"].number_format = first, second
    blob = io.BytesIO()
    book.save(blob)
    return blob.getvalue()


def _as_imported(blob):
    """What the import reader itself reads from row 2, in the review's text form."""
    from app import table_import
    [sheet] = table_import._excel(blob, ".xlsx")
    return [import_originals._scalar(value.value.date() if value.date_only and isinstance(value.value, dt.datetime) else value.value)
            for value in sheet["rows"][1]]


@pytest.mark.parametrize("first,second", [("yyyy/m/d;@", "yyyy-mm-dd hh:mm:ss"), ("yyyy-mm-dd hh:mm:ss", "yyyy/m/d;@")])
@pytest.mark.parametrize("renumber", [False, True])
def test_a_midnight_reads_by_its_own_custom_format_whatever_ids_the_file_uses(first, second, renumber):
    blob = _midnights(first, second)
    if renumber:
        # Excel and WPS number custom formats from 176; the ids need not follow style order.
        blob = _rewritten(blob, lambda xml: re.sub(r'numFmtId="(16[4-9])"', lambda found: f'numFmtId="{340 - int(found[1])}"', xml))
    rows, kinds = import_originals._xlsx_rows(io.BytesIO(blob), 1, "", {2}, shown_dates=True)
    expected = ["2026-01-03" if "h" not in fmt else "2026-01-03 00:00:00" for fmt in (first, second)]
    assert [kinds.shown[2, 1], kinds.shown[2, 2]] == expected == _as_imported(blob)


def test_an_oversized_or_unreadable_stylesheet_still_shows_the_stored_cells(monkeypatch):
    blob = _workbook()
    stored = import_originals._xlsx_rows(io.BytesIO(blob), 1, "", {2, 3})[0]
    monkeypatch.setattr(import_originals, "MAX_STYLES_BYTES", 16)
    rows, kinds = import_originals._xlsx_rows(io.BytesIO(blob), 1, "", {2, 3}, shown_dates=True)
    assert rows == stored and kinds.shown == {}
    monkeypatch.undo()
    broken = _rewritten(blob, lambda xml: xml[: len(xml) // 2])
    rows, kinds = import_originals._xlsx_rows(io.BytesIO(broken), 1, "", {2, 3}, shown_dates=True)
    assert rows == stored and kinds.shown == {}
