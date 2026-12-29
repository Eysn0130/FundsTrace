"""One book exported twice, in two files, counts once: under two cards, or with the day alone in one of them.

Coordinator ruling of 2026-12-24 (10:29): two files are held to what one table is: time, direction, amount and a moving
balance alike row for row, a column one of them lacks no contradiction. What shows less counts and is asked. The
order of import changes nothing, and what a withdrawal leaves counts alone. Amounts are added up by hand.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import permutations
import re
from time import perf_counter

import pytest

from app import account_identity, db, same_side_pairs
from test_cross_source_support import register
from test_posting_prints import counted

ACCOUNT, CARDS = "1100000000000000011", ("6222000000000000015", "6222000000000000023")
SHOPS = ["1100000000000000035", "1100000000000000042", "1100000000000000059", "1100000000000000066", "1100000000000000073"]


def _book(count=40, *, shops=SHOPS, still=False, start="50000.00", step=timedelta(hours=17, minutes=3, seconds=11)):
    """``(time, side, amount, balance, counterparty)``: a few payments a day, every third one a receipt."""
    rows, balance = [], Decimal(start)
    for number in range(count):
        side, amount = "进" if number % 3 == 0 else "出", Decimal(100 + 37 * number) / 4
        balance += 0 if still else amount if side == "进" else -amount
        rows.append((datetime(2026, 3, 1, 9, 7, 5) + number * step, side, f"{amount:.2f}",
                     f"{balance:.2f}", shops[number * 2 % len(shops)]))
    return rows


def _file(name, own, rows, *, serial=None, day=False, balance=True, counter=True, holder="甲"):
    head = ["交易时间", "本方账号", "本方户名"] + ["对方账号"] * counter + ["收付标志", "交易金额"] + ["余额"] * balance + ["币种"] + ["交易流水号"] * bool(serial)
    lines = [[f"{when:%Y-%m-%d}" if day else f"{when:%Y-%m-%d %H:%M:%S}", own, holder] + [other] * counter + [side, amount]
             + [left] * balance + ["CNY"] + [f"{serial}{number:07d}"] * bool(serial)
             for number, (when, side, amount, left, other) in enumerate(rows)]
    return name, ("\n".join(",".join(line) for line in [head, *lines]) + "\n").encode()


def _import(client, case, *files):
    batches = [register(client, case, file)["batch_id"] for file in files]
    assert account_identity.wait_idle(60)
    return batches


def _sum(rows):
    return [("CNY", f"{sum(Decimal(row[2]) for row in rows):.2f}")]


def _asked(case):
    """The questions left open: a pair that balances prove two payments is stored, and asks nothing."""
    return db.q_raw("select count(*) n from same_side_group_pairs where case_id=? and relation='unproved' and judged is null", [case])[0]["n"]


@pytest.mark.parametrize("turned", [False, True], ids=["first then second", "second then first"])
@pytest.mark.parametrize("one,other", [
    ({"serial": "Z"}, {"serial": "Z"}), ({"serial": "Z"}, {}), ({}, {}), ({}, {"counter": False})],
    ids=["numbered", "a file without numbers", "no numbers", "a file without counterparties"])
def test_two_cards_in_two_files_are_one_book(client, make_case, one, other, turned):
    case, rows = make_case("SYN two cards"), _book()
    files = [_file("one.csv", CARDS[0], rows, **one), _file("two.csv", CARDS[1], rows, **other)]
    batches = _import(client, case, *(files[::-1] if turned else files))
    assert counted(client, case) == (40, _sum(rows))
    for batch, left in zip(batches, (40, 0)):
        assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
        assert account_identity.wait_idle(60)
        assert counted(client, case) == (left, _sum(rows) if left else [])


def test_a_card_that_leaves_a_few_rows_out_adds_what_the_other_lacks(client, make_case):
    case, rows = make_case("SYN rows left out"), _book()
    _import(client, case, _file("one.csv", CARDS[0], rows, serial="Z"),
            _file("two.csv", CARDS[1], [row for number, row in enumerate(rows) if number != 11], serial=None))
    assert counted(client, case) == (40, _sum(rows))


@pytest.mark.parametrize("rows,extra", [
    (_book(40, still=True), {}), (_book(40), {"balance": False}), (_book(40, shops=SHOPS[:1], step=timedelta(days=1)), {}), (_book(6), {})],
    ids=["a balance that never moves", "no balance", "one counterparty, as a batch pays", "six rows"])
def test_two_cards_that_show_less_both_count(client, make_case, rows, extra):
    case = make_case("SYN two cards, little shown")
    _import(client, case, _file("one.csv", CARDS[0], rows, **extra), _file("two.csv", CARDS[1], rows, **extra))
    assert counted(client, case) == (2 * len(rows), _sum(rows * 2))


@pytest.mark.parametrize("turned", [False, True], ids=["days first", "times first"])
@pytest.mark.parametrize("numbered", [False, True])
def test_a_file_with_the_day_alone_and_one_with_the_time_are_one_book(client, make_case, turned, numbered):
    case, rows = make_case("SYN days and times"), _book(12)
    files = [_file("days.csv", ACCOUNT, rows, day=True, serial="N" if numbered else None), _file("times.csv", ACCOUNT, rows)]
    batches = _import(client, case, *(files[::-1] if turned else files))
    assert counted(client, case) == (12, _sum(rows))
    kept = db.q_raw("""select f.trade_time from flows f where f.case_id=? and f.id in (
        select kept_id from same_side_folds where case_id=?)""", [case, case])
    assert sorted(row["trade_time"] for row in kept) == [row[0] for row in rows]
    for batch, left in zip(batches, (12, 0)):
        assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
        assert counted(client, case) == (left, _sum(rows) if left else [])


@pytest.mark.parametrize("issued, questions", [(True, 0), (False, 12)], ids=["the bank's own numbers", "counters"])
def test_days_and_times_under_two_numbers_are_two_books_of_postings(client, make_case, issued, questions):
    """Two numbers the bank issued are two payments. Two counters say nothing: beside one balance they are asked (2026-12-29)."""
    case, rows = make_case("SYN days, other numbers"), _book(12)
    files = [_file("days.csv", ACCOUNT, rows, day=True, serial="N"), _file("times.csv", ACCOUNT, rows, serial="M")]
    if issued:
        files = [(name, re.sub(rb"[NM]([0-9]{7})", lambda found: b"%d" % ((8151 + turn) * 10**14 + (int(found[1]) * 77_777_771 + 5) ** 2 % 10**14), content))
                 for turn, (name, content) in enumerate(files)]
    _import(client, case, *files)
    assert (counted(client, case), _asked(case)) == ((24, _sum(rows * 2)), questions)


@pytest.mark.parametrize("rows,extra", [(_book(12, still=True), {}), (_book(12), {"balance": False}), (_book(2), {})],
                         ids=["a balance that never moves", "no balance", "two rows"])
def test_days_and_times_that_show_less_count_and_are_asked(client, make_case, rows, extra):
    case = make_case("SYN days and times, little shown")
    _import(client, case, _file("days.csv", ACCOUNT, rows, day=True, **extra), _file("times.csv", ACCOUNT, rows, **extra))
    assert (counted(client, case), _asked(case)) == ((2 * len(rows), _sum(rows * 2)), len(rows))
    assert same_side_pairs.rebuild(case) is False


def _listed(rows, *, serial=None, own=ACCOUNT, day=False, write=lambda number: number):
    """The same payments in a table of payers and payees, which names no own account and prints no balance."""
    head = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "币种"] + ["交易流水号"] * bool(serial)
    lines = [[f"{when:%Y-%m-%d}" if day else f"{when:%Y-%m-%d %H:%M:%S}", *((write(other), "丁", own, "甲") if side == "进" else (own, "甲", write(other), "丁")), amount, "CNY"]
             + [f"{serial}{number:07d}"] * bool(serial) for number, (when, side, amount, _, other) in enumerate(rows)]
    return "listed.csv", ("\n".join(",".join(line) for line in [head, *lines]) + "\n").encode()


@pytest.mark.parametrize("order", list(permutations(range(3))), ids=str)
def test_a_table_of_payers_and_payees_and_the_books_of_both_count_each_payment_once(client, make_case, order):
    """Six payments, two of them to an account whose own book books them two seconds later: whatever comes first,
    they are six beside two of that account's own, and what stays after a withdrawal is counted from its own rows."""
    case, rows = make_case("SYN payers and payees"), _book(6)
    paid = [(when + timedelta(seconds=2), "进", amount, ACCOUNT) for when, side, amount, _, other in rows if side == "出" and other == SHOPS[2]]
    received, balance = [], Decimal("7000.00")
    for when, side, amount, other in [(rows[0][0] - timedelta(hours=3), "进", "11.00", SHOPS[4]), *paid,
                                      (rows[-1][0] + timedelta(hours=9), "出", "5.00", SHOPS[4])]:
        balance += Decimal(amount) if side == "进" else -Decimal(amount)
        received.append((when, side, amount, f"{balance:.2f}", other))
    assert paid
    every = _sum([*rows, received[0], received[-1]])
    files = [_listed(rows), _file("payer.csv", ACCOUNT, rows), _file("payee.csv", SHOPS[2], received, holder="丁")]
    batches = dict(zip(order, _import(client, case, *(files[place] for place in order))))
    assert counted(client, case) == (8, every)
    assert client.delete(f"/api/batches/{batches[0]}", params={"case_id": case}).status_code == 200
    assert counted(client, case) == (8, every)
    assert client.delete(f"/api/batches/{batches[1]}", params={"case_id": case}).status_code == 200
    assert counted(client, case) == (len(received), _sum(received))


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
def test_payments_alike_are_matched_by_their_count(client, make_case, turned):
    """The table lists one payment of 25.00 three times, the book twice: three payments."""
    case, [row, *_] = make_case("SYN payments alike"), _book(1)
    book = [row, (*row[:3], f"{Decimal(row[3]) + Decimal(row[2]):.2f}", row[4])]
    files = [_listed([row] * 3), _file("book.csv", ACCOUNT, book)]
    _import(client, case, *(files[::-1] if turned else files))
    assert counted(client, case) == (3, _sum([row] * 3))


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("times,booked", [(2, 2), (2, 3), (1, 2)])
@pytest.mark.parametrize("numbered", [False, True])
def test_two_payments_alike_in_both_files_stay_two(client, make_case, turned, times, booked, numbered):
    case, [row, *_] = make_case("SYN payments alike in both"), _book(1)
    book = [(*row[:3], f"{Decimal(row[3]) + number * Decimal(row[2]):.2f}", row[4]) for number in range(booked)]
    files = [_listed([row] * times, serial="S" if numbered else None), _file("book.csv", ACCOUNT, book, serial="S" if numbered else None)]
    _import(client, case, *(files[::-1] if turned else files))
    assert (counted(client, case), _asked(case)) == ((booked, _sum([row] * booked)), 0)


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("write", [lambda number: "", lambda number: number[:4] + "****" + number[-4:]], ids=["blank", "masked"])
def test_an_end_written_in_part_makes_no_one_payment_and_is_asked(client, make_case, turned, write):
    case, rows = make_case("SYN end in part"), _book(6)
    files = [_listed(rows, write=write), _file("book.csv", ACCOUNT, rows)]
    _import(client, case, *(files[::-1] if turned else files))
    assert (counted(client, case), _asked(case)) == ((12, _sum(rows * 2)), 6)


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
def test_a_masked_end_that_cannot_be_the_other_is_not_asked(client, make_case, turned):
    case, rows = make_case("SYN other end"), _book(6)
    files = [_listed(rows, write=lambda number: "9999****0000"), _file("book.csv", ACCOUNT, rows)]
    _import(client, case, *(files[::-1] if turned else files))
    assert (counted(client, case), _asked(case)) == ((12, _sum(rows * 2)), 0)


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
def test_a_table_and_a_book_that_number_a_payment_otherwise_state_two(client, make_case, turned):
    case, rows = make_case("SYN payments numbered"), _book(6)
    files = [_listed(rows, serial="N"), _file("book.csv", ACCOUNT, rows, serial="M")]
    _import(client, case, *(files[::-1] if turned else files))
    assert counted(client, case) == (12, _sum(rows * 2))


