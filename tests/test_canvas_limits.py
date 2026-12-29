"""The days and amounts a question names are the ones searched, or the answer says so. Synthetic books."""
from datetime import date, timedelta
from decimal import Decimal
from itertools import permutations
import json
import operator
import re

import pytest

from app.services import canvas_answer, canvas_dates, canvas_limits, case_database_review
from test_canvas_hours import CUT, NAMED, WHOLE, answer, books, results  # noqa: F401
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import SECOND_ROWS


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """The books are of 2026, and the computer is a year ahead."""
    def on(day):
        monkeypatch.setattr(canvas_dates, "today", lambda: day)
    on(date(2027, 3, 1))
    return on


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
        {**IN, "over": "50000"}, IN, {**IN, "over": "3000"}, {**IN, "at_least": "40000", "at_most": "90000"})] + [
        ("一千元及以下的付款有几笔？", [{**OUT, "over": "1000"}], [{**OUT, "at_most": "1000"}], ["975.25", "600.00", "450.75"], ["41,200.00"]),
        ("一千块以下的有几笔，分别是什么？", [{}], [{"at_most": "1000"}], ["975.25", "600.00", "450.75"], ["88,000.00", "22 笔"]),
        ("五千元以上的付款有几笔？", [{**OUT, "over": "6000"}], [{**OUT, "at_least": "5000"}], ["5,000.00"], ["3,000.00"]),
        # The figure itself in or out is put right without asking back.
        ("五千元以上的付款有几笔？", [{**OUT, "over": "5000"}], None, ["5,000.00"], ["3,000.00"]),
        ("1000到5000元之间的付款有几笔？", [{**OUT, "at_least": "1000"}], [{**OUT, "at_least": "1000", "at_most": "5000"}], ["| CNY | 4 | 12,000.80 |"], ["41,200.00"])])


def test_hours_left_out_altogether_are_sent_back(answer):  # noqa: F811
    each(answer, [("5月晚上十点到凌晨一点付出几笔？", [{**OUT, "when": "5月"}], [{**OUT, **WHOLE, "when": "5月"}], ["3,000.00"], ["54,875.75", "41,200.00"])])
    # Sent back in vain, the program searches the days and hours itself (canvas_limits.search).
    assert "3,000.00" in (shown := answer("5月晚上十点到凌晨一点付出几笔？", {**OUT, "when": "5月"}, again=[])) and "每晚 22:00 至次日 01:00" in results(shown)[0] and "没有确认" not in shown


def test_what_is_still_missed_is_named_and_nothing_found_is_lost(answer):  # noqa: F811
    shown = answer(APRIL, {**OUT, "when": "4月1日到4月10日"}, again=[{**OUT, "when": "4月1日到4月11日"}])
    assert "2026-04-01 至 2026-04-15" in results(shown)[0] and "没有确认" not in shown
    shown = answer("4月1日到4月15日付给测试远山物流几笔？", {**OUT, "payee": "测试远山物流", "when": "4月1日到4月10日"}, again=[{**OUT, "payee": "测试远山物流", "when": "4月1日到4月11日"}])
    assert "收款方：测试远山物流；时间：2026-04-01 至 2026-04-15" in results(shown)[0] and "1,860.00" in shown and "没有确认" not in shown
    assert MARKED in answer("超过三万的收款有哪几笔？", {**IN, "over": "50000"}, late=True)
    # Another person in the second round is no answer to the first.
    assert MARKED not in answer("5月付给测试周二几笔？", {"payee": "测试周二"}, again=[{"payee": "测试周二", "when": "5月"}])
    shown = answer("5月付出几笔？", {"payee": "测试周二"}, {"payee": "测试吴三"}, again=[{"payee": "测试周二", "when": "5月"}])
    assert "测试" not in results(shown)[0] and "2026-05-01 至 2026-05-31" in results(shown)[0] and "测试吴三" in shown and MARKED not in shown


def test_a_wrong_search_that_was_put_right_is_not_shown(answer):  # noqa: F811
    each(answer, [("一千块以下的付款有几笔，分别是什么？", [{**OUT, "over": "1000"}, {**OUT, "at_most": "1000"}], None, ["975.25", "600.00", "450.75"], ["41,200.00", "超过 1,000"]),
                  ("五月份付出几笔？", [OUT, {**OUT, "when": "5月"}], None, ["41,200.00"], ["23,500.40"]),
                  (APRIL, [{**OUT, "when": "4月1日到4月10日"}, {**OUT, "when": "4月1日到4月15日"}], None, ["1,860.00"], ["2026-04-01 至 2026-04-10"])])


MONTHS = [{**OUT, "when": f"{month}月"} for month in (4, 5, 6)]
LARGE = {**OUT, "when": "5月", "over": "10000"}


