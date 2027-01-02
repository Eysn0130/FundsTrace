"""Every part of a question that limits its result is in the search behind the answer, or is said first. Synthetic books."""
from datetime import date
from decimal import Decimal
import json
import re

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_dates, canvas_kept, case_database
from test_canvas_hours import books, results  # noqa: F401
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import SECOND_ROWS
from test_event_import import csv_rows
from test_folder_evidence import accepted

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
    shown = re.sub("^以下是程序按“.*”查的，模型没有按同样的条件查过。.*\n\n", "", shown)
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
    ("6月头一个星期付了多少？", "星期"), ("哪天付得最多？", "最多"), ("有没有哪一天两个账户同时动过账", "同时"), ("周二还我了多少", "还"), ("打到海港代理账上的有多少？", "打到"), ("至5月10日付了多少？", "至5月10日"),
    # Words that limit without being a condition, a money verb with no way read from it, and a number that no search was made with.
    ("仅本人经手的付款有几笔？", "仅"), ("测试周二跟我们互相转过几笔？", "互相"), ("退回来的钱有哪几笔", "退回"), ("四位数的付款有几笔？", "四位数"),
    # What a comparison, an order or one more letter makes of a word that says nothing alone.
    ("两个账户各自的第一笔付款", "各自"), ("向同一对手方付款次数最多的是谁？", "次"), ("两个账户哪个付得多", "付得多"), ("付款金额的中位数是多少", "中位数"),
    ("上次付款是什么时候", "上次"), ("测试吴三的银行卡号是多少", "卡号"), ("逢周二跟周二的往来", "逢"), ("远山的钱到了几笔？", "到了")])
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
    ("五一当天付了多少？", [{"payer": "本方"}], set()),
    ("5000元以下（含5000元）的人民币付款有哪些？", [{"payer": "本方", "at_most": "5000", "currency": "CNY"}], {3, 4, 8, 13, 14, 18, 22}),
    ("我什么时候付过五千美金", [{"payer": "本方", "currency": "USD"}], {6}), ("周二到底有没有把钱打回来给林一？", [{"payer": "测试周二", "payee": "本方"}], {9}),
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
    ("我方收到P汇款", "payee"), ("P向我方支付", "payee"), ("钱是P打过来的", "payee"), ("P那边进来的钱", "payee"), ("我们收过P多少钱", "payee"),
    ("付给P的和P付来的", "both"), ("P付过我们什么钱，我们又付过它什么钱", "both")])
def test_which_way_the_money_went(question, way):
    assert (canvas_kept._ways(question.replace("P", P)) or "") == way


@pytest.mark.parametrize("words, days", [
    ("上个月", "2026年11月1日到2026年11月30日"), ("本月", "2026年12月1日到2026年12月31日"), ("端午节", "2026年6月19日"), ("端午假期", "2026年6月19日到2026年6月21日"), ("清明小长假", "2026年4月4日到2026年4月6日"), ("清明节放假那三天", "2026年4月4日到2026年4月6日"), ("最近7天", "2026年12月23日到2026年12月29日")])
def test_the_calendar_counts_from_today(words, days):
    found = canvas_dates.ranges(words, date(2026, 4, 2), date(2026, 6, 30))
    assert found == canvas_dates.ranges(days, date(2026, 4, 2), date(2026, 6, 30))


@pytest.mark.parametrize("question, parts", [
    ("超过三万的收款和付给周二的钱", [["收款方：本方", "金额超过 30,000"], ["付款方：本方", "收款方：测试周二"]]),
    ("付给吴三的钱和不到1000的付款", [["付款方：本方", "收款方：测试吴三"], ["付款方：本方", "金额不到 1,000"]]),
    ("5月付给周二的钱和付给吴三的钱各多少", [["付款方：本方", "收款方：测试周二", "2026-05-01"], ["付款方：本方", "收款方：测试吴三", "2026-05-01"]])])
@pytest.mark.parametrize("wrong", WRONG)
def test_two_things_asked_for_together_are_two_answers(told, question, parts, wrong):
    head = told(question, *wrong)[0]
    titles = [line for line in head.splitlines() if line.startswith("**") and "（本案本方账户" in line]
    # Neither takes over the person or the amount of the other.
    assert all(any(all(word in line for word in part) and line.count("；") == len(part) - 1 for line in titles) for part in parts), head


def test_conditions_that_nothing_keeps_to_together_are_said_to_have_been_joined(told):
    shown = told("付给吴三超过三万的运费", {})[2]
    assert shown.startswith("注意：程序把“") and "没有一笔同时符合" in shown.split("\n")[0], shown