def _package(client, case, *files):
    from io import BytesIO
    from zipfile import ZipFile
    from test_overlap_reading_context import single
    held = BytesIO()
    with ZipFile(held, "w") as package:
        for name, body in files:
            package.writestr(name, body)
    single(client, case, "books.zip", held.getvalue())


@pytest.mark.parametrize("balance", [False, True], ids=["no balance", "balance"])
@pytest.mark.parametrize("carrier", ["file", "zip", "directory"])
@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
def test_a_book_that_comes_in_a_package_counts_as_one_that_comes_alone(client, make_case, turned, carrier, balance):
    """Three payments, in a table of payers and payees and in the book, the latter beside a file of three others."""
    from test_overlap_reading_context import directory
    case, rows, others = make_case("SYN packages"), _book(3), _book(3, shops=SHOPS[1:], start="900.00", step=timedelta(days=2, minutes=1))
    book, beside = _file("book.csv", ACCOUNT, rows, serial="Z", balance=balance), _file("other.csv", SHOPS[0], others)
    steps = [lambda: register(client, case, _listed(rows, serial="Z")),
             lambda: directory(client, case, book, beside) if carrier == "directory" else _package(client, case, book, beside)
             if carrier == "zip" else register(client, case, book)]
    for step in steps[::-1] if turned else steps:
        step()
    assert account_identity.wait_idle(60)
    counts = rows if carrier == "file" else [*rows, *others]
    assert counted(client, case) == (len(counts), _sum(counts))


