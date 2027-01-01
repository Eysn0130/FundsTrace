"""A printed unit between postings must never silently scale a later payment."""
import csv
from decimal import Decimal
import io
import json

import pytest
from openpyxl import Workbook

from app import table_import, unit_statement_reading as units


def statement(line, extension=".xlsx", *, amount="0.04", comment="", scale="万元"):
    header = ["本方账号", "交易时间", "收付标志", f"交易金额({scale})", "币种", "交易状态", "备注"]
    second = [*header[:3], "交易金额(元)" if scale != "元" else "交易金额(千元)", *header[4:]]
    def pay(n, value, note=""):
        return ["SYN-A", f"2031-01-08 15:02:0{n}", "付" if n == 2 else "收", value, "CNY", "成功", note]
    rows = [header, pay(1, "1.25"), [*line, *([""] * (len(header) - len(line)))],
            pay(2, amount, comment), second, pay(3, "0.75")]
    if extension == ".csv":
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        return text.getvalue().encode()
    book, data = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(data)
    book.close()
    return data.getvalue()


def parsed(raw, extension, version):
    return table_import.parse(raw, suffix=extension, _structure_reading=True, _unit_statement=version)


def money(plan):
    return [row["amount"] for row in plan["rows"]]


@pytest.mark.parametrize("extension", [".xlsx", ".csv"])
@pytest.mark.parametrize("caption", [
    ["单位：元"], ["金额单位：元"], ["交易金额单位（元）"], ["单位：（元）"], ["单位: 人民币元"],
    ["（单位：元）"], ["单位：", "元"], ["单位", "", "人民币元"], ["元"], ["〔元〕"], ["（圓）"],
])
def test_scope_of_a_yuan_line_inside_a_scaled_table(extension, caption):
    raw = statement(caption, extension)
    now = parsed(raw, extension, units.VERSION)
    assert money(now) == [Decimal("12500.00"), Decimal("0.75")]
    row = next(item for item in now["records"] if item["source_row"] == 4)
    assert (row["disposition"], row["reason_code"], row["details"]["financial_effect"]) == (
        "unresolved", "unknown_unit", "undetermined")
    if caption == ["单位：元"]:
        assert money(parsed(raw, extension, 5)) == [Decimal("12500"), Decimal("400"), Decimal("0.75")]


@pytest.mark.parametrize("line,note", [
    (["（续）"], "单位：元"), (["账户单位：元宝公司"], "金额单位：元"),
    (["（万元）"], "交易金额单位：元"), (["（余额：元）"], "元"),
])
def test_a_partys_words_or_own_remark_do_not_rescale_the_payment(line, note):
    data = statement(line, comment=note)
    assert money(parsed(data, ".xlsx", units.VERSION)) == [Decimal("12500"), Decimal("400"), Decimal("0.75")]


def test_the_currency_alone_does_not_override_an_explicit_scale():
    assert money(parsed(statement(["（续）"], amount="0.04 CNY"), ".xlsx", units.VERSION)) == [
        Decimal("12500"), Decimal("400"), Decimal("0.75")]


def test_frozen_preview_with_a_separate_unit_requires_fresh_consent(client, database, make_case):
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete
    data = statement(["单位：元"], ".csv")
    cid = make_case("Synthetic intervening amount unit")
    view = preview(client, cid, data)
    key = view["import_id"]
    request = json.loads(database.q("select request_json from import_sessions where import_id=?", [key])[0]["request_json"])
    assert request["_readings"][units.RECEIPT_KEY] == units.VERSION == 10
    request["_readings"][units.RECEIPT_KEY] = 5
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), key])
    old = complete(client, cid, view)
    assert (old["stage"], old["error_code"], old["recoverable"]) == ("error", units.REPREVIEW, True)
    assert not database.q_raw("select id from flows where case_id=?", [cid])
    assert not database.q_raw("select source_id from import_sources where case_id=?", [cid])
    fresh = complete(client, cid, preview(client, cid, data))
    assert fresh["stage"] == "done" and fresh["result"]["ok"] == 2
    assert database.q_raw("select amount,currency from flows where case_id=? order by amount", [cid]) == [
        {"amount": Decimal("0.75"), "currency": "CNY"}, {"amount": Decimal("12500"), "currency": "CNY"}]


