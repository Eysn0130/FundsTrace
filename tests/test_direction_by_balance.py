"""A word for the direction that the balances disprove gives way, and the row asks (2026-12-29, ruling of 2027-01-02).

A movement of twice the amount, left out just before a row, leaves the same balances as a row whose word is wrong. So
no row is turned in silence. It counts as the balances say where they close on both sides of it only so; with a gap
right beside it, or more than ten such rows in a book, it counts as written. No text decides.
"""

from decimal import Decimal
from itertools import permutations
import json
import random
import re

import pytest

from app import source_ledger
from test_amount_direction_rules import A, B, C
from test_cross_source_support import register, withdraw
from test_posting_prints import asked
from test_row_direction_answer import settle
from test_table_restorations import BACK, D, HEADERS, OUT, _csv, _long, _parse, _row

LEVEL = Decimal(100000)


def _book(count, level=LEVEL, day=1, month=5):
    """Plain postings of sums that hardly return, one after the other, that end at ``level``."""
    moves = [Decimal(-1) ** n * (31 + 17 * n % 911) for n in range(count)]
    left, rows = level - sum(moves), []
    for n, move in enumerate(moves):
        left += move
        rows.append(_row(f"2030-{month:02d}-{day + n // 24:02d} {n % 24:02d}:10:00", D, f"{abs(move)}.00", "进" if move > 0 else "出",
                         f"{left:.2f}", f"SYN-{month}-{n}"))
    return rows, left


def _moved(start, moves):
    """Rows of ``(clock, party, amount, the word printed, how it moved, text)`` from the balance ``start``."""
    rows, left = [], Decimal(start)
    for number, (clock, party, amount, word, way, *text) in enumerate(moves):
        left += Decimal(amount) * (1 if way == "进" else -1)
        rows.append(_row(clock, party, f"{Decimal(amount):.2f}", word, f"{left:.2f}", f"SYN-X{clock[-2:]}-{number}", *(text or ["转账"])))
    return rows, left


def _judged(moves, *, before=40, after=30, lost=None, dated=False, backwards=False, real=None):
    """[(how the row counts, whether it asks, its basis)] of the rows ``moves`` amid a plain book. ``lost``: these rows of it are left out.
    ``dated``: the file writes no time of day. ``backwards``: it lists the newest row first. ``real``: the rows in the order they happened."""
    head, level = _book(before)
    rows, level = _moved(level, real or moves)
    if real:  # the file lists the rows of ``real`` in another order
        rows = [rows[real.index(move)] for move in moves]
    tail, _ = _book(after, month=7)
    shift = level - (Decimal(tail[0][5]) - Decimal(tail[0][3]) * (1 if tail[0][4] == "进" else -1)) if tail else 0
    tail = [[*row[:5], f"{Decimal(row[5]) + shift:.2f}", *row[6:]] for row in tail]
    table = [*head, *rows, *tail]
    table = [row for n, row in enumerate(table) if n not in (lost or ())]
    first = len(head) + 2 - sum(n < len(head) for n in lost or ())
    if dated:
        table = [[row[0][:10], *row[1:]] for row in table]
    read = _parse(table[::-1] if backwards else table)
    assert len(read) == len(table)
    if backwards:
        read = {len(table) + 3 - number: row for number, row in read.items()}
    plain = [row for number, row in read.items() if not first <= number < first + len(rows)]
    assert all(flow for _, flow, _ in plain) and not any(details.get("direction_basis") == "source_running_balance" for *_, details in plain)
    return [("出" if flow[0] == A else "进", bool(details.get("amount_sign_question")), details["direction_basis"] == "source_running_balance")
            for _, flow, details in (read[first + n] for n in range(len(rows)))]


OUT_AS_WRITTEN, IN_AS_WRITTEN = ("出", False, False), ("进", False, False)
LIKELY, ASKED = ("进", True, True), ("出", True, False)
PAID = ("2030-06-01 09:00:00", B, 250, "出", "出")


