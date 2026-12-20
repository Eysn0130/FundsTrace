"""Which identifiers name one ledger: the pure evidence functions (E line, ledger-identity-v3).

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


COUNTERS = ("6217000000000009", "6217000000000017", "6217000000000025", "6217000000000033",
            "6217000000000041", "6217000000000058")


def _export(rows, *, counter=None, serial="SYN-L-{:03d}", step=timedelta(days=1), start=START, date_only=False,
            to_second=True):
    """Legs ``(movement, balance after)`` of one export, a day apart, numbered from their position;
    the counterparty changes from row to row unless one is given."""
    legs = []
    for number, row in enumerate(rows):
        if row is None:
            continue
        movement, balance = map(Decimal, row)
        stamp = start + number * step
        stamp = stamp.replace(hour=0) if date_only else stamp
        legs.append(Leg(serial.format(number) if serial else None, balance_chain.clock(stamp),
                        1 if movement > 0 else -1, abs(movement), balance, "CNY",
                        counter(number) if callable(counter) else counter or COUNTERS[number % len(COUNTERS)],
                        to_second and not date_only))
    return legs


def _busy(count=60, opening=20000):
    """A ledger in daily use: credits and debits of many amounts on a running balance."""
    rows, balance = [], Decimal(opening)
    for number in range(count):
        movement = Decimal((-1) ** number * (37 + 13 * (number % 11)) + (5 if number % 4 == 0 else 0))
        balance += movement
        rows.append((str(movement), str(balance)))
    return rows


def _copies(left, right):
    return account_identity.copies(left, right)[:5]


def _twice(rows, **how):
    return _copies(_export(rows, **how), _export(rows, **how))


def test_two_exports_of_a_busy_ledger_are_one_ledger():
    """Sixty legs to the second over sixty days, both ways, six counterparties, every link closing."""
    assert _twice(_busy()) == ("same", None, 60, 0, 0)


def test_the_bar_is_met_with_or_without_serials():
    """Without issued serials alike on both, the bar stands; their absence does not raise it."""
    assert _twice(_busy(), serial=None) == ("same", None, 60, 0, 0)
    assert _twice(_busy(49), serial=None) == ("open", "copy_short_rows", 49, 0, 0)


def test_a_number_the_ledger_repeats_is_no_reason_against():
    """A batch number on every row, a fee under the number of its posting: such legs count as legs without one."""
    assert _twice(_busy(), serial="SYN-BATCH") == ("same", None, 60, 0, 0)
    paired = [leg._replace(serial=f"SYN-P-{number // 2:03d}") for number, leg in enumerate(_export(_busy()))]
    assert _copies(paired, list(paired)) == ("same", None, 60, 0, 0)


def test_an_export_lacking_a_row_the_other_holds_is_still_the_same_ledger():
    """The card export leaves out one row; the row fits the chain between its neighbours."""
    card = [row if number != 20 else None for number, row in enumerate(_busy())]
    assert _copies(_export(_busy()), _export(card)) == ("same", None, 59, 1, 0)


def test_a_break_both_exports_share_does_not_keep_them_apart():
    """Both exports lack the same row: the break is the ledger's, in each export alone as well."""
    broken = [row if number != 5 else None for number, row in enumerate(_busy(70))]
    assert _twice(broken) == ("same", None, 69, 0, 0)


def test_shared_rows_do_not_add_up_across_a_break():
    """Thirty rows that close, a break both exports share, twenty-nine more: no stretch holds fifty."""
    broken = [row if number != 30 else None for number, row in enumerate(_busy())]
    assert _twice(broken, serial=None) == ("open", "copy_short_rows", 59, 0, 0)


def test_one_closed_stretch_is_enough_beside_stretches_of_shared_breaks():
    """After sixty rows that close, both exports hold the same credits with nothing between them."""
    assert _twice(_busy() + [("5000", "5000")] * 4) == ("same", None, 64, 0, 0)


def test_a_row_that_fits_no_chain_keeps_two_exports_apart():
    """A card statement that also holds a posting of another account: that row has no place in the ledger."""
    rows = _busy()
    mixed = rows[:40] + [("-500", "90000")] + rows[40:]
    spared = rows[:40] + [None] + rows[40:]
    assert _copies(_export(spared), _export(mixed)) == ("open", "copy_union_open", 60, 0, 1)


