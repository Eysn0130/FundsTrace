"""A choice about the owner can remove payments even when their direction is known. Synthetic only."""
from datetime import datetime, timedelta
from decimal import Decimal
import io
import json

from openpyxl import Workbook
import pytest

from app import confirmed_totals, source_ledger, table_amount_sign as sign, table_import
from app.services import import_answers
from test_an_own_account_only_in_a_name import HEAD, NEXT, OWN, read as parse, rows
from test_canvas_confirmed import ask, reopen
from test_confirmed_totals import read, shown, workbook
from test_cross_source_support import withdraw
from test_folder_evidence import archive
from test_mirror_pending_groups import export_import
from test_owed_tables import OWN as HOLDER, PLAIN, _fields, _read, _split
from test_row_direction_answer import finished, settle, source
from test_signed_amount_direction import _import


def sheet_bytes(sheets):
    book, out = Workbook(), io.BytesIO()
    book.remove(book.active)
    for name, lines in sheets:
        page = book.create_sheet(name)
        for line in lines:
            page.append(line)
    book.save(out)
    return out.getvalue()


def cold(database, case):
    reopen(database, int(case))
    confirmed_totals._HELD.clear()
    source_ledger._ROW_DIRECTIONS.clear()


def receipt(client, case, src, raw):
    base = f"/api/v1/cases/{case}"
    job = read(client, f"{base}/imports/{src}")
    assert job["stage"] == "done" and job["result"]["source_id"] == src
    assert client.get(f"{base}/sources/{src}/file").raise_for_status().content == raw
    return job["result"]


def respond(client, database, case, src, path, row, value, *, status=200, field="account"):
    answer = client.post(f"/api/v1/cases/{case}/imports/{src}/answers", json={"answers": [
        {"member_path": path, "source_row": row, "field": field, "value": value}]})
    assert answer.status_code == status, answer.text
    if status == 200:
        assert answer.json()["started"]
        replacement = finished(client, database, case, answer.json()["import_id"])
        assert replacement != src
        cold(database, case)
        return replacement
    return answer.json()["error"]["code"]


def grouped(case, field, count, amount):
    """The grouping and its individual markers must use exactly the same open payments."""
    from app.services import canvas_sums, case_database

    snap = case_database.snapshot(int(case))
    try:
        state, parts, marked = canvas_sums.open_parts(snap, lambda known: {"selected": known}, lambda known: ())
        assert state == "settled" and parts["selected"] == {"CNY": (count, Decimal(amount))}
        assert len(marked) == count and {kind for _, kind in marked.values()} == {field}
    finally:
        case_database.release(int(case))


def all_surfaces(client, case, own, expected, incoming, outgoing, *, draw=True):
    """One currency, no folds. The ordinary total must remain the sum of both parts."""
    base = f"/api/v1/cases/{case}"
    stats = read(client, base + "/stats")
    total = expected[0] + expected[2]
    gross = format(Decimal(expected[1]) + Decimal(expected[3]), ".2f")
    assert (stats["flows"], stats["amount_totals"]) == (total, [{"currency": "CNY", "amount": gross}])
    [listed] = [item for item in read(client, "/api/v1/cases", with_counts=True)["items"] if item["id"] == str(case)]
    page = read(client, base + "/flows")
    for item in (stats, listed, page):
        assert shown(item["certainty"]) == expected
    assert sum(bool(item.get("undecided")) for item in page["items"]) == expected[2]
    assert sum(bool(item.get("undecided")) for item in read(client, "/api/flows", case_id=case)["rows"]) == expected[2]
    accounts = read(client, "/api/account-registry", case_id=case, with_activity=True, page_size=100)["items"]
    for profile in (next(item for item in accounts if item["account"] == own),
                    read(client, "/api/account-registry/profile", case_id=case, account=own),
                    read(client, f"/api/accounts/{own}/profile", case_id=case)):
        assert shown(profile["certainty"]) == expected
        for which, amount in (("in", incoming), ("out", outgoing)):
            if amount is None:
                assert profile[which + "_cnt"] == 0
            else:
                assert shown(profile[which + "_certainty"]) == amount
    analysis = client.post("/api/analysis/run", json={"case_id": case, "params": {}}).raise_for_status().json()
    assert shown(analysis["source_snapshot"]["certainty"]) == expected
    if not draw:
        return
    report = client.post("/api/analysis/report", json={"case_id": case, "params": {}}).raise_for_status().text
    assert (f"已确认 {expected[0]} 笔　CNY {Decimal(expected[1]):,.2f}　另待认定 {expected[2]} 笔　"
            f"CNY {Decimal(expected[3]):,.2f}") in report
    ids = [int(item["id"]) for item in page["items"]]
    client.post("/api/track", json={"case_id": case, "flow_ids": ids}).raise_for_status()
    graph = read(client, "/api/graph", case_id=case)
    window = {"case_id": case, "canvas_id": 0, "start": "2025-01-01 00:00:00",
              "end": "2026-12-31 23:59:59", "until": "2026-12-31 23:59:59"}
    frame = client.post("/api/canvas/investigation/frame", json=window).raise_for_status().json()
    for picture in (graph, frame):
        node = next(node for node in picture["nodes"] if node["account"] == own)
        for which, amount in (("in", incoming), ("out", outgoing)):
            if amount and amount[2]:
                assert shown(node[which + "_certainty"]) == amount
    book = workbook(client, case)
    head, item = book["资金统计"]
    line = dict(zip(head, item))
    assert tuple(line[k] for k in ("已确认笔数", "已确认金额", "待认定笔数", "待认定金额", "交易笔数", "交易金额")) == (*expected, total, gross)
    head, *items = book["追踪流水"]
    assert sum(item[head.index("同笔认定")] == "待认定" for item in items) == expected[2]