# What stands first: the results that kept to all that was asked.
FIRST = {
    "4 月 1 日到 4 月 15 日之间付出几笔？": {"付款方：本方；时间：2026-04-01 至 2026-04-15"},
    "4月到6月付出多少？": {"付款方：本方；时间：2026-04-01 至 2026-06-30"},
    "五月份付出几笔？": {"付款方：本方；时间：2026-05-01 至 2026-05-31", "流水号：SYN0007"},
    "2026年付出多少？": {"付款方：本方", "付款方：本方；时间：2026-01-01 至 2026-12-31"},
    "5月5日晚上十点到凌晨一点转过钱吗？": {"2026-05-05 每晚 22:00 至次日 01:00"},
    "5月晚上十点到凌晨一点转过钱吗？": {"2026-05-01 至 2026-05-31 每晚 22:00 至次日 01:00"},
    "今年付出多少？其中5月付出多少？": {"无：付款方：本方；时间：2027-01-01 至 2027-12-31", "付款方：本方；时间：2026-05-01 至 2026-05-31"},
    "一共付出多少？5月付出多少？": {"付款方：本方", "付款方：本方；时间：2026-05-01 至 2026-05-31"},
    "最近三个月付出多少，5月付出多少？": {"无：付款方：本方；时间：2026-12-02 至 2027-03-01", "付款方：本方；时间：2026-05-01 至 2026-05-31"},
    "5月付出和今年付出多少？": {"付款方：本方；时间：2026-01-01 至 2026-12-31", "付款方：本方；时间：2026-05-01 至 2026-05-31"},
    "大额付款有几笔？超过三万的有几笔？": {"付款方：本方", "付款方：本方；金额超过 10,000", "付款方：本方；金额超过 30,000"},
    "一万多的付款有几笔，超过三万的付款有几笔？": {"付款方：本方；金额超过 30,000", "付款方：本方；金额不低于 10,000；金额不到 20,000"},
    "不到一千的付款不算，还有几笔？": {"付款方：本方；金额不低于 1,000"},
    "除5月外付出几笔？": {"付款方：本方", "付款方：本方；时间：2026-04-01 至 2026-04-30", "付款方：本方；时间：2026-06-01 至 2026-06-30"},
    "4月和5月各付出几笔？": {"付款方：本方；时间：2026-04-01 至 2026-04-30", "付款方：本方；时间：2026-04-01 至 2026-05-31", "付款方：本方；时间：2026-05-01 至 2026-05-31"},
    "4月1日到4月15日付出几笔？其中4月3日到4月7日几笔？": {"付款方：本方；时间：2026-04-01 至 2026-04-15", "付款方：本方；时间：2026-04-03 至 2026-04-07"},
    "五月份收了多少？一共付出多少？": {"付款方：本方", "收款方：本方；时间：2026-05-01 至 2026-05-31"},
    "一共收了多少？超过三万的有几笔？": {"收款方：本方", "收款方：本方；金额超过 30,000"},
    "5月超过一万的付款有几笔？": {"付款方：本方；时间：2026-05-01 至 2026-05-31；金额超过 10,000"},
    "4月到6月超过两千的付款有几笔？": {"付款方：本方；时间：2026-04-01 至 2026-06-30；金额超过 2,000"},
    "4月到5月超过一万的付款有几笔？": {"付款方：本方；时间：2026-04-01 至 2026-05-31；金额超过 10,000"},
    "5月超过两千的付款有几笔？": {"付款方：本方；时间：2026-05-01 至 2026-05-31；金额超过 2,000"},
    "5月超过一万的付款有几笔，6月有几笔？": {"付款方：本方；时间：2026-05-01 至 2026-05-31；金额超过 10,000", "付款方：本方；时间：2026-06-01 至 2026-06-30；金额超过 10,000"},
    "4月3日那笔两万多的付给谁？": {"付款方：本方；时间：2026-04-03"},
    "4月7日付的5000元是付给谁的？": {"付款方：本方；时间：2026-04-07；金额等于 5,000"},
    "4月7日借给周二的钱后来还了吗？": {"付款方：本方；收款方：测试周二；时间：2026-04-07"},
    "七月份有流水吗？": {"无：时间：2026-07-01 至 2026-07-31"},
    "去年5月付出多少？": {"付款方：本方；时间：2026-05-01 至 2026-05-31"},
    "付款超过三万的对方有谁？": {"付款方：本方；金额超过 30,000"},
    "他付给青石建材的超过三万吗？": {"付款方：本方；收款方：测试青石建材；金额超过 30,000"},
    "5月以后付出几笔？": {"付款方：本方；时间：2026-05-01 至 2026-06-30"},
}


def held(one):
    """The payments a search or the heading of a result is of, counted here from the rows themselves."""
    if isinstance(one, str):
        text = one.removeprefix("无：")
        days = re.search(r"(\d{4}-\d\d-\d\d) 至 (\d{4}-\d\d-\d\d)", text) or re.search(r"(\d{4}-\d\d-\d\d)()", text)
        days, night = days and (days[1], days[2] or days[1]), "每晚" in text
        way = "出" if "付款方：本方" in text else "入" if "收款方：本方" in text else ""
        limits = [(word, Decimal(value.replace(",", ""))) for word, value in re.findall(r"金额(不低于|不高于|超过|低于|不到|等于) ([\d,.]+)", text)]
        peer, number = "青" if "测试青石建材" in text else "", re.search(r"流水号：SYN(\d+)", text)
    else:
        spans = canvas_dates.ranges(one["when"], date(2026, 4, 2), date(2026, 6, 30)) if one.get("when") else None
        days, night = spans and (str(spans[0][0]), str(spans[-1][1])), "clock_from" in one
        way = "出" if one.get("payer") == "本方" else "入" if one.get("payee") == "本方" else ""
        limits = [(word, Decimal(one[key])) for key, word in (("at_least", "不低于"), ("at_most", "不高于"), ("over", "超过"), ("under", "低于")) if key in one]
        peer, number = "青" if one.get("payee") == "测试青石建材" else "", re.search(r"SYN(\d+)", one.get("trade_no", ""))
        if one.get("payer") == "测试周二":
            return {i for i, row in enumerate(SECOND_ROWS, 1) if row[3] == "入" and row[4] == "周"}
    holds = {"不低于": operator.ge, "不高于": operator.le, "超过": operator.gt, "低于": operator.lt, "不到": operator.lt, "等于": operator.eq}
    return {i for i, row in enumerate(SECOND_ROWS, 1)
            if (not days or days[0] <= row[2][:10] <= (str(date.fromisoformat(days[1]) + timedelta(night))))
            and (not night or not "01:00:00" < row[2][11:] < "22:00:00") and (not way or row[3] == way) and (not peer or row[4] == peer)
            and all(holds[word](Decimal(row[5]), value) for word, value in limits) and (not number or int(number[1]) == i)}