def test_equal_rows_that_no_link_joins_are_two_ledgers():
    """Advisor's counter-example: two accounts paid and emptied every period under one batch, exported
    with the credits only. The rows are many and varied, and none continues from the one before."""
    credits = [(str(1000 + 37 * period), str(1000 + 37 * period)) for period in range(60)]
    assert _twice(credits, serial="SYN-BATCH-{:03d}") == ("open", "copy_short_each_way", 60, 0, 0)
    loose = [(movement, str(1000 * number + 7)) for number, (movement, _) in enumerate(_busy())]
    assert _twice(loose, serial=None) == ("open", "copy_short_rows", 60, 0, 0)


def test_two_accounts_that_only_collect_from_one_payer_are_two_ledgers():
    """Advisor's counter-example: neither account pays out, so both run the same totals and every link
    closes. They never deal with a second party."""
    collect = [(str(5000 + period), str(sum(5000 + done for done in range(period + 1)))) for period in range(60)]
    assert _twice(collect, counter="6217000000000009") == ("open", "copy_short_counters", 60, 0, 0)


def test_two_scripted_accounts_with_one_source_and_one_sink_are_two_ledgers():
    """Advisor's counter-example: sixty equal legs, yet each account only takes from one party and
    passes on to one other; a batch number on every row changes nothing."""
    def counter(number):
        return COUNTERS[number % 2]
    assert _twice(_busy(), serial=None, counter=counter) == ("open", "copy_short_counters", 60, 0, 0)
    assert _twice(_busy(), serial="SYN-BATCH", counter=counter) == ("open", "copy_short_counters", 60, 0, 0)


def test_legs_not_written_to_the_second_need_twice_the_count_and_one_place_each():
    """A leg stating its date or its minute counts where the balances leave it one place in its day,
    and then a hundred are needed."""
    assert _twice(_busy(), to_second=False, serial=None) == ("open", "copy_short_rows", 60, 0, 0)
    assert _twice(_busy(), date_only=True, serial=None) == ("open", "copy_short_rows", 60, 0, 0)
    assert _twice(_busy(120), date_only=True) == ("same", None, 120, 0, 0)
    # Four a day, in and out twice over: each leg has two places in its day, and none is counted.
    twice_a_day = [(str(sign * (50 + day)), str(20000 + (50 + day if sign > 0 else 0)))
                   for day in range(30) for sign in (1, -1, 1, -1)]
    assert _twice(twice_a_day, date_only=True, step=timedelta(hours=6), serial=None) == ("open", "copy_short_rows", 120, 0, 0)


def test_rows_of_a_zero_amount_are_not_counted():
    """Balance enquiries and fee notes move nothing."""
    rows = _busy(49)
    assert _twice(rows + [("0", rows[-1][1])] * 5, serial=None) == ("open", "copy_short_rows", 54, 0, 0)


def test_sixty_equal_legs_on_one_balance_are_not_joined():
    """A balance column that never moves is no running balance."""
    assert _twice([(movement, "0") for movement, _ in _busy()], serial=None) == (
        "open", "copy_short_balances", 60, 0, 0)


def test_equal_dealings_on_balances_a_fixed_sum_apart_share_no_leg():
    """Two scripted accounts that started with different funds: every balance differs."""
    assert _copies(_export(_busy(), serial=None), _export(_busy(opening=20300), serial=None)) == (
        "open", "copy_no_overlap", 0, 60, 60)


def test_the_bar_counts_each_direction_days_and_amounts():
    credits = [("50", str(20000 + 50 * number)) for number in range(1, 61)]
    assert _twice(credits, serial=None)[1] == "copy_short_each_way"
    assert _twice(_busy(), step=timedelta(seconds=61), serial=None)[1] == "copy_short_days"
    swing, balance = [], Decimal(20000)
    for number in range(60):
        balance += (movement := Decimal(-50 if number % 3 == 2 else 50))
        swing.append((str(movement), str(balance)))
    assert _twice(swing, serial=None)[1] == "copy_short_amounts"


