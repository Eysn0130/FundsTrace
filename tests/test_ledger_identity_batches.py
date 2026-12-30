"""The number of a batch is no transaction number, however it looks in one listing: each account stands in a batch once, so
only the rest of the case tells. Where a third own number bears it on another sum or balance it proves no posting
(2026-12-29). The amounts are counted by hand. Synthetic rows only, through preview, commit, totals and canvas.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import permutations

import pytest

from app import account_identity, db
from app.same_side_pairs import undecided_count
from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _busy, _total
from test_ledger_identity_copies import OTHER_CARD
from test_ledger_identity_listed import _rows, _table

DAY, SECOND = "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"


def _loan(times=1, count=16):
    """One drawdown and its instalments, a month apart, each row with the number of its monthly batch."""
    rows, balance = [], Decimal(0)
    for number in range(count):
        side, amount = ("借", Decimal(120000)) if not number else ("贷", Decimal(5000 + 10 * number))
        balance += times * amount * (1 if side == "贷" else -1)
        rows.append((datetime(2024, 1, 21, 2, 15, 33) + number * timedelta(days=30), COUNTERS[0], side, times * amount, balance,
                     f"PL{20301001 + 7919 * number}{number:03}"))
    return rows


def _count(client, case, counted, prints):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    _check(client, case, len(counted), prints, _total(counted))


@pytest.mark.parametrize("form", [DAY, SECOND], ids=["day", "second"])
@pytest.mark.parametrize("count", [16, 5])
def test_two_equal_loans_in_the_batches_of_a_third_are_asked(client, make_case, count, form):
    """Long enough to be read as one listing, or a few rows judged one by one."""
    loan, larger = _loan(count=count), _loan(2, count)
    case = make_case()
    register(client, case, _table("loans.csv", [(ACCOUNT, _rows(loan, form=form)), (THIRD, _rows(loan, form=form)), (OTHER_CARD, _rows(larger, form=form))]))
    _count(client, case, loan * 2 + larger, 3 * count)
    assert undecided_count(case) == count


@pytest.mark.parametrize("count,days", [(16, 0), (16, 1), (16, 3), (16, 45), (5, 3)])
def test_a_batch_taken_days_later_on_the_third_is_asked(client, make_case, count, days):
    """One batch may take two accounts on Friday and the third on Monday: an issued number names it at any distance."""
    loan = _loan(count=count)
    larger = [(at + timedelta(days=days), *row) for at, *row in _loan(2, count)]
    case = make_case()
    register(client, case, _table("loans.csv", [(ACCOUNT, _rows(loan)), (THIRD, _rows(loan))]))
    register(client, case, _table("third.csv", [(OTHER_CARD, _rows(larger))]))
    _count(client, case, loan * 2 + larger, 3 * count)
    assert undecided_count(case) == count


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_the_third_account_tells_in_every_order(client, make_case, order):
    """The third account stands in a file of its own; a file that does not bear on the loans comes too."""
    loan, larger = _loan(), _loan(2)
    files = [_table("loans.csv", [(ACCOUNT, _rows(loan, form=DAY)), (THIRD, _rows(loan, form=DAY))]),
             _table("third.csv", [(OTHER_CARD, _rows(larger, form=DAY))]),
             _table("other.csv", [("6230000000000907", _rows([(*_loan()[0][:3], Decimal(7), Decimal(7), "SYN-ELSE-30991001")], form=DAY))])]
    case = make_case()
    for place in order:
        register(client, case, files[place])
    _count(client, case, [*loan * 2, *larger, (*loan[0][:3], Decimal(7))], 49)
    assert undecided_count(case) == 16


def test_a_loan_listed_twice_is_asked_beside_its_payer(client, make_case):
    """The other half of each payment bears its number on the payer's own account: the same sum, the other way. The book
    of one lender alone may be two loans: every row of both numbers counts and is asked, and the payer's row never adds one unasked."""
    loan = _loan()
    payer = "6230000000000907"
    # Sums the payer keeps as its own balance; the first row runs the other way.
    balance, book = Decimal(500000), []
    for stamp, _, side, amount, _, serial in loan:
        balance += amount if side == "借" else -amount
        book.append((stamp, ACCOUNT, "贷" if side == "借" else "借", amount, balance, serial))
    cells = [[payer if name == COUNTERS[0] else name for name in row] for row in _rows(loan)]
    case = make_case()
    register(client, case, _table("listed.csv", [(ACCOUNT, cells), (THIRD, cells)]))
    register(client, case, _table("payer.csv", [(payer, _rows(book))]))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    assert undecided_count(case) == 16
    folded = {row["flow_id"] for row in db.q("select flow_id from mirror_pairs where case_id=?", [case])}
    asked = {row["flow_id"] for row in db.q("select flow_id from mirror_group_members where case_id=?", [case])}
    paid = {row["id"] for row in db.q("select id from flows where case_id=? and self_account=?", [case, payer])}
    assert len(paid) == 16 and len(paid - folded) == 2 and paid <= folded | asked
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 34


@pytest.mark.parametrize("dealings", [True, False], ids=["a holder's dealings", "a loan"])
def test_a_third_number_with_the_same_book_speaks_for_no_batch(client, make_case, dealings):
    """What the holder pays to many at many hours is one book. A loan of one lender may be three: each row counts and is asked."""
    book = _busy() if dealings else _loan()
    case = make_case()
    register(client, case, _table("listed.csv", [(own, _rows(book)) for own in (ACCOUNT, THIRD, OTHER_CARD)]))
    _count(client, case, book * (1 if dealings else 3), 3 * len(book))
    assert undecided_count(case) == (0 if dealings else len(book))
