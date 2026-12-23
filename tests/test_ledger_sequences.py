"""The rebuilt ledger answers "only" for a row exactly where no other arrangement is as good.

Amounts are synthetic units; a step is written (move, balance after it)."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import permutations, product
import random
from time import process_time

import pytest

from app import ledger_sequences as ledgers
from app.ledger_sequences import Row, rebuild

DAY = datetime(2026, 5, 19)
SECOND, WHOLE_DAY = timedelta(seconds=1), timedelta(seconds=86399)


def at(seconds, move, balance, key=None, *, until=None):
    """One row at ``seconds`` into the day; an open direction is written as a tuple."""
    start = DAY + seconds * SECOND
    return Row((seconds, move, balance) if key is None else key, start, start if until is None else DAY + until * SECOND,
               move if isinstance(move, tuple) else (move,), balance)


def chain(*moves, opening=100, first=1):
    """Rows one minute apart, each named by its place."""
    rows, balance = [], opening
    for place, move in enumerate(moves, first):
        balance += move
        rows.append(at(60 * place, move, balance, place))
    return rows


def without(rows, *keys):
    return [row for row in rows if row.key not in keys]


def shuffled(rows, seed=1):
    rows = list(rows)
    random.Random(seed).shuffle(rows)
    return rows


def day(ledger):
    return ledger.span(DAY + 90 * SECOND, DAY + 150 * SECOND)


# ---------------------------------------------------------------- one ledger, one series

def test_a_gapless_ledger_names_every_prior_row_whatever_order_it_is_given_in():
    ledger = rebuild(shuffled(chain(-10, +25, -40, +5)))
    assert [ledger.proofs[key].prior for key in (1, 2, 3, 4)] == [None, 1, 2, 3]
    assert [ledger.proofs[key].verdict for key in (1, 2, 3, 4)] == ["none", "only", "only", "only"]
    assert ledger.proofs[1].reason == "first" and ledger.proofs[1].move is None
    assert (ledger.gaps, ledger.series) == ((), ((0,),))
    span = day(ledger)
    assert (span.state, span.opening, span.closing, span.lowest, span.keys) == ("closed", 90, 115, 90, (2,))


def test_a_missing_row_is_a_gap_of_its_amount():
    ledger = rebuild(without(chain(-10, +25, -40, +5), 2))
    assert [(gap.difference, gap.kind) for gap in ledger.gaps] == [(25, "missing")]
    assert (ledger.proofs[3].verdict, ledger.proofs[3].reason, ledger.proofs[3].move) == ("none", "gap", None)
    assert ledger.proofs[4].prior == 3
    assert (day(ledger).state, day(ledger).reasons) == ("open", ("gap",))


def test_missing_rows_that_cancel_out_leave_no_trace_and_the_module_does_not_claim_otherwise():
    whole = chain(-10, +50, -50, +5)
    ledger = rebuild(without(whole, 2, 3))
    assert ledger.proofs[4].prior == 1 and day(ledger).state == "closed"      # what the balances show
    assert "never" in ledgers.__doc__ and "cancel out" in ledgers.__doc__     # and what they do not
    assert rebuild(without(whole, 2)).gaps and rebuild(without(whole, 3)).gaps


def test_an_interval_needs_a_joined_row_on_each_side():
    rows = chain(-10, +25, -40)
    assert day(rebuild(without(rows, 1))).reasons == ("no_row_before",)
    assert day(rebuild(without(rows, 3))).reasons == ("no_row_after",)
    ledger = rebuild(rows)
    assert ledger.span(DAY, DAY + 150 * SECOND).reasons == ("no_row_before",)
    # The times alone would do; the row after the interval does not join it.
    off = rows[:2] + [at(180, -40, 76, 3)]
    assert (day(rebuild(off)).state, day(rebuild(off)).reasons) == ("open", ("gap",))


def test_equal_amounts_back_and_forth_do_not_join_across_a_missing_row():
    rows = chain(-10, +10, -10, +10, -10, +10)
    for missing in (3, 4):
        ledger = rebuild(without(rows, missing))
        after = ledger.proofs[missing + 1]
        assert after.verdict != "only" and after.prior is None and after.move is None
        assert ledger.gaps and ledger.span(DAY + 150 * SECOND, DAY + 270 * SECOND).state != "closed"


def test_an_open_direction_is_read_from_the_balances_only():
    ledger = rebuild([at(0, -10, 90, "a"), at(60, (30, -30), 120, "b"), at(120, (20, -20), 100, "c")])
    assert (ledger.proofs["b"].move, ledger.proofs["c"].move) == (30, -20)
    assert rebuild([at(0, (30, -30), 120, "b"), at(60, -20, 100, "c")]).proofs["b"].move is None      # nothing before it


def test_a_direction_written_the_wrong_way_round_is_reported_and_not_corrected():
    ledger = rebuild([at(0, -10, 90, "a"), at(60, -30, 120, "b"), at(120, -20, 100, "c")])
    assert [gap.kind for gap in ledger.gaps] == ["turned"]
    assert ledger.proofs["b"].move is None and ledger.proofs["c"].prior == "b"


# ---------------------------------------------------------------- what a balance is

def test_a_debt_falls_with_a_receipt():
    rows = [at(0, -10, 110, "a"), at(60, -30, 140, "b"), at(120, +140, 0, "c"), at(180, -5, 5, "d")]
    assert rebuild(rows, liability=True).proofs["c"].prior == "b"
    assert rebuild(rows).gaps
    counts = ledgers.closings(rows)
    assert counts["after", "liability"] == 3 and counts["after", "deposit"] == 0


def test_neither_reading_is_preferred_when_nothing_closes():
    counts = ledgers.closings([at(0, -10, 7, "a"), at(60, -30, 900, "b"), at(120, 5, 33, "c")])
    assert set(counts.values()) == {0}


def test_a_balance_written_before_the_row():
    rows = [Row(row.key, row.start, row.end, row.moves, None, row.balance - row.moves[0]) for row in chain(-10, +25, -40)]
    ledger = rebuild(rows)
    assert ledger.proofs[3].prior == 2 and day(ledger).state == "closed"
    written = [Row(row.key, row.start, row.end, row.moves, row.before) for row in rows]
    counts = ledgers.closings(written)
    assert counts["before", "deposit"] == 2 and counts["after", "deposit"] == 0


def test_both_balances_must_agree_with_the_amount():
    ledger = rebuild([Row("a", DAY, DAY, (10,), 110, 100), Row("b", DAY + SECOND, DAY + SECOND, (10,), 120, 105),
                      Row("c", DAY + 2 * SECOND, DAY + 2 * SECOND, (10, -10), 100, 110)])
    assert ledger.proofs["b"].reason == "balances_disagree"
    # b was there, between a and c, whatever it did to the balance; c's own two balances still say -10.
    assert (ledger.proofs["c"].reason, ledger.proofs["c"].prior, ledger.proofs["c"].move) == ("unread_row", None, -10)
    assert "unread_row" in ledger.span(DAY + SECOND, DAY + SECOND).reasons


def test_rows_without_a_balance_an_amount_or_a_time_are_never_read_as_nothing():
    rows = chain(-10, +25, -40)
    for odd, reason, said in ((Row("x", DAY + 100 * SECOND, DAY + 100 * SECOND, (5,)), "no_balance", "unread_row"),
                              (Row("x", DAY + 100 * SECOND, DAY + 100 * SECOND, (), 90), "no_amount", "unread_row"),
                              (Row("x", None, None, (5,), 90), "no_time", "undated_row")):
        ledger = rebuild([*rows, odd])
        assert (ledger.proofs["x"].verdict, ledger.proofs["x"].reason) == ("none", reason)
        assert (day(ledger).state, day(ledger).reasons) == ("undecided", (said,))


def test_a_balance_column_nobody_filled_in_proves_nothing():
    ledger = rebuild([at(60 * place, move, 0, place) for place, move in enumerate((-10, 25, 25, -40))])
    assert {proof.reason for proof in ledger.proofs.values()} == {"no_balance"}
    assert day(ledger).state == "undecided" and not ledger.gaps


def test_amounts_are_exact():
    rows = [Row("a", DAY, DAY, (Decimal("0.10"),), Decimal("0.30")), Row("b", DAY + SECOND, DAY + SECOND, (Decimal("0.2"),), Decimal("0.5"))]
    assert rebuild(rows).proofs["b"].prior == "a"
    with pytest.raises(TypeError):
        rebuild([Row("a", DAY, DAY, (0.1,), 1)])
    with pytest.raises(ValueError):
        rebuild([rows[0], rows[0]])


# ---------------------------------------------------------------- many rows of one moment

EIGHT = [(+1, 101), (+2, 103), (+3, 106), (+4, 110), (-5, 105), (-6, 99), (+7, 106), (+8, 114)]


def moment(steps, *, before=(-1, 100), after=None, seed=3):
    """``steps`` at one second between a row before and, one unit further on, a row after."""
    end = before[1] + sum(move for move, _ in steps)
    rows = [at(100, move, balance, place) for place, (move, balance) in enumerate(steps)]
    return shuffled([at(60, *before, "before"), *rows, at(120, *(after or (+1, end + 1)), "after")], seed)


def inside(ledger):
    return ledger.span(DAY + 100 * SECOND, DAY + 100 * SECOND)


def test_eight_rows_of_one_second_in_any_printed_order():
    for seed in range(5):
        span = inside(rebuild(moment(EIGHT, seed=seed)))
        assert (span.state, span.opening, span.closing, span.lowest) == ("closed", 100, 114, 99)
    assert inside(rebuild(moment([step for step in EIGHT if step != (-6, 99)]))).state != "closed"


def test_a_balance_passed_twice_leaves_two_rows_that_may_each_have_been_first():
    # 100 -> 103 -> 153 -> 103 -> 106: nothing returns to 103 after 106, so the way out and back came first.
    steps = [(+3, 103), (+50, 153), (-50, 103), (+3, 106)]
    ledger = rebuild(moment(steps))
    assert inside(ledger).state == "closed"
    assert [ledger.order(1, other) for other in (0, 2, 3)] == ["after", "before", "before"]
    assert ledger.proofs[3].prior == 2
    # Two ways out and back from 103: either may have been first, and the row after them follows either.
    ledger = rebuild(moment([(+3, 103), (+50, 153), (-50, 103), (+20, 123), (-20, 103), (+3, 106)]))
    assert inside(ledger).state == "closed"
    assert (ledger.order(1, 3), ledger.order(1, 2), ledger.order(1, 5)) == ("either", "before", "before")
    last = ledger.proofs[5]
    assert (last.verdict, last.prior, last.move, last.before) == ("several", None, 3, 103)


def test_a_loop_beside_the_chain_is_not_part_of_it():
    steps = [(+1, 101), (+2, 103), (+3, 106), (+5, 505), (-5, 500)]
    ledger = rebuild(moment(steps))
    assert inside(ledger).state != "closed"
    assert {ledger.proofs[place].verdict for place in range(5)} == {"several"}


def test_rows_that_are_a_loop_and_nothing_else_have_no_first():
    ledger = rebuild([at(0, +10, 110, "in"), at(0, -10, 100, "out")])
    assert ledger.order("in", "out") == "either"
    assert {proof.verdict for proof in ledger.proofs.values()} == {"several"}


def test_a_row_that_moved_nothing_changes_no_order():
    steps = [(+1, 101), (+2, 103), (0, 103)]
    ledger = rebuild(moment(steps))
    assert inside(ledger).state == "closed" and ledger.order(0, 1) == "before"
    assert inside(rebuild(moment([(+1, 101), (+2, 103), (0, 500)]))).state != "closed"


def test_a_gap_beside_a_loop_may_as_well_lie_inside_it():
    """In and out again at one second, then a gap: whether the loop ran from 100 or from 110 is not known."""
    ledger = rebuild([at(60, -1, 100, "before"), at(100, +10, 110, "in"), at(100, -10, 100, "out"), at(120, +1, 111, "after")])
    assert {ledger.proofs[key].verdict for key in ("in", "out", "after")} == {"several"}
    assert ledger.order("in", "out") == "either" and {"gap_nearby", "gap"} <= set(inside(ledger).reasons)


def test_the_lowest_balance_after_a_row_counts_every_row_that_may_have_followed():
    ledger = rebuild(moment([(+50, 150), (-30, 120), (-60, 60), (+100, 160)]))
    since = ledger.since(0, DAY + 100 * SECOND)
    assert (since.state, since.opening, since.lowest) == ("closed", 150, 60)
    assert ledger.since(3, DAY + 100 * SECOND).lowest == 160
    # Two loops from 100: the lower one may have come after the higher one.
    ledger = rebuild(moment([(+50, 150), (-50, 100), (-60, 40), (+60, 100)]))
    assert ledger.since(1, DAY + 100 * SECOND).lowest == 40
    assert ledger.since("after", DAY + 200 * SECOND).reasons == ("no_row_after",)


def test_a_date_among_seconds_stands_wherever_the_balances_put_it():
    rows = chain(*range(1, 8))
    dated = at(0, +9, 0, "dated", until=86399)
    for place in range(1, 7):
        opening = rows[place - 1].balance
        moved = [*rows[:place], Row("dated", dated.start, dated.end, dated.moves, opening + 9),
                 *(Row(row.key, row.start, row.end, row.moves, row.balance + 9) for row in rows[place:])]
        ledger = rebuild(shuffled(moved))
        assert (ledger.proofs["dated"].prior, ledger.proofs[place + 1].prior) == (place, "dated")
        assert ledger.order(1, 7) == "before" and ledger.gaps == ()
    # The seconds stay in their own order: read backwards the balances would close, the times do not allow it.
    backwards = [at(60, +1, 103, "c"), at(120, +1, 102, "b"), at(180, +1, 101, "a"), at(0, +1, 104, "dated", until=86399)]
    assert not any(proof.verdict == "only" for proof in rebuild(backwards).proofs.values())


def test_too_many_ways_to_read_a_moment_is_undecided_not_open():
    rows = [at(100, (10, -10), 100 + 10 * (place % 2), place) for place in range(12)]
    ledger = rebuild([at(60, -1, 100, "before"), *rows, at(120, 1, 101, "after")])
    assert inside(ledger).state == "undecided"


# ---------------------------------------------------------------- the same row printed again

def test_a_row_printed_twice_is_named_and_left_to_whoever_knows_the_files():
    rows = chain(-10, +25, -40)
    ledger = rebuild([*rows, Row("again", rows[1].start, rows[1].end, rows[1].moves, rows[1].balance)])
    again = ledger.proofs["again"]
    assert (again.verdict, again.reason, again.same_as, again.move) == ("several", "repeat", 2, 25)
    assert ledger.gaps == () and (day(ledger).state, day(ledger).reasons) == ("undecided", ("repeat_or_real",))
    # Which print the next row follows is as open, its own movement is not.
    assert (ledger.proofs[3].verdict, ledger.proofs[3].prior, ledger.proofs[3].move) == ("several", None, -40)
    # The whole ledger twice over.
    ledger = rebuild([Row((row.key, copy), row.start, row.end, row.moves, row.balance) for row in rows for copy in (0, 1)])
    assert sum(proof.same_as is not None for proof in ledger.proofs.values()) == 2
    assert not any(proof.verdict == "only" for proof in ledger.proofs.values()) and day(ledger).state == "undecided"
    folded = rebuild([Row((row.key, copy), row.start, row.end, row.moves, row.balance) for row in rows for copy in (0, 1)],
                     folds={(row.key, 1): (row.key, 0) for row in rows})
    assert day(folded).state == "closed" and folded.proofs[3, 0].prior == (2, 0)


def test_two_equal_payments_in_one_second_with_the_refund_missing_are_not_called_one():
    ledger = rebuild([at(0, -1, 100, "before"), at(60, -10, 90, "first"), at(60, -10, 90, "second"), at(120, -5, 85, "after")])
    assert {ledger.proofs[key].verdict for key in ("first", "second", "after")} == {"several"}
    assert ledger.span(DAY + 50 * SECOND, DAY + 70 * SECOND).state == "undecided"


def test_a_round_that_comes_again_within_half_a_day_may_be_a_second_export():
    """100 -> 90 -> 100 and all of it two seconds later: no gap shows it, and nothing says whose clock is right."""
    rows = [at(0, -1, 100, "before"), at(60, -10, 90, 1), at(61, +10, 100, 2), at(62, -10, 90, 3), at(63, +10, 100, 4), at(90, -5, 95, "after")]
    ledger = rebuild(rows)
    assert ledger.gaps == () and [ledger.proofs[key].verdict for key in (1, 2, 3, 4)] == ["several"] * 4
    assert ledger.span(DAY + 50 * SECOND, DAY + 80 * SECOND).state == "undecided"
    assert ledger.proofs["after"].verdict == "several"
    assert [ledger.proofs[key].move for key in (1, 2, 3, 4)] == [-10, +10, -10, +10]
    # Thirteen hours later: two rounds.
    rows[3:] = [at(46860, -10, 90, 3), at(46861, +10, 100, 4), at(46900, -5, 95, "after")]
    ledger = rebuild(rows)
    assert ledger.proofs["after"].prior == 4 and ledger.span(DAY + 50 * SECOND, DAY + 46880 * SECOND).state == "closed"


@pytest.mark.parametrize("copies", [
    [at(67, -10, 80, "p2"), at(67, +10, 90, "q2")],                                  # both in one second
    [at(75, -10, 80, "p2"), at(81, +10, 90, "q2")],                                  # clocks that drift
    [at(60, -10, 80, "p2", until=119), at(60, +10, 90, "q2", until=119)],            # only the minute written
    [at(75, -10, 80, "p2")],                                                         # the copy leaves its gap behind it
])
def test_no_shape_of_a_second_print_closes_the_interval_or_carries_the_next_row(copies):
    rows = [at(0, -10, 90, "a"), at(65, -10, 80, "p"), at(70, +10, 90, "q"), *copies, at(300, -5, 85, "z")]
    ledger = rebuild(rows)
    assert {ledger.proofs[row.key].verdict for row in (*copies, rows[-1])} == {"several"}
    assert ledger.span(DAY + 60 * SECOND, DAY + 120 * SECOND).state == "undecided"


@pytest.mark.parametrize("apart", [5, 700, 4 * 3600])
def test_a_round_printed_again_with_only_its_date_does_not_close_the_day(apart):
    rows = [at(-90000, -1, 100, "before"), at(36000, -10, 90, "p"), at(36000 + apart, +10, 100, "q"),
            at(0, -10, 90, "p2", until=86399), at(0, +10, 100, "q2", until=86399), at(100000, -7, 93, "after")]
    ledger = rebuild(rows)
    assert ledger.span(DAY + 100 * SECOND, DAY + 86000 * SECOND).state == "undecided"
    assert ledger.proofs["after"].verdict == "several"


@pytest.mark.parametrize("quiet", [80000, 90000])
def test_a_copy_is_as_doubtful_however_long_the_account_rests_after_it(quiet):
    """The last rows of an export printed again two seconds on, and nothing for most of a day or longer."""
    ledger = rebuild([at(0, -1, 100, "before"), at(1000, -10, 90, "p"), at(1005, +10, 100, "q"), at(1007, -10, 90, "copy"),
                      at(1007 + quiet, -7, 93, "after")])
    assert ledger.proofs["copy"].verdict == "several"
    ledger = rebuild([at(0, -1, 100, "before"), at(1000, -10, 90, 1), at(1001, +20, 110, 2), at(1002, -10, 100, 3),
                      at(1002, -10, 90, "copy 1"), at(1003, +20, 110, "copy 2"), at(1003 + quiet, -7, 93, "after")])
    assert ledger.span(DAY + 1000 * SECOND, DAY + 1002 * SECOND).state == "undecided"
    assert ledger.proofs["copy 1"].verdict == ledger.proofs["copy 2"].verdict == "several"


def test_the_first_and_the_last_year_there_are_can_be_read():
    early, late = datetime(1, 1, 1), datetime(9999, 12, 31, 23, 59, 59)
    ledger = rebuild([Row("a", early, early, (-10,), 90), Row("b", DAY, DAY, (-10,), 80), Row("a2", early, early, (-10,), 90),
                      Row("c", late, late, (-10,), 70), Row("c2", late, late, (-10,), 70)])
    assert ledger.proofs["b"].move == -10 and ledger.proofs["c2"].same_as == "c"


def test_a_second_print_beside_the_interval_leaves_the_interval_undecided():
    """The way back was lost a minute after, or before, the second with two equal rows."""
    rows = [at(0, -1, 100, "before"), at(1, -10, 90, 1), at(1, +10, 100, 2), at(1, -10, 90, 3), at(600, -7, 93, "after")]
    ledger = rebuild(rows)
    assert ledger.span(DAY + 71 * SECOND, DAY + 71 * SECOND).state == "undecided"
    assert ledger.proofs["after"].verdict == "several"
    rows = [at(0, -1, 100, "before"), at(140, +10, 100, 1), at(140, -10, 90, 2), at(140, +10, 100, 3), at(740, -7, 93, "after")]
    ledger = rebuild(rows)
    assert ledger.span(DAY + 70 * SECOND, DAY + 70 * SECOND).state == "undecided"
    assert ledger.since("before", DAY + 70 * SECOND).state == "undecided" and ledger.proofs[2].verdict == "several"


def test_the_print_that_was_left_out_may_be_the_one_that_stands():
    rows = [at(1, -20, 80, 0), at(1, +10, 90, 1), at(1, -10, 80, 2), at(1, +10, 90, 3), at(2, +10, 90, "copy"), at(2, +20, 110, 4)]
    assert rebuild(rows).proofs[4].verdict == "several"


def test_two_equal_rows_with_the_way_back_between_them_may_be_two():
    steps = [(+10, 110), (-10, 100), (+10, 110), (-10, 100)]
    ledger = rebuild(moment(steps))
    assert not any(ledger.proofs[place].same_as for place in range(4))
    assert {ledger.proofs[place].reason for place in range(4)} == {"repeat_or_real"}
    assert inside(ledger).state == "undecided" and "repeat_or_real" in inside(ledger).reasons
    # An odd one out: 100 -> 110 -> 100 -> 110 needs both.
    ledger = rebuild(moment(steps[:3]))
    assert inside(ledger).state == "closed" and not any(proof.same_as is not None for proof in ledger.proofs.values())


@pytest.mark.parametrize("later", [1, 45, 200])
def test_a_second_export_under_other_seconds_is_never_the_only_prior(later):
    """Two exports of one ledger whose copies nobody folded, the second one's clock ``later`` seconds on."""
    rows = chain(-10, +25, -40, +5, +60)
    copies = [Row(("copy", row.key), row.start + later * SECOND, row.end + later * SECOND, row.moves, row.balance) for row in rows[1:3]]
    ledger = rebuild([*rows, *copies])
    assert {ledger.proofs[key].verdict for key in (("copy", 2), ("copy", 3))} == {"several"}
    assert not any(proof.verdict == "only" and isinstance(proof.prior, tuple) for proof in ledger.proofs.values())
    assert "repeat" in {gap.kind for gap in ledger.gaps}
    assert ledger.span(DAY + 100 * SECOND, DAY + 400 * SECOND).state != "closed"


