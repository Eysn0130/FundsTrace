"""Ordinary ledger regions keep their own witnesses, even in a package."""
import io
import json

from openpyxl import Workbook
import pytest

from app import import_preview_cache, table_archive
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview as standalone
from test_bank_endpoint_reading import BAD, GOOD, HEAD
from test_cross_source_support import cold_reopen
from test_folder_evidence import complete, entities, preview
from test_signed_amount_direction import _csv, _observations, _records, _xlsx
from test_upgrade_reread import facts, status


def _income(client, cid):
    [row] = _observations(client, cid)
    assert (row["amount"], row["currency"], row["payer_bank"]) == ("2.01", "USD", "开户乙")
    registry = {entry["entity_id"]: entry["account_number"] for entry in entities(client, cid)["entities"]}
    for side, account in (("payer", "000-C"), ("payee", "000-A")):
        endpoint = row[side + "_account"]
        assert row["raw_" + side + "_account"] == account
        assert (registry[endpoint] if endpoint.startswith("fte_") else endpoint) == account
    return row


@pytest.mark.parametrize("zipped", [False, True])
@pytest.mark.parametrize("name,encode", [("sheet.csv", _csv), ("sheet.xlsx", _xlsx)])
@pytest.mark.parametrize("cold", [False, True])
def test_archive_competing_accounts(client, database, make_case, monkeypatch, name, encode, zipped, cold):
    cid = make_case()
    view = preview(client, cid, [(name, encode(HEAD, [BAD, GOOD]))], zipped=zipped, scope_bank=None)
    with monkeypatch.context() as cache:
        if cold:
            import_preview_cache.discard(view["import_id"])
        else:
            def unexpected_parse(*args, **kwargs):
                raise AssertionError("The current sealed preview should be reused")
            cache.setattr(imports, "_parse", unexpected_parse)
        job = complete(client, cid, view, ready=True)
    cold_reopen(database)
    assert view["automatic"] and view["table_summary"]["reason_counts"] == {
        "transaction_valid": 1, "conflicting_field": 1}
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    assert job["result"]["readings"]["bank_endpoints"] == "bank-endpoints-v2"
    records = _records(client, cid, view)
    assert (records[2]["disposition"], records[2]["reason_code"], records[2]["flow_id"]) == (
        "unresolved", "conflicting_field", None)
    assert "source_ledger_evidence" not in records[2]["details"]
    assert records[3]["disposition"] == "imported" and records[3]["flow_id"] == _income(client, cid)["id"]
    ledger = json.loads(records[3]["details"]["source_ledger_evidence"])
    assert (ledger["direction"], ledger["row"]["payer_account"], ledger["row"]["payee_account"],
            ledger["row"]["self_account"], ledger["row"]["amount"], ledger["row"]["currency"]) == (
        "in", "000-C", "000-A", "000-A", "2.01", "USD")
    api = f"/api/v1/cases/{cid}"
    assert client.get(api + f"/imports/{view['import_id']}").raise_for_status().json()["result"] == job["result"]
    client.delete(api + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not _observations(client, cid)


@pytest.mark.parametrize("carrier", ["single", "directory", "zip"])
@pytest.mark.parametrize("first", ["bank31", "declared", "tiered"])
def test_ordinary_sheet_beside_another_layout(client, make_case, carrier, first):
    from test_bank31_variants import HEADERS, VALUES
    from test_direction_recheck import HEADER, row
    from test_xlsx_tiered_headers import UP, DOWN, TWO_TIER_ROW, workbook
    special, amount = {
        "bank31": ([HEADERS, [VALUES.get(h, "") for h in HEADERS]], "1.25"),
        "declared": ([HEADER, row("X2", "125")], "1.25"),
        "tiered": ([UP, DOWN, TWO_TIER_ROW], "3.01"),
    }[first]
    blob = workbook(special, [HEAD, BAD, GOOD])
    cid = make_case()
    view = (standalone(client, cid, blob, "book.xlsx") if carrier == "single" else
            preview(client, cid, [("book.xlsx", blob)], scope_bank=None, zipped=carrier == "zip"))
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    reasons = view["table_summary"]["reason_counts"]
    assert reasons.get("conflicting_field") == 1, (reasons, job.get("error_code"))
    assert job["stage"] == "done"
    # Only the standalone reader supports direction declarations and
    # tiered headers. A sibling must not opt these archive rows into it.
    if carrier != "single" and first != "bank31":
        pending = {"missing_direction": 1} if first == "declared" else {"unknown_table": 3}
        assert reasons == {**pending, "conflicting_field": 1, "transaction_valid": 1}
        _income(client, cid)
    else:
        assert sorted(r["amount"] for r in _observations(client, cid)) == sorted([amount, "2.01"])


@pytest.mark.parametrize("carrier", ["single", "directory", "zip"])
def test_account_witnesses_follow_the_new_header(client, make_case, carrier):
    cid = make_case()
    before = [*HEAD[:9], "对方银行卡号"]
    order = [0, 1, 8, 3, 4, 5, 9, 7, 6, 2]
    raw = _csv(before, [BAD, *[[r[i] for i in order] for r in (HEAD, BAD, GOOD)]])
    view = (standalone(client, cid, raw) if carrier == "single" else
            preview(client, cid, [("book.csv", raw)], scope_bank=None, zipped=carrier == "zip"))
    assert view["table_summary"]["reason_counts"].get("conflicting_field") == 1
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 2
    assert sorted(r["amount"] for r in _observations(client, cid)) == ["1.02", "2.01"]


def _generation_30(old):
    # Generation 30 stored 1 in every session, even though only standalone
    # tables actually received the reading. Reproduce that producer.
    old.setattr(upgrade_reread, "REREAD_GENERATION", 30)
    old.setitem(imports._READING_GATES, "bank_endpoints", (1, "bank_endpoints_repreview"))
    parse = table_archive.parse

    def previous(source, **options):
        return parse(source, **{**options, "bank_endpoints": False})

    old.setattr(table_archive, "parse", previous)


@pytest.mark.parametrize("zipped,cold,changed", [
    (False, False, True), (False, True, True), (True, False, True), (True, True, True),
    (True, True, False), (False, False, False),
])
def test_old_ready_uses_the_original_archive_reading(client, database, make_case, monkeypatch, zipped, cold, changed):
    cid = make_case()
    payload = _csv(HEAD, [BAD, GOOD] if changed else [GOOD])
    with monkeypatch.context() as old:
        _generation_30(old)
        view = preview(client, cid, [("rows.csv", payload)], zipped=zipped, scope_bank=None)
    assert view["table_summary"]["accepted"] == (2 if changed else 1)
    if cold:
        import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    if changed:
        assert (job["stage"], job["error_code"]) == ("error", "bank_endpoints_repreview")
        assert not _observations(client, cid)
        api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
        body = dict(mode=view["mode"], mapping=view["mapping"])
        refreshed = client.post(api + "/preview", json=body).raise_for_status().json()
        assert refreshed["table_summary"]["accepted"] == 1
        stale = {**body, "ready_revision": view["ready_evidence"]["revision"], "mark_accounts": []}
        assert client.post(api + "/commit", json=stale).status_code == 409
        job = complete(client, cid, refreshed, ready=True)
    assert job["stage"] == "done" and job["result"]["readings"]["bank_endpoints"] == "bank-endpoints-v2"
    cold_reopen(database)
    _income(client, cid)


@pytest.mark.parametrize("name,encode", [("sheet.csv", _csv), ("sheet.xlsx", _xlsx)])
def test_generation_31_replays_zip_once_and_can_revert(client, database, make_case, monkeypatch, name, encode):
    cid = make_case()
    with monkeypatch.context() as old:
        _generation_30(old)
        view = preview(client, cid, [(name, encode(HEAD, [BAD, GOOD]))], zipped=True, scope_bank=None)
        receipt = complete(client, cid, view, ready=True)["result"]
    assert receipt["ok"] == 2 and "bank_endpoints" not in receipt["readings"]
    before = facts(database, cid)
    api = f"/api/v1/cases/{cid}"
    card = api + f"/imports/{view['import_id']}"
    original = api + f"/sources/{view['import_id']}/file"
    raw = client.get(original).raise_for_status().content
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    current = status(client, cid)
    assert current["revert_available"] and current["summary"]["removed"] == 1, current
    _income(client, cid)
    assert client.get(card).raise_for_status().json()["result"] == receipt
    assert client.get(original).raise_for_status().content == raw
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert client.post(api + "/reread/revert").raise_for_status().json()["state"] == "reverted"
    cold_reopen(database)
    assert facts(database, cid) == before
    assert client.get(card).raise_for_status().json()["result"] == receipt
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


@pytest.mark.parametrize("as_directory", [True, False])
def test_plain_region_in_desktop_intake(client, make_case, monkeypatch, as_directory):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case()
    raw = _csv([*HEAD, "账面余额", "可用余额"], [[*BAD, "88.22", "80.11"], [*GOOD, "20.01", "20.01"]])
    view = (preview(client, cid, [("rows.csv", raw)], scope_bank=None) if as_directory else
            standalone(client, cid, raw))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    _income(client, cid)


def test_ordinary_ledger_with_optional_trailing_cells(client, make_case, monkeypatch):
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid = make_case()
    view = standalone(client, cid, _csv([*HEAD, "交易IP地址"], [[*BAD, ""], GOOD]))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    _income(client, cid)


def _instrument_workbook(kind):
    book = Workbook()
    page = book.active
    if kind == "card":
        page.append([*HEAD[:2], "对方银行卡号", *HEAD[3:9], "未标用途"])
        page.append(GOOD)
        expected = ""
    else:
        page.append(HEAD)
        page.append([*GOOD[:2], 123, *GOOD[3:9], "00123"])
        page.cell(2, 3).number_format = "00000"
        expected = "00123"
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue(), expected


@pytest.mark.parametrize("kind", ["card", "padded"])
def test_projection_uses_only_the_admitted_instrument(client, database, make_case, kind):
    cid = make_case()
    blob, expected = _instrument_workbook(kind)
    view = preview(client, cid, [("rows.xlsx", blob)], scope_bank=None)
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done", job
    cold_reopen(database)
    [row] = _observations(client, cid)
    evidence = json.loads(_records(client, cid, view)[2]["details"]["resolution_evidence"])
    payer = evidence["endpoints"]["payer"]
    assert row["raw_payer_account"] == expected and row["amount"] == "2.01"
    assert (payer["account"], payer["card"]) == (expected, "")
    registry = {entry["entity_id"]: entry["account_number"] for entry in entities(client, cid)["entities"]}
    assert (registry[row["payer_account"]] if row["payer_account"] else "") == expected


def test_multi_region_does_not_extend_the_scope_of_a_note(client, make_case):
    cid = make_case()
    header = [*HEAD, "端点说明"]
    raw = _csv(header, [[*BAD, ""], header, [*GOOD, "对方银行账号仅供查询"]])
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("book.csv", raw)})
    assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_table_file"
    assert not _observations(client, cid)


