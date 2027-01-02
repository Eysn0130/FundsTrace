"""An independent clock must never refine a transaction or select the wrong retry."""
from decimal import Decimal
import io
import json

import pytest
from openpyxl import load_workbook

from app import table_import, time_precision
from app.services import case_database
from test_cross_source_support import cold_reopen, withdraw
from test_multisheet_retry_147 import A, BASE, SPENT, RETRY, book, column, current, local, members, other, workbook
from test_source_time_roles import payload


def _sheets(heading, value, *, reverse=False):
    first = column(local(end="2031-07-13 10:00"), heading, "")
    first[-1][-1] = "2031-07-13 " + value
    second = other(when="2031-07-13 10:00:01")
    return workbook(*([second, first] if reverse else [first, second]))


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("heading,value", [
    ("业务时间", "12:23:45"), ("业务时间", "10:00:00"), ("业务时间", "12:23:45+08:00"),
    ("记账时间", "10:00:01"), ("打印时间", "12:23:45"), ("业务时间", "10:00:01"),
])
def test_only_the_named_transaction_can_close_the_retry_window(reverse, heading, value):
    raw = _sheets(heading, value, reverse=reverse)
    plan = table_import.parse(raw, suffix=".xlsx", _amount_sign=True, _structure_reading=True)
    assert members(plan["rows"]) == sorted([*BASE, SPENT])
    [record] = [r for r in plan["records"] if r["source_row"] == 7]
    proof = record["details"]["source_time_evidence"]
    # A print timestamp is not a transaction or a posting time. Check every
    # literal in the worksheet independently of the reader's clock evidence.
    source = load_workbook(io.BytesIO(raw), read_only=True)
    try:
        header, *lines = source.worksheets[int(reverse)].values
        assert lines[-1][header.index(heading)] == "2031-07-13 " + value
    finally:
        source.close()
    cells = json.loads(proof)["values"]
    assert any(item["raw"] == "2031-07-13 10:00" and item["role"] == "transaction" for item in cells)
    assert any(item["raw"] == "2031-07-13 " + value for item in cells) == (heading != "打印时间")
    assert not time_precision.writes_seconds({"time_evidence": proof}, stamp="2031-07-13 10:00:00")
    if heading == "业务时间":
        earlier = table_import.parse(raw, suffix=".xlsx", _amount_sign=True, _structure_reading=33)
        assert members(earlier["rows"]) == sorted([*BASE, SPENT, RETRY])
        assert table_import.source_readings(earlier)["table_structure"] == "table-structure-reading-v33"


def test_original_balance_and_amounts_after_reopen_and_withdrawal(client, database, make_case):
    cid = make_case()
    raw = _sheets("业务时间", "12:23:45")
    result = book(client, cid, raw)
    assert result["readings"]["table_structure"] == "table-structure-reading-v39"
    assert client.get(f"/api/v1/cases/{cid}/sources/{result['source_id']}/file").raise_for_status().content == raw
    cold_reopen(database)
    flows, _ = current(client, cid)
    assert flows == sorted([*BASE, SPENT])
    assert sum(amount for _, _, _, amount in flows) == Decimal("22.23")
    assert Decimal("98.00") + sum(amount if payee == A else -amount
                                  for _, payee, _, amount in flows) == Decimal("79.77")
    try:
        snap = case_database.snapshot(cid)
        assert case_database.query(snap, "select time_precision from source_records where src_row=7").rows == (("minute",),)
    finally:
        case_database.release(cid)
    assert withdraw(client, cid, result) == 200
    cold_reopen(database)
    assert current(client, cid)[0] == []


@pytest.mark.parametrize("heading", ["业务时间", "记账时间", "入账时间"])
@pytest.mark.parametrize("beside", ["12:34:56+08:00", "09:77:00", "00:00:00+08:00"])
def test_a_secondary_instant_cannot_supply_a_zone_or_hide_the_printed_clock(heading, beside):
    row = {"交易时间": "2026-01-01 00:00:00", heading: "2026-01-01 " + beside}
    plan = table_import.parse(payload(row), suffix=".csv", _structure_reading=True, _amount_sign=True)
    [item] = plan["records"]
    locator = {"time_evidence": item["details"]["source_time_evidence"]}
    [posted] = plan["rows"]
    assert posted.get("trade_time_utc") is None
    assert time_precision.of(posted["trade_time"], locator) == ("date_or_midnight", "2026-01-01")
    assert time_precision.midnight_columns(locator) == {1}
    assert [e["raw"] for e in json.loads(locator["time_evidence"])["values"]] == list(row.values())
