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

``placed``
    A card that rows write beside two accounts is a medium of several
    ledgers and is joined to none. A record that writes only the card is one
    ledger's all the same: the one that states the same posting, or whose
    balance the record carries from one of its rows to the next.

A name only ever keeps identifiers apart. ``bridges``, ``copies`` and
``placed`` are pure. ``refresh`` reads a case with them and stores what it
finds in derived tables: the identities, every coinciding pair with its
verdict or the reason no rule joins it, the ledger of each record under a
shared card, and the records that state one leg more than once.
"""
from bisect import bisect_left
from collections import Counter
from contextlib import nullcontext
from decimal import Decimal
import os
import re
import threading
from typing import NamedTuple
import unicodedata

from . import balance_chain, counterparty

POLICY = "ledger-identity-v1"


class Bar(NamedTuple):
    """What the shared legs inside one closed stretch must show for two exports to be one ledger by rule."""
    # Legs whose time is written to the second.
    rows: int
    # Or legs counted also where the time is coarser but the balances leave the leg one place in its day.
    placed_rows: int
    balances: int
    counters: int
    # Legs in each direction, distinct dates and distinct amounts.
    each_way: int
    days: int
    amounts: int


# Advisor reviews of 2026-12-16, to be calibrated on real originals before
# the rule reads for a release. The coincidence has to be one that two
# scripted accounts do not show: long, to the second, across days, amounts
# and counterparties, both ways. A serial does not lower it: real ledgers
# leave it off some rows and repeat it on others, and a batch number stands
# once on each payee's ledger. Serials only ever speak against a pair.
BAR = Bar(rows=50, placed_rows=100, balances=20, counters=5, each_way=5, days=7, amounts=5)
# The lower bar of a small ledger (advisor, 2026-12-16), where the two exports are the same throughout
# the days both cover: neither holds a leg the other lacks or writes another way, and every link of
# the one chain closes. Read only once the known pairs of two ledgers are measured again to share no leg.
WHOLE = Bar(rows=20, placed_rows=40, balances=10, counters=5, each_way=3, days=3, amounts=5)
# Equal legs under two numbers, as a share of the legs the two exports can be compared on, above which
# they are no stray difference of writing but two numberings of two ledgers.
TWIN_SHARE = Decimal("0.01")
# The days by which two exports may date one posting apart (a value date and a booking date).
DATE_SHIFT = 1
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
    # The counterparty identifier as written; blank where the cell names none (counterparty.given).
    counter: str
    # Whether the original writes this time to the second (False: a date, or a whole minute).
    to_second: bool = True


class Copies(NamedTuple):
    """Whether two exports are one ledger: ``same`` by rule, else ``open`` with the reason."""
    status: str
    reason: str | None
    shared: int
    only_left: int
    only_right: int
    # Counts only, for calibration: legs numbered alike and twins, what a serial differs in, what the
    # longest closed stretch shows of the bar, and legs that differ between the exports in one thing.
    detail: str = ""
    # Where the same: the legs ``(left, right, aside)`` that are one posting though the exports do not
    # write them alike (two numbers, something left out on one side, dates a day apart). ``aside`` is the
    # side whose time the one chain was not read by, or None where both write one time.
    paired: tuple = ()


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


def _serial(leg):
    return (leg.serial or "").strip()


def _shown(legs):
    """What legs of an amount show of each thing a ``Bar`` asks."""
    legs = [leg for leg in legs if leg.amount]
    return {"rows": len(legs), "balances": len({leg.balance for leg in legs}),
            "counters": len({leg.counter.strip() for leg in legs} - {""}),
            "each_way": min(sum(leg.direction == way for leg in legs) for way in (1, -1)),
            "days": len({leg.clock[1].date() for leg in legs}), "amounts": len({leg.amount for leg in legs})}


def _to_second(leg):
    return leg.to_second and not leg.clock[2]


def _one_writing(one, other):
    """Whether two legs may be one posting written two ways: the same movement to the same balance on
    one day, and whatever else differs is only left out on one side (a time of day, its seconds, the
    serial, the counterparty). Two serials, two counterparties or two times to the second are two legs."""
    if (one.direction, one.amount, one.balance, one.currency, one.clock[0], one.clock[1].date()) != (
            other.direction, other.amount, other.balance, other.currency, other.clock[0], other.clock[1].date()):
        return False
    for ours, theirs in ((_serial(one), _serial(other)), (one.counter.strip(), other.counter.strip())):
        if ours and theirs and ours != theirs:
            return False
    if one.clock[2] or other.clock[2]:
        return True
    if one.to_second and other.to_second:
        return one.clock[1] == other.clock[1]
    return one.clock[1].replace(second=0, microsecond=0) == other.clock[1].replace(second=0, microsecond=0)


def _undated(leg):
    return leg._replace(clock=(leg.clock[0], leg.clock[1].time(), leg.clock[2]))


def _one_dating(one, other):
    """Whether two legs may be one posting two exports date apart: all equal, the time of day and the
    balance too, on days up to ``DATE_SHIFT`` apart."""
    return _undated(one) == _undated(other) and 0 < abs((one.clock[1].date() - other.clock[1].date()).days) <= DATE_SHIFT


def _fuller(one, other):
    """The leg that states the most of one posting written two ways."""
    clock = min((one, other), key=lambda leg: (leg.clock[2], not leg.to_second))
    return clock._replace(serial=one.serial or other.serial, counter=one.counter.strip() or other.counter)


def copies(left, right, *, bar=BAR, whole=WHOLE):
    """Whether two exports, under two ledger keys, are one ledger seen twice.

    A leg is shared when both exports hold it with serial, clock, direction,
    amount, balance, currency and counterparty equal; shared legs are read
    inside the days both exports cover. ``same`` needs all of:

    - The two exports, the shared legs taken once, post as one ledger
      (``_posting_order``), so a leg one export lacks is a row left out of
      that export, not a posting of another ledger. A posting the two
      exports write two ways (``_one_writing``: one leaves out the time of
      day, the seconds, the serial or the counterparty) is taken once too,
      and is not counted towards the bar. So is a posting the two exports
      date up to ``DATE_SHIFT`` days apart with all else equal, the time of
      day and the balance included (interest dated by its value day in one
      export and its booking day in the other). Both readings apply only
      where the legs cannot stand as two postings of one ledger.
    - One stretch of that order in which every link closes holds shared legs
      that meet ``bar``, counting legs of an amount whose time is written to
      the second; or, under the higher count ``placed_rows``, also legs with a
      coarser time that the balances leave one place in their day. The count
      is taken inside one closed stretch because
      shared legs that no link joins prove no common balance: two accounts
      paid by one payer under one batch number show the same rows period
      after period, and the same running totals where neither pays out, yet
      never the same dealings with many others.
    - No serial speaks against it. A serial is read leg by leg and only
      where it stands on one leg of its export (a leg without one, or under a
      number its ledger repeats, as a batch number, a reversal or a fee
      under the number of its posting, is no reason either way). One such
      number on a leg of each export, in one direction, with anything else
      different, is one number on two postings (``copy_serial_differs``; in
      opposite directions they are the two legs of a transfer, which the
      caller reads). Two legs equal in all but such a number are compared
      as legs without one: a ledger holds no two postings of one instant and
      amount that leave one balance, so a stray one is a number written two
      ways. More than ``TWIN_SHARE`` of the comparable legs refuses the pair
      (``copy_twin_serials``), and where no leg is numbered alike the two
      exports are two numberings, left to a later judgement
      (``copy_two_numberings``).

    - Or, for a small ledger: the two exports are the same throughout the
      days both cover (no leg only one holds, none written or dated two
      ways), all of it is one closed stretch, and it meets the lower bar
      ``whole``. The detail then ends in ``bar=whole``.

    The caller still applies what no pair of exports can show: names,
    members paying each other and another ledger that posts to each of the
    two. An ``open`` reason names what stood against the
    pair or what the longest stretch lacked (``copy_short_<what>``).
    """
    left, right = list(left), list(right)
    if not left or not right:
        return Copies("open", "copy_no_overlap", 0, len(left), len(right))
    if len({leg.clock[0] for leg in (*left, *right)}) != 1:
        return Copies("open", "copy_clock_basis", 0, len(left), len(right))
    alone = [{leg for leg in side if _serial(leg) and written[_serial(leg)] == 1}
             for side in (left, right) for written in [Counter(map(_serial, side))]]
    ours = {_serial(leg): leg for leg in alone[0]}
    differing = [(ours[_serial(leg)], leg) for leg in alone[1] if _serial(leg) in ours
                 and ours[_serial(leg)] != leg and ours[_serial(leg)].direction == leg.direction
                 and not _one_writing(ours[_serial(leg)], leg) and not _one_dating(ours[_serial(leg)], leg)]
    first = max(min(leg.clock[1].date() for leg in side) for side in (left, right))
    last = min(max(leg.clock[1].date() for leg in side) for side in (left, right))
    left, right = ([leg for leg in side if first <= leg.clock[1].date() <= last] for side in (left, right))
    held = Counter(left) & Counter(right)
    shared = sum(held.values())
    numbered = sum(count for leg, count in held.items() if leg in alone[0] and leg in alone[1])
    only = [list((Counter(side) - held).elements()) for side in (left, right)]
    # Equal legs under two numbers, each the only leg of its number: one posting cannot be told from
    # the other by anything but the number, and one ledger holds no two postings of one instant and
    # amount that leave one balance. They are compared as legs without a number.
    unnumbered, twins, as_one = {}, [], []
    for leg in only[1]:
        if leg in alone[1]:
            unnumbered.setdefault(leg._replace(serial=None), []).append(leg)
    for leg in list(only[0]):
        if leg in alone[0] and (theirs := unnumbered.get(leg._replace(serial=None))):
            only[0].remove(leg)
            only[1].remove(other := theirs.pop())
            twins.append(leg._replace(serial=None))
            as_one.append((leg, other, None))
    # Postings the two exports write two ways, paired one to one on the movement and the day.
    slots, written, rewritten = {}, [], []
    for leg in only[1]:
        slots.setdefault((leg.clock[1].date(), leg.direction, leg.amount, leg.balance), []).append(leg)
    for leg in list(only[0]):
        theirs = slots.get((leg.clock[1].date(), leg.direction, leg.amount, leg.balance), ())
        if leg.balance is not None and (other := next((other for other in theirs if _one_writing(leg, other)), None)):
            theirs.remove(other)
            only[0].remove(leg)
            only[1].remove(other)
            written.append(_fuller(leg, other))
            rewritten.append((leg, other, int((leg.clock[2], not leg.to_second) <= (other.clock[2], not other.to_second))))
    # Postings the two exports date a day apart, all else equal: the leg as each export dates it.
    undated, shifted = {}, []
    for leg in only[1]:
        undated.setdefault(_undated(leg), []).append(leg)
    for leg in list(only[0]):
        theirs = undated.get(_undated(leg), ())
        if leg.balance is not None and (other := next((other for other in theirs if _one_dating(leg, other)), None)):
            theirs.remove(other)
            only[0].remove(leg)
            only[1].remove(other)
            shifted.append((leg, other))

    def verdict(status, reason=None, legs=None, placed=(), by="", dated=None):
        detail = f"numbered={numbered} twins={len(twins)} two_ways={len(written)} shifted={len(shifted)} only={len(only[0])}/{len(only[1])}"
        if differing:
            fields = Counter(name for pair in differing for name, one, other in zip(Leg._fields, *pair) if one != other)
            detail += " differs " + " ".join(f"{name}={count}" for name, count in sorted(fields.items()))
        if legs is not None:
            detail += " " + " ".join(f"{name}={count}" for name, count in _shown(filter(_to_second, legs)).items())
            detail += f" coarse={sum(not _to_second(leg) for leg in legs if leg.amount)} placed={len(placed)}"
        # Legs one export holds that the other holds with a single thing written differently.
        near = {name: sum((Counter(leg._replace(**{name: None}, to_second=name != "clock" and leg.to_second)
                                   for leg in only[0])
                           & Counter(leg._replace(**{name: None}, to_second=name != "clock" and leg.to_second)
                                     for leg in only[1])).values())
                for name in Leg._fields[:-1] if only[0] and only[1]}
        if any(near.values()):
            detail += " near " + " ".join(f"{name}={count}" for name, count in near.items() if count)
        # A posting written two ways is one in every reading; one dated a day apart is one where the
        # chain is read under the dates of the side ``dated``, and two postings where it stands twice.
        return Copies(status, reason, shared, len(only[0]), len(only[1]), detail + by,
                      (*as_one, *rewritten, *(() if dated is None else ((*pair, 1 - dated) for pair in shifted))
                       ) if status == "same" else ())

    def short(legs, placed, bar=bar):
        """What a stretch lacks of the bar, or None: on its legs to the second, or with the placed ones
        under the higher count."""
        strict = _shown(filter(_to_second, legs))
        lacking = next(("copy_short_" + name for name in strict if strict[name] < getattr(bar, name)), None)
        wide = _shown([leg for leg in legs if _to_second(leg) or leg in placed])
        if lacking and wide["rows"] >= bar.placed_rows and all(wide[name] >= getattr(bar, name) for name in wide):
            return None
        return lacking

    if differing:
        return verdict("open", "copy_serial_differs")
    if twins and not numbered:
        return verdict("open", "copy_two_numberings")
    if len(twins) > TWIN_SHARE * (shared + len(twins)):
        return verdict("open", "copy_twin_serials")
    if not shared:
        return verdict("open", "copy_no_overlap")
    if any(leg.balance is None for leg in (*left, *right)):
        return verdict("open", "copy_balance_missing")
    alike = [*held.elements(), *twins]
    # The same throughout: the lower bar may hold where the higher does not.
    throughout = whole is not None and not (only[0] or only[1] or written or shifted)
    # Where neither holds, what the lower one lacks is what the pair lacks.
    reason = short(alike, set(alike))
    if reason and throughout:
        reason = short(alike, set(alike), whole)
    if reason:
        return verdict("open", reason, alike)
    rest = [(leg, 2) for leg in alike] + [(leg, 0) for side in only for leg in side]
    # First as the exports state them: legs that can stand as two postings of one ledger are two. Then
    # each posting written or dated two ways taken once, under either of its dates.
    readings = [rest + [(leg, 0) for leg in (*written, *(leg for pair in shifted for leg in pair))]] + [
        rest + [(leg, 1) for leg in written] + [(pair[side], 1) for pair in shifted]
        for side in ((0, 1) if shifted else (0,)) if written or shifted]

    def stretch(union, order, dated):
        """The verdict on the longest closed stretch of one reading, or on one that meets the bar."""
        # A leg not written to the second has one place in its day where no other leg of that day starts
        # from the balance it starts from or leaves the balance it leaves: the links around it fix it.
        starts, ends = (Counter((leg.clock[1].date(), balance(leg)) for leg, _ in union)
                        for balance in (_before, lambda leg: leg.balance))
        placed = {leg for leg, kind in union if kind == 2 and not _to_second(leg)
                  and starts[(leg.clock[1].date(), _before(leg))] == ends[(leg.clock[1].date(), leg.balance)] == 1}
        stretches = []
        for position, index in enumerate(order):
            if not position or _before(union[index][0]) != union[order[position - 1]][0].balance:
                stretches.append([])
            if union[index][1] == 2:
                stretches[-1].append(union[index][0])
        stretches.sort(key=len, reverse=True)
        reasons = [short(legs, placed) for legs in stretches]
        met = reasons.index(None) if None in reasons else 0
        if reasons[met] and throughout:
            lower = short(stretches[0], placed, whole)
            if lower or len(stretches) == 1:
                return verdict("open" if lower else "same", lower, stretches[0], placed & set(stretches[0]),
                               "" if lower else " bar=whole", dated)
        return verdict("open" if reasons[met] else "same", reasons[met], stretches[met], placed & set(stretches[met]),
                       dated=dated)

    found = None
    for position, union in enumerate(readings):
        try:
            order = _posting_order(union)
        except _Unsettled:
            return found or verdict("open", "copy_order_unsettled")
        if order is None:
            continue
        latest = stretch(union, order, position - 1 if position else None)
        # The dates of either export may be the ones the balances follow: the reading that meets the bar.
        if not position or latest.status == "same":
            return latest
        found = found or latest
    return found or verdict("open", "copy_union_open")


# ---------------------------------------------------------------------------
# Records under a card that rows write beside two accounts (one card, several
# ledgers): each is placed on its own evidence, a record at a time.

ROW_COINCIDES, ROW_CARRIED = "row_coincides", "row_carried"


class Place(NamedTuple):
    """Where a record that writes only a shared card stands."""
    # The ledger the record belongs to; None where it stays under the card.
    ledger: object
    # ``row_coincides`` or ``row_carried``; else why no rule places it.
    basis: str


def _posting(leg):
    return leg.serial, leg.clock, leg.direction, leg.amount, leg.balance, leg.currency


def _may_precede(one, other):
    """Whether a row may stand at or before another: a time written to the day stands anywhere in it."""
    return one[1] <= other[1] or other[2] and one[1].date() == other[1].date()


def placed(rows, ledgers):
    """The ledger of each leg stated under a shared card: one ``Place`` a leg.

    ``rows`` are the legs of the records that write only the card (None: a
    record whose time or direction is not read). ``ledgers`` maps each
    account that rows write beside the card to the legs of its own ledger.

    - ``row_coincides``: one of the ledgers, and no other, states the same
      posting (serial, instant, direction, amount, balance). The record is
      another observation of that leg.
    - ``row_carried``: between two instants of one ledger whose balances do
      not meet, the records run from the balance the first left to the
      balance the second starts from, each from the balance of the one
      before, and no other record could take a place in the run. Both ends
      close, so the ledger moved by them and they are its own.

    A record that two of the ledgers would hold, or that two runs would
    take, is placed on neither (``card_row_two_places``). A zero amount and
    a leg without a balance take no part (``card_row_not_read``). Where one
    ledger holds the posting under another serial, or with the serial
    written on one side only, the record is not placed and says so
    (``card_row_serial_differs``, ``card_row_serial_unwritten``). Everything
    else stays under the card (``card_row_unplaced``).
    """
    stated = {}
    for key, legs in ledgers.items():
        slots = stated[key] = {}
        for leg in legs:
            slots.setdefault(_posting(leg)[1:], set()).add(leg.serial)
    places, waiting = [Place(None, "card_row_unplaced")] * len(rows), {}
    for index, leg in enumerate(rows):
        if leg is None or not leg.amount or leg.balance is None:
            places[index] = Place(None, "card_row_not_read")
            continue
        holding = [(key, slots[_posting(leg)[1:]]) for key, slots in stated.items() if _posting(leg)[1:] in slots]
        if len(holding) > 1:
            places[index] = Place(None, "card_row_two_places")
        elif holding and leg.serial in holding[0][1]:
            places[index] = Place(holding[0][0], ROW_COINCIDES)
        elif holding:
            places[index] = Place(None, "card_row_serial_differs" if leg.serial and None not in holding[0][1]
                                  else "card_row_serial_unwritten")
        else:
            waiting.setdefault((leg.currency, leg.clock[0], _before(leg)), []).append(index)
    runs = []
    for key, legs in ledgers.items():
        # The balances the legs of each instant leave and start from.
        instants = {}
        for leg in legs:
            ends, starts = instants.setdefault((leg.currency, leg.clock), (set(), set()))
            ends.add(leg.balance)
            starts.add(None if leg.balance is None else _before(leg))
        ordered = sorted(instants)
        for left, right in zip(ordered, ordered[1:]):
            if (left[0], left[1][0]) != (right[0], right[1][0]) or None in instants[left][0] | instants[right][0]:
                continue
            left_open, target = instants[left][0] - instants[left][1], instants[right][1] - instants[right][0]
            if len(left_open) != 1 or len(target) != 1 or left_open == target:
                continue
            (balance,), (target,), run, clock = left_open, target, [], left[1]
            while run is not None and balance != target:
                following = [index for index in waiting.get((left[0], clock[0], balance), ()) if index not in run
                             and _may_precede(clock, rows[index].clock) and _may_precede(rows[index].clock, right[1])]
                if len(following) != 1:
                    run = None
                else:
                    run.append(following[0])
                    balance, clock = rows[following[0]].balance, rows[following[0]].clock
            if run:
                runs.append((key, run))
    taken = Counter(index for _, run in runs for index in run)
    for key, run in runs:
        place = Place(key, ROW_CARRIED) if all(taken[index] == 1 for index in run) else Place(None, "card_row_two_places")
        for index in run:
            places[index] = place
    return places


# ---------------------------------------------------------------------------
# The case reading. The tables are derived. While nothing reads them they are
# written only where the switch asks for it (enabled), after each write of the
# case and in a transaction of their own (read_later), so that reading them
# cannot fail an import.

# What speaks against two keys being one ledger, beyond their not being proved one: a class holding
# such a pair is dissolved.
CLASHES = frozenset({"copy_union_open", "copy_serial_differs", "copy_twin_serials", "names_differ", "members_transact",
                     "counter_posts_twice"})
# A leg that more ledgers than this state alike is a batch leg (one payer, one
# number, many payees): its ledgers are not compared for it.
PAIR_FAN = 16

_OWN = """select id,self_account k,raw_self_account raw_k,coalesce(trim(trade_no),'') serial,trade_time,trade_time_utc,
        amount,currency,balance,
        case when payee_account=self_account and payer_account<>self_account then 1
             when payer_account=self_account and payee_account<>self_account then -1 end dir,
        coalesce(case when payee_account=self_account then raw_payer_account else raw_payee_account end,'') counter,
        trim(coalesce(self_name,'')) own_name
    from effective_flows where case_id=? and coalesce(self_account,'')<>''"""
# What makes two records one leg, and a compact key of it for the first pass over a case.
_LEG = "serial,trade_time,trade_time_utc,amount,currency,balance,dir,counter"
_COUNTED = "trade_time is not null and balance is not null and amount>0 and dir is not null"


# ---------------------------------------------------------------------------
# What the case holds against two keys whose exports read as one ledger.

_BRACKETED = re.compile(r"[(\[{（【〔]([^)\]}）】〕]*)[)\]}）】〕]")


def holder(name):
    """A holder name as compared, ``(name, notes)``: width and case folded and without spaces, the
    bracketed notes apart from the rest."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "")).casefold()
    return _BRACKETED.sub("", text), "".join(_BRACKETED.findall(text))


