"""Many records at one time chain by their balances exactly when some order of them does."""
import random
from datetime import datetime, timedelta
from itertools import permutations

import pytest

from app import balance_chain

NOW = datetime(2026, 5, 19, 10)


def at(hour, minute=0, second=0):
    return NOW.replace(hour=hour, minute=minute, second=second)


def reach(stamp, unit="s"):
    if unit == "d":
        return datetime.combine(stamp.date(), datetime.min.time()), datetime.combine(stamp.date(), datetime.max.time())
    if unit == "m":
        return stamp.replace(second=0), stamp.replace(second=59, microsecond=999_999)
    return stamp, stamp.replace(microsecond=999_999)


def asked(rows, *spans):
    """closed_by_time over one ledger of (time, signed amount, balance[, unit of its written time])."""
    spells = [reach(row[0], *row[3:]) for row in rows]
    order = sorted(range(len(rows)), key=lambda index: (spells[index][0], index))
    records = [{"id": index, "self_account": "A", "payer_account": "A" if rows[index][1] < 0 else "B",
                "payee_account": "B" if rows[index][1] < 0 else "A", "amount": str(abs(rows[index][1])),
                "balance": str(rows[index][2]), "trade_time": spells[index][0], "trade_time_utc": None} for index in order]
    index = {("A", "CNY"): ([row["trade_time"] for row in records], records)}, {}, set(), set(), lambda row: spells[row["id"]]
    return balance_chain.closed_by_time(1, [("A", "CNY", *span) for span in spans], index=index)


def closes(before, ties, after):
    rows = [(at(10, minute), *step) for minute, group in enumerate((before, ties, after)) for step in group]
    return asked(rows, (at(10, 1), at(10, 1)))[0]


def by_trying(rows):
    """Whether any order the written times allow chains all rows."""
    for order in permutations(rows):
        earliest, balance = datetime.min, None
        for stamp, amount, after, *unit in order:
            low, high = reach(stamp, *unit)
            earliest = max(earliest, low)
            if earliest > high or balance is not None and balance + amount != after:
                break
            balance = after
        else:
            return True
    return False


def small(rng, units):
    """A few rows close together, whole or with one gap."""
    balance, stamp, rows = 100, at(10), []
    for _ in range(rng.randint(4, 7)):
        if rng.random() < .4:
            stamp += timedelta(seconds=rng.choice([1, 30, 61, 600]))
        amount = rng.choice([1, 2, 3, 5, -1, -2, -3, -5])
        balance += amount
        rows.append((stamp, amount, balance, rng.choice(units)))
        if rng.random() < .1:
            balance += rng.choice([-2, 1, 4])
    return rows


@pytest.mark.parametrize("units", ["s", "ssmmd"])
def test_the_rebuilt_ledger_never_closes_what_no_order_does(monkeypatch, units):
    """Every size answered by the rebuilt ledger, against every order tried."""
    monkeypatch.setattr(balance_chain, "TIE_ORDERS", 0)
    rng, closed = random.Random(7), 0
    for _ in range(1500):
        rows = small(rng, units)
        first, last = at(9), at(12)
        whole = [(datetime(2026, 5, 18), 1, rows[0][2] - rows[0][1]), *rows, (datetime(2026, 5, 20), 1, rows[-1][2] + 1)]
        [answer] = asked(whole, (first, last))
        assert not answer or by_trying(whole), rows
        closed += answer
    assert closed > 300


def test_a_whole_day_record_not_written_in_the_span_still_bears_on_it():
    """09:00 at 100, seven records of one second up to 128, 50 paid at 10:01 that the ledger lacks, 50 received on a
    day only written, 9 received at 11:00. The day's record hides the gap from the rows written in the span."""
    rows, balance = [(at(9), -1, 100)], 100
    for amount in range(1, 8):
        balance += amount
        rows.append((at(10), amount, balance))
    rows += [(at(11), 9, balance + 9), (at(0), 50, balance, "d")]
    assert asked(rows, (at(10), at(10, 2))) == [False]
    assert asked(rows[:-1], (at(10), at(10, 2))) == [True]


def test_a_gap_after_the_ties_and_before_the_end_is_a_gap():
    rows, balance = [(at(9), -1, 100)], 100
    for amount in range(1, 9):
        balance += amount
        rows.append((at(10), amount, balance))
    whole = [*rows, (at(11), 20, balance + 20), (at(12), 30, balance + 50), (at(13), 40, balance + 90)]
    spans = (at(10), at(10)), (at(10), at(12)), (at(12), at(12))
    assert asked(whole, *spans) == [True, True, True]
    assert asked([row for row in whole if row[1] != 30], *spans) == [True, False, False]


