"""An own number and the same number with a sequence behind it: one account in two exports, or a plan beside another.
Without a proof that needs no such kinship they count once only where two files, one for each, show dealings both ways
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


def _elsewhere(book, days, hours=0, times=3):
    """The rows of another account under the same numbers, so many days and hours later, with other sums."""
    return [(at + timedelta(days=days, hours=hours), COUNTERS[4], way, times * sum_, times * left, serial) for at, _, way, sum_, left, serial in book]


@pytest.mark.parametrize("serial,rows,away,once", [
    (lambda n: f"{n + 40123:011}", slice(None), (2, 0), True), (lambda n: f"{n + 40123 + n // 4:011}", slice(None), (2, 0), True),
    (lambda n: f"{n + 40123:011}", slice(3, 14), (2, 0), True), (lambda n: f"PL{20301001 + 7919 * n}{n:03}", slice(None), (2, 0), True),
    (lambda n: f"{n + 40123:011}", slice(None), (0, 3), False), (lambda n: f"{n + 40123:011}", slice(None), (1, 0), False),
    (lambda n: f"{20301001 + n:011}", slice(None), (0, 0), False),
], ids=["a counter", "a counter with a gap", "a print of a part", "a number that returns", "counters of one day", "counters a day apart", "a batch that rises by one"])
def test_numbers_that_count_the_rows_of_each_account_name_no_batch(client, make_case, serial, rows, away, once):
    """A bank numbers the rows of every account from one on: the number stands under other accounts, on any day. A batch is
    booked in one run, so for a number that may be a counter only a row of the same day or the next shows one."""
    book = _dealings(16, lambda n: n % 2 == 0, serial)
    others = [(f"62300000000009{turn:02}", _rows(_elsewhere(book, away[0], away[1], 2 + turn))) for turn in range(3)]
    case = _case(client, make_case, [("a.csv", [(NUMBER, _rows(book))]), ("b.csv", [(KIN, _rows(book[rows]))]), ("c.csv", others)])
    both = len(book[rows])
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 48 + 16 + (0 if once else both)
    assert undecided_count(case) == (0 if once else both)


def _couple(turn, kind):
    """Files of one couple, apart from every other in numbers and sums, with what counts and what is asked: ``kin`` one account
    in two exports, ``plans`` two savings plans, ``issued`` one account under two unlike numbers, proved by the numbers of its
    rows, ``batch`` two accounts whose equal numbers a third account bears on other sums, ``paid`` one account that pays many."""
    def amount(n):
        return 1000 * (turn + 1) + (0 if kind == "plans" else 11 * n)

    if kind in ("kin", "plans"):
        own = f"623000000{turn:02}001017"
        book = _dealings(20, lambda n: kind == "plans" or n % 3 == 0, amount=amount)
        return [(f"{turn}-{end}.csv", [(own + end, _rows(book))]) for end in ("", "01")], *((20, 0) if kind == "kin" else (40, 20))
    # Rows at all hours, several a day.
    book = [(datetime(2024, 1, 3, 9, 15, 33) + n * timedelta(hours=5), *rest) for n, (_, *rest) in enumerate(_dealings(
        20, serial=lambda n: "" if kind == "paid" else f"PL{turn}{20301001 + 7919 * n}{n:03}",
        party=lambda n: COUNTERS[1 + n % 5] if kind == "paid" else COUNTERS[n % 3], amount=amount))]
    files = [(f"{turn}-{end}.csv", [(f"62300{end}000{turn:02}001017", _rows(book))]) for end in (1, 2)]
    if kind != "batch":
        return files, 20, 0
    larger = [(at, party, way, 2 * sum_, 2 * left, serial) for at, party, way, sum_, left, serial in book]
    return [*files, (f"{turn}-3.csv", [(f"623003000{turn:02}001017", _rows(larger))])], 60, 20


@pytest.mark.parametrize("kinds", [("kin",) * 2, ("kin",) * 3, ("batch",) * 2, ("batch",) * 3, ("issued", "batch", "issued"),
                                   *permutations(("kin", "batch", "paid")), ("plans", "kin", "issued", "batch", "paid", "plans")], ids="-".join)
def test_each_couple_of_a_case_is_judged_as_if_it_stood_alone(client, make_case, kinds):
    """The couples of a case are read in one stream: what one of them asks of the case must not end it for the rest."""
    couples = [_couple(turn, kind) for turn, kind in enumerate(kinds)]
    case = _case(client, make_case, [file for files, *_ in couples for file in files])
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == sum(counted for _, counted, _ in couples)
    assert undecided_count(case) == sum(asked for *_, asked in couples)


def test_a_statement_within_the_comparison_loses_no_couple(client, make_case, monkeypatch):
    """Whatever ends the stream of the couples: those not yet read are read again, one by one."""
    compare, seen = account_identity._copies_unpaired, []

    def asking(*args, **options):
        seen.append(db.q_raw("select 1 one"))
        return compare(*args, **options)
    monkeypatch.setattr(account_identity, "_copies_unpaired", asking)
    couples = [_couple(turn, "kin") for turn in range(3)]
    case = _case(client, make_case, [file for files, *_ in couples for file in files])
    assert len(seen) >= 3 and client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 60
    assert undecided_count(case) == 0
