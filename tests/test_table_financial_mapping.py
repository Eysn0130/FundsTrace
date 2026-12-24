"""Independent synthetic facts for the bounded v7 financial interpretation.

The public upload/commit path remains automatic and preserves every rejected
source record; the parser examples state expected facts without its helpers.
"""
import csv
import datetime as dt
from decimal import Decimal
import io

from openpyxl import Workbook
import pytest

from app import case_packages, table_import
from test_automatic_table_import import preview
from test_feedback_import_api import complete


def table_bytes(headers, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def parse(headers, rows, **options):
    return table_import.parse(table_bytes(headers, rows), suffix=".csv", **options)


def workbook_bytes(sheets):
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets:
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def assert_unresolved(record, issue=None):
    assert record["disposition"] == "unresolved"
    assert record["details"]["financial_effect"] == "undetermined"
    assert record["details"]["reason"]
    if issue:
        assert issue in record["details"].get("validation_issues", record["reason_code"]).split(",")


@pytest.mark.parametrize("direction_header,direction,payer,payee", [
    ("收付方向", "收", "SYN-OTHER", "SYN-OWN"),
    ("借贷方向", "借", "SYN-OWN", "SYN-OTHER"),
    ("收支类型", "收入", "SYN-OTHER", "SYN-OWN"),
])
def test_v7_exact_financial_aliases_preserve_parties_amount_and_time(direction_header, direction, payer, payee):
    plan = parse(["交易日期时间", "account", "counterparty account", direction_header, "交易发生金额/分"],
                 [["2026-01-01 12:34:56.123456", "SYN-OWN", "SYN-OTHER", direction, "123"]])
    assert plan["profile"] == table_import.PROFILE
    assert plan["stats"]["accepted"] == 1
    row = plan["rows"][0]
    assert (row["payer_account"], row["payee_account"], row["amount"], row["trade_time"]) == (
        payer, payee, Decimal("1.23"), dt.datetime(2026, 1, 1, 12, 34, 56, 123456))


@pytest.mark.parametrize("header,direction,payer,payee", [
    ("Credit/Debit", "credit", "SYN-OTHER", "SYN-OWN"),
    ("Debit/Credit", "debit", "SYN-OWN", "SYN-OTHER"),
])
def test_complete_slash_direction_aliases_import_with_monetary_slash_unit(client, database, make_case, header, direction, payer, payee):
    cid = make_case("Synthetic complete direction header")
    content = table_bytes(["date", "account", "counterparty account", header, "amount/分"],
                          [["2026-01-01", "SYN-OWN", "SYN-OTHER", direction, "123"]])
    job = complete(client, cid, preview(client, cid, content))
    assert job["stage"] == "done", job
    assert job["result"]["ok"] == 1
    assert database.q_raw("select payer_account,payee_account,amount from flows where case_id=?", [cid]) == [
        {"payer_account": payer, "payee_account": payee, "amount": Decimal("1.23")}]


@pytest.mark.parametrize("field,primary,other,selected,value,issue", [
    ("currency", "currency", "交易币种", "CNY", "人民币", None),
    ("currency", "currency", "交易币种", "CNY", "USD", "invalid_currency"),
    ("status", "status", "交易状态", "success", "成功", None),
    ("status", "status", "交易状态", "success", "failed", "question"),
])
def test_advanced_mapping_preserves_all_currency_and_status_candidates(client, database, make_case, field, primary, other, selected, value, issue):
    cid = make_case("Synthetic mapped financial candidates")
    content = table_bytes(["date", "payer_account", "payee_account", "amount", primary, other],
                          [["2026-01-01", "SYN-A", "SYN-B", "1.23", selected, value]])
    initial = preview(client, cid, content)
    rechecked = client.post(f"/api/v1/cases/{cid}/imports/{initial['import_id']}/preview",
                            json={"mode": initial["mode"], "mapping": {**initial["mapping"], field: primary}})
    assert rechecked.status_code == 200, rechecked.text
    view = rechecked.json()
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (
        (1, 0) if issue in {None, "question"} else (0, 1))
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert job["result"]["ok"] == (1 if issue in {None, "question"} else 0)
    rows = database.q_raw("select amount,currency from flows where case_id=?", [cid])
    record = client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/report").json()["items"][0]
    # One column that says success and another a failure, with no balance to tell: counted, with a question.
    assert ('"field":"status"' in record["details"].get("amount_sign_question", "")) == (issue == "question")
    if issue in {None, "question"}:
        assert rows == [{"amount": Decimal("1.23"), "currency": "CNY"}]
    else:
        assert rows == []
        assert_unresolved(record, issue)
        assert record["flow_id"] is None


@pytest.mark.parametrize("unit,amount,expected", [
    ("元", "1.23", "1.23"), ("yuan", "1.23", "1.23"),
    ("分", "123", "1.23"), ("cents", "123", "1.23"),
    ("角", "12.3", "1.23"), ("jiao", "12.3", "1.23"),
    ("千元", "0.00123", "1.23"), ("thousand yuan", "0.00123", "1.23"),
    ("万元", "0.000123", "1.23"), ("ten thousand yuan", "0.000123", "1.23"),
])
def test_independent_amount_unit_column_is_exact(unit, amount, expected):
    plan = parse(["date", "payer_account", "payee_account", "amount", "金额单位"],
                 [["2026-01-01", "SYN-A", "SYN-B", amount, unit]])
    assert plan["stats"]["accepted"] == 1
    assert plan["rows"][0]["amount"] == Decimal(expected)


@pytest.mark.parametrize("unit", ["-分", "分-", "万-元", "cen_ts"])
def test_unit_value_signs_and_internal_punctuation_cannot_create_flows(client, database, make_case, unit):
    cid = make_case("Synthetic invalid unit token")
    content = table_bytes(["date", "payer_account", "payee_account", "amount", "金额单位"],
                          [["2026-01-01", "SYN-A", "SYN-B", "123", unit]])
    view = preview(client, cid, content)
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (0, 1)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert job["result"]["ok"] == 0
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 0
    record = client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/report").json()["items"][0]
    assert_unresolved(record, "unknown_unit")
    assert record["flow_id"] is None


@pytest.mark.parametrize("header", ["amount/-分", "交易金额(万-元)", "amount(cen_ts)"])
def test_unit_annotations_preserve_invalid_punctuation_instead_of_rescaling(header):
    plan = parse(["date", "payer_account", "payee_account", header],
                 [["2026-01-01", "SYN-A", "SYN-B", "123"]])
    assert plan["stats"]["accepted"] == 0
    assert_unresolved(plan["records"][0], "unknown_unit")


@pytest.mark.parametrize("header", ["金额单位", "交易金额单位", "amount unit"])
def test_amount_unit_alias_does_not_scale_independent_balance_or_split_amounts(header):
    plan = parse(["date", "account", "counterparty account", "amount", header,
                  "income", "expense", "balance"],
                 [["2026-01-01", "SYN-A", "SYN-B", "123", "分", "1.23", "0", "9.87"]])
    assert plan["stats"]["accepted"] == 1
    row = plan["rows"][0]
    assert (row["amount"], row["balance"], row["payer_account"], row["payee_account"]) == (
        Decimal("1.23"), Decimal("9.87"), "SYN-B", "SYN-A")


def test_split_and_balance_units_have_separate_explicit_scopes():
    plan = parse(["date", "account", "counterparty account", "income", "收入金额单位",
                  "expense", "支出金额单位", "balance", "余额单位"], [
        ["2026-01-01", "SYN-A", "SYN-B", "123", "分", "0", "元", "0.000987", "万元"],
        ["2026-01-02", "SYN-A", "SYN-B", "0", "元", "12.3", "角", "987", "分"],
    ])
    assert plan["stats"]["accepted"] == 2
    assert [(row["amount"], row["balance"], row["payer_account"], row["payee_account"]) for row in plan["rows"]] == [
        (Decimal("1.23"), Decimal("9.87"), "SYN-B", "SYN-A"),
        (Decimal("1.23"), Decimal("9.87"), "SYN-A", "SYN-B"),
    ]


def test_a_unit_column_with_nothing_in_it_says_nothing():
    """A blank cell only says nothing was entered (the user, 2026-12-24): it neither scales nor holds a row."""
    plan = parse(["date", "payer_account", "payee_account", "amount", "金额单位", "amount unit"],
                 [["2026-01-01", "SYN-A", "SYN-B", "123", "", ""]])
    assert [row["amount"] for row in plan["rows"]] == [Decimal("123.00")]


@pytest.mark.parametrize("amount_header,units,issue", [
    ("amount", ["分", "cents"], None),
    ("amount/分", ["分", "cents"], None),
    ("amount/分", ["", ""], None),
    ("amount", ["厘", "厘"], "unknown_unit"),
    ("amount", ["分", "元"], "conflicting_unit"),
    ("amount/元", ["分", "分"], "conflicting_unit"),
])
def test_unit_candidates_must_agree_with_each_other_and_explicit_header(amount_header, units, issue):
    plan = parse(["date", "payer_account", "payee_account", amount_header, "金额单位", "amount unit"],
                 [["2026-01-01", "SYN-A", "SYN-B", "123", *units]])
    assert bool(plan["rows"]) is (issue is None)
    if issue is None:
        assert plan["rows"][0]["amount"] == Decimal("1.23")
    else:
        assert_unresolved(plan["records"][0], issue)


@pytest.mark.parametrize("units,amounts", [
    (("万元", "", ""), ["10000.00"]), (("", "", "分"), ["0.03"]),
    (("元", "", ""), ["1.00", "2.00", "3.00"]), (("元", "人民币元", ""), ["1.00", "2.00", "3.00"]), (("", "", ""), ["1.00", "2.00", "3.00"])])
def test_a_blank_unit_takes_none_from_the_rows_beside_it(units, amounts):
    """The user's ruling of 2026-12-24: a blank cell only says nothing was entered. Yuan where nothing else is written."""
    plan = parse(["date", "payer_account", "payee_account", "amount", "金额单位"], [
        [f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), unit] for day, unit in enumerate(units, 1)])
    assert [str(row["amount"]) for row in plan["rows"]] == amounts


