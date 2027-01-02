"""Two of the case's own people pay each other: the agent's sums are the canvas's own, relation by relation.

The expected sums are added up here from the records one at a time (canvas_money_reference), never by the product."""
from collections import defaultdict
from decimal import Decimal
import re
from uuid import uuid4

import pytest

import canvas_money_reference as reference
from app import analysis_snapshot, canvas_totals, db, duckdb_engine
from app.services import canvas_answer, canvas_flows, canvas_sums, case_database, case_database_review as review
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_money_reference import effective, generate, track
from test_cross_source_support import register as one_by_one
from test_event_import import csv_rows
from test_mirror_pending_groups import decide
from test_folder_evidence import accepted

LIN, ZHOU = ("6200000000000101", "林合成"), ("6200000000000102", "周测试")
BING, DING, WU = ("6200000000000103", "丙测试商行"), ("6200000000000104", "丁测试"), ("6200000000000105", "戊测试")
# own book, time, payer, payee, amount, currency
ROWS = [
    (LIN, "2026-03-02 09:10:00", LIN, ZHOU, "120000.00", "CNY"),
    (LIN, "2026-03-05 10:00:00", LIN, ZHOU, "8000.00", "CNY"),
    (LIN, "2026-03-06 11:00:00", LIN, DING, "36000.00", "CNY"),
    (LIN, "2026-03-07 12:00:00", LIN, WU, "12000.00", "CNY"),
    (LIN, "2026-03-08 13:00:00", WU, LIN, "500.00", "CNY"),
    (ZHOU, "2026-03-05 10:00:09", LIN, ZHOU, "8000.00", "CNY"),
    (ZHOU, "2026-03-09 14:00:00", ZHOU, BING, "70000.00", "CNY"),
    (ZHOU, "2026-03-10 15:00:00", ZHOU, LIN, "3000.00", "CNY"),
]


