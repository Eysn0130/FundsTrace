"""What the original does not state of the conditions a question names is in no count, sum or list of the answer: it
stands beside them with its number and its sum. All synthetic."""
import pytest

from app import analysis_snapshot
from app.services import canvas_dates, case_database
from test_canvas_hours import answer, books  # noqa: F401
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_confirmed import ask
from test_event_import import csv_rows
from test_folder_evidence import accepted

OWN = "6222000000000018", "合成甲"
B, C = ("6222000000000026", "合成乙"), ("6222000000000034", "合成丙")
QUESTION = "晚上十点以后到凌晨一点之间付过几笔？"


@pytest.fixture
def case(client, make_case):
    """Payments of 合成甲: (when, who, amount, currency, summary); two have the day alone."""
    rows = [("2026-06-01 22:30:00", B, "3000.00", "CNY", "货款"), ("2026-06-02 00:20:00", C, "5000.00", "CNY", "货款"),
            ("2026-06-03 23:10:00", B, "600.00", "CNY", "运费"), ("2026-06-04", B, "9700.50", "CNY", "货款"), ("2026-06-05", C, "450.75", "CNY", ""),
            ("2026-06-06 12:00:00", C, "80.00", "CNY", "货款"), ("2026-06-07 09:00:00", ("", ""), "70.00", "CNY", "货款")]
    made = make_case("Synthetic unstated")
    accepted(client, made, [("a.csv", csv_rows([{
        "交易流水号": f"UNS{n:04}", "交易时间": when, "本方账号": OWN[0], "本方户名": OWN[1], "付款账号": OWN[0], "付款人名称": OWN[1],
        "收款账号": who[0], "收款人名称": who[1], "交易金额": amount, "交易币种": currency, "摘要": summary}
        for n, (when, who, amount, currency, summary) in enumerate(rows, 1)]))], scope_bank=None)
    yield int(made)
    case_database.release(int(made))


def test_a_day_without_a_time_is_in_no_hour(case):
    night = {"clock_from": "22:00", "clock_to": "01:00"}
    beside = "另有 2 笔 CNY 10,151.25 原件没有写明时刻，不能确定是否符合，没有计入。"
    said = ask(case, payer="本方", **night)
    lead = said.split("\n\n")[1]
    assert "共 3 笔，合计 CNY 8,600.00" in lead and lead.endswith(beside) and said.count("没有写明时刻") == 1, said
    listed = ask(case, payer="本方", order="时间从早到晚", limit=20, **night)
    assert "9,700.50" not in listed and "450.75" not in listed and "600.00" in listed, listed
    # A day that cannot lie in the night is not in question, one whose small hours may belong to it is.
    assert beside not in ask(case, when="6月1日", **night) and "没有写明时刻" not in ask(case, when="6月1日", **night)
    assert "另有 1 笔 CNY 9,700.50 原件没有写明时刻" in ask(case, when="6月3日", **night)
    assert "没有写明时刻" not in ask(case, payer="本方") and "没有写明时刻" not in ask(case, when="6月4日")
    # Nothing at all in those hours: what may be is told all the same.
    none = ask(case, clock_from="03:00", clock_to="04:00")
    assert "没有查到" in none and beside in none
    # 12:00 to midnight does not begin at the midnight such a day is kept as, and says it of it too.
    assert beside in ask(case, clock_from="12:00", clock_to="23:59")


def test_what_else_the_original_does_not_state_stands_beside_the_sum(case):
    said = ask(case, summary="货款")
    assert "另有 1 笔 CNY 450.75 原件没有写明摘要，不能确定是否符合，没有计入。" in said, said
    said = ask(case, payee="合成乙")
    assert "另有 1 笔 CNY 70.00 原件没有写明收款方，不能确定是否符合，没有计入。" in said, said
    assert "没有写明" not in ask(case, payer="合成甲") and "没有写明" not in ask(case)