def _return(clock="09:04:00", party=B, amount=250, text="转账", day="2030-06-01"):
    return f"{day} {clock}", party, amount, "出", "进", text


# ------------------------------------------------------------------ the payment stands right before the row

@pytest.mark.parametrize("party,clock", [(B, "09:04:00"), (B, "09:10:00"), ("", "09:04:00")], ids=["four minutes", "ten minutes", "no party on either"])
def test_a_payment_that_comes_back_right_after_counts_as_money_in(party, clock):
    """Two equal withdrawals with a receipt of twice the sum left out between them read the same: the question stays."""
    assert _judged([(PAID[0], party, *PAID[2:]), _return(clock, party)]) == [OUT_AS_WRITTEN, LIKELY]


def test_no_word_for_a_return_makes_it_silent():
    for text in ("退款", "退货付款", "退款支出", "付退款", "退款转出"):
        for before, after in ((40, 30), (130, 10)):
            assert _judged([PAID, _return(text=text)], before=before, after=after) == [OUT_AS_WRITTEN, LIKELY]
    assert _judged([(*PAID, "退款"), _return(text="退款")]) == [OUT_AS_WRITTEN, LIKELY]


def test_a_row_between_payment_and_return_that_names_nobody_asks():
    assert _judged([(PAID[0], "", *PAID[2:]), ("2030-06-01 09:01:00", "", 40, "出", "出"), _return(party="")])[-1] == LIKELY


def test_two_returns_near_each_other_are_read_together():
    assert _judged([PAID, _return(), ("2030-06-02 09:00:00", C, 70, "出", "出"), _return("09:03:00", C, 70, day="2030-06-02")]) == [OUT_AS_WRITTEN, LIKELY] * 2


def test_a_fee_comes_back_with_its_payment():
    paid = [PAID, ("2030-06-01 09:00:01", "", 3, "出", "出", "手续费")]
    back = [_return(), _return(party="", amount=3, text="手续费")]
    assert _judged([*paid, *back]) == [OUT_AS_WRITTEN] * 2 + [LIKELY] * 2


@pytest.mark.parametrize("moves", [
    [PAID, _return("09:10:01")],
    [PAID, _return("09:10:01", text="退款")],
    [PAID, _return(party=C)],
    [PAID, _return(party="")],
    [PAID, _return(amount=251)],
    [PAID, ("2030-06-01 09:01:00", C, 40, "出", "出"), _return()],
    [_return()],
    [_return(text="退款")],
], ids=["over ten minutes", "over ten minutes, a refund by its text", "another party", "a party on one of the two", "another amount", "a row between", "no payment", "only a word"])
def test_what_the_balances_alone_say_counts_so_and_asks(moves):
    *others, last = _judged(moves)
    assert last == LIKELY and others == [OUT_AS_WRITTEN] * len(others)


@pytest.mark.parametrize("gone,expected", [(20, LIKELY), (38, LIKELY), (39, ASKED), (42, ASKED), (43, ASKED), (44, LIKELY)])
def test_only_a_gap_right_beside_the_row_keeps_it_as_written(gone, expected):
    """Row 41 came back (rows from 0). The one before it has no step before it where row 39 is missing, and the one after
    it none after it where row 43 is. A row left out farther away says nothing of this one."""
    moves = [("2030-06-01 08:00:00", C, 40, "出", "出"), _return("10:04:00")]
    assert _judged(moves, lost={gone})[-1] == expected


def test_a_return_near_the_start_of_a_book_asks():
    assert _judged([PAID, _return()], before=20)[-1] == LIKELY


@pytest.mark.parametrize("after,last", [(3, LIKELY), (1, LIKELY), (0, ASKED)])
def test_at_the_end_of_a_book_a_row_has_to_follow(after, last):
    assert _judged([PAID, _return()], before=90, after=after)[-1] == last