def test_direction_is_not_a_statement(client, database, make_case):
    head, body = _split(PLAIN, received="贷方")
    *_, records, case = _read(client, make_case, [["供应商往来明细账"], [f"开户银行：中国银行  账号：{HOLDER}"]], head, body)
    case = int(case)
    [way] = [row for row, field in _fields(records).items() if field == "direction"]
    src = source(database, case)
    raw = client.get(f"/api/v1/cases/{case}/sources/{src}/file").raise_for_status().content
    batch = receipt(client, case, src, raw)["batch_id"]
    cold(database, case)
    initial = read(client, "/api/account-registry/profile", case_id=case, account=HOLDER)
    assert shown(initial["certainty"]) == (0, "0.00", 10, "2033.70")
    assert respond(client, database, case, src, "table.csv", way, "statement", status=409) == "answer_settled"
    src = settle(client, database, case, "in" if Decimal(PLAIN[way - 4][1]) > 0 else "out", row=way)
    cold(database, case)
    assert receipt(client, case, src, raw)["batch_id"] == batch
    [only] = source_ledger.open_questions(case)
    assert only["field"] == "account"
    rows = read(client, f"/api/v1/cases/{case}/imports/{src}/review", member_path="table.csv")["items"]
    [anchor] = [r["source_row"] for r in rows if "table_account" in r]
    assert anchor == 4
    assert {r["details"].get(sign.DIRECTION_ASKED_BY) for r in rows if r["source_row"] > anchor} == {str(anchor)}
    gross = (0, "0.00", 10, "2033.70")
    incoming, outgoing = (0, "0.00", 4, "1521.65"), (0, "0.00", 6, "512.05")
    all_surfaces(client, case, HOLDER, gross, incoming, outgoing)
    summary = read(client, f"/api/v1/cases/{case}/imports/{src}/report", member_path="table.csv")["summary"]
    assert shown(summary["in_certainty"]) == incoming and shown(summary["out_certainty"]) == outgoing
    assert summary["net_amount"] is None
    assert "待认定 10 笔 CNY 2,033.70" in ask(case, party=HOLDER)
    grouped(case, "account", 10, "2033.70")
    _, restored = export_import(client, case)
    cold(database, restored)
    all_surfaces(client, int(restored), HOLDER, gross, incoming, outgoing, draw=False)
    src = respond(client, database, case, src, "table.csv", anchor, "statement")
    assert receipt(client, case, src, raw)["batch_id"] == batch
    assert not source_ledger.open_questions(case)
    all_surfaces(client, case, HOLDER, (10, "2033.70", 0, "0.00"), (4, "1521.65", 0, "0.00"), (6, "512.05", 0, "0.00"), draw=False)
    src = respond(client, database, case, src, "table.csv", anchor, None)
    assert not import_answers.told(case, "account")
    all_surfaces(client, case, HOLDER, gross, incoming, outgoing, draw=False)
    src = respond(client, database, case, src, "table.csv", anchor, "dealings")
    assert receipt(client, case, src, raw)["batch_id"] == batch
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 0


def busy(n, extra, *, status=False):
    header = [*HEAD, "交易状态" if status else "交易币种"]
    first = datetime(2026, 1, 1, 10)
    lines = []
    balance = 1000
    for i in range(n + extra):
        balance += i + 1
        word = ("处理中" if i < n else "成功") if status else (f"UNK{i:02d}" if i < n else "CNY")
        lines.append([str(first + timedelta(days=i)), str(i + 1), "收", str(6010000000000000 + i), str(balance), word])
    return [header, *lines]


def test_fifty_other_questions_do_not_bound_the_search_or_grow_the_sample(monkeypatch):
    calls = 0
    original = table_import._question_cells

    def cells(row, candidates, *args, **kwargs):
        nonlocal calls
        if not kwargs.get("currency") and not args:
            calls += 1
        return original(row, candidates, *args, **kwargs)

    monkeypatch.setattr(table_import, "_question_cells", cells)
    for preceding in (49, 50, 51, 60):
        calls = 0
        plan, accounts, _ = parse(OWN + ".xlsx", [("明细", busy(preceding, 75))])
        assert accounts == [OWN] * (preceding + 75)
        questions = {item["source_row"]: json.loads(item["details"][sign.QUESTION])
                     for item in plan["records"] if sign.QUESTION in item["details"]}
        assert [q["field"] for q in questions.values()] == ["currency"] * preceding + ["account"]
        anchor = questions[preceding + 2]
        assert [c["raw"] for c in anchor["cells"] if c["role"] == "amount"] == [str(preceding + 1)]
        assert calls <= 6  # Bounded even when the first eligible row is beyond the old 50-row sample.


