"""The days and amounts a question names are the ones searched, or the answer says so. Synthetic books."""
from datetime import date
from decimal import Decimal
import json

import pytest

from app.services import canvas_limits, case_database_review
from test_canvas_hours import CUT, NAMED, WHOLE, answer, books, results  # noqa: F401
from test_canvas_query import binding, desktop, register, send  # noqa: F401

OUT, IN = {"payer": "本方"}, {"payee": "本方"}
MARKED = "没有确认按问到的"
APRIL = "4 月 1 日到 4 月 15 日之间付出几笔？"


def each(answer, cases):  # noqa: F811
    for question, first, again, has, lacks in cases:
        shown = answer(question, *first, again=again)
        assert MARKED not in shown and NAMED not in shown, shown
        assert all(one in shown for one in has) and not any(one in shown for one in lacks), (question, first, shown)


def test_a_search_that_misses_the_days_is_sent_back(answer):  # noqa: F811
    whole = [{**OUT, "when": "4月1日到4月15日"}]
    each(answer, [(APRIL, [first], whole, ["23,500.40", "5,000.00", "1,860.00"], ["USD"]) for first in (
        {**OUT, "when": "4月1日到4月10日"}, {**OUT, "when": "4月"}, OUT, {**OUT, "when": "5月"})] + [
        ("五月份付出几笔？", [OUT], [{**OUT, "when": "5月"}], ["41,200.00"], ["23,500.40"]),
        ("2026 年 5 月 4 日那天发生了什么交易？", [{}], [{"when": "2026年5月4日"}], ["41,200.00"], ["88,000.00"])])


def test_a_search_that_misses_the_amount_is_sent_back(answer):  # noqa: F811
    whole = [{**IN, "over": "30000"}]
    each(answer, [("超过三万的收款有哪几笔？", [first], whole, ["88,000.00", "64,000.00", "36,000.00", "30,250.00"], ["15,600.00"]) for first in (
        {**IN, "over": "50000"}, IN, {**IN, "over": "3000"}, {**IN, "at_least": "30000"}, {**IN, "at_least": "40000", "at_most": "90000"})] + [
        ("一千元及以下的付款有几笔？", [{**OUT, "over": "1000"}], [{**OUT, "at_most": "1000"}], ["975.25", "600.00", "450.75"], ["41,200.00"]),
        ("一千块以下的有几笔，分别是什么？", [{}], [{"at_most": "1000"}], ["975.25", "600.00", "450.75"], ["88,000.00", "22 笔"]),
        ("五千元以上的付款有几笔？", [{**OUT, "over": "5000"}], [{**OUT, "at_least": "5000"}], ["5,000.00"], ["3,000.00"]),
        ("1000到5000元之间的付款有几笔？", [{**OUT, "at_least": "1000"}], [{**OUT, "at_least": "1000", "at_most": "5000"}], ["| CNY | 4 | 12,000.80 |"], ["41,200.00"])])


def test_hours_left_out_altogether_are_sent_back(answer):  # noqa: F811
    each(answer, [("5月晚上十点到凌晨一点付出几笔？", [{**OUT, "when": "5月"}], [{**OUT, **WHOLE, "when": "5月"}], ["3,000.00"], ["54,875.75", "41,200.00"])])
    assert "54,875.75" in (shown := answer("5月晚上十点到凌晨一点付出几笔？", {**OUT, "when": "5月"}, again=[])) and "没有确认按问到的每天 22:00 至次日 01:00查全" in shown


def test_all_conditions_of_one_question_belong_to_one_search(answer):  # noqa: F811
    question, whole = "5月超过一万的付款有几笔？", {**OUT, "when": "5月", "over": "10000"}
    parts = [{**OUT, "when": "5月"}, {**OUT, "over": "10000"}]
    each(answer, [(question, parts, [whole], ["41,200.00"], ["23,500.40", "9,700.50"]), (question, [{**OUT, "when": "5月", "over": "20000"}], [whole], ["41,200.00"], ["23,500.40"]),
                  ("5月晚上十点到凌晨一点超过一千的付款有几笔？", [{**OUT, **CUT, "when": "5月", "over": "5000"}], [{**OUT, **WHOLE, "when": "5月", "over": "1000"}], ["3,000.00"], ["41,200.00"])])