@pytest.mark.parametrize("units", [("万元", "美元", ""), ("万元", "百万", ""), ("分", "美分", "")])
def test_a_blank_unit_beside_two_kinds_waits(units):
    plan = parse(["date", "payer_account", "payee_account", "amount", "金额单位"], [
        [f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), unit] for day, unit in enumerate(units, 1)])
    assert_unresolved(plan["records"][2], "unknown_unit")


@pytest.mark.parametrize("heading,held", [("金额单位(万元)", True), ("金额单位（分）", True), ("金额单位(元)", False)])
def test_a_blank_unit_column_whose_heading_names_the_unit_is_not_dropped(heading, held):
    plan = parse(["date", "payer_account", "payee_account", "amount", heading], [
        [f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), ""] for day in (1, 2)])
    assert [str(row["amount"]) for row in plan["rows"]] == ([] if held else ["1.00", "2.00"])


def test_a_unit_only_a_total_writes_is_no_unit_of_the_rows():
    plan = parse(["date", "payer_account", "payee_account", "amount(人民币)", "金额单位", "summary"], [
        ["2026-01-01", "SYN-A", "SYN-B", "1", "", ""], ["2026-01-02", "SYN-A", "SYN-B", "2", "", ""], ["合计", "", "", "3", "万元", ""]])
    assert not plan["rows"]


def test_row_units_do_not_leak_to_later_rows_and_blank_unit_is_not_inherited():
    plan = parse(["date", "payer_account", "payee_account", "amount", "金额单位"], [
        ["2026-01-01", "SYN-A", "SYN-B", "123", "分"],
        ["2026-01-02", "SYN-A", "SYN-B", "123", "元"],
        ["2026-01-03", "SYN-A", "SYN-B", "123", ""],
    ])
    assert [row["amount"] for row in plan["rows"]] == [Decimal("1.23"), Decimal("123.00")]
    assert_unresolved(plan["records"][2], "unknown_unit")


@pytest.mark.parametrize("amount_header,unit", [("amount/人民币元", ""), ("amount", "CNY")])
def test_explicit_cny_unit_cannot_override_source_usd_currency(amount_header, unit):
    plan = parse(["date", "payer_account", "payee_account", amount_header, "金额单位", "currency"],
                 [["2026-01-01", "SYN-A", "SYN-B", "1.23", unit, "USD"]])
    assert not plan["rows"]
    assert_unresolved(plan["records"][0], "currency_unit_conflict")


def test_amount_unit_without_total_amount_never_guesses_split_scope():
    plan = parse(["date", "account", "income", "expense", "金额单位"],
                 [["2026-01-01", "SYN-A", "123", "0", "分"]])
    assert not plan["rows"]
    assert_unresolved(plan["records"][0], "unknown_unit")


@pytest.mark.parametrize("clock,other,expected", [
    ("12:34", "12:34:00", dt.time(12, 34)),
    ("123456", "12:34:56", dt.time(12, 34, 56)),
    ("12:34:56.123456", "12:34:56.123456", dt.time(12, 34, 56, 123456)),
    # Excel's 12345 for 01:23:45 beside a date column (maintainer list F10).
    ("12345", "", dt.time(1, 23, 45)),
])
def test_clock_candidates_compare_parsed_values_with_date(clock, other, expected):
    plan = parse(["date", "交易时刻", "time of day", "payer_account", "payee_account", "amount"],
                 [["2026-01-01", clock, other, "SYN-A", "SYN-B", "1.23"]])
    assert plan["stats"]["accepted"] == 1
    assert plan["rows"][0]["trade_time"] == dt.datetime.combine(dt.date(2026, 1, 1), expected)


@pytest.mark.parametrize("date,clock,other", [
    ("2026-01-01", "12345", "12:34:56"),
    ("2026-01-01", "246000", ""),
    ("2026-01-01", "12:60:00", ""),
    ("2026-01-01", "12:34:56", "broken"),
    ("", "12:34:56", ""),
    ("2026-01-01 00:00:00", "12:00", ""),
])
def test_bad_clock_candidates_or_missing_date_cannot_be_ignored(date, clock, other):
    plan = parse(["date", "交易时刻", "time of day", "payer_account", "payee_account", "amount"],
                 [[date, clock, other, "SYN-A", "SYN-B", "1.23"]])
    assert not plan["rows"]
    assert_unresolved(plan["records"][0])


