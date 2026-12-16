"""Adversarial truth-based cells for trace scoring (P0-M, v21): the second hard criterion.

A cell traces account 甲 (A). The truth is 甲's own timeline on its own clock: an opening, the anchor
100.00 from 丙 (C), possibly a round trip of 500.00 with 乙 (B), and an outflow of 100.00 to 丙. The round
trip is shown in 甲's ledger, in 乙's ledger (with 乙's clock skew and a precision), in a clearing table
with no own column, as a row with no time, or nowhere. A score of 100 must state the certain share the
two-colour rule finds on the visible union of the truth timeline; the upper bound cannot exceed the surviving funds; a score of 95 must name the one record
of the anchor's amount the truth window holds. A cell whose round trip is shown nowhere while 甲's
balances still chain breaks W5; a skew past 120 seconds breaks W3t: such cells are counted apart.
"""
from __future__ import annotations

import csv
import io
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

H1 = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 币种 交易流水号 交易类型 摘要".split()
H3 = "交易时间 付款账号 收款账号 交易金额 币种 交易流水号".split()
DAY = datetime(2041, 3, 2)

DIMENSIONS = {
    "shape": ("chain", "opposite_anchor"),
    "balance": ("yes", "no"),
    "trip": ("none", "inside", "after_anchor", "before_anchor", "after_out", "far"),
    "seen": ("own", "other_sec", "other_min", "other_empty", "clearing", "nowhere"),
    "skew": (0, 60, -60, 120, -120),
}


@dataclass
class Event:
    own: str            # whose ledger books it; "" for the clearing table
    payer: str
    payee: str
    amount: Decimal
    instant: datetime   # truth on 甲's clock
    tag: str            # anchor / out / trip_in / trip_out / opening / out2
    where: str = "own"  # own / other / clearing / nowhere
    precision: str = "sec"
    skew: int = 0
    balance: Decimal | None = None


@dataclass
class Cell:
    number: int
    values: dict
    events: list = field(default_factory=list)
    outside: set = field(default_factory=set)

    def account(self, role):
        return f"SYN-{self.number:05d}-{role}"


def build(number, values):
    cell = Cell(number, dict(values))
    a, b, c, z = (cell.account(role) for role in "ABCZ")
    day = DAY + timedelta(days=(number % 200) * 2)
    at = lambda hour, minute, second=0: day.replace(hour=hour, minute=minute, second=second)  # noqa: E731
    hundred, trip = Decimal("100.00"), Decimal("500.00")
    if values["shape"] == "chain":
        cell.events += [Event(a, a, z, Decimal("1.00"), at(8, 0), "opening"),
                        Event(a, c, a, hundred, at(9, 0), "anchor"),
                        Event(a, a, c, hundred, at(11, 0), "out")]
        times = {"inside": (at(10, 0), at(10, 5)), "after_anchor": (at(9, 0, 20), at(9, 0, 25)),
                 "before_anchor": (at(8, 59, 10), at(8, 59, 15)), "after_out": (at(11, 0, 40), at(11, 0, 45)),
                 "far": (at(13, 0), at(13, 5))}
    else:
        # The anchor is booked only in 丙's ledger; 甲 pays 100.00 twice around it (T1).
        cell.events += [Event(c, c, a, hundred, at(10, 0), "anchor", where="other", skew=values["skew"]),
                        Event(a, a, c, hundred, at(9, 59, 35), "out"),
                        Event(a, a, z, hundred, at(10, 0, 35), "out2")]
        times = {"inside": (at(10, 0, 10), at(10, 0, 15)), "after_anchor": (at(10, 0, 5), at(10, 0, 8)),
                 "before_anchor": (at(9, 58, 0), at(9, 58, 5)), "after_out": (at(10, 1, 20), at(10, 1, 25)),
                 "far": (at(13, 0), at(13, 5))}
    if values["trip"] != "none":
        start, end = times[values["trip"]]
        seen = values["seen"]
        where = {"own": "own", "nowhere": "nowhere", "clearing": "clearing"}.get(seen, "other")
        precision = {"other_min": "min", "other_empty": "empty"}.get(seen, "sec")
        own = a if where == "own" else b if where == "other" else ""
        cell.events += [Event(own, b, a, trip, start, "trip_in", where, precision, values["skew"] if where != "own" else 0),
                        Event(own, a, b, trip, end, "trip_out", where, precision, values["skew"] if where != "own" else 0)]
    if values["shape"] == "opposite_anchor":
        # The anchor is truly at 10:00 on 甲's clock less 丙's skew.
        anchor = next(event for event in cell.events if event.tag == "anchor")
        anchor.instant = anchor.instant - timedelta(seconds=values["skew"])
    _balances(cell)
    if abs(values["skew"]) > 120:
        cell.outside.add("W3t")
    if values["trip"] != "none" and values["seen"] == "nowhere" and values["balance"] == "yes":
        cell.outside.add("W5")
    return cell


