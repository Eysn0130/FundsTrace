"""A declaration belongs to its own movement or physical balance, in each region."""
import json
from decimal import Decimal

import pytest

from app import table_amount_sign
from app.services import imports, upgrade_reread
from test_amount_sign_preview_history import _preview_as
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_flag_inverted_facts import HEADER, WAIT, _check, _payment
from test_folder_evidence import archive, complete
from test_import_all_regions import stop
from test_posting_balance_competition import _books, _directions, _parse
from test_signed_amount_direction import _csv, _observations, _records, _xlsx
from test_upgrade_reread import facts, status


def _posting(currency="入账币种", unit="入账单位"):
    return ([*HEADER, "交易币种", "入账金额", currency, unit],
            ["2026-01-01 10:00:00", "7", "收", "101", "SYN-A", "SYN-P", "CNY", "100", "USD", "分"])


@pytest.mark.parametrize("currency,unit,zipped", [
    ("币种(本方入账)", "单位（入账金额）", False), ("幣別(記帳)", "計量單位(記帳金額)", True),
    ("币种:入账", "计量单位：入账金额", False), ("入账金额的币种", "单位(入账金额)(元/分)", False),
    ("币种【入账】", "单位【入账金额】", True), ("币种[入账]", "单位[入账金额]", False),
    ("入账币种", "入账计量单位", False), ("入账币代码", "入账单位", False),
    ("入帐货币", "入帐金额计量单位", True), ("記帳幣別", "記帳單位(元/分/角)", True),
])
def test_posted_declarations_survive_commit_and_reopen(client, make_case, database, currency, unit, zipped):
    header, row = _posting(currency, unit)
    raw = _csv(header, [row])
    if zipped:
        raw = archive([("posting.csv", raw)])
    view, records = _check(client, make_case(), raw, [("SYN-P", "SYN-A", "1.00", "USD")],
                           name="posting.zip" if zipped else "posting.csv", database=database)
    assert view["table_summary"]["currency_totals"] == {"USD": "1.00"}
    details = records[2]["details"]
    assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.00", "CNY")


@pytest.mark.parametrize("heading", ["交易后账户余额", "交易后账户当前余额", "交易后账户当前人民币余额", "交易后账户的当前余额"])
@pytest.mark.parametrize("suffix", ["csv", "xlsx", "zip"])
def test_opposite_closings_keep_all_flags_and_no_disputed_balance(client, make_case, database, suffix, heading):
    header, rows = _books(heading)
    for previous, current in zip(rows, rows[1:]):
        change = Decimal(current[1]) * (1 if current[2] == "进" else -1)
        assert Decimal(current[3]) - Decimal(previous[3]) == -change
        assert Decimal(current[8]) - Decimal(previous[8]) == change
    if suffix == "xlsx":
        rows.reverse()
    raw = (_xlsx if suffix == "xlsx" else _csv)(header, rows)
    if suffix == "zip":
        raw = archive([("balances.csv", raw)])
    view, records = _check(client, make_case(), raw, [_payment(row) for row in rows],
                           name=f"balances.{suffix}", database=database)
    assert view["table_summary"]["currency_totals"] == {"CNY": "23.10"}
    assert all(row["details"]["direction_basis"] == "explicit_direction" for row in records.values())
    assert all("原格保留" in row["details"]["balance_reading"] for row in records.values())


@pytest.mark.parametrize("heading", [
    "交易后账户当前余额", "本次交易后当前账户余额", "本方交易后账户当前账面余额",
    "交易后本账户余额", "当前账户余额", "当前本账户余额", "账户当前余额", "本方账户当前余额",
    "本次入账后账户的当前CNY余额", "本方账户记账后的人民币账面结余",
    "本笔交易后的账户余额", "交易后账号余额", "本方账户余额", "交易后本端帐户余额", "入帐后帐户账面余额", "記賬後賬戶餘額", "账后余额",
])
def test_other_own_closings_can_refute_but_never_replace_the_selected_book(heading):
    header, rows = _books(heading)
    plan = _parse(header, rows[::-1])
    assert _directions(plan) == [_payment(row) for row in rows[::-1]]
    assert all(row["balance"] is None for row in plan["rows"])


@pytest.mark.parametrize("heading", [
    "交易前账户当前余额", "交易后对方账户当前余额", "交易后账户当前可用余额",
    "对方交易后账户余额", "交易后对手帐户余额", "授信账户余额", "交易后账户可用余额",
    "账户余额（交易前）", "账户发生额", "交易发生额余额", "交易前账户余额", "本方账户交易前余额",
    "交易前账户的当前人民币余额", "交易后对方账户的当前人民币余额", "交易后账户当前可用人民币余额",
    "交易后账户当前美元余额",
    "交易前账户当前人民币余额 单位=元", "交易后对方账户当前余额 单位=元",
    "交易后账户可用余额 单位=元", "交易后账户当前美元余额 单位=元",
])
def test_other_roles_cannot_refute_a_single_closing_book(heading):
    header, rows = _books(heading)
    plan = _parse(header, rows)
    assert _directions(plan) == [WAIT, *(_payment(row, inverse=True) for row in rows[1:])]
    assert [r["balance"] for r in plan["rows"]] == [Decimal(row[3]) for row in rows[1:]]