def test_what_is_still_missed_is_named_and_nothing_found_is_lost(answer):  # noqa: F811
    shown = answer(APRIL, {**OUT, "when": "4月1日到4月10日"}, again=[{**OUT, "when": "4月1日到4月11日"}])
    assert "2026-04-10" in results(shown)[0] and "没有确认按问到的2026-04-01 至 2026-04-15查全，以上结果可能不全，或含有不符合的流水。" in shown
    assert MARKED in answer("超过三万的收款有哪几笔？", {**IN, "over": "50000"}, late=True)
    # Another person in the second round is no answer to the first.
    assert MARKED not in answer("5月付给测试周二几笔？", {"payee": "测试周二"}, again=[{"payee": "测试周二", "when": "5月"}])
    shown = answer("5月付给测试周二和测试吴三几笔？", {"payee": "测试周二"}, {"payee": "测试吴三"}, again=[{"payee": "测试周二", "when": "5月"}])
    assert MARKED in shown and "测试吴三" in shown


def test_a_wrong_search_that_was_put_right_is_not_shown(answer):  # noqa: F811
    each(answer, [("一千块以下的付款有几笔，分别是什么？", [{**OUT, "over": "1000"}, {**OUT, "at_most": "1000"}], None, ["975.25", "600.00", "450.75"], ["41,200.00", "超过 1,000"]),
                  ("五月份付出几笔？", [OUT, {**OUT, "when": "5月"}], None, ["41,200.00"], ["23,500.40"]),
                  (APRIL, [{**OUT, "when": "4月1日到4月10日"}, {**OUT, "when": "4月1日到4月15日"}], None, ["1,860.00"], ["2026-04-01 至 2026-04-10"])])


def test_right_searches_are_left_as_they_are(answer):  # noqa: F811
    for question, searches in [
            (APRIL, [{**OUT, "when": "4月1日到4月7日"}, {**OUT, "when": "4月8日到4月15日"}]),
            ("4月1日到4月15日付出几笔？其中4月3日到4月7日几笔？", [{**OUT, "when": "4月1日到4月15日"}, {**OUT, "when": "4月3日到4月7日"}]),
            ("4月和5月各付出几笔？", [{**OUT, "when": "4月"}, {**OUT, "when": "5月"}]), ("4月和5月各付出几笔？", [{**OUT, "when": "4月到5月", "by": "月份"}]),
            ("五月份付出几笔？", [{**OUT, "by": "月份"}]), ("五月份收了多少？一共付出多少？", [{**IN, "when": "5月"}, OUT]),
            ("一共收了多少？超过三万的有几笔？", [IN, {**IN, "over": "30000"}]), ("超过一万的付款有几笔？其中两万以上的有几笔？", [{**OUT, "over": "10000"}, {**OUT, "at_least": "20000"}]),
            ("4月1日到4月15日付出几笔？只看超过两千的有几笔？", [{**OUT, "when": "4月1日到4月15日"}, {**OUT, "when": "4月1日到4月15日", "over": "2000"}]),
            ("4月3日那笔两万多的付给谁？", [{**OUT, "when": "4月3日"}]), ("4月7日付的5000元是付给谁的？", [{**OUT, "at_least": "5000", "at_most": "5000"}]),
            ("4月7日借给周二的钱后来还了吗？", [{"payer": "测试周二"}]), ("七月份有流水吗？", [{"when": "7月"}]), ("去年5月付出多少？", [OUT]),
            ("付款超过三万的对方有谁？", [{**OUT, "by": "对方"}]), ("他付给青石建材的超过三万吗？", [{**OUT, "payee": "测试青石建材"}]),
            ("5月以后付出几笔？", [{**OUT, "when": "5月以后"}])]:
        shown = answer(question, *searches)
        assert MARKED not in shown and len(results(shown)) + shown.count("没有查到流水：") == len(searches), (question, shown)


