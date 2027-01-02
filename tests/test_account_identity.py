"""Which identifiers name one ledger: the pure evidence functions (E line, ledger-identity-v5).

Every case is synthetic. X and Y are two ledger keys (an account and a card, two cards); a row is
``(key, movement, balance after)`` in the physical order of one table region.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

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
        movement = Decimal((-1) ** number * (37 + 13 * (number % 53)) + (5 if number % 4 == 0 else 0))
        balance += movement
        rows.append((str(movement), str(balance)))
    return rows


def _hourly(count, **how):
    """``_busy`` at every hour of the day, six parties paid: one holder's book, also where a table lists it twice (2026-12-29)."""
    return _export(_busy(count), step=timedelta(hours=5, seconds=7), counter=lambda number: COUNTERS[(number + number // 6) % 6], **how)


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


@pytest.mark.parametrize("word", ["网银转账", "无", "-", "0000", "0-0"])
def test_a_word_in_the_number_column_is_no_number(word):
    """A cell without a digit, or of zeros alone, neither joins two exports nor keeps them apart."""
    legs = _export(_busy(), serial=None)
    worded = [leg._replace(serial=word) for leg in legs]
    assert _copies(worded, worded)[:3] == _copies(legs, legs)[:3]
    # To the minute only: the same number says one posting whose balance one export leaves out, the same word does not.
    one, other = (leg._replace(to_second=False) for leg in (worded[0], worded[0]._replace(balance=None)))
    assert not account_identity._left_out(one, other)
    assert account_identity._left_out(one._replace(serial="A7"), other._replace(serial="A7"))
    assert [account_identity._numbered(text) for text in ("A000", " 007 ", "网银7", "")] == ["A000", "007", "网银7", ""]


@pytest.mark.parametrize("serial,known", [
    (lambda number: f"SN{10_000_019 + 7_919 * number}", True), (lambda number: f"SN{10_000_019 + number}", False),
    (lambda number: "网银转账", False), (lambda number: None, False)], ids=["issued", "counter", "word", "blank"])
def test_one_table_that_lists_a_book_twice_is_read_by_numbers_the_bank_issued(serial, known):
    """A blank column, a word or a counter of the rows does not show it (``issued_numbers``): two savings plans one
    account pays alike have the same rows. That holds where one list lacks a row; lists equal in every row, paid at many hours,
    need no number, and none helps where the holder pays at one hour of the day only (2026-12-29)."""
    legs, daily = ([leg._replace(serial=serial(number)) for number, leg in enumerate(rows)] for rows in (_hourly(14), _export(_busy(14))))
    assert (account_identity._listed(legs, legs[:-1]) is not None) == known
    assert account_identity._listed(legs, legs) is not None
    assert account_identity._listed(daily, daily) is None


@pytest.mark.parametrize("serial,joined", [("SN77000003", 1), ("网银转账", 0), (None, 0)], ids=["number", "word", "blank"])
def test_a_word_that_stands_once_joins_no_two_equal_payments_of_two_days(serial, joined):
    """Two payments of 50 a day apart, the 50 received back between them: each list lacks one, and both stand between
    their neighbours. Only a number says they are one."""
    legs = [leg._replace(serial=f"SN{10_000_019 + 7_919 * number}") for number, leg in enumerate(_hourly(40))]
    before = legs[20]
    first = before._replace(serial=serial, clock=balance_chain.clock(before.clock[1] + timedelta(hours=2)), direction=-1,
                            amount=Decimal(50), balance=before.balance - 50)
    back = first._replace(serial="SN88000001", clock=balance_chain.clock(before.clock[1] + timedelta(hours=5)), direction=1,
                          balance=before.balance)
    second = first._replace(clock=balance_chain.clock(first.clock[1] + timedelta(days=1)))
    later = [leg._replace(clock=balance_chain.clock(leg.clock[1] + timedelta(days=1)), balance=leg.balance - 50) for leg in legs[21:]]
    common = [*legs[:21], back, *later]
    read = account_identity._listed([*common, first], [*common, second])
    assert len([one for one, other, _ in read.paired if one.clock != other.clock]) == joined


def test_a_word_hides_no_number_of_the_other_export():
    word, number = (leg._replace(serial=serial) for serial in ("网银转账", "B1") for leg in _export(_busy(1)))
    assert account_identity._fuller(word, number).serial == account_identity._fuller(number, word).serial == "B1"
    assert account_identity._fuller(word, word._replace(serial=None)).serial == "网银转账"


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


def test_rows_alike_across_a_break_are_one_book_where_they_are_many_and_varied():
    """Thirty rows that close, a break both exports share, twenty-nine more: no stretch holds fifty, and the
    exports state one book row for row (coordinator ruling of 2026-12-24). Forty rows so broken stay open."""
    broken = [row if number != 30 else None for number, row in enumerate(_busy())]
    assert _twice(broken, serial=None) == ("same", None, 59, 0, 0)
    assert _twice(broken[:40], serial=None) == ("open", "copy_short_rows", 39, 0, 0)


def test_one_closed_stretch_is_enough_beside_stretches_of_shared_breaks():
    """After sixty rows that close, both exports hold the same credits with nothing between them."""
    assert _twice(_busy() + [("5000", "5000")] * 4) == ("same", None, 64, 0, 0)


def test_a_book_that_also_holds_rows_of_another_is_joined_by_the_rows_alone():
    """One number of a real case held a book and 120 rows of another balance in one stretch; the shorter
    book lay whole in it. The rows alike are one ledger, the others stay postings of their own. Where the
    rows alike are too few for that, a row that fits no chain keeps the two apart."""
    rows = _busy()
    strange = [("-500", str(90000 - 500 * number)) for number in range(1, 21)]
    mixed, spared = rows[:40] + strange + rows[40:], rows[:40] + [None] * 20 + rows[40:]
    verdict = account_identity.copies(_export(spared), _export(mixed))
    assert verdict[:5] == ("same", None, 60, 0, 20) and verdict.detail.endswith(" bar=whole")
    dated = [leg._replace(to_second=False, serial=None) for leg in _export(_busy(120))]
    odd = dated[60]._replace(balance=Decimal(90000), amount=Decimal(500), direction=-1)
    assert _copies(dated, [*dated[:61], odd, *dated[61:]]) == ("open", "copy_union_open", 120, 0, 1)


def test_accounts_paid_and_emptied_alike_are_two_ledgers():
    """Advisor's counter-example: two accounts paid and emptied every period under one batch, exported
    with the credits only. The rows are many and varied, but each balance is the amount just received: it
    says nothing of the rows before. Balances that do carry something are never alike sixty times over."""
    credits = [(str(1000 + 37 * period), str(1000 + 37 * period)) for period in range(60)]
    assert _twice(credits, serial="SYN-BATCH-{:03d}") == ("open", "copy_short_each_way", 60, 0, 0)
    loose = [(movement, str(1000 * number + 7)) for number, (movement, _) in enumerate(_busy())]
    assert _twice(loose, serial=None) == ("same", None, 60, 0, 0)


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
    # The rows alone need no days, only as many times. Payments a minute apart are one run, that may leave two accounts (2026-12-29).
    day, hour = (_export(_busy(), step=step, serial=None) for step in (timedelta(minutes=11), timedelta(seconds=61)))
    assert account_identity.copies(day, day).detail.endswith(" bar=whole")
    assert account_identity.copies(hour, hour).status == "open"
    assert _twice(_busy(49), step=timedelta(minutes=11), serial=None)[1] == "copy_short_rows"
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


def _numbered_otherwise(legs):
    return [leg._replace(serial=f"SYN-R-{number:04d}") for number, leg in enumerate(legs)]


def test_two_numberings_of_one_long_and_varied_book_are_one_ledger():
    """Coordinator ruling of 2026-12-24: two exports that number the same rows otherwise are one book where
    the rows are long and varied enough that no batch makes two accounts alike. Fewer, or more than a
    stray row that one of them holds alone, stay open."""
    legs = _export(_busy())
    verdict = account_identity.copies(legs, _numbered_otherwise(legs))
    assert verdict[:5] == ("same", None, 0, 0, 0) and verdict.renumbered and len(verdict.paired) == 60
    assert verdict.detail.endswith(" bar=renumbered")
    assert _copies(legs, _numbered_otherwise(legs)[:-1])[:2] == ("same", None)
    for theirs in (legs[:29], legs[:20] + legs[23:]):
        found = account_identity.copies(legs[:29] if len(theirs) == 29 else legs, _numbered_otherwise(theirs))
        assert found[:2] == ("open", "copy_two_numberings") and not found.paired and not found.renumbered
    # The balances have to tell the rows apart: an account emptied after every receipt does not.
    emptied = _export([(movement, str(max(Decimal(movement), 0))) for movement, _ in _busy(240)])
    assert account_identity.copies(emptied, _numbered_otherwise(emptied))[:2] == ("open", "copy_two_numberings")


def test_two_numberings_of_two_employees_paid_alike_stay_two_ledgers():
    """Years of one wage, its deductions and its interest show twenty balances, twenty times, both
    directions and three parties. The amounts tell: those a batch takes and pays return every month."""
    for years in (2, 6, 12):
        legs = _employee(years)
        assert (len({leg.balance for leg in legs}) >= 20 and len({leg.clock for leg in legs}) >= 20
                and len({leg.counter for leg in legs}) >= 3 and {leg.direction for leg in legs} == {1, -1})
        assert account_identity.copies(legs, _numbered_otherwise(legs))[:2] == ("open", "copy_two_numberings")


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
    # Where the rows alone do not settle it (WHOLE).
    monkeypatch.setattr(account_identity, "WHOLE", account_identity.WHOLE._replace(rows=100))
    monkeypatch.setattr(account_identity, "ORDER_BUDGET", 0)
    assert _copies(day + timed, day[:1] + day[3:] + timed) == ("open", "copy_order_unsettled", 66, 2, 0)


def test_the_detail_counts_legs_that_differ_in_one_thing():
    """Calibration reads why a pair stayed open: here every unshared leg has its like under another time."""
    minutes = [leg._replace(clock=balance_chain.clock(leg.clock[1].replace(second=0)), to_second=False, serial=None)
               for leg in _export(_busy(), start=START + timedelta(seconds=7))]
    verdict = account_identity.copies(_export(_busy(), start=START + timedelta(seconds=7), serial=None), minutes)
    assert verdict[:2] == ("open", "copy_no_overlap") and verdict.detail.startswith("numbered=0 twins=0 two_ways=60 shifted=0 book rows=0 ")
    half = minutes[:30] + _export(_busy(), start=START + timedelta(seconds=7), serial=None)[30:]
    verdict = account_identity.copies(_export(_busy(), start=START + timedelta(seconds=7), serial=None), half)
    assert verdict.reason == "copy_short_rows" and verdict.detail == (
        "numbered=0 twins=0 two_ways=30 shifted=0 rows=30 balances=30 counters=6 each_way=15 days=30 amounts=30 sides=3 carried=16 "
        "coarse=0 placed=0 book rows=30 moments=30 amounts=30 counters=6 sides=3 each_way=15 carried=16 "
        "balances=30 hours=1 own_days=0 related=0")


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


def _legs(rows):
    """Legs ``(stamp, counterparty, movement, serial)`` on one running balance from zero."""
    balance, legs = Decimal(0), []
    for stamp, counter, movement, serial in rows:
        balance += (movement := Decimal(movement))
        legs.append(Leg(serial, balance_chain.clock(stamp), 1 if movement > 0 else -1, abs(movement), balance, "CNY",
                        counter))
    return legs


@pytest.mark.parametrize("came,went", [(5, 55), (0, 55), (5, 60), (0, 60)])
def test_money_each_book_took_in_and_passed_on_between_two_common_rows_parts_them(came, went):
    """Review of 2026-12-24, fifth round: what passes through breaks no balance, also where it comes in at the very
    second of the common row before it and goes out at the very second of the one after it."""
    def book(amount, label):
        rows, at = [], START
        for number in range(120):
            stamp = at + timedelta(minutes=11 * number)
            rows.append((stamp, f"SYN-P-{number % 9}", 900 + 7 * number if number % 2 else -100 - 3 * number, f"SYN-{number}"))
            if number == 40:
                rows += [(stamp + timedelta(seconds=came), f"SYN-GUEST-{label}", amount, f"SYN-{label}-IN"),
                         (stamp + timedelta(minutes=10, seconds=went), "SYN-POOL", -amount, f"SYN-{label}-OUT")]
        return _legs([(at - timedelta(days=1), "SYN-OWNER", 90000, "SYN-FIRST1"), *rows])

    ours, theirs = book(31, "X"), book(47, "Y")
    assert len(set(ours) & set(theirs)) == 121
    for sourced in (False, True):
        assert account_identity.copies(ours, theirs, sourced=sourced).status == "open"
    # One export alone may lack the two rows: that leaves one book.
    assert account_identity.copies(ours, [leg for leg in theirs if "-Y-" not in leg.serial]).status == "same"


def test_two_accounts_swept_by_one_batch_are_two_ledgers():
    """Review of 2026-12-24: two accounts of one company, credited by one payer and swept to one account at
    the same seconds every day, a batch number on each row. Three debits under equal serials joined them
    and halved the money. Neither three days nor three hundred do, whether the time is written or not,
    nor different sums on each day."""
    def days(count, amount):
        rows = []
        for day in range(count):
            at = START + timedelta(days=day)
            rows += [(at.replace(hour=9, second=5), COUNTERS[0], amount(day), f"SYN-IN-{day:04d}"),
                     (at.replace(hour=17, second=9), COUNTERS[1], -amount(day), f"SYN-OUT-{day:04d}")]
        return _legs(rows)

    for legs in (days(3, lambda day: 5000), days(300, lambda day: 5000), days(300, lambda day: 5000 + 17 * day)):
        assert account_identity.copies(legs, legs).status == "open"
        dated = [leg._replace(clock=balance_chain.clock(leg.clock[1].replace(hour=0, minute=0, second=0)), to_second=False)
                 for leg in legs]
        assert account_identity.copies(dated, dated).status == "open"


def _employee(years, *, named=True):
    """An account that is only paid and debited by batches: a wage raised every year, twelve fixed
    deductions, a yearly bonus and the interest of each quarter."""
    rows = []
    for month in range(12 * years):
        at = datetime(2016 + month // 12, month % 12 + 1, 5, 2)
        rows.append((at.replace(minute=30, second=11), "SYN-EMPLOYER", 6000 + 350 * (month // 12), f"SYN-W-{month}"))
        rows += [(at.replace(day=6 + place, minute=place, second=3 * place), f"SYN-BILLER-{place}", -amount, f"SYN-D-{month}-{place}")
                 for place, amount in enumerate((199, 58, 30, 300, 120, 15, 1200, 77, 41, 260, 9, 88))]
        if month % 12 == 11:
            rows.append((at.replace(day=20, second=40), "SYN-EMPLOYER", 9000 + 500 * (month // 12), f"SYN-B-{month}"))
        if month % 3 == 2:
            rows.append((at.replace(day=21, second=59), "SYN-INTEREST" if named else "", f"{4 + month}.{37 * month % 100:02d}",
                         f"SYN-I-{month}"))
    return _legs(rows)


def test_two_employees_paid_and_debited_by_the_same_batches_are_two_ledgers():
    """Equal wages, equal deductions and so equal interest, row for row over years, under equal batch numbers:
    many rows, times, balances and several parties, but a few amounts of each. They stay two ledgers."""
    for years in (1, 3, 6, 12):
        for named in (True, False):
            legs = _employee(years, named=named)
            found = account_identity.copies(legs, legs)
            assert found.status == "open" and found.shared == len(legs) >= 100, found
            bare = [leg._replace(serial=None) for leg in legs]
            assert account_identity.copies(bare, bare).status == "open"


def _swept(days, payers):
    """Money another of ``payers`` pays in each morning, a sum of its own every day, sent on whole in the
    evening to one account."""
    rows = []
    for day in range(days):
        at = START + timedelta(days=day)
        rows += [(at.replace(hour=9, second=5), f"SYN-PAYER-{day % payers}", 1000 + 17 * day, f"SYN-IN-{day:04d}"),
                 (at.replace(hour=17, second=9), "SYN-POOL", -1000 - 17 * day, f"SYN-OUT-{day:04d}")]
    return _legs(rows)


def _borrower(years):
    """A wage that differs from month to month, a loan repaid by equal principal, two fixed deductions and
    the interest of each quarter."""
    rows, balance = [], Decimal(0)
    for month in range(12 * years):
        at = datetime(2016 + month // 12, month % 12 + 1, 10, 9, 0, 5)
        interest = (Decimal(240000 - 2000 * month) * Decimal("0.0035")).quantize(Decimal("0.01"))
        moves = [(at, "SYN-EMPLOYER", Decimal(9000 + 37 * (month % 11) + month)),
                 (at.replace(day=15, second=1), "SYN-LENDER", -2000 - interest),
                 (at.replace(day=16, second=2), "SYN-FUND", Decimal(-500)), (at.replace(day=17, second=2), "SYN-UNION", Decimal(-20))]
        balance += sum(amount for _, _, amount in moves)
        if month % 3 == 2:
            moves.append((at.replace(day=21, second=3), "SYN-INTEREST", (balance * Decimal("0.0005")).quantize(Decimal("0.01"))))
            balance += moves[-1][2]
        rows += [(stamp, party, amount, f"SYN-B-{month}-{place}") for place, (stamp, party, amount) in enumerate(moves)]
    return _legs(rows)


def _collects(count, payers):
    """Receipts alone, each of its own amount."""
    return _legs([(START + timedelta(days=30 * number, seconds=number), f"SYN-PAYER-{number % payers}", 1000 + 137 * number,
                   f"SYN-C-{number}") for number in range(count)])


def _shared_out(days, own=0, label="X"):
    """Three platforms split each order between two shops at all hours, and each receipt is sent on at once
    to one account; a monthly fee is taken on top. ``own`` further receipts, sent on alike, are the shop's alone."""
    rows = []
    for number in range(4 * days):
        at = START.replace(hour=0) + timedelta(hours=6 * number + number // 4 % 6, seconds=number % 50)
        rows += [(at, f"SYN-PLATFORM-{number % 3}", 30 + 7 * number, f"SYN-IN-{number}"),
                 (at + timedelta(seconds=1), "SYN-POOL", -30 - 7 * number, f"SYN-OUT-{number}")]
        if number % 120 == 119:
            rows.append((at + timedelta(minutes=5), "SYN-FEE", -15, f"SYN-F-{number}"))
    for number in range(own):
        at = START.replace(hour=0) + timedelta(hours=11 * number + 1, minutes=10 + (7 if label == "X" else 21), seconds=number % 50)
        amount = 20 + 3 * number + (label == "X")
        rows += [(at, f"SYN-GUEST-{label}-{number}", amount, f"SYN-{label}-IN-{number}"),
                 (at + timedelta(seconds=1), "SYN-POOL", -amount, f"SYN-{label}-OUT-{number}")]
    return _legs([(START.replace(hour=0) - timedelta(days=1), "SYN-OWNER", 5000, "SYN-FIRST1"), *sorted(rows)])


@pytest.mark.parametrize("days,own", [(60, 0), (60, 5), (60, 100), (200, 300)])
@pytest.mark.parametrize("written", ["numbered", "bare", "renumbered"])
def test_two_shops_whose_receipts_are_sent_on_at_once_are_two(days, own, written):
    """Review of 2026-12-24, third round: a sweep at once pays one account at every hour of the day as a holder
    pays a shop, and what each shop took alone goes out as it came, so it fits the chain of the other as well."""
    ours, theirs = _shared_out(days, own), _shared_out(days, own, "Y")
    if written != "numbered":
        ours, theirs = ([leg._replace(serial=f"{side}-{number}" if written == "renumbered" else None)
                         for number, leg in enumerate(legs)] for side, legs in (("A", ours), ("B", theirs)))
    for sourced in (False, True):
        assert account_identity.copies(ours, theirs, sourced=sourced).status == "open"


def _swept_hourly(days, platforms, own, label="X"):
    """The two shops of ``_shared_out`` whose takings of an hour are sent on together at its end, in opening
    hours; the ``own`` guests of each come at night."""
    rows = []
    for day in range(days):
        for hour in range(8, 21):
            at, taken = START.replace(hour=0) + timedelta(days=day, hours=hour), 0
            for turn in range(1 + (day + hour) % 3):
                number = 40 * day + 3 * hour + turn
                amount = 20 + 7 * number % 1999
                taken += amount
                rows.append((at + timedelta(minutes=9 + 13 * turn, seconds=number % 50), f"SYN-PLATFORM-{number % platforms}", amount,
                             f"SYN-IN-{day}-{hour}-{turn}"))
            rows.append((at + timedelta(minutes=55), "SYN-POOL", -taken, f"SYN-OUT-{day}-{hour}"))
        if day % 30 == 29:
            rows.append((at + timedelta(minutes=57), "SYN-FEE", -15, f"SYN-F-{day}"))
    for number in range(own):
        at = START.replace(hour=0) + timedelta(days=(5 * number + 2 + (label == "Y")) % days, hours=number % 6, minutes=7 + 2 * (label == "Y"))
        amount = 31 + 3 * number + (label == "X")
        rows += [(at, f"SYN-GUEST-{label}-{number}", amount, f"SYN-{label}-IN-{number}"),
                 (at + timedelta(minutes=20), "SYN-POOL", -amount, f"SYN-{label}-OUT-{number}")]
    return _legs([(START.replace(hour=0) - timedelta(days=1), "SYN-OWNER", 5000, "SYN-FIRST1"), *sorted(rows)])


@pytest.mark.parametrize("platforms,own", [(4, 1), (4, 4), (8, 8), (8, 30)])
@pytest.mark.parametrize("balances", [True, False])
def test_two_shops_swept_with_the_hour_that_have_guests_of_their_own_are_two(platforms, own, balances):
    """Review of 2026-12-24, fourth round: within the hour the balance does carry. What tells the shops apart is
    money each took in and sent on alone: a row left out of an export would break its balance, this breaks
    none. A third export of the common rows does not bring the two together (test_ledger_identity_copies)."""
    ours, theirs = _swept_hourly(60, platforms, own), _swept_hourly(60, platforms, own, "Y")
    if not balances:
        theirs = [leg._replace(balance=None) for leg in theirs]
    found = account_identity.copies(ours, theirs, sourced=True)
    assert found.status == "open" and found.parted and found[3:5] == (2 * own, 2 * own), found


def _drifting(years):
    """``_borrower`` whose debits are taken at another hour of the day each month."""
    legs = [(leg.clock[1] if leg.direction > 0 else leg.clock[1].replace(hour=(7 * number) % 24), leg.counter,
             leg.direction * leg.amount, leg.serial) for number, leg in enumerate(_borrower(years))]
    return _legs(sorted(legs))


@pytest.mark.parametrize("legs", [_swept(100, 4), _swept(300, 12), _borrower(3), _borrower(10), _collects(20, 8), _collects(240, 12),
                                  _shared_out(120), _drifting(10)],
                         ids=["swept", "swept_many", "borrower", "borrower_long", "collects", "collects_long", "shared_out",
                              "drifting"])
def test_sums_that_differ_every_time_do_not_make_two_batch_accounts_one(legs):
    """Review of 2026-12-24, second round: payers whose batches differ in amount from day to day or month to
    month gave two accounts as many rows, times and amounts alike as the bars asked. What such accounts lack
    is dealings of their own both ways with several others. Equal numbers, numbers of their own, none, and a
    balance left out of one export or both are read alike."""
    def written(serial=None, balances=True):
        return [leg._replace(serial=serial and serial.format(number), balance=leg.balance if balances else None)
                for number, leg in enumerate(legs)]

    for ours, theirs in ((legs, legs), (written("SYN-Q-{:05d}"), legs), (written(), written()), (legs, written("", False)),
                         (written(balances=False), written(balances=False))):
        for sourced in (False, True):
            assert account_identity.copies(ours, theirs, sourced=sourced).status == "open"


def _personal(count, people=3):
    """A holder who pays in shops through two wallets at all hours, and deals now and then with ``people``."""
    rows, at = [], START
    for number in range(count):
        at += timedelta(minutes=20 + 61 * (number % 17), seconds=number % 60)
        party = "SYN-WALLET-A" if number % 2 else "SYN-WALLET-B" if number % 3 else f"SYN-PERSON-{number // 6 % people}"
        amount = Decimal(300 + number * 7919 % 29989) / 100
        rows.append((at, party, amount * 40 if number % 12 == 6 or number % 40 == 1 else -amount, f"SYN-P-{number:04d}"))
    return _legs(rows)


def test_a_holder_who_pays_through_two_wallets_has_dealings_enough():
    """Review of 2026-12-24, second round: most rows of a personal account name one of two payment companies. A
    batch keeps to its hour; these are paid at every hour of the day, which two holders do not do in one second."""
    for count in (200, 1000):
        legs = _personal(count)
        assert len({leg.counter for leg in legs}) == 5
        assert account_identity.copies(legs, legs).status == "same"
        other = [leg._replace(serial=f"SYN-Q-{number}", counter="" if number % 20 == 3 else leg.counter)
                 for number, leg in enumerate(legs)]
        found = account_identity.copies(legs, other, sourced=True)
        assert found.status == "same" and found.renumbered and len(found.paired) == count
        # The same payments, one a day and each party at an hour of its own: a company may pay a few people so from two
        # accounts funded alike, so two files prove no one book by them (ruling of 2026-12-29).
        fixed = [leg._replace(clock=balance_chain.clock(leg.clock[1].replace(hour=len(leg.counter) % 7, minute=0) + timedelta(days=number)))
                 for number, leg in enumerate(legs)]
        assert account_identity.copies(fixed, fixed).status == "open"


def test_a_long_book_whose_two_exports_leave_the_balances_out_is_one_ledger():
    """No balance on either side leaves what a balance that never moves leaves: the rows, and the same bar."""
    book = [leg._replace(balance=None) for leg in _flat(240)]
    found = account_identity.copies(book, book)
    assert found.status == "same" and found.detail.endswith(" bar=flat") and len(found.paired) == 240
    assert account_identity.copies(book[:190], book).status == "open"


@pytest.mark.parametrize("blank", ["both", "one"])
def test_exports_without_balances_that_start_and_end_apart_are_one_ledger(blank):
    """Review of 2026-12-24, third round: one export begins earlier, the other ends later, and nobody states a
    row alone over the days both cover. The rows alike keep the two ends apart though they show no balance."""
    book = [leg._replace(serial=None) for leg in _export(_busy(400), counter=lambda number: f"SYN-PARTY-{number % 9}")]
    bare = [leg._replace(balance=None) for leg in book]
    ours, theirs = (bare if blank == "both" else book)[:330], bare[70:]
    found = account_identity.copies(ours, theirs)
    assert found.status == "same" and found[3:5] == (0, 0) and found.detail.endswith(" bar=flat")
    # A row the first alone states in between, and it states no more after: a row left out of the other.
    assert account_identity.copies(ours, theirs[:50] + theirs[51:]).status == "same"
    # Rows of its own at the end that the other, which goes on, has not: without a balance nothing shows
    # whether it takes them up.
    assert account_identity.copies(ours, theirs[:257] + theirs[260:]).status == "open"


@pytest.mark.parametrize("serial", ["SYN-L-{:03d}", "SYN-Q-{:03d}", None])
def test_two_books_alike_until_a_day_and_each_its_own_after_are_two(serial):
    """Review of 2026-12-24: two hundred rows alike, then three of each side alone on balances that never meet
    again. So few rows alone hid that no one book holds them. Rows each export leaves out of one book do meet."""
    rows = _busy(200)
    end = Decimal(rows[-1][1])

    def tail(moves, hour):
        found, balance = [], end
        for day, amount in enumerate(moves):
            balance += amount
            found.append(Leg(f"SYN-{hour}-{day}", balance_chain.clock(START + timedelta(days=200 + day, hours=hour)),
                             1 if amount > 0 else -1, abs(Decimal(amount)), balance, "CNY", f"SYN-TAIL-{hour}-{day}"))
        return found

    ours, theirs = _export(rows), _export(rows, serial=serial)
    assert account_identity.copies(ours, theirs, sourced=True).status == "same"
    parted = account_identity.copies(ours + tail((50000, 30000, 11), 1), theirs + tail((-900, -800, -12), 3), sourced=True)
    assert parted.status == "open" and parted.shared in (0, 200)
    # The first export lacks rows 60 and 61, the second 62 and 63: one book holds all four in their order.
    ours, theirs = ours[:60] + ours[62:], theirs[:62] + theirs[64:]
    found = account_identity.copies(ours, theirs, sourced=True)
    assert found[0] == "same" and found[3:5] == (2, 2)


@pytest.mark.parametrize("own", [3, 60])
@pytest.mark.parametrize("numbers", ["alike", "otherwise", "none"])
def test_two_books_whose_own_rows_do_not_overlap_in_time_are_two(monkeypatch, own, numbers):
    """Review of 2026-12-24, second round: one account goes its own way first and the other only after the
    first has stopped, so that over the days both cover one alone holds rows of its own, however many. The
    next row of the other does not take them up. So before the rows alike, and so for the chain alone."""
    alike = _export(_busy(200), start=START + timedelta(days=200))
    opening, end = account_identity._before(alike[0]), alike[-1].balance

    def tail(first, step, balance, label, ahead):
        """``own`` rows a day apart from day ``first``; before the rows alike they lead up to ``balance``."""
        moves = [step + (number if step > 0 else -number) for number in range(own)]
        balance -= 0 if ahead else sum(moves)
        found = []
        for number, amount in enumerate(moves):
            balance += amount
            found.append(Leg(f"SYN-{label}-{number}", balance_chain.clock(START + timedelta(days=first + number, hours=1)),
                             1 if amount > 0 else -1, Decimal(abs(amount)), balance, "CNY", f"SYN-{label}-{number % 7}"))
        return found

    def written(legs, label):
        if numbers == "alike":
            return legs
        return [leg._replace(serial=f"{label}{number}" if numbers == "otherwise" else None) for number, leg in enumerate(legs)]

    pairs = [(written(alike + tail(400, 1000, end, "X", True), "A"), written(alike + tail(405 + own, -90, end, "Y", True), "B")),
             (written(tail(199 - own, 500, opening, "X", False) + alike, "A"),
              written(tail(190 - 2 * own, 900, opening, "Y", False) + alike, "B"))]
    # What is one book: an export that ends early, and one that also lacks the last rows of the other.
    book = _export(_busy(200))
    whole = [(book[:150], book), (book[:150], book[:147] + book[150:]), (book[50:], book[:180])]
    for block in (False, True):
        if block:
            monkeypatch.setattr(account_identity, "_whole", lambda *_: (None, "", None))
        for ours, theirs in pairs:
            for sides in ((ours, theirs), (theirs, ours)):
                found = account_identity.copies(*sides)
                assert found.status == "open" and (found.parted or numbers == "otherwise"), found
        for ours, theirs in whole:
            assert account_identity.copies(ours, theirs).status == "same"


def test_two_currencies_numbered_otherwise_are_two_numberings():
    """Each currency of the two exports is one book under numbers of its own, and the pair says so."""
    ours, theirs = ([leg._replace(currency=unit, serial=f"{own}-{unit}-{number}") for unit in ("CNY", "USD")
                     for number, leg in enumerate(_export(_busy(60)))] for own in ("SYN-A", "SYN-B"))
    found = account_identity.copies(ours, theirs, sourced=True)
    assert found.status == "same" and found.renumbered and len(found.paired) == 120


def test_a_shorter_book_needs_more_parties_and_hardly_an_amount_twice():
    """Twenty rows of ten counterparties, each amount its own, lying whole in the longer book, are one
    ledger, and so are twenty of five counterparties paid at every hour of the day (ruling of 2026-12-29: once a day, a
    company may pay as few from two accounts). Nineteen, or two books that each state a row the other lacks, stay open."""
    def short(count, parties=10, **how):
        return _export(_busy(count), counter=lambda number: f"SYN-PARTY-{number % parties}", **how)

    longer = short(40)
    found = account_identity.copies(longer[8:28], longer)
    assert found[:5] == ("same", None, 20, 0, 0) and found.detail.endswith(" bar=short")
    assert account_identity.copies(longer[8:27], longer)[:2] == ("open", "copy_short_rows")
    few, daily = short(40, parties=5, step=timedelta(hours=5, seconds=7)), short(40, parties=5)
    assert account_identity.copies(few[8:28], few)[:2] == ("same", None)
    assert account_identity.copies(daily[8:28], daily)[:2] == ("open", "copy_short_rows")
    own = longer[7:15] + longer[16:28] + [longer[27]._replace(clock=balance_chain.clock(longer[27].clock[1] + timedelta(seconds=5)), serial="SYN-OWN")]
    assert account_identity.copies(own, longer).status == "open"


def _flat(count, parties=8):
    """A busy ledger whose balance column never moves and whose rows have no serial."""
    return [leg._replace(balance=Decimal(0), serial=None, amount=Decimal(20 + 3 * number))
            for number, leg in enumerate(_export(_busy(count), counter=lambda number: f"SYN-PARTY-{number % parties}",
                                                 step=timedelta(hours=7, seconds=11)))]


def test_a_balance_that_never_moves_needs_a_longer_book():
    """Two numbers of a real case print one balance on every row and no serial: the rows are all there is."""
    found = account_identity.copies(_flat(220), _flat(220))
    assert found[:5] == ("same", None, 220, 0, 0) and found.detail.endswith(" bar=flat")
    assert account_identity.copies(_flat(199), _flat(199))[:2] == ("open", "copy_short_balances")
    assert account_identity.copies(_flat(220, parties=4), _flat(220, parties=4)).status == "open"


def test_what_one_export_leaves_blank_contradicts_nothing():
    """No serial in one export, no counterparty on some of its rows, no balance on others: one ledger, and
    each such posting is taken with its fuller writing. The same cells written otherwise refuse it."""
    full = _export(_busy(80))
    bare = [leg._replace(serial=None, counter="" if number % 9 == 4 else leg.counter,
                         balance=None if number % 20 == 7 else leg.balance) for number, leg in enumerate(full)]
    for left, right in ((full, bare), (bare, full)):
        found = account_identity.copies(left, right)
        assert found[:5] == ("same", None, 0, 0, 0) and len(found.paired) == 80
        assert {one.posting().clock == other.posting().clock for one, other, _ in found.paired} == {True}
    for change in ({"counter": "SYN-OTHER"}, {"balance": Decimal(7)}, {"serial": "SYN-OTHER1"}):
        other = [leg._replace(**change) if number == 33 else leg for number, leg in enumerate(full)]
        found = account_identity.copies([leg._replace(serial=None) for leg in full] if "serial" not in change else full,
                                        [leg._replace(serial=None) for leg in other] if "serial" not in change else other)
        assert found.status == "open", change


def test_an_export_without_balances_needs_a_longer_book():
    """One export has no balance column: nothing contradicts, but only the rows speak."""
    def bare(count):
        return [leg._replace(balance=None) for leg in _flat(count)]
    found = account_identity.copies(_flat(220), bare(220))
    assert found[:5] == ("same", None, 0, 0, 0) and len(found.paired) == 220 and found.detail.endswith(" bar=flat")
    assert account_identity.copies(_flat(199), bare(199)).status == "open"
    varied = _export(_busy(60))
    assert account_identity.copies(varied, [leg._replace(balance=None) for leg in varied]).status == "open"


def test_a_few_rows_of_one_export_alone_stay_their_own():
    """One row in a hundred only one of the two states, on either side: one ledger, and those rows stand
    as postings of one export. One in twenty is no stray row."""
    def lacking(rows, phase, every):
        return [leg for number, leg in enumerate(rows) if number % every != phase]

    legs = [leg._replace(serial=None) for leg in _export(_busy(200))]
    # Balances printed by the batch rather than the row: no chain takes the rows together.
    legs = [leg._replace(balance=leg.balance + number % 7) for number, leg in enumerate(legs)]
    assert _copies(lacking(legs, 3, 100), lacking(legs, 60, 100)) == ("same", None, 196, 2, 2)
    assert account_identity.copies(lacking(legs, 3, 20), lacking(legs, 11, 20)).status == "open"


def test_the_rows_of_a_batch_the_exports_do_not_hold_alike_count_for_nothing():
    """A number on several rows is one batch: held in part by one export, none of its rows supports the pair."""
    legs = [leg._replace(serial=f"SYN-BATCH-{number // 10}") for number, leg in enumerate(_export(_busy(60)))]
    assert account_identity.copies(legs, legs).status == "same"
    torn = [leg for number, leg in enumerate(legs) if number % 10 != 5 or number >= 20]
    found = account_identity.copies(legs, torn)
    assert " rows=40 " in found.detail.split(" book")[1] and found.shared == 58


def test_an_export_of_a_shorter_period_is_one_ledger_with_the_longer():
    """One export covers a part of the other's days, the rows of those days alike."""
    legs = _export(_busy(120))
    assert account_identity.copies(legs[10:70], legs)[:5] == ("same", None, 60, 0, 0)


def test_equal_serials_alone_join_no_short_books():
    """Twelve rows alike, each under a number of its own, however long the numbers: a batch number stands
    on each account the batch pays or debits, so the numbers lower no bar (review of 2026-12-24)."""
    rows = _busy(12)
    for serial in (None, "{}", "{:08d}", "SYN-L-{:03d}"):
        assert _twice(rows, serial=serial)[:2] == ("open", "copy_short_rows")


def test_two_ledgers_paid_alike_whose_debits_differ_are_not_joined():
    """One payer credits two accounts alike, row for row; each pays out under its own serials."""
    for count in (12, 60, 240):
        rows = _busy(count)
        theirs = [leg._replace(serial="SYN-M-" + leg.serial) if leg.direction < 0 else leg for leg in _export(rows)]
        assert account_identity.copies(_export(rows), theirs)[0] == "open"


def test_a_transfer_the_other_export_shows_no_trace_of_is_no_transfer_between_two():
    """A real pair of numbers with 18,724 rows alike: one export alone holds money received and passed on in
    the same second to the other number, and the other export's balance runs past that second without it.
    Had the money reached that ledger, its balance would have moved. A receipt there, a balance that does
    not run past, or an instant that export does not cover leaves the transfer standing."""
    legs = _export(_busy(20))
    slots = {(leg.clock, leg.amount, leg.balance, leg.direction) for leg in legs}
    at, amount = START + timedelta(days=9, hours=3), Decimal("700.00")
    balance = legs[9].balance
    alone = {(balance_chain.clock(at), amount, balance + amount, 1), (balance_chain.clock(at), amount, balance, -1)}
    record = [(X, at, False, amount, balance, -1)]

    def moved(theirs, records=record, ours=frozenset(slots | alone)):
        return account_identity.transfers_apart(records, {X: ours, Y: theirs}, {}, X, Y,
                                                lambda key: account_identity._Running(theirs if key == Y else ours))

    assert moved(slots) == 0
    # The other ledger received it: on its own balance, or the day after.
    receipt = (balance_chain.clock(at + timedelta(seconds=2)), amount, Decimal(900), 1)
    assert moved(slots | {receipt}) == 1
    assert moved(slots | {(balance_chain.clock(at + timedelta(hours=20)), *receipt[1:])}) == 1
    # Its balance has a gap there: a receipt may be what it leaves out.
    assert moved({slot for slot in slots if slot[0] != legs[10].clock}) == 1
    # Nothing is known of it before its first row and after its last.
    late = START + timedelta(days=90)
    assert moved(slots, [(X, late, False, amount, balance, -1)]) == 1
    # Both name the other for the amount, days apart: a transfer between banks over a holiday. So does a
    # receipt that names nobody within the days a transfer takes.
    days = (balance_chain.clock(at + timedelta(days=20)), amount, Decimal(900), 1)
    assert moved(slots | {days}) == 0
    assert moved(slots | {days}, [*record, (Y, days[0][1], False, amount, Decimal(900), 1)]) == 2
    assert moved(slots | {(balance_chain.clock(at + timedelta(days=8)), *receipt[1:])}) == 1
    # A balance column that never moves shows nothing.
    assert moved({(clock, sum_, Decimal(0), way) for clock, sum_, _, way in slots}) == 1
