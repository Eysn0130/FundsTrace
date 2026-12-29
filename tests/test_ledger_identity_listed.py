"""One table that lists one book under several own numbers counts it once; two books in it stay two.

Rulings of 2026-12-24 (08:13, 08:24, 08:40), measured on 43 groups of 16 real tables: rows are one where the time,
direction, amount, balance and transaction number are, whatever place, device, shop or text is written otherwise.
Since 2026-12-26 the counterparty has to be one as well: 1,000 row pairs of two real tables that differ in nothing else
are money that passed through two accounts in one second, and no real repeat writes another party. Counting a row once
and reading two numbers as one account are two steps. The amounts are counted by hand. Synthetic rows only, through preview, commit, the totals and the canvas.
"""
from datetime import timedelta
from decimal import Decimal
from itertools import permutations

import pytest

from app import db
from app.same_side_pairs import undecided_count
from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, START, THIRD, _busy, _total
from test_ledger_identity_copies import OTHER_CARD, _verdicts
from test_ledger_identity_readers import _canvas

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "币种", "交易流水号", "摘要", "IP地址", "商户名称"]
NUMBERS = [ACCOUNT, THIRD, OTHER_CARD, "6000100020099"]


def _rows(rows, *, still=False, form="%Y-%m-%d %H:%M:%S", currency="CNY"):
    """The cells of ``_busy`` rows but the own number; ``still``: the balance column holds one value."""
    return [[f"{stamp:{form}}", None, "李四", counter, "张三", side, f"{amount:.2f}", "0.00" if still else f"{balance:.2f}",
             currency, serial, "转账", f"10.0.0.{number % 9}", "合成商店"] for number, (stamp, counter, side, amount, balance, serial) in enumerate(rows)]


def _change(rows, places, **cells):
    return [[cells.get(name, cell) if number in places else cell for name, cell in zip(HEAD, row)] for number, row in enumerate(rows)]


def _table(name, books, *, turned=False):
    """One table of ``(own number, rows)``: a book below the other, or their rows ``turned`` about."""
    listed = [[[own if name == "本方账号" else cell for name, cell in zip(HEAD, row)] for row in rows] for own, rows in books]
    lines = sorted((row for rows in listed for row in rows), key=lambda row: row[0]) if turned else [row for rows in listed for row in rows]
    return name, ("\n".join(",".join(row) for row in [HEAD, *lines]) + "\n").encode()


def _once(client, cid, books, rows, *, turned=False):
    """The table counts ``rows`` and no more, on one node."""
    register(client, cid, _table("listed.csv", books, turned=turned))
    observed = sum(len(book) for _, book in books)
    canvas = _check(client, cid, len(rows), observed, _total(rows))
    assert len({own for own, _ in books} & set(canvas["nodes"])) == 1
    assert "same" in _verdicts(cid).values() and not undecided_count(cid)


def _twice(client, cid, books, rows, asked=0, *, turned=False):
    """The table counts ``rows``, each once, and its numbers stay accounts of their own."""
    register(client, cid, _table("listed.csv", books, turned=turned))
    canvas = _check(client, cid, len(rows), sum(len(book) for _, book in books), _total(rows))
    assert undecided_count(cid) == asked
    assert not db.q("select 1 from ledger_identities where case_id=?", [cid])
    return canvas


def _apart(client, cid, books, rows, times=2):
    register(client, cid, _table("listed.csv", books))
    canvas = _check(client, cid, len(rows), len(rows), _total(rows))
    assert {own for own, _ in books} <= set(canvas["nodes"]) and "same" not in _verdicts(cid).values()


@pytest.mark.parametrize("turned", [False, True], ids=["one below the other", "row by row"])
@pytest.mark.parametrize("change", [
    {}, {"IP地址": "", "商户名称": ""}, {"摘要": "往来"}, {"对方户名": "张 三"}, {"对方户名": "张三（支行）"}, {"对方户名": ""}], ids=str)
def test_what_a_listing_writes_otherwise_tells_no_two_books(client, make_case, change, turned):
    rows = _busy(60)
    _once(client, make_case(), [(ACCOUNT, _rows(rows)), (THIRD, _change(_rows(rows), range(0, 60, 7), **change))], rows, turned=turned)


