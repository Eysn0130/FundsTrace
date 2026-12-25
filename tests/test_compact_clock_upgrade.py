"""Same-ledger balance proofs across an upgrade from minute to compact-second clocks."""
import json

import pytest

from app import db, same_ledger_repeat as repeat, time_precision
from app.services import imports, upgrade_reread
from test_upgrade_reread import revert_current
from test_cross_source_support import cold_reopen
from test_identity_dedup_p0 import _commit, _flows, _send
from test_mirror_pending_groups import export_import
from test_recheck_carriers import _paid
from test_same_ledger_repeat import OPENING, _committed, _file, _records, _row
from test_same_side_pending import _upload, _withdraw
from test_table_currency_region_lifecycle import receipt as saved_receipt


def _v2(old):
    # v2 never supplied the stored clock to recognize a compact second.
    writes_seconds = time_precision.writes_seconds
    old.setattr(time_precision, "writes_seconds", lambda locator, **_: writes_seconds(locator))
    old.setattr(repeat, "VERSION", 2)
    old.setattr(repeat, "POLICY", "same-ledger-repeat-v2")
    old.setitem(imports._READING_GATES, repeat.RECEIPT_KEY, (2, repeat.REPREVIEW))
    old.setattr(upgrade_reread, "REREAD_GENERATION", 20)


CREDIT = ["20260304100000", *_row("10:00:00", "贷", "100.00", "1100.00")[1:]]
DEBIT = _row("10:00:30", "借", "50.00", "1050.00", "SYN-Z")
LATER = _row("10:01:00", "借", "50.00", "1050.00", "SYN-Z")
OTHER = _row("10:00:20", "贷", "100.00", "1100.00", "SYN-B")


@pytest.mark.parametrize("rows,expected", [
    ([CREDIT, CREDIT, DEBIT], (2, 1, 0)),                       # D3 opening
    ([CREDIT, DEBIT, DEBIT], (2, 1, 0)),                       # D3 closing
    ([OPENING, CREDIT, CREDIT, DEBIT], (3, 1, 0)),              # I7
    ([OTHER, OTHER, DEBIT, CREDIT], (3, 1, 0)),                 # Non-adjacent former competitor
])
def test_v2_preview_requires_confirmation_of_changed_clock_decisions(client, make_case, monkeypatch, rows, expected):
    cid = make_case("SYN compact clock changed")
    with monkeypatch.context() as old:
        _v2(old)
        view = _send(client, cid, "SYN.csv", _file(*rows))
    assert view["table_summary"]["accepted"] == len(rows)
    job = _committed(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", repeat.REPREVIEW), job
    assert _flows(client, cid) == [] and not _records(cid, view["import_id"])
    refreshed = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview",
                            json={"mode": view["mode"], "mapping": view["mapping"]}).raise_for_status().json()
    receipt = _commit(client, cid, refreshed)
    assert (receipt["ok"], receipt["rows_dup"], receipt["table_summary"]["unresolved"]) == expected


@pytest.mark.parametrize("rows,expected", [
    ([CREDIT, CREDIT, LATER], (2, 1, 0)),                       # D3 already folded
    ([CREDIT, LATER, LATER], (2, 1, 0)),                        # Alike in every cell, balance included: one posting
    ([OPENING, CREDIT, CREDIT, LATER], (3, 1, 0)),              # I7 already folded
    ([CREDIT, CREDIT], (2, 0, 0)),                              # Still no witness
])
def test_v2_preview_with_unchanged_clock_decisions_commits(client, make_case, monkeypatch, rows, expected):
    cid = make_case("SYN compact clock unchanged")
    with monkeypatch.context() as old:
        _v2(old)
        view = _send(client, cid, "SYN.csv", _file(*rows))
    receipt = _commit(client, cid, view)
    assert (receipt["ok"], receipt["rows_dup"], receipt["table_summary"]["unresolved"]) == expected


