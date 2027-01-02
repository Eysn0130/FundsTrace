"""Money that came back in a row writing the payment's direction again (2026-12-24): both rows count, the second as
the money moved, where a whole ledger proves it. Only a row that names a reversal is one."""

from decimal import Decimal
import json
import random

import pytest

from app import return_interval, table_amount_sign, table_import, table_restorations
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _records

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
D, LONG = "0000SYND", "SYN-LONG-"
MARKS = {"possible_reversal_pair", "reversal_role", "reversal_note"}


def _row(clock, party, amount, flag, balance, number="", text="转账", own=A):
    return [clock if clock.startswith("2030") or not clock else f"2030-06-01 {clock}", own, party, amount, flag, balance, "CNY", number, text]


def _pads(level, count=40):
    """Plain postings out and in again that end at ``level``."""
    rows = []
    for n in range(count):
        amount, paid = 1 + n // 2, n % 2 == 0
        rows.append(_row(f"2030-05-{1 + n // 2:02d} {8 + n % 2:02d}:00:00", D, f"{amount}.00", "出" if paid else "进",
                         f"{level - amount if paid else level}.00", f"SYN-PAD-{n}"))
    return rows


def _tail(after):
    return [] if after is None else [
        _row(f"2030-06-1{n} 08:00:00", D, "1.00", "出", f"{after - 1 - n}.00", f"SYN-TAIL-{n}") for n in range(3)]


def _parse(table, headers=HEADERS):
    """{source row: (reason, (payer, payee, amount) or None, details)}"""
    plan = table_import.parse(_csv(headers, table), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: (row["payer_account"], row["payee_account"], str(row["amount"])) for row in plan["rows"]}
    return {record["source_row"]: (record["reason_code"], flows.get(record["record_no"]), record["details"])
            for record in plan["records"]}


def _read(level, *rows, after=None, pads=None, headers=HEADERS):
    """({which of the rows are pairs: their partner}, the flows of the others, details), rows counted from one."""
    before = _pads(level) if pads is None else pads
    first = len(before) + 2
    read = _parse([*before, *rows, *_tail(after)], headers)
    mine = {row - first + 1: value for row, value in read.items() if first <= row < first + len(rows)}
    return ({row: int(details["reversal_pair_row"]) - first + 1 for row, (reason, _, details) in mine.items() if reason == "reversal_pair"},
            {row: flow for row, (_, flow, _) in mine.items() if flow}, {row: details for row, (*_, details) in mine.items()})


PAID = _row("09:00:00", B, "20.00", "出", "80.00", LONG + "1")
OUT, BACK = (A, B, "20.00"), (B, A, "20.00")


def _back(clock="09:00:40", party=B, amount="20.00", flag="出", balance="100.00", number=LONG + "2", text="转账"):
    return _row(clock, party, amount, flag, balance, number, text)


# ------------------------------------------------------------------ the flag gives way

@pytest.mark.parametrize("why,row", [
    ("seconds apart", {}),
    ("with a minus", {"amount": "-20.00"}),
    ("with a minus, an hour later", {"clock": "10:00:00", "amount": "-20.00"}),
    ("one long number, an hour later", {"clock": "10:00:00", "number": LONG + "1"}),
    ("the second row names no party", {"party": ""}),
])
@pytest.mark.parametrize("text", ["转账", "退款"])
def test_money_that_came_back_counts_as_it_moved(why, row, text):
    pairs, flows, details = _read(100, PAID, _back(**row, text=text), after=100)
    assert not pairs and flows == {1: OUT, 2: BACK if row.get("party", B) else ("", A, "20.00")}, why
    assert details[2]["direction_basis"] == "source_running_balance"
    assert not MARKS & (details[1].keys() | details[2].keys())


def _long(level, count=220):
    """Plain postings out and in again that end at ``level``, a long ledger."""
    rows = []
    for n in range(count):
        amount, paid = 1 + n // 2 % 60, n % 2 == 0
        rows.append(_row(f"2030-05-{1 + n // 40:02d} {8 + n % 40 // 4:02d}:{n % 4 * 15:02d}:00", D, f"{amount}.00", "出" if paid else "进",
                         f"{level - amount if paid else level}.00", f"SYN-PAD-{n}"))
    return rows


@pytest.mark.parametrize("why,back,pads", [
    ("two minutes and a second", {"clock": "09:02:01"}, _long(100)),
    ("an hour", {"clock": "10:00:00"}, _long(100)),
    ("two days", {"clock": "2030-06-03 10:00:00"}, _long(100)),
    ("another party", {"clock": "10:00:00", "party": C}, _long(100)),
    ("the ledger is short", {"clock": "10:00:00"}, _pads(100)),
    ("one row is missing elsewhere", {"clock": "10:00:00"}, [row for n, row in enumerate(_long(100)) if n != 101]),
])
def test_a_row_only_the_balances_turn_counts_as_they_say_and_asks(why, back, pads):
    """A receipt of 40 between the two, left out of the export, reads the same however whole the ledger is: it asks
    (ruling of 2027-01-02)."""
    pairs, flows, details = _read(100, PAID, _back(**back), after=100, pads=pads)
    assert not pairs and flows == {1: OUT, 2: (back.get("party", B), A, "20.00")}, why
    assert json.loads(details[2]["amount_sign_question"])["field"] == "direction", why  # never silent


def test_what_came_back_in_seconds_needs_no_long_ledger_beside_one_that_came_back_later():
    late = [_row("11:00:00", B, "7.00", "出", "93.00"), _row("12:00:00", B, "7.00", "出", "100.00")]
    _, flows, details = _read(100, PAID, _back(), *late, after=100, pads=_long(100, 190))
    assert flows == {1: OUT, 2: BACK, 3: (A, B, "7.00"), 4: (B, A, "7.00")} and _asks(details) == {2, 4}


def test_one_amount_paid_and_returned_again_and_again_among_others_of_its_size():
    """20 and 7 go out and come back in turn, so that the balances join in more than one order: each return is still
    the only way its own row fits."""
    steps = [("09:00:00", "20.00", "80.00"), ("09:00:03", "20.00", "100.00"), ("09:11:00", "7.00", "93.00"), ("09:11:02", "7.00", "100.00"),
             ("09:13:02", "7.00", "93.00"), ("09:13:05", "7.00", "100.00"), ("14:00:00", "20.00", "80.00")]
    _, flows, _ = _read(100, *(_row(clock, B, amount, "出", balance) for clock, amount, balance in steps), after=80)
    assert [flows[n][0] for n in range(1, 8)] == [A, B, A, B, A, B, A]


def test_money_back_in_the_second_of_its_payment_needs_one_closing_order():
    """20 is paid, comes back and is paid again, the last two in one second."""
    first, back, again = (_row("09:00:00", B, "20.00", "出", "80.00"), _row("09:00:24", B, "20.00", "出", "100.00"),
                          _row("09:00:24", B, "20.00", "出", "80.00"))
    for rows in ((first, back, again), (first, again, back)):
        _, flows, _ = _read(100, *rows, after=80)
        assert [flows[n][0] for n in (1, 2, 3)] == [A, *((B, A) if rows[1] is back else (A, B))]


def test_money_back_in_the_second_of_its_payment_asks_where_two_orders_close():
    """100, 80, 100, 80, 100 in one second: which payment came back first is open, so all four count as marked and ask."""
    rows = [_row("09:00:00", B, "20.00", "出", balance, f"SYN-{n}") for n, balance in enumerate(("80.00", "100.00", "80.00", "100.00"))]
    _, flows, details = _read(100, *rows, after=100)
    assert all(flows[n] == OUT for n in (1, 2, 3, 4))
    assert all(details[n].get("amount_sign_question") for n in (2, 4)), details


def test_money_received_and_returned():
    pairs, flows, _ = _read(100, _row("09:00:00", B, "20.00", "进", "120.00"), _back(flag="进"), after=100)
    assert not pairs and flows == {1: BACK, 2: OUT}


def test_a_table_that_runs_backwards():
    read = _parse([*_pads(100), PAID, _back(), *_tail(100)][::-1])
    assert [read[row][1] for row in (6, 5)] == [OUT, BACK]