@pytest.mark.parametrize("question, searches", [
    (APRIL, [{**OUT, "when": "4月1日到4月7日"}, {**OUT, "when": "4月8日到4月15日"}]),
    (APRIL, [{**OUT, "when": "4月1日到4月7日"}, {**OUT, "when": "4月8日到4月15日"}, {**OUT, "when": "4月1日到4月15日"}]),
    ("4月到6月付出多少？", MONTHS), ("五月份付出几笔？", [{**OUT, "by": "月份"}]), ("五月份付出几笔？", [{**OUT, "by": "月份", "when": "2026年"}]),
    # The books hold nothing outside the year.
    ("2026年付出多少？", [OUT]), ("2026年付出多少？", [OUT, {**OUT, "when": "2026年"}]),
    ("五月份付出几笔？", [{**OUT, "when": "5月"}, {"trade_no": "SYN0007"}]),
    # One night over its two days, and a month before and after midnight.
    ("5月5日晚上十点到凌晨一点转过钱吗？", [{**CUT, "when": "5月5日"}, {"when": "5月6日", "clock_from": "00:00", "clock_to": "01:00"}]),
    ("5月晚上十点到凌晨一点转过钱吗？", [{**CUT, "when": "5月"}, {"when": "5月", "clock_from": "00:00", "clock_to": "01:00"}]),
    # Not read to the last word: nothing is held to anything.
    ("今年付出多少？其中5月付出多少？", [{**OUT, "when": "2026年"}, MONTHS[1]]), ("一共付出多少？5月付出多少？", [OUT, MONTHS[1]]),
    ("最近三个月付出多少，5月付出多少？", [{**OUT, "when": "4月到6月"}, MONTHS[1]]), ("5月付出和今年付出多少？", [{**OUT, "when": "2026年"}, MONTHS[1]]),
    ("大额付款有几笔？超过三万的有几笔？", [{**OUT, "over": "10000"}, {**OUT, "over": "30000"}]),
    ("一万多的付款有几笔，超过三万的付款有几笔？", [{**OUT, "at_least": "10000", "under": "20000"}, {**OUT, "over": "30000"}]),
    ("不到一千的付款不算，还有几笔？", [{**OUT, "at_least": "1000"}]), ("除5月外付出几笔？", [MONTHS[0], MONTHS[2]]),
    ("4月和5月各付出几笔？", MONTHS[:2]), ("4月和5月各付出几笔？", [{**OUT, "when": "4月到5月", "by": "月份"}]),
    ("4月1日到4月15日付出几笔？其中4月3日到4月7日几笔？", [{**OUT, "when": "4月1日到4月15日"}, {**OUT, "when": "4月3日到4月7日"}]),
    ("五月份收了多少？一共付出多少？", [{**IN, "when": "5月"}, OUT]), ("一共收了多少？超过三万的有几笔？", [IN, {**IN, "over": "30000"}]),
    ("5月超过一万的付款有几笔？", [LARGE]), ("4月到6月超过两千的付款有几笔？", [{**one, "over": "2000"} for one in MONTHS]),
    ("4月到5月超过一万的付款有几笔？", [{**LARGE, "when": when} for when in ("4月", "5月", "4月到5月")]),
    ("5月超过两千的付款有几笔？", [{**MONTHS[1], "over": "2000", "at_most": "10000"}, {**MONTHS[1], "over": "10000"}]),
    ("5月超过一万的付款有几笔，6月有几笔？", [LARGE, MONTHS[2]]),
    ("4月3日那笔两万多的付给谁？", [{**OUT, "when": "4月3日"}]), ("4月7日付的5000元是付给谁的？", [{**OUT, "at_least": "5000", "at_most": "5000"}]),
    ("4月7日借给周二的钱后来还了吗？", [{"payer": "测试周二"}]), ("七月份有流水吗？", [{"when": "7月"}]), ("去年5月付出多少？", [OUT]),
    ("付款超过三万的对方有谁？", [{**OUT, "by": "对方"}]), ("他付给青石建材的超过三万吗？", [{**OUT, "payee": "测试青石建材"}]),
    ("5月以后付出几笔？", [{**OUT, "when": "5月以后"}])])
def test_right_searches_lose_nothing_in_any_order(request, answer, question, searches):  # noqa: F811
    for order in permutations(searches):
        shown = answer(question, *order)
        first = [line.split("（本案")[0].replace("**没有查到符合条件的流水**：", "无：").strip("*") for line in shown.split(canvas_answer.OTHER)[0].splitlines() if "本案本方账户" in line]
        # The parts give way to the whole that was asked for, and what else was searched comes after it.
        assert MARKED not in shown and first and {*first} <= FIRST[question], (question, order, shown)
        # Each search stands above the line, or one that covers it does, or it was wider than what was asked.
        above = [held(title) for title in first]
        for one in searches:
            mine = held(one)
            if "后来还了" in question:  # The first sentence says that 还 was not searched. What was paid back stands below.
                assert "“还”" in shown.split("\n\n")[0] and "**付款方：测试周二**" in shown.split(canvas_answer.OTHER)[1]
                continue
            assert any(mine <= rows or rows and rows <= mine for rows in above), (question, order, one, shown)


@pytest.mark.parametrize("question, limit, wrong", [
    ("有没有超过三万的付款？", {"over": "30000"}, "at_most"), ("有没有不到一千的付款？", {"under": "1000"}, "at_least"), ("有没有低于一千的付款？", {"under": "1000"}, "over")])
