"""Subset membership and exact filters through the real canvas tool and Office transport."""
import pytest

from app import analysis_snapshot
from app.services import canvas_flows, canvas_kept
from test_agent_file_ways import export
from test_canvas_confirmed import reopen
from test_canvas_management import create_canvas
from test_canvas_query import PATH, binding, desktop, register as grant, send  # noqa: F401
from test_canvas_scoped_sources_104 import NINETY, TEN
from test_canvas_sums import load
from test_cross_source_support import register

LOCAL = ("6210000000000011", "测试林一")
MERCHANT = ("6230000000000024", "测试青石建材")
OTHER = ("6230000000000021", "测试远山贸易")


def ask(desktop, key, question, **given):
    def call(tool, arguments):
        return send(desktop, {"method": "tools/call", "grant": key, "params": {
            "name": "case_db_" + tool, "arguments": arguments, "question": question}})

    call("summary", given)
    answer = call("answer", {"text": "[[R1]]"})
    if "again" in answer:
        answer = call("answer", {"text": "[[R1]]"})
    return answer["content"][0]["text"]


@pytest.fixture
def book(client, make_case, database):
    cid = load(client, make_case, [
        (LOCAL, "2026-05-01 10:00:00", LOCAL, MERCHANT, "10.00", "CNY"),
        (LOCAL, "2026-05-04 11:00:00", LOCAL, OTHER, "20.00", "USD"),
        (LOCAL, "2026-05-09 14:00:00", LOCAL, OTHER, "30.00", "HKD")])
    reopen(database, cid)
    return binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})


def test_not_every_live_account_is_the_named_counterparty(book, desktop):
    question = "5月付给青石建材多少？"
    for account in (OTHER[0], "************0021", MERCHANT[0]):
        key = grant(desktop, book)
        try:
            result = ask(desktop, key, question, payer="本方", payee=account, when="5月")
            # The preface can say “以下是程序按问话原话查到的”. Read the
            # first actual result, including its amount and source detail.
            first = result.split("**", 3)
            assert "测试青石建材" in first[1] and "10.00" in first[2], result
            assert "20.00" not in first[2] and "30.00" not in first[2], result
            if account != MERCHANT[0]:
                assert result.startswith("注意：") and "读法不同" in first[0], result
        finally:
            send(desktop, {"method": "revoke", "grant": key})


@pytest.mark.parametrize(("phrase", "both"), [("五一那天", False), ("五一当天", False), ("五一期间", True)])
def test_one_holiday_day_is_distinct_from_the_whole_period(book, desktop, phrase, both):
    key = grant(desktop, book)
    try:
        result = ask(desktop, key, f"{phrase}付了多少？", when=phrase, payer="本方")
        assert "CNY 10.00" in result and ("20.00" in result) is both and "30.00" not in result, result
        item = export(desktop, key, f"把{phrase}的付款导出到 result.xlsx",
                      conditions={"payer": "本方", "when": phrase}, each=True)
        assert item["payment_count"] == item["count"] == (2 if both else 1)
        assert {tuple(r[5:7]) for r in item["rows"]} == ({("CNY", "10.00"), ("USD", "20.00")} if both else {("CNY", "10.00")})
    finally:
        send(desktop, {"method": "revoke", "grant": key})


@pytest.mark.parametrize(("phrase", "codes"), [
    ("人民币和美元", {"CNY", "USD"}), ("USD、EUR", {"USD"}), ("港币与人民币", {"CNY", "HKD"}),
    ("人民币、美元及港币", {"CNY", "USD", "HKD"}), ("人民币和RMB", {"CNY"}),
])
def test_all_and_only_the_named_currencies_enter_the_count(book, desktop, phrase, codes):
    expected = {("CNY", "10.00"), ("USD", "20.00"), ("HKD", "30.00")}
    key = grant(desktop, book)
    try:
        question = f"只看{phrase}的付款有几笔？"
        result = ask(desktop, key, question, payer="本方")
        assert f"共 {len(codes)} 笔" in result, result
        for code, amount in expected:
            assert (amount in result) is (code in codes), result
        item = export(desktop, key, f"只看{phrase}的付款，导出到 result.xlsx", conditions={"payer":"本方"}, each=True)
        assert item["count"] == item["payment_count"] == len(codes)
        assert {tuple(r[5:7]) for r in item["rows"]} == {r for r in expected if r[0] in codes}
        assert not any("范围待核" in word for word in (item["title"], *item["notes"]))
    finally:
        send(desktop, {"method": "revoke", "grant": key})


def test_two_drawings_control_the_first_sum_and_each_row_after_reopen(client, database, make_case, desktop):
    case = make_case("Two independent selections")
    ids = [int(register(client, case, (name, data))["rows"][2]["flow_id"])
           for name, data in (("a.csv", TEN), ("b.csv", NINETY))]
    second = create_canvas(client, case, "Second")
    for canvas, flow in zip((0, second), ids):
        assert client.post("/api/track", json={"case_id": case, "canvas_id": canvas, "flow_ids": [flow]}).json()["added"] == 1
    reopen(database, case)
    for canvas, name, amount, other in ((0, "a.csv", "10.00", "90.00"), (second, "b.csv", "90.00", "10.00")):
        key = grant(desktop, binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)}, canvas))
        try:
            question = "只算画布上的付款，一共几笔、多少钱？"
            content = ask(desktop, key, question, payer="本方")
            assert "当前画布" in content and f"共 1 笔，合计 CNY {amount}" in content and other not in content, content
            sql = send(desktop, {"method":"tools/call", "grant":key, "params":{
                "name":"case_db_query", "arguments":{"sql":"select sum(amount) from ledger_rows"}, "question":question}})
            assert "case_db_summary" in sql["content"][0]["text"] and "100.00" not in str(sql)
            result = export(desktop, key, "只把画布上的本方付款逐笔导出到 result.xlsx", conditions={"payer":"本方"}, each=True)
            assert result["count"] == result["payment_count"] == 1
            assert result["sums"][0][-3:] == ["CNY", "1", amount]
            [row] = result["rows"]
            assert row[6] == amount and name in row[9]
            assert client.delete("/api/graph", params={"case_id": case, "canvas_id": canvas}).is_success
            assert desktop.post(PATH, json={"method":"verify", "grant":key}).status_code == 409
        finally:
            send(desktop, {"method":"revoke", "grant":key})


@pytest.mark.parametrize("question", [
    "把付款导出到 画布上.xlsx", "把付款导出到 USD和HKD.xlsx",
    "摘要含“画布上的美元和人民币”的付款有几笔？", "人民币转出多少，美元收入多少？",
])
def test_a_name_or_two_independent_clauses_are_not_a_shared_filter(question):
    facts = canvas_flows.Facts()
    facts.ask(question)
    assert canvas_kept.requested_range(facts) == (False, (), "")
