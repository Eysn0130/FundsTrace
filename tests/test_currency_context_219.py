"""Synthetic FT219 checks of wording, physical scope, versioned proof and recovery."""
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import hashlib
import io
import json
import zipfile

import pytest

from app import import_originals, source_ledger, table_amount_sign, table_archive, table_import
from app import unit_statement_reading as units
from test_default_currency import _encode

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
PAY = [[f"2031-07-0{day} 09:10:11.123456", "SYN-A11", "SYN-B22", "出", value]
       for day, value in enumerate(("1.03", "2.05", "3.07", "4.09"), 1)]
DEFAULT = "沿用普通表格历史默认币种CNY；来源未提供币种"
BLANK = "原表币种栏本行为空，按人民币计"


def parse(rows, *, version=None, suffix=".csv", name=""):
    return table_import.parse(_encode(rows, suffix), suffix=suffix, _source_name=name,
                              _unit_statement=version, _structure_reading=True, _amount_sign=True,
                              _ordinary_source_posting=True, _auto_event_profile=True)


def money(plan):
    return [(row["amount"], row["currency"]) for row in plan["rows"]]


def held(plan):
    return [(row["source_row"], row["reason_code"]) for row in plan["records"] if row["disposition"] == "unresolved"]


def questions(plan):
    return [json.loads(r["details"]["currency_question"]) for r in plan["records"] if "currency_question" in r["details"]]


@pytest.mark.parametrize("above", [
    ["韩元庆"], ["格兰特交易明细"], ["CAD 图纸"], ["ＣＡＤ　设计图"], ["CAD/CAM 图纸"], ["CAD drawings"],
    ["Business Unit: USD Desk"], ["Business Unit:", "USD Desk"], ["查询期间2031年1月1日元旦前后"],
])
def test_free_text_changes_neither_booking_nor_its_basis(above):
    missing = parse([above, HEAD, PAY[0]])
    assert money(missing) == [(Decimal("1.03"), "CNY")]
    assert missing["records"][-1]["details"]["currency_basis"] == DEFAULT
    stated = parse([above, [*HEAD, "币种"], [*PAY[0], ""], [*PAY[1], "人民币"], [*PAY[2], "HKD"]])
    assert money(stated) == [(Decimal("1.03"), "CNY"), (Decimal("2.05"), "CNY"), (Decimal("3.07"), "HKD")]
    assert [r["details"].get("currency_basis") for r in stated["records"][-3:]] == [BLANK, None, None]
    assert questions(missing) == questions(stated) == []


@pytest.mark.parametrize("above,code", [
    (["CAD"], "CAD"), (["CAD 账户"], "CAD"), (["CAD loans"], "CAD"), (["CAD", "图纸"], "CAD"),
    (["USD Desk"], "USD"), (["Unit: USD"], "USD"), (["USD", "account"], "USD"), (["USD account"], "USD"),
    (["美元账户交易明细"], "USD"), (["CAD 图纸", "USD账户"], "USD"), (["CAD 图纸；币种：美元"], "USD"),
])
def test_undetermined_or_contradicted_currency_is_never_guessed(above, code):
    open_plan = parse([above, HEAD, PAY[0]])
    assert money(open_plan) == [(Decimal("1.03"), "")]
    [question] = questions(open_plan)
    assert question["line"] == 1 and question["candidates"] == sorted(["CNY", code])
    assert table_amount_sign.QUESTION in open_plan["records"][-1]["details"]
    for heading in ("币种", "币种名称"):
        written = parse([above, [*HEAD, heading], [*PAY[0], "人民币"], [*PAY[1], ""]])
        assert money(written) == []
        assert held(written) == [(3, "invalid_currency"), (4, "invalid_currency")]
        assert questions(written) == [question, question]


@pytest.mark.parametrize("above", [["币种：多币种"], ["币种", "多币种"], ["幣種：多幣種"]])
def test_multi_currency_never_supplies_a_blank_or_refutes_a_written_currency(above):
    for heading in ("币种", "币种名称"):
        plan = parse([above, [*HEAD, heading], [*PAY[0], "人民币"], [*PAY[1], ""], [*PAY[2], "¥"]])
        assert money(plan) == [(Decimal("1.03"), "CNY")]
        assert held(plan) == [(4, "invalid_currency"), (5, "invalid_currency")]
    assert money(parse([above, HEAD, PAY[0]])) == [(Decimal("1.03"), "")]
    assert held(parse([["币种：多币种；币种：美元"], [*HEAD, "币种"], [*PAY[0], "CNY"]])) == [(3, "invalid_currency")]


