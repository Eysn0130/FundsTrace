"""The hours a question names are all searched, however the model cuts them. Synthetic books."""
import json

import pytest

from app import analysis_snapshot
from app.services import canvas_dates, case_database, case_database_review
from test_folder_evidence import accepted
from test_canvas_query import binding, desktop, register, send  # noqa: F401
from test_canvas_questions import SECOND_OWN, SECOND_PEERS, SECOND_ROWS
from test_event_import import csv_rows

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
    def ask(question, *searches, tool="case_db_summary", **said):
        grant = register(desktop, binding(client, books))

        def call(name, arguments):
            return send(desktop, {"method": "tools/call", "grant": grant, "params": {
                "name": name, "arguments": arguments, "question": question}})["content"][0]["text"]
        told = [call(tool, one) for one in searches]
        assert not any("核对条件" in one or "读不出" in one for one in told), told
        return call("case_db_answer", {"text": "[[R1]]"} | said)
    return ask


def results(shown):
    return [line for line in shown.splitlines() if line.startswith("**") and "本案本方账户" in line]


@pytest.mark.parametrize("search", [
    {"when": "22:00 到 23:59"}, {"clock_from": "22:00", "clock_to": "23:59"}, {"clock_from": "22:00"},
    {"clock_from": "00:00", "clock_to": "01:00"}, {"clock_from": "22:00", "clock_to": "00:30"}])
def test_the_hour_after_midnight_is_read_when_the_model_stops_before_it(answer, search):
    shown = answer(NIGHT, search)
    assert all(amount in shown for amount in FOUR), shown
    # One result, not a short one beside the whole.
    assert len(results(shown)) == 1 and "每天 22:00 至次日 01:00" in results(shown)[0] and "没有确认查全" not in shown


@pytest.mark.parametrize("question, searches", [
    (NIGHT, [{"when": "晚上十点以后到凌晨一点之间"}]),
    (NIGHT, [{"clock_from": "22:00", "clock_to": "23:59"}, {"clock_from": "00:00", "clock_to": "01:00"}]),
    (NIGHT, [{"clock_from": "21:00", "clock_to": "02:00"}]), (NIGHT, [{}]),
    ("晚上十点到凌晨一点转过钱吗？其中十一点以后有几笔？", [{"clock_from": "22:00", "clock_to": "01:00"}, {"clock_from": "23:00", "clock_to": "23:59"}]),
    ("早上八点到九点和晚上十点到凌晨一点各有几笔？", [{"clock_from": "08:00", "clock_to": "09:00"}, {"clock_from": "22:00", "clock_to": "01:00"}]),
    ("只看晚上十一点以后的", [{"clock_from": "23:00", "clock_to": "23:59"}]),
    ("十点到十一点有哪些？", [{"clock_from": "10:00", "clock_to": "11:00"}]), ("十点到十一点有哪些？", [{"clock_from": "22:00", "clock_to": "23:00"}]),
    ("5月5日晚上十点到凌晨一点有哪些？", [{"when": "5月5日", "clock_from": "22:00", "clock_to": "23:59"}, {"when": "5月6日", "clock_from": "00:00", "clock_to": "01:00"}]),
    ("除了晚上十点到凌晨一点，别的时间有哪些？", [{"clock_from": "01:01", "clock_to": "21:59"}]),
    ("晚上十点那笔是什么？", [{"clock_from": "22:00", "clock_to": "22:10"}])])
def test_hours_searched_in_full_are_left_as_they_are(answer, question, searches):
    shown = answer(question, *searches)
    assert len(results(shown)) + shown.count("没有查到流水：") == len(searches), shown
    assert "没有确认查全" not in shown


def test_of_two_stretches_the_one_not_searched_is_read(answer):
    shown = answer("早上八点到九点和晚上十点到凌晨一点各有几笔？", {"clock_from": "08:00", "clock_to": "09:00"})
    assert len(results(shown)) == 2 and all(amount in shown for amount in FOUR)


