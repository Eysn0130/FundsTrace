"""A newly read source field does not become a fact of a historical posting."""
import io
import json
import zipfile
from itertools import permutations, product

import pytest

from app import table_structure_reading as structure
from app.services import imports, import_posting_overlap, legacy_posting_support, upgrade_reread
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_feedback_package import _archive, _members, _mutate
from test_mirror_pending_groups import export_import
from test_ordinary_role_headers import HEAD, ROW, _commit
from test_table_structure_reading import lines
from test_upgrade_reread import status


def _book(version, *, expanded=False):
    head = HEAD.copy()
    head[6 if version == 2 else 5] = "对手名" if version == 2 else "本端户名"
    second = [["2041-02-01 08:00:10", *ROW[1:]]] if expanded else []
    return lines(head, ROW, *second)


def _preview(client, cid, raw, carrier):
    if carrier == "directory":
        return client.post(f"/api/v1/cases/{cid}/imports/directory/preview",
                           files=[("files", ("book.csv", raw))]).raise_for_status().json()
    if carrier in ("zip", "table.zip"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("table.csv" if carrier == "table.zip" else "book.csv", raw)
        return preview(client, cid, buf.getvalue(), "book.zip")
    return preview(client, cid, raw, "book.csv")


def _earlier(client, cid, monkeypatch, version, raw, carrier="csv", *, duplicate=False, manual=False, count=1):
    with monkeypatch.context() as old:
        old.setattr(structure, "summary_descriptions", lambda: False)
        old.setattr(structure, "holder_names", lambda: False)
        old.setattr(structure, "role_headers", lambda: version >= 3)
        old.setattr(structure, "POLICY", f"table-structure-reading-v{version}")
        old.setattr(upgrade_reread, "REREAD_GENERATION", {1: 4, 2: 9, 3: 11}[version])
        old.setitem(imports._READING_GATES, "table_structure", (version, structure.REPREVIEW))
        view = _preview(client, cid, raw, carrier)
        if manual:
            ready = view.get("ready_evidence") or view["layout_review"]
            view = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview", json={
                "mode": view["mode"], "mapping": {**view["mapping"], "counter_name": "本方户名"},
                "ready_revision": ready["revision"]}).raise_for_status().json()
        saved = _commit(client, cid, view)["result"]
    assert (saved["ok"], saved["rows_dup"]) == ((0, count) if duplicate else (count, 0))
    assert saved["readings"]["table_structure"] == f"table-structure-reading-v{version}"
    return saved


def _facts(client, cid):
    rows = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").raise_for_status().json()["items"]
    return sorted((r["trade_time"], r["amount"], r["payer_name"], r["payee_name"]) for r in rows)


def _withdraw(client, cid, receipt):
    client.delete(f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/operation",
                  params={"expected_batch_id": receipt["batch_id"]}).raise_for_status()


@pytest.mark.parametrize("carrier", ["csv", "zip", "directory"])
@pytest.mark.parametrize("version", [2, 3])
def test_current_support_outlives_the_old_registration_without_adding_a_payment(
        client, database, make_case, monkeypatch, carrier, version):
    cid = make_case(f"SYN historical support {version} {carrier}")
    raw = _book(version)
    original = _earlier(client, cid, monkeypatch, version, raw, carrier)
    cold_reopen(database)
    upgrade_reread.run_pending()
    [held] = status(client, cid)["needs_review"]
    assert held["source_id"] == original["source_id"]
    before = [(ROW[0], "10.01", ROW[5] if version == 2 else "", ROW[6] if version == 3 else "")]
    assert _facts(client, cid) == before
    view = _preview(client, cid, raw, carrier)
    second = _commit(client, cid, view)["result"]
    assert (second["ok"], second["rows_dup"]) == (0, 1)
    base = f"/api/v1/cases/{cid}"
    [entry] = client.get(base + f"/imports/{view['import_id']}/records").raise_for_status().json()["items"]
    note = json.loads(entry["details"]["table_structure_basis"])["duplicate_support"]
    assert note["reading"] == f"table-structure-reading-v{version}"
    assert note["not_adopted"] == (["payee_name"] if version == 2 else ["payer_name", "self_name"])
    assert note["observed_sha256"] != entry["details"]["flow_sha256"]
    assert client.get(base + f"/imports/{original['source_id']}").json()["result"] == original
    if carrier == "csv":
        assert client.get(base + f"/sources/{second['source_id']}/file").content == raw
        [review] = client.get(base + f"/imports/{view['import_id']}/review",
                              params={"member_path": "table.csv"}).raise_for_status().json()["items"]
        assert review["original"][6 if version == 2 else 5]["value"] == (ROW[6] if version == 2 else ROW[5])
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == before
    # A package carries batches and no upload sessions.
    batches = client.get("/api/batches", params={"case_id": restored}).raise_for_status().json()
    [first_id] = [item["id"] for item in batches if item["rows_imported"] == 1]
    [second_id] = [item["id"] for item in batches if item["rows_dup"] == 1]
    client.delete(f"/api/batches/{first_id}", params={"case_id": restored}).raise_for_status()
    assert _facts(client, restored) == before
    client.delete(f"/api/batches/{second_id}", params={"case_id": restored}).raise_for_status()
    assert _facts(client, restored) == []
    _withdraw(client, cid, original)
    cold_reopen(database)
    # Booked as if the old registration had never been imported: with both names, as the file that is left writes them
    # (withdrawal_rejudge). The payment and its amount are the same.
    written = [(ROW[0], "10.01", ROW[5], ROW[6])]
    assert _facts(client, cid) == written
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == written
    for case in (cid, restored):
        expanded = _preview(client, case, _book(version, expanded=True), carrier)
        receipt = _commit(client, case, expanded)["result"]
        # A name only one of the two readings holds tells no payments apart (posting-identity-v14).
        assert (receipt["ok"], receipt["rows_dup"], receipt["table_summary"]["unresolved"]) == (1, 1, 0)
        assert _facts(client, case) == [*written, ("2041-02-01 08:00:10", "10.01", ROW[5], ROW[6])]
    # The larger export states the payment too, and keeps it.
    _withdraw(client, cid, second)
    assert _facts(client, cid) == [*written, ("2041-02-01 08:00:10", "10.01", ROW[5], ROW[6])]


