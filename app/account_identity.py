"""Which identifiers name one ledger (``ledger-identity-v16``).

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

A name only ever keeps identifiers apart. ``bridges`` and ``copies`` are pure.
``refresh`` reads a case with them and stores what it finds in derived
tables: the identities, every coinciding pair with its verdict or the reason
no rule joins it, and the records that state one leg more than once.
"""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache, partial
from itertools import combinations, islice, pairwise, product
import json
from operator import ge
import os
import re
import threading
from time import monotonic
from typing import NamedTuple
import unicodedata

from . import account_keys, balance_chain, counterparty

# v2: the identities are read by effective_flows and the repeated legs counted once in
# same_side_folds; a case read under v1 (stored only) is read again.
# v4: the other party every copy writes itself is kept (counterparty_copies).
# v5: every coinciding pair is compared. Under v3 a look at the original rows ended the reading of the case early.
#     A row a table prints under two numbers counts once by its counterparty as well (``same_party``), and the two
#     numbers are one account only where neither pays the other nor has a row of its own (``_joined``).
# v7 (2026-12-28; v6 was a candidate that did not join): records that stay apart part a leg, they do not keep all its records apart (``ledger_parts``). Midnight is
#     a day however written, and the balances around a day or a minute tell one posting from two (``_two_within``).
# v9 (2026-12-29): an original that cannot be read is no proof that two copies of one book differ (``UNREAD_CELLS``).
# v10 (the same day): what one table lists under two numbers is one book only by what a payer's batch to two accounts does
#     not explain (``_own_book``), or where the case writes the two as card and account.
# v11 (the same day): where the rows are the whole proof of one book, no number of the bank's is needed (``_whole_listing``);
#     payments made prove one book only beside balances both listings write alike.
# v12 (the same day): one book pays at many hours of the day, and what is paid in one run is left out (``_own_book``, ``_singly``).
# v13 (the same day): in one table those hours count over all days, and a balance of 0 is a balance (``_hours_paid``).
# v15 (the same day): in one table the holder pays four parties, by whichever proof (``_own_book``). v14 was a trial.
# v16 (the same day): the bank's own numbers on payments outside runs prove one book as well (``_own_serials``).
POLICY = "ledger-identity-v16"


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
    # Counterparties of the direction that has fewer: an account that only collects, or is emptied into one
    # other, moves as its payers do, and so does the next account they pay.
    sides: int
    # Balances that carry from row to row (``_carried``): on an account emptied after every receipt, receipts of
    # two accounts fit one chain whosever they are.
    carried: int


# Advisor reviews of 2026-12-16, to be calibrated on real originals before
# the rule reads for a release. The coincidence has to be one that two
# scripted accounts do not show: long, to the second, across days, amounts
# and counterparties, both ways. A serial does not lower it: real ledgers
# leave it off some rows and repeat it on others, and a batch number stands
# once on each payee's ledger. Serials only ever speak against a pair.
# Thirty amounts (2026-12-24): a wage paid by batch and the deductions taken by batch give two employees
# the same rows for years, both ways and with several parties, but of a few amounts (``_amounts``).
BAR = Bar(rows=50, placed_rows=100, balances=20, counters=5, each_way=5, days=7, amounts=30, sides=2, carried=20)
# Amounts of one counterparty that count towards the thirty: a wage that differs from month to month, a loan
# repaid by equal principal, interest and a daily sweep give two accounts any number of amounts alike without
# either holder doing anything.
PARTY_AMOUNTS = 5
# Of a counterparty paid at this many hours of the day or more, and on some days at several, as many amounts
# count as there are hours: two holders do not pay the same shop in one second morning, noon and night. A
# sweep that sends each receipt on at once does, so this holds only where the balance carries something from
# row to row (``CARRIED_SHARE``).
SPREAD_HOURS, SPREAD_DAYS = 12, 3
# An amount that returns more often than this with one counterparty is a standing one (a wage between two
# raises, a fixed deduction), which a batch takes from or pays to every account alike: it counts for none.
STANDING_AMOUNT = 2
# Equal legs under two numbers, as a share of the legs the two exports can be compared on, above which
# they are no stray difference of writing but two numberings of two ledgers.
TWIN_SHARE = Decimal("0.01")


class Whole(NamedTuple):
    """What two exports that state one book row for row must hold alike where no chain shows it: legs
    of an amount, written to the second, in both."""
    rows: int
    # Distinct times as written, amounts as ``_amounts`` counts them, distinct counterparties.
    moments: int
    amounts: int
    counters: int
    # Of the direction that has fewer: its counterparties, and its rows.
    sides: int = BAR.sides
    each_way: int = BAR.each_way


# Coordinator ruling of 2026-12-24, measured on every pair of own numbers of a real case that hold two
# rows of one second, amount and direction (176 pairs). Two accounts proved apart never held more than
# six rows alike and always held some of them on two balances; two numbers of one ledger held none so.
# Without a chain the rows alone must speak, so both exports must be long and varied. Fewer rows are a
# possible repeat, which a later judgement reads.
WHOLE = Whole(rows=50, moments=30, amounts=30, counters=5)
# A shorter book that lies whole in the other: more parties and hardly an amount twice. Two accounts paid
# and debited by the same batches meet a few parties, each for the same amount again.
WHOLE_SHORT = Whole(rows=20, moments=20, amounts=15, counters=8, sides=3)
# Balances that carry nothing from row to row (a column that never moves, an account emptied after
# every receipt) are alike in two accounts that move alike, and the rows have to say more. So they do
# where an export leaves its balances out.
WHOLE_FLAT = Whole(rows=200, moments=100, amounts=40, counters=8, sides=3)
# Two exports that number the same rows otherwise, no number in common. A bank that numbered them for two
# ledgers would write just that, so the rows alone must exclude it: hardly a row in either that the
# other lacks, both directions, balances that differ and amounts that years of one wage, its deductions
# and its interest do not make (coordinator ruling of 2026-12-24: 20 balances, 20 times, 3 parties).
WHOLE_RENUMBERED = Whole(rows=30, moments=20, amounts=30, counters=3)
RENUMBERED_BALANCES = 20
# A short export that lies whole in the other, each row leaving the same balance: so many balances (zero aside).
# Measured on a real case (2026-12-24): 34 pairs of one book held 11 or more, and none of 68 pairs of two books
# held one row alike with its balance. Two wage cards nobody uses hold any number of them, month after month, and
# so do two savings plans of one holder, the number of the batch on each row of both. So one own number has to be
# the other with a sequence (``_related``), or some rows have to be what the holder pays.
CONTAINED_BALANCES = 11
# Hours of the day at which the holder pays amounts that do not return, and days: with two such hours where two files are
# compared (``_own_hours``), of any number of them in one table (``_hours_paid``). A batch debits a
# fee, a loan or an insurance once a day, and what is swept leaves the balance it left before. A script pays from two
# accounts in one second at any hour, so the hours count only where ``PAID_PARTIES`` are paid or one number the bank
# issued stands in both: a couple counted once has no question, and nobody could take it apart (2026-12-29).
OWN_HOURS, OWN_DAYS = 5, 3
# Or this many amounts that do not return (``_amounts``: at most ``PARTY_AMOUNTS`` of one counterparty), paid to this
# many counterparties: fees, two loans paid down and a sweep, all a batch may debit two accounts alike, reach fewer.
PAID_AMOUNTS, PAID_PARTIES = 10, 4
# Payments to this many counterparties, none further than this from the one before, are one run: a payroll may leave two
# accounts in halves so, with one balance beside each where both were funded alike (2026-12-29). A run says nothing of
# whose the two are.
RUN_PARTIES, RUN_GAP = 3, timedelta(minutes=10)
# One table that lists a book under several own numbers (coordinator rulings of 2026-12-24, 08:13, 08:24 and 08:40,
# measured on 43 such groups of 16 tables). The shorter listing holds this share of its rows alike with the other,
# the transaction number and the balance included, and they leave ``CONTAINED_BALANCES`` balances. Seven pairs of two
# books in one table hold one to six rows alike and dozens that are not.
LISTED_SHARE = Decimal("0.88")
# Where fewer balances speak, every row has to be alike in all but the number, and so many of them numbered: beside
# this many balances one listing may hold more rows than the other, below it they are the same row for row.
LISTED_ROWS, LISTED_BALANCES = 11, 3
# Where no balance moves: so many transaction numbers of so many digits at least, or so many rows at as many seconds.
STILL_SERIALS, ISSUED_DIGITS, STILL_ROWS = 10, 8, 100
# A running number of the day has fewer digits than this behind the date.
DAY_NUMBER = 4
# Numbers that mostly follow each other this closely count the rows of the list.
COUNTED_STEP = 10
# One number that is the other with a few digits more, as an account and its sequence.
NUMBER_STEM, NUMBER_TAIL = 12, 4
# Two savings plans or two loans of one holder bear such numbers too, and move alike month after month, but one way
# only. So the rows both hold have to show so many postings each way, amounts and balances (zero aside) before the two
# are counted as one without a question (``_kin_book``, 2026-12-29).
KIN_EACH_WAY, KIN_AMOUNTS, KIN_BALANCES = 3, 5, 10
# In how many balances two exports have to meet where one of them leaves out the seconds (``_roughly_coinciding``).
SHORT_BALANCES = 3
# Of rows that two keys state alike but for the number, or but for a balance one leaves out, how many amounts
# (and balances) have the pair compared at all, and shown as a possible repeat where it is not joined: below,
# one batch paid two accounts.
FAINTLY_COMPARED = 3
# Where neither export writes a balance, what rows alike must show to be a possible repeat though neither
# export lies in the other: dealings both ways. One batch pays one way, from one payer.
BARE_ALIKE = Whole(rows=10, moments=10, amounts=10, counters=4, sides=2, each_way=2)
# The balances carry something where the values that stand still over a row are this share of the rows.
CARRIED_SHARE = Decimal("0.25")
# The share of its rows, over the days both cover, that the export lying in the other may hold alone.
ALONE_SHARE = Decimal("0.02")
# Records that move money between two numbers whose exports agree on this many legs: they refuse the
# pair, under a reason of its own that a later judgement reads first (``transfers_unsettled``).
FEW_TRANSFERS, LONG_BOOK = 3, 10_000
# The days by which two exports may date one posting apart (a value date and a booking date).
DATE_SHIFT = 1
# The days within which money that left one own number may reach another (docs/money-contract.md, the
# window of a possible transfer between two ledgers).
ARRIVAL_DAYS = 10
# Legs of one slot tried for the counterpart of one leg: past it a slot is a batch, and its legs stay apart.
SLOT_TRIES = 200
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

    def posting(self):
        """Key at the written start, independent of the width of the interval."""
        return self if self.to_second else self._replace(to_second=True)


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
    # Where the same: the two exports number their rows otherwise, and ``paired`` holds them all.
    renumbered: bool = False
    # Legs both state, those one number or cell of which the exports write otherwise included.
    alike: int = 0
    # What the legs both state to the second show (``_whole``); None where nothing was compared.
    book: Whole | None = None
    # Where open: each holds rows of its own that no one book holds (``_parted``) or that neither book misses
    # (``_passed_through``).
    parted: bool = False
    # Each holds money alone that came and went (``_passed_through``), whatever the reason names.
    passed: bool = False
    # Of a book one table lists under two numbers (``_listed``): whether either number states, over the days both
    # cover, a row the other does not, or one that is not surely the other's.
    own: bool = False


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
    return _numbered(leg.serial or "")


@lru_cache(maxsize=65536)
def _numbered(text):
    """What a serial cell states, "" where it holds no number (``is_placeholder``: "网银转账", "无", zeros alone). Two
    exports that write one word there have not written one number, nor two that write two words two."""
    from .services.import_posting_overlap import is_placeholder
    return "" if is_placeholder(text) else text.strip()


