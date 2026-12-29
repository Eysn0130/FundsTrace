"""A unit written beside a table and not in its headings (2026-12-29): each form but one counted plain yuan."""
import csv
import io
from decimal import Decimal

import pytest

from app import table_import

HEAD = ["交易时间", "本方账号", "交易金额", "收付标志", "余额", "对方账号", "对方户名", "摘要"]
OWN = "6200990000000000001"
WORDS = ["万元", "千元", "百万元", "人民币万元", "萬元", "万美元", "分", "角", "USD 000s", "（万元）"]
SCALE = {"万元": "125000.00", "千元": "12500.00", "人民币万元": "125000.00", "萬元": "125000.00", "（万元）": "125000.00", "角": "1.25"}


def _rows(start=0, amount="12.50"):
    return [[f"2026-05-0{n + start} 08:01:02", OWN, amount, "收", str(100 + 12.5 * (n + start)), "6200880000000000019", "虚构甲", "货款"]
            for n in range(1, 4)]


def _plan(above=(), between=(), below=(), head=HEAD, name="a.csv", amount="12.50"):
    out = io.StringIO()
    csv.writer(out).writerows([*above, head, *_rows(amount=amount), *between, *_rows(3, amount), *below])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name=name)


def _amounts(*args, **kwargs):
    return [str(row["amount"]) for row in _plan(*args, **kwargs)["rows"]]


def _waits(*args, **kwargs):
    plan = _plan(*args, **kwargs)
    return not plan["rows"] and "unknown_unit" in {record["reason_code"] for record in plan["records"]}


BESIDE = {
    "one cell": lambda word: [[f"单位：{word}"]], "two cells": lambda word: [["单位", word]], "colon": lambda word: [["单位：", word]],
    "金额单位": lambda word: [["金额单位", word]], "behind the account": lambda word: [["账号", OWN, "单位", word]],
    "behind the currency": lambda word: [["户名", "虚构甲", "币种", "人民币", "单位", word]],
    "behind a title": lambda word: [["交易明细", "", "单位", word]], "the line below": lambda word: [["单位"], [word]],
    "a print date": lambda word: [[f"打印日期：2026-06-01 单位：{word}"]]}
ALONE = {
    "alone": lambda word: [[word]], "far right": lambda word: [["", "", "", "", "", "", word]],
    "brackets": lambda word: [[f"（{word.strip('（）')}）"]], "a title": lambda word: [[f"交易明细（{word.strip('（）')}）"]]}


@pytest.mark.parametrize("form", BESIDE)
@pytest.mark.parametrize("word", WORDS)
def test_the_word_beside_unit_is_the_unit_of_the_table(form, word):
    plan = _plan(BESIDE[form](word))
    if word in SCALE:
        assert [str(row["amount"]) for row in plan["rows"]] == [SCALE[word]] * 6
        assert Decimal(str(plan["rows"][0]["balance"])) == 9 * Decimal(SCALE[word])
    else:
        assert not plan["rows"]


@pytest.mark.parametrize("form", ALONE)
@pytest.mark.parametrize("word", WORDS)
def test_a_unit_without_the_word_unit_is_asked(form, word):
    assert _waits(ALONE[form](word))


@pytest.mark.parametrize("form", [*BESIDE, *ALONE])
@pytest.mark.parametrize("word", WORDS)
def test_between_the_payments_it_is_asked(form, word):
    assert _waits(between=({**BESIDE, **ALONE}[form])(word))


@pytest.mark.parametrize("form", [*BESIDE, *ALONE])
@pytest.mark.parametrize("word", ["元", "人民币元", "圆"])
def test_yuan_holds_nothing(form, word):
    lines = ({**BESIDE, **ALONE}[form])(word)
    assert _amounts(lines) == ["12.50"] * 6
    if form != "behind the currency":
        assert _amounts(between=lines) == ["12.50"] * 6


@pytest.mark.parametrize("name", ["万元.csv", "流水（万元）.csv", "单位万元.csv", "流水_万元.csv", "流水（万元）/a.csv", "流水（万美元）.csv"])
def test_a_name_asks_only_where_the_table_names_no_unit(name):
    assert _waits(name=name)
    assert _amounts([["单位：元"]], name=name) == ["12.50"] * 6
    assert _amounts(head=[f"{text}(元)" if text in {"交易金额", "余额"} else text for text in HEAD], name=name) == ["12.50"] * 6


@pytest.mark.parametrize("line", [
    "万元户补贴明细", "虚构万元科技有限公司", "注册资本 500万元", "注册资本500万元人民币", "起点金额5万元", "日累计限额 5 万元", "虚构银行分行", "角色", "部分",
    "客户经理：万元", "千元机专卖店交易明细", "单位名称：虚构万元公司"])
def test_other_words_with_the_same_letters_say_nothing(line):
    assert _amounts([[line]]) == ["12.50"] * 6
    assert _amounts(name=f"{line}.csv") == ["12.50"] * 6


@pytest.mark.parametrize("cells", [["户名", "万元"], ["客户经理", "万元"], ["授信额度", "500", "万元"]])
def test_a_name_or_the_unit_of_one_figure_is_not_the_tables(cells):
    assert _amounts([cells]) == ["12.50"] * 6


@pytest.mark.parametrize("word", ["万元", "分", "角"])
def test_a_remark_states_no_unit(word):
    read = _amounts(between=[["", "", "", "", "", "", "", word]])
    assert set(read) == {"12.50"} and len(read) >= 3  # A lone 万元 may begin another table: the rows below may be asked about.


def _scaled(word):
    return [f"{text}({word})" if text in {"交易金额", "余额"} else text for text in HEAD]


def test_the_heading_and_the_line_agree_or_are_asked():
    for lines in ([["单位", "万元"]], [["交易明细（万元）"]]):
        assert _amounts(lines, head=_scaled("万元")) == ["125000.00"] * 6
        assert _amounts(lines, head=_scaled("元")) == []
        assert _amounts(lines, amount="12.50元") == []
    assert _waits([["单位", "万元"], ["金额单位：千元"]]) and _waits([["单位", "万元"], ["单位：元"]])


@pytest.mark.parametrize("lines", [[["单位", "万元"]], [["单位：万元"]], [["本表金额以万元列示"]]])
def test_the_heading_printed_again_goes_on_under_the_same_unit(lines):
    assert _amounts(lines, between=[HEAD]) == ["125000.00"] * 6
    assert _amounts([["交易明细（万元）"]], between=[HEAD]) == []


def test_each_page_may_say_its_own_unit():
    assert _amounts([["单位", "万元"]], between=[["单位", "万元"], HEAD]) == ["125000.00"] * 6
    assert _amounts([["单位", "万元"]], between=[["单位", "元"], HEAD]) == ["125000.00"] * 3 + ["12.50"] * 3
    assert _amounts([["单位", "万元"]], below=[["单位：万元"]]) == ["125000.00"] * 6


def test_the_answer_must_be_what_the_line_says():
    out = io.StringIO()
    csv.writer(out).writerows([["交易明细（万元）"], HEAD, *_rows()])

    def answered(word):
        with table_import.region_readings(units={("table.csv", 2): {3: word, 5: word}}):
            plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
        return [str(row["amount"]) for row in plan["rows"]]
    assert answered("万元") == ["125000.00"] * 3 and answered("千元") == []
