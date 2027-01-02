"""A displayable wall-clock spelling alone does not prove an hourly payment."""
import pytest

from app import analysis_snapshot, time_precision
from test_agent_file_ways import export
from test_answers_unknown_clock import BOOK, PROVED
from test_canvas_confirmed import reopen
from test_canvas_query import binding, desktop, register as grant, send  # noqa: F401
from test_cross_source_support import register


@pytest.mark.parametrize("cold", [False, True])
def test_only_zoned_midnights_enter_the_hourly_answer_and_every_export(
        client, database, desktop, make_case, cold):
    cid = make_case("Synthetic unqualified midnight")
    for name, text in (("written.csv", BOOK), ("offset.csv", PROVED)):
        register(client, cid, (name, text.encode()))
    if cold:
        reopen(database, cid)
    rows = database.q_raw("select id,trade_time,trade_time_utc,amount from flows where case_id=?", [cid])
    unzoned = {row["id"]: row["trade_time"] for row in rows if row["trade_time_utc"] is None}
    amounts = {r["id"]: str(r["amount"]) for r in rows}
    assert {amounts[k] for k in time_precision.day_only(cid, unzoned)} == {"1.00", "2.00"}
    assert {amounts[k] for k in time_precision.written_midnights(cid, unzoned)} == {"1.00"}
    question = "每天凌晨零点到一点付了多少？"
    given = {"payer": "本方", "clock_from": "00:00", "clock_to": "01:00"}
    owner = binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})
    key = grant(desktop, owner)

    def invoke(name, args):
        return send(desktop, {"method": "tools/call", "grant": key, "params": {
            "name": "case_db_" + name, "arguments": args, "question": question}})

    try:
        summary = invoke("summary", given)["content"][0]["text"]
        reply = invoke("answer", {"text": "[[R1]]"})
        if "again" in reply:
            reply = invoke("answer", {"text": "[[R1]]"})
        for text in (summary, reply["content"][0]["text"]):
            assert "共 2 笔，合计 CNY 11.00" in text and "另有 2 笔 CNY 3.00" in text
            assert "written.csv 第" not in text
    finally:
        send(desktop, {"method": "revoke", "grant": key})
    key = grant(desktop, owner)
    try:
        result = export(desktop, key, question + " 把本方付款导出到 result.xlsx", conditions=given, each=True)
        assert result["count"] == result["payment_count"] == 2
        assert result["sums"] == [["SYN-F", "SYN-G", "CNY", "2", "11.00"]]
        assert {tuple(row[5:7]) for row in result["rows"]} == {("CNY", "5.00"), ("CNY", "6.00")}
        assert all("offset.csv" in row[9] and row[0].endswith("00:00:00") for row in result["rows"])
        assert any("另有 2 笔 CNY 3.00" in note for note in result["notes"])
    finally:
        send(desktop, {"method": "revoke", "grant": key})
