"""Which identifiers name one ledger: the pure evidence functions (E line, ledger-identity-v1).

Every case is synthetic. X and Y are two ledger keys (an account and a card, two cards); a row is
``(key, movement, balance after)`` in the physical order of one table region.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from app import account_identity, balance_chain
from app.account_identity import Bridge

X, Y = "6230000000000101", "6222000011110001"
START = datetime(2026, 1, 2, 10)


def _region(rows, *, step=timedelta(days=1), clocks=None):
    keys, entries = [], []
    for number, (key, movement, balance) in enumerate(rows):
        stamp = clocks[number] if clocks else START + number * step
        keys.append(key)
        entries.append(balance_chain.Entry(None if balance is None else Decimal(balance),
                                           () if movement is None else (Decimal(movement),),
                                           balance_chain.clock(stamp)))
    return keys, entries


def test_rows_of_two_identifiers_on_one_chain_are_one_ledger():
    """Account rows and card rows alternate and the one balance runs through all of them."""
    rows = [(X, "100", "1100"), (Y, "-30", "1070"), (X, "50", "1120"), (Y, "-20", "1100"), (X, "5", "1105")]
    assert account_identity.bridges(*_region(rows)) == [Bridge(1, 1, X, Y), Bridge(2, 2, Y, X), Bridge(3, 3, X, Y)]


def test_a_blank_own_cell_between_two_rows_of_one_account_is_that_accounts():
    """S8: the row whose own-identity cell is blank is carried by the rows around it."""
    rows = [(X, "100", "1100"), (None, "-30", "1070"), (None, "10", "1080"), (X, "50", "1130")]
    assert account_identity.bridges(*_region(rows)) == [Bridge(1, 2, X, None)]


def test_one_crossing_proves_nothing():
    """A replaced card, or two ledgers set end to end whose balances happen to meet: the rows cannot tell."""
    rows = [(X, "100", "1100"), (X, "-30", "1070"), (Y, "50", "1120"), (Y, "-20", "1100")]
    assert account_identity.bridges(*_region(rows)) == []


def test_two_ledgers_sharing_a_table_are_not_joined():
    """Each ledger keeps its own balance: no link between them closes."""
    rows = [(X, "100", "1100"), (Y, "-30", "470"), (X, "50", "1150"), (Y, "-20", "450"), (X, "5", "1155")]
    assert account_identity.bridges(*_region(rows)) == []


def test_a_run_that_nets_to_zero_proves_nothing():
    """The outer ledger's next row would close whether or not the run is its own."""
    rows = [(X, "100", "1100"), (Y, "50", "1150"), (Y, "-50", "1100"), (X, "5", "1105")]
    assert account_identity.bridges(*_region(rows)) == []


def test_a_run_at_the_edge_of_the_region_proves_nothing():
    rows = [(None, "100", "1100"), (X, "-30", "1070"), (X, "50", "1120"), (None, "-20", "1100")]
    assert account_identity.bridges(*_region(rows)) == []


def test_a_clock_running_backwards_breaks_the_bridge():
    """Two statements appended: the balances meet, the second starts before the first ended."""
    rows = [(X, "100", "1100"), (Y, "-30", "1070"), (X, "50", "1120")]
    clocks = [START + timedelta(days=5), START, START + timedelta(days=6)]
    assert account_identity.bridges(*_region(rows, clocks=clocks)) == []


def test_a_row_that_cannot_be_compared_breaks_the_bridge():
    """A reversal, another currency or an unreadable row stands as a break."""
    rows = [(X, "100", "1100"), (Y, None, None), (X, "50", "1150")]
    assert account_identity.bridges(*_region(rows)) == []


def test_a_bridge_needs_the_same_key_on_both_sides():
    rows = [(X, "100", "1100"), (Y, "-30", "1070"), ("6230000000000999", "50", "1120")]
    assert account_identity.bridges(*_region(rows)) == []