def test_v2_receipt_survives_package_reread_and_revert(client, make_case, monkeypatch):
    cid = make_case("SYN compact clock reread")
    # v2 already folded both pairs: a pair alike in every cell, its balance included, is one posting without the seconds
    # (ruling of 2026-12-24), so the reread finds nothing left to remove.
    compact = ["20260304 100000", *CREDIT[1:]]
    later = _row("11:00:00", "贷", "250.00", "1310.00")
    data = _file(OPENING, compact, compact, DEBIT, _row("10:05:00", "贷", "10.00", "1060.00"),
                 later, later, _row("12:00:00", "借", "40.00", "1270.00"))
    with monkeypatch.context() as old:
        _v2(old)
        view, receipt = _upload(client, cid, "SYN.csv", data)
    source = view["import_id"]
    before = _records(cid, source)
    assert receipt["readings"][repeat.RECEIPT_KEY] == "same-ledger-repeat-v2"
    assert (before[4]["disposition"], before[8]["disposition"]) == ("duplicate", "duplicate")
    assert _paid(client, cid) == (6, "1450.00", [])
    _, restored = export_import(client, cid)
    upgrade_reread.run_pending()
    state = client.get(f"/api/v1/cases/{cid}/reread").json()
    assert state["state"] == "current" and state["generation"] == upgrade_reread.REREAD_GENERATION, state
    assert (state["summary"]["removed"], state["summary"]["by_currency"]) == (0, [])
    cold_reopen(db)
    assert _paid(client, cid) == (6, "1450.00", [])
    assert _paid(client, restored) == (6, "1450.00", [])
    [active] = db.q_raw("""select s.source_id,s.readings_json from import_sources s
        join import_source_operations o using(case_id,source_id) where s.case_id=? and o.active""", [cid])
    assert json.loads(active["readings_json"])[repeat.RECEIPT_KEY] == "same-ledger-repeat-v3"
    records = _records(cid, active["source_id"])
    assert [records[n]["disposition"] for n in (4, 8)] == ["duplicate", "duplicate"]
    assert saved_receipt(client, cid, source) == receipt
    reverted = revert_current(client, cid).raise_for_status().json()
    assert reverted["state"] == "reverted"
    assert _paid(client, cid) == (6, "1450.00", [])
    assert _records(cid, source) == before
    assert saved_receipt(client, cid, source) == receipt


def test_upgrade_checks_an_opening_even_without_an_i7_label(client, make_case, monkeypatch):
    cid = make_case("SYN D3 compact clock reread")
    with monkeypatch.context() as old:
        _v2(old)
        view, receipt = _upload(client, cid, "SYN.csv", _file(CREDIT, CREDIT, DEBIT))
    assert repeat.RECEIPT_KEY not in receipt["readings"]
    assert _paid(client, cid) == (3, "250.00", [1])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert _paid(client, cid) == (2, "150.00", [])
    assert saved_receipt(client, cid, view["import_id"]) == receipt
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def _registrations(cid):
    return {source["filename"]: source for source in db.q_raw("""
        select s.filename,s.source_id,list(r.source_row order by r.record_no) physical,
               list(fs.flow_id order by r.record_no) flows,
               list(fs.disposition order by r.record_no) links,
               list(r.disposition order by r.record_no) records
        from import_sources s join import_source_operations o using(case_id,source_id)
        join import_records r using(case_id,source_id)
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        where s.case_id=? and o.active group by s.filename,s.source_id""", [cid])}


def _earlier(client, cid, monkeypatch, data):
    with monkeypatch.context() as old:
        _v2(old)
        return _upload(client, cid, "SYN-old.csv", data)


@pytest.mark.parametrize("current_first,interior", [(False, False), (True, False), (False, True)])
def test_cross_generation_copies_rebind_each_physical_row_and_revert(
        client, make_case, monkeypatch, current_first, interior):
    cid = make_case("SYN repeated original across generations")
    data = _file(*([OPENING] if interior else []), CREDIT, CREDIT, DEBIT)
    if current_first:
        copy = _upload(client, cid, "SYN-copy.csv", data)
    original = _earlier(client, cid, monkeypatch, data)
    if not current_first:
        copy = _upload(client, cid, "SYN-copy.csv", data)
        assert (copy[1]["ok"], copy[1]["rows_dup"]) == (0, 4 if interior else 3)
    before = _registrations(cid)
    assert _paid(client, cid) == ((4, "1250.00", [1]) if interior else (3, "250.00", [1]))
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(db)
    state = client.get(f"/api/v1/cases/{cid}/reread").raise_for_status().json()
    assert state["state"] == "current" and state["needs_review"] == []
    summary = state["summary"]
    assert (summary["total"], summary["removed"], summary["by_currency"][0]["removed_amount"]) == (1, 1, "100.00")
    assert _paid(client, cid) == ((3, "1150.00", []) if interior else (2, "150.00", []))
    after = _registrations(cid)
    assert set(after) == set(before) == {"SYN-old.csv", "SYN-copy.csv"}
    for name, source in after.items():
        assert source["source_id"] != before[name]["source_id"]
        assert source["physical"] == ([2, 3, 4, 5] if interior else [2, 3, 4])
        assert source["links"] == source["records"]
        assert source["flows"] == after["SYN-old.csv"]["flows"]
        first, second, following = source["flows"][-3:]
        assert first == second and first != following and None not in source["flows"]
    assert sum(row["links"].count("imported") for row in after.values()) == (3 if interior else 2)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    for view, receipt in (original, copy):
        assert saved_receipt(client, cid, view["import_id"]) == receipt
    revert_current(client, cid).raise_for_status()
    assert _registrations(cid) == before
    assert _paid(client, cid) == ((4, "1250.00", [1]) if interior else (3, "250.00", [1]))


