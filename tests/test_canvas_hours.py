"""The hours a question names are all searched, however the model cuts them. Synthetic books."""
import json

import pytest

from app import analysis_snapshot
from app.services import canvas_answer, canvas_dates, case_database, case_database_review
from test_folder_evidence import accepted
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import SECOND_OWN, SECOND_PEERS, SECOND_QUESTIONS, SECOND_ROWS, book, judge
from test_event_import import csv_rows

WHOLE = {"clock_from": "22:00", "clock_to": "01:00"}
CUT = {"clock_from": "22:00", "clock_to": "23:59"}
NAMED = "问到的每天 22:00 至次日 01:00 没有确认查全，以上结果可能不全。"
NIGHT = "晚上十点以后到凌晨一点之间转过钱吗？"
FOUR = ["5,000.00", "3,000.00", "600.00", "450.75"]


@pytest.fixture
def books(client, make_case):
    cid, files = make_case("Synthetic hours"), {}
    rows = [(own, when, way, peer, amount, currency, summary) for _, own, when, way, peer, amount, currency, summary in SECOND_ROWS]
    for number, (own, when, way, peer, amount, currency, summary) in enumerate(rows, 1):
        payer, payee = (SECOND_OWN[own], SECOND_PEERS[peer]) if way == "出" else (SECOND_PEERS[peer], SECOND_OWN[own])
        files.setdefault(own + ".csv", []).append({
            "交易流水号": f"SYN{number:04}", "交易时间": when, "本方账号": SECOND_OWN[own][0], "本方户名": SECOND_OWN[own][1],
            "付款账号": payer[0], "付款人名称": payer[1], "收款账号": payee[0], "收款人名称": payee[1],
            "交易金额": amount, "交易币种": currency, "摘要": summary})
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    yield {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    case_database.release(cid)


@pytest.fixture
def answer(books, client, desktop):  # noqa: F811
    def ask(question, *searches, tool="case_db_summary", again=None, **said):
        """`again`: what is searched when the model is sent back, or None where it must not be."""
        grant = register(desktop, binding(client, books))

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {
                "name": name, "arguments": arguments, "question": question}})
        def search(name, arguments):
            told = call(name, arguments)["content"][0]["text"]
            if told.startswith("核对条件"):  # Asked back once, and meant.
                told = call(name, arguments)["content"][0]["text"]
            assert "核对条件" not in told and "读不出" not in told, told
        for one in searches:
            search(tool, one)
        shown = call("case_db_answer", {"text": "[[R1]]"} | said)
        assert ("again" in shown) is (again is not None), shown
        if again is not None:
            assert shown["content"][0]["text"] == "" and "从头再查一次" in shown["again"]
            for one in again:
                search("case_db_summary", one)
            shown = call("case_db_answer", {"text": "[[R1]]"} | said)
            assert "again" not in shown
        return shown["content"][0]["text"]
    return ask


def results(shown):
    return [line for line in shown.splitlines() if line.startswith("**") and "本案本方账户" in line]


@pytest.mark.parametrize("search", [
    {"when": "22:00 到 23:59"}, CUT, {"clock_from": "22:00"}, {"clock_from": "00:00", "clock_to": "01:00"}, {"clock_from": "22:00", "clock_to": "00:30"}])
def test_the_model_is_sent_back_when_it_stops_before_midnight(answer, search):
    shown = answer(NIGHT, search, again=[WHOLE])
    assert not judged(shown) and len(results(shown)) == 1 and "没有确认查全" not in shown, shown
    # Whatever it does then, the program searches what is still missing. Where there is no time for that, it is named.
    for again in ([], [search], [{**CUT, "payer": "本方"}]):
        shown = answer(NIGHT, search, again=again)
        assert not judged(shown) and len(results(shown)) == 1 and "没有确认查全" not in shown, shown
    assert NAMED in answer(NIGHT, search, late=True)