def test_imported_package_and_missing_original_do_not_authorize_history_links(client, make_case, monkeypatch):
    cid = make_case("SYN no prior original")
    raw = _book(2)
    old = _earlier(client, cid, monkeypatch, 2, raw)
    _, restored = export_import(client, cid)
    source = imports._path(old["source_id"], ".csv")
    source.write_bytes(raw.replace(b"10.01", b"10.00"))
    for case in (restored, cid):
        receipt = _commit(client, case, preview(client, case, raw))["result"]
        assert receipt["table_summary"]["reason_counts"] == {"conflicting_field": 1}
        assert not receipt["ok"] and not receipt["rows_dup"]
        assert _facts(client, case) == [(ROW[0], "10.01", ROW[5], "")]


def test_new_support_does_not_authorize_tampered_ledger_or_flow(client, make_case, monkeypatch, tmp_path):
    cid = make_case("SYN support tamper")
    raw = _book(3)
    first = _earlier(client, cid, monkeypatch, 3, raw)
    assert _commit(client, cid, preview(client, cid, raw))["result"]["rows_dup"] == 1
    beside, _ = export_import(client, cid)
    _withdraw(client, cid, first)
    alone, _ = export_import(client, cid)
    # The file supports the payment beside the first one, and books it itself once that has left (withdrawal_rejudge).
    for exported, disposition in ((beside, "duplicate"), (alone, "imported")):
        for table, sql in [
            ("flows", "update entries set amount=11.11"),
            ("flows", "update entries set payer_name='合成修改'"),
            ("flows", "update entries set self_account='SYN-OTHER'"),
            ("import_records", f"""update entries set details_json=json_merge_patch(details_json,
              '{{"flow_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}}')
              where disposition='{disposition}'"""),
            ("import_records", f"""update entries set details_json=json_merge_patch(details_json, json_object(
              'source_ledger_evidence', cast(json_merge_patch(json_extract_string(details_json,'$.source_ledger_evidence'),
              '{{"row":{{"payee_name":"合成篡改"}}}}') as varchar))) where disposition='{disposition}'"""),
        ]:
            members = _members(exported)
            _mutate(members, table, sql, tmp_path)
            rejected = client.post("/api/cases/import", files={"file": ("changed.fundcase", _archive(members))})
            assert rejected.status_code == 400, (table, disposition)


def _legacy_journal(client, database, make_case, second, raw, carrier="csv", *, relabelled=False):
    # Rebuild the old faulty journal from an independent ordinary parse:
    # it used this later observation's digest and ledger with the earlier flow.
    fresh = make_case(f"SYN later observation {second['batch_id']}")
    current = _commit(client, fresh, _preview(client, fresh, raw, carrier))["result"]
    [evidence] = database.q_raw("select details_json from import_records where source_id=?", [current["source_id"]])
    database.x("update import_records set details_json=? where source_id=?",
               [evidence["details_json"], second["source_id"]])
    database.x("""update import_sessions set request_json=json_merge_patch(request_json,
               '{"_posting_identity_interpretation":7}') where import_id=?""", [second["source_id"]])
    if not relabelled:
        [recorded] = database.q_raw("select readings_json from import_sources where source_id=?", [second["source_id"]])
        former = recorded["readings_json"].replace(
            f"posting-identity-v{import_posting_overlap.POSTING_IDENTITY_VERSION}+", "posting-identity-v7+")
        assert former != recorded["readings_json"]
        database.x("update import_sources set readings_json=? where source_id=?", [former, second["source_id"]])
    return evidence


@pytest.mark.parametrize("version", [2, 3])
def test_pre_v8_duplicate_exports_against_both_local_readings_without_editing_the_journal(
        client, database, make_case, monkeypatch, version):
    cid = make_case("SYN old duplicate journal")
    raw = _book(version)
    first = _earlier(client, cid, monkeypatch, version, raw)
    second = _commit(client, cid, preview(client, cid, raw))["result"]
    [aligned] = database.q_raw("select details_json from import_records where source_id=?", [second["source_id"]])
    evidence = _legacy_journal(client, database, make_case, second, raw, relabelled=version == 3)
    before = _facts(client, cid)
    for withdrawn in (False, True):
        if withdrawn:
            _withdraw(client, cid, first)
        _, restored = export_import(client, cid)
        assert _facts(client, restored) == before
        assert database.q_raw("select details_json from import_records where source_id=?", [second["source_id"]]) == [evidence]
    # A matching canonical hash alone cannot attest a different source owner.
    changed = json.loads(aligned["details_json"])
    ledger = json.loads(changed["source_ledger_evidence"])
    ledger["row"]["self_name"] = "合成错误户名"
    changed["source_ledger_evidence"] = json.dumps(ledger)
    database.x("update import_records set details_json=? where source_id=?", [json.dumps(changed), second["source_id"]])
    assert client.get(f"/api/cases/{cid}/export").status_code == 409
    database.x("update import_records set details_json=? where source_id=?", [evidence["details_json"], second["source_id"]])
    path = imports._path(second["source_id"], ".csv")
    path.write_bytes(raw.replace(b"10.01", b"10.00"))
    assert client.get(f"/api/cases/{cid}/export").status_code == 409


