"""Deterministic post-freeze challenges. Generate labels outside the solver."""
from datetime import datetime, timedelta
from random import Random

from .examples import HEADER, Statement


def money(n):
    return f"{n//100}.{n%100:02d}"


def decks(seed=739019):
    """Predeclare twelve independent ledgers pairs, each with one hidden twin.

    Each movement is chosen before materializing the balance. A twin changes
    exactly one marker outside the first three physical rows. Use a random
    permutation and opaque handles until the batch finishes.
    """
    rng = Random(seed)
    tasks, labels = {}, {}
    for variant in range(12):
        streams = []
        for side in range(2):
            acc = f"0000{rng.randrange(100, 999)}"
            if side and variant % 3 == 0:
                acc = streams[0][0][4]
            currency = "USD" if side else "CNY"
            stamp = datetime(2026, 7, variant+1, 9, side)
            balance = rng.randrange(1000000, 9999999)
            rows = []
            for n in range(5):
                step = rng.randrange(n*1000+1, n*1000+999) * (-1 if (n+side) % 2 else 1)
                rows.append((str(stamp+timedelta(minutes=n*3)), money(abs(step)), "借" if step < 0 else "贷",
                             money(balance+step), acc, currency, money(balance)))
                balance += step
            if variant & (side+1):
                rows.reverse()
            streams.append(rows)
        rows = tuple(item for pair in zip(*streams, strict=True) for item in pair)
        good = Statement(HEADER, rows)
        swapped = rng.randrange(3, len(rows))
        bad = good.edit(swapped+2, 3, "借" if rows[swapped][2] == "贷" else "贷")
        for statement, label in [(good, "direction"), (bad, None)]:
            handle = f"{rng.getrandbits(64):016x}"
            tasks[handle] = statement
            labels[handle] = label
    return dict(sorted(tasks.items())), labels