def judged(shown):
    rows, _, _ = book("second")
    return judge("q22", shown, next(one[2] for one in SECOND_QUESTIONS if one[0] == "q22"), rows)


@pytest.mark.parametrize("cut", [True, False])
@pytest.mark.parametrize("searches", [
    [{}], [{"payer": "本方"}], [{"payer": "本方"}, {"payee": "本方"}], [{"payee": "本方"}, {"payer": "本方"}], [{"payer": "本方", "order": "时间从早到晚"}]])
def test_the_shown_answer_has_each_payment_once_and_the_whole_sum(answer, searches, cut):
    whole = [{**one, **WHOLE} for one in searches]
    shown = answer(NIGHT, *({**one, **CUT} for one in searches), again=whole) if cut else answer(NIGHT, *whole)
    assert not judged(shown), shown
    assert [shown.count(f"| SYN{number:04} |") for number in (3, 8, 14, 22)] == [1] * 4
    assert shown.count("| CNY | 4 | 9,050.75 |") == 1 and "6,050.75" not in shown
    # The judge takes the sum either way round, and no other.
    assert not judged(shown.replace("合计 CNY 9,050.75", "合计 9,050.75 CNY"))
    assert judged(shown.replace("9,050.75", "9,050.76")) and judged(shown.replace("9,050.75", "6,050.75")) and judged(shown.replace("3,000.00", ""))


def test_a_full_search_after_a_short_one_takes_its_place(answer):
    question = "晚上十点到凌晨一点谁收到的钱最多？"
    for shown in (answer(question, {**CUT, "by": "对方"}, {**WHOLE, "by": "对方"}), answer(question, {**CUT, "by": "对方"}, again=[{**WHOLE, "by": "对方"}])):
        assert "8,450.75" in shown and "5,450.75" not in shown and shown.count("收到最多的是") == 1, shown


@pytest.mark.parametrize("question, searches", [
    (NIGHT, [{"when": "晚上十点以后到凌晨一点之间"}]),
    (NIGHT, [{"clock_from": "22:00", "clock_to": "23:59"}, {"clock_from": "00:00", "clock_to": "01:00"}]),
    ("晚上十点到凌晨一点转过钱吗？其中十一点以后有几笔？", [{"clock_from": "22:00", "clock_to": "01:00"}, {"clock_from": "23:00", "clock_to": "23:59"}]),
    ("早上八点到九点和晚上十点到凌晨一点各有几笔？", [{"clock_from": "08:00", "clock_to": "09:00"}, {"clock_from": "22:00", "clock_to": "01:00"}]),
    ("只看晚上十一点以后的", [{"clock_from": "23:00", "clock_to": "23:59"}]),
    ("十点到十一点有哪些？", [{"clock_from": "10:00", "clock_to": "11:00"}]), ("十点到十一点有哪些？", [{"clock_from": "22:00", "clock_to": "23:00"}]),
    ("5月5日晚上十点到凌晨一点有哪些？", [{"when": "5月5日", "clock_from": "22:00", "clock_to": "23:59"}, {"when": "5月6日", "clock_from": "00:00", "clock_to": "01:00"}]),
    ("5月晚上十点到凌晨一点转过钱吗？", [{**CUT, "when": "5月"}, {"when": "5月", "clock_from": "00:00", "clock_to": "01:00"}]),
    ("四月到六月晚上十点到凌晨一点给测试周二转过多少？", [{**CUT, "when": "4月到6月", "payee": "测试周二"}, {"when": "4月到6月", "clock_from": "00:00", "clock_to": "01:00", "payee": "测试周二"}]),
    ("晚上十点到凌晨一点给测试周二和测试吴三各转过多少？", [{**WHOLE, "payee": "测试周二"}, {**WHOLE, "payee": "测试吴三"}]),
    ("除了晚上十点到凌晨一点，别的时间有哪些？", [{"clock_from": "01:01", "clock_to": "21:59"}]),
    ("晚上十点那笔是什么？", [{"clock_from": "22:00", "clock_to": "22:10"}])])
