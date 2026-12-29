"""Rows of two accounts side by side: a balance equal to the difference of their amounts proves no exchanged columns (2026-12-29)."""
import random
from decimal import Decimal

import pytest

from app import table_second_part as part
from app.table_second_part import Row


def _book(moves, start):
    """Rows of the accounts named in ``moves``: (account, signed amount), each account's own balance running on."""
    held, rows = dict(start), []
    for index, (own, amount) in enumerate(moves, 2):
        held[own] += amount
        rows.append(Row(index, own, f"peer{index}", Decimal(abs(amount)), Decimal(held[own])))
    return rows


def _exchanged(rows):
    return [row._replace(amount=abs(row.balance), balance=row.amount) for row in rows]


def _chance(way):
    """Accounts in turn, their balances running on; three times running a balance equals the difference to the amount above it."""
    held, rows = {"A": Decimal(-5000), "B": Decimal(-9000)}, []
    for index in range(2, 40):
        own = "AB"[index % 2]
        moved = Decimal(100 + 7 * index)
        if 20 <= index < 23:
            # |amount - before| == |the balance after it| with the balance below zero: amount = (-held + way * before) / 2.
            moved = (-held[own] + way * rows[-1].amount) / 2
        held[own] += moved
        rows.append(Row(index, own, f"peer{index}", abs(moved), held[own]))
    return rows



def test_a_chance_hit_between_two_accounts_holds_nothing_back():
    rows = _chance(1)
    hits = [bool(part._exchanged(one, other)) for one, other in zip(rows, rows[1:])]
    assert any(one and other for one, other in zip(hits, hits[1:])), "the case must show two hits in a row"
    assert part.apart(rows) == {}


@pytest.mark.parametrize("accounts", [1, 2, 3])
@pytest.mark.parametrize("line", [False, True])
@pytest.mark.parametrize("seed", range(20))
def test_a_table_below_with_amount_and_balance_exchanged_still_waits(accounts, line, seed):
    draw = random.Random(seed)
    names = "ABC"[:accounts]
    moves = [(names[n % accounts], draw.choice((-1, 1)) * draw.randint(100, 9999)) for n in range(24)]
    rows = _book(moves, dict.fromkeys(names, 100000))
    below = _exchanged(rows[12:])
    waits = part.apart([*rows[:12], *([(part.GAP, 100)] if line else []), *below])
    # The rows that write each account for the first time below may be compared with nothing before them.
    assert {row.index for row in below[accounts:]} <= set(waits) and not set(waits) & {row.index for row in rows[:12 - accounts]}


@pytest.mark.parametrize("seed", range(20))
def test_one_running_balance_beside_another_own_account_on_every_row_still_waits(seed):
    """The second table exchanges amount with balance and own account with the other party's: every row names another own one."""
    draw = random.Random(seed)
    rows = _book([("A", draw.choice((-1, 1)) * draw.randint(100, 9999)) for _ in range(24)], {"A": 100000})
    below = [row._replace(own=f"payer{row.index}", other="A") for row in _exchanged(rows[12:])]
    waits = part.apart([*rows[:12], (part.GAP, 100), *below])
    assert {row.index for row in below[1:]} <= set(waits)


@pytest.mark.parametrize("seed", range(300))
def test_accounts_in_any_order_never_wait(seed):
    draw = random.Random(seed)
    rows = _book([(draw.choice("ABCD"), draw.choice((-1, 1)) * draw.randint(1, 9)) for _ in range(300)], dict.fromkeys("ABCD", 5))
    assert part.apart(rows) == {}