def test_another_posting_stands_between():
    pairs, flows, _ = _read(100, PAID, _row("09:00:20", C, "5.00", "出", "75.00"), _back(balance="95.00"), after=95)
    assert not pairs and flows == {1: OUT, 2: (A, C, "5.00"), 3: BACK}


def test_a_payment_tried_again_until_it_holds():
    rows = [_row(f"09:00:{5 * n:02d}", B, "20.00", "出", "80.00" if n % 2 == 0 else "100.00") for n in range(7)]
    pairs, flows, _ = _read(100, *rows, after=80)
    assert not pairs and [flows[row] for row in range(1, 8)] == [OUT, BACK, OUT, BACK, OUT, BACK, OUT]


def test_several_returns_leave_the_flags_of_their_ledger_standing():
    """Each stands against its flag; without them nothing does, and no row of the ledger waits."""
    rows, level = [], 100
    for n in range(4):
        rows += [_row(f"0{n + 1}:00:00", B, "20.00", "出", f"{level - 20}.00"), _row(f"0{n + 1}:00:30", B, "20.00", "出", f"{level}.00"),
                 _row(f"0{n + 1}:30:00", C, "3.00", "进", f"{level + 3}.00")]
        level += 3
    pairs, flows, _ = _read(100, *rows, after=level)
    assert not pairs and [flows[row] for row in sorted(flows)] == [OUT, BACK, (C, A, "3.00")] * 4


@pytest.mark.parametrize("why,rows,after", [
    ("no payment of that amount", [_back(amount="-20.00", balance="120.00", text="退款")], 120),
    ("paid by another party", [PAID, _back("10:00:00", party=C, amount="-20.00")], 100),
    ("tried again at once", [PAID, _back("09:00:00", amount="-20.00"), _row("09:00:02", B, "20.00", "出", "80.00", LONG + "3")], 80),
    ("a ledger with rows missing", [_row("07:00:00", D, "7.00", "出", "50.00"), _row("08:00:00", D, "50.00", "进", "100.00"), PAID,
                                    _back("10:00:00", amount="-20.00")], 100),
])
def test_a_minus_no_payment_of_the_ledger_bears_is_read_by_the_balances_beside_it(why, rows, after):
    """出 20.00 is denied only by a whole ledger. 出 -20.00 never said which way it moved, and nothing here writes a
    payment so: the balances on both sides of it answer."""
    facts = _facts([*_pads(100), *rows, *_tail(after)])
    row = 42 + next(n for n, cells in enumerate(rows) if cells[3].startswith("-"))
    assert table_restorations.find(facts, {}) == {("table.csv", row): "in"}, why


@pytest.mark.parametrize("why,rows,after", [
    ("no row after it", [_back(amount="-20.00", balance="120.00")], None),
    ("the next row starts elsewhere", [_back(amount="-20.00", balance="120.00")], 90),
    ("the balances read it as paid", [_back(amount="-20.00", balance="80.00")], 80),
    ("another minus was paid", [_row("08:00:00", D, "-6.00", "出", "94.00"), _back(amount="-20.00", balance="114.00")], 114),
    ("another was paid, on a day without a clock", [
        ["2030-06-01", *_row("", D, "-6.00", "出", "91.00")[1:]], _row("08:00:00", C, "3.00", "出", "97.00"),
        _row("2030-06-02 08:00:00", D, "1.00", "出", "90.00"), _back("2030-06-02 09:00:00", amount="-20.00", balance="110.00")], 110),
    ("another was paid at its moment", [
        _row("09:00:20", B, "20.00", "进", "120.00"), _row("09:10:20", C, "-20.00", "出", "100.00"),
        _back("09:10:20", amount="-20.00", balance="120.00"), _row("09:20:20", B, "20.00", "出", "100.00")], 100),
    ("one like it stands before", [_row("08:59:00", C, "3.00", "出", ""), _row("09:00:00", B, "-20.00", "出", "77.00"),
                                   _back("10:00:00", amount="-20.00", balance="97.00")], 97),
    ("a row of no known account the day before", [_row("2030-05-31 12:00:00", D, "40.00", "进", "", own=""),
                                                  _back(amount="-20.00", balance="120.00")], 120),
    ("half the ledger joins nothing", [cells for n in range(12) for cells in (
        _row(f"0{n // 2 + 1}:{n % 2 * 30:02d}:00", D, "7.00", "出", f"{300 + 40 * n}.00"),)] + [
            _row("08:00:00", D, "1.00", "出", "100.00"), _back(amount="-20.00", balance="120.00")], 120),
])
def test_a_minus_the_balances_do_not_read_waits(why, rows, after):
    assert not table_restorations.find(_facts([*_pads(100), *rows, *_tail(after)]), {}), why


def test_a_ledger_that_writes_its_payments_with_a_minus_says_nothing_by_one():
    pads = [[*row[:3], f"-{row[3]}" if row[4] == "出" else row[3], *row[4:]] for row in _pads(100)]
    assert not table_restorations.find(_facts([*pads, _back(amount="-20.00", balance="120.00"), *_tail(120)]), {})


def test_a_ledger_with_more_minuses_than_payments_without_says_nothing_by_one():
    received = [_row(f"2030-05-{n:02d} 12:00:00", D, "1.00", "进", f"{80 + n}.00") for n in range(1, 21)]
    pads = [*([row[0].replace("-05-", "-04-"), *row[1:5], f"{float(row[5]) - 20:.2f}", *row[6:]] for row in _pads(100, 12)), *received]
    returned = [_row(f"{9 + n:02d}:00:00", B, f"-{20 + n}.00", "出", f"{100 + sum(range(20, 21 + n))}.00") for n in range(12)]
    plain = sum(row[4] == "出" for row in [*pads, *_tail(100)])
    for count in (plain - 1, plain):
        rows = returned[:count]
        found = table_restorations.find(_facts([*pads, *rows, *_tail(int(float(rows[-1][5])))]), {})
        assert len(found) == (count if count < plain else 0)


def test_a_row_that_names_a_reversal_is_left_to_the_step_that_pairs_them():
    facts = _facts([*_pads(100), PAID, _back(), *_tail(100)])
    assert table_restorations.find(facts, {})
    facts[41]["reversal"] = True
    assert not table_restorations.find(facts, {})


def test_a_reversal_is_no_payment_that_came_back():
    paid = [_row("08:00:00", B, "20.00", "出", "80.00"), _row("08:10:00", B, "20.00", "出", "60.00")]
    rows = [*paid, _back("09:00:00", balance="80.00"), _back("09:00:40", balance="100.00")]
    facts = _facts([*_pads(100), *rows, *_tail(100)])
    facts[42]["reversal"] = True
    likely = {}
    # The reversal is left to its own rule. The next row joins on both sides only as received, and asks.
    assert table_restorations.find(facts, {}, likely=likely) == {("table.csv", 45): "in"} and set(likely) == {("table.csv", 45)}


def test_money_back_in_a_ledger_that_writes_its_payments_with_a_minus_was_received():
    pads, tail = ([[*row[:3], f"-{row[3]}" if row[4] == "出" else row[3], *row[4:]] for row in rows]
                  for rows in (_pads(100), _tail(100)))
    for minus in ("-", ""):
        rows = [[*PAID[:3], "-20.00", *PAID[4:]], _back(amount=f"{minus}20.00")]
        assert table_restorations.find(_facts([*pads, *rows, *tail]), {}) == {("table.csv", 43): "in"}


def test_a_payment_of_its_day_that_the_balances_have_come_after_is_not_what_came_back():
    """A date alone reads as midnight, before every clock of the day."""
    rows = [_back("08:30:00", balance="120.00"), ["2030-06-01", *PAID[1:5], "100.00", *PAID[6:]]]
    assert not table_restorations.find(_facts([*_pads(100), *rows, *_tail(100)]), {})


def test_more_comes_back_than_was_paid():
    rows = [PAID, _back(), _back("09:01:00", balance="120.00")]
    _, flows, details = _read(100, *rows, after=120)
    assert flows == {1: OUT, 2: BACK, 3: BACK} and _asks(details) == {2, 3}


