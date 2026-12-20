"""Physical import mappings across ordinary uploads, interruptions and upgrade re-reads."""
import io
import json
import threading
from copy import deepcopy
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app import table_amount_sign
from app.api.models import ImportResult
from app.services import import_mapping_check as check, imports, upgrade_reread
from app.services.cases import ServiceError
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_flag_fx import _books
from test_folder_evidence import archive, complete
from test_import_auto_resume import idle_thread, run as run_import_process
from test_import_balance_rule import OPEN_BALANCE, OPEN_DIRECTION, ledger
from test_signed_amount_direction import _observations
from test_upgrade_reread import facts, status

CLOSED = OPEN_BALANCE.replace("本次余额", "余额")


def ledger_in_fen(heading):
    lines = ledger(heading, account="SYN-FEN").decode().splitlines()
    lines[0] = lines[0].replace("交易金额", "交易金额(分)")
    for index, line in enumerate(lines[1:], 1):
        cells = line.split(",")
        cells[1] = str(int(Decimal(cells[1]) * 100))
        lines[index] = ",".join(cells)
    return ("\n".join(lines) + "\n").encode()


def workbook(*tables):
    book = Workbook()
    for index, data in enumerate(tables):
        sheet = book.active if not index else book.create_sheet()
        sheet.title = f"SYN-{index}"
        for line in data.decode("utf-8-sig").splitlines():
            sheet.append(line.split(","))
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def session(database, view):
    return database.q_raw("select * from import_sessions where import_id=?", [view["import_id"]])[0]


def stop(client, case, view, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/commit", json={
            "mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
            "ready_revision": view["ready_evidence"]["revision"]}).raise_for_status()


def probe(old):
    """Run a fresh deterministic preview against the retained original, like a restart."""
    replacing = {old["import_id"]} if old["stage"] == "done" else ()
    with imports._source(old, snapshot=True) as original, imports._redo_preview():
        view = imports._upload_sync(threading.Event(), str(old["case_id"]), original, old["filename"], "v1",
                                    redo_probe_of=old["import_id"], replacing=replacing,
                                    review_of=old["import_id"] if replacing else None)
        return check.finish_probe(old, view)


@pytest.mark.parametrize("registered", [False, True], ids=["interrupted", "registered"])
@pytest.mark.parametrize("heading,accepted,added", [
    (OPEN_BALANCE, 48, [("balance", 6)]),
    (OPEN_DIRECTION, 47, [("direction", 3)]),
    (CLOSED, 48, []),
], ids=["balance", "direction", "unchanged"])
def test_second_sheet_decides_even_when_the_first_mapping_matches(
        client, database, make_case, monkeypatch, registered, heading, accepted, added):
    case = make_case()
    raw = workbook(ledger(CLOSED), ledger_in_fen(heading))
    # Before the balance rule understood amounts in fen these previews
    # were automatic, but no rule chose an additional physical column.
    with monkeypatch.context() as patch:
        patch.setattr(imports, "apply_preview_rules", lambda view: view)
        view = preview(client, case, raw, "syn.xlsx")
    assert view["automatic"] and view["table_summary"]["accepted"] == accepted
    if registered:
        job = complete(client, case, view, ready=True)
        assert (job["stage"], job["result"]["ok"]) == ("done", accepted)
    else:
        stop(client, case, view, monkeypatch)
    old = session(database, view)
    fresh = probe(old)
    assert fresh["automatic"] and fresh["mapping"] == view["mapping"]
    assert fresh["table_summary"]["accepted"] == 48
    assert [(e["field"], int(e["column_index"])) for e in fresh["table_summary"]["mapping_evidence"]
            if e["member_path"] == "worksheets/0002" and e["basis"] == "rule_verified"] == added

    # Both a legacy request without a seal and a newly sealed one.
    frozen = json.loads(old["request_json"])
    frozen.pop(check.KEY, None)
    assert check.matches(dict(old, request_json=json.dumps(frozen)), fresh) is (not added)
    frozen[check.KEY] = check.freeze(old, view["table_summary"])
    assert check.matches(dict(old, request_json=json.dumps(frozen)), fresh) is (not added)
    assert session(database, view) == old
    total = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["total"]
    assert total == (accepted if registered else 0)


