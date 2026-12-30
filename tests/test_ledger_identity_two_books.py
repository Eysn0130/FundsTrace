"""What one table lists under two numbers, where something speaks against one book or one account (2026-12-26).

Money that passes through two accounts of one holder leaves rows alike but for the counterparty: however many of them
there are, each counts and is asked about. Synthetic rows only.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import db, principal_ledger
from app.same_side_pairs import undecided_count
from test_cross_source_support import register
from test_ledger_identity import ACCOUNT, THIRD, COUNTERS, START, _busy
from test_ledger_identity_transfers import HEAD, _file, _standing

H, CARD = "钱七", "6222000011110019"


def _book(count=60):
    return [(*row, "王五") for row in _busy(count)]


def _few(count=60):
    """Receipts from three parties, payments to three others: that proves no one book (2026-12-29)."""
    return [(at, COUNTERS[n % 6], *rest) for n, (at, _, *rest) in enumerate(_book(count))]


def _write(rows, places, counter=None, name=None):
    return [(at, party if counter is None or n not in places else counter, *rest, holder if name is None or n not in places else name)
            for n, (at, party, *rest, holder) in enumerate(rows)]


def _blank(rows, places):
    return _write(rows, places, "", "")


def _table(first, second):
    return _file("both", (ACCOUNT, H, first), (THIRD, H, second))


def _own(tag, count=30, start=40):
    """Dealings of one number alone."""
    rows, balance = [], Decimal(3000 if tag == "a" else 9000)
    for n in range(count):
        amount, side = Decimal(50 + n * (3 if tag == "a" else 7)), "借" if n % 2 else "贷"
        balance += -amount if n % 2 else amount
        rows.append((START + timedelta(days=start, hours=3 * n, minutes=1 if tag == "a" else 2), COUNTERS[n % 5], side, amount, balance, f"SYN-{tag}-{n}", "王五"))
    return rows


def _through(count, start=30):
    """Receipts of the first number that go on to the second at once; the second book does not say from whom."""
    first, second = [], []
    for n in range(count):
        at, amount = START + timedelta(days=start, hours=7 * n), Decimal(1000 + 7 * n)
        first += [(at, "SYN-PAYSERVICE", "贷", amount, amount, f"SYN-P-{n}", "支付公司"), (at, "", "借", amount, Decimal(0), f"SYN-Q-{n}", H)]
        second.append((at, "", "贷", amount, amount, f"SYN-P-{n}", ""))
    return first, second


def _alike(count, party="", name=""):
    return [(START + timedelta(days=60, hours=n), party, "贷", Decimal(1000 + n), Decimal(20000 + 7 * n), f"SYN-T-{20301001 + 7919 * n}", name) for n in range(count)]


def _parties(plain, count=100):
    """Rows blank on both, then receipts the two lists name two parties of."""
    first, second = _blank(_book(plain), range(plain)), _blank(_book(plain), range(plain))
    for n in range(count):
        at, amount = START + timedelta(days=100, hours=7 * n), Decimal(1000 + 7 * n)
        first.append((at, "6222999900001111", "贷", amount, amount, f"SYN-P-{n}", "支付公司"))
        second.append((at, ACCOUNT, "贷", amount, amount, f"SYN-P-{n}", H))
    return first, second


def _unnumbered(rows):
    return [(*row[:5], "", row[6]) for row in rows]


def _renumbered(rows, form):
    return [(*row[:5], form.format(n + 1), row[6]) for n, row in enumerate(rows)]


def _minutes(file):
    """The table with its times written to the minute."""
    name, data = file
    head, *lines = data.decode().splitlines()
    return name, "\n".join([head, *(line[:16] + line[19:] for line in lines), ""]).encode()


def _paid(days=80):
    return START + timedelta(days=days), THIRD, "借", Decimal(500), _busy()[-1][4] - 500, "SYN-X-1", H


def _shares(count, places):
    return lambda: [_table(_book(count), _blank(_book(count), places))]


# What is imported, the rows that count, the questions, and whether the numbers are one account.
CASES = {
    "one row in twenty blank on one side": (_shares(60, range(0, 60, 20)), 63, 3, False),
    "one in six": (_shares(60, range(0, 60, 6)), 70, 10, False),
    "one in six of a longer book": (_shares(120, range(0, 120, 6)), 140, 20, False),
    "one in six, and three are paid": (lambda: [_table(_few(), _blank(_few(), range(0, 60, 6)))], 120, 60, False),
    "half, and three are paid": (lambda: [_table(_few(), _blank(_few(), range(0, 60, 2)))], 120, 60, False),
    "half": (_shares(60, range(0, 60, 2)), 90, 30, False),
    "nearly all": (_shares(60, range(57)), 120, 60, False),
    "one in six without the number alone": (lambda: [_table(_book(), _write(_book(), range(0, 60, 6), ""))], 70, 10, False),
    "one in six, and a row of its own each": (lambda: [_table(
        _book()[:20] + _book()[21:], _blank(_book(), range(0, 60, 6))[:41] + _blank(_book(), range(0, 60, 6))[42:])], 70, 10, False),
    "five receipts passed through": (lambda: [_table(*(_book() + rows for rows in _through(5)))], 75, 5, False),
    "ten receipts passed through": (lambda: [_table(*(_book() + rows for rows in _through(10)))], 90, 10, False),
    "two books, a row alike that names nobody": (lambda: [_table(_own("a") + _alike(1), _own("b") + _alike(1))], 62, 1, False),
    "two books, nine such rows": (lambda: [_table(_own("a") + _alike(9), _own("b") + _alike(9))], 78, 9, False),
    "two books, nine rows of stars": (lambda: [_table(_own("a") + _alike(9, "****"), _own("b") + _alike(9, "****"))], 78, 9, False),
    "two books, nine rows that name one party": (
        lambda: [_table(_own("a") + _alike(9, COUNTERS[0], "王五"), _own("b") + _alike(9, COUNTERS[0], "王五"))], 78, 9, False),
    "rows of two parties beside twelve that name nobody": (lambda: [_table(*_parties(12))], 224, 12, False),
    "rows of two parties beside forty": (lambda: [_table(*_parties(40))], 280, 40, False),
    "the same without numbers": (lambda: [_table(*map(_unnumbered, _parties(40)))], 280, 40, False),
    "no transaction numbers": (lambda: [_table(_unnumbered(_book()), _unnumbered(_book()))], 60, 0, True),
    "no transaction numbers, a row fewer": (lambda: [_table(_unnumbered(_book()), _unnumbered(_book()[:-1]))], 60, 0, True),
    "two books, five rows under a counter": (lambda: [_table(
        *(_own(tag) + _renumbered(_alike(5, COUNTERS[0], "王五"), "{}") for tag in "ab"))], 70, 5, False),
    "two books, five rows under a counter with a letter": (lambda: [_table(
        *(_own(tag) + _renumbered(_alike(5, COUNTERS[0], "王五"), "N{}") for tag in "ab"))], 70, 5, False),
    "two books, five rows under long numbers": (lambda: [_table(
        *(_own(tag) + _renumbered(_alike(5, COUNTERS[0], "王五"), "20300101{:03d}4217") for tag in "ab"))], 70, 5, False),
    **{f"two books, five rows under {name}": (lambda form=form: [_table(
        *(_own(tag) + _renumbered(_alike(5, COUNTERS[0], "王五"), form) for tag in "ab"))], 70, 5, False)
       for name, form in (("a padded counter", "N0000{:04d}"), ("a counter with a word", "RECORD-{}"), ("a batch", "BATCH2026"),
                          ("a branch", "10290001"), ("a counter before a word", "{}-RECORD"))},
    **{f"two books, five rows under their {name}": (lambda form=form: [_table(
        *(_own(tag) + [(*row[:5], form.format(row[0]), row[6]) for row in _alike(5, COUNTERS[0], "王五")] for tag in "ab"))], 70, 5, False)
       for name, form in (("date", "{:%Y%m%d}"), ("date and time", "{0.year}/{0.month}/{0.day} {0:%H:%M:%S}"), ("time", "{:%H:%M:%S}"))},
    "two books, two rows of one branch": (lambda: [_table(
        *(_own(tag) + _renumbered(_alike(2, COUNTERS[0], "王五"), "10290001") for tag in "ab"))], 64, 2, False),
    "two books, a counter, and a second file": (lambda: [
        _table(*(_renumbered(_own(tag) + _alike(5, COUNTERS[0], "王五"), "100{:05d}") for tag in "ab")),
        _file("later", *((own, H, [(row[0] + timedelta(days=90), *row[1:5], f"SYN-{own[-2:]}-{20301001 + 7919 * n}", row[6])
                                   for n, row in enumerate(_own(tag, 5))]) for own, tag in ((ACCOUNT, "a"), (THIRD, "b"))))], 80, 5, False),
    "a later file names another holder": (lambda: [_table(_book(), _book()), _file("later", (THIRD, "李四", _own("b", 20, 90)))], 140, 60, False),
    "minutes alone": (lambda: [_minutes(_table(_book(), _book()))], 60, 0, True),
    "minutes alone, and a transfer after the days both cover": (lambda: [_minutes(_table([*_book(), _paid()], _book()))], 61, 0, False),
    "a transfer after the days both cover": (lambda: [_table([*_book(), _paid()], _book())], 61, 0, False),
    "the transfer in a later file": (lambda: [_table(_book(), _book()), _file("later", (ACCOUNT, H, [_paid()]))], 61, 0, False),
    # The first number's own rows name it, which the app reads as no counterparty; the second's name the first.
    "both lists name the first number": (lambda: [_table(*[_write(_book(), {7, 9, 13}, ACCOUNT, H)] * 2)], 60, 0, False),
    "a third number states a book of which one lacks a row": (
        lambda: [_table(_book()[:30] + _book()[31:], _book()), _file("card", (CARD, H, _book()))], 60, 0, False),
    "a third number, and one pays the other": (lambda: [
        _table(*[_write(_book(), {7}, THIRD, H)] * 2), _file("card", (CARD, H, _write(_book(), {7}, THIRD, H)))], 60, 0, False),
}


@pytest.mark.parametrize("backwards", [False, True], ids=["", "last file first"])
@pytest.mark.parametrize("what", CASES)
def test_what_two_numbers_of_one_table_count(client, make_case, what, backwards):
    files, counted, asked, one = CASES[what]
    files = files()
    if backwards and len(files) < 2:
        pytest.skip("one file")
    case = make_case()
    for file in files[::-1] if backwards else files:
        register(client, case, file)
    assert (len(_standing(case)), undecided_count(case)) == (counted, asked)
    assert bool(db.q("select 1 from standing_ledger_identities where case_id=?", [case])) == one


def _two_files(rows, others, *, without=()):
    """The second file leaves the balance of the rows ``without`` blank."""
    lines = [f"{at:%Y-%m-%d %H:%M:%S},{CARD},{H},{counter},{name},{side},{amount:.2f},{'' if n in without else format(balance, '.2f')},CNY,{serial}"
             for n, (at, counter, side, amount, balance, serial, name) in enumerate(others)]
    return [_file("one", (ACCOUNT, H, rows)), ("two.csv", "\n".join([HEAD, *lines, ""]).encode())]


@pytest.mark.parametrize("lacks", ["nothing", "the serials", "a balance"])
def test_two_files_that_name_two_parties_state_two_postings(client, make_case, lacks):
    case, places = make_case(), {10, 20, 30}
    others = _write(_book(80), places, "", "合成商店")
    if lacks == "the serials":
        others = [(*row[:5], "", row[6]) for row in others]
    for file in _two_files(_book(80), others, without=places if lacks == "a balance" else ()):
        register(client, case, file)
    assert len(_standing(case)) == 83


def _still(count, serial="SYN-S-2030{:04d}77", seconds=True, own=True, apart=1):
    """A book whose balance never moves, a row every ``apart`` hours. ``own``: what is paid are the holder's payments, an
    amount hardly returns."""
    return [(START.replace(second=0) + timedelta(hours=n * apart, seconds=n % 50 + 1 if seconds else 0), COUNTERS[n % 5], "借" if n % 2 else "贷", Decimal(20 + (n if own else n % 9)), Decimal(0),
             serial.format(n), "王五") for n in range(count)]


@pytest.mark.parametrize("first,second,counted,asked,one", [
    # A balance that never moves proves nothing. The bank's own numbers do, with four parties paid on three days
    # (rulings of 2026-12-29); twenty rows of one hour each lie on two days.
    (_still(20, apart=5), _still(20, apart=5), 20, 0, True),
    (_still(20), _still(20), 40, 20, False),
    (_still(21), _still(20), 41, 20, False),
    (_still(9), _still(9), 18, 9, False),
    (_still(20, "{}"), _still(20, "{}"), 40, 20, False),
    (_still(120, ""), _still(120, ""), 240, 120, False),
    (_still(99, ""), _still(99, ""), 198, 99, False),
    (_still(121, ""), _still(120, ""), 241, 120, False),
    (_still(120, "", seconds=False), _still(120, "", seconds=False), 240, 120, False),
    # The same few amounts again and again: a batch may pay and debit two accounts so (ruling of 2026-12-29).
    (_still(20, own=False), _still(20, own=False), 40, 20, False),
    (_still(120, "", own=False), _still(120, "", own=False), 240, 120, False),
], ids=["twenty numbers", "twenty numbers, two days", "one row more in one list", "nine numbers", "a counter", "no number, 120 seconds", "no number, 99 rows",
        "no number, one row more", "no number, whole minutes", "what a batch may do, numbered", "what a batch may do, no number"])
@pytest.mark.parametrize("balance", [0, 500])
def test_two_lists_whose_balance_never_moves(client, make_case, first, second, counted, asked, one, balance):
    case = make_case()
    first, second = ([(*row[:4], Decimal(balance), *row[5:]) for row in rows] for rows in (first, second))
    file = _table(first, second)
    register(client, case, file if any(at.second for at, *_ in first) else _minutes(file))
    assert (len(_standing(case)), undecided_count(case)) == (counted, asked)
    assert bool(db.q("select 1 from standing_ledger_identities where case_id=?", [case])) == one


def test_the_ledger_of_a_number_whose_rows_count_under_another_is_whole(client, make_case):
    """The rows both state count under the first number; the second's own ledger holds them all the same."""
    from datetime import datetime
    case = make_case()
    register(client, case, _table(_book()[:30] + _book()[31:], _book()))
    assert len(_standing(case)) == 60
    for account, rows in ((ACCOUNT, 59), (THIRD, 60)):
        read = principal_ledger.read(case, account, "CNY", datetime(2025, 1, 1), datetime(2028, 1, 1))
        assert len(read["rows"]) == rows, account