def test_whether_there_is_any_is_no_negation(books, client, desktop, answer, question, limit, wrong):  # noqa: F811
    (value,), grant = limit.values(), register(desktop, binding(client, books))
    # Not objected to either: the call is answered the first time.
    told = send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": "case_db_summary", "arguments": {**OUT, **limit}, "question": question}})
    assert "核对条件" not in told["content"][0]["text"]
    assert MARKED not in answer(question, {**OUT, **limit})
    assert MARKED not in answer(question, {**OUT, wrong: value}, again=[{**OUT, **limit}])


def test_a_limit_no_payment_is_of_is_the_same_with_it_and_without(answer):  # noqa: F811
    # Nobody paid 1,000.00, but 5,000.00 was paid.
    assert MARKED not in answer("一千块以下的有几笔，分别是什么？", {"under": "1000"}) and MARKED not in answer("超过三万的收款有哪几笔？", {**IN, "at_least": "30000"})
    assert "5,000.00" in answer("五千元以上的付款有几笔？", {**OUT, "over": "5000"})


def test_a_date_is_no_amount(answer):  # noqa: F811
    shown = answer("2026-04-07的流水", {"when": "2026-04-07"})
    assert "5,000.00" in shown and MARKED not in shown


def test_what_a_free_query_found_stands(answer):  # noqa: F811
    shown = answer("超过三万的付款有哪些？", {"sql": "select flow_no from ledger_rows where amount>30000 and way='出'"}, tool="case_db_query")
    assert "41,200.00" in shown and MARKED not in shown


def test_a_period_and_a_limit_belong_to_one_search(answer):  # noqa: F811
    question, first = "5月超过一万的付款有几笔？", [
        [{**OUT, "over": "10000"}], [MONTHS[1]], [{**LARGE, "over": "50000"}], [{**LARGE, "over": "20000", "when": "6月"}], [{**OUT, "over": "10000"}, MONTHS[1]],
        [{**OUT, "over": "20000", "when": "5月1日到5月3日"}], [OUT]]
    each(answer, [(question, one, [LARGE], ["41,200.00"], ["23,500.40", "9,700.50", "超过 50,000", "超过 20,000"]) for one in first])
    # Put right by the model itself, the slip is not shown.
    lower = {**OUT, "when": "4月", "over": "1000"}
    each(answer, [(question, [MONTHS[1], LARGE], None, ["41,200.00"], ["9,700.50"]), (question, [{**OUT, "over": "10000"}, LARGE], None, ["41,200.00"], ["23,500.40"]),
                  ("4月超过一千的付款有几笔？", [{**lower, "over": "5000"}, lower], None, ["1,860.00"], ["超过 5,000"]),
                  ("4月超过一千的付款有几笔？", [{**lower, "when": "4月1日到4月10日"}, lower], None, ["1,860.00"], ["至 2026-04-10"])])
    shown = answer(question, {**LARGE, "over": "50000"}, again=[])  # The program searches it by itself.
    assert results(shown)[0].startswith("**付款方：本方；时间：2026-05-01 至 2026-05-31；金额超过 10,000**") and MARKED not in shown and "41,200.00" in shown
    each(answer, [("5月晚上十点到凌晨一点超过一千的付款有几笔？", [{**OUT, **CUT, "when": "5月", "over": "5000"}], [{**OUT, **WHOLE, "when": "5月", "over": "1000"}], ["3,000.00"], ["41,200.00"])])


EARLY = {"clock_from": "00:00", "clock_to": "01:00"}


@pytest.mark.parametrize("question, right, slips", [
    ("5月5日晚上十点到凌晨一点{}转过钱吗？", {**WHOLE, "when": "5月5日"}, [
        {**EARLY, "when": "5月5日"}, {**CUT, "when": "5月5日"}, {**CUT, "when": "5月6日"}, {"when": "5月6日", "clock_from": "00:00", "clock_to": "00:10"}, {**EARLY, "when": "5月4日"}, {**WHOLE, "when": "5月6日"},
        {"when": "5月5日"}, CUT, EARLY, {}]),
    ("5月晚上十点到凌晨一点{}转过钱吗？", {**WHOLE, "when": "5月"}, [
        {**EARLY, "when": "5月1日"}, {**EARLY, "when": "5月31日"}, {**EARLY, "when": "6月1日"}, {**EARLY, "when": "5月"}, {**CUT, "when": "5月"}, {**CUT, "when": "4月"}, {"when": "5月"}, CUT, EARLY]),
    ("晚上十点到凌晨一点{}转过钱吗？", WHOLE, [EARLY, CUT, {**EARLY, "when": "5月5日"}, {**CUT, "when": "5月"}, {}])])
@pytest.mark.parametrize("who, person", [("", {}), ("给测试周二", {"payee": "测试周二"}), ("给测试周二", {**OUT, "payee": "测试周二"})])
def test_the_right_search_replaces_a_slip_whatever_day_or_hours_it_had(answer, question, right, slips, who, person):  # noqa: F811
    for slip in slips:
        shown = answer(question.format(who), {**slip, **person}, again=[{**right, **person}])
        assert "3,000.00" in shown and MARKED not in shown and "没有确认查全" not in shown and len(results(shown)) == 1, (slip, shown)


def test_a_person_the_repeat_leaves_out_or_changes_is_not_lost(answer):  # noqa: F811
    slip, question = {**EARLY, "when": "5月5日", "payee": "测试周二"}, "5月5日晚上十点到凌晨一点给测试周二转过钱吗？"
    # The question's own person is put in where the call leaves it out.
    assert "收款方：测试周二" in (shown := answer(question, slip, again=[{**WHOLE, "when": "5月5日"}])) and "3,000.00" in shown and NAMED not in shown
    shown = answer(question, slip, again=[{**WHOLE, "when": "5月5日", "payee": "测试吴三"}])
    # And what the model asks of another person does not take the place of it.
    assert "收款方：测试周二" in results(shown)[0] and "3,000.00" in shown and NAMED not in shown, shown