def test_a_direction_left_open_is_not_read_from_a_balance_beside_a_doubtful_print():
    """80 -> 90, but the row before it is a print of an earlier one and says 100: the direction is not known."""
    rows = [at(60, -10, 100, 2), at(7060, -20, 80, 3), at(9060, -10, 100, "copy"), at(14060, (10, -10), 90, 4)]
    proof = rebuild(rows).proofs[4]
    assert proof.verdict == "several" and proof.move is None
    rows[3] = at(14060, +10, 90, 4)
    assert rebuild(rows).proofs[4].verdict != "only"
    # Without a gap: left out, the copy leaves 150, and the open row after it goes the other way.
    rows = [at(100, +10, 110, 0), at(140, +20, 130, 1), at(141, +20, 150, 2), at(142, (20, -20), 170, 3), at(7141, (20, -20), 150, 4),
            at(9141, (20, -20), 170, "copy"), at(14141, (10, -10), 160, 5)]
    ledger = rebuild(rows)
    assert ledger.proofs["copy"].verdict == ledger.proofs[5].verdict == "several" and ledger.proofs[5].move is None


@pytest.mark.parametrize("quiet", [5000, 90000, 200000])
def test_a_direction_left_open_long_after_a_doubtful_print_is_not_read_from_it(quiet):
    rows = [at(0, +20, 130, 1), at(40, +20, 150, 2), at(7100, +20, 170, 4), at(7200, -20, 150, 5), at(9100, +20, 170, "copy"),
            at(9100 + quiet, (10, -10), 160, 6), at(9200 + quiet, +5, 165, 7)]
    ledger = rebuild(rows)
    assert ledger.proofs[6].move is None and ledger.proofs["copy"].verdict == "several"
    assert ledger.since(5, DAY + (9100 + quiet) * SECOND).state == "undecided"