def test_filename_and_two_worksheet_names_are_distinct_owners():
    third = "6238000000000000666"
    members = [("五月", [HEAD, *rows()]), (NEXT, [HEAD, *rows(11)]), (third, [HEAD, *rows(21)])]
    for order in (members, members[::-1]):
        plan, _, questions = parse(OWN + ".xlsx", order)
        assert len(questions) == 3
        for item in plan["records"]:
            if sign.QUESTION not in item["details"]:
                continue
            place = item["member_path"], json.loads(item["details"][sign.QUESTION])["table"]
            answered = {"五月": OWN, NEXT: NEXT, third: third}[item["details"]["sheet"]]
            _, current, left = parse(OWN + ".xlsx", order, {place: "dealings"})
            assert sorted(current) == sorted(list({OWN, NEXT, third} - {answered}) * 6)
            assert len(left) == 2


def test_no_available_row_keeps_one_owner_control_beside_the_other_question(client, database, make_case):
    case = int(make_case("all occupied"))
    raw = sheet_bytes([("明细", busy(3, 0))])
    _, job = _import(client, case, OWN + ".xlsx", raw)
    src = job["result"]["source_id"]
    cold(database, case)
    path = "worksheets/0001"
    base = f"/api/v1/cases/{case}/imports/"
    review = read(client, base + src + "/review", member_path=path)["items"]
    [anchor] = [item["source_row"] for item in review if "table_account" in item]
    assert anchor == 2
    assert [json.loads(r["details"][sign.QUESTION])["field"] for r in review] == ["currency"] * 3
    assert sorted(q["field"] for q in source_ledger.open_questions(case)) == ["account", "currency", "currency", "currency"]
    note = source_ledger._question_note(case, int(review[0]["flow_id"]))
    assert "未能认定币种" in note and "未能认定本方账号" in note
    export = source_ledger.question_export_note(case)
    assert "3 条记录币种待判定" in export and "1 条记录本方账号待判定" in export
    assert respond(client, database, case, src, path, anchor + 1, "statement", status=409) == "answer_settled"
    assert respond(client, database, int(make_case("other")), src, path, anchor, "dealings", status=404) == "row_direction_source_missing"
    old = src
    src = respond(client, database, case, src, path, anchor, "statement")
    assert respond(client, database, case, old, path, anchor, "dealings", status=404) == "row_direction_source_missing"
    assert [q["field"] for q in source_ledger.open_questions(case)] == ["currency"] * 3
    assert read(client, f"/api/v1/cases/{case}/stats")["certainty"]["open"]["cnt"] == 3
    src = respond(client, database, case, src, path, anchor, "dealings")
    assert receipt(client, case, src, raw)["table_summary"]["accepted"] == 0
    src = respond(client, database, case, src, path, anchor, None)
    assert receipt(client, case, src, raw)["table_summary"]["accepted"] == 3
    assert [r["source_row"] for r in read(client, base + src + "/review", member_path=path)["items"]
            if "table_account" in r] == [anchor]
    _, restored = export_import(client, case)
    cold(database, restored)
    assert sorted(q["field"] for q in source_ledger.open_questions(int(restored))) == ["account", "currency", "currency", "currency"]
    packaged = source(database, int(restored))
    assert respond(client, database, int(restored), packaged, path, anchor, "dealings", status=404) == "row_direction_source_missing"


