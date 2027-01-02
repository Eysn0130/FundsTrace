"""How many rows of an import the Rust field reader read, and how many the full Python reading, by the reason it took them.

Both say the same of every row, so nothing in a result tells which one read it: a change that quietly sends ordinary rows
back to Python would only be noticed by the time it takes. The counts hold codes and numbers alone. A table that is read
twice, as when a note of another file changes its currency, counts twice. Rows that never reach a row reader (blank
lines, totals, rows of a wrong width) and trial readings of merged rows or headings are not counted."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar

RUST = "rust"
_COUNTS = ContextVar("row_readers", default=None)


class _Counts(Counter):
    reason = "off"  # Why the rows that follow have no window of the Rust reader.


@contextmanager
def counting():
    counts = _Counts()
    token = _COUNTS.set(counts)
    try:
        yield counts
    finally:
        _COUNTS.reset(token)


def refused(reason):
    if (counts := _COUNTS.get()) is not None:
        counts.reason = reason


def row(code=None):
    """One row was read: by Rust, by Python for the reason ``code``, or by Python for that of its whole window."""
    if (counts := _COUNTS.get()) is not None:
        counts[code or counts.reason] += 1


def add(found):
    """The counts of a table read in another process."""
    if (counts := _COUNTS.get()) is not None:
        counts.update(found)


def told(counts):
    """"rust:800,few_rows:12": the Rust rows first, then the reasons by their rows."""
    return ",".join(f"{code}:{number}" for code, number in
                    sorted(counts.items(), key=lambda item: (item[0] != RUST, -item[1], item[0])))
