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


@pytest.mark.parametrize("rows, other", [
    # A row is missing after the second payment.
    ((SMALL, ("2026-05-25 10:00:00", C, "出", "50.21", "50.00"), ("2026-05-25 11:00:00", D, "出", "10.00", "40.00"),
      ("2026-05-25 12:00:00", D, "出", "20.00", "0.00"), END), None),
    # Another book tells of a payment this one lacks.
    ((SMALL, ("2026-05-25 10:00:00", C, "出", "50.21", "50.00"), ("2026-05-25 12:00:00", D, "出", "50.00", "0.00"), END),
     statement(E, ("2026-05-25 11:30:00", A, "进", "2.00"))),
], ids=["row_missing", "another_book"])
def test_nothing_is_said_of_them_where_the_book_does_not_close(client, make_case, rows, other):
    assert shown(client, make_case, *BEFORE, CAME, *rows, other=other) is None