def test_zip_filename_answer_is_local_to_the_physical_workbook(client, database, make_case):
    """The same name in two ZIP directories is two originals. The currency stays open after a statement answer."""
    case = int(make_case("names reused within a ZIP"))
    name = OWN + ".xlsx"
    list1 = [("先列", [[*HEAD, "交易币种"], [*next(rows()), "未知"]]), ("后列", [HEAD, *rows(11)]),
             ("另户", [["账号：" + NEXT], HEAD, *rows(21)])]
    list2 = [("另一份", [HEAD, *rows(2)])]
    raw = archive([("甲/" + name, sheet_bytes(list1)), ("乙/" + name, sheet_bytes(list2))])
    _, job = _import(client, case, "statements.zip", raw)
    src = job["result"]["source_id"]
    cold(database, case)
    base = f"/api/v1/cases/{case}"
    first, second = "甲/" + name + "/worksheets/0002", "乙/" + name + "/worksheets/0001"

    def check(source_id, count, certainty, foreign, answers):
        stored = receipt(client, case, source_id, raw)
        assert stored["table_summary"]["accepted"] == count
        totals = read(client, base + "/stats")
        assert totals["flows"] == count
        assert {part["currency"]: part["amount"] for part in totals["amount_totals"]} == {
            "CNY": "1230.00" if count == 12 else "1845.00", **({"未知": "100.00"} if foreign else {})}
        confirmed, pending = (totals["certainty"][key] for key in ("confirmed", "open"))
        assert (confirmed["cnt"], pending["cnt"]) == (certainty, count - certainty)
        assert {item["currency"]: item["amount"] for item in pending["amount_totals"]} == {
            "CNY": "1230.00" if count - certainty == 13 else "615.00", **({"未知": "100.00"} if foreign else {})}
        assert [(item["member_path"], item["value"]) for item in import_answers.told(case, "account")] == answers
        for path in (first, second):
            page = read(client, base + f"/imports/{source_id}/review", member_path=path)
            choices = [(r["source_row"], r["table_account"]["value"]) for r in page["items"] if "table_account" in r]
            assert choices == [(2, dict(answers).get(path))]
        return stored

    check(src, 19, 6, True, [])
    src = respond(client, database, case, src, first, 2, "statement")
    check(src, 19, 12, True, [(first, "statement")])
    src = respond(client, database, case, src, first, 2, "dealings")
    check(src, 12, 6, False, [(first, "dealings")])
    _, restored = export_import(client, case)
    cold(database, restored)
    assert read(client, f"/api/v1/cases/{restored}/stats")["certainty"] == read(client, base + "/stats")["certainty"]
    assert [(item["member_path"], item["value"]) for item in import_answers.told(int(restored), "account")] == [(first, "dealings")]
    # The second member can hold the opposite answer on its own first sheet.
    src = respond(client, database, case, src, second, 2, "statement")
    assert shown(read(client, base + "/stats")["certainty"]) == (12, "1230.00", 0, "0.00")
    assert {(item["member_path"], item["value"]) for item in import_answers.told(case, "account")} == {
        (first, "dealings"), (second, "statement")}
    src = respond(client, database, case, src, first, 2, None)
    check(src, 19, 12, True, [(second, "statement")])
    src = respond(client, database, case, src, second, 2, None)
    current = check(src, 19, 6, True, [])
    assert withdraw(client, case, current) == 200
    assert read(client, base + "/stats")["flows"] == 0
    assert not import_answers.told(case, "account")


def test_one_independent_observation_supports_only_that_payment(client, database, make_case):
    from test_signed_amount_direction import _csv
    case = int(make_case("two statements, one independently supported row"))
    own = list(rows())
    _, first = _import(client, case, OWN + ".xlsx", sheet_bytes([("明细", [HEAD, *own])]))
    cold(database, case)
    base = f"/api/v1/cases/{case}"

    def state():
        return shown(read(client, base + "/stats")["certainty"])

    assert state() == (0, "0.00", 6, "615.00")
    # The explicit account and the original clock, amount, balance and peer independently identify the second payment.
    _, other = _import(client, case, "explicit.csv", _csv(["本方账号", *HEAD], [[OWN, *own[1]]]))
    cold(database, case)
    items = read(client, base + "/flows", granularity="observations")["items"]
    assert len(items) == 6
    [proved] = [r for r in items if r["amount"] == "101.00"]
    assert read(client, base + f"/flows/{proved['id']}/sources")["total"] == 2
    assert state() == (1, "101.00", 5, "514.00")
    grouped(case, "account", 5, "514.00")
    assert withdraw(client, case, other["result"]) == 200
    cold(database, case)
    assert state() == (0, "0.00", 6, "615.00")
    assert withdraw(client, case, first["result"]) == 200
    assert read(client, base + "/stats")["flows"] == 0


def test_old_workbook_answer_reread_and_return(client, database, make_case, monkeypatch):
    """A synthetic prior generation uses the frozen branch, including the earlier sheet that it wrongly left behind."""
    from app.services import upgrade_reread
    from test_printed_clock_118 import _before_hour_reading
    from test_upgrade_reread import review, status
    from test_api_v1 import poll

    case = int(make_case("replay a prior whole-file answer"))
    raw = sheet_bytes([("先列", [[*HEAD, "交易币种"], [*next(rows()), "未知"]]), ("后列", [HEAD, *rows(11)]),
                       ("另户", [["账号：" + NEXT], HEAD, *rows(21)])])
    with monkeypatch.context() as prior:
        _before_hour_reading(prior, version=35, generation=124)
        _, job = _import(client, case, OWN + ".xlsx", raw)
        src = respond(client, database, case, job["result"]["source_id"], "worksheets/0002", 2, "dealings")
    old = receipt(client, case, src, raw)
    assert old["table_summary"]["currency_totals"] == {"CNY": "615.00", "未知": "100.00"}
    assert old["readings"]["table_structure"] == "table-structure-reading-v35"
    assert upgrade_reread.run_pending()["reread"] == 1
    cold(database, case)
    # P5 must keep an old booking that would be lost. Confirm that disputed
    # original at the public entry before expecting the replacement receipt.
    [held] = status(client, case)["needs_review"]
    assert held["source_id"] == src and held["reason"] == "reread_loses_payments"
    assert source(database, case) == src
    assert receipt(client, case, src, raw) == old
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 7
    view, submission = review(client, case, src)
    assert view["table_summary"]["currency_totals"] == {"CNY": "615.00"}
    client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json=submission).raise_for_status()
    assert poll(client, case, view["import_id"])["stage"] == "done"
    cold(database, case)
    current = source(database, case)
    assert current != src
    assert receipt(client, case, current, raw)["table_summary"]["currency_totals"] == {"CNY": "615.00"}
    assert [a["value"] for a in import_answers.told(case, "account")] == ["dealings"]
    assert status(client, case)["needs_review"] == []
    assert upgrade_reread.run_pending()["reread"] == 0