@pytest.mark.parametrize("onward", [True, False], ids=["two equal payments out", "one payment out"])
@pytest.mark.parametrize("listed", [True, False], ids=["both numbers", "the second alone"])
def test_a_step_through_a_number_whose_rows_count_under_another_reads_its_whole_ledger(client, make_case, listed, onward):
    """A receipt, an equal payment both numbers list, and one the second alone states: the step is the same as from a file
    of the second number alone."""
    from test_ledger_identity_tracing import _settled
    from test_proven_destinations import trace
    payer, to_both, to_one, amount = "6217000000000099", "6217000000000777", "6217000000000888", Decimal("777.77")
    second, less = [], Decimal(0)
    for n, (at, party, side, much, balance, *rest) in enumerate(_book()):
        balance += 20000 + less
        second.append((at, party, side, much, balance, *rest))
        if n == 20:
            # One payment out is the receipt's by the balances where nothing else is there: all of it leaves before and is
            # back after. Two equal ones need the older money, and then neither is known to be the receipt's.
            held = balance if onward else Decimal(0)
            if not onward:
                second.append((at + timedelta(minutes=5), "6217000000000555", "借", balance, held, "SYN-AWAY", "吴十"))
            second += [(at + timedelta(minutes=10), payer, "贷", amount, held + amount, "SYN-IN", "赵六"),
                       (at + timedelta(minutes=20), to_both, "借", amount, held, "SYN-ON-1", "孙八")]
            if not onward:
                second.append((at + timedelta(minutes=25), "6217000000000555", "贷", balance, balance, "SYN-BACK", "吴十"))
            if onward:
                second.append((at + timedelta(minutes=30), to_one, "借", amount, balance - amount, "SYN-ON-2", "周九"))
                less = -amount
    first = [row for row in second if row[5] not in ("SYN-IN", "SYN-ON-2")]
    [receipt] = [row for row in second if row[5] == "SYN-IN"]
    case = make_case()
    register(client, case, _table(first, second) if listed else _file("one", (THIRD, H, second)))
    register(client, case, _file("payer", (payer, "赵六", [(receipt[0], THIRD, "借", amount, 5000 - amount, "SYN-IN", H)])))
    assert len(_standing(case)) == len(second) + 1  # And the payer's own row.
    client.post("/api/main-accounts", json={"case_id": case, "account": THIRD}).raise_for_status()
    [anchor] = db.q_raw("select id from flows where case_id=? and self_account=?", [int(case), payer])
    trace(client, case, anchor["id"])
    edges, pending, _ = _settled(client, case)
    assert not pending
    assert {(source, target) for source, target, *_ in edges} == {(payer, THIRD), *([] if onward else [(THIRD, to_both)])}


