"""Read-only evidence tools of the trace review steps on synthetic records (2+1)."""
from datetime import datetime

import pytest

from app import analysis_snapshot, db
from app.services.decisions import evidence, evidence_trace
from app.services.decisions.evidence_pair import ArgumentError, Record
from app.services.decisions.evidence_trace import Ledger, window_outflows
from test_ledger_mirror_pairs import ledger
from test_cross_source_support import register


def _row(id, way, stamp, amount, *, day_only=False, counterpart="SYN-C", balance=None):
    return Record(id=id, side="payee" if way == "in" else "payer", way=way, account="SYN-B", counterpart=counterpart,
                  time=stamp, day_only=day_only, utc=False, amount=amount, currency="CNY", balance=balance,
                  source=("S", int(id)))


_IN = _row("1", "in", datetime(2026, 1, 1, 10), "100.00", counterpart="SYN-A")
_LEDGER = Ledger(_IN, (
    _row("0", "out", datetime(2026, 1, 1, 9), "7.00"),
    _IN,
    _row("2", "out", datetime(2026, 1, 1, 10), "30.00"),
    _row("3", "out", datetime(2026, 1, 1), "100.00", day_only=True),
    _row("4", "in", datetime(2026, 1, 2, 8), "50.00"),
    _row("5", "out", datetime(2026, 1, 3, 9), "100.00", counterpart="SYN-D", balance="20.00"),
    _row("6", "out", datetime(2026, 1, 6, 9), "1.00"),
))


def test_window_outflows_list_the_outflows_in_order_and_count_the_arrivals_between():
    day = window_outflows(_LEDGER, "day")
    three = window_outflows(_LEDGER, "3days")

    assert day.text == ('"SYN-B"于2026-01-01 10:00:00收100.00CNY（来自"SYN-A"），当天本账本流出2笔（其中与收入同额1笔），'
                        '其间另有收入0笔：2026-01-01 10:00:00 出30.00CNY（同一时刻） 去向"SYN-C"；'
                        '2026-01-01（仅日期） 出100.00CNY（仅日期，先后不定） 去向"SYN-C"。')
    assert three.numbers == {"outflows": 3, "equal_amount": 2, "other_arrivals": 1, "order_unknown": 1,
                             "same_instant": 1, "listed": 3}
    assert three.cited == (("S", 1), ("S", 2), ("S", 3), ("S", 5))
    assert window_outflows(_LEDGER, "7days").numbers["outflows"] == 4


def test_a_wrong_window_gets_one_actionable_line():
    for target in ({}, {"window": "week"}):
        with pytest.raises(ArgumentError) as raised:
            evidence_trace.check("window_outflows", target)
        assert str(raised.value) in ("window_outflows 的参数须正好是：window。", "window 须是 day、3days、7days 之一。")
    assert evidence_trace.schema("window_outflows")["properties"]["window"]["enum"] == ["day", "3days", "7days"]


def test_a_bound_arrival_reads_its_ledger_from_the_case(client, make_case):
    cid = make_case("Synthetic trace window")
    register(client, cid, ledger("b.csv", [
        "2026-01-01 10:00:00,SYN-B-0002,SYN-A-0001,贷,100.00,600.00",
        "2026-01-01 11:00:00,SYN-B-0002,SYN-C-0003,借,100.00,500.00",
        "2026-01-05 11:00:00,SYN-B-0002,SYN-C-0003,借,1.00,499.00"]))
    rows = db.q_raw("select id,payee_account,self_account from effective_flows where case_id=? order by trade_time",
                    [cid])
    revision = analysis_snapshot.revision(cid)
    binding = {"case_id": cid, "anchor_id": str(rows[0]["id"]), "analysis_revision": revision}

    found = evidence_trace.TOOLS["window_outflows"].run(binding, {"window": "3days"})

    assert found.numbers["outflows"] == 1 and found.numbers["equal_amount"] == 1, found.text
    assert found == evidence_trace.TOOLS["window_outflows"].run(binding, {"window": "3days"})
    with pytest.raises(evidence.Unavailable) as raised:
        evidence_trace.TOOLS["window_outflows"].run({**binding, "anchor_id": str(rows[1]["id"])}, {"window": "day"})
    assert raised.value.args == ("not_an_arrival",)
    with pytest.raises(evidence.Unavailable) as raised:
        evidence_trace.TOOLS["window_outflows"].run({**binding, "analysis_revision": "0" * 32}, {"window": "day"})
    assert raised.value.args == ("stale",)