@pytest.mark.parametrize("given, noted", [({"over": "30000"}, False), ({"over": "50000"}, True), ({}, True)])
def test_a_file_says_which_condition_it_misses(books, client, desktop, given, noted):  # noqa: F811
    grant = register(desktop, binding(client, books))
    made = json.loads(send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": case_database_review.EXPORT_TOOL, "arguments": {"conditions": {**IN, **given}, "each": True}, "question": "把超过三万的收款导出成 Excel"}})["content"][0]["text"])
    assert any(MARKED + "金额超过 30,000查全，本表可能不全" in one for one in made.get("notes", ())) is noted, made


BOOKS, PEOPLE = (date(2026, 1, 3), date(2026, 6, 30)), ("测试周二", "测试林一")


@pytest.mark.parametrize("question, found", [
    ("超过三万的收款有哪几笔？", {"over": 30000}), ("不超过三万元的付款", {"at_most": 30000}), ("三万以上的付款", {"at_least": 30000}), ("一千块以下的有几笔，分别是什么？", {"at_most": 1000}),
    ("一千元及以下的有几笔", {"at_most": 1000}), ("不到两千的有哪些", {"under": 2000}), ("不低于1.5万元的收款", {"at_least": 15000}), ("有没有超过三万的付款", {"over": 30000}),
    ("单笔超过1,000.50元的有几笔", {"over": "1000.50"}), ("1万到5万之间的付款", {"at_least": 10000, "at_most": 50000}), ("1000到5000元之间的付款", {"at_least": 1000, "at_most": 5000}),
    ("三万五千以上的付款", {"at_least": 35000}), ("十五万以上的付款", {"at_least": 150000}), ("一百零五元以上的付款", {"at_least": 105}), ("一千零五十元以上的付款", {"at_least": 1050}),
    ("一万零五百元以上的付款", {"at_least": 10500}), ("超过5000美元的付款", {"over": 5000}), ("付给测试周二的钱有没有超过三万的", {"over": 30000}), ("把超过三万的收款导出成 Excel", {"over": 30000}),
    *((one, None) for one in (
        "一到五万的付款", "一到五万之间的付款", "两三千以上的付款", "三万五以上的付款", "十几万以上的付款", "超过一万不到五万的付款", "付款总额超过三万的有谁", "一共付出超过三万的有几笔",
        "付给测试周二的超过三万吗", "超过三万的对方有几个", "超过三万的有谁", "超过30天的付款", "除了超过三万的以外", "超过三万的付款不算", "不到一千的付款不算", "余额超过三万的有几笔",
        "4月1日那笔三万的", "每月超过三万的付款", "没有超过三万的付款", "超过三万元以上的付款", "30，000元以上的付款", "2026-04-15有哪些转入转出", "4-15有哪些", "4到15的流水", "4到15之间的流水",
        "尾号6222到6230的流水", "账号1234-5678的流水", "超过三万的收款和付给测试周二的钱", "超过三万的付款有几笔，超过五万的有几笔", "超过三万的付款有几笔收款有几笔"))])
def test_the_amount_limits_that_are_read(question, found):
    read = canvas_limits.read(question, *BOOKS, PEOPLE)
    assert (read and read[1]) == (found and {name: Decimal(value) for name, value in found.items()})


@pytest.mark.parametrize("question, found", [
    ("4月1日到4月15日有哪些流水", "0401 0415"), ("4 月 1 日到 15 日付出几笔？", "0401 0415"), ("五月份收了多少钱？", "0501 0531"), ("2026年5月4日那天发生了什么交易？", "0504 0504"),
    ("2026-04-01到2026-04-15的流水", "0401 0415"), ("2026-04-15的流水", "0415 0415"), ("本案2026年3月一共收了多少？", "0301 0331"), ("4月到6月付给测试周二多少？", "0401 0630"),
    ("2026年付出多少", "0101 1231"), ("5月超过三万的付款", "0501 0531"), ("三月份一共花了多少？", "0301 0331"),
    ("去年5月付出多少", "0501 0531"), ("2026年5000元以上的付款", "0101 1231"), ("5月5000元以上的付款", "0501 0531"), ("4月1500元以下的付款", "0401 0430"), ("6月底付出几笔", "0621 0630"), ("五月末付出几笔", "0521 0531"), ("5月初付出多少", "0501 0510"), ("5月中付出多少", "0511 0520"), ("5月中旬的付款", "0511 0520"), ("5月上旬付出多少", "0501 0510"),
    ("2026年6月底付出几笔", "0621 0630"), ("5月底到6月初付出多少", "0521 0610"), ("5月6日以后付出多少", "0506 0630"), ("5月6日之前付出多少", "0103 0505"), ("5月起付出多少", "0501 0630"),
    ("6月15日到最后一天付出多少", "0615 0630"), ("6月15日至今付出多少", "0615 0630"), ("2026年上半年收了多少", "0101 0630"),
    *((one, None) for one in (
        "今年付出多少", "上个月付出多少", "最近三个月付出多少", "4到5月收了多少", "4、5月收了多少", "5月、6月收了多少", "5月6月收了多少", "5月中超过三万的付款", "5月中有几笔付款", "5月底以前付出多少", "月底付出多少",
        "5月前10天付出多少", "5月第一周付出多少", "除了5月收了多少", "除5月外收了多少", "5月以外收了多少", "每月付出多少", "截至5月收了多少", "5月以后收了多少", "5月之前收了多少",
        "七月份有流水吗", "12月到1月付出多少", "4月7日借的钱还了吗", "4月7日那笔付给谁", "5月收支多少", "5月付出和收入多少", "5月付出多少一共付出多少", "5月付给测试周三多少", "5月付出多少，6月付出多少", "过了5月的付款", "过5月的付款", "5月超过一万的付款和6月的付款"))])
def test_the_periods_that_are_read(question, found):
    read = canvas_limits.read(question, *BOOKS, PEOPLE)
    assert (read and " ".join(f"{day:%m%d}" for day in read[0])) == found


def test_a_period_is_read_by_the_books():
    long = date(2025, 1, 1), date(2026, 6, 30)
    assert canvas_limits.read("五月份收了多少", *long) is None  # The books have two.
    assert canvas_limits.read("2025年五月份收了多少", *long)[0] == (date(2025, 5, 1), date(2025, 5, 31))
    assert canvas_limits.read("12月到1月收了多少", date(2025, 12, 5), date(2026, 6, 30))[0] == (date(2025, 12, 1), date(2026, 1, 31))


NOT_NAMED, ALL = "问题没有说金额", "没有确认按问到的所有金额查全"


def test_a_limit_nobody_named_is_sent_back(answer):  # noqa: F811
    for question, right, has in (("5月付出几笔？", MONTHS[1], "54,875.75"), ("付款有哪几笔？", OUT, "106,727.70"), ("5月晚上十点到凌晨一点付出几笔？", {**OUT, **WHOLE, "when": "5月"}, "3,000.00")):
        for limit in ({"over": "4000"}, {"at_most": "700"}, {"at_least": "1000", "at_most": "2000"}):
            shown = answer(question, {**right, **limit}, again=[right])
            assert has in shown and MARKED not in shown and NOT_NAMED not in shown and "金额" not in results(shown)[0], shown
            # What it does not put right the program searches by itself, and that stands first.
            for again in ([{**right, **limit}], [], [{"trade_no": "SYN0007"}]):
                first = answer(question, {**right, **limit}, again=again).partition(canvas_answer.OTHER)[0]
                assert has in first and ALL not in first and "金额" not in results(first)[0], first


def test_all_that_one_person_was_paid_is_shown_whatever_limit_is_added(answer):  # noqa: F811
    limited = {**OUT, "payee": "测试周二", "over": "4000"}
    for again in ([limited], [], [{**OUT, "payee": "测试周二"}]):
        shown = answer("付给测试周二几笔？", limited, again=again)
        assert "8,450.75" in shown and NOT_NAMED not in shown and MARKED not in shown, shown


def test_a_limit_nobody_named_loses_nothing_where_the_rest_was_searched(answer):  # noqa: F811
    for question, searches, count in (
            ("5月付出几笔？", [{**MONTHS[1], "over": "10000"}, MONTHS[1]], 1), ("付款有哪几笔？", [{**OUT, "over": "2000"}, {**OUT, "at_most": "2000"}], 2),
            ("5月付出几笔？", [{**MONTHS[1], "at_least": "0"}], 1)):
        shown = answer(question, *searches)
        assert MARKED not in shown and NOT_NAMED not in shown and len(results(shown)) == count, shown


@pytest.mark.parametrize("question", ["买房的首付是哪笔？", "他有没有可疑的付款？", "最近的付款有哪些？", "5月的呢？", "6月有几笔？", "付出最多的是哪笔？", "买车付的5000是哪笔？", "整数付款有哪些？"])
def test_a_limit_the_question_does_not_name_never_stands_first(answer, question):  # noqa: F811
    month = {"when": question[:2]} if question[1] == "月" else {}
    first, _, rest = answer(question, {**OUT, **month, "over": "4000"}).partition(canvas_answer.OTHER)
    assert "金额超过" not in first and "金额超过 4,000" in rest
    assert question != "付出最多的是哪笔？" or "41,200.00 | 材料款 | SYN0007" in first and "金额从大到小" in first, first


@pytest.mark.parametrize("question, marked", [
    *((one, True) for one in ("大额付款有哪些？", "有没有小额付款？", "大笔的付款有哪些？", "几万的付款有哪些？", "一万多的付款有哪些？", "金额比较高的付款有哪些？", "三五千的付款有哪些？")), ("４０００以上的付款有哪些？", False)])
def test_a_limit_that_may_be_meant_stands_and_is_named(answer, question, marked):  # noqa: F811
    # An amount without a figure: the one the model took is searched, and named.
    shown = answer(question, {**OUT, "over": "4000"})
    assert len(results(shown)) == 1 and " 4,000" in results(shown)[0] and ALL not in shown
    assert (shown.startswith("注意：") and "没有说明是多少，以下按标题写的金额查，其他金额的没有列出。" in shown) is marked and "没有用作查询条件" not in shown, shown


@pytest.mark.parametrize("before, kept", [
    ("超过三万的付款有哪几笔？", True), ("大额付款有哪些？", True), ("以后只看三万以上的", True), ("5月付出几笔？", False), ("付给测试周二的有几笔？", False), ("尾号6222的付款有几笔？", False)])
@pytest.mark.parametrize("searched", [True, False])
def test_a_follow_up_keeps_the_amount_named_before(books, client, desktop, before, kept, searched):  # noqa: F811
    owner = binding(client, books)

    def ask(question, *searches):
        grant = register(desktop, owner)

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})
        call("case_db_answer", {"text": "", "first": True})
        for one in searches:
            if call("case_db_summary", one)["content"][0]["text"].startswith("核对条件"):
                call("case_db_summary", one)
        return call("case_db_answer", {"text": "[[R1]]"})
    ask(before, *([OUT] if searched else []))
    ask("谢谢")
    shown = ask("5月付出几笔？", {**MONTHS[1], "over": "30000"})
    assert ("again" in shown) is not kept
    if kept:
        assert ALL not in (text := shown["content"][0]["text"]) and NOT_NAMED not in text and "超过 30,000" in text


