"""Two rows under one bank number a second apart, one of them the first or the last of its book (v74).

A pays B 43 at 10:00:00; B's book has it at 10:00:01. The neighbour a row at the edge of its book has not is no objection. Where one
book ends with the payment and the other begins with the receipt, only a number that is plainly given once proves the pair: of two
transfers under one number each book might hold one half.
"""
import pytest

from test_cross_source_support import register
from test_mirror_mutual import A, B, C, HEAD, OTHER, _rules
from test_mirror_same_number import _case, _row
from test_mirror_second_review import book

ONCE, LATER = "7390T4155281", "2041-03-15 10:00:01"


def _paid(number="SYN-Z005", **more):
    return _row(A, B, -1, balance="957.00", number=number, **more)


def _got(number="SYN-Z005", clock=LATER, **more):
    return _row(B, A, 1, clock, balance="43.00", number=number, **more)


def _named(row, at, name):
    return [*row[:at], name, *row[at + 1:]]


def _given(row, number):
    return [*row[:NUMBER], number, *row[NUMBER + 1:]]


OWN, PEER, NUMBER = 2, 4, 9  # The cells of the two names and of the number.
A_BEFORE = _row(A, OTHER, 1, "2041-03-14 09:00:00", "500.00", "1000.00", "SYN-Z001")
A_AFTER = _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "950.00", "SYN-Z006")
B_BEFORE = _row(B, OTHER, -1, "2041-03-14 11:00:00", "4.00", "0.00", "SYN-Z010")
B_AFTER = _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "40.00", "SYN-Z009")
WHOLE_A, WHOLE_B = [A_BEFORE, _paid(), A_AFTER], [B_BEFORE, _got(), B_AFTER]


@pytest.mark.parametrize("ours,theirs", [
    (WHOLE_A, WHOLE_B),
    (WHOLE_A, WHOLE_B[1:]), (WHOLE_A, WHOLE_B[:2]), (WHOLE_A[1:], WHOLE_B), (WHOLE_A[:2], WHOLE_B),
    # One row writes no name of the other end.
    (WHOLE_A, [_named(_got(), PEER, ""), B_AFTER]),
    # The fee of the transfer bears its number.
    ([A_BEFORE, _paid(), _row(A, OTHER, -1, "2041-03-15 10:00:30", "0.50", "956.50"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "949.50", "SYN-Z006")],
     WHOLE_B[1:]),
    # Both books begin with the transfer, or end with it; or one holds nothing else.
    (WHOLE_A[1:], WHOLE_B[1:]), (WHOLE_A[:2], WHOLE_B[:2]), (WHOLE_A, [_got()]),
    # The payer's book ends with it and the payee's begins, or the reverse; or each holds nothing else.
    ([A_BEFORE, _paid(ONCE)], [_got(ONCE), B_AFTER]), ([_paid(ONCE), A_AFTER], [B_BEFORE, _got(ONCE)]), ([_paid(ONCE)], [_got(ONCE)]),
], ids=["inside", "receipt-first", "receipt-last", "payment-first", "payment-last", "no-name", "fee", "both-first", "both-last", "one-row",
        "passed-on", "the-reverse", "two-rows"])
def test_a_row_at_the_edge_of_its_book_is_one_transfer_with_the_other(client, make_case, ours, theirs):
    assert len(_rules(_case(client, make_case, ours, theirs))) == 1


