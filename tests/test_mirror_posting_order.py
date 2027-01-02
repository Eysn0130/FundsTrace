"""A receipt is booked no earlier than its payment (axiom C, advisor ruling of 2026-12-16, mirror pairs v31).

The same serial proves one transfer only when the receipt may follow the payment: up to 30 seconds early when
both cells write the second, not a whole unit early when either writes only its minute or day. Expected
counts are worked from the rows: four bookends of 1.00 plus one or two records of 100.00.
"""
from datetime import datetime

import pytest

from app import db, mirror_pairs
from app.mirror_pairs import HOLDS, OPEN, VIOLATES, posting_order
from test_cross_source_support import register
from test_mirror_second_review import A, B, Z, book, gap_books, row, state


def _record(flow_id, clock, basis="unqualified"):
    stamp = datetime.fromisoformat(clock)
    return {"id": flow_id, "basis": basis, "trade_time": stamp, "trade_time_utc": stamp if basis == "utc" else None}


def _dated(days=(), minutes=()):
    dated = mirror_pairs._Dated(days)
    dated.minute = frozenset(minutes)
    return dated


@pytest.mark.parametrize("payer,payee,dated,expected", [
    # Both to the second: the receipt may stand up to 30 seconds before the payment.
    ("2041-03-02 10:00:00", "2041-03-02 10:00:00", _dated(), HOLDS),
    ("2041-03-02 10:00:00", "2041-03-02 09:59:30", _dated(), HOLDS),
    ("2041-03-02 10:00:00", "2041-03-02 09:59:29", _dated(), VIOLATES),
    ("2041-03-02 10:00:00", "2041-03-01 10:00:00", _dated(), VIOLATES),
    # The receipt's minute only: compared by minute, with no allowance.
    ("2041-03-02 10:00:45", "2041-03-02 10:00:00", _dated(minutes={2}), OPEN),
    ("2041-03-02 10:00:05", "2041-03-02 09:59:00", _dated(minutes={2}), VIOLATES),
    ("2041-03-02 10:00:05", "2041-03-02 10:01:00", _dated(minutes={2}), HOLDS),
    # The payment's minute only.
    ("2041-03-02 10:00:00", "2041-03-02 09:59:50", _dated(minutes={1}), VIOLATES),
    ("2041-03-02 10:00:00", "2041-03-02 10:00:59", _dated(minutes={1}), OPEN),
    # Date only, either side: the receipt's day may not precede the payment's; across midnight the earlier
    # day is a violation however close the clocks.
    ("2041-03-02 00:00:00", "2041-03-01 23:59:50", _dated(days={1}), VIOLATES),
    ("2041-03-02 00:00:10", "2041-03-01 00:00:00", _dated(days={2}), VIOLATES),
    ("2041-03-02 00:00:00", "2041-03-02 23:00:00", _dated(days={1}), OPEN),
    ("2041-03-02 00:00:00", "2041-03-03 00:00:00", _dated(days={1, 2}), HOLDS),
])
def test_posting_order(payer, payee, dated, expected):
    assert posting_order(_record(1, payer), _record(2, payee), dated) == expected


def test_records_of_different_time_bases_are_not_ordered():
    assert posting_order(_record(1, "2041-03-02 10:00:00", "utc"), _record(2, "2041-03-01 10:00:00"), _dated()) == OPEN


@pytest.mark.parametrize("payee_clock,expected", [
    ("2041-01-03 10:01:00", (5, "104.00", 0)),
    ("2041-01-03 09:59:35", (5, "104.00", 0)),
    # Sixty seconds early: within 120 seconds and both ledgers close, yet the number proves nothing and
    # the window waits with a dot (number_ahead).
    ("2041-01-03 09:59:00", (6, "204.00", 1)),
])
def test_a_number_proves_a_pair_only_when_the_receipt_may_follow_the_payment(client, make_case, payee_clock, expected):
    cid = make_case("SYN posting order in the window")
    for item in gap_books("", "", "SYN-S-0001", "SYN-S-0001", payee_clock):
        register(client, cid, item)
    assert state(client, cid) == expected


@pytest.mark.parametrize("payee_clock,expected", [
    ("2041-01-04 10:00:00", (5, "104.00", 0)),
    # The receipt a day before the payment: the three-day rule finds no number proof.
    ("2041-01-02 10:00:00", (6, "204.00", 1)),
])
def test_the_three_day_rule_reads_a_number_only_when_the_receipt_may_follow_the_payment(client, make_case, payee_clock,
                                                                                       expected):
    cid = make_case("SYN posting order across days")
    for item in gap_books("", "", "SYN-S-0001", "SYN-S-0001", payee_clock):
        register(client, cid, item)
    assert state(client, cid) == expected