def _may_be(one, other):
    """Whether two compared names can be one name.

    ``*`` in a masked name stands for any text. A bracketed note one side
    alone writes is writing (a card kind, a branch); two notes that differ
    are two holders, as two branches of one company are.
    """
    (one, noted), (other, also) = one, other
    if noted and also and noted != also:
        return False
    if one == other or "*" in one and "*" in other:
        return True
    masked, plain = (one, other) if "*" in one else (other, one)
    return "*" in masked and re.fullmatch(".*".join(map(re.escape, masked.split("*"))), plain) is not None


def names_apart(left, right):
    """Whether two keys are held under names none of which can be one name.

    Each side is the set of names its exports write. Two keys are apart only
    where both state a name and no name of one can be a name of the other.
    """
    left, right = ({found for found in map(holder, side) if found[0]} for side in (left, right))
    return bool(left and right) and not any(_may_be(ours, theirs) for ours in left for theirs in right)


def _slot(stamp, utc, amount, balance):
    return balance_chain.clock(stamp, utc), amount, balance


def transfers_apart(between, legs, unread, left, right):
    """Whether a record of the case moves money between two keys as between two ledgers.

    ``between`` holds the records with one key at each end. A transfer
    between two ledgers is a debit on one and a credit on the other, each on
    its own balance. A record both exports hold as one leg, in one direction
    on one balance, is a posting of one ledger that names itself as its
    counterparty: an own transfer, an interest or fee row. Where the other
    export holds that instant, amount and balance with both ends under its
    own key, the direction is not written there and the leg is the same.
    """
    for key, stamp, utc, amount, balance, direction in between:
        other = right if key == left else left
        slot = _slot(stamp, utc, amount, balance) if stamp is not None else None
        if key not in (left, right) or slot is None or balance is None or not (
                (*slot, direction) in legs.get(other, ()) or slot in unread.get(other, ())):
            return True
    return False