MULTI = ("交易时间,本方账号,对方账号,交易金额(分),交易金额(万元),收付标志,币种\n"
         "2026-03-01 10:00:00,SYN-A,SYN-B,100,0.0001,出,CNY\n").encode()


@pytest.mark.parametrize("zipped", [False, True], ids=["repeated-header", "archive"])
def test_all_amount_columns_and_their_own_scales_survive_a_round_trip(client, database, make_case, zipped):
    case = make_case()
    second = MULTI.replace(b"SYN-A", b"SYN-C")
    raw = archive([("a.csv", MULTI), ("b.csv", second)]) if zipped else MULTI + second
    view = preview(client, case, raw, "syn.zip" if zipped else "syn.csv")
    summary = view["table_summary"]
    amounts = [e for e in summary["mapping_evidence"] if e["field"] == "amount"]
    assert "amount" not in view["mapping"] and summary["accepted"] == 2
    assert len(amounts) == 4 and summary["currency_totals"] == {"CNY": "2.00"}
    assert {(e["column_index"], e["unit_factor"]) for e in amounts} == {("4", "0.01"), ("5", "10000")}
    assert len({(e["member_path"], e["header_row"]) for e in amounts}) == 2
    result = complete(client, case, view)["result"]
    old = session(database, view)
    fresh = probe(old)
    assert check.matches(old, fresh)
    signature = check.freeze(old, result["table_summary"])
    old["request_json"] = json.dumps({**json.loads(old["request_json"]), check.KEY: signature})
    assert check.matches(old, fresh)
    assert signature == check.freeze(old, summary)
    summary["mapping_evidence"].reverse()
    assert signature == check.freeze(old, summary)
    # Display copy and the parser's version are not physical column uses.
    earlier = deepcopy(summary)
    earlier["profile"] = "previous-profile"
    earlier["documents"][0].update(source_contract="previous", contract_sha256="0" * 64)
    earlier["mapping_evidence"][0]["basis"] = "原表标题匹配"
    assert signature == check.freeze(old, earlier)
    # Neither moving a later physical column nor silently dropping a
    # corroborating one should pass by keeping the primary map and hash.
    for key, value in (("field", "balance"), ("column_index", "3"), ("unit_factor", "1"),
                       ("member_path", amounts[0]["member_path"]) if zipped else ("header_row", "1")):
        changed = deepcopy(result)
        entries = changed["table_summary"]["mapping_evidence"]
        entries[entries.index(amounts[-1])][key] = value
        assert not check.matches(dict(old, result_json=json.dumps(changed)), fresh)
    result["table_summary"]["mapping_evidence"].remove(amounts[-1])
    assert not check.matches(dict(old, result_json=json.dumps(result)), fresh)


def test_legacy_replay_needs_the_original_and_its_readings(client, database, make_case, monkeypatch):
    case = make_case()
    view = preview(client, case, ledger(CLOSED))
    stop(client, case, view, monkeypatch)
    old = session(database, view)
    fresh = probe(old)
    request = json.loads(old["request_json"])
    request.pop(check.KEY, None)
    old["request_json"] = json.dumps(request)
    assert check.matches(old, fresh)
    assert not check.matches(dict(old, case_id=make_case("other")), fresh)
    assert not check.matches(dict(old, sha256="0" * 64), fresh)
    assert not check.matches(old, dict(fresh, automatic=False))
    assert not check.matches(old, dict(fresh, ready_evidence={"revision": "stale"}))
    assert not check.matches(dict(old, request_json=json.dumps({**request, check.KEY: "0" * 64})), fresh)
    assert not check.matches(dict(old, request_json=json.dumps({**request, imports.READINGS_KEY: {}})), fresh)
    path = imports._path(old["import_id"], old["suffix"])
    path.write_bytes(path.read_bytes().replace(b"SYN-A", b"SYN-X"))
    assert not check.matches(old, fresh)


def test_a_fresh_probe_must_still_have_its_own_verified_signature(client, database, make_case):
    case = make_case()
    view = preview(client, case, ledger(CLOSED))
    assert complete(client, case, view, ready=True)["stage"] == "done"
    old = session(database, view)
    fresh = probe(old)
    assert check.matches(old, fresh)
    ready = json.loads(session(database, fresh)["request_json"])
    del ready[check.KEY]
    for altered in (ready, {**ready, check.KEY: "0" * 64}):
        database.x("update import_sessions set request_json=? where import_id=?",
                   [json.dumps(altered), fresh["import_id"]])
        assert not check.matches(old, fresh)