def _every_order(client, make_case, files, rows):
    """Whichever of three files comes first, and is withdrawn afterwards."""
    for order in ((0, 1, 2), (1, 2, 0), (2, 1, 0)):
        case = make_case(f"SYN several files {len(db.q_raw('select id from cases'))}")
        batches = _import(client, case, *(files[place] for place in order))
        assert (counted(client, case), same_side_pairs.undecided_count(case)) == ((len(rows), _sum(rows)), 0), order
        assert client.delete(f"/api/batches/{batches[0]}", params={"case_id": case}).status_code == 200
        assert account_identity.wait_idle(60)
        yield order, counted(client, case)


def _with(file, column, text):
    """The same export with one more column."""
    name, body = file
    head, *lines = body.decode().splitlines()
    return "more-" + name, ("\n".join([f"{head},{column}", *(f"{line},{text}" for line in lines)]) + "\n").encode()


@pytest.mark.parametrize("third", ["another by time", "another by day", "by day without the counterparty"])
def test_three_exports_of_one_book_count_once(client, make_case, third):
    rows = _book(12)
    day, timed = _file("day.csv", ACCOUNT, rows, day=True), _file("timed.csv", ACCOUNT, rows)
    more = {"another by time": _with(timed, "经办", "柜员"), "another by day": _with(day, "经办", "柜员")}.get(
        third, _file("short.csv", ACCOUNT, rows, day=True, counter=False))
    for order, left in _every_order(client, make_case, [day, timed, more], rows):
        assert left == (12, _sum(rows)), order


