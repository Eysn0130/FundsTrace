"""A shop's card statement: the customers' cards are nobody's own accounts (2026-12-29)."""
import csv
import io

import pytest

from app import table_import

SHOP, ACCOUNT = "898110000000001", "6200990000000000001"
HEADS = ["交易时间", "商户编号", "商户名称", "卡号", "持卡人", "交易金额", "收付标志"]
ROWS = [[f"2026-05-0{n} 08:01:02", SHOP, "虚构商店", f"620088000000000{n}00{n}", f"虚构{n}", "10.00", "收"] for n in range(1, 7)]


def _plan(heads=HEADS, rows=ROWS, above=()):
    out = io.StringIO()
    csv.writer(out).writerows([*above, heads, *rows])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


def _waits(plan):
    [asked] = plan["documents"][0]["pending_mapping"]
    assert asked["field"] == "self_account" and "商户" in asked["reason"] and "self_account" not in plan["documents"][0]["mapping"]
    return not plan["rows"] and {record["disposition"] for record in plan["records"]} <= {"unresolved", "non_transaction"}


@pytest.mark.parametrize("shop", ["商户编号", "商户号", "商户名称", "特约商户编号", "merchant_id"])
@pytest.mark.parametrize("flag, word", [("收付标志", "收"), ("借贷标志", "贷")])
def test_the_customers_cards_receive_nothing_and_the_user_is_asked(shop, flag, word):
    cell = "虚构商店" if shop == "商户名称" else SHOP
    assert _waits(_plan(["交易时间", shop, "卡号", "持卡人", "交易金额", flag], [[row[0], cell, *row[3:6], word] for row in ROWS]))


def test_one_row_proves_nothing():
    assert _waits(_plan(rows=ROWS[:1]))


@pytest.mark.parametrize("number", [2, 5])
def test_a_card_that_comes_back_is_a_customer_all_the_same(number):
    assert _waits(_plan(rows=[*ROWS, *([f"2026-05-1{n} 08:01:02", *ROWS[n][1:]] for n in range(number))]))


def _alone(card="6200880000000001001", holder="虚构1"):
    return [[*row[:3], card, holder, *row[5:]] for row in ROWS]


def _balances():
    held, rows = {}, []
    for n in range(12):
        row = ROWS[n % 2]
        held[row[3]] = held.get(row[3], 1000) + 10
        rows.append([f"2026-05-{n + 1:02d} 08:01:02", *row[1:], f"{held[row[3]]}.00"])
    return [*HEADS, "余额"], rows


@pytest.mark.parametrize("heads, rows, above", [
    (HEADS, _alone(), ()),
    (HEADS, [[*row[:4], "虚构1", *row[5:]] for row in ROWS], ()),
    ([*HEADS, "本方账号"], [[*row, ACCOUNT] for row in ROWS], ()),
    (HEADS, ROWS[:1], [["卡号：6200880000000001001"]]),
    (HEADS, [[row[0], f"89811000000000{n}", f"虚构店{n}", *row[3:]] for n, row in enumerate(ROWS)], ()),
    (*_balances(), ()),
    (HEADS, [[row[0], *(row[1:3] if n < 2 else ["", ""]), *row[3:]] for n, row in enumerate(ROWS)], ()),
], ids=["one card at one shop", "several cards of one holder", "a bank's export", "one row, its card above", "several shops",
        "a balance runs on for each card", "a shop on a few rows only"])
def test_the_column_of_the_shop_alone_holds_nothing_back(heads, rows, above):
    plan = _plan(heads, rows, above)
    assert len(plan["rows"]) == len(rows) and "pending_mapping" not in plan["documents"][0]


def test_the_shops_own_account_above_the_table_is_the_book():
    plan = _plan(above=[[f"账号：{ACCOUNT}"]])
    assert [(row["self_account"], row["payee_account"]) for row in plan["rows"]] == [(ACCOUNT, ACCOUNT)] * 6


def test_a_card_beside_the_other_partys_number_is_the_statements_own():
    """The banks' query template has 交易卡号, 交易对手账卡号 and 商户名称: one payment at a shop is read as before."""
    heads = ["交易时间", "交易卡号", "交易户名", "交易对手账卡号", "交易金额", "收付标志", "商户名称"]
    plan = _plan(heads, [["2026-05-01 08:01:02", "6200880000000001001", "虚构甲", "6000990000000000511", "10.00", "出", "虚构商店"]])
    assert [record["disposition"] for record in plan["records"]][-1] == "accepted"


def test_one_other_number_on_every_row_may_be_the_shops_own_account():
    rows = [[*row, "6000990000000000511"] for row in ROWS]
    assert _waits(_plan([*HEADS, "对方账号"], rows))