@pytest.mark.parametrize("original", ["原币种", "交易币代码", "原交易货币", "交易幣別", "原币"])
def test_transaction_and_posting_each_use_their_own_currency_and_scale(original):
    header, row = _posting("入账币", "入账单位(元/分)")
    header[6], row[6], row[1] = original, "EUR", "735"
    header += ["交易金额计量单位", "对方入账币代码", "对方入账计量单位", "账户币别"]
    row += ["分", "CNY", "元", "HKD"]
    plan = _parse(header, [row])
    assert _directions(plan) == [("SYN-P", "SYN-A", "1.00", "USD")]
    details = plan["records"][-1]["details"]
    assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.35", "EUR")


@pytest.mark.parametrize("label,value,expected", [
    ("入帐币代码", "USD", "1.00"), ("入账金额货币代码", "EUR", "invalid_currency"),
    ("入账货币/币别", "", "invalid_currency"), ("记帐金额计量单位", "角", "conflicting_unit"),
    ("入账计量单位", "厘", "unknown_unit"), ("入账金额币代码", "未知", "invalid_currency"),
    ("入账币种1", "HKD", "invalid_currency"), ("入账计量单位(待确认)", "千", "unknown_unit"),
    ("原交易币代码", "EUR", "invalid_currency"), ("币种(入账/记账)", "USD", "invalid_currency"),
    ("单位（入账金额）", "元", "conflicting_unit"), ("币种（入账）", "EUR", "invalid_currency"),
    ("本币入账金额单位", "分", "unknown_unit"), ("入账户币种", "EUR", "invalid_currency"),
    ("实际入账金额单位", "元", "conflicting_unit"), ("币种（实际入账）", "EUR", "invalid_currency"),
    ("本次实际入账金额单位", "元", "conflicting_unit"), ("本笔实际入账币种", "EUR", "invalid_currency"),
    ("单位（本方本笔实际记账金额）", "角", "conflicting_unit"), ("对方本次实际入账金额单位", "元", "1.00"),
    ("单位【入账金额】", "元", "conflicting_unit"), ("币种【入账】", "EUR", "invalid_currency"),
])
def test_unreadable_or_conflicting_declarations_never_use_a_default(label, value, expected):
    header, row = _posting()
    plan = _parse(header + [label], [row + [value]])
    assert _directions(plan) == [("SYN-P", "SYN-A", "1.00", "USD") if expected == "1.00" else expected]


@pytest.mark.parametrize("code,unit,conflict", [
    ("USD", "分", True), ("CNY", "分", False), ("未知", "分", True), ("USD", "厘", True),
])
def test_rival_declarations_apply_to_the_named_balance_only(code, unit, conflict):
    header, rows = _books("交易後帳戶餘額", scale=100)
    expected = [_payment(row, inverse=not conflict, currency="USD") for row in rows]
    header += ["交易后账户余额计量单位", "交易後帳戶餘額幣代碼", "入账金额", "入账计量单位", "入账币代码"]
    for row in rows:
        row += [unit, code, str(Decimal(row[1]) * 100), "分", "USD"]
        row[1] = "7.00"
    plan = _parse(header, rows)
    assert _directions(plan) == (expected if conflict else [WAIT, *expected[1:]])
    assert [r["balance"] for r in plan["rows"]] == (
        [None] * 21 if conflict else [Decimal(row[3]) for row in rows[1:]])


@pytest.mark.parametrize("changed", ["posting", "original", "neither"])
def test_saved_v9_needs_repreview_only_if_either_movement_changed(client, make_case, monkeypatch, changed):
    case = make_case()
    header, row = _posting(unit="入账计量单位" if changed == "posting" else "入账单位")
    if changed == "original":
        row[-1] = "元"
        header.append("交易金额计量单位")
        row.append("分")
    raw = _csv(header, [row])
    old = _preview_as(client, case, raw, 9, monkeypatch)
    assert old["table_summary"]["currency_totals"] == {"USD": "1.00" if changed == "neither" else "100.00"}
    job = complete(client, case, old, ready=True)
    if changed == "neither":
        assert job["stage"] == "done" and job["result"]["ok"] == 1
        assert _records(client, case, old)[2]["details"]["source_transaction_amount"] == "7.00"
    else:
        assert (job["stage"], job.get("error_code")) == ("error", table_amount_sign.REPREVIEW)
        assert not _observations(client, case)