@pytest.mark.parametrize("words", ["美元账户", "USD account", "USD账户", "【USD account】"])
def test_account_description_has_effect_only_in_its_domain(words):
    for column in ("本方户名", "对方户名", "备注", "开户行", "附言", "用途"):
        rows = [[*HEAD, column], [*PAY[0], "合成"], [*PAY[1], "合成"]]
        rows.insert(2, [""] * 5 + [words])
        plan = parse(rows)
        assert money(plan) == [(Decimal("1.03"), "CNY"), (Decimal("2.05"), "CNY")], column
        assert questions(plan) == []
    for column in ("对方户名", "备注", "开户行"):
        assert money(parse([[*HEAD, column], [*PAY[0], words], [*PAY[1], words]])) == [
            (Decimal("1.03"), "CNY"), (Decimal("2.05"), "CNY")]
    if words in ("美元账户", "USD account"):
        own = parse([[*HEAD, "本方户名"], [*PAY[0], words], [*PAY[1], words]])
        assert money(own) == [(Decimal("1.03"), "USD"), (Decimal("2.05"), "USD")]
        assert all("本方户名" in r["details"]["currency_basis"] for r in own["records"])


@pytest.mark.parametrize("word,currency", [("", "CNY"), ("人民币", "CNY"), ("HKD", "HKD"), ("USD", "USD")])
def test_a_wrapped_name_does_not_override_the_actual_currency_column(word, currency):
    head = [*HEAD, "对方户名", "币种"]
    plan = parse([head, [*PAY[0], "合成甲", word], [""] * 5 + ["USD account", ""], [*PAY[1], "合成乙", word]])
    assert money(plan) == [(Decimal("1.03"), currency), (Decimal("2.05"), currency)]
    assert questions(plan) == []


def test_the_same_words_after_a_header_change_require_the_current_column():
    def change(first, second):
        return parse([[*HEAD, first], [*PAY[0], "合成"], [*HEAD, second], [*PAY[1], "合成"],
                      [""] * 5 + ["USD account"], [*PAY[2], "合成"]])
    revised = change("交易网点", "对方户名")
    assert revised["documents"][0]["header_rows"] == [1, 3]
    assert money(revised) == [(Decimal(v), "CNY") for v in ("1.03", "2.05", "3.07")]
    note = change("备注", "交易网点")
    assert money(note) == [(Decimal(v), "") for v in ("1.03", "2.05", "3.07")]
    ambiguous = change("对方户名", "交易网点")
    assert money(ambiguous) == [(Decimal("1.03"), "")]
    assert [n for n, reason in held(ambiguous) if reason == "ambiguous_region_header"] == [3, 4, 6]


def test_conflicting_columns_and_real_units_still_block():
    for labels, cells in [(["币种", "币种名称"], ["人民币", "美元"]), (["币种", "币种"], ["CNY", "USD"]),
                          (["币种"], ["人民币万元"])]:
        plan = parse([["CAD 图纸"], [*HEAD, *labels], [*PAY[0], *cells]])
        assert money(plan) == [] and held(plan) == [(3, "invalid_currency")]
    separate = parse([["CAD 图纸"], [*HEAD, "交易币种", "账户币种"], [*PAY[0], "CNY", "USD"]])
    assert money(separate) == [(Decimal("1.03"), "CNY")]
    scale = parse([["USD K"], [*HEAD, "币种"], [*PAY[0], "CNY"]])
    assert money(scale) == [] and held(scale) == [(3, "unknown_unit")]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_grouped_reprint_preserves_roles_and_microseconds(suffix):
    upper = ["", "本方信息", "", "对方信息", "", "", ""]
    lower = ["交易时间", "账号", "户名", "账号", "户名", "收支标志", "交易金额"]
    wrap = [""] * 4 + ["USD account", "", ""]

    def both(p):
        return [*p[:2], "合成甲", p[2], "合成乙", *p[3:]]

    plan = parse([upper, lower, both(PAY[0]), wrap, both(PAY[1]), upper, lower,
                  both(PAY[2]), wrap, both(PAY[3])], suffix=suffix)
    [doc] = plan["documents"]
    assert doc["header_rows"] == [2, 7]
    assert doc["columns"][1:5] == ["本方账号", "本方户名", "对方账号", "对方户名"]
    assert [r["source_row"] for r in plan["records"] if r["disposition"] == "accepted"] == [3, 5, 8, 10]
    assert money(plan) == [(Decimal(v), "CNY") for v in ("1.03", "2.05", "3.07", "4.09")]
    assert [(r["trade_time"], r["payer_account"], r["payee_account"]) for r in plan["rows"]] == [
        (datetime(2031, 7, day, 9, 10, 11, 123456), "SYN-A11", "SYN-B22") for day in range(1, 5)]
    assert questions(plan) == []