@pytest.mark.parametrize("before", [False, True], ids=["the table first", "the other holder first"])
def test_a_withdrawn_contradiction_leaves_no_trace(client, make_case, before):
    """One book listed under two numbers counts once, is asked once a file names another holder, and counts once when it has left."""
    from test_cross_source_support import withdraw
    case, sources = make_case(), {}
    files = {"table": _table(_book(), _book()),
             "other": _file("later", (THIRD, "李四", _own("b", 20, 90)))}
    for name in ("other", "table") if before else ("table", "other"):
        sources[name] = register(client, case, files[name])
    assert (len(_standing(case)), undecided_count(case)) == (140, 60)
    assert withdraw(client, case, sources["other"]) == 200
    assert (len(_standing(case)), undecided_count(case)) == (60, 0)
    # Imported again it speaks as before, and so it does with the table withdrawn and imported after it.
    sources["other"] = register(client, case, files["other"])
    assert (len(_standing(case)), undecided_count(case)) == (140, 60)
    assert withdraw(client, case, sources["table"]) == 200
    register(client, case, files["table"])
    assert (len(_standing(case)), undecided_count(case)) == (140, 60)
    assert withdraw(client, case, sources["other"]) == 200
    assert (len(_standing(case)), undecided_count(case)) == (60, 0)


