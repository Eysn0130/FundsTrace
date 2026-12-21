"""Withdraw either registration of a complete ledger, keeping the same observations."""

import json

import pytest

from app.services import duplicate_support
from test_cross_source_support import base_rows, cold_reopen, funds, register, withdraw
from test_posting_citation_scope import _export, _links, _row


def _files(cited):
    rows = base_rows()
    rows[1]["传票号"] = "SLIP-3003"
    if cited:
        rows[2]["备注"] = "SLIP-3003只供查询上一笔"
    return (_export(rows, "first", True), _export([rows[1]], "excerpt", True),
            _export([dict(rows[1], 传票号="SLIP-3004")], "rival", True))


def _check(client, database, cid, owner, excerpt, rival, reason):
    a, b = owner["rows"][3]["flow_id"], rival["rows"][2]["flow_id"]
    assert a and b and a != b
    sid = excerpt["source_id"]
    url = f"/api/v1/cases/{cid}/imports/{sid}"
    receipt = client.get(url).raise_for_status().json()["result"]
    assert receipt["rows_dup"] == 1
    for reopen in (False, True):
        if reopen:
            cold_reopen(database)
        assert funds(client, cid) == (5, [{"currency": "CNY", "amount": "78.25"}, {"currency": "USD", "amount": "9.36"}])
        rows = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").raise_for_status().json()["items"]
        assert sorted((r["trade_no"], r["currency"], r["amount"]) for r in rows) == [
            ("PUBLIC-2", "CNY", "40.21"), ("PUBLIC-3", "CNY", "13.44"), ("PUBLIC-3", "CNY", "13.44"),
            ("PUBLIC-4", "CNY", "11.16"), ("PUBLIC-5", "USD", "9.36")]
        assert {r["id"] for r in rows if r["trade_no"] == "PUBLIC-3"} == {a, b}
        assert _links(client, cid, b) == [(rival["source_id"], 2, b)]
        assert _links(client, cid, a) == sorted([(owner["source_id"], 3, a)] + ([] if reason else [(sid, 2, a)]))
        assert _row(client, cid, excerpt, 2) == (
            ("unresolved", reason, None) if reason else ("duplicate", "transaction_valid", a))
        assert client.get(url).raise_for_status().json()["result"] == receipt
        audit = database.q_raw("select source_id,record_no,flow_id from retired_duplicate_support where case_id=?", [cid])
        assert audit == ([dict(source_id=sid, record_no=1, flow_id=int(a))] if reason else [])


@pytest.mark.parametrize("cited", [True, False], ids=["cited", "clean"])
@pytest.mark.parametrize("rival_first", [False, True], ids=["withdraw-first", "rival-first"])
def test_complete_copy_keeps_the_full_region(client, database, make_case, cited, rival_first):
    cid = make_case()
    ledger, part, competitor = _files(cited)
    first = register(client, cid, ledger)
    copy = register(client, cid, ("copy.csv", ledger[1]))
    excerpt = register(client, cid, part)
    a = first["rows"][3]["flow_id"]
    for source, number in ((copy, 3), (excerpt, 2)):
        assert _row(client, cid, source, number) == ("duplicate", "transaction_valid", a)
    if rival_first:
        rival = register(client, cid, competitor)
    assert withdraw(client, cid, first) == 200
    if not rival_first:
        rival = register(client, cid, competitor)
    _check(client, database, cid, copy, excerpt, rival, "conflicting_field" if cited else None)


@pytest.mark.parametrize("remove_first", [True, False], ids=["withdraw-rival", "withdraw-copy"])
def test_competitor_is_one_observation_with_either_copy(client, database, make_case, remove_first):
    cid = make_case()
    ledger, part, competitor = _files(False)
    first = register(client, cid, ledger)
    excerpt = register(client, cid, part)
    rival = register(client, cid, competitor)
    copy = register(client, cid, ("rivalcopy.csv", competitor[1]))
    b = rival["rows"][2]["flow_id"]
    assert _links(client, cid, b) == sorted((s["source_id"], 2, b) for s in (rival, copy))
    assert withdraw(client, cid, rival if remove_first else copy) == 200
    _check(client, database, cid, first, excerpt, copy if remove_first else rival, None)


