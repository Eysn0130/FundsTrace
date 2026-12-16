"""Local stand-in for the E line's app/account_identity.py (bridges only).

Copied unchanged from claude/project-thread-plgwvw c75f2df, advisor-approved
on 2026-12-16; replace this file with the E line's module once it is on main.
"""
from typing import NamedTuple

from . import balance_chain

POLICY = "ledger-identity-v1"
# The least shared legs, and the least distinct balances among them, for two
# exports to be read as one ledger by rule (advisor review of 2026-12-16; to
# be calibrated on real originals before the rule is enabled for a release).
COPY_ROWS = 5
COPY_BALANCES = 3
# Choices tried beyond one per row when legs of one instant can be ordered in
# several ways; past it the union is not proved closed.
ORDER_BUDGET = 20_000


class Bridge(NamedTuple):
    """Rows ``start..end`` (physical, inclusive) carried between two rows of ``outer``."""
    start: int
    end: int
    outer: object
    # The run's own key; None where its rows state no own identity.
    inner: object


def bridges(keys, entries):
    """The runs of one table region that the balance chain carries between two rows of another key.

    ``keys[i]`` is the ledger key of physical row ``i`` (None: the row's own
    identity cells are blank) and ``entries[i]`` its ``balance_chain.Entry``.
    A row that cannot be compared (another currency, a reversal, a cancelled
    or unreadable row) is given as ``Entry(None, ())`` and breaks the chain
    where it stands. A run is a maximal stretch of rows under one key. It is
    a bridge when the rows right before and right after it carry the same
    other key, all of them lie in one closed, oriented segment of the region's
    chain, and the run's net movement is not zero: the outer key's next row
    continues from the balance the run left, which a separate ledger would
    not do. A run at the edge of the region, a single crossing and a run that
    nets to zero prove nothing.
    """
    keys, entries = list(keys), list(entries)
    if len(keys) != len(entries):
        raise ValueError("one key per row")
    chain = balance_chain.analyse(entries)
    found, start = [], 0
    for end in range(len(keys)):
        if end + 1 < len(keys) and keys[end + 1] == keys[start]:
            continue
        run, start = (start, end), end + 1
        first, last = run
        if first == 0 or last + 1 >= len(keys):
            continue
        outer = keys[first - 1]
        if outer is None or outer != keys[last + 1] or outer == keys[first]:
            continue
        segment = chain.segment[first - 1]
        if segment is None or any(chain.segment[index] != segment for index in range(first, last + 2)):
            continue
        before, after = ((first - 1, last) if chain.order[first] == "forward" else (last + 1, first))
        if entries[after].balance != entries[before].balance:
            found.append(Bridge(first, last, outer, keys[first]))
    return found