@pytest.mark.parametrize("turned", [False, True], ids=["one below the other", "row by row"])
@pytest.mark.parametrize("change,asked", [
    ({"对方账号": "SYN-OTHER-PARTY"}, 0), ({"对方户名": "合成商店"}, 0), ({"对方账号": "SYN-OTHER-PARTY", "对方户名": "合成商店"}, 0),
    ({"对方账号": "SYN-OTHER-PARTY", "对方户名": ""}, 0), ({"对方账号": ""}, 6),
    ({"对方账号": "SYN-****"}, 6)], ids=str)
def test_a_row_of_another_counterparty_counts_beside_the_rows_printed_twice(client, make_case, change, asked, turned):
    """Another party makes another posting; a party left blank or masked makes a question."""
    rows, places = _busy(60), range(0, 60, 10)
    _twice(client, make_case(), [(ACCOUNT, _rows(rows)), (THIRD, _change(_rows(rows), places, **change))],
           rows + [rows[place] for place in places], asked, turned=turned)


def test_a_row_that_names_nobody_counts_and_is_asked_beside_the_one_that_does(client, make_case):
    rows, places, case = _busy(60), range(0, 60, 10), make_case()
    register(client, case, _table("listed.csv", [(ACCOUNT, _rows(rows)), (THIRD, _change(_rows(rows), places, 对方账号="", 对方户名=""))]))
    # Nothing is drawn between an account and nobody, so the totals alone tell.
    assert _counts(client, case) == (66, _total(rows + [rows[place] for place in places])) and undecided_count(case) == 6


@pytest.mark.parametrize("count", [11, 25, 38])
def test_a_short_listing_that_lies_in_the_other_is_the_same_book(client, make_case, count):
    """Neither the number of rows nor of amounts is asked for where the balances run alike."""
    rows = _busy(60)
    _once(client, make_case(), [(ACCOUNT, _rows(rows)), (THIRD, _rows(rows)[5:5 + count])], rows)


@pytest.mark.parametrize("order", [(0, 1, 2, 3), (3, 1, 0, 2), (2, 3, 1, 0)])
def test_four_numbers_are_one_book_together(client, make_case, order):
    """Two of them hold hardly a row in common; the fuller ones hold both."""
    rows = _busy(80)
    parts = [_rows(rows), _change(_rows(rows), (3, 9, 20, 41), 摘要="代付"), _rows(rows)[:50], _rows(rows)[45:]]
    _once(client, make_case(), [(NUMBERS[turn], parts[turn]) for turn in order], rows)


@pytest.mark.parametrize("numbers", [2, 3])
@pytest.mark.parametrize("still", [True, False], ids=["one balance", "no balance"])
def test_a_book_whose_balance_never_moves_is_shown_by_the_banks_own_numbers_alone(client, make_case, numbers, still):
    """However many parties the holder pays: a payroll in halves leaves two accounts the same rows, and only balances that
    move tell them from one book, or the numbers the bank gave each payment, where four parties are paid (2026-12-29)."""
    rows, listed = _busy(40), lambda rows: _rows(rows, still=True) if still else _change(_rows(rows), range(40), 余额="")
    few = [(stamp, COUNTERS[at % 6], *rest) for at, (stamp, _, *rest) in enumerate(rows)]
    for name, book, cells in (("three parties paid", few, listed(few)), ("no number", rows, _change(listed(rows), range(40), 交易流水号=""))):
        cid = make_case(name)
        _apart(client, cid, [(own, cells) for own in NUMBERS[:numbers]], book * numbers)
        assert undecided_count(cid) == 40, name
    _once(client, make_case("six, and the bank's numbers"), [(own, listed(rows)) for own in NUMBERS[:numbers]], rows)


@pytest.mark.parametrize("still", [True, False], ids=["one balance", "no balance"])
@pytest.mark.parametrize("other", ["a row written otherwise", "its last row left out"])
def test_the_banks_own_numbers_show_a_still_book_row_for_row_only(client, make_case, still, other):
    """One row written otherwise, or left out, and nothing shows one book: every row counts, those both lists hold are asked."""
    cid, rows = make_case(), _busy(40)
    cells = _rows(rows, still=True) if still else _change(_rows(rows), range(40), 余额="")
    theirs = cells[:-1] if "last" in other else _change(cells, (7,), 摘要="往来")
    _apart(client, cid, [(ACCOUNT, cells), (THIRD, theirs)], rows + rows[:len(theirs)])
    assert undecided_count(cid) == len(theirs)