def test_a_ledger_is_rebuilt_once_for_all_its_spans(monkeypatch):
    rebuilt, rebuild = [], balance_chain.ledger_sequences.rebuild
    monkeypatch.setattr(balance_chain.ledger_sequences, "rebuild",
                        lambda rows, **reading: rebuilt.append(1) or rebuild(rows, **reading))
    rows, balance = [(at(9), -1, 100)], 100
    for amount in range(1, 300):
        balance += amount
        rows.append((at(10), amount, balance))
    rows.append((at(11), 1000, balance + 1000))
    assert asked(rows, *[(at(10), at(10, minute)) for minute in range(50)]) == [True] * 50 and len(rebuilt) == 1
    # A ledger larger than the bound is not rebuilt, and not closed.
    monkeypatch.setattr(balance_chain, "REBUILT_ROWS", 300)
    assert asked(rows, (at(10), at(10))) == [False] and len(rebuilt) == 1


@pytest.mark.parametrize("ties,expected", [
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (-5, 105), (-6, 99), (+7, 106), (+8, 114)], True),
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (-5, 105), (+7, 106), (+8, 114)], False),            # one is missing
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121), (+7, 128), (0, 500)], False),  # at another balance
    # An amount in and out again: on the chain it is a detour, beside it a balance the account never stood at.
    ([(+1, 101), (+2, 103), (+3, 106), (+50, 156), (-50, 106), (+4, 110), (+5, 115)], True),
    ([(+1, 101), (+2, 103), (+3, 106), (+50, 950), (-50, 900), (+4, 110), (+5, 115)], False),
    # The same balance reached again: either way round will do.
    ([(+5, 105), (-5, 100), (+7, 107), (-7, 100), (+9, 109), (-9, 100), (+1, 101)], True),
    ([(+1, 101), (+1, 101), (+2, 103), (-2, 101), (+3, 104), (-3, 101), (+4, 105)], False),             # a repeated row
])
def test_many_records_of_one_time(ties, expected):
    end = 100 + sum(amount for amount, _ in ties)
    for seed in range(5):
        random.Random(seed).shuffle(ties)
        assert closes([(-1, 100)], ties, [(+11, end + 11)]) is expected


def test_a_gap_next_to_the_ties_is_still_a_gap():
    ties = [(+1, 101), (+2, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121), (+7, 128)]
    assert closes([(-1, 100)], ties, [(+1, 129)])
    assert not closes([(-1, 100)], ties, [(+1, 130)])
    assert not closes([(-1, 99)], ties, [(+1, 129)])


def test_missing_records_that_cancel_out_leave_the_ledger_closed():
    """The limit of what closing proves: one missing record always shows, two that cancel never do."""
    whole = [(+1, 101), (+2, 103), (+50, 153), (-50, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121)]
    ends = [(-1, 100)], [(+11, 132)]
    assert closes(ends[0], whole, ends[1])
    assert not closes(ends[0], [step for step in whole if step != (+50, 153)], ends[1])
    assert not closes(ends[0], [step for step in whole if step != (-50, 103)], ends[1])
    assert closes(ends[0], [step for step in whole if abs(step[0]) != 50], ends[1])


def test_a_span_reaching_its_neighbours_closes_only_with_every_row_there():
    """Up to, and without, the records next to it, as the second reading asks: a row written to the second just before
    is not inside. Without one row between them the span never closes, though some of the outer rows share a time."""
    rng, instant, whole, lost = random.Random(21), timedelta(microseconds=1), 0, 0
    for _ in range(4000):
        balance, stamp, rows = 100, at(10), []
        for _ in range(rng.randint(5, 14)):
            stamp += timedelta(seconds=rng.choice([0, 1, 20, 70, 3600]))
            amount = rng.choice([1, 2, 3, 5, -1, -2, -3, -5])
            balance += amount
            rows.append((stamp, amount, balance))
        inner = [row for row in rows if rows[0][0] < row[0] < rows[-1][0]]
        if not inner:
            continue
        gone = rng.choice(inner)
        if sum(row[0] == gone[0] for row in rows) > 1:
            continue
        low = max(row[0] for row in rows if row[0] < gone[0]) + instant
        high = min(row[0] for row in rows if row[0] > gone[0]) - instant
        whole += asked(rows, (low, high))[0]
        lost += 1
        assert not asked([row for row in rows if row is not gone], (low, high))[0], (gone, rows)
    assert whole > .8 * lost > 0
