"""Every part of a question that limits its result is in the search behind the answer, or is said first. Synthetic books."""
from datetime import date
from decimal import Decimal
import re

import pytest

from app.services import canvas_answer, canvas_dates, canvas_kept
from test_canvas_hours import books, results  # noqa: F401
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import SECOND_ROWS

OUT = {number for number, row in enumerate(SECOND_ROWS, 1) if row[3] == "出"}
IN = {*range(1, 23)} - OUT
P = "\ue000"  # A name of the books, as the question is read.
WRONG = [[{}], [{"when": "5月"}, {"payer": "本方"}], [{"payer": "本方", "by": "对方"}, {"payee": "本方", "when": "6月19日"}, {"at_least": "10000"}]]


@pytest.fixture(autouse=True)
def the_day(monkeypatch):
    monkeypatch.setattr(canvas_dates, "today", lambda: date(2026, 12, 29))


@pytest.fixture
def told(books, client, desktop):  # noqa: F811
    """What stands as the answer, what stands below it, and what was shown in all."""
    def ask(question, *searches):
        grant = register(desktop, binding(client, books))

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})
        for one in searches:
            call("case_db_summary", one)
        shown = call("case_db_answer", {"text": "[[R1]]"})
        if "again" in shown:
            shown = call("case_db_answer", {"text": "[[R1]]"})
        shown = shown["content"][0]["text"]
        head, _, rest = shown.partition(canvas_answer.OTHER)
        return head, rest, shown
    return ask


def holds(shown, rows):
    """The first result counts just these payments and has their sums."""
    first = shown.split("（本案本方账户")[1]
    if not rows:
        assert shown.startswith("**没有查到符合条件的流水**"), shown
        return
    sums = {}
    for number in rows:
        _, _, _, way, _, amount, currency, _ = SECOND_ROWS[number - 1]
        sums[currency, way] = sums.get((currency, way), 0) + Decimal(amount)
    assert re.search(r"共 (\d+) 笔", first)[1] == str(len(rows)), shown
    for (currency, _), total in sums.items():
        assert f"{total:,.2f}" in first and currency in first, shown


@pytest.mark.parametrize("wrong", WRONG)
@pytest.mark.parametrize("question, rows", [
    # The time asked for stands first, also where the books have nothing in it.
    ("上个月付了几笔？", set()), ("端午节付了多少？", set()), ("国庆付给海港代理多少？", set()), ("双十一收了多少？", set()),
    ("上半年收了多少？", IN), ("5月以后付了多少？", {7, 8, 10, 13, 14, 18, 19, 20, 22}),
    # Who or what is left out is left out of the search.
    ("除了测试海港代理，还付给过谁？", OUT - {6, 20}), ("不算运费，付给别人多少钱？", OUT - {4, 13, 18}),
    # The person, the way, the amount, the currency and the summary.
    ("远山物流的运费有几笔？", {4, 13, 18}), ("美元付了多少？", {6}), ("付款方是吴三的有几笔？", {5, 17}),
    ("单笔超过三万的收款有几笔？", {1, 12, 15, 21}), ("5月付给青石建材多少？", {7})])
def test_whatever_was_searched_the_answer_keeps_to_the_question(told, question, rows, wrong):
    _, _, shown = told(question, *wrong)
    if shown.startswith("注意："):
        # That the model searched another time or amount is said. Nothing is left unapplied.
        first, shown = shown.split("\n\n", 1)
        assert "程序和模型的读法不同" in first and "没有用作" not in first, first
    holds(shown, rows)


@pytest.mark.parametrize("question, word", [("出差时付了多少？", "出差时"), ("发工资前付了多少？", "发工资"), ("平均每笔付多少？", "平均"), ("假期里付了多少？", "假期")])
def test_what_nobody_can_read_is_said_before_any_figure(told, question, word):
    _, _, shown = told(question, {"payer": "本方"})
    first = shown.splitlines()[0]
    assert first.startswith("注意：") and word in first and "不能直接当作答案" in first, shown


