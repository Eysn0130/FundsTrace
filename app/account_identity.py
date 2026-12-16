"""Which identifiers name one ledger (``ledger-identity-v1``).

A node of the canvas is one ledger: one running balance. An account number
and a card number are identifiers of it. A ledger may carry several (a
replaced card, rows that write only the card), and one identifier may serve
several ledgers (a card bound to two wallets), so no identifier is taken as
the ledger and two are never joined for standing together or for a shared
name. Two identifiers are one ledger only where the originals exclude the
other reading, that they are two ledgers:

``bridges``
    Inside one table region a run of rows under another identifier (or under
    none) lies between two rows of one identifier, every link closes to the
    cent, and the run moved the balance. Two ledgers would not carry each
    other's movements. The import fills a blank own-identity cell by the same
    function.
``copies``
    Two exports of one ledger under two identifiers: the same legs, and
    everything either export adds fits the one balance chain.

A name only ever keeps identifiers apart. The functions here are pure; they
read no table and write none.
"""
from collections import Counter
from decimal import Decimal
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


class Leg(NamedTuple):
    """One posting as an export of its ledger states it."""
    # The declared transaction serial as written; None or blank where the row has none.
    serial: str | None
    # ``balance_chain.clock`` of the row: (domain, stamp, date only).
    clock: tuple
    # +1 for a credit of the ledger, -1 for a debit.
    direction: int
    amount: Decimal
    balance: Decimal | None
    currency: str
    # The counterparty identifier as written.
    counter: str


class Copies(NamedTuple):
    """Whether two exports are one ledger: ``same`` by rule, else ``open`` with the reason."""
    status: str
    reason: str | None
    shared: int
    only_left: int
    only_right: int


def _before(leg):
    return leg.balance - leg.direction * leg.amount


def _union_closes(rows):
    """Whether ``[(leg, shared)]`` can be posted in one order the clocks allow where every link closes.

    A link that does not close is accepted only between two legs both exports
    hold: that break is in each export already. A leg only one export holds
    must continue from the balance before it and hand its own balance on.
    """
    days = {}
    for index, (leg, _) in enumerate(rows):
        days.setdefault(leg.clock[1].date(), []).append(index)
    pending = [days[day] for day in sorted(days)]
    day_of = {index: number for number, members in enumerate(pending) for index in members}
    left_in = [len(members) for members in pending]
    used, order, stack, budget, today = [False] * len(rows), [], [], len(rows) + ORDER_BUDGET, 0

    def candidates():
        free = [index for index in pending[today] if not used[index]]
        # A leg written with its time waits for every earlier timed leg of its day; a date-only leg for none.
        timed = [rows[index][0].clock[1] for index in free if not rows[index][0].clock[2]]
        earliest = min(timed, default=None)
        allowed = [index for index in free if rows[index][0].clock[2] or rows[index][0].clock[1] == earliest]
        if not order:
            return allowed
        current, shared = rows[order[-1]]
        closing = [index for index in allowed if _before(rows[index][0]) == current.balance]
        return closing or ([index for index in allowed if rows[index][1]] if shared else [])

    while len(order) < len(rows):
        budget -= 1
        if budget < 0:
            return False
        while not left_in[today]:
            today += 1
        options = candidates()
        while not options:
            if not stack:
                return False
            options = stack.pop()
            undone = order.pop()
            used[undone] = False
            today = day_of[undone]
            left_in[today] += 1
        stack.append(options[1:])
        order.append(options[0])
        used[options[0]] = True
        left_in[day_of[options[0]]] -= 1
    return True


def copies(left, right, *, rows=COPY_ROWS, balances=COPY_BALANCES):
    """Whether two exports, under two ledger keys, are one ledger seen twice.

    Read inside the days both exports cover. ``same`` needs all of: every leg
    there states a serial and no serial repeats inside an export; at least
    ``rows`` legs are in both exports with serial, clock, direction, amount,
    balance, currency and counterparty equal, on at least ``balances``
    distinct balances; and the two exports, the shared legs taken once, are
    one closed chain (``_union_closes``), so a leg one export lacks is a row
    left out of that export, not a posting of another ledger. The two legs of
    one transfer share a serial but neither direction nor balance, and never
    count as shared. The caller still applies what no pair of exports can
    show: names, institutions, members paying each other and a serial written
    in the same direction on a third ledger.
    """
    left, right = list(left), list(right)
    if not left or not right:
        return Copies("open", "copy_no_overlap", 0, len(left), len(right))
    if len({leg.clock[0] for leg in (*left, *right)}) != 1:
        return Copies("open", "copy_clock_basis", 0, len(left), len(right))
    first = max(min(leg.clock[1].date() for leg in side) for side in (left, right))
    last = min(max(leg.clock[1].date() for leg in side) for side in (left, right))
    left, right = ([leg for leg in side if first <= leg.clock[1].date() <= last] for side in (left, right))
    held = Counter(left) & Counter(right)
    shared = sum(held.values())
    only = [list((Counter(side) - held).elements()) for side in (left, right)]

    def verdict(status, reason=None):
        return Copies(status, reason, shared, len(only[0]), len(only[1]))

    if not shared:
        return verdict("open", "copy_no_overlap")
    if any(not (leg.serial or "").strip() for leg in (*left, *right)):
        return verdict("open", "copy_without_serial")
    if any(len({leg.serial for leg in side}) != len(side) for side in (left, right)):
        return verdict("open", "copy_serial_repeats")
    if any(leg.balance is None for leg in (*left, *right)):
        return verdict("open", "copy_balance_missing")
    if shared < rows or len({leg.balance for leg in held}) < balances:
        return verdict("open", "copy_too_few_rows")
    union = [(leg, True) for leg in held.elements()] + [(leg, False) for side in only for leg in side]
    if not _union_closes(union):
        return verdict("open", "copy_union_open")
    return verdict("same")