@pytest.mark.parametrize("before", [False, True], ids=["the table first", "the reprint first"])
@pytest.mark.parametrize("written,again,asked", [
    (("SYN-P", "SYN-Q"), ("SYN-P2", "SYN-Q2"), None), (("SYN-P", "SYN-Q"), ("SYN-P2", ""), None),
    (("SYN-P", ""), ("SYN-P2", None), 1)], ids=["both named otherwise", "one named otherwise", "one names nobody"])
def test_a_reprint_that_names_others_does_not_join_two_payments(client, make_case, written, again, asked, before):
    """A row names another party under each number: two payments. A file that names yet others leaves the party of
    each open; the two do not become one by that. ``again`` None: the reprint has no row under that number."""
    from test_cross_source_support import withdraw
    case, sources = make_case(), {}
    row = lambda party: _write(_book(), {10}, party, party and f"合成{party[4:]}")
    books = [(own, H, [row(party)[10]]) for own, party in zip((ACCOUNT, THIRD), again) if party is not None]
    files = {"table": _table(*map(row, written)), "reprint": _file("again", *books)}
    for name in ("reprint", "table") if before else ("table", "reprint"):
        sources[name] = register(client, case, files[name])
    assert len(_standing(case)) == 61
    assert asked is None or undecided_count(case) == asked
    assert withdraw(client, case, sources["reprint"]) == 200
    assert len(_standing(case)) == 61 and (asked is None or undecided_count(case) == asked)


