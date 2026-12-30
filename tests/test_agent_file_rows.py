"""The records and sums a file of the Agent takes from the case, read by the program under the conditions of case_db_summary."""
import json
from decimal import Decimal

import pytest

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


def test_two_origin_names_cannot_move_the_boundary_between_a_file_and_sheet(client, desktop, make_case):
    import io
    from openpyxl import Workbook
    from app import analysis_snapshot, db
    from app.services import case_database, canvas_flows
    from test_automatic_table_import import complete, preview

    cid = make_case("Synthetic ambiguous file and sheet")
    labels = [("A.xlsx", "B.xlsx · C"), ("A.xlsx · B.xlsx", "C"),
              ("same.xlsx", "C"), ("same.xlsx", "C"), ("末；列.xlsx", "手工「标记」")]
    ids = []
    for i, (file, sheet) in enumerate(labels, 1):
        book, image = Workbook(), io.BytesIO()
        page = book.active
        page.title = sheet
        page.append(["交易流水号", "交易时间", "本方账号", "付款账号", "收款账号", "交易金额", "交易币种"])
        page.append([f"SYN-{i}", f"2026-04-0{i} 09:00:00", "SYN-A", "SYN-A", "SYN-B", "41.07", "CNY"])
        book.save(image)
        book.close()
        view = preview(client, cid, image.getvalue(), file)
        assert complete(client, cid, view)["stage"] == "done"
        [row] = db.q_raw("select record_no from import_records where case_id=? and source_id=? and disposition='imported'",
                         [cid, view["import_id"]])
        ids.append((view["import_id"], row["record_no"]))
    for office in (False, True):
        places = canvas_flows.located(cid, ids, for_office=office)
        assert len(set(places.values())) == len(ids), places
        for key in ids:
            assert canvas_flows.located(cid, [key], for_office=office) == {key: places[key]}
            assert key[0] not in places[key]
    grant = register(desktop, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}))
    try:
        rows = export(desktop, grant, conditions={})["rows"]
        assert {row[8]: row[9] for row in rows} == {f"SYN-{i}": places[key] for i, key in enumerate(ids, 1)}
        assert {row[6] for row in rows} == {"41.07"}
    finally:
        send(desktop, {"method": "revoke", "grant": grant})
        case_database.release(cid)


def test_a_reread_warning_is_visible_in_office_and_flow_answers(client, desktop, make_case):
    from app import analysis_snapshot, db
    from app.services import case_database, canvas_flows
    from test_automatic_table_import import complete, preview
    from test_reread_money_effects import _review

    cid = make_case("Synthetic held Office entry")
    raw = ("交易流水号,交易时间,本方账号,付款账号,收款账号,交易金额,交易币种\n"
           "SYN-401,2031-02-01 10:00:00,SYN-A,SYN-A,SYN-B,400.00,CNY\n"
           "SYN-402,2031-02-02 10:00:00,SYN-A,SYN-A,SYN-B,0.75,CNY\n")
    view = preview(client, cid, raw.encode())
    assert complete(client, cid, view)["stage"] == "done"
    [row] = db.q_raw("select id from flows where case_id=? and amount=400", [cid])
    for pending in (False, True, False):
        _review(cid, {row["id"]} if pending else set())
        grant = register(desktop, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}))
        try:
            reply = export(desktop, grant, conditions={})
            assert {(r[6], r[10]) for r in reply["rows"]} == {
                ("400.00", "待核" if pending else ""), ("0.75", "")}
            tool = canvas_flows.Flows(canvas_flows.Facts(), lambda *_: None)
            text = tool.read(case_database.snapshot(cid), {"order": "时间从早到晚"})
            [held] = [line for line in text.splitlines() if "400.00" in line and "第 2 行" in line]
            assert ("待核" in held) == pending
            assert ("重读" in text) == pending
            assert "和别的流水是否同一笔" not in text
        finally:
            send(desktop, {"method": "revoke", "grant": grant})
            case_database.release(cid)