def test_hours_searched_in_full_are_left_as_they_are(answer, question, searches):
    shown = answer(question, *searches)
    # Two halves of one night may give way to the whole of it.
    assert 1 <= len(results(shown)) + shown.count("没有查到流水：") <= len(searches), shown
    assert "没有确认查全" not in shown


def test_hours_beside_the_named_ones_are_sent_back(answer):
    shown = answer(NIGHT, {"clock_from": "21:00", "clock_to": "02:00"}, again=[WHOLE])
    assert not judged(shown) and len(results(shown)) == 1


TWO = "早上八点到九点给测试周二转过多少，晚上十点到凌晨一点给测试吴三转过多少？"
EARLY = {"clock_from": "08:00", "clock_to": "09:00", "payee": "测试周二"}


def test_a_stretch_never_searched_is_not_answered_with_another_persons(answer):
    shown = answer(TWO, EARLY, again=[EARLY, {**WHOLE, "payee": "测试吴三"}])
    assert "600.00" in shown and "450.75" not in shown and "没有确认查全" not in shown
    shown = answer(TWO, EARLY, again=[EARLY])
    assert "600.00" in shown and NAMED not in shown and "450.75" not in shown


def test_one_of_two_people_searched_short_is_seen(answer):
    question = "晚上十点到凌晨一点给测试周二和测试吴三各转过多少？"
    both = [{**WHOLE, "payee": one} for one in ("测试周二", "测试吴三")]
    shown = answer(question, both[1], {**CUT, "payee": "测试周二"}, again=both)
    assert "8,450.75" in shown and "5,450.75" not in shown and "600.00" in shown and len(results(shown)) == 2


@pytest.mark.parametrize("question, other, amount", [
    ("他一共收了多少？晚上十点到凌晨一点付出多少？", {"payee": "本方"}, "214,850.00"), ("五月份收了多少钱？晚上十点到凌晨一点转过钱吗？", {"payee": "本方", "when": "五月"}, "20,600.00")])
def test_what_was_not_cut_short_stays_when_the_model_is_sent_back(answer, question, other, amount):
    for again in ([{**WHOLE, "payer": "本方"}], [other, {**WHOLE, "payer": "本方"}]):
        shown = answer(question, other, {**CUT, "payer": "本方"}, again=again)
        assert amount in shown and "9,050.75" in shown and "6,050.75" not in shown and len(results(shown)) >= 2 and "没有确认查全" not in shown, shown
    shown = answer(question, other, {**CUT, "payer": "本方"}, again=[])
    assert amount in shown and "6,050.75" not in shown.split(canvas_answer.OTHER)[0] and "没有确认查全" not in shown, shown


def test_a_person_left_out_the_second_time_is_not_lost(answer):
    shown = answer("晚上十点到凌晨一点给测试周二和测试吴三各转过多少？", {**CUT, "payee": "测试周二"}, {**CUT, "payee": "测试吴三"}, again=[{**WHOLE, "payee": "测试周二"}])
    assert "600.00" in shown and NAMED in shown


BOTH = "4月和5月晚上十点到凌晨一点各付出几笔？"
LARGE = "三千元以上的付出，晚上十点到凌晨一点有几笔？"


@pytest.mark.parametrize("question, cut, again, sums", [
    (BOTH, [{"when": "4月"}, {"when": "5月"}], [{"when": "4月"}], ("5,000.00", "3,000.00")), (BOTH, [{"when": "4月"}, {"when": "5月"}], [{"when": "4月"}, {"when": "5月"}], ("5,000.00", "3,000.00")),
    (BOTH, [{"when": "4月"}, {"when": "5月"}], [{"when": "4月到5月"}], ("5,000.00", "3,000.00")),
    ("5月5日和5月6日晚上十点到凌晨一点各付出几笔？", [{"when": "5月5日"}, {"when": "5月6日"}], [{"when": "5月6日"}], ("3,000.00",)),
    ("5月5日和5月6日晚上十点到凌晨一点各付出几笔？", [{"when": "5月5日"}, {"when": "5月6日"}], [{"when": "5月5日到5月6日"}], ("3,000.00",)),
    ("5月5日晚上十点到凌晨一点付出几笔？", [{"when": "5月5日"}], [{}], ("3,000.00",)),
    (LARGE, [{"at_least": "3000"}], [{}], ("8,000.00",)), (LARGE, [{"at_least": "3000"}], [{"at_least": "3000"}], ("8,000.00",))])