@pytest.mark.parametrize("quiet", [5000, 200000])
def test_a_second_print_in_the_same_second_without_its_direction_is_found(quiet):
    rows = [at(0, +20, 40, "before"), at(quiet, -20, 20, 2), at(quiet, -20, 0, 3), at(quiet, (20, -20), 20, "copy 2"),
            at(quiet, (20, -20), 0, "copy 3"), at(quiet + 50000, +10, 10, "after")]
    ledger, when = rebuild(rows), DAY + quiet * SECOND
    assert ledger.span(when, when).state == ledger.since("before", when).state == "undecided"
    assert ledger.proofs["copy 2"].move is None and ledger.proofs[2].verdict == "several"


def test_a_copy_that_closes_when_the_last_round_begins_elsewhere_is_doubtful():
    rows = [at(700, -10, 90, 0), at(701, -10, 80, 1), at(702, +10, 90, 2), at(704, -10, 80, "copy"), at(90702, -10, 80, 3), at(90702, +10, 90, 4)]
    assert rebuild(rows).proofs["copy"].verdict == "several"


def test_a_wide_time_is_near_a_gap_by_its_end_too():
    rows = [at(0, -10, 110, 1, until=86399), at(3660, +20, 120, 0), at(40000, -10, 110, "copy", until=126399),
            at(86400, +10, 120, 2, until=172799)]
    assert rebuild(rows).proofs[1].verdict == "several"


