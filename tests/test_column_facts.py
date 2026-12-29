"""The facts behind two import questions: whose number a heading names, and whose numbers a list holds (2026-12-29)."""
from decimal import Decimal

import pytest

from app.services.decisions.column_facts import (AGAINST, BOOK, NOTHING, OTHER, PARTY, PROVED, SUPPORTED, listed, party)

D = Decimal
M, A, B, C, X = "M", "A", "B", "C", "X"
ROWS = [(1, A, D("10.10"), "out"), (2, B, D("20.20"), "in"), (3, A, D("30.30"), "out")]
WHOLE = {A: [(1, M, D("10.10"), "in"), (3, M, D("30.30"), "in")], B: [(2, "", D("20.20"), "out")]}


def test_payments_found_opposite_under_two_numbers_prove_the_other_side():
    assert party(M, ROWS, WHOLE, {})[:2] == (PROVED, PARTY)


@pytest.mark.parametrize("why,rows,statements,holders", [
    ("a payment is missing", ROWS, {**WHOLE, B: []}, {}),
    ("the number's row names somebody else", ROWS, {**WHOLE, B: [(2, X, D("20.20"), "out")]}, {}),
    ("an agent passes the money on", ROWS, {**WHOLE, A: [*WHOLE[A], (1, X, D("10.10"), "out")]}, {}),
    ("the holder's own second account", ROWS, WHOLE, {M: "甲", A: "甲"}),
    ("the column writes the book itself", [*ROWS, (4, M, D("1"), "in")], WHOLE, {}),
    ("the payment went the same way there", ROWS, {**WHOLE, B: [(2, "", D("20.20"), "in")]}, {}),
])
def test_what_speaks_against_the_other_side(why, rows, statements, holders):
    assert party(M, rows, statements, holders)[:2] == (AGAINST, None), why


def test_one_number_needs_a_known_other_holder():
    rows, statements = [ROWS[0], ROWS[2]], {A: WHOLE[A]}
    assert party(M, rows, statements, {}).grade == NOTHING
    assert party(M, rows, statements, {M: "甲"}).grade == NOTHING
    assert party(M, rows, statements, {M: "甲", A: "乙"})[:2] == (SUPPORTED, PARTY)


def test_without_a_statement_nothing_is_said():
    assert party(M, ROWS, {}, {}).grade == NOTHING
    assert listed(ROWS, {}).grade == NOTHING


PAY = [(1, A, D("10.10"), "out"), (1, B, D("20.20"), "out"), (1, C, D("30.30"), "out")]


def turned(rows, other=X):
    return {number: [(day, other, amount, "in" if way == "out" else "out")] for day, number, amount, way in rows}


def test_wages_received_make_the_numbers_the_other_side():
    assert listed(PAY, turned(PAY))[:2] == (PROVED, OTHER)
    assert listed(PAY, {X: PAY})[:2] == (PROVED, OTHER)


def test_statements_that_agree_with_the_list_make_the_numbers_books():
    assert listed(PAY, {number: [(day, X, amount, way)] for day, number, amount, way in PAY})[:2] == (PROVED, BOOK)


def test_one_row_counts_only_with_the_company_the_list_names():
    one = {A: [(1, X, D("10.10"), "in")]}
    assert listed(PAY, one).grade == NOTHING
    assert listed(PAY, one, company="Z").grade == NOTHING
    assert listed(PAY, one, company=X)[:2] == (SUPPORTED, OTHER)


def test_another_book_must_name_two_listed_numbers():
    assert listed(PAY, {X: PAY[:1]}).grade == NOTHING
    assert listed(PAY, {X: PAY[:2]})[:2] == (SUPPORTED, OTHER)


def test_one_book_needs_the_payment_in_both_statements():
    paid, got = {A: [(1, X, D("10.10"), "out")]}, {X: [(1, A, D("10.10"), "in")]}
    assert listed(PAY, paid).grade == NOTHING
    assert listed(PAY, {**paid, **got})[:2] == (SUPPORTED, BOOK)
    assert listed(PAY, {**paid, **got}, company=X).grade == NOTHING


@pytest.mark.parametrize("why,statements", [
    ("one number says each", {A: [(1, X, D("10.10"), "in")], B: [(1, X, D("20.20"), "out")]}),
])
def test_facts_that_contradict_each_other_are_told(why, statements):
    assert listed(PAY, statements, company=X).grade == AGAINST, why


def test_equal_wages_paid_twice_on_a_day_say_nothing():
    twice = [(1, A, D("50"), "out"), (1, A, D("50"), "out")]
    assert listed(twice, {A: [(1, X, D("50"), "in")]}, company=X).grade == NOTHING


def test_one_amount_however_often_says_nothing_about_a_heading():
    rows = [(day, number, D("50"), "out") for day, number in ((1, A), (2, B), (3, C))]
    assert party(M, rows, turned(rows, ""), {}).grade == NOTHING
    assert party(M, ROWS[:1], WHOLE, {M: "甲", A: "乙"}).grade == NOTHING


def test_a_payment_paid_back_on_the_same_day_tells_nothing_and_stops_nothing():
    back = {A: [(1, X, D("10.10"), "in"), (1, X, D("10.10"), "out")]}
    assert listed(PAY, back).grade == NOTHING
    more = [*PAY, (2, A, D("40.40"), "out")]
    assert listed(more, {**turned(more), A: [*back[A], (2, X, D("40.40"), "in")]})[:2] == (PROVED, OTHER)


def test_a_row_with_a_turned_twin_in_the_list_is_no_evidence():
    twins = [(1, A, D("10.10"), "out"), (1, A, D("10.10"), "in")]
    assert listed(twins, {X: [(1, A, D("10.10"), "in"), (1, A, D("10.10"), "out")], B: [(1, A, D("10.10"), "in")]}).grade == NOTHING