def posted_apart(posted, left, right):
    """Whether another ledger posts to two keys what they hold as fewer legs.

    ``posted`` holds, a ledger and direction of the case at a time, the
    postings it writes under one number to each key, ``{key: [(time, amount,
    balance)]}``; ``left`` and ``right`` how many legs each key holds under
    that number. One ledger exported twice holds every such posting in each
    export; two ledgers hold their own each. So more postings than the
    fuller export holds legs are postings to two ledgers. Postings equal to
    the balance are one posting the ledger's exports write twice; without a
    balance each record is one.
    """
    for named in posted:
        if all(named.get(key) for key in (left[0], right[0])):
            legs = named[left[0]] + named[right[0]]
            if len({leg for leg in legs if leg[2] is not None}) + sum(leg[2] is None for leg in legs) > max(
                    left[1], right[1]):
                return True
    return False


def _leg(row):
    stamp = row["trade_time_utc"] or row["trade_time"]
    # A time on the full minute is not told from a whole minute here: it is not counted as to the second.
    return Leg(row["serial"] or None, balance_chain.clock(stamp, row["trade_time_utc"] is not None),
               row["dir"], row["amount"], row["balance"], row["currency"],
               row["counter"] if counterparty.given(row["counter"]) else "", bool(stamp.second or stamp.microsecond))