def test_what_is_a_print_of_a_row():
    def facts(*cells):
        return [{"path": "t", "row": row, "cells": cell, "time": cell[0]} for row, cell in enumerate(cells, 1)]
    assert table_restorations.copies(facts("1a", "2b", "3c", "1a", "2b", "3c", "1a", "2b")) == {
        ("t", 4): 1, ("t", 5): 2, ("t", 6): 3, ("t", 7): 1, ("t", 8): 2}
    # Of one moment, or alone: a payment tried again reads so too.
    assert not table_restorations.copies(facts("1a", "1b", "1a", "1b", "2c", "3d", "2c"))


def test_a_run_of_rows_printed_again_reads_as_its_first():
    body = [*_pads(100), PAID, _back(), *_tail(100)]
    read = _parse(body * 3)
    assert [read[row + len(body) * n][1] for n in range(3) for row in (42, 43)] == [OUT, BACK] * 3


@pytest.mark.parametrize("flag", ["出", "进"])
@pytest.mark.parametrize("first", [False, True])
def test_a_reversal_of_the_same_amount_beside_it_moved_as_its_pair_did(first, flag):
    """The two rows of a reversal went out and came back, in that order: they leave no second way to read the rest."""
    def paid(clock, number):
        return _back(clock, balance="80.00", number=LONG + number)
    reversal = [paid("09:01:00", "3"), _back("09:01:30", flag=flag, number=LONG + "4", text="冲正")]
    if first:
        rows, came_back = [*reversal, paid("09:02:00", "5"), _back("09:02:40", number=LONG + "6")], {3: OUT, 4: BACK}
    else:
        rows, came_back = [PAID, _back(), *reversal], {1: OUT, 2: BACK}
    pairs, flows, _ = _read(100, *rows, after=100)
    assert pairs == ({1: 2, 2: 1} if first else {3: 4, 4: 3}) and flows == came_back


# ------------------------------------------------------------------ the flag stands

def _paying(level, count=40):
    """An export of payments alone."""
    return [_row(f"2030-05-{1 + n // 2:02d} {8 + n % 2:02d}:00:00", D, "1.00", "出", f"{level + count - 1 - n}.00", f"SYN-PAD-{n}")
            for n in range(count)]


def _received(count):
    """The same with ``count`` receipts at its end."""
    return [*_paying(100, 32), *([row[0].replace("-05-0", "-05-2"), *row[1:]] for row in _pads(100, 2 * count))]


@pytest.mark.parametrize("why,rows,options", [
    ("no row after it shows its balance", [PAID, _back()], {"after": None}),
    ("three rows are no whole ledger", [PAID, _back()], {"pads": []}),
    ("payments alone do not show what was received", [PAID, _back()], {"pads": _paying(100)}),
    ("the ledger closes as written", [PAID, _back(balance="60.00")], {"after": 60}),
    ("what came between stands in the table", [PAID, _row("09:00:20", D, "40.00", "进", "120.00"), _back()], {}),
    ("its balance is blank", [PAID, _row("09:00:20", D, "40.00", "进", ""), _back()], {}),
    ("a row of no known account stands between by the clock", [
        PAID, _back("09:01:30"), _row("09:00:20", D, "40.00", "进", "", own="")], {}),
    ("a row without a time stands elsewhere, of twice the amount", [PAID, _back(), _row("09:50:00", D, "1.00", "出", "99.00"),
                                                                    _row("", D, "40.00", "进", "")], {"after": 99}),
])
def test_what_no_whole_ledger_proves_stands_as_written(why, rows, options):
    pairs, flows, _ = _read(100, *rows, **{"after": 100, **options})
    mine = [flow for number, flow in flows.items() if rows[number - 1][3] == "20.00"]
    assert not pairs and mine == [(A, row[2], "20.00") for row in rows if row[3] == "20.00"], why


@pytest.mark.parametrize("why,rows,options,at", [
    ("nothing but the balances", [PAID, _back("10:00:00")], {}, 2),
    ("the word 退款 is no evidence", [PAID, _back("10:00:00", text="退款")], {}, 2),
    ("a counter for a number", [[*PAID[:7], "000123", "转账"], _back("10:00:00", number="000123")], {}, 2),
    ("a filler for a number", [[*PAID[:7], "0000000000", "转账"], _back("10:00:00", number="0000000000")], {}, 2),
    ("two minutes and a second", [PAID, _back("09:02:01")], {}, 2),
    ("one day without clocks", [["2030-06-01", *PAID[1:]], _row("2030-06-01", B, "20.00", "出", "100.00")], {}, 2),
    ("one number two days later", [PAID, _back("2030-06-03 09:00:00", number=LONG + "1")], {}, 2),
    ("another party", [PAID, _back(party=C)], {}, 2),
    ("nor are nineteen", [PAID, _back()], {"pads": _pads(100, 16)}, 2),
    ("nor do four receipts among them", [PAID, _back()], {"pads": _received(4)}, 2),
    ("a row is missing elsewhere", [_row("07:00:00", D, "7.00", "出", "50.00"), _row("08:00:00", D, "50.00", "进", "100.00"), PAID, _back()], {}, 4),
    ("the number of a batch", [[*PAID[:7], LONG + "7", "转账"], _row("09:30:00", C, "2.00", "出", "78.00", LONG + "7"),
                              _row("09:40:00", C, "2.00", "进", "80.00"), _back("10:00:00", number=LONG + "7")], {}, 4),
    ("the balances have it come first", [_back("09:00:00"), PAID], {"pads": _pads(80), "after": 80}, 1),
])
def test_a_row_that_joins_on_both_sides_only_the_other_way_counts_so_and_asks(why, rows, options, at):
    """``at``: the row that came back. No word, number, party or hour is needed for it (ruling of 2027-01-02)."""
    pairs, flows, details = _read(100, *rows, **{"after": 100, **options})
    for number, row in enumerate(rows, 1):
        own, other = (row[2], A) if number == at or row[4] == "进" else (A, row[2])
        assert flows[number] == (own, other, row[3]), (why, number)
    assert not pairs and _asks(details) == {at}, why


@pytest.mark.parametrize("why,change", [
    ("whether a hold took money is not known", {"doubt": "hold"}),
    ("one column writes a success and one a failure", {"doubt": "conflict"}),
    ("its clock is another", {"utc": "2030-06-01T01:00:40Z"}),
])
def test_what_the_cells_of_a_row_leave_open_stands(why, change):
    facts = _facts([*_pads(100), PAID, _back(), *_tail(100)])
    assert table_restorations.find(facts, {}) == {("table.csv", 43): "in"}
    facts[41].update(change)
    assert not table_restorations.find(facts, {}), why
    facts = _facts([*_pads(100), _back(amount="-20.00", balance="120.00"), *_tail(120)])
    assert table_restorations.find(facts, {})
    facts[40].update(change)
    assert not table_restorations.find(facts, {}), why


def test_a_status_nobody_can_read_leaves_its_row_to_the_flag_beside_a_printed_balance():
    """00 or N on every row holds none of them (the row counts): the balances prove what came back all the same.
    A row that prints no balance of its own may not have moved anything."""
    facts = _facts([*_pads(100), PAID, _back(), *_tail(100)])
    for fact in facts:
        fact["doubt"] = "status"
    assert table_restorations.find(facts, {}) == {("table.csv", 43): "in"}
    facts[41]["balance"] = None
    assert not table_restorations.find(facts, {})


def test_a_row_the_table_could_not_read_may_be_the_one_between():
    rows = [*_pads(100), PAID, _row("09:00:20", D, "40.00", "进", "120.00"), _back(), *_tail(100)]
    assert not table_restorations.find([fact for fact in _facts(rows) if fact["row"] != 43], {})
    # Beside the two it matters where rows of the table could not be placed.
    rows = [*_pads(100), _row("08:59:00", B, "40.00", "进", "540.00", own=C), PAID, _back(), *_tail(100)]
    facts = [fact for fact in _facts(rows) if fact["row"] != 42]
    assert table_restorations.find(facts, {}) == {("table.csv", 44): "in"}
    likely = {}
    assert table_restorations.find(facts, {}, unlocated={("table.csv", facts[0]["header"])}, likely=likely) and likely


