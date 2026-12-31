"""What a question names outright is what its answer begins with, whatever the model searched beside it. Synthetic books."""
import re

import pytest

from app.services import canvas_answer, canvas_asked, canvas_dates
from app.services.canvas_flows import Facts
from test_canvas_hours import answer, books, results  # noqa: F401
from test_canvas_query import binding, desktop, register, send  # noqa: F401

IN = {"payee": "本方"}
EVERY = "SELECT trade_no, flow_no, summary, amount, time FROM ledger_rows WHERE trade_no LIKE 'SYN%'"
TUESDAYS = "SELECT flow_no, time FROM ledger_rows WHERE DAYNAME(time) = 'Tuesday'"
WHOLE, LIST = "**本案全部往来**", "**查到的流水**"


@pytest.fixture
def told(books, client, desktop):  # noqa: F811
    """What the model is told of each call, and what the person is shown."""
    def ask(question, *calls):
        grant, said = register(desktop, binding(client, books)), []

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})
        for one in calls:
            name, arguments = ("case_db_query", {"sql": one}) if isinstance(one, str) else one if isinstance(one, tuple) else ("case_db_summary", one)
            said.append(call(name, arguments)["content"][0]["text"])
            if said[-1].startswith("核对条件"):  # Asked back once, and meant.
                said[-1] = call(name, arguments)["content"][0]["text"]
        shown = call("case_db_answer", {"text": "[[R1]]"})
        assert "again" not in shown, shown
        return said, shown["content"][0]["text"]
    return ask


@pytest.mark.parametrize("question", ["流水号 SYN0999 是什么交易？", "有没有流水号是 syn0999 的？", "SYN0999 这笔是谁付给谁，多少钱？", "交易流水号：SYN0999，是谁付的", "流水 SYN0999 是谁付的？", "流水号 SYN 0999 是什么交易？"])
@pytest.mark.parametrize("calls", [[], [{"trade_no": "SYN0999", "order": "金额从大到小", "limit": 1}, EVERY], [{}], [EVERY], [{"order": "时间从晚到早", "limit": 5}, EVERY, {"payer": "测试周二"}]])
def test_a_number_nobody_has_is_the_whole_answer(told, question, calls):
    said, shown = told(question, *calls)
    assert shown.startswith("**没有查到符合条件的流水**：流水号：SYN0999（") and "\n" not in shown, shown
    assert not said or "这就是答案" in said[0] or "[[R1]] 相同" in said[0] or "[[R1]]" in said[0]


@pytest.mark.parametrize("question", ["SYN0006 这笔是谁付给谁，多少钱？", "流水号SYN0006的对方是谁？", "SYN0006 是什么时候付的？"])
@pytest.mark.parametrize("calls", [[], [("case_db_drill", {"handle": "SYN0006"})], [("case_db_drill", {"handle": "SYN0006"}), {}, "SELECT * FROM ledger_rows WHERE flow_no = 6006", {"order": "时间从早到晚", "limit": 50}]])
def test_a_number_somebody_has_stands_first_and_alone(told, question, calls):
    said, shown = told(question, *calls)
    assert results(shown) == [shown.splitlines()[0]] and shown.startswith("**流水号：SYN0006**") and "| 5,000.00 | 代理费 | SYN0006 |" in shown and LIST not in shown
    assert all("SYN0006" in one for one in said[:1])


def test_two_numbers_and_one_of_them_is_there(told):
    _, shown = told("流水号 SYN0006 和 SYN0999 各是多少钱？", {})
    assert "**流水号：SYN0006**" in shown and "**没有查到符合条件的流水**：流水号：SYN0999" in shown and WHOLE not in shown


def test_what_else_is_asked_comes_after_the_number(told):
    _, shown = told("流水号 SYN0006 的对方一共收了多少钱？", {}, {"payee": "测试海港代理"})
    first, second, *_ = results(shown)
    assert "流水号：SYN0006" in first and "收款方：测试海港代理" in second


@pytest.mark.parametrize("question", [
    "SYN0006 对方的流水有多少", "SYN0006 是什么，收入是多少，支出是多少", "SYN0006 对方账户的流水", "SYN0006 日期的流水", "SYN0006 对方是谁，付款有多少", "SYN0006 摘要的交易", "SYN0006 对方付了多少",
    "SYN0006 和对方的流水", "SYN0006 这笔的收款人是谁，他还收了多少？", "SYN0006 之外的付款", "SYN0006 那天有什么交易", "SYN0006 这笔钱后来到哪里了？"])
def test_a_question_of_more_than_the_payment_is_known(question):
    assert not canvas_asked.only(question, ["SYN0006"])