@pytest.mark.parametrize("field,value", [("balance", "61.09"), ("trade_no", "SYN-REF-22"),
                                         ("counter_name", "合成丙")])
def test_manual_role_changes_are_not_blank_fields_supplied_by_a_new_reading(
        client, make_case, monkeypatch, field, value):
    cid = make_case("SYN manual historic conflict")
    raw = lines([*HEAD, "备用列"], [*ROW, value])
    first = _earlier(client, cid, monkeypatch, 1, raw)
    view = preview(client, cid, raw)
    ready = view.get("ready_evidence") or view["layout_review"]
    body = {"mode": view["mode"], "mapping": {**view["mapping"], field: "备用列"},
            "ready_revision": ready["revision"]}
    base = f"/api/v1/cases/{cid}"
    updated = client.post(base + f"/imports/{view['import_id']}/preview", json=body).raise_for_status().json()
    second = _commit(client, cid, updated)["result"]
    assert second["rows_dup"] == second["ok"] == 0
    assert second["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    assert client.get(base + f"/imports/{first['source_id']}").json()["result"] == first
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == [(ROW[0], "10.01", ROW[5], ROW[6])]


def test_withdrawal_between_preview_and_confirmation_needs_fresh_consent(
        client, make_case, monkeypatch):
    cid = make_case("SYN withdrawn during review")
    raw = _book(2)
    earlier = _earlier(client, cid, monkeypatch, 2, raw)
    view = preview(client, cid, raw)
    _withdraw(client, cid, earlier)
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "preview_history_changed")
    assert _facts(client, cid) == []


@pytest.mark.parametrize("first_kind,second_kind,count", [
    ("csv", "table.zip", 1), ("table.zip", "csv", 1), ("csv", "csv", 2)])
def test_legacy_package_uses_each_matching_original_once(client, database, make_case, monkeypatch,
                                                         first_kind, second_kind, count):
    cid = make_case("SYN earlier containers")
    raw = _book(2)
    if count > 1:
        unrelated = _earlier(client, cid, monkeypatch, 1, raw, manual=True)
        _withdraw(client, cid, unrelated)
    first = _earlier(client, cid, monkeypatch, 2, raw, first_kind)
    if count > 1:
        for _ in range(2):
            _earlier(client, cid, monkeypatch, 2, raw, first_kind, duplicate=True)
    later = set()
    for _ in range(count):
        second = _commit(client, cid, _preview(client, cid, raw, second_kind))["result"]
        assert second["rows_dup"] == 1
        _legacy_journal(client, database, make_case, second, raw, second_kind)
        later.add(second["source_id"])
    calls = []
    original = legacy_posting_support._replay

    def watch(stream, session, keys):
        calls.append(session["import_id"])
        return original(stream, session, keys)

    monkeypatch.setattr(legacy_posting_support, "_replay", watch)
    for withdrawn in (False, True):
        if withdrawn:
            _withdraw(client, cid, first)
        calls.clear()
        _, restored = export_import(client, cid)
        assert _facts(client, restored) == [(ROW[0], "10.01", ROW[5], "")]
        assert later <= set(calls) and len(calls) == len(set(calls)) == count + 1
        if count > 1:
            assert unrelated["source_id"] not in calls
    if count == 1:
        earlier_file = imports._path(first["source_id"], ".csv" if first_kind == "csv" else ".zip")
        earlier_file.write_bytes(b"SYN broken older file")
        assert client.get(f"/api/cases/{cid}/export").status_code == 409


def test_legacy_export_uses_another_verified_original_if_the_first_is_damaged(
        client, database, make_case, monkeypatch):
    cid = make_case("SYN historical reprint originals")
    raw = _book(2)
    originals = [_earlier(client, cid, monkeypatch, 2, raw, duplicate=bool(index)) for index in range(2)]
    later = _commit(client, cid, preview(client, cid, raw))["result"]
    _legacy_journal(client, database, make_case, later, raw)
    imports._path(originals[0]["source_id"], ".csv").write_bytes(b"SYN damaged original")
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == [(ROW[0], "10.01", ROW[5], "")]
    imports._path(originals[1]["source_id"], ".csv").write_bytes(b"SYN damaged original")
    assert client.get(f"/api/cases/{cid}/export").status_code == 409


