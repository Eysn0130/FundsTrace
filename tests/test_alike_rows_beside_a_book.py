"""Rows of a payer table alike in every cell, beside an account book whose balances prove several payments.

The book decides: where every row of the table has a proven row of the book, nothing is asked, and no answer brings the
count below the payments that the balances prove. All data is invented.
"""
from decimal import Decimal
from itertools import permutations

import pytest

from app import account_identity, analysis_snapshot, db, same_side_pairs
from test_one_book_two_files import ACCOUNT, _book, _file, _import, _listed, _sum, _with
from test_posting_prints import counted

[ROW] = _book(1)


def proven(times, *, step=Decimal(ROW[2])):
    """The payment ``times`` over in a book, each balance ``step`` after the one before."""
    return [(*ROW[:3], f"{Decimal(ROW[3]) + number * step:.2f}", ROW[4]) for number in range(times)]


def book(times):
    return _file("book.csv", ACCOUNT, proven(times))


def total(times):
    return times, _sum([ROW] * times)


def open_questions(case):
    return db.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=? and judged is null order by left_id,right_id", [case])


def answer_all(client, case, verdict):
    """Give one answer to every open question. The program may refuse an answer that the balances contradict."""
    for _ in range(12):
        asked = open_questions(case)
        if not asked:
            return
        said = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
            "group_key": asked[0]["group_key"], "member_ids": [str(asked[0]["left_id"]), str(asked[0]["right_id"])],
            "verdict": verdict, "analysis_revision": analysis_snapshot.revision(case)})
        assert said.status_code in (200, 409), said.text
        assert account_identity.wait_idle(60)
        if said.status_code == 409:
            return
    raise AssertionError("The questions never end")


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("listed,booked", [(2, 2), (2, 3)])
def test_rows_that_the_book_proves_one_by_one_are_not_asked(client, make_case, listed, booked, turned):
    case, files = make_case("SYN alike rows proven"), [_listed([ROW] * listed), book(booked)]
    _import(client, case, *(files[::-1] if turned else files))
    assert (counted(client, case), open_questions(case)) == (total(booked), [])


@pytest.mark.parametrize("order", list(permutations(range(3))), ids=str)
def test_two_tables_and_the_book_ask_nothing_in_any_order(client, make_case, order):
    table = _listed([ROW] * 2)
    case, files = make_case("SYN two tables and a book"), [table, _with(table, "摘要", "货款"), book(2)]
    _import(client, case, *(files[place] for place in order))
    assert (counted(client, case), open_questions(case)) == (total(2), [])


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("listed,booked", [(2, 2), (2, 3), (3, 2)])
@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_no_answer_counts_fewer_payments_than_the_book_proves(client, make_case, verdict, listed, booked, turned):
    case, files = make_case("SYN alike rows answered"), [_listed([ROW] * listed), book(booked)]
    _import(client, case, *(files[::-1] if turned else files))
    answer_all(client, case, verdict)
    assert counted(client, case) == total(booked if verdict == "same" else max(listed, booked))


@pytest.mark.parametrize("listed,booked", [(2, 2), (2, 3), (3, 2)])
@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_an_answer_given_before_the_book_arrives_yields_to_its_balances(client, make_case, verdict, listed, booked):
    case = make_case("SYN alike rows answered early")
    _import(client, case, _listed([ROW] * listed))
    assert (counted(client, case), bool(open_questions(case))) == (total(listed), True)
    answer_all(client, case, verdict)
    assert counted(client, case) == total(1 if verdict == "same" else listed)
    _import(client, case, book(booked))
    assert counted(client, case) == total(booked if verdict == "same" else max(listed, booked))


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("listed,booked", [(2, 2), (2, 3), (3, 2)])
def test_the_question_comes_back_when_the_book_is_withdrawn(client, make_case, listed, booked, turned):
    case, files = make_case("SYN book withdrawn"), [_listed([ROW] * listed), book(booked)]
    batches = _import(client, case, *(files[::-1] if turned else files))
    assert client.delete(f"/api/batches/{batches[0 if turned else 1]}", params={"case_id": case}).status_code == 200
    assert account_identity.wait_idle(60)
    assert (counted(client, case), bool(open_questions(case))) == (total(listed), True)


@pytest.mark.parametrize("turned", [False, True], ids=["table first", "book first"])
@pytest.mark.parametrize("table,beside", [
    (_listed([ROW] * 3), book(2)),
    (_listed([ROW] * 2), book(1)),
    (_listed([ROW] * 2), _file("book.csv", ACCOUNT, proven(2, step=Decimal("7000.13")))),
    (_listed([ROW] * 2), _file("book.csv", ACCOUNT, proven(2), balance=False)),
    (_listed([ROW] * 2), _file("book.csv", ACCOUNT, proven(2, step=Decimal(0)))),
    (_listed([ROW] * 2, day=True), book(2)),
    (_listed([ROW] * 2, write=lambda number: number[:4] + "****" + number[-4:]), book(2)),
    (_listed([ROW] * 2, write=lambda number: ""), book(2)),
], ids=["more rows than the book", "one row in the book", "balances that do not follow", "a book without balances",
        "one balance on both rows", "a table by day", "a masked end", "a blank end"])
def test_rows_the_balances_do_not_prove_one_by_one_are_still_asked(client, make_case, table, beside, turned):
    case, files = make_case("SYN alike rows unproven"), [table, beside]
    _import(client, case, *(files[::-1] if turned else files))
    payments, _ = counted(client, case)
    assert payments >= 2 and open_questions(case)


@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_an_answer_for_the_table_alone_holds_again_once_the_book_is_withdrawn(client, make_case, verdict):
    case = make_case("SYN answered, proved, withdrawn")
    _import(client, case, _listed([ROW] * 2))
    answer_all(client, case, verdict)
    [batch] = _import(client, case, book(2))
    assert (counted(client, case), open_questions(case)) == (total(2), [])
    assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
    assert account_identity.wait_idle(60)
    assert (counted(client, case), open_questions(case)) == (total(1 if verdict == "same" else 2), [])


def test_the_program_says_that_the_balances_prove_two_payments(client, make_case):
    """An earlier answer that the balances overrule is shown with its reason."""
    case = make_case("SYN answered early, told why")
    _import(client, case, _listed([ROW] * 2))
    answer_all(client, case, "same")
    _import(client, case, book(2))
    flows = [row["flow_id"] for row in db.q_raw("select distinct flow_id from same_side_group_members where case_id=?", [case])]
    [told] = [note for group in same_side_pairs.groups_for_rows(case, flows) for note in group["dormant"]]
    assert (told["reason"], told["message"]) == ("proved", same_side_pairs.DORMANT["proved"])