@pytest.mark.parametrize("before", [False, True], ids=["the table first", "the reprint first"])
def test_a_reprint_that_names_the_blank_party_leaves_one_payment(client, make_case, before):
    case = make_case()
    named, blank = _write(_book(), {10}, "SYN-P", "合成P"), _blank(_book(), {10})
    files = [_table(named, blank), _file("again", (THIRD, H, [named[10]]))]
    for file in files[::-1] if before else files:
        register(client, case, file)
    assert (len(_standing(case)), undecided_count(case)) == (60, 0)


def test_a_withdrawn_reprint_no_longer_names_the_blank_party(client, make_case):
    """The row was booked with the party of a reprint that has left. Its own print names nobody: counted and asked about."""
    from test_cross_source_support import withdraw
    case = make_case()
    named, blank = _write(_book(), {10}, "SYN-P", "合成P"), _blank(_book(), {10})
    reprint = register(client, case, _file("again", (THIRD, H, [named[10]])))
    register(client, case, _table(named, blank))
    assert (len(_standing(case)), undecided_count(case)) == (60, 0)
    assert withdraw(client, case, reprint) == 200
    assert (len(_standing(case)), undecided_count(case)) == (61, 1)
    register(client, case, _file("unrelated", ("6217000000000111", "吴十", [_book()[0]])))
    assert (len(_standing(case)), undecided_count(case)) == (62, 1)