def test_a_file_says_that_a_limit_was_not_asked_for():
    from app.services.canvas_flows import Facts
    from app.services.canvas_hours import search
    facts = Facts(question="把付款导出成 Excel", books=("2026-03-01", "2026-06-30"))
    assert ALL in canvas_limits.told(facts, search({**OUT, "over": Decimal(4000)}, facts.books)) and not canvas_limits.told(facts, search(OUT, facts.books))


def test_hours_beside_those_that_were_named_are_sent_back(answer):  # noqa: F811
    question, right = "5月晚上十点到凌晨一点付出几笔？", {**OUT, **WHOLE, "when": "5月"}
    for wide in ({"clock_from": "22:00", "clock_to": "03:59"}, {"clock_from": "20:00", "clock_to": "01:00"}, {"clock_from": "22:00", "clock_to": "01:30"}):
        shown = answer(question, {**right, **wide}, again=[right])
        assert len(results(shown)) == 1 and "22:00 至次日 01:00" in results(shown)[0] and MARKED not in shown and NAMED not in shown, shown
        # Before the right one it was a slip.
        shown = answer(question, {**right, **wide}, right)
        assert len(results(shown)) == 1 and "22:00 至次日 01:00" in results(shown)[0], shown
        shown = answer(question, {**right, **wide}, again=[])
        assert "22:00 至次日 01:00" in results(shown)[0] and "3,000.00" in shown and "没有确认" not in shown and len(results(shown)) == 1, shown
    # Cut in two, they are all there.
    assert MARKED not in answer(question, {**right, "clock_to": "23:59"}, {**right, "clock_from": "00:00", "clock_to": "01:00"})