def test_old_table_with_no_free_anchor_rereads_and_returns(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread
    from test_printed_clock_118 import _before_hour_reading
    from test_upgrade_reread import revert_current, status

    case = int(make_case("one-click return to original questions"))
    raw = sheet_bytes([("明细", busy(5, 0))])
    with monkeypatch.context() as prior:
        _before_hour_reading(prior, version=35, generation=124)
        _, job = _import(client, case, OWN + ".xlsx", raw)
    src = job["result"]["source_id"]
    old = receipt(client, case, src, raw)
    assert [q["field"] for q in source_ledger.open_questions(case)] == ["currency"] * 5
    assert old["readings"]["table_structure"] == "table-structure-reading-v35"
    assert upgrade_reread.run_pending()["reread"] == 1
    cold(database, case)
    current = source(database, case)
    assert current != src
    assert receipt(client, case, current, raw)["table_summary"]["currency_totals"] == old["table_summary"]["currency_totals"]
    assert sorted(q["field"] for q in source_ledger.open_questions(case)) == ["account", *(["currency"] * 5)]
    assert status(client, case)["revert_available"]
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    cold(database, case)
    assert source(database, case) == src
    assert receipt(client, case, src, raw) == old
    assert [q["field"] for q in source_ledger.open_questions(case)] == ["currency"] * 5
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 5
    assert upgrade_reread.run_pending()["reread"] == 0


def test_fifty_status_questions_and_a_scale_leave_the_next_free_owner_slot():
    from app import table_question_scope as scope
    from test_unit_written_beside_the_table import HEAD as scaled, _rows

    header, *lines = busy(50, 2, status=True)
    # No balance can answer whether the pending transfers completed.
    pending = [[*header[:-2], header[-1]], *[[*line[:-2], line[-1]] for line in lines]]
    plan, _, _ = parse(OWN + ".xlsx", [("未说明", pending), ("已说明", [["单位：万元"], scaled, *_rows()])])
    records = [r for r in plan["records"] if r["member_path"] == "worksheets/0001"]
    assert len(records) == 52
    answers = [(r["source_row"], json.loads(r["details"][sign.QUESTION])["field"]) for r in records if sign.QUESTION in r["details"]]
    assert answers == [(number, "status") for number in range(2, 52)] + [(52, "unit"), (53, "account")]
    assert all(scope.OWNER in r["details"] and scope.SCALE in r["details"] for r in records)


def test_two_declarations_at_one_header_are_not_one_answer(client, database, make_case):
    case = int(make_case("separate owner declarations"))
    second = [[*line[:-1], line[-1] + 700000] for line in rows(11)]
    raw = sheet_bytes([("两段", [HEAD, *rows(), ["账户代码：" + NEXT], *second])])
    _, job = _import(client, case, OWN + ".xlsx", raw)
    path = "worksheets/0001"
    src = job["result"]["source_id"]
    cold(database, case)

    def choices():
        items = read(client, f"/api/v1/cases/{case}/imports/{src}/review", member_path=path)["items"]
        return {item["source_row"]: item["table_account"]["value"] for item in items if "table_account" in item}

    assert choices() == {2: None, 9: None}
    src = respond(client, database, case, src, path, 9, "statement")
    assert choices() == {2: None, 9: "statement"}
    for name, expected in ((OWN, (0, "0.00", 6, "615.00")), (NEXT, (6, "615.00", 0, "0.00"))):
        assert shown(read(client, "/api/account-registry/profile", case_id=case, account=name)["certainty"]) == expected
    src = respond(client, database, case, src, path, 2, "dealings")
    assert choices() == {2: "dealings", 9: "statement"}
    assert receipt(client, case, src, raw)["table_summary"]["currency_totals"] == {"CNY": "615.00"}
    assert {r["self_account"] for r in database.q_raw("select self_account from flows where case_id=?", [case])} == {NEXT}
    src = respond(client, database, case, src, path, 2, None)
    assert choices() == {2: None, 9: "statement"}
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (6, "615.00", 6, "615.00")
    assert withdraw(client, case, receipt(client, case, src, raw)) == 200
    _, fresh = _import(client, case, OWN + ".xlsx", raw)
    src = fresh["result"]["source_id"]
    cold(database, case)
    assert choices() == {2: None, 9: None} and not import_answers.told(case, "account")


@pytest.mark.parametrize("version", [32, 33, 34, 35])
def test_frozen_structure_does_not_gain_new_questions(version):
    from app import table_question_scope as scope, table_structure_reading as structure

    raw = sheet_bytes([("未说明", busy(50, 2))])
    partial = dict(suffix=".xlsx", _amount_sign=True, _source_name=OWN + ".xlsx")
    old = table_import.parse(io.BytesIO(raw), _structure_reading=structure.session_reading(version), **partial)
    assert table_import.source_readings(old)["table_structure"] == f"table-structure-reading-v{version}"
    assert len(old["rows"]) == 52
    assert [json.loads(r["details"][sign.QUESTION])["field"] for r in old["records"]
            if sign.QUESTION in r["details"]] == ["currency"] * 50
    assert all(not scope.DETAILS.intersection(r["details"]) for r in old["records"])
    current = table_import.parse(io.BytesIO(raw), _structure_reading=True, **partial)
    assert table_import.source_readings(current)["table_structure"] == structure.POLICY
    assert [r["source_row"] for r in current["records"] if scope.account_question(r["details"])] == [52]
    assert [r["amount"] for r in current["rows"]] == [r["amount"] for r in old["rows"]]


def test_public_boundary_keeps_each_currency_through_all_owner_answers(client, database, make_case):
    raw = sheet_bytes([("第一批", busy(50, 2))])
    case = int(make_case("fifty currencies and two payments"))
    _, job = _import(client, case, OWN + ".xlsx", raw)
    src = job["result"]["source_id"]
    path = "worksheets/0001"
    base = f"/api/v1/cases/{case}"
    unknown = {f"UNK{i:02d}": f"{i + 1}.00" for i in range(50)}
    booked = {**unknown, "CNY": "103.00"}
    cold(database, case)

    def check(value):
        pages = [read(client, base + f"/imports/{src}/review", member_path=path, page_size=50, page=i) for i in (1, 2)]
        listed = [r for page in pages for r in page["items"]]
        assert [item["source_row"] for item in listed] == list(range(2, 54))
        assert [(item["source_row"], item["table_account"]["value"]) for item in listed if "table_account" in item] == [(52, value)]
        assert listed[50]["original"][1]["value"] == "51"
        actual = read(client, base + "/stats")
        table = receipt(client, case, src, raw)["table_summary"]
        assert actual["flows"] == table["accepted"] == (0 if value == "dealings" else 52)
        if value == "dealings":
            assert not actual["amount_totals"]
            return
        assert {item["currency"]: item["amount"] for item in actual["amount_totals"]} == table["currency_totals"] == booked
        profile = read(client, "/api/account-registry/profile", case_id=case, account=OWN)
        for split in (actual["certainty"], profile["certainty"], profile["in_certainty"]):
            assert split["state"] == "settled"
            assert (split["confirmed"]["cnt"], split["open"]["cnt"]) == ((2, 50) if value == "statement" else (0, 52))
            assert {item["currency"]: item["amount"] for item in split["open"]["amount_totals"]} == (
                unknown if value == "statement" else booked)
            assert {item["currency"]: item["amount"] for item in split["confirmed"]["amount_totals"]} == {
                key: "103.00" if key == "CNY" and value == "statement" else "0.00" for key in booked}

    check(None)
    for value in ("statement", "dealings", None):
        src = respond(client, database, case, src, path, 52, value)
        check(value)


def test_owner_replacement_rolls_back_and_restarts_once(client, database, make_case, monkeypatch):
    from app.services import imports
    from test_row_direction_answer import _Unstarted, waited

    raw = sheet_bytes([("明细", [HEAD, *rows()])])
    case = int(make_case("interrupted ownership choice"))
    _, job = _import(client, case, OWN + ".xlsx", raw)
    old = job["result"]["source_id"]
    cold(database, case)
    before = receipt(client, case, old, raw)
    base = f"/api/v1/cases/{case}"
    choice = {"member_path": "worksheets/0001", "source_row": 2, "field": "account", "value": "statement"}

    def start():
        result = client.post(base + f"/imports/{old}/answers", json={"answers": [choice]})
        assert result.status_code == 200, result.text
        return result.json()["import_id"]

    write = import_answers.write

    def fail(*args, **kwargs):
        write(*args, **kwargs)
        raise MemoryError("Synthetic interruption after the new journal was written")

    with monkeypatch.context() as broken:
        broken.setattr(import_answers, "write", fail)
        assert waited(database, start())["stage"] == "error"
    cold(database, case)
    assert source(database, case) == old and receipt(client, case, old, raw) == before
    assert not import_answers.told(case, "account")
    assert shown(read(client, base + "/stats")["certainty"]) == (0, "0.00", 6, "615.00")

    with monkeypatch.context() as stop:
        stop.setattr(imports.threading, "Thread", _Unstarted)
        new = start()
    database.x("update import_sessions set owner_token='previous process' where case_id=? and import_id=?", [case, new])
    imports.recover_interrupted()
    finished(client, database, case, new)
    imports.recover_interrupted()
    cold(database, case)
    assert receipt(client, case, new, raw)["batch_id"] == before["batch_id"]
    assert shown(read(client, base + "/stats")["certainty"]) == (6, "615.00", 0, "0.00")
    assert [r["value"] for r in import_answers.told(case, "account")] == ["statement"]
    assert database.q_raw("select source_id from import_source_operations where case_id=? and active", [case]) == [{"source_id": new}]


def test_only_the_frozen_declaration_and_row_can_authorize_the_same_scope():
    from app.services import import_column_decision as decisions

    page = "worksheets/0001"
    pages = [("明细", [HEAD, *rows()])]
    answered = {"field": "account", "member_path": page, "table": 1, "source_row": 2,
                "scope": "1/file/" + OWN, "value": "dealings"}

    def replay(**change):
        options = decisions.region_readings({decisions.ROWS: [{**answered, **change}]})
        return parse(OWN + ".xlsx", pages, options["table_accounts"])

    assert replay()[1:] == ([], [])
    for changed in ({"member_path": "worksheets/0002"}, {"source_row": 8}, {"table": 2},
                    {"scope": "1/sheet/" + OWN}, {"scope": "1/file/" + NEXT}):
        with pytest.raises(table_import.ModelColumnError):
            replay(**changed)
    with pytest.raises(table_import.ModelColumnError):
        parse(OWN + ".xlsx", pages, {(page, 9): "dealings"})
    assert parse(OWN + ".xlsx", pages)[1] == [OWN] * 6


def test_a_ready_v35_preview_cannot_hide_a_second_question(client, database, make_case, monkeypatch):
    from app import table_structure_reading as structure
    from test_automatic_table_import import preview
    from test_folder_evidence import complete
    from test_printed_clock_118 import _before_hour_reading

    # The same currency questions occupy every row in both readings.
    # Only the newly discovered ownership dependency and its control differ.
    case = int(make_case("earlier preview with every row occupied"))
    with monkeypatch.context() as prior:
        _before_hour_reading(prior, version=35, generation=124)
        old = preview(client, case, sheet_bytes([("明细", busy(3, 0))]), OWN + ".xlsx")
        unaffected = preview(client, case, sheet_bytes([("明细", [["本方账号", *HEAD], *rows(1, NEXT)])]), "explicit.xlsx")
    job = complete(client, case, old, ready=True)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", structure.REPREVIEW, True)
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 0
    result = complete(client, case, unaffected, ready=True)
    assert result["stage"] == "done"
    cold(database, case)
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (6, "615.00", 0, "0.00")


def test_return_to_open_does_not_revalidate_an_old_answer_or_lose_other_fields(client, database, make_case, monkeypatch):
    raw = sheet_bytes([("明细", [HEAD, *rows()])])
    path = "worksheets/0001"
    case, other = (int(make_case(label)) for label in ("same batch through answers", "separate case"))
    _, initial = _import(client, case, OWN + ".xlsx", raw)
    _, unrelated = _import(client, other, OWN + ".xlsx", raw)
    original, separate = (job["result"]["source_id"] for job in (initial, unrelated))
    cold(database, case)
    first = receipt(client, case, original, raw)
    batch = int(first["batch_id"])
    monkeypatch.setitem(import_answers.FIELDS, "colour", import_answers.Field(lambda v: v == "red", lambda *a: True))
    ordinary = client.post(f"/api/v1/cases/{case}/imports/{original}/answers", json={"answers": [
        {"member_path": path, "source_row": 2, "field": "colour", "value": "red"}]})
    assert ordinary.raise_for_status().json()["started"] is False
    second = respond(client, database, case, original, path, 2, "statement")
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (6, "615.00", 0, "0.00")
    again = respond(client, database, case, second, path, 2, None)
    assert len({original, second, again}) == 3
    assert receipt(client, case, again, raw)["batch_id"] == first["batch_id"]
    assert receipt(client, case, original, raw) == first
    for cid, stale in ((case, original), (case, second), (other, again), (case, separate)):
        assert respond(client, database, cid, stale, path, 2, "dealings", status=404) == "row_direction_source_missing"
    for journal in ("import_source_operations", "evidence_sources"):
        assert database.q_raw(f"select source_id,batch_id,active from {journal} where case_id=? order by active", [case]) == [
            {"source_id": original, "batch_id": None, "active": False}, {"source_id": again, "batch_id": batch, "active": True}]
    assert [(v["source_id"], v["value"]) for v in import_answers.told(case, "colour")] == [(again, "red")]
    assert not import_answers.told(other, "colour")
    assert source(database, other) == separate
    for cid in (case, other):
        assert shown(read(client, f"/api/v1/cases/{cid}/stats")["certainty"]) == (0, "0.00", 6, "615.00")
    assert withdraw(client, case, receipt(client, case, again, raw)) == 200
    cold(database, other)
    assert not import_answers.told(case, "colour")
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 0
    assert receipt(client, other, separate, raw)["table_summary"]["currency_totals"] == {"CNY": "615.00"}
    assert shown(read(client, f"/api/v1/cases/{other}/stats")["certainty"]) == (0, "0.00", 6, "615.00")


@pytest.mark.parametrize("currency_busy", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_file_answer_reaches_sheets_before_and_after_its_question(currency_busy, reverse):
    # The independent account has its own declaration inside the workbook.
    first = [[*HEAD, "币种"], [*next(rows()), "未知"]] if currency_busy else [HEAD, *rows()]
    sheets = [("先列", first), ("后列", [HEAD, *rows(11)]), ("另户", [["账号：" + NEXT], HEAD, *rows(21)])]
    if reverse:
        sheets.reverse()
    name = OWN + ".xlsx"
    plan, owners, _ = parse(name, sheets)
    assert owners.count(OWN) == (7 if currency_busy else 12) and owners.count(NEXT) == 6
    [anchor] = [item for item in plan["records"] if json.loads(item["details"].get(sign.QUESTION, "{}")).get("field") == "account"]
    assert anchor["source_row"] == 2
    assert anchor["member_path"] == ("worksheets/0002" if reverse or currency_busy else "worksheets/0001")
    key = anchor["member_path"], 1
    for place in (key, (*key, "1/file/" + OWN, 2)):
        after, kept, _ = parse(name, sheets, {place: "dealings"})
        assert kept == [NEXT] * 6
        assert sum(item["amount"] for item in after["rows"]) == Decimal("615.00")


def test_a_changed_secondary_question_is_refused_on_restore(client, database, make_case):
    from app import table_question_scope as scope

    case = int(make_case("secondary control belongs to its own table"))
    raw = sheet_bytes([("明细", busy(3, 0))])
    _, job = _import(client, case, OWN + ".xlsx", raw)
    cold(database, case)
    src = job["result"]["source_id"]
    [row] = database.q_raw("select details_json from import_records where case_id=? and source_id=? and source_row=2", [case, src])
    details = json.loads(row["details_json"])
    assert scope.valid(details, 2)
    details[scope.ALSO_OWNER] = json.dumps({**json.loads(details[scope.ALSO_OWNER]), "table": 3})
    database.x("update import_records set details_json=? where case_id=? and source_id=? and source_row=2",
               [json.dumps(details, ensure_ascii=False), case, src])
    package = client.get(f"/api/cases/{case}/export").raise_for_status()
    before = database.q_raw("select id,name from cases order by id")
    assert {item["name"] for item in before} == {"默认案件", "secondary control belongs to its own table"}
    refused = client.post("/api/cases/import", files={"file": ("moved.fundcase", package.content)})
    assert refused.status_code == 400 and "待核问题的范围无效" in refused.text
    assert database.q_raw("select id,name from cases order by id") == before


def test_stale_frozen_batch_cannot_take_ownership_on_restart(client, database, make_case, monkeypatch):
    from app.services import imports
    from test_row_direction_answer import _Unstarted, waited

    case = int(make_case("stale answer before publication"))
    raw = sheet_bytes([("明细", [HEAD, *rows()])])
    _, job = _import(client, case, OWN + ".xlsx", raw)
    old = job["result"]["source_id"]
    cold(database, case)
    before = receipt(client, case, old, raw)
    with monkeypatch.context() as stopped:
        stopped.setattr(imports.threading, "Thread", _Unstarted)
        submitted = client.post(f"/api/v1/cases/{case}/imports/{old}/answers", json={"answers": [
            {"member_path": "worksheets/0001", "source_row": 2, "field": "account", "value": "dealings"}]})
    new = submitted.raise_for_status().json()["import_id"]
    assert respond(client, database, case, old, "worksheets/0001", 2, "statement", status=409) == "row_direction_in_progress"
    [saved] = database.q_raw("select request_json from import_sessions where case_id=? and import_id=?", [case, new])
    request = json.loads(saved["request_json"])
    binding = request[imports._REPLACEMENT_BINDING]
    assert binding["batch_id"] == int(before["batch_id"])
    binding["batch_id"] += 1  # Frozen answer no longer matches the original's active receipt.
    database.x("update import_sessions set owner_token='prior process',request_json=? where case_id=? and import_id=?",
               [json.dumps(request), case, new])
    imports.recover_interrupted()
    assert waited(database, new) == {"stage": "error", "error_code": "reread_source_changed"}
    cold(database, case)
    assert receipt(client, case, old, raw) == before
    assert not import_answers.told(case, "account")
    assert database.q_raw("select source_id,batch_id from import_source_operations where case_id=? and active", [case]) == [
        {"source_id": old, "batch_id": int(before["batch_id"])}]
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (0, "0.00", 6, "615.00")
