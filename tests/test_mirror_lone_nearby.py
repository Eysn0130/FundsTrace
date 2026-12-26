"""A 120-second pair with a lone record of its relation nearby waits (advisor ruling of 2026-12-16, v32).

The shape of a real case (counts only): B's clock runs behind A's by more than the window, so each receipt
is booked before its payment by more than 120 seconds. Of two transfers of 100.00 a few minutes apart, the
first payment and the second receipt meet within 120 seconds and both ledgers close around them; the other
two records are left alone a few minutes either side, just outside the span the closure reads. Folding that
pair counts the money right and the transfers wrong by one place (the real case: one place off, one fold
short).
Expected values are worked from the rows: four bookends of 1.00 and four records of 100.00.
"""
import pytest

from app import mirror_pairs
from test_cross_source_support import register
from test_mirror_second_review import A, B, Z, book, row, state


def _books(transfers):
    """[(paid, received)] clocks of 2041-01-03 (None: not booked); bookends close both ledgers."""
    payments = sorted(paid for paid, _ in transfers if paid)
    receipts = sorted(received for _, received in transfers if received)
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, 999)]
    a += [row(f"2041-01-03 {clock}", A, B, "借", 100, 899 - 100 * index) for index, clock in enumerate(payments)]
    a.append(row("2041-01-06 09:00:00", A, Z, "借", 1, 998 - 100 * len(payments)))
    b = [row("2041-01-01 09:00:00", B, Z, "贷", 1, 501)]
    b += [row(f"2041-01-03 {clock}", B, A, "贷", 100, 601 + 100 * index) for index, clock in enumerate(receipts)]
    b.append(row("2041-01-06 09:00:00", B, Z, "贷", 1, 502 + 100 * len(receipts)))
    return [book("a.csv", a), book("b.csv", b)]


def test_a_pair_between_two_lone_records_waits_with_them(client, make_case):
    # P1 10:00:00, P2 10:02:30; R1 09:56:30, R2 09:58:51 (truth: P1-R1, P2-R2, about 3.5 minutes apart).
    # Only P1 and R2 meet within 120 seconds; before v32 they folded. R1 and P2 are alone within ten
    # minutes: the four wait as one group. 8 records, 404.00, one dot.
    cid = make_case("SYN lone records beside a pair")
    for item in _books([("10:00:00", "09:56:30"), ("10:02:30", "09:58:51")]):
        register(client, cid, item)
    assert state(client, cid) == (8, "404.00", 1)
    assert mirror_pairs.unproven_reasons(cid)["lone_nearby"] == 1


@pytest.mark.parametrize("transfers,expected", [
    # The same pair alone: one transfer, 5 records, 204.00.
    ([("10:00:00", "09:58:51")], (5, "104.00", 0)),
    # With a lone receipt eleven minutes away the two books disagree on what went between them: the three wait (v39).
    ([("10:00:00", "09:58:51"), (None, "09:47:51")], (7, "304.00", 1)),
])
def test_a_pair_folds_when_both_books_write_the_same_between_them(client, make_case, transfers, expected):
    cid = make_case("SYN pair without lone records")
    for item in _books(transfers):
        register(client, cid, item)
    assert state(client, cid) == expected


def test_a_same_day_pair_beside_a_120_second_pair_is_no_lone_record(client, make_case):
    # Advisor review of c85ce5b9: the step folds a pair with a date-only record by the same-day rule; those
    # records are folded, not lone. A pair at 23:55 and a pair the next day, whose payment writes only the
    # date (its day starts within ten minutes of the first pair): both fold. 6 records, 204.00, no dot.
    cid = make_case("SYN same-day pair beside a 120-second pair")
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, 999), row("2041-01-03 23:55:00", A, B, "借", 100, 899),
         row("2041-01-04", A, B, "借", 100, 799), row("2041-01-06 09:00:00", A, Z, "借", 1, 798)]
    b = [row("2041-01-01 09:00:00", B, Z, "贷", 1, 501), row("2041-01-03 23:55:03", B, A, "贷", 100, 601),
         row("2041-01-04 09:00:00", B, A, "贷", 100, 701), row("2041-01-06 09:00:00", B, Z, "贷", 1, 702)]
    for item in (book("a.csv", a), book("b.csv", b)):
        register(client, cid, item)
    assert state(client, cid) == (6, "204.00", 0)
    assert mirror_pairs.unproven_reasons(cid)["lone_nearby"] == 0