@pytest.mark.parametrize("legacy", [False, True])
def test_promoted_support_still_prevents_a_second_payment(client, database, make_case, monkeypatch, legacy):
    cid = make_case("SYN promoted support")
    raw = _book(2)
    old = _earlier(client, cid, monkeypatch, 2, raw)
    upgrade_reread.run_pending()
    current = _commit(client, cid, preview(client, cid, raw))["result"]
    assert current["rows_dup"] == 1
    view = client.post(f"/api/v1/cases/{cid}/reread/sources/{old['source_id']}/preview").raise_for_status().json()
    assert _commit(client, cid, view)["stage"] == "done"
    [journal] = database.q_raw("select disposition from import_records where source_id=?", [current["source_id"]])
    assert journal["disposition"] == "imported"
    if legacy:
        _legacy_journal(client, database, make_case, current, raw)
    cold_reopen(database)
    _, restored = export_import(client, cid)
    for case in (cid, restored):
        # The one posting is found again and the row beside it is new: none is left open (posting-identity-v14).
        job = _commit(client, case, preview(client, case, _book(2, expanded=True)))
        assert (job["result"]["ok"], job["result"]["rows_dup"], job["result"]["table_summary"]["unresolved"]) == (1, 1, 0)
        # That row writes the other party as well (counterparty_copies).
        assert _facts(client, case) == [(ROW[0], "10.01", ROW[5], ROW[6]),
                                        ("2041-02-01 08:00:10", "10.01", ROW[5], ROW[6])]


@pytest.mark.parametrize("heading", ["本笔支付唯一编号", "银行记账凭证号", "交易流水号", "序号", None])
def test_each_historical_posting_accounts_for_at_most_one_independent_payment(
        client, make_case, monkeypatch, heading):
    cid = make_case(f"SYN earlier multiplicity {heading}")
    head = [*HEAD[:6], "对手名"] + ([heading] if heading else [])
    first = [*ROW, "SYN-TX-0001"] if heading else ROW
    last = [*ROW, "SYN-TX-0002"] if heading else ROW
    raw = lines(head, first)
    earlier = _earlier(client, cid, monkeypatch, 2, raw)
    for _ in range(2):
        assert _commit(client, cid, preview(client, cid, raw))["result"]["rows_dup"] == 1
    _withdraw(client, cid, earlier)
    # Put the row with the other number first, so position alone cannot decide.
    # The file states two payments and the case held one of them: that one is a repeat, the other counts, and
    # neither is left open (posting-identity-v14: the fuller export says how many there are).
    numbered = heading not in (None, "序号")
    view = preview(client, cid, lines(head, last, first))
    job = _commit(client, cid, view)
    assert (job["result"]["ok"], job["result"]["rows_dup"], job["result"]["table_summary"]["unresolved"]) == (1, 1, 0)
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    assert [r["disposition"] for r in records] == (
        ["imported", "duplicate"] if numbered else ["duplicate", "imported"])
    assert len(_facts(client, cid)) == 2


@pytest.mark.parametrize("field,value", [("balance", "66.77"), ("counter_name", "合成另名"),
                                         ("trade_no", "SYN-R88")])
def test_pre_v8_ready_needs_new_consent_for_a_new_history_hold(
        client, database, make_case, monkeypatch, field, value):
    cid = make_case(f"SYN accepted v7 {field}")
    raw = lines([*HEAD, "备用列"], [*ROW, value])
    with monkeypatch.context() as old:
        old.setattr(import_posting_overlap, "POSTING_IDENTITY_VERSION", 7)
        view = preview(client, cid, raw)
        ready = view.get("ready_evidence") or view["layout_review"]
        view = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview", json={
            "mode": view["mode"], "mapping": {**view["mapping"], field: "备用列"},
            "ready_revision": ready["revision"]}).raise_for_status().json()
        assert view["table_summary"]["accepted"] == 1
    _earlier(client, cid, monkeypatch, 2, raw)
    cold_reopen(database)
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "posting_identity_repreview")
    assert database.q_raw("select count(*) n from import_sources where case_id=?", [cid]) == [{"n": 1}]
    assert _facts(client, cid) == [(ROW[0], "10.01", ROW[5], ROW[6])]


@pytest.mark.parametrize("carrier", ["csv", "zip", "directory"])
def test_f75_does_not_count_balance_proved_reprints_as_new_postings(client, make_case, monkeypatch, carrier):
    cid = make_case(f"SYN proved historical repeat {carrier}")
    head = [*HEAD[:6], "对手名", "余额"]
    first = [*ROW, "110.00"]
    raw = lines(head, first)
    old = _earlier(client, cid, monkeypatch, 2, raw, carrier)
    assert _commit(client, cid, _preview(client, cid, raw, carrier))["result"]["rows_dup"] == 1
    _withdraw(client, cid, old)
    # The two identical debits together would leave 99.99. The balance
    # chain 120.01 -> 110.00 -> 105.00 has room for just one of them.
    opening = ["2041-01-01 08:01:12", *ROW[1:3], "贷", "100.00", *ROW[5:], "120.01"]
    closing = ["2041-01-01 09:05:30", *ROW[1:3], "借", "5.00", *ROW[5:], "105.00"]
    combined = lines(head, opening, first, first, closing)
    receipt = _commit(client, cid, _preview(client, cid, combined, carrier))["result"]
    # One of the two is the posting the case holds, the other its reprint (posting-identity-v14): none is left open.
    assert (receipt["ok"], receipt["rows_dup"], receipt["table_summary"]["unresolved"]) == (2, 2, 0)
    _, restored = export_import(client, cid)
    assert [row[1] for row in _facts(client, restored)] == ["100.00", "10.01", "5.00"]