def test_the_conditions_of_the_search_are_kept(answer):
    shown = answer("晚上十点到凌晨一点给测试周二转过多少？", {"payer": "本方", "payee": "测试周二", "clock_from": "22:00", "clock_to": "23:59"})
    assert all(one in shown for one in ("5,000.00", "3,000.00", "450.75")) and "600.00" not in shown
    assert len(results(shown)) == 1


@pytest.mark.parametrize("searches", [
    [{"when": "5月5日", "clock_from": "22:00", "clock_to": "23:59"}], [{"when": "5月5日"}],
    [{"when": "5月6日", "clock_from": "00:00", "clock_to": "00:10"}]])
def test_the_night_of_a_day_runs_into_the_next(answer, searches):
    shown = answer("5月5日晚上十点到凌晨一点转过钱吗？", *searches)
    assert "3,000.00" in shown and "没有确认查全" not in shown, shown


def test_a_free_query_does_not_say_which_hours_it_searched(answer):
    sql = "select flow_no from ledger_rows where strftime(\"time\",'%H:%M')>='22:00'"
    assert all(amount in answer(NIGHT, {"sql": sql}, tool="case_db_query") for amount in FOUR)


def test_hours_left_out_are_read_beside_other_work(answer):
    shown = answer(NIGHT, {"clock_from": "22:00", "clock_to": "23:59"}, text="已经提醒。", other=True)
    assert all(amount in shown for amount in FOUR) and "已经提醒。" in shown


def test_hours_there_was_no_time_to_read_are_named(answer):
    shown = answer(NIGHT, {"clock_from": "22:00", "clock_to": "23:59"}, late=True)
    assert "3,000.00" not in shown and "22:00 至次日 01:00 没有确认查全，以上结果可能不全。" in shown


def test_a_reading_that_fails_leaves_the_answer_marked(answer, monkeypatch):
    from app.services import canvas_query
    monkeypatch.setattr(canvas_query.canvas_hours, "conditions", lambda one, way: [{"when": "上个月"}])
    assert "没有确认查全" in answer(NIGHT, {"clock_from": "22:00", "clock_to": "23:59"})


@pytest.mark.parametrize("stop, more, marked", [("23:59", "", True), ("01:00", "", False), ("01:00", "，早上八点到九点的另做一张", False)])
def test_a_file_says_which_hours_it_lacks(books, client, desktop, stop, more, marked):  # noqa: F811
    grant = register(desktop, binding(client, books))
    made = json.loads(send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": case_database_review.EXPORT_TOOL, "arguments": {"conditions": {"clock_from": "22:00", "clock_to": stop}},
        "question": "把晚上十点到凌晨一点的流水导出成 Excel" + more}})["content"][0]["text"])
    assert made["count"] == (3 if marked else 4), made
    assert any("没有确认查全，本表可能不全" in one for one in made["notes"]) is marked


@pytest.mark.parametrize("question, found", [
    (NIGHT, [[("22:00", "01:00")]]), ("晚上10点以后、凌晨1点以前", [[("22:00", "23:59")], [("00:00", "01:00")]]),
    ("介于晚上10点和凌晨1点之间", [[("22:00", "01:00")]]), ("晚上10点多，到凌晨1点左右", [[("22:00", "01:00")]]),
    ("昨晚10点到1点", [[("22:00", "01:00")]]), ("晚上十点到次日两点", [[("22:00", "02:00")]]), ("每晚10点到2点", [[("22:00", "02:00")]]),
    ("3月5日22：00到3月6日01：00", [[("22:00", "01:00")]]), ("3月31日晚上10点到4月1日凌晨1点", [[("22:00", "01:00")]]),
    ("10点到11点", [[("10:00", "11:00"), ("22:00", "23:00")]]), ("他是不是晚上10点到凌晨1点转过钱", [[("22:00", "01:00")]]),
    ("晚上10点到凌晨1点，不算工资", [[("22:00", "01:00")]]), ("晚上10点到凌晨1点以外的", []), ("晚上12点以后", []),
    ("4月1日到4月15日", []), ("说得详细一点", []), ("超过三万的收款有哪几笔？", []), ("3月5日8:00到3月9日10:00", [])])
def test_the_hours_of_a_question(question, found):
    assert canvas_dates.hours(question) == found