@pytest.mark.parametrize("question", [
    "帮我查一下流水号SYN0006", "SYN0006这笔交易的具体情况", "流水号 SYN0006 的收款人账号是什么", "SYN0006 这笔是收入还是支出？", "流水号是SYN0006的这笔钱转给了谁", "SYN0006号流水是谁的", "SYN0006 是什么交易，多少钱，写的什么摘要？"])
def test_a_question_of_the_payment_alone_is_known(question):
    assert canvas_asked.only(question, ["SYN0006"])


def test_the_other_results_are_shown_where_more_is_asked(told):
    _, shown = told("SYN0006 对方的流水有多少", {"party": "测试海港代理"})
    assert "流水号：SYN0006" in results(shown)[0] and any("往来涉及：测试海港代理" in one for one in results(shown)), shown


@pytest.mark.parametrize("question", ["流水号 SYN01 开头的有哪些？", "流水号 SYN0101 到 SYN0105 之间有哪些？", "6210000000000012 这个账户收了多少付了多少？", "尾号0012的付款有哪些？", "合同 HT-2026-001 付了吗？", "凭证号 A12345 这笔付了吗？", "第3号流水是什么？"])
def test_a_piece_or_another_number_is_none_of_a_payment(question):
    assert not canvas_asked.numbers(question)[0]


@pytest.mark.parametrize("calls", [[], [{"trade_no": "syn0019"}], [{"trade_no": "SYN0019", "original": True}]])
def test_an_original_is_read_for_the_number(told, calls):
    _, shown = told("查一下流水号 syn0019 的原件，哪个文件第几行？", *calls)
    assert "B.csv" in shown and "第 6 行" in shown and "18300" in shown and "原格" in shown and len(results(shown)) == 1


NOTE = "问话里的“周二”按本案的“测试周二”查，不是按星期二查"


@pytest.mark.parametrize("calls", [[TUESDAYS], [{"when": "周二"}, TUESDAYS], [TUESDAYS, {}], [{}, {"payer": "周二", **IN}, TUESDAYS], [{}, {"payer": "测试周二", **IN}]])
def test_a_person_called_like_a_day_is_that_person(told, calls):
    _, shown = told("周二从来没还过钱，对吗？", *calls)
    # Whether a payment paid something back only its summary can tell, and that is said first.
    first, title = [line for line in shown.splitlines() if line][:2]
    assert first.startswith("注意：") and "“还”" in first
    assert NOTE in title and "周二" in title.split("（")[0] and "| 还款 |" in shown, shown
    assert LIST not in shown and "2026-05-19" not in shown.split(WHOLE)[0]


@pytest.mark.parametrize("question, noted", [("测试周二还过钱吗？", False), ("周二付过钱吗？", True), ("每周二付出几笔？", False), ("周二那天付出几笔？", False), ("周四付出几笔？", False), ("5月12日周二付出几笔？", False), ("周二（5月12日）付出几笔？", False)])
def test_the_title_says_which_reading_was_taken(told, question, noted):
    _, shown = told(question, {"party": "测试周二"})
    assert (NOTE in shown) is noted


@pytest.mark.parametrize("question", ["5月12日（周二）付了几笔", "2026-05-12周二付款", "5.12周二付款", "五月十二日周二付款", "周一和周二付了哪些钱", "周一到周五付款", "周二、周四的付款", "所有周二的付款", "5月的周二付款", "按周二统计付款",
                                      "上周二付款", "逢周二付款", "周二那天付款"])
def test_a_day_is_no_person(question):
    assert not canvas_asked.people(Facts(question=question), ["测试周二", "测试周三"])


@pytest.mark.parametrize("question, words", [("周二转了多少钱给周三", ["周二", "周三"]), ("周二付过多少钱", ["周二"]), ("周二5月付了几笔", ["周二"]), ("周一转过钱吗", [])])
def test_a_party_called_like_a_day_is_known(question, words):
    assert [*canvas_asked.people(Facts(question=question), ["测试周二", "测试周三"])] == words


@pytest.mark.parametrize("question, when, title", [
    ("5月12日（周二）付了几笔？", "5月12日", "时间：2026-05-12"), ("周二5月付了几笔？", "5月", "时间：2026-05-01 至 2026-05-31"), ("5月周二付了几笔？", "5月", "时间：2026-05-01 至 2026-05-31")])
def test_a_result_for_the_day_that_was_named_never_goes(told, question, when, title):
    _, shown = told(question, {"when": when})
    assert any(title in one and "周二" not in one.split("（")[0] for one in results(shown)), shown


