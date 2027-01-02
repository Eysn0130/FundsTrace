"""Which amount a currency column names where the table writes 原币金额 beside its own amount (F92).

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
whose two figures still differ contradicts the default, and the equal rows where it outnumbers them. A note or
an amount format that names a foreign currency keeps the CNY default from an account.

The functions here are pure. The caller reads the cells and records the result.
"""
from collections.abc import Iterable
from decimal import Decimal
from typing import NamedTuple

POLICY = "original-currency-v1"
ACCOUNT, ORIGINAL, OPEN = "account", "original", "open"
# A balance chain says which column moved where the winner closes at least this many
# steps and half of those it could, and the other column next to none of the rows
# where the two differ.
MIN_STEPS = 3
# Fewer suffice where not one of them fails.
MIN_WHOLE = 2
STRAY = 20


class Row(NamedTuple):
    """One data row: amounts without a sign, None where not given or not read.

    ``currency`` is what the currency cell writes, "" where blank. ``card`` tells
    apart the cards of one account, which may or may not run balances of their own.
    ``unread``: 原币金额 holds something no amount is read from."""
    amount: Decimal | None
    original: Decimal | None
    currency: str
    balance: Decimal | None
    own: str
    stated: str = ""
    card: str = ""
    unread: bool = False

    @property
    def differs(self):
        return bool(self.amount) and bool(self.original) and self.amount != self.original

    @property
    def tells(self):
        """Whether a balance moved by one of the two says which: they differ, or 原币金额 is not read."""
        return self.differs or bool(self.amount) and self.unread


class Meaning(NamedTuple):
    """What one own account's amount column holds, and the account's currency with where it comes from.

    ``currency`` is None for an account whose currency is contradicted. ``converted``: the
    currencies whose rows show another figure, which the account's therefore is not."""
    kind: str
    currency: str | None = None
    source: str = ""
    converted: frozenset = frozenset()


class _Closed(NamedTuple):
    differing: int = 0
    steps: int = 0
    checked: int = 0
    differing_checked: int = 0


NAMED, STATED, EQUAL, DEFAULT = "named", "stated", "equal", "default"


def _closed(rows, figure, keys):
    """How many rows the balance moved by exactly ``figure``, in the grouping and order that close more."""
    best = _Closed()
    for key in keys:
        books = {}
        for row in rows:
            books.setdefault(key(row), []).append(row)
        for backwards in (False, True):
            steps = checked = differing = differing_checked = 0
            for book in books.values():
                for before, row in zip(book[1:], book) if backwards else zip(book, book[1:]):
                    amount = figure(row)
                    if not amount or row.balance is None or before.balance is None:
                        continue
                    closes = abs(row.balance - before.balance) == amount
                    checked, steps = checked + 1, steps + closes
                    differing_checked, differing = differing_checked + row.tells, differing + (closes and row.tells)
            best = max(best, _Closed(differing, steps, checked, differing_checked))
    return best


def _moved(winner, other):
    enough = (winner.steps >= MIN_STEPS and 2 * winner.steps >= winner.checked
              or winner.steps == winner.checked >= MIN_WHOLE)
    return (enough and winner.differing >= 1 and 2 * winner.differing >= winner.differing_checked
            and STRAY * other.differing <= winner.differing)


def _currency(rows, declared):
    """(currency, source) of one own account; the currency is None where its rows contradict every reading of it."""
    stated = {row.stated for row in rows if row.stated} or ({declared} if declared else set())
    if stated:
        return (stated.pop() if len(stated) == 1 else None), STATED
    same = [row.currency or "CNY" for row in rows if row.amount and row.amount == row.original]
    equal = set(same)
    if len(equal) > 1:
        return None, EQUAL
    found, source = (equal.pop(), EQUAL) if equal else ("CNY", DEFAULT)
    # A charge added to an amount in the account's own currency is no conversion: a few such rows
    # leave what the equal ones show. The CNY default has nothing to stand on beside one.
    against = sum(row.differs and row.currency in ("", found) for row in rows)
    return None if against > len(same) else found, source


def _account(rows, named, declared):
    if named:
        return Meaning(ACCOUNT, named, NAMED)
    own = _closed(rows, lambda row: row.amount, (lambda row: "", lambda row: row.card))
    original = _closed(rows, lambda row: row.original, (lambda row: row.currency, lambda row: (row.currency, row.card)))
    if _moved(original, own):
        return Meaning(ORIGINAL)
    if not _moved(own, original):
        return Meaning(OPEN)
    return Meaning(ACCOUNT, *_currency(rows, declared), frozenset(row.currency for row in rows if row.differs))


def meanings(rows: Iterable[Row], *, named="", declared=None) -> dict[str, Meaning]:
    """What the region's own amount column holds, for each own account by itself: one never speaks for another.

    ``named``: the currency its heading states. ``declared``: the one stated above the table for the account.
    """
    accounts = {}
    for row in rows:
        accounts.setdefault(row.own, []).append(row)
    return {own: _account(members, named, declared) for own, members in accounts.items()}
