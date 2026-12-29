"""What a question names outright is what its answer begins with, whatever the model searched beside it. Synthetic books."""
import pytest

from app.services import canvas_asked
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
    assert NOTE in shown.splitlines()[0] and "周二" in shown.splitlines()[0].split("（")[0] and "| 还款 |" in shown, shown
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
    assert "核对条件" not in said[0] and len(results(shown)) == 1 and "测试周二" not in results(shown)[0]


def test_a_real_day_of_the_week_is_left_to_the_model(told):
    _, shown = told("每周二都有哪些流水？", TUESDAYS)
    assert shown.startswith(LIST) and "往来涉及" not in shown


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
