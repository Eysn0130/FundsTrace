"""Bank endpoint evidence through the public import, replay and P5 paths."""
import io
import json

from openpyxl import Workbook
import pytest

from app import import_preview_cache, table_import
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_folder_evidence import complete
from test_import_bank_column_roles import _selection
from test_signed_amount_direction import _csv, _observations, _records, _xlsx
from test_upgrade_reread import facts, status


HEAD = ["交易时间", "本方账号", "交易对方账号", "收付标志", "交易金额（分）", "币种", "对手行名", "对方开户行",
        "自选说明", "对方银行账号"]
BAD = ["2026-07-01 13:51:00", "000-A", "000-B", "出", "102", "CNY", "弱甲", "开户甲", "甲", "000-X"]
GOOD = ["2026-07-01 13:53:01", "000-A", "000-C", "进", "201", "USD", "弱乙", "开户乙", "乙", "000-C"]


def _assert_income(client, cid):
    [row] = _observations(client, cid)
    assert (row["payer_account"], row["payee_account"], row["payer_bank"], row["currency"], row["amount"]) == (
        "000-C", "000-A", "开户乙", "USD", "2.01")


@pytest.mark.parametrize("name,encode,cold", [
    ("ledger.csv", _csv, True), ("ledger.xlsx", _xlsx, False), ("ledger.xlsx", _xlsx, True)])
def test_only_the_row_with_two_different_accounts_waits(client, database, make_case, name, encode, cold):
    cid = make_case()
    raw = encode(HEAD, [BAD, GOOD])
    view = preview(client, cid, raw, name)
    assert view["automatic"] and view["table_summary"]["reason_counts"] == {
        "conflicting_field": 1, "transaction_valid": 1}
    assert {int(x["column_index"]) for x in view["table_summary"]["mapping_evidence"]
            if x["field"] == "counter_account"} == {3, 10}
    if cold:
        import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    cold_reopen(database)
    records = _records(client, cid, view)
    assert records[2]["disposition"] == "unresolved" and records[2]["flow_id"] is None
    assert records[3]["disposition"] == "imported" and records[3]["flow_id"]
    _assert_income(client, cid)
    api = f"/api/v1/cases/{cid}/sources/{view['import_id']}"
    assert client.get(api + "/file").raise_for_status().content == raw
    client.delete(api + "/operation", params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not _observations(client, cid)


@pytest.mark.parametrize("primary,extra", [
    ("交易对手账卡号", "交易对方银行账号"), ("对方账号", "收/付方账号"), ("对方账户账号", "对方银行账号")])
def test_reselecting_one_column_cannot_hide_another(client, make_case, primary, extra):
    cid = make_case()
    headers = [*HEAD, "对方银行卡号"]
    headers[2], headers[9] = primary, extra
    view = preview(client, cid, _xlsx(headers, [[*BAD, "000-K"], [*GOOD, "000-L"]]), "book.xlsx")
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    selected = _selection(view, counter_account=primary, summary="自选说明")
    edited = client.post(url + "/preview", json=selected).raise_for_status().json()
    assert edited["mapping"]["counter_card"] == "对方银行卡号"
    assert edited["mapping"]["counter_account"] == primary
    assert client.post(url + "/commit", json=selected).status_code == 409
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, edited, ready=True)["result"]["ok"] == 1
    assert _records(client, cid, edited)[2]["reason_code"] == "conflicting_field"
    _assert_income(client, cid)
    assert _observations(client, cid)[0]["summary"] == "乙"


def _as_generation_29(old):
    old.setattr(upgrade_reread, "REREAD_GENERATION", 29)
    old.delitem(imports._READING_GATES, table_import.BANK_ENDPOINT_KEY)
    parse = imports._standalone_table

    def previous(source, **options):
        return parse(source, **{**options, "_bank_endpoints": False})

    old.setattr(imports, "_standalone_table", previous)


@pytest.mark.parametrize("changed,cold", [(True, True), (True, False), (False, True)])
def test_old_ready_compares_row_outcomes(client, make_case, monkeypatch, changed, cold):
    cid = make_case()
    blob = _xlsx(HEAD, [BAD, GOOD] if changed else [GOOD])
    with monkeypatch.context() as old:
        _as_generation_29(old)
        view = preview(client, cid, blob, "book.xlsx")
    assert view["table_summary"]["accepted"] == (2 if changed else 1)
    if cold:
        import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    if changed:
        assert (job["stage"], job["error_code"]) == ("error", "bank_endpoints_repreview")
        assert not _observations(client, cid)
        api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
        fresh = client.post(api + "/preview", json={
            "mode": view["mode"], "mapping": view["mapping"]}).raise_for_status().json()
        assert fresh["import_id"] == view["import_id"] and fresh["table_summary"]["accepted"] == 1
        assert client.post(api + "/commit", json=_selection(view)).status_code == 409
        job = complete(client, cid, fresh, ready=True)
    assert job["stage"] == "done" and job["result"]["readings"]["bank_endpoints"] == "bank-endpoints-v9"
    _assert_income(client, cid)


