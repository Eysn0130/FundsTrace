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
    # A lone receipt eleven minutes away is no competitor: the pair folds, the receipt counts on its own.
    ([("10:00:00", "09:58:51"), (None, "09:47:51")], (6, "204.00", 0)),
])
def test_a_pair_without_a_lone_record_nearby_folds(client, make_case, transfers, expected):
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
