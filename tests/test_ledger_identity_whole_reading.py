"""Every coinciding pair of a case is compared, however many rows the case holds.

A look at the original rows used to end the reading of the case's records early, without an error: the pairs after it
were never compared and stayed two accounts. Synthetic rows only.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import _busy
from test_ledger_identity_copies import _verdicts
from test_ledger_identity_listed import _rows, _table

COUPLES = 6


def _couples(count):
    """``count`` books, each under two own numbers and at days of its own: ``[(numbers, rows)]``."""
    return [((f"62220200000{turn}0011", f"62220200000{turn}0029"),
             [(stamp + timedelta(minutes=17 * turn), counter, side, amount + turn, balance + 1000 * turn, f"{serial}-{turn}")
              for stamp, counter, side, amount, balance, serial in _busy(300)]) for turn in range(count)]


@pytest.mark.parametrize("files", ["one table", "a file each"])
def test_every_couple_is_compared_after_a_look_at_the_originals(client, make_case, files):
    """The books whose balance never moves are told by their original rows; every other couple has to be read on."""
    cid, couples = make_case(), _couples(COUPLES)
    # The balance of every other book never moves: only its original rows, cell for cell, show it is one.
    listed = [(numbers, _rows(rows, still=turn % 2 == 0)) for turn, (numbers, rows) in enumerate(couples)]
    if files == "one table":
        register(client, cid, _table("listed.csv", [(own, cells) for numbers, cells in listed for own in numbers]))
    else:
        for turn, (numbers, cells) in enumerate(listed):
            register(client, cid, _table(f"listed-{turn}.csv", [(own, cells) for own in numbers]))
    rows = [row for _, book in couples for row in book]
    canvas = _check(client, cid, len(rows), 2 * len(rows), f"{sum((row[3] for row in rows), Decimal()):.2f}")
    verdicts = _verdicts(cid)
    for numbers, _ in couples:
        assert verdicts[numbers] == "same" and len(set(numbers) & set(canvas["nodes"])) == 1