def test_days_off_that_are_set_anew_each_year_are_not_guessed():
    assert "元旦假期" in canvas_dates.years("2026年元旦假期付了多少", "2026-01-01", "2026-06-30")


@pytest.mark.parametrize("question", ["请列示5月的全部付款", "把5月的付款逐笔调出来瞅瞅", "嗯，顺便报一下5月付了多少", "烦请查明5月有无任何付款", "5月的付款，逐笔列给我。", "5月付款的明细都给我", "5月的付款，给个结论。"])
def test_words_that_only_make_the_request_are_not_named(told, question):
    shown = told(question, {"when": "5月", "payer": "本方"})[2]
    assert shown.startswith("**付款方：本方；时间：2026-05-01 至 2026-05-31**"), shown


@pytest.mark.parametrize("text, plain", [("周二三到五点付了多少", "周二的3点到5点"), ("周二和周三付了多少", "周二和周三")])
def test_a_day_of_the_week_beside_an_hour(text, plain):
    assert canvas_dates._digits(canvas_dates.clocked(text)).startswith(plain) or canvas_dates.clocked(text).startswith(plain.replace("3点到5", "三点到五"))


def test_every_number_of_the_question_is_looked_for_in_the_search():
    """Without any of the reading: 六一八 read as 六一 and a night cut at midnight are both seen."""
    from datetime import date
    from types import SimpleNamespace

    from app.services import canvas_guard

    def missing(question, days=(), start=None, stop=None, **given):
        when = tuple((date.fromisoformat(first), date.fromisoformat(last)) for first, last in days)
        return canvas_guard.numbers(question, ["测试周二"], [SimpleNamespace(given=given, when=when, start=start, stop=stop)])

    assert missing("六一八那天进的那笔", [("2026-06-01", "2026-06-01")])
    assert not missing("六一八那天进的那笔", [("2026-06-18", "2026-06-18")])
    assert missing("晚上十点到第二天早上六点", start="22:00", stop="23:59")
    assert not missing("晚上十点到第二天早上六点", start="22:00", stop="05:59")
    assert missing("付款三万五以上的", at_least="30000") and not missing("付款三万五以上的", at_least="35000")
    assert missing("前五笔付款", limit=3) and not missing("前五笔付款", limit=5)
    assert not missing("9700块5毛那笔", at_least="9700.5", at_most="9700.5")
    assert not missing("星期二一共付给周二几笔，列一下")


def test_a_name_inside_words_nobody_read_does_not_answer_for_them(told):
    """The model searched for the very person the question leaves out."""
    _, _, shown = told("剔除测试周二后的全部支出", {"party": "测试周二"})
    assert shown.startswith("注意：") and "剔除测试周二" in shown.splitlines()[0], shown


def test_how_the_list_is_sorted_is_not_a_second_order(told):
    _, _, shown = told("按时间先后排，最后一笔交易是哪一笔？", {})
    assert "注意：" not in shown and "ftrow:22" in shown and "从早到晚列出" not in shown, shown


@pytest.mark.parametrize("question, search, said", [
    # The model read a condition that the program did not, or read it the other way.
    ("海港代理一共付给他多少钱？", {"payee": "测试海港代理"}, "收付方向"), ("五月付给青石的钱", {"payer": "本方", "payee": "测试青石建材", "when": "5月", "summary": "运费"}, "摘要")])
def test_where_the_model_read_another_condition_both_are_named(told, question, search, said):
    _, _, shown = told(question, search)
    first = shown.splitlines()[0]
    assert first.startswith("注意：") and said in first and "读法不同" in first, shown


def test_what_the_program_alone_read_is_stated_first(told):
    """The model searched wider, so nobody but the program says that these are the conditions."""
    _, _, shown = told("5月付给青石建材多少？", {"party": "测试青石建材"})
    first = shown.splitlines()[0]
    assert "模型没有按同样的条件查过" in first and "2026-05-01" in first and "测试青石建材" in first, shown
    # Both read the same: nothing needs to be said.
    _, _, shown = told("5月付给青石建材多少？", {"payer": "本方", "payee": "测试青石建材", "when": "5月"})
    assert shown.startswith("**付款方：本方；收款方：测试青石建材") or shown.startswith("**收款方：测试青石建材；时间：2026-05-01"), shown