@pytest.mark.parametrize("numbered", [True, False], ids=["the bank's numbers", "no number"])
def test_a_book_paid_at_one_hour_a_day_counts_once_by_the_banks_own_numbers_alone(client, make_case, numbered):
    """A company may pay its people at one hour a day from two accounts funded alike; one number the bank gave both rows
    shows one payment (2026-12-29)."""
    rows = [(START + timedelta(days=day), *rest) for day, (_stamp, *rest) in enumerate(_busy(40))]
    cid, cells = make_case(), _rows(rows)
    if numbered:
        return _once(client, cid, [(own, cells) for own in NUMBERS[:2]], rows)
    _apart(client, cid, [(own, _change(cells, range(40), 交易流水号="")) for own in NUMBERS[:2]], rows * 2)
    assert undecided_count(cid) == 40


def test_a_clock_to_the_minute_is_no_reason_to_hold_a_listing(client, make_case):
    rows, form = _busy(60), "%Y-%m-%d %H:%M"
    _once(client, make_case(), [(ACCOUNT, _rows(rows, form=form)), (THIRD, _rows(rows, form=form)[10:40])], rows)


def test_a_date_alone_shows_no_hour_and_so_no_one_book(client, make_case):
    """A company may pay a few people from two accounts funded alike, and a date does not tell that from a holder who pays
    at every hour (2026-12-29): the rows both list count under each number and are asked about."""
    cid, rows, form = make_case(), _busy(60), "%Y-%m-%d"
    _apart(client, cid, [(ACCOUNT, _rows(rows, form=form)), (THIRD, _rows(rows, form=form)[10:40])], rows + rows[10:40])
    assert undecided_count(cid) == 30


def test_several_currencies_are_compared_in_one(client, make_case):
    """The dollars never move, and three rows of them show nothing by themselves."""
    cid, rows = make_case(), _busy(50)
    cells = _rows(rows)
    cells = [*cells[:-3], *_change(cells[-3:], range(3), 币种="USD", 余额="0.00")]
    register(client, cid, _table("listed.csv", [(own, cells) for own in NUMBERS[:3]]))
    from app import account_identity
    assert account_identity.wait_idle(30)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["flows"] == 50 and {total["currency"]: total["amount"] for total in stats["amount_totals"]} == {
        "CNY": _total(rows[:-3]), "USD": _total(rows[-3:])}


def test_rows_of_its_own_in_a_listing_count(client, make_case):
    """Each lacks rows the other states, and one book holds them all."""
    rows = _busy(100)
    mine, theirs = _rows(rows), _rows(rows)[20:70]
    # A row of its own amid the common ones keeps the numbers two accounts; the common rows count once all the same.
    _twice(client, make_case(), [(ACCOUNT, mine[:30] + mine[33:]), (THIRD, theirs)], rows)


@pytest.mark.parametrize("alike", [1, 2, 6])
def test_books_that_meet_in_a_few_rows_stay_two_and_those_rows_are_asked(client, make_case, alike):
    """Dozens of rows are each its own, so the accounts are two. A row alike in second, direction, amount, balance and
    number is no one posting by that alone: both count, and are asked (ruling of 2026-12-29)."""
    rows, others = _busy(60), [(stamp + timedelta(minutes=11), counter, side, amount + 3, balance + 7000, serial.replace("L", "M"))
                               for stamp, counter, side, amount, balance, serial in _busy(40)]
    case = make_case()
    register(client, case, _table("listed.csv", [(ACCOUNT, _rows(rows)), (THIRD, _rows(rows[:alike] + others[alike:]))]))
    canvas = _check(client, case, 100, 100, _total(rows + rows[:alike] + others[alike:]))
    assert {ACCOUNT, THIRD} <= set(canvas["nodes"]) and "same" not in _verdicts(case).values() and undecided_count(case) == alike


def test_two_holders_of_rows_all_alike_stay_two(client, make_case):
    rows = _busy(60)
    _apart(client, make_case(), [(ACCOUNT, _rows(rows)), (THIRD, _change(_rows(rows), range(60), 本方户名="王五"))], rows + rows)