def test_an_empty_mapping_needs_an_actual_empty_receipt(client, database, make_case):
    case = make_case()
    view = preview(client, case, b"unknown_a,unknown_b\nSYN-A,SYN-B\n")
    assert view["mapping"] == {} and view["table_summary"]["mapping_evidence"] == []
    result = complete(client, case, view)["result"]
    old = session(database, view)
    fresh = probe(old)
    assert check.matches(old, fresh)
    del result["table_summary"]["mapping_evidence"]
    assert not check.matches(dict(old, result_json=json.dumps(result)), fresh)
    assert not check.matches(dict(old, result_json=None), fresh)


def test_unreceipted_replay_uses_the_saved_reading_even_when_neither_side_has_decisions(
        client, database, make_case, monkeypatch):
    from test_ordinary_role_headers import _v4_reader

    case = make_case()
    first = ledger(CLOSED + ",附加栏", rows=2, extra=lambda *_: ["SYN-X"])
    second = ledger(CLOSED + ",摘要描述", rows=2, account="SYN-B", extra=lambda *_: ["SYN-Y"])
    with monkeypatch.context() as patch:
        _v4_reader(patch)
        view = preview(client, case, first + second)
        stop(client, case, view, monkeypatch)
    old = session(database, view)
    fresh = probe(old)
    assert view["automatic"] and fresh["automatic"] and view["mapping"] == fresh["mapping"]
    assert not [e for e in view["table_summary"]["mapping_evidence"] if e["field"] == "summary"]
    assert [(e["header_row"], e["column_index"]) for e in fresh["table_summary"]["mapping_evidence"]
            if e["field"] == "summary"] == [("4", "7")]
    request = json.loads(old["request_json"])
    assert "_column_decision_v1" not in request
    assert "_column_decision_v1" not in json.loads(session(database, fresh)["request_json"])
    request.pop(check.KEY, None)
    old["request_json"] = json.dumps(request)
    assert not check.matches(old, fresh)
    # Even copying the new signature into a request cannot establish its old meaning.
    request[check.KEY] = check.freeze(old, fresh["table_summary"])
    assert not check.matches(dict(old, request_json=json.dumps(request)), fresh)
    database.x("update import_sessions set owner_token='previous-process', request_json=? where import_id=?",
               [json.dumps({**json.loads(old["request_json"]), imports._CODE_IDENTITY_KEY: None}), old["import_id"]])
    assert imports.recover_interrupted()["resumed"] == 1
    imports.wait_resumed(30)
    assert session(database, view)["error_code"] == "import_interrupted"
    assert not any(facts(database, case).values())