def test_a_day_is_not_said_to_be_a_person(told):
    said, shown = told("5月12日（周二）付了几笔？", {"when": "5月12日"})
    # Nothing was paid out on that day, which is the answer. What came in is not taken for it.
    asked, other = shown.split(canvas_answer.OTHER)
    assert "核对条件" not in said[0] and asked.startswith("以下是程序按“付款方：本方；时间：每周二（2026-05-12 至 2026-05-12）”查的") and "测试周二" not in asked
    assert "\n\n**没有查到符合条件的流水**：付款方：本方；时间：每周二（2026-05-12" in asked and "注意" not in asked
    assert "| 测试周二 | 测试林一 | CNY | 5,000.00 |" in other


def test_a_real_day_of_the_week_is_searched_as_such(told):
    _, shown = told("每周二都有哪些流水？", TUESDAYS)
    assert shown.startswith("**时间：每周二**") and "往来涉及" not in shown and LIST not in shown


@pytest.mark.parametrize("question, calls, first", [
    ("海港代理付过多少钱？", [{}, {"payer": "海港代理"}], "海港代理"),
    ("5月有几笔流水？", [{}, {"when": "5月"}], "时间：2026-05-01 至 2026-05-31"),
    ("租金收了多少？", [{**IN}, {**IN, "summary": "租金"}], "摘要含“租金”")])
def test_the_whole_case_never_stands_before_what_was_named(told, question, calls, first):
    for turn in (calls, calls[::-1]):
        shown = told(question, *turn)[1]
        assert first in results(shown)[0], shown


def test_nothing_of_what_was_named_stands_before_the_whole_case(told):
    _, shown = told("测试赵六有几笔流水？", {"party": "测试赵六"}, {})
    assert shown.startswith("**没有查到符合条件的流水**：往来涉及：测试赵六") and shown.index("没有出现“测试赵六”") < shown.index(WHOLE), shown


NIGHT = "晚上十点以后到凌晨一点之间"


def test_a_list_is_not_cut_short_unasked(told):
    _, shown = told(f"{NIGHT}转过钱吗？", {"when": NIGHT, "order": "时间从晚到早", "limit": 1})
    assert all(one in shown for one in ("| 5,000.00 |", "| 3,000.00 |", "| 600.00 |", "| 450.75 |")) and "未列" not in shown


@pytest.mark.parametrize("question, given, rows", [
    ("最大的一笔收款是哪笔？", {**IN, "order": "金额从大到小", "limit": 1}, None), ("前三笔付款", {"payer": "本方", "order": "时间从早到晚", "limit": 3}, 3),
    ("最近一次付款是什么时候？", {"payer": "本方", "order": "时间从晚到早", "limit": 1}, 1), ("列三笔付款看看", {"payer": "本方", "order": "时间从早到晚", "limit": 3}, 3),
    ("第一笔付款是给谁的？", {"payer": "本方", "order": "时间从早到晚", "limit": 1}, 1), ("付款都有哪些？", {"payer": "本方", "order": "时间从早到晚", "limit": 2}, 10)])
def test_as_many_as_are_asked_for(told, question, given, rows):
    _, shown = told(question, given)
    listed = sum(line.startswith("| 2026-") for line in shown.splitlines())
    assert listed == (rows or 3) and "未列" in shown, shown  # The largest one of each of three currencies.


@pytest.mark.parametrize("question, says", [
    ("最近一个月付出哪些？", False), ("最近三个月的付款", False), ("有没有一笔转出去、又有同样金额转进来的？", False), ("四月付款有哪几笔？", False), ("每一笔都列出来", False), ("他最近给谁转过钱？", False),
    ("最近三笔", True), ("倒数第二笔", True), ("最早的付款", True), ("前几笔", True), ("再来五笔", True)])
def test_what_says_how_many(question, says):
    assert (canvas_asked.rows(question, {"limit": 1})["limit"] == 1) is says


TUESDAY = ["SYN0003", "SYN0016", "SYN0009", "SYN0010", "SYN0022"]
LAST = "2026-06-30 23:59:10"
SHORT = "SELECT flow_no, time FROM ledger_rows WHERE time < '2026-06-30'"


def listed(shown):
    return re.findall(r"\| (SYN\d{4}) \|", shown)


@pytest.mark.parametrize("question", ["每周二都有哪些转账？", "星期二有哪些流水", "所有周二的转账", "周二全天有哪些交易？", "每周周二的流水"])
@pytest.mark.parametrize("calls", [[], [{"when": "星期二"}], [{}, TUESDAYS, SHORT], [{"by": "对方"}]])
def test_a_day_of_the_week_is_searched_by_the_program(told, question, calls):
    if question.startswith("周二全天") or question.startswith("每周周"):
        calls = calls[:1]
    _, shown = told(question, *calls)
    assert results(shown) == [shown.splitlines()[0]] and shown.startswith("**时间：每周二**") and listed(shown) == TUESDAY and LAST in shown