def test_two_books_that_each_have_guests_of_their_own_stay_two(client, make_case):
    """What came in and went out again between two common rows breaks neither book's balances: two accounts still, and
    each row alike in all five facts counts under both and is asked, however many there are (ruling of 2026-12-29)."""
    rows = _busy(100)
    def guests(book, at, amount, mark):
        stamp, balance = book[at][0], book[at][4]
        return [*book[:at + 1], (stamp + timedelta(minutes=1), COUNTERS[0], "贷", Decimal(amount), balance + amount, mark + "1"),
                (stamp + timedelta(minutes=2), COUNTERS[1], "借", Decimal(amount), balance, mark + "2"), *book[at + 1:]]
    mine, theirs = guests(rows, 30, 700, "SYN-G"), guests(rows, 60, 900, "SYN-H")
    case = make_case()
    register(client, case, _table("listed.csv", [(ACCOUNT, _rows(mine)), (THIRD, _rows(theirs))]))
    canvas = _check(client, case, 204, 204, _total(mine + theirs))
    assert {ACCOUNT, THIRD} <= set(canvas["nodes"]) and "same" not in _verdicts(case).values() and undecided_count(case) == 100


@pytest.mark.parametrize("months", [24, 10])
def test_wages_alike_row_for_row_are_asked(client, make_case, months):
    """The original writes no difference between two cards nobody uses and one card listed twice. One batch pays two cards
    just so: nothing proves one book, and each row counts and is asked (ruling of 2026-12-29, in place of that of 2026-12-24)."""
    wages = [(START + timedelta(days=30 * month), COUNTERS[0], "贷", Decimal(5000), Decimal(5000 * (month + 1)), f"BATCH{20301001 + 7919 * month}")
             for month in range(months)]
    for holder in (None, ""):
        case, rows = make_case(f"holder {holder}"), _rows(wages) if holder is None else _change(_rows(wages), range(months), 本方户名="")
        register(client, case, _table("listed.csv", [(own, rows) for own in NUMBERS[:2]]))
        assert _counts(client, case)[0] == 2 * months and undecided_count(case) == months and "same" not in _verdicts(case).values()


FEW = (3, 11, 19, 27, 35)


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("change,form,extra,asked", [
    ({}, None, 5, 5), ({"摘要": "往来"}, None, 5, 5), ({"对方户名": "合成商店"}, None, 5, 0),
    ({"本方户名": "王五"}, None, 5, 0), ({"交易流水号": "SYN-L-{}"}, None, 5, 0), ({"交易流水号": "SYN-OTHER1"}, None, 5, 5), ({"余额": "1.00"}, None, 5, 0),
    ({"交易流水号": ""}, None, 5, 5), ({"余额": ""}, None, 5, 5), ({"本方户名": ""}, None, 5, 5),
    ({}, "%Y-%m-%d", 5, 5), ({}, "%Y-%m-%d %H:%M", 5, 5),
], ids=["alike", "another text", "another counterparty", "another holder", "another number", "one other number for all", "another balance", "no number", "no balance", "no holder", "day", "minute"])
def test_a_few_rows_under_two_numbers_of_one_holder(client, make_case, change, form, extra, asked, turned):
    """Five of forty rows stand under a second number: asked where all five facts are alike or one is
    lacking, two where one differs or the holder does (ruling of 2026-12-29)."""
    rows, form = _busy(40), form or "%Y-%m-%d %H:%M:%S"
    few = _change([_rows(rows, form=form)[place] for place in FEW], range(5), **change)
    if "{}" in change.get("交易流水号", ""):  # A number of its own for each row; one that all five bear is a batch and proves nothing.
        for at in range(5):
            few = _change(few, [at], 交易流水号=change["交易流水号"].format(31000007 + 7919 * at))
    if change.get("余额"):  # A balance that never moves says nothing: each row has another one of its own.
        for at in range(5):
            few = _change(few, [at], 余额=f"{at + 1}.00")
    case = make_case()
    register(client, case, _table("few.csv", [(ACCOUNT, _rows(rows, form=form)), (THIRD, few)], turned=turned))
    _check(client, case, 40 + extra, 45, _total(rows + [rows[place] for place in FEW] * bool(extra)))
    assert undecided_count(case) == asked and "same" not in _verdicts(case).values()


def test_a_row_the_books_of_both_numbers_need_counts_under_both_and_is_asked(client, make_case):
    """One batch pays two accounts of one balance: each book goes on from there with a payment of its own."""
    def book(first, second, mark):
        paid = (START + timedelta(hours=9), COUNTERS[0], "贷", Decimal(500), Decimal(1500), "SYN-BATCH")
        return [(START, COUNTERS[1], "贷", first, Decimal(1000), mark + "1"), paid,
                (START + timedelta(hours=20), COUNTERS[2], "借", second, 1500 - second, mark + "2")]
    mine, theirs = book(Decimal(40), Decimal(70), "SYN-A"), book(Decimal(60), Decimal(90), "SYN-B")
    case = make_case()
    register(client, case, _table("batch.csv", [(ACCOUNT, _rows(mine)), (THIRD, _rows(theirs))]))
    _check(client, case, 6, 6, _total(mine + theirs))
    assert undecided_count(case) == 1