def test_date_only_corroboration_keeps_existing_calendar_contract():
    plan = parse(["date", "timestamp", "payer_account", "payee_account", "amount"],
                 [["2026-01-01", "2026-01-01 12:34:56.123456", "SYN-A", "SYN-B", "1.23"]])
    assert plan["rows"][0]["trade_time"] == dt.datetime(2026, 1, 1, 12, 34, 56, 123456)


@pytest.mark.parametrize("last_column,last_value,issue", [
    ("交易发生金额", "124", "conflicting_amount"),
    ("收付方向", "in", "conflicting_direction"),
    ("交易时刻", "12:34:57", "conflicting_time"),
    ("交易金额单位", "元", "conflicting_unit"),
])
def test_all_128_rows_validate_every_financial_candidate(last_column, last_value, issue):
    headers = ["date", "account", "counterparty account", "amount", "交易发生金额", "direction",
               "收付方向", "time of day", "交易时刻", "金额单位", "交易金额单位"]
    valid = ["2026-01-01", "SYN-A", "SYN-B", "123", "123", "out", "支出", "12:34:56", "123456", "分", "cents"]
    rows = [list(valid) for _ in range(128)]
    rows[-1][headers.index(last_column)] = last_value
    plan = parse(headers, rows)
    assert (plan["stats"]["accepted"], plan["stats"]["unresolved"]) == (127, 1)
    assert len(plan["records"]) == 128
    assert plan["records"][-1]["source_row"] == 129
    assert_unresolved(plan["records"][-1], issue)
    assert plan["stats"]["currency_totals"] == {"CNY": "156.21"}


@pytest.mark.parametrize("profile", ["funds-trace-table-v5", "funds-trace-table-v6"])
def test_frozen_profiles_keep_pre_v7_unit_and_clock_interpretations(profile):
    unit = parse(["date", "payer_account", "payee_account", "amount", "金额单位"],
                 [["2026-01-01", "SYN-A", "SYN-B", "123", "分"]], profile=profile)
    assert unit["profile"] == profile
    assert unit["rows"][0]["amount"] == Decimal("123.00")
    clock = parse(["date", "交易时刻", "time of day", "payer_account", "payee_account", "amount"],
                  [["2026-01-01", "12:34", "12:34:00", "SYN-A", "SYN-B", "1.23"]], profile=profile)
    assert not clock["rows"]
    assert_unresolved(clock["records"][0], "conflicting_time")


def test_csv_reordered_headers_and_xlsx_sheets_recompute_financial_scopes():
    headers = ["交易日期时间", "account", "counterparty account", "收支类型", "交易发生金额", "金额单位"]
    first = ["2026-01-01 12:34:56", "SYN-A", "SYN-B", "支出", "123", "分"]
    order = [5, 4, 2, 0, 3, 1]
    reordered = [headers[index] for index in order]
    second = ["2026-01-02 12:34:56", "SYN-C", "SYN-D", "收入", "0.000234", "万元"]
    values = [second[index] for index in order]
    csv_plan = parse(headers, [first, reordered, values])
    xlsx_plan = table_import.parse(workbook_bytes([
        ("Synthetic first", [headers, first]), ("Synthetic second", [reordered, values]),
    ]), suffix=".xlsx")
    for plan in (csv_plan, xlsx_plan):
        assert (plan["stats"]["accepted"], plan["stats"]["unresolved"]) == (2, 0)
        assert [(row["payer_account"], row["payee_account"], row["amount"]) for row in plan["rows"]] == [
            ("SYN-A", "SYN-B", Decimal("1.23")), ("SYN-D", "SYN-C", Decimal("2.34"))]
        assert plan["stats"]["currency_totals"] == {"CNY": "3.57"}


def test_xlsx_formula_in_financial_unit_column_remains_unresolved():
    content = workbook_bytes([("Synthetic units", [
        ["date", "payer_account", "payee_account", "amount", "金额单位"],
        ["2026-01-01", "SYN-A", "SYN-B", "123", '=\"分\"'],
    ])])
    plan = table_import.parse(content, suffix=".xlsx")
    assert not plan["rows"]
    assert_unresolved(plan["records"][0], "formula_value")


def test_signed_amount_keeps_its_explicit_b_mode_convention_with_units():
    plan = parse(["date", "account", "counterparty account", "signed amount/分"], [
        ["2026-01-01", "SYN-A", "SYN-B", "-123"],
        ["2026-01-02", "SYN-A", "SYN-B", "234"],
    ])
    assert [(row["payer_account"], row["payee_account"], row["amount"]) for row in plan["rows"]] == [
        ("SYN-A", "SYN-B", Decimal("1.23")), ("SYN-B", "SYN-A", Decimal("2.34"))]
    bilateral = parse(["date", "payer_account", "payee_account", "signed amount/分"],
                      [["2026-01-01", "SYN-A", "SYN-B", "-123"]])
    assert not bilateral["rows"]
    assert_unresolved(bilateral["records"][0], "negative_amount")