@pytest.mark.parametrize("caption", [["交易金额单位：万元"], ["单位：万元"], ["计量单位：元"]])
def test_a_line_between_known_postings_has_no_backward_effect(caption):
    now = parsed(statement(caption), ".xlsx", units.VERSION)
    expected = [Decimal("12500")]
    if caption != ["计量单位：元"]:
        expected.append(Decimal("400"))
    assert money(now) == [*expected, Decimal("0.75")]


@pytest.mark.parametrize("caption", [["（美元）"], ["[USD]"], ["币种：港币"]])
def test_an_amount_heading_cannot_change_a_currency_declaration(caption):
    # The rows explicitly say CNY. A title alone is not a currency declaration
    # for a bound column. An explicit contradiction survives an amount heading.
    for version in (5, units.VERSION):
        now = parsed(statement(caption), ".xlsx", version)
        if caption == ["币种：港币"]:
            assert money(now) == [Decimal("12500")]
            assert [r["source_row"] for r in now["records"] if r["reason_code"] == "invalid_currency"] == [4, 6]
        else:
            assert money(now) == [Decimal("12500"), Decimal("400"), Decimal("0.75")]
        assert all(row["currency"] == "CNY" for row in now["rows"])


def test_an_owner_lookalike_cannot_hide_a_competing_scale():
    now = parsed(statement(["账户单位：元宝公司；金额单位：元"]), ".xlsx", units.VERSION)
    assert Decimal("400") not in money(now)


@pytest.mark.parametrize("version,generation,caption", [
    (5, 100, ["单位：", "元"]), (6, 111, ["单位：元", "币种：人民币"]),
    (7, 119, ["金额单位：元", "余额单位：元"]),
])
def test_a_reread_keeps_the_booking_but_does_not_certify_the_contested_amount(
        client, database, make_case, monkeypatch, version, generation, caption):
    from app import analysis_snapshot
    from app.services import upgrade_reread as reread
    from test_automatic_table_import import preview
    from test_confirmed_totals import read, shown
    from test_cross_source_support import cold_reopen
    from test_feedback_import_api import complete
    from test_table_currency_region_lifecycle import receipt

    data = statement(caption, ".csv")
    cid = make_case("Synthetic scope of a re-read")
    base = f"/api/v1/cases/{cid}"
    with monkeypatch.context() as earlier:
        earlier.setattr(units, "version", lambda: version)
        earlier.setattr(reread, "REREAD_GENERATION", generation)
        view = preview(client, cid, data)
        original = complete(client, cid, view)
    key = view["import_id"]
    assert original["stage"] == "done" and original["result"]["ok"] == 3
    assert original["result"]["readings"]["unit_statement"] == f"unit-statement-reading-v{version}"

    def listing():
        result = read(client, "/api/v1/cases", with_counts=True)
        return next(row for row in result["items"] if row["id"] == str(cid))

    def amounts():
        return database.q_raw("select id,currency,amount from flows where case_id=? order by id", [cid])

    before = amounts()
    assert sorted(row["amount"] for row in before) == [Decimal("0.75"), Decimal("400"), Decimal("12500")]
    assert shown(listing()["certainty"]) == (3, "12900.75", 0, "0.00")
    revision = analysis_snapshot.revision(cid)
    assert reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = read(client, base + "/reread")["needs_review"]
    assert held["source_id"] == key and held["reason"] == reread.LOSES
    assert amounts() == before and receipt(client, cid, key) == original["result"]
    for opened in (False, True):
        if opened:
            cold_reopen(database)
        for response in (listing(), read(client, base + "/stats"), read(client, base + "/flows")):
            assert shown(response["certainty"]) == (2, "12500.75", 1, "400.00")
        assert shown(read(client, base + "/flows", max_amount="1000")["certainty"]) == (1, "0.75", 1, "400.00")
        entries = read(client, base + "/flows")["items"]
        assert [row["amount"] for row in entries if row.get("undecided")] == ["400.00"]
    assert analysis_snapshot.revision(cid) != revision
    reviewed = client.post(f"{base}/reread/sources/{key}/preview")
    assert reviewed.status_code == 200, reviewed.text
    current = complete(client, cid, reviewed.json())
    assert current["stage"] == "done" and current["result"]["ok"] == 2
    cold_reopen(database)
    assert shown(listing()["certainty"]) == (2, "12500.75", 0, "0.00")
    assert read(client, base + "/reread")["needs_review"] == []
    assert receipt(client, cid, key) == original["result"]
    batch = current["result"]["batch_id"]
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
    assert not amounts()


