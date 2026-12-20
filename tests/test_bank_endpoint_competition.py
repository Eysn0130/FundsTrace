"""One physical ledger, including its contradicting cells, across import routes."""
from functools import partial
import io
import json

import pytest

from app import import_preview_cache, importer, table_archive, table_import
from app.services import imports
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive, complete, preview as member_preview
from test_import_bank_column_roles import _selection
from test_signed_amount_direction import _csv, _observations, _records, _xlsx


HEAD = ["交易时间", "本方账号", "交易对方账号", "收付标志", "交易金额（分）", "币种", "自选附记", "对方开户行", "自选说明"]
BAD = ["2026-07-01 13:51:00", "000101", "000201", "出", "102", "CNY", "弱甲", "开户甲", "甲", "000901"]
GOOD = ["2026-07-01 13:53:01", "000101", "000202", "进", "201", "USD", "弱乙", "开户乙", "乙", "000202"]


@pytest.fixture(autouse=True)
def endpoint_reading(monkeypatch):
    """Exercise the new table reading before the shared generation is registered."""
    if table_import.BANK_ENDPOINT_VERSION == 2:
        monkeypatch.setattr(table_import, "BANK_ENDPOINT_VERSION", 3)
        monkeypatch.setitem(imports._READING_GATES, "bank_endpoints", (3, "bank_endpoints_repreview"))
        monkeypatch.setitem(importer.SOURCE_READINGS, "bank_endpoints",
                            importer.SOURCE_READINGS["bank_endpoints"] | {"bank-endpoints-v3"})
        monkeypatch.setattr(imports, "_parse_read", partial(imports._parse_read, bank_endpoints=3))


def _check_income(client, database, cid, view):
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    assert job["result"]["readings"]["bank_endpoints"] == "bank-endpoints-v3"
    cold_reopen(database)
    records = _records(client, cid, view)
    assert (records[2]["reason_code"], records[2]["flow_id"]) == ("conflicting_field", None)
    [row] = _observations(client, cid)
    assert records[3]["flow_id"] == row["id"]
    assert (row["raw_payer_account"], row["raw_payee_account"], row["payer_bank"],
            row["currency"], row["amount"]) == ("000202", "000101", "开户乙", "USD", "2.01")
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + f"/imports/{view['import_id']}").raise_for_status().json()["result"] == job["result"]
    client.delete(base + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not _observations(client, cid)


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "directory", "zip"])
@pytest.mark.parametrize("heading", ["对方记账账号", "对方交易账号", "对方银行帐户"])
def test_counter_competition(client, database, make_case, carrier, heading):
    cid = make_case()
    data = (_xlsx if carrier == "xlsx" else _csv)([*HEAD, heading], [BAD, GOOD])
    view = (preview(client, cid, data, "book." + carrier) if carrier in ("csv", "xlsx") else
            member_preview(client, cid, [("book.csv", data)], zipped=carrier == "zip", scope_bank=None))
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    _check_income(client, database, cid, view)


