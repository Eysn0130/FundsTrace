"""A legacy duplicate is a historical claim, not independent evidence of its target."""
import pytest

from app.services import import_posting_overlap as overlap
from test_archive_reused_serial import export, original
from test_cases import exported, import_package
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive
from test_proven_destinations import graph, trace
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records


def _legacy(database, cid, sid):
    # The former reader used the same mapped serial, ignoring the missing
    # independent payment number in B. Keep the original facts and receipt.
    database.x("""update import_sources set readings_json=replace(readings_json,
               ?, 'posting-identity-v11+') where case_id=? and source_id=?""",
               [f"posting-identity-v{overlap.POSTING_IDENTITY_VERSION}+", cid, sid])


def _old_claim(client, database, cid, *, incomplete=True):
    owner, a, b = original(client, cid)
    view, job = add_source(client, cid, archive([("selection.csv", export("SYN_P1"))]), "selection.zip")
    sid = view["import_id"]
    assert source_records(client, cid, sid)[0]["flow_id"] == a
    _legacy(database, cid, sid)
    if incomplete:
        for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
            database.x(f"delete from {table} where case_id=? and source_id=? and member_path='two/b.csv'",
                       [cid, owner])
        database.x("update flow_sources set flow_id=? where case_id=? and source_id=?", [b, cid, sid])
    return owner, a, b, view, job["result"]


def _facts(client, cid, *, audit):
    base = f"/api/v1/cases/{cid}"
    stats = client.get(base + "/stats").raise_for_status().json()
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "200.00"}]
    assert stats["import_coverage"]["unresolved_records"] == audit
    flows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()
    assert [r["amount"] for r in flows["items"]] == ["100.00", "100.00"]
    return {r["id"]: sorted(s["member_path"] for s in client.get(
        f"{base}/flows/{r['id']}/sources").raise_for_status().json()["items"]) for r in flows["items"]}


def _unreadable_b(monkeypatch):
    read = overlap._decode_table
    b = export("SYN-P2")
    monkeypatch.setattr(overlap, "_decode_table", lambda data, *args: [] if data == b else read(data, *args))


def test_retirement_closes_old_revision_and_current_gaps_end_at_withdrawal(client, database, make_case, monkeypatch):
    from app.services.decisions import import_queue, pending_clock

    cid = make_case()
    base = f"/api/v1/cases/{cid}"
    owner, a, b, view, receipt = _old_claim(client, database, cid)
    sid = view["import_id"]
    url = base + "/imports/" + sid
    rev = view["ready_evidence"]["revision"]
    # A stored late suggestion must remain in the audit without making the
    # old revision actionable. No provider is involved in this fixture.
    import_queue._stage(cid, sid, rev, "legacy:c6", {"field": "summary", "column": 6, "admission": "confirm_required"})
    previous = client.get(url + "/report", params={"member_path": "selection.csv"}).json()["analysis_revision"]
    [before] = database.q_raw("select record_key,details_json from import_records where source_id=?", [sid])
    assert _facts(client, cid, audit=0) == {a: ["one/a.csv"], b: ["selection.csv", "two/b.csv"]}
    _unreadable_b(monkeypatch)
    for _ in range(2):
        cold_reopen(database)
        assert _facts(client, cid, audit=1) == {a: ["one/a.csv"], b: ["two/b.csv"]}
        held = client.get(url + "/review", params={"member_path": "selection.csv", "view": "review",
                                                   "issue_index": 1}).raise_for_status().json()
        assert held["counts"] == {"all": 1, "review": 1, "accepted": 0}
        [item] = held["items"]
        assert (item["record_key"], item["source_row"], item["flow_id"], item["reason_code"]) == (
            before["record_key"], 2, None, "overlap_number_unknown")
        assert item["original"] and "流水号" in item["details"]["reason"]
        assert client.get(url).raise_for_status().json()["result"] == receipt
        assert database.q_raw("select flow_id,details_json from retired_duplicate_support where case_id=?",
                              [cid]) == [{"flow_id": int(b), "details_json": before["details_json"]}]
        params = {"member_path": "selection.csv"}
        assert client.get(url + "/report", params={**params, "expected_revision": previous}).status_code == 409
        report = client.get(url + "/report", params=params).raise_for_status().json()
        assert report["quality"]["linked_observations"] == report["quality"]["selected_transactions"] == 0
        assert report["quality"]["dispositions"] == {"unresolved": 1}
        assert client.get(url + "/column-decisions", params={"revision": rev}).status_code == 409
        assert client.post(url + "/column-decisions/apply", json={
            "manual_review": True, "preview_only": True, "ready_revision": rev}).status_code == 409
        assert client.post(url + "/column-decisions/apply", json={"ready_revision": rev, "column_decisions": [
            {"receipt_id": "legacy:c6", "confirmed_by_user": True}]}).status_code == 409
        import_queue._prune(cid)
        assert database.q_raw("""select position from import_column_decisions
                where case_id=? and import_id=? and preview_revision=?""", [cid, sid, rev]) == [{"position": "legacy:c6"}]
        [session] = client.get(base + "/imports", params={"import_id": sid}).json()["items"]
        assert not session["request"].get("ready_revision")
        assert [(m["source_id"], m["gaps"]) for m in pending_clock._members(cid)] == [(sid, 1)]
    operation = base + "/sources/" + sid + "/operation"
    client.delete(operation, params={"expected_batch_id": receipt["batch_id"]}).raise_for_status()
    assert client.delete(operation, params={"expected_batch_id": receipt["batch_id"]}).status_code == 409
    cold_reopen(database)
    assert _facts(client, cid, audit=1) == {a: ["one/a.csv"], b: ["two/b.csv"]}
    assert pending_clock._members(cid) == []
    assert client.get(url).json()["withdrawn"] and client.get(url).json()["result"] == receipt
    assert client.get(url + "/report", params=params).status_code == 409
    assert {r["flow_id"] for r in source_records(client, cid, owner)} == {a, b}


