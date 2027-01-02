"""The printed currency belongs to a particular account, posting or statement.

Synthetic originals only. The printed amounts, roles and expected currencies
below are independent of the reader. An empty currency counts with a question.
A conflict between two actual declarations holds the row.
"""
from decimal import Decimal
import json

import pytest

from app import account_identity, source_ledger, table_import, unit_statement_reading
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_feedback_import_api import complete
from test_original_table import _bind, _review
from test_signed_amount_direction import _csv, _xlsx
from test_table_currency_region_lifecycle import receipt
from test_table_structure_reading import records
from test_upgrade_reread import revert_current, status


OWN, OTHER = "000620090001", "000620090002"
HEAD = ["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额"]
FIRST = ["2031-02-01 10:00:01", OWN, OTHER, "借", "12.34"]
SECOND = ["2031-02-01 10:00:02", OWN, OTHER, "贷", "0.01"]
TITLE = "USD_账户历史流水_不含利息"


def _parse(heading, *rows, title="", version=None):
    lines = [[title], heading] if title else [heading]
    return table_import.parse(_csv(lines[0], [*lines[1:], *rows]), suffix=".csv", _structure_reading=True,
                              _ordinary_source_posting=True, _amount_sign=True, _unit_statement=version)


def _currencies(plan):
    return [row["currency"] for row in plan["rows"]]


def _questions(plan):
    return [record["source_row"] for record in plan["records"] if "amount_sign_question" in record["details"]]


@pytest.mark.parametrize("title", [
    TITLE, "USD（不含利息）", "USD 请核对", "美元_账户历史流水_不含手续费", "美元账户（余额不含利息）",
    "本表为美元交易，不含利息", "本行美元账户", "美元账户流水（2026年3月，不含作废交易）",
    "USD account (excluding interest)", "USD statement: excluding fees", "USD payments excluding reversals",
    "USD deposit account excluding fees", "美元存款账户（利息除外）", "港币账户（不含美元手续费）",
    "USD_账户历史流水_不含利息及手续费", "USD_账户历史流水_不含第三方代扣", "港币_明细_不含小额存款",
    "HKD Trade Account_不包括未结算款项", "不含美元，港币账户", "USD_账户历史流水_不含已退款项", "USD_账户历史流水_不含欧元手续费", "USD Trade Account (excluding fees)",
    "欧元账户_不含已撤销交易", "HK$ 账户流水（不含利息）", "KZT_账户历史流水_不含利息",
])
def test_a_qualification_of_the_postings_preserves_the_title(title):
    plan = _parse(HEAD, FIRST, SECOND, title=title)
    assert _currencies(plan) == ["", ""] and _questions(plan) == [3]
    assert [row["amount"] for row in plan["rows"]] == [Decimal("12.34"), Decimal("0.01")]


@pytest.mark.parametrize("note", [
    "不含以美元支付的交易", "不含美元账户", "不包括美元账户", "不包含美元账户", "美元账户除外", "非美元账户", "不以美元支付",
    "不得以美元支付", "若以港币付款则另行通知", "Business Unit: USD Desk", "本对账单不含外币账户交易",
    "本行吸收的本外币存款依照《存款保险条例》受到保护", "外币存款不受存款保险保障", "USD deposits are insured",
    "美元存款利率以公告为准", "户名：美元贸易公司", "户名：李福林", "参考汇率：USD 7.10",
    "不含usd账户", "USD Trading Company", "虚构美元贸易公司账户流水", "人民币账户（不含美元、欧元）", "人民币账户（不含美元手续费）", "摘要：购汇美元", "备注：购汇 USD",
])
def test_no_statement_of_a_foreign_currency(note):
    plan = _parse(HEAD, FIRST, SECOND, title=note)
    assert _currencies(plan) == ["CNY", "CNY"] and not _questions(plan)


@pytest.mark.parametrize("title", ["所有款项均以美元支付", "备注：美元账户", "备注：币种：美元",
                                   "Business Unit: USD Desk", "不以美元支付"])
@pytest.mark.parametrize("currency", ["人民币", "RMB", "HKD"])
def test_a_payment_note_or_remark_cannot_replace_a_written_currency(title, currency):
    plan = _parse([*HEAD, "币种"], [*FIRST, currency], title=title)
    assert _currencies(plan) == ["HKD" if currency == "HKD" else "CNY"] and not _questions(plan)


@pytest.mark.parametrize("heading", ["备注", "客户附言", "摘要1", "交易备注", "用途说明", "Note", "Memo"])
def test_a_repeated_remark_cannot_supply_a_missing_currency_or_overrule_one(heading):
    for currency, expected in [(None, "CNY"), ("人民币", "CNY"), ("USD", "USD")]:
        extra = [] if currency is None else [currency]
        head = [*HEAD, *([] if currency is None else ["币种"]), heading]
        plan = _parse(head, [*FIRST, *extra, "港币账户"], [*SECOND, *extra, "港币账户"])
        assert _currencies(plan) == [expected, expected] and not _questions(plan)


