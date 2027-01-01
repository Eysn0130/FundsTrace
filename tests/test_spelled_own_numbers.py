"""One own number in two spellings (more or fewer digits at one end, words, marks or a currency about it, digits hidden), in files without
balances: a row of each with one transaction number, amount, side and day counts, and is asked (2026-12-29). The amounts are
counted by hand. Synthetic rows only, through preview, commit, totals and canvas.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from app.account_keys import one_by_writing
from app.same_side_pairs import undecided_count
from test_cross_source_support import register
from test_ledger_identity import COUNTERS
from test_ledger_identity_listed import HEAD, _rows, _table
from test_one_payment_many_prints import _answer

NUMBER, BALANCE, CURRENCY, HOLDER = "6230000000001017", HEAD.index("余额"), HEAD.index("币种"), HEAD.index("本方户名")
MASKED = "623000******1017"


def _book(first, count, *, times=1, serial=lambda n: f"PL{20301001 + 7919 * n}{n:03}"):
    return [(datetime(2024, 1, 3, 9, 15, 33) + n * timedelta(days=1, hours=n % 7), COUNTERS[n % 5], "贷" if n % 3 == 0 else "借",
             times * Decimal(700 + 11 * n), Decimal(90000 - 13 * n), serial(n)) for n in range(first, first + count)]


def _cells(book, **written):
    """The cells of a listing, without balances unless ``written`` names another cell for a column."""
    written = {BALANCE: "", **{{"currency": CURRENCY, "holder": HOLDER, "balance": BALANCE}[name]: cell for name, cell in written.items()}}
    return [[written.get(place) if written.get(place) is not None else cell for place, cell in enumerate(row)] for row in _rows(book)]


def _case(client, make_case, *files):
    case = make_case()
    for turn, books in enumerate(files):
        register(client, case, _table(f"{turn}.csv", books))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    return client.get(f"/api/v1/cases/{case}/stats").json()["flows"], undecided_count(case)


@pytest.mark.parametrize("other", [NUMBER + ".0", "000" + NUMBER, NUMBER + "-CNY", MASKED, "****1017"])
@pytest.mark.parametrize("shared", [7, 1])
def test_rows_of_two_spellings_with_one_number_are_asked(client, make_case, other, shared):
    ours, theirs = [(NUMBER, _cells(_book(0, 10)))], [(other, _cells(_book(10 - shared, 10)))]
    # The import reads a number with ".0" behind it as that number: its rows are prints of one another, and nothing is asked.
    expected = (20 - shared, 0) if other.endswith(".0") else (20, shared)
    assert _case(client, make_case, *((ours, theirs) if shared > 1 else (theirs, ours))) == expected


@pytest.mark.parametrize("sides", [("", None), (None, "")], ids=["the first without", "the second without"])
def test_one_file_with_balances_is_asked_beside_one_without(client, make_case, sides):
    files = [[(own, _cells(_book(first, 10), balance=balance))] for own, first, balance in ((NUMBER, 0, sides[0]), ("00" + NUMBER, 3, sides[1]))]
    assert _case(client, make_case, *files) == (20, 7)


def test_an_answer_counts_the_two_rows_once_and_can_be_taken_back(client, make_case):
    case = make_case()
    for turn, (own, first) in enumerate(((NUMBER, 0), (NUMBER + "-CNY", 7))):
        register(client, case, _table(f"{turn}.csv", [(own, _cells(_book(first, 8)))]))
    pair = db.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=? and judged is null", [int(case)])
    assert len(pair) == 1
    for verdict, flows, asked in (("same", 15, 0), ("open", 16, 1), ("separate", 16, 0)):
        _answer(client, case, pair[0], verdict)
        assert (client.get(f"/api/v1/cases/{case}/stats").json()["flows"], undecided_count(case)) == (flows, asked)


def test_two_accounts_that_fit_one_mask_are_asked_only_where_the_number_agrees(client, make_case):
    """The third file hides the digits of the first account; the second account fits the same mask and holds payments of its own."""
    second = "6230009999991017"
    assert _case(client, make_case, [(NUMBER, _cells(_book(0, 8)))], [(second, _cells(_book(20, 8)))], [(MASKED, _cells(_book(4, 8)))]) == (24, 4)


def test_a_batch_beside_two_accounts_of_one_mask_joins_nothing(client, make_case):
    """Two accounts in one batch, each row with one number and sum: the hidden number may be either, and all count."""
    second = "6230009999991017"
    batch = _cells(_book(0, 6))
    flows, asked = _case(client, make_case, [(NUMBER, batch), (second, batch)], [(MASKED, batch)])
    assert flows == 18 and asked == 6


@pytest.mark.parametrize("one,other,cells,book", [
    (NUMBER + "-CNY", NUMBER + "-USD", ({}, {"currency": "USD"}), {}),
    (NUMBER, NUMBER + "-USD", ({}, {"currency": "USD"}), {}),
    (NUMBER, "000" + NUMBER, ({}, {"holder": "王五"}), {}),
    (NUMBER, "000" + NUMBER, ({}, {}), {"times": 2}),
    (NUMBER, "000" + NUMBER, ({}, {}), {"serial": lambda n: f"QX{50301001 + 7919 * n}{n:03}"}),
], ids=["two currencies named", "rows of two currencies", "two holders", "other sums", "other numbers"])
def test_what_tells_two_accounts_apart_is_not_asked(client, make_case, one, other, cells, book):
    assert _case(client, make_case, [(one, _cells(_book(0, 8), **cells[0]))], [(other, _cells(_book(0, 8, **book), **cells[1]))]) == (16, 0)


@pytest.mark.parametrize("other,serial", [("000" + NUMBER, ""), ("6230000000009999", None)], ids=["no numbers", "another number"])
def test_equal_rows_too_few_to_prove_one_book_are_asked(client, make_case, other, serial):
    """Nothing written tells the rows apart, and nothing proves them one: both count, each is asked (2026-12-29)."""
    rows = _cells(_book(0, 8) if serial is None else _book(0, 8, serial=lambda n: serial))
    assert _case(client, make_case, [(NUMBER, rows)], [(other, rows)]) == (16, 8)


@pytest.mark.parametrize("reverse", [False, True])
def test_only_one_of_the_short_books_lacks_transaction_numbers(client, make_case, reverse):
    # The original one-sided absence differs from two entirely unnumbered books.
    left = [(NUMBER, _cells(_book(0, 8)))]
    right = [("000" + NUMBER, _cells(_book(0, 8, serial=lambda n: "")))]
    assert _case(client, make_case, *((right, left) if reverse else (left, right))) == (16, 8)


def test_a_currency_the_own_number_names_against_its_column_waits(client, make_case):
    """…-USD beside a currency column that says CNY: which of the two the sums are in is not said (2026-12-29)."""
    files = [[(NUMBER + mark, _cells(_book(0, 8)))] for mark in ("-CNY", "-USD")]
    assert _case(client, make_case, *files)[0] == 8


def test_two_balances_that_differ_are_two_postings(client, make_case):
    files = [[(own, _cells(_book(0, 8), balance=balance))] for own, balance in ((NUMBER, "100.00"), ("000" + NUMBER, "200.00"))]
    assert _case(client, make_case, *files) == (16, 0)


@pytest.mark.parametrize("one,other", [("000" + NUMBER, MASKED), ("00" + NUMBER + ".0", MASKED), ("00" + MASKED, "6230****1017"), ("尾号1017", MASKED)])
def test_a_mask_and_another_spelling_are_asked(client, make_case, one, other):
    assert _case(client, make_case, [(one, _cells(_book(0, 6)))], [(other, _cells(_book(4, 6)))]) == (12, 2)


@pytest.mark.parametrize("other", [
    f"{NUMBER}(CNY)", f"{NUMBER}人民币", f"{NUMBER}156", f"{NUMBER}-1", f"{NUMBER}0001", f"{NUMBER} 张三", f"卡号{NUMBER}", f"NO.{NUMBER}",
    f"102-{NUMBER}", f"[{NUMBER}]", f"{NUMBER};", "6230/0000/0000/1017", "623000######1017", NUMBER[:-1], "1017", "尾号1017"])
def test_the_digits_tell_which_cells_may_write_one_number(client, make_case, other):
    assert _case(client, make_case, [(NUMBER, _cells(_book(0, 6)))], [(other, _cells(_book(4, 6)))]) == (12, 2)


def test_four_digits_are_asked_only_beside_the_account_with_the_transaction_number(client, make_case):
    """Dozens of accounts may end alike: only the one whose row bears the same number, sum, side and day is asked about."""
    owns = [f"62300000{turn:04}1017" for turn in range(12)]
    files = [[(own, _cells(_book(10 * turn, 6)))] for turn, own in enumerate(owns)]
    assert _case(client, make_case, *files, [("尾号1017", _cells(_book(31, 3)))]) == (75, 3)


def test_one_table_that_lists_both_numbers_is_asked_once_for_each_payment(client, make_case):
    """The rule for one listing asks already; the digits add no question."""
    book = _cells(_book(0, 6))
    assert _case(client, make_case, [(NUMBER, book), (NUMBER + "01", book)]) == (12, 6)


def test_which_spellings_may_write_one_number():
    def near(*values):
        return bool(one_by_writing(values))
    for other in ("6230000000001017.00", "0" + NUMBER, NUMBER + "CNY", NUMBER + "-RMB", NUMBER + "CNY1", "6230 0000 0000 1017.0", "623000XXXXXX1017", "6.23E+15",
                  "6,230,000,000,001,017", NUMBER + ",00", f'"{NUMBER}"', f"+{NUMBER}", f"CNY{NUMBER}", f"{NUMBER}（张三）", NUMBER + "01", NUMBER[:-1], NUMBER[:6], "(623000****1017)"):
        assert near(NUMBER, other), other
    assert near(NUMBER + "-CNY", NUMBER + "-RMB") and near(MASKED, "6230****1017") and near(NUMBER + ".0", "00" + NUMBER + "-CNY1")
    assert near("6230000000000017", "尾号0017") and near("0" + NUMBER, NUMBER + "-1")
    for zeros in ("000" + NUMBER, "00" + NUMBER + ".0", "00" + NUMBER + "-CNY", "00623000******1017", "0017" + "1017", "1017", "尾号1017", "623000", "****1017", "6230****", "623000******.00", "6230 0000 0000 1017 CNY1"):
        assert near(zeros, MASKED), zeros
    for other in ("0" * 3 + "6230019999991017", "00623001****1017", "1018", "尾号2017", "623001"):
        assert not near(other, MASKED), other
    for other in ("623001******1017", "6230000001017****", "SYN-A1-23", "6.24E+15", "0" * 16, "0000", "017", "尾号017", "6230000001017", NUMBER[:-1] + "8"):
        assert not near(NUMBER, other), other
    assert not near(NUMBER + "-CNY", NUMBER + "-USD") and not near(NUMBER + "01", NUMBER + "02") and not near("(USD)" + NUMBER, NUMBER + "人民币 CNY")