# Each of these left the question without a word before: a word read as harmless, a date beside another word, a range of two limits.
@pytest.mark.parametrize("question, word", [
    ("付给家人多少？", "家人"), ("公司账户付了多少？", "公司"), ("对方是个人的收款有多少？", "个人"), ("剩下多少钱？", "剩下"), ("只付过一次的是谁？", "只付过一次"),
    ("当天进当天出的有哪些？", "当天进当天出"), ("5月4日次日付了多少？", "5月4日次日"), ("端午节后付了多少？", "端午节后"), ("端午节前三天付了多少？", "端午节前三天"),
    ("4月3日前一天收了多少？", "4月3日前一天"), ("付款在1万元上下的有几笔", "1万元上下"), ("不是人民币的付款有几笔？", "人民币"), ("有没有大额付款？", "大额"),
    ("6月头一个星期付了多少？", "星期"), ("哪天付得最多？", "最多"), ("有没有哪一天两个账户同时动过账", "同时"), ("周二还我了多少", "还"), ("打到海港代理账上的有多少？", "打到"), ("至5月10日付了多少？", "至5月10日")])
def test_words_beside_a_condition_are_named(told, question, word):
    _, _, shown = told(question, {"payer": "本方"})
    first = shown.splitlines()[0]
    assert first.startswith("注意：") and word in first and "不能直接当作答案" in first, shown


@pytest.mark.parametrize("question, searches, rows", [
    ("5000到1万的收款有几笔？", [{"payee": "本方", "at_least": "5000", "at_most": "10000"}], {9}),
    ("500到1万的付款有几笔？", [{"payer": "本方", "at_least": "500", "at_most": "10000"}], {3, 4, 6, 8, 10, 13, 14, 16, 18, 20}),
    ("不低于5000不高于2万的付款有几笔？", [{"payer": "本方", "at_least": "5000", "at_most": "20000"}], {3, 6, 10, 16, 19}),
    ("5月前半个月付了多少？", [{"payer": "本方", "when": "5月1日到5月15日"}], {7, 8}), ("5月后半个月付了多少？", [{"payer": "本方"}], {10, 18}),
    ("到5月为止付了多少？", [{"payer": "本方", "when": "4月到5月"}], {2, 3, 4, 6, 7, 8, 10, 16, 18}),
    ("六一八收了多少？", [{"payee": "本方", "when": "6月1日"}], {21}), ("4月9日转过钱吗？", [{"when": "4月9日"}], {15}),
    ("B.csv里付了多少？", [{"payer": "本方"}], {16, 18, 19, 20, 22}),
    # Whom money was given to is a person beside a date too.
    ("5/6以前给周二的", [{"payer": "本方", "when": "周二"}], {3}), ("5月6日给周二多少？", [{"when": "5月6日"}], {8}),
    # One period with two ends.
    ("4/18以后、5/8之前的流水", [{}], {5, 6, 7, 8, 16})])
def test_a_range_a_part_of_a_month_and_a_file_are_kept(told, question, searches, rows):
    _, _, shown = told(question, *searches)
    assert "注意：" not in shown, shown
    holds(shown, rows)


@pytest.mark.parametrize("question, said", [("C.csv里付了多少？", "问话里的“C”这次没有用作查询条件"), ("5月里周二付了多少，5月3日呢？", "按星期二查，没有按本案里叫“周二”的人查")])
def test_a_file_the_books_do_not_have_and_a_day_a_party_is_called_by_are_said(told, question, said):
    _, _, shown = told(question, {"payer": "本方"})
    assert said in shown.splitlines()[0], shown


def test_who_paid_the_most_is_asked_of_what_came_in(told):
    _, _, shown = told("谁给我打钱最多", {"by": "对方"})
    assert "收款方：本方" in results(shown)[0], shown