@pytest.mark.parametrize("posting_currency", [None, "CNY", "USD"])
def test_a_default_cny_posting_cannot_rule_out_a_competing_book(posting_currency):
    header, rows = _books("交易后账户余额(USD)")
    header += ["入账金额"] + (["入账币别"] if posting_currency else [])
    for row in rows:
        row += [row[1]] + ([posting_currency] if posting_currency else [])
        row[6] = "EUR"
    plan = _parse(header, rows)
    if posting_currency == "CNY":
        assert _directions(plan) == [WAIT, *(_payment(row, inverse=True) for row in rows[1:])]
    else:
        assert _directions(plan) == [_payment(row, currency=posting_currency or "CNY") for row in rows]
        assert all(row["balance"] is None for row in plan["rows"])


@pytest.mark.parametrize("label", ["入帐币代码", "入账货币", "记账币别", "币种（入账金额）"])
def test_pre_table_posting_currency_is_not_a_transaction_declaration(label):
    header, row = _posting()
    header.pop(8)
    row.pop(8)
    plan = _parse([label + "：USD"] + [""] * (len(header) - 1), [header, row])
    assert _directions(plan)[-1] == ("SYN-P", "SYN-A", "1.00", "USD")
    assert plan["records"][-1]["details"]["source_transaction_currency"] == "CNY"


def test_v9_replays_its_amount_currency_and_previously_inverted_segment():
    for currency, unit, amount, code in [
        ("入账币种", "入账计量单位", "100.00", "USD"), ("入账币代码", "入账单位", "1.00", "CNY"),
        ("入账币种", "入账单位", "1.00", "USD"),
    ]:
        header, row = _posting(currency, unit)
        assert _directions(_parse(header, [row], reading=9)) == [("SYN-P", "SYN-A", amount, code)]
    header, rows = _books("交易后账户余额")
    assert _directions(_parse(header, rows, reading=9)) == [WAIT, *(_payment(r, inverse=True) for r in rows[1:])]