def test_a_visible_reread_summary_does_not_disclose_internal_coordinates(client, database, make_case):
    from app.api import models
    from app.services import upgrade_reread as reread
    from test_confirmed_totals import read
    cid = make_case("Synthetic mixed response")
    entry = {"source_id": "retained", "filename": "SYN.csv", "reason": reread.LOSES, "_affected_records": [3]}
    with database.transaction():
        reread._set(cid, generation=reread.REREAD_GENERATION, state="current", review_json=json.dumps([entry]),
                    summary_json=json.dumps({"added": 1, "removed": 0, "changed": 0, "total": 1, "other": 0, "by_currency": [], "rows": [],
                                             "completed_at_utc": "2031-01-09T00:00:00Z",
                                             "verdicts_to_confirm": 0, "skipped_sources": [entry],
                                             "generation": reread.REREAD_GENERATION}))
    for state in ("current", "reverted"):
        with database.transaction():
            reread._set(cid, state=state)
        result = reread.status(cid)
        assert "_affected_records" not in json.dumps(result)
        models.RereadStatus.model_validate(result)
        assert read(client, f"/api/v1/cases/{cid}/reread")["summary"]["skipped_sources"][0]["reason"] == reread.LOSES


def test_a_disputed_registration_cannot_be_laundered_through_missing_media_or_a_package(client, database, make_case):
    from app import case_packages
    from app.services import upgrade_reread as reread
    from fastapi import HTTPException
    from test_automatic_table_import import preview
    from test_confirmed_totals import read, shown
    from test_feedback_import_api import complete
    cid = make_case("Synthetic monetary hold retention")
    view = preview(client, cid, statement(["（续）"], ".csv"))
    assert complete(client, cid, view)["stage"] == "done"
    key = view["import_id"]
    [record] = database.q_raw("select record_no from import_records where case_id=? and source_id=? and source_row=4", [cid, key])
    entry = {"source_id": key, "filename": "SYN.csv", "reason": reread.LOSES, "_affected_records": [record["record_no"]]}
    with database.transaction():
        reread._set(cid, generation=reread.REREAD_GENERATION, state="none", review_json=json.dumps([entry]))
    with pytest.raises(HTTPException) as refused:
        case_packages.export_package(cid)
    assert refused.value.status_code == 409 and "核对" in refused.value.detail
    with database.transaction():
        reread._set(cid, review_json=json.dumps([{"source_id": key, "filename": "SYN.csv", "reason": reread.MISSING}]))
    stats = read(client, f"/api/v1/cases/{cid}/stats")
    assert shown(stats["certainty"]) == (2, "12500.75", 1, "400.00")
    with pytest.raises(HTTPException) as refused:
        case_packages.export_package(cid)
    assert refused.value.status_code == 409