@pytest.mark.parametrize("field,heading,value", [
    ("counter_account", "对方户名", "合成乙"),
    ("self_account", "收款方账号", "000901"),
    ("counter_account", "交易卡号", "000901"),
])
def test_role_conflict_preserves_originals(client, make_case, field, heading, value):
    cid = make_case()
    raw = _csv([*HEAD, heading], [[*GOOD[:-1], value]])
    view = preview(client, cid, raw)
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    attempted = _selection(view, **{field: heading})
    revised = client.post(base + "/preview", json=attempted).raise_for_status().json()
    assert not revised["automatic"]
    assert revised["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    [example] = revised["table_summary"]["unresolved_examples"]
    assert example["source_row"] == 2
    cells = json.loads(example["details"]["source_field_evidence"])
    original = 2 if field == "self_account" else 3
    assert {(10, heading, value), (original, HEAD[original - 1], GOOD[original - 1])} <= {
        (c["column_index"], c["column"], c["raw"]) for c in cells}
    [choice] = [e for e in revised["table_summary"]["mapping_evidence"]
                if e["field"] == field and e["basis"] == "manual_override"]
    assert choice["original_column_index"] == str(original)
    assert client.post(base + "/commit", json=attempted).status_code == 409
    assert not _observations(client, cid)
    restored = client.post(base + "/preview", json=_selection(revised, **view["mapping"])).raise_for_status().json()
    assert restored["table_summary"]["reason_counts"] == view["table_summary"]["reason_counts"]
    assert restored["mapping"] == view["mapping"]


def test_compact_clock_and_endpoint_competition(client, database, make_case):
    cid = make_case()
    data = _csv([*HEAD, "对方银行账号"], [[r[0].replace("-", ""), *r[1:]] for r in (BAD, GOOD)])
    view = preview(client, cid, data)
    assert view["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    _check_income(client, database, cid, view)


@pytest.mark.parametrize("heading", ["对方记账账号", "对方交易账号", "对方帐户"])
def test_check_only_column_cannot_supply_missing_endpoint(client, make_case, heading):
    cid = make_case()
    missing = [*BAD[:2], "", *BAD[3:]]
    raw = _csv([*HEAD, heading], [missing, GOOD])
    view = preview(client, cid, raw)
    assert view["mapping"]["counter_account"] == HEAD[2]
    job = complete(client, cid, view, ready=True)
    assert job["result"]["ok"] == 2
    assert sorted((r["raw_payer_account"], r["raw_payee_account"], r["amount"])
                  for r in _observations(client, cid)) == [("000101", "", "1.02"), ("000202", "000101", "2.01")]


def test_manual_correction_has_its_own_provenance(client, database, make_case):
    cid = make_case()
    raw = _csv([*HEAD, "往来编号"], [[*GOOD[:-1], "000777"]])
    view = preview(client, cid, raw)
    base = f"/api/v1/cases/{cid}"
    api = base + f"/imports/{view['import_id']}"
    body = _selection(view, counter_account="往来编号")
    revised = client.post(api + "/preview", json=body).raise_for_status().json()
    assert not revised["automatic"] and revised["mapping"]["counter_account"] == "往来编号"
    assert _selection(revised)["ready_revision"] != body["ready_revision"]
    assert client.post(api + "/commit", json=body).status_code == 409
    import_preview_cache.discard(view["import_id"])
    receipt = complete(client, cid, revised, ready=True)["result"]
    assert receipt["ok"] == 1
    cold_reopen(database)
    [entry] = [e for e in receipt["table_summary"]["mapping_evidence"] if e["field"] == "counter_account"]
    assert (entry["basis"], entry["header_row"], entry["column_index"], entry["original_column_index"],
            entry["original_column"]) == ("manual_override", "1", "10", "3", HEAD[2])
    [row] = _observations(client, cid)
    assert (row["raw_payer_account"], row["raw_payee_account"], row["amount"]) == ("000777", "000101", "2.01")
    assert "resolution_evidence" not in _records(client, cid, revised)[2]["details"]
    assert client.get(base + f"/sources/{view['import_id']}/file").raise_for_status().content == raw


def test_reselecting_after_a_column_move_keeps_each_physical_witness(client, database, make_case):
    cid = make_case()
    head = [*HEAD, "对方银行帐户", "对方交易账号"]

    def moved(row):
        return [*row[:2], row[-1], *row[3:9], row[2], row[2]]

    raw = _csv(head, [moved(BAD), moved(GOOD)])
    view = preview(client, cid, raw)
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    for name in (head[2], head[9]):
        view = client.post(api + "/preview", json=_selection(view, counter_account=name)).raise_for_status().json()
        assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
        [example] = view["table_summary"]["unresolved_examples"]
        cells = json.loads(example["details"]["source_field_evidence"])
        assert {(c["column_index"], c["raw"]) for c in cells} >= {(3, "000901"), (10, "000201"), (11, "000201")}
    _check_income(client, database, cid, view)


def test_multi_region_csv_uses_each_header(client, make_case):
    cid = make_case()
    head = [*HEAD, "对方记账账号"]
    order = [0, 1, 8, 3, 4, 5, 9, 7, 6, 2]
    raw = _csv(head, [BAD, *[[r[i] for i in order] for r in (head, GOOD, BAD)]])
    view = preview(client, cid, raw)
    assert view["table_summary"]["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert view["table_summary"]["reason_counts"] == {
        "conflicting_field": 2, "repeated_header": 1, "transaction_valid": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    records = _records(client, cid, view)
    for number, expected in [(2, {3, 10}), (5, {7, 10})]:
        fields = json.loads(records[number]["details"]["source_field_evidence"])
        assert {item["column_index"] for item in fields} == expected


def test_compact_clock_never_repairs_a_bad_stamp_or_other_clock(client, make_case):
    cid = make_case()
    data = _csv([*HEAD, "对方银行账号", "交易日期时间"], [
        [stamp, *GOOD[1:], other] for stamp, other in [
            ("20260229 13:53:01", ""), ("20260701 24:00:00", ""),
            ("20260701 13:53:01", "2026-07-01 13:53:02"), ("20260701 13:53:01", GOOD[0])]])
    view = preview(client, cid, data)
    assert view["table_summary"]["reason_counts"] == {"invalid_time": 2, "conflicting_time": 1, "transaction_valid": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert row["trade_time"] == GOOD[0]
    values = json.loads(_records(client, cid, view)[5]["details"]["source_time_evidence"])["values"]
    assert [(v["column_index"], v["raw"]) for v in values] == [(1, "20260701 13:53:01"), (11, GOOD[0])]


@pytest.mark.parametrize("version", [1, 2])
def test_frozen_standalone_readings_keep_the_original_outcome(version):
    def read(rows):
        return table_import.parse(_csv([*HEAD, "对方记账账号"], rows), suffix=".csv",
                                  profile=table_import.VOUCHER_REFERENCE_PROFILE, _auto_event_profile=True,
                                  _structure_reading=True, _bank_endpoints=version)
    plan = read([BAD, GOOD])
    assert plan["bank_endpoints"] == "bank-endpoints-v1"
    assert [(r["payer_account"], r["payee_account"]) for r in plan["rows"]] == [
        ("000101", ""), ("", "000101")]
    with pytest.raises(table_import.TableImportError, match="紧凑时钟"):
        read([["20260701 13:53:01", *GOOD[1:]]])


def test_an_untyped_choice_cannot_hide_a_conflicting_payee(client, make_case):
    cid = make_case()
    data = _csv([*HEAD, "收款方账号", "往来编号"], [[*GOOD[:-1], "000901", "000901"]])
    view = preview(client, cid, data)
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    revised = client.post(api + "/preview", json=_selection(view, self_account="往来编号")).raise_for_status().json()
    assert revised["table_summary"]["reason_counts"] == {"conflicting_field": 1}


@pytest.mark.parametrize("name", ["book.csv", "book.xlsx"])
def test_repreview_preserves_same_side_competition(client, make_case, name):
    cid = make_case()
    data = (_csv if name.endswith(".csv") else _xlsx)(
        [*HEAD, "本人账号"], [BAD, [*GOOD[:-1], GOOD[1]]])
    view = preview(client, cid, data, name)
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    current = client.post(api + "/preview", json=_selection(view, summary="自选说明")).raise_for_status().json()
    assert current["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    moved = client.post(api + "/preview", json=_selection(current, self_account="本人账号")).raise_for_status().json()
    assert moved["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    assert complete(client, cid, moved, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["raw_payer_account"], row["raw_payee_account"], row["amount"]) == ("000202", "000101", "2.01")


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
def test_independent_card_and_query_numbers_are_not_competing_accounts(client, make_case, carrier):
    cid = make_case()
    head = [*HEAD, "对方银行帐户", "对方查询银行帐户", "对方银行帐户(历史)", "对方银行卡号"]
    data = (_csv if carrier == "csv" else _xlsx)(head, [[*GOOD, "000998", "000997", "000996"]])
    view = preview(client, cid, data, "book." + carrier)
    assert view["mapping"]["counter_card"] == head[-1]
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["raw_payer_account"], row["raw_payee_account"], row["payer_bank"]) == ("000202", "000101", "开户乙")


def test_a_single_untyped_column_cannot_supply_both_sides(client, make_case):
    cid = make_case()
    view = preview(client, cid, _csv([*HEAD, "往来编号"], [GOOD]))
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = _selection(view, self_account="往来编号", counter_account="往来编号")
    revised = client.post(api + "/preview", json=body).raise_for_status().json()
    assert revised["table_summary"]["reason_counts"] == {"conflicting_field": 1}
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, revised, ready=True)["result"]["ok"] == 0
    assert not _observations(client, cid)
    assert _records(client, cid, revised)[2]["flow_id"] is None


def test_archive_only_changes_under_the_new_reading():
    payload = archive([("book.csv", _csv([*HEAD, "对方银行帐户"], [BAD, GOOD]))])
    for version, count, reading in [(1, 2, None), (2, 2, "bank-endpoints-v2"), (3, 1, "bank-endpoints-v3")]:
        plan = table_archive.parse(io.BytesIO(payload), structure_reading=True, bank_endpoints=version)
        assert (len(plan["rows"]), plan.get("bank_endpoints")) == (count, reading)


def test_split_amount_endpoint_keeps_its_clock_and_two_legs(client, make_case):
    cid = make_case()
    head = [*HEAD[:3], "存入金额", "支出金额", *HEAD[5:], "对方银行账号"]
    raw = _csv(head, [["20260701 13:51:00", *BAD[1:3], "", "1.02", *BAD[5:]],
                      ["20260701 13:53:01", *GOOD[1:3], "2.01", "", *GOOD[5:]]])
    view = preview(client, cid, raw)
    assert view["table_summary"]["profile"] == table_import.SPLIT_AMOUNT_ENDPOINT_PROFILE
    assert view["table_summary"]["reason_counts"] == {"conflicting_field": 1, "transaction_valid": 1}
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 1
    [row] = _observations(client, cid)
    assert (row["trade_time"], row["raw_payer_account"], row["raw_payee_account"],
            row["currency"], row["amount"]) == (GOOD[0], "000202", "000101", "USD", "2.01")