@pytest.mark.parametrize("interrupted", [False, True], ids=["reread", "resume"])
@pytest.mark.parametrize("scenario", ["balance", "posting"])
def test_old_registration_and_frozen_commit_use_the_same_final_postings(
        client, make_case, database, monkeypatch, interrupted, scenario):
    case = make_case()
    base = f"/api/v1/cases/{case}"
    if scenario == "balance":
        header, rows = _books("交易后账户余额")
        raw = _csv(header, rows)
        old_count, old_total = 20, "22.10"
        expected = [(*_payment(row), None) for row in rows]
    else:
        header, row = _posting("入账币代码", "入账计量单位")
        raw = _csv(header, [row])
        old_count, old_total = 1, "100.00"
        expected = [("SYN-P", "SYN-A", "1.00", "USD", "101.00")]
    with monkeypatch.context() as old:
        old.setattr(upgrade_reread, "REREAD_GENERATION", 35)
        old.setattr(imports, "AMOUNT_SIGN_READING", 9)
        old.setitem(imports._READING_GATES, "amount_sign", (9, table_amount_sign.REPREVIEW))
        old.setattr(table_amount_sign, "READING", "amount-sign-reading-v9")
        old.setattr(imports, "code_identity", lambda: "0" * 32)
        view = preview(client, case, raw)
        key = view["import_id"]
        assert view["automatic"] and view["table_summary"]["currency_totals"] == {"CNY": old_total}
        if interrupted:
            stop(client, case, view, monkeypatch)
        else:
            receipt = complete(client, case, view, ready=True)["result"]
            assert receipt["ok"] == old_count and receipt["readings"]["amount_sign"] == "amount-sign-reading-v9"
    before = facts(database, case)
    if interrupted:
        assert not before["flows"]
        database.x("update import_sessions set owner_token='prior-process' where import_id=?", [key])
        assert imports.recover_interrupted()["resumed"] == 1
        imports.wait_resumed(30)
        assert imports.recover_interrupted()["resumed"] == 0
    else:
        assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
        assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    cold_reopen(database)
    if scenario == "posting":
        # v9 did not use either denomination column. The original public
        # mapping is identical, but this replacement requires confirmation.
        assert facts(database, case) == before
        task = base + f"/imports/{key}"
        job = client.get(task).raise_for_status().json()
        if interrupted:
            assert (job["stage"], job["error_code"]) == ("error", "import_interrupted")
            review = client.post(task + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
        else:
            assert job["result"] == receipt
            assert status(client, case)["needs_review"][0]["source_id"] == key
            review = client.post(base + f"/reread/sources/{key}/preview")
        revised = review.raise_for_status().json()
        assert not revised["automatic"] and facts(database, case) == before
        result = complete(client, case, revised, ready=True)["result"]
        assert result["ok"] == 1 and result["readings"]["amount_sign"] == "amount-sign-reading-v18"
        cold_reopen(database)
        assert [(r["payer_account"], r["payee_account"], r["amount"], r["currency"], r["balance"])
                for r in _observations(client, case)] == expected
        source = base + f"/sources/{revised['import_id']}"
        assert client.get(source + "/file").raise_for_status().content == raw
        client.delete(source + "/operation", params={"expected_batch_id": result["batch_id"]}).raise_for_status()
        assert not _observations(client, case)
        return
    found = sorted(_observations(client, case), key=lambda r: r["trade_time"])
    assert [(r["payer_account"], r["payee_account"], r["amount"], r["currency"], r["balance"])
            for r in found] == expected
    assert client.get(base + f"/sources/{key}/file").raise_for_status().content == raw
    result = client.get(base + f"/imports/{key}").raise_for_status().json()["result"]
    if interrupted:
        assert result["ok"] == len(expected) and result["readings"]["amount_sign"] == "amount-sign-reading-v18"
        client.delete(base + f"/sources/{key}/operation",
                      params={"expected_batch_id": result["batch_id"]}).raise_for_status()
        cold_reopen(database)
        assert not _observations(client, case)
    else:
        assert result == receipt
        from test_upgrade_reread import revert_current
        assert revert_current(client, case).raise_for_status().json()["state"] == "reverted"
        cold_reopen(database)
        assert facts(database, case) == before


@pytest.mark.parametrize("unit,expected", [("元", "100.00"), ("角", "10.00"), ("分", "1.00")])
def test_only_the_own_declaration_applies_even_when_the_other_side_comes_first(unit, expected):
    header, row = _posting("本方入帐币代码", "本方入账计量单位（元、角、分）")
    header[7], row[-1] = "本方入帐金额", unit
    header[7:7] = ["对端入账金额", "对端入账币种", "对端入账计量单位"]
    row[7:7] = ["900", "EUR", "元"]
    assert _directions(_parse(header, [row])) == [("SYN-P", "SYN-A", expected, "USD")]


def test_the_row_must_use_a_unit_named_by_the_header():
    header, row = _posting(unit="入账单位（元/分）")
    row[-1] = "角"
    assert _directions(_parse(header, [row])) == ["conflicting_unit"]


def test_unrelated_unit_name_is_not_a_scale_and_an_amount_is_not_a_balance():
    header, row = _posting()
    assert _directions(_parse(header + ["交易单位"], [row + ["SYN-ORG"]])) == [("SYN-P", "SYN-A", "1.00", "USD")]
    header, rows = _books("交易后账户余额（发生额）")
    assert _directions(_parse(header, rows)) == [WAIT, *(_payment(r, inverse=True) for r in rows[1:])]


def test_each_repeated_header_locates_the_declarations_again():
    header, row = _posting("入账币代码", "入账计量单位")
    second = [*header[:7], header[9], header[7], header[8]]
    other = ["2026-01-01 10:01:00", *row[1:7], "角", "12", "EUR"]
    plan = _parse(header, [row, second, other])
    assert _directions(plan) == [
        ("SYN-P", "SYN-A", "1.00", "USD"), "repeated_header", ("SYN-P", "SYN-A", "1.20", "EUR")]


@pytest.mark.parametrize("heading", ["入账币代码", "账户币代码", "交易币代码", "币种（入账）"])
def test_an_unbound_foreign_code_is_not_a_missing_currency(heading):
    header, row = _posting()
    # No separate posting: a foreign code is evidence against the ordinary default.
    plan = _parse([*header[:6], heading], [[*row[:6], "USD"]])
    assert _directions(plan) == ["invalid_currency"]


def test_an_unresolved_account_currency_is_not_a_missing_declaration():
    header, row = _posting(currency="账户币种1")
    assert _directions(_parse(header, [row])) == ["invalid_currency"]


def test_original_and_posted_scales_with_separate_foreign_codes_round_trip(client, make_case, database):
    header, row = _posting("入账货币/币别", "入帐计量单位（元/角/分）")
    header[6], row[6], row[1] = "原交易币代码", "EUR", "735"
    header += ["交易金额计量单位（元/分）", "交易余额计量单位（元/角）", "交易余额币代码"]
    row += ["分", "角", "USD"]
    _, records = _check(client, make_case(), _csv(header, [row]), [("SYN-P", "SYN-A", "1.00", "USD")],
                        database=database)
    details = records[2]["details"]
    assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.35", "EUR")
    assert _parse(header, [row])["rows"][0]["balance"] == Decimal("10.10")


@pytest.mark.parametrize("code,unit,old_amount,old_currency", [
    ("入账币种", "单位（入账金额）", "100.00", "USD"),
    ("币种(入账)", "入账单位", "1.00", "CNY"),
])
def test_v10_keeps_the_old_reading_but_cannot_commit_it(
        client, make_case, monkeypatch, code, unit, old_amount, old_currency):
    case = make_case()
    header, row = _posting(code, unit)
    header[7] = "本方入账金额"
    data = _csv(header, [row])
    old = _preview_as(client, case, data, 10, monkeypatch)
    assert old["table_summary"]["currency_totals"] == {old_currency: old_amount}
    job = complete(client, case, old, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", table_amount_sign.REPREVIEW)
    assert not _observations(client, case)
    _, records = _check(client, case, data, [("SYN-P", "SYN-A", "1.00", "USD")])
    original = records[2]["details"]
    assert (original["source_transaction_amount"], original["source_transaction_currency"]) == ("7.00", "CNY")


@pytest.mark.parametrize("code,display,expected", [
    (None, "[$€-407]", "invalid_currency"), ("¥", "[$$-409]", "invalid_currency"),
    (None, "[$¥-804]", "CNY"), ("人民币", "[$€-407]", "CNY"), ("USD", "[$$-409]", "USD"),
])
def test_posted_amount_cell_has_its_own_display_format(client, make_case, database, code, display, expected):
    from io import BytesIO
    from openpyxl import Workbook

    header, row = _posting()
    book = Workbook()
    sheet = book.active
    sheet.append(header[:9 if code else 8])
    sheet.append(row[:7] + [100] + ([code] if code else []))
    sheet["H2"].number_format = display + "#,##0.00"
    data = BytesIO()
    book.save(data)
    book.close()
    result = expected if expected == "invalid_currency" else ("SYN-P", "SYN-A", "100.00", expected)
    _check(client, make_case(), data.getvalue(), [result], name="currency.xlsx", database=database)


@pytest.mark.parametrize("label", [
    "入账金额 单位：分", "单位（入账金额）：分", "入账金额单位：分", "单位【入账金额】=分", "入账单位为分", "实际入账金额单位：分",
    "币种（美元）；本笔实际入账金额 单位：分", "原交易币种：EUR；币种（美元）；本方入账金额 单位：分",
])
def test_pre_table_scale_agrees_with_every_posting_declaration(label):
    header, row = _posting()
    row[6] = "EUR"
    for unit, expected in (("分", ("SYN-P", "SYN-A", "1.00", "USD")), ("元", "conflicting_unit")):
        plan = _parse([label] + [""] * (len(header) - 1), [header, [*row[:-1], unit]])
        assert _directions(plan)[-1] == expected


@pytest.mark.parametrize("code,expected", [("¥", "invalid_currency"), ("￥", "invalid_currency"),
                                             ("人民币", "CNY"), ("USD", "USD")])
def test_only_a_stated_currency_can_override_the_posting_format(client, make_case, code, expected):
    from io import BytesIO
    from openpyxl import Workbook

    header, row = _posting()
    book = Workbook()
    sheet = book.active
    sheet.append(["币种（入账）：" + code] + [""] * 7)
    sheet.append(header[:8])
    sheet.append([*row[:6], "EUR", 100])
    sheet["H3"].number_format = "[$€-407]#,##0.00"
    data = BytesIO()
    book.save(data)
    book.close()
    case = make_case()
    view = preview(client, case, data.getvalue(), "posting.xlsx")
    receipt = complete(client, case, view, ready=True)["result"]
    if expected == "invalid_currency":
        assert receipt["table_summary"]["reason_counts"] == {"preamble": 1, expected: 1}
        assert not _observations(client, case)
    else:
        [flow] = _observations(client, case)
        assert (flow["amount"], flow["currency"]) == ("100.00", expected)


@pytest.mark.parametrize("unit", ["单位【入账金额】", "本笔实际入账金额单位"])
def test_equal_posted_totals_cannot_hide_a_new_unit_column_in_an_old_ready(client, make_case, monkeypatch, unit):
    header, row = _posting(unit=unit)
    row[-1] = "元"
    case = make_case()
    raw = _csv(header, [row])
    old = _preview_as(client, case, raw, 11, monkeypatch)
    assert old["table_summary"]["currency_totals"] == {"USD": "100.00"}
    job = complete(client, case, old, ready=True)
    assert (job["stage"], job["error_code"]) == ("error", table_amount_sign.REPREVIEW)
    assert not _observations(client, case)
    fresh = preview(client, case, raw)
    assert fresh["table_summary"]["currency_totals"] == {"USD": "100.00"}
    assert fresh["mapping"] == old["mapping"]


@pytest.mark.parametrize("caption,reason", [
    ("入账币种(ISO)：USD", "invalid_currency"), ("币种(入账/记账)：EUR", "invalid_currency"),
    ("单位【入账金额】", "unknown_unit"),
])
def test_a_dangling_caption_cannot_be_erased_by_a_clearer_column(caption, reason):
    header, row = _posting()
    plan = _parse([caption] + [""] * (len(header) - 1), [header, row])
    assert _directions(plan)[-1] == reason


@pytest.mark.parametrize("label,unit", [
    ("本对账单币种为美元", "实际入账金额单位"), ("币种美元", "单位（实际入账金额）"),
    ("币种（美元）", "本方实际入账金额单位"),
    ("原交易币种：EUR；币种（美元）", "本笔实际入账金额单位"),
    ("原交易币种：EUR；币种（美元）；", "入账单位"),
    ("原交易币种：EUR；； 币种（美元）;　；", "入账单位"),
    ("币种美元；原交易币种：EUR", "单位（本次实际入账金额）"),
    ("交易明细；币种（美元）；", "入账单位"),
    ("原交易币种：EUR；；币种：美元；交易明细", "入账单位"),
    ("对方账户入账币种（港币）；账户币种（美元）；", "入账单位"),
    ("对方账户 入账币种（港币）；账户币种（美元）；", "入账单位"),
    ("交易对方账户 入账币种（港币）；账户币种（美元）；", "入账单位"),
    ("对方账户的 入账币种（港币）；账户币种（美元）；", "入账单位"),
    ("对方账户的入账币种（港币）；账户币种（美元）；", "入账单位"),
    ("对方账号 入账币种（港币）；账户币种（美元）；", "入账单位"),
    ("对方账号入账币种（港币）；账户币种（美元）；", "入账单位"),
])
def test_actual_posting_freezes_both_scale_and_statement_currency(client, make_case, database, label, unit):
    from app import import_preview_cache

    case = make_case()
    header, row = _posting(unit=unit)
    row[6] = "EUR"
    del header[8], row[8]
    raw = _csv([label] + [""] * (len(header) - 1), [header, row])
    view = preview(client, case, raw)
    assert view["automatic"] and view["table_summary"]["currency_totals"] == {"USD": "1.00"}
    import_preview_cache.discard(view["import_id"])
    receipt = complete(client, case, view, ready=True)["result"]
    cold_reopen(database)
    [flow] = _observations(client, case)
    assert (flow["amount"], flow["currency"]) == ("1.00", "USD")
    source = _records(client, case, view)[3]["details"]
    assert (source["source_transaction_amount"], source["source_transaction_currency"]) == ("7.00", "EUR")
    evidence = receipt["table_summary"]["mapping_evidence"]
    assert any(e["field"] == "posting_amount_unit" and e["column_index"] == "9" and e["column"] == unit
               for e in evidence)
    [posting] = [e for e in evidence if e["field"] == "posting_amount"]
    assert posting["column_index"] == "8"
    assert json.loads(posting["posting_declarations"]) == [[1, 1, "account_currency", 1, 1, "USD", False]]


@pytest.mark.parametrize("captions", [
    ["本对账单币种为美元", "账户币种:HKD"], ["本对账单币种为美元，账户币种:HKD"], ["币种（美元/港币）"],
    ["币种（美元）；币种（港币）"], ["币种美元 币种港币"], ["原交易币种：EUR；币种（USD）；账户币种（HKD）"],
    ["币种（美元）；币种：；"], ["币种：；币种（美元）；"], ["币种：USD、HKD；"], ["币种（美元、港币）；"],
    ["币种（美元）；币种（港币）；　；"],
    ["交易明细；币种：USD、HKD；"], ["交易明细；币种（美元、港币）；"],
    ["币种：USD；HKD；交易明细"], ["交易明细；币种：；币种（美元）；"],
    ["币种：美元、未知；"], ["币种（美元）、港币；"],
])
def test_opposed_account_captions_cannot_become_a_currency_default(captions):
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    plan = _parse(captions + [""] * (len(header) - len(captions)), [header, row])
    assert _directions(plan)[-1] == "invalid_currency"


@pytest.mark.parametrize("captions,scope,positions", [
    (["币种（美元）；币种（港币）；"], "account_currency", [(1, "USD"), (1, "HKD")]),
    (["币种（美元）；币种（港币）；交易明细；"], "account_currency", [(1, "USD"), (1, "HKD")]),
    (["交易明细；入账币种（美元）；入账币种（港币）；"], "currency", [(1, "USD"), (1, "HKD")]),
    (["交易明细 入账币种（美元）；入账币种（港币）；"], "currency", [(1, "USD"), (1, "HKD")]),
    (["交易明细 入账 币种：港币 入账币种：美元"], "currency", [(1, "HKD"), (1, "USD")]),
    (["入账账户币种：美元；入账币种：港币；"], "currency", [(1, "USD"), (1, "HKD")]),
    (["入账 账户币种：美元；入账币种：港币；"], "currency", [(1, "USD"), (1, "HKD")]),
    (["交易明细 本次实际入账 币种（美元）；入账币种（港币）；"], "currency", [(1, "USD"), (1, "HKD")]),
    (["交易明细；入账币种（港币）；入账币种（美元）；"], "currency", [(1, "HKD"), (1, "USD")]),
    (["交易明细", "入账币种（美元）；", "入账币种（港币）；"], "currency", [(2, "USD"), (3, "HKD")]),
    (["入账币种（美元），；交易明细；；入账币种（港币）"], "currency", [(1, "USD"), (1, "HKD")]),
])
def test_final_separator_preserves_both_physical_currency_declarations(
        client, make_case, database, captions, scope, positions):
    _check_currency_hold(client, make_case(), database, captions, scope, positions)


@pytest.mark.parametrize("caption", [
    "币种：美元、未知；", "币种：美元，未知；", "币种：美元，缅元；", "币种：美元，未知是否可用；",
    "币种：美元，缅元（代码：MMK）；", "币种（美元，缅元（代码：MMK））；",
    "币种：美元，缅元（代码：MMK，入账币种：美元）；",
])
def test_unread_currency_continuation_is_not_a_title(client, make_case, database, caption):
    _check_currency_hold(client, make_case(), database, [caption], "account_currency", [(1, "?")])


def _check_currency_hold(client, case, database, captions, scope, positions):
    from app import import_preview_cache

    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    raw = _csv(captions + [""] * (len(header) - len(captions)), [header, row])
    view = preview(client, case, raw)
    assert not view["automatic"] and view["table_summary"]["accepted"] == 0
    import_preview_cache.discard(view["import_id"])
    receipt = complete(client, case, view, ready=True)["result"]
    cold_reopen(database)
    assert not _observations(client, case)
    assert _records(client, case, view)[3]["reason_code"] == "invalid_currency"
    for summary in (view["table_summary"], receipt["table_summary"]):
        [binding] = [e for e in summary["mapping_evidence"] if e["field"] == "posting_amount"]
        assert json.loads(binding["posting_declarations"]) == [
            [1, col, scope, 1, col, code, False] for col, code in positions]


@pytest.mark.parametrize("caption", [
    "交易明细 入账币种（美元）", "原交易 币种：EUR，入账 币种：美元", "对方 入账币种（港币）；入账币种（美元）",
    "入账币种（美元）；对方入账币种（港币）；", "入账币种（美元），对方入账币种（港币）；",
    "入账币种（美元），对方币种（港币）；", "入账币种（美元），原交易 币种：EUR；",
    "入账币种（美元），对方的 账号 的 入账 币种（港币）；",
    "对方 账户 的 入账币种（港币） 本方入账币种（美元）；",
    "对方账号；入账币种（美元）；",
])
def test_space_only_starts_an_independent_posting_role(caption):
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    plan = _parse([caption] + [""] * (len(header) - 1), [header, row])
    assert _directions(plan)[-1] == ("SYN-P", "SYN-A", "1.00", "USD")
    details = plan["records"][-1]["details"]
    assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.00", "EUR")
    [binding] = [e for e in plan["mapping_evidence"] if e["field"] == "posting_amount"]
    assert json.loads(binding["posting_declarations"]) == [[1, 1, "currency", 1, 1, "USD", False]]


@pytest.mark.parametrize("heading", [
    "交易后账户当前余额：分", "本方交易后账户当前余额〔分〕",
    "交易后账户当前人民币余额 单位：分", "交易后账户当前人民币余额 单位=分", "交易后账户当前人民币余额（单位＝分）",
])
def test_rival_balance_punctuation_keeps_its_own_scale(heading):
    header, rows = _books(heading, scale=100)
    assert _directions(_parse(header, rows)) == [_payment(row) for row in rows]
    rows[10][-1] = str(Decimal(rows[10][-1]) + 1)
    assert _directions(_parse(header, rows)) == [WAIT, *(_payment(row, inverse=True) for row in rows[1:])]


@pytest.mark.parametrize("value,scale", [
    ("本笔实际入账金额", "实际入账金额单位"), ("入账金额", "本笔实际入账金额单位"),
    ("本方本次实际记账金额", "本次本方记账计量单位"),
    ("本 次 实 际 入 账 金 额", "本次实际入账金额单位"),
])
def test_qualified_posting_preserves_both_movements_and_binds_the_physical_columns(
        client, make_case, database, value, scale):
    from app import import_preview_cache

    header, row = _posting(unit=scale)
    header[7], row[6] = value, "EUR"
    case = make_case()
    view = preview(client, case, _csv(header, [row]))
    assert view["automatic"] and view["table_summary"]["currency_totals"] == {"USD": "1.00"}
    import_preview_cache.discard(view["import_id"])
    receipt = complete(client, case, view, ready=True)["result"]
    cold_reopen(database)
    [flow] = _observations(client, case)
    assert (flow["amount"], flow["currency"]) == ("1.00", "USD")
    details = _records(client, case, view)[2]["details"]
    assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.00", "EUR")
    assert sorted((int(e["column_index"]), e["field"], e["column"])
                  for e in receipt["table_summary"]["mapping_evidence"] if e["basis"] == "posting_binding") == [
        (8, "posting_amount", value), (9, "posting_currency", "入账币种"), (10, "posting_amount_unit", scale)]
    for other, expected in [("分", ("SYN-P", "SYN-A", "1.00", "USD")), ("元", "conflicting_unit")]:
        assert _directions(_parse(header + ["本笔实际入账金额单位"], [row + [other]])) == [expected]


def test_v12_replays_the_previous_posting_scale_and_closing_balance_scope():
    header, row = _posting(unit="本笔实际入账金额单位")
    row[6] = "EUR"
    assert _directions(_parse(header, [row], reading=12)) == [("SYN-P", "SYN-A", "100.00", "USD")]
    assert _directions(_parse(header, [row])) == [("SYN-P", "SYN-A", "1.00", "USD")]
    header, rows = _books("交易后账户当前人民币余额")
    assert _directions(_parse(header, rows, reading=12)) == [WAIT, *(_payment(r, inverse=True) for r in rows[1:])]
    assert _directions(_parse(header, rows)) == [_payment(r) for r in rows]


def test_v13_keeps_its_last_clause_and_assigned_unit_interpretations():
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    for caption, old, current in [
        ("原交易币种：EUR；币种（美元）；", "CNY", ("SYN-P", "SYN-A", "1.00", "USD")),
        ("币种（美元）；币种（港币）；", "USD", "invalid_currency"),
    ]:
        top = [caption] + [""] * (len(header) - 1)
        assert _directions(_parse(top, [header, row], reading=13))[-1] == ("SYN-P", "SYN-A", "1.00", old)
        assert _directions(_parse(top, [header, row]))[-1] == current
    header, rows = _books("交易后账户当前人民币余额 单位=元")
    assert _directions(_parse(header, rows, reading=13)) == [WAIT, *(_payment(r, inverse=True) for r in rows[1:])]
    assert _directions(_parse(header, rows)) == [_payment(r) for r in rows]


def test_v14_retains_the_effect_of_a_title_before_two_posting_currencies():
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    for first, second, previous in [("美元", "港币", "HKD"), ("港币", "美元", "USD")]:
        top = [f"交易明细；入账币种（{first}）；入账币种（{second}）；"] + [""] * (len(header) - 1)
        assert _directions(_parse(top, [header, row], reading=13))[-1] == "invalid_currency"
        assert _directions(_parse(top, [header, row], reading=14))[-1] == ("SYN-P", "SYN-A", "1.00", previous)
        assert _directions(_parse(top, [header, row]))[-1] == "invalid_currency"


def test_spaced_title_and_unread_currency_list_replay_before_rechecking():
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    for label, old14, old15 in [
        ("交易明细 入账币种（美元）；入账币种（港币）；", "HKD", "HKD"),
        ("币种：美元，未知；", None, "USD"),
        ("币种：美元，缅元；", None, "USD"),
    ]:
        top = [label] + [""] * (len(header) - 1)
        for version, currency in [(14, old14), (15, old15), (True, None)]:
            expected = ("SYN-P", "SYN-A", "1.00", currency) if currency else "invalid_currency"
            assert _directions(_parse(top, [header, row], reading=version))[-1] == expected


@pytest.mark.parametrize("caption, prior, current", [
    ("入账 账户币种：美元；入账币种：港币；", "HKD", None),
    ("对方账户 入账币种（港币）；账户币种（美元）；", "HKD", "USD"),
    ("币种：美元，缅元（代码：MMK）；", "USD", None),
    ("入账币种（美元），对方入账币种（港币）；", None, "USD"),
])
def test_v16_replays_the_original_caption_boundaries(caption, prior, current):
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    top = [caption] + [""] * (len(header) - 1)
    for reading, currency in [(16, prior), (True, current)]:
        expected = ("SYN-P", "SYN-A", "1.00", currency) if currency else "invalid_currency"
        assert _directions(_parse(top, [header, row], reading=reading))[-1] == expected


@pytest.mark.parametrize("owner", ["对方账户的", "对方账号"])
def test_v17_replays_the_peer_qualifier_before_rebinding(owner):
    header, row = _posting()
    row[6] = "EUR"
    del header[8], row[8]
    for space in ("", " "):
        top = [f"{owner}{space}入账币种（港币）；账户币种（美元）；"] + [""] * (len(header) - 1)
        for version, currency in [(17, "HKD" if space else "USD"), (True, "USD")]:
            assert _directions(_parse(top, [header, row], reading=version))[-1] == (
                "SYN-P", "SYN-A", "1.00", currency)