def _confirm_new_counter_column(client, database, cid, view, receipt, raw, check_income):
    """The new witness changes the actual mapping even if the first selection is unchanged."""
    def accounts(summary):
        return {int(x["column_index"]) for x in summary["mapping_evidence"] if x["field"] == "counter_account"}

    assert receipt["ok"] == 2 and "bank_endpoints" not in receipt["readings"]
    assert accounts(receipt["table_summary"]) == {3}
    before = facts(database, cid)
    api = f"/api/v1/cases/{cid}"
    card = api + f"/imports/{view['import_id']}"
    original = api + f"/sources/{view['import_id']}/file"
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    cold_reopen(database)
    current = status(client, cid)
    [held] = current["needs_review"]
    assert (held["source_id"], held["reason"]) == (view["import_id"], "reread_needs_review")
    assert not current["revert_available"] and current["revert_revision"] is None
    assert client.post(api + "/reread/revert", json={"expected_revision": "0" * 32}).status_code == 409
    assert facts(database, cid) == before
    assert client.get(card).raise_for_status().json()["result"] == receipt
    assert client.get(original).raise_for_status().content == raw
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}

    review = api + f"/reread/sources/{view['import_id']}/preview"
    fresh = client.post(review).raise_for_status().json()
    assert fresh["automatic"] is False and fresh["mapping"] == view["mapping"]
    assert accounts(fresh["table_summary"]) == {3, 10}
    assert fresh["table_summary"]["reason_counts"] == {"transaction_valid": 1, "conflicting_field": 1}
    assert facts(database, cid) == before
    job = complete(client, cid, fresh, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    cold_reopen(database)
    assert not status(client, cid)["needs_review"] and client.post(review).status_code == 404
    check_income(client, cid)
    assert client.get(card).raise_for_status().json()["result"] == receipt
    assert client.get(original).raise_for_status().content == raw
    source = api + f"/sources/{fresh['import_id']}"
    assert client.get(source + "/file").raise_for_status().content == raw
    client.delete(source + "/operation", params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    cold_reopen(database)
    assert not _observations(client, cid)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_generation_30_requires_confirmation_of_the_new_account_column(client, database, make_case, monkeypatch):
    cid = make_case()
    blob = _xlsx(HEAD, [BAD, GOOD])
    with monkeypatch.context() as old:
        _as_generation_29(old)
        view = preview(client, cid, blob, "book.xlsx")
        receipt = complete(client, cid, view, ready=True)["result"]
    _confirm_new_counter_column(client, database, cid, view, receipt, blob, _assert_income)


def test_a_new_witness_requires_review_even_when_both_columns_agree(client, database, make_case, monkeypatch):
    # A legacy upload is still read as legacy on restart. The user's new
    # review, opened from the v1 panel, has to be confirmable on that surface.
    cid = make_case()
    with monkeypatch.context() as old:
        _as_generation_29(old)
        view = client.post("/api/import/preview", params={"case_id": cid},
                           files={"file": ("syn.xlsx", _xlsx(HEAD, [GOOD]))}).raise_for_status().json()
        receipt = complete(client, cid, view, legacy=True)["result"]
    assert receipt["ok"] == 1
    assert {int(e["column_index"]) for e in receipt["table_summary"]["mapping_evidence"]
            if e["field"] == "counter_account"} == {3}
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, cid)["needs_review"]
    assert held["reason"] == "reread_needs_review" and facts(database, cid) == before
    api = f"/api/v1/cases/{cid}/reread/sources/{view['import_id']}/preview"
    reviewed = client.post(api).raise_for_status().json()
    assert not reviewed["automatic"] and reviewed["table_summary"]["accepted"] == 1
    assert {int(e["column_index"]) for e in reviewed["table_summary"]["mapping_evidence"]
            if e["field"] == "counter_account"} == {3, 10}
    assert complete(client, cid, reviewed, ready=True)["stage"] == "done"
    cold_reopen(database)
    _assert_income(client, cid)
    assert not status(client, cid)["needs_review"]


@pytest.mark.parametrize("alias", ["收/付方账号", "对方账户账号", "cpty_acct"])
@pytest.mark.parametrize("legacy", [False, True])
def test_account_alias_amount_and_opening_institution_are_not_exchangeable(client, make_case, alias, legacy):
    cid = make_case()
    headers = HEAD[:9] + ["受理金额", "收款方开户机构", "付款方开户机构", "交易流水号", "凭证号"]
    headers[2] = alias
    raw = _csv(headers, [BAD[:9] + ["187.12", "收款行", "付款行", "T1", "T1"],
                         GOOD[:9] + ["288.33", "收款行乙", "付款行乙", "T2", "V2"]])
    if legacy:
        view = client.post("/api/import/preview", params={"case_id": cid},
                           files={"file": ("manual.csv", raw)}).raise_for_status().json()
        url = "/api/import/repreview"
        body = dict(mode=view["mode"], case_id=cid, import_id=view["import_id"])
    else:
        view = preview(client, cid, raw)
        assert not view["automatic"]
        url = f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview"
        body = _selection(view)
    for field, column in [("counter_account", "收款方开户机构"), ("self_account", "付款方开户机构"),
                          ("counter_card", "受理金额"), ("counter_bank", "受理金额"),
                          ("counter_bank", "交易金额（分）"), ("counter_bank", alias)]:
        changed = {**view["mapping"], field: column}
        refused = client.post(url, json={**body, "mapping": changed})
        assert refused.status_code == 422 and not _observations(client, cid)
    mapped = {**view["mapping"], "summary": "自选说明"}
    good = client.post(url, json={**body, "mapping": mapped}).raise_for_status().json()
    assert good["mapping"]["counter_account"] == alias
    assert complete(client, cid, good, legacy=legacy, ready=not legacy)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["payee_account"], row["payee_bank"], row["amount"], row["summary"]) == (
        "000-B", "开户甲", "1.02", "甲")


