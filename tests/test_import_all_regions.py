"""Physical import mappings across ordinary uploads, interruptions and upgrade re-reads."""
import io
import json
import threading
from copy import deepcopy
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.services import import_mapping_check as check, imports
from test_automatic_table_import import preview
from test_folder_evidence import archive, complete
from test_import_auto_resume import idle_thread
from test_import_balance_rule import OPEN_BALANCE, OPEN_DIRECTION, ledger

CLOSED = OPEN_BALANCE.replace("本次余额", "余额")


def workbook(second):
    book = Workbook()
    for index, heading in enumerate((CLOSED, second)):
        sheet = book.active if not index else book.create_sheet()
        sheet.title = f"SYN-{index}"
        for number, line in enumerate(ledger(heading, account=f"SYN-A{index}").decode().splitlines()):
            values = line.split(",")
            if index:
                values[1] = str(int(Decimal(values[1]) * 100)) if number else "交易金额(分)"
            sheet.append(values)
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
    raw = workbook(heading)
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


def test_primary_choice_is_physical_even_when_the_same_two_text_columns_remain(client, database, make_case):
    case = make_case()
    raw = ledger(CLOSED + ",摘要,备注", rows=2, extra=lambda *_: ["SYN-X", "SYN-Y"])
    view = preview(client, case, raw)
    [region] = view["table_summary"]["column_regions"]
    assert [col["index"] for col in region["columns"] if col["options"] == ["summary"]] == [7, 8]
    assert view["preview"][0]["summary"] == "SYN-X；SYN-Y"
    bound = session(database, view)
    api = f"/api/v1/cases/{case}/imports/{view['import_id']}/preview"
    updated = client.post(api, json={
        "mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"],
        "column_edits": [{"member_path": "table.csv", "header_row": 1, "column": 8,
                          "fields": ["summary"], "primary": "summary"}]}).raise_for_status().json()
    assert updated["mapping"] == view["mapping"] and updated["preview"][0]["summary"] == "SYN-Y"
    assert check.freeze(bound, updated["table_summary"]) != check.freeze(bound, view["table_summary"])