def _coinciding(case_id):
    """``{(left, right): records}``: the pairs of ledger keys that state a leg alike.

    Two passes over the case's own records and no join of the case with
    itself: the first keeps a hash of each leg that two keys state, the
    second reads those legs. No pair of keys is compared otherwise.
    """
    from . import db
    pairs = Counter()
    for row in db.q_raw(f"""with own as not materialized (select * from ({_OWN}) where {_COUNTED}),
            twice as (select hash({_LEG}) h from own group by h having min(hash(k))<>max(hash(k)))
        select ks,count(*) shared from (
            select list(distinct k order by k) ks from own where hash({_LEG}) in (select h from twice)
            group by {_LEG} having count(distinct k)>1)
        group by ks""", [case_id]):
        if len(row["ks"]) <= PAIR_FAN:
            for position, left in enumerate(row["ks"]):
                for right in row["ks"][position + 1:]:
                    pairs[(left, right)] += row["shared"]
    return pairs


def _joined(case_id):
    """``({member: (ledger, basis)}, {(left, right): (verdict, records, detail)}, [(flow, flow, aside)])``:
    the keys two exports prove one ledger, every coinciding pair with ``same`` or the reason no rule
    joins it, and the records of joined keys that are one posting the exports do not write alike, with
    the one of the two whose time the ledger is not read by (or None)."""
    from . import db
    pairs = _coinciding(case_id)
    if not pairs:
        return {}, {}, []
    parent = {}

    def find(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    for left, right in pairs:
        parent[find(left)] = find(right)
    keys = sorted(parent)
    parts = {root: number for number, root in enumerate(sorted({find(key) for key in keys}))}
    cards = {row["own_card"] for row in db.q_raw(
        "select distinct own_card from flow_source_cards where case_id=? and own_card in (select unnest(?::varchar[]))",
        [case_id, keys])}
    between = {}
    for row in db.q_raw(
            """select payer_account,payee_account,self_account,trade_time,trade_time_utc,amount,balance,
                 case when payee_account=self_account then 1 else -1 end dir from effective_flows where case_id=?
                 and payer_account in (select unnest(?::varchar[])) and payee_account in (select unnest(?::varchar[]))
                 and payer_account<>payee_account""", [case_id, keys, keys]):
        between.setdefault(frozenset((row["payer_account"], row["payee_account"])), []).append((
            row["self_account"], row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None,
            row["amount"], row["balance"], row["dir"]))
    # What another ledger posts under one number to two of the keys: where the two hold it as one leg each
    # and that ledger posted twice, they are two ledgers (``posted_apart``). A number that repeats inside
    # a ledger, or on ledgers that name none of the keys, tells nothing here: ``copies`` reads such rows
    # as rows without a number.
    posted = {}
    for row in db.q_raw("""select serial,list(other) others,list(trade_time) stamps,list(amount) amounts,
            list(balance) balances
        from (select coalesce(trim(trade_no),'') serial,self_account k,trade_time,amount,balance,
                case when payee_account=self_account then payer_account else payee_account end other,
                payee_account=self_account credit
            from effective_flows where case_id=? and coalesce(trim(trade_no),'')<>''
                and payer_account<>payee_account and self_account in (payer_account,payee_account))
        where other in (select unnest(?::varchar[]))
        group by serial,k,credit having min(other)<>max(other)""", [case_id, keys]):
        named = {}
        for other, *leg in zip(row["others"], row["stamps"], row["amounts"], row["balances"]):
            named.setdefault(other, []).append(tuple(leg))
        posted.setdefault(row["serial"], []).append(named)
    found, held, links = {}, {}, []

    def settle(legs, names, unread, compared, flows):
        """One component of coinciding keys: its classes into ``found``, each of its pairs into ``held``."""
        slots = {key: {(leg.clock, leg.amount, leg.balance, leg.direction) for leg in found} for key, found in legs.items()}

        def apart(left, right):
            """Why the case keeps two keys apart whatever their exports show, or None."""
            if names_apart(names.get(left, ()), names.get(right, ())):
                return "names_differ"
            if transfers_apart(between.get(frozenset((left, right)), ()), slots, unread, left, right):
                return "members_transact"
            return None

        verdicts, paired = {}, {}
        for left, right in compared:
            _step()
            verdict = copies(legs.get(left, ()), legs.get(right, ()))
            reason = verdict.reason
            if verdict.status == "same":
                numbered = [Counter(leg.serial for leg in legs[key] if leg.serial) for key in (left, right)]
                reason = "counter_posts_twice" if any(
                    posted_apart(posted[serial], (left, numbered[0][serial]), (right, numbered[1][serial]))
                    for serial in numbered[0].keys() & numbered[1].keys() & posted.keys()) else apart(left, right)
            verdicts[(left, right)] = (reason, verdict.shared or pairs[(left, right)], verdict.detail)
            if reason is None:
                classed[find_class(left)] = find_class(right)
                paired[(left, right)] = verdict.paired
        classes = {}
        for key in legs:
            classes.setdefault(find_class(key), set()).add(key)
        for members in classes.values():
            if len(members) < 2:
                continue
            # A class holds only what every pair of its members allows: a pair whose exports do not
            # post as one ledger, or that the case keeps apart, dissolves it.
            clash = next((reason for left in members for right in members if left < right
                          for reason in [verdicts.get((left, right), (apart(left, right),))[0]]
                          if reason in CLASHES), None)
            inside = [pair for pair, verdict in verdicts.items() if verdict[0] is None and pair[0] in members]
            if clash:
                for pair in inside:
                    verdicts[pair] = ("class_" + clash, *verdicts[pair][1:])
                continue
            # The ledger is named by an account number where one is written, before a card and
            # before a key the import made up for a ledger that states none.
            made_up = {member for member in members if member.startswith("fte_")}
            ledger = min(members - cards - made_up or members - made_up or members)
            records = sum(verdicts[pair][1] for pair in inside)
            for pair in inside:
                # Equal legs of one key are taken in the order of their records.
                turn = Counter()
                for *both, aside in paired[pair]:
                    link = []
                    for side, leg in enumerate(both):
                        stated = flows[pair[side]][leg]
                        link.append(stated[turn[side, leg] % len(stated)])
                        turn[side, leg] += 1
                    links.append((*link, None if aside is None else link[aside]))
            for member in members - {ledger}:
                found[member] = (ledger, f"与 {ledger} 的明细是同一本账的两份导出：共同时段内 {records} 笔的时刻、方向、"
                                         "金额、余额、对方逐笔相同（写了流水号的流水号也相同），其余各行接得上同一条余额链（规则）")
        held.update({pair: (verdict[0] or "same", *verdict[1:]) for pair, verdict in verdicts.items()})

    classed = {}

    def find_class(key):
        while classed.setdefault(key, key) != key:
            classed[key] = key = classed[classed[key]]
        return key

    compared = {}
    for pair in pairs:
        compared.setdefault(parts[find(pair[0])], []).append(pair)
    # One pass reads the records of every coinciding key, a component at a time.
    with db.raw_rows(f"""select o.*,c.part from ({_OWN}) o
            join (select unnest(?::varchar[]) k,unnest(?::integer[]) part) c using (k)
            where o.trade_time is not null order by c.part""",
                     [case_id, keys, [parts[find(key)] for key in keys]]) as rows:
        part, legs, names, unread, flows = None, {}, {}, {}, {}
        for row in rows:
            if row["part"] != part:
                if legs:
                    settle(legs, names, unread, compared[part], flows)
                part, legs, names, unread, flows = row["part"], {}, {}, {}, {}
            if row["dir"]:
                legs.setdefault(row["k"], []).append(leg := _leg(row))
                flows.setdefault(row["k"], {}).setdefault(leg, []).append(row["id"])
            else:
                # Both ends under the own key: the direction is not written, and the row is left out
                # of the comparison as a row the export lacks.
                unread.setdefault(row["k"], set()).add(_slot(
                    row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None,
                    row["amount"], row["balance"]))
            if row["own_name"]:
                names.setdefault(row["k"], set()).add(row["own_name"])
        if legs:
            settle(legs, names, unread, compared[part], flows)
    return found, held, links


def _row_places(case_id, joined):
    """``{flow: (card, ledger, basis)}``: the records under a card that rows write beside two accounts.

    The candidates of a card are the accounts its rows name, read under
    ``joined``. A card that two exports prove one ledger is read as that
    ledger and has no record to place. The records are read once, the cards
    that share a candidate together.
    """
    from . import db
    classes = {ledger for ledger, _ in joined.values()}
    shared = {row["card"]: sorted({joined.get(account, (account,))[0] for account in row["accounts"]})
              for row in db.q_raw("""select card,list(account) accounts from card_account_bindings
                  where case_id=? group by card having count(*)>1""", [case_id])
              if row["card"] not in joined and row["card"] not in classes}
    if not shared:
        return {}
    parent = {}

    def find(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    for card, ledgers in shared.items():
        for ledger in ledgers:
            parent[find(ledger)] = find(card)
    keys, members, found = sorted(parent), sorted(joined), {}
    parts = {root: number for number, root in enumerate(sorted({find(key) for key in keys}))}

    def settle(records):
        _step()
        for card in records.keys() & shared.keys():
            legs = {ledger: [leg for _, leg in records.get(ledger, ()) if leg is not None] for ledger in shared[card]}
            for (flow_id, _), place in zip(records[card], placed([leg for _, leg in records[card]], legs)):
                found[flow_id] = (card, *place)

    with db.raw_rows(f"""select o.*,c.part from (
                select o.* replace(coalesce(l.ledger,o.k) as k) from ({_OWN}) o
                left join (select unnest(?::varchar[]) member,unnest(?::varchar[]) ledger) l on l.member=o.k) o
            join (select unnest(?::varchar[]) k,unnest(?::integer[]) part) c using (k) order by c.part""",
                     [case_id, members, [joined[member][0] for member in members], keys,
                      [parts[find(key)] for key in keys]]) as rows:
        part, records = None, {}
        for row in rows:
            if row["part"] != part:
                settle(records)
                part, records = row["part"], {}
            records.setdefault(row["k"], []).append((
                row["id"], _leg(row) if row["trade_time"] is not None and row["dir"] else None))
        settle(records)
    return found


def _leg_folds(case_id, joined, places=None, links=()):
    """``{flow: (leg, held)}``: records of one ledger that state one leg more than once.

    One serial, instant, direction, amount, currency and balance on one
    ledger is one leg where the balance is a running one: it holds no second
    posting. ``joined`` maps the keys read as one ledger and ``places`` the
    records under a shared card to theirs. ``links`` are the records two
    exports of a joined ledger do not write alike and that ``copies`` took
    as one posting to close the one chain: each counts once with whatever
    its records repeat, and the record whose time the chain was not read
    by is left out of the ledger's run below. Otherwise only groups whose
    records differ in the own key as written (two exports of the ledger) or
    in the counterparty as written (one export naming the card, the other
    the account) are read here; rows equal in both stay with the import's
    own reading of repeats. A group counts once (``held`` None) only where
    the originals show one posting:

    - no table states it twice under one own number: an export that holds
      two such rows shows two postings, as under one batch number
      (``leg_repeats_in_source``). Rows of one table under two own numbers
      that are one ledger are that ledger exported into the table twice;
    - the ledger runs through it once: a record of the latest earlier
      instant, or of the same one, left the balance this leg starts from; at
      the ledger's first instant, a record of the next one starts from the
      balance it left (``leg_no_prior_balance``). A column that prints the
      total after several postings of one instant, or that is no running
      balance, fails that.

    Two passes over the case's own records, each reading the view once. The
    first keeps a fixed-size state for each leg of the case and returns the
    legs stated more than once. The second sorts the records of the ledgers
    that hold one, and they are read here a ledger at a time.
    """
    from . import db
    members = sorted(joined)
    moved = sorted(places or ())
    own = f"""select o.* replace(coalesce(p.ledger,l.ledger,o.k) as k) from ({_OWN}) o
        left join (select unnest(?::varchar[]) member,unnest(?::varchar[]) ledger) l on l.member=o.k
        left join (select unnest(?::bigint[]) id,unnest(?::varchar[]) ledger) p on p.id=o.id"""
    scope = [case_id, members, [joined[member][0] for member in members], moved, [places[flow_id] for flow_id in moved]]
    posting = "k,serial,trade_time,trade_time_utc,amount,currency,balance,dir"
    repeated = db.q_raw(f"""select hash({posting}) h,any_value(hash(k,currency)) book from ({own}) where {_COUNTED}
        group by h having count(*)>1
            and (min(hash(raw_k))<>max(hash(raw_k)) or min(hash(counter))<>max(hash(counter)))""", scope)
    if not repeated:
        return _linked({}, links)
    groups = []

    def close(instants, stated):
        """The repeated legs of one ledger and currency: ``(records, first instant, runs in, runs out)``."""
        _step()
        ordered = None
        for (_, stamp, _, amount, balance, direction), records in stated.items():
            if len(records) < 2 or len({key for _, key, _ in records}) < 2 and len({name for *_, name in records}) < 2:
                continue
            ordered = ordered or sorted(instants)
            at = bisect_left(ordered, stamp)
            before, after = ordered[at - 1] if at else None, ordered[at + 1] if at + 1 < len(ordered) else None
            groups.append(({flow_id: key for flow_id, key, _ in records}, before is None,
                           any(balance - direction * amount in instants[instant][0]
                               for instant in (before, stamp) if instant is not None),
                           any(balance in instants[instant][1] for instant in (after, stamp) if instant is not None)))

    aside = {aside for *_, aside in links if aside is not None}
    with db.raw_rows(f"""select k,currency,trade_time,balance,dir,amount,hit,id,
            case when hit then serial end serial,case when hit then trade_time_utc end utc,
            case when hit then raw_k end raw_k,case when hit then counter end counter
        from (select *,({_COUNTED}) and hash({posting}) in (select unnest(?::ubigint[])) hit from ({own})
            where trade_time is not null and hash(k,currency) in (select unnest(?::ubigint[])))
        order by k,currency""", [[row["h"] for row in repeated], *scope,
                                 sorted({row["book"] for row in repeated})]) as rows:
        # Kept of a ledger: the balances its records leave and start from at each instant, and its repeated legs.
        book, instants, stated = None, {}, {}
        for row in rows:
            if (row["k"], row["currency"]) != book:
                close(instants, stated)
                book, instants, stated = (row["k"], row["currency"]), {}, {}
            if row["id"] not in aside:
                ends, starts = instants.setdefault(row["trade_time"], (set(), set()))
                ends.add(row["balance"])
                if row["dir"] is not None and row["balance"] is not None:
                    starts.add(row["balance"] - row["dir"] * row["amount"])
            if row["hit"]:
                stated.setdefault((row["serial"], row["trade_time"], row["utc"], row["amount"], row["balance"],
                                   row["dir"]), []).append((row["id"], row["raw_k"], row["counter"]))
        close(instants, stated)
    del repeated
    tables = {}
    flows = sorted(flow_id for records, *_ in groups for flow_id in records)
    for start in range(0, len(flows), 16384):
        for row in db.q_raw("""select fs.flow_id,fs.source_id,r.member_path from flow_sources fs
                join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
                where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""",
                            [case_id, flows[start:start + 16384]]):
            tables.setdefault(row["flow_id"], []).append((row["source_id"], row["member_path"]))
    found = {}
    for records, opening, continues, continued in groups:
        stated = Counter((table, key) for flow_id, key in records.items() for table in tables.get(flow_id, ()))
        held = ("leg_repeats_in_source" if max(stated.values(), default=2) > 1 else
                None if continues or opening and continued else "leg_no_prior_balance")
        found.update({flow_id: (min(records), held) for flow_id in records})
    return _linked(found, links)


def _linked(found, links):
    """``found`` with the groups that ``links`` join made one, each named by its first record."""
    if not links:
        return found
    parent = {}

    def find(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    for one, other, *_ in (*((flow_id, leg) for flow_id, (leg, _) in found.items()), *links):
        parent[find(one)] = find(other)
    groups = {}
    for flow_id in sorted(parent):
        groups.setdefault(find(flow_id), []).append(flow_id)
    return {flow_id: (records[0], next((found[one][1] for one in records if one in found and found[one][1]), None))
            for records in groups.values() for flow_id in records}


def _store(case_id, table, columns, after):
    """Replace the case's rows of a derived table by ``{key: values}``; True when they changed."""
    from . import db
    names = [name for name, _ in columns]
    keyed = len(names) - len(next(iter(after.values()), ()))
    before = {(row[names[0]] if keyed == 1 else tuple(row[name] for name in names[:keyed])):
              tuple(row[name] for name in names[keyed:])
              for row in db.q_raw(f"select {','.join(names)} from {table} where case_id=?", [case_id])} if after else None
    if after == before or not after and not db.q_raw(f"select 1 from {table} where case_id=? limit 1", [case_id]):
        return False
    db.x(f"delete from {table} where case_id=?", [case_id])
    if after:
        rows = [[*(key if keyed > 1 else (key,)), *after[key]] for key in sorted(after)]
        db.x(f"insert into {table}(case_id,{','.join(names)}) select ?,"
             + ",".join(f"unnest(?::{kind}[])" for _, kind in columns), [case_id, *map(list, zip(*rows))])
    return True


def refresh(case_id):
    """Store the case's ledger identities, open pairs and repeated legs; True when any changed."""
    from . import db
    found, held, links = _joined(case_id)
    changed = _store(case_id, "ledger_identities", (("member", "varchar"), ("ledger", "varchar"), ("basis", "varchar")), found)
    changed |= _store(case_id, "ledger_identity_pairs", (
        ("left_key", "varchar"), ("right_key", "varchar"), ("verdict", "varchar"), ("shared", "bigint"),
        ("detail", "varchar")), held)
    _step()
    places = _row_places(case_id, found)
    changed |= _store(case_id, "ledger_row_places", (
        ("flow_id", "bigint"), ("card", "varchar"), ("ledger", "varchar"), ("basis", "varchar")), places)
    _step()
    # Two exports repeat a leg only once they are one ledger: the repeated legs are read under the identities
    # and under the ledger of each record a shared card states.
    changed |= _store(case_id, "ledger_leg_folds", (("flow_id", "bigint"), ("leg", "bigint"), ("held", "varchar")),
                      _leg_folds(case_id, found, {flow_id: ledger for flow_id, (_, ledger, _) in places.items()
                                                  if ledger is not None}, links))
    db.x("insert into ledger_identity_state(case_id,policy) values (?,?) "
         "on conflict(case_id) do update set policy=excluded.policy", [case_id, POLICY])
    return changed


# While nothing reads the identities, they are read only where the switch asks for it: a measurement
# sets FUND_LEDGER_IDENTITY=shadow. One worker reads the cases that wait, one at a time.
_guard = threading.Lock()
_pending = {}  # the cases that wait for the worker, in order; guarded by _guard
_worker = None  # guarded by _guard
_cancel = threading.Event()


class _Cancelled(Exception):
    """The worker was asked to stop: the case it was reading stays unread."""


def enabled():
    return os.environ.get("FUND_LEDGER_IDENTITY", "") == "shadow"


def _step():
    if _cancel.is_set() and threading.current_thread() is _worker:
        raise _Cancelled


def _read(case_id):
    """Read one case in a transaction of its own, where it was last read under another policy or never."""
    from . import db
    budget = nullcontext() if getattr(db._transaction_state, "depth", 0) else db.memory_headroom("ledger_identity")
    with budget, db.import_transaction(single_thread=True):
        _step()
        if db.q_raw("""select 1 from cases c left join ledger_identity_state s on s.case_id=c.id
                where c.id=? and coalesce(s.policy,'')<>?""", [case_id, POLICY]):
            refresh(case_id)


def _work():
    global _worker
    from . import diagnostics
    while True:
        with _guard:
            if _cancel.is_set() or not _pending:
                _worker = None
                _cancel.clear()
                return
            case_id = next(iter(_pending))
            del _pending[case_id]
        try:
            # A write of the case holds the database until it has committed: the read starts after it.
            _read(case_id)
        except _Cancelled:
            pass
        except Exception as error:  # noqa: BLE001 - the case stays unread; the next write or start tries again
            diagnostics.record("ledger_identity_failed", error=error)


def _queue(case_ids):
    global _worker
    with _guard:
        # A case that already waits is read once, whatever the number of writes since.
        _pending.update(dict.fromkeys(case_ids))
        if _pending and _worker is None:
            _worker = threading.Thread(target=_work, name="ledger-identity", daemon=True)
            _worker.start()


def read_later(case_id):
    """Mark the case unread in the caller's transaction and read it once that has committed, in the background.

    While nothing reads the identities, reading them must never fail the
    write that changed the case: a failure here would roll the import back.
    A case that fails to read stays unread, with the failure recorded, and
    is tried again by the next write or start.
    """
    from . import db
    db.x("delete from ledger_identity_state where case_id=?", [case_id])
    if enabled():
        _queue([case_id])


def ensure_all():
    """After start: queue each case not read under this policy.

    A case that fails keeps what it had (nothing, after an upgrade) and is
    tried again at the next start; the failure is recorded."""
    from . import db
    if enabled():
        _queue([row["id"] for row in db.q_raw(
            """select c.id from cases c left join ledger_identity_state s on s.case_id=c.id
               where coalesce(s.policy,'')<>? and exists(select 1 from flows f where f.case_id=c.id) order by c.id""",
            [POLICY])])


def wait_idle(timeout=None):
    """Wait for the worker to have read what waits; True when none is left running."""
    worker = _worker
    if worker is not None:
        worker.join(timeout)
    return _worker is None


def stop(timeout=None):
    """Before the database closes: drop the cases that wait, end the one being read at its next step
    (it stays unread) and wait for the worker; True when none is left running."""
    with _guard:
        _pending.clear()
        if _worker is not None:
            _cancel.set()
    return wait_idle(timeout)