@pytest.mark.parametrize("confirmed", [False, True])
def test_each_older_flow_can_withhold_one_new_occurrence_in_a_file(client, make_case, monkeypatch, confirmed):
    cid = make_case("SYN two independent earlier postings")
    head = [*HEAD[:6], "对手名"]
    raw = lines(head, ROW, ROW)
    with monkeypatch.context() as old:
        old.setattr(structure, "role_headers", lambda: False)
        old.setattr(structure, "POLICY", "table-structure-reading-v2")
        old.setitem(imports._READING_GATES, "table_structure", (2, structure.REPREVIEW))
        before = _commit(client, cid, preview(client, cid, raw))["result"]
    assert before["ok"] == 2
    assert _commit(client, cid, preview(client, cid, raw))["result"]["rows_dup"] == 2
    _withdraw(client, cid, before)
    middle = [*ROW[:-1], ""] if confirmed else ROW
    after = _commit(client, cid, preview(client, cid, lines(head, ROW, middle, ROW)))["result"]
    # The file lists three and the case holds two of them (posting-identity-v14): one is new and none left open.
    assert (after["ok"], after["rows_dup"], after["table_summary"]["unresolved"]) == (1, 2, 0)
    assert len(_facts(client, cid)) == 3


@pytest.mark.parametrize("carrier", ["csv", "zip", "directory"])
@pytest.mark.parametrize("blank_first,duplicated,extra_blank", [
    (False, False, False), (True, True, False), (False, True, True)])
def test_a_confirmed_reuse_cannot_also_hold_another_payment(
        client, make_case, monkeypatch, carrier, blank_first, duplicated, extra_blank):
    cid = make_case(f"SYN accounted posting {carrier}")
    head = [*HEAD[:6], "对手名"]
    blank = [*ROW[:-1], ""]
    raw = lines(head, ROW)
    _earlier(client, cid, monkeypatch, 2, raw, carrier)
    if duplicated:
        assert _commit(client, cid, _preview(client, cid, raw, carrier))["result"]["rows_dup"] == 1
    later = [blank, ROW] if blank_first else [ROW, blank]
    if extra_blank:
        later.append(blank)
    result = _commit(client, cid, _preview(client, cid, lines(head, *later), carrier))["result"]
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (len(later) - 1, 1, 0)
    assert len(_facts(client, cid)) == len(later)
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == _facts(client, cid)


@pytest.mark.parametrize("variant", ["empty", "moved", "different_number", "no_number", "same_number"])
def test_an_earlier_observation_survives_reordered_columns_and_empty_extras(
        client, make_case, monkeypatch, variant):
    cid = make_case(f"SYN earlier heading alignment {variant}")
    numbered = variant != "no_number"
    head = [*HEAD[:6], "对手名"] + (["交易流水号"] if numbered else [])
    first = [*ROW, "SYN-0001"] if numbered else ROW
    _earlier(client, cid, monkeypatch, 2, lines(head, first))
    later = ["2041-01-01 09:01:31", *ROW[1:]] + (["SYN-0002"] if numbered else [])
    change = variant == "different_number"
    if change:
        first = [*ROW, "SYN-0003"]
    expanded = [[*head, "附加列"], [*first, "合成说明" if variant == "same_number" else ""], [*later, ""]]
    if variant == "moved":
        expanded = [[*r[4:], *r[:4]] for r in expanded]
    result = _commit(client, cid, preview(client, cid, lines(*expanded)))["result"]
    # The row of the earlier file is found again by its cells, whatever the order of the columns (posting-identity-v14).
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == ((2, 0, 0) if change else (1, 1, 0))
    assert len(_facts(client, cid)) == (3 if change else 2)


@pytest.mark.parametrize("missing", [(0,), (1,), (0, 1)])
def test_a_readable_copy_of_the_same_record_can_authorize_the_replay(
        client, make_case, monkeypatch, missing):
    cid = make_case("SYN two earlier copies")
    raw = _book(2)
    copies = [_earlier(client, cid, monkeypatch, 2, raw, duplicate=bool(index)) for index in range(2)]
    for index in missing:
        imports._path(copies[index]["source_id"], ".csv").write_bytes(b"SYN damaged original")
    result = _commit(client, cid, preview(client, cid, raw))["result"]
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (
        (0, 0, 1) if len(missing) == 2 else (0, 1, 0))
    assert _facts(client, cid) == [(ROW[0], "10.01", ROW[5], "")]


@pytest.mark.parametrize("earlier_name", [ROW[6], "", "合成另名", None])
def test_ancillary_columns_never_replace_the_original_value(
        client, make_case, monkeypatch, earlier_name):
    cid = make_case("SYN ancillary extension")
    head = [*HEAD[:6], "对手名"]
    old = lines(HEAD[:6], ROW[:6]) if earlier_name is None else lines(head, [*ROW[:6], earlier_name])
    _earlier(client, cid, monkeypatch, 2, old)
    expanded = lines([*head, "附加列"], [*ROW, "合成说明"])
    result = _commit(client, cid, preview(client, cid, expanded))["result"]
    # Only a cell both files write and write otherwise makes another payment (ruling of 2026-12-24): the old reading
    # left the name aside, and the original cell still speaks. A name the old file leaves out or blank does not.
    other = earlier_name == "合成另名"
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == ((1, 0, 0) if other else (0, 1, 0))
    assert len(_facts(client, cid)) == 1 + other