def issued_numbers(rows):
    """The serials of one own number that are transaction numbers the bank issued, of all its ``(time, side, serial)``:
    what proves a posting (2026-12-26). None is:

    - a word, or fewer than ``ISSUED_DIGITS`` digits behind the letters and zeros it begins with;
    - one that stands at several times (a batch, a branch), but for a posting and its reversal, one on either side;
    - the date or the time of its own row, however written, with a running number of the day behind it or not;
    - a counter: of the numbers of one form, those that follow each other are mostly ``COUNTED_STEP`` apart or less,
      whatever else the list holds and with gaps. A fee may bear the next number of its payment in the same second."""
    stands = {}
    for at, side, serial in rows:
        if serial:
            stands.setdefault(serial, set()).add((at, side))
    forms = {}
    for serial, places in stands.items():
        if (len(re.sub(r"\D", "", re.sub(r"^\D*0*", "", serial))) < ISSUED_DIGITS
                or len({at for at, _ in places}) > 1 and (len(places) > 2 or len({side for _, side in places}) < 2)
                or any(_tells_time(serial, at) for at, _ in places)):
            continue
        lead, number = re.fullmatch(r"(.*?)([0-9]*)\D*", serial, re.S).groups()
        forms.setdefault((lead, len(number)), []).append((int(number or 0), min(at for at, _ in places), serial))
    found = set()
    for numbers in forms.values():
        numbers.sort()
        steps = sorted(after[0] - before[0] for before, after in pairwise(numbers) if before[1] != after[1])
        if len(steps) < 2 or steps[len(steps) // 2] > COUNTED_STEP:
            found.update(serial for _, _, serial in numbers)
    return found


def batches(case_id, numbers):
    """``{number: [(own number, credit, amount, balance, day)]}``: the rows of those ``numbers`` that stand under more than two
    own numbers of the case, for ``names_batch``."""
    found = {}
    for row in _query("""with rows as materialized (
              select distinct trim(trade_no) number,self_account own,payee_account=self_account credit,amount,balance,
                coalesce(trade_time_utc,trade_time)::date as day
              from ledger_book_flows where case_id=? and coalesce(self_account,'')<>'' and trim(trade_no) in (select unnest(?::varchar[])))
            select * from rows where number in (select number from rows group by number having count(distinct own)>2)""",
                      [case_id, sorted(numbers)]) if numbers else ():
        found.setdefault(row["number"], []).append((row["own"], row["credit"], row["amount"], row["balance"], row["day"]))
    return found


def _shared_numbers(case_id, keys):
    """The numbers ``batches`` may be asked about for two of ``keys``: under more than two own numbers of the case, and on one
    sum under two of the keys, each as one the bank may have issued (``issued_numbers``: long enough, at one time
    or two). The numbers by which a bank counts the rows of each account seldom meet on one sum."""
    return {row["number"] for row in _query("""with stands as materialized (
            select distinct trim(trade_no) number,self_account own,amount,
                date_trunc('minute',coalesce(trade_time_utc,trade_time)) moment
              from ledger_book_flows where case_id=? and coalesce(self_account,'')<>'' and length(trim(trade_no))>=?),
          short as (select number,own from stands group by number,own having count(distinct moment)<=2 and own in (select unnest(?::varchar[])))
        select distinct number from stands semi join short using (number,own)
          where number in (select number from stands group by number having count(distinct own)>2)
          group by number,amount having count(distinct own)>1""", [case_id, ISSUED_DIGITS, keys])}


# How many days from a couple's row a number that may only count the rows of its account shows a batch (``_short_book``): a
# batch is booked in one run, while such a number stands under every other account as well, on any day.
BATCH_DAYS = 1


def names_batch(rows, owns, postings, days=None):
    """Whether a number names a batch and no posting, though it looks issued under each of ``owns``: of its ``rows`` in
    the case (``batches``), one stands under a third own number with another sum or balance than ``postings``,
    ``{(credit, amount, balance, day)}``, where they bear it (2026-12-29); with ``days``, no more than so many days away. The
    other half of a payment between two ledgers may bear its number, so the same sum on the opposite side tells nothing;
    nor does a row that leaves its balance out."""
    return any(own not in owns
               and (days is None or day is not None and any(abs((day - stands).days) <= days for *_, stands in postings))
               and not any(amount == held and (credit != way or balance is None or left is None or balance == left)
                           for way, held, left, _ in postings)
               for own, credit, amount, balance, day in rows)


def _tells_time(serial, at):
    """Whether a serial is the date or the time ``at`` of its row, or that date and a running number of the day."""
    groups, digits = [int(group) for group in re.findall(r"[0-9]+", serial)], re.sub(r"\D", "", serial)
    day, clock, stamp = [at.year, at.month, at.day], [at.hour, at.minute, at.second], at.strftime("%Y%m%d%H%M%S")
    if groups in (clock, clock[:2]) or groups[:3] == day and (groups[3:] == clock[:len(groups) - 3] or max(groups[3:]) < 10 ** (DAY_NUMBER - 1)):
        return True
    behind = digits[14:] if digits.startswith(stamp) else digits[8:] if digits.startswith(stamp[:8]) else None
    return stamp.startswith(digits) or behind is not None and len(behind.lstrip("0")) < DAY_NUMBER


def _plain(serial):
    """A serial without the leading zeros that one export writes and another drops: they are no difference
    between two serials of digits alone, and no proof that they are one."""
    return serial.lstrip("0") or "0" if serial.isascii() and serial.isdigit() else serial


def _amounts(legs, spread=False):
    """How many amounts ``legs`` show: those of rows that name a counterparty and do not stand with it
    (``STANDING_AMOUNT``), of one counterparty no more than ``PARTY_AMOUNTS``; with ``spread`` as many as the
    hours of the day it is paid such amounts at, from ``SPREAD_HOURS`` on."""
    parties, paid_at = {}, {}
    for (party, amount), times in Counter((leg.counter.strip(), leg.amount) for leg in legs).items():
        if party and times <= STANDING_AMOUNT:
            parties.setdefault(party, set()).add(amount)
    for leg in legs if spread else ():
        if leg.direction < 0 and _to_second(leg) and leg.amount in parties.get(leg.counter.strip(), ()):
            paid_at.setdefault(leg.counter.strip(), set()).add((leg.clock[1].date(), leg.clock[1].hour))
    most = {party: len(hours) for party, at in paid_at.items()
            if len(hours := {hour for _, hour in at}) >= SPREAD_HOURS
            and sum(count > 1 for count in Counter(day for day, _ in at).values()) >= SPREAD_DAYS}
    return min(len(set().union(*parties.values())),
               sum(min(most.get(party, PARTY_AMOUNTS), len(paid)) for party, paid in parties.items()))


def _carried(legs):
    """How many balances ``legs`` hold that carry from row to row: what stands still over a row is the lower of
    the balances before and after it. An account emptied after every receipt shows a new balance at each and
    carries none of them."""
    legs = [leg for leg in legs if leg.balance is not None]
    return min(len({leg.balance for leg in legs}), len({min(leg.balance, _before(leg)) for leg in legs}))


def _sides(legs):
    """The counterparties of ``legs`` in each direction."""
    return [{leg.counter.strip() for leg in legs if leg.direction == way} - {""} for way in (1, -1)]


def _singly(legs):
    """``legs`` without the payments that stand in a run (``RUN_PARTIES``)."""
    paid, runs = sorted((leg for leg in legs if leg.direction < 0), key=lambda leg: leg.clock[1]), []
    for leg in paid:
        if runs and leg.clock[1] - runs[-1][-1].clock[1] <= RUN_GAP:
            runs[-1].append(leg)
        else:
            runs.append([leg])
    # A party that is not named may be another one in every row.
    return [leg for leg in legs if leg.direction >= 0] + [
        leg for run in runs if len({leg.counter.strip() or place for place, leg in enumerate(run)}) < RUN_PARTIES for leg in run]


def _paid_in_runs(legs, single):
    """Whether half or more of what ``legs`` pay is paid in runs: the rest, ``single``, are what comes in for them and debits."""
    paid, alone = (sum(leg.direction < 0 for leg in rows) for rows in (legs, single))
    return alone < paid and 2 * alone <= paid


def _pays_singly(single):
    """Whether what is left without the runs (``_singly``) holds payments enough to be one holder's."""
    return all(map(ge, _paid(single), (PAID_AMOUNTS, PAID_PARTIES))) or (
        all(map(ge, _own_hours(single), (OWN_HOURS, OWN_DAYS))) and len(_sides(single)[1]) >= PAID_PARTIES)


def _own_hours(legs):
    """The hours of the day at which ``legs`` pay amounts, and leave balances, that do not return, and the days
    with several such hours (``OWN_HOURS``)."""
    paid = [leg for leg in legs if leg.direction < 0 and leg.amount and _to_second(leg)]
    amounts, left = Counter(leg.amount for leg in paid), Counter(leg.balance for leg in paid if leg.balance is not None)
    at = {(leg.clock[1].date(), leg.clock[1].hour) for leg in paid
          if amounts[leg.amount] <= STANDING_AMOUNT and left[leg.balance] <= STANDING_AMOUNT}
    return len({hour for _, hour in at}), sum(count > 1 for count in Counter(day for day, _ in at).values())


def _paid(legs):
    """The amounts that do not return which ``legs`` pay, and to how many counterparties (``PAID_AMOUNTS``)."""
    paid = [leg for leg in legs if leg.direction < 0 and leg.amount and _to_second(leg)]
    return _amounts(paid), len(_sides(paid)[1])


def _shown(legs):
    """What legs of an amount show of each thing a ``Bar`` asks."""
    legs = [leg for leg in legs if leg.amount]
    return {"rows": len(legs), "balances": len({leg.balance for leg in legs}),
            "counters": len({leg.counter.strip() for leg in legs} - {""}),
            "each_way": min(sum(leg.direction == way for leg in legs) for way in (1, -1)),
            "days": len({leg.clock[1].date() for leg in legs}), "amounts": _amounts(legs),
            "sides": min(map(len, _sides(legs))), "carried": _carried(legs)}


def _to_second(leg):
    return leg.to_second and not leg.clock[2]


def _one_writing(one, other):
    """Whether two legs may be one posting written two ways: the same movement to the same balance on
    one day, and whatever else differs is only left out on one side (a time of day, its seconds, the
    serial, the counterparty). Two serials, two counterparties or two times to the second are two legs."""
    if (one.direction, one.amount, one.balance, one.currency, one.clock[0], one.clock[1].date()) != (
            other.direction, other.amount, other.balance, other.currency, other.clock[0], other.clock[1].date()):
        return False
    for ours, theirs in ((_plain(_serial(one)), _plain(_serial(other))), (one.counter.strip(), other.counter.strip())):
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
    numbered = next((leg.serial for leg in (one, other) if _serial(leg)), None) or one.serial or other.serial
    return clock._replace(serial=numbered, counter=one.counter.strip() or other.counter)


def _pair_up(only, slot, alike):
    """Take the legs of either side of ``only`` that are ``alike``, one to one, out of both: the pairs.
    ``slot`` is what two such legs have in common. In the order of time: of prints a day apart each has the nearest, whichever was imported first."""
    for side in only:
        side.sort(key=lambda leg: leg.clock[1])
    waiting, gone, rest, pairs = {}, set(), [], []
    for index, leg in enumerate(only[1]):
        waiting.setdefault(slot(leg), []).append(index)
    for leg in only[0]:
        _step()
        theirs = waiting.get(slot(leg), ())
        found = next((index for index in islice(theirs, SLOT_TRIES) if alike(leg, only[1][index])), None)
        if found is None:
            rest.append(leg)
            continue
        theirs.remove(found)
        gone.add(found)
        pairs.append((leg, only[1][found]))
    only[0][:] = rest
    only[1][:] = [leg for index, leg in enumerate(only[1]) if index not in gone]
    return pairs


def _left_out(one, other):
    """Whether two legs may be one posting whose balance one export leaves out: one second (or, under one
    number, one time as written), direction and amount, and nothing written on both sides that differs."""
    return ((one.balance is None) != (other.balance is None) and one.clock == other.clock
            and (_to_second(one) and _to_second(other) or _serial(one) != "" and _serial(one) == _serial(other))
            and _one_writing(one._replace(balance=None), other._replace(balance=None)))


def _contradict(only):
    """Whether the legs each export holds alone speak against one book: both state a movement of one second,
    direction and amount, and write its balance, number or counterparty otherwise."""
    timed = [{(leg.clock, leg.direction, leg.amount) for leg in side if _to_second(leg)} for side in only]
    return not timed[0].isdisjoint(timed[1])


def _parted(alike, only, beyond=((), ()), *, inside=True):
    """Whether two exports that agree part again: over one stretch of time each states rows the other lacks,
    and the two sets do not post as one book between the rows both state. Two accounts that moved alike
    until a day and then each their own way show that; rows one side alone holds there are rows left out
    of the other export.

    ``beyond``: the nearest legs each export states outside the days both cover. The one that goes on has to
    take up what the other states alone at the edge. ``inside`` False reads those two stretches only.
    """
    rows = [(leg, 2, False) for leg in alike] + [
        (leg, side, outside) for outside, both in ((False, only), (True, beyond)) for side, legs in enumerate(both) for leg in legs]
    if not {0, 1} <= {side for _, side, _ in rows}:
        return False
    dated = {leg.clock[1].date() for leg, _, _ in rows if leg.clock[2]}
    spans = {}
    for row in rows:
        stamp = row[0].clock[1]
        spans.setdefault(datetime.combine(stamp.date(), time()) if stamp.date() in dated else stamp, []).append(row)
    ordered = [spans[stamp] for stamp in sorted(spans)]
    own = [{side for _, side, _ in span} - {2} for span in ordered]
    start = 0
    while start < len(ordered):
        _step()
        end = start + 1
        if own[start]:
            while end < len(ordered) and own[end]:
                end += 1
            if set().union(*own[start:end]) == {0, 1} and (
                    inside or any(outside for span in ordered[start:end] for _, _, outside in span)):
                stretch = [(leg, side == 2) for span in ordered[max(start - 1, 0):end + 1] for leg, side, _ in span]
                try:
                    if any(leg.balance is None for leg, _ in stretch) or _posting_order(stretch) is None:
                        return True
                except _Unsettled:
                    return True
        start = end
    return False


def _passed_through(alike, only):
    """Whether each export states money alone that came and went between two rows both state. A row left out of
    an export of one book breaks that export's balances; what passes through breaks neither, and two accounts
    alike in their common dealings each have such of their own (a shop's own guests, swept with the hour)."""
    shared = sorted({leg.clock[1] for leg in alike})

    def nets(legs):
        # A row of the very instant of one both state may stand before or after it, what came in and what went out
        # each on its own side of it. A row that moves nothing passes through nowhere.
        for came, went in product((bisect_left, bisect_right), repeat=2):
            sums = Counter()
            for leg in legs:
                if leg.amount:
                    sums[(came if leg.direction > 0 else went)(shared, leg.clock[1])] += leg.direction * leg.amount
            yield from sums.values()

    return all(only) and all(0 in nets(legs) for legs in only)


def _nearest(outside, *, after):
    """The legs of the one instant (of the day, where a leg of it is written without a time) nearest to the
    days compared, of those an export states ``after`` or before them."""
    if not outside:
        return []
    stamp = (min if after else max)(leg.clock[1] for leg in outside)
    day = [leg for leg in outside if leg.clock[1].date() == stamp.date()]
    return day if any(leg.clock[2] for leg in day) else [leg for leg in day if leg.clock[1] == stamp]


def _rows_show(legs, spread=False):
    """What ``legs`` of two exports show of each thing a ``Whole`` asks."""
    credits, sides = sum(leg.direction == 1 for leg in legs), _sides(legs)
    return Whole(len(legs), len({leg.clock for leg in legs}), _amounts(legs, spread), len(set().union(*sides)),
                 min(map(len, sides)), min(credits, len(legs) - credits))


def _no_batch(numbers, days=None):
    return frozenset()


def _one_number(alike, sides, batch=_no_batch, banks=None):
    """Whether two exports write one number the bank issued (``issued_numbers``), and no ``batch``, on a leg both state.
    ``banks``: gives the numbers both write under a heading of the bank's own: a voucher's or an order's stands on both
    halves of what a program pays from two accounts."""
    issued = set.intersection(*(issued_numbers((leg.clock[1], leg.direction, (leg.serial or "").strip()) for leg in side) for side in sides))
    held = issued & {(leg.serial or "").strip() for leg in alike}
    if held and banks is not None:
        held &= banks()
    return bool(held - batch(held))


def _whole(alike, only, sides, renumbered=False, unbalanced=(), related=False, batch=_no_batch, banks=None):
    """What two exports show that state one book row for row: ``(the bar they meet or None, counts, what the
    rows both state show)``.

    ``alike`` holds each leg both state, once, ``only`` those one states
    alone and ``sides`` all legs of each, over the days both cover. One of
    the two has to lie in the other, but for ``ALONE_SHARE`` of its rows;
    the other may hold any number of rows more. A row both state and write
    otherwise refuses them (``_contradict``), and so do rows of each that
    no one book holds (``_parted``). A number that stands on several
    rows is one batch: where the two do not hold all of it alike, its rows
    count for nothing. ``renumbered``: no number of one stands in the other.
    ``unbalanced``: legs both state, one of the two without the balance.
    ``related``: one own number is the other with a sequence, and nothing in the case names them two (``kindred`` in ``_joined``).
    """
    numbers = [{_serial(leg) for leg in side} - {""} for side in sides]
    torn = {_serial(leg) for legs in only for leg in legs} & numbers[0] & numbers[1]

    def standing(legs):
        return [leg for leg in legs if leg.amount and _to_second(leg) and _serial(leg) not in torn]

    def counts(shown):
        return " ".join(f"{name}={count}" for name, count in shown._asdict().items()) + (
            f" carried={carried} balances={balances} hours={own[0]} own_days={own[1]} related={int(related)}")

    legs = [leg for leg in standing(alike) if leg.balance is not None]
    # Rows whose balance an export leaves out, one of the two or both.
    bare = standing(unbalanced) + [leg for leg in standing(alike) if leg.balance is None]
    carried = _carried(legs)
    moving = carried >= CARRIED_SHARE * len(legs)
    balances, single = len({leg.balance for leg in legs} - {0}), _singly(legs)
    own = _own_hours(single)
    shown = _rows_show(legs, moving)
    every = _rows_show(legs + bare) if bare or not moving else shown
    lies = [len(alone) <= ALONE_SHARE * len(side) for alone, side in zip(only, sides)]
    bars = []
    if renumbered:
        if all(lies) and moving and carried >= RENUMBERED_BALANCES:
            bars.append(("renumbered", shown, WHOLE_RENUMBERED))
    elif any(lies):
        if moving:
            bars.append(("whole", shown, WHOLE))
            if not all(only) and 2 * shown.amounts >= shown.rows:
                bars.append(("short", shown, WHOLE_SHORT))
        if bare or not moving:
            # The balances do not speak, or are left out: the rows alone.
            bars.append(("flat", every, WHOLE_FLAT))
    met = next(((name, held) for name, held, bar in bars if all(map(ge, held, bar))), (None, every))
    if (not met[0] and not renumbered and not all(only) and moving and not bare and min(balances, carried) >= CONTAINED_BALANCES
            and (related and _kin_book(single) or all(map(ge, own, (OWN_HOURS, OWN_DAYS))) and (len(_sides(single)[1]) >= PAID_PARTIES or _one_number(legs, sides, batch, banks)))):
        met = "contained", shown
    if met[0] and _paid_in_runs(legs, single) and not _pays_singly(single):
        # A payroll in halves over two accounts funded alike, however long it goes on.
        met = None, every
    if met[0] and (_contradict(only) or _parted([leg for leg in alike if leg.balance is not None], only)):
        met = None, every
    return met[0], counts(met[1]), every


def _one_date(common, shifted, alone=(frozenset(), frozenset())):
    """Of the legs two exports date a day apart, those the balances show to be one posting, each with the
    side (0 or 1) whose date they do not follow. Two that both stand between their neighbours are two
    postings, unless they bear one number that each export writes on that row only (``alone``). Where the
    balances follow neither date nothing tells: both stay as written."""
    instants = {}
    for leg in (*common, *(leg for pair in shifted for leg in pair)):
        instants.setdefault(leg.clock[1], []).append(leg)
    ordered = sorted(instants)

    def links(leg):
        at = bisect_left(ordered, leg.clock[1])
        here = [other for other in instants[ordered[at]] if other is not leg]
        prior = here + (instants[ordered[at - 1]] if at else [])
        later = here + (instants[ordered[at + 1]] if at + 1 < len(ordered) else [])
        return any(other.balance == _before(leg) for other in prior) + any(_before(other) == leg.balance for other in later)

    held = [(pair, *map(links, pair)) for pair in shifted]
    # Of two dates the balances follow alike, that of the export they follow more often.
    tied = sum(first for _, first, _ in held) >= sum(second for *_, second in held)
    return [(*pair, int(first > second or first == second and tied)) for pair, first, second in held
            if (first or second) and not (first == second == 2 and not (pair[0] in alone[0] and pair[1] in alone[1]))]


def _same_rows(left, right, currency):
    """Whether two exports state exactly the same legs of one currency over the days both cover it, no two
    of them alike in instant, direction and amount: each has the one counterpart it can have."""
    left, right = ([leg._replace(to_second=False) for leg in side if leg.currency == currency] for side in (left, right))
    if any(leg.balance is None for leg in (*left, *right)):
        return False
    first = max(min(leg.clock[1].date() for leg in side) for side in (left, right))
    last = min(max(leg.clock[1].date() for leg in side) for side in (left, right))
    left, right = (Counter(leg for leg in side if first <= leg.clock[1].date() <= last) for side in (left, right))
    return bool(left) and left == right and len({(leg.clock, leg.direction, leg.amount) for leg in left}) == left.total()


def _kin_book(legs, balances=KIN_BALANCES):
    """Whether ``legs``, alike in two exports whose numbers are kin (``_related``), are the dealings of one account and
    not what a bank debits or pays to two accounts of one holder alike."""
    legs = [leg for leg in legs if leg.amount]
    ways = Counter(leg.direction > 0 for leg in legs)
    return (min(ways[True], ways[False]) >= KIN_EACH_WAY and len({leg.amount for leg in legs}) >= KIN_AMOUNTS
            and len({leg.balance for leg in legs} - {None, 0}) >= balances)


def _identical(left, right, related):
    """Whether two exports in several currencies state exactly the same rows, each under a number that stands on
    it alone. No row speaks against the one book then, and the currencies are counted together: they are dealings
    of the same holder. The balances of several currencies say nothing here (``WHOLE_FLAT``)."""
    numbers = {_serial(leg) for leg in left}
    if "" in numbers or len(numbers) < len(left) or Counter(left) != Counter(right):
        return None
    legs = [leg for leg in left if leg.amount and _to_second(leg)]
    shown = _rows_show(legs)
    return shown if all(map(ge, shown, WHOLE_FLAT)) or related and all(map(ge, shown[:2], WHOLE_FLAT)) and _kin_book(legs, 0) else None


# How ``_listed`` names its verdicts in their detail.
_LISTED_BARS = "bar=listed", "bar=row_for_row"
# The verdict of two numbers whose common rows count once and that are two accounts all the same (``_joined``).
ONCE = "counted_once"
# The verdict on two keys that agree only as far as one of them writes the time (``_roughly_coinciding``).
ROUGH = "copy_time_open"
# The verdict on the keys whose comparison stopped with an error: their equal rows are asked about, and the case says that
# its comparison is not complete (``unread``).
BROKEN = "copy_unread"
# Two numbers under which one table lists what may be one book, where only the original rows could show it (``same_cells``)
# and one of them cannot be read: the answer of an earlier comparison of the same rows stands, or else every row counts and
# is asked about (``same_side_pairs._copied_rows``).
UNREAD_CELLS = "copy_original_unread"


# A number with fewer digits is an end or a beginning of one: it names nobody by itself.
COMPLETE_NUMBER = 8
_MASK = re.compile(r"[*＊×xX●•·.…#?？]")


def _party_number(text):
    """A counterparty number as compared: without blanks, dashes and leading zeros. Blank where none is given."""
    if not counterparty.given(text):
        return ""
    text = re.sub(r"[\s\-‐-―_/]+", "", unicodedata.normalize("NFKC", text)).upper()
    return text.lstrip("0") or text


def same_party(one, other):
    """What two rows alike in all else say of their counterparty, each ``(number, name)``: ``same``, ``apart``, or
    ``unsure`` where neither is shown. The rule of 2026-12-26 for one table that lists a book under two numbers:

    ================================================  ======  ========================
    Counterparty of the two rows                      Result  The two rows
    ================================================  ======  ========================
    Numbers equal, but for blanks, dashes and zeros   same    count once
    Neither has a number, and the names are equal     same    count once
    Nothing is written on either                      same    count once
    Two complete numbers that differ                  apart   both count
    Names that are clearly two parties                apart   both count
    Number or name on one of the two only             unsure  both count, and are asked
    One number masked, shortened or part of the other unsure  both count, and are asked
    ================================================  ======  ========================

    Money that passes through two accounts of one holder in one second leaves rows alike in time, amount, balance and
    transaction number on both, and only the counterparty tells that they are two postings.
    """
    (number, name), (peer, other_name) = one, other
    number, peer = _party_number(number), _party_number(peer)
    name, other_name = (text if counterparty.given(text, name=True) else "" for text in (name, other_name))
    if name and other_name and strangers({name}, {other_name}):
        return "apart"
    if number and peer:
        if number == peer:
            return "same"
        whole = all(len(text) >= COMPLETE_NUMBER and not _MASK.search(text if text.isdigit() else re.sub(r"[A-W-Z]", "", text))
                    for text in (number, peer))
        return "apart" if whole and number not in peer and peer not in number else "unsure"
    if number or peer or bool(name) != bool(other_name):
        return "unsure"
    return "same" if holder(name) == holder(other_name) else "unsure"


# Consecutive rows that two books state alike before all their equal rows are asked about, balances or none: so many, of so
# many amounts. Two accounts one payer pays alike in one second hold rows of their own between the payments.
RUN_ROWS, RUN_AMOUNTS = 3, 3
RUN = " run=1"


def _alike_stretch(left, right):
    """Whether two books state the same rows (time, direction, amount) for a stretch without a row that one of them lacks."""
    books = []
    for side in (left, right):
        books.append(book := {})
        for leg in side:
            if leg.amount:
                book.setdefault(leg.clock[1], Counter())[leg.direction, leg.amount] += 1
    rows, amounts = 0, set()
    for at in sorted(books[0].keys() | books[1].keys()):
        if (stated := books[0].get(at)) != books[1].get(at):
            rows, amounts = 0, set()
            continue
        rows += sum(stated.values())
        amounts |= {amount for _, amount in stated}
        if rows >= RUN_ROWS and len(amounts) >= RUN_AMOUNTS:
            return True
    return False


def _unexplained(legs):
    """Those of ``legs``, one book in the order of time, whose balance says more than its amounts. A book that starts from
    nothing, or was emptied, leaves balances that follow from what came since: two new accounts paid alike have them too."""
    legs = sorted((leg for leg in legs if leg.balance is not None and leg.amount), key=lambda leg: leg.clock[1])
    nothing = min((leg.clock[1] for leg in legs if not leg.balance or not _before(leg)), default=None)
    return [leg for leg in legs if (nothing is None or leg.clock[1] < nothing) and leg.balance != leg.amount]


def _hours_paid(legs):
    """The hours of the day at which ``legs``, none of them in a run (``_singly``), pay beside a balance, and on how many days.
    What stands with one counterparty (``STANDING_AMOUNT``) tells none, nor what leaves again the balance it left before,
    as a sweep does, unless as many counterparties as a sweep never has are paid so: an account that passes everything on
    leaves nothing each time. A time written to the minute tells its hour."""
    paid = [leg for leg in legs if leg.direction < 0 and leg.amount and leg.balance is not None and not leg.clock[2]]
    amounts, left = Counter((leg.currency, leg.counter.strip(), leg.amount) for leg in paid), {}
    for leg in paid:
        left.setdefault((leg.currency, leg.balance), []).append(leg.counter.strip())
    at = [leg.clock[1] for leg in paid if amounts[(leg.currency, leg.counter.strip(), leg.amount)] <= STANDING_AMOUNT and (
        len(parties := left[(leg.currency, leg.balance)]) <= STANDING_AMOUNT or len({*parties} - {""}) >= PAID_PARTIES)]
    return len({stamp.hour for stamp in at}), len({stamp.date() for stamp in at})


def _own_book(matched, sides):
    """Whether the rows two listings share are the dealings of one holder, and not what a batch may pay or debit two accounts
    alike (rulings of 2026-12-29). The holder pays at many hours of the day (``_hours_paid``; a row without a clock tells
    none), a balance beside each payment, 0 as well, and what is paid in one run (``_singly``) is left out: a company may pay a payroll in
    halves from two accounts it funds alike, and every balance agrees. Two or three people make no run, and are paid once a month:
    so the rest goes to ``PAID_PARTIES`` counterparties. Beside that either many amounts (``PAID_AMOUNTS``), or dealings both ways (``_kin_book``) whose balances the amounts alone do not explain in
    either listing (``_unexplained``)."""
    single = _singly(matched)
    paid = [leg for leg in single if leg.direction < 0 and leg.amount and leg.balance is not None]
    if not all(map(ge, _hours_paid(paid), (OWN_HOURS, OWN_DAYS))) or len(_sides(paid)[1]) < PAID_PARTIES:
        return False
    if _amounts(paid) >= PAID_AMOUNTS and len({leg.balance for leg in single} - {None}) >= LISTED_BALANCES:
        return True
    told = [{(leg.clock, leg.direction, leg.amount, leg.balance) for leg in _unexplained(side)} for side in sides]
    return _kin_book([leg for leg in single if all((leg.clock, leg.direction, leg.amount, leg.balance) in side for side in told)], CONTAINED_BALANCES)


def _own_serials(matched, only, sides, own, received):
    """Whether the bank's own transaction numbers show the payments two listings share to be one holder's (ruling of
    2026-12-29): the bank gives two payments two. ``own``: the shared rows under a number the bank issued (``issued_numbers``), in a
    column that names it the bank's (``BANK_SERIALS``) and on that row alone in either listing; an order's, a voucher's or a
    customer's number stands on both halves of what a program pays from two accounts. Payments made in one run are left out,
    the others go to ``PAID_PARTIES`` counterparties on ``OWN_DAYS`` days. A bank that pays one instruction in halves from
    two accounts may give both one number: so either list holds every row of the other, what comes in included, and
    another party's payment to the holder (``received``) is among them, under such a number."""
    numbers = [Counter(map(_serial, side)) for side in sides]
    told = [leg for leg in _singly(matched) if leg.amount and leg in own and all(count[_serial(leg)] == 1 for count in numbers)]
    paid = [leg for leg in told if leg.direction < 0]
    return (not any(only) and len(_sides(paid)[1]) >= PAID_PARTIES and len({leg.clock[1].date() for leg in paid}) >= OWN_DAYS
            and any(leg.direction > 0 and received(leg) for leg in told))


def _whole_listing(rows, sides, stated=False):
    """Whether what one table lists under two numbers proves one book whatever number its rows bear: neither number has a
    row of its own, every row states a balance and each follows from the one before it in its currency, and the rows are the holder's own
    dealings (``_own_book``; ``stated``: the case writes the two as card and account). ``rows``: those both state."""
    if any(len(side) != len(rows) for side in sides) or any(leg.balance is None or not leg.direction for leg in rows):
        return False
    try:
        return (stated or _own_book(rows, sides)) and all(
            _posting_order([(leg, False) for leg in rows if leg.currency == unit]) is not None for unit in {leg.currency for leg in rows})
    except _Unsettled:
        return False


def _listed(left, right, same_cells=None, party=lambda leg, side: {(leg.counter, "")}, proved=False, batch=_no_batch, stated=False, named=lambda leg: False,
            received=lambda leg: False):
    """Whether one table lists one book under two own numbers, so that a row both state counts once: the verdict, or
    None where this does not show it. Whether the two numbers are one account as well is another question (``Copies.own``).

    Two rows are one where the time, direction, amount, balance, transaction number and counterparty are the same
    (``same_party``; ``party``: what a leg's records write of theirs). A text or a place written otherwise tells nothing
    apart. Where the balances
    move, one listing has to hold ``LISTED_SHARE`` of the shorter one's rows, their counterparties aside; what either
    holds alone counts, and the two are two books where each holds money alone that came and went, or that no one book
    holds. Where they do not move, or so few are left, nothing but the own number may differ in any row (``same_cells``:
    whether the original rows of the shorter stand in the other cell for cell; None where one of them cannot be read:
    the verdict is then ``open`` for ``UNREAD_CELLS``). Where they do not move at all, the
    two lists are equal row for row as well, and ``STILL_SERIALS`` transaction numbers that are no counter stand in
    both, or without numbers ``STILL_ROWS`` rows at as many seconds (2026-12-26).
    ``proved``: the rule for two files finds one book, so balances of rows without a transaction number, or with a counter, count as well;
    alone they do not, for wages paid in batches move two accounts alike. So do they where the rows are the whole proof
    (``_whole_listing``): a short number, a counter, a batch's or none then leaves nothing open. ``batch``: which numbers the case shows to name one.
    ``stated``: the case writes the two numbers as card and account of one book (``written_as_one``); without that the rows
    have to show the holder's own dealings (``_own_book``), or the bank's own numbers do (``_own_serials``; ``named``: whether
    the column of a row's number names it so; ``received``: whether another party than the holder paid what a row receives).
    """
    # The cell as the table writes it, a word too: here it is one table's, and ``posted_apart`` reads it so.
    def written(leg):
        return (leg.serial or "").strip()

    def slot(leg):
        return leg.currency, leg.clock, leg.direction, leg.amount, leg.balance, written(leg)

    def agree(one, other):
        return all(same_party(ours, theirs) == "same" for ours, theirs in product(party(one, 0), party(other, 1)))

    only = [list(left), list(right)]
    pairs = _pair_up(only, lambda leg: (slot(leg), leg.counter), agree)
    pairs += _pair_up(only, slot, agree)
    shorter = min(len(left), len(right))
    # A row whose counterparty is written on one of the two alone is no other book's: it counts, and is asked about
    # (``_by_party``), however many there are. Rows of two parties speak for two books.
    unsure = _pair_up([list(side) for side in only], slot, lambda one, other: not any(
        same_party(ours, theirs) == "apart" for ours, theirs in product(party(one, 0), party(other, 1))))
    if not pairs or len(pairs) + len(unsure) < LISTED_SHARE * shorter:
        return None
    issued = set.intersection(*(issued_numbers((leg.clock[1], leg.direction, written(leg)) for leg in side) for side in (left, right)))
    issued -= batch(issued & {written(one) for one, _ in pairs})
    numbered = [one for one, _ in pairs if written(one) in issued and one.amount]
    proved = proved or _whole_listing([one for one, _ in pairs], (left, right), stated)
    balances = len({one.balance for one, _ in pairs if one.amount and (proved or written(one) in issued)} - {None, 0})
    if not proved:
        balances = min(balances, len({written(one) for one in numbered}))
    rows = len({(one.clock, written(one)) for one in numbered})
    matched, bar, alike = [_fuller(*pair) for pair in pairs], None, True
    if balances >= CONTAINED_BALANCES:
        # One posting read with either direction is written alike and speaks for no second book.
        apart = [list(side) for side in only]
        # Rows alike in all but the counterparty count twice, and leave the balances as they are.
        _pair_up(apart, slot, lambda one, other: True)
        # So does a row whose transaction number one of them leaves blank.
        _pair_up(apart, lambda leg: slot(leg)[:-1], lambda one, other: not (written(one) and written(other)))
        # Nor does a posting the two date a day apart, all else equal: neither holds it alone. It counts for nothing above,
        # and whether it is one is read from the balances around it below (``_one_date``).
        _pair_up(apart, _undated, lambda one, other: one.balance is not None and _one_dating(one, other))
        _pair_up(apart, lambda leg: slot(leg)[:2] + slot(leg)[3:], lambda one, other: bool(written(one)))
        if not all(apart) or not (_passed_through(matched, apart) or _parted(
                [leg for leg in matched if leg.balance is not None], apart)):
            bar = "listed"
    elif (len(pairs) == shorter and (rows >= LISTED_ROWS and balances >= LISTED_BALANCES
                                      or len(left) == len(right) and len({one.balance for one, _ in pairs} - {None}) < 2 and (
                len({written(one) for one, _ in pairs} & issued) >= STILL_SERIALS
                or len({one.clock for one, _ in pairs if one.to_second and one.clock[2] is False}) >= STILL_ROWS))
          and all(one.counter == other.counter for one, other in pairs)
          and (same_cells is None or (alike := same_cells()) is not False)):
        bar = "row_for_row"
    if bar is None or not stated and not _own_book(matched, (left, right)) and not _own_serials(
            matched, only, (left, right), {leg for leg in matched if written(leg) in issued and named(leg)}, received):
        return None
    # A word is no number here: standing once in each list, it makes no two payments one.
    numbers = [Counter(map(_serial, side)) for side in (left, right)]
    alone = [{leg for leg in side if _serial(leg) and count[_serial(leg)] == 1} for side, count in zip((left, right), numbers)]
    held = [list(side) for side in only]
    shifted = _pair_up(only, _undated, lambda one, other: one.balance is not None and _one_dating(one, other) and agree(one, other))
    dated = _one_date(matched, shifted, alone) if shifted else []
    found = (*((one, other, None) for one, other in pairs if one != other or one.balance is None or not one.amount), *dated)
    # What is left to one number alone, over the days both cover: a row outside them may be cut off, not another's.
    for side, legs in enumerate(held):
        for pair in dated:
            legs.remove(pair[side])
    first, last = (outer(inner(leg.clock[1] for leg in side) for side in (left, right)) for outer, inner in ((max, min), (min, max)))
    # Nor does a date alone tell on which side of the cut a row of that day stands.
    own = any(first < leg.clock[1] < last if leg.clock[2] else first <= leg.clock[1] <= last for legs in held for leg in legs)
    return Copies(*(("open", UNREAD_CELLS) if alike is None else ("same", None)), len(pairs), len(left) - len(pairs), len(right) - len(pairs),
                  f"rows={len(pairs)} numbered={rows} balances={balances} shifted={len(shifted)} own={int(own)} bar={bar}", found,
                  alike=len(pairs), own=own)


def copies(left, right, *, bar=BAR, sourced=False, related=False, batch=_no_batch, banks=None):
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

    Or without a chain, where one export states the other row for row
    (``_whole``): one of the two holds all but ``ALONE_SHARE`` of its rows in
    common with the other, no row is written otherwise in both, and the rows
    in common are as many and as varied as ``WHOLE`` asks, more so where the
    balances carry nothing from row to row or are left out (``WHOLE_FLAT``).
    What one export leaves blank contradicts nothing. The rows one export
    holds alone stay postings of their own; where both hold some over one
    stretch of time, one book must hold them all (``_parted``). The detail
    ends with ``bar=`` and the bar met. No
    serial lowers it, for one batch number stands on each account a batch
    pays or debits. Two numberings of the same rows meet a bar of their own
    (``WHOLE_RENUMBERED``).

    By either way, where one export holds rows of its own at the edge of the
    days both cover and the other goes on beyond them, the other has to go on
    from there: two accounts may part one after the other. And the two do not
    each hold money alone that came and went between rows both state
    (``_passed_through``).

    ``sourced``: the caller read the serials' own columns and vetoed bank
    numbers that differ. What twins remain need an independent balance proof
    and do not count toward the bar.

    The caller still applies what no pair of exports can show: names,
    members paying each other and another ledger that posts to each of the
    two. An ``open`` reason names what stood against the
    pair or what the longest stretch lacked (``copy_short_<what>``).
    """
    left, right = list(left), list(right)
    if not left or not right:
        return Copies("open", "copy_no_overlap", 0, len(left), len(right))
    currencies = {leg.currency for leg in left} & {leg.currency for leg in right}
    if not currencies:
        return Copies("open", "copy_no_overlap", 0, len(left), len(right))
    if len(currencies) > 1 and (shown := _identical(left, right, related)):
        counts = " ".join(f"{name}={count}" for name, count in shown._asdict().items())
        return Copies("same", None, len(left), 0, 0, f"numbered={len(left)} book {counts} related={int(related)} bar=identical",
                      tuple((leg, leg, None) for leg in left if leg.balance is None or not leg.amount), alike=len(left),
                      book=shown)
    if len(currencies) > 1 or any(leg.currency not in currencies for side in (left, right) for leg in side):
        # An identity applies to the whole key, and no currency lends its count to another: one common
        # book proves it alone. Every other must hold nothing against it: one too short to prove the
        # identity itself supports it where both exports state the same rows of it, balances included.
        books = [copies((leg for leg in left if leg.currency == unit),
                        (leg for leg in right if leg.currency == unit), bar=bar, sourced=sourced, related=related, batch=batch, banks=banks)
                 for unit in sorted(currencies)]
        reason = next((book.reason for book in books if book.reason in CLASHES), None)
        if not reason and (all(book.reason for book in books) or any(
                book.reason and not (book.reason.startswith("copy_short_") and _same_rows(left, right, unit))
                for unit, book in zip(sorted(currencies), books))):
            reason = "copy_currency_unproved"
        return Copies("open" if reason else "same", reason, sum(book.shared for book in books),
                      sum(book.only_left for book in books), sum(book.only_right for book in books),
                      " ".join(f"{unit} {book.detail}" for unit, book in zip(sorted(currencies), books)),
                      () if reason else tuple(pair for book in books for pair in book.paired),
                      not reason and all(book.renumbered for book in books), sum(book.alike for book in books),
                      max((book.book for book in books if book.book), default=None), any(book.parted for book in books),
                      any(book.passed for book in books))
    if len({leg.clock[0] for leg in (*left, *right)}) != 1:
        return Copies("open", "copy_clock_basis", 0, len(left), len(right))
    # The same stored :00 in these two exports can mean a minute and its
    # first second. Count it at the weaker precision. A third export must
    # neither lend precision to this pair nor take it away.
    coarse = {leg.posting() for side in (left, right) for leg in side if not _to_second(leg)}
    if coarse:
        left, right = ([leg._replace(to_second=False) if leg in coarse else leg for leg in side]
                       for side in (left, right))
    alone = [{leg for leg in side if _serial(leg) and written[_serial(leg)] == 1}
             for side in (left, right) for written in [Counter(map(_serial, side))]]
    ours = {_serial(leg): leg for leg in alone[0]}
    differing = [(ours[_serial(leg)], leg) for leg in alone[1] if _serial(leg) in ours
                 and ours[_serial(leg)] != leg and ours[_serial(leg)].direction == leg.direction
                 and not _one_writing(ours[_serial(leg)], leg) and not _one_dating(ours[_serial(leg)], leg)
                 and not _left_out(ours[_serial(leg)], leg)]
    exports = left, right
    first = max(min(leg.clock[1].date() for leg in side) for side in (left, right))
    last = min(max(leg.clock[1].date() for leg in side) for side in (left, right))
    left, right = ([leg for leg in side if first <= leg.clock[1].date() <= last] for side in (left, right))
    beyond = [[*_nearest([leg for leg in side if leg.clock[1].date() < first], after=False),
               *_nearest([leg for leg in side if leg.clock[1].date() > last], after=True)] for side in exports]
    held = Counter(left) & Counter(right)
    shared = sum(held.values())
    numbered = sum(count for leg, count in held.items() if leg in alone[0] and leg in alone[1])
    only = [list((Counter(side) - held).elements()) for side in (left, right)]
    # Equal legs under two numbers, each the only leg of its number: one posting cannot be told from
    # the other by anything but the number, and one ledger holds no two postings of one instant and
    # amount that leave one balance. They are compared as legs without a number.
    renumbered = not any(map(_serial, held)) and all(any(map(_serial, side)) for side in (left, right))
    as_one = [(one, other, None) for one, other in _pair_up(
        only, lambda leg: leg._replace(serial=None),
        lambda one, other: _serial(one) and _serial(other) and (
            renumbered or one in alone[0] and other in alone[1] and _plain(_serial(one)) != _plain(_serial(other))))]
    if renumbered:
        # A counterparty one of the two leaves blank contradicts nothing here either.
        as_one += [(one, other, None) for one, other in _pair_up(
            only, lambda leg: leg._replace(serial=None, counter=""),
            lambda one, other: _serial(one) and _serial(other) and _blank_or_same(one.counter.strip(), other.counter.strip()))]
    twins = [one._replace(serial=None, counter=one.counter.strip() or other.counter) for one, other, _ in as_one]
    # Postings the two exports write two ways, paired one to one on the movement and the day.
    rewritten = [(one, other, int((one.clock[2], not one.to_second) <= (other.clock[2], not other.to_second)))
                 for one, other in _pair_up(only, lambda leg: (leg.clock[1].date(), leg.direction, leg.amount, leg.balance),
                                            lambda one, other: one.balance is not None and _one_writing(one, other))]
    written = [_fuller(one, other) for one, other, _ in rewritten]
    # Postings the two exports date a day apart, all else equal: the leg as each export dates it.
    shifted = _pair_up(only, _undated, lambda one, other: one.balance is not None and _one_dating(one, other))
    # Postings whose balance one of the two leaves out.
    filled = _pair_up(only, lambda leg: (leg.clock, leg.direction, leg.amount), _left_out)
    renumbered = renumbered and bool(twins)
    level, counts, book = _whole([*held.elements(), *(twins if renumbered else ()),
                            *(_fuller(one, other) for one, other, _ in rewritten if _to_second(one) and _to_second(other))],
                           only, (left, right), renumbered, [_fuller(one, other) for one, other in filled], related, batch, banks)

    def verdict(status, reason=None, legs=None, placed=(), dated=None, found=()):
        detail = f"numbered={numbered} twins={len(twins)} two_ways={len(written)} shifted={len(shifted)}"
        if filled:
            detail += f" unbalanced={len(filled)}"
        if differing:
            fields = Counter(name for pair in differing for name, one, other in zip(Leg._fields, *pair) if one != other)
            detail += " differs " + " ".join(f"{name}={count}" for name, count in sorted(fields.items()))
        if legs is not None:
            detail += " " + " ".join(f"{name}={count}" for name, count in _shown(filter(_to_second, legs)).items())
            detail += f" coarse={sum(not _to_second(leg) for leg in legs if leg.amount)} placed={len(placed)}"
        detail += f" book {counts}"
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
        return Copies(status, reason, shared, len(only[0]), len(only[1]), detail,
                      (*as_one, *rewritten, *(() if dated is None else ((*pair, 1 - dated) for pair in shifted)), *found
                       ) if status == "same" else (), renumbered and status == "same",
                      shared + len(as_one) + len(rewritten) + len(filled), book, passed=passed_through)

    def unproved(reason):
        """The verdict where no one order of both was found, and whether their own rows part them."""
        found = verdict("open", reason)
        # Rows alike without a balance keep their place in time and show nothing of what stood between them.
        if not (passed_through or _parted(together, only, beyond, inside=False)
                or _parted([leg for leg in together if leg.balance is not None], only)):
            return found
        return found._replace(parted=True, detail=found.detail.replace(" book ", " parted book ", 1))

    def short(legs, placed):
        """What a stretch lacks of the bar, or None: on its legs to the second, or with the placed ones
        under the higher count."""
        strict = _shown(filter(_to_second, legs))
        lacking = next(("copy_short_" + name for name in strict if strict[name] < getattr(bar, name)), None)
        wide = _shown([leg for leg in legs if _to_second(leg) or leg in placed])
        if lacking and wide["rows"] >= bar.placed_rows and all(wide[name] >= getattr(bar, name) for name in wide):
            return None
        return lacking

    together = [*held.elements(), *twins, *written, *(_fuller(one, other) for one, other in filled)]
    passed_through = _passed_through(together, only)
    if differing:
        return verdict("open", "copy_serial_differs")
    if passed_through or _parted(together, only, beyond, inside=False):
        return unproved("copy_union_open")
    if twins and not numbered and level != "renumbered":
        return verdict("open", "copy_two_numberings")
    if not renumbered and len(twins) > TWIN_SHARE * (shared + len(twins)):
        return verdict("open", "copy_twin_serials")
    if level and (renumbered or not twins):
        # Legs no later reading of the case takes together: it compares legs of an amount on a balance.
        unread = [leg for leg in held.elements() if leg.balance is None or not leg.amount]
        joined = verdict("same", legs=list(held.elements()),
                         found=(*((leg, leg, None) for leg in unread), *((*pair, None) for pair in filled),
                                *(_one_date((*held, *written), shifted, alone) if shifted else ())))
        return joined._replace(detail=f"{joined.detail} bar={level}")
    if not shared:
        return unproved("copy_no_overlap")
    if any(leg.balance is None for leg in (*left, *right)):
        return unproved("copy_balance_missing")
    # With the original column roles, a number mismatch has no positive
    # weight. Keep the whole denominator above and the movement in the
    # balance chain below. The bare comparison has no such source evidence.
    alike = list(held.elements())
    if not sourced:
        alike.extend(twins)
    if (reason := short(alike, set(alike))) and not (only[0] and only[1]):
        # Too little to join them and nothing against it. Where each holds rows of its own over the days
        # both cover, the chain below has to take them all before the pair is merely short.
        return verdict("open", reason, alike)
    rest = [(leg, 2) for leg in alike] + [(leg, 0) for side in only for leg in side]
    if sourced and twins:
        # A weak reference or a canonical spelling alone cannot fold a
        # posting. Require a unique instant and both adjacent balance links.
        for side in exports:
            instants = Counter(leg.clock[1].replace(microsecond=0) for leg in side)
            coarse_days = {leg.clock[1].date() for leg in side if leg.clock[2]}
            minutes = {leg.clock[1].replace(second=0, microsecond=0) for leg in side if not leg.to_second}
            if any(instants[leg.clock[1].replace(microsecond=0)] != 1 or leg.clock[1].date() in coarse_days
                   or leg.clock[1].replace(second=0, microsecond=0) in minutes for leg in twins):
                return unproved("copy_union_open")
        # An unshared movement must close on both sides in _posting_order.
        rest.extend((leg, 0) for leg in twins)
    # First as the exports state them: legs that can stand as two postings of one ledger are two. Then
    # each posting written or dated two ways taken once, under either of its dates.
    readings = [rest + [(leg, 0) for leg in (*written, *(leg for pair in shifted for leg in pair))]] + [
        rest + [(leg, 1) for leg in written] + [(pair[side], 1) for pair in shifted]
        for side in ((0, 1) if shifted else (0,)) if written or shifted]

    def stretch(union, order, dated):
        """The verdict on the longest closed stretch of one reading, or on one that meets the bar."""
        if sourced and twins and (union[order[0]][0] in twins or union[order[-1]][0] in twins):
            return 0, unproved("copy_union_open")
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
        return len(stretches), verdict("open" if reasons[met] else "same", reasons[met], stretches[met],
                                       placed & set(stretches[met]), dated=dated)

    found, joined, reason = None, [], "copy_union_open"
    for position, union in enumerate(readings):
        try:
            order = _posting_order(union)
        except _Unsettled:
            reason = "copy_order_unsettled"
            break
        if order is None:
            continue
        gaps, latest = stretch(union, order, position - 1 if position else None)
        if not position:
            return latest
        # The dates of either export may be the ones the balances follow: of the readings that meet the bar,
        # the one the balances break in least.
        if latest.status == "same":
            joined.append((gaps, position, latest))
        found = found or latest
    return min(joined)[-1] if joined else found or unproved(reason)


# ---------------------------------------------------------------------------
# The case reading. The tables are derived. While nothing reads them they are
# written only where the switch asks for it (enabled), after each write of the
# case and in a transaction of their own (read_later), so that reading them
# cannot fail an import.

# What speaks against two keys being one ledger, beyond their not being proved one: a class holding
# such a pair is dissolved.
CLASHES = frozenset({"copy_union_open", "copy_serial_differs", "copy_twin_serials", "names_differ", "members_transact",
                     "voucher_differs", "number_differs", "ledger_scope_differs", "copy_currency_unproved",
                     "balance_withheld", "copy_clock_basis", "copy_two_numberings",
                     "counter_posts_twice", "transfers_unsettled"})
# Of them, those by which the case shows two ledgers whatever the rows have alike.
_TWO_LEDGERS = frozenset({"names_differ", "ledger_scope_differs", "members_transact", "counter_posts_twice"})
# Checks a pair the rule joins must also pass, each ``(left legs, right legs) -> reason or None``: a
# reason keeps the two keys apart, and their class with them, and the nodes are marked as possibly
# counted twice. Each reason starts with ``_SET_APART``. A check reads what the exports state, never
# a number of a case. None stands for this release.
SET_APART = ()
_SET_APART = "set_apart_"
# A leg that more ledgers than this state alike is a batch leg (one payer, one
# number, many payees): its ledgers are not compared for it.
PAIR_FAN = 16

# The other end's number is compared as written, but for how a whole number is split (account_keys).
_OWN = f"""select id,self_account k,raw_self_account raw_k,coalesce(trim(trade_no),'') serial,trade_time,trade_time_utc,
        amount,currency,balance,payer_account payer,payee_account payee,
        case when payee_account=self_account and payer_account<>self_account then 1
             when payer_account=self_account and payee_account<>self_account then -1 end dir,
        coalesce({account_keys.sql_full_number("case when payee_account=self_account then raw_payer_account else raw_payee_account end")},'') counter,
        case when payee_account=self_account then payer_name else payee_name end counter_name,
        trim(coalesce(self_name,'')) own_name
    from ledger_book_flows where case_id=? and coalesce(self_account,'')<>''"""
# What makes two records one leg, and a compact key of it for the first pass over a case.
_SLOT = "trade_time,trade_time_utc,amount,currency,balance,dir"
_COUNTED = "trade_time is not null and balance is not null and amount>0 and dir is not null"


# ---------------------------------------------------------------------------
# What the case holds against two keys whose exports read as one ledger.

_BRACKETED = re.compile(r"[(\[{（【〔]([^)\]}）】〕]*)[)\]}）】〕]")


def bracketed(text):
    """What stands in each pair of brackets of a compared text."""
    return _BRACKETED.findall(text)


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
    if one == other:
        return True
    if "*" in one and "*" in other:
        # Both wildcards can cover arbitrary text, including each other's
        # inner literals. Only anchored prefixes and suffixes can conflict.
        a, b = one.split("*"), other.split("*")
        return ((a[0].startswith(b[0]) or b[0].startswith(a[0]))
                and (a[-1].endswith(b[-1]) or b[-1].endswith(a[-1])))
    masked, plain = (one, other) if "*" in one else (other, one)
    return "*" in masked and re.fullmatch(".*".join(map(re.escape, masked.split("*"))), plain) is not None


def names_apart(left, right):
    """Whether two keys are held under names none of which can be one name.

    Each side is the set of names its exports write. Two keys are apart only
    where both state a name and no name of one can be a name of the other.
    """
    def stated(side):
        names = {found for found in map(holder, side) if found[0]}
        # A masked spelling is not an alternative to a known full name.
        return {name for name in names if "*" not in name[0]} or names

    left, right = stated(left), stated(right)
    return bool(left and right) and not any(_may_be(ours, theirs) for ours in left for theirs in right)


# A name that is no holder's: an account money waits in, or one masked or unread in part.
# Or a bank's or a clearing house's own: what goes back, or is sent through one, is often booked under it.
_NO_HOLDER = re.compile("清算|过渡|暂收|暂付|挂账|待处理|待划转|内部户|备付金|应付|应收|[某×●○□?？]"
                        "|内部[账帐]|在途|归集|往[账帐]|来[账帐]|跨行|银行|支行|分行|营业部|信用社|信用合作|信用联社|农信|储蓄所|汇划|汇款|汇兑|退汇|退款|往来|专户"
                        "|结算|网联|银联|支付|财付通")
_HAN = re.compile("[一-鿿]")


def _abridges(short, long):
    """Whether `short` is `long` with characters left out, wherever they stood."""
    rest = iter(long)
    return all(character in rest for character in short)


def strangers(left, right):
    """Whether no name of one side can be the other's, however it was cut short, transcribed or left unsettled.
    One wrong character cannot be told from another holder."""
    if not names_apart(left, right) or any(
            counterparty.is_placeholder(name, name=True) or _NO_HOLDER.search(name) for name in (*left, *right)):
        return False
    ours, theirs = ([holder(name)[0] for name in side] for side in (left, right))
    return not any(_abridges(one, other) or _abridges(other, one) or sorted(one) == sorted(other)
                   or bool(_HAN.search(one)) != bool(_HAN.search(other)) for one in ours for other in theirs)


def _holder_conflict(names):
    """An overlap is not clearance. Even one key can state incompatible holders."""
    stated = {name for raw in names if counterparty.given(raw, name=True) and (name := holder(raw))[0]}
    return any(not _may_be(one, other) for one, other in combinations(stated, 2))


def _related(one, other):
    """Whether one own number is the other with a few digits more, as an account and its sequence are
    (``NUMBER_STEM``), or with a currency's code and a digit behind it. Numbers that only begin alike were issued in one
    batch and say nothing."""
    short, long = sorted((one, other), key=len)
    if (ledger := account_keys.currency_ledger(long)) and ledger[1] == short:
        return True
    return (long.isdigit() and len(short) >= NUMBER_STEM and 0 < len(long) - len(short) <= NUMBER_TAIL
            and long.startswith(short))


def written_as_one(case_id, keys):
    """The pairs of ``keys`` the case writes as one book: a card and the account a row of a statement, or the account table,
    writes beside it, or two cards of that account. A card written beside two accounts tells neither."""
    held = defaultdict(set)
    for row in _query("""select distinct own_card card,own_account account from flow_source_cards where case_id=? and own_card<>own_account
            and coalesce(own_account,'')<>'' and (own_card in (select unnest(?::varchar[])) or own_account in (select unnest(?::varchar[])))
        union select distinct said->>'$.card',said->>'$.account'
            from (select json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                  join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                  where f.case_id=? and f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"'))
            where said->>'$.role'='account'""", [case_id, keys, keys, case_id]):
        card, account = (account_keys.full_number(row[name] or "") for name in ("card", "account"))
        if card and account and card != account:
            held[card].add(account)
    books = defaultdict(set)
    for card, accounts in held.items():
        if len(accounts) == 1:
            books[account := min(accounts)] |= {card, account}
    whole = defaultdict(set)
    for key in keys:
        whole[account_keys.full_number(key)].add(key)
    return {frozenset(pair) for numbers in books.values()
            for pair in combinations(sorted({key for number in numbers for key in whole.get(number, ())}), 2)}


def _declared_names(case_id):
    """``{number: holder names}`` as the account tables of the case print them, for the account and the card of each entry."""
    found = defaultdict(set)
    for row in _query("""select distinct said->>'$.card' card,said->>'$.account' account,trim(said->>'$.name') as holder
            from (select json_extract_string(f.details_json,'$.resolution_evidence')::json said from import_records f
                  join evidence_sources b on b.case_id=f.case_id and b.source_id=f.source_id and b.active
                  where f.case_id=? and f.disposition='auxiliary' and contains(f.details_json,'"resolution_evidence"'))
            where said->>'$.role'='account' and coalesce(trim(said->>'$.name'),'')<>''""", [case_id]):
        for number in {account_keys.full_number(row[name] or "") for name in ("card", "account")} - {"", None}:
            found[number].add(row["holder"])
    return found


def _named_apart(case_id, pairs):
    """Those of ``pairs`` of related numbers that the case names as two accounts: rows stand under a third number that is one
    of the two with a sequence, or the reverse, or the rows of each print a card and none in common."""
    if not pairs:
        return set()
    owns, cards = defaultdict(set), defaultdict(set)
    for row in _query("select distinct self_account own from ledger_book_flows where case_id=? and coalesce(self_account,'')<>''", [case_id]):
        owns[row["own"][:NUMBER_STEM]].add(row["own"])
    for row in _query("""select distinct f.self_account own,c.own_card card from flow_source_cards c join ledger_book_flows f
            on f.case_id=c.case_id and f.id=c.flow_id where c.case_id=? and f.self_account in (select unnest(?::varchar[]))
            and coalesce(c.own_card,'')<>'' and c.own_card<>f.self_account""", [case_id, sorted({key for pair in pairs for key in pair})]):
        cards[row["own"]].add(row["card"])
    return {(left, right) for left, right in pairs
            if any(_related(own, number) for own in owns[min(left, right, key=len)[:NUMBER_STEM]] - {left, right} for number in (left, right))
            or cards[left] and cards[right] and cards[left].isdisjoint(cards[right])}


def _short_book(left, right, stated, batch=_no_batch):
    """Whether two exports under an account number and that number with a sequence (``_related``) show the same few rows:
    neither holds a row of its own over the days both cover, each common row bears a second, a balance and a number that
    stands on it alone and names no batch (``batch``; the number may only count the rows, ``BATCH_DAYS``), and together they show one account's dealings (``_kin_book``). A
    balance of zero proves nothing and speaks against nothing. Too few to call the numbers one account, but each row is
    one posting."""
    if stated.only_left or stated.only_right or stated.parted:
        return False
    common = list((Counter(left) & Counter(right)).elements())
    numbers = [Counter(map(_serial, side)) for side in (left, right)]
    return (len(common) == stated.shared and _kin_book(common) and not batch({_serial(leg) for leg in common}, BATCH_DAYS)
            and all(_to_second(leg) and leg.balance is not None and leg.amount and _serial(leg) and all(side[_serial(leg)] == 1 for side in numbers)
                    for leg in common))


def _slot(stamp, utc, amount, balance):
    return balance_chain.clock(stamp, utc), amount, balance


class _Running:
    """The balance of one export at each instant it writes, to tell what it shows no posting of."""

    def __init__(self, slots):
        self.instants, self.dated, self.moved = {}, set(), {}
        for clock, amount, balance, direction in slots:
            if clock[2]:
                self.dated.add(clock[1].date())
            ends, starts, net = self.instants.setdefault(clock[:2], (set(), set(), []))
            ends.add(balance)
            starts.add(None if balance is None else balance - direction * amount)
            net.append(direction * amount)
            self.moved.setdefault((direction, amount), []).append((clock, balance))
        self.ordered = sorted(self.instants, key=lambda instant: instant[1])

    def runs_past(self, clock):
        """Whether the balance the export leaves the instant before ``clock`` with is, its own postings of
        that instant added, the one it starts the next with: it leaves out nothing that stayed on it."""
        if clock[2] or clock[1].date() in self.dated:
            return False
        at = bisect_left(self.ordered, clock[1], key=lambda instant: instant[1])
        here = at < len(self.ordered) and self.ordered[at] == clock[:2]
        if not at or at + here >= len(self.ordered):
            return False
        before, after = self.instants[self.ordered[at - 1]], self.instants[self.ordered[at + here]]
        left, reached = before[0] - before[1], after[1] - after[0]
        return (len(left) == len(reached) == 1 and None not in left | reached
                and left.pop() + sum(self.instants[clock[:2]][2] if here else ()) == reached.pop())


def transfers_apart(between, legs, unread, left, right, running=None):
    """How many records of the case move money between two keys as between two ledgers.

    ``between`` holds the records with one key at each end. A transfer
    between two ledgers is a debit on one and a credit on the other, each on
    its own balance. A record both exports hold as one leg, in one direction
    on one balance, is a posting of one ledger that names itself as its
    counterparty: an own transfer, an interest or fee row. Where the other
    export holds that instant, amount and balance with both ends under its
    own key, the direction is not written there and the leg is the same.

    ``running`` gives the other export's balances (``_Running``). A record
    that export does not hold moved nothing onto or off its ledger where its
    balance runs past that instant and it holds no leg of the amount the
    other way within ``ARRIVAL_DAYS`` that is its own: the money named the
    number and did not reach the ledger exported under it. Where each of the
    two names the other for one amount, one way and the other, however many
    days apart, the money did reach it.
    """
    moved = []
    for key, stamp, utc, amount, balance, direction in between:
        other = right if key == left else left
        slot = _slot(stamp, utc, amount, balance) if stamp is not None else None
        if key in (left, right) and slot is not None and balance is not None:
            if (*slot, direction) in legs.get(other, ()) or slot in unread.get(other, ()):
                continue
        moved.append((key, other, slot, balance, direction, amount))
    named = {(key, amount, direction) for key, _, _, _, direction, amount in moved}

    def passed_by(key, other, slot, balance, direction, amount):
        if (running is None or other not in legs or key not in (left, right) or slot is None or balance is None
                or (other, amount, -direction) in named):
            return False
        book, clock = running(other), slot[0]
        answers = any((at, amount, rest, -direction) not in legs.get(key, ())
                      and abs((at[1].date() - clock[1].date()).days) <= ARRIVAL_DAYS
                      for at, rest in book.moved.get((-direction, amount), ()))
        return not answers and book.runs_past(clock)

    return sum(not passed_by(*record) for record in moved)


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


def _leg(row, minutes):
    stamp = row["trade_time_utc"] or row["trade_time"]
    return Leg(row["serial"] or None, balance_chain.clock(stamp, row["trade_time_utc"] is not None),
               row["dir"], row["amount"], row["balance"], row["currency"],
               row["counter"] if counterparty.given(row["counter"]) else "", row["id"] not in minutes)


def _query(sql, params=None):
    """One statement of the comparison. Outside a transaction it runs in a short one of its own, as the
    reading runs them (one thread, joins in the written order): the writers' lock is held for that
    statement alone, and writers and readers go between two (``_read``)."""
    from . import db
    # A totals reader already owns a committed snapshot. Its q_raw enforces
    # a single SELECT and cannot enter a writer or read a newer revision.
    if db.in_read_snapshot() or getattr(db._transaction_state, "depth", 0):
        return db.q_raw(sql, params)
    with db.import_transaction(single_thread=True):
        return db.q_raw(sql, params)


def _run(sql, params=None):
    """``_query`` for a statement that returns no rows."""
    from . import db
    with nullcontext() if getattr(db._transaction_state, "depth", 0) else db.import_transaction(single_thread=True):
        db.x(sql, params)


# Source rows whose original cells ``_references`` reads in one statement.
REFERENCE_STRETCH = 32768


def _coinciding(case_id):
    """``({(left, right): records}, faint, bare, rough)``: the pairs of ledger keys that state a leg alike, those of
    them that number every such leg otherwise or state it without a balance, and those of these where
    neither writes a balance.

    Passes over the case's own records and no join of the case with
    itself: the first keeps a hash of each movement (time, amount, balance,
    direction) that two keys state, the second reads those. A serial or a
    counterparty one of the two leaves blank keeps no pair from being
    compared; a counterparty that differs does. A serial that differs does
    too, unless the rows alike but for it show ``FAINTLY_COMPARED`` balances
    and amounts: two exports may number one book otherwise. So does a balance
    one of the two leaves out, or both, unless such rows show as many
    amounts; a third pass finds them, where the case has rows without a
    balance. ``rough`` are pairs that agree only as far as one of the two
    writes the time (``_roughly_coinciding``), in ``SHORT_BALANCES`` balances
    or more. No pair of keys is compared otherwise.
    """
    from . import db
    pairs, otherwise, faint, bare = Counter(), {}, set(), set()
    # Two statements: one that reads the records twice builds every join of the view twice at once.
    twice = [row["h"] for row in _query(f"""select hash({_SLOT}) h from ({_OWN}) where {_COUNTED}
        group by h having min(hash(k))<>max(hash(k))""", [case_id])]
    for row in twice and _query(f"""with stated as (
            select list(distinct k order by k) ks,
                case when count(distinct serial)>1 or count(distinct counter)>1
                     then list(distinct {{'k':k,'serial':serial,'counter':counter}}) end written,
                case when count(distinct serial)>1 then {{'amount':amount,'balance':balance}} end moved
            from ({_OWN}) where {_COUNTED} and hash({_SLOT}) in (select unnest(?::ubigint[]))
            group by {_SLOT} having count(distinct k)>1)
        select ks,written,moved,count(*) shared from stated group by ks,written,moved""", [case_id, twice]):
        if len(row["ks"]) > PAIR_FAN:
            continue
        cells = {}
        for cell in row["written"] or ():
            cells.setdefault(cell["k"], set()).add(
                (_numbered(cell["serial"]), cell["counter"] if counterparty.given(cell["counter"]) else ""))
        for left, right in combinations(row["ks"], 2):
            if not cells or _compatible(cells[left], cells[right]):
                pairs[(left, right)] += row["shared"]
            elif _compatible({("", counter) for _, counter in cells[left]}, cells[right]):
                count, balances, amounts = otherwise.setdefault((left, right), (Counter(), set(), set()))
                count["rows"] += row["shared"]
                balances.add(row["moved"]["balance"])
                amounts.add(row["moved"]["amount"])
    for pair, (count, balances, amounts) in otherwise.items():
        if pair not in pairs and min(len(balances), len(amounts)) >= FAINTLY_COMPARED:
            faint.add(pair)
            pairs[pair] = count["rows"]
    unbalanced = {}
    for row in _unbalanced(case_id):
        cells = {}
        for cell in row["written"]:
            cells.setdefault(cell["k"], ({}, {}))[cell["blank"]][
                _numbered(cell["serial"]), cell["counter"] if counterparty.given(cell["counter"]) else ""] = True
        if len(cells) > PAIR_FAN:
            continue
        for left, right in combinations(sorted(cells), 2):
            (ours, blank), (theirs, empty) = cells[left], cells[right]
            one_sided = _compatible(ours, empty) or _compatible(blank, theirs)
            if one_sided or _compatible(blank, empty):
                count, amounts = unbalanced.setdefault((left, right), (Counter(), set()))
                count.update(rows=1, one_sided=one_sided)
                amounts.add(row["amount"])
    for pair, (count, amounts) in unbalanced.items():
        if pair not in pairs and len(amounts) >= FAINTLY_COMPARED:
            faint.add(pair)
            pairs[pair] = count["rows"]
            if not count["one_sided"]:
                bare.add(pair)
    rough = set()
    for pair, (rows, balances) in _roughly_coinciding(case_id).items():
        if pair not in pairs and len(balances) >= SHORT_BALANCES:
            faint.add(pair)
            rough.add(pair)
            pairs[pair] = rows
    return pairs, faint, bare, rough


def _roughly_coinciding(case_id):
    """``{(left, right): (rows, balances)}``: the keys that state one day, direction, amount and balance
    where one of the two writes the day or the minute alone, and no two numbers or other ends. No row of theirs meets
    another to the second, so that nothing else compares the two. A balance of zero, or of the amount itself (money
    that comes to an empty account), is no sign of one book."""
    found = {}
    for row in _query(f"""select balance,list(distinct {{'k':k,'at':moment,'dated':dated,'serial':serial,'counter':counter}}) written
            from (select *,coalesce(trade_time_utc,trade_time) moment,trade_time_utc is null and trade_time=trade_time::date dated
                from ({_OWN}) where {_COUNTED} and balance<>0 and balance<>amount)
            group by moment::date,trade_time_utc is null,amount,currency,balance,dir
            having min(k)<>max(k) and min(moment)<>max(moment) and bool_or(second(moment)=0)""", [case_id]):
        cells = {}
        for cell in row["written"]:
            counter = cell["counter"] if counterparty.given(cell["counter"]) else ""
            cells.setdefault(cell["k"], []).append((cell["at"], cell["dated"], {(_numbered(cell["serial"]), counter)}))
        if len(cells) > PAIR_FAN:
            continue
        for left, right in combinations(sorted(cells), 2):
            if any(_one_time(one, other) and _compatible(one[2], other[2]) for one, other in product(cells[left], cells[right])):
                rows, balances = found.setdefault((left, right), (Counter(), set()))
                rows["rows"] += 1
                balances.add(row["balance"])
    return {pair: (rows["rows"], balances) for pair, (rows, balances) in found.items()}


def _one_time(one, other):
    """Whether two ``(moment, day alone, …)`` of one day are one time as far as both state it."""
    (at, dated, *_), (also, undated, *_) = one, other
    return (at == also or dated or undated
            or at.replace(second=0, microsecond=0) == also.replace(second=0, microsecond=0) and 0 in (at.second, also.second))


def _unbalanced(case_id):
    """The movements two keys state at one time, some of their records or all without a balance."""
    stated = f"({_OWN}) where trade_time is not null and amount>0 and dir is not null"
    if not _query(f"select 1 from {stated} and balance is null limit 1", [case_id]):
        return []
    movement = "trade_time,trade_time_utc,amount,currency,dir"
    having = "having min(hash(k))<>max(hash(k)) and count(balance)<count(*)"
    hit = [row["h"] for row in _query(f"select hash({movement}) h from {stated} group by h {having}", [case_id])]
    return hit and _query(f"""select amount,
            list(distinct {{'k':k,'serial':serial,'counter':counter,'blank':balance is null}}) written
        from {stated} and hash({movement}) in (select unnest(?::ubigint[])) group by {movement} {having}""", [case_id, hit])


def _blank_or_same(ours, theirs):
    return not ours or not theirs or ours == theirs


def _compatible(ours, theirs):
    """Whether one ``(serial, counterparty)`` of ``ours`` and one of ``theirs`` differ in nothing both write."""
    parties = {}
    for serial, counter in theirs:
        for written in {serial, None}:
            parties.setdefault(written, set()).add(counter)
    return any(held and (not counter or counter in held or "" in held)
               for serial, counter in ours
               for held in ([parties.get(None)] if not serial else [parties.get(serial), parties.get("")]))


# How a statement heads the number of a transaction, and the number the bank itself gives it (``_own_serials``): "流水号" alone may be
# the customer's.
SERIAL_HEADINGS = frozenset(("交易流水号", "银行交易流水号", "银行流水号", "交易流水"))
BANK_SERIALS = SERIAL_HEADINGS | {"核心流水号"}


def _transaction_serial(cells, serial):
    from . import table_import
    return any(cell.get("field") == "trade_no" and (cell.get("raw") or "").strip() == serial
               and (cell.get("role") == "source_transaction_id" or cell.get("role") == "trade_no"
                    and table_import._norm(cell.get("column")) in SERIAL_HEADINGS)
               for cell in cells)


def _bank_serial(cells, serial):
    from . import table_import
    return any(cell.get("field") == "trade_no" and (cell.get("raw") or "").strip() == serial
               and table_import._norm(cell.get("column")) in BANK_SERIALS for cell in cells)


def _vouchers(cells):
    from .services import import_posting_overlap
    return {reading for cell in cells if cell.get("role") == "independent_voucher_reference"
            and (reading := import_posting_overlap._number_reading(cell.get("raw") or ""))}


def _references(case_id, keys):
    """Registered transaction serials on both sides, independent numbers and declared issuers, and the rows whose
    number stands under a heading of the bank's own (``BANK_SERIALS``).

    The mapped trade_no also carries vouchers, order numbers and legacy fallbacks.
    Use the physical row, including its reference role, never the file-wide mapping.
    """
    from . import same_side_pairs
    from .services import import_posting_overlap
    issued, references, numbered, issuers, own = set(), {}, set(), {}, set()
    has_numbers = bool(_query("select 1 from source_number_cells where case_id=? and kind='issued' limit 1",
                              [case_id]))
    # The records of these keys by their source row, kept once: the journal is then read a stretch of a
    # source at a time. One join of the two builds a hash table over the JSON of a large case.
    _run(f"""create or replace temp table ledger_identity_rows as
        select fs.source_id,fs.source_row,o.id,o.k,o.serial from flow_sources fs
        join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
        join (select id,k,serial from ({_OWN}) where k in (select unnest(?::varchar[]))) o on o.id=fs.flow_id
        where fs.case_id=? order by fs.source_id,fs.source_row""", [case_id, keys, case_id])
    try:
        for source in _query("""select source_id,min(source_row) low,max(source_row) high
                from ledger_identity_rows group by 1 order by 1"""):
            for low in range(int(source["low"]), int(source["high"]) + 1, REFERENCE_STRETCH):
                _step()
                stretch = [source["source_id"], low, low + REFERENCE_STRETCH - 1]
                for row in _query("""select l.id,l.k,l.serial,
                        json_extract_string(r.details_json,'$.source_field_evidence') cells,
                        json_extract_string(r.details_json,'$.source_field_evidence_limited') limited,
                        json_extract_string(r.details_json,'$.occurrence_scope') as scope,
                        json_extract_string(r.details_json,'$.trade_no_basis') basis
                    from import_records r
                    join (select * from ledger_identity_rows where source_id=? and source_row between ? and ?) l
                        on l.source_row=r.record_no
                    where r.case_id=? and r.source_id=? and r.record_no between ? and ?
                        and r.disposition in ('imported','duplicate')""", [*stretch, case_id, *stretch]):
                    if import_posting_overlap._declared(row["scope"]):
                        issuers.setdefault(row["k"], set()).add(balance_chain._issuer(row["scope"]))
                    if has_numbers:
                        numbered.add(row["id"])
                    cells = json.loads(row["cells"] or "[]")
                    if extra := _vouchers(cells):
                        references.setdefault(row["id"], set()).update((None, reading) for reading in extra)
                    if (not row["limited"] and not import_posting_overlap.is_placeholder(row["serial"])
                            and row["basis"] in (None, "source_transaction_id")):
                        if _transaction_serial(cells, row["serial"]):
                            issued.add(row["id"])
                        if _bank_serial(cells, row["serial"]):
                            own.add(row["id"])
    finally:
        # A failed drop must not hide why the reading failed; the next reading replaces the table.
        with suppress(Exception):
            _run("drop table if exists ledger_identity_rows")
    # Same role and member-byte fallback as the final same-side check. The
    # registered columns are independent of the mapped transaction serial.
    ids = sorted(numbered)
    for start in range(0, len(ids), 4096):
        for flow, records in same_side_pairs._rows(case_id, ids[start:start + 4096]).items():
            for record in records:
                if record["issued"]:
                    references.setdefault(flow, set()).update(record["issued"].items())
    return issued, references, issuers, own


def _tables(case_id, keys):
    """``{key: {(source, table): rows}}``: the tables that state the records of these keys."""
    found = {}
    for row in _query(f"""select o.k,fs.source_id,r.member_path,count(*) n from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join (select id,k from ({_OWN}) where k in (select unnest(?::varchar[]))) o on o.id=fs.flow_id
            where fs.case_id=? and r.disposition in ('imported','duplicate') group by all""", [case_id, keys, case_id]):
        found.setdefault(row["k"], {})[row["source_id"], row["member_path"]] = row["n"]
    return found


def _number_conflict(references, records, renumbered=False):
    """Why the numbers of ``records`` exclude that they are one posting. Of two exports that number their
    rows otherwise (``renumbered``) only a voucher speaks, which no bank numbers anew."""
    readings = {}
    for flow in records:
        for key, value in references.get(flow, ()):
            value = tuple((kind, _plain(text)) for kind, text in value) if len(value) == 1 else value
            if readings.setdefault(key, value) != value and not (renumbered and key is not None):
                return "voucher_differs" if key is None else "number_differs"
    return None


def _serial_conflict(left, right, issued):
    """Compare active bank transaction cells, including credits, in the same posting slot.

    Only differing legs need a second index. Keep currency, clock, direction
    and counterparty in the key. A voucher on another row bearing the same
    text is not evidence that this one is a transaction ID.
    """
    from .services.import_posting_overlap import _number_reading

    def readings(side, other):
        found = {}
        for leg, records in side.items():
            if leg not in other and not issued.isdisjoint(records):
                found.setdefault(leg._replace(serial=None), set()).add(_number_reading(_plain(_serial(leg))))
        return found

    if not issued or not (a := readings(left, right)):
        return False
    b = readings(right, left)
    return any(a[leg] != b[leg] for leg in a.keys() & b.keys())


def _pairs_off():
    """The records of the payments and the 冲正 that one file pairs off, each with what its row writes. Parameters: the case twice.

    The active files are found on their own: an import holds what stands on the right of a join, never the journal's details."""
    from . import table_amount_sign as sign
    from .table_cancellation_links import active_support_sql
    return f"""select r.source_id,r.member_path,r.source_row,json_extract_string(r.details_json,'$.{sign.POSTING_FIELD}') posting,
            json_extract_string(r.details_json,'$.{sign.PAIR_ROW_FIELD}') partner
        from import_records r
        semi join (select p.source_id from import_sources p where p.case_id=? and {active_support_sql('p')}) p on p.source_id=r.source_id
        where r.case_id=? and r.reason_code in ('{sign.PAIRED}','matched_cancellation') and r.disposition<>'removed'
          and contains(r.details_json,'"{sign.POSTING_FIELD}"')"""


def _taken_back(case_id):
    """``{key: Counter of legs}``: the payments and the 冲正 that one file pairs off, by the ledger they stand in.

    No flow states them, though the export prints them: another export that ends at the payment, or leaves the 冲正
    out, still states the payment. They are no evidence that two exports are one ledger (one batch paid and taken
    back stands alike on every payee's), only that such a payment is no row the first one lacks (``_unless_printed``)."""
    from . import table_amount_sign as sign
    rows = _query(_pairs_off(), [case_id, case_id])
    # A 冲正 of a payment that failed has no other half here: its balance may show nothing of it.
    halves = {(row["source_id"], row["member_path"], str(row["source_row"])) for row in rows}
    printed = {}
    for row in rows:
        posting = sign.read_posting(row["posting"] or "")
        if (posting is None or (row["source_id"], row["member_path"], str(row["partner"])) not in halves
                or not posting["own"] or not posting["time"] or not posting["amount"]):
            continue
        # Without a flag the way a sign reads is the table's, which the row does not say.
        way = 0 if posting["flag"] is None else 1 if sign._read({**posting, "column": None}, {}) == "in" else -1
        leg = Leg(posting["number"].strip() or None, balance_chain.clock(datetime.fromisoformat(posting["time"])), way,
                  Decimal(posting["amount"]), None if posting["balance"] is None else Decimal(posting["balance"]),
                  posting["currency"] or "CNY", posting["counter"] if counterparty.given(posting["counter"]) else "")
        printed.setdefault(posting["own"], {}).setdefault((row["source_id"], row["member_path"]), Counter())[leg] += 1
    found = {}
    # One writing (a masked number) may be of two ledgers, and a file that states no flow under it does not say whose it is.
    for row in printed and _query(f"""select o.raw_k,list(distinct o.k) ks,list(distinct fs.source_id) sources from ({_OWN}) o
            join flow_sources fs on fs.case_id=? and fs.flow_id=o.id
            where o.raw_k in (select unnest(?::varchar[])) group by o.raw_k""", [case_id, case_id, sorted(printed)]):
        if len(row["ks"]) == 1:
            for (source, _), legs in printed[row["raw_k"]].items():
                if source in row["sources"]:
                    # A row that several files print is one.
                    found[row["ks"][0]] = found.get(row["ks"][0], Counter()) | legs
    return found


def _unless_printed(ours, theirs, printed):
    """``ours`` without the legs ``theirs`` lacks only because its export pairs them off (``printed``): the same
    moment, amount and balance, and nothing else written differently. The money may not have stayed here: no row
    that this export alone holds goes on from the balance they left or comes to the one before them, and the export
    ends with them or goes on from the balance before them. The rows of one moment are read together, whatever order
    they are printed in, each currency by itself. Nor may a row of that moment or the next, whoever holds it,
    go on from the balance they left. Without a balance none is left out."""
    if not printed:
        return ours
    lacking = Counter(leg.posting() for leg in ours) - Counter(leg.posting() for leg in theirs)
    slots = {}
    for leg in printed.elements():
        slots.setdefault((leg.clock, leg.amount, leg.balance, leg.currency), []).append(leg)
    kept, gone = [], []
    for leg in ours:
        posting = leg.posting()
        slot = slots.get((leg.clock, leg.amount, leg.balance, leg.currency), []) if leg.balance is not None and lacking[posting] else []
        same = next((row for row in slot if row.direction in (0, leg.direction)
                     and (_serial(row) == _serial(leg) or not (_serial(row) and _serial(leg)))
                     and (row.counter.strip() == leg.counter.strip() or not (row.counter.strip() and leg.counter.strip()))), None)
        if same is None:
            kept.append(leg)
        else:
            slot.remove(same)
            lacking[posting] -= 1
            gone.append(leg)
    if not gone:
        return ours
    # Money a row of this export alone brought or went on with was not taken back here.
    starts, ends, moments = {}, {}, {}
    for leg in kept:
        if leg.balance is not None:
            moments.setdefault(leg.currency, {}).setdefault(leg.clock[1], set()).add(_before(leg))
            if lacking[leg.posting()]:
                starts.setdefault((leg.currency, _before(leg)), []).append(leg.clock[1])
                ends.setdefault((leg.currency, leg.balance), []).append(leg.clock[1])

    def touched(leg):
        unit, at = leg.currency, leg.clock[1]
        return (any(stamp >= at for stamp in starts.get((unit, leg.balance), ()))
                or any(stamp <= at for stamp in ends.get((unit, _before(leg)), ())))
    order = {unit: sorted(times) for unit, times in moments.items()}
    # Those that run into one another were taken back together or not at all.
    runs = []
    for leg in sorted(gone, key=lambda leg: (leg.currency, leg.clock)):
        if runs and runs[-1][-1].currency == leg.currency and runs[-1][-1].balance == _before(leg):
            runs[-1].append(leg)
        else:
            runs.append([leg])
    for run in runs:
        times = moments.get(run[0].currency, {})
        stamps = order.get(run[0].currency, [])
        after = next(iter(stamps[bisect_right(stamps, run[-1].clock[1]):][:1]), None)
        beside = {start for stamp in {leg.clock[1] for leg in run} for start in times.get(stamp, ())}
        near = beside | (times[after] if after is not None else set())
        if (any(map(touched, run)) or any(leg.balance in near for leg in run)
                or after is not None and _before(run[0]) not in near):
            kept.extend(run)
    return kept


def _copies_unpaired(ours, theirs, printed, related=False, batch=_no_batch, banks=None):
    """``copies`` of two exports, each without what the other lacks only because it pairs it off (``printed``: what
    each prints and pairs off). What the rows as stated hold against the pair stands: money alone on each that came
    and went, one number on two postings, a currency only one of them states."""
    less = _unless_printed(ours, theirs, printed[1]), _unless_printed(theirs, ours, printed[0])
    stated = copies(ours, theirs, sourced=True, related=related, batch=batch, banks=banks)
    if len(less[0]) == len(ours) and len(less[1]) == len(theirs):
        return stated
    units = [[{leg.currency for leg in side} for side in sides] for sides in ((ours, theirs), less)]
    if stated.passed or stated.reason == "copy_serial_differs" or (units[1][0] ^ units[1][1]) - (units[0][0] ^ units[0][1]):
        return stated
    return copies(*less, sourced=True, related=related, batch=batch, banks=banks)


def _joined(case_id, withheld):
    """``({member: (ledger, basis)}, {(left, right): (verdict, records, detail)}, [(flow, flow, aside)],
    {member: (book, basis)})``: the keys two exports prove one ledger, every coinciding pair with ``same`` or the reason no rule
    joins it, and the records of joined keys that are one posting the exports do not write alike, with
    the one of the two whose time the ledger is not read by (or None) and whether the two exports number
    all their rows otherwise. Last the keys whose common rows count once, the first of them and more.

    What one table lists under two numbers is judged in two steps (2026-12-26):

    ==================================================  =================  ================
    The two numbers of one table                        Rows both state    The two numbers
    ==================================================  =================  ================
    Too few rows in common, or something speaks against count twice, asked two accounts
    One book, and either names the other in any row,    count once         two accounts
    whenever that was, or a third number has to tie them
    One book, and either states a row of its own over   count once         two accounts
    the days both cover
    One book, and neither                               count once         one account
    ==================================================  =================  ================

    A row that names its own number is no transfer, and a row dated a day apart is none of its own. The rows of
    two accounts stay on the number that states the most (then the one an account would be named by), so that one
    whole book stands there whatever was imported first."""
    from . import db, time_precision
    pairs, faint, bare, rough = _coinciding(case_id)
    if not pairs:
        return {}, {}, [], {}
    parent = {}

    def find(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    for left, right in pairs:
        parent[find(left)] = find(right)
    keys = sorted(parent)
    issued, references, issuers, own_serials = _references(case_id, keys)
    entities = {row["entity_id"]: row for row in _query("""
        select entity_id,kind,bank,json_extract_string(details_json,'$.status') status
        from resolution_entities where case_id=? and entity_id in (select unnest(?::varchar[]))""", [case_id, keys])}
    # What rows of other books write of a number (one cell for card or account, say) puts the number in conflict, and
    # says nothing of the book its own rows state: they do, where every one of them names it without a doubt.
    sound = {row["entity_id"] for row in _query("""select entity_id from resolved_endpoints where case_id=? and role='self'
        and entity_id in (select unnest(?::varchar[])) group by entity_id
        having bool_and(state='resolved' and card_state<>'conflict')""", [case_id, keys])}
    for key, item in entities.items():
        if item["bank"]:
            issuers.setdefault(key, set()).add(balance_chain._issuer(item["bank"]))
    # The holder's name where no row prints it.
    declared = _declared_names(case_id)
    # Numbers with a row the comparison leaves out: one without a time, or without a direction.
    unlisted = {row["k"] for row in _query(f"""select distinct k from ({_OWN})
        where k in (select unnest(?::varchar[])) and (trade_time is null or dir is null)""", [case_id, keys])}
    parts = {root: number for number, root in enumerate(sorted({find(key) for key in keys}))}
    cards = {row["own_card"] for row in _query(
        "select distinct own_card from flow_source_cards where case_id=? and own_card in (select unnest(?::varchar[]))",
        [case_id, keys])}
    between = {}
    for row in _query(
            """select payer_account,payee_account,self_account,trade_time,trade_time_utc,amount,balance,currency,
                 case when payee_account=self_account then 1 else -1 end dir from ledger_book_flows where case_id=?
                 and payer_account in (select unnest(?::varchar[])) and payee_account in (select unnest(?::varchar[]))
                 and payer_account<>payee_account""", [case_id, keys, keys]):
        pair = frozenset((row["payer_account"], row["payee_account"]))
        between.setdefault(pair, {}).setdefault(row["currency"], []).append((
            row["self_account"], row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None,
            row["amount"], row["balance"], row["dir"]))
    # What another ledger posts under one number to two of the keys: where the two hold it as one leg each
    # and that ledger posted twice, they are two ledgers (``posted_apart``). A number that repeats inside
    # a ledger, or on ledgers that name none of the keys, tells nothing here: ``copies`` reads such rows
    # as rows without a number.
    posted = {}
    for row in _query("""select serial,currency,list(other) others,list(trade_time) stamps,list(amount) amounts,
            list(balance) balances
        from (select coalesce(trim(trade_no),'') serial,self_account k,trade_time,amount,balance,currency,
                case when payee_account=self_account then payer_account else payee_account end other,
                payee_account=self_account credit
            from ledger_book_flows where case_id=? and coalesce(trim(trade_no),'')<>''
                and payer_account<>payee_account and self_account in (payer_account,payee_account))
        where other in (select unnest(?::varchar[]))
        group by serial,currency,k,credit having min(other)<>max(other)""", [case_id, keys]):
        named = {}
        for other, *leg in zip(row["others"], row["stamps"], row["amounts"], row["balances"]):
            named.setdefault(other, []).append(tuple(leg))
        posted.setdefault((row["currency"], row["serial"]), []).append(named)
    found, held, links, counted = {}, {}, [], {}
    tables, written, cells_read = _tables(case_id, keys), {}, set()
    # What the comparison before this one read from the originals: ``{pair: detail}``.
    earlier = {(row["left_key"], row["right_key"]): row["detail"] for row in _query("""select left_key,right_key,detail
        from ledger_identity_pairs where case_id=? and verdict in ('same',?) and ends_with(detail,'bar=row_for_row')""", [case_id, ONCE])}

    def one_table(left, right):
        """Whether a table that states one of two keys states the other as well, for all but a few of its rows."""
        ours, theirs = tables.get(left, {}), tables.get(right, {})
        return any(rows and sum(rows.get(table, 0) for table in ours.keys() & theirs.keys()) >= LISTED_SHARE * sum(rows.values())
                   for rows in (ours, theirs))

    # Whether one of two own numbers is the other with a sequence (``_related``), as two exports write one account. They are
    # two where one table states both, a third number of that stem holds rows, or the cards printed differ. This and the
    # numbers of batches are read here: a statement within ``settle`` would end the stream of the components.
    kindred = {pair for pair in pairs if _related(*pair) and tables.get(pair[0], {}).keys().isdisjoint(tables.get(pair[1], {}))}
    kindred -= _named_apart(case_id, kindred)
    in_batches = batches(case_id, _shared_numbers(case_id, keys))
    one_by_table = written_as_one(case_id, keys)

    def batch_of(left, right, legs, numbers, days=None):
        """Those of ``numbers`` that name a batch: what a third own number of the case writes beside them (``names_batch``)."""
        held = {}
        for leg in legs:
            if (number := (leg.serial or "").strip()) in in_batches and number in numbers:
                held.setdefault(number, set()).add((leg.direction > 0, leg.amount, leg.balance, leg.clock[1].date()))
        return {number for number, postings in held.items() if names_batch(in_batches[number], (left, right), postings, days)}

    def same_cells(flows, left, right):
        """Whether each row of the shorter of two keys stands in the other, alike in every cell of the original but
        the own number. None where that is not shown for a row only because an original cannot be read."""
        from .services import import_reprints
        shorter, other = sorted((flows.get(left, {}), flows.get(right, {})), key=lambda side: sum(map(len, side.values())))
        if missing := [key for key in (left, right) if key not in cells_read]:
            # Every other number of the component whose balance hardly moves will be asked for as well.
            missing += [key for key, side in flows.items() if key not in cells_read and key not in missing
                        and len({posting.balance for posting in side} - {None, 0}) < CONTAINED_BALANCES]
            written.update(import_reprints.beside_own_number(case_id, {
                flow for key in missing for records in flows.get(key, {}).values() for flow in records}))
            cells_read.update(missing)
        shown = True
        for posting, records in shorter.items():
            free, unread = list(other.get(posting, ())), 0
            for flow in records:
                peer = next((peer for peer in free if not written.get(flow, set()).isdisjoint(written.get(peer, ()))), None)
                if peer is not None:
                    free.remove(peer)
                elif written.get(flow) and all(map(written.get, free)) and not unread:
                    return False
                else:
                    unread, shown = unread + 1, None
            if unread > len(free):
                return False
        return shown

    def settle(legs, names, unread, compared, flows, parties, found, held, links, counted):
        """One component of coinciding keys: its classes into ``found``, each of its pairs into ``held``."""
        slots, blocked, books = {}, set(), {}
        for key, side in flows.items():
            for leg, records in side.items():
                slots.setdefault(leg.currency, {}).setdefault(key, set()).add(
                    (leg.clock, leg.amount, leg.balance, leg.direction))
                if not withheld.isdisjoint(records):
                    blocked.add((key, leg.currency))
        numbered = {key: Counter((leg.currency, leg.serial) for leg in side if (leg.currency, leg.serial) in posted)
                    for key, side in legs.items()}

        def running(unit):
            def of(key):
                if (unit, key) not in books:
                    books[unit, key] = _Running(slots[unit][key])
                return books[unit, key]
            return of

        def apart(left, right, renumbered=False, listed=False):
            """Why the case keeps two keys apart whatever their exports show, or None. ``renumbered``: the
            exports state one book under two numberings, so that their numbers differ is no reason, and a
            row that names its own number on both ends cannot be found in the other export by its number.
            ``listed``: one table lists the two, whose dealings with each other then tell two accounts, not two books."""
            # A card and an account may be two exports. Separate subaccounts,
            # an unresolved carrier and a conflicting attribution are not.
            typed = [entities[key] for key in (left, right) if key in entities]
            if (any(item["kind"] not in ("account", "card") or item["status"] == "conflict" and item["entity_id"] not in sound
                    for item in typed)
                    or len(issuers.get(left, set()) | issuers.get(right, set())) > 1):
                return "ledger_scope_differs"
            if any((key, unit) in blocked and other in slots[unit]
                   for key, other in ((left, right), (right, left)) for unit in slots):
                return "balance_withheld"
            if _holder_conflict(names.get(left, set()) | names.get(right, set())):
                return "names_differ"
            named = {} if renumbered else unread
            moved = sum(transfers_apart(entries, slots.get(unit, {}), named.get(unit, {}), left, right, running(unit))
                        for unit, entries in between.get(frozenset((left, right)), {}).items())
            if moved and not listed:
                return ("transfers_unsettled" if moved <= FEW_TRANSFERS and pairs[left, right] >= LONG_BOOK
                        else "members_transact")
            # Also applied to pairs connected only through a third export.
            a, b = flows.get(left, {}), flows.get(right, {})
            if not renumbered and _serial_conflict(a, b, issued):
                return "number_differs"
            if references:
                for leg in a.keys() & b.keys():
                    if reason := _number_conflict(references, a[leg] + b[leg]):
                        return reason
            ours, theirs = numbered.get(left, {}), numbered.get(right, {})
            if any(posted_apart(posted[serial], (left, ours[serial]), (right, theirs[serial]))
                   for serial in ours.keys() & theirs.keys()):
                return "counter_posts_twice"
            return None

        # Pairs whose original rows would have to be read and cannot; and pairs that are only asked about.
        hidden, asked = set(), {}
        # ``held_in``: {number: {another that one table lists its book under as well: rows that one lacks}}.
        verdicts, paired, parted, held_in = {}, {}, set(), {}
        # Pairs one table lists as one book; those of them by which the two numbers are no one account.
        by_table, not_one = set(), set()

        def bank_numbers(left, right):
            """The numbers both keys write under a heading of the bank's own (``BANK_SERIALS``)."""
            return set.intersection(*({(leg.serial or "").strip() for leg in legs.get(key, ()) if own_serials.issuperset(
                flows.get(key, {}).get(leg.posting()) or (None,))} for key in (left, right)))

        for left, right in compared:
            _step()
            # A short overlap is inconclusive, not a waiver of contrary evidence.
            reason, verdict, beside = apart(left, right), None, one_table(left, right)
            if reason is None and (left, right) in rough:
                # Never joined: their equal rows are asked about (``same_side_pairs``).
                verdicts[(left, right)] = (ROUGH, pairs[left, right], "")
                continue
            dealt = beside and reason in ("members_transact", "transfers_unsettled")
            other_reason = apart(left, right, listed=True) if dealt else reason
            if other_reason in (None, "number_differs"):
                ours, theirs = legs.get(left, ()), legs.get(right, ())
                batch = partial(batch_of, left, right, ours)
                listed_as = partial(_listed, ours, theirs, lambda: same_cells(flows, left, right),
                                    lambda leg, side: parties[(left, right)[side]][leg.posting()], batch=batch,
                                    stated=frozenset((left, right)) in one_by_table,
                                    named=lambda leg, held=(flows.get(left, {}), flows.get(right, {})): all(
                                        own_serials.issuperset(side.get(leg.posting()) or (None,)) for side in held),
                                    received=lambda leg, held=[names.get(key) or declared.get(account_keys.full_number(key), set()) for key in (left, right)]:
                                        not unlisted & {left, right} and all(strangers({name}, own) for own in held for key in (left, right)
                                                                             for _, name in parties[key][leg.posting()]))

                def in_table(proved=False):
                    if (told := listed_as(proved=proved)) is None or told.status == "same":
                        return told
                    if earlier.get((left, right)) == told.detail:
                        return told._replace(status="same", reason=None)
                    hidden.add((left, right))
                    return None

                by_files = None
                if not (beside and (verdict := in_table())) and not dealt:
                    by_files = _copies_unpaired(ours, theirs, (taken.get(left), taken.get(right)), related=(left, right) in kindred, batch=batch, banks=partial(bank_numbers, left, right))
                    verdict = beside and by_files.status == "same" and in_table(proved=True) or None
                if verdict:
                    reason = other_reason
                    by_table.add((left, right))
                    if verdict.own or dealt:
                        not_one.add((left, right))
                    for key, other, side, lacks in ((left, right, ours, verdict.only_left), (right, left, theirs, verdict.only_right)):
                        if lacks <= (1 - LISTED_SHARE) * len(side):
                            held_in.setdefault(key, {})[other] = lacks
                else:
                    verdict = by_files
                if verdict and verdict.renumbered:
                    reason = apart(left, right, renumbered=True)
            if reason:
                # Two holders, or two accounts that deal with each other, and not one row wholly alike:
                # nothing about the pair is open.
                if (left, right) not in faint or reason not in _TWO_LEDGERS:
                    detail = verdict.detail.partition(" bar=")[0] if verdict else ""
                    verdicts[(left, right)] = (reason, pairs[left, right], detail)
                continue
            reason = verdict.reason
            for one, other, _ in verdict.paired:
                if reason := _number_conflict(references, flows[left][one.posting()] + flows[right][other.posting()],
                                              verdict.renumbered):
                    break
            if reason is None:
                reason = next(filter(None, (check(legs[left], legs[right]) for check in SET_APART)), None)
            if reason is None and beside and (left, right) not in by_table:
                # The rule for two files takes a blank counterparty for none that differs: rows of one table need more.
                reason = "copy_union_open"
            if (left, right) in hidden and (reason or "").startswith("copy_"):
                reason = UNREAD_CELLS
            if (reason or "").startswith("copy_short_") and not beside and (left, right) in kindred and _short_book(ours, theirs, verdict, batch):
                reason = None
                by_table.add((left, right))
                not_one.add((left, right))
            alone = min(verdict.only_left, verdict.only_right)
            if (reason and (left, right) in bare and alone > ALONE_SHARE * (verdict.alike + alone)
                    and not (verdict.book and all(map(ge, verdict.book, BARE_ALIKE)))):
                # Without a balance on either side, what one batch pays to two accounts is alike as well: an
                # export that lies in the other is a possible repeat, and so are dealings both ways. A stretch both state
                # alike decides nothing about the two books either, but its rows are asked about.
                if _alike_stretch(ours, theirs):
                    asked[(left, right)] = reason, verdict.shared or pairs[(left, right)], verdict.detail + RUN
                continue
            if verdict.parted:
                parted.add((left, right))
            # Two numberings: every row alike but for its number is listed as a possible repeat (``repeats``).
            records = verdict.alike if reason in ("copy_two_numberings", "copy_twin_serials") else verdict.shared
            verdicts[(left, right)] = (reason, records or pairs[(left, right)], verdict.detail
                                       + (RUN if (reason or "").startswith("copy_") and _alike_stretch(ours, theirs) else ""))
            if reason is None:
                classed[find_class(left)] = find_class(right)
                paired[(left, right)] = verdict.paired, verdict.renumbered

        def lies_in(key, others, unit, first, last, share=ALONE_SHARE):
            """Whether one of ``others`` holds the rows of ``key`` between two instants, all but a few."""
            rows = {slot for slot in slots[unit][key] if first <= slot[0][1] <= last}
            return any(len(rows - slots[unit].get(other, set())) <= share * len(rows) for other in others)

        def together(left, right, members):
            """Why two members of one class cannot both stand in it, or None. A third export proves nothing
            of two others that each state rows the other lacks, unless it states them all: two books that
            agree for a month and part in the next are not one for a short export of that month. Rows of the
            two that no one book holds are left to a third that holds every one of them."""
            pair = (left, right)
            reason = verdicts[pair][0] if pair in verdicts else apart(left, right)
            if pair in verdicts and reason is None:
                return None
            both = [held_in.get(key, {}) for key in pair]
            if (reason or "copy_").startswith("copy_") and any(
                    pair not in parted or not (both[0][other] or both[1][other]) for other in both[0].keys() & both[1].keys()):
                # One table lists the book of either whole under a third number: what the two do not hold alike it holds.
                return None
            if reason in CLASHES - {"copy_union_open"} or (reason or "").startswith(_SET_APART):
                return reason
            witnesses = [other for other in members - {left, right}
                         if all(verdicts.get(tuple(sorted((other, one))), ("",))[0] is None for one in pair)]
            for unit, held_by in slots.items():
                if left not in held_by or right not in held_by:
                    continue
                times = [[slot[0][1] for slot in held_by[one]] for one in pair]
                first, last = max(map(min, times)), min(map(max, times))
                if first > last or pair not in parted and (
                        lies_in(left, [right], unit, first, last) or lies_in(right, [left], unit, first, last)):
                    continue
                share = 0 if pair in parted else ALONE_SHARE
                if not any(lies_in(left, [other], unit, first, last, share) and lies_in(right, [other], unit, first, last, share)
                           for other in witnesses):
                    return reason or "copy_rows_apart"
            return None

        def accounts(members, inside):
            """The members of one book that are one account together, as sets of two or more."""
            barred = not_one | {pair for pair in combinations(sorted(members), 2)
                                if between.get(frozenset(pair)) and one_table(*pair)}
            for edges in ([pair for pair in inside if pair not in barred], [pair for pair in inside if pair not in by_table]):
                joined = {key: {key} for key in members}
                for left, right in edges:
                    if joined[left] is not joined[right]:
                        both = joined[left] | joined[right]
                        joined.update(dict.fromkeys(both, both))
                groups = [set(group) for group in {frozenset(group) for group in joined.values()} if len(group) > 1]
                # One that something speaks against leaves only what two files of their own prove.
                groups, tied = [group for group in groups if not any(map(group.issuperset, barred))], len(groups)
                if len(groups) == tied:
                    break
            # What a third number ties together all the same stays apart: one table told two accounts.
            return groups

        classes = {}
        for key in legs:
            classes.setdefault(find_class(key), set()).add(key)
        for members in classes.values():
            if len(members) < 2:
                continue
            # A class holds only what every pair of its members allows: a pair that something speaks
            # against, or whose rows no member holds together, dissolves it.
            clash = next(filter(None, (together(left, right, members)
                                       for left, right in combinations(sorted(members), 2))), None)
            inside = [pair for pair, verdict in verdicts.items() if verdict[0] is None and pair[0] in members]
            if clash:
                for pair in inside:
                    verdicts[pair] = ("class_" + clash, *verdicts[pair][1:])
                continue
            # The ledger is named by an account number where one is written, before a card and
            # before a key the import made up for a ledger that states none.
            made_up = {member for member in members if member.startswith("fte_")}

            def name(group):
                return min(group - cards - made_up or group - made_up or group)

            for group in accounts(members, inside):
                ledger = name(group)
                records = sum(verdicts[pair][1] for pair in inside if group.issuperset(pair))
                for member in group - {ledger}:
                    found[member] = (ledger, f"与 {ledger} 的明细是同一本账的两份导出：共同时段内 {records} 笔的时刻、方向、"
                                             "金额、余额、对方逐笔相同（写了流水号的流水号也相同），其余各行不与它矛盾（规则）")
            most = max(len(legs[member]) for member in members)
            ledger = name({member for member in members if len(legs[member]) == most})
            ledger = found.get(ledger, (ledger,))[0]
            if all(found.get(member, (member,))[0] == ledger for member in members):
                ledger = name(members)
            for member in members - {ledger}:
                counted[member] = (ledger, "")
            for pair in inside:
                if len({found.get(member, (member,))[0] for member in pair}) > 1:
                    verdicts[pair] = (ONCE, *verdicts[pair][1:])
            for pair in inside:
                # Equal legs of one key are taken in the order of their records.
                turn = Counter()
                written_alike, renumbered = paired[pair]
                for *both, aside in written_alike:
                    link = []
                    for side, leg in enumerate(both):
                        posting = leg.posting()
                        stated = flows[pair[side]][posting]
                        link.append(stated[turn[side, posting] % len(stated)])
                        turn[side, posting] += 1
                    links.append((*link, None if aside is None else link[aside], renumbered))
        held.update({pair: (verdict[0] or "same", *verdict[1:]) for pair, verdict in {**asked, **verdicts}.items()})

    classed = {}

    def find_class(key):
        while classed.setdefault(key, key) != key:
            classed[key] = key = classed[classed[key]]
        return key

    compared = {}
    for pair in pairs:
        compared.setdefault(parts[find(pair[0])], []).append(pair)
    # Read the original clock before entering the streaming cursor.
    whole = {row["id"]: row["trade_time"] for row in _query(f"""select id,trade_time from ({_OWN})
        where k in (select unnest(?::varchar[])) and date_part('microsecond',trade_time)=0
        and dir is not null""", [case_id, keys])}
    minutes = time_precision.whole_minutes(case_id, whole)
    del whole
    taken = _taken_back(case_id)

    def components(numbers):
        """``(number, legs, names, unread, flows, parties)`` of each of these components, one at a time."""
        with db.raw_rows(f"""select o.* exclude(payer,payee),case when dir=1 then payer else payee end peer,c.part from ({_OWN}) o
                join (select unnest(?::varchar[]) k,unnest(?::integer[]) part) c using (k)
                where c.part in (select unnest(?::integer[])) order by c.part""",
                         [case_id, keys, [parts[find(key)] for key in keys], sorted(numbers)]) as rows:
            part, legs, names, unread, flows, parties = None, {}, {}, {}, {}, {}
            for row in rows:
                if row["part"] != part:
                    if legs:
                        yield part, legs, names, unread, flows, parties
                    part, legs, names, unread, flows, parties = row["part"], {}, {}, {}, {}, {}
                if row["own_name"]:
                    names.setdefault(row["k"], set()).add(row["own_name"])
                if row["trade_time"] is None:
                    continue
                if row["dir"]:
                    legs.setdefault(row["k"], []).append(leg := _leg(row, minutes))
                    flows.setdefault(row["k"], {}).setdefault(leg.posting(), []).append(row["id"])
                    if part in looks:
                        parties.setdefault(row["k"], {}).setdefault(leg.posting(), set()).add(
                            (row["peer"] if leg.counter else "", row["counter_name"] or ""))
                else:
                    # Both ends under the own key: the direction is not written, and the row is left out
                    # of the comparison as a row the export lacks.
                    unread.setdefault(row["currency"], {}).setdefault(row["k"], set()).add(_slot(
                        row["trade_time_utc"] or row["trade_time"], row["trade_time_utc"] is not None,
                        row["amount"], row["balance"]))
            if legs:
                yield part, legs, names, unread, flows, parties

    # A pair one table lists may need its original rows (``same_cells``), and another statement on the connection
    # ends an open stream: such a component is read to its end first, the others in one pass.
    looks = {number for number, group in compared.items() if any(one_table(*pair) for pair in group)}
    # The numbers that the last reading joined, where it stands.
    stands = {number for row in db.q_raw("""select member one,ledger other from standing_ledger_identities where case_id=?
        union all select left_key,right_key from standing_ledger_identity_pairs where case_id=? and verdict=?""",
                                        [case_id, case_id, ONCE]) for number in row.values()}
    readings, read = ([compared.keys() - looks] if compared.keys() - looks else []) + [{number} for number in sorted(looks)], set()

    def each(reading):
        """The components of one reading. Where a statement ended their stream all the same, the rest are read one by one."""
        try:
            for component in components(reading) if looks.isdisjoint(reading) else list(components(reading)):
                read.add(component[0])
                yield component
        except db.ReadEnded as error:
            if not (rest := reading - read) or reading <= rest:
                raise
            from . import diagnostics
            diagnostics.record("ledger_identity_reread", error=error, code="failed")
            readings.extend({number} for number in sorted(rest))

    for reading in readings:
        for number, legs, names, unread, flows, parties in each(reading):
            settled = {}, {}, [], {}
            try:
                settle(legs, names, unread, compared[number], flows, parties, *settled)
            except (_Cancelled, MemoryError, db.duckdb.OutOfMemoryException):
                raise
            except Exception as error:  # noqa: BLE001 - one component does not keep the others from being read
                if not stands.isdisjoint(number for pair in compared[number] for number in pair):
                    raise  # What the last reading joined says more than one that leaves these keys out.
                from . import diagnostics
                diagnostics.record("ledger_identity_failed", error=error, code="failed")
                held.update({pair: (BROKEN, pairs[pair], "") for pair in compared[number]})
                continue
            for whole, part in zip((found, held, counted), (settled[0], settled[1], settled[3])):
                whole.update(part)
            links += settled[2]
    return found, held, links, counted


class _Movement(NamedTuple):
    amount: Decimal
    balance: Decimal | None
    direction: int | None
    low: datetime
    high: datetime
    serial: str
    clock: tuple


def _leg_folds(case_id, joined, links=(), *, withheld=frozenset(), listed=frozenset(), nodes=None):
    """``{flow: (leg, held, ledger, payer, payee, beside)}``: records of one ledger that state one leg more
    than once, for a record counted with another the ends that leg is read by (``_ends``), and for one of
    several legs alike in an export the group they stand in (``_apart_in_each``).

    One serial, instant, direction, amount, currency and balance on one
    ledger is one leg where the balance is a running one: it holds no second
    posting. ``joined`` maps the keys read as one ledger. ``links`` are the
    records two exports of a joined ledger do not write alike and that
    ``copies`` took as one posting to close the one chain: each counts once
    with whatever its records repeat, and the record whose time the chain
    was not read by is left out of the ledger's run below. Otherwise only
    groups whose records differ in the own key as written (two exports of
    the ledger) or in the counterparty as written (one export naming the
    card, the other the account) are read here; rows equal in both stay
    with the import's own reading of repeats.

    Records of one ledger that repeat a leg are counted twice unless they
    are folded, so a group is kept apart (``held``) only for a reason, and a
    held group is one the canvas marks as possibly counted twice:

    - Two keys that only the comparison of their exports read as one
      ledger (the keys the case held apart before it, ``joined``), each
      number stating the leg once in each table: one posting. The
      comparison took the legs both exports state once each and closed the
      one chain with them. Contrary numbers, counterparties and existing
      same-side judgments still apply; the rows of the numbers of ``listed``, which one table lists under
      each (``_listed``), are parted by their counterparty first (``_by_party``). Numbers that differ as
      written and were one key before the comparison (two spellings, a card
      bound to its account, a completed masked number, an answered alias)
      were not compared, and are read by the last case below.
    - One own number of one table states it twice: one posting printed
      twice where the ledger runs through it once on both sides (a record
      of the latest earlier instant, or of the same one, left the balance it
      starts from, and one of the next starts from the balance it left).
      Otherwise two postings may stand there, as under one batch number
      whose rows print the total (``leg_repeats_in_source``).
    - One key in two tables, its number or the counterparty written two
      ways: one posting where a record of the latest earlier instant, or of the same
      one, left the balance this leg starts from, or, at the ledger's first
      instant, a record of the next one starts from the balance it left
      (``leg_no_prior_balance``).

    ``nodes``: of ``joined`` the keys that are one account, where not all are: the others state one book and
    keep their own ends.

    First find repeated legs. Read original minute precision only on the
    affected books, then stream them one ledger and currency at a time.
    """
    from . import db, interval_walk, same_side_pairs, time_precision
    nodes = joined if nodes is None else nodes
    members = sorted(joined)
    own = f"""select o.* replace(coalesce(l.ledger,o.k) as k),o.k member from ({_OWN}) o
        left join (select unnest(?::varchar[]) member,unnest(?::varchar[]) ledger) l on l.member=o.k"""
    scope = [case_id, members, [joined[member][0] for member in members]]
    # Look for possible repeats even when a number differs. _Movement still
    # includes the serial: a candidate slot grants no authority to fold it.
    posting = "k,trade_time,trade_time_utc,amount,currency,balance,dir"
    disputed, beside, node_of = [], {}, {}
    repeated = _query(f"""select hash({posting}) h,any_value(hash(k,currency)) book from ({own}) where {_COUNTED}
        group by h having count(*)>1
            and (min(hash(raw_k,member))<>max(hash(raw_k,member)) or min(hash(counter))<>max(hash(counter)))""", scope)

    def finish(found, written, stands, peers):
        _own_named(case_id, own, scope, joined, nodes, found, written, stands, node_of)
        differing, returned = _parties_apart(links, own, scope), _returned_between(case_id, links, own, scope, joined, withheld)
        linked = _linked(found, [link for link in links if link[:2] not in differing and link[:2] not in returned], written)
        for pair, ledger in differing.items():
            for flow in pair:
                linked.setdefault(flow, (min(pair), "leg_counterparty_conflict", ledger))
        # Never overwrite a proved spelling, a manual constraint or a group
        # that already has its own hold. This is only a read-back mark.
        for ids, ledger in disputed:
            if ids.isdisjoint(linked):
                linked.update(dict.fromkeys(ids, (min(ids), "leg_number_conflict", ledger)))
        # What one export writes to the second and another as a day or a minute, with as much back in between: each side
        # of the link counts, and they are asked beside each other.
        parted = same_side_pairs._Classes()
        for one, other in returned:
            parted.union(one, other)
        sides = {}
        for flow, (leg, held, _) in linked.items():
            if held is None:
                sides.setdefault(leg, []).append(flow)
        for (one, other), ledger in returned.items():
            for flow in (one, other):
                linked.setdefault(flow, (flow, "leg_clock_competition", ledger))
                for near in sides.get(linked[flow][0], (flow,)):
                    beside.setdefault(near, (min(parted.members(flow)), ledger))
        for flow, (_, ledger) in beside.items():
            # One export prints it once more than the others: it counts, and is as open as the rest.
            linked.setdefault(flow, (flow, "leg_repeats_in_source", ledger))
        unavailable = {leg for flow, (leg, _, _) in linked.items() if flow in withheld}
        # Two exports proved one book under two numberings: their numbers differ on every leg.
        renumbered = {linked[one][0] for one, *_, two_numberings in links if two_numberings}
        for leg, (parts, broken) in same_side_pairs.ledger_parts(case_id, {
                flow: leg for flow, (leg, held, _) in linked.items() if held is None and leg not in unavailable}, renumbered).items():
            # What tells two of its records apart leaves the others together: each part is one posting. Where no two are
            # left together it stays one leg whose records are kept apart.
            split = any(len(part) > 1 and broken.isdisjoint(part) for part in parts)
            for part in parts:
                name = min(part, key=lambda one: (written.get(one, (3,)), one))
                for flow in part:
                    ledger = linked[flow][2]
                    several = len(part) < 2 or flow in broken
                    linked[flow] = ((flow if split else leg) if several else name, "leg_number_conflict" if several else None, ledger)
                    beside[flow] = (leg, ledger)
        # Where the record a leg is read by leaves its counterparty blank, the fullest that names one says it.
        named = {}
        for flow, (leg, held, _) in linked.items():
            if (held is None and leg in peers and not counterparty.given(peers[leg][0])
                    and flow in peers and counterparty.given(peers[flow][0])):
                named[leg] = min(named.get(leg, flow), flow, key=lambda one: (written[one], one))
        result = {}
        for flow, (leg, held, ledger) in linked.items():
            if leg in unavailable:
                held = "leg_balance_withheld"
            # A row that stays another account's is read by its own ends: a receipt may name that one (mirror_pairs).
            ends = (stands.get(named.get(leg, leg), (None, None)) if held is None and (leg != flow or leg in named)
                    and node_of.get(flow) == node_of.get(leg) else (None, None))
            result[flow] = (leg, held, ledger, *ends, beside.get(flow, (None,))[0])
        return result

    if not repeated:
        return finish({}, {}, {}, {})
    groups = []

    def close(ledger, currency, instants, stated, contents, bases, unavailable):
        """The repeated legs of one ledger and currency: ``(records, first instant, runs in, runs out, ledger)``."""
        _step()
        ordered = None
        # Identical written starts on an already joined ledger may describe
        # one posting. Keep the union for competition (block), but require a
        # single posting to fit the intersection of its source clocks.
        candidates = [(stamp, leg) for (stamp, leg), records in stated.items()
                      if minutes and any(flow in minutes for flow, *_ in records)
                      and leg.high == leg.low.replace(second=59, microsecond=999999)]
        for stamp, leg in candidates:
            records = stated[stamp, leg]
            exact = leg._replace(high=leg.low.replace(microsecond=999999))
            precise = stated.get((stamp, exact))
            if precise and len({record[3] for record in (*records, *precise)}) > 1:
                precise.extend(stated.pop((stamp, leg)))
                here = contents.get(stamp, {})
                if leg in here:
                    here.setdefault(exact, Counter()).update(here.pop(leg))
        unmatched = {}
        for (stamp, leg), records in stated.items():
            if len(records) == 1 and leg.serial:
                flow, raw, counter, member = records[0]
                unmatched.setdefault((leg._replace(serial=""), counter, member), []).append((flow, raw))
                continue
            if len(records) < 2 or len({(key, member) for _, key, _, member in records}) < 2 and len(
                    {name for *_, name, _ in records}) < 2:
                continue
            ordered = ordered or sorted(instants)
            at = bisect_left(ordered, stamp)
            before, after = ordered[at - 1] if at else None, ordered[at + 1] if at + 1 < len(ordered) else None
            stated_here = contents.get(stamp)
            if (not stated_here or leg not in stated_here or len(bases) != 1 or None in bases
                    or not unavailable.isdisjoint((before, stamp, after))):
                runs_in = runs_out = False
            elif sum(sum(members.values()) for members in stated_here.values()) <= len(records):
                runs_in = before is not None and instants[before][0] - instants[before][1] == {_before(leg)}
                runs_out = after is not None and instants[after][1] - instants[after][0] == {leg.balance}
            else:
                # Records of the instant other than these may run between them: the instant shows no
                # order. The whole instant is accounted for from the balance the ledger reaches it
                # with to the one it leaves it with; one posting where that is the one solution.
                runs_in = runs_out = _once(instants, before, after, stated_here, leg)
            wall, utc = leg.clock
            dated = utc is None and wall.time() == time.min
            if (dated or any(flow in minutes for flow, *_ in records)) and len({record[3] for record in records}) > 1:
                # The cross-export shortcut below cannot exclude another posting within this day or minute.
                coarse.update(dict.fromkeys((flow for flow, *_ in records), (
                    (ledger, currency, utc is not None, *interval_walk.span(leg.low, dated)), (_before(leg), leg.balance))))
            groups.append(({flow_id: (key, member) for flow_id, key, _, member in records}, before is None,
                           runs_in, runs_out, ledger, leg.serial))
        # Already the same key before comparing exports (e.g. account
        # spellings). Keep both observation IDs visible on that one node.
        for entries in unmatched.values():
            if len({raw for _, raw in entries}) > 1:
                disputed.append(({flow for flow, _ in entries}, ledger))

    aside = {aside for _, _, aside, _ in links if aside is not None}
    linked = sorted({flow_id for one, other, *_ in links for flow_id in (one, other)})
    books = sorted({row["book"] for row in repeated})
    # Midnight without an offset is a day however its cell writes it, never a minute.
    whole = {row["id"]: row["trade_time"] for row in _query(f"""
        select id,trade_time from ({own}) where hash(k,currency) in (select unnest(?::ubigint[]))
        and date_part('microsecond',trade_time)=0 and (trade_time_utc is not null or trade_time<>trade_time::date)""", [*scope, books])}
    minutes = time_precision.whole_minutes(case_id, whole)
    coarse = {}
    written, stands, peers, holders = {}, {}, {}, {}
    with db.raw_rows(f"""select k,currency,trade_time,balance,dir,amount,hit,id,member mem,
            serial,trade_time_utc as utc,own_name,
            case when hit or tied then counter_name end counter_name,
            case when hit then raw_k end raw_k,case when hit or tied then counter end counter,
            case when hit or tied then member end member,
            case when hit or tied then payer end payer,case when hit or tied then payee end payee
        from (select *,({_COUNTED}) and hash({posting}) in (select unnest(?::ubigint[])) hit,
                id in (select unnest(?::bigint[])) tied from ({own})
            where hash(k,currency) in (select unnest(?::ubigint[])))
        order by k,currency,coalesce(trade_time_utc,trade_time)""",
                     [[row["h"] for row in repeated], linked, *scope, books]) as rows:
        # Kept of a ledger: the balances its records leave and start from at each instant, and its repeated legs.
        book, instants, stated, contents, bases, unavailable = None, {}, {}, {}, set(), set()
        for row in rows:
            if row["own_name"]:
                holders.setdefault(row["k"], set()).add(row["own_name"])
            if (row["k"], row["currency"]) != book:
                close(*(book or (None, None)), instants, stated, contents, bases, unavailable)
                book, instants, stated, contents, bases, unavailable = (row["k"], row["currency"]), {}, {}, {}, set(), set()
                through = None
            stamp = row["utc"] or row["trade_time"]
            if stamp is None:
                bases.add(None)
                continue
            # Combine overlapping clocks only for competition, never for identifying
            # the repeated posting. A minute can hold a return stamped to the second.
            if row["utc"] is None and stamp.time() == time.min:
                end = stamp.replace(hour=23, minute=59, second=59, microsecond=999999)
            elif row["id"] in minutes:
                end = stamp.replace(second=59, microsecond=999999)
            else:
                end = stamp if stamp.microsecond else stamp.replace(microsecond=999999)
            if through is None or stamp > through:
                block = through = stamp
            if row["id"] in withheld:
                unavailable.add(block)
            leg = _Movement(row["amount"], row["balance"], row["dir"], stamp, end, row["serial"],
                            (row["trade_time"], row["utc"]))
            if row["id"] not in aside:
                bases.add(row["utc"] is not None)
                through = max(through, end)
                contents.setdefault(block, {}).setdefault(leg, Counter())[row["mem"]] += 1
                ends, starts = instants.setdefault(block, (set(), set()))
                ends.add(row["balance"])
                if row["dir"] is not None and row["balance"] is not None:
                    starts.add(row["balance"] - row["dir"] * row["amount"])
            if row["member"] is not None:
                written[row["id"]] = _fullness(row, minutes)
                node_of[row["id"]] = nodes.get(row["member"], (row["member"],))[0]
                stands[row["id"]] = _ends(row, nodes)
                peers[row["id"]] = (row["payer"] if row["dir"] == 1 else row["payee"], row["counter_name"])
            if row["hit"]:
                stated.setdefault((block, leg), []).append((row["id"], row["raw_k"], row["counter"], row["member"]))
        close(*(book or (None, None)), instants, stated, contents, bases, unavailable)
    del repeated
    tables, serials, differing = {}, {}, set()
    # A pair of different counterparty numbers can be an account and its card.
    # Across files the balance alone cannot establish this. Require the same
    # original transaction serial as well as a compatible counterparty.
    for records, *_, serial in groups:
        numbers = {peers[flow][0] for flow in records if counterparty.given(peers[flow][0])}
        if len(numbers) > 1:
            differing.update(numbers)
            if serial:
                serials.update(dict.fromkeys(records, serial))
    # A card and its account can share an identity. Two independently observed
    # books still standing apart cannot play that role, even under the same name.
    peer_books = set()
    if differing:
        for row in _query("""select distinct self_account from ledger_book_flows where case_id=?
                and self_account in (select unnest(?::varchar[]))""", [case_id, sorted(differing)]):
            peer = row["self_account"]
            peer_books.add(joined.get(peer, (peer,))[0])
    supported, vouchers = set(), {}
    flows = sorted(flow_id for records, *_ in groups for flow_id in records)
    for start in range(0, len(flows), 16384):
        batch = flows[start:start + 16384]
        # The narrow links are the build side: with the journal there, its JSON would be the hash table.
        for row in _query("""with links as materialized (
                    select fs.flow_id,fs.source_id,fs.source_row from flow_sources fs
                    join import_source_operations op
                        on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
                    where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])))
                select fs.flow_id,fs.source_id,r.member_path,
                case when fs.flow_id in (select unnest(?::bigint[]))
                          or contains(r.details_json,'independent_voucher_reference')
                     then json_extract_string(r.details_json,'$.source_field_evidence') end cells,
                json_extract_string(r.details_json,'$.source_field_evidence_limited') limited,
                json_extract_string(r.details_json,'$.trade_no_basis') basis
                from import_records r join links fs on r.source_id=fs.source_id and r.record_no=fs.source_row
                where r.case_id=?""",
                            [case_id, batch, [flow for flow in batch if flow in serials], case_id]):
            # Two rows of one table that the import already told to be one posting state it once.
            tables.setdefault(row["flow_id"], set()).add((row["source_id"], row["member_path"]))
            if row["cells"]:
                cells = json.loads(row["cells"])
                if extra := _vouchers(cells):
                    vouchers.setdefault(row["flow_id"], set()).update(extra)
                if (row["flow_id"] in serials and not row["limited"] and row["basis"] in (None, "source_transaction_id")
                        and _transaction_serial(cells, serials[row["flow_id"]])):
                    supported.add(row["flow_id"])
    # Spelling and card aliases can already have made two raw identifiers
    # one key before _joined. The alias cannot clear a holder conflict.
    conflicted = {key for key, names in holders.items() if _holder_conflict(names)}
    found = {}
    unclear = _unclear(case_id, coarse, groups, tables, joined, withheld)
    for records, opening, continues, continued, ledger, serial, several in _by_party(_within_tables(_apart_in_each(case_id, groups, tables, peers), tables, unclear), peers, listed, case_id):
        if several is not None:
            beside.update(dict.fromkeys(records, (several, ledger)))
            if len(records) == 1:
                if not unclear.isdisjoint(records):
                    found.update({flow: (flow, "leg_clock_competition", ledger) for flow in records})
                continue
        stated = Counter((table, key) for flow_id, (key, _) in records.items() for table in tables.get(flow_id, ()))
        repeated_here = max(stated.values(), default=0) > 1
        identifiers = {joined.get(peer, (peer,))[0] for flow in records
                       if counterparty.given(peer := peers[flow][0])}
        names = {holder(peers[flow][1]) for flow in records if counterparty.given(peers[flow][1], name=True)}
        members = {member for _, member in records.values()}
        if len(members) > 1 and members <= listed:
            # Their counterparties are the same however written (``_by_party``).
            identifiers = names = frozenset()
        if ledger in conflicted and len({raw for raw, _ in records.values()}) > 1:
            held = "leg_holder_conflict"
        elif len({v for flow in records for v in vouchers.get(flow, ())}) > 1:
            held = "leg_number_conflict"
        elif len(identifiers & peer_books) > 1 or any(
                # Two complete numbers are two parties, whatever the balances and the serial say (2026-12-26).
                same_party((one, ""), (other, "")) == "apart" for one, other in combinations(identifiers, 2)) or any(not _may_be(one, other) for one, other in combinations(names, 2)):
            held = "leg_counterparty_conflict"
        elif len(identifiers) > 1 and (not all(counterparty.given(peers[flow][1], name=True) for flow in records)
                                      or not repeated_here and not records.keys() <= supported):
            held = "leg_counterparty_conflict"
        elif repeated_here or not stated:
            held = None if continues and continued else "leg_repeats_in_source"
        elif len(members) > 1:
            held = None
        else:
            held = None if continues or opening and continued else "leg_no_prior_balance"
        found.update({flow_id: (min(records), held, ledger) for flow_id in records})
    return finish(found, written, stands, peers)


def _parties_apart(links, own, scope):
    """``{(flow, flow): ledger}``: the pairs of ``links`` that write two parties, by two complete numbers or two names.
    The comparison of two exports reads numbers alone, and no name."""
    peers = {row["id"]: row for row in _query(
        f"select id,k,case when dir=1 then payer else payee end peer,counter_name from ({own}) where id in (select unnest(?::bigint[]))",
        [*scope, sorted({flow for one, other, *_ in links for flow in (one, other)})])} if links else {}
    named = dict(zip(scope[1], scope[2]))
    found = {}
    for one, other, *_ in links:
        sides = [peers[flow] for flow in (one, other) if flow in peers]
        if len(sides) < 2:
            continue
        numbers = [(named.get(side["peer"], side["peer"]) if counterparty.given(side["peer"]) else "", "") for side in sides]
        names = [holder(side["counter_name"]) for side in sides if counterparty.given(side["counter_name"], name=True)]
        if same_party(*numbers) == "apart" or len(names) == 2 and not _may_be(*names):
            found[one, other] = sides[0]["k"]
    return found


def _by_party(groups, peers, listed, case_id):
    """``groups`` with each that numbers of ``listed`` state parted by counterparty (``same_party``): the rows of one
    party are one posting, those of two parties are two, and where that is unsure each counts and all are asked.

    A row that names its own number is read without a counterparty, and its twin under the other number with that one:
    rows alike in every cell of the original but the own number name one party."""
    from .services import import_reprints
    groups, verdicts, open_rows = list(groups), {}, set()

    def told(one, other):
        pair = one, other
        if pair not in verdicts:
            verdicts[pair] = same_party(peers[one], peers[other])
        return verdicts[pair]

    for records, *_ in groups:
        members = {member for _, member in records.values()}
        if len(members) > 1 and members <= listed:
            open_rows.update(flow for pair in combinations(sorted(records), 2) if told(*pair) == "unsure" for flow in pair)
    cells = import_reprints.beside_own_number(case_id, open_rows) if open_rows else {}
    for pair, verdict in verdicts.items():
        if verdict == "unsure" and not cells.get(pair[0], set()).isdisjoint(cells.get(pair[1], ())):
            verdicts[pair] = "same"
    for records, *rest, several in groups:
        members = {member for _, member in records.values()}
        if len(members) < 2 or not members <= listed:
            yield (records, *rest, several)
            continue
        parts = []
        for flow in sorted(records):
            at = next((part for part in parts if all(told(one, flow) == "same" for one in part)), None)
            parts.append([flow]) if at is None else at.append(flow)
        for part in parts:
            asked = several if several is not None else min(records) if any(
                told(*sorted((one, other))) == "unsure"
                for rest_ in parts if rest_ is not part for one, other in product(part, rest_)) else None
            if len(part) > 1 or asked is not None:
                yield ({flow: records[flow] for flow in part}, *rest, asked)


def _returned_between(case_id, links, own, scope, joined, withheld):
    """``{(flow, flow): ledger}``: the pairs of ``links`` of which one writes the day or the minute alone and that may be
    a posting each (``_two_within``)."""
    from . import interval_walk, time_precision
    pairs = [(one, other) for one, other, aside, *_ in links if aside is not None]
    if not pairs:
        return {}
    rows = {row["id"]: row for row in _query(f"""select id,k,serial,currency,trade_time,trade_time_utc utc,amount,balance,dir from ({own})
        where id in (select unnest(?::bigint[])) and balance is not null and dir is not null and trade_time is not null""",
                                              [*scope, sorted({flow for pair in pairs for flow in pair})])}
    dated = {flow for flow, row in rows.items() if row["utc"] is None and row["trade_time"].time() == time.min}
    minutes = time_precision.whole_minutes(case_id, {
        flow: row["trade_time"] for flow, row in rows.items() if flow not in dated and not row["trade_time"].microsecond})
    asked = {}
    for pair in pairs:
        sides = [rows[flow] for flow in pair if flow in rows]
        # What two exports date a day apart is told by its time and its balance (``copies``).
        if len(sides) < 2 or len({side["trade_time"].date() for side in sides}) > 1 or not (coarse := [
                side for side in sides if side["id"] in dated or side["id"] in minutes]):
            continue
        row = min(coarse, key=lambda side: (side["id"] not in dated, side["id"]))
        asked[pair] = ((row["k"], row["currency"], row["utc"] is not None,
                        *interval_walk.span(row["utc"] or row["trade_time"], row["id"] in dated)),
                       (row["balance"] - row["dir"] * row["amount"], row["balance"]),
                       bool(row["serial"]) and len({side["serial"] for side in sides}) == 1)
    unclear = _two_within(case_id, asked, joined, withheld)
    return {pair: rows[pair[0]]["k"] for pair in sorted(unclear)}


def _two_within(case_id, asked, joined, withheld):
    """Of ``asked``, ``{name: (interval, movement, whether one issued number names it)}``, those that may be two postings
    of one day or one minute.

    A second one can only leave the same balance once as much came back within the interval. Where it did, the balances
    tell (``interval_walk``): one posting closes the interval, or it does not. Where they cannot be read, one issued
    number that both exports state is one posting; it is not where two postings close it and one does not.
    """
    from . import interval_walk
    if not asked:
        return set()
    books = {}
    for member, (ledger, *_) in joined.items():
        books.setdefault(ledger, {ledger}).add(member)
    intervals = interval_walk.read(case_id, {key for key, *_ in asked.values()}, {ledger: sorted(members) for ledger, members in books.items()},
                                   withheld=withheld, query=_query)
    found = set()
    for name, (key, move, numbered) in asked.items():
        within = intervals[key]
        if (within.unread or move not in within.moves or within.returns(move)) and not (within.closes() if numbered else within.once(move)) and (
                not numbered or move in within.moves and within.closes(again=move)):
            found.add(name)
    return found


def _unclear(case_id, coarse, groups, tables, joined, withheld):
    """Of the records of ``groups`` whose time is a day or a minute (``coarse``: ``{flow: (interval, movement)}``), those of
    the groups that no one table lists whole and that may be a posting each (``_two_within``)."""
    whole = {min(records): (records, serial) for records, *_, serial in groups if min(records) in coarse
             and not set.intersection(*(tables.get(flow) or set() for flow in records))}
    found = _two_within(case_id, {first: (*coarse[first], bool(serial)) for first, (_, serial) in whole.items()}, joined, withheld)
    return {flow for first in found for flow in whole[first][0]}


def _within_tables(groups, tables, unclear):
    """``groups`` with each of ``unclear`` parted into what one table lists together, and the first record of the group
    it was: one table's own listing is one posting, whatever the other export states."""
    for records, *rest, several in groups:
        if unclear.isdisjoint(records):
            yield (records, *rest, several)
            continue
        parts = []
        for flow in sorted(records):
            near = [part for part in parts if any(not tables.get(flow, set()).isdisjoint(tables.get(other, ())) for other in part)]
            parts = [part for part in parts if part not in near] + [[flow, *(other for part in near for other in part)]]
        for part in parts:
            yield ({flow: records[flow] for flow in sorted(part)}, *rest, min(records) if several is None else several)


def _apart_in_each(case_id, groups, tables, peers):
    """``groups`` with each that joined exports state several times apiece made one a posting, and last the
    first record of the group it was, or None where it is whole.

    A ledger that posts twice alike in one second states both in each of its
    exports. The comparison took the first of one with the first of the
    other, so the two exports count as many as the fuller one does, and what
    an export prints twice is as open as it is in that export alone. Records
    that a same-side pair judges one go together first, then those of one
    counterparty, then those that name none.
    """
    from . import db
    same = {frozenset((row["left_id"], row["right_id"])) for row in db.q_raw(
        "select left_id,right_id from same_side_group_pairs where case_id=? and judged='same'", [case_id])}
    for records, *rest in groups:
        places = {}
        for flow, (raw, member) in records.items():
            for table in tables.get(flow, ()):
                places.setdefault((table, raw, member), []).append(flow)
        if (all(rest[1:3]) or len({member for _, member in records.values()}) < 2
                or max(map(len, places.values()), default=0) < 2 or {f for p in places.values() for f in p} != set(records)):
            yield (records, *rest, None)
            continue

        def party(flow):
            return peers[flow][0] if counterparty.given(peers[flow][0]) else ""

        postings = []
        for place in sorted(places, key=lambda place: (-len(places[place]), min(places[place]))):
            waiting, open_ = sorted(set(places[place])), list(range(len(postings)))
            for alike in (lambda one, other: one == other or frozenset((one, other)) in same,
                          lambda one, other: party(one) == party(other),
                          lambda one, other: not party(one) or not party(other)):
                for flow in list(waiting):
                    at = next((at for at in open_ if any(alike(flow, other) for other in postings[at])), None)
                    if at is not None:
                        open_.remove(at)
                        waiting.remove(flow)
                        postings[at].append(flow)
            postings.extend([flow] for flow in waiting)
        for flows in postings:
            yield ({flow: records[flow] for flow in flows}, *rest, min(records))


# Ways an instant's postings may be counted that ``_once`` tries before it holds the instant.
ONCE_LIMIT = 4096


def _once(instants, before, after, stated, leg):
    """Whether the overlapping time intervals prove a single posting of ``leg``.

    The balance the ledger reaches the instant with is the one the latest
    earlier instant leaves (``before``: of the balances its records leave,
    the one no other of its records starts from), and the one it leaves
    with is the one the next instant starts from (``after``, alike); each
    must be one. Records alike in amount, balance, direction, serial and
    written clock are one group, stated at most as often as one export (one own
    number as written) states it and at least once. One posting where
    exactly one count of each group takes the first balance to the second,
    and in it ``leg`` counts once. A record without a direction, or more
    ways than ``ONCE_LIMIT``, decides nothing.
    """
    if before is None or after is None or any(item.direction is None or item.balance is None for item in stated):
        return False
    reached = instants[before][0] - instants[before][1]
    left = instants[after][1] - instants[after][0]
    if len(reached) != 1 or len(left) != 1:
        return False
    keys = sorted(stated, key=repr)
    most = [max(stated[key].values()) for key in keys]
    ways = 1
    for count in most:
        ways *= count
        if ways > ONCE_LIMIT:
            return False
    (start,), (end,) = reached, left
    solutions = [counts for counts in product(*(range(1, count + 1) for count in most))
                 if start + sum(count * key.direction * key.amount for count, key in zip(counts, keys)) == end]
    if len(solutions) != 1 or solutions[0][keys.index(leg)] != 1:
        return False
    # A net change does not prove the intermediate balances. Require a continuous,
    # unambiguous walk in which each posting can occur inside its source interval.
    following = {}
    for key in keys:
        prior = _before(key)
        if prior in following:
            return False
        following[prior] = key
    remaining = dict(zip(keys, solutions[0]))
    point = before
    for _ in range(sum(solutions[0])):
        key = following.get(start)
        if key is None or not remaining[key]:
            return False
        remaining[key] -= 1
        start = key.balance
        point = max(point, key.low)
        if point > key.high:
            return False
    return start == end


def _ends(row, joined):
    """The ends of a record as every record of its leg is read, by the keys the case held before
    the ledgers were joined: a counterparty that is another number of the record's own ledger is
    no counterparty."""
    payer, payee = row["payer"], row["payee"]
    if payer != payee and joined.get(payer, (payer,))[0] == joined.get(payee, (payee,))[0]:
        return (payer, "") if payer == row["member"] else ("", payee)
    return payer, payee


def _own_named(case_id, own, scope, joined, nodes, found, written, ends, node_of):
    """Add to ``found`` the records of joined ledgers that name their own number on both ends.

    Such a record states no direction (the account export of a ledger
    writing its own number as the counterparty), so it is no leg above. The
    other export states the same posting with a direction, the counterparty
    another number of the ledger: equal in serial, time, amount, currency and
    balance, the two are one posting, read as that record states it. Equal to
    records of more than one leg, it is held (``leg_names_own_number``).
    """
    from . import db
    if not joined:
        return
    posting = "k,serial,trade_time,trade_time_utc,amount,currency,balance"
    ledgers = sorted({ledger for ledger, _ in joined.values()})
    named = _query(f"""select id,member,hash({posting}) h,{posting} from ({own})
        where dir is null and payer=payee and payer=member and trade_time is not null and balance is not null
            and amount>0 and k in (select unnest(?::varchar[]))""", [*scope, ledgers])
    if not named:
        return
    stated = {}
    for row in _query(f"""select id,member,payer,payee,{posting} from ({own})
            where {_COUNTED} and hash({posting}) in (select unnest(?::ubigint[]))""",
                        [*scope, sorted({row["h"] for row in named})]):
        if "" in _ends(row, joined):
            ends[row["id"]] = _ends(row, nodes)
            node_of[row["id"]] = nodes.get(row["member"], (row["member"],))[0]
            stated.setdefault(tuple(row[name] for name in posting.split(",")), []).append(row["id"])
    for row in named:
        node_of[row["id"]] = nodes.get(row["member"], (row["member"],))[0]
        records = stated.get(tuple(row[name] for name in posting.split(",")), ())
        legs = {found[flow_id][0] if flow_id in found else flow_id for flow_id in records}
        if len(legs) == 1:
            [leg] = legs
            for flow_id in records:
                found.setdefault(flow_id, (leg, None, row["k"]))
                # The record that states the direction is the one the posting is read by.
                written.setdefault(flow_id, (0,))
            found[row["id"]] = (leg, found[leg][1] if leg in found else None, row["k"])
        elif legs:
            found[row["id"]] = (row["id"], "leg_names_own_number", row["k"])


def _fullness(row, minutes):
    """How much of its posting a record states, least first for the fullest: the time to the second
    before the minute before the day, a balance, a serial, a counterparty, and then the number the ledger is
    named by before its other numbers, so that the postings of one ledger are read from one of its
    exports wherever the exports say as much. The counterparty as written decides between records
    of one number."""
    stamp = row["utc"] or row["trade_time"]
    coarse = 2 if row["utc"] is None and stamp.time() == time.min else int(row["id"] in minutes)
    return (coarse, row["balance"] is None, not row["serial"], not counterparty.given(row["counter"]), row["member"] != row["k"],
            row["member"], row["counter"])


def _linked(found, links, written):
    """``found`` with the groups that ``links`` join made one, each named by the record that states
    the posting most fully (``_fullness``; a record nothing was read of comes last)."""
    last = (3,)
    if not links:
        named = {}
        for flow_id, (leg, *_) in found.items():
            named[leg] = min(named.get(leg, flow_id), flow_id, key=lambda one: (written.get(one, last), one))
        return {flow_id: (named[leg], *rest) for flow_id, (leg, *rest) in found.items()}
    parent = {}

    def find(key):
        while parent.setdefault(key, key) != key:
            parent[key] = key = parent[parent[key]]
        return key

    for one, other, *_ in (*((flow_id, leg) for flow_id, (leg, *_) in found.items()), *links):
        parent[find(one)] = find(other)
    groups = {}
    for flow_id in sorted(parent):
        groups.setdefault(find(flow_id), []).append(flow_id)
    return {flow_id: (min(records, key=lambda one: (written.get(one, last), one)),
                      next((found[one][1] for one in records if one in found and found[one][1]), None),
                      next((found[one][2] for one in records if one in found), None))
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


def _covered_balances(case_id):
    """Direct coverage by an active non-book statement. Use the original
    account and wall clock, before aliases or any previous ledger decision.
    A repeated print can itself break a continuous source segment."""
    from . import time_precision
    statements = balance_chain._statements(case_id)
    if not statements:
        return set()
    from .source_ledger import settled_flows_sql
    scopes, book = {(item["account"], item["currency"]) for item in statements}, settled_flows_sql(case_id, every=True)
    keys = {}
    for row in _query(f"""select distinct self_account,currency from {book}
            where case_id=? and currency in (select unnest(?::varchar[]))""",
                      [case_id, sorted({item["currency"] for item in statements})]):
        key = balance_chain.account_key(row["self_account"])
        if (key, row["currency"]) in scopes:
            keys[row["self_account"]] = key
    if not keys:
        return set()
    spans = {}
    whole = {}
    for row in _query(f"""select id,self_account,currency,trade_time,trade_time_utc from {book}
            where case_id=? and self_account in (select unnest(?::varchar[]))""", [case_id, list(keys)]):
        scope = keys[row["self_account"]], row["currency"]
        if scope not in scopes or not (span := balance_chain._wall_span(row)):
            continue
        start, end = span
        if start == end and not start.microsecond:
            end = start.replace(microsecond=999999)
            if not start.second:
                whole[row["id"]] = start
        spans[row["id"]] = (*scope, [(start, end, row["id"])])
    for flow in time_precision.whole_minutes(case_id, whole):
        spans[flow][2][0] = (whole[flow], whole[flow].replace(second=59, microsecond=999999), flow)
    return balance_chain._withheld_segments(case_id, spans, statements)


def _compared(case_id):
    """The case's ledger identities, open pairs, and repeated legs read under them."""
    withheld = _covered_balances(case_id)
    # An explicit statement also covers a continuous chain of that same
    # balance. Read whole source members here, outside the import transaction.
    if withheld:
        _, places, _, segments = balance_chain._ledger_segments(case_id, withheld)
        for segment in {scope for pairs, _ in places.values() for scope, _ in pairs}:
            withheld.update(flow for _, _, flow in segments[segment][2])
    found, held, links, counted = _joined(case_id, withheld)
    _step()
    listed = {key for pair, (status, *_, detail) in held.items() if status in ("same", ONCE) and detail.endswith(_LISTED_BARS)
              for key in pair}
    return found, held, _leg_folds(case_id, counted, links, withheld=withheld, listed=listed, nodes=found)


def refresh(case_id, compared=None):
    """Store the case's ledger identities, open pairs and repeated legs (``compared``, else read now);
    True when any changed."""
    from . import db
    found, held, folds = compared or _compared(case_id)
    changed = _store(case_id, "ledger_identities", (("member", "varchar"), ("ledger", "varchar"), ("basis", "varchar")), found)
    changed |= _store(case_id, "ledger_identity_pairs", (
        ("left_key", "varchar"), ("right_key", "varchar"), ("verdict", "varchar"), ("shared", "bigint"),
        ("detail", "varchar")), held)
    # Two exports repeat a leg only once they are one ledger: the repeated legs are read under the identities.
    changed |= _store(case_id, "ledger_leg_folds", (("flow_id", "bigint"), ("leg", "bigint"), ("held", "varchar"),
                                                    ("ledger", "varchar"), ("payer", "varchar"), ("payee", "varchar"),
                                                    ("beside", "bigint")),
                      folds)
    # Identities that stood through the write and read the same need not be taken up again.
    standing = mode() == "on" and not changed and bool(db.q_raw(
        "select 1 from ledger_identity_state where case_id=? and policy=?", [case_id, POLICY]))
    db.x("insert into ledger_identity_state(case_id,policy,print,recheck) values (?,?,?,?) "
         "on conflict(case_id) do update set policy=excluded.policy,print=excluded.print,recheck=excluded.recheck",
         [case_id, _reading() + ("" if standing or mode() != "on" else _TAKING_UP), _print(case_id),
          "failed" if any(verdict == BROKEN for verdict, *_ in held.values()) else None])
    return changed


_NOTHING = "0:None"


def _print(case_id):
    """A digest of every record of the case that names a number already joined or counted as one leg,
    in any role, under the number it is read as: a write that leaves it unchanged touched none of them
    (``read_later``). Include source links: the last support for a transaction
    column or a precise clock can disappear without removing its flow.
    A statement can change a balance proof without changing any links.
    Hash which marked rows it covers, so unrelated notes leave them standing."""
    from . import db
    if not db.q_raw("""select 1 from ledger_identities where case_id=?
            union all select 1 from ledger_leg_folds where case_id=? and ledger is not null limit 1""",
                    [case_id, case_id]):
        # Nothing joined or counted as one leg: no record names such a number (the digest of none).
        return _NOTHING
    rows = db.q_raw("""with marked as (
            select member number from ledger_identities where case_id=?
            union select ledger from ledger_identities where case_id=?
            union select ledger from ledger_leg_folds where case_id=? and ledger is not null
            union select unnest([left_key,right_key]) from ledger_identity_pairs where case_id=? and verdict='counted_once'
            union select unnest(case when f.self_account=f.payer_account then [f.payee_account,l.payee]
                                     else [f.payer_account,l.payer] end)
            from ledger_leg_folds l join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where l.case_id=? and l.held is null and l.payer is not null
              and case when f.self_account=f.payer_account then f.payee_account<>l.payee
                       else f.payer_account<>l.payer end)
        select count(*) records, sum(hash(f.id, f.trade_no, f.trade_time, f.payer_account, f.payee_account,
                 f.self_account, f.amount, f.balance, f.currency, f.payer_name, f.payee_name, f.self_name,
                 f.trade_time_utc,fs.source_id,fs.source_row,
                 f.id in (select unnest(?::bigint[])))::hugeint) digest
        from ledger_book_flows f
        left join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
        where f.case_id=? and (f.self_account in (select number from marked)
          or f.payer_account in (select number from marked) or f.payee_account in (select number from marked))""",
        [*[case_id] * 5, sorted(_covered_balances(case_id)), case_id])
    # What a file pairs off speaks for a joined pair too (``_taken_back``).
    [taken] = db.q_raw(f"""with taken as ({_pairs_off()})
        select count(*) records,sum(hash(source_id,member_path,source_row,posting,partner)::hugeint) digest from taken
        where json_extract_string(posting,'$.own') in (select raw_self_account from ledger_book_flows where case_id=?
            and self_account in (select member from ledger_identities where case_id=?
                union select ledger from ledger_identities where case_id=?
                union select unnest([left_key,right_key]) from ledger_identity_pairs where case_id=? and verdict='counted_once'))""",
                         [case_id] * 6)
    return f"{rows[0]['records']}:{rows[0]['digest']}" + (f":{taken['records']}:{taken['digest']}" if taken["records"] else "")


# A case is read after each write that changes its records, in a transaction of its own: the
# comparison reads the whole case, which the write that changed it cannot afford to wait for or
# to fail with. Until then its identities stand for no reader (``read_later``) and each record
# counts as written. One worker reads the cases that wait, one at a time. FUND_LEDGER_IDENTITY
# chooses what the reading is for: ``shadow`` stores it and no reader uses it (a measurement),
# ``off`` reads nothing.
_guard = threading.Lock()
_pending = {}  # the cases that wait for the worker, in order; guarded by _guard
_active = None  # the case the worker reads; guarded by _guard
_allowed = {}  # the memory the last read of a case ran under, in bytes; guarded by _guard
# Cases read since their last write, or since the start queued them: the writer and the worker both
# come to read a written case, and whichever comes second does not try a read that failed again.
_tried = set()  # guarded by _guard
_worker = None  # guarded by _guard
_cancel = threading.Event()
# The policy stored for a case whose last read failed, before the reason.
_UNREAD = "unread:"
# After the policy of a case whose identities are stored and wait to be taken up by its readers.
_TAKING_UP = "+taking-up"
# Between "memory" and the bytes the read that ran short was allowed. A start tries the case again where it can allow
# ``_MORE`` of that: the same budget runs short again, at the cost of most of a read. Without the bytes (an earlier
# version wrote "memory" or "memory+again") a start tries it once, and the bytes are known then.
_UNDER = "@"
_MORE = Decimal("1.25")


class _Cancelled(Exception):
    """The worker was asked to stop: the case it was reading stays unread."""


def mode():
    value = os.environ.get("FUND_LEDGER_IDENTITY", "")
    return value if value in ("off", "shadow") else "on"


def enabled():
    return mode() != "off"


def _reading():
    """The policy a case read now is stored under: only ``POLICY`` itself stands for readers
    (``standing_ledger_identities`` in ``db``)."""
    return POLICY if mode() == "on" else f"{POLICY}+{mode()}"


def _step():
    if _cancel.is_set() and threading.current_thread() is _worker:
        raise _Cancelled


def _read(case_id):
    """Read one case where it was last read under another policy or never.

    Two transactions where the write hid the identities: the first stores
    them, the second derives the case again under them and only then lets
    them stand. Where they stood through the write, one: the identities and
    what is derived under them change together or not at all. A write of the
    case between the two marks it unread (``read_later``): the second does
    nothing and the case is read again. Until the second commits, readers
    count each record as written.
    """
    from . import analysis_snapshot, case_derivation, db, pages_beside
    from .services import tracing, upgrade_reread
    # Asked to stop, the worker touches the database no more: it may be closing (``stop``).
    _step()
    if case_derivation.waits(case_id):
        return  # read once it is derived (``read_waiting``)

    def due():
        return db.q_raw("""select 1 from cases c left join ledger_identity_state s on s.case_id=c.id
            where c.id=? and (coalesce(s.policy,'')<>? or s.recheck is not null)""", [case_id, _reading()])
    # As much memory as the import that wrote the case: a large case has the local models make way.
    budget = nullcontext() if getattr(db._transaction_state, "depth", 0) else db.memory_headroom(
        "ledger_identity", relieve=upgrade_reread.models_give_way(case_id))
    # An import compares within its own loan and is not background work (``read_now``).
    pages = pages_beside.prepared(case_id, whole=False) if not getattr(db._transaction_state, "depth", 0) and due() else nullcontext()
    with _guard:
        _allowed[case_id] = db.headroom_offer()
    with pages, budget as allowed:
        if allowed is not None:
            with _guard:
                _allowed[case_id] = allowed
        with db.transaction():
            _step()
            if case_derivation.waits(case_id):
                return
            if not due():
                return
            with _guard:
                if case_id in _tried:
                    return
                _tried.add(case_id)
            begun = _written(case_id)
        # The comparison reads the whole case one statement at a time, each in a short transaction of
        # its own: writers and readers go between two. What it read is stored only where no write came
        # between (the analysis revision and the state the case was read from are as they were).
        compared = _compared(case_id)
        _step()
        with db.import_transaction(single_thread=True):
            _step()
            if _written(case_id) != begun:
                # Compared across a write: the case is read again from the start.
                with _guard:
                    _tried.discard(case_id)
                _queue([case_id])
                return
            # Identities that stood through the write (it touched none of their numbers) stand on until
            # those read now are taken up: both in this one transaction, so that a failure leaves the
            # identities and everything derived under them as they were.
            stood = bool(db.q_raw("select 1 from ledger_identity_state where case_id=? and policy=?",
                                  [case_id, POLICY]))
            former = _marked(case_id) if stood else set()
            asked = stood and _rows_asked(case_id)
            against, open_pairs = _speaking_against(case_id), maybe_one(case_id)
            refresh(case_id, compared)
            if maybe_one(case_id) != open_pairs:
                # An open row of one of the two may be the other's (``ledger_navigation.maybe_one``).
                _retrace(case_id)
                with upgrade_reread.same_write(case_id):
                    analysis_snapshot.invalidate(case_id, refresh_source_index=False)
            # The write derived its folds while these were still spoken against: their rows may be one again.
            cleared = {number for pair in against - _speaking_against(case_id) for number in pair}
            if stood and _taking_up(case_id):
                _take_up(case_id, former | cleared, asked)
        if mode() != "on":
            return
        if not stood:
            _step()
            with db.import_transaction(single_thread=True):
                _step()
                if _taking_up(case_id):
                    _take_up(case_id, cleared)
    if tracing.needs_refresh(case_id):
        tracing.refresh_later(case_id)
    return True


def _written(case_id):
    """What a write of the case moves: its analysis revision (every public writer invalidates it) and
    the state it was read from (``read_later``, ``readings_changed``)."""
    from . import db
    revision = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    state = db.q_raw("select policy,print,recheck from ledger_identity_state where case_id=?", [case_id])
    return revision, state


def _taking_up(case_id):
    """Let the identities stored for the case stand, in the caller's transaction, where they wait to."""
    from . import db
    if not db.q_raw("select 1 from ledger_identity_state where case_id=? and policy=?",
                    [case_id, POLICY + _TAKING_UP]):
        return False
    db.x("update ledger_identity_state set policy=? where case_id=?", [POLICY, case_id])
    return True


def _marked(case_id):
    """The numbers the case's identities and repeated legs name: joined keys, their ledgers, and the
    ledgers whose legs count once."""
    from . import db
    return {row["number"] for row in db.q_raw("""
        select member number from ledger_identities where case_id=?
        union select ledger from ledger_identities where case_id=?
        union select ledger from ledger_leg_folds where case_id=? and ledger is not null
        union select unnest([left_key,right_key]) from ledger_identity_pairs where case_id=? and verdict='counted_once'""",
        [case_id] * 4)}


def _sources(case_id, numbers):
    """The sources with a record naming any of ``numbers``, in any role, as its keys read them."""
    from . import db
    return sorted(row["source_id"] for row in db.q_raw("""
        select distinct fs.source_id from ledger_book_flows f
        join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
        where f.case_id=? and (f.self_account in (select unnest(?::varchar[]))
          or f.payer_account in (select unnest(?::varchar[])) or f.payee_account in (select unnest(?::varchar[])))""",
        [case_id, *[sorted(numbers)] * 3]))


def _retrace(case_id):
    """In the transaction that changes which identities stand: the steps traced so far were decided under
    the ledgers as read before. They are decided again once the case is read (``_read``), or on the next
    start or opening of the case."""
    from . import db
    from .services import tracing
    if db.q_raw("""select 1 from trace_requests where case_id=?
            union all select 1 from trace_pending where case_id=? limit 1""", [case_id, case_id]):
        tracing.mark_stale(case_id)


def speaks_against(verdict):
    """Whether a pair's verdict holds something against one book, and not merely that it is not shown."""
    return bool(verdict) and verdict not in ("same", ONCE) and not verdict.startswith(("copy_", "class_copy_"))


def maybe_one(case_id):
    """The pairs of numbers whose ledgers are one, or may be: they coincide, and nothing shows them to be two. What
    could not be settled or compared shows nothing, and neither does a holder written otherwise, nor a third book
    that only one of the two agrees with (``class_``). Each number is there as stored and as it is compared."""
    from . import db
    return {frozenset(spelling for number in (row["one"], row["other"]) for spelling in (number, account_keys.spelling_key(number)) if spelling)
            for row in db.q_raw("""select member one,ledger other,'same' verdict from ledger_identities where case_id=?
                union all select left_key,right_key,verdict from ledger_identity_pairs where case_id=?""", [case_id, case_id])
            if not speaks_against(row["verdict"]) or row["verdict"].startswith("class_")
            or row["verdict"] in ("transfers_unsettled", "balance_withheld", "names_differ")}


def _counted_against(case_id):
    """The numbers of pairs that something speaks against and whose rows were counted once while no verdict stood."""
    from . import db
    if not (pairs := _speaking_against(case_id)):
        return set()
    folded = db.q_raw("""select distinct least(f.self_account,k.self_account) one,greatest(f.self_account,k.self_account) other
        from same_side_folds s join ledger_book_flows f on f.case_id=s.case_id and f.id=s.flow_id
        join ledger_book_flows k on k.case_id=s.case_id and k.id=s.kept_id
        where s.case_id=? and s.flow_id<>s.kept_id and f.self_account<>k.self_account""", [case_id])
    return {number for row in folded if (row["one"], row["other"]) in pairs for number in (row["one"], row["other"])}


def _rows_asked(case_id):
    """Whether two numbers may be one account and are not shown to be: rows both write are asked about (``same_side_pairs``)."""
    from . import db
    return bool(db.q_raw("select 1 from ledger_identity_pairs where case_id=? and regexp_matches(verdict,'^(class_)?copy_') limit 1", [case_id]))


def _speaking_against(case_id):
    """The pairs of the case that something speaks against."""
    from . import db
    return {(row["left_key"], row["right_key"]) for row in db.q_raw(
        "select left_key,right_key,verdict from ledger_identity_pairs where case_id=?", [case_id]) if speaks_against(row["verdict"])}


def _take_up(case_id, former=frozenset(), asked=False):
    """Have the case's readers count under the identities just read, in the transaction that lets them stand.

    The write that changed the case derived its events and folds while no
    identity stood, each record as written, or under ``former`` identities. Where keys are now one ledger or
    records one leg, those are derived again; where only a mark changed (a
    pair that coincides and is not joined, a group held), the revision moves
    so that a reader fetches it. ``asked``: rows were asked about under the former verdicts.
    """
    from . import analysis_snapshot, db, event_resolution
    from .services import upgrade_reread
    numbers = _marked(case_id) | set(former) | _counted_against(case_id)
    if numbers or asked or _rows_asked(case_id):
        _step()
        # Only the records of those numbers read otherwise now (``former``: the identities that stood
        # until this read): the events of their sources are derived again, the rest stay. A delta the
        # event cache cannot take derives every event, as before.
        event_resolution.rebuild(case_id, ledgers_read=True, changed_sources=_sources(case_id, numbers))
        _retrace(case_id)
    elif not db.q_raw("select 1 from ledger_identity_pairs where case_id=? limit 1", [case_id]):
        return
    # Derived from what the last write left, not a write of the case since: a re-read can still be reverted.
    with upgrade_reread.same_write(case_id):
        analysis_snapshot.invalidate(case_id, refresh_source_index=False)


def _failed(case_id, error):
    """The read of a case failed and was rolled back whole: record it, and say on the case why
    nothing is joined (``unread``). Each record of the case counts as written."""
    global _active
    from . import db, diagnostics
    short = isinstance(error, (MemoryError, db.duckdb.OutOfMemoryException))
    with _guard:
        allowed = _allowed.pop(case_id, None)
        if _active == case_id:
            _active = None
    diagnostics.record("ledger_identity_failed", error=error, code="memory" if short else "failed")
    try:
        with db.transaction():
            reason = ("memory" + (f"{_UNDER}{allowed}" if allowed else "")) if short else "failed"
            if db.q_raw("select 1 from ledger_identity_state where case_id=? and policy=?", [case_id, POLICY]):
                # Identities that stood through the write stand on; the records since are not joined.
                db.x("update ledger_identity_state set recheck=? where case_id=?", [reason, case_id])
            elif db.q_raw("select 1 from cases where id=?", [case_id]):
                db.x("insert into ledger_identity_state(case_id,policy,recheck) values (?,?,null) "
                     "on conflict(case_id) do update set policy=excluded.policy,recheck=null",
                     [case_id, _UNREAD + reason])
    except Exception as marking:  # noqa: BLE001 - without the mark the case is unread all the same
        diagnostics.record("ledger_identity_mark_failed", error=marking)
    _feed(case_id)  # the question of an open card ends, rather than wait on


def _feed(case_id):
    """The comparison of the case ended. The 2+1 asked nothing about it meanwhile, whether or not anything changed: its
    questions are listed anew. None of them runs, and one about a column of a new file goes on. An error here is not the
    comparison's: it is recorded under its own name, and the worker goes on."""
    from . import diagnostics
    try:
        from .services.decisions import queue as decision_queue
        decision_queue.feed(case_id)
    except Exception as error:  # noqa: BLE001 - the comparison has ended as it has
        diagnostics.record("ledger_identity_notice_failed", error=error)


def unread(case_id):
    """Why no identity of the case stands, else None: ``"pending"`` while the case waits to be read
    (or its identities wait to be taken up), ``"memory"`` or ``"failed"`` after a read that did not
    complete. The canvas says that exports of one ledger are not joined and may count twice; the
    revision moves once they are. The next write, the user (``compare_again``) or a start (``ensure_all``) reads a
    failed case again."""
    from . import case_derivation, db
    if (why := case_derivation.reason(case_id)) is not None:
        return why  # its rows are those of an earlier version of the program
    if not enabled() or mode() == "shadow":
        return None
    rows = db.q_raw("select policy,recheck from ledger_identity_state where case_id=?", [case_id])
    policy = rows[0]["policy"] if rows else None
    if policy == POLICY or policy is not None and policy.startswith(_UNREAD):
        why = _why((rows[0]["recheck"] or "") if policy == POLICY else policy[len(_UNREAD):])
        with _guard:
            # One that broke off waits again once a start or the user has it tried: what is stored stands until that ends.
            # A queued one that its writer has tried meanwhile is not tried again (``_work``).
            waits = case_id == _active or case_id in _pending and case_id not in _tried
            return "pending" if why and waits else why or None
    return "pending" if db.q_raw("select 1 from flows where case_id=? limit 1", [case_id]) else None


def _why(stored):
    """The reason in what ``_failed`` stored, without the memory; an earlier version wrote "memory+again"."""
    return re.split("[@+]", stored, maxsplit=1)[0]


def _offers_more(stored):
    """Whether a read that ran short may pass now: clearly more memory can be allowed than it had, or nobody knows."""
    from . import db
    under = stored.partition(_UNDER)[2]
    return not under.isdecimal() or db.headroom_offer() >= int(under) * _MORE


def compare_again(case_id):
    """The user asks for the comparison that broke off: the case waits for it once more, whatever memory it ran short
    of. Nothing where none broke off, so a second press, or one beside a comparison that waits or runs, changes nothing.
    Returns what ``unread`` says then."""
    from . import case_derivation, db
    with db.transaction():
        if case_derivation.derive_again(case_id) or unread(case_id) not in ("memory", "failed"):
            return unread(case_id)
        if db.q_raw("select 1 from ledger_identity_state where case_id=? and policy=?", [case_id, POLICY]):
            db.x("update ledger_identity_state set recheck='pending' where case_id=?", [case_id])
        else:
            db.x("delete from ledger_identity_state where case_id=?", [case_id])
        with _guard:
            _tried.discard(case_id)
        _queue([case_id])
        return unread(case_id)


def _work():
    global _worker, _active
    while True:
        with _guard:
            _active = None
            if _cancel.is_set() or not _pending:
                _worker = None
                _cancel.clear()
                return
            case_id = next(iter(_pending))
            del _pending[case_id]
            if case_id in _tried:
                # Its writer read it once its write committed (read_now).
                continue
            _active = case_id
        try:
            # A write of the case holds the database until it has committed: the read starts after it.
            compared = _read(case_id)
            with _guard:
                _active = None
            if compared:
                _feed(case_id)
        except _Cancelled:
            with _guard:
                _tried.discard(case_id)
        except Exception as error:  # noqa: BLE001 - the case stays unread; the next write or start tries again
            if _cancel.is_set():
                # Stopped: the database may have closed under the read. Nothing failed, and nothing
                # is written to a database that may be closed.
                with _guard:
                    _tried.discard(case_id)
            else:
                _failed(case_id, error)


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

    Where the write added, removed or re-read a record naming a number that
    is joined or counted as one leg (``_print``), from here until the read no
    identity of the case stands: what the write derives next counts each
    record as written, as does a reader that comes before the read. Where it
    touched none, those identities stand on and the read only checks them. Reading must never fail the write that changed
    the case: a failure here would roll the import back. A case that fails
    to read stays unread, with the failure recorded, and is tried again by
    the next write or start.
    """
    from . import db
    rows = db.q_raw("select print from ledger_identity_state where case_id=? and policy=?", [case_id, POLICY])
    if rows and rows[0]["print"] == _print(case_id):
        # The write touched no number joined or counted as one leg: those stand until the read.
        db.x("update ledger_identity_state set recheck='pending' where case_id=?", [case_id])
    else:
        db.x("delete from ledger_identity_state where case_id=?", [case_id])
        if rows and rows[0]["print"] != _NOTHING:
            _retrace(case_id)
    with _guard:
        _tried.discard(case_id)
    if enabled():
        _queue([case_id])


@contextmanager
def as_written(case_id):
    """In the caller's transaction: no identity of the case stands for what is read inside."""
    from . import db
    standing = db.q_raw("select 1 from ledger_identity_state where case_id=? and policy=?", [case_id, POLICY])
    if standing:
        db.x("update ledger_identity_state set policy=? where case_id=?", [POLICY + "+aside", case_id])
    yield
    # A failure inside ends the transaction, and the update with it.
    if standing:
        db.x("update ledger_identity_state set policy=? where case_id=?", [POLICY, case_id])


def readings_changed(case_id):
    """In the caller's transaction: the numbers the case's records are read as changed under
    identities that stand (a card the user's answer ties to an account, or no longer). Hide them
    as a write that touches them would and read the case after the transaction; True where they
    stood, and what was derived under them is to be derived again."""
    from . import db
    if not db.q_raw("select 1 from ledger_identity_state where case_id=? and policy=?", [case_id, POLICY]):
        return False
    db.x("delete from ledger_identity_state where case_id=?", [case_id])
    _retrace(case_id)
    with _guard:
        _tried.discard(case_id)
    if enabled():
        _queue([case_id])
    return True


def read_again(case_id):
    """In the caller's transaction: what the ledgers are compared by changed (an answer about two of their rows), and no
    number they are read as. The identities stand until the case is read, after the transaction."""
    from . import db
    db.x("update ledger_identity_state set recheck='pending' where case_id=? and policy=?", [case_id, POLICY])
    with _guard:
        _tried.discard(case_id)
    if enabled():
        _queue([case_id])


def read_waiting(case_id):
    """The case was derived after it had waited (``case_derivation``): read it now."""
    if enabled():
        _queue([case_id])


def ensure_all():
    """After start: queue each case not read under this policy.

    A case whose read failed counts each record as written, says why, and is
    tried again at the next start. One that ran out of memory is tried where
    clearly more can be allowed than it had (models load on demand, so a start
    is when most memory is free), so that a machine short of memory does not
    spend each start on a read that fails again; its next write and the user
    (``compare_again``) try it whatever is free."""
    from . import db
    if enabled():
        rows = db.q_raw(
            """select c.id, coalesce(s.policy,'') policy, coalesce(s.recheck,'') recheck
               from cases c left join ledger_identity_state s on s.case_id=c.id
               where (coalesce(s.policy,'')<>? or coalesce(s.recheck,'')<>'')
                 and exists(select 1 from flows f where f.case_id=c.id) order by c.id""", [_reading()])
        rows = [row for row in rows if not any(stored.startswith("memory") and not _offers_more(stored)
                                               for stored in (row["policy"].removeprefix(_UNREAD), row["recheck"]))]
        with _guard:
            _tried.difference_update(row["id"] for row in rows)
        _queue([row["id"] for row in rows])


PAGE = 200


# A leg stated more than once of which the user, or a rule since, settled every pair that was asked.
_ANSWERED = """(l.beside is not null and exists (select 1 from ledger_leg_folds o join same_side_group_pairs p
        on p.case_id=o.case_id and o.flow_id in (p.left_id,p.right_id) where o.case_id=l.case_id and o.beside=l.beside and p.judged is not null)
      and not exists (select 1 from ledger_leg_folds o join same_side_group_pairs p
        on p.case_id=o.case_id and o.flow_id in (p.left_id,p.right_id) where o.case_id=l.case_id and o.beside=l.beside and p.judged is null))"""


def repeats(case_id, account, other=None, *, offset=0, limit=PAGE):
    """The records behind a node's possible repeats, read only.

    With ``other``: the records of the two nodes that state one leg alike
    (``node_marks`` "accounts"), paired in the order of their records:
    ``{"pairs": [[[ids of account], [ids of other]], ...], "total"}``, a pair
    a leg. Without: the groups of the node's ledger that state one leg more
    than once and are held (``legs``):
    ``{"groups": [{"held", "ids"}], "total"}``. IDs are strings.
    """
    from . import db
    if other is None:
        rows = db.q_raw(f"""select coalesce(beside,leg) leg,coalesce(any_value(held),'leg_repeats_in_source') held,
                list(flow_id order by flow_id) ids,count(*) over () total
            from standing_ledger_leg_folds l where case_id=? and ledger=? and (held is not null or beside is not null)
              and not {_ANSWERED} group by coalesce(beside,leg) order by 1 limit ? offset ?""", [case_id, account, limit, offset])
        return {"groups": [{"held": row["held"], "ids": [str(flow_id) for flow_id in row["ids"]]} for row in rows],
                "total": rows[0]["total"] if rows else 0}
    members = {row["member"]: row["ledger"] for row in db.q_raw(
        "select member,ledger from standing_ledger_identities where case_id=? and ledger in (?,?)",
        [case_id, account, other])}
    sides = {account: {account} | {member for member, ledger in members.items() if ledger == account},
             other: {other} | {member for member, ledger in members.items() if ledger == other}}
    keys = sorted(sides[account] | sides[other])
    # A number or a counterparty one side leaves blank differs from nothing (``_coinciding``). A number
    # that differs is listed where it is what kept the two apart or what they were compared for.
    numbers = bool(db.q_raw("""select 1 from standing_ledger_identity_pairs where case_id=?
        and verdict in ('number_differs','copy_two_numberings','copy_twin_serials')
        and left_key in (select unnest(?::varchar[])) and right_key in (select unnest(?::varchar[])) limit 1""",
                            [case_id, keys, keys]))
    # Two that agree only as far as one writes the time are listed by the day.
    rough = bool(db.q_raw("""select 1 from standing_ledger_identity_pairs where case_id=? and verdict=?
        and left_key in (select unnest(?::varchar[])) and right_key in (select unnest(?::varchar[])) limit 1""",
                          [case_id, ROUGH, keys, keys]))
    clock = "coalesce(trade_time_utc,trade_time)::date,trade_time_utc is null" if rough else "trade_time,trade_time_utc"
    pairs = []
    for row in db.q_raw(f"""with own as (select id,k in (select unnest(?::varchar[])) ours,
                    hash({clock},amount,currency,dir) h,
                    {{'id':id,'serial':serial,'counter':counter,'balance':balance,'at':coalesce(trade_time_utc,trade_time),
                      'dated':trade_time_utc is null and trade_time=trade_time::date}} written
                from ({_OWN}) where trade_time is not null and amount>0 and dir is not null
                    and k in (select unnest(?::varchar[])))
            select list(written order by id) filter (where ours) mine,
                list(written order by id) filter (where not ours) theirs
            from own group by h having bool_or(ours) and bool_or(not ours) order by min(id) filter (where ours)""",
                        [sorted(sides[account]), case_id, keys]):
        for leg in (*row["mine"], *row["theirs"]):
            leg["counter"] = leg["counter"] if counterparty.given(leg["counter"]) else ""
        alike = [(one["id"], leg["id"]) for one, leg in product(row["mine"], row["theirs"])
                 if _one_time((one["at"], one["dated"]), (leg["at"], leg["dated"])) and _blank_or_same(one["counter"], leg["counter"])
                 and (one["balance"] == leg["balance"] or (one["balance"] is None) != (leg["balance"] is None))
                 and (numbers or _blank_or_same(one["serial"], leg["serial"]))]
        if alike:
            pairs.append([[str(flow_id) for flow_id in sorted(set(side))] for side in zip(*alike)])
    return {"pairs": pairs[offset:offset + limit], "total": len(pairs)}


def node_marks(case_id, accounts):
    """What the identities say of these canvas nodes, ``{account: {"basis", "accounts", "legs"}}``.

    ``basis``: sentences for the node's details, why another number is read
    on it and what may be counted twice. ``accounts``: the nodes whose
    records coincide with this one's leg for leg while no rule joins the two
    (each record still counts where it is written), with the number of such
    records. ``legs``: the legs its ledger states more than once that are
    not shown to be one posting. The last two are what the canvas marks on
    the node as possibly counted twice.
    """
    from . import db
    found = {}
    if not accounts:
        return found

    def of(account):
        return found.setdefault(account, {"basis": [], "accounts": [], "legs": 0})

    scope = [case_id, sorted(accounts)]
    for row in db.q_raw("""select ledger,member from standing_ledger_identities
            where case_id=? and member<>ledger and ledger in (select unnest(?::varchar[])) order by ledger,member""", scope):
        of(row["ledger"])["basis"].append(f"号码 {row['member']} 的流水与本账号逐笔相同，是同一本账，按同一账户合并（规则）")
    for row in db.q_raw("""select one,other,sum(shared) records from (
                select coalesce(l.ledger,p.left_key) one,coalesce(r.ledger,p.right_key) other,p.shared
                from standing_ledger_identity_pairs p
                left join standing_ledger_identities l on l.case_id=p.case_id and l.member=p.left_key
                left join standing_ledger_identities r on r.case_id=p.case_id and r.member=p.right_key
                where p.case_id=? and p.verdict not in ('same','counted_once'))
            where one<>other and (one in (select unnest(?::varchar[])) or other in (select unnest(?::varchar[])))
            group by one,other order by one,other""", [*scope, scope[1]]):
        for account, other in ((row["one"], row["other"]), (row["other"], row["one"])):
            if account in accounts:
                of(account)["accounts"].append({"account": other, "records": int(row["records"])})
                of(account)["basis"].append(f"与号码 {other} 有 {int(row['records'])} 笔逐笔相同，未能确认是同一账户，可能重复")
    for row in db.q_raw("""select left_key one,right_key other,shared records from standing_ledger_identity_pairs
            where case_id=? and verdict='counted_once' and (left_key in (select unnest(?::varchar[]))
              or right_key in (select unnest(?::varchar[]))) order by left_key,right_key""", [*scope, scope[1]]):
        for account, other in ((row["one"], row["other"]), (row["other"], row["one"])):
            if account in accounts:
                of(account)["basis"].append(f"与号码 {other} 有 {int(row['records'])} 笔是同一批流水，在表里写了两遍，各按一笔计（规则）")
    for row in db.q_raw(f"""select ledger,count(distinct coalesce(beside,leg)) legs from standing_ledger_leg_folds l
            where case_id=? and (held is not null or beside is not null) and not {_ANSWERED} and ledger in (select unnest(?::varchar[])) group by ledger""", scope):
        of(row["ledger"])["legs"] = int(row["legs"])
        of(row["ledger"])["basis"].append(f"有 {int(row['legs'])} 笔在流水中重复写出，未能确认是一笔还是多笔，可能重复")
    return found


def read_now(case_id, *, tell=True):
    """Read the case in the writer's own thread once its write has committed, so that what the
    writer does and reports next counts under the identities.

    The worker reads every written case; a writer that reports to the user
    (an import, a withdrawal, a restored package) does not leave that to the
    order in which threads reach the database. Whichever comes second finds
    the case read. Inside a transaction nothing is read: it would join the
    write. A failure is recorded and leaves each record counted as written,
    for the next write or start to try again. ``tell`` False: the writer itself
    tells the 2+1 once the rest of its work has ended.
    """
    from . import db
    if not enabled() or getattr(db._transaction_state, "depth", 0):
        return
    try:
        if _read(case_id) and tell:
            _feed(case_id)
    except Exception as error:  # noqa: BLE001 - the write stands
        _failed(case_id, error)


def _outside_transaction():
    from . import db
    if getattr(db._transaction_state, "depth", 0):
        # The worker waits for this transaction to end: waiting for the worker in it waits for ever.
        raise RuntimeError("The ledger identity worker cannot be awaited within a transaction")


def wait_idle(timeout=None):
    """Wait for the worker to have read what waits; True when none is left running."""
    _outside_transaction()
    worker = _worker
    if worker is not None:
        worker.join(timeout)
    return _worker is None


def stop(timeout=None):
    """Before the database closes: drop the cases that wait, end the one being read at its next step
    (it stays unread) and wait for the worker; True when none is left running."""
    from . import db
    _outside_transaction()
    with _guard:
        _pending.clear()
        _tried.clear()
        _allowed.clear()
        if _worker is not None:
            _cancel.set()
    # A statement of a large case can run for minutes: while the worker holds the writers' lock the
    # statement on the shared connection is its own, and is ended (it rolls back, the case stays unread).
    deadline = None if timeout is None else monotonic() + timeout
    while (worker := _worker) is not None:
        db.interrupt(worker.ident)
        left = 0.1 if deadline is None else min(0.1, deadline - monotonic())
        if left <= 0:
            break
        worker.join(left)
    return _worker is None
