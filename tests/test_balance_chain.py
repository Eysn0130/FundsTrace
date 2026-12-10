"""An ordinary running balance proves book continuity where the chain closes.

Synthetic single-ledger statements only. Every expected share below follows by
hand from the stated rows (opening, credits, debits); none is read from the
product. A closed balance chain (previous balance ± this row's amount = this
row's balance, in forward or reverse physical order) makes each balance in the
segment the post-transaction book balance and the row order its posting order.
"""
from datetime import datetime
from decimal import Decimal

import pytest

from app import balance_chain
from test_feedback_import_api import complete

OWN = "0000000011112222"
HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,{balance},币种\n"


def statement(rows, balance="余额"):
    lines = [HEADER.format(balance=balance)]
    for stamp, counterparty, direction, amount, written in rows:
        lines.append(f"{stamp},{OWN},张三,{counterparty},李四,{direction},{amount},{written},CNY\n")
    return "".join(lines).encode()


def imported(client, cid, content, filename="synthetic-statement.csv"):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (filename, content)})
    assert response.status_code == 200, response.text
    view = response.json()
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    return view, {(row["payer_account"], row["payee_account"]): row for row in flows}


# Opening 0.00: +100 (source), +50, -120, -20, +5.
LEDGER = [("2026-03-01 09:00:00", "SYN-EXT1", "收", "100.00", "100.00"),
          ("2026-03-01 09:10:00", "SYN-EXT2", "收", "50.00", "150.00"),
          ("2026-03-01 09:20:00", "SYN-OUT1", "付", "120.00", "30.00"),
          ("2026-03-01 09:30:00", "SYN-OUT2", "付", "20.00", "10.00"),
          ("2026-03-01 09:40:00", "SYN-EXT3", "收", "5.00", "15.00")]


def principal(client, cid, source, targets, start="2026-03-01T00:00:00", end="2026-03-01T23:59:59"):
    response = client.post("/api/analysis/principal", json={
        "case_id": str(cid), "account": OWN, "currency": "CNY", "start": start, "end": end,
        "source_flow_id": source["id"], "target_flow_ids": [row["id"] for row in targets]})
    assert response.status_code == 200, response.text
    return response.json()


def shares(value):
    return [(target["amount"], target["min"], target["max"], target["fifo"]) for target in value["targets"]]


@pytest.mark.parametrize("heading", ["余额", "交易余额", "账户余额", "交易后余额"])
@pytest.mark.parametrize("reverse", [False, True])
def test_closed_ordinary_balance_chain_gives_a_principal_interval(client, make_case, heading, reverse):
    cid = make_case("Synthetic ordinary balance chain")
    _, flows = imported(client, cid, statement(LEDGER[::-1] if reverse else LEDGER, heading))
    source = flows[("SYN-EXT1", OWN)]
    value = principal(client, cid, source, [flows[(OWN, "SYN-OUT1")], flows[(OWN, "SYN-OUT2")]])
    assert value["status"] == "ok", value
    assert value["conditions"]["opening_balance"] == "0.00"
    assert value["conditions"]["balance_kind"] == "post_book"
    # -120 draws on 100 source + 50 other: at least 70, at most 100; FIFO 100.
    # -20 then leaves at most 30 of which 0..20 can be source; FIFO takes the other 30.
    assert shares(value) == [("120.00", "70.00", "100.00", "100.00"), ("20.00", "0.00", "20.00", "0.00")]
    kind = next(item for item in value["assessment"] if item["condition"] == "balance_kind")
    assert kind["status"] == "established" and kind["kind"] == "balance_chain"