@pytest.mark.parametrize("head,row,expected", [
    ("工作日期,工作时间,本方账号,交易金额,币种", "10:21:01,000000180,1.23,CNY", {3, 4, 5}),
    ("工作日期,本方账号,交易金额,借贷标志", "000000180,1.23,借", {4}),
    ("工作日期,本方账号,交易金额,借贷标志,收付标志", "000000180,1.23,借,支", {4, 5}),
])
def test_source_only_columns_can_be_retained_without_a_primary(client, database, make_case, head, row, expected):
    case = make_case()
    blob = (head + "\n" + "".join(f"2026-09-0{i},{row}\n" for i in (1, 2))).replace(",", "\t").encode()
    view = preview(client, case, blob, "reported.tsv")
    summary = view["table_summary"]
    assert not view["automatic"] and summary["reason_counts"] == {"csv_physical_source_only": 2}
    [region] = summary["column_regions"]
    assert {c["index"] for c in region["columns"] if c["options"] == ["retain"]} == expected
    assert not any(c["primary"] for c in region["columns"])
    bound = session(database, view)
    frozen = json.loads(bound["request_json"])[check.KEY]
    assert frozen == check.freeze(bound, summary)
    legacy = deepcopy(summary)
    for col in legacy["column_regions"][0]["columns"]:
        col.pop("primary")
    assert check.freeze(bound, legacy) == frozen

    api = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    updated = client.post(api + "/preview", json={
        "mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"],
        "column_edits": [{"member_path": "table.csv", "header_row": 1, "column": min(expected),
                          "fields": [], "primary": None}]}).raise_for_status().json()
    assert updated["mapping"] == view["mapping"]
    held = updated["table_summary"]["column_regions"][0]["columns"][min(expected) - 1]
    assert held["fields"] == [] and held["status"] == "preserve"
    revised = check.freeze(bound, updated["table_summary"])
    assert revised != frozen and json.loads(session(database, updated)["request_json"])[check.KEY] == revised
    job = complete(client, case, updated, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 0
    cold_reopen(database)
    assert not _observations(client, case)
    receipt = client.get(api).raise_for_status().json()["result"]
    assert check.freeze(bound, receipt["table_summary"]) == revised
    assert client.get(f"/api/v1/cases/{case}/sources/{view['import_id']}/file").raise_for_status().content == blob


def test_primary_choice_is_physical_even_when_the_same_two_text_columns_remain(client, database, make_case):
    case = make_case()
    raw = ledger(CLOSED + ",摘要,备注", rows=2, extra=lambda *_: ["SYN-X", "SYN-Y"])
    view = preview(client, case, raw)
    [region] = view["table_summary"]["column_regions"]
    assert [col["index"] for col in region["columns"] if col["options"] == ["summary"]] == [7, 8]
    assert view["preview"][0]["summary"] == "SYN-X；SYN-Y"
    bound = session(database, view)
    # A commit without the optional editor revision still uses both columns.
    summary = view["table_summary"]
    unedited = check.freeze(bound, summary)
    assert check.freeze(bound, dict(summary, column_regions=[])) == unedited
    alternate = deepcopy(summary)
    alternate["column_regions"][0]["columns"][7]["fields"] = ["channel"]
    assert check.freeze(bound, alternate) != unedited
    alternate["column_regions"][0]["columns"][7]["fields"] = []
    assert check.freeze(bound, alternate) != unedited
    api = f"/api/v1/cases/{case}/imports/{view['import_id']}/preview"
    updated = client.post(api, json={
        "mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"],
        "column_edits": [{"member_path": "table.csv", "header_row": 1, "column": 8,
                          "fields": ["summary"], "primary": "summary"}]}).raise_for_status().json()
    assert updated["mapping"] == view["mapping"] and updated["preview"][0]["summary"] == "SYN-Y"
    assert check.freeze(bound, updated["table_summary"]) != check.freeze(bound, view["table_summary"])
    assert json.loads(session(database, updated)["request_json"])[check.KEY] == check.freeze(bound, updated["table_summary"])