def test_a_direction_read_from_a_doubtful_row_behind_it_is_open():
    """Only the balance before it is written: what follows decides, and what follows may be a print of a later row."""
    rows = [at(0, +10, 20, 0), Row(1, DAY + 100 * SECOND, DAY + 100 * SECOND, (10, -10), None, 20), at(200, +10, 40, "copy"),
            at(245, +20, 30, 2), at(246, +10, 40, 3), at(300, +5, 45, 4)]
    assert rebuild(rows).proofs[1].move is None
    assert rebuild([row for row in rows if row.key != "copy"]).proofs[1].move == -10


def test_a_date_reaches_to_the_end_of_its_day_whatever_was_printed_since():
    rows = [at(0, +20, 30, "p0", until=86399), at(0, -20, 10, "p1", until=86399), at(7060, +20, 30, 0), at(7061, -20, 10, 1),
            at(97020, +20, 30, 2), at(104061, -20, 10, 3)]
    ledger = rebuild(rows)
    assert ledger.proofs[3].verdict == "several" and ledger.since(2, DAY + 97020 * SECOND).state == "undecided"


def test_a_print_that_found_no_place_may_still_be_the_one_that_stands():
    rows = [at(100, +20, -10, 0), at(140, -20, -30, 1), at(180, -10, -40, 2), at(86400, +20, -10, "copy", until=172799),
            at(90180, +10, -30, 3), at(90220, +20, -10, 4)]
    ledger = rebuild(rows)
    assert ledger.proofs["copy"].reason == "unplaced" and ledger.proofs[1].verdict == "several"


