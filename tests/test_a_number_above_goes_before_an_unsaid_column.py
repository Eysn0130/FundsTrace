"""The own account a statement prints above its table goes before a column of numbers that only the balance speaks for
(ruling of 2026-12-30): 相关账号 with one number on every row had taken all payments without a question."""
import csv
import io
import json

import pytest

from app import table_amount_sign, table_import

OWN, SECOND, THIRD = "6200990000000000019", "6228000000000000777", "6228000000000000785"
UNSAID = ["相关账号", "关联账号", "对应卡号", "线索号码", "款项账号", "交易产品号", "内部结算账号", "子账户账号", "分账号"]


def read(heading, numbers=(SECOND,), above=(), between=(), name="a.csv", each=False, blank=()):
    """Eight payments; the balance runs on over all rows, or under each number of its own."""
    held, rows = dict.fromkeys(numbers, 5000), []
    for at in range(8):
        number, amount = numbers[at % len(numbers)], 100 + at
        key = number if each else numbers[0]
        held[key] += amount if at % 3 else -amount
        rows.append([f"2026-05-{at + 1:02d} 08:01:02", amount, "收" if at % 3 else "付", f"60009900000000005{at:02d}", held[key], "" if at in blank else number])
    out = io.StringIO()
    csv.writer(out).writerows([*above, ["交易时间", "交易金额", "收付标志", "对方账号", "账户余额", heading], *rows[:4], *between, *rows[4:]])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name=name)
    # The other side of these payments begins with 6000.
    owns = {row[side].replace(" ", "") for row in plan["rows"] for side in ("payer_account", "payee_account") if row[side] and not row[side].startswith("6000")}
    asked = [json.loads(record["details"][table_amount_sign.QUESTION]) for record in plan["records"]
             if table_amount_sign.QUESTION in record["details"]]
    return len(plan["rows"]), owns, asked


@pytest.mark.parametrize("heading", UNSAID)
@pytest.mark.parametrize("above", [
    [["户名：虚构甲"], [f"账号：{OWN}"]], [["户名", "虚构甲", "账号", OWN]], [[f"卡号：{OWN[:4]} {OWN[4:8]} {OWN[8:12]} {OWN[12:16]} {OWN[16:]}"]], [["虚构甲", OWN]]])
def test_the_number_above_goes_first(heading, above):
    assert read(heading, above=above) == (8, {OWN}, [])


@pytest.mark.parametrize("name", [
    OWN, f"虚构甲{OWN}流水", "流水_4200002026050112", "2026050100001234569", "流水20260501123456789012", "流水1777600000123456", "1920384756102938475",
    "导出_000000012345", "客户号88012345678901", "协查函2026050100123456789号", "对方6000990000000000500", "620099******0019"])
def test_another_number_in_the_name_of_the_file_leaves_the_column_and_asks_once(name):
    """An order, a batch, a download or a time stands there as an account does: it takes no payment from the column."""
    count, owns, asked = read("相关账号", name=f"{name}.csv")
    assert (count, owns, [question["reason"] for question in asked]) == (8, {SECOND}, [table_import.UNSAID_OWN_REASON])


def test_the_same_number_in_the_name_of_the_file_asks_nothing():
    for name in (SECOND, "622800******0777"):
        assert read("相关账号", name=f"{name}.csv") == (8, {SECOND}, [])


@pytest.mark.parametrize("above", [
    [["对方户名", "虚构乙", "账号", "6200990000000000500"]], [["收款人：虚构乙", "账号：6200990000000000500"]], [["对方户名：虚构乙 账号：6200990000000000500"]],
    [["收款人：虚构乙"], ["账号：6200990000000000500"]], [["对方信息"], ["户名：虚构乙", "账号：6200990000000000500"]]])
def test_a_number_behind_the_name_of_the_other_party_takes_no_payment_from_the_column(above):
    count, owns, asked = read("相关账号", above=above)
    assert (count, owns, [question["reason"] for question in asked]) == (8, {SECOND}, [table_import.UNSAID_OWN_REASON])


@pytest.mark.parametrize("heading", UNSAID)
def test_one_number_alone_counts_and_asks_once(heading):
    count, owns, asked = read(heading)
    assert (count, owns, [question["reason"] for question in asked]) == (8, {SECOND}, [table_import.UNSAID_OWN_REASON])


def test_the_same_number_above_asks_nothing():
    assert read("相关账号", above=[[f"账号：{SECOND}"]]) == (8, {SECOND}, [])


def test_numbers_with_a_balance_each_count_by_the_column():
    pair = {SECOND, THIRD}
    assert read("相关账号", (SECOND, THIRD), each=True) == (8, pair, [])
    assert read("相关账号", (SECOND, THIRD), above=[[f"账号：{SECOND}"]], each=True) == (8, pair, [])
    count, owns, asked = read("相关账号", (SECOND, THIRD), above=[[f"账号：{OWN}"]], each=True)
    assert (count, owns, [question["reason"] for question in asked]) == (8, pair, [table_import.UNSAID_OWN_REASON])


def test_the_other_partys_number_above_is_no_own_account():
    count, owns, asked = read("相关账号", above=[["对方账号：60009900000000005"]])
    assert (count, owns, len(asked)) == (8, {SECOND}, 1)


def test_a_masked_number_above_is_compared():
    masked = lambda number: [[f"卡号：{number[:6]}******{number[-4:]}"]]
    assert read("相关账号", above=masked(SECOND)) == (8, {SECOND}, [])
    count, _, asked = read("相关账号", above=masked(OWN))
    assert count == 0 and not any(question["reason"] == table_import.UNSAID_OWN_REASON for question in asked)


@pytest.mark.parametrize("heading", UNSAID)
def test_a_column_filled_only_in_part_leaves_every_row_to_the_number_above(heading):
    assert read(heading, above=[["户名：虚构甲"], [f"账号：{OWN}"]], blank=(2, 5)) == (8, {OWN}, [])


@pytest.mark.parametrize("line", ["客户号：88012345678901", "客户编号：88012345678901", "打印编号：202605010000123456"])
def test_the_number_of_a_customer_above_is_no_account(line):
    count, owns, asked = read("相关账号", above=[["户名：虚构甲"], [line]])
    assert (count, owns, [question["reason"] for question in asked]) == (8, {SECOND}, [table_import.UNSAID_OWN_REASON])


def test_numbers_that_change_under_one_balance_leave_the_rows_to_the_number_above():
    changing = tuple(f"62009900000000{n * 41 + 7:05d}" for n in range(8))
    assert read("相关账号", changing, above=[[f"账号：{OWN}"]]) == (8, {OWN}, [])
    assert read("相关账号", changing)[:2] == (0, set())