@pytest.mark.parametrize("heading", [OPEN_BALANCE, OPEN_DIRECTION, CLOSED], ids=["balance", "direction", "same"])
def test_restart_uses_the_final_mapping_and_writes_the_same_request_once(
        client, database, make_case, monkeypatch, heading):
    case = make_case()
    raw = workbook(ledger(CLOSED), ledger_in_fen(heading))
    with monkeypatch.context() as old:
        old.setattr(imports, "apply_preview_rules", lambda view: view)
        old.setattr(imports, "code_identity", lambda: "0" * 32)
        view = preview(client, case, raw, "syn.xlsx")
        stop(client, case, view, monkeypatch)
    original = session(database, view)
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])
    assert imports.recover_interrupted()["resumed"] == 1
    imports.wait_resumed(30)
    base = f"/api/v1/cases/{case}"
    for _ in range(2):
        cold_reopen(database)
        job = client.get(base + "/imports/" + view["import_id"]).raise_for_status().json()
        if heading == CLOSED:
            assert job["stage"] == "done" and job["result"]["ok"] == 48
            assert len(_observations(client, case)) == 48
            assert {r["source_id"] for r in facts(database, case)["flow_sources"]} == {view["import_id"]}
        else:
            assert (job["stage"], job["error_code"]) == ("error", "import_interrupted")
            assert not any(facts(database, case).values())
        assert imports.recover_interrupted()["resumed"] == 0
    assert json.loads(original["request_json"])[check.KEY] == check.freeze(original, view["table_summary"])
    assert not database.q_raw("select 1 from import_column_decisions")
    if heading == CLOSED:
        source = base + "/sources/" + view["import_id"]
        assert client.get(source + "/file").raise_for_status().content == raw
        client.delete(source + "/operation", params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
        assert not _observations(client, case)
    else:
        # Reopening the interrupted import echoes the original public mapping.
        # Its previously unrepresented sheet still needs the current proof.
        task = base + "/imports/" + view["import_id"]
        reviewed = client.post(task + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
        current = reviewed.raise_for_status().json()
        assert current["automatic"] is False and current["table_summary"]["accepted"] == 48
        assert [(e["member_path"], e["column_index"]) for e in current["table_summary"]["mapping_evidence"]
                if e["basis"] == "rule_verified"] == [("worksheets/0002", "6" if heading == OPEN_BALANCE else "3")]
        assert not _observations(client, case)
        assert complete(client, case, current, ready=True)["result"]["ok"] == 48
        cold_reopen(database)
        assert len([row for row in _observations(client, case) if row["balance"] is not None]) == 48


@pytest.mark.parametrize("heading,version", [(OPEN_DIRECTION, 3), (OPEN_BALANCE, 3), (CLOSED, 3), (CLOSED, 4)],
                         ids=["direction", "balance", "new-posting", "same"])
def test_an_fx_upgrade_waits_for_a_changed_mapping_but_can_revert_an_equivalent_one(
        client, database, make_case, monkeypatch, heading, version):
    case = make_case()
    # v3 did not use 入账金额(分). v4 used the unscaled 入账金额 but inverted the flags.
    same = version == 4
    raw = workbook(ledger_in_fen(heading), _books("入账金额" if same else "入账金额(分)")[0])
    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 22 + version)
        old.setattr(imports, "AMOUNT_SIGN_READING", version)
        old.setitem(imports._READING_GATES, "amount_sign", (version, table_amount_sign.REPREVIEW))
        old.setattr(table_amount_sign, "READING", f"amount-sign-reading-v{version}")
        old.setattr(imports, "apply_preview_rules", lambda view: view)
        view = preview(client, case, raw, "fx.xlsx")
        receipt = complete(client, case, view, ready=True)["result"]
    assert receipt["ok"] == (44 if heading == OPEN_DIRECTION or same else 45)
    before = facts(database, case)
    assert {r["currency"] for r in before["flows"]} == ({"CNY", "USD", "EUR"} if same else {"CNY", "INR"})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    base = f"/api/v1/cases/{case}"
    state = status(client, case)
    if not same:
        [item] = state["needs_review"]
        assert (item["source_id"], item["reason"]) == (view["import_id"], "reread_needs_review")
        assert facts(database, case) == before
        assert not database.q_raw("select 1 from import_column_decisions")
        review = client.post(base + f"/reread/sources/{view['import_id']}/preview").raise_for_status().json()
        assert review["automatic"] is False and review["table_summary"]["accepted"] == 45
        assert facts(database, case) == before
        job = complete(client, case, review, ready=True)
        assert job["stage"] == "done" and job["result"]["ok"] == 45
        if heading != CLOSED:
            [decision] = job["result"]["model_mapping"]
            assert (decision["member_path"], decision["column"], decision["basis"]) == (
                "worksheets/0001", 3 if heading == OPEN_DIRECTION else 6, "rule_verified")
        else:
            assert not job["result"].get("model_mapping")
        cold_reopen(database)
        assert not status(client, case)["needs_review"]
    else:
        assert state["revert_available"] and not state["needs_review"]
    rows = _observations(client, case)
    assert len(rows) == 45 and sum(r["balance"] is not None for r in rows) == 45
    for currency, count in (("USD", 10), ("EUR", 11)):
        assert [r["amount"] for r in rows if r["currency"] == currency] == ["1.00"] * count
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    if same:
        from test_upgrade_reread import revert_current
        assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
        cold_reopen(database)
        assert facts(database, case) == before
    assert client.get(base + "/imports/" + view["import_id"]).raise_for_status().json()["result"] == receipt
    assert client.get(base + f"/sources/{view['import_id']}/file").raise_for_status().content == raw


def test_failed_review_does_not_leave_a_partial_preview_or_its_rule_choices(
        client, database, make_case, monkeypatch):
    case = make_case()
    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 25)
        old.setattr(imports, "apply_preview_rules", lambda view: view)
        view = preview(client, case, ledger_in_fen(OPEN_BALANCE))
        assert complete(client, case, view, ready=True)["stage"] == "done"
    before = facts(database, case)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    real = imports.apply_preview_rules

    def moved(preview):
        result = real(preview)
        assert result["mapping"]["balance"] == "本次余额"
        raise ServiceError(409, "preview_changed", "SYN")

    with monkeypatch.context() as patch:
        patch.setattr(imports, "apply_preview_rules", moved)
        response = client.post(f"/api/v1/cases/{case}/reread/sources/{view['import_id']}/preview")
    assert response.status_code == 409
    assert facts(database, case) == before and status(client, case)["needs_review"]
    assert database.q_raw("select import_id from import_sessions") == [{"import_id": view["import_id"]}]
    assert not database.q_raw("select 1 from import_column_decisions")


