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


def _long(below=lambda rows: rows, sides=True, middle=lambda rows: rows, chance=("N1", "N2", "N3")):
    """A long table of three accounts and twenty new ones further down, one step in five printed out of order in both
    parts alike. Where the new accounts begin, three sums happen to equal the difference of the amounts beside them."""
    draw, held, rows = random.Random(7), {}, []

    def add(own, moved, balance=None):
        held[own] = Decimal(balance) if balance is not None else held.get(own, Decimal(90000)) + moved
        rows.append([own, Decimal(abs(moved)), held[own], Decimal(moved)])

    def run(owns, count):
        while count > 0:
            own = draw.choice(owns)
            first = len(rows)
            for _ in range(4):
                add(own, draw.choice((-1, 1)) * draw.randint(101, 9999))
            if draw.random() < .6:
                rows[first + 1], rows[first + 2] = rows[first + 2], rows[first + 1]
            count -= 4
    run("ABC", 160)
    add("A", 1000)
    start = len(rows)
    for own, moved, balance in zip(chance, (500, -1000, 3000), (500, 500, 2000)):
        add(own, moved, balance)
    run([f"N{at}" for at in range(1, 21)], 160)
    made = [Row(at, own, f"peer{at % 31}", amount, balance, ("number", "number", "figure"), signed if sides else None)
            for at, (own, amount, balance, signed) in enumerate(rows, 2)]
    return made[:start], [*middle(made[start:start + 40]), *below(made[start + 40:])]


def _sides_turned(rows):
    return [row._replace(signed=-row.signed) for row in rows]


@pytest.mark.parametrize("chance", [("N1", "N2", "N3"), "AAA"])
@pytest.mark.parametrize("sides", [True, False])
def test_new_accounts_and_chance_hits_do_not_hold_back_the_rest_of_a_long_table(sides, chance):
    above, below = _long(sides=sides, chance=chance)
    fits = [sum(steps) / len(steps) for steps in map(part._steps, (above, below))]
    assert all(.6 < fit < .9 for fit in fits), "both parts fit as badly"
    assert {*part.apart([*above, *below])} <= {row.index for row in below[:6]}


def test_chance_hits_beside_another_account_say_nothing_and_on_one_account_little():
    above, below = _long()
    assert part._turns([*above[-1:], *below[:3]]) == [None] * 4
    assert part.apart([*above, *below]) == {}
    above, below = _long(chance="AAA")
    assert part._turns([*above[-1:], *below[:3]])[1:] == [True] * 3


def _emptied(nought=0, exchanged=False):
    """Two own accounts take turns: one is emptied each time, so its amounts equal its balances and its steps do not
    follow; the other writes nought (or a small sum) on a balance that stands still, always beside one party."""
    draw, left, rows = random.Random(3), Decimal(5000), []
    for at in range(36):
        moved = Decimal(draw.choice((-1, 1)) * draw.randint(100, 900))
        left += moved
        rows.append(["A", f"p{at % 7}", abs(moved), left, moved])
    for at in range(58):
        amount = Decimal(draw.randint(1000, 90000))
        rows += [["B", "q", Decimal(nought), Decimal(777), Decimal(nought)], ["A", f"p{at % 7}", amount, amount, amount * draw.choice((-1, 1))]]
    made = [Row(at, own, other, amount, balance, ("number", "number", "figure"), signed) for at, (own, other, amount, balance, signed) in enumerate(rows, 2)]
    return made if not exchanged else [*made[:36], *_exchanged(made[8:36])]


@pytest.mark.parametrize("nought", [0, 3])
def test_an_account_emptied_each_time_beside_rows_of_nought_is_no_other_table(nought):
    assert part.apart(_emptied(nought)) == {}


def test_beside_it_columns_really_exchanged_on_one_account_still_wait():
    rows = _emptied(exchanged=True)
    assert len(part.apart(rows)) >= len(rows) - 37


@pytest.mark.parametrize("line", [False, True])
@pytest.mark.parametrize("turn", [_exchanged, _sides_turned])
def test_a_second_table_below_a_long_one_of_many_accounts_still_waits(turn, line):
    above, below = _long(below=turn)
    gap = [(part.GAP, 1000)] if line else []
    waits = part.apart([*above, *below[:40], *gap, *below[40:]])
    # The first row of each account has nothing to be compared with, and two steps show the exchange.
    assert len({row.index for row in below[40:]} - waits.keys()) <= 6
    assert len({row.index for row in below[6:36]} & waits.keys()) <= 4
    waits = part.apart([*above, *gap, *turn(below[:40]), *below[40:]])
    assert len({row.index for row in below[:40]} - waits.keys()) <= 2, "the whole rest is another table"