def test_the_two_legs_of_one_transfer_are_not_one_ledger():
    """Payer and payee share every serial, in opposite directions: no number speaks, and no leg is shared."""
    payee = [(str(-Decimal(movement)), str(50000 - Decimal(balance))) for movement, balance in _busy()]
    assert _copies(_export(_busy()), _export(payee)) == ("open", "copy_no_overlap", 0, 60, 60)


def test_one_number_on_two_postings_refuses_the_pair():
    """One serial, one direction, another counterparty or another time: two postings under one number."""
    other = [leg._replace(counter="6217000000000066") if number == 7 else leg
             for number, leg in enumerate(_export(_busy()))]
    assert _copies(_export(_busy()), other) == ("open", "copy_serial_differs", 59, 1, 1)
    later = [leg._replace(clock=balance_chain.clock(leg.clock[1] + timedelta(seconds=30))) if number == 7 else leg
             for number, leg in enumerate(_export(_busy()))]
    verdict = account_identity.copies(_export(_busy()), later)
    assert verdict[:2] == ("open", "copy_serial_differs") and "differs clock=1" in verdict.detail


def _renumbered(count, rows):
    return _export(_busy(count)), [leg._replace(serial=f"SYN-OTHER-{number:03d}") if number in rows else leg
                                   for number, leg in enumerate(_export(_busy(count)))]


def test_a_stray_leg_under_two_numbers_is_a_number_written_two_ways():
    """F line's real ledgers: one leg in thousands equal in all but its number. One ledger holds no two
    postings of one instant and amount that leave one balance, so it is compared as a leg without one."""
    verdict = account_identity.copies(*_renumbered(200, {7}))
    assert verdict[:5] == ("same", None, 199, 0, 0) and "numbered=199 twins=1" in verdict.detail


def test_many_legs_under_two_numbers_refuse_the_pair():
    """More than one in a hundred: no stray difference of writing."""
    assert _copies(*_renumbered(200, {7, 70, 170})) == ("open", "copy_twin_serials", 197, 0, 0)
    assert _copies(*_renumbered(60, {7})) == ("open", "copy_twin_serials", 59, 0, 0)


def test_two_numberings_throughout_are_left_open():
    """Every leg equal and numbered otherwise: nothing refuses the pair and no rule joins it."""
    assert _copies(_export(_busy()), _export(_busy(), serial="SYN-R-{:03d}")) == ("open", "copy_two_numberings", 0, 0, 0)


def test_only_the_days_both_exports_cover_are_compared():
    """Rows of the longer export before and after the days both cover are outside the comparison."""
    longer = _export([("1", "20000")] + _busy() + [("3", "9")], serial="SYN-M-{:03d}")
    assert _copies(longer, longer[1:-1]) == ("same", None, 60, 0, 0)


DATED = [("100", "20100"), ("-50", "20050"), ("50", "20100"), ("-100", "20000"), ("7", "20007"), ("-7", "20000"),
         ("100", "20100"), ("-100", "20000")]


def _with_a_dated_day():
    """One day of rows stating only their date, then sixty timed rows that continue from its last balance."""
    day = _export(DATED, step=timedelta(0), date_only=True, serial="SYN-D-{:03d}")
    return day, _export(_busy(), start=START + timedelta(days=1))


def test_legs_of_one_day_are_ordered_by_the_balance():
    """Date-only rows of one day: the order that closes is found, whatever order the rows came in."""
    day, timed = _with_a_dated_day()
    assert _copies(list(reversed(day)) + timed, timed + day[:1] + day[3:]) == ("same", None, 66, 2, 0)


def test_an_order_not_found_within_the_budget_is_left_unsettled(monkeypatch):
    """Running out of tries is not a row that fits no chain: the reason says the search stopped.

    The two rows only the fuller export holds fit after the first credit alone; the rows both hold
    close without them, so the first order tried strands them."""
    day, timed = _with_a_dated_day()
    monkeypatch.setattr(account_identity, "ORDER_BUDGET", 0)
    assert _copies(day + timed, day[:1] + day[3:] + timed) == ("open", "copy_order_unsettled", 66, 2, 0)