@pytest.mark.parametrize("heading", ["交易流水号", "本笔支付唯一编号"])
def test_one_old_payment_still_accounts_for_both_prints_of_its_number(
        client, make_case, monkeypatch, heading):
    cid = make_case("SYN reprinted payment number")
    head = [*HEAD[:6], "对手名", heading]
    first = [*ROW, "SYN-0001"]
    _earlier(client, cid, monkeypatch, 2, lines(head, first))
    expanded = lines(head, first, first, [*ROW, "SYN-0002"])
    result = _commit(client, cid, preview(client, cid, expanded))["result"]
    # Both prints of the first number are the registered payment (posting-identity-v14): the second one is new.
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (1, 2, 0)
    assert len(_facts(client, cid)) == 2


def _set_frozen_structure(database, source_id, version, *, legacy_key=False):
    [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source_id])
    request = json.loads(session["request_json"])
    readings = request[imports.READINGS_KEY]
    readings[structure.RECEIPT_KEY] = version
    if legacy_key:
        request[structure.SESSION_KEY] = readings.pop(structure.RECEIPT_KEY)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), source_id])
    # Upgrading a reading in place can advance the label without rewriting the request.
    label = structure.POLICY if legacy_key else structure.POLICIES[version - 1]
    database.x("update import_sources set readings_json=json_merge_patch(readings_json, "
               "json_object('table_structure', ?)) where source_id=?", [label, source_id])


@pytest.mark.parametrize("legacy_key", [False, True])
def test_legacy_export_replays_registered_v1_heading_aliases(
        client, database, make_case, monkeypatch, legacy_key):
    cid = make_case("SYN v1 original headings")
    raw = lines(["入账时间", *HEAD[1:4], "发生额", HEAD[5], "对手名"], ROW)
    earlier = _earlier(client, cid, monkeypatch, 1, raw)
    # This heading records a posting date (DATE_ONLY_HEADINGS), not a clock.
    before = [("2041-01-01 00:00:00", "10.01", ROW[5], "")]
    assert _facts(client, cid) == before
    later = _commit(client, cid, preview(client, cid, raw))["result"]
    assert later["rows_dup"] == 1
    _legacy_journal(client, database, make_case, later, raw)
    if legacy_key:
        _set_frozen_structure(database, earlier["source_id"], 1, legacy_key=True)
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == before


@pytest.mark.parametrize("version", [3, 4])
def test_legacy_export_preserves_the_later_registrations_frozen_reading(
        client, database, make_case, monkeypatch, version):
    cid = make_case("SYN frozen reading of later support")
    raw = _book(2)
    _earlier(client, cid, monkeypatch, 2, raw)
    later = _commit(client, cid, preview(client, cid, raw))["result"]
    evidence = _legacy_journal(client, database, make_case, later, raw)
    assert structure.DETAIL_FIELD not in json.loads(evidence["details_json"])
    _set_frozen_structure(database, later["source_id"], version)
    _, restored = export_import(client, cid)
    [projected] = database.q_raw("select details_json from import_records where case_id=? and disposition='duplicate'",
                                 [restored])
    basis = json.loads(json.loads(projected["details_json"])[structure.DETAIL_FIELD])
    assert basis["policy"] == structure.POLICIES[version - 1]
    assert basis["duplicate_support"]["reading"] == structure.POLICIES[1]
    assert _facts(client, restored) == [(ROW[0], "10.01", ROW[5], "")]


def _orders(values):
    return sorted({"".join(order) for order in permutations(values)})


def test_historical_capacity_matches_exhaustive_assignments_with_fixed_and_flexible_reuses():
    # All sets of verified alternatives for two confirmed postings and
    # possible matches for two unresolved ones over four historical flows.
    choices = [{i + 1 for i in range(4) if mask & (1 << i)} for mask in range(16)]
    for left, right, a, b in product([s for s in choices if 1 not in s],
                                      [s for s in choices if 2 not in s], choices, choices):
        reuses = {1: left, 2: right}
        pending = {("row", 1): a, ("row", 2): b}
        allowed = {("flow", 1): left | {1}, ("flow", 2): right | {2}, **pending}
        feasible = (tuple(fid for fid in assignment if fid is not None)
                    for assignment in product(allowed["flow", 1], allowed["flow", 2], a | {None}, b | {None}))
        best = max(len(ids) for ids in feasible if len(ids) == len(set(ids)))
        matched = import_posting_overlap._historical_matching(reuses, pending, sorted)
        assert {("flow", 1), ("flow", 2)} <= matched.keys()
        assert all(fid in allowed[key] for key, fid in matched.items())
        assert len(set(matched.values())) == len(matched) == best


@pytest.mark.parametrize("carrier,old_order,new_order", [
    (carrier, old, new)
    for labels, carriers in (("A_", ("csv", "zip", "directory")), ("AB_", ("csv",)),
                             ("AA_", ("csv",)), ("A__", ("csv",)))
    for carrier in carriers for old in _orders(labels) for new in _orders(labels)])