def _balances(cell):
    a = cell.account("A")
    balance = Decimal("1.00")
    for event in sorted(cell.events, key=lambda event: event.instant):
        if a in (event.payer, event.payee):
            balance += event.amount if event.payee == a else -event.amount
            event.balance = balance


def _stamp(event):
    shown = event.instant + timedelta(seconds=event.skew)
    if event.precision == "empty":
        return ""
    if event.precision == "min":
        return shown.strftime("%Y-%m-%d %H:%M")
    return shown.strftime("%Y-%m-%d %H:%M:%S")


def render(cells):
    """({filename: bytes}, {(filename, physical row): (cell, tag)})."""
    books = {"A-bal.csv": [], "A-nobal.csv": [], "B.csv": [], "C.csv": [], "clearing.csv": []}
    manifest = {}
    for cell in cells:
        a = cell.account("A")
        for event in sorted(cell.events, key=lambda event: event.instant):
            if event.where == "nowhere":
                continue
            if event.where == "clearing":
                books["clearing.csv"].append((cell, event, [_stamp(event), event.payer, event.payee, f"{event.amount:.2f}",
                                                            "CNY", f"SYN-{cell.number:05d}-{event.tag}"]))
                continue
            own = event.own
            name = ("A-bal.csv" if cell.values["balance"] == "yes" else "A-nobal.csv") if own == a else \
                "B.csv" if own == cell.account("B") else "C.csv"
            peer = event.payee if event.payer == own else event.payer
            sign = "借" if event.payer == own else "贷"
            balance = f"{event.balance:.2f}" if own == a and cell.values["balance"] == "yes" else ""
            books[name].append((cell, event, [_stamp(event), own, "", peer, "", sign, f"{event.amount:.2f}", balance,
                                              "CNY", f"SYN-{cell.number:05d}-{event.tag}", "转账", ""]))
    files = {}
    for name, entries in books.items():
        if not entries:
            continue
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(H3 if name == "clearing.csv" else H1)
        for physical, (cell, event, values) in enumerate(entries, 2):
            writer.writerow(values)
            manifest[(name, physical)] = (cell.number, event.tag)
        files[name] = buffer.getvalue().encode()
    return files, manifest


def visible(cell):
    """甲's truth timeline over the records some imported original shows, in truth order."""
    a = cell.account("A")
    return sorted((event for event in cell.events if event.where != "nowhere" and a in (event.payer, event.payee)),
                  key=lambda event: event.instant)


def certain(cell, red_tag, target_tag):
    """The two-colour lower bound: of the record ``target_tag``, how much must come from ``red_tag``."""
    a = cell.account("A")
    timeline = [event for event in sorted(cell.events, key=lambda event: event.instant)
                if a in (event.payer, event.payee) and event.where != "nowhere"]
    red, white, started = Decimal(0), Decimal("1.00"), False
    for event in timeline:
        if event.tag == "opening":
            white -= event.amount
            continue
        inflow = event.payee == a
        if event.tag == red_tag:
            started = True
            red += event.amount
            continue
        if not started:
            white += event.amount if inflow else -event.amount
            continue
        if event.tag == target_tag:
            return min(red, max(Decimal(0), event.amount - white))
        if inflow:
            white += event.amount
        else:
            spent = min(red, event.amount)
            red -= spent
            white -= event.amount - spent
    return None


def possible(cell, source_tag, target_tag):
    """Maximum visible contribution. Each later balance caps what can remain."""
    owner = cell.account("A")
    balance, remaining = Decimal("1.00"), None
    for row in visible(cell):
        if row.tag == target_tag:
            return None if remaining is None else min(row.amount, remaining)
        balance += row.amount if row.payee == owner else -row.amount
        if row.tag == source_tag:
            remaining = row.amount
        if remaining is not None:
            remaining = min(remaining, balance)
    return None


def unique(cell, anchor_tag, direction):
    """The tag of the one record of the anchor's amount in the truth window, or None."""
    a = cell.account("A")
    timeline = visible(cell)
    anchor = next(event for event in cell.events if event.tag == anchor_tag)
    if anchor not in timeline:
        timeline = sorted([*timeline, anchor], key=lambda event: event.instant)
    index = timeline.index(anchor)
    step = 1 if direction == "target" else -1
    found, position = [], index + step
    while 0 <= position < len(timeline):
        event = timeline[position]
        inflow = event.payee == a
        same_kind = inflow if direction == "target" else not inflow
        if same_kind:
            break
        if event.amount == anchor.amount:
            found.append(event.tag)
        position += step
    return found[0] if len(found) == 1 else None


def grid(seed, size):
    rng = random.Random(seed)
    from itertools import product
    chosen = [dict(zip(DIMENSIONS, values)) for values in product(*DIMENSIONS.values())]
    chosen = [values for values in chosen if not (values["trip"] == "none" and values["seen"] != "own")
              and not (values["shape"] == "chain" and values["trip"] == "none" and values["skew"])]
    rng.shuffle(chosen)
    return chosen[:size] if size else chosen