@pytest.mark.parametrize("reverse", [False, True])
def test_a_broken_row_splits_the_chain_and_each_side_stands_on_its_own(client, make_case, reverse):
    cid = make_case("Synthetic broken balance chain")
    rows = list(LEDGER)
    rows[2] = (*rows[2][:4], "31.00")  # the third balance no longer closes either side
    _, flows = imported(client, cid, statement(rows[::-1] if reverse else rows))
    source, first_out, second_out = flows[("SYN-EXT1", OWN)], flows[(OWN, "SYN-OUT1")], flows[(OWN, "SYN-OUT2")]
    # The amount at the break is still counted; the later segment re-anchors the book.
    whole = principal(client, cid, source, [first_out, second_out])
    assert whole["status"] == "ok", whole
    assert whole["conditions"]["opening_balance"] == "0.00"
    assert shares(whole) == [("120.00", "70.00", "100.00", "100.00"), ("20.00", "0.00", "20.00", "0.00")]
    # The broken row proves nothing about its balance: it cannot anchor an opening.
    broken = principal(client, cid, flows[("SYN-EXT3", OWN)], [second_out], start="2026-03-01T09:20:00")
    assert broken["status"] == "unknown" and "opening_balance_unknown" in broken["reasons"], broken
    # The segment after the break stands on its own: 10.00 + 20.00 before its first row.
    later = principal(client, cid, flows[("SYN-EXT3", OWN)], [second_out], start="2026-03-01T09:30:00")
    assert later["status"] == "ok", later
    assert later["conditions"]["opening_balance"] == "30.00"
    assert shares(later) == [("20.00", "0.00", "0.00", "0.00")]


@pytest.mark.parametrize("heading,balances", [
    ("可用余额", ["100.00", "150.00", "30.00", "10.00", "15.00"]),
    # An ordinary heading whose values never close (held funds, say) proves nothing.
    ("余额", ["100.00", "140.00", "25.00", "3.00", "9.00"]),
])
def test_available_or_unclosed_balances_stay_unknown(client, make_case, heading, balances):
    cid = make_case("Synthetic unproved balance")
    rows = [(*row[:4], written) for row, written in zip(LEDGER, balances)]
    _, flows = imported(client, cid, statement(rows, heading))
    value = principal(client, cid, flows[("SYN-EXT1", OWN)], [flows[(OWN, "SYN-OUT1")]])
    assert value["status"] == "unknown" and value["targets"] == []
    assert "opening_balance_unknown" in value["reasons"]
    assert value["conditions"]["balance_kind"] == "unknown"


def tied(credit_first):
    # One second holds the X credit and the Z debit; the balances decide which posted first.
    seed = ("2026-03-02 09:00:00", "SYN-SEED", "收", "50.00", "50.00")
    if credit_first:
        return [seed, ("2026-03-02 10:00:00", "SYN-X", "收", "100.00", "150.00"),
                ("2026-03-02 10:00:00", "SYN-Z", "付", "100.00", "50.00")]
    return [seed, ("2026-03-02 10:00:00", "SYN-Z", "付", "30.00", "20.00"),
            ("2026-03-02 10:00:00", "SYN-X", "收", "30.00", "50.00")]


@pytest.mark.parametrize("credit_first", [True, False])
@pytest.mark.parametrize("reverse", [False, True])
def test_same_second_legs_follow_the_chain_posting_order(client, make_case, credit_first, reverse):
    cid = make_case("Synthetic same-second chain order")
    rows = tied(credit_first)
    _, flows = imported(client, cid, statement(rows[::-1] if reverse else rows))
    response = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-X", "dst": "SYN-Z", "order": "time"})
    assert response.status_code == 200, response.text
    [path] = response.json()["paths"]
    assert path["temporal_status"] == ("continuous" if credit_first else "reversed"), path
    if credit_first:
        # Without a source posting order this tie would block the principal model.
        value = principal(client, cid, flows[("SYN-X", OWN)], [flows[(OWN, "SYN-Z")]],
                          start="2026-03-02T00:00:00", end="2026-03-02T23:59:59")
        assert value["status"] == "ok", value
        assert value["conditions"]["opening_balance"] == "0.00"
        # 50 other + 100 source, then -100: at least 50, at most 100; FIFO 50.
        assert shares(value) == [("100.00", "50.00", "100.00", "50.00")]


def test_a_tie_across_a_break_stays_unordered(client, make_case):
    cid = make_case("Synthetic tie across a break")
    rows = tied(True)
    rows[2] = (*rows[2][:4], "49.00")  # the debit's balance no longer follows the credit
    imported(client, cid, statement(rows))
    response = client.post("/api/analysis/paths", json={"case_id": cid, "src": "SYN-X", "dst": "SYN-Z", "order": "time"})
    assert response.status_code == 200, response.text
    [path] = response.json()["paths"]
    assert path["temporal_status"] == "unknown"