def test_a_pass_through_between_two_batches_both_books_need_hides_no_second_posting(client, make_case):
    """The first batch is proved two; what came in and went out again under one number alone proves the next no copy."""
    def book(first, mark, guests):
        return [(START, COUNTERS[1], "贷", first, Decimal(1000), mark + "1"),
                (START + timedelta(hours=1), COUNTERS[0], "借", Decimal(10), Decimal(990), "SYN-FEE1"),
                *([(START + timedelta(hours=2), COUNTERS[2], "贷", Decimal(700), Decimal(1690), mark + "2"),
                   (START + timedelta(hours=3), COUNTERS[3], "借", Decimal(700), Decimal(990), mark + "3")] if guests else []),
                (START + timedelta(hours=4), COUNTERS[0], "借", Decimal(5), Decimal(985), "SYN-FEE2")]
    mine, theirs = book(Decimal(40), "SYN-A", True), book(Decimal(60), "SYN-B", False)
    case = make_case()
    register(client, case, _table("batches.csv", [(ACCOUNT, _rows(mine)), (THIRD, _rows(theirs))]))
    _check(client, case, 8, 8, _total(mine + theirs))
    assert undecided_count(case) == 2


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_a_holder_one_table_leaves_blank_stays_blank_whoever_else_names_it(client, make_case, order):
    """The row under the second number names nobody; the export of that number does, before or after: asked alike."""
    rows = _busy(12)
    blank = _change(_rows(rows)[7:8], range(1), 本方户名="")
    files = [_table("listed.csv", [(ACCOUNT, _rows(rows)), (THIRD, blank)]), _table("own.csv", [(THIRD, _rows(rows)[7:8])])]
    case = make_case()
    for index in order:
        register(client, case, files[index])
    _check(client, case, 13, 13, _total(rows + rows[7:8]))
    assert undecided_count(case) == 1


@pytest.mark.parametrize("count", [3, 70])
def test_a_crowd_of_rows_without_number_and_balance_counts_and_is_asked(client, make_case, count):
    """Fees of one day and amount, once with number and balance and once with neither: no crowd is too large to ask."""
    fees = [(START.replace(hour=0, minute=0, second=0), "", "借", Decimal(1), Decimal(100000 - n), f"SYN-FEE{n:03d}") for n in range(count)]
    full = _change(_rows(fees, form="%Y-%m-%d"), range(count), 对方户名="")
    case = make_case()
    register(client, case, _table("full.csv", [(ACCOUNT, full)]))
    register(client, case, _table("bare.csv", [(ACCOUNT, _change(full, range(count), 交易流水号="", 余额=""))]))
    assert _counts(client, case) == (2 * count, f"{2 * count}.00")
    assert undecided_count(case) == 1


def _counts(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["flows"], stats["amount_totals"][0]["amount"]


def _crowd(count, *, number=True, balance=True, party=None):
    """Payments of one second and amount, with their numbers, their balances or both."""
    rows = [(START, party(n) if party else "", "借", Decimal(1), Decimal(100000 - n), f"SYN-PAY{n:03d}") for n in range(count)]
    cells = _change(_rows(rows), range(count), 对方户名="", **({} if number else {"交易流水号": ""}), **({} if balance else {"余额": ""}))
    return [(ACCOUNT, cells)]


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 0, 1), (1, 2, 0)])
@pytest.mark.parametrize("count", [70, 105])
def test_a_crowd_two_files_state_half_of_each_is_one_where_a_third_states_both(client, make_case, order, count):
    files = [_table("told.csv", _crowd(count, number=False)), _table("numbered.csv", _crowd(count, balance=False)),
             _table("both.csv", _crowd(count))]
    case = make_case()
    for index in order:
        register(client, case, files[index])
    assert _counts(client, case) == (count, f"{count}.00")
    assert not undecided_count(case)