def test_replay_keeps_the_real_original_and_does_not_share_currency_answers():
    rows = [[*HEAD, "对方户名"], [*PAY[0], "合成"], [""] * 5 + ["USD account"], [*PAY[1], "合成"]]
    raw = _encode(rows, ".csv")
    checks = []
    for version in (7, 9, 7, 9):
        plan = parse(rows, version=version)
        [member], [document] = plan["members"], plan["documents"]
        assert table_import.source_readings(plan)["unit_statement"] == f"unit-statement-reading-v{version}"
        assert member["sha256"] == hashlib.sha256(raw).hexdigest()
        cells = import_originals.read_cells(io.BytesIO(raw), ".csv", member, document, plan["mapping_evidence"],
                                            [2, 3, 4], plan["profile"], physical_presence=True)
        assert [[cell["value"] for cell in cells[n]] for n in (2, 3, 4)] == rows[1:]
        assert cells[3][5]["header_row"] == 1 and cells[3][5]["fields"] == ["counter_name"]
        assert cells[4][0]["fields"] == ["trade_time"] and cells[4][4]["fields"] == ["amount"]
        assert money(plan) == [(Decimal(x), "" if version == 7 else "CNY") for x in ("1.03", "2.05")]
        checks.append([r["record_key"] for r in plan["records"]])
        assert held(plan) == [(3, "missing_time")]
        if version == 7:
            assert questions(plan) == [{"line": 3, "policy": "currency-question-v1",
                                        "text": "USD account", "candidates": ["CNY", "USD"]}] * 2
        else:
            assert questions(plan) == []
        for flow, record, source in zip(plan["rows"], plan["records"][::2], PAY[:2], strict=True):
            assert flow["_record_key"] == record["record_key"] and flow["_source_row"] == record["record_no"]
            assert record["details"]["flow_sha256"] == table_import.flow_digest(flow)
            if version == 9:
                proof = source_ledger.validate(record["details"]["source_ledger_evidence"])
                assert (proof["source_currency"], proof["row"]["currency"], proof["row"]["amount"],
                        proof["row"]["trade_time"], proof["direction"]) == ("", "CNY", source[4], source[0], "out")
    assert checks[0] == checks[1] == checks[2] == checks[3]
    for version in (9, 7, 8, 9):
        result = parse([["CAD 图纸"], HEAD, PAY[0]], version=version)
        assert money(result) == [(Decimal("1.03"), "CNY" if version == 9 else "")]


@pytest.mark.parametrize("before_header", [True, False])
def test_archive_uses_the_real_position_of_the_title_in_both_readings(before_header):
    head = ["户名", *HEAD]
    rows = [head, ["合成", *PAY[0]], ["合成", *PAY[1]], head, ["合成", *PAY[2]], ["合成", *PAY[3]]]
    rows.insert(3 if before_header else 2, ["美元账户"])
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as bundle:
        bundle.writestr("a.csv", _encode(rows, ".csv"))
        bundle.writestr("b.csv", _encode([[*HEAD, "币种"], ["2031-08-02 09:10:11", *PAY[1][1:], "人民币"]], ".csv"))
    raw = file.getvalue()
    for version in (9, 7):
        plan = table_archive.parse(io.BytesIO(raw), structure_reading=True, unit_statement=version, amount_sign=True)
        try:
            assert table_import.source_readings(plan)["unit_statement"] == f"unit-statement-reading-v{version}"
            expected = ([""] * 4 if before_header else ["CNY"] * 4 if version == 9 else ["CNY", "", "", ""])
            assert money(plan) == [(Decimal(v), code) for v, code in zip(
                ("1.03", "2.05", "3.07", "4.09", "2.05"), [*expected, "CNY"], strict=True)]
        finally:
            for key in ("_plan_store", "_details_pool"):
                if plan.get(key) is not None:
                    plan[key].close()


@contextmanager
def previous_reading(monkeypatch):
    from app.services import imports, upgrade_reread
    with monkeypatch.context() as old:
        old.setattr(units, "version", lambda: 7)
        old.setitem(imports._READING_GATES, units.RECEIPT_KEY, (7, units.REPREVIEW))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 119)
        yield