@pytest.mark.parametrize("numbers", [1, 2], ids=["one number", "two numbers"])
@pytest.mark.parametrize("other,reprint", [("", False), ("", True), ("6217000000000888", False)],
                         ids=["one names nobody", "one is named by a reprint", "two whole numbers"])
def test_an_unrelated_import_changes_no_count_and_no_question(client, make_case, other, reprint, numbers):
    """Which rows are one payment is read from what each row's own prints write, never from what that reading filled
    in or left open the last time: every later reading of the case says the same."""
    case, party = make_case(), "6217000000000777"
    named, second = _write(_book(), {10}, party, "合成P"), _write(_book(), {10}, other, other and "合成Q")
    register(client, case, _table(named, second) if numbers == 2 else _file("both", (ACCOUNT, H, named[:11] + second[10:11] + named[11:])))
    if reprint:
        register(client, case, _file("again", ([ACCOUNT, THIRD][numbers - 1], H, [named[10]])))

    def read():
        return (_standing(case), undecided_count(case),
                db.q_raw("select * from same_side_folds where case_id=? order by all", [case]),
                db.q_raw("select * from ledger_leg_folds where case_id=? order by all", [case]),
                db.q_raw("select * from counterparty_copies where case_id=? order by all", [case]),
                db.q_raw("select * from counterparty_own_prints where case_id=? order by all", [case]))

    first = read()
    # Under one number the balances around the two rows prove one movement. Under two, an unnamed party is asked about
    # until a reprint names it, and another whole number is another payment.
    assert (len(first[0]), first[1]) == ((60, 0) if numbers == 1 or reprint else (61, 0) if other else (61, 1))
    unrelated = [(at + timedelta(days=400), f"SYN-FAR-{n}", *rest) for n, (at, _, *rest) in enumerate(_book(12))]
    for name in ("unrelated", "unrelated once more"):
        register(client, case, _file(name, ("6217000000000111", "吴十", unrelated)))
        found = read()
        assert found[1:] == first[1:]
        assert found[0] >= first[0] and len(found[0]) == len(first[0]) + 12