def test_a_payment_and_its_return_dated_without_a_time_among_rows_with_one_ask():
    """00:00:00 beside clocks is a day, not a time: how soon the money came back is not known."""
    paid = ("2030-06-01 00:00:00", *PAID[1:])
    assert _judged([paid, _return("00:00:00")]) == [OUT_AS_WRITTEN, LIKELY]


@pytest.mark.parametrize("count,second", [(4, LIKELY), (10, LIKELY)])
def test_the_same_return_again_and_again_is_a_habit_of_the_export(count, second):
    """Pay 250, receive 500, pay 250, day after day, the receipts left out: every second payment seems to come back. They
    all ask; more than ten of them count as written."""
    days = [move for day in range(1, count + 1) for move in ((f"2030-06-{day:02d} 09:00:00", B, 250, "出", "出"), _return(day=f"2030-06-{day:02d}"))]
    judged = _judged(days)
    assert judged[::2] == [OUT_AS_WRITTEN] * count and judged[1::2] == [second] * count


def test_more_than_ten_returns_stay_as_written_with_one_question():
    days = [move for day in range(1, 12) for move in ((f"2030-06-{day:02d} 09:00:00", B, 250, "出", "出"), _return(day=f"2030-06-{day:02d}"))]
    judged = _judged(days)
    assert {(way, turned) for way, _, turned in judged} == {("出", False)} and sum(asks for _, asks, _ in judged) == 1


def _again(clock, word="出", way="出", text="转账"):
    return f"2030-06-01 {clock}", B, 250, word, way, text


@pytest.mark.parametrize("moves,at", [
    ([PAID, _return(), _again("09:04:37"), _again("09:09:00", "进", "进")], 1),
    ([PAID, _again("09:04:00", "进", "进"), _again("09:04:37"), _return("09:09:00")], 3),
    ([_again("08:00:00"), _again("08:01:00", "进", "进"), PAID, _return(), _again("09:04:37")], 3),
    ([PAID, _again("09:00:30"), _return(), _again("09:05:00")], 2),
    ([PAID, _return(), _again("09:04:37")], 1),
    ([PAID, _again("09:00:30"), _return()], 2),
    ([PAID, _again("09:00:33"), _again("09:01:05"), _again("09:01:39"), _return("09:04:32"), _again("09:05:28")], 4),
], ids=["again and returned again", "after a return by its word", "after an earlier round", "twice, returned, again", "again", "twice before",
        "four times, returned, again"])
def test_a_payment_made_again_about_its_return_leaves_the_return_its_way(moves, at):
    """The like round may be one printed twice, so the ledger names no way for its rows; the return by its word leaves a gap all the same."""
    judged = _judged(moves)
    assert judged.pop(at) == LIKELY
    assert judged == [(row[4], False, False) for place, row in enumerate(moves) if place != at]


def test_a_round_again_with_a_word_for_the_return_is_asked_about_too():
    moves = [PAID, _return(text="退款"), _again("09:04:37"), _again("09:09:00", "进", "进", "退款")]
    assert _judged(moves) == [OUT_AS_WRITTEN, LIKELY, OUT_AS_WRITTEN, IN_AS_WRITTEN]


@pytest.mark.parametrize("moves,stays", [
    ([PAID, _return(), _again("09:04:37"), _return("09:09:00")], [LIKELY, LIKELY]),
    ([PAID, _again("09:00:30"), _again("09:04:00"), _again("09:05:00", "进", "进")], []),
    ([PAID, _again("09:00:30"), _again("09:00:30"), _again("09:01:00", "进", "进")], []),
    ([PAID, _again("09:04:00", "进", "进"), _again("09:04:37"), _again("09:09:00", "进", "进")], []),
    ([PAID, _again("09:01:00", "进", "进"), _again("09:02:00"), _return("09:40:00")], [LIKELY]),
], ids=["two equal returns", "a third payment", "two in one second", "two rounds as written", "a return long after"])
def test_only_the_wrong_word_among_like_rounds_gives_way(moves, stays):
    judged = _judged(moves)
    assert [row for row in judged if row[1] or row[2]] == stays
    assert [row[0] for row in judged] == [move[4] for move in moves]