def test_checkpointed_interruption_keeps_the_receipt_when_the_redo_is_recovered_from_wal(
        client, database, make_case, monkeypatch, tmp_path):
    # Mix completed and pending receipts in the same checkpoint. Redoing
    # this older request then appends a probe and updates the original row.
    raw = workbook(ledger(CLOSED), ledger_in_fen(CLOSED))
    for index in range(3):
        case = make_case(f"SYN-complete-{index}")
        view = preview(client, case, raw, "syn.xlsx")
        assert complete(client, case, view, ready=True)["stage"] == "done"
    case = make_case("SYN-stopped")
    view = preview(client, case, raw, "syn.xlsx")
    with monkeypatch.context() as old:
        old.setattr(imports, "code_identity", lambda: "0" * 32)
        stop(client, case, view, monkeypatch)
    iid = view["import_id"]
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])
    database.x("checkpoint")
    # Windows holds an exclusive lock on the live DuckDB file. Have the
    # restarted test process exit after the redo, before it can checkpoint.
    cold_reopen(database)
    redo = run_import_process(r"""
import os
from app import db
from app.services import imports
db._start_ckpt = lambda: None
assert imports.recover_interrupted()["resumed"] == 1
imports.wait_resumed(30)
[row] = db.q_raw("select result_json from import_sessions where import_id=?", [os.environ["TEST_IMPORT_ID"]])
assert row["result_json"]
(db.DATA_DIR / "before_exit.json").write_text(row["result_json"], encoding="utf-8")
os._exit(79)
""", database.DATA_DIR, tmp_path, crash=False, extra={"TEST_IMPORT_ID": iid})
    assert redo.returncode == 79, redo.stderr
    saved = (database.DATA_DIR / "before_exit.json").read_text(encoding="utf-8")
    assert database.DB_PATH.with_suffix(".duckdb.wal").stat().st_size > 0
    with database._connect(database.DB_PATH) as reopened:
        stage, receipt = reopened.execute(
            "select stage,result_json from import_sessions where import_id=?", [iid]).fetchone()
        assert reopened.execute("select count(*) from flow_sources where source_id=?", [iid]).fetchone() == (48,)
        assert stage == "done" and receipt is not None
        assert receipt == saved
    result = client.get(f"/api/v1/cases/{case}/imports/{iid}").raise_for_status().json()["result"]
    assert result["ok"] == 48
    assert ImportResult.model_validate_json(receipt).model_dump(mode="json") == result