@pytest.mark.parametrize("turn", [_exchanged, _sides_turned])
def test_a_short_second_table_waits_and_the_payments_behind_it_count(turn):
    above, below = _long(middle=lambda rows: [*rows[:8], *turn(rows[8:28]), *rows[28:]])
    waits = part.apart([*above, *below])
    turned = {row.index for row in below[8:28]}
    assert len(turned - waits.keys()) <= 2
    assert len({row.index for row in below[48:]} & waits.keys()) <= 6


def test_an_account_of_a_debt_among_deposits_holds_back_no_other_account():
    above, below = _long(below=lambda rows: [row._replace(signed=-row.signed) if row.own == "N7" else row for row in rows])
    waits = part.apart([*above, *below])
    assert not {row.index for row in below[6:] if row.own != "N7"} & waits.keys() or len(waits) <= 20


# Money in and out exchanged further down (review of 4d0f4d09, 2026-12-29) -------------------------------------------

def _sheet(seed, exchanged, behind, owns, debt=False, shuffled=False, above=40):
    """(rows, the lines whose sides are exchanged): ``above`` right ones of one account, the stretch, ``behind`` right ones."""
    draw, left, rows, turned = random.Random(seed), {}, [], set()
    order = [("A", False)] * above + [(draw.choice(owns), True) for _ in range(exchanged)] + [("A", False)] * behind
    for own, wrong in order:
        amount, way = Decimal(draw.randint(100, 999999)) / 100, draw.choice((-1, 1))
        left[own] = left.get(own, Decimal(3000000)) + way * amount
        # A debt writes money in where its balance falls: its rows look right in an exchanged stretch.
        rows.append((own, amount, left[own], way * amount * (-1 if wrong else 1) * (-1 if debt and own == owns[-1] else 1), wrong))
    if shuffled:
        for at in range(above + 6, above + exchanged - 3, 9):
            rows[at], rows[at + 1] = rows[at + 1], rows[at]
    made = [Row(at, own, f"peer{at % 11}", amount, balance, ("number", "number", "figure"), signed)
            for at, (own, amount, balance, signed, _wrong) in enumerate(rows, 2)]
    return made, {at for at, row in enumerate(rows, 2) if row[4]}


FOUR_NEW, FIFTEEN_NEW = [f"N{at}" for at in range(4)], [f"M{at}" for at in range(15)]


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("exchanged,owns", [(4, ["A"]), (25, ["A"]), (4, ["B"]), (25, ["B"]), (25, FOUR_NEW)], ids=str)
def test_every_row_of_an_exchanged_stretch_waits_and_none_behind_it(seed, exchanged, owns):
    rows, turned = _sheet(seed, exchanged, 60, owns)
    assert part.apart(rows).keys() == turned


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("shuffled", [False, True])
@pytest.mark.parametrize("debt", [False, True])
@pytest.mark.parametrize("owns", [FOUR_NEW, FIFTEEN_NEW], ids=["four", "fifteen"])
def test_a_whole_exchanged_table_of_new_accounts_waits(seed, shuffled, debt, owns):
    rows, turned = _sheet(seed, 60, 0, owns, debt=debt, shuffled=shuffled)
    assert part.apart(rows).keys() >= turned


@pytest.mark.parametrize("seed", range(4))
def test_a_debt_that_takes_turns_with_deposits_holds_nothing_back(seed):
    draw, left, rows = random.Random(seed), {}, []
    for at in range(200):
        own = draw.choice("ABC" if at < 100 else "ABCDE")
        amount, way = Decimal(draw.randint(100, 9999)), draw.choice((-1, 1))
        left[own] = left.get(own, Decimal(3000000)) + way * amount
        rows.append(Row(at, own, f"peer{at % 11}", amount, left[own], ("number", "number", "figure"), way * amount * (-1 if own == "E" else 1)))
    assert part.apart(rows) == {}


@pytest.mark.parametrize("accounts,behind,most", [("ABC", 0, 85), ("ABC", 60, 250), ("ABCDE", 0, 50), ("ABCDE", 60, 105)])
def test_a_loan_among_deposits_hides_no_exchanged_stretch(accounts, behind, most):
    """Review of 7aa640be: the others turn within the stretch, which says nothing of the loan's rows above it.

    ``most`` of the 1,800 exchanged rows of 30 tables are not held, a named limit; before it, 1,200, 1,073, 365 and 612 were not."""
    missed = 0
    for seed in range(30):
        draw, left, rows = random.Random(seed), {}, []
        for at in range(120 + behind):
            own, amount, way = draw.choice(accounts), Decimal(draw.randint(100, 999999)) / 100, draw.choice((-1, 1))
            left[own] = left.get(own, Decimal(3000000)) + way * amount
            rows.append(Row(at, own, f"peer{at % 9}", amount, left[own], ("number", "number", "figure"),
                            way * amount * (-1 if own == "A" else 1) * (-1 if 60 <= at < 120 else 1)))
        missed += len(set(range(60, 120)) - part.apart(rows).keys())
    assert missed <= most