@pytest.mark.parametrize("run_on", [True, False], ids=["one row again", "two rows again"])
def test_a_row_printed_again_later_is_no_return(run_on):
    """The fifth row is the third once more, under a later clock: the balances run on from the fourth. Where the fourth is
    printed again behind it, they read the same as a return and a payment: that asks."""
    moves = [PAID, _again("09:00:33"), _again("09:01:05"), _again("09:01:39"), _again("09:05:28")]
    head, level = _book(40)
    rows, level = _moved(level, moves[:5 if run_on else 4])
    again = [[clock, *row[1:7], "SYN-AGAIN-" + clock[-2:], *row[8:]] for clock, row in (("2030-06-01 09:04:32", rows[2]), ("2030-06-01 09:05:06", rows[3]))]
    rows[4:4] = again[:1 if run_on else 2]
    tail, _ = _book(30, month=7)
    shift = level - (Decimal(tail[0][5]) - Decimal(tail[0][3]) * (1 if tail[0][4] == "进" else -1))
    read = _parse([*head, *rows, *([*row[:5], f"{Decimal(row[5]) + shift:.2f}", *row[6:]] for row in tail)])
    turned = [(number - 42, bool(details.get("amount_sign_question"))) for number, (_, flow, details) in read.items()
              if 42 <= number < 48 and flow[0] != A]
    assert turned == ([] if run_on else [(4, True)])


def test_like_rounds_at_random_turn_no_right_word_unasked():
    """Payments and returns of one sum, each with its right word; in half of the books a receipt of twice the sum is left out."""
    draw, asked_about = random.Random(20291229), 0
    for turn in range(60):
        moves, clock = [], 0
        for _ in range(draw.randint(3, 7)):
            clock += draw.choice((130, 173, 240, 500))  # sooner, an older rule pairs them
            way = draw.choice("出出进")
            moves.append(_again(f"{9 + clock // 3600:02d}:{clock // 60 % 60:02d}:{clock % 60:02d}", way, way))
        lost = draw.randrange(1, len(moves)) if turn % 2 else None
        if lost:
            moves.insert(lost, (moves[lost - 1][0], C, 500, "进", "进", "转账"))
        head, level = _book(40)
        rows, level = _moved(level, moves)
        tail, _ = _book(30, month=7)
        shift = level - (Decimal(tail[0][5]) - Decimal(tail[0][3]) * (1 if tail[0][4] == "进" else -1))
        tail = [[*row[:5], f"{Decimal(row[5]) + shift:.2f}", *row[6:]] for row in tail]
        table = [row for place, row in enumerate([*head, *rows, *tail]) if not lost or place != 40 + lost]
        read = _parse(table)
        assert len(read) == len(table)
        for row, (_, flow, details) in zip(table, read.values()):
            if (flow[0] == A) != (row[4] == "出"):
                assert lost and details.get("amount_sign_question"), moves
                asked_about += 1
    assert asked_about < 30


def test_an_account_that_passes_a_receipt_on_in_halves_asks():
    halves = [("2030-06-02 09:00:00", C, 500, "进", "进"), ("2030-06-02 09:05:00", B, 250, "出", "出"), ("2030-06-02 09:09:00", B, 250, "出", "出")]
    assert _judged([PAID, _return(), *halves])[1] == LIKELY


# ------------------------------------------------------------------ both words exchanged

def _exchanged(count, amounts=(300, 45, 1200, 77, 610, 18), start=1):
    return [(f"2030-06-{start + n:02d} 09:00:00", (B, C, D)[n % 3], amounts[n % len(amounts)], *(("出", "进") if n % 2 else ("进", "出"))) for n in range(count)]


