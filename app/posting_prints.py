"""Rows of one original that print one posting again, told by the whole row and the running balance.

Reading ``posting-identity-v14`` (rulings of 2026-12-24). An export can list a row a second time anywhere in
the file: next to it, thousands of rows further down, at no fixed distance. A row that is the same in every
original cell, to the second and in the balance after it, is that posting again: a second posting of the
amount leaves another balance. Only three things make two such rows two postings, and the ledger tells them:

* the account moved by the opposite amount within the same second, so both balances are true;
* the bank prints the closing balance of the second beside each of its rows: then the balance before the second
  leaves room for both amounts;
* the balance does not follow the account at all (always zero, never moving): it says nothing.

What stays open counts, and is asked. This module is pure: ``services.import_posting_overlap.held_rows``
reads the rows and applies what it finds.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from itertools import product
from math import prod
from typing import NamedTuple

# So many rows proved to be listed twice show that the table lists its rows again: a row of it whose
# neighbours are missing is one of them too.
SHOWN = 5
# One second in so many that prints its closing balance beside every row shows that the bank prints it so.
CLOSING = 20
# Counts tried for the rows of one second. Beyond it only counts that treat every row alike are, and the balance
# before the second has to tell.
READINGS = 256


class Line(NamedTuple):
    """One row of an own account's ledger, in the order of the original."""
    pos: int
    cells: object       # equal for rows the same in every original cell; anything else for a row met once
    moment: object      # sortable
    exact: bool         # the original writes the second
    balance: Decimal | None
    change: Decimal | None


def relisted(ledgers):
    """``{position: position}``: each row an original lists again, and the row it repeats.

    ``ledgers``: the lists of ``Line`` of one sheet, one for each own account and currency, each with all its rows.
    """
    found, closing = defaultdict(dict), 0
    for lines in ledgers:
        for repeats, neighbours in _seconds(lines):
            found[neighbours].update(repeats)
            closing += neighbours is None
    proved = found["before"]
    # Without the balance before it a second that prints its closing balance beside each of several equal
    # postings reads like one posting listed again.
    if closing * CLOSING <= len(proved) + len(found["after"]):
        proved |= found["after"]
        if len(proved) >= SHOWN:
            proved |= found["none"]
    return proved


def _closing(rows):
    """The balances a second may close with, ``rows`` being ``[(line, times)]``: those it reaches more often than
    it leaves, each of them where it moves in a circle."""
    reached = Counter()
    for line, times in rows:
        reached[line.balance] += times
        reached[line.balance - line.change] -= times
    return {balance for balance, more in reached.items() if more > 0} or {line.balance for line, _ in rows}


def _moved(rows):
    return sum(line.change * times for line, times in rows)


def _seconds(lines):
    """``({position: position}, neighbours)`` of each second in which a ledger lists a row again.

    Each count of the rows, from once each to as often as they are listed, is one reading of the second. The one
    whose opening balance was left nearest before it and whose closing balance is taken up nearest after it holds;
    a second that more than one reading fits is not named. ``neighbours``: "before" where the balance before the
    second told, "after" where only the one after it is there, "none" where neither is, and None, with nothing
    repeated, for a second that prints its closing balance beside more than one row.
    """
    if len({line.balance for line in lines if line.balance is not None}) < 2:
        return
    groups = defaultdict(lambda: defaultdict(list))
    for line in lines:
        groups[line.moment][line.cells].append(line)
    seconds, readings = [], {}
    for index, moment in enumerate(sorted(groups)):
        rows = [listed for listed in groups[moment].values() if None not in (listed[0].balance, listed[0].change)]
        seconds.append([(listed[0], 1) for listed in rows])
        moving = [listed[0].balance for listed in rows if listed[0].change]
        if len(moving) != len(set(moving)):
            yield {}, None
        again = [len(listed) > 1 and listed[0].exact and bool(listed[0].change) for listed in rows]
        if any(again) and len(rows) == len(groups[moment]):
            times = [range(1, len(listed) + 1) if more else (len(listed),) for listed, more in zip(rows, again)]
            every = prod(map(len, times)) <= READINGS
            readings[index] = rows, [[(listed[0], count) for listed, count in zip(rows, counts)] for counts in (
                product(*times) if every else (tuple(min(count[-1], max(count[0], most)) for count in times)
                                               for most in range(1, 1 + max(map(len, times)))))], every
    left, before = {}, {}
    for index, rows in enumerate(seconds):
        for number, reading in enumerate(readings[index][1] if index in readings else ()):
            moved = _moved(reading)
            before[index, number] = {balance: left.get(balance - moved) for balance in _closing(reading)}
        left.update(dict.fromkeys(_closing(rows), index) if rows else ())
    taken, found = {}, {}
    for index in range(len(seconds) - 1, -1, -1):
        tried = readings[index][1] if index in readings else [seconds[index]]
        if index in readings:
            found[index] = [max(((opened is not None) + (balance in taken),
                                 (opened if opened is not None else -1) - taken.get(balance, len(seconds)), opened is not None)
                                for balance, opened in before[index, number].items()) for number in range(len(tried))]
        taken.update(dict.fromkeys((line.balance - line.change for line, _ in seconds[index]), index))
        for reading in tried if seconds[index] else ():
            moved = _moved(reading)
            taken.update(dict.fromkeys((balance - moved for balance in _closing(reading)), index))
    for index, (rows, tried, every) in sorted(readings.items()):
        fits = found[index]
        best = [number for number, fit in enumerate(fits) if fit == max(fits)]
        links, _, opened = max(fits)
        if len(best) == 1 and (every or opened):
            chosen, told = best[0], "before"
        elif every and len(best) == len(tried) and not opened and len({line.change > 0 for line, _ in tried[0] if line.change}) == 1:
            # Nothing states the balance before the second, and nothing in it moves the account back.
            chosen, told = 0, "after" if links else "none"
        else:
            continue
        if len({line.change > 0 for line, _ in tried[0] if line.change}) == 1 and any(
                count > 1 for listed, (line, count) in zip(rows, tried[chosen]) if line.change):
            yield {}, None
        yield {line.pos: listed[0].pos for listed, (_, count) in zip(rows, tried[chosen]) for line in listed[count:]}, told
