"""Open development controls authored separately from the blinded split."""
from datetime import datetime, timedelta
import random

from .. import books, examples


def money(n):
    return "%d.%02d" % divmod(n, 100)


def wide(seed, count, receiver, *, balances=True):
    """One debit and multiple reciprocal credits. The public event precedes file permutation."""
    rng = random.Random(seed)
    start = datetime(2024, 2, 29, 23, 59, 41)
    payer, payee = "SYN-M-1635", "SYN-U-3581"
    cents = rng.randint(10, 125431)
    events = rng.sample(range(120000, 989999), count)

    def row(issued, step):
        incoming = step != 0
        ends = (payee, payer) if incoming else (payer, payee)
        after = step * cents if incoming else 200000-cents
        return books.Posting(str(start + timedelta(seconds=7*step)), *ends, "贷" if incoming else "借",
                             money(after) if balances else "", f"SYN-TX-{issued}", f"SYN-REF-{issued}",
                             "USD", money(cents))

    debit = row(events[receiver], 0)
    credits = tuple(row(i, n) for n,i in enumerate(events, 1))
    return ((credits, (debit,)), dict(payer=[1,2], receiver=[0,2+receiver], total=money(count*cents)))


def precise(seed):
    """Opposite physical orders on one owner, two currencies and balances beyond binary64 integers."""
    rng = random.Random(seed)
    start = datetime(2024, 6, 30, 20, 15, 44)
    streams = []
    for c, currency in enumerate(("USD", "CNY")):
        running = 900719925474100183 if c else 130018
        stream = []
        for n in range(8):
            before, step = running, rng.randint(1, 5140)*(-1 if (c+n)%2 else 1)
            running += step
            stamp = str(start + timedelta(minutes=3*n, seconds=c))
            stream.append((stamp, money(abs(step)), "贷" if step > 0 else "借", money(running),
                           "000017039", currency, money(before)))
        streams.append(stream[::-1] if c else stream)
    return examples.Statement(examples.HEADER, tuple(item for pair in zip(*streams, strict=True) for item in pair))
