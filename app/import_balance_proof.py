"""Which columns of an import region are its amount and balance, proved by the balance chain.

Advisor ruling of 2026-12-17: a rule, not a model unit. Every shape-compatible
combination (an amount column with a balance column and a direction reading,
or an income and an expense column with a balance column) is tried. The
region's columns are decided only where exactly one combination closes:

- every row with a written balance continues the previous one, ``previous
  balance ± movement = balance``, in exact decimals with no tolerance; a row
  whose balance is blank carries its movement to the next balance written
  after it in the order the chain runs, whichever way the file lists its rows;
- the rows close in physical order or in its reverse, not both;
- each own account and currency segment closes on its own; without a
  decided own account or currency the region is one chain for it;
- where a transaction time column is decided, the times never run against the
  chain's order; where the chain alone would decide both an income and an
  expense column, the times must also move forward somewhere (advisor ruling
  2026-12-17: a balance before the posting read in reverse with income and
  expense swapped is the same equation as the true reading);
- at least ``MIN_STEPS`` closing steps, ``MIN_AMOUNTS`` distinct amounts, and
  movements both ways;
- some step of one account stands between two different movements: a balance
  written before the posting closes every step as well where each account
  repeats one movement, and only there;
- two combinations that both close prove nothing, even with equal values;
- where only the direction column is open (``lone_flag``), ``FLAG_STEPS`` steps
  are enough, and an account with one written balance or none is left out: no
  step reaches its rows. What no step reaches (``unreached``) takes the
  column's word and is asked about.

The functions here are pure: the caller reads the cells, excludes non-book
balance columns (可用余额 ...) and records the result; nothing is written here.
"""
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import NamedTuple

from . import balance_chain

POLICY = "import-balance-proof-v1"
MIN_STEPS = 20
FLAG_STEPS = 10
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
    """(steps, order, amounts, signs, whether a balance before the posting is ruled out) when the segment closes one way, else None."""
    read = _closes(rows, combination, money, direction)
    if all(money(row.get(combination.balance)) is not None for row in rows):
        return read
    # A blank balance carries its movement on in time: each order of the file has its own sums.
    turned = _closes(rows[::-1], combination, money, direction)
    ways = [(steps, order, *more) for order, found in (("forward", read), ("reverse", turned)) if found
            for steps, way, *more in [found] if way == "forward"]
    return ways[0] if len(ways) == 1 else None


def _closes(rows, combination, money, direction):
    entries, carried, amounts, signs, ends = [], Decimal(0), set(), set(), set()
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
        ends.add(movement)
        entries.append(balance_chain.Entry(balance, (carried,)))
        carried = Decimal(0)
    if len(entries) < 2:
        return None
    chain = balance_chain.analyse(entries)
    orders = set(chain.order)
    if chain.breaks or None in orders or len(orders) != 1 or len(set(chain.segment)) != 1:
        return None
    return len(entries) - 1, orders.pop(), amounts, signs, len(ends) > 1


def _clock(rows, order, when):
    """Whether the times follow the chain's order: True where they move forward
    somewhere and never back, False where they run back, None where they cannot tell."""
    times = [when(row) for row in rows]
    if any(time is None for time in times):
        return None
    if order == "reverse":
        times.reverse()
    pairs = list(zip(times, times[1:]))
    if any(later < earlier for earlier, later in pairs):
        return False
    return True if any(later > earlier for earlier, later in pairs) else None


def prove(rows: Sequence[Mapping[int, str]], combinations: Iterable[Combination], *,
          money: Callable[[str | None], Decimal | None], direction: Callable[[str | None], str | None],
          segment: Callable[[Mapping[int, str]], object] | None = None,
          when: Callable[[Mapping[int, str]], object] | None = None,
          timed: Callable[[Combination], bool] = lambda combination: False,
          lone_flag: bool = False) -> Proof | None:
    """The one combination the balance chain proves, or None.

    ``rows`` are the region's data rows in physical order, column number ->
    original text. ``segment`` names each row's own account and currency key
    where they are decided; the rows of each key form one chain. ``when`` reads
    a row's decided transaction time (None without one); a combination for which
    ``timed`` holds needs the times to prove its order.
    """
    groups = {}
    for row in rows:
        groups.setdefault(segment(row) if segment else None, []).append(row)
    proved = []
    for combination in combinations:
        steps, orders, amounts, signs, clocks, after = 0, set(), set(), set(), set(), False
        for members in groups.values():
            if (lone_flag and all(_movement(row, combination, money, direction) is not None for row in members)
                    and sum(money(row.get(combination.balance)) is not None for row in members) < 2):
                continue
            result = _segment(members, combination, money, direction)
            if result is None:
                break
            steps += result[0]
            orders.add(result[1])
            amounts |= result[2]
            signs |= result[3]
            after |= result[4]
            clocks.add(_clock(members, result[1], when) if when else None)
        else:
            if (steps >= (FLAG_STEPS if lone_flag else MIN_STEPS) and len(amounts) >= MIN_AMOUNTS and signs == {True, False}
                    and len(orders) == 1 and False not in clocks and (after or lone_flag)
                    and (not timed(combination) or clocks == {True})):
                proved.append(Proof(combination, steps, len(rows), len(amounts), orders.pop()))
    return proved[0] if len(proved) == 1 else None


def unreached(rows, *, money: Callable[[str | None], Decimal | None], direction: Callable[[str | None], str | None]) -> set:
    """The rows of a region no balance step reaches, where the chain proved its direction column: whatever stands before
    the first or at the first written balance of an account, in the order it was written, and after the last.
    ``rows``: every data row in physical order as (row number, own accounts, currency, amount, flag, balance), the own
    accounts one for each column that writes one: a row is reached if it is in the accounts of any whose balances close."""
    combination, found = Combination(1, None, None, 3, 2), None
    for column in range(max((len(own) for _, own, *_ in rows), default=0)):
        groups, beyond, orders = {}, set(), set()
        for number, own, currency, *cells in rows:
            groups.setdefault((own[column], currency), []).append((number, dict(enumerate(cells, 1))))
        for members in groups.values():
            numbers = [number for number, _ in members]
            written = [at for at, (_, cells) in enumerate(members) if money(cells[3]) is not None]
            if len(written) < 2:
                beyond.update(numbers)
                continue
            result = _segment([cells for _, cells in members], combination, money, direction)
            if result is None:
                break
            orders.add(result[1])
            beyond.update(*((numbers[:written[0]], numbers[written[-1]:]) if result[1] == "reverse" else
                            (numbers[:written[0] + 1], numbers[written[-1] + 1:])))
        else:
            if len(orders) == 1:
                found = beyond if found is None else found & beyond
    return found or set()
