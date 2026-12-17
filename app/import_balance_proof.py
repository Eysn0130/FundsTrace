"""Which columns of an import region are its amount and balance, proved by the balance chain.

Advisor ruling of 2026-12-17: a rule, not a model unit. Every shape-compatible
combination (an amount column with a balance column and a direction reading,
or an income and an expense column with a balance column) is tried. The
region's columns are decided only where exactly one combination closes:

- every row with a written balance continues the previous one, ``previous
  balance ± movement = balance``, in exact decimals with no tolerance; a row
  whose balance is blank carries its movement to the next written balance;
- the rows close in physical order or in its reverse, not both;
- each own account (and currency) segment closes on its own; without a
  decided own account the region is one chain;
- at least ``MIN_STEPS`` closing steps, ``MIN_AMOUNTS`` distinct amounts, and
  movements both ways;
- two combinations that both close prove nothing, even with equal values.

The functions here are pure: the caller reads the cells, excludes non-book
balance columns (可用余额 ...) and records the result; nothing is written here.
"""
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import NamedTuple

from . import balance_chain

POLICY = "import-balance-proof-v1"
MIN_STEPS = 20
MIN_AMOUNTS = 5


class Combination(NamedTuple):
    """One reading of the region: physical column numbers (1-based), None where unused."""
    amount: int | None
    income: int | None
    expense: int | None
    balance: int
    direction: int | None


class Proof(NamedTuple):
    combination: Combination
    steps: int
    rows: int
    amounts: int
    order: str


def _movement(row, combination, money, direction):
    """The signed movement the combination reads on one row, or None where it cannot."""
    if combination.amount is not None:
        amount = money(row.get(combination.amount))
        if amount is None:
            return None
        if combination.direction is None:
            return amount
        side = direction(row.get(combination.direction))
        if side is None:
            return None
        return abs(amount) if side == "in" else -abs(amount)
    income, expense = money(row.get(combination.income)), money(row.get(combination.expense))
    if income is None and expense is None:
        return None
    return (income or Decimal(0)) - (expense or Decimal(0))


def _segment(rows, combination, money, direction):
    """(steps, order, amounts) when the segment closes one way, else None."""
    entries, carried, amounts, signs = [], Decimal(0), set(), set()
    for row in rows:
        movement = _movement(row, combination, money, direction)
        if movement is None:
            return None
        balance = money(row.get(combination.balance))
        carried += movement
        if balance is None:
            continue
        if movement:
            amounts.add(abs(movement))
            signs.add(movement > 0)
        entries.append(balance_chain.Entry(balance, (carried,)))
        carried = Decimal(0)
    if len(entries) < 2:
        return None
    chain = balance_chain.analyse(entries)
    orders = set(chain.order)
    if chain.breaks or None in orders or len(orders) != 1 or len(set(chain.segment)) != 1:
        return None
    return len(entries) - 1, orders.pop(), amounts, signs


def prove(rows: Sequence[Mapping[int, str]], combinations: Iterable[Combination], *,
          money: Callable[[str | None], Decimal | None], direction: Callable[[str | None], str | None],
          segment: Callable[[Mapping[int, str]], object] | None = None) -> Proof | None:
    """The one combination the balance chain proves, or None.

    ``rows`` are the region's data rows in physical order, column number ->
    original text. ``segment`` names each row's own account and currency key
    where the own account is decided; the rows of each key form one chain.
    """
    groups = {}
    for row in rows:
        groups.setdefault(segment(row) if segment else None, []).append(row)
    proved = []
    for combination in combinations:
        steps, orders, amounts, signs = 0, set(), set(), set()
        for members in groups.values():
            result = _segment(members, combination, money, direction)
            if result is None:
                break
            steps += result[0]
            orders.add(result[1])
            amounts |= result[2]
            signs |= result[3]
        else:
            if (steps >= MIN_STEPS and len(amounts) >= MIN_AMOUNTS and signs == {True, False}
                    and len(orders) == 1):
                proved.append(Proof(combination, steps, len(rows), len(amounts), orders.pop()))
    return proved[0] if len(proved) == 1 else None
