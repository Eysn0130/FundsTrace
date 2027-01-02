"""Statements that write only the day, and transfers booked some days later: a payment and another one's receipt may bear one day.

The day alone joins them only where no other equal row of the two books is left over nearby. Every number is synthetic.
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import db
from mirror_order_evidence import clearing_file
from test_event_import import csv_rows
from test_folder_evidence import accepted, table, transaction
from test_mirror_cards import A, B, SHOP, _case


def _day(number):
    return f"{date(2041, 3, 1) + timedelta(days=number)} 00:00:00"


def _whole(own, *moves):
    """A book whose balances follow its rows, with business of its own long before and after: (day, flag, other end, *changes)."""
    left, rows = Decimal("9000.00"), []
    for number, (day, flag, peer, amount, *more) in enumerate([(-60, "进", SHOP, "2.00"), *sorted(moves, key=lambda move: move[0]), (90, "进", SHOP, "2.00")]):
        left += Decimal(amount) if flag == "进" else -Decimal(amount)
        rows.append(transaction(**{"交易账号": own, "交易卡号": "", "交易时间": _day(day), "收付标志": flag, "交易对手账卡号": peer, "对手户名": "",
            "对手开户银行": "", "交易金额": amount, "交易余额": f"{left:.2f}", "交易流水号": f"SYN{own[-3:]}{number}", **(more[0] if more else {})}))
    return f"syn/流水{own[-3:]}.csv", table("transaction", rows)


def _members(paid, got):
    """A's payments and B's receipts of 300 on these days."""
    return [_whole(A, *((day, "出", B, "300.00") for day in paid)), _whole(B, *((day, "进", A, "300.00") for day in got))]


def _joined(cid):
    """(day of the payment, day of the receipt) of every joined pair of 300."""
    return sorted(((row["paid"].date() - date(2041, 3, 1)).days, (row["got"].date() - date(2041, 3, 1)).days) for row in db.q_raw(
        """select p.trade_time paid,g.trade_time got from mirror_pairs m
        join flows p on p.id in (m.flow_id,m.kept_id) and p.self_account=p.payer_account join flows g on g.id in (m.flow_id,m.kept_id) and g.self_account=g.payee_account
        where m.case_id=? and m.flow_id<>m.kept_id and p.amount=300""", [cid]))


def _mute(cid):
    """The rows of 300 that are neither joined nor asked about."""
    return db.q_raw("""select f.trade_time,f.self_account from flows f where f.case_id=? and f.amount=300
        and f.id not in (select unnest([flow_id,kept_id]) from mirror_pairs where case_id=? and flow_id<>kept_id)
        and f.id not in (select m.flow_id from mirror_group_members m join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key
            where g.case_id=? and g.verdict is null)""", [cid, cid, cid])


@pytest.mark.parametrize("later", range(1, 11))
def test_a_payment_and_another_ones_receipt_of_one_day_wait(client, make_case, later):
    """Paid on day 0 and day ``later``, each booked ``later`` days after: on that day stand the second payment and the first receipt."""
    cid = _case(client, make_case, *_members((0, later), (later, 2 * later)))
    assert _joined(cid) == [] and _mute(cid) == []


@pytest.mark.parametrize("paid,got", [((0, 4), (4,)), ((4,), (4, 8)), ((0, 4, 8), (4, 8, 12)), ((0, 8, 16), (8, 16, 24))],
                         ids=["second-receipt-missing", "first-payment-missing", "three", "three-far"])
def test_any_row_left_over_nearby_makes_the_day_wait(client, make_case, paid, got):
    cid = _case(client, make_case, *_members(paid, got))
    assert _joined(cid) == [] and _mute(cid) == []


@pytest.mark.parametrize("paid,got,joined", [
    ((4,), (4,), [(4, 4)]), ((4, 8), (4, 8), [(4, 4), (8, 8)]), ((4, 20), (4,), [(4, 4)]), ((4,), (4, 20), [(4, 4)]),
], ids=["alone", "two-right", "payment-far", "receipt-far"])
def test_the_day_joins_where_nothing_is_left_over(client, make_case, paid, got, joined):
    assert _joined(_case(client, make_case, *_members(paid, got))) == joined


THIRD = "6222000022223333"


@pytest.mark.parametrize("later", [2, 8])
@pytest.mark.parametrize("number,cells,joins", [("", {}, False), ("6222000011119999", {}, False), ("6222000011119999", {"对手户名": "合成中间人"}, False), (THIRD, {}, True)],
                         ids=["nobody", "unexplained", "go-between", "another-book"])
def test_a_payment_left_over_that_does_not_name_the_book(client, make_case, later, number, cells, joins):
    """It may be the receipt's own payment, sent through a number the case has no book for. A payment to another book of the case is not."""
    pay = _whole(A, (0, "出", number, "300.00", cells), (later, "出", B, "300.00"))
    cid = _case(client, make_case, pay, _whole(B, (later, "进", A, "300.00")), _whole(THIRD))
    assert _joined(cid) == ([(later, later)] if joins else [])
    assert [row for row in _mute(cid) if row["trade_time"].date() != date(2041, 3, 1)] == []


@pytest.mark.parametrize("numbered", [(0,), (0, 1)], ids=["one", "both"])
def test_a_pair_the_issuers_own_reference_proves_stands_beside_the_day(client, make_case, numbered):
    """The issuer's reference in both rows proves a pair without the day, and what is left over is not asked for it: the import ends."""
    rows, references = [], []
    for own, peer, flag, step in ((A, B, "借", -300), (B, A, "贷", 300)):
        left = 9000
        for place, (day, other, amount) in enumerate([(-9, SHOP, 2), (4, peer, 300), (8, peer, 300), (20, SHOP, 2)]):
            left += step if amount == 300 else 2
            rows.append({"本方账号": own, "对方账号": other, "借贷标志": flag if amount == 300 else "贷", "交易时间": _day(day)[:10], "交易金额": f"{amount}.00",
                         "交易币种": "CNY", "本笔交易后账面余额": f"{left}.00", "记账顺序号": str(place + 1), "交易流水号": f"SYN{own[-3:]}{place}", "摘要": "转账"})
            references.append(place if amount == 300 and place - 1 in numbered else None)
    cid = make_case("Synthetic register of two days")
    accepted(client, cid, [clearing_file(("register.csv", csv_rows(rows)), references)], scope_bank=None)
    assert _joined(cid) == [(4, 4), (8, 8)]