def test_a_second_export_that_writes_only_minutes_or_dates_is_never_the_only_prior():
    rows = [Row(row.key, row.start + 5 * SECOND, row.end + 5 * SECOND, row.moves, row.balance) for row in chain(-10, +25, -40, +5)]
    for width in (timedelta(seconds=59), WHOLE_DAY):
        start = rows[1].start - 5 * SECOND if width < WHOLE_DAY else DAY
        ledger = rebuild([*rows, Row("copy", start, start + width, rows[1].moves, rows[1].balance)])
        assert {ledger.proofs[key].verdict for key in (2, 3, "copy")} == {"several"}
        assert day(ledger).state == "undecided"


def test_copies_decided_elsewhere_are_left_out_and_undecided_ones_leave_the_interval_undecided():
    rows = chain(-10, +25, -40)
    copy = Row("copy", rows[1].start + SECOND, rows[1].end + SECOND, rows[1].moves, rows[1].balance)
    ledger = rebuild([*rows, copy], folds={"copy": 2})
    assert (ledger.proofs["copy"].reason, ledger.proofs["copy"].same_as, ledger.proofs[3].prior) == ("copy", 2, 2)
    assert day(ledger).state == "closed"
    with pytest.raises(ValueError):
        rebuild(rows, folds={2: "nowhere"})
    with pytest.raises(ValueError):
        rebuild(rows, folds={2: 3, 3: 2})
    with pytest.raises(ValueError):
        rebuild([Row("x", DAY + SECOND, DAY, (1,), 1)])
    ledger = rebuild(rows, unsettled={2})
    assert day(ledger).reasons == ("unsettled_copy",)
    assert ledger.proofs[2].reason == "unsettled_copy" and ledger.proofs[3].verdict == "several"