def test_stale_preview_requires_a_fresh_decision_and_current_rows_can_be_withdrawn(client, database, make_case, monkeypatch):
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, funds
    from test_feedback_import_api import complete

    cid = make_case("Synthetic currency heading consent")
    content = _encode([["CAD 图纸"], [*HEAD, "币种"], [*PAY[0], "CNY"]], ".csv")
    with previous_reading(monkeypatch):
        view = preview(client, cid, content)
    [saved] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert json.loads(saved["request_json"])["_readings"]["unit_statement"] == 7
    assert view["table_summary"]["reason_counts"]["invalid_currency"] == 1
    stopped = complete(client, cid, view)
    assert (stopped["stage"], stopped["error_code"], stopped["recoverable"]) == ("error", units.REPREVIEW, True)
    assert not database.q_raw("select id from flows where case_id=?", [cid])
    assert not database.q_raw("select source_id from import_sources where case_id=?", [cid])
    fresh = preview(client, cid, content)
    [saved] = database.q_raw("select request_json from import_sessions where import_id=?", [fresh["import_id"]])
    assert json.loads(saved["request_json"])["_readings"]["unit_statement"] == 11
    job = complete(client, cid, fresh)
    assert job["stage"] == "done"
    result = job["result"]
    assert result["ok"] == 1 and result["readings"]["unit_statement"] == "unit-statement-reading-v11"
    cold_reopen(database)
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])
    base = f"/api/v1/cases/{cid}/sources/{result['source_id']}"
    assert client.get(base + "/file").raise_for_status().content == content
    [record] = [r for r in client.get(base + "/report").raise_for_status().json()["items"] if r["disposition"] == "imported"]
    assert (record["source_row"], record["member_path"], record["reason_code"]) == (3, "table.csv", "transaction_valid")
    assert client.delete(f"/api/batches/{result['batch_id']}", params={"case_id": cid}).status_code == 200
    assert funds(client, cid) == (0, [])


