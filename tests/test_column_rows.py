"""A row is settled alone, by the one payment in the whole statement of its number (2026-12-29)."""
from decimal import Decimal

import pytest

from app.services.decisions.column_rows import (ANOTHER, BOOK, ELSEWHERE, JOINED, MISSING, NO_STATEMENT, OTHER, OWN_NUMBER, PARTY, SEVERAL,
                                                TURNED, UNNAMED, join)

D = Decimal
M, A, B, C, X, G, Q = "M", "A", "B", "C", "X", "G", "Q"
TURN = {"in": "out", "out": "in"}
PAY = [(1, A, D("10"), "out"), (1, B, D("20"), "out"), (1, C, D("30"), "out")]


def book(rows, party):
    """The statements of the numbers with the payments as their rows have them."""
    return {number: [(day, party, amount, way)] for day, number, amount, way in rows}


def turned(rows, party):
    return {number: [(day, party, amount, TURN[way])] for day, number, amount, way in rows}


def add(statements, **more):
    return {name: [*statements.get(name, ()), *more.get(name, ())] for name in {**statements, **more}}


def states(rows, statements, answer, **options):
    whole = options.pop("whole", {(row[1], row[0]) for row in rows if row[1] in statements})
    return [row.state for row in join(rows, statements, whole, answer, **options)]


def test_each_row_joins_the_payment_of_its_number():
    assert states(PAY, turned(PAY, M), PARTY, book=M) == [JOINED] * 3
    assert states(PAY, turned(PAY, X), OTHER) == [JOINED] * 3
    assert states(PAY, book(PAY, X), BOOK) == [JOINED] * 3
    [first, *_] = join(PAY, turned(PAY, M), {(A, 1)}, PARTY, book=M)
    assert first == (JOINED, (A, 0))


def test_one_row_that_does_not_fit_leaves_the_others_joined():
    late = {**turned(PAY, M), A: [(2, M, D("10"), "in")]}
    assert states(PAY, late, PARTY, book=M) == [JOINED] * 3  # Booked the next day.
    assert states(PAY, {**late, A: [(5, M, D("10"), "in")]}, PARTY, book=M) == [MISSING, JOINED, JOINED]
    assert states(PAY, {**late, B: [(1, M, D("20"), "in"), (3, Q, D("20"), "out")]}, PARTY, book=M) == [JOINED, SEVERAL, JOINED]


@pytest.mark.parametrize("why,statements,state", [
    ("nobody named", turned(PAY[:1], ""), UNNAMED),
    ("another payer named", turned(PAY[:1], G), ANOTHER),
    ("the same way there", book(PAY[:1], M), TURNED),
    ("no statement", {}, NO_STATEMENT),
    ("the payment stands in another book as well", {**turned(PAY[:1], M), G: [(1, M, D("10"), "in")]}, ELSEWHERE),
])
def test_what_leaves_a_heading_row_open(why, statements, state):
    assert states(PAY[:1], statements, PARTY, book=M) == [state], why


def test_a_statement_that_is_not_whole_around_the_day_tells_nothing():
    assert states(PAY, turned(PAY, M), PARTY, book=M, whole=set()) == [NO_STATEMENT] * 3
    assert states([(1, M, D("10"), "out"), (1, "", D("20"), "out")], {}, PARTY, book=M) == [OWN_NUMBER, NO_STATEMENT]


# The examiner's four situations of 2026-12-29.
def test_an_agent_who_passes_the_sum_to_payees_that_name_nobody():
    """A pays the agent, the agent pays P1, P2, P3; the column gives the last payee."""
    assert JOINED not in states(PAY, turned(PAY, ""), PARTY, book=M)
    assert JOINED not in states(PAY, turned(PAY, G), PARTY, book=M)


def test_refunds_to_two_other_accounts_of_the_holder():
    refunds = [(1, A, D("10"), "in"), (2, B, D("20"), "in")]
    assert JOINED not in states(refunds, {A: [(1, "", D("10"), "in")], B: [(2, "", D("20"), "in")]}, PARTY, book=M)


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("answer", [BOOK, OTHER])
def test_wages_that_return_to_one_account_the_same_day(own, answer):
    statements = {Q: [(1, number, amount, "in") for _, number, amount, _ in PAY]}
    if own:
        statements = add(turned(PAY, X), **book(PAY, Q), **statements)
    assert JOINED not in states(PAY, statements, answer)


@pytest.mark.parametrize("own", [False, True])
@pytest.mark.parametrize("answer", [BOOK, OTHER])
def test_fees_on_own_accounts_refilled_by_the_head_account(own, answer):
    statements = {X: [(1, number, amount, "out") for _, number, amount, _ in PAY]}
    if own:
        statements = add(book(PAY, "bank"), **turned(PAY, X), **statements)
    assert JOINED not in states(PAY, statements, answer, company=X if answer == OTHER else None)


def test_a_fee_booked_much_later_is_not_the_refill():
    """Read as books, the words' answer, the refill goes the other way and joins nothing."""
    assert states(PAY, turned(PAY, X), BOOK) == [TURNED] * 3


# The reviewer's table: X pays A, B and C, who pass the money on to Q.
@pytest.mark.parametrize("held", [(Q,), (A, B, C, Q), (X,), (A, B, C, X)])
@pytest.mark.parametrize("answer", [BOOK, OTHER])
def test_money_passed_on_the_same_day_joins_no_row(held, answer):
    books = add(turned(PAY, X), **book(PAY, Q))
    books[X] = [(1, number, amount, "out") for _, number, amount, _ in PAY]
    books[Q] = [(1, number, amount, "in") for _, number, amount, _ in PAY]
    assert JOINED not in states(PAY, {name: books[name] for name in held}, answer)


def test_a_list_has_one_other_side():
    parties = {A: [(1, X, D("10"), "in")], B: [(1, Q, D("20"), "in")]}
    assert states(PAY, parties, OTHER) == [ANOTHER, ANOTHER, NO_STATEMENT]
    assert states(PAY, turned(PAY, X), OTHER, company=X) == [JOINED] * 3
    assert states(PAY, turned(PAY, X), OTHER, company="N") == [ANOTHER] * 3


def test_equal_sums_of_one_book_are_not_told_apart():
    """A joint loan: two borrow the same sum on one day and stand guarantor for each other."""
    loans = [(1, A, D("5000"), "out"), (1, B, D("5000"), "out"), (2, C, D("8000"), "out")]
    assert states(loans, turned(loans, M), PARTY, book=M) == [SEVERAL, SEVERAL, JOINED]
    assert states(loans, turned(loans, M), OTHER) == [JOINED] * 3  # A list of equal wages names each payee.
    assert states([PAY[0], PAY[0]], turned(PAY[:1], M), OTHER) == [SEVERAL] * 2


def test_the_table_needs_the_book_its_answer_speaks_of():
    with pytest.raises(ValueError):
        join(PAY, {}, set(), PARTY)
    with pytest.raises(ValueError):
        join(PAY, {}, set(), "THIRD")
