"""A text PDF is asked about like any other original: totals, clocks and the way back to its cells. Invented data."""
from collections import defaultdict
from decimal import Decimal
import json
import re

import pytest

from app import analysis_snapshot
from app.services import canvas_flows, canvas_sums, case_database
from test_case_database_drill import _ask, _lines, _tools
from test_pdf_bank_import import OTHER, entries
from test_pdf_bank_lifecycle import committed, ledger_bytes


@pytest.mark.parametrize("chosen", [-1, 0])
def test_a_text_pdf_is_counted_and_opened_like_any_other_original(client, database, make_case, chosen):
    cid = make_case("Synthetic PDF ledger")
    committed(client, cid, ledger_bytes())
    ids = [row["id"] for row in database.q_raw("select id from flows where case_id=?", [cid])]
    written = entries(20)
    printed = {True: sum(cents for _time, cents, _balance in written if cents > 0),
               False: sum(-cents for _time, cents, _balance in written if cents < 0)}
    try:
        snap = case_database.snapshot(cid)
        rows = case_database.query(snap, "select time, amount, currency from ledger_rows").rows
        assert sorted(rows) == sorted(
            (time, Decimal(abs(cents)) / 100, "CNY") for time, cents, _balance in written)
        # What the canvas counts, by who paid: the other side is one and the same account throughout.
        totals = defaultdict(int)
        for one in canvas_sums.edges(snap):
            assert one.currency == "CNY" and OTHER in one.payer + one.payee
            totals[OTHER in one.payer] += int(one.amount * 100)
        assert totals == printed
        clocks = case_database.query(snap, "select source_time from source_records where disposition='imported'").rows
        assert sorted(clocks) == sorted((time,) for time, _cents, _balance in written)

        places = canvas_flows.located(cid, case_database.query(snap, "select source_id, record_no from ledger_rows").rows)
        assert len(set(places.values())) == len(written) and all(
            re.fullmatch(r"流水\.pdf 第 \d+ 页第 \d+ 笔", one) for one in places.values())
        tools = _tools({"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "record_ids": ids})
        _ask(tools, "schema")
        time, cents, balance = written[chosen]
        summary = _ask(tools, "summary", sql=f"select flow_no from ledger_rows where amount={abs(cents) / 100:.2f}", by="currency")
        group, = _lines(summary)
        line, = _lines(_ask(tools, "drill", handle=group.split()[0]))
        original = json.loads(_ask(tools, "drill", handle=line.split()[0]))
        # The cells of the printed line itself; those of the counterparty are never handed on.
        assert original["列号、原表头、原值"] == [
            [1, "交易日期", time.strftime("%Y%m%d")], [2, "交易时间", time.strftime("%H%M%S")],
            [4, "交易金额", f"{cents / 100:+,.2f}"], [5, "本次余额", f"{balance / 100:,.2f}"]]
    finally:
        case_database.release(cid)
