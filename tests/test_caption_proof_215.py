"""Scope the scale of the amount separately from the balance or a caption's currency."""
from decimal import Decimal
import json

import pytest

from app import unit_statement_reading as units
from app.services import imports
from test_intervening_unit import money, parsed, statement


@pytest.mark.parametrize("extension", [".csv", ".xlsx"])
@pytest.mark.parametrize("metadata", [
    ["金额单位：元", "余额单位：元"], ["单位：元", "币种：人民币", "第2页"],
    ["金额单位：元", "币种：CNY", "余额单位：元"], ["打印日期：2031-01-08", "金额单位：元"],
    ["金额单位：元，余额单位：元"], ["单位", "元", "本页"], ["交易金额单位：元", "币种：人民币", "开户行：合成银行"],
    ["单位：元", "币种：人民币"], ["金额单位：元（人民币）"], ["单位：元", "第2页"],
    ["單位：元"], ["金额（单位：元）"], ["单位：元", "人民币"], ["金额单位:元/笔"],
    ["金额单位：元（下同）"], ["金额单位：元", "金额单位：万元"],
])
def test_an_amount_caption_cannot_keep_the_previous_multiplier(extension, metadata):
    raw = statement(metadata, extension)
    current = parsed(raw, extension, units.VERSION)
    assert money(current) == [Decimal("12500"), Decimal("0.75")]
    [payment] = [r for r in current["records"] if r["source_row"] == 4]
    assert (payment["disposition"], payment["reason_code"]) == ("unresolved", "unknown_unit")
    assert payment["details"]["financial_effect"] == "undetermined"
    if metadata == ["金额单位：元", "余额单位：元"]:
        assert money(parsed(raw, extension, 7)) == [Decimal("12500"), Decimal("400"), Decimal("0.75")]


@pytest.mark.parametrize("metadata", [
    ["余额单位：元"], ["余额单位：元", "币种：人民币"], ["交易金额单位：万元", "余额单位：元"],
    ["手续费单位：元", "单位：万元", "第3页"], ["开户单位：元宝商店"], ["备注", "单位：元"],
    ["单位：元", "客户专用"], ["本页", "单位：万元"], ["单位：元", "2026-01-01", "交易"], ["人民币"],
])
def test_a_balance_or_free_text_does_not_rescale_the_amount(metadata):
    plan = parsed(statement(metadata, ".csv", comment="金额单位:元"), ".csv", units.VERSION)
    assert money(plan) == [Decimal("12500"), Decimal("400"), Decimal("0.75")]


def test_currency_unresolved_independently_of_the_amount_unit():
    plan = parsed(statement(["USD"], ".csv", comment="金额单位:元"), ".csv", units.VERSION)
    assert money(plan) == [Decimal("12500")]
    assert [r["source_row"] for r in plan["records"] if r["reason_code"] == "invalid_currency"] == [4, 6]


def test_every_frozen_version_requires_a_json_integer():
    current = imports._current_readings()
    assert not imports._pending_readings({imports.READINGS_KEY: current})
    for name, version in current.items():
        for other in [float(version), str(version), True, False, None]:
            saved = {imports.READINGS_KEY: dict(current, **{name: other})}
            assert imports._pending_readings(saved) == [name]


def test_a_float_reader_number_cannot_book_a_stale_scale(client, database, make_case):
    _reject_float_scale(client, database, make_case, 9.0)


def test_a_float_equal_to_the_current_integer_is_still_not_a_reader_version(client, database, make_case):
    _reject_float_scale(client, database, make_case, 10.0)


def _reject_float_scale(client, database, make_case, wrong_version):
    from test_automatic_table_import import preview
    from test_feedback_import_api import complete

    cid = make_case()
    raw = statement(["单位：元", "币种：人民币"], ".csv")
    view = preview(client, cid, raw)
    key = view["import_id"]
    [row] = database.q_raw("select request_json from import_sessions where case_id=? and import_id=?", [cid, key])
    request = json.loads(row["request_json"])
    saved = request[imports.READINGS_KEY]
    assert type(saved[units.RECEIPT_KEY]) is int
    assert saved[units.RECEIPT_KEY] == units.VERSION == 11
    saved[units.RECEIPT_KEY] = wrong_version
    database.x("update import_sessions set request_json=? where case_id=? and import_id=?", [json.dumps(request), cid, key])
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", units.REPREVIEW, True)
    assert not database.q_raw("select id from flows where case_id=?", [cid])
    assert not database.q_raw("select source_id from import_sources where case_id=?", [cid])
    assert complete(client, cid, preview(client, cid, raw))["stage"] == "done"
    assert database.q_raw("select amount,currency from flows where case_id=? order by amount", [cid]) == [
        {"amount": Decimal("0.75"), "currency": "CNY"}, {"amount": Decimal("12500"), "currency": "CNY"}]