# ---------------------------------------------------------------- several balances under one key

def two_series():
    """A current account and a deposit of the same number: 100 -> 90 -> 115 beside 700 -> 705 -> 685."""
    return [at(60, -10, 90, "a1"), at(70, +5, 705, "b1"), at(120, +25, 115, "a2"), at(130, -20, 685, "b2"),
            at(180, -40, 75, "a3")]


def test_series_known_to_share_a_key_are_told_apart_by_balance():
    ledger = rebuild(two_series(), shared=True)
    assert {key: proof.prior for key, proof in ledger.proofs.items()} == {
        "a1": None, "a2": "a1", "a3": "a2", "b1": None, "b2": "b1"}
    assert ledger.gaps == () and len(ledger.series) == 2
    assert (day(ledger).state, day(ledger).reasons) == ("undecided", ("shared",))


def test_series_not_known_to_share_a_key_are_a_reading_and_no_proof():
    ledger = rebuild(two_series())
    assert not any(proof.verdict == "only" for proof in ledger.proofs.values())
    assert {gap.kind for gap in ledger.gaps} == {"series"} and len(ledger.series) == 2


def test_two_series_at_one_balance_are_not_told_apart():
    rows = [at(0, +50, 100, "a1"), at(10, +100, 100, "b1"), at(60, -30, 70, "x")]
    proof = rebuild(rows, shared=True).proofs["x"]
    assert (proof.verdict, proof.prior) == ("several", None)
    assert rebuild(rows).proofs["x"].verdict == "only"       # one series, with a gap before b1


def test_one_series_ending_at_nothing_does_not_start_the_next():
    rows = [at(0, -500, 0, "closed"), at(60, +300, 300, "opened")]
    assert rebuild(rows, shared=True).proofs["opened"].verdict == "several"


def test_rows_booked_in_another_order_than_their_times_are_a_lead_not_an_answer():
    rows = chain(-10, +25, -40, +5)
    rows[1], rows[2] = (Row(one.key, other.start, other.end, one.moves, one.balance) for one, other in ((rows[1], rows[2]), (rows[2], rows[1])))
    ledger = rebuild(rows)
    assert {gap.kind for gap in ledger.gaps} == {"clock"} and len(ledger.series) == 1
    assert day(ledger).state != "closed"


def test_shared_answers_are_leads_and_keep_every_protection():
    rows = [at(0, -10, 90, "a"), at(60, +25, 115, "b"), at(120, +5, 120, "c")]
    ledger = rebuild(rows, shared=True)
    assert {(ledger.proofs[key].verdict, ledger.proofs[key].reason) for key in "bc"} == {("several", "one_continuation")}
    ledger = rebuild(rows, shared=True, unsettled={"b"})
    assert ledger.proofs["b"].prior is ledger.proofs["c"].prior is None
    rows[1] = at(60, (25, -25), 115, "b")
    assert rebuild(rows, shared=True).proofs["b"].move is None


# ---------------------------------------------------------------- rows given but not read, ends nothing holds

@pytest.mark.parametrize("unread", [
    Row("x", DAY + 60 * SECOND, DAY + 60 * SECOND, (20,)), Row("x", DAY + 60 * SECOND, DAY + 60 * SECOND, (), 90),
    Row("x", DAY + 60 * SECOND, DAY + 60 * SECOND, (10,), 200, 50), Row("x", None, None, (20,))])
def test_a_row_that_cannot_be_read_still_stood_between_two_others(unread):
    """90 -> 110 -> 100 with the balance of the first missing: the open row went out, not in."""
    rows = [at(0, -10, 90, "a"), unread, at(120, (10, -10), 100, "b"), at(180, +5, 105, "c")]
    ledger = rebuild(rows)
    assert (ledger.proofs["b"].verdict, ledger.proofs["b"].move) == ("several", None)
    assert ledger.span(DAY + 100 * SECOND, DAY + 130 * SECOND).state == "undecided"


def test_a_round_at_either_end_of_the_ledger_may_begin_elsewhere():
    ledger = rebuild([at(40, -10, 90, "out"), at(40, +10, 100, "in"), at(150, -20, 70, "after")])
    assert ledger.span(DAY + 80 * SECOND, DAY + 80 * SECOND).reasons == ("loose_edge",)
    assert ledger.since("out", DAY + 80 * SECOND).state == "undecided"
    ledger = rebuild([at(1, -10, 90, "before"), at(71, +10, 90, "in"), at(71, -10, 80, "out")])
    assert ledger.span(DAY + 30 * SECOND, DAY + 30 * SECOND).reasons == ("loose_edge",)
    # And so may the round beside it, where it passes the same balances.
    ledger = rebuild([at(0, -20, 80, 0), at(6, -10, 80, 2), at(6, +20, 100, 3), at(6, -10, 90, 4), at(11, -10, 80, 5), at(11, +10, 90, 6)])
    assert ledger.span(DAY + SECOND, DAY + SECOND).state == "undecided"


def test_a_row_that_finds_no_place_leaves_its_neighbours_open():
    rows = [Row(3, DAY, DAY, (10, -10), None, 20), at(0, -10, 0, 4, until=59), at(60, +10, 40, 0, until=119),
            at(62, +10, 60, 2), at(92, +20, 80, 1)]
    ledger = rebuild(rows)
    assert ledger.proofs[4].verdict == "several" and ledger.order(3, 4) == "either"


