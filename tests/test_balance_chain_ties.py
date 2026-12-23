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
    return [{"id": index, "self_account": "A", "payer_account": "A" if amount < 0 else "B", "amount": str(abs(amount)),
             "balance": str(balance), "trade_time": clock} for index, (amount, balance) in enumerate(steps)]


def closes(*groups, limit=6):
    rows = [dict(row, trade_time=NOW + timedelta(minutes=index)) for index, group in enumerate(groups) for row in ledger(*group)]
    return balance_chain._chains_by_time(rows, [(row["trade_time"], row["trade_time"]) for row in rows], limit)


def by_trying(steps, start):
    """Every order tried, the reading the walk replaces."""
    ends = set()
    for order in permutations(steps):
        if start is None or order[0][0] == start:
            if all(one[1] == two[0] for one, two in zip(order, order[1:])):
                ends.add(order[-1][1])
    return ends


def test_the_walk_answers_as_trying_every_order_does():
    rng, closed = random.Random(7), 0
    for _ in range(3000):
        count, balance, steps = rng.randint(1, 6), rng.randint(0, 3), []
        for _ in range(count):
            after = rng.randint(0, 3)
            steps.append((balance, after))
            balance = after if rng.random() < .85 else rng.randint(0, 3)
        rng.shuffle(steps)
        for start in (None, 0, 1, 2, 3):
            expected = by_trying(steps, start)
            assert balance_chain._walk_ends(steps, start) == expected, (steps, start)
            closed += bool(expected)
    assert closed > 1000


@pytest.mark.parametrize("ties,expected", [
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (-5, 105), (-6, 99), (+7, 106), (+8, 114)], True),
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (-5, 105), (+7, 106), (+8, 114)], False),            # one is missing
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121), (+7, 128), (0, 128)], True),   # nothing moved
    ([(+1, 101), (+2, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121), (+7, 128), (0, 500)], False),  # at another balance
    # An amount in and out again: on the chain it is a detour, beside it a balance the account never stood at.
    ([(+1, 101), (+2, 103), (+3, 106), (+50, 156), (-50, 106), (+4, 110), (+5, 115)], True),
    ([(+1, 101), (+2, 103), (+3, 106), (+50, 950), (-50, 900), (+4, 110), (+5, 115)], False),
    # The same balance reached twice: the walk may take either way round and ends alike.
    ([(+5, 105), (-5, 100), (+7, 107), (-7, 100), (+9, 109), (-9, 100), (+1, 101)], True),
    ([(+1, 101), (+1, 101), (+2, 103), (-2, 101), (+3, 104), (-3, 101), (+4, 105)], False),             # a repeated row
])
def test_many_records_of_one_time(ties, expected):
    before, after = [(-1, 100)], [(+1, max(balance for _, balance in ties) + 1)]
    end = 100 + sum(amount for amount, _ in ties)
    after = [(+1, end + 1)]
    for _ in range(5):
        random.Random(_).shuffle(ties)
        assert closes(before, ties, after) is expected


def test_a_gap_next_to_the_ties_is_still_a_gap():
    ties = [(+1, 101), (+2, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121), (+7, 128)]
    assert closes([(-1, 100)], ties, [(+1, 129)])
    assert not closes([(-1, 100)], ties, [(+1, 130)])
    assert not closes([(-1, 99)], ties, [(+1, 129)])


def test_missing_records_that_cancel_out_leave_the_ledger_closed():
    """The limit of what closing proves: one missing record always shows, two that cancel never do."""
    whole = [(+1, 101), (+2, 103), (+50, 153), (-50, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121)]
    ends = [(-1, 100)], [(+1, 122)]
    assert closes(ends[0], whole, ends[1])
    assert not closes(ends[0], [step for step in whole if step != (+50, 153)], ends[1])
    assert not closes(ends[0], [step for step in whole if step != (-50, 103)], ends[1])
    assert closes(ends[0], [step for step in whole if abs(step[0]) != 50], ends[1])


def test_records_without_a_common_moment_are_not_put_in_any_order():
    """Seven precise times inside one stated day: the day may stand anywhere, the seven only as written."""
    steps = [(+1, 101), (+2, 103), (+3, 106), (+4, 110), (+5, 115), (+6, 121), (+7, 128)]
    rows = [dict(row, trade_time=NOW + timedelta(minutes=index)) for index, row in enumerate(ledger(*steps))]
    whole = dict(ledger((+8, 136))[0], trade_time=datetime(2026, 5, 19))
    reach = [(datetime(2026, 5, 19), datetime(2026, 5, 19, 23, 59, 59))] + [(row["trade_time"], row["trade_time"]) for row in rows]
    assert not balance_chain._chains_by_time([whole, *rows], reach, 6)


def test_thirty_records_of_one_time_are_quick():
    steps, balance = [], 1000
    for index in range(2000):
        amount = (index % 17 + 1) * (1 if index % 3 else -1)
        balance += amount
        steps.append((amount, balance))
    start = time.perf_counter()
    closes([(-1, 1000)], steps[:30], [(1, steps[29][1] + 1)])
    assert balance_chain._walk_ends([(after - amount, after) for amount, after in steps], 1000) == {balance}
    assert time.perf_counter() - start < 1