def test_a_stretch_with_both_words_exchanged_counts_as_the_balances_say():
    turned = {"出": ("进", True, True), "进": ("出", True, True)}
    for after in (30, 0):    # at the end of the book as well: the stretch is its own second sign
        assert _judged(_exchanged(6), before=130, after=after) == [turned[word] for *_, word, _ in _exchanged(6)]


@pytest.mark.parametrize("moves", [_exchanged(3), _exchanged(6, (300, 45))], ids=["three rows", "two amounts"])
def test_a_short_or_uniform_stretch_asks(moves):
    assert _judged(moves) == [(way, True, True) for *_, way in moves]


def test_a_book_whose_balance_is_a_debt_keeps_its_words():
    """Every row of it moves the balance against its word. Neither the whole book nor a part of it is turned."""
    _, level = _book(1)
    rows, _ = _moved(level, [(f"2030-06-{1 + n // 20:02d} {n % 20:02d}:00:00", (B, C, D)[n % 3], 31 + 17 * n % 911, *(("出", "进") if n % 4 else ("进", "出")))
                             for n in range(200)])
    assert not any(details.get("direction_basis") == "source_running_balance" for *_, details in _parse(rows).values())


@pytest.mark.parametrize("moves", [
    [(100, "出"), (20, "出"), (30, "出"), (10, "进"), (40, "进"), (100, "进")],
    [(100, "出"), (20, "出"), (30, "出"), (15, "出"), (65, "进"), (100, "进")],
    [(100, "出"), (20, "出"), (30, "出"), (10, "进"), (25, "出"), (5, "进"), (60, "进"), (100, "进")],
    [(100, "出"), (20, "出"), (30, "出"), (15, "出"), (25, "出"), (90, "进"), (100, "进")],
    [(50, "出"), (70, "出"), (30, "出"), (10, "进"), (25, "出"), (5, "进"), (80, "进"), (100, "进")],
], ids=["both words", "one word", "both words, longer", "one word, longer", "past zero, not from it"])
@pytest.mark.parametrize("text", ["转账", "退款"])
def test_an_overdraft_printed_without_its_sign_keeps_its_words(moves, text):
    """100 pays 100, goes into debt and comes back: between the two zeros every row seems to deny its word."""
    head, level = _book(130)
    rows, left = [_row("2030-06-01 08:00:00", D, f"{level - 100:.2f}", "出", "100.00", "SYN-Z")], Decimal(100)
    for n, (amount, word) in enumerate(moves):
        left += amount if word == "进" else -amount
        rows.append(_row(f"2030-06-01 09:{n}0:00", (B, C)[n % 2], f"{amount}.00", word, f"{abs(left):.2f}", f"SYN-Z{n}", text))
    tail = [_row(f"2030-07-{1 + n:02d} 08:00:00", D, f"{7 + n}.00", "进", f"{100 + sum(range(7, 8 + n))}.00", f"SYN-T{n}") for n in range(28)]
    read = _parse([*head, *rows, *tail])
    mine = [read[len(head) + 3 + n] for n in range(len(moves))]
    assert not any(details.get("direction_basis") == "source_running_balance" for *_, details in mine)
    assert any(details.get("amount_sign_question") for *_, details in mine)


# ------------------------------------------------------------------ several returns in a row

def _three(text="转账"):
    return [_return(f"09:0{n}:00", party, amount, text) for n, party, amount in ((3, B, 250), (4, C, 70), (5, D, 1900))]


def test_returns_in_a_row_count_so_and_each_asks():
    assert _judged([PAID, *_three()]) == [OUT_AS_WRITTEN] + [LIKELY] * 3
    for text in ("退款", "转账", "退货付款"):
        assert _judged(_three(text)) == [LIKELY] * 3


# ------------------------------------------------------------------ how the file is written