@pytest.mark.parametrize("question, title, numbers", [
    ("5月每周二的付款", "付款方：本方；时间：每周二（2026-05-01 至 2026-05-31）", ["SYN0010"]),
    ("周末付了多少？", "付款方：本方；时间：每周六、周日", ["SYN0004", "SYN0006"]),
    ("每周二晚上十点以后转过钱吗？", "时间：每周二；每天 22:00 至 23:59", ["SYN0003", "SYN0022"]),
    ("每周二付给远山贸易多少钱？", "收款方：测试远山贸易；时间：每周二", ["SYN0010"]),
    ("每周二收到多少？", "收款方：本方；时间：每周二", ["SYN0009"])])
def test_what_is_said_beside_the_day_of_the_week_is_kept(told, question, title, numbers):
    _, shown = told(question)
    assert shown.startswith(f"**{title}**") and listed(shown) == numbers, shown


@pytest.mark.parametrize("question, call", [("每周二付给谁最多？", {"by": "对方"}), ("每周二超过三千的有哪些？", {"over": "3000"})])
def test_the_days_of_the_week_no_search_kept_to_are_searched_and_stand_first(told, question, call):
    _, shown = told(question, call)
    assert "每周二" in results(shown)[0], results(shown)


@pytest.mark.parametrize("text, rest, days", [
    ("每周二", "", {2}), ("星期天", "", {7}), ("周末", "", {6, 7}), ("周一到周五", "", {1, 2, 3, 4, 5}), ("周五至周一", "", {5, 6, 7, 1}), ("周二、周四", "", {2, 4}),
    ("5月每周二", "5月", {2}), ("每个礼拜二晚上10点以后", "晚上10点以后", {2}), ("周一三五", "", {1, 3, 5}), ("周二四", "", {2, 4}), ("周一、三、五", "", {1, 3, 5}), ("每周一和周三", "", {1, 3}), ("周六日付款", "付款", {6, 7}), ("周五一共付了多少", "一共付了多少", {5})])
def test_days_of_the_week_are_read(text, rest, days):
    assert canvas_dates.weekly(text)[:2] == (rest, days)


@pytest.mark.parametrize("text, day, rest", [
    ("周二三百元", 2, "的三百元"), ("周二三十元以上的付款", 2, "的三十元以上的付款"),
    ("周五六十元以上的支出", 5, "的六十元以上的支出")])
def test_the_amount_after_a_weekday_keeps_every_digit(text, day, rest):
    # The unit belongs to the amount. A following numeral cannot name another weekday here.
    assert canvas_dates.weekly(text) == (rest, frozenset({day}), text[:2])


@pytest.mark.parametrize("text", ["上周二", "下周二", "本周二", "第一个周二", "周二三笔", "周二日均", "周三一", "周一二季度的支出", "周二三倍", "周二三月", "5月", "周转", "周一和上周三"])
def test_what_is_no_day_of_every_week_is_not_read(text):
    assert canvas_dates.weekly(text) is None


@pytest.mark.parametrize("question", ["除了周二以外的付款", "5月12日周二付了多少", "他每周二付了多少", "海港代理每周二付了多少", "每周二付了几笔租金", "每周二是谁付的款", "周二那天付了多少", "周五福付了多少"])
def test_a_question_not_read_to_its_last_word_is_left_to_the_model(question):
    assert canvas_asked.week(Facts(question=question, parties=["测试海港代理"], surnamed=canvas_asked.surnamed(question, ["周五福"]))) is None


def test_an_amount_beside_a_day_is_no_date():
    assert [*canvas_asked.people(Facts(question="周二付3.5万是哪天"), ["测试周二"])] == ["周二"]


def test_the_way_is_left_open_where_it_is_not_sure():
    asked = canvas_asked.week(Facts(question="每周二收支", parties=[]), False)
    assert asked["when"] == "每周二" and not {"payer", "payee"} & asked.keys()


@pytest.mark.parametrize("question, sql, end", [
    ("都有哪些转账？", SHORT, "2026-07-01"),
    ("都有哪些手续费？", SHORT + " AND summary LIKE '%费%'", "2026-07-01"),
    ("6月付了哪些？", "SELECT flow_no FROM ledger_rows l WHERE l.time BETWEEN '2026-06-01' AND '2026-06-30'", "2026-07-01"),
    ("5月有哪些转账？", "WITH a AS (SELECT * FROM ledger_rows WHERE time >= '2026-05-01' AND time < '2026-05-30') SELECT flow_no FROM a", "2026-06-01"),
    ("都有哪些转账？", "SELECT flow_no FROM ledger_rows WHERE CAST(time AS DATE) < DATE '2026-06-30'", "2026-07-01")])