@pytest.mark.parametrize("manual", [False, True])
def test_other_support_can_keep_both_credits_after_the_copies_are_reread(client, make_case, monkeypatch, manual):
    cid = make_case("SYN independent retained support")
    data = _file(CREDIT, CREDIT, DEBIT)
    _earlier(client, cid, monkeypatch, data)
    _upload(client, cid, "SYN-copy.csv", data)
    name = "SYN-support.csv"
    if manual:
        view = _send(client, cid, name, data)
        mapping = {key: column for key, column in view["mapping"].items() if key != "currency"}
        assert mapping != view["mapping"]
        view = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview",
                           json={"mode": view["mode"], "mapping": mapping}).raise_for_status().json()
        receipt = _commit(client, cid, view)
    else:
        # A different original without the later witness supports two distinct payments.
        view, receipt = _upload(client, cid, name, _file(CREDIT, CREDIT))
    prior = _registrations(cid)[name]
    assert prior["flows"][0] != prior["flows"][1]
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    after = _registrations(cid)[name]
    assert after["source_id"] == prior["source_id"] and after["flows"] == prior["flows"]
    assert _paid(client, cid) == (3, "250.00", [1])
    status = client.get(f"/api/v1/cases/{cid}/reread").raise_for_status().json()
    assert status["state"] in {"none", "current"}
    assert not status["summary"] or (status["summary"]["total"], status["summary"]["by_currency"]) == (0, [])
    assert [(row["source_id"], row["reason"]) for row in status["needs_review"]] == (
        [(view["import_id"], "reread_needs_review")] if manual else [])
    assert saved_receipt(client, cid, view["import_id"]) == receipt
    _withdraw(client, cid, (view, receipt))
    assert upgrade_reread.run_pending() == {"reread": int(manual), "skipped": 0}
    assert _paid(client, cid) == (2, "150.00", [])
    if manual:
        revert_current(client, cid).raise_for_status()
        assert name not in _registrations(cid)  # never resurrect the user's withdrawal


@pytest.mark.parametrize("scenario", ["unavailable", "withdraw-missing", "late-commit", "late-missing"])
def test_a_copy_outside_the_prepared_set_cannot_pin_the_old_amount(client, make_case, monkeypatch, scenario):
    cid = make_case("SYN incomplete generation")
    data = _file(CREDIT, CREDIT, DEBIT)
    _earlier(client, cid, monkeypatch, data)
    view = _send(client, cid, "SYN-copy.csv", data)
    path = imports._path(view["import_id"], ".csv")
    away = path.with_suffix(".away")
    if scenario.startswith("late-"):
        prepare = upgrade_reread._prepare

        def finish_copy(*args):
            result = prepare(*args)
            _commit(client, cid, view)
            if scenario == "late-missing":
                path.rename(away)
            return result

        with monkeypatch.context() as race:
            race.setattr(upgrade_reread, "_prepare", finish_copy)
            assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
        assert client.get(f"/api/v1/cases/{cid}/reread").json()["state"] == "waiting"
    else:
        receipt = _commit(client, cid, view)
        path.rename(away)
        assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
        [missing] = client.get(f"/api/v1/cases/{cid}/reread").json()["needs_review"]
        assert (missing["source_id"], missing["reason"]) == (view["import_id"], "source_missing")
        if scenario == "withdraw-missing":
            _withdraw(client, cid, (view, receipt))
    if scenario in ("unavailable", "late-missing"):
        away.rename(path)
    assert _paid(client, cid) == (3, "250.00", [1])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert _paid(client, cid) == (2, "150.00", [])


