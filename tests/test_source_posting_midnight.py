"""A statement naming the previous transfer as refused may refer to any earlier record of its table.

It counts in the column the source keeps for a posting's effect (交易效力说明). The
same words in a remark (备注) are the parties' and hold nothing (last test).

A record time-ordered after the note's own row cannot be that previous transfer,
so a note proves nothing about it; an earlier one is held for review. The note's row gives the bound: a written
00:00:00 without an offset, like a date alone, may be a dropped time of day, so
the note's row lies somewhere in that day and only a record from the next day on
is certainly after it. An explicit clock bounds the row to that second.

Synthetic table, A paying four accounts: R2 2026-03-04 09:00:00 to D 30.00,
R3 the note row "上一笔交易已被拒绝" to C 20.00, R4 2026-03-05 00:00:00 to E 5.00
and R5 2026-03-05 08:00:00 to F 7.00. Expected dispositions are written by hand
from these rows.
"""
import csv
import io

import pytest

from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEADERS = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
NOTE = "上一笔交易已被拒绝"


def imported(client, make_case, note_time, column="交易效力说明"):
    rows = [["2026-03-04 09:00:00", "SYN-N-2", "SYN-A", "SYN-D", "30.00", "CNY", ""],
            [note_time, "SYN-N-3", "SYN-A", "SYN-C", "20.00", "CNY", NOTE],
            ["2026-03-05 00:00:00", "SYN-N-4", "SYN-A", "SYN-E", "5.00", "CNY", ""],
            ["2026-03-05 08:00:00", "SYN-N-5", "SYN-A", "SYN-F", "7.00", "CNY", ""]]
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows([[*HEADERS, column], *rows])
    cid = make_case("Synthetic note on the previous transfer")
    view = preview(client, cid, stream.getvalue().encode("utf-8-sig"), "notes.csv")
    assert complete(client, cid, view)["stage"] == "done"
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    flows = {row["trade_no"] for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]}
    return {record["source_row"]: (record["disposition"], record["reason_code"]) for record in records
            if record["source_row"] > 1}, flows


HELD = ("unresolved", "unknown_status")
IMPORTED = ("imported", "transaction_valid")


@pytest.mark.parametrize("note_time", ["2026-03-04 00:00:00", "2026-03-04 00:00", "2026-03-04"])
def test_a_note_row_of_unknown_time_of_day_may_follow_a_record_of_its_day(client, make_case, note_time):
    dispositions, flows = imported(client, make_case, note_time)
    # R2 at 09:00 may precede the note's row, so it may be the refused transfer and is held.
    # From the next day's midnight on, R4 and R5 are certainly later and stay counted.
    assert dispositions == {2: HELD, 3: IMPORTED, 4: IMPORTED, 5: IMPORTED}
    assert flows == {"SYN-N-3", "SYN-N-4", "SYN-N-5"}


def test_a_note_row_with_a_clock_bounds_the_previous_transfer_to_that_second(client, make_case):
    dispositions, flows = imported(client, make_case, "2026-03-04 08:00:00")
    # R2 at 09:00 is after the note's 08:00, so the note says nothing about it.
    assert dispositions == {2: IMPORTED, 3: IMPORTED, 4: IMPORTED, 5: IMPORTED}
    assert flows == {"SYN-N-2", "SYN-N-3", "SYN-N-4", "SYN-N-5"}


def test_the_same_words_in_a_remark_hold_no_row(client, make_case):
    dispositions, flows = imported(client, make_case, "2026-03-04", "备注")
    assert dispositions == {2: IMPORTED, 3: IMPORTED, 4: IMPORTED, 5: IMPORTED}
    assert flows == {"SYN-N-2", "SYN-N-3", "SYN-N-4", "SYN-N-5"}
