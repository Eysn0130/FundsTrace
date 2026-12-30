"""Lists of other people's numbers under a plain 账号 or 卡号 (2026-12-29): nobody's own account until the user says so."""
import csv
import io

import pytest

from app import table_import

NAMES = ["虚构甲", "虚构乙", "虚构丙", "虚构丁", "虚构戊", "虚构己"]
NUMBER = [f"62009900000000{n * 7:05d}" for n in range(1, 7)]
PAYER = "6200880000000009999"


def _plan(heads, rows, above=()):
    out = io.StringIO()
    csv.writer(out).writerows([*above, heads, *rows])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


def _rows(*cells, count=6):
    return [[f"2026-05-0{n + 1} 08:01:02", *(cell(n) if callable(cell) else cell for cell in cells)] for n in range(count)]


def _asked(plan):
    asked = plan["documents"][0].get("pending_mapping") or []
    return not plan["rows"] and [entry["field"] for entry in asked] == ["self_account"] and "对方账号" in asked[0]["reason"]


def money(n):
    return f"{100 + 3 * n}.00"


LISTS = {
    "payroll": (["交易时间", "姓名", "账号", "交易金额", "收付标志"], _rows(NAMES.__getitem__, NUMBER.__getitem__, money, "付")),
    "payroll cards": (["交易时间", "姓名", "卡号", "交易金额", "借贷标志"], _rows(NAMES.__getitem__, NUMBER.__getitem__, money, "借")),
    "payroll batch": (["交易时间", "批次号", "账号", "户名", "交易金额", "借贷标志"], _rows("B001", NUMBER.__getitem__, NAMES.__getitem__, money, "借")),
    "fees": (["交易时间", "缴费人", "账号", "交易金额", "收付标志"], _rows(NAMES.__getitem__, NUMBER.__getitem__, money, "收")),
    "no names": (["交易时间", "卡号", "交易金额", "收付标志", "摘要"], _rows(NUMBER.__getitem__, money, "付", "工资")),
    "a number twice": (["交易时间", "姓名", "账号", "交易金额", "收付标志"], _rows(lambda n: NAMES[n % 3], lambda n: NUMBER[n % 3], money, "付")),
    "a balance on every number once": (["交易时间", "账号", "户名", "交易金额", "余额", "收付标志"], _rows(NUMBER.__getitem__, NAMES.__getitem__, money, lambda n: f"{500 + n}.00", "付")),
}


@pytest.mark.parametrize("above", [(), [[f"单位账号：{PAYER}"]], [["代发工资清单"]]])
@pytest.mark.parametrize("form", LISTS)
def test_a_list_of_numbers_waits_with_one_question(form, above):
    assert _asked(_plan(*LISTS[form], above))


def test_one_balance_over_several_numbers_speaks_for_the_other_side():
    heads = ["交易时间", "账号", "户名", "交易金额", "余额", "收付标志"]
    left = [9000 - sum(100 + 3 * k for k in range(n + 1)) for n in range(6)]
    plan = _plan(heads, _rows(NUMBER.__getitem__, NAMES.__getitem__, money, lambda n: f"{left[n]}.00", "付"))
    assert _asked(plan) and "同一本账" in plan["documents"][0]["pending_mapping"][0]["reason"]


@pytest.mark.parametrize("word", [["代发工资"], ["代收学费"], ["单位账户：虚构公司"]])
def test_one_number_on_every_row_is_asked_only_where_the_headings_speak_of_a_list(word):
    heads, rows = LISTS["payroll"]
    rows = [[*row[:2], NUMBER[0], *row[3:]] for row in rows]
    assert _asked(_plan(heads, rows, [word]))
    assert len(_plan(heads, rows)["rows"]) == 6
    # What a payment says of itself is no such list.
    assert len(_plan([*heads, "摘要"], [[*row, word[0]] for row in rows])["rows"]) == 6


def _books(each, turn=False):
    """Two accounts, each with its own running balance, its rows together or mixed."""
    left, rows = {}, []
    for n in range(2 * each):
        own = NUMBER[n % 2 if turn else n // each]
        left[own] = left.get(own, 1000 * (1 + NUMBER.index(own))) - (100 + 3 * n)
        rows.append([f"2026-05-{n + 1:02d} 08:01:02", own, money(n), f"{left[own]}.00", "付"])
    return ["交易时间", "账号", "交易金额", "余额", "收付标志"], rows


@pytest.mark.parametrize("heads, rows, above", [
    (["交易时间", "账号", "户名", "交易金额", "收付标志", "对方账号", "对方户名"], _rows(NUMBER.__getitem__, NAMES.__getitem__, money, "付", PAYER, "虚构公司"), ()),
    (["交易时间", "账号", "交易金额", "收付标志", "对方户名"], _rows(NUMBER.__getitem__, money, "付", "虚构公司"), ()),
    (["交易时间", "账号", "户名", "交易金额", "收付标志"], _rows(NUMBER.__getitem__, "虚构甲", money, "付"), ()),
    (["交易时间", "本方账号", "户名", "交易金额", "收付标志"], _rows(NUMBER.__getitem__, NAMES.__getitem__, money, "付"), ()),
    (*_books(4), ()), (*_books(4, turn=True), ()),
    (["交易时间", "账号", "户名", "交易金额", "收付标志"], _rows(NUMBER[0], NAMES[0], money, "付"), ()),
    (["交易时间", "账号", "户名", "交易金额", "收付标志"], _rows(NUMBER[0], NAMES[0], money, "付"), [[f"账号：{NUMBER[0]}", "代发工资户"]]),
], ids=["another account beside", "another name beside", "one holder", "本方账号", "two books", "two books mixed", "one account", "stated above"])
def test_true_statements_of_several_accounts_count(heads, rows, above):
    plan = _plan(heads, rows, above)
    assert len(plan["rows"]) == len(rows) and "pending_mapping" not in plan["documents"][0]


def _said(form, above, **more):
    heads, rows = LISTS[form]
    out = io.StringIO()
    csv.writer(out).writerows([*above, heads, *rows])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv",
                              mapping={"trade_time": "交易时间", "amount": "交易金额", "direction": "收付标志", **more})


@pytest.mark.parametrize("above", [f"账号：{PAYER}", f"单位账号：{PAYER}", f"代发账号：{PAYER}"])
@pytest.mark.parametrize("form, sides", [("payroll", ("payer_account", "payee_account")), ("fees", ("payee_account", "payer_account"))])
def test_the_answer_the_other_side_s_takes_the_own_account_from_above(form, sides, above):
    plan = _said(form, [[above]], counter_account="账号")
    assert [tuple(row[side] for side in sides) for row in plan["rows"]] == [(PAYER, number) for number in NUMBER]
    assert "pending_mapping" not in plan["documents"][0]


def test_the_answer_own_numbers_counts_each_under_its_account_and_no_other_answer_does():
    plan = _said("payroll", [[f"单位账号：{PAYER}"]], self_account="账号")
    assert [row["payer_account"] for row in plan["rows"]] == NUMBER and "pending_mapping" not in plan["documents"][0]
    assert not _said("payroll", [], counter_account="账号")["rows"]  # Nobody has named the own account.