@pytest.mark.parametrize("ours,theirs,others", [
    # The number and the amount once more in either book, days later or as money coming back.
    ([*WHOLE_A, _row(A, B, -1, "2041-03-17 10:00:00", balance="907.00", number="SYN-Z005")], WHOLE_B[1:], ()),
    (WHOLE_A, [_got(), B_AFTER, _row(B, A, -1, "2041-03-16 12:00:00", "43.00", "-3.00", "SYN-Z005")], ()),
    # The number on a larger row, on a smaller one hours later, or in a third book; both books write one on every row; or each counts its own rows.
    ([A_BEFORE, _paid(), _row(A, OTHER, -1, "2041-03-15 10:00:30", "50.00", "907.00")], WHOLE_B[1:], ()),
    ([A_BEFORE, _paid(), _row(A, OTHER, -1, "2041-03-15 15:00:00", "0.50", "956.50"), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "949.50", "SYN-Z006")], WHOLE_B[1:], ()),
    (WHOLE_A, WHOLE_B[1:], ([_row(C, OTHER, -1, "2041-03-20 09:00:00", "0.50")],)),
    ([_given(row, "SYNFILL999999") for row in WHOLE_A], [_given(row, "SYNFILL999999") for row in WHOLE_B[1:]], ()),
    (WHOLE_A, [_got(), _given(B_AFTER, "SYN-Z006")], ()),
    # Both books count their rows, and begin with the transfer.
    ([_given(row, f"SYN-W2-{n}") for n, row in enumerate(WHOLE_A[1:])], [_given(row, f"SYN-W2-{n}") for n, row in enumerate(WHOLE_B[1:])], ()),
    # The book at whose edge the row stands does not follow its balances; or another row of that very second stands there.
    (WHOLE_A, [_got(), _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "35.00", "SYN-Z009")], ()),
    (WHOLE_A, [_got(), _row(B, OTHER, 1, LATER, "6.00", "49.00", "SYN-Z011"), _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "46.00", "SYN-Z009")], ()),
    # Nor does the book that goes on on both sides; or a balance is missing at the edge.
    ([_row(A, OTHER, 1, "2041-03-14 09:00:00", "500.00", "1100.00", "SYN-Z001"), *WHOLE_A[1:]], WHOLE_B[1:], ()),
    (WHOLE_A, [[*_got()[:7], "", *_got()[8:]], B_AFTER], ()),
    # The receipt names somebody else as the payer.
    (WHOLE_A, [_named(_got(), PEER, "欧阳戊己"), B_AFTER], ()),
    # Both books begin with it, or one holds nothing else, and a name is missing.
    (WHOLE_A[1:], [_named(_got(), PEER, ""), B_AFTER], ()), (WHOLE_A, [_named(_got(), PEER, "")], ()),
    # Three equal transfers under one number: A's book ends after the second, B's begins with the second or the third.
    ([A_BEFORE, _paid(ONCE), _row(A, B, -1, "2041-03-15 10:00:20", balance="914.00", number=ONCE)],
     [_got(ONCE, "2041-03-15 10:00:21"), _row(B, A, 1, "2041-03-15 10:00:41", balance="86.00", number=ONCE)], ()),
    # One book ends with the payment, the other begins with the receipt, and
    # the number is short, only a day and a count, or one of the book's own running numbers;
    ([A_BEFORE, _paid()], [_got(), B_AFTER], ()), ([A_BEFORE, _paid("204103150017")], [_got("204103150017"), B_AFTER], ()),
    ([_row(A, OTHER, 1, "2041-03-14 09:00:00", "500.00", "1000.00", "739041552812"), _paid("739041552813")], [_got("739041552813"), B_AFTER], ()),
    # a name is missing; they stand over half a minute apart;
    ([A_BEFORE, _paid(ONCE)], [_named(_got(ONCE), PEER, ""), B_AFTER], ()), ([A_BEFORE, _paid(ONCE)], [_got(ONCE, "2041-03-15 10:00:31"), B_AFTER], ()),
    # a third book writes the number, or either of the two writes another number twice.
    ([A_BEFORE, _paid(ONCE)], [_got(ONCE), B_AFTER], ([_row(C, OTHER, -1, "2041-03-20 09:00:00", "5.00", number=ONCE)],)),
    ([_row(A, OTHER, 1, "2041-03-13 09:00:00", "100.00", "500.00", "SYN-Z001"), A_BEFORE, _paid(ONCE)], [_got(ONCE), B_AFTER], ()),
], ids=["again", "came-back", "larger", "much-later", "third-book-fee", "filler", "own-counts", "both-count-their-rows", "gap", "tie", "gap-in-the-whole-book", "no-balance", "another-name", "both-first-no-name", "one-row-no-name", "late-start-early-end",
        "short", "day-and-count", "counter", "passed-on-no-name", "half-a-minute", "third-book", "numbers-reused"])
def test_what_keeps_a_pair_at_the_edge_waiting(client, make_case, ours, theirs, others):
    cid = _case(client, make_case, ours, theirs, *others)
    assert _rules(cid) == []


@pytest.mark.parametrize("heads,serials,joined", [
    # Which column holds the number: the bank's own of the transaction, or a voucher's, an order's, or one that does not say whose.
    ((None, None), None, 1), (("流水号", None), None, 0), (("凭证号", "凭证号"), None, 0), (("订单号", None), None, 0), ((None, "凭证号"), None, 0),
    # Both columns stand in the table: the serial speaks, and a row that leaves it blank is known by its voucher only.
    (("+凭证号", "+凭证号"), (ONCE, ONCE), 1), (("+凭证号", "+凭证号"), (ONCE, ""), 0), (("+凭证号", "+凭证号"), ("", "-"), 0),
], ids=["serial", "whose-serial", "voucher", "order", "one-voucher", "both-columns", "one-blank", "both-blank"])
def test_only_the_banks_own_number_proves_a_transfer_at_the_edge(client, make_case, heads, serials, joined):
    cid = make_case("Synthetic heading of the number")
    for at, (name, rows) in enumerate((("a.csv", [A_BEFORE, _paid(ONCE), A_AFTER]), ("b.csv", [_got(ONCE), B_AFTER]))):
        head, extra = list(HEAD), []
        if heads[at] and heads[at][0] == "+":
            # The voucher column writes the number; the serial's column writes it as well, or nothing.
            rows = [[*row[:NUMBER], serials[at] if row[NUMBER] == ONCE else row[NUMBER], *row[NUMBER + 1:], row[NUMBER]] for row in rows]
            extra = [heads[at][1:]]
        elif heads[at]:
            head[NUMBER] = heads[at]
        register(client, cid, book(name, rows, head=[*head, *extra]))
    assert len(_rules(cid)) == joined