def test_every_row_of_a_crowd_is_asked_beside_one_it_may_be(client, make_case):
    """Whichever rows sort first, the 70 with a balance are asked. So are the 70 numbered rows of their own file beside
    them, since neither writes what the other does (decision table, row 10), and those of the other file."""
    own = _crowd(70, number=False)[0][1] + _change(_crowd(140, balance=False)[0][1][70:], range(70), 摘要="另一批")
    case = make_case()
    register(client, case, _table("mine.csv", [(ACCOUNT, own)]))
    register(client, case, _table("theirs.csv", [(ACCOUNT, _crowd(210, balance=False)[0][1][140:])]))
    assert _counts(client, case) == (210, "210.00")
    asked = db.q("""select count(*) filter (where balance is not null) told,count(*) filter (where balance is null) bare from flows
                    where case_id=? and id in (select flow_id from same_side_group_members where case_id=?)""", [case, case])[0]
    assert (asked["told"], asked["bare"]) == (70, 140)


def test_a_crowd_of_payments_to_as_many_parties_is_asked_party_by_party(client, make_case):
    party = lambda n: f"62220000000{n:05d}"
    case = make_case()
    register(client, case, _table("told.csv", _crowd(70, number=False, party=party)))
    register(client, case, _table("numbered.csv", _crowd(70, balance=False, party=party)))
    _check(client, case, 140, 140, "140.00")
    assert undecided_count(case) == 70


def test_three_numbers_that_list_a_row_are_asked(client, make_case):
    rows = _busy(20)
    case = make_case("three")
    register(client, case, _table("three.csv", [(ACCOUNT, _rows(rows)), *((own, _rows(rows)[7:8]) for own in NUMBERS[1:3])]))
    _check(client, case, 22, 22, _total(rows + rows[7:8] * 2))
    assert undecided_count(case) == 1


@pytest.mark.parametrize("heading", ["身份证号", "客户号", "凭证号", "柜员号", "交易网点", "本方开户行"])
@pytest.mark.parametrize("balance", ["0.00", ""], ids=["zero balance", "no balance"])
def test_two_accounts_one_batch_pays_alike_differ_in_a_column_nothing_reads(client, make_case, heading, balance):
    """Fourteen payments of one batch to two accounts, alike but for one column of the original."""
    head = ["交易时间", "本方账号", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "币种", "交易流水号", "摘要", heading]
    lines = [[f"{START + timedelta(days=30 * month):%Y-%m-%d %H:%M:%S}", own, COUNTERS[0], "合成公司", "贷", "500.00", balance, "CNY",
              f"BATCH{month:02d}", "补贴", f"00{number}"] for number, own in enumerate((ACCOUNT, THIRD), 1) for month in range(14)]
    case = make_case()
    register(client, case, ("batch.csv", ("\n".join(map(",".join, [head, *lines])) + "\n").encode()))
    _check(client, case, 28, 28, "14000.00")


@pytest.mark.parametrize("change", [{"对方户名": "合成商店"}, {"对方账号": "SYN-OTHER-PARTY"}], ids=str)
def test_of_three_numbers_two_that_name_one_other_party_count_its_rows_once(client, make_case, change):
    """Six rows name one party under the first number and another under the two others: two postings each, not three."""
    rows, places, case = _busy(60), range(0, 60, 10), make_case()
    books = [(own, _change(_rows(rows), places, **(change if turn else {}))) for turn, own in enumerate(NUMBERS[:3])]
    register(client, case, _table("listed.csv", books))
    _check(client, case, 66, 180, _total(rows + [rows[place] for place in places]))
    assert not undecided_count(case)


def test_every_record_of_a_leg_names_the_party_that_one_more_export_writes(client, make_case):
    """Two numbers of one ledger, whose exports leave one party out; a second export of the first names it."""
    rows = _busy(60)
    blank = _change(_rows(rows), [7], **{"对方账号": "", "对方户名": ""})
    exports = {"account.csv": [(ACCOUNT, blank)], "third.csv": [(THIRD, blank)], "again.csv": [(ACCOUNT, _rows(rows))]}
    for order in (list(exports), list(exports)[::-1]):
        case = make_case(f"SYN {order}")
        for name in order:
            register(client, case, _table(name, exports[name]))
        _check(client, case, 60, 120, _total(rows))
        ends = db.q_raw("""select payer_account,payee_account,payer_name,payee_name from effective_flows
            where case_id=? and trade_no=?""", [case, rows[7][5]])
        assert len(ends) == 2 and ends[0] == ends[1] and rows[7][1] in ends[0].values(), order