def test_an_end_that_cuts_off_the_last_day_is_sent_back_and_not_shown(lenient, question, sql, end):
    said, again, shown = lenient(question, sql)
    assert "没有查全" in said[0] and f"time < '{end}'" in said[0] and f"time < '{end}'" in again
    # The program then searches by itself, to the last day, and nothing is left out.
    many, last = {"6月付了哪些？": (5, "SYN0022"), "都有哪些手续费？": (1, "SYN0022"), "5月有哪些转账？": (7, "SYN0011")}.get(question, (22, ""))
    assert LIST not in shown and f"共 {many} 笔" in shown and last in shown and "漏掉了首日" not in shown, shown
    said, again, shown = lenient(question, sql, "SELECT flow_no FROM ledger_rows WHERE time >= '2026-06-01' AND time < '2026-07-01'")
    assert "漏掉了首日" not in shown and (canvas_answer.OTHER in shown or not again and LIST in shown and "2026-07-01" in shown and "| 450.75 |" in shown), shown


@pytest.mark.parametrize("question, sql, words", [
    ("最近都有哪些转账？", "SELECT flow_no FROM ledger_rows WHERE time >= '2026-06-01'", "查询条件：时间从 2026-06-01 起。"),
    ("都有哪些转账？", "SELECT flow_no FROM ledger_rows WHERE time >= '2026-05-01'", "全案共 22 笔，其中 8 笔不在查询结果里"),
    ("都有哪些转账？", "SELECT flow_no FROM ledger_rows WHERE amount > 100 LIMIT 3", "查询只取 3 行"),
    ("都有哪些转账？", "SELECT flow_no FROM ledger_rows", "全案共 22 笔，都在查询结果里")])
def test_the_model_s_own_table_says_what_it_was_limited_to(lenient, question, sql, words):
    said, _, shown = lenient(question, sql)
    assert "没有查全" not in said[0] and LIST in shown and words in shown and ("程序没有核对" in shown) is ("都在查询结果里" not in shown), shown


def test_a_period_the_program_reads_itself_stands_before_the_model_s_own_query(lenient):
    shown = lenient("5月以前有哪些转账？", "SELECT flow_no FROM ledger_rows WHERE time < '2026-05-01'")[2]
    assert shown.startswith("以下是程序按“时间：2026-04-02 至 2026-04-30”查的，模型自己写的查询没有和它核对过。") and "\n\n**时间：2026-04-02 至 2026-04-30**" in shown


@pytest.fixture
def lenient(books, client, desktop):  # noqa: F811
    """(what the model is told, what it is sent back with, what the person is shown)"""
    def ask(question, *queries):
        grant = register(desktop, binding(client, books))

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})
        said = [call("case_db_query", {"sql": one})["content"][0]["text"] for one in queries]
        shown = call("case_db_answer", {"text": "[[R1]]"})
        again = shown.get("again", "")
        if again:
            shown = call("case_db_answer", {"text": "[[R1]]"})
        return said, again, shown["content"][0]["text"]
    return ask


@pytest.mark.parametrize("calls", [[], [{}], [{"order": "时间从早到晚"}, EVERY]])
def test_the_other_party_of_a_payment_is_looked_up(told, calls):
    _, shown = told("SYN0006 对方的流水有多少？", *calls)
    first, second, *_ = results(shown)
    assert "流水号：SYN0006" in first and "往来涉及：测试海港代理" in second and WHOLE not in results(shown)
    assert listed(shown)[:5] == ["SYN0006", "SYN0015", "SYN0006", "SYN0011", "SYN0020"]


@pytest.mark.parametrize("calls", [[{}], [{}, "SELECT flow_no FROM ledger_rows WHERE amount > 100"]])
def test_nobody_is_shown_the_whole_case_beside_a_person(told, calls):
    _, shown = told("周二从来没还过钱，对吗？", *calls, {"party": "测试周二"})
    assert "测试周二" in results(shown)[0] and not any(WHOLE in one or LIST in one for one in results(shown)) and "没有列出" not in shown


def test_the_whole_case_stays_where_it_is_asked_for(told):
    _, shown = told("流水号 SYN0006 占全案多少？", {})
    assert any(WHOLE in one for one in results(shown))


