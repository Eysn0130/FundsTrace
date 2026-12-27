"""Money that comes in and goes out again of one account, under one serial number and in one second, is no transfer to another book.

The account is delivered by its number and by its card, and is read as one. The receipt stands in one export, the payment in
the other. Every number is synthetic.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app import db, mirror_cards
from test_cross_source_support import register
from test_ledger_identity import ACCOUNT, CARD, START, THIRD, _book, _busy, _read

PAYER, PAYEE = "6222000000000007771", "6222000000000008883"


@pytest.mark.parametrize("off,joined", [(0, True), (43, False)])
def test_two_rows_that_both_moved_one_book_are_not_asked_about(client, make_case, off, joined):
    """``off``: what the payment's balance is wrong by. The exports are then no longer proved one account, and the question stays."""
    cid, rows = make_case("SYN passed on"), _busy()
    at, balance = rows[-1][0] + timedelta(days=2), rows[-1][4]
    # The parties bear the name of another account's holder, who may be the one meant.
    register(client, cid, _book("other.csv", "本方账号", THIRD, [(START, PAYER, "贷", Decimal(9), Decimal(9), "SYN-Q1")], holder="张三"))
    register(client, cid, _book("account.csv", "本方账号", ACCOUNT, [*rows, (at, PAYER, "贷", Decimal(43), balance + 43, "SYN-Z005")]), timeout=120)
    register(client, cid, _book("card.csv", "本方卡号", CARD, [*rows, (at, PAYEE, "借", Decimal(43), balance + off, "SYN-Z005")]), timeout=120)
    identities, _, _ = _read(cid)
    assert (CARD in identities or ACCOUNT in identities) == joined
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=43 order by id", [cid])]
    counted = db.q_raw("select count(*) n,count(distinct self_account) books from effective_flows where case_id=? and amount=43", [cid])[0]
    assert (counted["n"], counted["books"]) == (2, 1 if joined else 2)
    asked = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_group_members where case_id=? order by 1", [cid])]
    assert [one for one in asked if one in ids] == ([] if joined else ids)


def _pair(paid, got, books=("A", "A"), others=("X", "Y")):
    return [{"self_account": book, "other": other, "currency": "CNY", "amount": Decimal(43), "balance": None if balance is None else Decimal(balance)}
            for book, other, balance in zip(books, others, (paid, got))]


@pytest.mark.parametrize("pair,owed,moved", [
    (_pair(1000, 1043), False, True),
    (_pair(1043, 1000), False, False), (_pair(1000, 1000), False, False),  # The balances contradict both movements.
    (_pair(None, 1043), False, False), (_pair(1000, None), False, False),
    (_pair(1043, 1000), True, True), (_pair(1000, 1043), True, False),  # A payment raises what is owed.
    (_pair(1000, 1043, ("A", "A2")), False, True),  # One ledger counted once under two numbers.
    (_pair(1000, 1043, ("A", "B")), False, False),  # Two books may come to such balances by chance.
    (_pair(1000, 1043, others=("A2", "Y")), False, False), (_pair(1000, 1043, others=("X", "A")), False, False),  # A move inside the account.
])
def test_both_moved_one_book_only_where_its_balance_says_so(pair, owed, moved):
    classes = SimpleNamespace(one_book={"A": "A", "A2": "A"}, owed={("A", "CNY")} if owed else set())
    assert mirror_cards._both_moved(*pair, classes) is moved