@pytest.mark.parametrize("column,first,other", [
    ("外币符号", "¥", "€"), ("外币符号", "￥", "£"), ("交易幣別", "", "港幣"),
])
def test_a_currency_like_cell_only_qualifies_its_own_payment(column, first, other):
    head = [*HEAD, "币种", column]
    good = [*SECOND, first, ""]
    bad = [*FIRST, first, other]
    for rows, held in [([bad, good], [2]), ([good, bad], [3]), ([bad, good, [*bad[:4], "7.25", first, other]], [2, 4])]:
        plan = _parse(head, *rows)
        assert [(row["currency"], row["amount"]) for row in plan["rows"]] == [("CNY", Decimal("0.01"))]
        assert [r["source_row"] for r in plan["records"] if r["reason_code"] == "invalid_currency"] == held


@pytest.mark.parametrize("label", ["USD_账户历史流水_不含利息", "USD 账户明细（不含手续费）", "USD account excluding interest"])
def test_a_title_does_not_set_a_currency_and_cannot_hide_a_conflict(label):
    for cell in ("CNY", "HKD", "¥", ""):
        plan = _parse([*HEAD, "币种"], [*FIRST, cell], title=label)
        assert not plan["rows"] and plan["records"][-1]["reason_code"] == "invalid_currency"
    assert _currencies(_parse([*HEAD, "币种"], [*FIRST, "USD"], title=label)) == ["USD"]


@pytest.mark.parametrize("note", ["币种：USD/€", "币种：USD€", "币种：USD/$", "币种：USD/XYZ", "币种：USD/KZT",
                                  "币种：USD/¥", "币种：美元/港币", "币种：外币", "币种：XYZ", "币种：036", "币种：$"])
def test_a_mixed_or_unreadable_account_label_cannot_fill_a_blank_cell(note):
    plan = _parse([*HEAD, "币种"], [*FIRST, ""], title=f"账号：{OWN} {note}")
    assert not plan["rows"] and plan["records"][-1]["reason_code"] == "invalid_currency"


def test_the_account_label_keeps_its_scope_and_the_trade_can_have_its_own_currency():
    plan = _parse([*HEAD, "币种"], [*FIRST, ""], [*SECOND, "HKD"], title=f"账号：{OWN} 币种：USD（不含利息）")
    assert _currencies(plan) == ["USD"] and plan["records"][-1]["reason_code"] == "invalid_currency"
    plan = _parse([*HEAD, "交易币种", "账户币种"], [*FIRST, "036", "人民币"], [*SECOND, "CNY", "美元"])
    assert _currencies(plan) == ["AUD", "CNY"] and not _questions(plan)
    conflict = _parse([*HEAD, "币种", "交易币种"], [*FIRST, "036", "美元"])
    assert not conflict["rows"] and conflict["records"][-1]["reason_code"] == "invalid_currency"


@pytest.mark.parametrize("note", ["NON-CNY account", "非人民币账户", "币种：非美元", "币种：美元除外", "币种：不含美元"])
def test_an_exclusion_is_no_positive_currency(note):
    plan = _parse(HEAD, FIRST, title=note)
    assert _currencies(plan) == [""] and _questions(plan) == [3]


def test_mixed_signs_and_excluded_fees_are_compared_only_with_what_they_qualify():
    title = "港币账户（不含美元手续费）"
    plan = _parse(HEAD, FIRST, title=title)
    question = json.loads(plan["records"][-1]["details"]["currency_question"])
    assert (question["text"], question["candidates"]) == ("港币账户(不含美元手续费)", ["CNY", "HKD"])
    for label, ok, wrong in [(title, "HKD", "USD"), ("币种：USD/€", "EUR", "HKD"),
                              ("Unit: USD", "USD", "HKD"), ("Unit: USD; Business Unit: EUR Desk", "USD", "EUR")]:
        for cell in (ok, wrong):
            booked = _parse([*HEAD, "币种"], [*FIRST, cell], title=label)
            assert _currencies(booked) == ([ok] if cell == ok else [])
            assert booked["records"][-1]["reason_code"] == ("transaction_valid" if cell == ok else "invalid_currency")


def test_a_business_unit_does_not_hide_a_real_magnitude():
    for label in ("Business Unit: USD Desk; Unit: thousands", "Unit: USD thousands"):
        plan = _parse(HEAD, FIRST, title=label)
        assert not plan["rows"] and plan["records"][-1]["reason_code"] == "unknown_unit"