def test_the_detail_counts_legs_that_differ_in_one_thing():
    """Calibration reads why a pair stayed open: here every unshared leg has its like under another time."""
    minutes = [leg._replace(clock=balance_chain.clock(leg.clock[1].replace(second=0)), to_second=False, serial=None)
               for leg in _export(_busy(), start=START + timedelta(seconds=7))]
    verdict = account_identity.copies(_export(_busy(), start=START + timedelta(seconds=7), serial=None), minutes)
    assert verdict[:2] == ("open", "copy_no_overlap") and verdict.detail == "numbered=0 twins=0 two_ways=60 shifted=0"
    half = minutes[:30] + _export(_busy(), start=START + timedelta(seconds=7), serial=None)[30:]
    verdict = account_identity.copies(_export(_busy(), start=START + timedelta(seconds=7), serial=None), half)
    assert verdict.reason == "copy_short_rows" and verdict.detail == (
        "numbered=0 twins=0 two_ways=30 shifted=0 rows=30 balances=28 counters=6 each_way=15 days=30 amounts=18 coarse=0 placed=0")


def _rewritten(change, rows=range(10, 14)):
    """The busy ledger, and an export of it that writes four of its rows another way."""
    full = _export(_busy())
    return full, [change(leg) if number in rows else leg for number, leg in enumerate(full)]


def test_a_posting_written_with_its_date_only_in_one_export_is_one_posting():
    """F line's real pair: four rows state the time in one export and only the date in the other. Each
    is one posting, taken once; written two ways, it is not counted towards the bar."""
    full, dated = _rewritten(lambda leg: leg._replace(
        clock=balance_chain.clock(leg.clock[1].replace(hour=0, second=0)), to_second=False))
    verdict = account_identity.copies(full, dated)
    assert verdict[:5] == ("same", None, 56, 0, 0) and "two_ways=4" in verdict.detail


def test_a_posting_one_export_writes_without_seconds_serial_or_counterparty_is_one_posting():
    full, bare = _rewritten(lambda leg: leg._replace(
        clock=balance_chain.clock(leg.clock[1].replace(second=0)), to_second=False, serial=None, counter=""))
    assert _copies(full, bare) == ("same", None, 56, 0, 0)


def test_two_counterparties_or_two_times_on_one_movement_stay_two_legs():
    """Nothing is left out on either side: the two exports state two different postings, and both
    cannot stand in one ledger."""
    full, other = _rewritten(lambda leg: leg._replace(counter="6217000000000066", serial=None))
    verdict = account_identity.copies([leg._replace(serial=None) for leg in full],
                                      [leg._replace(serial=None) for leg in other])
    assert verdict[:5] == ("open", "copy_union_open", 56, 4, 4) and verdict.detail.endswith("near counter=4")
    full, later = _rewritten(lambda leg: leg._replace(
        clock=balance_chain.clock(leg.clock[1] + timedelta(seconds=30)), serial=None))
    assert _copies([leg._replace(serial=None) for leg in full], [leg._replace(serial=None) for leg in later])[1] == (
        "copy_union_open")


def test_holder_names_are_apart_only_where_none_can_be_another():
    apart = account_identity.names_apart
    assert apart({"李四"}, {"王五"}) and apart({"*四"}, {"王五"})
    assert not apart({"李四"}, {"李 四"}) and not apart({"李四"}, {"李四（借记卡）"}) and not apart({"ＡＢ商贸"}, {"ab商贸"})
    assert apart({"合成甲", "合成*"}, {"合成乙"})
    assert not apart({"李*"}, {"李四"}) and not apart({"李四", "王五"}, {"王五"})
    # A side that states no name keeps nothing apart.
    assert not apart({"李四"}, set()) and not apart({""}, {"王五"})
    # A note one side alone writes is writing. Two notes that differ are two holders.
    assert apart({"合成商贸（北京）"}, {"合成商贸（上海）"}) and not apart({"合成商贸（北京）"}, {"合成商贸(北京)"})
    assert not apart({"合成商贸（北京）", "合成商贸"}, {"合成商贸（上海）"})


