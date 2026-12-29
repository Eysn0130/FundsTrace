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
    head, _, shown = told(question, *wrong)
    assert not head.startswith("注意：")
    holds(shown, rows)


@pytest.mark.parametrize("question, word", [("出差时付了多少？", "出差时"), ("发工资前付了多少？", "发工资"), ("平均每笔付多少？", "平均"), ("假期里付了多少？", "假期")])
def test_what_nobody_can_read_is_said_before_any_figure(told, question, word):
    _, _, shown = told(question, {"payer": "本方"})
    first = shown.splitlines()[0]
    assert first.startswith("注意：") and word in first and "不能直接当作答案" in first, shown


def test_another_time_never_takes_the_place_of_the_one_asked_for(told):
    head, _, shown = told("上个月付了几笔？", {"when": "6月", "payer": "本方"})
    holds(head, set())
    assert "时间：2026-11-01 至 2026-11-30" in head and "时间：2026-06-01" not in shown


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