@pytest.mark.parametrize("format", ["csv", "xlsx"])
def test_public_automatic_financial_import_retains_gaps_reimports_and_package(client, database, make_case, format):
    cid = make_case("Synthetic v7 source contract")
    headers = ["交易日期时间", "account", "counterparty account", "收付方向", "交易发生金额",
               "金额单位", "currency", "memo"]
    rows = [
        ["2026-01-01 12:34:56.123456", "SYN-A", "SYN-B", "支出", "123", "分", "CNY", "payment"],
        ["2026-01-02 12:34:56", "SYN-A", "SYN-B", "收入", "0.000123", "万元", "USD", "退款"],
        ["2026-01-03", "SYN-A", "SYN-B", "收入", "-123", "分", "CNY", "退款"],
        ["2026-01-04", "SYN-A", "SYN-B", "支出", "", "分", "CNY", "missing amount"],
        ["", "SYN-A", "SYN-B", "支出", "123", "分", "CNY", "missing date"],
    ]
    if format == "csv":
        content = table_bytes(headers, rows)
        source_rows = [2, 3, 4, 5, 6]
    else:
        order = [5, 4, 2, 0, 3, 1, 7, 6]
        content = workbook_bytes([
            ("Synthetic valid", [headers, *rows[:2]]),
            ("Synthetic gaps", [[headers[index] for index in order],
                                *[[row[index] for index in order] for row in rows[2:]]]),
        ])
        source_rows = [2, 3, 2, 3, 4]
    view = preview(client, cid, content, f"synthetic.{format}")
    assert view["automatic"] is True
    assert view["table_summary"]["profile"] == table_import.PROFILE
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (2, 3)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert job["result"]["ok"] == 2
    expected = [
        {"payer_account": "SYN-A", "payee_account": "SYN-B", "amount": Decimal("1.23"), "currency": "CNY"},
        {"payer_account": "SYN-B", "payee_account": "SYN-A", "amount": Decimal("1.23"), "currency": "USD"},
    ]
    expected.append({"payer_account": "SYN-B", "payee_account": "SYN-A", "amount": Decimal("-1.23"), "currency": "CNY"})
    query = "select payer_account,payee_account,amount,currency from flows where case_id=? order by id"
    assert database.q_raw(query, [cid]) == expected
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [
        {"currency": "CNY", "amount": "1.23"}, {"currency": "USD", "amount": "1.23"}]
    source = view["import_id"]
    report = client.get(f"/api/v1/cases/{cid}/sources/{source}/report").json()
    assert [record["source_row"] for record in report["items"]] == source_rows
    assert [record["disposition"] for record in report["items"]] == ["imported", "imported", "unresolved", "unresolved", "unresolved"]
    for record, issue in zip(report["items"][2:], ("sign_direction_conflict", "missing_amount", "missing_time")):
        # 收入 beside a minus: the memo's 退款 no longer names the direction, so the flag and the sign disagree.
        assert_unresolved(record, issue)
        assert (record["flow_id"] is not None) == (issue == "sign_direction_conflict")
    assert client.get(f"/api/v1/cases/{cid}/sources/{source}/file").content == content
    before = client.get(f"/api/v1/cases/{cid}/stats").json()["import_coverage"]
    assert before["unresolved_records"] == 3
    assert before["financial_interpretation_complete"] is False
    repeated = complete(client, cid, preview(client, cid, content, f"renamed.{format}"))
    assert repeated["stage"] == "done"
    assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 2)
    assert database.q_raw(query, [cid]) == expected
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    assert database.q_raw(query, [restored]) == expected
    assert client.get(f"/api/v1/cases/{restored}/stats").json()["import_coverage"] == before
    restored_source = database.q_raw("""select distinct source_id from import_records
        where case_id=? and disposition='imported'""", [restored])[0]["source_id"]
    restored_response = client.get(f"/api/v1/cases/{restored}/sources/{restored_source}/report")
    assert restored_response.status_code == 200, restored_response.text
    restored_report = restored_response.json()
    assert [(item["source_row"], item["disposition"], item["reason_code"]) for item in restored_report["items"]] == [
        (item["source_row"], item["disposition"], item["reason_code"]) for item in report["items"]]
    assert restored_report["sha256"] == report["sha256"]
    assert restored_report["source_available"] is False
    assert client.get(f"/api/v1/cases/{restored}/sources/{restored_source}/file").status_code == 404


@pytest.mark.parametrize("heading", ["单位", "计量单位", "计价单位", "单 位", "单位(币)", "单位（币）", "交易单位", "记账单位", "金额计量单位"])
@pytest.mark.parametrize("cells,amounts", [
    (("万元", "万元"), ["10000.00", "20000.00"]), (("分", "元"), ["0.01", "2.00"]), (("万元", ""), ["10000.00"]), (("万元", "合成百货"), ["10000.00"]),
    (("元", "元"), ["1.00", "2.00"]), (("", ""), ["1.00", "2.00"]), (("合成百货", "合成贸易公司"), ["1.00", "2.00"]), (("个人", "元"), ["1.00", "2.00"])])
def test_a_plain_unit_heading_is_read_by_what_its_column_holds(heading, cells, amounts):
    plan = parse(["date", "payer_account", "payee_account", "amount", heading], [
        [f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), cell] for day, cell in enumerate(cells, 1)])
    assert [str(row["amount"]) for row in plan["rows"]] == amounts


@pytest.mark.parametrize("heading,cells", [
    ("工作单位", ("合成万元商行", "合成贸易公司")), ("单位地址", ("合成路1号", "合成路2号")), ("单位电话", ("13000000000", "10000")), ("反馈单位", ("合成银行", "")),
    ("主体类别", ("单位", "个人")), ("单位性质", ("企业", "个体"))])
def test_a_heading_about_an_organisation_never_scales_an_amount(heading, cells):
    plan = parse(["date", "payer_account", "payee_account", "amount", heading], [
        [f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), cell] for day, cell in enumerate(cells, 1)])
    assert [str(row["amount"]) for row in plan["rows"]] == ["1.00", "2.00"]


def test_a_plain_unit_column_covers_the_split_amounts_and_leaves_a_column_its_own_unit():
    plan = parse(["date", "account", "income", "expense", "单位"], [["2026-01-01", "SYN-A", "5", "", "万元"], ["2026-01-02", "SYN-A", "", "7", "万元"]])
    assert [str(row["amount"]) for row in plan["rows"]] == ["50000.00", "70000.00"]
    plan = parse(["date", "payer_account", "payee_account", "amount", "金额单位", "单位"], [["2026-01-01", "SYN-A", "SYN-B", "5", "元", "万元"]])
    assert [str(row["amount"]) for row in plan["rows"]] == ["5.00"]


@pytest.mark.parametrize("heading,held", [("单位(万元)", True), ("单位（元）", False)])
def test_a_plain_unit_heading_that_writes_the_unit(heading, held):
    plan = parse(["date", "payer_account", "payee_account", "amount", heading], [["2026-01-01", "SYN-A", "SYN-B", "5", ""]])
    assert [str(row["amount"]) for row in plan["rows"]] == ([] if held else ["5.00"])


@pytest.mark.parametrize("heading,cells,amounts", [
    ("金额单位：万元", ("万元", "万元"), ["10000.00", "20000.00"]), ("金额单位/万元", ("", ""), []), ("金额单位万元", ("万元", ""), ["10000.00"]),
    ("金额单位(人民币)", ("万元", "元"), ["10000.00", "2.00"]), ("金额单位(人民币)", ("", ""), ["1.00", "2.00"]),
    ("金额单位(百万元)", ("万元", ""), []), ("金额单位(千)", ("", ""), []), ("金额单位(美元)", ("万元", "元"), []),
    ("单位(收款)", ("合成百货", "合成贸易"), ["1.00", "2.00"]), ("付款单位", ("合成百货", "合成贸易"), ["1.00", "2.00"]), ("单位名称", ("合成", "个人"), ["1.00", "2.00"])])
def test_a_unit_heading_with_the_unit_or_currency_written_after_it(heading, cells, amounts):
    plan = parse(["date", "payer_account", "payee_account", "amount", heading], [
        [f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), cell] for day, cell in enumerate(cells, 1)])
    assert [str(row["amount"]) for row in plan["rows"]] == amounts


def merged_unit_book(cells, merge=None):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["date", "payer_account", "payee_account", "amount", "金额单位"])
    for day, cell in enumerate(cells, 1):
        sheet.append([f"2026-01-0{day}", "SYN-A", "SYN-B", str(day), cell])
    if merge:
        sheet.merge_cells(merge)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("merge,amounts", [
    ("E2:E4", ["10000.00", "20000.00", "30000.00"]), ("E2:E3", ["10000.00", "20000.00"]), (None, ["10000.00"]), ("D6:E7", ["10000.00"])])
def test_a_merged_unit_cell_is_written_for_every_row_it_covers(merge, amounts):
    plan = table_import.parse(merged_unit_book(["万元", None, None, None], merge), suffix=".xlsx")
    assert [str(row["amount"]) for row in plan["rows"]] == amounts
    told = [record["details"].get("reason") for record in plan["records"] if record["disposition"] == "accepted"]
    assert ["合并单元格写「万元」" in (text or "") for text in told] == [False, *[True] * (len(amounts) - 1)]