def test_a_remark_cannot_cancel_a_named_accounts_currency():
    for comment in ("备注：港币账户", "附言：币种：HKD"):
        title = f"账号：{OWN} 账户币种：USD {comment}"
        plan = _parse([*HEAD, "币种"], [*FIRST, ""], [*SECOND, "USD"], title=title)
        assert _currencies(plan) == ["USD", "USD"] and not _questions(plan)


def test_only_the_supported_three_printed_digits_name_a_currency():
    codes = ["036", "０３６", "36", "0036", "012", "KZT", "840", "９７８", "USD/€", "非人民币", "NON-USD"]
    plan = _parse([*HEAD, "币种"], *([*FIRST[:4], f"{i}.01", code] for i, code in enumerate(codes, 1)))
    assert _currencies(plan) == ["AUD", "AUD", "36", "0036", "012", "KZT", "USD", "EUR", "USD/€", "非人民币", "NON-USD"]
    assert _questions(plan) == [4, 5, 6, 7, 10, 11, 12]


def test_debit_and_credit_headings_keep_their_exact_values_and_sides():
    for heading, expected in [(["借方金额", "贷方金额"], ""), (["借方金额(元)", "贷方金额(元)"], "")]:
        plan = _parse([*HEAD[:3], *heading], [*FIRST[:3], "90071992547409.93", ""], [*SECOND[:3], "", "0.01"], title=TITLE)
        assert [(r["currency"], r["amount"], r["payer_account"], r["payee_account"]) for r in plan["rows"]] == [
            (expected, Decimal("90071992547409.93"), OWN, OTHER), (expected, Decimal("0.01"), OTHER, OWN)]
        assert _questions(plan) == [3]
    assert not _parse([*HEAD[:3], "借方金额(USD)", "贷方金额(USD)"], [*FIRST[:3], "12.34", ""])["rows"]


def test_frozen_readings_stay_exact_when_interleaved():
    for version, expected in [(7, ["CNY"]), (None, [""]), (7, ["CNY"])]:
        plan = _parse(HEAD, FIRST, title=TITLE, version=version)
        assert _currencies(plan) == expected
        assert _questions(plan) == ([] if version else [3])
        assert table_import.source_readings(plan)["unit_statement"] == f"unit-statement-reading-v{version or 10}"
        numeric = _parse([*HEAD, "币种"], [*FIRST, "036"], version=version)
        assert _currencies(numeric) == (["036"] if version else ["AUD"])
        assert _questions(numeric) == ([2] if version else [])


def _reopen(database):
    assert account_identity.wait_idle(60)
    cold_reopen(database)


@pytest.mark.parametrize("suffix,encode", [("csv", _csv), ("xlsx", _xlsx)])
def test_registered_title_counts_once_and_the_exact_original_survives_reopen(client, database, make_case, suffix, encode):
    cid = make_case("Synthetic statement without a currency column")
    base = f"/api/v1/cases/{cid}"
    raw = encode([TITLE, "", "", "", ""], [HEAD, FIRST, SECOND])
    source = register(client, cid, (f"syn.{suffix}", raw))
    source_id = source["source_id"]
    before = receipt(client, cid, source_id)
    assert before["readings"]["unit_statement"] == "unit-statement-reading-v10"
    _reopen(database)
    assert funds(client, cid) == (2, [{"currency": "", "amount": "12.35"}])
    assert receipt(client, cid, source_id) == before
    assert client.get(f"{base}/sources/{source_id}/file").raise_for_status().content == raw
    questions = source_ledger.open_questions(int(cid))
    assert [(q["field"], q["state"], q["currency"]) for q in questions] == [("currency", "counted", "")]
    for number in (3, 4):
        row = source["rows"][number]
        assert row["disposition"] == "imported"
        evidence = json.loads(row["details"]["currency_question"])
        assert (evidence["line"], evidence["text"], evidence["candidates"]) == (1, TITLE, ["CNY", "USD"])
    assert withdraw(client, cid, source) == 200
    assert funds(client, cid) == (0, []) and not source_ledger.open_questions(int(cid))