def test_directory_replay_keeps_original_for_review(client, database, make_case, monkeypatch):
    cid = make_case()
    with monkeypatch.context() as old:
        _generation_30(old)
        view = preview(client, cid, [("rows.csv", _csv(HEAD, [BAD, GOOD]))], scope_bank=None)
        receipt = complete(client, cid, view, ready=True)["result"]
    assert receipt["ok"] == 2 and "bank_endpoints" not in receipt["readings"]
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    [item] = status(client, cid)["needs_review"]
    assert (item["source_id"], item["reason"]) == (view["import_id"], "reread_needs_review")
    assert facts(database, cid) == before
    card = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    assert client.get(card).raise_for_status().json()["result"] == receipt


def test_standalone_generation_30_keeps_its_row_check(client, make_case, monkeypatch):
    cid = make_case()
    with monkeypatch.context() as old:
        _generation_30(old)
        view = standalone(client, cid, _xlsx(HEAD, [BAD, GOOD]), "rows.xlsx")
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["readings"]["bank_endpoints"] == "bank-endpoints-v1"
    _income(client, cid)


def test_nested_xls_keeps_physical_witnesses_and_survives_package(client, make_case):
    from test_folder_evidence import archive
    from xls_fixtures import workbook

    cid = make_case()
    blob = workbook([("Synthetic", [HEAD, BAD, GOOD])])
    view = preview(client, cid, [("part.zip", archive([("rows.xls", blob)]))], scope_bank=None)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    _income(client, cid)
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    other = client.post("/api/cases/import", files={"file": ("case.fundcase", package)}).raise_for_status().json()
    _income(client, other["case_id"])