def unit_book(rows, headers=("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "金额单位", "账户余额")):
    return parse(list(headers), [[f"2026-01-01 10:00:0{n}", "SYN-BOOK", f"SYN-P{n}", *row] for n, row in enumerate(rows, 1)])


def booked(plan):
    return [str(row["amount"]) for row in plan["rows"]]


@pytest.mark.parametrize("rows,amounts", [
    # The written row closes, so the balances are yuan: each blank row takes the one reading that closes.
    ([("支", "3", "万元", "970000"), ("支", "120", "", "969880"), ("支", "2", "万元", "949880"), ("收", "1", "", "959880")], ["30000.00", "120.00", "20000.00", "10000.00"]),
    # A first row nothing stands before, and a row whose balance closes under no unit, wait.
    ([("支", "7", "", "1000000"), ("支", "3", "万元", "970000"), ("支", "5", "", "969000")], ["30000.00"]),
    # Balances in 万元 as well: the written rows do not close, and 2 against 2 proves no yuan.
    ([("支", "3", "万元", "97"), ("支", "2", "", "95"), ("支", "1", "万元", "94"), ("支", "4", "", "90")], ["30000.00", "10000.00"]),
    # No written row closes.
    ([("支", "3", "万元", "970000"), ("支", "120", "", "969880")], ["30000.00"]),
])
def test_a_blank_unit_is_the_one_its_balances_prove(rows, amounts):
    plan = unit_book(rows)
    assert booked(plan) == amounts
    for record in plan["records"]:
        if "单位格空白" in record["details"].get("balance_chain_basis", ""):
            assert record["disposition"] == "accepted" and "balance_chain_original" not in record["details"]


def test_a_balance_heading_that_writes_yuan_anchors_the_chain():
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "金额单位", "账户余额(元)")
    assert booked(unit_book([("支", "3", "万元", "970000"), ("支", "120", "", "969880")], headers)) == ["30000.00", "120.00"]


def test_one_unit_column_for_amount_and_balance_proves_nothing():
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位", "账户余额")
    assert booked(unit_book([("支", "3", "万元", "97"), ("支", "2", "", "95"), ("支", "1", "万元", "94")], headers)) == ["30000.00", "10000.00"]


@pytest.mark.parametrize("heading", ["单位", "计量单位", "金额单位"])
@pytest.mark.parametrize("cell,amount", [
    ("萬元", "10000.00"), ("万", "10000.00"), ("万圆", "10000.00"), ("人民币万元", "10000.00"), ("人民币(万元)", "10000.00"), ("万元人民币", "10000.00"),
    ("（万元）", "10000.00"), ("千", "1000.00"), ("仟元", "1000.00"), ("圆", "1.00"),
    # No factor of the reader's, a currency, or a shorthand: never yuan.
    *[(word, None) for word in ("百元", "十万元", "百万元", "亿元", "亿", "w", "W", "美元", "USD", "万美元", "韩元", "日圆", "港幣", "英镑")]])
def test_a_written_unit_is_converted_or_waits_and_is_never_yuan(heading, cell, amount):
    plan = parse(["date", "payer_account", "payee_account", "amount", heading], [
        ["2026-01-01", "SYN-A", "SYN-B", "1", cell], ["2026-01-02", "SYN-A", "SYN-B", "2", "元"]])
    assert [str(row["amount"]) for row in plan["rows"]] == [*([amount] if amount else []), "2.00"]
    assert [record["reason_code"] for record in plan["records"] if record["disposition"] == "unresolved"] == ([] if amount else ["unknown_unit"])


@pytest.mark.parametrize("cell", ["合成百货", "万达合成", "百度合成", "个人", "件", "分公司", "-"])
def test_a_name_under_a_plain_unit_heading_is_no_unit(cell):
    plan = parse(["date", "payer_account", "payee_account", "amount", "单位"], [
        ["2026-01-01", "SYN-A", "SYN-B", "1", cell], ["2026-01-02", "SYN-A", "SYN-B", "2", cell]])
    assert booked(plan) == ["1.00", "2.00"]


@pytest.mark.parametrize("rows,amounts", [
    ([("支", "3", "w", "970000"), ("支", "120", "元", "969880"), ("支", "2", "w", "949880")], ["120.00", "20000.00"]),
    ([("支", "3", "w", "97"), ("支", "2", "w", "95")], []),
    # What names a currency is no unit of yuan, though the figures close as one.
    ([("支", "3", "美元", "970000"), ("支", "120", "元", "969880"), ("支", "2", "美元", "969878")], ["120.00"])])
def test_an_unread_unit_is_the_one_its_balances_prove_or_waits(rows, amounts):
    plan = unit_book(rows)
    assert booked(plan) == amounts
    assert all(record["reason_code"] == "unknown_unit" for record in plan["records"] if record["disposition"] == "unresolved")


def test_a_plain_unit_column_leaves_a_balance_that_runs_in_yuan():
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位", "账户余额")
    plan = unit_book([("支", "3", "万元", "970000"), ("支", "120", "元", "969880"), ("支", "2", "万元", "949880")], headers)
    assert booked(plan) == ["30000.00", "120.00", "20000.00"]
    assert [str(row["balance"]) for row in plan["rows"]] == ["970000.00", "969880.00", "949880.00"]
    plan = unit_book([("支", "3", "万元", "97"), ("支", "2", "万元", "95")], headers)
    assert [str(row["balance"]) for row in plan["rows"]] == ["970000.00", "950000.00"]


PLAIN = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位", "账户余额")


def balances(plan):
    return [None if row["balance"] is None else str(row["balance"]) for row in plan["rows"]]


@pytest.mark.parametrize("rows,amounts", [
    # 元 rows keep their balance in yuan, 万元 rows theirs in 万元: past the break nothing says yuan.
    ([("支", "5", "元", "1000095"), ("支", "7", "元", "1000088"), ("支", "3", "万元", "97"), ("支", "2", "", "95"), ("支", "1", "万元", "94")],
     ["5.00", "7.00", "30000.00", "10000.00"]),
    ([("支", "1", "万元", "94"), ("支", "2", "", "95"), ("支", "3", "万元", "97"), ("支", "7", "元", "1000088"), ("支", "5", "元", "1000095")],
     ["10000.00", "30000.00", "7.00", "5.00"]),
    ([("支", "5", "元", "1000095"), ("支", "7", "元", "1000088"), ("支", "3", "w", "97"), ("支", "2", "w", "95"), ("支", "1", "w", "94")],
     ["5.00", "7.00"])])
def test_a_unit_is_proved_only_beside_a_row_of_its_own_closed_segment(rows, amounts):
    assert booked(unit_book(rows)) == amounts


@pytest.mark.parametrize("word", ["百万元", "亿元", "十万元"])
def test_a_unit_that_says_its_scale_is_never_proved_to_be_another(word):
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "金额单位", "账户余额(元)")
    assert booked(unit_book([("支", "3", word, "97"), ("支", "2", word, "95"), ("支", "1", "", "94")], headers)) == []