def test_a_number_nobody_names_stands_beside_a_sum_asked_for_by_name(client, make_case):
    """Named by another record of the case it is that person's or another's, and is counted or left out by that."""
    nobody = ("6222000000000091", "")
    rows = [(B, "100.00"), ((B[0], ""), "20.00"), (C, "3.00"), ((C[0], ""), "0.40"), (nobody, "7000.00"), (nobody, "500.00")]
    made = int(make_case("Synthetic nameless"))
    accepted(client, made, [("a.csv", csv_rows([{
        "交易流水号": f"NOB{n:04}", "交易时间": f"2026-06-0{n} 10:00:00", "本方账号": OWN[0], "本方户名": OWN[1], "付款账号": OWN[0], "付款人名称": OWN[1],
        "收款账号": who[0], "收款人名称": who[1], "交易金额": amount, "交易币种": "CNY", "摘要": "货款"} for n, (who, amount) in enumerate(rows, 1)]))], scope_bank=None)
    beside = "另有 2 笔 CNY 7,500.00 原件没有写明{}户名，不能确定是否符合，没有计入。"
    try:
        for given, word in (({"payee": "合成乙"}, "收款方"), ({"party": "合成乙"}, "对方"), ({"payer": "本方", "payee": "合成乙", "order": "时间从早到晚", "limit": 10}, "收款方")):
            said = ask(made, **given)
            assert "2 笔" in said and "120.00" in said and beside.format(word) in said and said.count("没有写明") == 1 and "| 7,000.00 |" not in said, (given, said)
        # Asked for by number, or not at all, no name is missing.
        for given in ({"payee": B[0]}, {"payer": "本方"}, {}, {"payer": "合成甲"}):
            assert "没有写明" not in ask(made, **given), given
    finally:
        case_database.release(made)


def test_the_answer_to_the_question_has_the_payments_whose_hour_is_stated(client, case, desktop):  # noqa: F811
    held = {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}
    for tool, target in (("case_db_summary", {"payer": "本方", "clock_from": "22:00", "clock_to": "01:00"}), ("case_db_query", {
            "sql": "select flow_no,\"time\",payee_name,amount from ledger_rows where hour(\"time\")>=22 or hour(\"time\")<1 order by \"time\""})):
        grant = register(desktop, binding(client, held))

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": name, "arguments": arguments, "question": QUESTION}})
        call(tool, target)
        shown = call("case_db_answer", {"text": "一共 5 笔。"})
        if shown.get("again"):
            shown = call("case_db_answer", {"text": "一共 5 笔。"})
        text = shown["content"][0]["text"]
        assert "8,600.00" in text and "18,751.25" not in text and "没有写明时刻" in text and "10,151.25" in text, (tool, text)
        assert "| 9,700.50 |" not in text, (tool, text)
        assert text.count("没有写明时刻") == 1, (tool, text)


def test_a_day_without_a_time_a_query_of_the_model_found_is_not_listed(client, case, desktop, monkeypatch):  # noqa: F811
    """Where the program has no result of its own it stands beside the list all the same."""
    from app.services import canvas_flows
    facts = canvas_flows.Facts(question=QUESTION)
    snap = case_database.snapshot(case)
    try:
        found = {row[0] for row in snap.connection.execute("select flow_no from ledger_rows where hour(\"time\")>=22 or hour(\"time\")<1").fetchall()}
        assert len(found) == 5
        canvas_flows.Flows(facts, print).seen(snap, found)
    finally:
        case_database.release(case)
    text = canvas_flows.listing(facts)
    assert "共 3 笔，时间 2026-06-01 至 2026-06-03。另有 2 笔 CNY 10,151.25 原件没有写明时刻，不能确定是否符合，没有列入。" in text and "9,700.50" not in text, text


def test_a_list_to_the_last_day_has_every_payment(answer):  # noqa: F811
    text = answer("6月15日到最后一天付过哪些钱？", {"when": "6月15日到最后一天", "payer": "本方", "order": "时间从晚到早", "limit": 1})
    assert "共 3 笔，合计 CNY 3,191.55" in text and all(f"| {one} |" in text for one in ("450.75", "600.00", "2,140.80")), text


def test_the_way_that_is_asked_about_stands_before_both_ways(answer):  # noqa: F811
    one_way, both = {"payee": "测试周二", "payer": "本方", "at_least": "30"}, {"party": "测试周二", "at_least": "30"}
    for searches in ((both, one_way), (one_way, both), (one_way,)):
        text = answer("周二三十元以上的付款有哪些？", *searches)
        first = next(line for line in text.splitlines() if line.startswith("**"))
        assert first.startswith("**付款方：本方；收款方：测试周二；金额不低于 30**"), (searches, text)


@pytest.mark.parametrize("words, days, rest", [
    ("周二三十元以上的付款", {2}, "的三十元以上的付款"), ("每周二三百元以上的付款", {2}, "的三百元以上的付款"), ("周二三的付款", {2, 3}, "的付款"), ("周二三十点以后", {2}, "的三十点以后")])
def test_a_number_goes_with_its_unit_and_not_with_the_day(words, days, rest):
    assert canvas_dates.weekly(words)[:2] == (rest, frozenset(days))