def load(client, make_case, rows=ROWS):
    cid, files = make_case(f"Synthetic sums {uuid4().hex[:8]}"), defaultdict(list)
    for number, (own, when, payer, payee, amount, currency) in enumerate(rows, 1):
        files[own[0] + ".csv"].append({
            "交易流水号": f"SUM{number:04}", "交易时间": when, "本方账号": own[0], "本方户名": own[1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": currency, "摘要": "往来款"})
    accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    return cid


def asker(cid, question="", canvas=0):
    facts = canvas_flows.Facts(question=question)
    scope = {"case_id": cid, "canvas_id": canvas, "session_id": "synthetic", "generation": 1,
             "analysis_revision": analysis_snapshot.revision(cid)}
    tool = next(t for t in review.for_canvas(scope, lambda: True, facts) if t.name == "case_db_summary")

    def ask(**given):
        return tool.run(given)[0].split("\n\n以上结果由程序")[0]

    ask.facts = facts
    return ask


@pytest.fixture
def two(client, make_case):
    cid = load(client, make_case)
    yield cid
    case_database.release(cid)


def lines(text):
    """[(payer, payee, currency, count, sum)] of the sums a result shows."""
    return [(payer, payee, currency, int(count), Decimal(amount.replace(",", ""))) for payer, payee, currency, count, amount in re.findall(
        r"^\|(?: [^|]* \|)?? ([^|]*) \| ([^|]*) \| ([A-Z]{3}|未写) \| (\d+) \| ([\d,.]+) \|$", text, re.M)]


def first(text):
    return text.split("\n\n")[1]


def test_the_sum_is_the_canvass_own_and_says_what_is_undecided(client, two):
    """120,000 and one payment of 8,000 both ledgers hold, not yet judged one: three, as the canvas counts them."""
    track(db, two, effective(db, two))
    graph = client.get("/api/graph", params={"case_id": two}).json()
    names = {node["account"]: node["name"] for node in graph["nodes"]}
    drawn = [edge for edge in graph["edges"] if (names[edge["source"]], names[edge["target"]]) == ("林合成", "周测试")]
    assert (sum(edge["cnt"] for edge in drawn), sum(Decimal(edge["amount_totals"][0]["amount"]) for edge in drawn)) == (3, 136000)
    assert len(graph["mirror_pending"]) == 1
    text = asker(two)(payer="林合成", payee="周测试")
    assert first(text) == ("林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。其中 1 组待核，暂按原样分别计。已确认 2 笔 CNY 128,000.00，待认定 1 笔 CNY 8,000.00。")
    assert lines(text) == [("林合成", "周测试", "CNY", 3, 136000)]
    # Asked both ways, each way has its own certain and open part.
    assert first(asker(two)(party="林合成")).startswith(
        "林合成 共 7 笔：付出 5 笔 CNY 184,000.00，收进 2 笔 CNY 3,500.00。付出中 CNY 已确认 4 笔 176,000.00，待认定 1 笔 8,000.00。")
    assert "本方账户之间互转合计 CNY 139,000.00（4 笔，已确认 3 笔 131,000.00，待认定 1 笔 8,000.00）" in asker(two)()
    assert "反过来看，周测试 付给 林合成 CNY 3,000.00（1 笔）" in text


def test_once_judged_the_sum_follows(client, two):
    track(db, two, effective(db, two))
    [group] = client.get("/api/graph", params={"case_id": two}).json()["mirror_pending"]
    for verdict, said in (("same", "共 2 笔，合计 CNY 128,000.00。"), ("separate", "共 3 笔，合计 CNY 136,000.00。")):
        assert decide(client, two, group, verdict).status_code == 200
        assert first(asker(two)(payer="林合成", payee="周测试")) == "林合成 付给 周测试 " + said


def test_a_payment_between_own_accounts_is_counted_once(two):
    text = asker(two)()
    assert first(text).startswith("共 8 笔（付出 3 笔，收入 1 笔，本方账户之间互转 4 笔，互转每笔只计一次）。")
    assert "待认定 1 笔 CNY 8,000.00，其余已确认。" in first(text)
    assert sum(count for *_, count, _ in lines(text)) == 8
    assert first(asker(two)(payer="林合成")).startswith(
        "林合成 付出共 5 笔，合计 CNY 184,000.00，其中 3 笔 CNY 136,000.00 是本方账户之间互转。")
    assert first(asker(two)(party="周测试")).startswith("周测试 共 5 笔：付出 2 笔 CNY 73,000.00，收进 3 笔 CNY 136,000.00。")
    assert "收本方钱最多的：周测试（也是本方），CNY 136,000.00" in asker(two)(payer="林合成", by="对方")


@pytest.mark.parametrize("question, given, said", [
    ("林合成付给周测试一共多少钱，几笔？", {"payer": "林合成"}, "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("林合成付给周测试一共多少钱，几笔？", {}, "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("林合成付给周测试一共多少钱，几笔？", {"payer": "林合成", "by": "对方"}, "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("林合成付给周测试一共多少钱，几笔？", {"payer": "周测试", "payee": "林合成"}, "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("林合成付给周测试一共多少钱，几笔？", {"money": list(canvas_flows.MONEY)[1], "party": "周测试"}, "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("周测试给林合成转过多少？", {"party": "周测试"}, "周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。"),
    ("周测试收了林合成多少钱？", {"payee": "周测试"}, "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("周测试付给丙测试商行多少钱？", {"payer": "周测试"}, "周测试 付给 丙测试商行 共 1 笔，合计 CNY 70,000.00。"),
    ("戊测试付给林合成多少？", {"payee": "本方"}, "戊测试 付给 林合成 共 1 笔，合计 CNY 500.00。")])
def test_asked_of_two_the_first_sentence_is_theirs(two, question, given, said):
    ask = asker(two, question)
    assert first(ask(**given)).startswith(said)
    # Read on for something else, and cited alone: the pair still comes first.
    for more in ({"payee": "丁测试"}, {"by": "对方"}, {"by": "月份"}, {"party": "丁测试"}):
        ask(**more)
    ask.facts.blocks.insert(0, ask.facts.blocks.pop())
    shown = canvas_answer.answer(ask.facts, "[[R1]]")
    assert first(shown).startswith(said)


def test_of_three_people_the_model_says_which(two):
    ask = asker(two, "三月六日以前林合成付给周测试多少，付给丁测试多少？")
    assert first(ask(payer="林合成", payee="周测试", when="3月1日到3月4日")).startswith("林合成 付给 周测试 共 1 笔，合计 CNY 120,000.00。")
    assert first(ask(payer="林合成", payee="丁测试")).startswith("林合成 付给 丁测试 共 1 笔，合计 CNY 36,000.00。")
    assert first(ask(payer="林合成")).startswith("林合成 付出共 5 笔") and not ask.facts.first


@pytest.mark.parametrize("question, given, said", [
    # Lent the other way: what the model filled in stands.
    ("林合成向周测试一共借了多少钱？", {"payer": "周测试", "payee": "林合成"}, "周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。"),
    ("林合成借了周测试多少钱？", {"payer": "周测试", "payee": "林合成"}, "周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。"),
    # 36,000 to 丁测试 and 12,000 to 戊测试. Where nobody else is named, an own person may be left out as an account or as
    # the other side of each payment: that is named, not guessed.
    ("林合成付给周测试以外的人多少？", {"payer": "林合成", "by": "对方"}, "林合成 付出共 2 笔，合计 CNY 48,000.00。"),
    ("除了周测试，本方一共付出多少？", {"payer": "本方"}, "本方 付出共 7 笔"), ("不算周测试，一共付出多少？", {"payer": "本方"}, "本方 付出共 7 笔"),
    ("周测试以外的本方账户付出多少？", {"payer": "本方"}, "本方 付出共 7 笔"), ("本案一共付出多少，周测试占多少？", {"payer": "本方"}, "本方 付出共 7 笔"),
    ("周测试的妻子一共付出多少？", {"payer": "本方"}, "本方 付出共 7 笔"), ("周测试妻子一共付出多少？", {"payer": "本方"}, "本方 付出共 7 笔"),
    ("周测试公司一共付出多少？", {"payer": "本方"}, "本方 付出共 7 笔"),
    # Asked of the money's next step, or of a firm the books do not have: the model's own reading stands.
    ("林合成转给周测试的钱后来转给了谁？", {"payer": "周测试", "by": "对方"}, "周测试 付出共 2 笔"),
    ("林合成付给周测试后，他又付给了谁多少？", {"payer": "周测试", "by": "对方"}, "周测试 付出共 2 笔"),
    ("林合成付给周测试的钱最后去了哪里？", {"payer": "周测试", "by": "对方"}, "周测试 付出共 2 笔"),
    ("林合成付给周测试的货款用在哪了？", {"payer": "周测试"}, "周测试 付出共 2 笔"),
    ("林合成转给周测试多少，还剩多少没还？", {"payer": "周测试", "payee": "林合成"}, "周测试 付给 林合成 共 1 笔"),
    ("周测试的账户一共付出多少？", {"payer": "本方"}, "周测试 付出共 2 笔")])
def test_what_is_not_said_outright_changes_nothing_the_model_filled_in(two, question, given, said):
    ask = asker(two, question)
    try:
        text = ask(**given)
    except Exception as error:  # Asked back once, whatever for.
        assert "核对条件" in str(error)
        text = ask(**given)
    text = ask(**given) if "核对条件" in text else text
    assert first(text).startswith(said) and not ask.facts.first


def test_none_the_other_way_is_not_put_before_what_was_asked(client, make_case):
    cid = load(client, make_case, [(LIN, "2026-03-02 09:00:00", LIN, ZHOU, "100.00", "CNY"), (ZHOU, "2026-03-03 09:00:00", ZHOU, BING, "5.00", "CNY")])
    try:
        ask = asker(cid, "林合成付给周测试一共多少钱，几笔？")
        text = ask(payer="林合成", payee="周测试")
        assert first(text) == "林合成 付给 周测试 共 1 笔，合计 CNY 100.00。" and "不是所问的" not in text
        text = ask(payer="林合成", payee="周测试", at_least="50")
        assert "核对条件" not in text and "不是所问的" not in text
    finally:
        case_database.release(cid)


def test_no_word_of_the_question_turns_two_own_people_round(two):
    """Not read by the program, for the word between them. Nor is the model's own reading objected to."""
    for given, said in ({"payer": "林合成", "payee": "周测试"}, "林合成 付给 周测试 共 3 笔"), ({"payer": "林合成"}, "林合成 付出共 5 笔"):
        assert first(asker(two, "林合成可能付给周测试多少？")(**given)).startswith(said)


@pytest.mark.parametrize("question, more", [
    ("林合成三月五日付给周测试多少钱？", {"when": "3月5日"}), ("林合成付给周测试一万以下的有多少？", {"under": "10000"})])
@pytest.mark.parametrize("filled", [{"payer": "周测试"}, {"payer": "周测试", "payee": "林合成"}, {"party": "周测试"}])
def test_narrowed_the_two_filled_in_wrongly_are_put_right(two, question, more, filled):
    text = _said(ask := asker(two, question), **filled, **more)
    assert first(ask(**filled, **more) if "核对条件" in text else text).startswith("林合成 付给 周测试 共 2 笔，合计 CNY 16,000.00。")


@pytest.mark.parametrize("question, more, said", [
    *((question, {}, "共 3 笔，合计 CNY 136,000.00。") for question in (
        "周测试从林合成那里收了多少钱？", "林合成向周测试转入多少？", "林合成给周测试汇入多少？", "林合成付给周测试的转账一共多少？", "周测试收到林合成多少钱？",
        "林合成给周测试打了多少？", "林合成借给周测试多少？", "从林合成转到周测试的有几笔？")),
    ("林合成付给周测试2026年3月5日多少？", {"when": "2026年3月5日"}, "共 2 笔，合计 CNY 16,000.00。"),
    ("林合成付给周测试3月的货款多少？", {"when": "3月"}, "共 3 笔，合计 CNY 136,000.00。")])
@pytest.mark.parametrize("filled", [{"payer": "周测试"}, {"payer": "周测试", "payee": "林合成"}])
def test_in_every_usual_way_of_asking_the_two_are_put_right(two, question, more, said, filled):
    text = _said(ask := asker(two, question), **filled, **more)
    assert first(ask(**filled, **more) if "核对条件" in text else text).startswith("林合成 付给 周测试 " + said)


@pytest.mark.parametrize("question", ["林合成转给周测试多少，转回来多少？", "林合成转给周测试多少，回款多少？", "林合成转给周测试多少，又收了多少？",
                                      "林合成转给周测试多少，3月10日转回来多少？", "林合成付给周测试的钱占总支出多少？"])
def test_a_question_of_two_things_leaves_the_second_to_the_model(two, question):
    turned = {"payer": "周测试", "payee": "林合成"}
    if "占" not in question:
        assert first(asker(two, question)(**turned)).startswith("周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。")
    if "3月10日" in question:
        assert "3,000.00" in first(asker(two, question)(party="周测试", when="3月10日"))
    ask = asker(two, question)
    assert first(ask(payer="林合成", payee="周测试")).startswith("林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。")
    assert first(ask(**turned)).startswith("周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。")
    assert first(ask(**turned, when="3月10日")).startswith("周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。")
    assert first(ask(payer="林合成")).startswith("林合成 付出共 5 笔，合计 CNY 184,000.00")


@pytest.mark.parametrize("question", [
    "周测试在3月一共付出多少？", "周测试都把钱转给了谁？", "周测试把钱转给谁了？", "周测试曾经付出多少？", "周测试总支出多少？", "周测试实际付出多少？",
    "周测试累计付出多少？", "周测试哪天付出最多？", "周测试全年付出多少？", "周测试主要付给谁？", "周测试的银行账户付出多少？", "周测试一共付给几家公司？",
    "周测试哪家公司给的钱最多？", "周测试通过公司账户付出多少？", "周测试收公司工资多少？", "周测试借公司多少钱？", "周测试买厂房花了多少？"])
def test_the_one_own_person_is_read_in_every_usual_way_of_asking(two, question):
    from app.services import canvas_pairs
    assert canvas_pairs.read(case_database.snapshot(two).connection, question) == ((), "周测试")


@pytest.mark.parametrize("question", ["周测试进出口公司一共付出多少？", "周测试花店付出多少？", "周测试有限公司付出多少？", "周测试妻子付出多少？"])
def test_a_longer_name_is_another_party(two, question):
    from app.services import canvas_pairs
    assert canvas_pairs.read(case_database.snapshot(two).connection, question) == ((), "")


@pytest.mark.parametrize("question, more", [
    ("林合成三月五日付给周测试多少钱？", {"when": "3月5日"}), ("林合成付给周测试一万以下的有多少？", {"under": "10000"})])
def test_what_the_question_is_narrowed_to_comes_first(two, question, more):
    ask = asker(two, question)
    whole = ask(payer="林合成")
    assert first(whole).startswith("林合成 付给 周测试 共 3 笔") and not ask.facts.first
    ask(payer="林合成", **more)
    ask(payer="林合成", by="月份")
    shown = re.sub("^(?:以下是程序按“|注意：问话里的“一万以下”是按标题写的金额查的，).*\n\n", "", canvas_answer.answer(ask.facts, "[[R1]] [[R3]]"))
    assert first(shown).startswith("林合成 付给 周测试 共 2 笔，合计 CNY 16,000.00。") and "不是所问的" not in shown


def test_a_short_number_without_a_name_is_not_the_one_another_book_names(client, make_case):
    who = ("8888", "赵甲"), ("8888", ""), ("6200000000000777", "钱乙"), ("6200000000000777", ""), ("6200000000000777", "钱*")
    cid = load(client, make_case, [
        (LIN, "2026-03-02 09:00:00", LIN, who[1], "100.00", "CNY"), (ZHOU, "2026-03-03 09:00:00", ZHOU, who[0], "200.00", "CNY"),
        (LIN, "2026-03-04 09:00:00", LIN, who[3], "10.00", "CNY"), (ZHOU, "2026-03-05 09:00:00", ZHOU, who[2], "20.00", "CNY")])
    try:
        assert first(asker(cid)(payee="赵甲")).startswith("赵甲 收进共 1 笔，合计 CNY 200.00。")
        text = asker(cid)(payee="钱乙")
        assert first(text).startswith("钱乙 收进共 2 笔，合计 CNY 30.00。") and "其中 1 条流水没有写对方户名，按账号相同归入。" in text
    finally:
        case_database.release(cid)
    cid = load(client, make_case, [
        (LIN, "2026-03-04 09:00:00", LIN, who[4], "10.00", "CNY"), (ZHOU, "2026-03-05 09:00:00", ZHOU, who[2], "20.00", "CNY"),
        (LIN, "2026-03-06 09:00:00", LIN, ("", "孙丙"), "1.00", "CNY"), (ZHOU, "2026-03-07 09:00:00", ZHOU, ("", "孙丙"), "2.00", "CNY")])
    try:
        text = asker(cid)(payee="钱乙")
        assert first(text).startswith("钱乙 收进共 2 笔，合计 CNY 30.00。") and "钱乙的流水中，户名写作“钱*”的有 1 条，账号相同，已一并计入。" in text
        text = asker(cid)(payee="孙丙")
        assert first(text).startswith("孙丙 收进共 2 笔，合计 CNY 3.00。") and "孙丙没有账号，按户名合在一起，不一定是同一人。" in text
    finally:
        case_database.release(cid)


def test_what_an_account_written_with_another_name_holds_is_counted_and_told_of_either_side(client, make_case):
    """Asked by `party`, and in books without a card column, which leave the condition itself unknown."""
    who, starred = ("6200000000000777", "钱乙"), ("6200000000000777", "钱*")
    cid = load(client, make_case, [
        (LIN, "2026-03-04 09:00:00", LIN, starred, "10.00", "CNY"), (LIN, "2026-03-05 09:00:00", starred, LIN, "11.00", "CNY"),
        (ZHOU, "2026-03-06 09:00:00", ZHOU, who, "20.00", "CNY")])
    try:
        for given in {"party": "钱乙"}, {"party": "钱乙", "by": "对方"}:
            text = asker(cid)(**given)
            assert "共 3 笔" in text and "钱乙的流水中，户名写作“钱*”的有 2 条，账号相同，已一并计入。" in text
        paid, got = asker(cid)(payer="钱乙"), asker(cid)(payee="钱乙")
        assert first(paid).startswith("钱乙 付出共 1 笔，合计 CNY 11.00。") and first(got).startswith("钱乙 收进共 2 笔，合计 CNY 30.00。")
        # Asked by the starred name or by the number it is the same account; by the number no name needs explaining.
        assert first(asker(cid)(payee="钱*")).startswith("钱乙 收进共 2 笔，合计 CNY 30.00。")
        text = asker(cid)(payee=who[0])
        assert first(text).startswith("钱乙 收进共 2 笔，合计 CNY 30.00。") and "写作" not in text
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("number", ["8888", "6222****0777"])
def test_only_a_whole_number_is_one_account_whoever_its_records_name(client, make_case, number):
    cid = load(client, make_case, [
        (LIN, "2026-03-04 09:00:00", LIN, (number, "孙丙"), "10.00", "CNY"), (LIN, "2026-03-05 09:00:00", LIN, (number, "钱乙"), "20.00", "CNY"),
        (LIN, "2026-03-06 09:00:00", LIN, (number, "钱*"), "1.00", "CNY"), (LIN, "2026-03-07 09:00:00", LIN, (number, ""), "5.00", "CNY")])
    try:
        text = asker(cid)(payee="钱乙")
        assert first(text).startswith("钱乙 收进共 1 笔，合计 CNY 20.00。") and "用的账号" not in text and "一并计入" not in text
        # What else stands on such a number is told of, and given to no one.
        assert re.search(r"与钱乙同号（.*）的另有 3 笔户名写作“孙丙”“钱\*”或空着，这个号码认不准是同一账户，收进合计 CNY 16.00，没有计入。", text), text
    finally:
        case_database.release(cid)


@pytest.fixture
def shared(client, make_case):
    """One whole number, as of a payment platform, with people on it who have nothing to do with one another."""
    number = "6200000000000777"
    cid = load(client, make_case, [
        (LIN, "2026-03-01 09:00:00", LIN, (number, "钱乙"), "20.00", "CNY"), (LIN, "2026-03-02 09:00:00", LIN, (number, "钱 乙"), "5.00", "CNY"),
        (LIN, "2026-03-03 09:00:00", LIN, (number, "孙丙"), "300.00", "CNY"), (LIN, "2026-03-04 09:00:00", LIN, (number, "孙丙"), "400.00", "USD"),
        (LIN, "2026-03-05 09:00:00", LIN, (number, "钱丁"), "1000.00", "CNY"), (ZHOU, "2026-03-06 09:00:00", (number, "孙丙"), ZHOU, "7.00", "CNY"),
        (LIN, "2026-03-07 09:00:00", LIN, (number, ""), "50.00", "CNY"), (LIN, "2026-03-08 09:00:00", LIN, (number, "钱*"), "60.00", "CNY")])
    yield cid, number
    case_database.release(cid)


def test_people_who_share_an_account_are_not_counted_for_one_another(shared):
    cid, number = shared
    text = asker(cid)(payee="钱乙")
    assert first(text).startswith("钱乙 收进共 2 笔，合计 CNY 25.00。")
    assert "钱乙的流水中，户名写作“钱 乙”的有 1 条，账号相同，已一并计入。" in text
    assert "钱乙用的账号另有 3 笔户名写作别的名字（“孙丙”“钱丁”），收进合计 CNY 1,300.00、USD 400.00，没有计入。" in text
    # Left blank or starred over it may be either: it is given to neither, and said.
    assert "钱乙用的账号另有 2 笔户名空着、打码，或对得上不止一个人，分不清是谁的，收进合计 CNY 110.00，没有计入。" in text
    # What the other name was paid under is told where the asked one has nothing at all.
    text = asker(cid)(payer="钱乙")
    assert "没有查到符合条件的流水" in text and "钱乙用的账号另有 1 笔户名写作别的名字（“孙丙”），付出合计 CNY 7.00，没有计入。" in text
    text = asker(cid)(party="孙丙")
    assert "共 3 笔" in text and "孙丙用的账号另有 4 笔户名写作别的名字（“钱 乙”“钱*”“钱丁”等 4 种），收进合计 CNY 1,085.00，没有计入。" in text
    # 钱* may be 钱乙 or 钱丁: neither is guessed at.
    text = asker(cid)(payee="钱*")
    assert "收进共 1 笔，合计 CNY 60.00。" in first(text) and "孙丙" in text and "分不清是谁的，收进合计 CNY 1,075.00，没有计入。" in text
    # The account itself is asked for by its number: all of it, under no one of the names.
    text = asker(cid)(payee=number)
    assert first(text).startswith("孙丙等多个户名 收进共 7 笔，合计 CNY 1,435.00（6 笔）、USD 400.00（1 笔）。") and "没有计入" not in text
    assert "孙丙等多个户名" in asker(cid)(by="对方")
    # The record without a name is listed as no one's either.
    for given in {"payee": number, "at_least": "50.00", "at_most": "50.00"}, {"at_least": "50.00", "at_most": "50.00"}:
        listed = [line for line in asker(cid)(**given).splitlines() if line.startswith("| 2026-03-07")]
        assert len(listed) == 1 and "| 孙丙等多个户名 |" in listed[0]


def test_what_another_ledger_calls_an_own_account(client, make_case):
    """Its holder is known: 钱* and a blank are the holder's whoever else is written there, and 孙丙 is told apart.
    Of one payment in two ledgers, the name in either is enough."""
    number = "6200000000000107"
    cid = load(client, make_case, [
        (LIN, "2026-03-01 09:00:00", LIN, (number, "孙丙"), "8000.00", "CNY"), ((number, "钱*"), "2026-03-01 09:00:00", LIN, (number, "钱*"), "8000.00", "CNY"),
        (ZHOU, "2026-03-05 09:00:00", ZHOU, (number, "钱乙"), "5.00", "CNY"), (ZHOU, "2026-03-07 09:00:00", ZHOU, (number, ""), "6.00", "CNY"),
        (ZHOU, "2026-03-09 09:00:00", ZHOU, (number, "孙丙"), "70.00", "CNY")])
    try:
        text = asker(cid)(payee="钱乙")
        assert first(text).startswith("钱乙 收进共 3 笔，合计 CNY 8,011.00。"), text
        assert "钱乙用的账号另有 2 笔户名写作别的名字（“孙丙”），收进合计 CNY 8,070.00，没有计入。" in text
        track(db, cid, effective(db, cid))
        [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
        assert decide(client, cid, group, "same").status_code == 200
        text = asker(cid)(payee="钱乙")
        assert first(text).startswith("钱乙 收进共 3 笔，合计 CNY 8,011.00。")
        assert "钱乙用的账号另有 1 笔户名写作别的名字（“孙丙”），收进合计 CNY 70.00，没有计入。" in text
    finally:
        case_database.release(cid)


def test_a_payment_is_told_of_once(client, make_case):
    """Left blank in one ledger and written 钱乙 in the other it is 钱乙's; and with one way only in the answer, the other
    way does not tell again what is not counted."""
    number = "6200000000000107"
    cid = load(client, make_case, [
        (LIN, "2026-03-01 09:00:00", LIN, (number, ""), "8000.00", "CNY"), ((number, "钱乙"), "2026-03-01 09:00:00", LIN, (number, "钱乙"), "8000.00", "CNY"),
        (ZHOU, "2026-03-05 09:00:00", ZHOU, (number, "孙丙"), "5.00", "CNY"), (ZHOU, "2026-03-07 09:00:00", (number, "周*"), ZHOU, "6.00", "CNY")])
    try:
        track(db, cid, effective(db, cid))
        [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
        assert decide(client, cid, group, "same").status_code == 200
        text = asker(cid)(payee="孙丙")
        assert first(text).startswith("孙丙 收进共 1 笔，合计 CNY 5.00。") and text.count("8,000.00") == 1
        assert "孙丙用的账号另有 1 笔户名写作别的名字（“钱乙”），收进合计 CNY 8,000.00，没有计入。" in text
        text = asker(cid)(party="孙丙")
        assert text.count("8,000.00") == 1 and text.count("CNY 6.00") == 1
        # On the account of another the asked name is shown as the record has it.
        assert any("| 孙丙 |" in line for line in asker(cid)(payee="孙丙").splitlines() if line.startswith("| 2026-03-05"))
    finally:
        case_database.release(cid)


def test_the_other_way_without_the_summary_tells_what_it_leaves_out(client, make_case, monkeypatch):
    number = "6200000000000777"
    monkeypatch.setitem(globals(), "csv_rows", lambda lines, _csv=csv_rows: _csv(
        [{**line, "摘要": "借款" if line["收款人名称"] == "钱乙" else "还款"} for line in lines]))
    cid = load(client, make_case, [
        (LIN, "2026-03-01 09:00:00", LIN, (number, "钱乙"), "100.00", "CNY"), (LIN, "2026-03-02 09:00:00", (number, "钱*"), LIN, "20.00", "CNY"),
        (LIN, "2026-03-03 09:00:00", (number, "孙丙"), LIN, "30.00", "CNY"), (LIN, "2026-03-04 09:00:00", LIN, (number, ""), "7.00", "CNY")])
    try:
        for given in {"party": "钱乙"}, {"payee": "钱乙"}:
            ask = asker(cid)
            text = ask(**given, summary="借款")
            assert "不限摘要" in text and "户名写作“钱*”的有 1 条" in text, text
            assert text.count("钱乙用的账号另有 1 笔户名写作别的名字（“孙丙”），付出合计 CNY 30.00，没有计入。") == 1
            # The one no record names is no party of the case.
            assert set(ask.facts.parties) == {"钱乙", "钱*", "孙丙"}
    finally:
        case_database.release(cid)


def test_an_account_under_another_is_one_whole_number_too(client, make_case):
    from test_folder_evidence import table, transaction

    cid, child = make_case(f"Synthetic child {uuid4().hex[:8]}"), "622200000000001801"
    accepted(client, cid, [
        ("tx.csv", table("transaction", [transaction(**{"交易卡号": "", "交易账号": "6222000000000034", "交易对手账卡号": child, "对手户名": name,
                                                        "对手开户银行": "Synthetic bank", "交易流水号": f"SYN-T{turn}"})
                                         for turn, name in enumerate(["钱乙", "钱*", ""])])),
        ("sub.csv", table("subaccount", [{"银行名称": "Synthetic bank", "开户账号": "6222000000000018", "子账户账号": child}]))])
    try:
        by_number, by_name = asker(cid)(party=child), asker(cid)(party="钱乙")
        assert re.search("共 3 笔", first(by_number)) and first(by_number) == first(by_name), (by_number, by_name)
        assert "户名写作“钱*”的有 1 条" in by_name and "其中 1 条流水没有写对方户名" in by_name
    finally:
        case_database.release(cid)


def test_one_number_the_case_holds_for_two_accounts():
    """The second account is not the asked person's, and what it has is told of."""
    connection = duckdb_engine.connect()
    for sql in canvas_sums.TABLES.values():
        connection.execute(sql)
    number = "6200000000000777"
    parties, names, _ = canvas_sums._parties([
        ("fte_a", number, "钱乙", False, 2, "钱乙"), ("fte_b", number, "钱*", False, 1, "钱*"), ("fte_b", number, "孙丙", False, 1, "孙丙"),
        ("fte_c", "8888", "钱*", False, 1, "钱*"), ("fte_d", number, "钱乙", False, 1, "钱乙"), ("fte_d", "6200000000000888", "赵甲", False, 1, "赵甲")], {})
    connection.executemany("insert into parties values (?,?,?,?,?,?)", parties)
    connection.executemany("insert into party_names values (?,?,?,?,?,?,?,?,?)", names)
    canvas_sums.ask(connection, "钱乙")
    assert connection.execute("select key,name,state from asked_names where key<>'' order by all").fetchall() == [
        ("fte_a", "钱乙", "named"), ("fte_b", "孙丙", "other"), ("fte_b", "钱*", "unsure"),
        # Written with two whole numbers, it goes by neither.
        ("fte_d", "赵甲", "short"), ("fte_d", "钱乙", "named")]


@pytest.mark.parametrize("one, other, same", [
    ("钱乙", "钱*", True), ("钱乙", "*乙", True), ("钱*", "*乙", True), ("钱乙", "钱　乙", True), ("ＡＢ公司", "ab公司", True), ("钱乙", "", True),
    ("合成商贸", "合成商贸有限公司", True), ("平台-钱乙", "钱乙", True), ("合成**公司", "合成商贸公司", True),
    ("钱乙", "孙*", False), ("钱乙", "孙丙", False), ("张三", "张三丰", False), ("钱乙", "钱乙商行", True), ("张*", "张家港合成公司", False), ("合成商贸有限公司", "合成科技有限公司", False)])
def test_which_names_may_be_one_person(one, other, same):
    assert canvas_sums._same(one, other) is canvas_sums._same(other, one) is same


def test_a_short_own_number_another_ledger_gives_to_someone_else(client, make_case):
    """Two tables imported one by one key it by the number itself."""
    own = "8888", "钱乙"
    cid = make_case(f"Synthetic short {uuid4().hex[:8]}")
    for number, rows in enumerate(([(own, "01", own, LIN, "300.00"), (own, "02", own, LIN, "4.00")],
                                   [(ZHOU, "03", ("8888", "孙丙"), ZHOU, "7.00"), (ZHOU, "04", ("8888", ""), ZHOU, "5.00")])):
        one_by_one(client, cid, (f"book{number}.csv", csv_rows([{
            "交易流水号": f"SHORT{day}", "交易时间": f"2026-03-{day} 09:00:00", "本方账号": mine[0], "本方户名": mine[1], "付款账号": payer[0], "付款人名称": payer[1],
            "收款账号": payee[0], "收款人名称": payee[1], "交易金额": amount, "交易币种": "CNY", "摘要": "往来款"} for mine, day, payer, payee, amount in rows])))
    try:
        text = asker(cid)(payer="孙丙")
        assert re.match("孙丙 (付出|付给 周测试 )共 1 笔，合计 CNY 7.00", first(text)), text
        assert "付出合计 CNY 309.00，没有计入。" in text
        text = asker(cid)(payer="钱乙")
        assert first(text).startswith("钱乙 付出共 3 笔，合计 CNY 309.00") and "与钱乙同号（8888）的另有 1 笔户名写作“孙丙”，" in text, text
        assert "其中 1 条流水没有写对方户名，按账号相同归入。" in text
        assert "合计 CNY 316.00" in first(asker(cid)(payer="8888"))
    finally:
        case_database.release(cid)


def test_another_firm_on_a_public_number_leaves_the_sum_sure(client, make_case):
    cid = load(client, make_case, [
        (LIN, "2026-03-04 09:00:00", LIN, ("95588", "合成甲公司"), "100.00", "CNY"), (LIN, "2026-03-05 09:00:00", LIN, ("95588", "合成乙公司"), "20.00", "CNY")])
    try:
        ask = asker(cid)
        assert "与合成甲公司同号（95588）的另有 1 笔" in ask(payer="林合成", payee="合成甲公司")
        [[paid]] = ask.facts.paid.values()
        assert paid.amount == Decimal("100.00")
    finally:
        case_database.release(cid)


def test_a_whole_name_known_of_a_shared_number_alone_is_no_part_of_a_longer_one(client, make_case):
    cid = load(client, make_case, [
        (LIN, "2026-03-04 09:00:00", LIN, ("8888", "合成甲"), "100.00", "CNY"), (LIN, "2026-03-05 09:00:00", LIN, ("8888", "合成丁"), "20.00", "CNY"),
        (LIN, "2026-03-06 09:00:00", LIN, ("6200000000000777", "合成甲乙商行"), "7.00", "CNY")])
    try:
        assert first(asker(cid)(payee="合成甲")).startswith("合成甲 收进共 1 笔，合计 CNY 100.00。")
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("number", ["12345678", "NRA12345678901"])
def test_what_the_case_takes_for_a_whole_number_is_one_here_too(client, make_case, number):
    cid = load(client, make_case, [
        (LIN, "2026-03-04 09:00:00", LIN, (number, "钱乙"), "1.00", "CNY"), (LIN, "2026-03-05 09:00:00", LIN, (number, "钱*"), "2.00", "CNY"),
        (LIN, "2026-03-06 09:00:00", LIN, (number, ""), "4.00", "CNY")])
    try:
        text = asker(cid)(payee="钱乙")
        assert first(text).startswith("林合成 付给 钱乙 共 3 笔，合计 CNY 7.00。") or first(text).startswith("钱乙 收进共 3 笔，合计 CNY 7.00。"), text
    finally:
        case_database.release(cid)


def test_a_name_registered_anew_is_the_one_answered_with(client, make_case):
    """The case's revision stands: what an account is registered as is no part of it."""
    number = "6200000000000107"
    cid = load(client, make_case, [((number, "钱*"), "2026-03-01 09:00:00", LIN, (number, "钱*"), "8.00", "CNY")])
    try:
        before = analysis_snapshot.revision(cid)
        kept = case_database.snapshot(cid)
        for name in ("钱乙", "钱丁"):
            db.x("delete from main_accounts where case_id=? and account=?", [cid, number])
            db.x("insert into main_accounts(case_id,account,name,source) values (?,?,?,'manual')", [cid, number, name])
            assert first(asker(cid)(payee=number)).startswith(f"{name} 收进共 1 笔") and analysis_snapshot.revision(cid) == before
        assert kept.closed and case_database.snapshot(cid) is case_database.snapshot(cid)
    finally:
        case_database.release(cid)


def test_an_account_that_moves_money_inside_itself_is_an_own_one(client, make_case):
    """A table of payer and payee alone names no own account, but no one else's has such a record. 1,000 and 50 in and
    twice 300 out, as the account's page has them (test_a_two_ended_record_takes_its_way_from_the_balance)."""
    from test_card_ledger_direction import _csv, _import
    from test_own_account_transfers import A, SHOP, TWO_ENDED
    cid = make_case(f"Synthetic inside {uuid4().hex[:8]}")
    _import(client, cid, "two.csv", _csv(TWO_ENDED, [
        ["2026-01-04 10:00:00", SHOP, A, "5.00", "5.00", "CNY", "转账"], ["2026-01-05 10:00:00", SHOP, A, "995.00", "1000.00", "CNY", "转账"],
        ["2026-01-06 10:00:00", A, A, "300.00", "700.00", "CNY", "活期转定期"], ["2026-01-06 11:00:00", A, A, "300.00", "400.00", "CNY", "活期转定期"],
        ["2026-01-08 10:00:00", A, A, "50.00", "450.00", "CNY", "定期转活期"]]))
    try:
        assert "共 3 笔，合计 CNY 1,050.00" in first(asker(cid)(payee="本方")) and "共 2 笔，合计 CNY 600.00" in first(asker(cid)(payer="本方"))
    finally:
        case_database.release(cid)


def ends_only(client, make_case, rows):
    """A table of payer and payee alone: no own account, and an end may be known by its name only."""
    from test_card_ledger_direction import _csv, _import
    cid = make_case(f"Synthetic ends {uuid4().hex[:8]}")
    _import(client, cid, "ends.csv", _csv(["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种", "摘要"], rows))
    return cid


def test_two_blanks_are_no_one_number(client, make_case):
    """An own account not written is not an end whose number is not written: what is left blank says no direction."""
    number = "6222000000000022"
    cid = ends_only(client, make_case, [
        ["2026-02-05 10:00:00", "", "钱乙", number, "孙丙", "21.00", "CNY", "货款"], ["2026-02-05 11:00:00", number, "孙丙", "", "钱乙", "22.00", "CNY", "货款"],
        ["2026-02-05 12:00:00", "", "钱乙", "", "孙丙", "23.00", "CNY", "货款"], ["2026-02-05 13:00:00", "6222000000000011", "周测试", number, "孙丙", "24.00", "CNY", "货款"]])
    try:
        snap = case_database.snapshot(cid)
        assert snap.connection.execute("select amount::varchar,way,peer_account,peer_name from ledger_rows order by 1").fetchall() == [
            (amount, None, None, None) for amount in ("21.00", "22.00", "23.00", "24.00")]
        ask = asker(cid)
        assert "本案本方账户 0 个" in ask()
        # Names alone say who paid whom as well.
        text = ask(payer="钱乙", payee="孙丙")
        assert first(text).startswith("钱乙 付给 孙丙 共 2 笔，合计 CNY 44.00。") and "没有写明" not in text and "方向未定" not in text, text
        assert first(ask(payer="孙丙", payee="钱乙")).startswith("孙丙 付给 钱乙 共 1 笔，合计 CNY 22.00。")
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("own,written", [
    ("林合成", "林合成"), ("林*成", "林合成"), ("林合成", "林*成"), ("林合成", "林 合成"), ("合成贸易有限公司", "合成贸易")])
def test_the_own_name_without_an_account_is_told_of_and_not_counted(client, make_case, own, written):
    """Written alike or in a way that fits: it may be the own side's, and is told of."""
    from test_card_ledger_direction import _csv, _import
    holder = LIN[0], own
    cid = load(client, make_case, [(holder, "2026-03-04 09:00:00", holder, ("6200000000000777", "孙丙"), "5.00", "CNY")])
    _import(client, cid, "ends.csv", _csv(["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种"], [
        ["2026-02-05 10:00:00", "", written, "", "孙丙", "100.00", "CNY"], ["2026-02-06 10:00:00", "", "钱乙", "", "孙丙", "30.00", "CNY"]]))
    try:
        ask = asker(cid)
        told = "另有 1 笔写着与本方相同或对得上的户名，没有写账号，分不清是不是本方账户，合计 CNY 100.00，没有计入。"
        for given in ({"payer": "本方", "payee": "孙丙"}, {"payer": "本方"}):
            text = ask(**given)
            assert "共 1 笔，合计 CNY 5.00" in first(text) and told in text, text
        assert "没有计入" not in ask(payee="本方", payer="钱乙")
        text = first(ask())
        assert "两边都不是本方 1 笔" in text and "写着与本方相同或对得上的户名而没有账号，分不清是不是本方 1 笔" in text, text
        # Asked for by name, it is that name's, and the names are said to be all there is.
        if own != written:
            return
        text = ask(payer="林合成", payee="孙丙")
        assert "共 2 笔，合计 CNY 105.00" in first(text) and "有只写户名、没有账号的流水，按户名合在一起，不一定是同一人。" in text, text
    finally:
        case_database.release(cid)


def test_a_payment_that_is_counted_already_is_not_told_of_as_left_out(client, make_case):
    """The own ledger's record and one of names alone, settled to be one payment."""
    from test_card_ledger_direction import _csv, _import
    cid = load(client, make_case, [(LIN, "2026-03-04 09:00:00", LIN, ("6200000000000777", "孙丙"), "100.00", "CNY")])
    _import(client, cid, "ends.csv", _csv(["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种"], [
        ["2026-03-04 09:00:00", "", "林合成", "", "孙丙", "100.00", "CNY"]]))
    try:
        assert "合计 CNY 100.00，没有计入。" in asker(cid)(payer="本方")
        case_database.release(cid)
        db.x("delete from event_members where case_id=?", [cid])
        db.x("""insert into resolved_events(case_id,event_id,payer_account,payee_account,amount,currency)
            select case_id,'SYN-ONE1',payer_account,payee_account,amount,currency from flows where case_id=? and payer_account<>''""", [cid])
        db.x("insert into event_members(case_id,flow_id,event_id,status,reason) select case_id,id,'SYN-ONE1','confirmed','synthetic' from flows where case_id=?", [cid])
        text = asker(cid)(payer="本方")
        assert "共 1 笔，合计 CNY 100.00" in first(text) and "没有计入" not in text, text
    finally:
        case_database.release(cid)


def test_the_own_name_opposite_an_account_is_told_of_as_well(client, make_case):
    """A counterparty of the own ledger called as its holder is, is what the canvas draws and nothing to tell of."""
    from test_card_ledger_direction import _csv, _import
    sun = "6200000000000777", "孙丙"
    cid = load(client, make_case, [(LIN, "2026-03-04 09:00:00", LIN, sun, "5.00", "CNY"), (LIN, "2026-03-05 09:00:00", ("", "林合成"), LIN, "7.00", "CNY")])
    _import(client, cid, "ends.csv", _csv(["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种"], [
        ["2026-02-05 10:00:00", "", "林合成", *sun, "30.00", "CNY"], ["2026-02-06 10:00:00", *sun, "", "林合成", "40.00", "CNY"]]))
    try:
        ask = asker(cid)
        text = ask(payer="本方", payee="孙丙")
        assert "共 1 笔，合计 CNY 5.00" in first(text) and "合计 CNY 30.00，没有计入。" in text, text
        text = ask(payee="本方")
        assert "收进共 1 笔，合计 CNY 7.00" in first(text) and "合计 CNY 40.00，没有计入。" in text, text
        text = first(ask())
        assert "分不清是不是本方 2 笔" in text and "两边都不是本方" not in text, text
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("number", ["8888", "6222****0777", "6222000000000011"])
@pytest.mark.parametrize("second,found", [("钱乙", True), ("孙丙", False)])
def test_one_account_of_two_files_pays_and_is_paid_back(client, make_case, number, second, found):
    """Each file has a key of its own for a number that is short or starred."""
    if number == "6222000000000011" and not found:
        return  # A whole number is one account under whatever name.
    cid, other = make_case(f"Synthetic back {uuid4().hex[:8]}"), ("6200000000000777", "周测试")
    lines = [{"交易流水号": f"BACK{turn}", "交易时间": f"2026-02-0{turn} 09:00:00", "本方账号": number, "本方户名": name, "付款账号": payer[0], "付款人名称": payer[1],
              "收款账号": payee[0], "收款人名称": payee[1], "交易金额": "500.00", "交易币种": "CNY", "摘要": "往来款"}
             for turn, name, payer, payee in ((1, "钱乙", (number, "钱乙"), other), (2, second, other, (number, second)))]
    accepted(client, cid, [(f"{turn}.csv", csv_rows([line])) for turn, line in enumerate(lines)], scope_bank=None)
    try:
        assert ("同一本方账户付出又收进相同金额的，有 1 对。" in asker(cid)(by="同额往返")) is found
    finally:
        case_database.release(cid)


A, B, C = ("6222000000000011", "周测试"), ("6222000000000022", "孙丙"), ("6222000000000033", "吴合成")


@pytest.mark.parametrize("rows,pairs", [
    # Paid and paid back: two records and one pair, told from the side that paid first.
    ([(A, B, "05", "500.00"), (B, A, "09", "500.00"), (A, B, "10", "70.00"), (B, A, "11", "71.00")], [("周测试 付给 孙丙", "孙丙 付给 周测试")]),
    # Passed on is out and in of one account as well, which is what an own ledger shows of it.
    ([(A, B, "05", "500.00"), (B, C, "09", "500.00")], [("孙丙 付给 吴合成", "周测试 付给 孙丙")]),
    ([(A, B, "05", "500.00"), (A, C, "09", "500.00")], []), ([(A, B, "05", "500.00"), (C, B, "09", "500.00")], []),
    # By name alone it may be someone else of that name.
    ([(("", "钱乙"), ("", "孙丙"), "05", "500.00"), (("", "孙丙"), ("", "钱乙"), "09", "500.00")], [("钱乙 付给 孙丙", "孙丙 付给 钱乙")])])
def test_a_table_of_payer_and_payee_shows_what_came_back(client, make_case, rows, pairs):
    cid = ends_only(client, make_case, [[f"2026-02-{day} 10:00:00", *payer, *payee, amount, "CNY", "往来"] for payer, payee, day, amount in rows])
    try:
        text = asker(cid)(by="同额往返")
        shown = [line.strip("| ").split(" | ") for line in text.splitlines() if line.startswith("| CNY")]
        assert [(line[2], line[4]) for line in shown] == pairs, text
        if pairs:
            assert f"同一账户付出又收进相同金额的，有 {len(pairs)} 对。" in text and ("按户名" in text) is (not rows[0][0][0]), text
        else:
            assert "没有同一账户一出一入" in text, text
        if len(rows) == 4:
            assert "有 1 对" in asker(cid)(by="同额往返", party="孙丙") and "有 1 对" in asker(cid)(by="同额往返", payer="周测试", payee="孙丙")
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("own", [("06", "1.00", ZHOU), ("05", "500.00", B)])
def test_what_a_counterparty_passed_on_is_told_of_whoevers_ledger_it_is_in(client, make_case, own):
    """B got 500 from the own side and paid it on. Of that a ledger of the own side's takes nothing away."""
    from test_card_ledger_direction import _csv, _import
    day, amount, payee = own
    cid = load(client, make_case, [(LIN, f"2026-02-{day} 10:00:00", LIN, payee, amount, "CNY")])
    _import(client, cid, "ends.csv", _csv(["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种"], [
        *([["2026-02-05 10:00:00", *LIN, *B, "500.00", "CNY"]] if payee != B else []), ["2026-02-09 10:00:00", *B, *C, "500.00", "CNY"]]))
    try:
        asked, whole = asker(cid)(by="同额往返", party="孙丙"), asker(cid)(by="同额往返")
        assert "有 1 对。" in asked and "| 孙丙 付给 吴合成 |" in asked, asked
        if payee == B:
            assert "没有同一本方账户一出一入" in whole and "这里没有列出：孙丙。点名问其中一方会列出。" in whole, whole
        else:
            assert "有 1 对。" in whole and "没有列出" not in whole, whole
    finally:
        case_database.release(cid)


def test_what_an_own_account_got_by_anothers_ledger_alone_is_told_of(client, make_case):
    """The own ledger of the second account has what it paid on and not what it got."""
    rows = [(LIN, "2026-02-05 10:00:00", LIN, ZHOU, "500.00", "CNY"), (ZHOU, "2026-02-09 10:00:00", ZHOU, C, "500.00", "CNY")]
    cid = load(client, make_case, rows)
    try:
        whole, asked = asker(cid)(by="同额往返"), asker(cid)(by="同额往返", party="周测试")
        assert "没有同一本方账户一出一入" in whole and "这里没有列出：周测试。" in whole, whole
        assert "同一本方账户付出又收进相同金额的，有 1 对。" in asked and "| 周测试 付给 吴合成 |" in asked, asked
        assert "没有同一" in asker(cid)(by="同额往返", party="林合成")
    finally:
        case_database.release(cid)
    # With what it got in both ledgers there is one pair, of its own ledger, and nothing beside.
    cid = load(client, make_case, [*rows, (ZHOU, "2026-02-05 10:00:00", LIN, ZHOU, "500.00", "CNY")])
    try:
        for text in (asker(cid)(by="同额往返"), asker(cid)(by="同额往返", party="周测试")):
            assert "有 1 对。" in text and "没有列出" not in text, text
    finally:
        case_database.release(cid)


def test_two_own_accounts_that_each_have_only_what_they_paid(client, make_case):
    cid = load(client, make_case, [(LIN, "2026-02-05 10:00:00", LIN, ZHOU, "500.00", "CNY"), (ZHOU, "2026-02-09 10:00:00", ZHOU, LIN, "500.00", "CNY")])
    try:
        for given in ({}, {"payer": "林合成", "payee": "周测试"}):
            text = asker(cid)(by="同额往返", **given)
            assert "没有同一本方账户一出一入" in text and "这里没有列出：周测试、林合成。" in text.replace("林合成、周测试", "周测试、林合成"), text
        for name in ("林合成", "周测试"):
            assert "有 1 对。" in asker(cid)(by="同额往返", party=name)
    finally:
        case_database.release(cid)


def test_the_same_two_payments_in_two_places_are_marked(client, make_case):
    """Only one table writes a number, so nothing settles them to be one payment each: they stand as written, and that
    they may be the same is said."""
    from test_card_ledger_direction import _csv, _import
    cid = load(client, make_case, [(LIN, "2026-02-05 10:00:00", LIN, B, "500.00", "CNY"), (LIN, "2026-02-09 10:00:00", B, LIN, "500.00", "CNY")])
    try:
        assert "可能重复" not in asker(cid)(by="同额往返")
        case_database.release(cid)
        _import(client, cid, "ends.csv", _csv(["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种", "交易流水号"], [
            ["2026-02-05 10:00:00", *LIN, *B, "500.00", "CNY", "SYN-1"], ["2026-02-09 10:00:00", *B, *LIN, "500.00", "CNY", "SYN-2"]]))
        text = asker(cid)(by="同额往返")
        assert "有 4 对。" in text and text.count("可能重复") == 4, text
    finally:
        case_database.release(cid)


def test_an_own_ledger_and_a_table_of_payer_and_payee_show_one_pair(client, make_case):
    """What the own account paid is in its ledger, what came back in the other table alone; then in both, as one payment."""
    from test_card_ledger_direction import _csv, _import
    cid = load(client, make_case, [(LIN, "2026-02-05 10:00:00", LIN, B, "500.00", "CNY")])
    head = ["交易时间", "付款账号", "付款人名称", "收款账号", "收款人名称", "交易金额", "币种", "摘要"]
    _import(client, cid, "ends.csv", _csv(head, [["2026-02-09 10:00:00", *B, *LIN, "500.00", "CNY", "往来"]]))
    try:
        text = asker(cid)(by="同额往返")
        assert "同一本方账户付出又收进相同金额的，有 1 对。" in text and "| 林合成 付给 孙丙 |" in text, text
        case_database.release(cid)
        _import(client, cid, "again.csv", _csv(head, [["2026-02-05 10:00:00", *LIN, *B, "500.00", "CNY", "往来"]]))
        paid = [row["id"] for row in db.q("select id from flows where case_id=? and trade_time<'2026-02-06'", [cid])]
        db.x("delete from event_members where case_id=?", [cid])
        db.x("insert into resolved_events(case_id,event_id,payer_account,payee_account,amount,currency) values (?,'SYN-ONE1',?,?,500,'CNY')", [cid, LIN[0], B[0]])
        db.x("insert into event_members(case_id,flow_id,event_id,status,reason) select ?,unnest(?::bigint[]),'SYN-ONE1','confirmed','synthetic'", [cid, paid])
        assert len(paid) == 2 and "有 1 对。" in asker(cid)(by="同额往返")
    finally:
        case_database.release(cid)


def test_what_goes_out_of_one_account_and_into_another_did_not_come_back(client, make_case):
    """Neither row writes an own account: the two are not one account's for that."""
    cid = ends_only(client, make_case, [
        ["2026-02-05 10:00:00", "", "钱乙", "6222000000000022", "孙丙", "500.00", "CNY", "借款"],
        ["2026-02-09 10:00:00", "6222000000000033", "周测试", "", "林合成", "500.00", "CNY", "还款"]])
    try:
        assert "没有同一账户一出一入" in asker(cid)(by="同额往返")
    finally:
        case_database.release(cid)
    # The same two in the ledger of one account did.
    own = "6222000000000011", "钱乙"
    cid = load(client, make_case, [(own, "2026-02-05 10:00:00", own, ZHOU, "500.00", "CNY"), (own, "2026-02-09 10:00:00", ZHOU, own, "500.00", "CNY")])
    try:
        assert "同一本方账户付出又收进相同金额的，有 1 对。" in asker(cid)(by="同额往返")
    finally:
        case_database.release(cid)


def test_what_one_account_is_called():
    called = canvas_sums._called
    assert called({"钱*": 5, "钱乙": 1}, None) == "钱乙" == called({"钱*": 5, "钱乙": 1}, "钱乙公司")
    assert called({"钱乙": 2, "钱一": 3, "钱*": 9}, None) == "钱一" and called({"钱乙": 2, "钱一": 3}, "钱乙") == "钱乙"
    assert called({"钱*": 2, "*乙": 3}, None) == "*乙" and called({"钱*": 2}, "钱乙") == "钱乙" and called({"钱*": 2, "*乙": 3}, "钱*") == "*乙"


def test_two_own_people_side_by_side_still_have_a_way(two):
    """甲和乙一共付出: filled in the other way round it is asked back once. Between the two there is no way to tell."""
    paid, got = list(canvas_flows.MONEY)[:2]
    for question in ("林合成和周测试一共付出多少钱？", "林合成、周测试一共付出去多少？"):
        assert "核对条件" in _said(asker(two, question), money=got)
    for question in ("林合成和周测试之间付了多少钱？", "林合成和周测试相互付了多少？", "林合成付给周测试多少？", "林合成可能付给周测试多少？"):
        assert "核对条件" not in _said(asker(two, question), money=got)


def test_the_one_named_is_put_in_again_after_the_program_asked_back(two):
    ask = asker(two, "一共付给周测试多少钱？")
    paid, got = list(canvas_flows.MONEY)[:2]
    if "核对条件" in _said(ask, money=paid):
        assert first(ask(money=got)).startswith("周测试 收进共 3 笔，合计 CNY 136,000.00")
    else:
        pytest.fail("not asked back")


def _said(ask, **given):
    try:
        return ask(**given)
    except Exception as error:
        return str(error)


@pytest.fixture
def four(client, make_case):
    """Everyone's own ledger is in the case, as on the machine the installed program was tried on: each payment is written twice."""
    CHEN = "6200000000000106", "戊样例"
    rows = [("2026-03-02 10:00:00", LIN, ZHOU, "120000.00"), ("2026-03-03 11:00:00", LIN, BING, "30000.50"), ("2026-03-04 16:00:00", LIN, CHEN, "6000.00"),
            ("2026-03-05 15:00:00", LIN, BING, "19999.50"), ("2026-03-02 14:00:00", ZHOU, BING, "70000.00"), ("2026-03-08 09:00:00", LIN, ZHOU, "8000.00")]
    cid = load(client, make_case, [(own, when, payer, payee, amount, "CNY") for when, payer, payee, amount in rows for own in (payer, payee)])
    yield cid
    case_database.release(cid)


def test_no_payment_stands_in_two_rows_under_two_names(four):
    """What went out, asked of one: the installed program put 林合成付给 3 个对方 over 林合成付给本方 3 个账户, the same payments."""
    question = "从林合成账户转出的钱，最大的一笔是哪天、给了谁、多少？"
    names = {row["payer_account"]: row["payer_name"] for row in db.q_raw("select payer_account,payer_name from effective_flows where case_id=?", [four])}
    whole = [row for row in canvas_totals.all_relation_totals(four) if names[row["payer"]] == "林合成"]
    paid = sum(row["cnt"] for row in whole), sum(Decimal(row["total"]) for row in whole)
    for given in {"payer": "林合成", "order": "金额从大到小", "limit": 1}, {"payer": "林合成", "by": "对方"}, {"payer": "林合成", "by": "本方账户"}:
        ask = asker(four, question)
        text = _said(ask, **given)
        text = ask(**given) if "核对条件" in text else text
        shown = lines(text)
        assert (sum(row[3] for row in shown), sum(row[4] for row in shown)) == paid and f"林合成 付出共 {paid[0]} 笔" in text, text
        assert len({row[:3] for row in shown}) == len(shown)
    assert "| 2026-03-02 10:00:00 | 林合成 | 周测试 | CNY | 120,000.00 |" in asker(four, question)(payer="林合成", order="金额从大到小", limit=1)


def test_the_currencies_no_undecided_group_is_in_are_said_to_stay(client, make_case):
    cid = load(client, make_case, [*ROWS, (LIN, "2026-03-20 09:00:00", LIN, ZHOU, "9.00", "HKD")])
    try:
        assert "已确认 2 笔 CNY 128,000.00、1 笔 HKD 9.00，待认定 1 笔 CNY 8,000.00。" in asker(cid)(payer="林合成", payee="周测试")
    finally:
        case_database.release(cid)


def test_of_several_own_people_the_one_named_is_not_mixed_with_the_other(two):
    assert first(asker(two, "周测试一共付出去多少钱？")(money=list(canvas_flows.MONEY)[0])).startswith("周测试 付出共 2 笔，合计 CNY 73,000.00")
    assert first(asker(two, "本案一共付出去多少钱？")(money=list(canvas_flows.MONEY)[0])).startswith("本方 付出共 7 笔")


def test_that_there_is_none_of_what_was_asked_is_said_first(two):
    ask = asker(two, "丙测试商行付给林合成多少钱？")
    ask(party="丙测试商行")
    ask(by="对方")
    said = canvas_answer.answer(ask.facts, "[[R2]]")
    assert said.startswith("**没有查到符合条件的流水**：付款方：丙测试商行；收款方：林合成")


@pytest.mark.parametrize("question, pair", [
    ("林合成付给周测试一共多少钱", (LIN, ZHOU)), ("林合成三月份一共转给周测试几笔", (LIN, ZHOU)), ("林合成给周测试打了多少", (LIN, ZHOU)),
    ("林合成向周测试付过钱吗", (LIN, ZHOU)), ("从林合成转到周测试的有几笔", (LIN, ZHOU)), ("林合成有没有还钱给周测试", (LIN, ZHOU)),
    ("周测试收到林合成多少钱", (LIN, ZHOU)), ("周测试从林合成那里收了多少", (LIN, ZHOU)), ("6200000000000101付给6200000000000102多少", (LIN, ZHOU)),
    ("周测试付给丙测试商行多少", (ZHOU, BING)),
    # Nothing outright: left to the model.
    ("林合成和周测试之间怎么往来的", None), ("林合成欠周测试多少", None), ("林合成向周测试借了多少", None), ("林合成付给周测试的和周测试付给林合成的各多少", None),
    ("林合成让周测试付了多少", None), ("林合成付了多少？周测试呢？", None),
    # Borrowed is received, lent and given back is received again, and owed is not paid.
    ("林合成向周测试一共借了多少钱？", None), ("林合成借了周测试多少钱？", None), ("林合成借给周测试的钱还了多少？", None), ("林合成借给周测试多少？", (LIN, ZHOU)),
    ("林合成应付给周测试多少？", None), ("林合成答应付给周测试多少？", None), ("林合成付给周测试的钱退回多少？", None),
    # Not that person alone, or not that person.
    ("林合成付给周测试以外的人多少？", None), ("林合成付给周测试和丁测试多少？", None), ("林合成付给周测试和王某多少？", None), ("林合成付给周测试的妻子多少？", None),
    ("林合成付给周测试的公司多少？", None), ("林合成的老婆付给周测试多少？", None), ("林合成通过丁测试付给周测试多少？", None), ("林合成通过王某付给周测试多少？", None),
    ("王某和林合成付给周测试多少？", None), ("林合成付给周测试一万以下的有多少？", (LIN, ZHOU)), ("林合成没付给周测试钱吗？", None), ("林合成给周测试买了多少？", None),
    ("请问2026年3月5日林合成的账户转给周测试几笔？", (LIN, ZHOU)), ("林合成3月以后付给周测试的货款有多少", (LIN, ZHOU)), ("林合成给了周测试多少钱", (LIN, ZHOU)), ("林合成替周测试付给丁测试多少", None), ("林合成不是付给周测试", None),
    ("林合成转给周测试的钱后来转给了谁？", None), ("林合成付给周测试有限公司多少？", None), ("林合成转给周测试多少，还剩多少没还？", None),
    ("林合成付给周测试有色金属公司多少？", None), ("林合成付给周测试花店多少？", None), ("林合成付给周测试的最后一笔是哪天？", (LIN, ZHOU)), ("一共付了多少", None), ("", None)])
def test_who_paid_whom_is_read_only_where_it_is_said_outright(two, question, pair):
    from app.services import canvas_pairs
    snap = case_database.snapshot(two)
    found = canvas_pairs.read(snap.connection, question)[0]
    wanted = pair and tuple(side[0] if "62000" in question else side[1] for side in pair)
    assert found == (wanted or ())


@pytest.mark.parametrize("seed, proof", [(1, False), (2, True), (3, False), (4, True)])
def test_every_sum_equals_the_canvas_relation_by_relation(client, make_case, seed, proof):
    """Random books of three own accounts with several currencies, cards, cash and one-sided names."""
    rng, files = generate(seed, proof=proof, size=40)
    cid = make_case(f"Synthetic sums {seed}")
    accepted(client, cid, files, scope_bank=None)
    every = effective(db, cid)
    snap = case_database.snapshot(cid)
    try:
        for chosen in (None, sorted(rng.sample(every, len(every) // 2)), sorted(rng.sample(every, 5))):
            track(db, cid, chosen or every)
            rows = reference.rows(db, cid)
            want = reference.expected(rows)
            graph = client.get("/api/graph", params={"case_id": cid}).json()
            shown = {(edge["source"], edge["target"]): (edge["cnt"], reference.money(edge["amount_totals"])) for edge in graph["edges"] if edge["cnt"]}
            got, total = defaultdict(lambda: [0, {}]), [0, defaultdict(int)]
            for one in canvas_sums.edges(snap, *(("flow_no in (select unnest(?::bigint[]))", [chosen]) if chosen else ())):
                cents = None if one.amount is None else int(one.amount * 100)
                total[0] += one.count
                total[1][one.currency] += cents
                if one.payer and one.payee:
                    got[one.payer, one.payee][0] += one.count
                    got[one.payer, one.payee][1][one.currency] = cents
            assert {ends: (count, dict(sorted(money.items()))) for ends, (count, money) in got.items()} == shown
            assert (total[0], dict(sorted(total[1].items()))) == want["total"]
            # And one pair at a time, as anyone else would ask it.
            for (payer, payee), (count, money) in list(got.items())[:12]:
                one = canvas_totals.relation_totals(cid, payer, payee, "out", flow_ids=chosen)
                assert (one["cnt"], reference.money(one["amount_totals"])) == (count, dict(sorted(money.items())))
            db.x("delete from tracked_flows where case_id=?", [cid])
        # And what is shown of the whole case adds up to it, however it is divided.
        rows = reference.rows(db, cid, whole_case=True)
        count, money = reference.expected(rows)["total"]
        for by in ("不分组", "对方", "月份", "摘要", "本方账户"):
            sums = defaultdict(int)
            with case_database.checked_read(snap, "select flow_no from ledger_rows"):
                tool = canvas_flows.Flows(canvas_flows.Facts(), lambda source: None)
                tool.snap, tool.sums = snap, {}
                lined = tool._grouped(snap.connection, by, "true", [])
            for one in lined:
                sums[one.currency] += int(one.amount * 100)
            assert sum(one.count for one in lined) == count and dict(sums) == money, by
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("given", [{"payer": "PAYER"}, {}, {"payee": "PAYEE", "by": "对方"}, {"party": "PAYER"}])
def test_the_questions_put_to_the_model_are_answered_from_whatever_it_fills_in(client, make_case, given):
    """The words the model's questions are held to, reached here without a model by calls it is likely to make."""
    import test_canvas_questions as questions
    _, files, asked = questions.book("two")
    cid = make_case("Synthetic people")
    accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    try:
        for name, question, wanted in asked:
            who = [person for person in questions.PEOPLE if person in question]
            pair = sorted(who, key=question.index)
            called = {key: pair[0] if value == "PAYER" else pair[-1] if value == "PAYEE" else value for key, value in given.items()}
            ask = asker(cid, question)
            if len(pair) == 1:
                called = {} if "party" not in called else called
            ask(**called)
            said = canvas_answer.answer(ask.facts, "")
            assert not questions.judge(name, said, wanted, []), (question, called, said[:400])
    finally:
        case_database.release(cid)


def test_what_the_canvas_in_front_shows_is_told_where_it_is_less(client, two):
    every, ask = effective(db, two), asker(two)
    given = {"payer": "林合成", "payee": "周测试"}
    assert "当前画布" not in ask(**given)  # Nothing on it at all.
    track(db, two, every)
    assert "当前画布" not in asker(two)(**given) and "当前画布" not in asker(two)()
    rows = {row["id"]: row for row in reference.rows(db, two)}
    [large] = [flow for flow, row in rows.items() if row["amount"] == "120000.00"]
    db.x("delete from tracked_flows where case_id=? and flow_id=?", [two, large])
    assert first(asker(two)(**given)).endswith(
        "当前画布上显示 2 笔，合计 CNY 16,000.00。其中 1 组待核，暂按原样分别计。已确认 1 笔 CNY 8,000.00，待认定 1 笔 CNY 8,000.00。")
    assert first(asker(two)()).endswith("当前画布上显示 7 笔。")
    db.x("delete from tracked_flows where case_id=? and flow_id not in (select id from flows where case_id=? and amount=70000)", [two, two])
    assert first(asker(two)(**given)).endswith("当前画布上没有显示这些流水。")


SQL = {"name": "case_db_query", "arguments": {"sql": "select flow_no,amount from ledger_rows where trade_no='SUM0003'"}}


@pytest.mark.parametrize("question, calls, begins", [
    # It listed something else, or read nothing at all: the program reads what was asked.
    ("林合成付给周测试一共多少钱，几笔？", [SQL], "林合成 付给 周测试 共 3 笔，合计 CNY 136,000.00。"),
    ("周测试付给林合成多少钱？", [], "周测试 付给 林合成 共 1 笔，合计 CNY 3,000.00。"),
    # Narrower than the whole sum: the whole is not put before what was found.
    ("林合成三月六日付给周测试多少钱？", [SQL], None), ("林合成付给周测试的运费有多少？", [SQL], None), ("你好，林合成是谁？", [SQL], None)])
def test_the_pair_is_read_by_the_program_where_the_model_did_not(client, two, desktop, question, calls, begins):  # noqa: F811
    grant = register(desktop, binding(client, {"case_id": two, "analysis_revision": analysis_snapshot.revision(two)}))

    def said(params):
        return send(desktop, {"method": "tools/call", "grant": grant, "params": {**params, "question": question}})["content"][0]["text"]

    for one in calls:
        said(one)
    end = {"name": "case_db_answer", "arguments": {"text": "一共 1 笔。"}}
    shown = said(end) or said(end)
    if begins:
        assert first(shown).startswith(begins)
    else:
        assert "合计 CNY 136,000.00" not in shown


@pytest.mark.parametrize("question, whole", [
    ("请问林合成一共给周测试转了多少钱，有几笔？", True), ("周测试从林合成那里收了多少钱", True), ("林合成付给周测试钱了吗？", True),
    ("林合成付给周测试的货款多少", False), ("林合成去年付给周测试多少", False), ("林合成付给周测试超过一万的有几笔", False),
    ("林合成付给周测试和丁测试多少", False), ("林合成付给周测试美元多少", False), ("林合成最后一次付给周测试多少", False),
    ("林合成向周测试一共借了多少钱？", False), ("林合成借了周测试多少钱？", False), ("林合成借给周测试的钱还了多少？", False), ("林合成一共借给周测试多少钱？", True), ("付款" * 200, False), ("本案一共多少钱", False)])
def test_only_the_whole_sum_is_read_unasked(two, question, whole):
    from app.services import canvas_pairs
    assert canvas_pairs.plain(case_database.snapshot(two).connection, question) == (("林合成", "周测试") if whole else ())


def test_odd_and_missing_currencies_and_amounts_are_the_canvass_too(client, two):
    rows = db.q_raw("select id from flows where case_id=? order by id", [two])
    for row, currency in zip(rows, ("XBT", "cny", "", None)):
        db.x("update flows set currency=? where case_id=? and id=?", [currency, two, row["id"]])
    case_database.release(two)
    snap = case_database.build(two)
    try:
        track(db, two, effective(db, two))
        graph = client.get("/api/graph", params={"case_id": two}).json()
        want, got = {}, {}
        for edge in graph["edges"]:
            for item in edge["amount_totals"]:
                want[edge["source"], edge["target"], item["currency"]] = item["amount"]
        edges = canvas_sums.edges(snap)
        for one in edges:
            got[one.payer, one.payee, one.currency] = None if one.amount is None else f"{one.amount:.2f}"
        assert got == want and sum(one.count for one in edges) == sum(edge["cnt"] for edge in graph["edges"])
        labelled = canvas_sums.edges(snap, label="month")
        assert {(one.payer, one.payee, one.currency, one.count, one.amount) for one in labelled} == {
            (one.payer, one.payee, one.currency, one.count, one.amount) for one in edges}
    finally:
        snap.close()


def test_no_sum_is_taken_from_the_ends_of_an_earlier_revision(client, two):
    track(db, two, effective(db, two))
    before = case_database.snapshot(two)
    assert sum(one.count for one in canvas_sums.edges(before)) == 8
    [group] = client.get("/api/graph", params={"case_id": two}).json()["mirror_pending"]
    assert decide(client, two, group, "same").status_code == 200
    for read in (lambda: canvas_sums.edges(before), lambda: canvas_sums.undecided(before, [(1,), (2,)])):
        with pytest.raises(canvas_sums.Moved):
            read()
    after = case_database.snapshot(two)
    assert after is not before and before.closed and sum(one.count for one in canvas_sums.edges(after)) == 7


@pytest.mark.parametrize("seed, proof", [(3, False), (4, True)])
def test_a_case_kept_as_a_large_one_answers_the_same(client, make_case, monkeypatch, seed, proof):
    """From a file, with the written clocks read only when they are asked for."""
    _, files = generate(seed, proof=proof, size=40)
    cid = make_case(f"Synthetic large {seed}")
    accepted(client, cid, files, scope_bank=None)
    given = ({}, {"payer": "本方"}, {"by": "对方"}, {"by": "月份"}, {"clock_from": "09:00", "clock_to": "18:00"}, {"order": "金额从大到小", "limit": 5})

    def read(large):
        monkeypatch.setattr(case_database, "LARGE", large)
        case_database.release(cid)
        said = [asker(cid)(**one) for one in given]
        snap = case_database.snapshot(cid)
        assert (snap.store, snap.unread) == (("file", True) if not large else ("memory", False))
        # A statement of the model's own reads them all.
        clocks = case_database.query(snap, "select * from source_records order by source_id, record_no").text
        assert not snap.unread
        tables = {table: snap.connection.execute(f"select * from {table}").fetchall() for table in (
            *case_database.TABLES, "flow_sides", "parties", "party_numbers", "sided_rows")}
        return said, clocks, tables

    try:
        small, large = read(200_000), read(0)
        assert small == large
        assert any(row[-1] for row in small[2]["source_records"])
        folder, path = db.DATA_DIR / "case-query", case_database.snapshot(cid).path
        case_database.release(cid)
        assert not [one for one in folder.iterdir() if one.name.startswith(path.name) or one.suffix == ".parts"]
    finally:
        case_database.release(cid)


def test_what_takes_more_memory_than_there_is_gets_no_sum_and_says_so(two, monkeypatch):
    import duckdb
    ask = asker(two, "全案一共多少钱？")

    def short(*_, **__):
        raise duckdb.OutOfMemoryException("synthetic")
    with monkeypatch.context() as patch:
        patch.setattr(canvas_sums, "edges", short)
        assert ask().startswith("查询超出内存上限") and not ask.facts.blocks
    assert canvas_answer.answer(ask.facts, "一共 136,000.00 元。") == (
        "这次要查的流水太多，超出内存或时间上限，没有算出来，这里不给数。可以按时间、对方或金额缩小范围再问。")
    ask(payer="林合成", payee="周测试")
    shown = canvas_answer.answer(ask.facts, "")
    assert "136,000.00" in shown and "另有一次查询涉及的流水太多" in shown and "以上不含那次的结果" in shown


def test_a_case_too_large_to_be_read_is_said_to_be_and_not_tried_again(two, monkeypatch):
    import duckdb
    tries = []

    def short(*_):
        tries.append(1)
        raise duckdb.OutOfMemoryException("synthetic")
    case_database.release(two)
    ask = asker(two, "林合成付给周测试一共多少钱？")
    with monkeypatch.context() as patch:
        patch.setattr(case_database, "_load", short)
        for _ in range(3):
            assert "没有读成" in ask(payer="林合成", payee="周测试")
        assert review.pair(two, analysis_snapshot.revision(two), ask.facts) == ()
    assert tries == [1]
    assert canvas_answer.answer(ask.facts, "一共 136,000.00 元。").startswith("这次要查的流水太多，超出内存或时间上限，没有算出来，这里不给数。")


@pytest.mark.parametrize("kind", ["InterruptException", "OutOfMemoryException"])
def test_the_two_the_question_names_are_said_not_to_be_summed_when_looking_them_up_fails(two, client, desktop, monkeypatch, kind):  # noqa: F811
    import duckdb
    from app.services import canvas_kept, canvas_pairs
    grant = register(desktop, binding(client, {"case_id": two, "analysis_revision": analysis_snapshot.revision(two)}))

    def asked(name, **given):
        return send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": name, "arguments": given, "question": "林合成付给周测试一共多少钱？"}})["content"][0]["text"]

    def short(*_):
        raise getattr(duckdb, kind)("synthetic")
    asked("case_db_summary", payer="林合成", payee="丁测试")
    with monkeypatch.context() as patch:
        patch.setattr(canvas_pairs, "plain", short)
        with monkeypatch.context() as unread:
            unread.setattr(canvas_kept, "lacking", lambda facts: [])
            shown = asked("case_db_answer", text="[[R1]]") or asked("case_db_answer", text="[[R1]]")
        # The program's own search of what was asked still has the sum, and stands first.
        asked("case_db_summary", payer="林合成", payee="丁测试")
        found = asked("case_db_answer", text="[[R1]]") or asked("case_db_answer", text="[[R1]]")
    assert "136,000.00" in found.split(canvas_answer.OTHER)[0] and "没有算出来" not in found
    assert "36,000.00" in shown and "136,000.00" not in shown
    assert "两方之间的合计，这次没有算出来，以上结果不能代替" in shown
    # Looked up after all, the sum is there and nothing is said to be missing.
    shown = asked("case_db_answer", text="[[R1]]")
    assert "136,000.00" in shown and "没有算出来" not in shown


def test_a_sum_that_failed_is_told_of_at_the_time_limit_and_no_more_once_it_was_read(two, client, desktop, monkeypatch):  # noqa: F811
    import duckdb
    from app.services import canvas_ahead
    monkeypatch.setattr(canvas_ahead, "read", lambda *_: False)
    grant = register(desktop, binding(client, {"case_id": two, "analysis_revision": analysis_snapshot.revision(two)}))

    def asked(name, **given):
        return send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": name, "arguments": given, "question": "全案一共多少钱？"}})["content"][0]["text"]

    def short(*_, **__):
        raise duckdb.InterruptException("synthetic")
    assert asked("case_db_answer", text="", late=True) == ""
    with monkeypatch.context() as patch:
        patch.setattr(canvas_sums, "edges", short)
        asked("case_db_summary")
        assert "没有算出来，这里不给数" in asked("case_db_answer", text="一共 1.00 元。", late=True)
    asked("case_db_summary")
    shown = asked("case_db_answer", text="[[R1]]")
    assert "本案全部往来" in shown and "没有算出来" not in shown


def test_a_case_that_could_not_be_read_is_said_so_once(two, client, desktop, monkeypatch):  # noqa: F811
    import duckdb
    from app.services import canvas_ahead
    monkeypatch.setattr(canvas_ahead, "read", lambda *_: False)
    grant = register(desktop, binding(client, {"case_id": two, "analysis_revision": analysis_snapshot.revision(two)}))

    def short(*_):
        raise duckdb.OutOfMemoryException("synthetic")
    case_database.release(two)
    monkeypatch.setattr(case_database, "_load", short)
    ask = {"method": "tools/call", "grant": grant, "params": {
        "name": "case_db_answer", "arguments": {"text": "一共 1.00 元。"}, "question": "林合成付给周测试一共多少钱？"}}
    shown = send(desktop, ask)["content"][0]["text"] or send(desktop, ask)["content"][0]["text"]
    assert shown.count("没有算出来") == 1 and "1.00" not in shown


def test_a_query_of_the_models_own_that_ran_out_of_time_is_told_of(two, client, desktop, monkeypatch):  # noqa: F811
    import duckdb
    from app.services import canvas_ahead, case_database_check
    monkeypatch.setattr(canvas_ahead, "read", lambda *_: False)
    grant = register(desktop, binding(client, {"case_id": two, "analysis_revision": analysis_snapshot.revision(two)}))

    def asked(name, **given):
        return send(desktop, {"method": "tools/call", "grant": grant, "params": {
            "name": name, "arguments": given, "question": "全案一共多少钱？"}})["content"][0]["text"]

    def short(*_, **__):
        raise duckdb.InterruptException("synthetic")
    sql = "select count(*) from ledger_rows"
    with monkeypatch.context() as patch:
        patch.setattr(case_database_check, "execute", short)
        assert "已中止" in asked("case_db_query", sql=sql)
    asked("case_db_summary")
    shown = asked("case_db_answer", text="[[R1]]")
    assert "本案全部往来" in shown and "没有算出来，以上不含那次的结果" in shown
    asked("case_db_query", sql=sql)
    assert "没有算出来" not in asked("case_db_answer", text="[[R1]]")


JIA, YI = ("6200000000000201", "合成甲"), ("6200000000000202", "合成乙")
DING1, DING2, NONAME, LIKE_JIA, JIA2 = ("6200000000000203", "合成丁"), ("6200000000000204", "合成丁"), ("", ""), ("", "合成甲"), ("6200000000000205", "合成甲")
NOT_SURE = "不能确定谁付出最多，因为"  # and what for


@pytest.mark.parametrize("paid, wanted", [
    ([(JIA, YI, 100), (YI, JIA, 300), (DING1, JIA, 200)], "付出最多的是 **合成乙，CNY 300.00**。本方中付出最多的是 合成甲，CNY 100.00。"),
    # One name on two accounts may be one person or two.
    ([(JIA, YI, 100000), (DING1, JIA, 60000), (DING2, JIA, 70000)], NOT_SURE),
    ([(JIA, YI, 200000), (DING1, JIA, 60000), (DING2, JIA, 70000)], "付出最多的是 **合成甲，CNY 200,000.00**。对方中付出最多的是 合成丁，CNY 70,000.00（同名另有账户，没有合并）。"),
    ([(JIA, YI, 100000), (DING1, JIA, 150000), (DING2, JIA, 70000)], "付出最多的是 **合成丁，CNY 150,000.00（同名另有账户，没有合并）**。本方中付出最多的是 合成甲，CNY 100,000.00。"),
    # Whoever has no name may be any of them.
    ([(JIA, YI, 100000), (NONAME, JIA, 50000), (YI, JIA, 10000)], "付出最多的是 **合成甲，CNY 100,000.00**。"),
    ([(JIA, YI, 100000), (NONAME, JIA, 95000), (YI, JIA, 10000)], NOT_SURE),
    # The own name without an account, or on one whose statement is not there, may be the own side or somebody else.
    ([(JIA, YI, 30000), (LIKE_JIA, JIA, 50000), (YI, JIA, 20000)], NOT_SURE),
    ([(JIA, YI, 100), (JIA2, YI, 50), (YI, JIA, 120)], NOT_SURE),
    ([(JIA, YI, 200), (JIA2, YI, 90), (YI, JIA, 80)], "付出最多的是 **合成甲，CNY 200.00（同名另有账户，没有合并）**。"),
    ([(JIA, JIA2, 500), (JIA, YI, 10), (YI, JIA, 80)], NOT_SURE),
    # What went to an account of the same name can only add to it.
    ([(JIA, JIA2, 500), (JIA, YI, 100), (YI, JIA, 80)], "付出最多的是 **合成甲，CNY 100.00（另有 CNY 500.00 是同名账户之间的往来，没有计入）**。对方中付出最多的是 合成乙，CNY 80.00。"),
    # One name in two ways of writing, or on an account that has another name too.
    ([(JIA, YI, 100), (DING1, JIA, 60), ((DING1[0], "测试戊"), JIA, 10), (DING2, JIA, 70)], NOT_SURE),
    ([(JIA, YI, 100), (("6200000000000206", "合成＊"), JIA, 70), (DING1, JIA, 60)], NOT_SURE),
    ([(JIA, YI, 200), (("6200000000000206", "合成＊"), JIA, 70), (DING1, JIA, 60)], "付出最多的是 **合成甲，CNY 200.00**。"),
    # Equal sums, and one party alone.
    ([(JIA, YI, 50), (YI, JIA, 80), (DING1, JIA, 80)], "CNY 80.00**。本方中付出最多的是 合成甲，CNY 50.00。"),
    ([(JIA, YI, 50)], "付出最多的是 **合成甲，CNY 50.00**。")])
def test_who_paid_the_most_is_named_only_where_nothing_open_could_change_it(client, make_case, paid, wanted):
    cid = load(client, make_case, [(JIA, f"2026-03-{day:02} 09:00:00", payer, payee, f"{amount}.00", "CNY") for day, (payer, payee, amount) in enumerate(paid, 1)])
    try:
        asked = asker(cid, "谁付出的钱最多？")
        asked(payer="本方", by="对方")
        lead = canvas_answer.answer(asked.facts, "").split("\n\n")[0]
        assert lead.startswith("不分本方对方，本案全部流水里" + wanted) or "80.00" in wanted and lead.endswith(wanted), lead
        assert wanted == NOT_SURE or lead.endswith(wanted), lead
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("months", [(None, "2026-03"), ("2026-03", None)])
def test_each_set_of_conditions_has_its_own_answer_to_who_paid_the_most(client, make_case, months):
    cid = load(client, make_case, [(JIA, "2026-02-01 09:00:00", YI, JIA, "90000.00", "CNY"), (JIA, "2026-03-01 09:00:00", DING1, JIA, "60000.00", "CNY"), (JIA, "2026-03-02 09:00:00", JIA, YI, "10.00", "CNY"),
                                   (JIA, "2026-03-03 09:00:00", DING1, JIA, "50.00", "USD")])
    try:
        asked = asker(cid, "谁付出的钱最多？")
        for month in months:
            asked(payer="本方", by="对方", **({"when": month} if month else {}))
        said = canvas_answer.answer(asked.facts, "").split("\n\n")[:2]
        whole, march = said if months[0] is None else said[::-1]
        assert whole.startswith("不分本方对方，本案全部流水里付出最多的是 **合成乙，CNY 90,000.00；合成丁，USD 50.00**。")
        assert march.startswith("不分本方对方，按“") and "2026-03" in march and "本案流水里付出最多的是 **合成丁，CNY 60,000.00；合成丁，USD 50.00**。" in march
    finally:
        case_database.release(cid)


def test_a_payment_that_may_be_recorded_twice_makes_nobody_the_largest(client, make_case):
    twice = [(LIN, "2026-03-05 10:00:00", LIN, ZHOU, "8000.00", "CNY"), (ZHOU, "2026-03-05 10:00:09", LIN, ZHOU, "8000.00", "CNY")]
    for other, named in (("12000.00", "不能确定谁付出最多，因为待核的流水可能"), ("3000.00", "付出最多的是 **林合成"), ("20000.00", "付出最多的是 **丁测试")):
        cid = load(client, make_case, [*twice, (LIN, "2026-03-06 11:00:00", DING, LIN, other, "CNY")])
        try:
            asked = asker(cid, "谁付出的钱最多？")
            asked()
            said = canvas_answer.answer(asked.facts, "")
            assert "1 组待核" in said and named in said, said[:400]
        finally:
            case_database.release(cid)


@pytest.mark.parametrize("other, wanted", [("3000.00", "付出最多的是 **林合成，CNY 18,000.00**"), ("11000.00", "不能确定谁付出最多，因为待核的流水可能")])
def test_what_may_be_recorded_twice_counts_once_however_many_were_paid(client, make_case, other, wanted):
    cid = load(client, make_case, [
        (LIN, "2026-03-05 10:00:00", LIN, ZHOU, "8000.00", "CNY"), (ZHOU, "2026-03-05 10:00:09", LIN, ZHOU, "8000.00", "CNY"),
        (LIN, "2026-03-06 11:00:00", LIN, WU, "1000.00", "CNY"), (LIN, "2026-03-07 11:00:00", LIN, BING, "1000.00", "CNY"), (LIN, "2026-03-08 11:00:00", DING, LIN, other, "CNY")])
    try:
        asked = asker(cid, "谁付出的钱最多？")
        asked()
        said = canvas_answer.answer(asked.facts, "")
        assert "1 组待核" in said and wanted in said, said[:300]
    finally:
        case_database.release(cid)


def test_who_paid_the_most_on_the_canvas_is_told_of_the_canvas(client, make_case):
    cid = load(client, make_case, [(JIA, "2026-03-01 09:00:00", JIA, YI, "100.00", "CNY"), (JIA, "2026-03-02 09:00:00", DING1, JIA, "60000.00", "CNY"), (JIA, "2026-03-03 09:00:00", YI, JIA, "30.00", "CNY")])
    try:
        shown = [row["id"] for row in db.q_raw("select id from effective_flows where case_id=? and amount<1000", [cid])]
        assert len(shown) == 2
        track(db, cid, shown)
        for question, wanted in (("画布上谁付出的钱最多？", "当前画布上付出最多的是 **合成甲，CNY 100.00**"), ("谁付出的钱最多？", "本案全部流水里付出最多的是 **合成丁，CNY 60,000.00**")):
            asked = asker(cid, question)
            asked(payer="本方", by="对方")
            assert wanted in canvas_answer.answer(asked.facts, "")
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("question, given, title", [
    ("周测试一共付出多少笔？收进多少笔、合计多少？", {"payee": "本方"}, "收款方：周测试"), ("周测试一共付出多少笔？收进多少笔、合计多少？", {"money": "本方收入，别人给了本方钱"}, "收款方：周测试"),
    ("周测试付出多少？", {"payer": "他"}, "付款方：周测试"), ("周测试付给丙测试商行多少钱？", {"payee": "丙测试商行"}, "付款方：周测试；收款方：丙测试商行"),
    ("周测试一共多少笔？", {}, "往来涉及：周测试"),
    # More than the one holder is asked about, or the model has said whom it means.
    ("周测试一共付给别人多少？收到多少？", {"payee": "本方"}, "收款方：周测试"),
    ("周测试收到多少？付给别人多少？", {"payer": "本方"}, "付款方：周测试"), ("周测试付出多少？去掉一千以下的。", {"payer": "本方", "at_least": "1000"}, "付款方：周测试"),
    ("周测试一共付给别人多少？收到多少？", {"party": "周测试", "money": "本方付出，别人收了本方的钱"}, "付款方：周测试"),
    ("请问周测试一共付出多少？收进多少？", {"party": "周测试", "money": "本方收入，别人给了本方钱"}, "收款方：周测试"),
    ("周测试收到本方多少钱？", {"payer": "本方", "payee": "周测试"}, "付款方：本方；收款方：周测试"), ("付给周测试多少？付给别人多少？", {"payer": "本方"}, "付款方：本方"),
    ("一共付出多少？其中周测试付了多少？", {"payer": "本方"}, "付款方：本方"), ("本方一共付出多少？其中周测试付出多少？", {"payer": "本方"}, "付款方：本方"),
    ("不算周测试，一共收进多少？", {"payee": "本方"}, "收款方：本方"), ("去掉周测试，一共付出多少？", {"payer": "本方"}, "付款方：本方"), ("周测试等人一共付出多少？", {"payer": "本方"}, "付款方：本方"),
    ("周测试和他老婆一共付出多少？", {"payer": "本方"}, "付款方：本方"), ("周测试付出多少？全案一共付出多少？", {"payer": "本方"}, "付款方：本方"), ("本案有多少笔流水，周测试占几笔？", {}, "本案全部往来"),
    ("丁测试一共收到多少钱？其中周测试付了多少？", {"payee": "丁测试"}, "收款方：丁测试"),
    ("除了周测试，本方收进多少？", {"payee": "本方"}, "收款方：本方"), ("周测试和林合成一共收进多少？", {"payee": "本方"}, "收款方：本方"),
    ("一共收进多少？", {"payee": "本方"}, "收款方：本方"), ("周测试收进多少？", {"payee": "林合成"}, "收款方：林合成")])
def test_the_holder_named_in_the_question_is_whom_every_part_is_about(client, make_case, question, given, title):
    cid = load(client, make_case)
    try:
        asked = asker(cid, question)
        said = asked(**given)
        said = asked(**given) if said.startswith("核对条件") else said  # Asked back once, and the same again.
        assert said.startswith((f"**{title}**", f"**{title}；金额")), said[:200]
        if title == "收款方：周测试":
            assert "周测试 收进共 3 笔，合计 CNY 136,000.00" in said, said[:300]
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("question, wanted", [
    ("哪个收款方收到的钱最多？", "收到最多的是 **周测试，CNY 136,000.00**。对方中收到最多的是 丙测试商行，CNY 70,000.00。"),
    ("哪个付款方转出的钱最多？", "付出最多的是 **林合成，CNY 184,000.00**。对方中付出最多的是 戊测试，CNY 500.00。")])
def test_own_holders_are_named_singly_among_those_who_moved_the_most(client, make_case, question, wanted):
    cid = load(client, make_case)
    try:
        asked = asker(cid, question)
        asked(payee="本方", by="对方")
        said = canvas_answer.answer(asked.facts, "")
        assert said.startswith("不分本方对方，本案全部流水里" + wanted), said[:300]
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("question", ["一共付给周测试多少钱？", "从周测试收到多少钱？", "周测试和林合成一共付出多少？",
                                      "周测试是谁？一共付给他多少钱？", "周测试，一共从他那里收了多少钱？"])
@pytest.mark.parametrize("money", ["本方付出，别人收了本方的钱", "本方收入，别人给了本方钱"])
def test_what_went_both_ways_with_an_own_holder_is_never_one_sum(client, make_case, question, money):
    cid = load(client, make_case)
    try:
        asked = asker(cid, question)
        for _ in range(3):
            said = asked(party="周测试", money=money)
            assert "周测试”是本方的人" in said and "只填 payer" in said, said[:300]
        # Filled in the wrong way round, the question's own direction is what is shown.
        assert asked(payer="周测试").startswith("**收款方：周测试" if question in ("一共付给周测试多少钱？", "周测试是谁？一共付给他多少钱？") else ("**付款方：周测试", "核对条件"))
    finally:
        case_database.release(cid)


@pytest.mark.parametrize("failure", ["InterruptException", "OutOfMemoryException"])
def test_a_failed_sum_cannot_keep_a_revoked_snapshot(two, client, desktop, monkeypatch, failure):  # noqa: F811
    import duckdb
    from app.services import canvas_pairs
    grant = register(desktop, binding(client, {"case_id": two, "analysis_revision": analysis_snapshot.revision(two)}))
    question = "林合成付给周测试一共多少钱？"
    changed = False
    original = case_database.support_current

    def unavailable(*_):
        nonlocal changed
        changed = True
        raise getattr(duckdb, failure)("synthetic")

    def request(name, args):
        return {"method": "tools/call", "grant": grant,
                "params": {"name": name, "question": question, "arguments": args}}

    send(desktop, request("case_db_summary", {"payer": "林合成", "payee": "丁测试"}))
    monkeypatch.setattr(case_database, "support_current", lambda value: not changed and original(value))
    monkeypatch.setattr(canvas_pairs, "plain", unavailable)
    send(desktop, request("case_db_answer", {"text": "[[R1]]"}), 409)
    assert changed
    changed = False
    # Reappearing files cannot revive the request that lost its authority.
    send(desktop, request("case_db_answer", {"text": "[[R1]]", "late": True}), 409)


def test_by_payer_and_payee_every_one_is_named(two):
    """Nobody can read a name from 2 个对方, least of all in the file made of it. The sums stay the same."""
    plain = asker(two)()
    assert "个对方" in plain
    for question in ("请把本案全部往来按付款方、收款方汇总，写成一份 Excel 文件，要有笔数和金额合计。", "第二页按付款方和收款方列表"):
        for given in ({}, {"by": "对方"}):
            text = asker(two, question)(**given)
            assert lines(text) and not any(re.search(r"\d+ 个(?:对方|账户)", side) for payer, payee, *_ in lines(text) for side in (payer, payee))
            assert sum(count for *_, count, _ in lines(text)) == 8
            assert sum(one[-1] for one in lines(text)) == sum(one[-1] for one in lines(plain))
    # Whom the most went to is told of each party as a whole, as before.
    most = re.search("收本方钱最多的：[^。；]*", asker(two)(by="对方"))
    assert most and most[0] in asker(two, "按付款方、收款方汇总")(by="对方")


def test_the_words_beside_a_file_keep_only_what_the_program_shows(two):
    holds = "文件已存好：往来.xlsx。\n\n| 付款方 | 收款方 | 笔数 | 金额 |\n| --- | --- | --- | --- |\n| 合计 |  | 17 | 637,300.00 |"
    words = "已按要求做好。\n\n| 工作表 | 数据行 | 合计 |\n| --- | --- | --- |\n| CNY | 12 笔 | 637,300.00 |\n\n共 17 笔，合计 637,300.00。\n其中 11 笔已确认。"
    said = canvas_answer.beside(asker(two).facts, holds, words)
    assert "已按要求做好。" in said and "共 17 笔，合计 637,300.00。" in said
    assert "12 笔" not in said and "数据行" not in said and "11 笔" not in said


@pytest.mark.parametrize("words, kept", [
    ("待认定 15 笔。", False), ("其中 15 笔待认定。", False), ("待认定两笔。", True), ("待认定三笔。", False), ("已确认两笔。", False),
    ("| 状态 | 笔数 |\n| --- | --- |\n| 待认定 | 15 笔 |", False),
    ("| 已确认笔数 | 待认定笔数 |\n| --- | --- |\n| 2 | 15 |", False), ("| 状态 | 笔数 |\n| --- | --- |\n| 待认定 | 2 笔 |", True), ("一共十七笔。", True), ("一共十八笔。", False),
    ("已确认 15 笔，待认定 2 笔。", True), ("**待认定** 15 笔。", False), ("每一笔都写了原件位置。", True), ("最后一笔在五月。", True), ("待认定一笔。", False),
    ("待判定 15 笔。", False), ("未确认 15 笔。", False), ("未定的有 15 笔。", False), ("还有 15 笔没有认定。", False), ("不确定的 15 笔。", False), ("待核实 15 笔。", False),
    ("待认定 1,200.00 元。", False), ("待认定 600,000.00 元。", False), ("已确认 37,300.00 元。", False), ("600,000.00 元尚未认定。", False),
    ("未确认 2 笔。", True), ("还有 2 笔没有认定。", True), ("待认定 37,300.00 元。", True), ("待认定 2 笔，37,300.00 元。", True), ("已经认定 15 笔，CNY 600,000.00。", True), ("其中 37,300.00 元未认定。", True)])
def test_a_right_number_under_the_wrong_name_is_dropped_as_well(words, kept):
    holds = "文件已存好：往来.xlsx。\n\n共 17 笔，已确认 15 笔 CNY 600,000.00，待认定 2 笔 CNY 37,300.00。"
    assert bool(canvas_answer._borne_out(words, holds)) is kept