@pytest.mark.parametrize("given, noted", [({"over": "30000"}, False), ({"over": "50000"}, True), ({}, True)])
def test_a_file_says_which_condition_it_misses(books, client, desktop, given, noted):  # noqa: F811
    grant = register(desktop, binding(client, books))
    made = json.loads(send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": case_database_review.EXPORT_TOOL, "arguments": {"conditions": {**IN, **given}, "each": True}, "question": "把超过三万的收款导出成 Excel"}})["content"][0]["text"])
    assert any(MARKED + "金额超过 30,000查全，本表可能不全" in one for one in made.get("notes", ())) is noted, made


BOOKS = date(2026, 1, 3), date(2026, 6, 30)


@pytest.mark.parametrize("question, found", [
    ("超过三万的收款", {"over": 30000}), ("不超过三万元的付款", {"at_most": 30000}), ("三万以上的付款", {"at_least": 30000}), ("一千块以下的有几笔", {"at_most": 1000}),
    ("一千元及以下的有几笔", {"at_most": 1000}), ("不到两千的", {"under": 2000}), ("不低于1.5万元的", {"at_least": 15000}), ("没有超过五百元的", {"at_most": 500}),
    ("单笔超过1,000.50元的", {"over": "1000.50"}), ("1万到5万之间的付款", {"at_least": 10000, "at_most": 50000}), ("三千以上五万以下的", {"at_least": 3000, "at_most": 50000}),
    ("三万五千以上的付款", {"at_least": 35000}), ("十五万以上的", {"at_least": 150000}), ("一百零五元以上的", {"at_least": 105}), ("一千零五十元以上的", {"at_least": 1050}),
    ("一万零五百元以上的", {"at_least": 10500}), ("超过5000美元的付款", {"over": 5000}),
    *((one, None) for one in ("一到五万的付款", "两三千以上的", "三万五以上的", "十几万以上的", "超过一万不到五万的", "付款总额超过三万的有谁", "付给周二的超过三万吗", "收款超过三万的对方",
                              "超过30天的", "除了超过三万的以外", "超过三万的不算", "余额超过三万的", "4月1日那笔三万的", "每月超过三万的"))])
def test_the_amount_limits_of_a_question(question, found):
    assert canvas_limits.limits(question) == ([{name: Decimal(value) for name, value in found.items()}] if found else [])


@pytest.mark.parametrize("question, found", [
    ("4月1日到4月15日的流水", "0401 0415"), ("4 月 1 日到 15 日有哪些", "0401 0415"), ("五月份收了多少", "0501 0531"), ("2026年5月4日那天", "0504 0504"),
    ("2026-04-01到2026-04-15的", "0401 0415"), ("5月以后收了多少", "0501 0630"), ("5月之前的", "0103 0430"), ("2026年上半年", "0101 0630"), ("2026年第一季度", "0101 0331"),
    ("七月份有流水吗", "0701 0731"),
    *((one, None) for one in ("去年5月", "上个月", "最近三个月", "4到5月收了多少", "4、5月收了多少", "5月底", "5月初", "5月前10天", "5月第一周", "除了5月收了多少", "5月以外的", "每月5日", "哪个月最多"))])
def test_the_periods_of_a_question(question, found):
    told = [f"{a:%m%d} {b:%m%d}" for _, a, b in canvas_limits.periods(question, *BOOKS)]
    assert told == ([found] if found else [])


def test_a_month_that_the_books_have_twice_is_not_guessed():
    assert canvas_limits.periods("五月份收了多少", date(2025, 1, 1), date(2026, 6, 30)) == []
    assert len(canvas_limits.periods("2025年五月份收了多少", date(2025, 1, 1), date(2026, 6, 30))) == 1