@pytest.mark.parametrize("rows,expected", [
    ([("支", "3", "万元", "970000")], [None]),
    ([("支", "3", "万元", "970000"), ("支", "2", "w", "950000"), ("支", "1", "万元", "940000"), ("支", "4", "w", "900000")],
     ["970000.00", "950000.00", "940000.00", "900000.00"]),
    ([("支", "3", "万元", "970000"), ("支", "2", "万元", "123456"), ("支", "1", "万元", "777")], [None] * 3),
    # A row in yuan and a blank one beside it say nothing of the row in 万元.
    ([("支", "3", "元", "970000"), ("支", "2", "", "969998"), ("支", "1", "万元", "95")], ["970000.00", None]),
    # A step in yuan and a step in the unit: neither.
    ([("支", "3", "万元", "970000"), ("支", "2", "万元", "950000"), ("支", "1", "万元", "10"), ("支", "4", "万元", "6")], [None] * 4)])
def test_a_balance_beside_a_plain_unit_column_is_multiplied_only_where_its_steps_say_so(rows, expected):
    assert balances(unit_book(rows, PLAIN)) == expected


def test_the_steps_of_a_balance_are_those_of_one_account():
    rows = [("SYN-A", "3", "970000"), ("SYN-B", "1", "490000"), ("SYN-A", "2", "950000"), ("SYN-B", "4", "450000"), ("SYN-A", "5", "900000")]
    plan = parse(PLAIN, [[f"2026-01-01 10:00:0{n}", own, "SYN-C", "支", amount, "万元", balance] for n, (own, amount, balance) in enumerate(rows)])
    assert balances(plan) == [f"{balance}.00" for *_rest, balance in rows]


def test_a_balance_heading_that_writes_its_unit_is_left_to_it():
    plan = unit_book([("支", "3", "万元", "970000")], (*PLAIN[:-1], "账户余额(元)"))
    assert (booked(plan), balances(plan)) == (["30000.00"], ["970000.00"])


@pytest.mark.parametrize("extra,words", [
    ("数量", ("千", "千", "千")), ("数量", ("万", "万", "万")), ("采购数量", ("块", "块", "块")), ("单价", ("角", "角", "角")), ("数量", ("分", "分", "分")),
    ("数量", ("块", "件", "个")), ("编号", ("块", "件", "个")), ("编号", ("万", "件", "台"))])
@pytest.mark.parametrize("money", ["交易金额", "交易金额(元)"])
@pytest.mark.parametrize("unit", ["单位", "计量单位"])
def test_the_unit_of_goods_is_no_unit_of_money(extra, words, money, unit):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", money, extra, unit), [
        [f"2026-01-0{n}", "SYN-A", "SYN-B", "支", amount, str(n), word] for n, (amount, word) in enumerate(zip(("120", "60", "30"), words), 1)])
    assert booked(plan) == ["120.00", "60.00", "30.00"]


@pytest.mark.parametrize("word,amount", [("万元", "1200000.00"), ("美元", None), ("百万元", None)])
def test_a_unit_that_names_money_counts_beside_goods_too(word, amount):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "数量", "单位"), [
        ["2026-01-01", "SYN-A", "SYN-B", "支", "120", "2", word]])
    assert booked(plan) == ([amount] if amount else [])


@pytest.mark.parametrize("heading,cell,amounts", [
    # 金额单位 does not say which of the two it measures, whichever way it is written.
    ("金额单位：万元", "万元", []), ("金额单位：万元", "", []), ("金额单位(人民币)", "万元", []), ("金额单位", "万元", []),
    ("单位", "万元", ["30000.00", "20000.00"]), ("单位：万元", "万元", ["30000.00", "20000.00"]), ("单位：万元", "", [])])
def test_a_unit_beside_income_and_expense_is_never_left_out(heading, cell, amounts):
    plan = parse(("交易时间", "本方账号", "对方账号", "收入", "支出", heading), [
        ["2026-01-01", "SYN-A", "SYN-B", "3", "", cell], ["2026-01-02", "SYN-A", "SYN-B", "", "2", cell]])
    assert booked(plan) == amounts


@pytest.mark.parametrize("heading", ["单位", "金额单位"])
@pytest.mark.parametrize("amount,cell,expected", [("30000元", "万元", None), ("30000元", "元", "30000.00"), ("3", "万元", "30000.00")])
def test_an_amount_that_writes_yuan_is_not_multiplied(heading, amount, cell, expected):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", heading), [
        ["2026-01-01", "SYN-A", "SYN-B", "支", amount, cell], ["2026-01-02", "SYN-A", "SYN-B", "支", "1", "万元"]])
    assert booked(plan) == [*([expected] if expected else []), "10000.00"]


@pytest.mark.parametrize("cell", ["$", "US$", "HK$", "€", "£", "円", "港纸", "新台币", "澳门元", "澳门币", "印尼盾", "卢比", "林吉特", "外币", "原币", "dollar",
                                  "美元(万)", "万元(美元)", "USD万", "人民币/万元", "万元整", "万元。", "1万元", "10000元", "10K", "W元"])
def test_no_spelling_of_another_unit_is_read_as_yuan(cell):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位"), [["2026-01-01", "SYN-A", "SYN-B", "支", "3", cell]])
    assert booked(plan) in ([], ["30000.00"]) and (not booked(plan) or "万" in cell)


@pytest.mark.parametrize("name", ["合成贸易公司", "3号合成店", "个人", "-", "12"])
def test_a_total_line_does_not_make_a_column_of_names_a_unit(name):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位"), [
        ["2026-01-01", "SYN-A", "SYN-B", "支", "3", name], ["合计", "", "", "", "3", "万元"]])
    assert booked(plan) == ["3.00"]


@pytest.mark.parametrize("heading", ["金额单位(人民币万元)", "单位：人民币万元", "金额单位：萬元"])
def test_a_heading_writes_its_unit_as_a_cell_does(heading):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", heading), [
        ["2026-01-01", "SYN-A", "SYN-B", "支", "3", "万元"], ["2026-01-02", "SYN-A", "SYN-B", "支", "3", "元"], ["2026-01-03", "SYN-A", "SYN-B", "支", "3", ""]])
    assert booked(plan) == ["30000.00", "3.00"]


@pytest.mark.parametrize("form", ["csv", "zip", "xlsx"])
def test_a_page_with_one_row_reads_its_balance_as_the_pages_before_it(client, make_case, form):
    import zipfile

    rows = [[f"2026-01-01 10:00:0{n}", "SYN-A", "SYN-B", "支", amount, "万元", balance]
            for n, (amount, balance) in enumerate([("3", "970000"), ("2", "950000"), ("1", "940000"), ("4", "900000")])]
    lines = [list(PLAIN), *rows[:3], list(PLAIN), rows[3]]
    content = workbook_bytes([("合成", lines)]) if form == "xlsx" else table_bytes(lines[0], lines[1:])
    if form == "zip":
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("合成.csv", content)
        content = packed.getvalue()
    case = make_case()
    view = preview(client, case, content, filename=f"合成.{form}")
    assert complete(client, case, view)["result"]["ok"] == 4
    booked_rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted((row["amount"], row["balance"]) for row in booked_rows) == [
        ("10000.00", "940000.00"), ("20000.00", "950000.00"), ("30000.00", "970000.00"), ("40000.00", "900000.00")]