def test_a_table_of_the_model_s_own_is_as_any_other(lenient):
    _, _, shown = lenient("最早的一笔流水是什么？", "SELECT flow_no FROM ledger_rows ORDER BY time LIMIT 1")
    assert "| SYN0001 | [目录原件.zip · A.csv 第 2 行](ftrow:1) |" in shown and "| 时间 | 付款方 | 收款方 | 币种 | 金额 | 摘要 | 交易流水号 | 原件位置 |" in shown
    assert "**最早的一笔**：2026-04-02 08:15:20，测试远山贸易 付给 测试林一 CNY 88,000.00" in shown and "列出 1 笔，另有 21 笔未列" in shown


def test_a_query_that_names_no_payment_is_no_answer(lenient):
    said, again, shown = lenient("一共付了多少？", "SELECT sum(amount) FROM ledger_rows")
    assert again and "|" not in shown


@pytest.mark.parametrize("wider", [{"when": "5月", "payer": "本方"}, {"when": "5月"}, {}, {"payer": "本方"}])
def test_nothing_on_the_day_asked_for_comes_first(told, wider):
    _, shown = told("5月13日付了几笔？", {"when": "5月13日", "payer": "本方"}, wider)
    assert shown.startswith("**没有查到符合条件的流水**：付款方：本方；时间：2026-05-13") and len(results(shown)) == 1 and "没有列出" not in shown, shown


def test_more_days_stay_where_they_are_asked_for(told):
    _, shown = told("5月13日付了几笔？占5月全部的多少？", {"when": "5月13日", "payer": "本方"}, {"when": "5月", "payer": "本方"})
    assert any("2026-05-01 至 2026-05-31" in one for one in results(shown))


@pytest.mark.parametrize("question, more, title", [("一共几笔流水，付出去几笔，收进来几笔？", {}, WHOLE), ("5月一共几笔，付出去几笔，收进来几笔？", {"when": "5月"}, "时间：2026-05-01 至 2026-05-31")])
def test_the_total_of_both_ways_is_added(told, question, more, title):
    _, shown = told(question, {"payer": "本方", **more}, {"payee": "本方", **more})
    assert title.strip("*") in results(shown)[0] and "付款方" not in results(shown)[0] and "付出 " in shown.split("| ---")[0], shown


@pytest.mark.parametrize("sql, missing", [
    ("SELECT flow_no FROM ledger_rows l JOIN (SELECT 1 x) b ON l.time < '2026-06-30'", 1),
    ("SELECT flow_no FROM (SELECT * FROM ledger_rows ORDER BY time LIMIT 4)", 18),
    ("WITH a AS (SELECT * FROM ledger_rows LIMIT 5 OFFSET 3) SELECT flow_no FROM a", 17),
    ("SELECT flow_no FROM ledger_rows ORDER BY time OFFSET 6", 6),
    ("SELECT flow_no FROM ledger_rows ORDER BY time LIMIT 3+2", 17),
    ("SELECT min(flow_no) flow_no FROM ledger_rows GROUP BY currency", 19),
    ("SELECT flow_no FROM ledger_rows QUALIFY row_number() OVER (ORDER BY time) = 1", 21),
    ("SELECT flow_no FROM ledger_rows WHERE NOT time >= '2026-06-30'", 1),
    ("SELECT flow_no FROM (SELECT flow_no, time AS t FROM ledger_rows) WHERE t < '2026-06-30'", 1)])
def test_what_a_query_drops_is_counted_however_it_drops_it(lenient, sql, missing):
    _, _, shown = lenient("都有哪些转账？", sql)
    assert LIST in shown and f"全案共 22 笔，其中 {missing} 笔不在查询结果里。" in shown and "没有条件" not in shown, shown


def test_nothing_is_missing_in_the_time_asked_about(lenient):
    _, _, shown = lenient("5月有哪些转账？", "SELECT flow_no FROM ledger_rows WHERE time >= '2026-05-01' AND time < '2026-06-01' AND amount > 5000")
    # The program lists the whole month itself, so that nothing of it is missing.
    assert results(shown)[0].startswith("**时间：2026-05-01 至 2026-05-31**") and "共 7 笔" in shown, shown


def test_the_month_asked_for_as_well_is_shown(told):
    _, shown = told("5月13日付了几笔？那个月付了几笔？", {"when": "5月13日", "payer": "本方"}, {"when": "5月", "payer": "本方"})
    assert any("2026-05-01 至 2026-05-31" in one for one in results(shown)), shown