def test_physical_copy_and_registered_numbers_still_attest_their_own_payments(
        client, database, make_case, monkeypatch):
    cid = make_case()
    owner, a, b, view, _ = _old_claim(client, database, cid, incomplete=False)
    copy, _ = add_source(client, cid, export("SYN-P1"), "copy.csv")
    _legacy(database, cid, copy["import_id"])
    _unreadable_b(monkeypatch)
    cold_reopen(database)
    assert _facts(client, cid, audit=0) == {a: ["one/a.csv", "selection.csv", "table.csv"], b: ["two/b.csv"]}
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=? and member_path='two/b.csv'",
                   [cid, owner])
    cold_reopen(database)
    assert _facts(client, cid, audit=1) == {a: ["one/a.csv", "table.csv"], b: ["two/b.csv"]}
    assert source_records(client, cid, copy["import_id"])[0]["flow_id"] == a
    assert source_records(client, cid, view["import_id"])[0]["flow_id"] is None


def test_legacy_package_and_new_package_agree_without_originals(client, database, make_case, monkeypatch):
    cid = make_case()
    _old_claim(client, database, cid)
    old = exported(client, cid)
    _unreadable_b(monkeypatch)
    cold_reopen(database)
    for content in (old, exported(client, cid)):
        restored = import_package(client, content).raise_for_status().json()["case_id"]
        assert sorted(_facts(client, restored, audit=1).values()) == [["one/a.csv"], ["two/b.csv"]]
        client.delete(f"/api/cases/{restored}").raise_for_status()
        assert not database.q_raw("select 1 from retired_duplicate_support where case_id=?", [restored])
    assert len(database.q_raw("select 1 from retired_duplicate_support where case_id=?", [cid])) == 1


def test_trace_uses_only_current_links_after_refresh(client, database, make_case, monkeypatch):
    from test_trace_stale_export import _files, _usable

    cid = make_case()
    _, a, b, _, _ = _old_claim(client, database, cid)
    client.post("/api/main-accounts", json={"case_id": cid, "account": "SYN-PAY-B"}).raise_for_status()
    trace(client, cid, b)
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(a), int(b)]}).raise_for_status()
    before = graph(client, cid)
    _unreadable_b(monkeypatch)
    cold_reopen(database)
    current = graph(client, cid)
    assert current["trace_stale"] and current["analysis_revision"] != before["analysis_revision"]
    assert set(current["tracked_ids"]) == {int(a), int(b)}
    for view, bound in ((before, True), (current, True), (current, False)):
        assert all(r.status_code == 409 for r in _files(client, cid, view, bound=bound).values())
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    ready = graph(client, cid)
    assert not ready["trace_stale"] and set(ready["tracked_ids"]) == {int(a), int(b)}
    assert all(r.status_code == 409 for r in _files(client, cid, before, bound=True).values())
    _usable(client, cid, ready, 2)


def test_active_intake_uses_the_held_row_instead_of_its_frozen_count(client, database, make_case, monkeypatch):
    cid = make_case()
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    _, a, b, view, receipt = _old_claim(client, database, cid)
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    [before] = client.get(url + "/intake").raise_for_status().json()["items"]
    assert (before["accepted"], before["unresolved"]) == (1, 0)
    _unreadable_b(monkeypatch)
    cold_reopen(database)
    assert _facts(client, cid, audit=1) == {a: ["one/a.csv"], b: ["two/b.csv"]}
    [item] = client.get(url + "/intake").raise_for_status().json()["items"]
    assert (item["accepted"], item["unresolved"], item["reason"], item["status"]) == (
        0, 1, "overlap_number_unknown", "review")
    assert client.get(url).json()["result"] == receipt
    client.delete(f"/api/v1/cases/{cid}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": receipt["batch_id"]}).raise_for_status()
    [history] = client.get(url + "/intake").raise_for_status().json()["items"]
    assert (history["status"], history["accepted"], history["unresolved"], history["next_action"]) == (
        "withdrawn", 0, 0, "review_original")