def test_p5_reread_and_one_click_return_keep_the_old_receipt(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, funds
    from test_feedback_import_api import complete
    from test_table_currency_region_lifecycle import receipt

    cid = make_case("Synthetic currency context upgrade")
    content = _encode([["CAD 图纸"], [*HEAD, "币种"], [*PAY[0], "CNY"]], ".csv")
    with previous_reading(monkeypatch):
        view = preview(client, cid, content)
        job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 0
    assert job["result"]["readings"]["unit_statement"] == "unit-statement-reading-v7"
    key = view["import_id"]
    assert funds(client, cid) == (0, [])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    base = f"/api/v1/cases/{cid}/reread"
    state = client.get(base).raise_for_status().json()
    assert state["state"] == "current" and state["revert_available"], state
    assert state["summary"]["added"] == 1 and state["summary"]["by_currency"][0]["added_amount"] == "1.03"
    assert receipt(client, cid, key) == job["result"]
    cold_reopen(database)
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    restored = client.post(base + "/revert", json={"expected_revision": state["revert_revision"]})
    assert restored.status_code == 200 and restored.json()["state"] == "reverted"
    cold_reopen(database)
    assert funds(client, cid) == (0, [])
    assert receipt(client, cid, key) == job["result"]
    assert client.get(f"/api/v1/cases/{cid}/sources/{key}/file").raise_for_status().content == content


@pytest.mark.parametrize("extra", ["HKD", "币种：HKD"])
def test_a_wrapped_name_cannot_remove_a_separate_unheaded_declaration(extra):
    rows = [[*HEAD, "对方户名", "", ""], [*PAY[0], "合成", "", ""], [""] * 5 + ["美元账户", "", ""],
            [*PAY[1], "合成", "", extra], [*PAY[2], "合成", "", ""]]
    plan = parse(rows)
    assert money(plan) == [(Decimal(v), "") for v in ("1.03", "2.05", "3.07")]
    assert [(q["line"], q["candidates"]) for q in questions(plan)] == [(4, ["CNY", "HKD"])] * 3
    assert sum(table_amount_sign.QUESTION in row["details"] for row in plan["records"]
               if row["disposition"] == "accepted") == 1


def test_title_proof_survives_eviction_without_changing_old_archive_receipts():
    head = [*HEAD, "币种"]
    entries = [[f"2031-07-01 09:{n:02d}:11", *PAY[0][1:4], f"{n + 1}.03", "CNY"] for n in range(56)]
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("a.csv", _encode([["美元账户交易明细"], head, *entries], ".csv"))
    for version in (7, 9):
        plan = table_archive.parse(io.BytesIO(file.getvalue()), structure_reading=True, unit_statement=version, amount_sign=True)
        try:
            assert money(plan) == []
            assert held(plan) == [(i, "invalid_currency") for i in range(3, 59)]
            proof = questions(plan)
            first = {"candidates": ["CNY", "USD"], "line": 1, "policy": "currency-question-v1", "text": "美元账户交易明细"}
            assert proof[0] == first
            if version == 9:
                assert proof == [first] * 56
            else:
                assert proof[-1] == {**first, "text": "", "candidates": ["CNY"]}
        finally:
            for key in ("_plan_store", "_details_pool"):
                if plan.get(key) is not None:
                    plan[key].close()


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("notes", [
    [["币种", "福林贸易公司"]],
    [["账户币别", "韩元商贸有限公司"]],
    [["币别"], ["卢布贸易公司"]],
])
def test_a_company_beside_a_currency_label_remains_a_name_in_the_current_reading(notes, suffix):
    for version, expected in [(9, ""), (10, "CNY"), (8, ""), (10, "CNY"), (9, "")]:
        plan = parse([*notes, HEAD, PAY[0]], version=version, suffix=suffix)
        assert money(plan) == [(Decimal("1.03"), expected)]
        assert table_import.source_readings(plan)["unit_statement"] == f"unit-statement-reading-v{version}"
        if expected:
            assert plan["records"][-1]["details"]["currency_basis"] == DEFAULT
            assert questions(plan) == []


@pytest.mark.parametrize("notes", [
    [["币种", "福林"]], [["币种", "韩元现钞"]], [["币种", "贸易公司"]],
    [["币种：福林贸易公司"]], [["币种", "福林贸易公司"], ["缅元"]],
    [["币种", "福林贸易公司"], ["USD"]], [["币种", "韩元商贸公司", "原币：美元"]],
])
def test_a_company_beside_a_currency_label_cannot_hide_an_unread_or_foreign_value(notes):
    assert money(parse([*notes, HEAD, PAY[0]])) == [(Decimal("1.03"), "")]


def test_company_currency_reread_keeps_the_prior_receipt_and_can_be_reversed(client, database, make_case, monkeypatch):
    from app.services import imports, upgrade_reread
    from test_automatic_table_import import preview
    from test_cross_source_support import cold_reopen, funds
    from test_feedback_import_api import complete
    from test_table_currency_region_lifecycle import receipt

    cid = make_case("Synthetic adjacent company name")
    content = _encode([["币种", "福林贸易公司"], HEAD, PAY[0]], ".csv")
    with monkeypatch.context() as old:
        old.setattr(units, "version", lambda: 9)
        old.setitem(imports._READING_GATES, units.RECEIPT_KEY, (9, units.REPREVIEW))
        old.setattr(upgrade_reread, "REREAD_GENERATION", 124)
        view = preview(client, cid, content)
        job = complete(client, cid, view)
    first = job["result"]
    assert first["ok"] == 1 and first["readings"]["unit_statement"] == "unit-statement-reading-v9"
    source = view["import_id"]
    assert funds(client, cid) == (1, [{"currency": "", "amount": "1.03"}])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    base = f"/api/v1/cases/{cid}/reread"
    state = client.get(base).raise_for_status().json()
    assert state["state"] == "current" and state["revert_available"]
    cold_reopen(database)
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])
    assert receipt(client, cid, source) == first
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    undo = client.post(base + "/revert", json={"expected_revision": state["revert_revision"]})
    assert undo.status_code == 200 and undo.json()["state"] == "reverted"
    cold_reopen(database)
    assert funds(client, cid) == (1, [{"currency": "", "amount": "1.03"}])
    assert receipt(client, cid, source) == first
    assert client.get(f"/api/v1/cases/{cid}/sources/{source}/file").raise_for_status().content == content


@pytest.mark.parametrize("value", ["CNH", "cnh", "ＣＮＨ", "CNH/CNY", "人民币及CNH"])
def test_the_second_offshore_yuan_spelling_does_not_add_an_unknown_currency(value):
    notes = [["币种", value]]
    for version in (9, 10, 8, 10):
        with units.reading(version):
            assert table_import._preamble_foreign_currency(notes) == (None, None if version == 10 else 1)
        if version == 10:
            plan = parse([*notes, [*HEAD, "币种"], [*PAY[0], ""], [*PAY[1], "人民币"]], version=version)
            assert money(plan) == [(Decimal("1.03"), "CNY"), (Decimal("2.05"), "CNY")]
            assert questions(plan) == []


@pytest.mark.parametrize("value", ["CNH/XYZ", "CNH/USD", "CNH/€", "CNH/$", "人民币及CNH及USD"])
def test_the_yuan_alias_does_not_silence_a_second_currency(value):
    notes = [["币种", value]]
    assert table_import._preamble_foreign_currency(notes)[1] == 1
    assert money(parse([*notes, HEAD, PAY[0]])) == [(Decimal("1.03"), "")]
