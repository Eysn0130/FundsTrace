"""Which identifiers name one ledger: the pure evidence functions (E line, ledger-identity-v1).

Every case is synthetic. X and Y are two ledger keys (an account and a card, two cards); a row is
``(key, movement, balance after)`` in the physical order of one table region.
"""
from datetime import datetime, timedelta
from decimal import Decimal

from app import account_identity, balance_chain
from app.account_identity import Bridge, Leg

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


COUNTERS = ("6217000000000009", "6217000000000017", "6217000000000025")


def _export(rows, *, counter=None, serial="SYN-L-{:03d}", step=timedelta(days=1), date_only=False):
    """Legs ``(movement, balance after)`` of one export, a day apart, numbered from their position;
    the counterparty changes from row to row unless one is given."""
    legs = []
    for number, row in enumerate(rows):
        if row is None:
            continue
        movement, balance = map(Decimal, row)
        stamp = START + number * step
        stamp = stamp.replace(hour=0) if date_only else stamp
        legs.append(Leg(serial.format(number) if serial else None, balance_chain.clock(stamp),
                        1 if movement > 0 else -1, abs(movement), balance, "CNY",
                        counter or COUNTERS[number % len(COUNTERS)]))
    return legs


LEDGER = [("100", "1100"), ("-30", "1070"), ("50", "1120"), ("-20", "1100"), ("7", "1107"), ("-7", "1100")]


def test_two_identical_exports_are_one_ledger():
    verdict = account_identity.copies(_export(LEDGER), _export(LEDGER))
    assert verdict == ("same", None, 6, 0, 0)


def test_an_export_lacking_a_row_the_other_holds_is_still_the_same_ledger():
    """The card export leaves out the interest row; the row fits the chain between its neighbours."""
    card = [row if number != 2 else None for number, row in enumerate(LEDGER)]
    assert account_identity.copies(_export(LEDGER), _export(card)) == ("same", None, 5, 1, 0)


def test_a_break_both_exports_share_does_not_keep_them_apart():
    """Both exports lack the same row: the break is the ledger's, in each export alone as well."""
    broken = [row if number != 1 else None for number, row in enumerate(LEDGER + [("1", "1101"), ("-1", "1100")])]
    assert account_identity.copies(_export(broken), _export(broken)).status == "same"


def test_a_row_that_fits_no_chain_keeps_two_exports_apart():
    """A card statement that also holds a posting of another account: that row has no place in the ledger."""
    mixed = LEDGER[:3] + [("-500", "8000")] + LEDGER[3:]
    account = LEDGER[:3] + [None] + LEDGER[3:]
    assert account_identity.copies(_export(account), _export(mixed)) == ("open", "copy_union_open", 6, 0, 1)


def test_two_tool_accounts_paid_by_one_batch_are_two_ledgers():
    """Advisor's counter-example: both start at zero, each period's batch number is on both, the amounts
    and so the balances are equal. Two periods are no proof."""
    batch = [("5000", "5000"), ("5000", "10000")]
    verdict = account_identity.copies(_export(batch, serial="SYN-BATCH-{:03d}"), _export(batch, serial="SYN-BATCH-{:03d}"))
    assert verdict == ("open", "copy_too_few_rows", 2, 0, 0)


def test_one_batch_over_many_periods_with_only_the_credits_exported_is_two_ledgers():
    """Advisor's counter-example: each account is paid and emptied every period and the exports hold only
    the credits. Every row is in both and no row continues from the one before: nothing closes."""
    batch = [("5000", "5000")] * 8
    verdict = account_identity.copies(_export(batch, serial="SYN-BATCH-{:03d}"), _export(batch, serial="SYN-BATCH-{:03d}"))
    assert verdict == ("open", "copy_too_few_rows", 8, 0, 0)


def test_two_accounts_that_only_collect_from_one_payer_are_two_ledgers():
    """Advisor's counter-example: neither account pays out, so both run the same totals and every link
    closes. They never deal with a second party: one payer's batch is all the rows show."""
    collect = [("5000", str(5000 * period)) for period in range(1, 9)]
    payer = "6217000000000009"
    verdict = account_identity.copies(_export(collect, counter=payer), _export(collect, counter=payer))
    assert verdict == ("open", "copy_one_counterparty", 8, 0, 0)


