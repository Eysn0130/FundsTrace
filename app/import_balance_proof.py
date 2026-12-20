"""Which columns of an import region are its amount and balance, proved by the balance chain.

Advisor ruling of 2026-12-17: a rule, not a model unit. Every shape-compatible
combination (an amount column with a balance column and a direction reading,
or an income and an expense column with a balance column) is tried. The
region's columns are decided only where exactly one combination closes:

- every row with a written balance continues the previous one, ``previous
  balance ± movement = balance``, in exact decimals with no tolerance; a row
  whose balance is blank carries its movement to the next written balance;
- the rows close in physical order or in its reverse, not both;
- each actual own-account, card and currency segment closes on its own;
- the final reader's transaction times must be comparable and their source
  intervals must follow the chain's order; where the chain alone would decide
  both an income and an expense column, the times must also move forward (advisor ruling
  2026-12-17: a balance before the posting read in reverse with income and
  expense swapped is the same equation as the true reading);
- at least ``MIN_STEPS`` closing steps, ``MIN_AMOUNTS`` distinct amounts, and
  movements both ways. Only a single posting between two balances can
  witness an individual amount and its direction;
- two combinations that both close prove nothing, even with equal values.

The functions here are pure: the caller reads the cells, excludes non-book
balance columns (可用余额 ...) and records the result; nothing is written here.
"""
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from decimal import Decimal, localcontext
from itertools import pairwise
from typing import NamedTuple

from . import balance_chain

# v5 could split one physical account or card into two independently closing spellings.
POLICY = "import-balance-proof-v6"
MIN_STEPS = 20
MIN_AMOUNTS = 5


class Combination(NamedTuple):
    """One reading of the region: physical column numbers (1-based), None where unused."""
    amount: int | None
    income: int | None
    expense: int | None
    balance: int
    direction: int | None

    def columns(self):
        """The parser uses separate names for the two split amount fields."""
        return {role: number for role, number in (("amount", self.amount), ("income_amt", self.income),
                                                   ("expense_amt", self.expense), ("balance", self.balance),
                                                   ("direction", self.direction)) if number is not None}


class Proof(NamedTuple):
    combination: Combination
    steps: int
    rows: int
    amounts: int
    order: str


class PostingTime(NamedTuple):
    basis: str
    start: datetime
    end: datetime


def _as_read(value):
    return value


def movement(row, combination, money=_as_read, direction=_as_read):
    """The signed movement the combination reads on one row, or None where it cannot."""
    if combination.amount is not None:
        amount = money(row.get(combination.amount))
        if amount is None:
            return None
        if combination.direction is None:
            return amount
        side = direction(row.get(combination.direction))
        if side not in ("in", "out"):
            return None
        return abs(amount) if side == "in" else -abs(amount)
    income, expense = money(row.get(combination.income)), money(row.get(combination.expense))
    if (income is None and expense is None) or (income and expense):
        return None
    return (income or Decimal(0)) - (expense or Decimal(0))


def _posted(entries):
    """Try one posting order. A gap proves a net change, never its individual signs."""
    previous, carried, steps, count = None, Decimal(0), 0, 0
    amounts, signs = set(), set()
    for movement, balance in entries:
        carried += movement
        count += 1
        if balance is None:
            continue
        current = balance_chain.Entry(balance, (carried,))
        if previous is not None:
            if balance_chain._closes(previous, current) is None:
                return None
            steps += 1
            if count == 1 and movement:
                amounts.add(abs(movement))
                signs.add(movement > 0)
        previous, carried, count = current, Decimal(0), 0
    return (steps, amounts, signs) if steps else None


def _segment(rows, combination, money, direction):
    """Carry each blank towards the next *posted* balance, separately in each order."""
    entries = []
    with localcontext(prec=50):
        for row in rows:
            change = movement(row, combination, money, direction)
            if change is None:
                return None
            entries.append((change, money(row.get(combination.balance))))
        forward = _posted(entries)
        reverse = _posted(reversed(entries))
    if bool(forward) == bool(reverse):
        return None
    steps, amounts, signs = forward or reverse
    return steps, "forward" if forward else "reverse", amounts, signs


def _clock(rows, order, when):
    """The final posting intervals must be strictly ordered on one time basis.

    For a caller with only point values, a stationary clock gives no order evidence.
    """
    times = [stamp for row in rows if (stamp := when(row)) is not None]
    if order == "reverse":
        times.reverse()
    if times and isinstance(times[0], PostingTime):
        return len(times) == len(rows) and all(
            earlier.basis == later.basis and earlier.end < later.start for earlier, later in pairwise(times))
    if any(later < earlier for earlier, later in pairwise(times)):
        return False
    return True if len(times) == len(rows) and any(later > earlier for earlier, later in pairwise(times)) else None


def prove(rows: Sequence[Mapping], combinations: Iterable[Combination], *,
          money: Callable = _as_read, direction: Callable = _as_read,
          segment: Callable[[Mapping], object] | None = None,
          when: Callable[[Mapping], object] | None = None,
          timed: Callable[[Combination], bool] = lambda combination: False) -> Proof | None:
    """The one combination the balance chain proves, or None.

    ``rows`` are the region's data rows in physical order, column number ->
    Decimal amounts and in/out flags (or original text with readers supplied).
    ``segment`` names each row's own account, card and currency key
    where they are decided; the rows of each key form one chain. ``when`` reads
    a row's decided transaction time (None without one); a combination for which
    ``timed`` holds needs the times to prove its order.
    """
    groups = {}
    for row in rows:
        groups.setdefault(segment(row) if segment else None, []).append(row)
    proved = []
    for combination in combinations:
        steps, orders, amounts, signs, clocks = 0, set(), set(), set(), set()
        for members in groups.values():
            result = _segment(members, combination, money, direction)
            if result is None:
                break
            steps += result[0]
            orders.add(result[1])
            amounts |= result[2]
            signs |= result[3]
            clocks.add(_clock(members, result[1], when) if when else None)
        else:
            if (steps >= MIN_STEPS and len(amounts) >= MIN_AMOUNTS and signs == {True, False}
                    and len(orders) == 1 and False not in clocks
                    and (not timed(combination) or clocks == {True})):
                proved.append(Proof(combination, steps, len(rows), len(amounts), orders.pop()))
    return proved[0] if len(proved) == 1 else None
