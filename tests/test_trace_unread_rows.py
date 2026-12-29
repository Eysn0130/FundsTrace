"""Rows whose amount nobody can read, beside a receipt spent whole: 100.00 at 09:00, out 100.00 at 11:00, balance 0.00.

Two of them that took 50.00 out and brought 50.00 back leave only half of the payment certain. They are left out only
where both their clocks and their lines, in the print direction of the table, place them after the payment."""
from datetime import datetime

import pytest

from test_proven_destinations import A, B, C, E, graph, imported, rows_by, trace
from test_trace_retained_balance import _dated_book, _step

BEFORE = [("2026-05-25 07:00:00", E, "进", "3.00", "3.00"), ("2026-05-25 08:00:00", E, "出", "3.00", "0.00")]
CAME = ("2026-05-25 09:00:00", B, "进", "100.00", "100.00")
PAID = ("2026-05-25 11:00:00", C, "出", "100.00", "0.00")
END = ("2026-05-28 09:00:00", E, "进", "5.00", "5.00")


def unread(first, second=None, balances=("50.00", "100.00")):
    """A withdrawal and, with a second stamp, a deposit. The amounts are marks the book writes over."""
    rows = [(first, E, "出", "7771.00", balances[0])]
    return rows + ([(second, E, "进", "7772.00", balances[1])] if second else [])


def told(client, make_case, printed, *, balances=True):
    cid = make_case("SYN unread rows")
    lines = []
    for line in _dated_book(*printed).decode().split("\n"):
        if "777" in line:
            line = line.replace("7771.00", "7x1").replace("7772.00", "7x2")
            line = line if balances else line.rsplit(",", 1)[0] + ","
        lines.append(line)
    imported(client, cid, "\n".join(lines).encode(), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    detail = trace(client, cid, anchor)
    return cid, anchor, len(detail["picked_ids"]), bool(graph(client, cid)["trace_pending"])


DAY = "2026-05-25 "
LATER = DAY + "14:00:00", DAY + "14:30:00"


@pytest.mark.parametrize("balances", [True, False], ids=["balances", "no_balances"])
@pytest.mark.parametrize("printed", [
    [*BEFORE, CAME, *unread(DAY + "10:00:00", DAY + "10:30:00"), PAID, END],
    [*BEFORE, CAME, *unread(*LATER), PAID, END],
    [*BEFORE, CAME, *unread("2026-05-26 14:00:00", "2026-05-26 14:30:00"), PAID, END],
    [*BEFORE, CAME, *unread(DAY + "11:00:20", DAY + "11:00:40"), PAID, END],
    [*BEFORE, CAME, *unread("2026-05-25", "2026-05-25"), PAID, END],
    # Newest first: past the payment is above it. Below it they stand between, or before the receipt.
    [END, PAID, *reversed(unread(*LATER)), CAME, *reversed(BEFORE)],
    [*BEFORE, *unread(*LATER), CAME, PAID, END],
    [END, PAID, CAME, *reversed(unread(*LATER)), *reversed(BEFORE)],
    # Printed in no order of time: its lines tell nothing.
    [BEFORE[1], BEFORE[0], CAME, PAID, *unread(*LATER, ("50.00", "0.00")), END],
], ids=["between", "later_printed_between", "next_day_printed_between", "same_minute_between", "days_between",
        "newest_first_between", "later_printed_before", "newest_first_before", "no_order"])
def test_unread_rows_that_may_stand_before_the_payment_leave_it_open(client, make_case, printed, balances):
    _, _, drawn, dot = told(client, make_case, printed, balances=balances)
    assert (drawn, dot) == (0, True)


@pytest.mark.parametrize("balances", [True, False], ids=["balances", "no_balances"])
@pytest.mark.parametrize("printed", [
    [*BEFORE, CAME, PAID, *unread(*LATER, ("-50.00", "0.00")), END],
    [END, *reversed(unread(*LATER, ("-50.00", "0.00"))), PAID, CAME, *reversed(BEFORE)],
    # The file prints the receipt and the payment one right after the other: its order places these after both.
    [*BEFORE, CAME, PAID, *unread(DAY + "11:00:20", DAY + "11:00:40", ("50.00", "0.00")), END],
    [*BEFORE, CAME, PAID, *unread("2026-05-25", "2026-05-25", ("50.00", "0.00")), END],
    [END, *BEFORE, CAME, PAID, *unread(*LATER, ("50.00", "0.00"))],
    # What a later row prints changes nothing before it: neither another balance, nor the one the account had between.
    [*BEFORE, CAME, PAID, *unread(LATER[0], balances=("999.00",)), END],
    [*BEFORE, CAME, PAID, *unread(LATER[0], balances=("50.00",)), END],
], ids=["after", "newest_first_after", "same_minute_after", "days_after", "end_printed_first", "other_balance", "balance_between"])
def test_unread_rows_after_the_payment_hide_nothing_of_it(client, make_case, printed, balances):
    _, _, drawn, dot = told(client, make_case, printed, balances=balances)
    assert (drawn, dot) == (1, False)


def test_numbers_that_cannot_be_read_hold_the_account_back(client, make_case):
    """The last attempt of a write short of memory reads no numbers: the answer is then that the rows may cancel."""
    from app import ledger_navigation as navigation
    cid, *_ = told(client, make_case, [*BEFORE, CAME, PAID, *unread(LATER[0], balances=("50.00",)), END])
    asked = (cid, A, "CNY", datetime(2026, 5, 25, 14), datetime(2026, 5, 25, 15))
    with navigation.numbers_unread():
        assert navigation.unposted_may_cancel(*asked) is True
