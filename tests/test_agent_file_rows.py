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


def test_equal_payments_in_distinct_sheets_keep_their_exact_source(client, desktop, make_case):  # noqa: F811
    import io
    from openpyxl import Workbook
    from app import analysis_snapshot
    from app.services import case_database, canvas_flows
    from test_automatic_table_import import complete, preview

    cid = make_case("Synthetic location twins")
    book, image = Workbook(), io.BytesIO()
    originals = {f"SYN-{i}": name for i, name in enumerate(
        ("南\x60区", "南'区", "南%60区", "南|区", "南¦区", "南<区", "南＜区"), 1)}
    for number, (trade, sheet) in enumerate(originals.items(), 1):
        page = book.active if number == 1 else book.create_sheet()
        page.title = sheet
        page.append(["交易流水号", "交易时间", "本方账号", "付款账号", "收款账号", "交易金额", "交易币种"])
        page.append([trade, f"2026-03-0{number} 09:00:00", "SYN-A", "SYN-A", "SYN-B", "41.07", "CNY"])
    book.save(image)
    done = complete(client, cid, preview(client, cid, image.getvalue(), "双表.xlsx"))
    assert done["stage"] == "done", done
    scope = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    grant = register(desktop, binding(client, scope))
    try:
        reply = export(desktop, grant, conditions={})
        assert reply["count"] == len(reply["rows"]) == len(originals)
        assert [(row[5], Decimal(row[6])) for row in reply["rows"]] == [("CNY", Decimal("41.07"))] * len(originals)
        assert {row[8]: row[9] for row in reply["rows"]} == {
            trade: f"双表.xlsx · {sheet} 第 2 行" for trade, sheet in originals.items()}
        tool = canvas_flows.Flows(canvas_flows.Facts(), lambda *_: None)
        text = tool.read(case_database.snapshot(cid), {"order": "时间从早到晚"})
        lines = [line.split(" | ")[-1] for line in text.splitlines() if "双表.xlsx" in line]
        assert len(set(lines)) == len(originals) and all(not set("\x60<|").intersection(label.rstrip("| ")) for label in lines)
    finally:
        send(desktop, {"method": "revoke", "grant": grant})
        case_database.release(cid)