def test_a_selected_payment_keeps_its_source_warning_in_a_return_pair(client, make_case):
    from app import db
    from app.services import case_database
    from test_canvas_sums import accepted, asker, csv_rows
    from test_reread_money_effects import _review

    own, other, last = ("6222000000000011", "钱乙"), ("6200000000000777", "周测试"), ("6200000000000999", "孙丙")
    for reverse in (False, True):
        case = make_case(f"Synthetic pair held on either side {int(reverse)}")
        rows = [{"交易流水号": f"SYN{n:06d}", "交易时间": f"2026-02-0{n} 09:00:00",
                 "本方账号": own[0], "本方户名": own[1], "付款账号": payer[0], "付款人名称": payer[1],
                 "收款账号": payee[0], "收款人名称": payee[1], "交易金额": "400.00", "交易币种": "CNY", "摘要": "往来款"}
                for n, payer, payee in ((1, own, other), (2, last, own))]
        accepted(client, case, [("two.csv", csv_rows(rows[::-1] if reverse else rows))], scope_bank=None)
        a, b = [row["id"] for row in db.q_raw("select id from flows where case_id=? order by trade_time", [case])]
        for disputed in (set(), {a}, {b}, {a, b}, set()):
            _review(case, disputed)
            try:
                for variant in ({}, {"party": "钱乙"}):
                    response = asker(case)(by="同额往返", **variant)
                    [pair] = [line for line in response.splitlines() if "400.00" in line]
                    assert ("待核" in pair) == bool(disputed), (disputed, pair)
                    assert "有 1 对" in response
            finally:
                case_database.release(case)


def test_flat_directory_and_archive_locators_cannot_look_like_a_standalone_book(client, make_case):
    import io
    from openpyxl import Workbook
    from app import db
    from app.services import canvas_flows
    from test_automatic_table_import import preview
    from test_folder_evidence import archive, complete, preview as folder

    case = make_case("Synthetic container identity")
    def workbook(n):
        book = Workbook()
        sheet = book.active
        sheet.title = "C"
        sheet.append(["交易流水号","交易时间","本方账号","付款账号","收款账号","交易金额","交易币种"])
        sheet.append([f"SYN-{n}",f"2026-04-0{n} 09:00:00","SYN-A","SYN-A","SYN-B","41.07","CNY"])
        out = io.BytesIO()
        book.save(out)
        book.close()
        return out.getvalue()

    ids = []
    for n in range(1, 7):
        if n == 1:
            view = preview(client, case, workbook(n), "same.xlsx")
        elif n in (2, 3):
            member = "same.xlsx" if n == 2 else "in/same.xlsx"
            view = folder(client, case, [(member, workbook(n))], scope_bank=None)
        elif n in (4, 6):
            view = preview(client, case, archive([("same.xlsx", workbook(n))]), "same.zip" if n == 4 else "目录原件.zip")
        else:
            data = ("交易流水号,交易时间,本方账号,付款账号,收款账号,交易金额,交易币种\n"
                    "SYN-5,2026-04-05 09:00:00,SYN-A,SYN-A,SYN-B,41.07,CNY\n").encode()
            view = preview(client, case, archive([("table.csv", data)]), "export.zip")
        assert complete(client, case, view)["stage"] == "done"
        [r] = db.q_raw("select record_no from import_records where case_id=? and source_id=? and disposition='imported'",
                       [case, view["import_id"]])
        ids.append((view["import_id"], r["record_no"]))
        for office in (False, True):
            rendered = canvas_flows.located(case, ids, for_office=office)
            assert len(set(rendered.values())) == len(ids), list(rendered.values())
            if n == 5:
                assert "table.csv" in rendered[ids[-1]]
            if n == 6:
                assert "目录原件.zip" in rendered[ids[-1]] and "same.xlsx" in rendered[ids[-1]]
                assert "目录原件内" not in rendered[ids[-1]]
            for key in ids:
                assert canvas_flows.located(case, [key], for_office=office) == {key: rendered[key]}
                assert key[0] not in rendered[key]