@pytest.mark.parametrize("question, given", [
    ("林甲在2026年6月一共收到多少钱？分别是谁付的？请给出每一笔的原始位置。", {"payee": "本方", "when": "2026年6月"}),
    ("请把本案全部往来按付款方、收款方汇总，写成一份 Excel 文件，要有笔数和金额合计。", {}),
    ("请用本案流水做一份 PowerPoint 简报：第一页写本案收入、支出、互转的笔数和合计，第二页按付款方和收款方列表。", {}),
    ("把本案全部往来写成一份 Word 说明，逐笔列出时间、金额和原件位置。", {}),
    ("把本案2026年5月的资金情况做成一份 PowerPoint 汇报，写明收入、付出和本方账户之间互转各多少笔、多少钱。", {"when": "2026年5月"}),
])
def test_how_the_result_is_to_be_laid_out_is_no_condition_left_out(told, question, given):
    assert "没有用作查询条件" not in told(question.replace("林甲", "本方"), given)[2]


@pytest.fixture
def two_holders(client, make_case):
    """Two persons of the case, and payers and payees of one of them."""
    cid, files = make_case("Synthetic holders"), {}
    people = {"周测试": "6222000000000011", "林合成": "6222000000000012", "赵样例": "6222000000000013", "钱样例": "6222000000000014", "孙样例": "6222000000000015"}
    for number, (own, day, payer, payee, amount) in enumerate([
            ("周测试", "2026-03-06", "赵样例", "周测试", "300.00"), ("周测试", "2026-03-08", "钱样例", "周测试", "500.00"),
            ("周测试", "2026-03-09", "周测试", "孙样例", "70.00"), ("林合成", "2026-03-07", "赵样例", "林合成", "999.00")], 1):
        files.setdefault(own + ".csv", []).append({
            "交易流水号": f"SYN{number:04}", "交易时间": day + " 10:00:00", "本方账号": people[own], "本方户名": own,
            "付款账号": people[payer], "付款人名称": payer, "收款账号": people[payee], "收款人名称": payee,
            "交易金额": amount, "交易币种": "CNY", "摘要": "往来"})
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == 4
    yield {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    case_database.release(cid)


@pytest.mark.parametrize("given", [{"party": "周测试"}, {"payee": "周测试"}, {"payee": "本方"}, {"payer": "周测试"}, {}])
def test_who_paid_what_one_of_several_holders_received_is_one_question(two_holders, client, desktop, given):  # noqa: F811
    grant = register(desktop, binding(client, two_holders))
    question = "周测试在2026年3月一共收到多少钱？分别是谁付的？"
    for name, arguments in [("case_db_summary", {**given, "when": "2026年3月"}), ("case_db_answer", {"text": "[[R1]]"}), ("case_db_answer", {"text": "[[R1]]"})]:
        reply = send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})
        if name == "case_db_answer" and "again" not in reply:
            break
    shown = reply["content"][0]["text"]
    assert "没有用作查询条件" not in shown, shown
    head, first = shown.split("（本案本方账户")[:2]
    assert "收款方：周测试" in head.splitlines()[-1] and "2026-03-01 至 2026-03-31" in head.splitlines()[-1], shown
    assert "共 2 笔，合计 CNY 800.00" in first and "赵样例" in first and "钱样例" in first, shown


@pytest.mark.parametrize("question, couples", [
    ("把本案全部往来按付款方、收款方汇总，写成一份 Excel 文件。", [
        ("周测试", "孙样例", "1", "70.00"), ("赵样例", "周测试", "1", "300.00"), ("赵样例", "林合成", "1", "999.00"), ("钱样例", "周测试", "1", "500.00")]),
    ("把本案全部往来写成一份 Excel 文件。", None)])
def test_a_file_by_payer_and_payee_names_each_account_of_the_case(two_holders, client, desktop, question, couples):  # noqa: F811
    grant = register(desktop, binding(client, two_holders))
    for _ in range(2):  # 往来 is a remark in these books too: asked once whether it is meant.
        reply = send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": "case_db_export", "arguments": {"conditions": {"by": "对方"}, "each": True}, "question": question}})
        file = json.loads(reply["content"][0]["text"])
        if "refused" not in file:
            break
    assert file["payment_count"] == 4 and sum(Decimal(row[-1]) for row in file["sums"]) == Decimal("1869.00")
    if couples:
        assert sorted((row[0], row[1], row[-2], row[-1]) for row in file["sums"]) == sorted(couples)
    else:
        assert ["赵样例", "本方 2 个账户"] in [row[:2] for row in file["sums"]]