def test_each_subaccount_is_a_ledger_of_its_own():
    facts = _facts([*_pads(100), PAID, _back(), *_tail(100)])
    second = [{**fact, "row": fact["row"] + 100, "sub": "2", "balance": str(Decimal(fact["balance"]) + 5000)} for fact in facts]
    both = [*({**fact, "sub": "1"} for fact in facts), *second]
    assert table_restorations.find(both, {}) == {("table.csv", 43): "in", ("table.csv", 143): "in"}


def test_a_ledger_that_shows_what_was_received_too_is_whole():
    assert _read(100, PAID, _back(), pads=_received(5), after=100)[1] == {1: OUT, 2: BACK}


@pytest.mark.parametrize("lost", [(), (11,), (11, 21, 31), (5, 11, 17, 21, 27, 31)])
def test_rows_missing_among_payments_of_one_amount_are_missed(lost):
    """20 out, 20 in, again and again: the ledger joins such rows in several ways and names no gap."""
    def turns(month, count, left_out=()):
        return [_row(f"2030-{month}-{1 + n // 2:02d} {8 + n % 2:02d}:00:00", D, "20.00", "进" if n % 2 else "出", "100.00" if n % 2 else "80.00")
                for n in range(count) if n not in left_out]
    pads = turns("05", 40, lost)
    likely = {}
    found = table_restorations.find(_facts([*pads, PAID, _back("09:01:30"), *turns("07", 4)]), {}, likely=likely)
    assert found == {("table.csv", len(pads) + 3): "in"} and set(likely) == set(found)


@pytest.mark.parametrize("moved,level", [(33, 133), (-33, 67)])
def test_a_reversal_without_its_original_breaks_no_ledger(moved, level):
    rows = [_row("08:00:00", C, "33.00", "出", f"{level}.00", text="冲正"), _row("09:00:00", B, "20.00", "出", f"{level - 20}.00", LONG + "1"),
            _back(balance=f"{level}.00")]
    assert _read(100, *rows, after=level)[1][3] == BACK


def test_a_refund_a_shop_pays_out_is_asked_about():
    """Two customers are paid back, and 40.00 received between them is missing from the export: the balances read the
    second as received, and the word proves nothing either way."""
    rows = [_row("09:00:00", B, "20.00", "出", "80.00", "", "退款"), _row("14:00:00", C, "20.00", "出", "100.00", "", "退款")]
    _, flows, details = _read(100, *rows, after=100)
    assert flows == {1: OUT, 2: (C, A, "20.00")} and _asks(details) == {2}


def test_the_balance_a_row_states_before_itself_speaks_against_a_return():
    headers = [*HEADERS[:5], "交易前余额", *HEADERS[5:]]
    def read(before, clock="09:00:40"):
        body = [*_pads(100), PAID, _back(clock), *_tail(100)]
        states = ["100.00", *(row[5] for row in body[:-1])]
        states[41] = before
        table = _parse([[*row[:5], state, *row[5:]] for row, state in zip(body, states)], headers)
        return [table[row][1] for row in (42, 43)]
    assert read("120.00") == [OUT, OUT] and read("80.00") == [OUT, BACK]
    assert read("80.00", "10:00:00") == [OUT, BACK] and read("", "10:00:00") == [OUT, BACK]


def test_a_debt_falls_with_what_is_paid():
    """A card's balance is owed: a second 出 that lowers it is no money of its holder's coming back."""
    def owed(rows):
        return [[*row[:5], f"{1000 - float(row[5]):.2f}", *row[6:]] for row in rows]
    plan = _parse(owed([*_pads(100), PAID, _back(), *_tail(100)]))
    assert plan[43][1] in {OUT, None}


def test_a_minus_the_ledger_writes_on_payments_says_nothing():
    assert table_restorations.find(_facts([*_pads(100), PAID, _back("10:00:00", amount="-20.00"), *_tail(100)]), {})
    paid = _row("2030-06-05 08:00:00", D, "-6.00", "出", "94.00")
    tail = [[*row[:5], f"{float(row[5]) - 6:.2f}", *row[6:]] for row in _tail(100)]
    assert not table_restorations.find(_facts([*_pads(100), PAID, _back("10:00:00", amount="-20.00"), paid, *tail]), {})
    # Nor one the payment bears as well, where the row before it shows no balance to read it from.
    rows = [_row("08:59:00", C, "3.00", "出", ""), _row("09:00:00", B, "-20.00", "出", "77.00", LONG + "1"),
            _back("10:00:00", amount="-20.00", balance="97.00")]
    pads = [*([row[0].replace("-05-", "-04-"), *row[1:]] for row in _pads(100, 60)), *_pads(100, 60)]
    assert not table_restorations.find(_facts([*pads, *rows, *_tail(97)]), {})
    rows[1][3] = "20.00"
    assert table_restorations.find(_facts([*pads, *rows, *_tail(97)]), {})


@pytest.mark.parametrize("flag", ["出", ""])
def test_an_income_and_an_expense_column_say_how_the_money_moved(flag):
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [[*row[:3], *((row[3], "") if row[4] == "进" else ("", row[3])), row[4] and flag and row[4], *row[5:]]
            for row in [*_pads(100), PAID, _back(), *_tail(100)]]
    facts = _facts(rows, headers)
    assert not table_restorations.find(facts, {})
    if flag:
        assert [_parse(rows, headers)[row][1] for row in (42, 43)] == [OUT, OUT]


def test_two_subaccounts_keep_two_balances():
    """A demand deposit moved whole into a time deposit of the account: nothing came back."""
    headers, card = [*HEADERS[:2], "本方卡号", *HEADERS[2:]], "6200000000000000019"
    rows = [[*row[:2], card + "_1", *row[2:]] for row in [*_pads(100), _row("09:00:00", B, "100.00", "出", "0.00", LONG + "1")]]
    rows.append([A, card])
    rows[-1] = [rows[-2][0], A, card + "_2", *_row("09:00:00", B, "100.00", "出", "100.00", LONG + "1")[2:]]
    read = _parse(rows, headers)
    assert [read[row][1] for row in (42, 43)] == [(A, B, "100.00")] * 2


# ------------------------------------------------------------------ a row that names a reversal

def test_a_reversal_without_its_original_counts_as_the_money_moved_and_is_asked_about():
    pairs, flows, details = _read(100, _back(balance="120.00", text="冲正"), after=120)
    assert not pairs and flows == {1: BACK} and details[1]["reversal_role"] == "reversal"
    # So it does where a movement of its party the other way is too far off to say it was the one.
    received = _row("08:00:00", B, "20.00", "进", "120.00")
    paid = _row("09:00:00", C, "20.00", "出", "100.00")
    pairs, flows, details = _read(100, received, paid, _back("12:00:00", balance="120.00", text="冲正"), after=120)
    assert not pairs and flows[3] == BACK and details[3]["reversal_role"] == "reversal"


NAMED = {"text": "冲正", "party": "", "balance": "80.00"}


@pytest.mark.parametrize("why,first,second,back,original", [
    ("its own number, though the other is nearer", LONG + "1", LONG + "4", {"number": LONG + "1"}, 1),
    ("the nearest where no number says", LONG + "1", LONG + "4", {"number": LONG + "9"}, 2),
])
def test_the_original_is_the_payment_of_its_number_then_the_nearest(why, first, second, back, original):
    rows = [[*PAID[:7], first, "转账"], _row("09:00:20", C, "20.00", "出", "60.00", second)]
    pairs, flows, _ = _read(100, *rows, _back(**{**NAMED, **back}), after=80)
    assert pairs == {original: 3, 3: original} and len(flows) == 1, why


@pytest.mark.parametrize("behind", [[], [_row("09:00:50", D, "20.00", "出", "100.00", LONG + "8")]])
def test_two_payments_of_one_moment_and_batch_leave_the_original_open(behind):
    batch = LONG + "7"
    rows = [[*PAID[:7], batch, "转账"], _row("09:00:00", C, "20.00", "出", "60.00", batch)]
    pairs, flows, details = _read(100, *rows, _back(**{**NAMED, "number": batch}), *behind, after=100 if behind else 80)
    assert not pairs and [flows[row] for row in (1, 2, 3)] == [OUT, (A, C, "20.00"), ("", A, "20.00")]
    assert details[3]["reversal_role"] == "reversal" and "possible_reversal_pair" in details[3]
    # A number of its own tells the one of them.
    rows[1][7] = LONG + "4"
    assert _read(100, *rows, _back(**{**NAMED, "number": batch}), *behind, after=100 if behind else 80)[0] == {1: 3, 3: 1}


