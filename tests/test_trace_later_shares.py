"""A receipt that was still in the account at the next payment: what the balances prove of the payments after.

Synthetic, account A. Nothing is drawn by this and no dot shown; each payment has its least and most."""
import pytest

from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_retained_balance import _dated_book, _step

BEFORE = ("2026-05-25 07:00:00", E, "进", "3.00", "3.00"), ("2026-05-25 08:00:00", E, "出", "3.00", "0.00")
CAME = ("2026-05-25 09:00:00", B, "进", "100.00", "100.00")
SMALL = ("2026-05-25 09:30:00", E, "进", "0.21", "100.21")
END = ("2026-05-26 09:00:00", E, "进", "5.00", "5.00")


def shown(client, make_case, *rows, other=None):
    cid = make_case("SYN later shares")
    imported(client, cid, _dated_book(*rows), "a.csv")
    if other:
        imported(client, cid, other, "other.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert graph(client, cid)["trace_pending"] == []
    step = _step(client, cid, anchor)
    assert step["rule"] == "retained_until" and step["until"]
    return [(share["lower"], share["upper"]) for share in step["proof"]["allocations"]] if "proof" in step else None


@pytest.mark.parametrize("rows, shares", [
    ((SMALL, ("2026-05-25 10:00:00", C, "出", "100.21", "0.00"), END), [("100.00", "100.00")]),
    # As much other money came: neither payment has anything certain of this receipt.
    ((("2026-05-25 09:30:00", E, "进", "100.00", "200.00"), ("2026-05-25 10:00:00", C, "出", "100.00", "100.00"),
      ("2026-05-25 11:00:00", D, "出", "100.00", "0.00"), END), [("0.00", "100.00"), ("0.00", "100.00")]),
    # The account is empty after the first: what is paid later has nothing of it, and is not listed.
    ((SMALL, ("2026-05-25 10:00:00", C, "出", "100.21", "0.00"), ("2026-05-25 11:00:00", E, "进", "50.00", "50.00"),
      ("2026-05-25 12:00:00", D, "出", "50.00", "0.00"), END), [("100.00", "100.00")]),
    # The account never empties.
    ((SMALL, ("2026-05-25 10:00:00", C, "出", "60.21", "40.00"), ("2026-05-25 11:00:00", E, "进", "5.00", "45.00")), [("60.00", "60.21")]),
], ids=["small_receipt", "as_much_other_money", "emptied", "not_emptied"])
def test_the_payments_after_it_show_what_the_balances_prove(client, make_case, rows, shares):
    assert shown(client, make_case, *BEFORE, CAME, *rows) == shares


FIRST = ("2026-05-25 10:00:00", C, "出", "50.21", "50.00")


def test_a_doubt_further_on_takes_nothing_from_the_payments_before_it(client, make_case):
    """A row is missing before the third payment: the first two depend on what was before them alone."""
    rows = [SMALL, FIRST, ("2026-05-25 11:00:00", D, "出", "10.00", "40.00"), ("2026-05-25 12:00:00", D, "出", "20.00", "0.00"), END]
    shares = shown(client, make_case, *BEFORE, CAME, *rows)
    assert shares == [("50.00", "50.21"), ("9.79", "10.00")]


def test_what_is_left_out_is_said(client, make_case):
    cid = make_case("SYN left out")
    imported(client, cid, _dated_book(*BEFORE, CAME, SMALL, FIRST, ("2026-05-25 11:00:00", D, "出", "10.00", "40.00"),
                                      ("2026-05-25 12:00:00", D, "出", "20.00", "0.00"), END), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert step["left_out"] == 1 and step["used_up"] is False


@pytest.mark.parametrize("stamp, shares", [
    ("2026-05-25 12:00:00", [("50.00", "50.21"), ("9.79", "10.00")]),
    # One that may have moved the money between the payments, by its day alone, leaves the step open.
    ("2026-05-25", None),
])
def test_a_row_nobody_can_read_hides_nothing_before_it(client, make_case, stamp, shares):
    cid = make_case("SYN unread amount")
    book = _dated_book(*BEFORE, CAME, SMALL, FIRST, ("2026-05-25 11:00:00", D, "出", "10.00", "40.00"),
                       ("2026-05-25 12:00:00", D, "出", "77.77", "20.00"), END).decode()
    assert book.count("77.77") == 1
    book = "\n".join(line.replace("77.77", "2O.x").replace("2026-05-25 12:00:00", stamp) for line in book.split("\n"))
    imported(client, cid, book.encode(), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert ([(share["lower"], share["upper"]) for share in step["proof"]["allocations"]] if shares else step["status"]) == (shares or "pending")


def test_the_balances_order_what_the_file_does_not(client, make_case):
    """Two payments of one second, printed against their balances: only one order runs on."""
    rows = [SMALL, FIRST, ("2026-05-25 11:00:00", D, "出", "10.00", "10.00"), ("2026-05-25 11:00:00", E, "出", "30.00", "20.00"),
            ("2026-05-25 12:00:00", D, "出", "10.00", "0.00"), END]
    assert shown(client, make_case, *BEFORE, CAME, *rows) == [("50.00", "50.21"), ("29.79", "30.00"), ("9.79", "10.00"), ("9.79", "10.00")]


def test_another_book_with_a_payment_this_one_lacks_silences_only_what_comes_after(client, make_case):
    rows = [SMALL, FIRST, ("2026-05-25 12:00:00", D, "出", "50.00", "0.00"), END]
    other = statement(E, ("2026-05-25 11:30:00", A, "进", "2.00"))
    assert shown(client, make_case, *BEFORE, CAME, *rows, other=other) == [("50.00", "50.21")]


def test_a_drawn_payment_and_a_later_one_with_a_proved_part_are_both_shown(client, make_case):
    """40 of 100 goes out whole. 50 comes in, then 105 leaves 5: at least 55 of it is the receipt's."""
    cid = make_case("SYN drawn and later")
    rows = [*BEFORE, CAME, ("2026-05-25 10:00:00", C, "出", "40.00", "60.00"), ("2026-05-25 11:00:00", E, "进", "50.00", "110.00"),
            ("2026-05-25 12:00:00", D, "出", "105.00", "5.00"), ("2026-05-25 13:00:00", D, "出", "5.00", "0.00"),
            ("2026-05-25 14:00:00", E, "进", "9.00", "9.00"), ("2026-05-25 15:00:00", D, "出", "9.00", "0.00"), END]
    imported(client, cid, _dated_book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    assert len(trace(client, cid, anchor)["picked_ids"]) == 1
    step = _step(client, cid, anchor)
    assert [(share["lower"], share["upper"]) for share in step["later"]["allocations"]] == [("55.00", "60.00"), ("0.00", "5.00")]
    assert step["used_up"] is True


@pytest.mark.parametrize("paid, balance, used_up", [("100.00", "0.00", True), ("60.00", "40.00", False)])
def test_it_is_said_when_nothing_is_left_for_later_payments(client, make_case, paid, balance, used_up):
    cid = make_case("SYN used up")
    imported(client, cid, _dated_book(*BEFORE, CAME, ("2026-05-25 10:00:00", C, "出", paid, balance),
                                      END[:4] + (f"{float(balance) + 5:.2f}",)), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert step["used_up"] is used_up and "later" not in step