@pytest.mark.parametrize("last", [("支", "1", "万元", "700000"), ("支", "1", "万元", "95.9994")])
@pytest.mark.parametrize("third,amount", [(("", "2"), "2.00"), (("支", "2.004"), "2.00")])
def test_a_row_in_yuan_keeps_its_balance_and_its_proof_beside_an_open_scale(last, third, amount):
    direction, written = third
    plan = unit_book([("支", "3", "元", "970000"), (direction, written, "元", "969998"), ("支", "4", "元", "969994"), last, ("支", "5", "元", "600000")], PLAIN)
    assert booked(plan) == ["3.00", amount, "4.00", "10000.00", "5.00"]
    assert balances(plan)[:3] == ["970000.00", "969998.00", "969994.00"] and balances(plan)[3] in (None, "959994.00")


def test_a_balance_in_the_unit_with_four_decimals_is_read():
    plan = unit_book([("支", "3.1234", "万元", "97.0000"), ("支", "2.5678", "万元", "94.4322"), ("支", "1.0001", "万元", "93.4321")], PLAIN)
    assert balances(plan) == ["970000.00", "944322.00", "934321.00"]


@pytest.mark.parametrize("word", ["无", "NULL", "N/A", "nan", "None", "未知", "不详", "其他", "空", "合成"])
def test_a_word_that_is_no_unit_does_not_make_the_others_yuan(word):
    plan = unit_book([("支", "3", "万", ""), ("支", "2", "万", ""), ("支", "1", word, "")], PLAIN)
    assert booked(plan) == ["30000.00", "20000.00"]


@pytest.mark.parametrize("extra", ["数量", "单价", "商品名称"])
@pytest.mark.parametrize("word", ["w", "k", "10K"])
def test_a_short_scale_is_no_measure_of_goods(extra, word):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", extra, "单位"), [["2026-01-01", "SYN-A", "SYN-B", "支", "3", "2", word]])
    assert booked(plan) == []


@pytest.mark.parametrize("extra", ["件数", "个数", "销量", "重量", "商品名称", "品名", "货物名称", "规格", "价格"])
def test_pieces_of_goods_are_no_yuan(extra):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", extra, "单位"), [["2026-01-01", "SYN-A", "SYN-B", "支", "3", "2", "块"]])
    assert booked(plan) == ["3.00"]


@pytest.mark.parametrize("cell", ["一万元", "壹万元", "万元（含税）", "不含税万元", "万元/笔", "USDT", "泰达币", "比特币", "₫", "MOP$", "RM", "离岸人民币"])
def test_a_unit_written_with_other_words_waits(cell):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位"), [["2026-01-01", "SYN-A", "SYN-B", "支", "3", cell]])
    assert booked(plan) in ([], ["30000.00"])


@pytest.mark.parametrize("coin", ["USDT", "BTC", "泰达币"])
@pytest.mark.parametrize("money,extra,expected", [
    ("交易金额(元)", ("数量", "单价"), ["720.00"]), ("交易金额", ("数量", "单价"), ["720.00"]), ("交易金额(元)", ("编号", "网点"), ["720.00"]),
    ("交易金额", ("编号", "网点"), [])])
def test_a_coin_counts_what_was_bought_beside_its_quantity(coin, money, extra, expected):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", money, *extra, "单位"), [
        ["2026-01-01", "SYN-A", "SYN-B", "支", "720", "100", "7.2", coin]])
    assert booked(plan) == expected


@pytest.mark.parametrize("cell", ["元整", "1元", "一元", "元（含税）", "元/笔", "人民币元整"])
def test_yuan_written_with_other_words_is_yuan(cell):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "单位"), [["2026-01-01", "SYN-A", "SYN-B", "支", "3", cell]])
    assert booked(plan) == ["3.00"]


