"""The records and sums a file of the Agent takes from the case, read by the program under the conditions of case_db_summary."""
import json
from decimal import Decimal

from test_canvas_query import binding, call, desktop, register, send  # noqa: F401
from test_case_database_drill import books  # noqa: F401


def export(desktop, grant, status=200, **arguments):  # noqa: F811
    result = send(desktop, {"method": "tools/call", "grant": grant, "params": {"name": "case_db_export", "arguments": arguments}}, status)
    return json.loads(result["content"][0]["text"]) if status == 200 else None


def test_export_agrees_with_the_answer(books, client, desktop, monkeypatch):  # noqa: F811
    from app.services import canvas_query
    scope, _ = books
    grant = register(desktop, binding(client, scope))
    whole = export(desktop, grant, conditions={})
    assert whole["count"] == len(whole["rows"]) and not whole["more"] and whole["head"][-1] == "合计"
    totals = {}
    for row in whole["rows"]:
        assert len(row) == 11 and row[9]
        totals[row[5]] = totals.get(row[5], 0) + Decimal(row[6])
    sums = {}
    for line in whole["sums"]:
        sums[line[-3]] = sums.get(line[-3], 0) + Decimal(line[-1])
    assert totals == sums
    # The person is shown the same sums beside the file.
    shown = call(desktop, grant, "answer", text="已存。", other=True)
    assert all(format(Decimal(line[-1]), ",f") in shown for line in whole["sums"]) and "已存。" in shown

    monkeypatch.setattr(canvas_query, "EXPORT_BYTES", 1)
    first = export(desktop, grant, conditions={})
    rows = first["rows"]
    while first["more"]:
        first = export(desktop, grant, next=True)
        rows = rows + first["rows"]
    assert rows == whole["rows"]
    export(desktop, grant, 400, next=True)


def test_export_refuses_plainly(books, client, desktop):  # noqa: F811
    scope, _ = books
    owner = binding(client, scope)
    grant = register(desktop, owner)
    assert "没有查到" in export(desktop, grant, conditions={"payee": "SYN-NOBODY"})["refused"]
    assert "没有这个参数" in export(desktop, grant, conditions={"sql": "select 1"})["refused"]
    assert export(desktop, grant, conditions={"by": "同额往返"})["refused"]
    export(desktop, grant, 400, conditions=[])
    send(desktop, {"method": "revoke", "grant": grant})
    export(desktop, grant, 409, conditions={})


def test_export_of_a_changed_case_is_refused(books, client, desktop):  # noqa: F811
    from test_cross_source_support import withdraw
    scope, batch = books
    grant = register(desktop, binding(client, scope))
    export(desktop, grant, conditions={})
    assert withdraw(client, scope["case_id"], batch) == 200
    export(desktop, grant, 409, conditions={})


def test_a_change_to_a_file_is_not_answered_with_nothing_found():
    from app.services import canvas_answer, canvas_flows
    facts = canvas_flows.Facts(used=True, question="把 台账.docx 里的甲方改成乙方")
    assert canvas_answer.answer(facts, "", False) == canvas_answer.NOTHING
    assert canvas_answer.answer(facts, "文件已存好：借款合同.docx（12 KB）。", True) == "文件已存好：借款合同.docx（12 KB）。\n\n以上内容没有和本案流水核对，不能当作查账结果。"