def test_all_orders_of_interchangeable_reuses_and_old_observations(
        client, database, make_case, monkeypatch, carrier, old_order, new_order):
    cid = make_case(f"SYN old observations {old_order} {new_order}")
    head = [*HEAD[:6], "对手名"]
    values = {"A": ROW, "B": [*ROW[:-1], "合成丙"], "_": [*ROW[:-1], ""]}
    original = lines(head, *(values[k] for k in old_order))
    old = _earlier(client, cid, monkeypatch, 2, original, carrier, count=len(old_order))
    extra = ["2041-01-01 09:01:31", *ROW[1:]]
    expanded = lines(head, *(values[k] for k in new_order), extra)
    result = _commit(client, cid, _preview(client, cid, expanded, carrier))["result"]
    # The old reading left the names out. The same cells are the same rows, in whatever order (posting-identity-v14).
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (1, len(old_order), 0)
    # Each payment goes by the other party its own row writes, never by that of another equal in all else.
    names = {"A": ROW[6], "B": "合成丙", "_": ""}
    booked = database.q_raw("""select v.payee_name from flow_sources f join effective_flows v on v.case_id=f.case_id and v.id=f.flow_id
        where f.case_id=? and f.source_id=? order by f.source_row""", [cid, old["source_id"]])
    assert [row["payee_name"] for row in booked] == [names[k] for k in old_order]
    assert _facts(client, cid) == sorted((ROW[0], "10.01", ROW[5], names[k]) for k in old_order) + [
        (extra[0], "10.01", ROW[5], ROW[6])]
    # Each supports one of the earlier rows, and none a second one.
    linked = database.q_raw("""
        select a.source_row from import_records a
        join flow_sources f on f.source_id=a.source_id and f.source_row=a.record_no and f.case_id=a.case_id
        join flow_sources g on g.case_id=f.case_id and g.flow_id=f.flow_id
        where f.case_id=? and f.source_id=? and g.source_id=? order by a.source_row
        """, [cid, old["source_id"], result["source_id"]])
    assert [r["source_row"] for r in linked] == list(range(2, 2 + len(old_order)))


@pytest.mark.parametrize("heading", ["银行记账凭证号", "本笔支付唯一编号"])
@pytest.mark.parametrize("carrier", ["csv", "zip", "directory"])
def test_an_unnamed_cell_does_not_hide_an_independent_issued_number(
        client, make_case, monkeypatch, carrier, heading):
    cid = make_case(f"SYN issued number beside unnamed cell {carrier}")
    head = [*HEAD[:6], "对手名", heading, ""]
    first = [*ROW, "SYN-001", "SYN-AUX"]
    raw = lines(head, first)
    _earlier(client, cid, monkeypatch, 2, raw, carrier)
    assert _commit(client, cid, _preview(client, cid, raw, carrier))["result"]["rows_dup"] == 1
    later = lines(head, [*ROW, "SYN-002", "SYN-AUX"])
    result = _commit(client, cid, _preview(client, cid, later, carrier))["result"]
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (1, 0, 0)
    assert len(_facts(client, cid)) == 2


@pytest.mark.parametrize("heading", ["银行记账凭证号", "序号"])
def test_unnamed_differences_alone_do_not_disprove_a_possible_repeat(
        client, make_case, monkeypatch, heading):
    cid = make_case("SYN unnamed differences")
    head = [*HEAD[:6], "对手名", heading, ""]
    raw = lines(head, [*ROW, "SYN-001", "SYN-AUX-1"])
    _earlier(client, cid, monkeypatch, 2, raw)
    assert _commit(client, cid, preview(client, cid, raw))["result"]["rows_dup"] == 1
    later = lines(head, [*ROW, "SYN-002" if heading == "序号" else "SYN-001", "SYN-AUX-2"])
    result = _commit(client, cid, preview(client, cid, later))["result"]
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (0, 0, 1)
    assert len(_facts(client, cid)) == 1


@pytest.mark.parametrize("carrier,headings,reverse", [
    ("csv", ["银行记账凭证号", ""], False),
    ("zip", ["本笔支付唯一编号", ""], True),
    ("directory", ["银行记账凭证号", "", "本笔支付唯一编号", ""], True),
    ("csv", ["本笔支付唯一编号", "", "银行记账凭证号", ""], False),
])
@pytest.mark.parametrize("support", [False, True])
def test_old_evidence_checks_every_issued_number_before_unnamed_differences(
        client, database, make_case, monkeypatch, carrier, headings, reverse, support):
    cid = make_case("SYN extended issuing ledger")
    head = [*HEAD[:6], "对手名"]
    # Each row has its own minute. The longer file changes every unnamed
    # value and appends one new payment. One differing independent number
    # excludes a repeat even if a second number agrees.
    samples = [
        ("SYN-A-001", "SYN-A-001", "", "", True),
        ("SYN-B-001", "SYN-B-002", "", "", False),
        ("SYN-C-001", "SYN-C-001-X", "", "", False),
        ("SYN-D-001", "syn-d-001", "", "", True),
        ("", "", "", "", support),
        ("SYN-E-001", "", "", "", support),
        ("", "SYN-F-001", "", "", support),
        ("—", "—", "", "", support),
    ]
    if len(headings) == 4:
        samples.extend([
            ("", "", "SYN-G-001", "SYN-G-001", True),
            ("SYN-H-001", "SYN-H-001", "SYN-I-001", "SYN-I-002", False),
            ("SYN-J-001", "SYN-J-002", "SYN-K-001", "SYN-K-001", False),
        ])
    old, new, expected = [], [], []
    for index, (first, later, other, changed, hold) in enumerate(samples):
        base = [f"2041-01-01 09:{index:02d}:30", *ROW[1:]]
        old.append([*base, *[first, "SYN-AUX-1", other, "SYN-P-1"][:len(headings)]])
        tail = [later, "SYN-AUX-2", changed, "SYN-P-2"][:len(headings)]
        new.append([*base, *(tail[::-1] if reverse else tail)])
        expected.append("unresolved" if hold else "imported")
    raw = lines([*head, *headings], *old)
    _earlier(client, cid, monkeypatch, 2, raw, carrier, count=len(old))
    if support:
        repeated = _commit(client, cid, _preview(client, cid, raw, carrier))["result"]
        assert repeated["rows_dup"] == len(old)
    if reverse:
        new.reverse()
        expected.reverse()
    extra = ["SYN-L-002", "SYN-AUX-3", "", ""][:len(headings)]
    new.append(["2041-01-01 09:00:31", *ROW[1:], *(extra[::-1] if reverse else extra)])
    expected.append("imported")
    expanded = lines([*head, *(headings[::-1] if reverse else headings)], *new)
    result = _commit(client, cid, _preview(client, cid, expanded, carrier))["result"]
    records = database.q_raw("select disposition from import_records where case_id=? and source_id=? "
                             "and source_row>1 order by source_row", [cid, result["source_id"]])
    assert [r["disposition"] for r in records] == expected
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (
        expected.count("imported"), 0, expected.count("unresolved"))
    assert len(_facts(client, cid)) == len(old) + expected.count("imported")