def _shapes():
    return {"came back": ([PAID, _return()], [OUT_AS_WRITTEN, LIKELY]),
            "with its word": ([PAID, _return(text="退款")], [OUT_AS_WRITTEN, LIKELY]),
            "exchanged": (_exchanged(5), [("进" if n % 2 else "出", True, True) for n in range(5)]),
            "in a row": (_three("退款"), None)}


@pytest.mark.parametrize("shape", _shapes())
def test_a_file_read_backwards_says_the_same(shape):
    moves, expected = _shapes()[shape]
    assert _judged(moves, backwards=True) == (expected or _judged(moves))


@pytest.mark.parametrize("shape", _shapes())
@pytest.mark.parametrize("backwards", [False, True])
def test_a_file_without_a_time_of_day_never_turns_a_row_silently_for_its_payment(shape, backwards):
    """Nothing says how soon the money came back, and the rows of a day may stand in any order."""
    moves, _ = _shapes()[shape]
    judged = _judged(moves, dated=True, backwards=backwards)
    assert all(asks for _, asks, turned in judged if turned)
    assert [way for way, *_ in judged] == [move[4] for move in moves]
    assert [asks for _, asks, _ in judged] == [word != way for *_, word, way in (move[:5] for move in moves)]


def test_rows_of_one_second_say_the_same_in_every_order():
    """Two rows of a stretch with both words exchanged share a second. Each row of it that closes only the other way in
    every order is turned, and asks."""
    def told(moves, order):
        judged = _judged([moves[n] for n in order], real=moves)
        return [judged[order.index(n)] for n in range(len(moves))]
    clear = _exchanged(5)
    clear[2] = (clear[1][0], *clear[2][1:])
    both = [_exchanged(2)[0], *(("2030-06-01 09:30:00", party, 10, word, way) for party, word, way in ((B, "出", "进"), (C, "出", "进"), (D, "进", "出"))),
            *_exchanged(6)[3:]]
    for moves in (clear, both):
        start = next(n for n, move in enumerate(moves) if move[0] == moves[n + 1][0])
        size = sum(move[0] == moves[start][0] for move in moves)
        [first, *others] = [told(moves, [*range(start), *middle, *range(start + size, len(moves))])
                            for middle in permutations(range(start, start + size))]
        assert all(other == first for other in others)
        # Of the two alike in one second, one may have moved as written: it does not ask.
        assert sum(asks for _, asks, _ in first) == len(first) - (moves is both), first


# ------------------------------------------------------------------ what is no wrong word

def test_no_payment_is_turned_in_silence_where_rows_are_left_out_at_random():
    """Books in which every word is right, some rows left out: a row the balances then seem to turn asks."""
    for seed in range(12):
        chance = random.Random(seed)
        moves = [(f"2030-06-{1 + n // 12:02d} {8 + n % 12:02d}:{chance.choice((0, 3)):02d}:00", chance.choice((B, C)), chance.choice((50, 100, 200, 400)),
                  *(("出", "出") if chance.random() < .6 else ("进", "进"))) for n in range(60)]
        gone = {40 + n for n in chance.sample(range(60), 4)}
        head, level = _book(40)
        rows, _ = _moved(level, moves)
        table = [row for n, row in enumerate([*head, *rows]) if n not in gone]
        assert all(details.get("amount_sign_question") for *_, details in _parse(table).values()
                   if details.get("direction_basis") == "source_running_balance"), seed


# ------------------------------------------------------------------ in a case

def _file(moves, *, after=30, since=0):
    """A whole statement around ``moves`` from its row ``since`` on, and the file rows of ``moves`` in it."""
    head, level = _book(40)
    rows, level = _moved(level, moves)
    tail, _ = _book(after, month=7)
    shift = level - (Decimal(tail[0][5]) - Decimal(tail[0][3]) * (1 if tail[0][4] == "进" else -1)) if tail else 0
    tail = [[*row[:5], f"{Decimal(row[5]) + shift:.2f}", *row[6:]] for row in tail]
    return _csv(HEADERS, [*head, *rows, *tail][since:]), [len(head) - since + 2 + n for n in range(len(moves))]


