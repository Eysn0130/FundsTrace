"""Money that comes in and goes out again of one account, under one serial number and in one second, is no transfer to another book.

The account is delivered by its number and by its card, and is read as one. The receipt stands in one export, the payment in
the other. Every number is synthetic.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app import analysis_snapshot, db, mirror_cards, mirror_pairs
from test_cross_source_support import register
from test_ledger_identity import ACCOUNT, CARD, START, THIRD, _book, _busy, _read

OTHER_NUMBER = "6230000000000357"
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


def _passed_on(days=20):
    """Each day money comes in and goes on at once under one number, from one unknown number to another, and something is bought:
    ``(time, counterparty, side, amount, balance, serial)``."""
    rows, balance = [], Decimal(5000)
    for day in range(days):
        # Many hours of the day: a book whose rows keep to two is asked about (ruling of 29 December).
        at, amount, spent = START + timedelta(days=day, hours=day % 7), Decimal(301 + 17 * day), Decimal(5 + day)
        for hours, party, side, moved, serial in ((0, PAYER, "贷", amount, 1), (0, PAYEE, "借", -amount, 1), (3, "", "借", -spent, 2)):
            balance += moved
            rows.append((at + timedelta(hours=hours), f"{party[:-4]}{int(party[-4:]) + 31 * day:04d}" if party else "", side, abs(moved), balance,
                         f"SYN-{serial}{70301 + 7919 * day}"))
    return rows


def _listed_twice(first, second, *more):
    """One table that lists a statement under two own numbers."""
    name, text = _book("statement.csv", "本方账号", ACCOUNT, first)
    for number, rows in ((OTHER_NUMBER, second), *more):
        text += _book("", "本方账号", number, rows)[1].split(b"\n", 1)[1]
    return name, text


def _change(rows, change):
    if change == "short":
        return [row for at, row in enumerate(rows) if at != 32]  # a purchase
    if change == "blank":
        return [(row[0], "", *row[2:]) if at == 30 else row for at, row in enumerate(rows)]
    return rows


@pytest.mark.parametrize("change", ["same", "short", "blank"])
def test_a_statement_listed_under_two_numbers_is_one_book(client, make_case, change):
    cid, rows = make_case("SYN listed twice"), _passed_on()
    register(client, cid, _listed_twice(rows, _change(rows, change)), timeout=120)
    _read(cid)
    # Where one list leaves a party out, that row counts and is asked about as a print of the other (same_side_groups).
    more = rows[30:31] if change == "blank" else []
    [total] = db.q_raw("""select count(*) n,sum(amount) amount from effective_flows f where case_id=?
        and not exists (select 1 from same_side_folds s where s.case_id=f.case_id and s.flow_id=f.id and s.kept_id<>s.flow_id)""", [cid])
    assert (total["n"], total["amount"]) == (len(rows) + len(more), sum(row[3] for row in [*rows, *more]))
    assert db.q_raw("select * from mirror_group_members where case_id=?", [cid]) == []
    assert db.q_raw("select count(*) n from mirror_pairs where case_id=?", [cid])[0]["n"] == 0


def test_another_book_beside_such_a_statement_is_still_asked_about(client, make_case):
    """A third book holds receipts of three of the payments, under the same numbers."""
    cid, rows = make_case("SYN listed twice and another"), _passed_on()
    theirs, balance = [], Decimal(100)
    for at in (1, 13, 31):
        balance += rows[at][3]
        theirs.append((rows[at][0], PAYER[:-1] + "9", "贷", rows[at][3], balance, rows[at][5]))
    register(client, cid, _listed_twice(rows, _change(rows, "short")), timeout=120)
    register(client, cid, _book("theirs.csv", "本方账号", THIRD, theirs, holder="王五"), timeout=120)
    _read(cid)
    asked = db.q_raw("""select group_key,count(*) n,count(distinct f.self_account) books from mirror_group_members m
        join effective_flows f on f.case_id=m.case_id and f.id=m.flow_id where m.case_id=? group by 1""", [cid])
    assert len(asked) == 3 and all(row["books"] == 2 for row in asked)


@pytest.mark.parametrize("listed", [True, False])
def test_a_print_without_a_party_takes_no_meeting_away(client, make_case, listed):
    """One of the two lists leaves out whom a payment went to, so its two prints both count. The number still ties it to the
    receipt in another book, which names a number nobody knows."""
    cid, rows = make_case("SYN listed twice, one party left out"), _passed_on()
    at, _, _, amount, _, serial = rows[31]
    register(client, cid, _listed_twice(rows, [(row[0], "", *row[2:]) if row is rows[31] else row for row in rows]) if listed
             else _book("statement.csv", "本方账号", ACCOUNT, rows), timeout=120)
    register(client, cid, _book("theirs.csv", "本方账号", THIRD, [(at, PAYER[:-1] + "9", "贷", amount, amount + 100, serial)], holder="王五"), timeout=120)
    _read(cid)
    asked = db.q_raw("""select m.group_key from mirror_group_members m join flows f on f.id=m.flow_id
        where m.case_id=? and f.self_account=?""", [cid, THIRD])
    assert len(asked) == 1


def test_a_second_export_of_the_receipt_is_no_reason_to_ask_again(client, make_case):
    """The user says that a payment to an unknown number is this receipt. The same account's card export comes later."""
    cid, rows = make_case("SYN answered, then the card"), _busy()
    rows.append((rows[-1][0] + timedelta(days=2), THIRD, "贷", Decimal(43), rows[-1][4] + 43, "SYN-Z70005"))
    register(client, cid, _book("account.csv", "本方账号", ACCOUNT, rows), timeout=120)
    name, text = _book("payer.csv", "本方账号", THIRD, [(rows[-1][0], PAYEE, "借", Decimal(43), Decimal(100), "SYN-Q70007")], holder="张三")
    register(client, cid, (name, text.decode().replace(f"{PAYEE},张三", f"{PAYEE},李四").encode()), timeout=120)
    [group] = db.q_raw("select group_key,list(flow_id) ids from mirror_group_members where case_id=? group by 1", [cid])
    mirror_pairs.decide(cid, group["group_key"], group["ids"], "same", analysis_snapshot.revision(cid), scope="pair")
    register(client, cid, _book("card.csv", "本方卡号", CARD, rows), timeout=120)
    assert _read(cid)[0]
    assert [row["verdict"] for row in db.q_raw("select verdict from mirror_groups where case_id=?", [cid])] == ["same"]
    assert db.q_raw("select count(*) n from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])[0]["n"] == 1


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