@pytest.mark.parametrize("sql, words", [
    ("CAST(time AS date) = '2026-05-12' AND amount > 100", "时间在 2026-05-12；金额超过 100。"), ("time::date BETWEEN '2026-05-01' AND '2026-05-31' AND summary LIKE '%费%'", "时间从 2026-05-01 到 2026-05-31；摘要含“费”。"),
    ("currency IN ('CNY','USD') AND 100 < amount", "币种是 CNY、USD 之一；金额超过 100。"), ("time >= '2026-05-01' AND abs(amount) > 5", "时间从 2026-05-01 起。查询还有别的条件，程序没能确认。"),
    ("amount > 100 OR summary = '费'", "程序没能确认"), ("contains(summary, '费') AND own_name <> 'x'", "摘要含“费”；本方户名不是 x。"),
    ("time > '2026-06-01'", "时间晚于 2026-06-01 0 点。"), ("time::date > '2026-06-01'", "时间晚于 2026-06-01。"),
    ("NOT EXISTS (SELECT 1 FROM ledger_rows b WHERE b.flow_no=ledger_rows.flow_no AND b.summary LIKE '%费%')", "程序没能确认")])
def test_the_conditions_are_said_in_the_person_s_words(lenient, sql, words):
    _, _, shown = lenient("最近都有哪些转账？", f"SELECT flow_no FROM ledger_rows WHERE {sql}")
    assert words in shown and not re.search("SELECT|WHERE|CAST|AND|LIKE|\"", shown), shown


@pytest.mark.parametrize("call", [{"order": "不分组"}, {"by": "时间从早到晚"}, {"order": "随便"}, {"by": "随便", "order": "不分组"}, {"by": "不分组", "order": "对方"}])
def test_a_word_for_sorting_that_is_none_stops_no_search(told, call):
    said, shown = told("从6月15日到最后一天一共有几笔流水？", {"when": "6 月 15 日到 6 月 30 日", **call})
    assert "2026-06-15 至 2026-06-30" in results(shown)[0] and "共 4 笔" in shown and "不在可选范围" not in said[0], shown


def one_by_one(client, desktop, books, question):
    grant = register(desktop, binding(client, books))
    return lambda name, arguments: send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": question}})


def test_a_part_of_the_period_does_not_end_the_answer(books, client, desktop):  # noqa: F811
    call = one_by_one(client, desktop, books, "从6月15日到最后一天一共有几笔流水？")
    call("case_db_summary", {"when": "6月15日"})
    back = call("case_db_answer", {"text": "[[R1]]"})
    assert "2026-06-15 到 2026-06-30" in back["again"]
    call("case_db_summary", {"when": "6月15日"})  # It goes on as before: the program searches the whole.
    shown = call("case_db_answer", {"text": "[[R1]]"})["content"][0]["text"]
    assert "2026-06-15 至 2026-06-30" in results(shown)[0] and "共 4 笔" in shown.split("| ---")[0] and "没有确认" not in shown, shown


def test_a_search_that_was_refused_is_not_forgotten(books, client, desktop):  # noqa: F811
    call = one_by_one(client, desktop, books, "海港代理都有哪些流水？")
    call("case_db_summary", {"party": "测试海港代理"})
    assert "没有执行" not in call("case_db_summary", {"party": "测试海港代理"})["content"][0]["text"]
    call("case_db_summary", {"party": "测试海港代理", "over": "很多"})
    told = call("case_db_summary", {"party": "测试海港代理"})["content"][0]["text"]
    assert "有一次查询没有执行" in told and "直接结束" not in told
    assert "没有执行" in call("case_db_answer", {"text": "[[R1]]"})["again"]
    assert "再" not in call("case_db_answer", {"text": "[[R1]]"}).get("again", "")


@pytest.mark.parametrize("question", ["周一三五都有哪些转账？", "周一、三、五都有哪些转账？", "周一、周三和周五的转账"])
def test_days_written_without_the_word_are_searched(told, question):
    _, shown = told(question, "SELECT flow_no FROM ledger_rows")
    assert results(shown) == [shown.splitlines()[0]] and shown.startswith("**时间：每周一、周三、周五**") and "共 22 笔" not in shown


@pytest.mark.parametrize("question, call", [("上周二都有哪些转账？", {"when": "上周二"}), ("第一个周二有哪些转账？", {"when": "第一个周二"})])
def test_the_whole_book_is_no_answer_to_a_time_nothing_kept_to(books, client, desktop, question, call):  # noqa: F811
    ask = one_by_one(client, desktop, books, question)
    ask("case_db_summary", call), ask("case_db_summary", {}), ask("case_db_query", {"sql": "SELECT flow_no FROM ledger_rows"})
    shown = ask("case_db_answer", {"text": "[[R1]]"})
    shown = (ask("case_db_answer", {"text": "[[R1]]"}) if "again" in shown else shown)["content"][0]["text"]
    if call["when"] == "上周二":  # A day of the calendar, which the books do not reach.
        assert shown.startswith("**没有查到符合条件的流水**：时间：") and "上周二按电脑日期是" in shown
    else:
        assert f"“{call['when']}”这次没有用作查询条件" in shown.splitlines()[0]
        assert f"没有按“{call['when']}”筛选" in shown and "| 时间 |" not in shown, shown


