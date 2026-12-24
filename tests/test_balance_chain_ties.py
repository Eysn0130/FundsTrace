"""Many records at one time chain by their balances exactly when some order of them does."""
import random
import time
from datetime import datetime, timedelta
from itertools import permutations

import pytest

from app import balance_chain

NOW = datetime(2026, 5, 19, 10)


def ledger(*steps, clock=NOW):
    """Records of one account from (signed amount, balance) in units."""
    return [{"self_account": "A", "payer_account": "A" if amount < 0 else "B", "amount": str(abs(amount)),
             "balance": str(balance), "trade_time": clock} for amount, balance in steps]


def closes(before, ties, after, limit=6):
    rows = [dict(row, trade_time=NOW + timedelta(minutes=index)) for index, group in enumerate((before, ties, after)) for row in ledger(*group)]
    rows = [dict(row, id=index) for index, row in enumerate(rows)]
    middle = NOW + timedelta(minutes=1)
    return balance_chain._chains_by_time(rows, [(row["trade_time"], row["trade_time"]) for row in rows], limit, middle, middle)


def by_trying(steps, start, end):
    return any(order[0][1] - order[0][0] == start and order[-1][1] == end
               and all(one[1] == two[1] - two[0] for one, two in zip(order, order[1:])) for order in permutations(steps))


def test_the_rebuilt_ledger_never_closes_what_no_order_does():
    """The same small times answered by trying (limit 6) and by the rebuilt ledger (limit 0)."""
    rng, closed, tried = random.Random(7), 0, 0
    for _ in range(3000):
        balance, steps = 100, []
        for _ in range(rng.randint(1, 6)):
            amount = rng.choice([1, 2, 3, 5, -1, -2, -3, -5])
            balance += amount
            steps.append((amount, balance))
            if rng.random() < .1:
                balance += rng.choice([-2, 1, 4])
        end = balance
        rng.shuffle(steps)
        if len(set(steps)) != len(steps):
            continue
        expected = by_trying(steps, 100, end)
        assert closes([(-1, 100)], steps, [(+7, end + 7)]) is expected
        rebuilt = closes([(-1, 100)], steps, [(+7, end + 7)], limit=0)
        assert not rebuilt or expected, steps
        closed += rebuilt
        tried += expected
    assert closed > tried * .8 and tried > 1000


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


def test_many_records_of_one_time_are_quick():
    ties, balance = [], 1000
    for index in range(2000):
        amount = (index % 17 + 1) * (1 if index % 3 else -1) * 100 + index
        balance += amount
        ties.append((amount, balance))
    started = time.perf_counter()
    assert closes([(-1, 1000)], ties[:400], [(1, ties[399][1] + 1)])
    assert time.perf_counter() - started < 5