@pytest.mark.parametrize("registered", [False, True], ids=["interrupted", "registered"])
@pytest.mark.parametrize("label,version,equivalent", [
    ("币种(Currency):USD", 10, True), ("币种(Currency):USD", 11, False),
    ("币种(Currency):CNY", 11, False), ("币种:USD", 11, True),
])
def test_missing_pre_table_evidence_requires_the_frozen_reading(
        client, database, make_case, monkeypatch, registered, label, version, equivalent):
    from test_posting_heading_roles import _posting
    from test_signed_amount_direction import _csv

    case = make_case()
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    data = _csv([label, *([""] * (len(header) - 1))], [header, row])
    with monkeypatch.context() as prior:
        prior.setattr(imports, "AMOUNT_SIGN_READING", version)
        prior.setitem(imports._READING_GATES, "amount_sign", (version, table_amount_sign.REPREVIEW))
        prior.setattr(table_amount_sign, "READING", f"amount-sign-reading-v{version}")
        view = preview(client, case, data)
        if registered:
            assert complete(client, case, view, ready=True)["result"]["ok"] == 1
        else:
            stop(client, case, view, monkeypatch)
    old = session(database, view)
    fresh = probe(old)
    assert fresh["mapping"] == view["mapping"]
    assert fresh["table_summary"]["currency_totals"] == {label[-3:]: "1.00"}
    assert view["table_summary"]["currency_totals"] == {label[-3:] if equivalent else "CNY": "1.00"}
    # A historical receipt and its seal contain C1-C7 only. Replaying v11
    # must detect even the CNY caption it had replaced with a CNY default.
    summary = deepcopy(view["table_summary"])
    summary["mapping_evidence"] = [e for e in summary["mapping_evidence"] if e["basis"] != "posting_binding"]
    assert {int(e["column_index"]) for e in summary["mapping_evidence"]} == set(range(1, 8))
    if registered:
        old["result_json"] = json.dumps({**json.loads(old["result_json"]), "table_summary": summary})
    request = json.loads(old["request_json"])
    # The v37 request has no posting-order reader. An explicit invalid
    # version must never be interpreted as that historical absence.
    readings = request[imports.READINGS_KEY]
    readings.pop("posting_order")
    readings["bank_endpoints"] = 6
    request[check.KEY] = check.freeze(old, summary)
    old["request_json"] = json.dumps(request)
    assert check.matches(old, fresh) is equivalent
    for unknown in (None, False, True, 0, 3, "1"):
        readings["posting_order"] = unknown
        assert not check.matches(dict(old, request_json=json.dumps(request)), fresh)
    readings.pop("posting_order")
    request[check.KEY] = "0" * 64
    assert not check.matches(dict(old, request_json=json.dumps(request)), fresh)


def test_each_physical_posting_column_participates_in_the_seal(client, database, make_case):
    from test_posting_heading_roles import _posting
    from test_signed_amount_direction import _csv

    header, row = _posting("币种【入账】", "单位【入账金额】")
    row[6] = "EUR"
    case = make_case()
    view = preview(client, case, _csv(header + ["入账单位"], [row + ["分"]]))
    assert view["table_summary"]["currency_totals"] == {"USD": "1.00"}
    bound = session(database, view)
    seal = json.loads(bound["request_json"])[check.KEY]
    job = complete(client, case, view, ready=True)
    receipt = job["result"]["table_summary"]
    assert seal == check.freeze(bound, receipt)
    for index, field in enumerate(("posting_amount", "posting_currency", "posting_amount_unit", "posting_amount_unit"), 8):
        altered = deepcopy(receipt)
        [item] = [e for e in altered["mapping_evidence"] if e["column_index"] == str(index)]
        assert item["field"] == field
        altered["mapping_evidence"].remove(item)
        assert seal != check.freeze(bound, altered)


@pytest.mark.parametrize("registered", [False, True], ids=["interrupted", "registered"])
@pytest.mark.parametrize("sequence", [False, True])
def test_replay_cannot_assume_a_new_posting_sequence_from_an_old_request(
        client, database, make_case, monkeypatch, sequence, registered):
    case = make_case()
    rows = ledger(CLOSED).decode().splitlines()
    if sequence:
        rows = [row + "," + (str(n) if n else "记账顺序号") for n, row in enumerate(rows)]
    view = preview(client, case, ("\n".join(rows) + "\n").encode())
    assert view["automatic"]
    if registered:
        complete(client, case, view, ready=True)
    else:
        stop(client, case, view, monkeypatch)
    old = session(database, view)
    fresh = probe(old)
    request = json.loads(old["request_json"])
    readings = request[imports.READINGS_KEY]
    readings.pop("posting_order")
    assert not check.matches(dict(old, request_json=json.dumps(request)), fresh)
    readings.update(bank_endpoints=6, amount_sign=11)
    historical = dict(old, request_json=json.dumps(request))
    assert check.matches(historical, fresh) is not sequence
    if registered and sequence:
        with pytest.raises(ServiceError) as stopped:
            check.matches(historical, fresh, reread=True)
        assert stopped.value.code == "posting_order_repreview"