def test_another_ledger_that_posts_to_each_key_keeps_them_apart():
    apart = account_identity.posted_apart
    first, second = (START, Decimal("12"), Decimal("988")), (START, Decimal("12"), Decimal("976"))
    # Two postings, one to each key, where each key holds one leg: two ledgers.
    assert apart([{X: [first], Y: [second]}], (X, 1), (Y, 1))
    # One posting the payer's exports write to the account and to the card: one leg.
    assert not apart([{X: [first], Y: [first]}], (X, 1), (Y, 1))
    # Without a balance two records are two postings.
    assert apart([{X: [first[:2] + (None,)], Y: [first[:2] + (None,)]}], (X, 1), (Y, 1))
    # Each export holds both receipts: the payer wrote the account once and the card once.
    assert not apart([{X: [first], Y: [second]}], (X, 2), (Y, 2))
    # A posting to one key and to a stranger tells nothing of the two.
    assert not apart([{X: [first], "6230000000000999": [second]}], (X, 1), (Y, 1))


def test_a_transfer_between_two_ledgers_is_a_leg_only_one_of_them_holds():
    clock = balance_chain.clock(START)
    leg = (clock, Decimal("12"), Decimal("988"), -1)
    between = [(X, START, False, Decimal("12"), Decimal("988"), -1)]
    apart = account_identity.transfers_apart
    # The other export holds the same leg, or the same instant, amount and balance without a direction.
    assert not apart(between, {Y: {leg}}, {}, X, Y) and not apart(between, {}, {Y: {leg[:3]}}, X, Y)
    # It holds the credit of a transfer, on its own balance, or nothing at that instant.
    assert apart(between, {Y: {(clock, Decimal("12"), Decimal("5012"), 1)}}, {}, X, Y) and apart(between, {}, {}, X, Y)
    assert apart([("6230000000000999", START, False, Decimal("12"), None, -1)], {Y: {leg}}, {}, X, Y)


def _dated_apart(days, rows=(10, 30), step=timedelta(days=3), **changes):
    """The busy ledger with two rows the second export dates ``days`` later, all else equal."""
    full = _export(_busy(), step=step)
    return full, [leg._replace(clock=balance_chain.clock(leg.clock[1] + timedelta(days=days)), **changes)
                  if number in rows else leg for number, leg in enumerate(full)]


def test_a_posting_two_exports_date_a_day_apart_is_one_posting():
    """F line's real pair: interest dated by its value day in one export and its booking day in the
    other, time of day and balance equal. Standing twice it fits no chain; it is one posting."""
    verdict = account_identity.copies(*_dated_apart(1))
    assert verdict[:5] == ("same", None, 58, 0, 0) and "shifted=2" in verdict.detail
    assert _copies(*reversed(_dated_apart(1))) == ("same", None, 58, 0, 0)
    # The next posting falls before the later date: the balances follow the dates of one export only,
    # whichever of the two is read first.
    full, later = _dated_apart(1, step=timedelta(hours=20))
    assert _copies(full, later) == _copies(later, full) == ("same", None, 58, 0, 0)


def test_two_days_apart_or_another_balance_are_two_legs():
    """Two postings of one amount on following days leave two balances, and are never one."""
    assert _copies(*_dated_apart(2)) == ("open", "copy_serial_differs", 58, 2, 2)
    assert _copies(*_dated_apart(2, serial=None)) == ("open", "copy_union_open", 58, 2, 2)
    full, other = _dated_apart(1, serial=None)
    moved = [leg._replace(balance=leg.balance + 1) if leg not in full else leg for leg in other]
    assert _copies(full, moved) == ("open", "copy_union_open", 58, 2, 2)


def test_legs_that_can_stand_as_two_postings_are_not_taken_as_one():
    """A debit, its return, and the same debit again a day later at the same time of day: each export
    lacks one of the two debits, and both fit the one chain as they stand."""
    rows, stamp = _busy(), START + timedelta(days=200)
    balance = Decimal(rows[-1][1])
    first, back, again = (
        Leg(None, balance_chain.clock(stamp + timedelta(days=day, hours=hour)), direction, Decimal(40), after, "CNY",
            COUNTERS[0]) for day, hour, direction, after in ((0, 0, -1, balance - 40), (0, 5, 1, balance), (1, 0, -1, balance - 40)))
    last = Leg(None, balance_chain.clock(stamp + timedelta(days=2)), 1, Decimal(1), balance - 39, "CNY", COUNTERS[1])
    verdict = account_identity.copies([*_export(rows), first, back, last], [*_export(rows), back, again, last])
    # Taken as one posting the pair would leave no debit before the last credit; as two the chain closes.
    assert verdict[:5] == ("same", None, 62, 0, 0) and "shifted=1" in verdict.detail