def test_one_closed_stretch_is_enough_beside_stretches_of_shared_breaks():
    """After six rows that close, both exports hold the same credits with nothing between them."""
    rows = LEDGER + [("5000", "5000")] * 4
    assert account_identity.copies(_export(rows), _export(rows)) == ("same", None, 10, 0, 0)


def test_shared_rows_do_not_add_up_across_a_break():
    """Three rows that close, a break both exports share, three more: no stretch holds five."""
    rows = LEDGER[:3] + [None] + [("9", "2009"), ("-4", "2005"), ("6", "2011")]
    assert account_identity.copies(_export(rows), _export(rows)).reason == "copy_too_few_rows"


def test_rows_of_a_zero_amount_are_not_counted():
    """Balance enquiries and fee notes move nothing: four postings and two such rows are four rows."""
    rows = LEDGER[:4] + [("0", "1100"), ("0", "1100")]
    assert account_identity.copies(_export(rows), _export(rows)).reason == "copy_too_few_rows"


def test_four_shared_rows_are_too_few():
    assert account_identity.copies(_export(LEDGER[:4]), _export(LEDGER[:4])).reason == "copy_too_few_rows"


def test_shared_rows_on_two_balances_are_too_few():
    flat = [("100", "1100"), ("-100", "1000")] * 3
    assert account_identity.copies(_export(flat), _export(flat)).reason == "copy_too_few_rows"


def test_exports_without_serials_are_not_joined_by_rule():
    verdict = account_identity.copies(_export(LEDGER, serial=None), _export(LEDGER, serial=None))
    assert verdict == ("open", "copy_without_serial", 6, 0, 0)


def test_a_number_many_rows_share_is_no_serial():
    verdict = account_identity.copies(_export(LEDGER, serial="SYN-BATCH"), _export(LEDGER, serial="SYN-BATCH"))
    assert verdict.reason == "copy_serial_repeats"


def test_the_two_legs_of_one_transfer_are_not_one_ledger():
    """Payer and payee share every serial; direction and balance differ on each leg."""
    payee = [(str(-Decimal(movement)), str(5000 - Decimal(balance))) for movement, balance in LEDGER]
    assert account_identity.copies(_export(LEDGER), _export(payee)) == ("open", "copy_no_overlap", 0, 6, 6)


def test_another_counterparty_on_a_shared_serial_is_no_shared_leg():
    verdict = account_identity.copies(_export(LEDGER), _export(LEDGER, counter="6217000000000008"))
    assert verdict == ("open", "copy_no_overlap", 0, 6, 6)


def test_only_the_days_both_exports_cover_are_compared():
    """Rows of the longer export before and after the days both cover are outside the comparison."""
    longer = _export([("1", "1000")] + LEDGER + [("3", "1103")], serial="SYN-M-{:03d}")
    shorter = [leg for leg in longer[1:-1]]
    assert account_identity.copies(longer, shorter) == ("same", None, 6, 0, 0)


def test_legs_of_one_day_are_ordered_by_the_balance():
    """Date-only rows of one day: the only order that closes is found, whatever order the rows came in."""
    day = [("100", "1100"), ("-30", "1070"), ("50", "1120"), ("-20", "1100"), ("7", "1107"), ("-7", "1100")]
    left = _export(day, step=timedelta(0), date_only=True)
    right = [leg for number, leg in reversed(list(enumerate(left))) if number != 3]
    assert account_identity.copies(left, right) == ("same", None, 5, 1, 0)


def test_an_order_not_found_within_the_budget_is_left_unsettled(monkeypatch):
    """Running out of tries is not a row that fits no chain: the reason says the search stopped.

    The two rows only the fuller export holds fit after the first credit alone; the rows both hold
    close without them, so the first order tried strands them."""
    day = [("100", "1100"), ("-50", "1050"), ("50", "1100"), ("-100", "1000"), ("7", "1007"), ("-7", "1000"),
           ("100", "1100"), ("-100", "1000")]
    full = _export(day, step=timedelta(0), date_only=True)
    part = full[:1] + full[3:]
    assert account_identity.copies(part, full) == ("same", None, 6, 0, 2)
    monkeypatch.setattr(account_identity, "ORDER_BUDGET", 0)
    assert account_identity.copies(part, full) == ("open", "copy_order_unsettled", 6, 0, 2)
