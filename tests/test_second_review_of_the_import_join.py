"""Three points of the second review of the joined import rules (2026-12-30); every table is made up."""
import csv
import io
import json

import pytest

from app import table_amount_sign, table_import

OWN, NEXT = "6200990000000000019", "6228000000000000777"


def read(lines):
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    asked = [(record["source_row"], json.loads(record["details"][table_amount_sign.QUESTION])["reason"]) for record in plan["records"]
             if table_amount_sign.QUESTION in record["details"]]
    owns, ways = [], ""
    for row in plan["rows"]:
        side = "payee" if (row["payee_account"] or "").startswith("62") else "payer"
        owns.append(row[side + "_account"])
        ways += "i" if side == "payee" else "o"
    return owns, ways, asked


def two_statements(line, goes_on=False):
    balance, lines = 5000, [[f"账号：{OWN}"], ["交易时间", "交易金额", "收付标志", "对方账号", "账户余额"]]
    for at in range(8):
        if at == 4:
            lines.append(line)
            balance = balance if goes_on else 777000
        balance += 100 + at if at % 3 else -(100 + at)
        lines.append([f"2026-05-{at + 1:02d} 08:01:02", 100 + at, "收" if at % 3 else "付", f"60009900000000005{at:02d}", balance])
    return read(lines)


@pytest.mark.parametrize("line", [
    *([f"{label}：{NEXT}"] for label in ("账户代码", "账户编码", "账户ID", "账号编号", "存折号", "卡片编号", "账户标识", "一本通")),
    ["账户代码", NEXT], [f"账户代码（{NEXT}）"], ["户名：虚构乙", f"存折号：{NEXT}"]])
def test_a_line_with_a_number_begins_the_next_account_whatever_its_label_is(line):
    owns, _, asked = two_statements(line)
    assert owns == [OWN] * 4 + [NEXT] * 4 and asked == [(8, table_import.UNSAID_LABEL_REASON)]


@pytest.mark.parametrize("label", ["流水号", "网点编号", "客户号", "合同号", "对账单编号", "开户行行号", "账户代码"])
def test_a_number_of_something_else_or_the_same_account_begins_nothing(label):
    owns, _, asked = two_statements([f"{label}：{OWN if label == '账户代码' else NEXT}"])
    assert owns == [OWN] * 8 and not asked


def test_a_line_the_balance_runs_across_begins_nothing_unless_it_says_account():
    assert two_statements([f"流水号：{NEXT}"], goes_on=True)[0] == [OWN] * 8
    owns, _, asked = two_statements([f"账号：{NEXT}"], goes_on=True)
    assert owns == [OWN] * 4 + [NEXT] * 4 and asked == [(8, table_import.RUNS_ON_REASON)]  # The two contradict each other.
    owns, _, asked = two_statements([f"账号：{NEXT}"])
    assert owns == [OWN] * 4 + [NEXT] * 4 and not asked


@pytest.mark.parametrize("heading", ["交易方向(D:借|C:贷)", "借贷标志(D:借|C:贷)", "借贷标志(D借C贷)", "交易方向（D-借/C-贷）", "收支方向【借D贷C】"])
@pytest.mark.parametrize("above, balance", [(True, True), (True, False), (False, True), (False, False)])
def test_a_heading_that_explains_its_codes_is_the_direction_in_every_layout(heading, above, balance):
    held, lines = 5000, [[f"账号：{OWN}"]] if above else []
    lines.append([*([] if above else ["本方账号"]), "交易时间", "交易金额", heading, "对方账号", *(["账户余额"] if balance else [])])
    for at in range(6):
        held += -(100 + at) if at % 3 == 1 else 100 + at
        lines.append([*([] if above else [OWN]), f"2026-05-{at + 1:02d} 08:01:02", 100 + at, "D" if at % 3 == 1 else "C",
                      f"60009900000000005{at:02d}", *([held] if balance else [])])
    assert read(lines) == ([OWN] * 6, "ioiioi", [])


@pytest.mark.parametrize("heading", ["交易方向(D:贷|C:借)", "交易方向(1:借|0:贷)"])
def test_an_explanation_that_says_something_else_is_not_read_as_the_usual_one(heading):
    lines = [[f"账号：{OWN}"], ["交易时间", "交易金额", heading, "对方账号"]]
    lines += [[f"2026-05-0{at + 1} 08:01:02", 100 + at, "DC"[at % 2], f"6000990000000000{at}"] for at in range(4)]
    assert not read(lines)[0]


@pytest.mark.parametrize("letter", [None, "I", "O", "X"])
@pytest.mark.parametrize("minus_raises", [True, False])
def test_a_card_whose_balance_has_no_known_place_counts_and_asks_for_the_table(letter, minus_raises):
    """One day without clocks: the balance may stand before or after its payment, and the two readings are opposite."""
    held, lines = 5000, [["信用卡账户交易明细"], [f"卡号：{OWN}"], ["交易日期", *(["借贷标志"] if letter else []), "交易金额", "账户余额", "对方账号"]]
    for at, amount in enumerate((-100, 100, -50, -50, -100, 100)):
        lines.append(["2026-05-01", *([letter] if letter else []), amount, held, f"60009900000000005{at:02d}"])
        held += -amount if minus_raises else amount
    owns, _, asked = read(lines)
    assert len(owns) >= 5
    assert sum(reason.startswith(table_amount_sign.EITHER_WAY_REASON) for _, reason in asked) == 1


