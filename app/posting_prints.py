"""Rows that print one posting again, told by the original cells and the running balance.

Reading ``posting-identity-v14`` (rulings of 2026-12-24). A table can state one posting more than once:

* a row listed a second time anywhere in the file: next to it, thousands of rows further down, at no fixed
  distance (``relisted``), or every row of one account as often as any other (``listed_whole``);
* a whole stretch of rows listed again, cell for cell, at one distance (``blocks``);
* the rows of one account listed once for each of its cards, or under several holder names (``listings``);
* an earlier import of the same rows that left a column unread, or another export of the ledger that leaves
  a cell blank (``same_cells`` and ``agree``).

A row that is the same to the second, in amount, ends, numbers and the balance after it is that posting again,
whatever text it carries: a second posting of the amount leaves another balance. Only three things make two such rows two postings, and the ledger
tells them: the account moved back by the same amount within the second; the bank prints the closing balance of
the second beside each of its rows; the balance does not follow the account at all.

A blank is no record: only two cells that are both written and differ tell two rows apart. Rows alike are
matched one to one, so a posting listed twice in each of two copies stays two. Of the rows judged one
posting exactly one counts. What nothing proves stays counted, and is asked.

This module is pure: ``services.import_posting_overlap.held_rows`` reads the rows and applies what it finds.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import accumulate, combinations, product
from math import prod
from typing import NamedTuple
import hashlib
import re
import unicodedata

from .table_printed_party import clearer

# So many rows proved to be listed twice show that the table lists its rows again: a row of it whose neighbours
# are missing is one of them too. A stretch listed again shows this many different balances. Rows that write no balance have only their
# seconds, and accounts that a schedule pays show the same seconds month after month: they need more.
SHOWN, SECONDS_SHOWN = 5, 20
# A ledger that writes fewer different seconds is not told to be listed whole twice (``listed_whole``).
WHOLE = 10
# Distances looked at in one table, the most frequent first.
DISTANCES = 32
# One second of several rows in so many that prints its closing balance beside every one shows that the bank does.
CLOSING = 20
# Counts tried for the rows of one second. Beyond it only counts that treat every row alike are, and the balance
# before the second has to tell.
READINGS = 256


class Line(NamedTuple):
    """One transaction row, in the order of the original."""
    pos: int
    row: int            # physical row
    cells: object       # equal for rows the same in every original cell that tells postings apart; None where unread
    moment: object      # sortable; the written clock
    exact: bool         # the original writes the second
    balance: Decimal | None
    change: Decimal | None
    last: object = None     # the last instant the written clock can mean, the moment itself when None


def relisted(ledgers):
    """``{position: position}``: each row an original lists again, and the row it repeats.

    ``ledgers``: the lists of ``Line`` of one sheet, one for each own account and currency, each with all its rows.
    An account and a card may share one balance: a row that another own number moved back from at the same moment
    is not judged.
    """
    read = [_moments(lines) if len({line.cells for line in lines}) < len(lines) else [] for lines in ledgers]
    spans = sorted((start, end) for moments in read for start, end, rows in moments if any(len(listed) > 1 for listed in rows))
    starts, reach = [start for start, _ in spans], list(accumulate((end for _, end in spans), max))
    beside = defaultdict(set)
    for number, lines in enumerate(ledgers if spans and len(ledgers) > 1 else ()):
        for line in lines:
            if line.change and line.balance is not None:
                for start, end in spans[bisect_left(reach, line.moment):bisect_right(starts, line.last or line.moment)]:
                    falls = line.change < 0
                    beside[start, end, falls, "from", line.balance - line.change].add(number)
                    beside[start, end, falls, "to", line.balance].add(number)
    found, signs = defaultdict(dict), Counter()
    for number, moments in enumerate(read):
        own = {number}

        def shared(line, start, end, own=own):
            falls = line.change > 0
            return any(beside.get((start, end, falls, *end_of), own) - own for end_of in (
                ("from", line.balance), ("to", line.balance - line.change)))

        for repeats, told in _judged(moments, shared):
            found[told].update(repeats)
            signs[told] += 1
    proved = found["before"]
    # Without the balance right before it a second that prints its closing balance beside each of several equal
    # postings reads like one posting listed again: the rest of the table has to show that it prints no such.
    if len(proved) + signs["running"] >= SHOWN and signs["running"] >= signs["closing"] * CLOSING:
        proved |= found["alone"]
    return proved


def listed_whole(lines):
    """``{position: position}``: every further print of the rows of a ledger that its table lists whole more than once.

    ``lines``: all rows of one own account and currency in one sheet. Each is listed equally often, in cells all equal,
    with its amount and the balance after it. Taken once each the rows run from one opening balance to one other
    closing balance in a single chain: every balance is left as often as it is reached, but for those two. Then the
    account cannot have moved twice as listed, since it would have to open there twice. The order of the clocks is not
    asked, which may disagree with the balances. A ledger that ends where it opened may have gone round twice: nothing
    is told. Money that brought the account back may also stand in a row nobody could read, on another sheet or under
    a card: rows that write only the day can be sent, returned and sent again so. Hence ``WHOLE`` different seconds
    must be written, for in each of them the money would have had to come back.
    """
    listed = defaultdict(list)
    for line in lines:
        if line.cells is None or line.balance is None or line.change is None:
            return {}
        listed[line.cells].append(line)
    if len({line.moment for line in lines if line.exact}) < WHOLE or len({len(rows) for rows in listed.values()}) != 1 or len(listed) == len(lines):
        return {}
    more, beside = Counter(), defaultdict(set)
    for (line, *_) in listed.values():
        opened = line.balance - line.change
        more[opened] += 1
        more[line.balance] -= 1
        beside[opened].add(line.balance)
        beside[line.balance].add(opened)
    if sorted(times for times in more.values() if times) != [-1, 1]:
        return {}
    met, waiting = set(), [next(iter(beside))]
    while waiting:
        if (balance := waiting.pop()) not in met:
            met.add(balance)
            waiting.extend(beside[balance] - met)
    if len(met) != len(beside):
        return {}
    return {line.pos: rows[0].pos for rows in listed.values() for line in rows[1:]}


def _moments(lines):
    """``[(start, end, [[line]])]``: the rows of a ledger in the order of the clock, those the same in every cell
    together. Rows written to the minute or the day stand with all they may have come between."""
    if len({line.balance for line in lines if line.balance is not None}) < 2:
        return []
    moments = []
    for line in sorted(lines, key=lambda line: line.moment):
        last = line.last or line.moment
        if not moments or line.moment > moments[-1][1]:
            moments.append([line.moment, last, defaultdict(list)])
        moments[-1][1] = max(moments[-1][1], last)
        moments[-1][2][line.cells].append(line)
    return [(start, end, list(rows.values())) for start, end, rows in moments]


def _closing(rows):
    """The balances a second may close with, ``rows`` being ``[(line, times)]``: those it reaches more often than
    it leaves, each of them where it moves in a circle."""
    reached = Counter()
    for line, times in rows:
        reached[line.balance] += times
        reached[line.balance - line.change] -= times
    return {balance for balance, more in reached.items() if more > 0} or {line.balance for line, _ in rows}


def _moved(rows):
    return sum(line.change * times for line, times in rows)


def _judged(moments, shared):
    """``({position: position}, told)`` of each moment at which a ledger lists a row again.

    Each count of the rows, from once each to as often as they are listed, is one reading of the moment. The one
    whose opening balance was left nearest before it and whose closing balance is taken up nearest after it holds;
    a moment that more than one reading fits is not named. ``told``: "before" where the balance that the moment
    right before it left told, "alone" where rows between them are missing. A row written without its second needs
    the balance on both sides, and nothing beside it that moves its amount back. A moment whose rows move both ways
    needs the balances of the moments right beside it, on both sides.

    "closing" and "running" come with nothing repeated: several rows of one second print its closing balance, or
    each its own.
    """
    seconds, readings = [], {}
    for index, (start, end, groups) in enumerate(moments):
        rows = [listed for listed in groups if None not in (listed[0].balance, listed[0].change)]
        seconds.append([(listed[0], 1) for listed in rows])
        moving = [listed[0].balance for listed in rows if listed[0].change]
        at_once = len({listed[0].moment for listed in groups}) == 1
        if at_once and len(moving) > 1:
            yield {}, "running" if len(moving) == len(set(moving)) else "closing"
        again = [len(listed) > 1 and bool(listed[0].change) for listed in rows]
        if not any(again) or len(rows) < len(groups):
            continue
        exact = at_once and all(line.exact for listed in rows for line in listed)
        moves = {listed[0].change for listed in rows}
        if any(more and (shared(listed[0], start, end) or not exact and -listed[0].change in moves)
               for listed, more in zip(rows, again)):
            continue
        times = [range(1, len(listed) + 1) if more else (len(listed),) for listed, more in zip(rows, again)]
        every = prod(map(len, times)) <= READINGS
        readings[index] = rows, [[(listed[0], count) for listed, count in zip(rows, counts)] for counts in (
            product(*times) if every else (tuple(min(count[-1], max(count[0], most)) for count in times)
                                           for most in range(1, 1 + max(map(len, times)))))], every, exact
    left, before = {}, {}
    for index, rows in enumerate(seconds):
        for number, reading in enumerate(readings[index][1] if index in readings else ()):
            moved = _moved(reading)
            before[index, number] = {balance: left.get(balance - moved) for balance in _closing(reading)}
        left.update(dict.fromkeys(_closing(rows), index) if rows else ())
    taken, found, between = {}, {}, set()
    for index in range(len(seconds) - 1, -1, -1):
        tried = readings[index][1] if index in readings else [seconds[index]]
        if index in readings:
            found[index] = [max(((opened is not None) + (balance in taken),
                                 (opened if opened is not None else -1) - taken.get(balance, len(seconds)), opened is not None)
                                for balance, opened in before[index, number].items()) for number in range(len(tried))]
            between.update((index, number) for number in range(len(tried)) if any(
                opened == index - 1 and taken.get(balance) == index + 1 for balance, opened in before[index, number].items()))
        taken.update(dict.fromkeys((line.balance - line.change for line, _ in seconds[index]), index))
        for reading in tried if seconds[index] else ():
            moved = _moved(reading)
            taken.update(dict.fromkeys((balance - moved for balance in _closing(reading)), index))
    for index, (rows, tried, every, exact) in sorted(readings.items()):
        fits = found[index]
        best = [number for number, fit in enumerate(fits) if fit == max(fits)]
        links, _, opened = max(fits)
        right_before = any(at == index - 1 for number in best for at in before[index, number].values())
        forth = len({line.change > 0 for line, _ in tried[0] if line.change}) == 1
        if not forth and not between.issuperset((index, number) for number in best):
            # A payment, its return and the payment again: a moment missing beside them, or one that leaves its
            # balance blank, lets a balance further away fit by chance.
            continue
        if len(best) == 1 and (every or opened) and (exact or links == 2):
            chosen, told = best[0], "before" if right_before else "alone"
        elif exact and every and len(best) == len(tried) and not opened and forth:
            # Nothing states the balance before the second, and nothing in it moves the account back.
            chosen, told = 0, "alone"
        else:
            continue
        if forth and any(count > 1 and line.change for line, count in tried[chosen]):
            yield {}, "closing"
        yield {line.pos: listed[0].pos for listed, (_, count) in zip(rows, tried[chosen]) for line in listed[count:]}, told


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
        seconds = {line.moment for line in copied if line.exact}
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


def _masked(left, right):
    """Whether two names are one where a mask hides some of its characters."""
    return any("*" in mask and re.fullmatch(".*".join(map(re.escape, re.split(r"\*+", mask))), name)
               for mask, name in ((left, right), (right, left)))


def joined(rows):
    """What the rows told to be one posting write between them: what the first leaves blank, as the others that say it
    say it."""
    first, *others = rows
    said, empty = dict(first), (None, "", ())
    for field in ("number", "digits", "account", "name", "balance"):
        if said[field] in empty:
            values = {row[field] for row in others if row[field] not in empty}
            if len(values) == 1:
                [said[field]] = values
    if said.get("still") and (told := {row["balance"] for row in others if row["balance"] is not None and not row.get("still")}):
        said["balance"], said["still"] = told.pop() if len(told) == 1 else None, False
    said["texts"] = tuple(text or next(filter(None, (row["texts"][at] for row in others)), "") for at, text in enumerate(first["texts"]))
    return said


def _beside_a_company(one, other):
    """Both rows, a payment company or clearing account named by one of them left blank where the other names somebody
    else: a book may print the company a payment went through or the party it was for. Two companies stay two. That makes no
    two rows one payment: an equal, moving balance or the same transaction number has to (ruling of 2026-12-29)."""
    if one["name"] and other["name"] and one["name"] != other["name"] and (company := clearer(one["name"])) != clearer(other["name"]):
        blank = {"name": "", "account": ""}
        return ({**one, **blank}, other) if company else (one, {**other, **blank})
    return one, other


def balances(one, other):
    """The balances two rows write. One that differs from the other's is blank where it stands still (``still``: its file
    prints one balance after every payment of the account): it was never the balance after the payment."""
    left, right = one["balance"], other["balance"]
    if None in (left, right) or left == right:
        return left, right
    return None if one.get("still") else left, None if other.get("still") else right


def named_apart(one, other):
    """Whether two rows name two counterparties: by account, or by name where one of them writes no account."""
    return bool(one["account"] and other["account"] and one["account"] != other["account"]
                or not (one["account"] and other["account"]) and one["name"] and other["name"] and one["name"] != other["name"]
                and not _masked(one["name"], other["name"]))


def agree_all(row, rows):
    """``agree`` of a row and a posting that several rows state: with all of them, and with what they say together.

    One of them may prove the row that posting. None that writes otherwise may stand in the way: a cell the first
    of them leaves blank, a shorter summary or a masked name would else join two rows that differ. Where number and
    balance have joined rows that name two counterparties already, the one they name tells nothing any more.
    """
    if len(rows) == 1:
        return agree(row, rows[0])
    every = [joined(rows), *rows]
    if any(row["digits"] and one["digits"] and row["digits"] != one["digits"]
           or None not in (stated := balances(row, one)) and stated[0] != stated[1] for one in every):
        return None
    reasons = [agree(row, one) for one in every]
    for proof in ("posting", "number", "balance"):
        if proof in reasons:
            if proof != "posting" and any(named_apart(*_beside_a_company(row, one)) for one in every) and not any(
                    named_apart(one, other) for one, other in combinations(rows, 2)):
                return None
            return proof
    return None if None in reasons else "text" if "text" in reasons else "blank"


# In front of a summary kept as the digests of its parts: too long to keep, and still told from another one.
DIGESTED = "sha256:"


def digested(summary):
    """The digests of the parts of a summary, one that is digested already as it is."""
    if summary.startswith(DIGESTED) or not summary.strip():
        return summary
    parts = {part.strip() for part in summary.split("；")} - {""}
    if len(parts) > 8:    # Too many to keep one by one: the whole of them is one.
        parts = {"；".join(sorted(parts))}
    return DIGESTED + "；" + "；".join(sorted(hashlib.sha256(part.encode()).hexdigest()[:16] for part in parts))


def numberless(row):
    """``row`` as ``agree`` reads it, without its number."""
    return {**row, "number": (), "digits": ()}


def agree(one, other):
    """Whether nothing that both rows write differs: "posting" when they share a transaction number and the balance
    after the posting, "number" or "balance" when they share one of them, "blank" when only cells that one of them leaves blank tell them apart,
    "text" when a channel or a bank's name does as well, None when they differ. Both dicts hold ``number``, ``digits``
    (the number without the leading zeros a kind of file drops), ``balance``, ``account``, ``name`` and ``texts``.

    A text tells no postings apart, and beside a shared number or balance a name does not either: both are written
    in many ways. Beside both of them not even another account does (ruling of 2026-12-24, 07:50). Rows that share neither have to be one
    second's to be told by a "text", and numbers that only leading zeros tell apart prove nothing by themselves.
    Without a number or a balance two summaries that both rows write leave them unlike, and nothing proves them one:
    both count and are asked (ruling of 2026-12-25). It is not the summary that proves a second posting. One that adds
    the text of a further column (``；``) to the other's is not unlike it. The payment company one row names beside
    the party the other names is no other counterparty (2026-12-29).
    """
    def apart(left, right):
        return bool(left and right and left != right)

    written, (one, other) = (one, other), _beside_a_company(one, other)
    held = balances(one, other)
    if apart(one["digits"], other["digits"]) or None not in held and held[0] != held[1]:
        return None
    number = one["number"] and one["number"] == other["number"]
    balance = None not in held and one["moves"]
    if number and balance:
        return "posting"
    named = apart(one["name"], other["name"]) and not _masked(one["name"], other["name"])
    if apart(one["account"], other["account"]) or not (one["account"] and other["account"]) and named:
        return None
    # An account paid out ends at zero after any payment: that balance alone names none.
    if number or balance and held[0]:
        return "number" if number else "balance"
    if (one, other) != written:
        return None  # Second and amount alone: both count.
    # A number that only one row writes may be another posting's (B1): both count, and are asked.
    if one["number"] or other["number"] or named:
        return None
    summaries = one["texts"][0], other["texts"][0]
    if any(text.startswith(DIGESTED) for text in summaries):
        summaries = tuple(map(digested, summaries))
    said, heard = ({part.strip() for part in text.split("；")} - {""} for text in summaries)
    if not (said <= heard or heard <= said):
        return None
    return "text" if any(map(apart, one["texts"], other["texts"])) else "blank"