def test_the_order_within_a_second_is_open_wherever_the_rows_are():
    ledger = rebuild([at(1, +10, 110, "a"), Row("x", DAY + SECOND, DAY + SECOND, (-20,)), at(1, +10, 100, "b")])
    assert ledger.order("a", "b") == "either"
    ledger = rebuild([at(0, +10, 120, "copy", until=59), at(1, +10, 120, "p"), at(1, -20, 100, "q"), at(1, +10, 110, "o")])
    assert ledger.order("o", "q") == "either"
    with pytest.raises(ValueError):
        ledger.span(DAY + SECOND, DAY)


def test_an_unread_row_leaves_the_moments_on_both_its_sides_open():
    unread = Row("x", DAY + 40 * SECOND, DAY + 40 * SECOND, (-20,))
    ledger = rebuild([at(0, -10, 90, 0), at(0, -20, 70, 1), at(0, (10, -10), 80, 2), at(0, +10, 90, 3), unread, at(80, -20, 50, 5)])
    assert not any(proof.verdict == "only" for proof in ledger.proofs.values()) and ledger.proofs[2].move is None
    unread = Row("x", DAY + 70 * SECOND, DAY + 70 * SECOND, (20,))
    ledger = rebuild([at(0, -1, 100, "before"), unread, at(120, (20, -20), 100, 2), at(120, (10, -10), 90, 4),
                      at(120, (20, -20), 80, 3), at(740, -7, 83, "after")])
    assert ledger.since(2, DAY + 120 * SECOND).state == "undecided"


def test_a_row_without_a_time_leaves_no_answer_the_only_one():
    rows = [at(1, +20, 120, 0), Row("x", None, None, (10,), 130), Row("y", None, None, (-10,), 120), at(41, +10, 130, 3)]
    ledger = rebuild(rows)
    assert (ledger.proofs[3].verdict, ledger.proofs[3].reason, ledger.proofs[3].move) == ("several", "unread_row", 10)


def test_a_doubtful_print_holds_nothing():
    """120 -> 140 (-> 160 lost) and, at second 41, 160 -> 140 -> 160 with its last row printed again."""
    rows = [at(0, +20, 120, 0), at(1, +20, 140, 1), at(41, -20, 140, 3), at(41, +20, 160, 4), at(102, +20, 160, "copy")]
    ledger = rebuild(rows)
    assert ledger.span(DAY + SECOND, DAY + SECOND).state == ledger.since(0, DAY + SECOND).state == "undecided"
    # A print that may as well be left out beside a gap: the gap is then where the lost row was.
    rows = [at(0, -1, 100, 0), at(70, +10, 110, 1), at(70, -10, 100, 2), at(72, +10, 110, "copy"), at(670, -7, 113, 4)]
    assert rebuild(rows).span(DAY + 70 * SECOND, DAY + 70 * SECOND).state == "undecided"


def test_an_account_that_is_emptied_every_day_keeps_its_answers():
    rows = [at(100, -1, 100, "before")]
    for turn in range(30):
        rows += [at(1000 + turn * 86000, +5000, 5100, (turn, "in")), at(1060 + turn * 86000, -5000, 100, (turn, "out"))]
    ledger = rebuild(rows)
    # Only at the ends of the ledger, where nothing holds them, may a day's round be the last one printed again.
    assert all(ledger.proofs[turn, way].verdict == "only" for turn in range(3, 27) for way in ("in", "out"))
    assert ledger.span(DAY + 5 * WHOLE_DAY, DAY + 20 * WHOLE_DAY).state == "closed"


# ---------------------------------------------------------------- against trying every arrangement

def arrangements(rows):
    """Every arrangement with the fewest gaps: [((key, before, after, move), ...)]. Rows alike may be prints of
    one; the first of them is always there."""
    alike = defaultdict(list)
    for row in rows:
        alike[row.start, row.end, tuple((row.balance - move, row.balance, move) for move in row.moves)].append(row)
    ways = [[[(row, *step) for row, step in zip(group, taken)]
             for count in range(1, len(group) + 1) for taken in product(steps, repeat=count)] for (_, _, steps), group in alike.items()]
    best, found = None, []
    for way in product(*ways):
        for order in permutations([item for group in way for item in group]):
            latest = DAY
            for row, *_ in order:
                latest = max(latest, row.start)
                if latest > row.end:
                    break
            else:
                gaps = sum(one[2] != two[1] for one, two in zip(order, order[1:]))
                if best is None or gaps < best:
                    best, found = gaps, []
                if gaps == best:
                    found.append([(row.key, *step) for row, *step in order])
    return found


def ledger_of(rng):
    rows, balance, hour = [], rng.randint(0, 3) * 10, 0
    for _ in range(rng.randint(2, 5)):
        hour += rng.choice((0, 0, 1))
        move = rng.choice((10, -10, 20, -20))
        balance += move
        start = end = DAY + timedelta(hours=hour)
        if rng.random() < .15:
            start, end = DAY, DAY + timedelta(hours=rng.choice((1, 2, 23)))
        if rng.random() < .8:
            rows += [(start, end, (move,) if rng.random() < .85 else (abs(move), -abs(move)), balance)] * (1 + (rng.random() < .15))
        balance += 10 * (rng.random() < .05)
    return [Row(key, *row) for key, row in enumerate(shuffled(rows[:5], rng.random()))]