def test_failed_retirement_keeps_the_journal_and_link_together(client, database, make_case, monkeypatch):
    from app.services import duplicate_support

    cid = make_case()
    _, a, b, view, _ = _old_claim(client, database, cid)
    _unreadable_b(monkeypatch)
    with pytest.raises(RuntimeError, match="synthetic rollback"), database.transaction():
        assert duplicate_support.retire(int(cid))
        raise RuntimeError("synthetic rollback")
    assert not duplicate_support.retired_sources(cid)
    assert _facts(client, cid, audit=0) == {a: ["one/a.csv"], b: ["selection.csv", "two/b.csv"]}
    [record] = source_records(client, cid, view["import_id"])
    assert (record["disposition"], record["flow_id"]) == ("duplicate", b)


def test_missing_member_of_another_payment_does_not_retire_a_supported_copy(
        client, database, make_case, monkeypatch):
    cid = make_case()
    # Same mapped number, time and amount but a different receiving account.
    unrelated = export("SYN-P2").replace(b"SYN-PAY-B", b"SYN-OTHER")
    ledger = archive([("one/a.csv", export("SYN-P1")), ("two/b.csv", unrelated)])
    owner, _ = add_source(client, cid, ledger, "ledger.zip")
    view, _ = add_source(client, cid, export("SYN_P1"), "selection.csv")
    _legacy(database, cid, view["import_id"])
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where case_id=? and source_id=? and member_path='two/b.csv'",
                   [cid, owner["import_id"]])
    read = overlap._decode_table
    monkeypatch.setattr(overlap, "_decode_table", lambda data, *args: [] if data == unrelated else read(data, *args))
    before = graph(client, cid)["analysis_revision"]
    cold_reopen(database)
    assert sorted(_facts(client, cid, audit=0).values()) == [["one/a.csv", "table.csv"], ["two/b.csv"]]
    assert graph(client, cid)["analysis_revision"] == before


def test_revert_revalidates_duplicate_support_before_returning(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread

    case = make_case()
    _, a, b, excerpt, receipt = _old_claim(client, database, case)
    url = f"/api/v1/cases/{case}"
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    assert upgrade_reread.reread_case(case) == "current"
    assert sorted(_facts(client, case, audit=0).values()) == [["one/a.csv", "selection.csv"], ["two/b.csv"]]
    _unreadable_b(monkeypatch)
    from test_upgrade_reread import revert_current
    assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
    # The reverted version is visible without another boot. Its old
    # duplicate cannot become proof again while the key original is missing.
    assert _facts(client, case, audit=1) == {a: ["one/a.csv"], b: ["two/b.csv"]}
    source = excerpt["import_id"]
    assert client.get(url + "/imports/" + source).json()["result"] == receipt
    [row] = source_records(client, case, source)
    assert (row["disposition"], row["reason_code"], row["flow_id"]) == (
        "unresolved", "overlap_number_unknown", None)


@pytest.mark.parametrize("absent", ["owner", "both", "after_previews"])
def test_loss_after_startup_is_settled_even_without_a_writable_batch(
        client, database, make_case, monkeypatch, tmp_path, absent):
    from app import analysis_snapshot
    from app.services import upgrade_reread
    from app.services.decisions import queue

    case = make_case()
    owner, a, b, view, receipt = _old_claim(client, database, case, incomplete=False)
    sid = view["import_id"]
    # The old archive could be read at opening, but its independent
    # transaction numbers were not yet in the register.
    for table in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {table} where source_id=?", [owner])
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread._mark_due()
    assert upgrade_reread.status(case)["state"] == "pending"
    assert _facts(client, case, audit=0) == {a: ["one/a.csv", "selection.csv"], b: ["two/b.csv"]}
    revision = analysis_snapshot.revision(int(case))
    def move(source):
        path = database.DATA_DIR / "uploads" / (source + ".zip")
        path.rename(tmp_path / path.name)

    if absent == "after_previews":
        prepare = upgrade_reread._prepare
        prepared = []

        def remove_before_write(*args, **kwargs):
            result = prepare(*args, **kwargs)
            prepared.append(result[0])
            if len(prepared) == 2:
                move(owner)
            return result

        monkeypatch.setattr(upgrade_reread, "_prepare", remove_before_write)
    else:
        move(owner)
        if absent == "both":
            move(sid)
    notices = []
    changed = queue.source_changed

    def delivered(cid):
        notices.append((int(cid), getattr(database._transaction_state, "depth", 0)))
        changed(cid)

    monkeypatch.setattr(queue, "source_changed", delivered)
    upgrade_reread.run_pending()
    if absent == "after_previews":
        assert len(prepared) == 2 and upgrade_reread.status(case)["state"] == "waiting"
    assert _facts(client, case, audit=1) == {a: ["one/a.csv"], b: ["two/b.csv"]}
    assert analysis_snapshot.revision(int(case)) != revision and notices == [(int(case), 0)]
    base = f"/api/v1/cases/{case}/imports/{sid}"
    assert client.get(base).raise_for_status().json()["result"] == receipt
    assert client.get(base + "/column-decisions", params={"revision": view["ready_evidence"]["revision"]}).status_code == 409
    upgrade_reread.run_pending()
    assert notices == [(int(case), 0)]
