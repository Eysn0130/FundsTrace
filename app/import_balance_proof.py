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
  expense swapped is the same equation as the true reading). The same holds
  wherever the balance column is open: it may be one owed before the posting.
  One account whose times move is enough, since all run the same way;
- at least ``MIN_STEPS`` closing steps, ``MIN_AMOUNTS`` distinct amounts, and
  movements both ways;
- where the balance column is open (``balance_open``), some step that moves the
  balance stands between two different movements: a balance written before the
  posting closes every step as well where each account repeats one movement;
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

POLICY = "import-balance-proof-v3"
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
    """(steps, order, amounts, signs, whether a balance before the posting is ruled out) when the segment closes one way, else None.

    Each order of the file has its own sums: a blank balance carries its movement on in time. Amounts and signs are
    those of steps that moved the balance; the first row and a step of nothing in all show nothing."""
    ways = []
    for order, listed in (("forward", rows), ("reverse", rows[::-1])):
        entries, carried = [], Decimal(0)
        for row in listed:
            movement = _movement(row, combination, money, direction)
            if movement is None:
                return None
            balance = money(row.get(combination.balance))
            carried += movement
            if balance is not None:
                entries.append((balance, carried, movement))
                carried = Decimal(0)
        steps = list(zip(entries, entries[1:]))
        if not steps or any(before[0] + after[1] != after[0] for before, after in steps):
            continue
        moved = [(before[2], after[2]) for before, after in steps if after[1]]
        told = [own for _, own in moved if own]
        ways.append((len(steps), order, {abs(own) for own in told}, {own > 0 for own in told},
                     any(earlier != own for earlier, own in moved)))
    return ways[0] if len(ways) == 1 else None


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
          lone_flag: bool = False, balance_open: bool = True, steps_needed: int = 0) -> Proof | None:
    """The one combination the balance chain proves, or None.

    ``rows`` are the region's data rows in physical order, column number ->
    original text. ``segment`` names each row's own account and currency key
    where they are decided; the rows of each key form one chain. ``when`` reads
    a row's decided transaction time (None without one); a combination for which
    ``timed`` holds needs the times to prove its order. ``steps_needed`` stands for ``MIN_STEPS`` where the
    headings say what every column is and only the order of the rows is asked.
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
            if (steps >= (FLAG_STEPS if lone_flag else steps_needed or MIN_STEPS) and len(amounts) >= MIN_AMOUNTS and signs == {True, False}
                    and len(orders) == 1 and False not in clocks and (after or not balance_open)
                    and (not timed(combination) or True in clocks)):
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