def test_a_section_about_the_own_accounts_reads_what_went_between_them(client, desktop, make_case):  # noqa: F811
    cid, files = make_case("Synthetic transfers"), {}
    own = {"周测试": "6222000000000011", "林合成": "6222000000000012"}
    people = own | {"赵样例": "6222000000000013"}
    for number, (holder, payer, payee, amount) in enumerate([
            ("周测试", "赵样例", "周测试", "300.00"), ("周测试", "周测试", "林合成", "70.00"), ("林合成", "周测试", "林合成", "70.00"),
            ("林合成", "林合成", "赵样例", "999.00"), ("林合成", "林合成", "周测试", "5.50"), ("周测试", "林合成", "周测试", "5.50")], 1):
        files.setdefault(holder + ".csv", []).append({
            "交易流水号": "SYN" + amount, "交易时间": "2026-03-06 10:00:00", "本方账号": people[holder], "本方户名": holder,
            "付款账号": people[payer], "付款人名称": payer, "收款账号": people[payee], "收款人名称": payee,
            "交易金额": amount, "交易币种": "CNY", "摘要": "货款"})
    accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    grant, question = register(desktop, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})), "把资金情况做成一份 PowerPoint 汇报，写明收入、付出和本方账户之间互转。"
    read = lambda **more: json.loads(send(desktop, {"method": "tools/call", "grant": grant, "params": {  # noqa: E731
        "name": "case_db_export", "arguments": {"conditions": {"by": "对方"}, "each": True, **more}, "question": question}})["content"][0]["text"])
    whole, inside = read(), read(inside=True)
    assert whole["payment_count"] == 4 and inside["payment_count"] == 2, (whole, inside)
    assert sorted((row[0], row[1], row[-1]) for row in inside["sums"]) == [("周测试", "林合成", "70.00"), ("林合成", "周测试", "5.50")]
    assert {(row[1], row[3]) for row in inside["rows"]} == {("周测试", "林合成"), ("林合成", "周测试")}
    assert inside["title"].startswith("本方账户之间互转") and "本方账户之间互转" not in whole["title"]
    case_database.release(cid)


@pytest.mark.parametrize("question", [
    "周测试那里在2026年3月一共收到多少钱？分别是谁付的？", "从周测试一共收到多少钱？分别是谁付的？", "周测试一共付了多少钱？分别是谁付的？"])
def test_who_received_stays_open_where_the_words_leave_it_open(question):
    person = canvas_kept.Condition("people", "周测试", lambda one, side=None: True, {"party": "周测试"})
    ask = canvas_kept.Ask(held={"people": [person]})
    assert not canvas_kept._received(ask, question.split("？")[0]) and ask.held["people"] == [person]


@pytest.mark.parametrize("question, given, word", [
    ("把本案大额往来写成一份 Word 说明。", {}, "大额"),
    ("把本案往来写成一份 Word 说明，只要第二笔。", {}, "第二"),
])
def test_a_condition_beside_the_layout_is_still_named(told, question, given, word):
    shown = told(question, given)[2]
    assert "注意：" in shown and word in shown.split("（本案本方账户")[0], shown


@pytest.mark.parametrize("question", ["把海港代理和青石建材之间的往来写成一份 Word 说明，写明每一笔的日期、方向、金额和状态。", "海港代理和青石建材之间有哪些往来？"])
def test_one_of_two_persons_and_a_month_nobody_asked_for_are_said(told, question):
    first = told(question, {"party": "测试海港代理", "when": "5月"})[2].split("（本案本方账户")[0]
    assert "“青石建材”这次没有用作查询条件" in first and "还限定了时间" in first and "状态" not in first, first
    first = told(question, {"payer": "测试海港代理", "payee": "测试青石建材"})[2].split("（本案本方账户")[0]
    assert "注意：" not in first, first


def test_the_models_words_beside_a_file_keep_no_payer_or_payee_the_program_does_not_show():
    shown = "| 付款方 | 收款方 | 币种 | 笔数 | 合计 |\n|---|---|---|---|---|\n| 林合成 | 周测试 | CNY | 2 | 128,000.00 |\n| 周测试（2 个账户） | 丙测试商行 | CNY | 1 | 70,000.00 |\n\n林合成 付给 周测试 共 2 笔"
    kept = canvas_answer._borne_out("\n".join([
        "主要情况：", "- 林合成 → 周测试：2 笔，128,000.00 元", "- 丙测试商行 → 周测试：1 笔，70,000.00 元", "- 周测试 → 丙测试商行：1 笔，70,000.00 元", "",
        "| 付款方 | 收款方 | 金额 |", "|---|---|---|", "| 周测试 | 林合成 | 128,000.00 |", "", "文件已放好。"]), shown)
    assert kept.split("\n") == ["主要情况：", "- 林合成 → 周测试：2 笔，128,000.00 元", "- 周测试 → 丙测试商行：1 笔，70,000.00 元", "", "文件已放好。"]
