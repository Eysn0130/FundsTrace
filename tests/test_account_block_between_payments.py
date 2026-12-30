"""An account's own heading and values between the payments (2026-12-29): the rows below go on where each names its account."""
import csv
import io

import pytest

from app import table_import

FIRST, SECOND, THIRD = "6200990000000000001", "6200990000000000002", "6200990000000000003"
BLOCKS = {
    "customer": (["客户账号", "客户名称", "币种", "账户余额"], lambda number: [number, "虚构乙", "人民币", "500.00"]),
    "opened": (["账号", "户名", "开户日期", "余额"], lambda number: [number, "虚构乙", "2020-01-01", "500.00"]),
    "currency": (["账号", "户名", "币种", "余额"], lambda number: [number, "虚构乙", "人民币", "500.00"]),
    "balance": (["账号", "户名", "余额"], lambda number: [number, "虚构乙", "500.00"]),
    "branch": (["账号", "户名", "开户行"], lambda number: [number, "虚构乙", "虚构支行"])}


def _plan(block, *, currency=False, balance=False, blank=False, below=SECOND):
    heads = ["交易时间", "账号", "户名", "对方账号", "收付标志", "交易金额", *(["余额"] if balance else []), *(["币种"] if currency else [])]

    def payments(number, day, held):
        for step in range(3):
            held += 10 if step % 2 else -10
            yield [f"2026-05-0{day + step} 08:01:02", number, "虚构某", "6200880000000000777", "收" if step % 2 else "付", "10.00",
                   *([f"{held}.00"] if balance else []), *(["CNY"] if currency else [])]

    gap = [[]] if blank else []
    out = io.StringIO()
    csv.writer(out).writerows([heads, *payments(FIRST, 1, 1000), *gap, *block, *gap, *payments(below, 5, 500)])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


def _accounts(plan):
    return [row["self_account"] for row in plan["rows"]]


@pytest.mark.parametrize("name", BLOCKS)
@pytest.mark.parametrize("currency, balance, blank", [(c, b, n) for c in (0, 1) for b in (0, 1) for n in (0, 1)])
def test_the_rows_below_go_on_where_each_names_its_own_account(name, currency, balance, blank):
    heads, values = BLOCKS[name]
    plan = _plan([heads, values(SECOND)], currency=currency, balance=balance, blank=blank)
    assert _accounts(plan) == [FIRST] * 3 + [SECOND] * 3
    assert {row["currency"] for row in plan["rows"]} == {"CNY"}


@pytest.mark.parametrize("blank", [False, True])
def test_a_second_value_line_is_one_too(blank):
    heads, values = BLOCKS["currency"]
    assert _accounts(_plan([heads, values(SECOND), values(THIRD)], blank=blank, below=THIRD)) == [FIRST] * 3 + [THIRD] * 3


@pytest.mark.parametrize("blank", [False, True])
def test_a_block_of_another_account_leaves_the_rows_waiting(blank):
    heads, values = BLOCKS["opened"]
    assert _accounts(_plan([heads, values(THIRD)], blank=blank)) == [FIRST] * 3


@pytest.mark.parametrize("name", ["customer", "currency"])
@pytest.mark.parametrize("blank", [False, True])
def test_a_foreign_currency_in_the_block_is_never_counted_as_yuan(name, blank):
    heads, values = BLOCKS[name]
    foreign = ["美元" if cell == "人民币" else cell for cell in values(SECOND)]
    assert {row["currency"] for row in _plan([heads, foreign], blank=blank)["rows"]} == {""}
    # Two currencies, and no column that says which a payment is in.
    for lines in ([values(SECOND), foreign], [foreign, values(SECOND)]):
        plan = _plan([heads, *lines], blank=blank)
        assert not [row for row in plan["rows"] if row["self_account"] == SECOND and row["currency"] == "CNY"]


def test_a_payment_right_behind_the_block_is_no_value_line():
    heads, values = BLOCKS["opened"]
    paid = ["2026-05-04 09:09:09", SECOND, "虚构某", "6200880000000000777", "付", "77.00"]
    plan = _plan([heads, values(SECOND), paid])
    assert len(plan["rows"]) == 7 and [str(row["amount"]) for row in plan["rows"]].count("77.00") == 1