def test_counter_check_in_first_region_does_not_exclude_a_plain_second_region(client, make_case):
    cid = make_case()
    raw = _csv(HEAD, [BAD, [*HEAD[:-1], "附注"], [*GOOD[:-1], "原报说明"]])
    view = standalone(client, cid, raw)
    assert view["table_summary"]["reason_counts"] == {
        "conflicting_field": 1, "repeated_header": 1, "transaction_valid": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    _income(client, cid)


def test_resolution_only_change_requires_fresh_preview(client, make_case, monkeypatch):
    blob, _ = _instrument_workbook("padded")
    cid = make_case()
    with monkeypatch.context() as old:
        _generation_30(old)
        view = preview(client, cid, [("rows.xlsx", blob)], scope_bank=None)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 1}
    job = complete(client, cid, view, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", "bank_endpoints_repreview")
    assert not _observations(client, cid)


def test_far_end_can_refute_but_not_supply_the_missing_counterparty(client, make_case):
    cid = make_case()
    missing = ["2026-07-01 13:55:00", "000-A", "", "出", "302", "CNY", "弱丙", "开户丙", "丙", "000-Y"]
    blob = _csv([*HEAD[:-1], "对端账号"], [BAD, GOOD, missing])
    view = preview(client, cid, [("rows.csv", blob)], scope_bank=None)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": 2, "conflicting_field": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 2
    assert sorted((r["amount"], r["raw_payer_account"], r["raw_payee_account"])
                  for r in _observations(client, cid)) == [("2.01", "000-C", "000-A"), ("3.02", "000-A", "")]


def test_future_reading_cannot_reuse_a_current_cached_plan(client, database, make_case):
    cid = make_case()
    view = preview(client, cid, [("rows.csv", _csv(HEAD, [GOOD]))], scope_bank=None)
    [saved] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(saved["request_json"])
    request["_readings"]["bank_endpoints"] = 999
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    job = complete(client, cid, view, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", "bank_endpoints_repreview")
    assert not _observations(client, cid)
