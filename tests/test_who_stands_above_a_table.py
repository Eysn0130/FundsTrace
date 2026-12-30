"""Whose number stands above a table: the holder's, or that of another party named before it (ruling of 2026-12-30); every
name and number is made up."""
import csv
import io

import pytest

from app import table_import

OWN, THEIRS = "6200990000000000019", "6000990000000000912"
HEAD = ["交易时间", "交易金额", "收付标志", "对方账号", "账户余额"]


def owns(above):
    held, rows, out = 5000, [], io.StringIO()
    for at in range(6):
        held += 100 + at if at % 3 else -(100 + at)
        rows.append([f"2026-05-{at + 1:02d} 08:01:02", 100 + at, "收" if at % 3 else "付", f"60009900000000005{at:02d}", held])
    csv.writer(out).writerows([*above, HEAD, *rows])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    return [row["self_account"] for row in plan["rows"]]


@pytest.mark.parametrize("label", ["对方户名", "收款人", "受益人", "受益人名称", "转入方", "转入户名", "转出户名", "汇入户名", "收款公司", "收款账户名", "收款账户名称",
                                   "对方开户名", "对方账户名称", "往来户名", "对方（收款人）", "实际收款人", "供应商", "Payee"])
def test_the_number_behind_the_name_of_another_party_is_never_the_own_account(label):
    for above in ([[f"{label}：虚构乙 账号：{THEIRS}"]], [[label, "虚构乙", "账号", THEIRS]], [[label, "", "虚构乙", "", "账号", "", THEIRS]], [[f"{label}：虚构乙"], [f"账号：{THEIRS}"]],
                  [[label], ["户名：虚构乙"], [f"账号：{THEIRS}"]], [["户名：虚构甲"], [f"{label}：虚构乙", f"账号：{THEIRS}"]], [[f"{label}：All Invented Ltd 账号：{THEIRS}"]]):
        assert THEIRS not in owns(above), above


@pytest.mark.parametrize("above", [
    [["对方户名：全部", f"账号：{OWN}"]], [[f"对方户名：全部 账号：{OWN}"]], [["对方户名：", "", f"账号：{OWN}"]], [["对方户名", "", "账号", OWN]], [[f"对方户名： 账号：{OWN}"]],
    [["对方户名：--"], [f"账号：{OWN}"]], [["对方户名："], [f"账号：{OWN}"]], [["对方户名：全部 币种：人民币"], [f"账号：{OWN}"]], [["交易对手：ALL"], [f"账号：{OWN}"]], [["收款人：不限", f"账号：{OWN}"]],
    [["对方户名", "虚构乙", "对方账号", THEIRS, "账号", OWN]], [["对方户名：虚构乙", f"对方账号：{THEIRS}", f"账号：{OWN}"]], [[f"账号：{OWN}", "对方户名：全部", "对方账号：全部"]],
    [["本方信息"], ["户名：虚构甲", f"账号：{OWN}"], ["对方信息"], ["户名：虚构乙", f"账号：{THEIRS}"]]])
def test_a_label_with_nobody_behind_it_takes_the_own_account_from_nothing(above):
    """The conditions of a query name nobody (对方户名：全部), and a number called 对方账号 leaves the next one alone."""
    assert owns(above) == [OWN] * 6


def test_an_order_and_its_number_are_no_holder_and_account():
    for word in ("订单", "合同", "批次"):
        assert not owns([[word, "4200002026050112345"]])
    assert owns([["虚构甲", OWN]]) == [OWN] * 6


def test_a_party_named_by_a_number_is_a_party():
    """A wallet or a till names the person paid by a telephone number."""
    for above in ([["收款人：13800138000", f"账号：{THEIRS}"]], [["收款人", "13800138000", "账号", THEIRS]], [[f"收款人：13800138000 账号：{THEIRS}"]]):
        assert THEIRS not in owns(above), above