# ------------------------------------------------------------------ whole tables

def test_the_import_books_both_rows(client, make_case):
    case_id = make_case("Restorations")
    _import(client, case_id, "book.csv", _csv(HEADERS, [*_pads(100), PAID, _back(), *_tail(100)]))
    assert sorted(flow for flow in _money_flows(client, case_id) if B in flow) == sorted([OUT, BACK])


@pytest.mark.parametrize("rows,left_out,seeds", [(15, .05, 60), (200, .03, 8)])
def test_random_ledgers_with_rows_left_out_turn_no_payment_in_silence(rows, left_out, seeds):
    """Small amounts, refunds among the payments, one number on many rows: a right flag that gives way is asked about."""
    for seed in range(seeds):
        chance, level, table, moment = random.Random(seed), 5000, [], 0
        for n in range(rows):
            moment += chance.choice((5, 20, 45, 400))
            amount, flag = chance.choice((10, 20, 20, 40)), chance.choice("出出进")
            level += amount if flag == "进" else -amount
            if chance.random() >= left_out:
                table.append(_row(f"2030-06-01 {moment // 3600:02d}:{moment % 3600 // 60:02d}:{moment % 60:02d}", chance.choice((B, C, "")),
                                  f"{amount}.00", flag, f"{level}.00", "" if chance.random() < .4 else f"SYN-{n:07d}",
                                  chance.choice(("转账", "转账", "退款"))))
        read = _parse(table)
        wrong = [row for row, (_, flow, details) in read.items() if flow and (flow[0] == A) != (table[row - 2][4] == "出")
                 and not details.get("amount_sign_question")]
        assert not wrong, seed