def test_timed_exports_that_overlap_and_one_of_days_count_once(client, make_case):
    rows = _book(24)
    files = [_file("day.csv", ACCOUNT, rows, day=True), _file("one.csv", ACCOUNT, rows[:15]), _file("two.csv", ACCOUNT, rows[9:])]
    for order, left in _every_order(client, make_case, files, rows):
        assert left == (24, _sum(rows)), order


@pytest.mark.parametrize("times", [1, 2])
def test_two_tables_of_payers_and_the_book_match_file_by_file(client, make_case, times):
    row = (datetime(2026, 3, 1, 9, 7, 5), "出", "100.00", "900.00", SHOPS[0])
    rows = [row, (*row[:3], "800.00", SHOPS[0])][:times]
    table = _listed(rows)
    for order, left in _every_order(client, make_case, [table, _with(table, "摘要", "货款"), _file("book.csv", ACCOUNT, rows)], rows):
        assert left == (times, _sum(rows)), order


@pytest.mark.parametrize("serial,booked,asked", [("Z", 6, 0), (None, 12, 6)], ids=["one number", "no number"])
def test_a_table_of_payers_that_writes_the_day_alone_needs_the_number(client, make_case, serial, booked, asked):
    rows = _book(6)
    table = _listed(rows, serial=serial, day=True)
    for turned in (False, True):
        case, files = make_case(f"SYN day alone {turned}"), [table, _file("book.csv", ACCOUNT, rows, serial=serial)]
        _import(client, case, *(files[::-1] if turned else files))
        assert (counted(client, case), _asked(case)) == ((booked, _sum(rows * (booked // 6))), asked)


@pytest.mark.parametrize("numbered", [False, True])
def test_two_cards_in_one_file_are_one_book(client, make_case, numbered):
    case, rows = make_case("SYN two cards in one file"), _book()
    head, *lines = _file("a.csv", ACCOUNT, rows, serial="Z" if numbered else None)[1].decode().splitlines()
    body = [head + ",本方卡号", *(f"{line},{card}" for card in CARDS for line in lines)]
    _import(client, case, ("cards.csv", ("\n".join(body) + "\n").encode()))
    # Without numbers, nothing proves the first row (25.00, no balance stands before it) a copy: it counts under each
    # card and is asked about (decision table row 4). Every other row counts once.
    assert counted(client, case) == ((40, _sum(rows)) if numbered else (41, _sum([rows[0], *rows])))
    asked = db.q_raw("""select f.amount from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id in (p.left_id,p.right_id) where p.case_id=? and p.judged is null""", [case])
    assert same_side_pairs.undecided_count(int(case)) == (0 if numbered else 1)
    assert [row["amount"] for row in asked] == ([] if numbered else [Decimal("25.00")] * 2)


@pytest.mark.parametrize("ways,booked,asked", [
    ([{"day": True, "serial": "Z"}, {"serial": "Z"}], 6, 0), ([{"day": True}, {}], 12, 6),
    ([{"write": lambda number: ""}, {}], 12, 6), ([{"write": lambda number: number[:4] + "****" + number[-4:]}, {}], 12, 6)],
    ids=["one number", "a day and no number", "a blank end", "a masked end"])
def test_two_tables_of_payers_that_no_book_stands_beside(client, make_case, ways, booked, asked):
    rows = _book(6)
    files = [_listed(rows, **way) for way in ways]
    for turned in (False, True):
        case = make_case(f"SYN tables of payers {turned}")
        _import(client, case, *(files[::-1] if turned else files))
        assert (counted(client, case), _asked(case)) == ((booked, _sum(rows * (booked // 6))), asked)


def test_tables_of_payers_by_day_and_by_time_are_one_beside_a_book_without_numbers(client, make_case):
    rows = _book(6)
    files = [_listed(rows, serial="Z", day=True), _listed(rows, serial="Z"), _file("book.csv", ACCOUNT, rows)]
    for order, left in _every_order(client, make_case, files, rows):
        # Without the table that writes both, the days with numbers and the times without show nothing in common.
        assert left == ((12, _sum(rows * 2)) if order[0] == 1 else (6, _sum(rows))), order


def test_a_batch_of_one_amount_to_masked_accounts_is_asked(client, make_case):
    """Seventy payments of a day: how many rows the day has does not take the question away."""
    first, *_ = _book(1)
    rows = [(first[0] + number * timedelta(seconds=61), "出", "100.00", f"{900000 - 100 * number}.00", SHOPS[0]) for number in range(70)]
    case = make_case("SYN masked batch")
    _import(client, case, _listed(rows, write=lambda number: number[:4] + "****" + number[-4:]), _file("book.csv", ACCOUNT, rows))
    assert (counted(client, case), _asked(case)) == ((140, _sum(rows * 2)), 70)


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("more", [{"serial": "N", "counter": False}, {"serial": "N"}, {"counter": False}], ids=lambda more: "-".join(more))
def test_two_exports_by_day_that_each_lack_a_column_are_one_book(client, make_case, turned, more):
    case, rows = make_case("SYN two by day"), _book(12)
    files = [_file("days.csv", ACCOUNT, rows, day=True), _file("other.csv", ACCOUNT, rows, day=True, **more)]
    _import(client, case, *(files[::-1] if turned else files))
    assert (counted(client, case), same_side_pairs.undecided_count(case)) == ((12, _sum(rows)), 0)


@pytest.mark.parametrize("files,booked,asked", [
    # Two books, one by day: the balances tell the postings, and the zeros do not keep them apart.
    (lambda rows: [_file("d.csv", ACCOUNT, rows, serial="0001", day=True), _file("t.csv", ACCOUNT, rows, serial="1")], 6, 0),
    # Payers and payees by day beside the same by time: nothing but the numbers would tell them, and zeros prove nothing.
    (lambda rows: [_listed(rows, serial="0001", day=True), _listed(rows, serial="1")], 12, 6),
], ids=["books", "tables of payers"])
@pytest.mark.parametrize("turned", [False, True])
def test_numbers_that_only_leading_zeros_tell_apart_are_no_conflict_and_no_proof(client, make_case, turned, files, booked, asked):
    files = files(_book(6))
    case = make_case()
    _import(client, case, *(reversed(files) if turned else files))
    assert (counted(client, case)[0], _asked(case)) == (booked, asked)


def test_a_number_another_source_wrote_counts_whatever_the_order_and_is_gone_with_it(client, make_case):
    """The book without numbers takes them from the one that writes them, so a table by day finds the posting. Without
    that book the table writes the day alone and a number the other lacks: nothing proves a copy, and each is asked."""
    rows = _book(4)
    files = [_file("blank.csv", ACCOUNT, rows), _file("numbered.csv", ACCOUNT, rows, serial="Z"),
             _listed(rows, serial="Z", day=True)]
    for order, left in _every_order(client, make_case, files, rows):
        case = db.q_raw("select max(id) id from cases")[0]["id"]
        # Order (1, 2, 0) withdraws the book that writes the numbers.
        assert (left, _asked(case)) == (((8, _sum(rows * 2)), 4) if order[0] == 1 else ((4, _sum(rows)), 0)), order


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("listed,booked,left", [("N", "N", 10), ("N", "M", 20), (None, None, 10), ("N", None, 10)],
                         ids=["one number", "two numbers", "no numbers", "a book without numbers"])
def test_a_crowd_alike_is_matched_by_its_count_unless_its_numbers_say_otherwise(client, make_case, monkeypatch, listed, booked, left, turned):
    """Ten payments of 25.00 in one second, in the table and in the book: as with a few of them, the rows alike are
    matched by their count, numbered or not, and two numbers are two payments. Nothing is asked."""
    monkeypatch.setattr(same_side_pairs, "CROWD_LIMIT", 6)
    case, [row, *_] = make_case("SYN crowd alike"), _book(1)
    book = [(*row[:3], f"{Decimal(row[3]) + number * Decimal(row[2]):.2f}", row[4]) for number in range(10)]
    files = [_listed([row] * 10, serial=listed), _file("book.csv", ACCOUNT, book, serial=booked)]
    _import(client, case, *(files[::-1] if turned else files))
    assert counted(client, case) == (left, _sum([row] * left))
    _, partial, _, _ = same_side_pairs._two_ended(case)
    assert partial == set()
    assert same_side_pairs.rebuild(case) is False


BOOK, DAY = {"own": ACCOUNT}, {"trade_time": datetime(2026, 3, 1), "undated": True}


def _serial(number):
    return {"number": f"N{number:07d}"}


# What the ``number``-th of ``many`` rows of either file states besides its payment; how many of them are one payment
# with a row of the other file, how many of all rows are asked about, and the files where they are not two.
ALIKE = {
    "a book": (lambda file, number, many: BOOK if file else {}, 1, 0),
    "a numbered book": (lambda file, number, many: {**_serial(number), **(BOOK if file else {})}, 1, 0),
    "a book that lacks some numbers": (lambda file, number, many: {**({} if file and number > many - 11 else _serial(number)),
                                                                   **(BOOK if file else {})}, 1, 0),
    # A number that one table alone writes proves no one payment.
    "a table that lacks half its numbers": (lambda file, number, many: {} if file and number % 2 else _serial(number), 0, 2),
    "balances in turned order": (lambda file, number, many: {"balance": Decimal(many - 1 - number if file else number)}, 1, 0),
    "issued numbers in turned order": (lambda file, number, many: {
        "issued": {"订单号": (("9", str(700_000 + (many - 1 - number if file else number))),)}}, 1, 0),
    "other numbers": (lambda file, number, many: _serial(number + file * many), 0, 0),
    "the day alone": (lambda file, number, many: DAY if file else {}, 0, 2),
    "the day alone, numbered": (lambda file, number, many: {**_serial(number), **(DAY if file else {})}, 1, 0),
    "every payment its second": (lambda file, number, many: {"trade_time": datetime(2026, 3, 1) + timedelta(seconds=3 * number + 1)}, 1, 0),
    "text in the number column": (lambda file, number, many: {"issued": {"订单号": (("x", f"第{number}笔"),)}}, 1, 0),
    "numbers beside balances": (lambda file, number, many: {"balance": Decimal(number)} if file else _serial(number), 0, 2),
    "neither beside numbers beside balances": (lambda file, number, many: [
        {}, {"balance": Decimal(number)}, _serial(number)][file], 0, 3, 3),
}


@pytest.mark.parametrize("many", [150, 5_000])
@pytest.mark.parametrize("kind", ALIKE)
def test_thousands_of_one_moment_are_matched_or_asked_in_a_time_that_grows_with_their_number(monkeypatch, kind, many):
    """Two files or three of so many payments of 25.00 each: comparing each row with each would take hours."""
    stated, joined, asked, *files = ALIKE[kind]
    flows, rows = [], {}
    for file in range(*files or (2,)):
        for number in range(many):
            said = {"issued": None, **stated(file, number, many)}
            flows.append({"id": len(flows) + 1, "own": "", "payer": ACCOUNT, "payee": SHOPS[0], "payer_name": "甲", "payee_name": "丁",
                          "summary": None, "amount": Decimal("25.00"), "currency": "CNY", "balance": None, "moment": 1, "number": "",
                          "trade_time": datetime(2026, 3, 1, 9, 7, 5), "trade_time_utc": None, "undated": False, **said})
            rows[len(flows)] = [{"member_sha256": str(file), "member_size": 1, "source_row": number, "member_path": "a",
                                 "kind": True, "verified": False, "issued": said["issued"], "unnamed": ()}]
    monkeypatch.setattr(same_side_pairs, "_filled", lambda *_: None)
    monkeypatch.setattr(same_side_pairs, "_confirmed", lambda *_: set())
    monkeypatch.setattr(same_side_pairs, "_rows", lambda *_: rows)
    monkeypatch.setattr(same_side_pairs.db, "q_raw", lambda *_: flows)
    started = perf_counter()
    full, partial, _, _ = same_side_pairs._two_ended("1")
    assert perf_counter() - started < 90
    questioned = {flow for pair in partial for flow in pair}
    assert (len(full), len(questioned)) == (joined * many, asked * many)
