"""Rows of one own ledger repeated at one moment, proved by the balance to be one posting (I7).

Reading ``same-ledger-repeat-v1`` (coordinator ruling of 2026-12-10, "I7
提前"). Within one member of an upload (one file; a ZIP or directory member is
a file), one own account and currency, the rows of one booking moment are a
*time group*. Rows of a group that are equal in every mapped fact (time,
amount, direction and both endpoints, currency, names, banks, summary,
channel, balance, transaction number, own account and name) and whose issued
numbers agree are one *cluster*; ruling D3 may already have made some of them
one posting, so a cluster counts postings, not rows. A cluster of k >= 2
postings is a repeat of one posting when the balance proves it:

* the entry balance is the balance every row of the previous time group
  states (they must agree; the group must exist in the same unbroken stream);
* the exit balance is the balance of the group's last row in booking order;
* entry + every posting's movement != exit, while entry + the movements with
  k - 1 postings of the cluster left out == exit;
* that is the only way of leaving rows out that closes (another row of other
  content whose movement would close the group as well makes it ambiguous);
* the group's balances are consistent: every row states the exit balance
  (a bank printing the moment's closing balance on each row), or, with the
  repeats left out, each row states the running balance.

Anything not provable is left as it was: a missing balance, a group or a
previous group whose balances disagree, the first group of a stream, a stream
whose clock is not monotone or states only dates, a breakpoint (a data row
that did not become a transaction) between the groups, rows of no own ledger.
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

VERSION = 1
POLICY = f"same-ledger-repeat-v{VERSION}"
# The name a committed source records the reading under (importer.SOURCE_READINGS),
# only when the reading left out at least one row of it.
RECEIPT_KEY = "same_ledger_repeat"
REPREVIEW = "same_ledger_repeat_repreview"
REPREVIEW_MESSAGE = ("同账本同刻重复行的读法已更新：同一本方账本同一时刻内容相同、余额净变动只够一行的重复行现在按一行计。"
                     "旧预览中的行现在处置不同。请按同一原件重新预览后确认。")
LABEL = "同账本同刻重复行读法"
# Plan entry: {position of a row left out: [position of the kept row, proof]}.
PLAN_KEY = "_same_ledger_repeats"
# The record detail of a row left out: its proof, as compact JSON.
DETAIL_FIELD = "same_ledger_repeat"
REASON = "same_ledger_repeat"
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


def decimal(value):
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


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


def _groups(rows):
    """Consecutive rows of one moment, in booking order, or None when the stream proves no order."""
    if len(rows) < 2 or any(row.date_only for row in rows):
        return None
    moments = [row.moment for row in rows]
    if len({basis for basis, _ in moments}) != 1:
        return None
    rising = all(left[1] <= right[1] for left, right in zip(moments, moments[1:]))
    falling = all(left[1] >= right[1] for left, right in zip(moments, moments[1:]))
    if rising == falling:
        # One moment only (nothing before it), or a clock both ways.
        return None
    ordered = rows if rising else rows[::-1]
    groups = []
    for row in ordered:
        if groups and groups[-1][0].moment == row.moment:
            groups[-1].append(row)
        else:
            groups.append([row])
    return groups


def _prove(previous, group):
    """{left-out position: (kept position, proof)} for one time group, empty when nothing is proved."""
    if any(row.balance is None for row in (*previous, *group)):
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
        kept, *others = sorted(found, key=lambda rows: min(row.position for row in rows))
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
    proof = {"policy": POLICY, "entry_balance": format(entry, "f"), "exit_balance": format(exit_, "f")}
    return {position: (anchor, {**proof, "kept_row": by_position[anchor].source_row})
            for position, anchor in left_out.items()}


def repeats(stream):
    """{left-out position: (kept position, proof)} over one own-ledger stream.

    ``stream`` is the member's rows of one own account and currency in
    physical order, ``Row`` or ``BREAK`` where a data row did not become a
    transaction (the stream is cut there).
    """
    found, segment = {}, []
    for item in [*stream, BREAK]:
        if item is not BREAK:
            segment.append(item)
            continue
        groups = _groups(segment)
        segment = []
        if not groups:
            continue
        for previous, group in zip(groups, groups[1:]):
            found.update(_prove(previous, group))
    return found


def detail(proof):
    """The record detail of a row left out (``DETAIL_FIELD``)."""
    return json.dumps(proof, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def note(proof):
    return (f"本行与同一本方账本同一时刻的第{proof['kept_row']}行内容相同；进组余额 {proof['entry_balance']}、"
            f"出组余额 {proof['exit_balance']}，余额净变动只够一行，按同账本同刻重复记为第{proof['kept_row']}行的重复（{POLICY}）。")