def _facts(rows, headers=HEADERS):
    """The facts of a table as decide reads them."""
    taken = []
    decide = table_amount_sign.decide

    def capture(facts, unlocated, failed, answers, no_payment, beside, *, endpoint_rows, pre_debt,
                separate_books, interval_evidence, check_offset_steps, check_region_signs):
        # These single-account fixtures consult the ordinary balance ledger
        # directly below. Never silently discard a second endpoint ledger.
        assert not endpoint_rows
        assert pre_debt is False and separate_books is True and check_offset_steps is True and check_region_signs is True
        assert isinstance(interval_evidence, return_interval.Evidence)
        assert not failed and not answers and not no_payment and not beside
        taken.extend(facts)

    try:
        table_amount_sign.decide = capture
        table_import.parse(_csv(headers, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    finally:
        table_amount_sign.decide = decide
    table_amount_sign._by_subaccount(taken)
    return taken


def _asks(details):
    return {row for row, found in details.items() if found.get("amount_sign_question")}


@pytest.mark.parametrize("days", [2, 5, 20])
def test_an_export_without_its_top_ups_asks_about_every_payment(days):
    """A receipt of 40 is missing between the two payments of each day: every one of them closes the other way. More
    than ten speak of the export, and stay as written."""
    rows = [_row(f"2030-06-{day:02d} {clock}", B, "20.00", "出", left, f"{LONG}{day}{clock[:5]}")
            for day in range(1, days + 1) for clock, left in (("09:00:00", "80.00"), ("09:30:00", "100.00"))]
    first = len(_long(100)) + 2
    read = _parse([*_long(100), *rows, _row("2030-06-28 08:00:00", D, "1.00", "出", "99.00", "SYN-T1"),
                   _row("2030-06-29 08:00:00", D, "1.00", "出", "98.00", "SYN-T2")])
    mine = [read[first + n] for n in range(len(rows))]
    assert [flow for _, flow, _ in mine] == [OUT, BACK if days <= table_restorations.ALONE else OUT] * days
    asked = sum(bool(details.get("amount_sign_question")) for *_, details in mine)
    assert asked == (days if days <= table_restorations.ALONE else 1)


@pytest.mark.parametrize("why,rows", [
    ("two orders", [("08:59:30", "20.00", "出", "80.00"), ("09:00:00", "20.00", "出", "80.00"),
                    ("09:00:00", "20.00", "进", "100.00"), ("09:00:00", "20.00", "出", "100.00")]),
    ("two sets of directions", [("09:00:00", "20.00", "进", "80.00"), ("09:00:00", "20.00", "出", "60.00"),
                                ("09:00:00", "20.00", "出", "100.00"), ("09:00:00", "20.00", "出", "80.00")]),
])
def test_rows_of_one_second_that_close_in_more_than_one_way_stay_as_marked(why, rows):
    _, flows, _ = _read(100, *(_row(clock, B, amount, flag, left, f"{LONG}{n}") for n, (clock, amount, flag, left) in enumerate(rows)),
                        after=100)
    assert [flows[n][0] == A for n in range(1, 5)] == [flag == "出" for _, _, flag, _ in rows], why


@pytest.mark.parametrize("out,back", [("出", "进"), ("进", "出")])
def test_a_payment_that_would_repeat_a_row_of_its_second_is_not_turned(out, back):
    """A receipt of 20 is missing from the second. Turned, the fourth row reads like the third printed again."""
    level = (lambda n: n) if out == "出" else (lambda n: 200 - n)
    rows = [_row(clock, party, "20.00", flag, f"{level(left)}.00", f"{LONG}{n}") for n, (clock, party, flag, left) in enumerate((
        ("09:00:05", C, out, 80), ("09:00:05", B, out, 60), ("09:00:25", C, back, 80), ("09:00:25", B, out, 80), ("09:00:45", B, back, 100)))]
    _, flows, details = _read(100, *rows, after=100, pads=_long(100))
    assert (flows[4][0] == A) is (out == "出") and _asks(details)


def test_a_balance_only_passed_through_does_not_silence_a_contradicted_row():
    rows = [_row("09:00:00", C, "20.00", "进", "120.00", LONG + "1"), _row("09:00:00", C, "20.00", "出", "100.00", LONG + "2"),
            _row("09:00:00", B, "20.00", "出", "80.00", LONG + "3"), _back(number=LONG + "4")]
    _, flows, details = _read(100, *rows, after=100, pads=_long(100))
    assert flows[4] == BACK or 4 in _asks(details)


@pytest.mark.parametrize("later", [10, 60])
def test_a_contradicted_row_asks_however_many_rows_follow_that_day(later):
    rows = [_row(f"{11 + n // 60}:{n % 60:02d}:00", D, "1.00", "进", f"{101 + n}.00", f"{LONG}9{n:03d}") for n in range(later)]
    _, flows, details = _read(100, PAID, _back("10:30:00"), *rows, pads=_long(100))
    assert flows[2] == BACK and 2 in _asks(details)


@pytest.mark.parametrize("a_day,amounts", [(100, (10, 20, 40)), (300, (7, 13, 58, 101, 333, 470, 90, 55))])
def test_days_without_a_clock_that_do_not_close_ask(a_day, amounts):
    rnd, level, rows, wrong = random.Random(3), 100000, [], 0
    for n in range(900):
        amount, flag = rnd.choice(amounts), rnd.choice("进出")
        against = n % 100 == 50
        wrong += against
        level += amount if (flag == "进") != against else -amount
        rows.append(_row(f"2030-01-{1 + n // a_day:02d}", B, f"{amount}.00", flag, f"{level}.00", f"{LONG}{n}"))
    read = _parse(rows)
    assert wrong and any(details.get("amount_sign_question") for *_, details in read.values())
    assert sum(bool(details.get("amount_sign_question")) for *_, details in read.values()) <= table_restorations.ALONE


@pytest.mark.parametrize("beside", [True, False])    # printed between them, or at the end of the table
@pytest.mark.parametrize("status", ["失败", "已撤销"])
@pytest.mark.parametrize("clock", ["09:01:30", "09:30:00"])
def test_a_failed_row_between_the_two_may_be_what_the_ledger_misses(status, clock, beside):
    """The receipt of 40 stands in the file, recorded as failed, with the balance the second payment starts from."""
    failed, count = _row("09:01:00", C, "40.00", "进", "120.00", LONG + "5"), len(_long(100))
    rows = [*_long(100), PAID, failed, _back(clock), *_tail(100)] if beside else [*_long(100), PAID, _back(clock), *_tail(100), failed]
    at = rows.index(failed)
    read = _parse([[*row, status if n == at else "成功"] for n, row in enumerate(rows)], [*HEADERS, "交易状态"])
    _, flow, details = read[count + 2 + 1 + beside]
    assert flow == OUT and details.get("amount_sign_question")


def _beside_feedback(told, clock="09:00:40", **cells):
    """How the second payment reads, and whether it asks, with a line between the two that has only the bank's answer
    and ``cells``."""
    count, answer = len(_long(100)), [cells.get(name, "") for name in HEADERS]
    rows = [*_long(100), PAID, answer, _back(clock), *_tail(100)]
    read = _parse([[*row, told if row is answer else "成功", cells.get("备用", "") if row is answer else ""] for row in rows],
                  [*HEADERS, "查询反馈结果原因", "备用"])
    assert read[count + 3][0] == "feedback_only"
    _, flow, details = read[count + 4]
    return flow, bool(details.get("amount_sign_question"))


@pytest.mark.parametrize("told", ["无交易明细", "账户无交易明细", "该账号无交易记录", "未查询到交易明细", "查询不到交易记录", "查不到明细", "该时间段内没有相关数据",
                                  "查询成功，无数据", "账号不存在"])
@pytest.mark.parametrize("own", ["", A, "0000SYNOTHER"])
def test_a_query_that_found_nothing_is_no_payment_the_ledger_misses(told, own):
    assert _beside_feedback(told, 本方账号=own) == (BACK, True)    # the flag gives way, and asks


@pytest.mark.parametrize("told", ["查询失败", "调用交易失败:查询某行交易明细失败:[6222000000000000999]"])
def test_past_a_failed_query_the_balances_say_the_way_and_the_row_asks(told):
    """It may have been about another card of the account, which received 40 in between."""
    assert _beside_feedback(told) == (BACK, True)
    assert _beside_feedback(told, "10:30:00") == (OUT, True)    # the line beside it may be the payment left out


def test_a_failed_query_is_named_in_the_question_and_changes_nothing_elsewhere():
    count, failed = len(_long(100)), ["" for _ in HEADERS]

    def read(rows):
        found = _parse([[*row, "查询失败" if row is failed else "成功"] for row in rows], [*HEADERS, "查询反馈结果原因"])
        return {row: (flow, json.loads(details.get("amount_sign_question") or "{}").get("reason", "")) for row, (_, flow, details) in found.items()}
    beside = read([*_long(100), PAID, failed, _back(), *_tail(100)])[count + 4]
    assert beside[0] == BACK and "夹着一行查询失败的答复" in beside[1]
    # The same payment and return with the line at the end of the table.
    beside = read([*_long(100), PAID, _back(), *_tail(100), failed])[count + 3]
    assert beside[0] == BACK and beside[1].startswith(table_amount_sign.TURNED_DOUBT_REASON) and "查询失败" not in beside[1]


@pytest.mark.parametrize("told", [
    "查询超限，只查询20300101至20301231的数据", "仅返回前1000条", "只返回最近1000条记录", "记录过多，已截断", "交易笔数过多，未全部显示", "部分数据未返回",
    "部分明细缺失", "数据不完整", "中间有交易未导出", "数据量过大，请分段查询", "只提供近一年交易", "超出查询期限", "历史数据请到柜台查询", "查询失败:第2页",
    "查询失败:还有数据未返回", "无", "没有", "时间不到", "没有查询", "没有查询交易", "没有全部交易", "交易失败", "交易失败:已退款", "成功", "SYN 不认识的说明"])
def test_an_answer_that_may_have_left_rows_out_keeps_the_row_as_marked(told):
    assert _beside_feedback(told) == (OUT, True)


@pytest.mark.parametrize("cells", [{"余额": "120.00"}, {"备用": "40.00"}, {"备用": "2030-06-10 09:00:20"}, {"对方账号": B}])
def test_a_line_of_feedback_that_writes_anything_else_may_be_the_payment(cells):
    assert _beside_feedback("账户无交易明细", **cells) == (OUT, True)


def test_a_long_repeated_answer_is_read_at_once():
    import time
    from app import feedback_limits
    start = time.perf_counter()
    for word in ("卡号", "证件号", "交易", "查询", "该时间段内", "无"):
        assert feedback_limits.answer(word * (118 // len(word)) + "x") is None
    assert time.perf_counter() - start < 1


@pytest.mark.parametrize("apart", [":20", ":00"])
@pytest.mark.parametrize("lost", [{100}, {50, 120, 200}])
def test_an_account_that_passes_receipts_on_in_two_halves_asks_where_one_is_missing(lost, apart):
    """The second half after a receipt left out closes only as received. It counts so and asks; every other row stands."""
    level, rows = 5000, []
    for n in range(330):
        day = f"2030-{1 + n // 28:02d}-{1 + n % 28:02d}"
        level += 1000
        if n not in lost:
            rows.append(_row(f"{day} 08:00:00", D, "1000.00", "进", f"{level}.00", f"{LONG}{n}0"))
        for clock in ("08:03:00", "08:03:20" if apart == ":20" else "08:09:00"):
            level -= 500
            rows.append(_row(f"{day} {clock}", B, "500.00", "出", f"{level}.00", f"{LONG}{n}{clock[-4:]}"))
    read = _parse(rows)
    asked = {row for row, (*_, details) in read.items() if details.get("amount_sign_question")}
    assert len(asked) == len(lost)
    assert all((read[n][1][0] == A) is (row[4] == "出" and n not in asked) for n, row in enumerate(rows, 2))


def test_the_likely_return_of_an_account_that_pays_out_in_halves_counts_as_the_balances_say_and_asks():
    """Once, the account paid a receipt of 40 out in two halves, ten minutes apart."""
    halves = [_row(clock, party, amount, flag, f"{left}.00", f"{LONG}{n}") for n, (clock, party, amount, flag, left) in enumerate((
        ("08:00:00", D, "40.00", "进", 140), ("08:10:00", C, "20.00", "出", 120), ("08:20:00", C, "20.00", "出", 100)), 50)]
    _, flows, details = _read(100, *halves, PAID, _back("09:01:14"), after=100, pads=_long(100))
    assert flows[5] == BACK and _asks(details) == {5}
    assert "已按余额变动的方向计入。按支出，本行之前的余额应为 120.00；按收入，应为 80.00" in details[5]["amount_sign_question"]
    # Later than that nothing ties the two, and the balances alone say so.
    _, flows, details = _read(100, *halves, PAID, _back("09:03:14"), after=100, pads=_long(100))
    assert flows[5] == BACK and _asks(details) == {5}


@pytest.mark.parametrize("lost", [{100}, {50, 120, 200}])
def test_a_quick_account_that_passes_receipts_on_in_halves_asks_where_one_is_missing(lost):
    """The half before the lost receipt and the one after it stand 40 seconds apart, as a payment and its return do."""
    level, rows = 5000, []
    for n in range(330):
        for second, party, amount, flag in ((0, D, 1000, "进"), (20, B, 500, "出"), (40, B, 500, "出")):
            level += amount if flag == "进" else -amount
            if second or n not in lost:
                rows.append(_row(f"{9 + n // 60:02d}:{n % 60:02d}:{second:02d}", party, f"{amount}.00", flag, f"{level}.00", f"{LONG}{n}{second:02d}"))
    read = _parse(rows)
    asked = {row for row, (*_, details) in read.items() if details.get("amount_sign_question")}
    assert len(asked) == len(lost)
    assert all((read[n][1][0] == A) is (row[4] == "出" and n not in asked) for n, row in enumerate(rows, 2))


def test_a_row_with_a_date_alone_is_held_against_the_balances_of_its_day():
    rows = [PAID, _back("2030-06-01"), _row("11:00:00", C, "5.00", "进", "105.00", LONG + "4")]
    _, flows, details = _read(100, *rows, pads=_long(100))
    assert flows[2] == OUT and 2 in _asks(details)


def test_a_ledger_without_its_receipts_asks_once():
    level, rows = 0, []
    for n in range(400):
        if not level:
            level = 20
        level -= 10
        rows.append(_row(f"2030-{1 + n // 28 % 12:02d}-{1 + n % 28:02d} 09:00:{n // 336:02d}", B, "10.00", "出", f"{level}.00", f"{LONG}{n}"))
    read = _parse(sorted(rows))
    assert all(flow == (A, B, "10.00") for _, flow, _ in read.values() if flow)
    assert sum(bool(details.get("amount_sign_question")) for *_, details in read.values()) <= 1


@pytest.mark.parametrize("a_day", [1000, 100, None])
def test_a_long_ledger_is_read_again_only_around_a_few_rows(monkeypatch, a_day):
    """Rows of one day have no order; reading a day again for each of its rows does not end."""
    rnd, [paid] = random.Random(1), _facts([PAID])
    facts, level = [], 100000
    for n in range(3000):
        amount, flag = rnd.choice((7, 13, 58, 101, 333)), rnd.choice(("in", "out"))
        level += amount if (flag == "in") != (n % 50 == 49) else -amount
        day = n // a_day if a_day else n // 288
        facts.append({**paid, "row": n + 2, "number": f"SYN-{n:09d}", "amount": f"{amount}.00", "flag": flag, "direction": flag,
                      "balance": f"{level}.00", "cells": (n,), "midnight": bool(a_day), "time": f"2030-01-{1 + day:02d} " + (
                          "00:00:00" if a_day else f"{n % 288 // 12:02d}:{n % 12 * 5:02d}:00")})
    read, rebuild = [], table_restorations.sequences.rebuild
    monkeypatch.setattr(table_restorations.sequences, "rebuild", lambda rows, **more: read.append(len(rows)) or rebuild(rows, **more))
    denied = {}
    table_restorations.find(facts, {}, contradicted=denied)
    assert sum(read) < 60 * len(facts) and len(denied) <= table_restorations.ALONE


def test_a_long_ledger_of_one_amount_looks_at_a_few_rows_before_each(monkeypatch):
    """Fees and fixed charges fill ledgers with one amount, and none of them may be what came back."""
    paid, back = _facts([PAID, _back(party=C)])
    facts = [{**(paid if n % 2 == 0 else back), "row": n + 2, "number": f"SYN-{n:09d}",
              "time": f"2030-{1 + n // 40000:02d}-{1 + n // 1440 % 28:02d}T{n // 60 % 24:02d}:{n % 60:02d}:00"} for n in range(6000)]
    looked, span = [], table_restorations._span
    monkeypatch.setattr(table_restorations, "_span", lambda fact: looked.append(1) or span(fact))
    assert not table_restorations.find(facts, {}) and len(looked) < 80 * len(facts)


@pytest.mark.parametrize("between", [False, True])
def test_a_return_right_before_a_row_of_the_strict_pairing_stays_as_written(between):
    own = [_row("2030-06-02 08:00:00", D, "1.00", "出", "99.00")] if between else []
    facts = _facts([*_pads(100), PAID, _back(), *own, _row("2030-06-03 08:00:00", D, "-5.00", "出", "104.00" if between else "105.00",
                                                          "SYN-9", "冲正"), *_tail(104 if between else 105)])
    facts[42 + between].update(strict=True, held=True, strict_claim=True)
    decided = table_amount_sign.decide(facts, set())["direction"]
    assert ((decided.get(("table.csv", 43)) or ())[:3] == ("direction", "in", "source_running_balance")) is between


@pytest.mark.parametrize("beside,reached", [("SYN-9", True), ("SYN-4", False)])
def test_the_strict_pairing_reads_its_rows_and_those_before_them_as_written(beside, reached):
    def fact(row, number, strict=False):
        return {"path": "t", "header": 1, "row": row, "own": A, "card": "", "sub": "", "currency": "CNY", "number": number, "amount": "20.00",
                "time": f"2030-06-01T09:00:{row:02d}", "strict": strict, "sign": "+", "status": "decided", "reason": None}
    facts = [fact(1, "SYN-1"), fact(2, beside), fact(3, "SYN-5"), fact(4, "SYN-6"), fact(5, "SYN-9", True)]
    assert (("t", 2) in table_amount_sign._strict_reach(facts, lambda fact: fact["strict"])) is reached


@pytest.mark.parametrize("carrier", ["csv", "zip"])
@pytest.mark.parametrize("words,original,paired", [
    ("代付失败冲正", "代付", True), ("冲正退款", "代付", True), ("冲正", "处理中", True), ("冲正", "待确认", True),
    ("代付", "代付", False), ("退款", "代付", False)])
def test_a_complete_32_column_table_reads_its_words_alike(client, make_case, carrier, words, original, paired):
    """A row that says 冲正 is one, whatever else a summary says, its original's included."""
    from test_review_direction_fixes import _raw_flows, _strict_import, _strict_pair_rows
    from test_table_cancellations import source, transaction
    rows = _strict_pair_rows(**{"摘要说明": words})
    rows[1] = transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-PAIR1",
                             "摘要说明": original})
    body, package = source(rows, path="table.csv")
    case_id = make_case(f"Restorations {carrier}")
    view, _ = _strict_import(client, case_id, carrier, body, package)
    records = _records(client, case_id, view)
    assert ({records[row]["reason_code"] for row in (3, 4)} <= {"reversal_pair", "matched_cancellation"}) is paired
    assert len(_raw_flows(client, case_id)) == (1 if paired else 3)


def test_a_reversal_whose_original_was_left_out_takes_back_no_other_row():
    """20.00 paid to B at 11:00:20 is missing from the export. Were the receipt of 09:00 what the reversal took
    back, the balance would have fallen to 50.00."""
    rows = [_row("09:00:00", B, "20.00", "进", "120.00", LONG + "1"), _row("11:00:00", C, "50.00", "出", "70.00", LONG + "2"),
            _row("11:00:40", B, "20.00", "出", "70.00", "", "冲正")]
    pairs, flows, _ = _read(100, *rows, after=70)
    assert not pairs and flows[1] == BACK


# ------------------------------------------------------------------ rows that write no direction

def _unsaid(rows, after, pads=None, change=None, unlocated=()):
    """{which of the rows that write no direction: how they moved, or None}"""
    before = _pads(100) if pads is None else pads
    facts = _facts([*before, *rows, *_tail(after)])
    if change:
        change(facts)
    read = (table_amount_sign.decide(facts, set(unlocated)) or {}).get("direction", {})
    return {n: (read.get(("table.csv", len(before) + 1 + n)) or (None, None))[1] for n, row in enumerate(rows, 1) if not row[4]}


# Two rows of one moment that the table prints the other way round: 20.00 came in, then 5.00 went out.
TURNED = [_row("09:00:00", C, "5.00", "", "115.00"), _row("09:00:00", B, "20.00", "", "120.00")]


@pytest.mark.parametrize("why,rows,after,expected", [
    ("printed in the order they moved", TURNED[::-1], 115, {1: "in", 2: "out"}),
    ("printed the other way round", TURNED, 115, {1: "out", 2: "in"}),
    ("after a row that moved nothing", [_row("08:30:00", D, "0.00", "", "100.00"), *TURNED], 115, {1: None, 2: "out", 3: "in"}),
    ("printed twice", [*TURNED, _row("10:00:00", D, "1.00", "出", "114.00"), *TURNED, _row("10:00:00", D, "1.00", "出", "114.00")],
     114, {1: "out", 2: "in", 4: "out", 5: "in"}),
    ("two places for it, one way", [_row("09:00:00", D, "5.00", "进", "100.00"), _row("09:00:00", B, "5.00", "", "95.00"),
                                    _row("09:00:00", C, "40.00", "", "135.00"), _row("09:00:00", D, "5.00", "出", "95.00")],
     135, {2: "out", 3: "in"}),
    ("after a payment that was reversed", [
        _row("08:00:00", B, "7.00", "出", "93.00", "SYN-9"), _row("08:30:00", B, "7.00", "出", "100.00", "SYN-9", "冲正"), *TURNED],
     115, {3: "out", 4: "in"}),
])
def test_a_row_without_a_direction_has_the_one_its_place_in_the_ledger_gives(why, rows, after, expected):
    assert _unsaid(rows, after) == expected, why


def _all(**cells):
    return lambda facts: [fact.update(cells) for fact in facts]


@pytest.mark.parametrize("why,rows,after,options,expected", [
    ("nothing before it", [_row("2030-04-01 09:00:00", C, "5.00", "", "100.00")], None, {"pads": []}, {1: None}),
    ("nothing after it", [_row("09:01:00", C, "20.00", "", "140.00"), _row("09:01:00", B, "20.00", "进", "120.00")], None, {}, {1: None}),
    ("a ledger with many rows missing", [*(_row(f"0{n}:00:00", D, "7.00", "出", f"{300 + 40 * n}.00") for n in range(1, 7)),
                                         _row("08:00:00", D, "1.00", "出", "100.00"), *TURNED], 115, {}, {8: "out", 9: None}),
    ("a posting missing beside it", [_row("09:00:00", B, "40.00", "", "55.00"), _row("09:00:00", C, "5.00", "", "95.00")], 75, {}, {1: "out", 2: None}),
    ("the money owed on a card", TURNED, 115, {"change": _all(card_ledger=True)}, {1: "in", 2: None}),
    ("a row of no known account", [*TURNED, _row("11:00:00", D, "40.00", "进", "", own="")], 115, {}, {1: "out", 2: None}),
    ("a row that could not be read", TURNED, 115, {"unlocated": {("table.csv", 1)}}, {1: None, 2: None}),
    ("a minus its words speak against", [TURNED[0], _row("09:00:00", B, "-20.00", "", "120.00", text="退款")], 115, {},
     {1: "out", 2: "negative_amount"}),
    # What the code means stays open. The balances of the first three rows say how each moved (100 + 3 = 103,
    # 103 - 3 = 100, 120 - 5 = 115), whatever their code; the last one stands where no row before it leaves 100.
    ("a code used both ways", [_row("08:10:00", D, "3.00", "", "103.00"), _row("08:20:00", D, "3.00", "", "100.00"), *TURNED], 115,
     {"change": lambda facts: [fact.update(code="7") for fact in facts if not fact["flag"]]},
     {1: "in", 2: "out", 3: "out", 4: None}),
])
def test_a_row_without_a_direction_waits_where_the_ledger_has_no_one_place_for_it(why, rows, after, options, expected):
    assert _unsaid(rows, after, **options) == expected, why


@pytest.mark.parametrize("why,rows,expected", [
    ("money in", [("100.00", "", "100.00"), ("30.00", "", "130.00"), ("7.00", "出", "123.00")], [None, "in"]),
    ("money out", [("100.00", "", "100.00"), ("30.00", "", "70.00"), ("7.00", "出", "63.00")], [None, "out"]),
    ("all of it out again", [("100.00", "", "100.00"), ("100.00", "", "0.00"), ("70.00", "进", "70.00")], [None, "out"]),
    ("a posting is missing after the first", [("100.00", "", "100.00"), ("30.00", "", "150.00"), ("7.00", "出", "143.00")], [None, None]),
    ("a posting is missing after the second", [("100.00", "", "100.00"), ("30.00", "", "130.00"), ("7.00", "出", "143.00")], [None, None]),
    ("two rows begin the ledger in one moment", [("60.00", "", "100.00"), ("40.00", "", "40.00")], [None, None]),
])
@pytest.mark.parametrize("turned", [False, True])
def test_the_row_after_a_first_one_without_a_direction_moves_as_the_balance_between_them_says(why, rows, expected, turned):
    """Nothing says how the first row of a ledger moved, but the balance after it is written. The table prints its rows
    in no order of their times, so that only the rebuilt ledger reads them."""
    one = len(rows) == 2
    head = [_row(f"2030-04-01 {9 if one else 9 + n:02d}:00:00", B, *row) for n, row in enumerate(rows)]
    level = 100 if one else int(Decimal(rows[-1][2]))
    rest = _pads(level)
    head = head[::-1] if turned else head
    table = [*rest[1::2], head[0], *rest[:10:2], *head[1:2], *rest[10::2], *head[2:]]
    read = (table_amount_sign.decide(_facts(table), set()) or {}).get("direction", {})
    ways = [(read.get(("table.csv", 2 + table.index(row))) or (None, None))[1] for row in sorted(head)[:2]]
    assert [way if way in {"in", "out"} else None for way in ways] == expected, why


def test_a_print_of_a_reversed_row_is_not_read_apart_from_its_copy():
    """The second print is one row of a pair: the pair stands, and the first print, which is the same posting, goes out
    with it (docs/money-contract.md, ruling of 2026-12-27; before, it was read apart). The other rows are read as before."""
    rows = [*TURNED, _row("10:00:00", D, "1.00", "出", "114.00", LONG + "3")]
    rows[0] = _row("09:00:00", C, "5.00", "", "115.00", LONG + "1")
    pairs, flows, _ = _read(100, *rows, *rows, _row("11:00:00", C, "5.00", "进", "119.00", LONG + "1", "冲正"), after=119)
    assert pairs == {1: 7, 4: 7, 7: 4} and 1 not in flows and 4 not in flows and flows[2] == flows[5] == BACK


@pytest.mark.parametrize("flags", [0, 1, 3])
def test_a_debt_that_hardly_writes_a_direction_is_not_read_as_money_held(flags):
    """5.00 paid, then 20.00 repaid, printed the other way round. The few flags all run against the balances."""
    def owed(rows):
        return [[*row[:4], "", f"{1000 - Decimal(row[5]):.2f}", *row[6:]] for row in rows]
    pads = owed([[row[0].replace("2030-05", f"2029-{month:02d}"), *row[1:]] for month in range(1, 9) for row in _pads(100)])
    for n in range(flags):
        pads[10 + 7 * n][4] = "进" if n % 2 else "出"
    facts = _facts([*pads, *owed(TURNED), *owed(_tail(115))])
    read = (table_amount_sign.decide(facts, set()) or {}).get("direction", {})
    assert read.get(("table.csv", len(pads) + 3), ("question",))[0] == "question"    # the 20.00


def test_no_row_without_a_direction_is_read_against_how_it_moved():
    """Whole ledgers, many rows of one moment, printed in any order."""
    rnd, read = random.Random(4), 0
    for _ in range(40):
        level, rows, true = 100, [], []
        for moment in range(4):
            group = []
            for _ in range(rnd.choice((1, 2, 2, 3))):
                amount, way = rnd.choice((5, 20, 20, 40)), rnd.choice(("进", "出"))
                level += amount if way == "进" else -amount
                group.append((_row(f"09:0{moment}:00", B, f"{amount}.00", way if rnd.random() < .4 else "", f"{level}.00"), way))
            rnd.shuffle(group)
            rows += [row for row, _ in group]
            true += [way for _, way in group]
        for n, way in _unsaid(rows, level).items():
            assert way in (None, {"进": "in", "出": "out"}[true[n - 1]]), rows
            read += way is not None
    assert read > 100


def test_a_ledger_whose_flags_are_in_doubt_tells_no_blank_row():
    """More flags than not against the balances of a debt: two rows of one moment, printed the other way round, wait."""
    balance, rows = 1000, []
    for day, (way, amount) in enumerate([("出", 10), ("出", 20), ("进", 30), ("出", 50), ("进", 20)] * 4):
        balance += -amount if way == "进" else amount
        written = way if day % 10 >= 6 else {"进": "出", "出": "进"}[way]
        rows.append(_row(f"2030-05-{1 + day:02d} 09:00:00", B, f"{amount}.00", written, f"{balance}.00", f"SYN-{day}"))
    first, second = balance + 5, balance + 5 - 40
    rows += [_row("2030-05-21 09:00:00", B, "40.00", "", f"{second}.00", "SYN-40"),
             _row("2030-05-21 09:00:00", B, "5.00", "", f"{first}.00", "SYN-5")]
    for day in range(3):
        second += day + 1
        rows.append(_row(f"2030-05-{22 + day:02d} 09:00:00", B, f"{day + 1}.00", "进", f"{second}.00", f"SYN-9{day}"))
    facts = _facts(rows)
    assert [verdict for _, _, verdict, _ in table_amount_sign.flagged_books(facts)] == ["question"]
    outcome = table_amount_sign.decide(facts, set())["direction"].get(("table.csv", 23))
    assert outcome is None or outcome[0] == "question"