def test_copy_with_a_physical_column_choice_keeps_its_selected_original(client, make_case, monkeypatch):
    from test_same_ledger_repeat import HEAD

    cid = make_case("SYN manually selected summary")
    # Both columns state the same value. Selecting the second changes
    # which original supports the text, but leaves the public mapping alone.
    data = _file(*([*row[:-1], row[8]] for row in (CREDIT, CREDIT, DEBIT)), head=[*HEAD[:-1], "备注"])
    _earlier(client, cid, monkeypatch, data)
    view = _send(client, cid, "SYN-edit.csv", data)
    source = view["import_id"]
    ready = view.get("ready_evidence") or view["layout_review"]
    updated = client.post(f"/api/v1/cases/{cid}/imports/{source}/preview", json={
        "mode": view["mode"], "mapping": view["mapping"], "ready_revision": ready["revision"],
        "column_edits": [{"member_path": "table.csv", "header_row": 1, "column": 11,
                          "fields": ["summary"], "primary": "summary"}]}).raise_for_status().json()
    assert updated["mapping"] == view["mapping"]
    receipt = _commit(client, cid, updated)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = client.get(f"/api/v1/cases/{cid}/reread").json()["needs_review"]
    assert (held["source_id"], held["reason"]) == (source, "reread_needs_review")
    assert _registrations(cid)["SYN-edit.csv"]["source_id"] == source
    details = json.loads(_records(cid, source)[2]["details_json"])
    assert json.loads(details["source_text_bindings"])["fields"]["summary"] == [[9, "corroborating"], [11, "manual"]]
    assert saved_receipt(client, cid, source) == receipt


@pytest.mark.parametrize("withdrawal", ["before", "during", "reverse-batch"])
def test_replayed_copy_still_needs_reread_after_the_old_owner_is_withdrawn(
        client, make_case, monkeypatch, withdrawal):
    cid = make_case("SYN withdrawn former owner")
    data = _file(CREDIT, CREDIT, DEBIT)
    if withdrawal == "reverse-batch":
        copy = _upload(client, cid, "SYN-copy.csv", data)
    old = _earlier(client, cid, monkeypatch, data)
    if withdrawal != "reverse-batch":
        copy = _upload(client, cid, "SYN-copy.csv", data)
    assert _paid(client, cid) == (3, "250.00", [1])
    if withdrawal == "during":
        prepare = upgrade_reread._prepare

        def withdraw_before_prepare(case, original, *args):
            if original["import_id"] == old[0]["import_id"]:
                _withdraw(client, cid, old)
            return prepare(case, original, *args)

        with monkeypatch.context() as race:
            race.setattr(upgrade_reread, "_prepare", withdraw_before_prepare)
            assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    elif withdrawal == "reverse-batch":
        client.delete(f"/api/batches/{old[1]['batch_id']}", params={"case_id": cid}).raise_for_status()
    else:
        _withdraw(client, cid, old)
    cold_reopen(db)
    assert set(_registrations(cid)) == {"SYN-copy.csv"}
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(db)
    assert _paid(client, cid) == (2, "150.00", [])
    [remaining] = _registrations(cid).values()
    first, second, following = remaining["flows"]
    assert first == second and first != following
    _, again = _upload(client, cid, "SYN-again.csv", data)
    assert (again["ok"], again["rows_dup"]) == (0, 3)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert _paid(client, cid) == (2, "150.00", [])
    for view, receipt in (old, copy):
        assert saved_receipt(client, cid, view["import_id"]) == receipt


@pytest.mark.parametrize("withdraw", [False, True])
def test_an_unlinked_current_interpretation_does_not_inherit_another_reading(
        client, make_case, monkeypatch, withdraw):
    from test_same_ledger_repeat import HEAD

    cid = make_case("SYN same bytes without shared postings")
    data = _file([*CREDIT[:-1], "17.00"], [*CREDIT[:-1], "17.00"], [*DEBIT[:-1], "9.00"],
                 head=[*HEAD[:-1], "复核数额"])
    old = _earlier(client, cid, monkeypatch, data)
    name = "SYN-other1.csv"
    view = _send(client, cid, name, data)
    source = view["import_id"]
    revised = client.post(f"/api/v1/cases/{cid}/imports/{source}/preview", json={
        "mode": view["mode"], "mapping": {**view["mapping"], "amount": "复核数额"}}).raise_for_status().json()
    receipt = _commit(client, cid, revised)
    prior = _registrations(cid)[name]
    assert (receipt["ok"], receipt["rows_dup"]) == (0, 0)
    assert prior["records"] == ["unresolved"] * 3 and prior["flows"] == [None] * 3
    if withdraw:
        _withdraw(client, cid, old)
    assert upgrade_reread.run_pending() == {"reread": int(not withdraw), "skipped": 0}
    cold_reopen(db)
    assert _paid(client, cid) == ((0, None, []) if withdraw else (2, "150.00", []))
    assert _registrations(cid)[name] == prior
    assert saved_receipt(client, cid, source) == receipt
    status = client.get(f"/api/v1/cases/{cid}/reread").raise_for_status().json()
    assert status["needs_review"] == []