def test_the_second_round_keeps_the_days_and_conditions_of_the_first(answer, question, cut, again, sums):
    """What the model leaves out of them the second time, the program searches."""
    shown = answer(question, *({**CUT, "payer": "本方", **one} for one in cut), again=[{**WHOLE, "payer": "本方", **one} for one in again])
    first = shown.split(canvas_answer.OTHER)[0]
    assert NAMED not in shown and "9,050.75" not in first and all(one in first for one in sums), shown


@pytest.mark.parametrize("more, part", [
    ("其中零点以后有几笔？", {"clock_from": "00:00", "clock_to": "01:00"}), ("其中十一点的有几笔？", {"clock_from": "23:00", "clock_to": "23:59"}),
    ("半夜十二点以前几笔？", CUT)])
def test_a_part_the_question_asks_for_is_shown(answer, more, part):
    for searches in ([WHOLE, part], [part, WHOLE]):
        shown = answer("晚上十点到凌晨一点转过钱吗？" + more, *searches)
        assert len(results(shown)) + shown.count("没有查到流水：") == 2 and "没有确认查全" not in shown, shown


def test_a_search_without_hours_is_not_held_to_a_stretch_searched_whole(answer):
    shown = answer("5月6日收了多少？晚上十点到凌晨一点付了多少？", {"when": "5月6日", "payee": "本方"}, {**WHOLE, "payer": "本方"})
    shown = shown.split("这里没有用上。\n\n")[-1]  # What the program alone read is said before.
    assert "没有确认查全" not in shown and shown.count("时间：2026-05-06") + shown.count("2026-05-06 每晚 22:00") == 2 and "9,050.75" not in shown


@pytest.mark.parametrize("searches", [
    [{**CUT, "when": "5月5日"}], [{"when": "5月5日"}], [{"when": "5月6日", "clock_from": "00:00", "clock_to": "00:10"}],
    [{**CUT, "when": "5月5日"}, {"when": "5月5日", "clock_from": "00:00", "clock_to": "01:00"}]])
def test_the_night_of_a_day_runs_into_the_next(answer, searches):
    question = "5月5日晚上十点到凌晨一点转过钱吗？"
    shown = answer(question, *searches, again=[{**WHOLE, "when": "5月5日"}])
    assert "3,000.00" in shown and shown.count("| SYN0008 |") == 1 and "没有确认查全" not in shown, shown
    shown = answer(question, *searches, again=[])
    assert "3,000.00" in shown and NAMED not in shown, shown


def test_a_free_query_does_not_say_which_hours_it_searched(answer):
    sql = "select flow_no from ledger_rows where amount>1000 and strftime(\"time\",'%H:%M')>='22:00'"
    question = "晚上十点以后到凌晨一点之间超过一千的付款有哪些？"
    shown = answer(question, {"sql": sql}, tool="case_db_query", again=[{**WHOLE, "payer": "本方", "over": "1000"}])
    assert "5,000.00" in shown and "3,000.00" in shown and "600.00" not in shown and "没有确认查全" not in shown
    shown = answer(question, {"sql": sql}, tool="case_db_query", again=[])
    assert "5,000.00" in shown and "3,000.00" in shown and "600.00" not in shown and "450.75" not in shown and NAMED not in shown, shown


