"""Which amount a currency column names where the table writes 原币金额 beside its own amount (F87).

Coordinator's ruling of 2026-12-24: a 币种 beside 原币金额 is the currency of 原币金额,
and the two are read as written. It says nothing of 变动金额, 本次发生额, 交易金额 or an
income or expense column of the same row:

- the same figure in both columns is one amount, in that currency;
- where they differ, the running balance says which of the two moved: the column's
  own amount, in the account's currency, or 原币金额 in the currency beside it;
- where no balance says so, 原币金额 and its currency are taken and the row is asked;
- a heading that states its own currency (人民币金额, 交易金额(人民币)) is read in it.

An account's currency is the one it states, else the one its equal rows are written
in (an amount converted into the account's currency is unchanged only there), else
CNY as everywhere no currency is written. A row whose currency is the account's and
whose two figures still differ contradicts the last two: nothing is proved then.

The functions here are pure. The caller reads the cells and records the result.
"""
from collections.abc import Iterable, Mapping
from decimal import Decimal
from typing import NamedTuple

POLICY = "original-currency-v1"
ACCOUNT, ORIGINAL, OPEN = "account", "original", "open"
# A balance chain says which column moved where the winner closes at least this many
# steps and half of those it could, and the other column next to none of the rows
# where the two differ.
MIN_STEPS = 3
STRAY = 20


class Row(NamedTuple):
    """One data row: amounts without a sign, None where not given or not read."""
    amount: Decimal | None
    original: Decimal | None
    currency: str
    balance: Decimal | None
    own: tuple
    stated: str = ""

    @property
    def differs(self):
        return bool(self.amount) and bool(self.original) and self.amount != self.original


class Meaning(NamedTuple):
    """What the region's own amount column holds, and the currency of each own account in it.

    ``currencies`` holds None for an account whose currency is contradicted."""
    kind: str
    currencies: Mapping[tuple, str | None]


class _Closed(NamedTuple):
    steps: int = 0
    checked: int = 0
    differing: int = 0
    differing_checked: int = 0


def _closed(books, figure):
    """How many rows the balance moved by exactly ``figure``, read in the order that closes more."""
    best = _Closed()
    for backwards in (False, True):
        steps = checked = differing = differing_checked = 0
        for book in books:
            for before, row in zip(book, book[1:]) if not backwards else zip(book[1:], book):
                amount = figure(row)
                if not amount or row.balance is None or before.balance is None:
                    continue
                closes = abs(row.balance - before.balance) == amount
                checked, steps = checked + 1, steps + closes
                differing_checked, differing = differing_checked + row.differs, differing + (closes and row.differs)
        best = max(best, _Closed(steps, checked, differing, differing_checked))
    return best


def _moved(winner, other):
    return (winner.steps >= MIN_STEPS and 2 * winner.steps >= winner.checked
            and winner.differing >= 1 and 2 * winner.differing >= winner.differing_checked
            and STRAY * other.differing <= winner.differing)


def _books(rows, key):
    books = {}
    for row in rows:
        books.setdefault(key(row), []).append(row)
    return books.values()


def _currency(rows, declared, default):
    """The currency of one own account, or None where its rows contradict every reading of it."""
    stated = {row.stated for row in rows if row.stated} or ({declared} if declared else set())
    if stated:
        return stated.pop() if len(stated) == 1 else None
    equal = {row.currency for row in rows if row.amount and row.amount == row.original and row.currency}
    if len(equal) > 1:
        return None
    found = equal.pop() if equal else default
    return None if any(row.differs and row.currency in ("", found) for row in rows) else found


def meaning(rows: Iterable[Row], *, named="", declared=None, default="CNY") -> Meaning | None:
    """What a region's own amount column holds, or None where it never differs from 原币金额.

    ``named``: the currency its heading states. ``declared``: the one stated above the
    table for the account. ``default``: the one taken where none is written, None where
    a note names a foreign currency.
    """
    rows = list(rows)
    if not any(row.differs for row in rows):
        return None
    if named:
        return Meaning(ACCOUNT, {row.own: named for row in rows})
    own = _closed(_books(rows, lambda row: row.own), lambda row: row.amount)
    original = _closed(_books(rows, lambda row: (row.own, row.currency)), lambda row: row.original)
    if _moved(original, own):
        return Meaning(ORIGINAL, {})
    if not _moved(own, original):
        return Meaning(OPEN, {})
    accounts = {}
    for row in rows:
        accounts.setdefault(row.own, []).append(row)
    return Meaning(ACCOUNT, {key: _currency(members, declared, default) for key, members in accounts.items()})
