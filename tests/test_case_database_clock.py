"""The registered transaction clocks must agree in case queries and drill-down."""
import json

import pytest

from app.services import case_database
from test_case_database_drill import _ask, _financial_tools, _lines
from test_source_time_roles import payload


COMPACT = "20260101123400"
STAMP = "2026-01-01 12:34:00"
FRACTION = STAMP + ".000"


@pytest.mark.parametrize("columns,precision", [
    ({"交易时间": COMPACT}, "second"),
    ({"交易时间": FRACTION}, "fraction"),
    ({"交易时间": COMPACT, "交易日期时间": COMPACT}, "second"),
    ({"交易日期时间": COMPACT, "交易时间": COMPACT}, "second"),
    ({"交易时间": FRACTION, "交易日期时间": FRACTION}, "fraction"),
    ({"交易日期时间": FRACTION, "交易时间": FRACTION}, "fraction"),
    ({"交易时间": "2026-01-01 12:34", "交易日期时间": COMPACT, "业务时间": FRACTION}, "second"),
    ({"业务时间": FRACTION, "交易日期时间": COMPACT, "交易时间": "2026-01-01 12:34"}, "second"),
    ({"交易时间": STAMP, "交易日期时间": FRACTION}, "fraction"),
    ({"交易日期时间": FRACTION, "交易时间": STAMP}, "fraction"),
])
def test_registered_clock_precision(client, make_case, columns, precision):
    cid = make_case()
    try:
        tools = _financial_tools(client, cid, "roles.csv", payload(columns).decode())
        records = _ask(tools, "query", sql="select disposition,reason_code,source_time,time_precision from source_records")
        summary = _ask(tools, "summary", sql="select flow_no from ledger_rows where amount=10.01", by="currency")
        group, = _lines(summary)
        assert group.split(" | ")[1:] == ["CNY", "1", "10.01", "1", "10.01", "1", "0", "0"]
        detail = _ask(tools, "drill", handle=group.split()[0])
        line, = _lines(detail)
        fields = dict(zip(detail.splitlines()[0].split(" | "), line.split(" | "), strict=True))
        original = json.loads(_ask(tools, "drill", handle=fields["handle"]))
        assert original["物理行"] == 2
        assert original["列号、原表头、原值"][:len(columns)] == [
            [i, name, value] for i, (name, value) in enumerate(columns.items(), 1)]
        assert (fields["time"], fields["amount"], fields["source_time"]) == (STAMP, "10.01", STAMP)
        assert (_lines(records), fields["time_precision"]) == (
            [f"imported | transaction_valid | {STAMP} | {precision}"], precision)
    finally:
        case_database.release(cid)
