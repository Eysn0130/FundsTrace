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
# The least shared legs inside one closed stretch, and the least distinct
# balances and counterparties among them, for two exports to be read as one
# ledger by rule (advisor review of 2026-12-16; to
# be calibrated on real originals before the rule is enabled for a release).
COPY_ROWS = 5
COPY_BALANCES = 3
COPY_COUNTERS = 2
# Choices tried beyond one per row when legs of one instant can be ordered in
# several ways; past it the order is left unsettled, which proves nothing
# either way.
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


class _Unsettled(Exception):
    """The orders of one instant's legs were not all tried within ``ORDER_BUDGET``."""


def _posting_order(rows):
    """One order the clocks allow in which ``[(leg, shared)]`` post as one ledger, or None.

    A link that does not close is accepted only between two legs both exports
    hold: that break is in each export already. A leg only one export holds
    must continue from the balance before it and hand its own balance on.
    A closing link is always tried before a break.
    """
    days = {}
    for index, (leg, _) in enumerate(rows):
        days.setdefault(leg.clock[1].date(), []).append(index)
    day_of, dateless, timed, slot, opening = {}, [], [], {}, []
    for number, day in enumerate(sorted(days)):
        members = days[day]
        clocks = sorted({rows[index][0].clock[1] for index in members if not rows[index][0].clock[2]})
        place = {stamp: position for position, stamp in enumerate(clocks)}
        dateless.append([index for index in members if rows[index][0].clock[2]])
        timed.append([[] for _ in clocks])
        opening.append({})
        for index in members:
            day_of[index] = number
            opening[number].setdefault(_before(rows[index][0]), []).append(index)
            if not rows[index][0].clock[2]:
                slot[index] = place[rows[index][0].clock[1]]
                timed[number][slot[index]].append(index)
    # Per day: the legs not yet posted, those of each instant, and the earliest instant still holding one.
    left_in = [len(days[day]) for day in sorted(days)]
    waiting = [[len(members) for members in instants] for instants in timed]
    earliest = [0] * len(left_in)
    used, order, stack, budget, today = [False] * len(rows), [], [], len(rows) + ORDER_BUDGET, 0

    def free(index):
        # A leg written with its time waits for every earlier timed leg of its day; a date-only leg for none.
        return not used[index] and (index not in slot or slot[index] == earliest[today])

    def candidates():
        if order:
            current, shared = rows[order[-1]]
            closing = [index for index in opening[today].get(current.balance, ()) if free(index)]
            if closing or not shared:
                return closing
        instant = timed[today][earliest[today]] if earliest[today] < len(timed[today]) else ()
        return [index for index in (*dateless[today], *instant) if not used[index] and (not order or rows[index][1])]

    def post(index, by):
        used[index] = by > 0
        day = day_of[index]
        left_in[day] -= by
        if index in slot:
            waiting[day][slot[index]] -= by
            if by < 0:
                earliest[day] = min(earliest[day], slot[index])
            while earliest[day] < len(waiting[day]) and not waiting[day][earliest[day]]:
                earliest[day] += 1

    while len(order) < len(rows):
        budget -= 1
        if budget < 0:
            raise _Unsettled
        while not left_in[today]:
            today += 1
        options = candidates()
        while not options:
            if not stack:
                return None
            options = stack.pop()
            undone = order.pop()
            post(undone, -1)
            today = day_of[undone]
        stack.append(options[1:])
        order.append(options[0])
        post(options[0], 1)
    return order


def copies(left, right, *, rows=COPY_ROWS, balances=COPY_BALANCES, counters=COPY_COUNTERS):
    """Whether two exports, under two ledger keys, are one ledger seen twice.

    Read inside the days both exports cover. A leg is shared when both
    exports hold it with serial, clock, direction, amount, balance, currency
    and counterparty equal. ``same`` needs all of: every leg there states a
    serial and no serial repeats inside an export; the two exports, the
    shared legs taken once, post as one ledger (``_posting_order``), so a leg
    one export lacks is a row left out of that export, not a posting of
    another ledger; and one stretch of that order in which every link closes
    holds at least ``rows`` shared legs of a non-zero amount, on at least
    ``balances`` distinct balances, with at least ``counters`` distinct
    counterparties. The count is taken inside one closed stretch because
    shared legs that no link joins prove no common balance: two accounts paid
    by one payer under one batch number show the same rows period after
    period, and the same running totals where neither pays out, yet never the
    same dealings with others. The two legs of one transfer share a serial
    but neither direction nor balance, and never count as shared. The caller
    still applies what no pair of exports can show: names, members paying
    each other and a serial that tells no single leg elsewhere in the case.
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

    def enough(legs):
        legs = [leg for leg in legs if leg.amount]
        return len(legs) >= rows and len({leg.balance for leg in legs}) >= balances

    if not shared:
        return verdict("open", "copy_no_overlap")
    if any(not (leg.serial or "").strip() for leg in (*left, *right)):
        return verdict("open", "copy_without_serial")
    if any(len({leg.serial for leg in side}) != len(side) for side in (left, right)):
        return verdict("open", "copy_serial_repeats")
    if any(leg.balance is None for leg in (*left, *right)):
        return verdict("open", "copy_balance_missing")
    if not enough(held.elements()):
        return verdict("open", "copy_too_few_rows")
    union = [(leg, True) for leg in held.elements()] + [(leg, False) for side in only for leg in side]
    try:
        order = _posting_order(union)
    except _Unsettled:
        return verdict("open", "copy_order_unsettled")
    if order is None:
        return verdict("open", "copy_union_open")
    stretches = [[]]
    for position, index in enumerate(order):
        if position and _before(union[index][0]) != union[order[position - 1]][0].balance:
            stretches.append([])
        if union[index][1]:
            stretches[-1].append(union[index][0])
    stretches = [legs for legs in stretches if enough(legs)]
    if not stretches:
        return verdict("open", "copy_too_few_rows")
    if all(len({leg.counter.strip() for leg in legs if leg.amount} - {""}) < counters for legs in stretches):
        return verdict("open", "copy_one_counterparty")
    return verdict("same")