def test_the_same_rows_with_issued_serials_on_their_debits_are_one_ledger_without_the_bar():
    """Advisor ruling of 2026-12-16: both exports state the same rows, balances included, and at least
    three debits carry a serial each export writes once and both alike."""
    joined = account_identity.copies(_export(_busy(12)), _export(_busy(12)))
    assert joined[:5] == ("same", None, 12, 0, 0) and joined.detail.endswith(" bar=issued")


def test_two_ledgers_paid_alike_whose_debits_differ_are_not_joined():
    """One payer credits two accounts alike, row for row; each pays out under its own serials."""
    rows = _busy(12)
    theirs = [leg._replace(serial="SYN-M-" + leg.serial) if leg.direction < 0 else leg for leg in _export(rows)]
    assert account_identity.copies(_export(rows), theirs)[0] == "open"


def test_the_same_rows_without_serials_or_with_short_integers_are_not_joined_without_the_bar():
    rows = _busy(12)
    assert _twice(rows, serial=None)[:2] == ("open", "copy_short_rows")
    assert _twice(rows, serial="{}")[:2] == ("open", "copy_short_rows")
    assert _twice(rows, serial="{:05d}")[:2] == ("open", "copy_short_rows")
    # A filtered table numbers its rows with gaps: short integers are no issued serials either.
    gaps = [leg._replace(serial=str(3 * number + 1)) for number, leg in enumerate(_export(rows))]
    assert account_identity.copies(gaps, gaps)[:2] == ("open", "copy_short_rows")
    # Folder evidence rule 9c excludes consecutive ordinals regardless of their width.
    assert _twice(rows, serial="{:08d}")[:2] == ("open", "copy_short_rows")
    descending = [leg._replace(serial=str(10000012 - i)) for i, leg in enumerate(_export(rows))]
    assert account_identity.copies(descending, descending)[:2] == ("open", "copy_short_rows")
    issued = [leg._replace(serial=str(73412501 + i * 117)) for i, leg in enumerate(_export(rows))]
    assert account_identity.copies(issued, issued).detail.endswith(" bar=issued")


def test_two_issued_debits_or_a_row_apart_do_not_join_without_the_bar():
    rows = _busy(12)
    legs = _export(rows)
    few = [leg if leg.direction > 0 or int(leg.serial[-3:]) < 4 else leg._replace(serial=None) for leg in legs]
    assert account_identity.copies(few, few)[:2] == ("open", "copy_short_rows")
    assert account_identity.copies(legs, legs[:-1] + [legs[-1]._replace(balance=None)])[0] == "open"
    assert account_identity.copies(legs, legs[1:])[:2] == ("same", None)
    extra = legs + [legs[-1]._replace(serial="SYN-X", clock=balance_chain.clock(START + timedelta(days=11, hours=1)),
                                      balance=legs[-1].balance - legs[-1].direction * legs[-1].amount)]
    assert account_identity.copies(legs, extra)[0] == "open"


def test_an_export_of_a_shorter_period_is_one_ledger_with_the_longer():
    """Advisor ruling: one export covers a part of the other's days, the rows of those days alike."""
    legs = _export(_busy(40))
    joined = account_identity.copies(legs[10:22], legs)
    assert joined[:2] == ("same", None) and joined.detail.endswith(" bar=issued")


def test_exports_cut_at_a_time_of_their_common_day_do_not_join_without_the_bar():
    """Two exports overlap on one day, each cut at a time of it: one holds rows of that day the other
    lacks, so the rows of the common days are not alike."""
    legs = _export(_busy(40), step=timedelta(hours=6))
    cut = account_identity.copies(legs[:22], legs[21:])
    assert cut[0] == "open" and not cut.detail.endswith(" bar=issued")