def _counted(client, database, case):
    """Whether each counted payment of 250 went out."""
    client.get(f"/api/v1/cases/{case}/stats").raise_for_status()
    return sorted(row["out"] for row in database.q_raw("""select payer_account=? as out from effective_flows f where case_id=? and amount=250 and id not in (
        select flow_id from same_side_folds where case_id=f.case_id and flow_id<>kept_id)""", [A, case]))


def _open(case):
    return len(source_ledger.open_questions(case))


@pytest.mark.parametrize("first,second", [("a.csv", "b.csv"), ("b.csv", "a.csv")])
@pytest.mark.parametrize("text,since,number", [("转账", 10, True), ("转账", 30, True), ("退款", 40, True), ("转账", 10, False), ("转账", 40, False)])
def test_a_turned_row_counts_once_beside_a_second_statement(client, database, make_case, text, since, number, first, second):
    """b.csv begins at row ``since`` of a.csv. Each file turns the row by its own balances, and it counts once."""
    moves = [PAID, _return(text=text)]
    bodies = {"a.csv": _file(moves)[0], "b.csv": _file(moves, after=60, since=since)[0]}
    if not number:
        bodies = {name: re.sub(rb"SYN-X[-0-9]+", b"", body) for name, body in bodies.items()}
    case, held, standing = int(make_case("SYN 退回")), {}, []

    def right():
        assert _counted(client, database, case) == [False, True] and _open(case), standing

    def load(name):
        held[name] = register(client, case, (name, bodies[name]))
        standing.append(name)
        right()
    for name in (first, second):
        load(name)
    for name in (first, second):
        assert withdraw(client, case, held[name]) == 200
        standing.remove(name)
        right()
        load(name)


@pytest.mark.parametrize("numbers", [True, False])
@pytest.mark.parametrize("first", ["long", "short"])
def test_a_file_that_ends_at_the_row_never_counts_it_twice(client, database, make_case, first, numbers):
    """Nothing follows the row in the short file, which so reads it as written, and asks."""
    bodies = {"long": _file([PAID, _return()])[0], "short": _file([PAID, _return()], after=0)[0]}
    if not numbers:
        bodies = {name: re.sub(rb"SYN-X[-0-9]+", b"", body) for name, body in bodies.items()}
    case = int(make_case("SYN 两份"))
    for name in sorted(bodies, key=lambda name: name != first):
        register(client, case, (f"{name}.csv", bodies[name]))
        out, paid = _counted(client, database, case)
        assert paid and _open(case)
    assert out is (first == "short" and not numbers)


@pytest.mark.parametrize("since,after,way", [(0, 30, "out"), (40, 30, "out"), (0, 0, "in")], ids=["was turned", "turned in a short file", "was as written"])
def test_what_the_user_says_of_the_row_stands_before_the_balances(client, database, make_case, since, after, way):
    moves = [PAID, _return()]
    body, at = _file(moves, since=since, after=after)
    case = int(make_case("SYN 退回，已答"))
    register(client, case, ("a.csv", body))
    said = [way == "out", True]
    assert _counted(client, database, case) == [not said[0], True] and _open(case) == 1
    settle(client, database, case, way, row=at[1])
    assert _counted(client, database, case) == said and _open(case) == 0
    settle(client, database, case, None, row=at[1])    # taken back
    assert _counted(client, database, case) == [not said[0], True] and _open(case) == 1
    settle(client, database, case, way, row=at[1])
    # Another file of the account changes nothing that was said; its own print asks for itself.
    register(client, case, ("b.csv", _file(moves, after=60, since=5)[0]))
    assert _counted(client, database, case) == said and _open(case) == 1
