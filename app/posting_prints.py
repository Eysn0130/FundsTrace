"""Rows that print one posting again, told by the original cells and the running balance.

Reading ``posting-identity-v13`` (rulings of 2026-12-24). A table can state one posting more than once:

* a whole stretch of rows listed again, cell for cell, at one distance (``blocks``);
* the rows of one account listed once for each of its cards, or under several holder names (``listings``);
* an earlier import of the same rows that left a column unread, or another export of the ledger that leaves
  a cell blank (``same_cells``, ``unread_columns`` and ``agree``).

A blank is no record: only two cells that are both written and differ tell two rows apart. Rows alike are
matched one to one, so a posting listed twice in each of two copies stays two. Of the rows judged one
posting exactly one counts. What nothing proves stays counted, and is asked.

This module is pure: ``services.import_posting_overlap.held_rows`` reads the rows and applies what it finds.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from typing import NamedTuple
import re
import unicodedata

# A stretch listed again shows this many different balances. Rows that write no balance have only their
# seconds, and accounts that a schedule pays show the same seconds month after month: they need more.
SHOWN, SECONDS_SHOWN = 5, 20
# Distances looked at in one table, the most frequent first.
DISTANCES = 32


class Line(NamedTuple):
    """One transaction row of a sheet: its position, physical row and cells (None where unread)."""
    pos: int
    row: int
    cells: object
    second: object      # the written clock, None where it writes no seconds
    balance: Decimal | None
    change: Decimal | None


def blocks(lines):
    """``{position: position}``: each row of a stretch listed again, and the row it repeats.

    ``lines`` holds every transaction row of one sheet in order. A stretch is a run of neighbouring rows
    that each repeat, cell for cell, the row one fixed distance above, those being neighbours as well.
    A ledger may move in a circle and state the same balances twice within one day: without seconds the
    stretch also has to start from another balance than the row before it leaves.
    """
    found, last = Counter(), {}
    for line in lines:
        if line.cells is None:
            continue
        if (above := last.get(line.cells)) is not None:
            found[line.row - above] += 1
        last[line.cells] = line.row
    at = {line.row: index for index, line in enumerate(lines)}
    repeats = {}

    def settle(run, distance):
        copied = [lines[index] for index in run]
        balances = {line.balance for line in copied if line.balance is not None}
        seconds = {line.second for line in copied if line.second is not None}
        first, before = copied[0], lines[run[0] - 1]
        starts_anew = (None not in (first.balance, first.change, before.balance, before.change)
                       and before.balance + first.change != first.balance
                       and before.balance - before.change != first.balance)
        if len(balances) >= SHOWN and (len(seconds) >= SHOWN or starts_anew) or len(seconds) >= SECONDS_SHOWN:
            for line in copied:
                repeats.setdefault(line.pos, lines[at[line.row - distance]].pos)

    for distance, count in sorted(found.items(), key=lambda item: (-item[1], item[0]))[:DISTANCES]:
        if count < SHOWN:
            continue
        run = []
        for index, line in enumerate(lines):
            above = at.get(line.row - distance)
            alike = above is not None and line.cells is not None and lines[above].cells == line.cells
            if run and not (alike and at[lines[index - 1].row - distance] == above - 1):
                settle(run, distance)
                run = []
            if alike:
                run.append(index)
        if run:
            settle(run, distance)
    return {pos: _root(repeats, pos) for pos in repeats}


def _root(links, pos):
    while pos in links:
        pos = links[pos]
    return pos


def listings(rows, order=()):
    """``[(position, position)]``: rows of the second and later listings of one account, and the row each repeats.

    ``rows``: ``(position, listing)`` of rows equal in all but the own card and holder name that make the
    ``listing``. Every listing holds the whole account, so the first row of one is the first of the others.
    ``order`` names the listings to keep first.
    """
    lists = defaultdict(list)
    for pos, listing in rows:
        lists[listing].append(pos)
    ranked = sorted(lists, key=lambda listing: (order.index(listing) if listing in order else len(order), lists[listing][0]))
    pairs = []
    for turn in range(max(map(len, lists.values()), default=0) if len(lists) > 1 else 0):
        kept, *others = [lists[listing][turn] for listing in ranked if len(lists[listing]) > turn]
        pairs += [(pos, kept) for pos in others]
    return pairs


_NUMBER = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
_CLOCK = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?:[T ]+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.0+)?)?")


def written(cell):
    """One cell without what the kind of file adds: outer blanks, thousands separators, final zeros, the
    separators and padding of a date. Digits that a number would change (leading zeros) stay."""
    if cell is None or isinstance(cell, bool):
        return "" if cell is None else str(cell)
    text = unicodedata.normalize("NFKC", cell if isinstance(cell, str) else
                                 format(Decimal(str(cell)), "f") if isinstance(cell, (int, float, Decimal)) else str(cell))
    text = text.strip().strip("\ufeff\u200b").strip()
    if (clock := _CLOCK.fullmatch(text)):
        year, month, day, *time = clock.groups()
        stamp = f"{year}-{int(month):02d}-{int(day):02d}"
        return stamp if time[0] is None or not any(int(part or 0) for part in time) else (
            f"{stamp} {int(time[0]):02d}:{time[1]}:{time[2] or '00'}")
    if _NUMBER.fullmatch(text) and not re.match(r"[+-]?0\d", text):
        whole, _, part = text.replace(",", "").partition(".")
        part = part.rstrip("0")
        return whole + ("." + part if part else "")
    return text


def cells(headings, literals):
    """What a row writes, whatever the order of its columns: its written cells under their headings."""
    return tuple(sorted((written(heading), written(literal)) for heading, literal in zip(headings, literals)
                        if written(literal)))


def same_cells(rows, prior):
    """``{position: flow}``: rows whose original cells an earlier import holds, matched one to one.

    ``rows``: ``(position, cells)`` of one file in row order. ``prior``: ``{source: [(cells, flow)]}`` in row
    order. The first row of some cells is the first of the source that holds most of them; a row beyond
    those the source holds is not matched.
    """
    held = {}
    for entries in prior.values():
        mine = defaultdict(list)
        for key, flow in entries:
            mine[key].append(flow)
        for key, flows in mine.items():
            if len(flows) > len(held.get(key, ())):
                held[key] = flows
    turn, found = Counter(), {}
    for pos, key in rows:
        if turn[key] < len(held.get(key, ())):
            found[pos] = held[key][turn[key]]
        turn[key] += 1
    return found


def paired(edges):
    """``{row: peer}``: as many rows as possible, each with a peer of its own.

    ``edges``: ``{row: [peer]}``, the surest peer first. One posting stands for one posting, so what two
    files state together is what the fuller of them states and what only the other one holds.
    """
    taken = {}

    def place(row, tried):
        for peer in edges[row]:
            if peer not in tried:
                tried.add(peer)
                if peer not in taken or place(taken[peer], tried):
                    taken[peer] = row
                    return True
        return False

    for row in edges:
        place(row, set())
    return {row: peer for peer, row in taken.items()}


def agree(one, other):
    """Whether nothing that both rows write differs: "number" or "balance" when they share a transaction number
    or the balance after the posting, "blank" when only cells that one of them leaves blank tell them apart,
    None when they differ. Both dicts hold ``number``, ``balance``, ``account``, ``name`` and ``texts``.

    Names and texts are written in many ways: beside a shared number or balance they tell nothing.
    """
    def apart(left, right):
        return bool(left and right and left != right)

    if apart(one["number"], other["number"]) or apart(one["account"], other["account"]):
        return None
    balances = one["balance"], other["balance"]
    if None not in balances and balances[0] != balances[1]:
        return None
    named = apart(one["name"], other["name"])
    if not (one["account"] and other["account"]) and named:
        return None
    if one["number"] and other["number"]:
        return "number"
    if None not in balances and one["moves"]:
        return "balance"
    # A number that only one row writes may be another posting's (B1): both count, and are asked.
    return None if one["number"] or other["number"] or named or any(map(apart, one["texts"], other["texts"])) else "blank"