def test_only_means_so_in_every_arrangement_with_the_fewest_gaps():
    answered = defaultdict(int)
    for seed in range(4000):
        rows = ledger_of(random.Random(seed))
        ledger, best = rebuild(rows), arrangements(rows)
        if ledger._blank:
            continue
        places = [{item[0]: place for place, item in enumerate(order)} for order in best]
        for key, proof in ledger.proofs.items():
            priors, moves = set(), set()
            for order, place in zip(best, places):
                if key in place:
                    here = place[key]
                    joined = here > 0 and order[here - 1][2] == order[here][1]
                    priors.add(order[here - 1][0] if joined else None)
                    moves.add(order[here][3] if joined else None)
            if proof.same_as is not None:
                assert not priors, (seed, key)
            elif proof.verdict == "only":
                assert (priors, moves) == ({proof.prior}, {proof.move}), (seed, key)
            elif proof.verdict == "none":
                assert priors <= {None}, (seed, key)     # empty: the row alike stands in its place
            elif proof.move is not None:
                assert moves == {proof.move}, (seed, key)
            answered[proof.verdict] += 1
        for one, other in permutations(ledger.proofs, 2):
            answer = ledger.order(one, other)
            if answer in ("before", "after"):
                assert all((place[one] < place[other]) == (answer == "before")
                           for place in places if one in place and other in place), (seed, one, other)
        for first, last in ((0, 0), (1, 1), (0, 1), (1, 2)):
            start, end = DAY + timedelta(hours=first), DAY + timedelta(hours=last)
            span = ledger.span(start, end)
            if span.state != "closed":
                continue
            answered["closed"] += 1
            within = {row.key for row in rows if row.end >= start and row.start <= end}
            for order in best:
                held = [place for place, item in enumerate(order) if item[0] in within]
                if held:
                    edge = order[min(held) - 1:max(held) + 2]
                    assert min(held) > 0 and max(held) + 1 < len(order), seed
                    assert all(one[2] == two[1] for one, two in zip(edge, edge[1:])), seed
                    assert span.lowest == min(item[2] for item in edge[:-1]), seed
    assert min(answered[name] for name in ("only", "several", "none", "closed")) > 20     # so few closed: ends of so small ledgers hold little


def test_the_only_pairs_of_a_balance_are_those_of_every_largest_matching():
    rng = random.Random(5)
    for _ in range(4000):
        events = [(place, rng.choice(("arrives", "departs"))) for place in range(rng.randint(1, 7))]
        arrivals = [place for place, kind in events if kind == "arrives"]
        departures = [place for place, kind in events if kind == "departs"]
        best, found = 0, [frozenset()]
        for choice in product([None, *arrivals], repeat=len(departures)):
            taken = [one for one in choice if one is not None]
            if len(set(taken)) == len(taken) and all(one is None or one < other for one, other in zip(choice, departures)):
                pairs = frozenset((one, other) for one, other in zip(choice, departures) if one is not None)
                if len(pairs) > best:
                    best, found = len(pairs), []
                if len(pairs) == best:
                    found.append(pairs)
        assert set(ledgers._alternating(events)) == frozenset.intersection(*found), events


def test_a_long_ledger_is_read_once_and_quickly():
    rng, rows, balance = random.Random(2), [], 10 ** 9
    for place in range(20000):
        move = rng.choice((1, -1)) * rng.randint(1, 10 ** 6)
        balance += move
        rows.append(at(place // 3, move, balance, place))
    ledger = rebuild(shuffled(rows))
    assert sum(proof.prior == key - 1 for key, proof in ledger.proofs.items() if key) > 19990
    assert ledger.span(DAY + 100 * SECOND, DAY + 6000 * SECOND).state == "closed"


@pytest.mark.parametrize("liability", [False, True])
def test_two_whole_exports_nobody_folded_are_read_as_quickly(liability):
    """Every row again two seconds later: a gap or two beside every row, and hundreds of them a day."""
    rng, rows, balance = random.Random(3), [], 10 ** 9
    for place in range(5000):
        move = rng.choice((1, -1)) * rng.randint(1, 10 ** 6)
        balance += move
        rows += [at(place * 144, move, balance, place), at(place * 144 + 2, move, balance, ("copy", place))]
    began = process_time()
    ledger = rebuild(rows, liability=liability)
    assert process_time() - began < 30
    assert not any(ledger.proofs["copy", place].verdict == "only" for place in range(5000))


# ---------------------------------------------------------------- directions given the wrong way round

def test_equal_amounts_of_a_debt_read_as_a_deposit_do_not_prove_one_another():
    """A card: five purchases of 10, two of them in one second. As a deposit only those two seem to join."""
    rows = [at(second, -10, 110 + 10 * place, place) for place, second in enumerate((0, 60, 120, 120, 180))]
    ledger = rebuild(rows)
    assert not any(proof.verdict == "only" for proof in ledger.proofs.values())
    assert ledger.span(DAY + 120 * SECOND, DAY + 120 * SECOND).state != "closed"
    assert sum(proof.move is not None for proof in rebuild(rows, liability=True).proofs.values()) == 4


# ---------------------------------------------------------------- what a lost row leaves behind

def test_one_lost_row_never_leaves_the_interval_closed_while_directions_are_known():
    for seed in range(3000):
        rng = random.Random(seed)
        rows, balance, second = [], 100, 0
        for key in range(rng.randint(4, 8)):
            second += rng.choice((0, 0, 1))
            move = rng.choice((10, -10, 20, -20))
            balance += move
            rows.append(at(60 + second, move, balance, key))
        if seed % 2:            # half of them with nothing before or after to hold the ends
            rows = [at(0, -1, 100, "before"), *rows, at(120, -5, balance - 5, "after")]
        lost = rng.randrange(1, len(rows) - 1)
        ledger, when = rebuild(shuffled(rows[:lost] + rows[lost + 1:], seed)), rows[lost].start
        times = sorted({row.start for row in rows})
        for start, end in product(times, times):
            assert not start <= when <= end or ledger.span(start, end).state != "closed", (seed, start, end)
        for row in rows[:lost]:
            assert ledger.since(row.key, when).state != "closed", (seed, row.key)


def test_a_lost_row_of_twice_the_amount_hides_behind_an_open_direction():
    """100 -> 120 -> 110 with the first lost reads as 100 -> 110: the price of not knowing the direction."""
    rows = [at(0, -1, 100, "before"), at(120, (10, -10), 110, "open"), at(180, -5, 105, "after")]
    assert day(rebuild(rows)).state == "closed"
    rows[1] = at(120, -10, 110, "known")
    assert day(rebuild(rows)).state == "open"