@pytest.mark.parametrize("masked", [0, 1])
def test_every_record_of_a_leg_names_the_whole_number_that_one_book_masks(client, make_case, masked):
    rows = _busy(60)
    hidden = [[*row[:3], row[3][:6] + "******" + row[3][-4:], *row[4:]] if at % 7 == 0 else row for at, row in enumerate(_rows(rows))]
    case = make_case()
    register(client, case, _table("listed.csv", [(own, hidden if turn == masked else _rows(rows)) for turn, own in enumerate(NUMBERS[:2])]))
    canvas = _check(client, case, 60, 120, _total(rows))
    assert set(canvas["nodes"]) - set(NUMBERS) == set(COUNTERS) and all(edge[2] for edge in canvas["edges"])


@pytest.mark.parametrize("change", [{"交易流水号": ""}, {"余额": ""}, {"本方户名": ""}], ids=["no number", "no balance", "no holder"])
def test_a_third_number_that_lacks_a_fact_is_asked_beside_the_first_two(client, make_case, change):
    rows, case = _busy(20), make_case()
    one = _rows(rows)[7:8]
    register(client, case, _table("three.csv", [(ACCOUNT, _rows(rows)), (THIRD, one), (OTHER_CARD, _change(one, [0], **change))]))
    _check(client, case, 22, 22, _total(rows + rows[7:8] * 2))
    assert undecided_count(case) == 1


@pytest.mark.parametrize("number", ["000123456", "0"], ids=["leading zeros", "zero"])
@pytest.mark.parametrize("other", [{}, {"对方账号": ""}, {"对方账号": "SYN-OTHER-PARTY"}], ids=str)
def test_a_number_that_neither_proves_nor_contradicts_is_asked(client, make_case, number, other):
    rows, case = _busy(20), make_case()
    book = _change(_rows(rows), [7], 交易流水号="123456")
    register(client, case, _table("few.csv", [(ACCOUNT, book), (THIRD, _change(book[7:8], [0], 交易流水号=number, **other))]))
    _check(client, case, 21, 21, _total(rows + rows[7:8]))
    # Another party makes another posting, whatever the numbers say.
    assert undecided_count(case) == (0 if other.get("对方账号") else 1)


@pytest.mark.parametrize("parts", [
    lambda rows: (rows[:7], rows[6:12]),
    lambda rows: ([row for at, row in enumerate(rows) if at % 2 == 0 or at in (5, 9)], [row for at, row in enumerate(rows) if at % 2 or at == 4]),
], ids=["one goes on from the other", "in turn"])
def test_one_book_in_parts_under_two_numbers_asks_about_the_rows_both_list(client, make_case, parts):
    rows, case = _busy(12), make_case()
    books = parts(_rows(rows))
    register(client, case, _table("parts.csv", list(zip(NUMBERS, books))))
    listed = [row for row in rows for book in books if row[5] in {cells[9] for cells in book}]
    _check(client, case, len(listed), sum(map(len, books)), _total(listed))
    assert undecided_count(case) == len(listed) - 12


@pytest.mark.parametrize("numbers_first", [True, False])
def test_a_number_another_file_writes_tells_the_rows_whatever_the_order(client, make_case, numbers_first):
    rows, cells = _busy(14), _rows(_busy(14))
    files = [_table("both.csv", [(ACCOUNT, cells), (THIRD, [cells[2], cells[6], cells[10]])]),
             _table("blank.csv", [(ACCOUNT, _change(cells, range(14), 交易流水号=""))])]
    case = make_case()
    batches = [register(client, case, file)["batch_id"] for file in (files if numbers_first else files[::-1])]
    listed = rows + [rows[2], rows[6], rows[10]]
    _check(client, case, 17, 31, _total(listed))  # Every row of both files is an observation.
    assert undecided_count(case) == 3
    assert client.delete(f"/api/batches/{batches[numbers_first]}", params={"case_id": case}).status_code == 200
    _check(client, case, 17, 17, _total(listed))
    assert undecided_count(case) == 3


def test_a_batch_of_one_second_to_many_numbers_of_one_holder_is_asked_once(client, make_case):
    paid = (START, COUNTERS[0], "贷", Decimal(500), Decimal(0), "SYN-BATCH")
    case = make_case()
    register(client, case, _table("batch.csv", [(f"62300000{at:08d}", _change(_rows([paid]), [0], 余额="")) for at in range(120)]))
    _check(client, case, 120, 120, "60000.00")
    assert undecided_count(case) == 1