def test_what_the_model_said_before_it_was_sent_back_is_not_shown(answer):
    shown = answer(NIGHT, CUT, again=[WHOLE], text="已经提醒。", other=True)
    assert all(amount in shown for amount in FOUR) and "已经提醒。" in shown


def test_hours_there_was_no_time_to_search_are_named(answer):
    shown = answer(NIGHT, CUT, late=True)
    assert "3,000.00" not in shown and NAMED in shown


def test_what_is_left_out_beside_the_hours_does_not_hide_them(answer):
    question = "晚上十点到凌晨一点不含工资的有哪些？"
    for again in ([], [WHOLE]):
        shown = answer(question, CUT, again=again)
        assert "3,000.00" in shown and shown.startswith("注意：") and "不含工资" in shown.splitlines()[0], shown


@pytest.mark.parametrize("stop, more, marked", [("23:59", "", True), ("01:00", "", False), ("01:00", "，早上八点到九点的另做一张", False)])
def test_a_file_says_which_hours_it_lacks(books, client, desktop, stop, more, marked):  # noqa: F811
    grant = register(desktop, binding(client, books))
    made = json.loads(send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": case_database_review.EXPORT_TOOL, "arguments": {"conditions": {"clock_from": "22:00", "clock_to": stop}},
        "question": "把晚上十点到凌晨一点的流水导出成 Excel" + more}})["content"][0]["text"])
    assert made["count"] == (3 if marked else 4), made
    assert any("没有确认查全，本表可能不全" in one for one in made["notes"]) is marked


@pytest.mark.parametrize("question, found", [
    (NIGHT, [[("22:00", "01:00")]]), ("晚上10点以后、凌晨1点以前", [[("22:00", "01:00")]]), ("晚上十点以后到第二天早上六点之间", [[("22:00", "06:00")]]), ("晚上十点以后一直到第二天早上六点", [[("22:00", "06:00")]]),
    ("周二三到五点", [[("03:00", "05:00"), ("15:00", "17:00")]]), ("半夜十点以后", [[("22:00", "23:59")]]),
    ("介于晚上10点和凌晨1点之间", [[("22:00", "01:00")]]), ("晚上10点多，到凌晨1点左右", [[("22:00", "01:00")]]),
    ("昨晚10点到1点", [[("22:00", "01:00")]]), ("晚上十点到次日两点", [[("22:00", "02:00")]]), ("每晚10点到2点", [[("22:00", "02:00")]]),
    ("3月5日22：00到3月6日01：00", [[("22:00", "01:00")]]), ("3月31日晚上10点到4月1日凌晨1点", [[("22:00", "01:00")]]),
    ("10点到11点", [[("10:00", "11:00"), ("22:00", "23:00")]]), ("他是不是晚上10点到凌晨1点转过钱", [[("22:00", "01:00")]]),
    ("晚上10点到凌晨1点，不算工资", [[("22:00", "01:00")]]), ("晚上10点到凌晨1点不含工资的有哪些", [[("22:00", "01:00")]]), ("晚上10点到凌晨1点以外的", []), ("晚上10点到凌晨1点的不算", []), ("不在晚上10点到凌晨1点的", []), ("晚上12点以后", []), ("晚上十点到凌晨一点三千元以上", [[("22:00", "01:00")]]),
    ("晚上十点到凌晨一点五万以上", [[("22:00", "01:00")]]), ("晚上10点到凌晨1点30万以上", [[("22:00", "01:00")]]), ("晚上10点到凌晨1点3000元以上", [[("22:00", "01:00")]]),
    ("晚上十点到凌晨一点50笔", [[("22:00", "01:00")]]), ("晚上十点到凌晨一点半", [[("22:00", "01:30")]]), ("晚上十点到凌晨一点三十", [[("22:00", "01:30")]]),
    ("4月1日到4月15日", []), ("说得详细一点", []), ("超过三万的收款有哪几笔？", []), ("3月5日8:00到3月9日10:00", [])])
def test_the_hours_of_a_question(question, found):
    assert canvas_dates.hours(question) == found