def entries(*rows, clocks=None):
    return [balance_chain.Entry(None if balance is None else Decimal(balance), tuple(map(Decimal, moves)),
                                clocks[index] if clocks else None)
            for index, (balance, moves) in enumerate(rows)]


def test_shared_chain_proves_open_directions_and_splits_at_breaks():
    """The pure API other import rules call (direction step 3, numeric codes, F13)."""
    # Only the magnitudes are written: the closing balances decide each sign.
    chain = balance_chain.analyse(entries(("100.00", ("100", "-100")), ("150.00", ("50", "-50")),
                                          ("30.00", ("120", "-120")), ("31.00", ("1", "-1")),
                                          ("11.00", ("20", "-20"))))
    assert chain.order == ("forward",) * 5
    assert chain.movement == (None, Decimal("50"), Decimal("-120"), Decimal("1"), Decimal("-20"))
    assert (chain.segment, chain.rank, chain.breaks) == ((0, 0, 0, 0, 0), (1, 2, 3, 4, 5), ())
    assert [chain.closes(index) for index in range(5)] == [False, True, True, True, True]
    broken = balance_chain.analyse(entries(("100.00", ("100",)), ("150.00", ("50",)), ("31.00", ("-120",)),
                                           ("10.00", ("-20",)), ("15.00", ("5",))))
    assert broken.breaks == (2, 3) and broken.segment == (0, 0, None, 1, 1)
    # Each side of the break stands on its own: one exact one-way link proves
    # its later row; the row at the break and each first row prove nothing.
    assert broken.movement == (None, Decimal("50"), None, None, Decimal("5"))
    assert [broken.closes(index) for index in range(5)] == [False, False, False, False, True]


def test_each_segment_needs_its_own_one_way_link():
    """B2: 300/1300, 50/1350, then a break, then 200/950 → 200/1150 closes both ways."""
    chain = balance_chain.analyse(entries(("1300.00", ("300", "-300")), ("1350.00", ("50", "-50")),
                                          ("950.00", ("200", "-200")), ("1150.00", ("200", "-200"))))
    assert chain.breaks == (2,)
    assert chain.order == ("forward", "forward", None, None)
    assert chain.segment[2:] == (None, None) and chain.movement == (None, Decimal("50"), None, None)
    # Only links that close both ways: nothing is proved, but the breaks still read.
    alternating = balance_chain.analyse(entries(("100.00", ("100",)), ("0.00", ("-100",)), ("100.00", ("100",)),
                                                ("0.00", ("-100",)), ("5.00", ("1",))))
    assert alternating.order == (None,) * 5 and alternating.segment == (None,) * 5
    assert alternating.breaks == (4,)


def test_a_pending_row_breaks_the_chain_in_its_place():
    """B1 and N2: a pending row keeps its place; only a readable one is compared."""
    # Its account and amount read (±200): it is compared, so 800 → 900 closes
    # forward only and proves the third row (+100), though it is never adopted.
    readable = balance_chain.analyse(entries(("1000.00", ("500", "-500")), ("800.00", ("200", "-200")),
                                             ("900.00", ("100", "-100")), ("950.00", ("50", "-50"))))
    assert readable.movement[2:] == (Decimal("100"), Decimal("50")) and readable.breaks == ()
    # Unreadable: it only breaks both its links and is never a starting point.
    unreadable = balance_chain.analyse(entries(("1000.00", ("500", "-500")), ("800.00", ()),
                                               ("900.00", ("100", "-100")), ("950.00", ("50", "-50"))))
    assert unreadable.breaks == (1, 2) and unreadable.segment == (None, None, 0, 0)
    assert unreadable.movement == (None, None, None, Decimal("50"))