@pytest.mark.parametrize("word", ["万块", "千块"])
def test_a_scale_of_pieces_is_not_yuan_beside_goods(word):
    plan = parse(("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "商品名称", "单位"), [["2026-01-01", "SYN-A", "SYN-B", "支", "3", "合成", word]])
    assert booked(plan) == []


@pytest.mark.parametrize("other", ["项", "股", "枚", "小时", "公里", "人"])
@pytest.mark.parametrize("word", ["块", "万"])
def test_a_measure_in_the_column_says_it_counts_goods(word, other):
    assert booked(unit_book([("支", "3", word, ""), ("支", "2", other, "")], PLAIN)) == ["3.00", "2.00"]


HEADED = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额(万元)", "编号", "账户余额")


@pytest.mark.parametrize("headers,word", [(None, "万元"), (HEADED, "")])
@pytest.mark.parametrize("figures,expected", [
    (("97", "95", "99"), ["970000.00", "950000.00", "990000.00"]),
    (("970000", "950000", "990000"), ["970000.00", "950000.00", "990000.00"]),
    # Nothing closes, or there is one row: the cell stays in the source, no balance is made of it.
    (("97", "80", "20"), [None] * 3), (("97",), [None])])
def test_a_balance_beside_amounts_in_another_unit_is_what_its_steps_prove(headers, word, figures, expected):
    rows = [(*row, word, figure) for row, figure in zip([("支", "3"), ("支", "2"), ("收", "4")], figures)]
    plan = unit_book(rows, headers) if headers else unit_book(rows)
    assert booked(plan) == ["30000.00", "20000.00", "40000.00"][:len(rows)] and balances(plan) == expected


@pytest.mark.parametrize("heading,cell", [("账户余额(元)", "970000"), ("账户余额(万元)", "97")])
def test_a_balance_that_names_its_unit_needs_no_proof(heading, cell):
    for headers, word in (((*HEADED[:4], "交易金额", "金额单位", heading), "万元"), ((*HEADED[:6], heading), "")):
        assert balances(unit_book([("支", "3", word, cell)], headers)) == ["970000.00"]


def test_rows_in_yuan_keep_their_balance_beside_an_open_one():
    plan = unit_book([("支", "3", "元", "97"), ("支", "2", "万元", "80"), ("支", "4", "元", "50")])
    assert booked(plan) == ["3.00", "20000.00", "4.00"] and balances(plan) == ["97.00", None, "50.00"]


@pytest.mark.parametrize("mark", ["¥{}", "￥{}", "CNY{}", "CNY {}", "{}RMB"])
def test_a_balance_in_yuan_says_what_a_marked_amount_beside_another_unit_is(mark):
    headers = (*HEADED[:4], "交易金额", "金额单位", "账户余额(元)")
    rows = [("支", mark.format(30000), "万元", "970000"), ("支", mark.format(20000), "万元", "950000"), ("支", "3", "万元", "920000")]
    plan = unit_book(rows, headers)
    assert booked(plan) == ["30000.00", "20000.00", "30000.00"]
    assert balances(plan) == ["970000.00", "950000.00", "920000.00"]
    assert ["balance_chain_basis" in record["details"] for record in plan["records"] if record["disposition"] == "accepted"] == [True, True, False]


@pytest.mark.parametrize("heading,figures", [
    # The unit cell stands: the balances move by 万元, tell nothing, or do not say what they are in themselves.
    ("账户余额(元)", ("970000", "950000")), ("账户余额(元)", ("970000", "1")), ("账户余额", ("97", "95")), ("账户余额(元)", ("", ""))])
def test_a_marked_amount_keeps_the_unit_written_beside_it(heading, figures):
    headers = (*HEADED[:4], "交易金额", "金额单位", heading)
    plan = unit_book([("支", mark, "万元", figure) for mark, figure in zip(("¥3", "¥2"), figures)], headers)
    assert booked(plan) == ["30000.00", "20000.00"]


MARKS = (*HEADED[:4], "交易金额", "金额单位", "账户余额(元)")


@pytest.mark.parametrize("rows,amounts", [
    # The step of 5 is the 5 元 beside it, and four decimals of 万元 weigh against yuan as well.
    ([("支", "¥3.1234", "万元", "968766"), ("支", "¥2.5678", "万元", "943088"), ("支", "¥5", "万元", "893088"), ("支", "5", "元", "893083")],
     ["31234.00", "25678.00", "50000.00", "5.00"]),
    ([("支", "¥5", "万元", "950000"), ("支", "5", "元", "949995"), ("支", "20", "元", "949975"), ("支", "300", "元", "949675")],
     ["50000.00", "5.00", "20.00", "300.00"]),
    ([("支", "¥1", "万元", "990000"), ("支", "¥1", "万元", "979999"), ("支", "1", "元", "979998")], ["10000.00", "10000.00", "1.00"])])
@pytest.mark.parametrize("turned", [False, True])
def test_a_step_the_next_row_accounts_for_proves_no_mark(rows, amounts, turned):
    assert booked(unit_book(rows[::-1] if turned else rows, MARKS)) == (amounts[::-1] if turned else amounts)


@pytest.mark.parametrize("scale,figures", [("(分)", ("123.00", "23.00")), ("(万元)", ("1230000.00", "230000.00"))])
def test_a_second_amount_in_yuan_says_what_the_balance_is_in(scale, figures):
    written = ("12300", "2300") if scale == "(分)" else ("123", "23")
    closing = ("9001123.00", "9001100.00") if scale == "(分)" else ("91230000.00", "91000000.00")
    plan = unit_book([(written[0], figures[0], "", closing[0]), (written[1], "", figures[1], closing[1])],
                     (*HEADED[:3], "交易金额" + scale, "收入", "支出", "账户余额"))
    assert booked(plan) == list(figures) and balances(plan) == list(closing)


def test_one_movement_written_in_two_columns_is_one_step():
    plan = unit_book([("3", "3", "", "1030000"), ("2", "", "2", "1010000"), ("1", "", "1", "1000000")],
                     (*HEADED[:3], "交易金额(万元)", "收入(万元)", "支出(万元)", "账户余额"))
    assert booked(plan) == ["30000.00", "20000.00", "10000.00"] and balances(plan) == ["1030000.00", "1010000.00", "1000000.00"]


@pytest.mark.parametrize("headers,word", [((*HEADED[:5], "编号", "交易前余额(元)", "账户余额"), ""),
                                          ((*HEADED[:4], "交易金额", "金额单位", "交易前余额(元)", "账户余额"), "万元")])
def test_a_balance_that_names_yuan_stays_when_the_other_runs_in_the_unit(headers, word):
    plan = unit_book([("支", "3", word, "1000000", "97"), ("支", "2", word, "970000", "95")], headers)
    assert booked(plan) == ["30000.00", "20000.00"] and balances(plan) == ["970000.00", "950000.00"]


@pytest.mark.parametrize("headers,word", [(None, "万元"), (HEADED, ""), (PLAIN, "万元")])
def test_a_row_whose_balance_is_left_empty_counts_as_before(headers, word):
    rows = [("支", "3", word, "97"), ("收", "2", word, "80"), ("支", "0", word, "80"), ("支", "4", word, "20")]
    plan = unit_book(rows, headers) if headers else unit_book(rows)
    assert booked(plan) == ["30000.00", "20000.00", "40000.00"] and balances(plan) == [None] * 3
    assert [row["payer_account"] == "SYN-BOOK" for row in plan["rows"]] == [True, False, True]
    assert [record["disposition"] for record in plan["records"]] == ["accepted", "accepted", "non_monetary", "accepted"]


def test_a_chance_step_beside_missing_rows_does_not_empty_the_balances():
    rows, balance = [], 900000
    for n in range(12):
        balance -= 100 * (n + 1)
        rows.append(("" if n == 5 else "支", str(10000 * (n + 1)), "", str(balance)))
    # A row is missing, and the difference is the figure of the next one.
    rows.append(("支", "10000", "", str(balance - 10000)))
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额(分)", "编号", "账户余额")
    plan = parse(headers, [[f"2026-01-01 10:00:{n:02d}", "SYN-BOOK", f"SYN-P{n}", *row] for n, row in enumerate(rows)])
    assert len(booked(plan)) == 13 and None not in balances(plan)


def test_the_steps_of_two_currencies_are_told_apart():
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额(分)", "币种", "账户余额")
    plan = unit_book([("支", "300", "CNY", "97"), ("支", "200", "USD", "50"), ("", "100", "CNY", "96"), ("支", "100", "USD", "49"),
                      ("支", "500", "CNY", "91")], headers)
    assert booked(plan) == ["3.00", "2.00", "1.00", "1.00", "5.00"] and None not in balances(plan)


@pytest.mark.parametrize("income,expense,expected", [("收入(元)", "支出(元)", None), ("收入", "支出", "97.00")])
def test_an_amount_that_names_yuan_says_nothing_of_the_balance(income, expense, expected):
    headers = (*HEADED[:3], "交易金额(万元)", income, expense, "账户余额")
    assert balances(unit_book([("3", "", "30000", "97")], headers)) == [expected]


@pytest.mark.parametrize("many,few", [("unit", "yuan"), ("yuan", "unit")])
def test_accounts_that_run_in_different_units_leave_the_balances_empty(many, few):
    headers = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额(万元)", "编号", "账户余额")
    scale = {"unit": 1, "yuan": 10000}
    rows = [["SYN-A", "2", str((100 - 2 * n) * scale[many])] for n in range(12)] + [["SYN-B", "2", str((97 - 2 * n) * scale[few])] for n in range(2)]
    plan = parse(headers, [[f"2026-01-01 10:00:{n:02d}", own, f"SYN-P{n}", "支", amount, "", balance] for n, (own, amount, balance) in enumerate(rows)])
    assert len(booked(plan)) == 14 and set(balances(plan)) == {None}


def test_a_marked_amount_is_proved_beside_a_row_without_a_unit():
    plan = unit_book([("支", "¥30000", "万元", "970000"), ("支", "20000", "", "950000"), ("支", "¥100", "万元", "949900")], MARKS)
    assert booked(plan)[0] == "30000.00" and booked(plan)[-1] == "100.00"
    # 20000 may be what the step is, whatever its unit: the marked figure proves nothing beside it.
    plan = unit_book([("支", "¥5", "万元", "950000"), ("支", "5", "", "949995")], MARKS)
    assert booked(plan)[0] == "50000.00"