def test_a_role_is_no_name(told):
    said, shown = told("SYN0006 对方的流水有多少？", {"party": "对方"})
    assert "不是名称" in said[0] and "没有出现" not in shown and "往来涉及：测试海港代理" in results(shown)[1]


def test_the_way_asked_for_stands_first_though_nothing_was_paid(told):
    _, shown = told("5月12日（周二）付了几笔？", {"when": "5月12日"}, {"when": "5月12日", "payer": "本方"})
    assert results(shown)[0].startswith("**没有查到符合条件的流水**：付款方：本方；时间：2026-05-12") or "没有查到" in shown.splitlines()[0], shown


@pytest.mark.parametrize("sql", [
    "SELECT a.flow_no FROM ledger_rows a LEFT JOIN (SELECT flow_no f FROM ledger_rows WHERE amount>1000) b ON f=a.flow_no",
    "SELECT flow_no FROM (SELECT flow_no, payee_name AS payer_name FROM ledger_rows) WHERE payer_name = '测试海港代理'",
    "SELECT a.flow_no FROM ledger_rows a JOIN ledger_rows b ON a.flow_no=b.flow_no AND b.amount > 1000",
    "WITH a AS (SELECT * FROM ledger_rows WHERE amount > 1000) SELECT flow_no FROM a"])
def test_only_a_plain_query_is_put_into_words(lenient, sql):
    _, _, shown = lenient("最近都有哪些转账？", sql)
    assert "程序没能确认这次查询的条件" in shown and "金额" not in shown.split("| ---")[0].split("| 时间")[0] and "付款方是" not in shown, shown


@pytest.mark.parametrize("words", ["全部时间", "所有时间", "从开始到最后", "一直以来", "整个期间", "历史上"])
def test_words_for_the_whole_time_are_no_limit(told, words):
    said, shown = told(f"{words}付了多少？", {"when": words, "payer": "本方"})
    assert "本方 付出共 14 笔" in shown and "没有按" not in shown and "读不出" not in said[0], shown


@pytest.mark.parametrize("question", ["上个月付了多少？", "最近两周付了多少？"])
def test_a_time_the_model_never_searched_by_is_named(told, question):
    _, shown = told(question, {})
    # The program searches those days by itself, and the whole case is no answer to them.
    first, _, _ = shown.partition(canvas_answer.OTHER)
    assert first.startswith("以下是程序按“付款方：本方；时间：") and "\n\n**没有查到符合条件的流水**：付款方：本方；时间：" in first and "按电脑日期是" in shown and "|" not in first, shown


def test_a_pair_leads_to_both_of_its_rows(told):
    _, shown = told("有没有同样金额一出一进的？", {"by": "同额往返"})
    assert "SYN0003，[目录原件.zip · A.csv 第 4 行](ftrow:3)" in shown and "SYN0009，[目录原件.zip · A.csv 第 10 行](ftrow:9)" in shown, shown


def test_a_payment_listed_twice_is_said_to_be_one(told):
    _, shown = told("5月12日（周二）付了几笔？", {"when": "5月12日", "payer": "本方"}, {"when": "5月12日"})
    assert (shown.count("| SYN0009 |") > 1) is ("流水 SYN0009 在上面不止一项结果里列出" in shown), shown
    _, shown = told("5月有几笔流水？", {"when": "5月"})
    assert "不止一项结果" not in shown


def test_nothing_on_a_day_nobody_asked_about_is_not_told(told):
    _, shown = told("5月12日收了几笔？", {"when": "5月2日"}, {"when": "5月12日", "payee": "本方"})
    assert "2026-05-02" not in shown and "SYN0009" in shown, shown


def test_completeness_is_said_once(lenient):
    _, _, shown = lenient("从6月15日到最后一天一共有几笔流水？", "SELECT flow_no FROM ledger_rows WHERE time >= '2026-06-15'")
    assert "\n\n**时间：2026-06-15 至 2026-06-30**" in shown.split("|")[0] and "共 4 笔" in shown and "不能当作" not in shown, shown
    _, _, shown = lenient("从6月15日到最后一天一共有几笔流水？", "SELECT flow_no FROM ledger_rows WHERE epoch(time) >= epoch(TIMESTAMP '2026-06-15')")
    assert "\n\n**时间：2026-06-15 至 2026-06-30**" in shown.split("|")[0] and "共 4 笔" in shown and "都在查询结果里" not in shown, shown