def test_a_changed_corroborating_source_rebuilds_agent_rows_in_the_same_revision(
        client, make_case, database, desktop, monkeypatch):
    from app.services import canvas_query
    from app import analysis_snapshot
    from app.services import case_database, canvas_flows, imports, upgrade_reread
    from test_cross_source_support import pair, cold_reopen
    from test_reread_money_effects import _warnings, _original_warning

    cid = make_case("Synthetic original support on a warm Agent connection")
    warned, helper = pair(client, cid, True)
    _warnings(cid, _original_warning(cid, warned, 2))
    fid = int(warned["rows"][2]["flow_id"])
    source = imports._path(helper["source_id"], ".xlsx")
    raw = source.read_bytes()
    damaged = bytes([raw[0] ^ 1]) + raw[1:]
    revision = analysis_snapshot.revision(cid)

    def collect(expected, store):
        assert analysis_snapshot.revision(cid) == revision
        assert (fid in upgrade_reread.disputed_payments(cid)) is expected
        snap = case_database.snapshot(cid, store=store)
        assert snap.has_reread_holds is expected
        msg = canvas_flows.Flows(canvas_flows.Facts(), lambda *_: None).read(snap, {"order": "时间从早到晚"})
        assert ("重读" in msg) is expected
        data = canvas_flows.Flows(canvas_flows.Facts(), lambda *_: None).rows(snap, {})
        [raw_row] = [r for r in data["rows"] if r[9] == "PUBLIC-2"]
        assert raw_row[7] == Decimal("40.21") and raw_row[-1] is expected
        grant = register(desktop, binding(client, {"case_id": cid, "analysis_revision": revision}))
        try:
            reply = export(desktop, grant, conditions={})
            [row] = [r for r in reply["rows"] if r[8] == "PUBLIC-2"]
            assert row[6] == "40.21" and ("待核" in row[10]) is expected
        finally:
            send(desktop, {"method": "revoke", "grant": grant})
        return snap

    try:
        scope = {"case_id": cid, "analysis_revision": revision}
        for store in ("memory", "file"):
            old = collect(False, store)
            with monkeypatch.context() as config:
                config.setattr(canvas_query, "EXPORT_BYTES", 1)
                outstanding = register(desktop, binding(client, scope))
                assert export(desktop, outstanding, conditions={})["more"]
            with pytest.raises(case_database.QueryError) as refused:
                with case_database.checked_read(old, "select flow_no from ledger_rows"):
                    source.write_bytes(damaged)
            assert refused.value.code == "snapshot_closed"
            export(desktop, outstanding, 409, next=True)
            changed = collect(True, store)
            assert changed is not old and old.closed
            source.write_bytes(raw)
            export(desktop, outstanding, 409, next=True)
            restored = collect(False, store)
            assert restored is not changed and changed.closed
            assert collect(False, store) is restored
        case_database.release(cid)
        cold_reopen(database)
        collect(False, "memory")
    finally:
        source.write_bytes(raw)
        case_database.release(cid)


def test_return_pair_and_final_agent_answer_recheck_the_other_carrier(client, make_case, desktop):
    from app import analysis_snapshot
    from app.services import case_database, imports
    from test_canvas_sums import asker
    from test_cross_source_support import csv_carrier, register as upload, posting, workbook_carrier
    from test_reread_money_effects import _original_warning, _warnings

    cid = make_case("Synthetic return with live helper")
    rows = [posting("PUBLIC-2", "2032-06-07 09:00:00", "40.21", "支", 交易余额="159.79"),
            posting("PUBLIC-3", "2032-06-07 09:00:08", "40.21", "收")]
    primary = upload(client, cid, csv_carrier(rows))
    helper = upload(client, cid, workbook_carrier(rows))
    _warnings(cid, _original_warning(cid, primary, 2))
    source = imports._path(helper["source_id"], ".xlsx")
    saved = source.read_bytes()
    owner = binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})
    grant = register(desktop, owner)

    def verify(pending):
        response = asker(cid)(by="同额往返")
        assert "有 1 对" in response
        [line] = [line for line in response.splitlines() if "40.21" in line]
        assert ("待核" in line) is pending

    try:
        verify(False)
        assert "有 1 对" in call(desktop, grant, "summary", by="同额往返")
        follow = register(desktop, {**owner, "generation": 2})
        source.write_bytes(b"!" + saved[1:])
        call(desktop, follow, "answer", 409, text="沿用上一条。", other=True)
        call(desktop, grant, "answer", 409, text="已核对。", other=True)
        verify(True)
        source.write_bytes(saved)
        verify(False)
        call(desktop, grant, "answer", 409, text="已核对。", other=True)
    finally:
        source.write_bytes(saved)
        case_database.release(cid)
