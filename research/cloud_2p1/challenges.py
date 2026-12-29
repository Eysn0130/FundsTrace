"""Open synthetic controls generated independently of the proposed decision functions.

A generator first records which event caused each posting. For traces the
score key enumerates feasible assignments of a handful of cents. Neither
source of truth imports an adjudicator or provider.
"""
from dataclasses import replace
from random import Random

from . import books, oracle, windows
from .holdout import money


def issuer_deck(seed=607223):
    """A payer and two credits. Which credit belongs to the same issuer event?"""
    rng = Random(seed)
    tasks, labels = {}, {}
    for i in range(16):
        event, rival = rng.sample(range(100000, 999999), 2)
        left, right = rng.sample(range(10, 9999), 2)
        a, b = f"SYN-P-{left:04d}", f"SYN-Q-{right:04d}"
        cents = rng.randrange(1, 90000)
        amount = money(cents)
        currency = "CNY" if i % 3 else "USD"
        day = f"2026-08-{i+1:02d}"
        # Assign independent events before emitting references and rows.
        events = (rival, event) if i & 1 else (event, rival)
        payer = books.Posting(day+" 09:00:01", a, b, "借", money(100000-cents),
                              f"SYN-TX-{event}", f"SYN-REF-{event}", currency, amount)
        credits = tuple(books.Posting(f"{day} 09:00:0{n+2}", b, a, "贷",
                                      "" if i & 4 else money(cents*(n+1)),
                                      f"SYN-TX-{key}", f"SYN-REF-{key}", currency, amount)
                        for n, key in enumerate(events))
        chosen = events.index(event)
        for damaged in (False, True):
            observations = list(credits)
            if damaged:
                # Change one fact only. Missing/colliding issuer evidence,
                # an incompatible creditor or a contradictory currency.
                target, changes = [(1-chosen, {"ref": ""}), (1-chosen, {"serial": payer.serial}),
                                   (chosen, {"owner": "SYN-W-9000"}), (chosen, {"currency": ""})][i // 4]
                observations[target] = replace(observations[target], **changes)
            files = ((payer,), tuple(observations))
            if i & 2:
                files = files[::-1]
                position = (chosen, 2)
                exclude = ("book0.csv", 3-chosen)
            else:
                position = (0, 1+chosen)
                exclude = ("book1.csv", 3-chosen)
            handle = f"{rng.getrandbits(64):016x}"
            tasks[handle] = files
            labels[handle] = None if damaged else {
                "positions": position, "excluded": exclude, "totals": {currency: money(2*cents)}}
    return dict(sorted(tasks.items())), labels


def window_deck(seed=739031):
    """Three withdrawals with both certain and mixed funding, plus one missing row."""
    rng = Random(seed)
    tasks, labels = {}, {}
    for i in range(16):
        amounts = [rng.randint(1, 2) for _ in range(3)]
        opening = [0, 1, 2, 3][i % 4]
        source = max(1, sum(amounts) - opening + rng.randint(0, 2))
        peers = rng.sample(["SYN-J", "SYN-K", "SYN-L", "SYN-M"], 3)
        # String identifiers deliberately exceed the JS safe integer range.
        ids = tuple(str(9007199254750000 + 10*i + n) for n in range(4))
        clocks = [f"2026-09-{i+1:02d} 09:0{n}:01" for n in range(4)]
        currency = "USD" if i & 1 else "CNY"
        balance = opening + source
        rows = [windows.Line(ids[0], clocks[0], source, balance, "SYN-H", currency)]
        for n, amount in enumerate(amounts, 1):
            balance -= amount
            rows.append(windows.Line(ids[n], clocks[n], amount, balance, peers[n-1], currency))
        feasible = oracle.feasible(opening, source, amounts)
        shares = [(peers[n], min(p[n] for p in feasible), max(p[n] for p in feasible)) for n in range(3)]
        totals = [sum(p) for p in feasible]
        detail = {"shares": shares, "joint": [min(totals), max(totals)],
                  "draw": list(ids[1:]) if feasible == {tuple(amounts)} else []}
        for omit in (False, True):
            handle = f"{rng.getrandbits(64):016x}"
            items = rows[:2]+rows[3:] if omit else rows
            tasks[handle] = windows.Window(opening, tuple(items), ids, currency)
            labels[handle] = None if omit else detail
    return dict(sorted(tasks.items())), labels