@pytest.mark.parametrize("heading", ["序号", "商户订单号", "原交易流水号"])
def test_a_row_or_related_number_alone_is_not_an_issued_match(client, make_case, monkeypatch, heading):
    cid = make_case("SYN not this payment")
    head = [*HEAD[:6], "对手名", heading, ""]
    _earlier(client, cid, monkeypatch, 2, lines(head, [*ROW, "SYN-001", "SYN-AUX-1"]))
    expanded = lines(head, [*ROW, "SYN-001", "SYN-AUX-2"])
    result = _commit(client, cid, preview(client, cid, expanded))["result"]
    assert (result["ok"], result["rows_dup"], result["table_summary"]["unresolved"]) == (1, 0, 0)
    assert len(_facts(client, cid)) == 2


def test_unverifiable_legacy_export_names_the_import_and_withdrawal_clears_it(
        client, database, make_case, monkeypatch):
    # P6: a pre-v8 duplicate whose originals are all gone blocks the package.
    # The refusal names the registration, and withdrawing it keeps the payment.
    cid = make_case("SYN unverifiable history")
    raw = _book(2)
    earlier = _earlier(client, cid, monkeypatch, 2, raw)
    later = _commit(client, cid, preview(client, cid, raw))["result"]
    _legacy_journal(client, database, make_case, later, raw)
    before = _facts(client, cid)
    imports._path(earlier["source_id"], ".csv").write_bytes(b"SYN damaged original")
    refused = client.get(f"/api/cases/{cid}/export")
    assert refused.status_code == 409
    [name] = [row["filename"] for row in database.q_raw("select filename from import_sources where source_id=?",
                                                         [later["source_id"]])]
    detail = refused.json()["detail"]
    assert f"「{name}」（" in detail and "删除后不少流水" in detail and "「删除导入」" in detail
    _withdraw(client, cid, later)
    assert _facts(client, cid) == before
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == before


def test_a_named_import_whose_own_original_is_damaged_is_deleted_without_losing_a_payment(
        client, database, make_case, monkeypatch):
    cid = make_case("SYN damaged later original")
    raw = _book(2)
    _earlier(client, cid, monkeypatch, 2, raw)
    later = _commit(client, cid, preview(client, cid, raw))["result"]
    _legacy_journal(client, database, make_case, later, raw)
    before = _facts(client, cid)
    imports._path(later["source_id"], ".csv").write_bytes(b"SYN damaged original")
    refused = client.get(f"/api/cases/{cid}/export")
    assert refused.status_code == 409 and "删除后不少流水" in refused.json()["detail"]
    _withdraw(client, cid, later)
    assert _facts(client, cid) == before
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == before


def test_unverifiable_promoted_history_is_restored_by_uploading_the_file_again(
        client, database, make_case, monkeypatch):
    cid = make_case("SYN unverifiable promoted history")
    raw = _book(2)
    old = _earlier(client, cid, monkeypatch, 2, raw)
    upgrade_reread.run_pending()
    current = _commit(client, cid, preview(client, cid, raw))["result"]
    # Read again beside it the old source states the payment as well (posting-identity-v14): withdraw it. The later one
    # keeps the payment as the old one read it only where it cannot be judged again (withdrawal_rejudge): its original
    # is away at that moment.
    kept = imports._path(current["source_id"], ".csv")
    away = kept.rename(kept.with_name("away"))
    _withdraw(client, cid, old)
    away.rename(kept)
    _legacy_journal(client, database, make_case, current, raw)
    imports._path(old["source_id"], ".csv").write_bytes(b"SYN damaged original")
    refused = client.get(f"/api/cases/{cid}/export")
    assert refused.status_code == 409
    assert "删除后会少 1 笔流水" in refused.json()["detail"] and "手头有该原文件" in refused.json()["detail"]
    _withdraw(client, cid, current)
    # The promoted registration held the only payment; the same file read
    # again by this version is the same payment, read as a fresh case reads it.
    assert _facts(client, cid) == []
    _commit(client, cid, preview(client, cid, raw))
    fresh = make_case("SYN fresh reading")
    _commit(client, fresh, preview(client, fresh, raw))
    assert _facts(client, cid) == _facts(client, fresh)
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == _facts(client, fresh)