def test_numeric_cells_remain_printed_and_unknown_codes_stay_separate(client, database, make_case):
    cid = make_case("Synthetic currency and original cells")
    data = [["2031-02-01 11:00:01", OWN, OTHER, "借", "90071992547409.93", "036", "港币账户"],
            ["2031-02-01 11:00:02", OWN, OTHER, "贷", "0.01", "０３６", "港币账户"],
            ["2031-02-01 11:00:03", OWN, OTHER, "借", "0.04", "36", "港币账户"],
            ["2031-02-01 11:00:04", OWN, OTHER, "借", "0.05", "XYZ", "港币账户"],
            ["2031-02-01 11:00:05", OWN, OTHER, "贷", "0.06", "RMB", "港币账户"]]
    raw = _csv([*HEAD, "币种", "交易备注"], data)
    source = register(client, cid, ("numerics.csv", raw))
    _reopen(database)
    count, amounts = funds(client, cid)
    assert count == 5
    assert {r["currency"]: r["amount"] for r in amounts} == {
        "AUD": "90071992547409.94", "36": "0.04", "XYZ": "0.05", "CNY": "0.06"}
    assert sorted((q["field"], q["currency"]) for q in source_ledger.open_questions(int(cid))) == [
        ("currency", "36"), ("currency", "XYZ")]
    for number, expected in enumerate(data, 2):
        fid = source["rows"][number]["flow_id"]
        path, scope = _bind(client, cid, fid)
        original = client.get(f"/api/flows/{fid}/original", params=scope).raise_for_status().json()["original"]
        table = _review(client, path, scope)
        assert table["verified"] and table["source_id"] == source["source_id"]
        assert original["source_row"] == table["source_row"] == number
        assert [cell["value"] for cell in original["cells"]] == expected
        page = table["table"]
        anchor = page["rows"][page["anchor"] - page["offset"]]
        assert (anchor["line"], anchor["values"]) == (number, expected)
    assert client.get(f"/api/flows/{fid}/original", params={**scope, "case_id": make_case("Synthetic other")}).status_code == 404
    assert withdraw(client, cid, source) == 200
    assert funds(client, cid) == (0, []) and not source_ledger.open_questions(int(cid))


def _previous_reading(old):
    # Exercise the registered previous reader, preserving the other readings.
    old.setattr(unit_statement_reading, "version", lambda: 7)
    old.setattr(unit_statement_reading, "POLICY", "unit-statement-reading-v7")
    old.setitem(imports._READING_GATES, "unit_statement", (7, unit_statement_reading.REPREVIEW))
    old.setattr(upgrade_reread, "REREAD_GENERATION", 119)


def test_old_ready_requires_a_new_preview(client, make_case, monkeypatch):
    cid = make_case("Synthetic stale currency preview")
    raw = _csv([TITLE, "", "", "", ""], [HEAD, FIRST, SECOND])
    with monkeypatch.context() as old:
        _previous_reading(old)
        view = preview(client, cid, raw)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "unit_statement_repreview")
    assert funds(client, cid) == (0, [])


@pytest.mark.parametrize("numeric", [False, True])
def test_upgrade_and_return_keep_the_original_journal_and_receipt(client, database, make_case, monkeypatch, numeric):
    cid = make_case("Synthetic currency rereading")
    raw = (_csv([*HEAD, "币种"], [[*FIRST, "036"], [*SECOND, "036"]]) if numeric
           else _csv([TITLE, "", "", "", ""], [HEAD, FIRST, SECOND]))
    with monkeypatch.context() as old:
        _previous_reading(old)
        view = preview(client, cid, raw)
        job = complete(client, cid, view)
    assert job["stage"] == "done"
    previous = job["result"]
    assert previous["readings"]["unit_statement"] == "unit-statement-reading-v7"
    original = records(client, cid, view)
    old_totals = (2, [{"currency": "036" if numeric else "CNY", "amount": "12.35"}])
    assert funds(client, cid) == old_totals
    _reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert (current["state"], current["generation"]) == ("current", 127), current
    def registration():
        [live] = database.q_raw(
            "select source_id, batch_id from import_source_operations where case_id=? and active", [cid])
        result = receipt(client, cid, live["source_id"])
        assert live["source_id"] == result["source_id"]
        assert str(live["batch_id"]) == result["batch_id"]
        return result

    current_receipt = registration()
    assert current_receipt["readings"]["unit_statement"] == "unit-statement-reading-v10"
    assert current_receipt["source_id"] != view["import_id"]
    assert current_receipt["batch_id"] != previous["batch_id"]
    # The old handle must not withdraw the replacement.
    gone = client.delete(f"/api/batches/{previous['batch_id']}", params={"case_id": cid})
    assert gone.status_code == 404
    assert registration() == current_receipt
    _reopen(database)
    assert funds(client, cid) == (2, [{"currency": "AUD" if numeric else "", "amount": "12.35"}])
    assert len(source_ledger.open_questions(int(cid))) == (0 if numeric else 1)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert receipt(client, cid, view["import_id"]) == previous
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    _reopen(database)
    assert funds(client, cid) == old_totals
    assert records(client, cid, view) == original
    assert registration() == previous
    assert receipt(client, cid, view["import_id"]) == previous
    path = f"/api/v1/cases/{cid}/sources/{view['import_id']}/file"
    assert client.get(path).raise_for_status().content == raw