@pytest.mark.parametrize("question, given, lines", [
    ("有没有超过三万的付款？", {"over": "30000"}, ["付款方：本方"]), ("有没有超过三万的收款？", {"over": "30000"}, ["收款方：本方"]),
    ("5月支出几笔？", {"when": "5月"}, ["付款方：本方"]), ("5月转出几笔？", {"when": "5月"}, ["付款方：本方"]), ("5月转入几笔？", {"when": "5月"}, ["收款方：本方"]),
    ("5月收入多少？", {"when": "5月", "party": "本方"}, ["收款方：本方"]), ("5月付给谁？", {"when": "5月", "by": "对方"}, ["付款方：本方"]),
    ("5月谁付款了？", {"when": "5月"}, ["收款方：本方"]),
    ("5月付给测试周二几笔？", {"when": "5月", "party": "测试周二"}, ["收款方：测试周二"]),
    # Both ways, neither, or not the case's own side.
    *((one, {"when": "5月"}, []) for one in ("5月付款和收款有几笔？", "5月有几笔流水？", "5月转账几笔？", "5月收款人有哪些？", "5月付款方有哪些？", "5月付给他几笔？", "5月测试周二付款几笔？", "5月收支多少？"))])
def test_a_question_of_one_way_is_answered_with_that_way(answer, question, given, lines):  # noqa: F811
    head, = results(answer(question, given).partition(canvas_answer.OTHER)[0])
    assert all(one in head for one in lines) and (lines or "方：本方" not in head), head


def test_the_way_the_model_names_stands(answer):  # noqa: F811
    assert [("付款方：本方" in one, "收款方：本方" in one) for one in results(answer("5月支出几笔？", {**OUT, "when": "5月"}, {**IN, "when": "5月"}))] == [(True, False), (False, True)]


def test_the_end_of_a_month_is_not_the_month(answer):  # noqa: F811
    part = {**OUT, "when": "6月底"}
    each(answer, [("6月底付出几笔？", [{**OUT, "when": "6月"}], [part], ["2026-06-21 至 2026-06-30"], ["2026-06-01"]),
                  ("6月底付出几笔？", [part], None, ["2026-06-21 至 2026-06-30"], []), ("5月初付出几笔？", [MONTHS[1]], [{**OUT, "when": "5月初"}], ["2026-05-01 至 2026-05-10"], [])])


def test_this_year_is_the_computers_where_the_books_reach_it(answer, today):  # noqa: F811
    today(date(2026, 12, 31))
    question, year = "今年超过一万的收款有哪几笔？", "2026-01-01 至 2026-12-31"
    for given in ({**IN, "over": "10000"}, {**IN, "over": "10000", "when": "今年"}, {**IN, "over": "10000", "when": "2026年"}):
        shown = answer(question, given)
        assert len(results(shown)) == 1 and year in results(shown)[0] and "按电脑日期" not in shown and MARKED not in shown, shown
    shown = answer("今年5月付出几笔？", {**OUT, "when": "6月"}, again=[{**OUT, "when": "今年5月"}])
    assert "2026-05-01 至 2026-05-31" in results(shown)[0] and MARKED not in shown
    today(date(2027, 1, 1))
    shown = answer("去年超过一万的收款有哪几笔？", {**IN, "over": "10000"})
    assert year in results(shown)[0] and "按电脑日期" not in shown


@pytest.mark.parametrize("question, word", [
    ("今年超过一万的收款有哪几笔？", "今年按电脑日期是 2027 年，本案流水只到 2026-06-30。"), ("今年他给谁转的钱最多？", "今年按电脑日期是 2027 年，本案流水只到 2026-06-30。")])
@pytest.mark.parametrize("when", [{}, {"when": "2026年"}])
def test_a_year_the_books_do_not_reach_is_told_and_not_guessed(answer, question, word, when):  # noqa: F811
    shown = answer(question, {**IN, "over": "10000", **when})
    # The year asked for stands first, and has nothing. No other year takes its place.
    assert word in shown and results(shown)[0].startswith("**没有查到") and "2027-01-01" in results(shown)[0], shown
    assert "2026-01-01" not in shown.partition(canvas_answer.OTHER)[0], shown