def test_shared_chain_needs_one_orientation_and_respects_clocks():
    # +100 then -100 closes in both orders: nothing tells which posted first.
    assert balance_chain.analyse(entries(("100.00", ("100",)), ("0.00", ("-100",)))).order == (None, None)
    day = datetime(2026, 3, 1)
    wall = lambda hour, day_only=False: ("wall", day.replace(hour=hour), day_only)
    # The clock settles it: the later row posted after the earlier one.
    timed = balance_chain.analyse(entries(("100.00", ("100",)), ("0.00", ("-100",)), clocks=[wall(9), wall(10)]))
    assert (timed.order, timed.rank) == (("forward", "forward"), (1, 2))
    # A link against the clock never closes; a date-only row compares by date.
    assert balance_chain.analyse(entries(("100.00", ("100",)), ("150.00", ("50",)),
                                         clocks=[wall(10), wall(9)])).order == (None, None)
    dated = balance_chain.analyse(entries(("100.00", ("100",)), ("150.00", ("50",)),
                                          clocks=[wall(10), wall(0, True)]))
    assert dated.order == ("forward", "forward") and dated.segment == (0, 0)
    # Mid 3: a date-only row cannot carry a later-posted 09:00 past a 10:00.
    split = balance_chain.analyse(entries(("100.00", ("100",)), ("150.00", ("50",)), ("120.00", ("-30",)),
                                          clocks=[wall(10), wall(0, True), wall(9)]))
    assert split.segment == (0, 0, None) and split.breaks == (2,)
    assert balance_chain.eligible_heading("余额") and balance_chain.eligible_heading("交易后余额")
    assert not any(balance_chain.eligible_heading(heading) for heading in (
        "可用余额", "账户可用余额", "可用余额(元)", "可动用余额", "可取余额", "Avail Bal", "Available Balance"))
@pytest.mark.parametrize("third", [False, True])
def test_i02_an_unwritten_direction_follows_the_balance_difference(client, make_case, third):
    """Acceptance I02: six supervision fields, no direction column, dates only.

    1100.10 → 1074.65 closes, to the cent, only as a debit of 25.45: the second
    row is out 25.45 (D4 step 3; one exact link, hidden-row coincidence
    accepted). Nothing precedes the first row: it waits in place with its
    reason, never guessed. A third row closing on (1064.65) is out 10.00 too.
    """
    cid = make_case("Synthetic six-field supervision ledger")
    content = ("\ufeff客户账号,交易日期,交易金额,余额,对方户名,摘要备注\r\n"
               "FICT-INV-SELF,2025-01-03,100.10,1100.10,合成甲户,合成测试\r\n"
               "FICT-INV-SELF,2025-01-03,25.45,1074.65,合成乙户,合成测试\r\n"
               + ("FICT-INV-SELF,2025-01-03,10.00,1064.65,合成丙户,合成测试\r\n" if third else "")).encode()
    view, _ = imported(client, cid, content, "synthetic-six-fields.csv")
    summary = view["table_summary"]
    records = {row["source_row"]: row for row in
               client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]}
    assert (records[2]["disposition"], records[2]["reason_code"], records[2]["flow_id"]) == (
        "unresolved", "missing_direction", None)
    assert records[2]["details"]["reason"]
    expected = [("FICT-INV-SELF", "合成乙户", "25.45", "1074.65")]
    if third:
        expected.insert(0, ("FICT-INV-SELF", "合成丙户", "10.00", "1064.65"))
    assert (summary["accepted"], summary["unresolved"]) == (len(expected), 1)
    assert summary["currency_totals"] == {"CNY": "35.45" if third else "25.45"}
    listed = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    assert sorted((flow["payer_account"], flow["payee_name"], flow["amount"], flow["balance"]) for flow in listed) == expected
    assert records[3]["disposition"] == "imported" and records[3]["details"]["direction_basis"] == "source_running_balance"
    # The amount-sign reading's step 4 reads the shared chain (T3 on S0).
    from app import table_amount_sign
    assert records[3]["details"]["sign_convention"] == table_amount_sign.RUNNING_CONVENTION
    # The recorded basis travels with a case package and restores the same facts.
    from app import case_packages
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    again = client.get(f"/api/v1/cases/{restored}/flows", params={"granularity": "observations"}).json()["items"]
    assert sorted((row["payer_account"], row["amount"]) for row in again) == sorted(
        (payer, amount) for payer, _, amount, _ in expected)