def test_a_new_posting_cannot_mask_a_missing_booked_row_in_the_same_member(client, database, make_case):
    """A held, B completely missing, C unchanged, D gained: the net loss is one but two are disputed."""
    from app.services import upgrade_reread as reread
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete

    cid = make_case("Synthetic equal net shortfall")
    view = preview(client, cid, statement(["（续）"], ".csv"))
    assert complete(client, cid, view)["stage"] == "done"
    key = view["import_id"]
    old = database.q_raw("""select record_no,member_path,source_row,details_json from import_records
                 where case_id=? and source_id=? and disposition='imported' order by record_no""", [cid, key])
    assert [r["source_row"] for r in old] == [2, 4, 6]
    assert any(r["source_row"] != r["record_no"] for r in old)
    def accepted(r):
        return {**r, "details": json.loads(r["details_json"]), "disposition": "accepted"}
    a, b, c = map(accepted, old)
    changed = [{**a, "disposition": "unresolved"}, c, {**b, "source_row": 9}]
    missed = [r["record_no"] for r in old[:2]]
    assert reread._unproved_bookings(cid, key, changed) == missed
    assert reread._unproved_bookings(cid, key, [c, b, a]) == []
    assert reread._unproved_bookings(cid, key, [{**a, "member_path": "other.csv"}, b, c]) == missed[:1]
    assert reread._unproved_bookings(cid, key, [{**a, "details": b["details"]}, b, c]) == missed[:1]
    assert reread._unproved_bookings(cid, key, [c, b, b]) == missed[:1]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("note", [
    ["单位：元", "币种：人民币"], ["币种：CNY", "单位：元"], ["金额单位（元）", "交易币种：人民币"],
    ["单位：元，币种：人民币"], ["单位：", "", "人民币元", "币别：人民币"],
    ["币种：人民币", "计量单位：分"], ["单位：元", "币种", "人民币"],
])
def test_a_currency_label_cannot_hide_a_new_scale(suffix, note):
    data = statement(note, suffix)
    view = parsed(data, suffix, units.VERSION)
    assert money(view) == [Decimal("12500.00"), Decimal("0.75")]
    [entry] = [r for r in view["records"] if r["source_row"] == 4]
    assert entry["disposition"] == "unresolved" and entry["reason_code"] == "unknown_unit"
    assert entry["details"]["financial_effect"] == "undetermined"
    if note == ["单位：元", "币种：人民币"]:
        assert money(parsed(data, suffix, 6)) == [Decimal("12500"), Decimal("400"), Decimal("0.75")]


@pytest.mark.parametrize("caption", [
    ["币种：人民币", "余额单位：元"], ["币种：CNY", "单位：万元"],
    ["开户单位：元宝商店", "币种：人民币"], ["摘要", "备注：元"], ["币种：人民币", "费用单位：元"],
])
def test_two_metadata_cells_must_name_the_payment_scale(caption):
    view = parsed(statement(caption, ".csv"), ".csv", units.VERSION)
    assert money(view) == [Decimal("12500.00"), Decimal("400.00"), Decimal("0.75")]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_captioned_currency_retains_only_unchallenged_postings(client, database, make_case, suffix):
    from app import account_identity
    from test_cross_source_support import register, withdraw, cold_reopen

    cid = make_case("Currency beside unit")
    data = statement(["单位：元", "币种：人民币"], suffix)
    source = register(client, cid, ("synthetic" + suffix, data))
    assert account_identity.wait_idle(60)
    base = f"/api/v1/cases/{cid}"
    for attempt in range(2):
        if attempt:
            cold_reopen(database)
        assert client.get(f"{base}/sources/{source['source_id']}/file").content == data
        stats = client.get(base + "/stats").raise_for_status().json()
        assert stats["flows"] == 2 and stats["amount_totals"] == [{"currency": "CNY", "amount": "12500.75"}]
        rows = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
        assert sorted((item["currency"], Decimal(item["amount"])) for item in rows) == [
            ("CNY", Decimal("0.75")), ("CNY", Decimal("12500.00"))]
        assert stats["certainty"]["confirmed"]["cnt"] == 2
    assert withdraw(client, cid, source) == 200
    assert account_identity.wait_idle(60)
    cold_reopen(database)
    assert client.get(base + "/stats").raise_for_status().json()["flows"] == 0