def test_old_incompatible_selections_are_repaired_without_losing_the_memo(client, database, make_case):
    cid = make_case()
    headers = [*HEAD[:9], "付款方开户机构", "受理金额"]
    view = preview(client, cid, _csv(headers, [[*GOOD[:9], "原付款行", "101.12"]]))
    url = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    current = client.post(url + "/preview", json=_selection(view, summary="自选说明")).raise_for_status().json()
    stale = _selection(current, counter_bank="受理金额", counter_account="付款方开户机构")
    [saved] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(saved["request_json"])
    request["_readings"].pop("bank_endpoints")
    request["mapping"] = stale["mapping"]
    database.x("update import_sessions set request_json=?,mapping_json=? where import_id=?",
               [json.dumps(request), json.dumps(stale["mapping"]), view["import_id"]])
    import_preview_cache.discard(view["import_id"])
    assert client.post(url + "/commit", json=stale).status_code == 409
    assert not _observations(client, cid)
    new = client.post(url + "/preview", json=stale).raise_for_status().json()
    assert new["mapping"] == current["mapping"]
    assert client.post(url + "/commit", json=stale).status_code == 409
    assert complete(client, cid, new, ready=True)["result"]["ok"] == 1
    _assert_income(client, cid)
    assert _observations(client, cid)[0]["summary"] == "乙"


def test_physical_mapping_cannot_hide_a_second_account_or_repurpose_the_amount(client, make_case):
    cid = make_case()
    headers = ["发生时点", "已调单账户", "交易对方账号", "收付标志", "受理金额", "交易币种", "对手行名",
               "开户行", "原文", "收/付方账号", "收款方开户机构"]
    fields = dict(trade_time=1, self_account=2, counter_account=3, direction=4, amount=5, currency=6,
                  counter_bank=8, summary=9)
    for conflict in (True, False):
        raw = _csv(headers, [[*BAD[:4], "1.02", *BAD[5:9], "000-X" if conflict else "000-B", "收款行"],
                             [*GOOD[:4], "2.01", *GOOD[5:], "收款行乙"]])
        view = preview(client, cid, raw)
        api = f"/api/v1/cases/{cid}/imports/{view['import_id']}/layout-review"
        region = dict(member_path="table.csv", header_row=1, last_row=3, mode="B", mapping=fields)
        body = dict(revision=view["layout_review"]["revision"], regions=[region])
        for edit in (dict(counter_bank=10), dict(counter_account=11), dict(counter_bank=5, amount=9, summary=8)):
            bad = {**body, "regions": [{**region, "mapping": {**fields, **edit}}]}
            assert client.post(api + "/dry-run", json=bad).status_code == 422
            assert client.post(api + "/apply", json={**bad, "confirmed": True}).status_code == 422
        # Selecting the other explicit account keeps both witnesses.
        region["mapping"] = {**fields, "counter_account": 10}
        trial = client.post(api + "/dry-run", json=body).raise_for_status().json()
        first, second = trial["regions"][0]["rows"]
        assert second["preview"]["amount"] == "2.01"
        response = client.post(api + "/apply", json={**body, "confirmed": True})
        if conflict:
            assert first["reason"] == "conflicting_field" and first["preview"] is None
            assert response.status_code in (400, 422) and not _observations(client, cid)
        else:
            new = response.raise_for_status().json()
            assert new["layout_applied"] and new["mapping"]["counter_bank"] == "开户行"
            assert new["mapping"]["counter_account"] == "收/付方账号"
            assert complete(client, cid, new, ready=True)["result"]["ok"] == 2
            assert sorted((r["amount"], r["summary"]) for r in _observations(client, cid)) == [
                ("1.02", "甲"), ("2.01", "乙")]