def test_last_year_before_the_books_is_told(answer, today):  # noqa: F811
    today(date(2026, 7, 1))
    assert "去年按电脑日期是 2025 年，本案流水从 2026-04-02 到 2026-06-30。" in answer("去年付出几笔？", OUT)
    assert "按电脑日期" not in answer("5月付出几笔？", MONTHS[1])


def test_the_year_is_read_by_the_date_that_is_set(today):
    long, whole = (date(2025, 1, 1), date(2026, 6, 30)), (date(2026, 1, 1), date(2026, 12, 31))
    assert canvas_limits.read("今年付出多少", *long) is None
    assert canvas_limits.read("去年付出多少", *long)[0] == whole
    today(date(2026, 1, 1))
    assert canvas_limits.read("今年付出多少", *long)[0] == whole and canvas_limits.read("去年5月付出多少", *long)[0] == (date(2025, 5, 1), date(2025, 5, 31))
    assert canvas_limits.read("去年5月到今年5月付出多少", *long)[0] == (date(2025, 5, 1), date(2026, 5, 31))
    today(date(2028, 1, 1))
    assert canvas_limits.read("去年付出多少", *long) is None
    assert canvas_dates.ranges("今年", *long) == [(date(2028, 1, 1), date(2028, 12, 31))]  # Without payments, and no other year for it.


@pytest.mark.parametrize("question, given", [
    *((one, {"party": "测试周二"}) for one in ("他付款多少？", "他转出多少？", "他有没有付款？", "付款有几笔？")),
    ("他5月付了多少？", {"party": "测试周二", "when": "5月"}), ("他5月收了多少？", {"party": "测试周二", "when": "5月"}),
    *((one, {}) for one in ("给本方的付款有几笔？", "付款给我的有几笔？", "给我的付款有哪些？", "付款给本方的有几笔？"))])
def test_no_side_is_filled_in_where_somebody_else_may_pay(answer, question, given):  # noqa: F811
    shown = answer(question, given)
    if question == "付款有几笔？":  # Nobody else is in the question.
        assert "付款方：本方" in results(shown)[0] and "测试周二" in shown.partition(canvas_answer.OTHER)[2]
        return
    head, = results(shown.partition(canvas_answer.OTHER)[0])
    assert "付款方：本方" not in head and ("收款方：本方" not in head or "给本方" in question or "给我" in question), head


def test_a_request_to_list_payments_still_has_its_side(answer):  # noqa: F811
    assert "付款方：本方" in results(answer("给我列一下5月的付款", {"when": "5月"}))[0]


@pytest.mark.parametrize("hours", [("22:00", "23:59"), ("22:00", "05:00"), ("22:00", "06:00")])
def test_hours_that_name_no_end_run_into_the_night(answer, hours):  # noqa: F811
    start, stop = hours
    shown = answer("晚上十点以后付出几笔？", {**OUT, "clock_from": start, "clock_to": stop})
    # Whether 以后 ends at midnight is not said. Where the model reads on into the morning, both are shown and the first sentence says so.
    assert MARKED not in shown and stop in "".join(results(shown.partition(canvas_answer.OTHER)[0]))
    assert (stop == "23:59") is ("对问话里的时段，程序和模型的读法不同" not in shown)
    # Their beginning is named.
    shown = answer("晚上十点以后付出几笔？", {**OUT, "clock_from": "20:00", "clock_to": stop}, again=[{**OUT, "clock_from": start, "clock_to": stop}])
    assert MARKED not in shown and "20:00" not in shown


def test_the_night_after_an_open_stretch_may_stand_by_itself(answer):  # noqa: F811
    halves = [{**OUT, "clock_from": "22:00", "clock_to": "23:59"}, {**OUT, "clock_from": "00:00", "clock_to": "05:00"}]
    for order in permutations(halves):
        shown = answer("晚上十点以后付出几笔？", *order)
        assert len(results(shown)) == 2 and MARKED not in shown, shown


@pytest.mark.parametrize("question, given, title", [
    ("今年5000元以上的付款有几笔？", {"over": "5000"}, "不低于 5,000"), ("超过5000元的付款有几笔？", {"at_least": "5000"}, "超过 5,000"), ("多于5000元的付款有几笔？", {"at_least": "5000"}, "超过 5,000"),
    ("至少5000元的付款有几笔？", {"over": "5000"}, "不低于 5,000"), ("不少于5000元的付款有几笔？", {"over": "5000"}, "不低于 5,000"),
    ("不到5000元的付款有几笔？", {"at_most": "5000"}, "不到 5,000"), ("不足5000元的付款有几笔？", {"at_most": "5000"}, "不到 5,000"), ("少于5000元的付款有几笔？", {"at_most": "5000"}, "不到 5,000"),
    ("5000元以下的付款有几笔？", {"under": "5000"}, "不高于 5,000"), ("5000元以内的付款有几笔？", {"under": "5000"}, "不高于 5,000"), ("不超过5000元的付款有几笔？", {"under": "5000"}, "不高于 5,000"),
    ("至多5000元的付款有几笔？", {"under": "5000"}, "不高于 5,000")])
def test_the_word_decides_whether_the_figure_itself_counts(answer, today, question, given, title):  # noqa: F811
    today(date(2026, 7, 1))
    # 5,000.00 was paid twice.
    shown = answer(question, {**OUT, **given})
    assert title in results(shown)[0] and MARKED not in shown, shown


def test_small_points(answer):  # noqa: F811
    shown = answer("5月中付出几笔？", {**OUT, "when": "5月中"})
    assert "2026-05-11 至 2026-05-20" in shown and MARKED not in shown
    assert MARKED not in answer("5月付出几笔？", {**MONTHS[1], "at_least": "0.01"})