def _reuse_books(*later):
    """gap_books' ledgers writing SYN-S-0001 on the transfer, plus B's later receipts from A writing it again."""
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, 999), row("2041-01-03 10:00:00", A, B, "借", 100, 899, "SYN-S-0001"),
         row("2041-01-06 09:00:00", A, Z, "借", 1, 898)]
    b = [row("2041-01-01 09:00:00", B, Z, "贷", 1, 501), row("2041-01-03 10:00:30", B, A, "贷", 100, 601, "SYN-S-0001"),
         row("2041-01-06 09:00:00", B, Z, "贷", 1, 602)]
    balance = 602
    for clock in later:
        balance += 100
        b.append(row(clock, B, A, "贷", 100, balance, "SYN-S-0001"))
    return [book("a.csv", a), book("b.csv", b)]


def test_the_same_serial_months_apart_is_two_payments(client, make_case):
    # One payment and one receipt writing the same serial, three months apart: beyond every window, no dot.
    cid = make_case("SYN serial months apart")
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, 999), row("2041-01-03 10:00:00", A, B, "借", 100, 899, "SYN-S-0001"),
         row("2041-01-06 09:00:00", A, Z, "借", 1, 898)]
    b = [row("2041-04-01 09:00:00", B, Z, "贷", 1, 501), row("2041-04-03 10:00:00", B, A, "贷", 100, 601, "SYN-S-0001"),
         row("2041-04-06 09:00:00", B, Z, "贷", 1, 602)]
    for item in (book("a.csv", a), book("b.csv", b)):
        register(client, cid, item)
    assert state(client, cid) == (6, "204.00", 0)
    assert mirror_pairs.reused_numbers(cid) == frozenset()


def test_a_serial_reused_outside_the_window_leaves_the_pair_inside_it_to_the_other_proofs(client, make_case):
    # B writes the serial again on a receipt three months later: in this case it is no serial. The pair of
    # 2041-01-03 still folds, by order with both ledgers closed, not by its number; the later receipt
    # counts on its own and is no reason to tell the pair apart. 7 records, one fold: 6, 204.00.
    cid = make_case("SYN serial reused after a pair")
    for item in _reuse_books("2041-04-03 10:00:00"):
        register(client, cid, item)
    assert state(client, cid) == (6, "204.00", 0)
    assert len(mirror_pairs.reused_numbers(cid)) == 2
    kinds, _ = mirror_pairs.proof_census(cid)
    assert {kind for kind, _, _ in kinds} == {"order_one"}


def test_a_reused_serial_proves_no_pair_across_days(client, make_case):
    # The receipt a day after the payment folds only by a number (three-day rule). Written again by B on a
    # receipt three months later, the serial is none: the two-day pair waits with a dot. 7 records: 7, 304.00.
    cid = make_case("SYN reused serial across days")
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, 999), row("2041-01-03 10:00:00", A, B, "借", 100, 899, "SYN-S-0001"),
         row("2041-01-06 09:00:00", A, Z, "借", 1, 898)]
    b = [row("2041-01-01 09:00:00", B, Z, "贷", 1, 501), row("2041-01-04 10:00:00", B, A, "贷", 100, 601, "SYN-S-0001"),
         row("2041-01-06 09:00:00", B, Z, "贷", 1, 602), row("2041-04-03 10:00:00", B, A, "贷", 100, 702, "SYN-S-0001")]
    for item in (book("a.csv", a), book("b.csv", b)):
        register(client, cid, item)
    assert state(client, cid) == (7, "304.00", 1)


def test_two_exports_of_one_posting_are_no_reuse(client, make_case):
    # B's statement exported twice: the copies agree in every fact, so the serial names one posting.
    cid = make_case("SYN one posting exported twice")
    first, second = _reuse_books()
    for item in (first, second, ("b-again.csv", second[1])):
        register(client, cid, item)
    assert mirror_pairs.reused_numbers(cid) == frozenset()


def test_asked_of_a_few_records_the_answer_is_that_of_the_whole_case(client, make_case):
    # One pair shown reads only the numbers its records write, and only its records, however far apart they lie.
    cid = make_case("SYN serial reused, asked of a few")
    for item in _reuse_books("2041-04-03 10:00:00"):
        register(client, cid, item)
    ids = [item["id"] for item in db.q_raw("select id from flows where case_id=? order by id", [cid])]
    whole = mirror_pairs.reused_numbers(cid)
    assert len(whole) == 2
    for flow_id in ids:
        assert mirror_pairs.reused_numbers(cid, flow_ids={flow_id}) & {flow_id} == whole & {flow_id}
    assert mirror_pairs.reused_numbers(cid, flow_ids=set(ids)) == whole
    rows = mirror_pairs._member_rows(cid, {ids[0], ids[-1]})
    assert set(rows) == {ids[0], ids[-1]} and rows[ids[0]] == mirror_pairs._member_rows(cid, ids)[ids[0]]