def test_two_ways_to_read_a_time_are_said_first(told):
    _, _, shown = told("上周付了多少", {"payer": "本方", "when": "6月24日到6月30日"})
    first = shown.splitlines()[0]
    assert first.startswith("注意：") and "读法不同" in first and "模型另按“付款方：本方；时间：2026-06-24 至 2026-06-30”查过，没有列出" in first, shown
    assert "时间：2026-12-21 至 2026-12-27" in results(shown)[0]


def test_a_period_searched_in_its_parts_is_no_other_reading(told):
    _, _, shown = told("4月到6月付了多少？", *({"payer": "本方", "when": f"{month}月"} for month in (4, 5, 6)))
    assert shown.startswith("**付款方：本方；时间：2026-04-01 至 2026-06-30**"), shown


def test_another_time_never_takes_the_place_of_the_one_asked_for(told):
    _, _, shown = told("上个月付了几笔？", {"when": "6月", "payer": "本方"})
    first, shown = shown.split("\n\n", 1)
    # What the model searched is named, and nothing of it is listed.
    assert "模型另按“付款方：本方；时间：2026-06-01 至 2026-06-30”查过，没有列出" in first
    holds(shown, set())
    assert "时间：2026-11-01 至 2026-11-30" in shown and "时间：2026-06-01" not in shown


def test_a_right_answer_has_nothing_added(told):
    head, rest, shown = told("5月付给青石建材多少？", {"when": "5月", "payee": "青石建材"})
    assert not rest and canvas_answer.OTHER not in shown and "注意：" not in head
    holds(shown, {7})


def test_the_whole_case_is_no_answer_beside_one_payment(told):
    _, _, shown = told("SYN0006 对方的流水有多少？", {})
    assert "流水号：SYN0006" in results(shown)[0] and "往来涉及：测试海港代理" in results(shown)[1]


def test_which_payments_there_were_is_answered_with_them(told):
    _, _, shown = told("5月有哪些转账？", {"when": "6月"})
    holds(shown, {7, 8, 9, 10, 11, 17, 18})
    assert all(f"SYN{number:04}" in shown for number in (7, 8, 9, 10, 11, 17, 18))


def test_a_sorting_and_how_many_go_together(told):
    head, _, _ = told("按时间倒着排，五月份收到的头两笔", {"payee": "本方", "when": "5月"})
    assert "以上按时间从晚到早列出 2 笔" in head and "SYN0011" in head and "SYN0009" in head and "SYN0017" not in head


@pytest.mark.parametrize("question, way", [
    ("我们付过P什么钱", "payer"), ("P付给他多少", "payee"), ("他付给P多少", "payer"), ("P收了多少", "payer"), ("P付款多少", "payee"),
    ("他有没有退钱给P", "payer"), ("P一共打进来多少", "payee"), ("付款方是P的", "payee"), ("收款方为P", "payer"),
    ("我方收到P汇款", "payee"), ("P向我方支付", "payee"), ("钱是P打过来的", "payee"), ("我们收过P多少钱", "payee"),
    ("付给P的和P付来的", "both"), ("P付过我们什么钱，我们又付过它什么钱", "both")])
def test_which_way_the_money_went(question, way):
    assert (canvas_kept._ways(question.replace("P", P)) or "") == way


@pytest.mark.parametrize("words, days", [
    ("上个月", "2026年11月1日到2026年11月30日"), ("本月", "2026年12月1日到2026年12月31日"), ("端午节", "2026年6月19日"), ("最近7天", "2026年12月23日到2026年12月29日")])
def test_the_calendar_counts_from_today(words, days):
    found = canvas_dates.ranges(words, date(2026, 4, 2), date(2026, 6, 30))
    assert found == canvas_dates.ranges(days, date(2026, 4, 2), date(2026, 6, 30))


@pytest.mark.parametrize("text, plain", [("周二三到五点付了多少", "周二的3点到5点"), ("周二和周三付了多少", "周二和周三")])
def test_a_day_of_the_week_beside_an_hour(text, plain):
    assert canvas_dates._digits(canvas_dates.clocked(text)).startswith(plain) or canvas_dates.clocked(text).startswith(plain.replace("3点到5", "三点到五"))