def _ledgers(payments, receipts, lost=()):
    """[(clock, serial)] of 100.00 on A's and B's ledgers, bookends of 1.00 closing both; the rows at the times in
    ``lost`` are in the balances only."""
    def ledger(own, peer, sign, entries, start):
        step = -100 if sign == "借" else 100
        rows = [row("2041-01-01 09:00:00", own, Z, sign, 1, start)]
        rows += [row(clock, own, peer, sign, 100, start + step * (index + 1), serial)
                 for index, (clock, serial) in enumerate(sorted(entries)) if clock[11:] not in lost]
        last = start + step * len(entries) + (-1 if sign == "借" else 1)
        return rows + [row("2041-01-06 09:00:00", own, Z, sign, 1, last)]
    return [book("a.csv", ledger(A, B, "借", payments, 999)), book("b.csv", ledger(B, A, "贷", receipts, 501))]



@pytest.mark.parametrize("pair,expected", [
    # P2 at 10:05 and R2 the next day write one serial; nothing else: the three-day rule folds them
    # (4 bookends + one transfer: 5 records, 104.00).
    (False, (5, "104.00", 0)),
    # With P1 10:00:00 and R1 10:00:03 beside them, P2 is a lone record nearby and that pair waits
    # (lone_nearby). Waiting, the pair still competes in the three-day rule: R1 is a second candidate for P2,
    # so P2 and R2 do not fold on their serial either, and all four wait as one group (8 records, 404.00).
    (True, (8, "404.00", 1)),
])
def test_the_waiting_pair_still_competes_in_the_three_day_rule(client, make_case, pair, expected):
    cid = make_case("SYN waiting pair competes")
    payments, receipts = [("2041-01-03 10:05:00", "SYN-SAME-77")], [("2041-01-04 10:05:00", "SYN-SAME-77")]
    if pair:
        payments.append(("2041-01-03 10:00:00", "SYN-P1"))
        receipts.append(("2041-01-03 10:00:03", "SYN-R1"))
    for item in _ledgers(payments, receipts):
        register(client, cid, item)
    assert state(client, cid) == expected
    assert mirror_pairs.unproven_reasons(cid)["lone_nearby"] == int(pair)


@pytest.mark.parametrize("lost,expected", [
    # Two transfers, each booked at B sixteen minutes late: P1 09:45, P2 10:00; R1 10:01, R2 10:16. P2 and R1 alone meet
    # within 120 seconds. Every row is there: the four wait as one group (4 bookends, 8 records, 404.00).
    ((), (8, "404.00", 1)),
    # A's book lacks P1 and B's lacks R2; the balances show it, far from the pair: 6 records, 204.00, the two wait.
    (("09:45:00", "10:16:00"), (6, "204.00", 1)),
    # Only B's lacks a row, so its balances do not close around R1: the three wait (4 bookends, 7 records, 304.00).
    (("10:16:00",), (7, "304.00", 1)),
])
def test_a_payment_and_the_receipt_of_an_earlier_one_do_not_fold(client, make_case, lost, expected):
    cid = make_case("SYN two late transfers")
    payments, receipts = ([(f"2041-01-03 {clock}", f"SYN-{clock}") for clock in clocks]
                          for clocks in (("09:45:00", "10:00:00"), ("10:01:00", "10:16:00")))
    for item in _ledgers(payments, receipts, lost):
        register(client, cid, item)
    assert state(client, cid) == expected
