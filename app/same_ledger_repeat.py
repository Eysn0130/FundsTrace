"""Rows of one own ledger repeated at one moment, proved by the balance to be one posting (I7).

Reading ``same-ledger-repeat-v3`` (coordinator ruling of 2026-12-10, "I7
提前"). Within one member of an upload (one file; a ZIP or directory member is
a file), one own account and currency, the rows of one booking moment are a
*time group*. Rows of a group that are equal in every mapped fact (time,
amount, direction and both endpoints, currency, names, banks, summary,
channel, balance, transaction number, own account and name) and in every original
cell (including notes and unnamed cells) are one *cluster*; ruling D3 may already have made some of them
one posting, so a cluster counts postings, not rows. A cluster of k >= 2
postings is a repeat of one posting when the balance proves it:

* the entry balance is the balance every row of the previous time group
  states (they must agree; the group must exist in the same unbroken stream);
* the next time group, in the same unbroken stream, reads on from the exit
  balance (so no row of the group's moment lies beyond a breakpoint);
* the exit balance is the balance of the group's last row in booking order;
* entry + every posting's movement != exit, while entry + the movements with
  k - 1 postings of the cluster left out == exit;
* that is the only way of leaving rows out that closes (another row of other
  content whose movement would close the group as well makes it ambiguous);
* the group's balances are consistent: every row states the exit balance
  (a bank printing the moment's closing balance on each row), or, with the
  repeats left out, each row states the running balance.

Anything not provable is left as it was: a missing balance, a group or a
previous group whose balances disagree, the first or last group of an
unbroken stream, a stream whose clock is not monotone or states only dates
(00:00:00 without an offset reads as a date, as in ``balance_chain``), more
than ``MAX_CHOICES`` ways of leaving rows out, a breakpoint between the groups
(a data row that did not become a transaction, a row of another own ledger
of the member, a reversal-class or liability-book row), a member whose
balance heading is not in ``balance_chain``'s ordinary vocabulary, rows of no
own ledger, and two repeats each already holding its own registered flow
(otherwise the one holding a registered flow is kept).
The rows left out are written as duplicates of the kept row's flow (they never
enter ``effective_flows``); their records keep their original row and state
the proof (``DETAIL_FIELD``).

This module is pure: ``import_posting_overlap.held_rows`` builds the streams
and applies what ``repeats`` proves.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import datetime as dt
from decimal import Decimal, InvalidOperation
from itertools import product
import json

VERSION = 3
POLICY = f"same-ledger-repeat-v{VERSION}"
# The name a committed source records the reading under (importer.SOURCE_READINGS),
# only when the reading left out at least one row of it.
RECEIPT_KEY = "same_ledger_repeat"
REPREVIEW = "same_ledger_repeat_repreview"
REPREVIEW_MESSAGE = ("同账本同刻重复行的读法已更新：同一本方账本同一时刻的行须逐格相同，并有余额证据才能按重复打印计。"
                     "旧预览中的行现在处置不同。请按同一原件重新预览后确认。")
LABEL = "同账本同刻重复行读法"
# Plan entry: {position of a row left out: [position of the kept row, proof]}.
PLAN_KEY = "_same_ledger_repeats"
DEFERRED = "_same_ledger_balance_deferred"
EDGE_CHANGED = "_same_ledger_edge_changed"
# Session entry: the ``[left-out position, kept position]`` pairs a preview
# showed; a confirmation that reads others is refused (``REPREVIEW``).
SESSION_KEY = "_same_ledger_repeat_rows"


def shown(plan):
    """The ``[left-out position, kept position]`` pairs of a bound plan, as a session records them."""
    return [[int(pos), int(anchor)] for pos, (anchor, _proof) in sorted(
        (plan.get(PLAN_KEY) or {}).items(), key=lambda item: int(item[0]))]
# The record detail of a row left out: its proof, as compact JSON.
DETAIL_FIELD = "same_ledger_repeat"
# The most ways of leaving rows out a group is searched for (product of the
# cluster sizes plus one): beyond it nothing is provable.
MAX_CHOICES = 4096


@dataclass(frozen=True, slots=True)
class Row:
    """One accepted row of one own ledger stream, in physical order."""
    position: int
    source_row: int
    moment: tuple
    date_only: bool
    movement: Decimal
    balance: Decimal | None
    content: tuple
    posting: tuple
    # Whether the row belongs to a fact-equal cluster of this upload: only
    # groups holding one are kept while the stream is read.
    candidate: bool = True
    # End of the source clock's interval. A point is sufficient for exact instants.
    latest: dt.datetime | None = None


BREAK = None


def moment(row):
    """``(clock basis, instant)`` of a row and whether it states only a date, or None when unreadable."""
    utc = row.get("trade_time_utc")
    value = utc if utc is not None else row.get("trade_time")
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value.replace(" ", "T", 1) if " " in value else value)
        except ValueError:
            return None
    elif value is not None and not isinstance(value, dt.datetime) and hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if not isinstance(value, dt.datetime):
        return None
    return ("utc" if utc is not None else "wall", value.replace(tzinfo=None)), utc is None and value.time() == dt.time.min


def latest(stamp, details, *, compact=True):
    """Last instant the original can mean, on the same clock as moment().

    A stored zero second can be either :00 or an entire minute. Missing or
    truncated evidence does not establish that the source wrote seconds.
    """
    if stamp.microsecond:
        return stamp
    if not stamp.second:
        from . import time_precision
        locator = {"time_evidence": details.get("source_time_evidence"),
                   "time_evidence_limited": details.get("source_time_evidence_limited")}
        if not time_precision.writes_seconds(locator, stamp=stamp if compact else None):
            return stamp.replace(second=59, microsecond=999_999)
    return stamp.replace(microsecond=999_999)


def decimal(value):
    if value is None or value == "":
        return None
    try:
        found = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    # NaN or an infinity states no balance or amount (and a signalling NaN
    # would raise on comparison): not provable.
    return found if found.is_finite() else None


def movement(row):
    """The signed movement of a row on its own ledger, or None when the own account is not exactly one endpoint."""
    own = row.get("self_account") or ""
    amount = decimal(row.get("amount"))
    if not own or amount is None:
        return None
    payer, payee = (row.get("payer_account") or ""), (row.get("payee_account") or "")
    if (own == payee) == (own == payer):
        return None
    return amount if own == payee else -amount


def _connects(exit_, group):
    """Whether the next time group reads on from ``exit_``: each row the group's closing balance, or each the running one.

    A group whose rows all print one content may also read on as one posting
    (each row ``exit_`` plus one movement): prints of one posting at
    consecutive moments each prove their own group.
    """
    if not group or any(row.balance is None for row in group):
        return False
    movements = {}
    for row in group:
        movements.setdefault(row.posting, row.movement)
    if all(row.balance == exit_ + sum(movements.values()) for row in group):
        return True
    if len({row.content for row in group}) == 1:
        # The whole group prints one content (a repeat of its own, proved or
        # not when its turn comes): read on as one posting, so a repeat at the
        # next moment does not hide this one; the group's own proof still
        # decides whether it is one.
        single = exit_ + group[0].movement
        if all(row.balance == single for row in group):
            return True
    running, after = exit_, {}
    for row in group:
        if row.posting not in after:
            running += row.movement
            after[row.posting] = running
        if row.balance != after[row.posting]:
            return False
    return True


def _prove(previous, group, following):
    """{left-out position: (kept position, proof)} for one time group, empty when nothing is proved.

    ``previous`` and ``following`` are the time groups before and after it in
    booking order, in the same unbroken stream: the entry balance comes from
    the one, and the other must read on from the exit balance (the group is
    then whole: no row of its moment lies beyond a breakpoint).
    """
    if not previous or not following or any(row.balance is None for row in (*previous, *group)):
        return {}
    # An imprecise row can sit on either side of a more precise one. A
    # balance proof requires three separate, strictly ordered time groups.
    if any(len({row.latest for row in rows}) != 1 for rows in (previous, group, following)):
        return {}
    for earlier, later in ((previous, group), (group, following)):
        if (earlier[0].latest or earlier[0].moment[1]) >= later[0].moment[1]:
            return {}
    entry = previous[0].balance
    if any(row.balance != entry for row in previous):
        return {}
    exit_ = group[-1].balance
    postings = {}
    for row in group:
        postings.setdefault(row.posting, []).append(row)
    clusters = defaultdict(list)
    for rows in postings.values():
        if len({row.content for row in rows}) != 1:
            return {}
        clusters[rows[0].content].append(rows)
    if not any(len(found) > 1 for found in clusters.values()):
        return {}
    kinds = list(clusters.values())
    full = sum(found[0][0].movement * len(found) for found in kinds)
    excess = entry + full - exit_
    if not excess:
        return {}
    sizes = [len(found) for found in kinds]
    total = 1
    for size in sizes:
        total *= size + 1
        if total > MAX_CHOICES:
            return {}
    solutions = [choice for choice in product(*(range(size + 1) for size in sizes))
                 if any(choice) and sum(found[0][0].movement * count for found, count in zip(kinds, choice)) == excess]
    if len(solutions) != 1:
        return {}
    [choice] = solutions
    if any(count not in (0, size - 1) for count, size in zip(choice, sizes)):
        return {}
    left_out = {}
    for found, count in zip(kinds, choice):
        if not count:
            continue
        # The kept posting is the one a registered flow already holds, if any
        # (its flow is never dropped); two such flows are two registered
        # postings, which the balance of one upload does not merge.
        linked = [rows for rows in found if rows[0].posting[0] == "flow"]
        if len({rows[0].posting for rows in linked}) > 1:
            return {}
        kept, *others = sorted(found, key=lambda rows: (rows[0].posting[0] != "flow", min(row.position for row in rows)))
        anchor = min(row.position for row in kept)
        for rows in others:
            for row in rows:
                left_out[row.position] = anchor
    # The group's balances: each row the closing balance, or with the repeats
    # left out each row the running balance (a repeat states its kept row's).
    by_position = {row.position: row for row in group}
    if not all(row.balance == exit_ for row in group):
        running, after = entry, {}
        for row in group:
            if row.position in left_out:
                continue
            if row.posting not in after:
                running += row.movement
                after[row.posting] = running
            if row.balance != after[row.posting]:
                return {}
        if any(by_position[position].balance != after[by_position[anchor].posting]
               for position, anchor in left_out.items()):
            return {}
    if not _connects(exit_, following):
        return {}
    proof = {"policy": POLICY, "entry_balance": format(entry, "f"), "exit_balance": format(exit_, "f")}
    return {position: (anchor, {**proof, "kept_row": by_position[anchor].source_row})
            for position, anchor in left_out.items()}


@dataclass(slots=True)
class _TimeGroup:
    rows: list[Row]
    minute_precision: set[bool]
    second_precision: set[bool]

    def overlaps(self):
        return len(self.minute_precision) > 1 or len(self.second_precision) > 1


class Stream:
    """One own ledger's rows, fed in physical order (``Row`` or ``BREAK``); ``finish`` gives what is proved.

    Bounded: it keeps the current group of one moment, the group before it,
    and for each group holding a candidate that group and its two
    neighbours, never the whole ledger. A segment (between breakpoints) is
    decided when it ends: its booking order is the direction its clock runs
    (rising or falling, not both, not neither), and a candidate group's
    previous group in that order gives the entry balance.
    """

    def __init__(self):
        self.found = {}
        self._reset()

    def _reset(self):
        self.valid, self.rising, self.falling, self.basis = True, True, True, None
        self.group, self.before, self.windows, self.awaiting = [], None, [], None
        self.minute, self.second = None, None

    def feed(self, row):
        if row is BREAK:
            self._end()
            return
        if row.date_only or self.basis not in (None, row.moment[0]):
            # Only dates, or two clock bases: no booking order to prove.
            self.valid, self.windows, self.awaiting = False, [], None
        self.basis = row.moment[0]
        if self.group and self.group[0].moment == row.moment:
            self.group.append(row)
            return
        if self.group:
            earlier, now = self.group[0].moment[1], row.moment[1]
            self.rising = self.rising and earlier <= now
            self.falling = self.falling and earlier >= now
            if not (self.rising or self.falling):
                self.valid, self.windows, self.awaiting = False, [], None
            self._close()
        self.group = [row]

    def _close(self):
        # On a monotone stream all rows of a minute (or second) are
        # contiguous. Share its precision flags so a wider interval seen
        # later in descending order also reaches already saved windows.
        stamp = self.group[0].moment[1]
        minute, second = stamp.replace(second=0, microsecond=0), stamp.replace(microsecond=0)
        if minute != self.minute:
            self.minute, self.minute_precision = minute, set()
        if second != self.second:
            self.second, self.second_precision = second, set()
        for row in self.group:
            end = row.latest or stamp
            self.minute_precision.add(end.second != stamp.second)
            self.second_precision.add(end != stamp)
        group = _TimeGroup(self.group, self.minute_precision, self.second_precision)
        if self.awaiting is not None:
            self.awaiting[2], self.awaiting = group, None
        if self.valid and any(row.candidate for row in self.group):
            self.awaiting = [self.before, group, None]
            self.windows.append(self.awaiting)
        self.before = group

    def _end(self):
        if self.group:
            self._close()
        if self.valid and self.rising != self.falling:
            for window in self.windows:
                if any(part and part.overlaps() for part in window):
                    continue
                before, group, after = (part.rows if part else None for part in window)
                previous, following = (before, after) if self.rising else (after, before)
                self.found.update(_prove(
                    previous, group if self.rising else group[::-1],
                    (following if self.rising else following[::-1]) if following else None))
        self._reset()

    def finish(self):
        self._end()
        return self.found


def repeats(stream):
    """{left-out position: (kept position, proof)} over one own-ledger stream (``Stream``).

    ``stream`` is the member's rows of one own account and currency in
    physical order, ``Row`` or ``BREAK`` where a data row did not become a
    transaction (the stream is cut there).
    """
    reader = Stream()
    for item in stream:
        reader.feed(item)
    return reader.finish()


def detail(proof):
    """The record detail of a row left out (``DETAIL_FIELD``)."""
    return json.dumps(proof, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def note(proof):
    return (f"本行与同一本方账本同一时刻的第{proof['kept_row']}行内容相同；进组余额 {proof['entry_balance']}、"
            f"出组余额 {proof['exit_balance']}，余额净变动只够一行，按同账本同刻重复记为第{proof['kept_row']}行的重复（{POLICY}）。")
