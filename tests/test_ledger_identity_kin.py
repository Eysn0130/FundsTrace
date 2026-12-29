"""An own number and the same number with a sequence behind it: one account in two exports, or a plan beside another.
Without a proof that needs no such kinship they count once only where two files, one for each, show dealings both ways
(2026-12-29). The amounts are counted by hand. Synthetic rows only, through preview, commit, totals and canvas.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity
from app.same_side_pairs import undecided_count
from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import COUNTERS, _total
from test_ledger_identity_listed import HEAD, _rows, _table

NUMBER = "62300000000001017"
KIN, NEXT = NUMBER + "01", NUMBER + "02"
CARDS = "6222000011110001", "6222000011110002"


def _dealings(count=20, received=lambda n: n % 3 == 0, serial=lambda n: "", party=lambda n: COUNTERS[n % 3], amount=lambda n: 700 + 11 * n):
    """Rows days apart, in and out: too few hours and parties to prove one account without the kinship."""
    rows, balance = [], Decimal(90000)
    for n in range(count):
        sum_, came = Decimal(amount(n)), received(n)
        balance += sum_ if came else -sum_
        rows.append((datetime(2024, 1, 3, 9, 15, 33) + n * timedelta(days=5), party(n), "贷" if came else "借", sum_, balance, serial(n)))
    return rows


def _case(client, make_case, files):
    case = make_case()
    for name, books in files:
        register(client, case, _table(name, books))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    return case


def _apart(one=NUMBER, other=KIN, rows=()):
    return [("a.csv", [(one, rows)]), ("b.csv", [(other, rows)])]


def test_one_account_with_and_without_its_sequence_counts_once(client, make_case):
    book = _dealings()
    case = _case(client, make_case, _apart(rows=_rows(book)))
    _check(client, case, 20, 40, _total(book))
    assert undecided_count(case) == 0


@pytest.mark.parametrize("book", [
    _dealings(16, lambda n: True, amount=lambda n: 500), _dealings(16, lambda n: True), _dealings(16, lambda n: n == 0),
    _dealings(20, lambda n: n in (3, 9)), _dealings(20, amount=lambda n: 300 + n % 4), _dealings(9),
], ids=["a plan", "a plan with other sums", "a loan", "two receipts", "four amounts", "nine balances"])
def test_what_two_accounts_of_one_holder_show_alike_is_asked(client, make_case, book):
    case = _case(client, make_case, _apart(rows=_rows(book)))
    _check(client, case, 2 * len(book), 2 * len(book), _total(book, 2))
    assert undecided_count(case) == len(book)


def test_one_table_that_states_both_numbers_knows_two_accounts(client, make_case):
    book = _dealings()
    case = _case(client, make_case, [("a.csv", [(NUMBER, _rows(book)), (KIN, _rows(book))])])
    _check(client, case, 40, 40, _total(book, 2))
    assert undecided_count(case) == 20


@pytest.mark.parametrize("first", [True, False])
def test_a_third_number_of_the_stem_makes_the_sequence_an_account(client, make_case, first):
    book = _dealings()
    third = ("c.csv", [(NEXT, _rows(_dealings(1, amount=lambda n: 7)))])
    files = _apart(rows=_rows(book))
    case = _case(client, make_case, [third, *files] if first else [*files, third])
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 41 and undecided_count(case) == 20


@pytest.mark.parametrize("cards,once", [(CARDS, False), (CARDS[:1] * 2, True), ((CARDS[0], ""), True)], ids=["two cards", "one card", "one side blank"])
def test_two_printed_cards_are_never_joined_by_kinship(client, make_case, cards, once):
    book, case = _dealings(), make_case()
    for name, own, card in (("a.csv", NUMBER, cards[0]), ("b.csv", KIN, cards[1])):
        lines = [[*HEAD, "本方卡号"], *([*(own if cell is None else cell for cell in row), card] for row in _rows(book))]
        register(client, case, (name, ("\n".join(",".join(line) for line in lines) + "\n").encode()))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == (20 if once else 40)
    assert undecided_count(case) == (0 if once else 20)


@pytest.mark.parametrize("batch,count", [(False, 12), (True, 12), (False, 5)], ids=["issued numbers", "a batch", "five rows"])
def test_a_short_book_needs_the_same_proof(client, make_case, batch, count):
    """Every row bears a number. In a batch a third account bears it on another sum."""
    book = _dealings(count, lambda n: n % 2 == 0, lambda n: f"PL{20301001 + 7919 * n}{n:03}")
    files = _apart(rows=_rows(book))
    if batch:
        files.append(("c.csv", [("6230000000000907", _rows([(at, party, way, 2 * amount, 2 * left, serial) for at, party, way, amount, left, serial in book]))]))
    case = _case(client, make_case, files)
    once = not batch and count == 12
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == count * (1 if once else 3 if batch else 2)
    assert undecided_count(case) == (0 if once else count)