def _in_every_order(client, make_case, files, count, asked):
    """Whatever the order, and as if the first had never come once it is withdrawn."""
    for order in permutations(range(len(files))):
        case = make_case(f"order {order}")
        batches = [register(client, case, files[at])["batch_id"] for at in order]
        assert (_counted(client, case), undecided_count(case)) == (count, asked), order
        assert client.delete(f"/api/batches/{batches[0]}", params={"case_id": case}).status_code == 200
        yield order[0], _counted(client, case), undecided_count(case)


def _counted(client, case):
    from app import account_identity
    assert account_identity.wait_idle(60)
    return client.get(f"/api/v1/cases/{case}/stats").json()["flows"]


@pytest.mark.parametrize("holder", ["李*", ""])
def test_the_holder_is_the_one_the_table_itself_writes(client, make_case, holder):
    cells = _rows(_busy(8))
    files = [_table("both.csv", [(ACCOUNT, cells), (THIRD, cells[5:6])]),
             _table("other.csv", [(ACCOUNT, _change(cells, range(8), 本方户名=holder))])]
    for first, count, asked in _in_every_order(client, make_case, files, 9, 1):
        assert (count, asked) == ((9, 1) if first else (8, 0))


def test_balances_of_other_files_show_two_postings_whatever_the_order(client, make_case):
    """Neither book states its balances in the table that lists both, and each goes on to the shared row."""
    cells = _rows(_busy(7))
    own = [*_change(cells[5:6], [0], 交易流水号="SYN-X-9", 交易金额="999.00", 对方账号="SYN-X-PARTY"), cells[6]]
    files = [_table("both.csv", [(ACCOUNT, _change(cells, range(7), 余额="")), (THIRD, _change(own, range(2), 余额=""))]),
             _table("first.csv", [(ACCOUNT, cells)]), _table("second.csv", [(THIRD, own)])]
    assert all(count == 9 for _, count, _ in _in_every_order(client, make_case, files, 9, 1))


def test_tables_that_share_a_number_ask_about_all_its_rows(client, make_case):
    """Four numbers bear the row, two in each table: each counts, and one question holds those the tables tie together."""
    cells = _rows(_busy(8))
    files = [_table("first.csv", [(ACCOUNT, cells), (THIRD, cells[5:6])]),
             _table("second.csv", [(own, cells[5:6]) for own in NUMBERS[2:4]]),
             _table("third.csv", [(own, cells[5:6]) for own in (ACCOUNT, OTHER_CARD)])]
    left = {0: (3, 1), 1: (10, 1), 2: (11, 1)}
    for first, *found in _in_every_order(client, make_case, files, 11, 1):
        assert tuple(found) == left[first]


@pytest.mark.parametrize("number", ["", "0001234"], ids=["no number", "leading zeros"])
def test_a_row_that_lacks_a_fact_is_asked_like_those_beside_it(client, make_case, number):
    """Four rows under two numbers: neither the row without its number nor the three alike in all five facts are one by that."""
    cells, case = _change(_rows(_busy(12)), [4], 交易流水号="1234"), make_case()
    register(client, case, _table("few.csv", [(ACCOUNT, cells), (THIRD, _change(cells[4:8], [0], 交易流水号=number))]))
    assert (_counted(client, case), undecided_count(case)) == (16, 4)


@pytest.mark.parametrize("change", [{"交易流水号": ""}, {"余额": ""}], ids=["no number", "no balance"])
def test_a_row_without_a_holder_is_asked_by_its_number_or_its_balance(client, make_case, change):
    cells, case = _rows(_busy(12)), make_case()
    register(client, case, _table("few.csv", [(ACCOUNT, cells), (THIRD, _change(cells[7:8], [0], 本方户名="", **change))]))
    assert (_counted(client, case), undecided_count(case)) == (13, 1)


@pytest.mark.parametrize("twin", [False, True])
def test_strangers_of_one_second_are_not_asked_and_a_twin_among_them_is(client, make_case, twin):
    paid = _change(_rows([(START, COUNTERS[0], "贷", Decimal(500), Decimal(0), "")]), [0], 余额="")
    books = [(f"62300000{at:08d}", _change(paid, [0], 对方账号=f"SYN-P{at:05d}")) for at in range(70)]
    case = make_case()
    register(client, case, _table("batch.csv", books + [("6230999900000001", books[-1][1])] * twin))
    assert (_counted(client, case), undecided_count(case)) == (70 + twin, int(twin))
