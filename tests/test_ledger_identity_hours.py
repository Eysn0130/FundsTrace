"""Two accounts one script runs alike are asked about: payments at many hours of the day show the holder's hand only where
several parties are paid, or one number the bank issued stands in both (2026-12-29). A couple counted once has no question,
so nobody could take it apart. The amounts are counted by hand. Synthetic rows only, through preview, commit, totals and canvas.
"""
from itertools import permutations

import pytest

from app import account_identity
from app.same_side_pairs import undecided_count
from test_cross_source_support import register
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _busy, _total
from test_ledger_identity_copies import _verdicts
from test_ledger_identity_listed import _change, _rows, _table

SOURCE, SINKS = COUNTERS[0], [*COUNTERS[1:], "6217000000000074"]
ROWS = 34


def _run(paid, *, numbered=()):
    """A book in and out at all hours: money from one party, paid on to ``paid`` others."""
    out = iter(range(ROWS))
    return [(stamp, (SOURCE if side == "贷" else SINKS[next(out) % paid]) if paid else "", side, amount, balance, serial if place in numbered else "")
            for place, (stamp, _, side, amount, balance, serial) in enumerate(_busy(ROWS))]


def _files(rows, sheet):
    cells = _rows(rows)
    if not rows[0][1]:
        cells = _change(cells, range(len(cells)), 对方户名="")
    if sheet:
        return [_table("sheet.csv", [(ACCOUNT, cells), (THIRD, cells)])]
    return [_table("one.csv", [(ACCOUNT, cells)]), _table("two.csv", [(THIRD, cells)])]


def _settled(client, case, counted):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    _check(client, case, len(counted), 2 * ROWS, _total(counted), alone=0 if counted[0][1] else len(counted))


@pytest.mark.parametrize("sheet", [True, False], ids=["one sheet", "two files"])
@pytest.mark.parametrize("paid", [0, 1, 3], ids=["parties blank", "one payee", "three payees"])
def test_two_accounts_a_script_runs_alike_are_asked(client, make_case, paid, sheet):
    rows = _run(paid)
    case = make_case()
    for file in _files(rows, sheet):
        register(client, case, file)
    _settled(client, case, rows * 2)
    assert undecided_count(case) == ROWS and "same" not in _verdicts(case).values()


@pytest.mark.parametrize("paid,numbered,sheet", [(4, (), True), (4, (), False), (1, (5, 9), False)],
                         ids=["four payees-one sheet", "four payees-two files", "numbers the bank issued-two files"])
def test_a_book_the_holder_uses_still_counts_once(client, make_case, paid, numbered, sheet):
    rows = _run(paid, numbered=numbered)
    case = make_case()
    for file in _files(rows, sheet):
        register(client, case, file)
    _settled(client, case, rows)
    assert undecided_count(case) == 0


def test_numbers_of_the_bank_in_one_sheet_prove_no_book_that_pays_one_party(client, make_case):
    """In one sheet a number repeated is no proof by itself, and one payee is too few for a book (2026-12-29)."""
    rows = _run(1, numbered=(5, 9))
    case = make_case()
    [file] = _files(rows, True)
    register(client, case, file)
    _settled(client, case, rows * 2)
    assert undecided_count(case) == ROWS


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_every_order_of_import_asks(client, make_case, order):
    """The sheet that lists both numbers, and a statement of each, whose rows the case then holds already."""
    rows = _run(1)
    files = [*_files(rows, True), *_files(rows, False)]
    case = make_case()
    for place in order:
        register(client, case, files[place])
    _settled(client, case, rows * 2)
    assert undecided_count(case) == ROWS