def test_a_card_whose_days_show_the_order_asks_nothing():
    held, lines = 5000, [["信用卡账户交易明细"], [f"卡号：{OWN}"], ["交易日期", "交易金额", "账户余额", "对方账号"]]
    for at, amount in enumerate((-120, 300, -55, -70, -130, 90)):
        held += amount
        lines.append([f"2026-05-0{at + 1}", amount, held, f"60009900000000005{at:02d}"])
    owns, _, asked = read(lines)
    assert len(owns) == 6 and not asked


THEIRS = "6200990000000000500"


@pytest.mark.parametrize("above, own", [
    ([["对方户名", "虚构乙", "账号", THEIRS]], None), ([["收款人：虚构乙", f"账号：{THEIRS}"]], None), ([[f"对方户名：虚构乙 账号：{THEIRS}"]], None),
    ([["收款人：虚构乙"], ["开户行：虚构银行"], [f"账号：{THEIRS}"]], None), ([["对方信息"], ["户名：虚构乙", f"账号：{THEIRS}"]], None),
    ([["Payee: Yi", f"Account No: {THEIRS}"]], None), ([["付款方：虚构公司", f"账号：{THEIRS}"]], None),
    ([[f"户名：虚构甲 账号：{OWN} 对方户名：虚构乙 账号：{THEIRS}"]], OWN), ([["对方户名：虚构乙", f"账号：{THEIRS}", "户名：虚构甲", f"账号：{OWN}"]], OWN),
    ([[f"对方户名：虚构乙 对方账号：{THEIRS} 账号：{OWN}"]], OWN), ([["对方信息"], ["户名：虚构乙", f"账号：{THEIRS}"], ["户名：虚构甲", f"账号：{OWN}"]], OWN),
    ([["收款：100.00 付款：200.00"], [f"账号：{OWN}"]], OWN), ([["客户名称：对方科技有限公司", f"账号：{OWN}"]], OWN), ([[f"账号：{OWN}", "收款人：虚构乙"]], OWN),
    ([["付款人：虚构甲"], ["查询期间：2026-01-01至2026-02-01"], [f"账号：{OWN}"]], OWN)])
def test_the_number_of_the_other_party_above_the_table_is_never_the_own_account(above, own):
    held, lines = 5000, [*above, ["交易时间", "交易金额", "收付标志", "对方账号", "账户余额"]]
    for at in range(6):
        held += 100 + at if at % 3 else -(100 + at)
        lines.append([f"2026-05-0{at + 1} 08:01:02", 100 + at, "收" if at % 3 else "付", f"60009900000000005{at:02d}", held])
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert [row["self_account"] for row in plan["rows"]] == ([own] * 6 if own else [])
    asked = plan["documents"][0].get(table_import.COLUMN_QUESTIONS) or []
    assert [(question["reason_code"], question["rows"]) for question in asked] == ([] if own else [("unknown_table", 6)])


@pytest.mark.parametrize("label", ["账户代码", "账户编码", "账户ID", "账号编号", "账户序号", "存折号", "折号", "卡片编号", "主账号", "Account ID", "账号"])
@pytest.mark.parametrize("form", ["one cell", "two cells", "below another name"])
def test_an_account_opened_where_the_one_above_ends_at_nothing_is_its_own(label, form):
    """Two balances that meet at 0.00 join by chance (ruling of 2026-12-30)."""
    between = {"one cell": [[f"{label}：{NEXT}"]], "two cells": [[label, NEXT]], "below another name": [["户名：虚构丙"], [f"{label}：{NEXT}"]]}[form]
    paid = lambda day, amount, way, balance: [f"2026-05-0{day} 08:01:02", amount, way, f"600099000000000050{day}", balance]
    owns, ways, asked = read([[f"账号：{OWN}"], ["交易时间", "交易金额", "收付标志", "对方账号", "账户余额"], paid(1, 100, "收", 100), paid(2, 100, "付", 0),
                              *between, paid(3, 4000, "收", 4000), paid(4, 50, "付", 3950), paid(5, 60, "付", 3890)])
    assert owns == [OWN] * 2 + [NEXT] * 3 and ways == "ioioo"
    # From 0.00 every new account starts: the balance contradicts a line that says 账号 in nothing.
    assert [reason for _, reason in asked] == ([] if label == "账号" else [table_import.UNSAID_LABEL_REASON])


@pytest.mark.parametrize("title, asks", [
    ("贷款账户明细", True), ("个人贷款还款明细", True), ("房贷账户明细", True), ("交易明细", True), ("信用卡账户交易明细", False), ("信用卡还款明细", False)])
@pytest.mark.parametrize("heading, flag", [("借贷标志", "贷"), ("借贷标志", "C"), ("交易方向(D:借|C:贷)", "C")])
def test_the_title_of_a_loan_takes_no_question_away(title, asks, heading, flag):
    held, lines = 50000, [[title], [f"账号：{OWN}"], ["交易时间", "交易金额", heading, "对方账号", "账户余额", "摘要"]]
    for at in range(6):
        held -= 1000 + at
        lines.append([f"2026-05-0{at + 1} 08:01:02", 1000 + at, flag, f"60009900000000005{at:02d}", held, "归还贷款"])
    owns, ways, asked = read(lines)
    assert (owns, ways) == ([OWN] * 6, "iiiiii") and [reason for _, reason in asked] == [table_amount_sign.BOOK_DOUBT_REASON] * asks