def test_each_sheet_uses_its_own_physical_roles_and_the_package_retains_the_result(client, make_case):
    book = Workbook()
    book.active.append([*HEAD[:9], "对方银行卡号"])
    book.active.append(BAD)  # C10 is a card on this sheet.
    second = book.create_sheet("Second")
    order = [0, 1, 8, 3, 4, 5, 9, 7, 6, 2]
    for row in (HEAD, GOOD, BAD):
        second.append([row[i] for i in order])
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    cid = make_case()
    view = preview(client, cid, stream.getvalue(), "regions.xlsx")
    evidence = view["table_summary"]["mapping_evidence"]
    assert {(col["member_path"], int(col["column_index"])) for col in evidence
            if col["field"] == "counter_account"} == {
        ("worksheets/0001", 3), ("worksheets/0002", 7), ("worksheets/0002", 10)}
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 2}
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 2
    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    other = client.post("/api/cases/import", files={"file": ("case.fundcase", package)}).raise_for_status().json()
    for case in (cid, other["case_id"]):
        assert sorted((r["payer_account"], r["payee_account"], r["amount"]) for r in _observations(client, case)) == [
            ("000-A", "000-B", "1.02"), ("000-C", "000-A", "2.01")]


def test_numeric_account_uses_the_same_leading_zeros_for_competition_and_posting(client, make_case):
    book = Workbook()
    book.active.append(HEAD)
    for number, (row, account) in enumerate(((BAD, "123"), (GOOD, "00123")), 2):
        book.active.append([*row[:2], account, *row[3:9], 123])
        book.active.cell(number, 10).number_format = "00000"
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    cid = make_case()
    view = preview(client, cid, stream.getvalue(), "numbers.xlsx")
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["payer_account"], row["amount"]) == ("00123", "2.01")


@pytest.mark.parametrize("name,encode", [("card.xlsx", _xlsx), ("card.csv", _csv)])
def test_unproved_card_does_not_erase_the_independent_opening_bank(client, make_case, name, encode):
    headers = [*HEAD[:9], "未标用途"]
    headers[2] = "对方银行卡号"
    cid = make_case()
    raw = encode(headers, [BAD])
    view = preview(client, cid, raw, name)
    assert view["mapping"]["counter_bank"] == "对方开户行"
    assert view["mapping"]["counter_card"] == "对方银行卡号"
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["payee_account"], row["payee_bank"], row["amount"]) == ("", "开户甲", "1.02")


@pytest.mark.parametrize("name,encode", [("alternate.csv", _csv), ("alternate.xlsx", _xlsx)])
def test_an_extra_far_end_account_can_contradict_but_never_fill(client, make_case, name, encode):
    cid = make_case()
    raw = encode([*HEAD[:9], "对端账号"], [BAD, GOOD, ["2026-07-01 13:55:00", "000-A", "", "出",
                                                    "302", "CNY", "弱丙", "开户丙", "丙", "000-Y"]])
    view = preview(client, cid, raw, name)
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 2}
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    edited = client.post(api + "/preview", json=_selection(view, summary="自选说明")).raise_for_status().json()
    assert complete(client, cid, edited, ready=True)["result"]["ok"] == 2
    assert sorted((r["payer_account"], r["payee_account"], r["amount"]) for r in _observations(client, cid)) == [
        ("000-A", "", "3.02"), ("000-C", "000-A", "2.01")]


def test_legacy_workbook_rechecks_the_same_account_witnesses(client, make_case):
    cid = make_case()
    raw = _xlsx(HEAD, [BAD, GOOD])
    view = client.post("/api/import/preview", params={"case_id": cid},
                       files={"file": ("ledger.xlsx", raw)}).raise_for_status().json()
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, legacy=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    _assert_income(client, cid)