@pytest.mark.parametrize("together", [True, False], ids=["one table", "two files"])
def test_a_reprint_leaves_a_party_written_by_its_card_the_same_party(client, make_case, together):
    """Both books name a card the case reads as an account. A reprint names somebody else for one of the two rows:
    its party is open, and the card it was booked with is still that account's."""
    case, card = make_case(), "6222000033330037"
    rows = _write(_book(), {10}, card, "合成P")
    register(client, case, ("card.csv", "\n".join([
        "交易时间,本方账号,本方卡号,查询账号,对方账号,收付标志,交易金额,币种",
        f"2024-01-05 09:00:00,SYN-ACC-P,{card},SYN-ACC-P,SYN-PEER-1,收,10.00,CNY",
        f"2024-01-06 09:00:00,,{card},,SYN-PEER-2,付,2.00,CNY", ""]).encode()))
    assert db.q("select account from card_account_aliases where case_id=? and card=?", [case, card]) == [{"account": "SYN-ACC-P"}]
    for file in [_table(rows, rows)] if together else [_file("one", (ACCOUNT, H, rows)), _file("two", (THIRD, H, rows))]:
        register(client, case, file)
    links = db.q("select member,ledger from standing_ledger_identities where case_id=?", [case])
    assert (len(_standing(case)), undecided_count(case), len(links)) == (62, 0, 1)
    register(client, case, _file("again", (ACCOUNT, H, [_write(_book(), {10}, "SYN-P2", "合成P2")[10]])))
    assert {row["account"] for row in db.q("select account from counterparty_copies where case_id=? and held is not null", [case])} == {""}
    assert (len(_standing(case)), undecided_count(case)) == (62, 0)
    assert db.q("select member,ledger from standing_ledger_identities where case_id=?", [case]) == links


@pytest.mark.parametrize("own", [False, True], ids=["a blank", "the own number"])
@pytest.mark.parametrize("blank_first", [True, False], ids=["the first names nobody", "the second names nobody"])
@pytest.mark.parametrize("before", [False, True], ids=["the reprint last", "the reprint first"])
def test_a_party_the_prints_disagree_on_stays_open_on_the_record_counted_for_both(client, make_case, blank_first, before, own):
    """One book in two files under two numbers: one names nobody for a row, the other SYN-P, and a reprint SYN-P2. The payment counts
    once and names neither, though the row it is counted with was booked with one; it names SYN-P without the reprint.
    ``own``: where the one writes its own number instead of nobody, the payment is still no move inside the account."""
    from test_cross_source_support import withdraw
    case, sources = make_case(), {}
    named = _write(_book(), {10}, "SYN-P", "合成P")
    blank = _write(_book(), {10}, (ACCOUNT if blank_first else THIRD) if own else "", "")
    at, _, side, amount, *_ = named[10]
    one, two = (blank, named) if blank_first else (named, blank)
    files = {"one": _file("one", (ACCOUNT, H, one)), "two": _file("two", (THIRD, H, two)),
             "reprint": _file("again", (THIRD if blank_first else ACCOUNT, H, [_write(_book(), {10}, "SYN-P2", "合成P2")[10]]))}
    end = "payee_account" if side == "借" else "payer_account"

    def shown():
        assert len(_standing(case)) == 60
        found = [{row["party"] or "" for row in db.q(f"select {end} party from {rows} where case_id=? and trade_time=? and amount=?",
                                                     [case, at, amount])} for rows in ("effective_flows", db.case_flows(case))]
        assert found[0] == found[1]
        kept = ",".join(str(number) for number in _standing(case))
        assert db.q(f"select own_transfer from effective_flows where id in ({kept}) and trade_time=? and amount=?", [at, amount]) == [{"own_transfer": None}]
        return found[0]
    for name in ("reprint", "one", "two") if before else ("one", "two", "reprint"):
        sources[name] = register(client, case, files[name])
    assert shown() == {""}
    assert withdraw(client, case, sources["reprint"]) == 200
    assert shown() == {"SYN-P"}