def test_only_a_live_physical_replay_can_supply_the_original(client, database, make_case, tmp_path, monkeypatch):
    cid = make_case()
    ledger, part, _ = _files(True)
    first = register(client, cid, ledger)
    copy = register(client, cid, ("copy.csv", ledger[1]))
    excerpt = register(client, cid, part)
    other = register(client, cid, ("partial-copy.csv", part[1]))
    a = int(first["rows"][3]["flow_id"])
    for source in (excerpt, other):
        assert _row(client, cid, source, 2) == ("duplicate", "transaction_valid", str(a))
    position = (copy["source_id"], "table.csv", 3, a)
    copies = duplicate_support.direct_copies
    assert copies(cid, [a]) == {position}
    assert withdraw(client, cid, first) == 200
    cold_reopen(database)
    assert copies(cid, [a]) == {position}
    assert not copies(cid, [a], excluded=[copy["source_id"]])
    assert not copies(make_case("Other ledger"), [a])
    # A consumer that already read the registered row supplies its own
    # snapshot. Do not silently try another read if that snapshot is empty.
    read = duplicate_support._read_originals
    with monkeypatch.context() as m:
        originals = {}

        def capture(*args, **kwargs):
            assert not originals
            originals.update(read(*args, **kwargs))
            return originals

        m.setattr(duplicate_support, "_read_originals", capture)
        assert copies(cid, [a]) == copies(cid, [a], originals=originals) == {position}
        assert not copies(cid, [a], originals={})
    path = database.DATA_DIR / "uploads" / (copy["source_id"] + ".csv")
    moved = path.rename(tmp_path / path.name)
    try:
        # The withdrawn bytes and both copies of the excerpt are still on disk.
        assert not copies(cid, [a])
    finally:
        moved.rename(path)
    assert copies(cid, [a]) == {position}
    # An explicit empty map supersedes even a wholly new historical receipt.
    # Without a map the recorded local and UTC transaction times must match.
    sid = first["source_id"]
    _locator(database, cid, sid, None)
    assert copies(cid, [a]) == {position}
    _locator(database, cid, sid, {})
    assert not copies(cid, [a])
    _locator(database, cid, sid, None)
    database.x("update flows set created_at=created_at+interval 1 hour where case_id=? and id=?", [cid, a])
    assert not copies(cid, [a])


def _locator(database, cid, sid, entries):
    database.x("""update import_sessions set request_json=json_merge_patch(request_json, ?::json)
                  where case_id=? and import_id=?""", [json.dumps({"_withdrawn_imported_rows": entries}), cid, sid])


@pytest.mark.parametrize("another_copy", [True, False])
def test_only_missing_all_complete_copies_suspends_the_excerpt(client, database, make_case, tmp_path, another_copy):
    cid = make_case()
    ledger, part, competitor = _files(False)
    first = register(client, cid, ledger)
    excerpt = register(client, cid, part)
    rival = register(client, cid, competitor)
    copy = register(client, cid, ("copy.csv", ledger[1])) if another_copy else None
    replay = register(client, cid, ("rivalcopy.csv", competitor[1]))
    path = database.DATA_DIR / "uploads" / (first["source_id"] + ".csv")
    moved = path.rename(tmp_path / path.name)
    try:
        assert withdraw(client, cid, rival) == 200
    finally:
        moved.rename(path)
    if copy:
        assert withdraw(client, cid, copy) == 200
    _check(client, database, cid, first, excerpt, replay, None if copy else "registered_original_unreadable")


def test_mixed_receipt_is_not_a_physical_locator(client, database, make_case):
    cid = make_case()
    ledger, part, _ = _files(False)
    register(client, cid, _export(base_rows()[:1], "other", True))
    first = register(client, cid, ledger)
    copy = register(client, cid, ("copy.csv", ledger[1]))
    excerpt = register(client, cid, part)
    sid = first["source_id"]
    receipt = client.get(f"/api/v1/cases/{cid}/imports/{sid}").raise_for_status().json()["result"]
    assert (receipt["ok"], receipt["rows_dup"]) == (3, 1)
    a = int(first["rows"][3]["flow_id"])
    assert _row(client, cid, excerpt, 2) == ("duplicate", "transaction_valid", str(a))
    assert withdraw(client, cid, first) == 200
    # Only the withdrawing writer knows the original link for record 2
    # (physical row 3). Compare a legacy receipt and a saved locator.
    for entries in (None, {}, {"3": str(a)}, {"2": str(a + 1)}):
        _locator(database, cid, sid, entries)
        assert not duplicate_support.direct_copies(cid, [a])
    _locator(database, cid, sid, {"2": str(a)})
    assert duplicate_support.direct_copies(cid, [a]) == {(copy["source_id"], "table.csv", 3, a)}


def test_competing_write_cannot_orphan_a_posting(client, database, make_case):
    from test_folder_evidence import complete

    cid = make_case()
    ledger, _, competitor = _files(False)
    first = register(client, cid, ledger)
    copy = register(client, cid, ("copy.csv", ledger[1]))
    a = first["rows"][3]["flow_id"]
    assert withdraw(client, cid, first) == 200
    # No verified locator remains. A failed recheck of the only surviving
    # link must roll back the competing write and the retirement together.
    _locator(database, cid, first["source_id"], {"2": None})
    assert not duplicate_support.direct_copies(cid, [int(a)])
    url = f"/api/v1/cases/{cid}/imports/preview"
    view = client.post(url, files={"file": competitor}).raise_for_status().json()
    job = complete(client, cid, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "error" and job["error_code"] == "import_integrity_failed"
    cold_reopen(database)
    assert funds(client, cid) == (4, [{"currency": "CNY", "amount": "64.81"}, {"currency": "USD", "amount": "9.36"}])
    assert _links(client, cid, a) == [(copy["source_id"], 3, a)]
    assert not database.q_raw("select 1 from retired_duplicate_support where case_id=?", [cid])
