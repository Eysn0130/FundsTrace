"""Ordinary statement layouts that state their meaning are read by rule.

F2: a trailing blank cell beyond the header, or a closing note line, does not
turn a whole CSV into a source-only file. F3: one own account written above
the header is every row's own account. F5: split income/expense headings,
including a two-row header. F19: footer lines are notes, not pending rows.
All data is synthetic; expected values are computed by hand from the rows.
"""
from app.case_packages import LATEST_FORMAT
import csv
import io
from pathlib import Path
import json

from openpyxl import Workbook
import pytest

from app import case_packages, identity_complement, table_import, table_structure_reading
from package_formats import uncelled, without_cells
from test_automatic_table_import import preview
from test_feedback_import_api import complete


HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额", "摘要"]
ROWS = [["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "收", "100.00", "CNY", "1100.00", "转账"],
        ["2024-01-06 09:00:00", "SYN-0001", "张三", "SYN-0003", "王五", "付", "20.00", "CNY", "1080.00", "转账"]]


def lines(*rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode()


def committed(client, case, view):
    job = complete(client, case, view)
    assert job["stage"] == "done", job
    base = f"/api/v1/cases/{case}"
    flows = client.get(base + "/flows?granularity=observations").json()["items"]
    stats = client.get(base + "/stats").json()
    return job, flows, stats


def records(client, case, view):
    """The committed import journal, in source order."""
    response = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records")
    assert response.status_code == 200, response.text
    return sorted(response.json()["items"], key=lambda record: record["source_row"])


def basis(record):
    return json.loads(record["details"][table_structure_reading.DETAIL_FIELD])


def assert_two_flows(flows, stats, own="SYN-0001"):
    by_amount = {row["amount"]: row for row in flows}
    assert set(by_amount) == {"100.00", "20.00"}
    assert by_amount["100.00"]["payee_account"] == own and by_amount["20.00"]["payer_account"] == own
    assert stats["flows"] == 2
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "120.00"}]
    assert stats["import_coverage"]["unresolved_records"] == 0


# F2 ---------------------------------------------------------------------

def test_trailing_blank_cell_beyond_the_header_is_ignored(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *(row + [""] for row in ROWS)))
    summary = view["table_summary"]
    assert summary["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"transaction_valid": 2}
    assert summary["currency_totals"] == {"CNY": "120.00"}
    assert view["mapping"]["amount"] == "交易金额"
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats)
    assert [basis(record)["trailing_blank_cells"] for record in records(client, case, view)] == [1, 1]


def test_a_closing_print_time_line_is_a_footer_note(client, make_case):
    for width in (1, 10):
        case = make_case(f"closing line of {width} cells")
        closing = ["打印时间：2024-02-01 10:00:00"] + [""] * (width - 1)
        view = preview(client, case, lines(HEAD, *ROWS, closing))
        summary = view["table_summary"]
        assert summary["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
        assert (summary["accepted"], summary["unresolved"], summary["non_transaction"]) == (2, 0, 1)
        assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.FOOTER_REASON: 1}
        assert summary["currency_totals"] == {"CNY": "120.00"}
        _job, flows, stats = committed(client, case, view)
        assert_two_flows(flows, stats)
        footer = records(client, case, view)[-1]
        assert (footer["source_row"], footer["disposition"], footer["reason_code"]) == (
            4, "non_transaction", table_structure_reading.FOOTER_REASON)
        assert basis(footer)["footer"] == "note"


def test_a_nonblank_extra_cell_is_never_dropped(client, make_case):
    # In a middle row only that row is undecided (F23); on the last row the
    # whole file keeps the existing width rule.
    case = make_case()
    summary = preview(client, case, lines(HEAD, ROWS[0] + ["SYN-extra"], ROWS[1]))["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (1, 1)
    assert summary["reason_counts"] == {"transaction_valid": 1, "row_width": 1}
    summary = preview(client, make_case("last row"), lines(HEAD, ROWS[0], ROWS[1] + ["SYN-extra"]))["table_summary"]
    assert summary["accepted"] == 0 and summary["reason_counts"] == {table_import.CSV_PHYSICAL_SOURCE_REASON: 2}


def test_a_blank_below_line_between_transactions_is_a_note(client, make_case):
    case = make_case()
    summary = preview(client, case, lines(HEAD, ROWS[0], ["以下空白"], ROWS[1]))["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.FOOTER_REASON: 1}


def test_a_ready_session_from_before_the_structure_reading_needs_a_new_preview(client, database, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *ROWS, ["打印时间：2024-02-01 10:00:00"] + [""] * 9))
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    assert stored["_readings"].pop(table_structure_reading.RECEIPT_KEY) == table_structure_reading.VERSION
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", table_structure_reading.REPREVIEW, True), job
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


# F3 ---------------------------------------------------------------------

OWN_HEAD = ["交易时间", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额", "摘要"]
OWN_ROWS = [["2024-01-05 09:00:00", "SYN-0002", "李四", "收", "100.00", "CNY", "1100.00", "转账"],
            ["2024-01-06 09:00:00", "SYN-0003", "王五", "付", "20.00", "CNY", "1080.00", "转账"]]


def test_one_own_account_above_the_header_is_every_rows_own_account(client, make_case):
    case = make_case()
    view = preview(client, case, lines(["户名：张三", "账号：0000222233334444"], OWN_HEAD, *OWN_ROWS))
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"preamble": 1, "transaction_valid": 2}
    assert summary["currency_totals"] == {"CNY": "120.00"}
    assert "self_account" not in view["mapping"]
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats, own="0000222233334444")
    found = records(client, case, view)
    assert [record["source_row"] for record in found] == [1, 3, 4]
    for record in found[1:]:
        assert basis(record)["own_account"] == {"row": 1, "column": 2, "value": "0000222233334444"}
        assert record["details"]["source_account_column"] == "表头上方第1行第2列"
    by_amount = {row["amount"]: row for row in flows}
    assert by_amount["100.00"]["payee_name"] == "张三" and by_amount["20.00"]["payer_name"] == "张三"
    assert {row["payer_account"] for row in flows} == {"SYN-0002", "0000222233334444"}
    response = client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in flows]})
    assert response.status_code == 200, response.text
    graph = client.get("/api/graph", params={"case_id": case}).json()
    assert "0000222233334444" in json.dumps(graph, ensure_ascii=False)


def test_two_different_accounts_above_the_header_leave_the_own_account_for_selection(client, make_case):
    case = make_case()
    view = preview(client, case, lines(["户名：张三", "账号：0000222233334444"], ["账号：0000555566667777"],
                                       OWN_HEAD, *OWN_ROWS))
    summary = view["table_summary"]
    assert summary["accepted"] == 0 and summary["reason_counts"] == {"preamble": 2, "unknown_table": 2}
    assert "self_account" not in view["mapping"]
    [document] = summary["documents"]
    [pending] = document[table_structure_reading.PENDING_FIELD]
    assert pending["field"] == "self_account"
    assert [(cell["row"], cell["column"], cell["value"]) for cell in pending["cells"]] == [
        (1, 2, "0000222233334444"), (2, 1, "0000555566667777")]


def test_a_counterparty_account_above_the_header_is_not_the_own_account(client, make_case):
    case = make_case()
    summary = preview(client, case, lines(["对方账号：0000222233334444"], OWN_HEAD, *OWN_ROWS))["table_summary"]
    assert summary["accepted"] == 0 and summary["reason_counts"] == {"preamble": 1, "unknown_table": 2}
    assert table_structure_reading.PENDING_FIELD not in summary["documents"][0]


def test_one_query_condition_above_the_header_is_the_own_account_only_outside_a_payment_layout(client, make_case):
    # F48: a query card or account is the own one only when the table has no
    # own column, it has one value, and no payment field marks a bound-card query.
    case = make_case()
    view = preview(client, case, lines(["查询卡号：0000222233334444"], OWN_HEAD, *OWN_ROWS))
    assert view["table_summary"]["accepted"] == 2
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats, own="0000222233334444")
    case = make_case("payment layout")
    head = [*OWN_HEAD, "商户名称"]
    rows = [[*row, "合成商户"] for row in OWN_ROWS]
    summary = preview(client, case, lines(["查询卡号：0000222233334444"], head, *rows))["table_summary"]
    assert summary["accepted"] == 0
    [pending] = summary["documents"][0][table_structure_reading.PENDING_FIELD]
    assert [(cell["row"], cell["column"]) for cell in pending["cells"]] == [(1, 1)]


def test_an_own_account_column_is_not_replaced_by_a_note_above_the_header(client, make_case):
    case = make_case()
    view = preview(client, case, lines(["账号：0000999988887777"], HEAD, *ROWS))
    summary = view["table_summary"]
    assert summary["accepted"] == 2 and view["mapping"]["self_account"] == "本方账号"
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats)


# F5 ---------------------------------------------------------------------

SPLIT_PAIRS = [("存入金额", "支出金额"), ("入账金额", "出账金额"), ("贷方", "借方"),
               ("记账金额（收入）", "记账金额（支出）"), ("存入", "支取"), ("进账", "出账"),
               ("存款金额", "取款金额"), ("收入额", "支出额")]


def split_table(income, expense):
    head = ["交易时间", "本方账号", "对方账号", "对方户名", income, expense, "摘要"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "李四", "100.00", "", "转账"],
            ["2024-01-06 09:00:00", "SYN-0001", "SYN-0003", "王五", "", "20.00", "转账"]]
    return lines(head, *rows)


def test_split_income_and_expense_headings_are_both_read(client, make_case):
    for income, expense in SPLIT_PAIRS:
        case = make_case(f"{income}/{expense}")
        view = preview(client, case, split_table(income, expense))
        summary = view["table_summary"]
        assert (summary["accepted"], summary["unresolved"]) == (2, 0), (income, summary)
        assert summary["currency_totals"] == {"CNY": "120.00"}, income
        assert view["mapping"]["income_amt"] == income and view["mapping"]["expense_amt"] == expense
        _job, flows, stats = committed(client, case, view)
        assert_two_flows(flows, stats)


def test_the_registered_deposit_statement_keeps_its_own_reading(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "对方户名", "存入金额", "支出金额", "币种", "余额"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "李四", "100.00", "", "CNY", "1100.00"],
            ["2024-01-06 09:00:00", "SYN-0001", "SYN-0003", "王五", "", "20.00", "CNY", "1080.00"]]
    summary = preview(client, case, lines(head, *rows))["table_summary"]
    assert summary["profile"] == table_import.DEPOSIT_AMOUNT_PROFILE
    assert (summary["accepted"], summary["currency_totals"]) == (2, {"CNY": "120.00"})
    assert all(entry["basis"] != table_structure_reading.SPLIT_BASIS for entry in summary["mapping_evidence"])


def test_one_split_heading_without_its_other_side_is_not_guessed(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "入账金额"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "收", "100.00"]]
    summary = preview(client, case, lines(head, *rows))["table_summary"]
    # The heading row is kept with the columns it names; the amount stays open and nothing is booked.
    assert summary["accepted"] == 0 and summary["reason_counts"] == {"missing_amount": 1}
    assert not {"amount", "income_amt", "expense_amt"} & {entry["field"] for entry in summary["mapping_evidence"]}


def test_a_posted_amount_beside_the_transaction_amount_is_not_a_second_payment(client, make_case):
    # The reviewer's X06 shape: 入账金额 is the same event in the posting currency.
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "入账金额", "入账币种"]
    rows = [["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "USD", "SYN-X", "71.20", "CNY"]]
    view = preview(client, case, lines(head, *rows))
    # Ruling (F53, confirmed 2026-12-04): where 入账金额/入账币种 stand beside
    # 交易金额/交易币种, statistics count the booked amount in the booked
    # currency once; the transaction amount stays on the record as traceable
    # evidence and is never counted again. A table's own booked (or account)
    # currency is used; without one the booked amount is CNY.
    assert view["table_summary"]["accepted"] == 1 and view["table_summary"]["currency_totals"] == {"CNY": "71.20"}
    assert "income_amt" not in view["mapping"]


def test_a_posted_amount_pairs_only_with_its_own_outgoing_heading(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "入账金额", "支出"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "100.00", ""],
            ["2024-01-06 09:00:00", "SYN-0001", "SYN-0003", "", "20.00"]]
    view = preview(client, case, lines(head, *rows))
    assert "income_amt" not in view["mapping"] and view["mapping"]["expense_amt"] == "支出"
    assert view["table_summary"]["currency_totals"] == {"CNY": "20.00"}


def tiered_workbook(parent, income, expense, *, merged=True):
    book = Workbook()
    sheet = book.active
    sheet.append(["交易时间", "本方账号", "对方账号", "对方户名", parent, None, "币种", "余额"])
    sheet.append([None, None, None, None, income, expense, None, None])
    for column in "ABCDGH":
        sheet.merge_cells(f"{column}1:{column}2")
    if merged:
        sheet.merge_cells("E1:F1")
    sheet.append(["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "李四", "100.00", None, "CNY", "1100.00"])
    sheet.append(["2024-01-06 09:00:00", "SYN-0001", "SYN-0003", "王五", None, "20.00", "CNY", "1080.00"])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_a_two_row_header_reads_parent_and_child_together(client, make_case):
    for parent, income, expense in (("发生额", "收入", "支出"), ("金额", "贷方", "借方")):
        case = make_case(parent)
        view = preview(client, case, tiered_workbook(parent, income, expense), "statement.xlsx")
        summary = view["table_summary"]
        assert (summary["accepted"], summary["unresolved"]) == (2, 0), summary
        assert summary["reason_counts"] == {table_structure_reading.UPPER_HEADER_REASON: 1, "transaction_valid": 2}
        assert summary["currency_totals"] == {"CNY": "120.00"}
        assert summary["documents"][0]["header_row"] == 2
        assert view["mapping"]["income_amt"] == f"{parent}·{income}"
        assert view["mapping"]["expense_amt"] == f"{parent}·{expense}"
        _job, flows, stats = committed(client, case, view)
        assert_two_flows(flows, stats)


def test_a_two_row_header_under_a_balance_parent_is_not_read_as_movements(client, make_case):
    case = make_case()
    view = preview(client, case, tiered_workbook("余额", "贷方", "借方"), "statement.xlsx")
    assert view["table_summary"]["accepted"] == 0


def test_case_packages_restore_the_rows_this_reading_wrote(client, database, make_case):
    case = make_case()
    for payload, filename in (
            (lines(["户名：张三", "账号：0000222233334444"], OWN_HEAD, *OWN_ROWS, ["合计", "", "", "", "120.00"],
                   ["打印时间：2024-02-01 10:00:00"]), "own.csv"),
            (tiered_workbook("发生额", "收入", "支出"), "tiered.xlsx")):
        job = complete(client, case, preview(client, case, payload, filename))
        assert job["stage"] == "done" and job["result"]["ok"] == 2, job
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    query = "select source_row,disposition,reason_code,details_json from import_records where case_id=?"
    ordered = lambda rows: sorted(rows, key=lambda row: tuple(map(str, row.values())))
    before, after = ordered(database.q(query, [case])), ordered(database.q(query, [restored]))
    assert after == before
    assert {row["reason_code"] for row in after} >= {table_structure_reading.FOOTER_REASON, table_structure_reading.TOTAL_REASON,
                                                     table_structure_reading.UPPER_HEADER_REASON}


# F19 --------------------------------------------------------------------

def footer_rows(total="120.00"):
    return [["本页合计", "", "", "", "", "", total, "", "", ""], ["以下空白"], ["打印时间：2024-02-01 10:00:00", "", "", "", ""]]


def test_footer_lines_are_notes_and_a_matching_total_records_nothing(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *ROWS, *footer_rows()))
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"], summary["non_transaction"]) == (2, 0, 3)
    assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1, table_structure_reading.FOOTER_REASON: 2}
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats)
    found = records(client, case, view)
    footers = [record for record in found if record["disposition"] == "non_transaction"]
    assert [record["source_row"] for record in footers] == [4, 5, 6]
    assert [basis(record)["footer"] for record in footers] == ["total", "note", "note"]
    assert all("total_check" not in basis(record) for record in footers)


def test_a_total_that_differs_from_the_rows_is_only_recorded(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *ROWS, *footer_rows("130.00")))
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats)
    total = records(client, case, view)[2]
    assert (total["source_row"], total["disposition"]) == (4, "non_transaction")
    assert basis(total)["total_check"] == [{"column": 7, "stated": "130.00", "computed": "120.00", "currency": "CNY"}]


def test_workbook_footer_lines_are_notes(client, make_case):
    book = Workbook()
    sheet = book.active
    for row in (HEAD, *ROWS, ["合计", None, None, None, None, None, "120.00"], ["以下空白"]):
        sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    case = make_case()
    summary = preview(client, case, stream.getvalue(), "statement.xlsx")["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1, table_structure_reading.FOOTER_REASON: 1}


def test_a_transaction_whose_summary_mentions_a_total_is_still_a_transaction(client, make_case):
    case = make_case()
    rows = [ROWS[0][:9] + ["合计转入"], ROWS[1]]
    summary = preview(client, case, lines(HEAD, *rows))["table_summary"]
    assert summary["accepted"] == 2 and summary["reason_counts"] == {"transaction_valid": 2}


def test_a_total_line_written_like_a_transaction_is_not_a_payment(client, make_case):
    # The reviewer's X23 shape: the closing 本页合计 line repeats a time, the own
    # account and a direction, with no counterparty or number.
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "摘要"]
    rows = [["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "24.50", "CNY", "SYN-01", "合成消费甲"],
            ["2026-01-05 10:01:00", "SYN-SRC", "SYN-DST", "出", "15.50", "CNY", "SYN-02", "合成消费乙"],
            ["2026-01-05 10:02:00", "SYN-SRC", "", "出", "40.00", "CNY", "", "本页合计"]]
    summary = preview(client, case, lines(head, *rows))["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1}
    assert summary["currency_totals"] == {"CNY": "40.00"}


def test_a_real_transfer_whose_summary_is_a_total_word_is_kept(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "摘要"]
    rows = [["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "24.50", "CNY", "SYN-01", "合成消费甲"],
            ["2026-01-05 10:02:00", "SYN-SRC", "SYN-DST", "出", "24.50", "CNY", "SYN-02", "合计"],
            ["2026-01-05 10:03:00", "SYN-SRC", "", "出", "10.00", "CNY", "", "合计"]]
    summary = preview(client, case, lines(head, *rows))["table_summary"]
    assert summary["accepted"] == 3 and summary["currency_totals"] == {"CNY": "59.00"}


def test_a_print_date_line_with_its_date_in_the_time_column_is_a_note(client, make_case):
    # The reviewer's I04 shape: 合计 and 打印日期 lines below a workbook statement.
    case = make_case()
    head = list(HEAD)
    head[0], head[1] = head[1], head[0]
    book = Workbook()
    for row in ([*head], *([r[1], r[0], *r[2:]] for r in ROWS), ["合计", None, None, None, None, None, "120.00"],
                ["打印日期", "2025-01-04"]):
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    summary = preview(client, case, stream.getvalue(), "statement.xlsx")["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1, table_structure_reading.FOOTER_REASON: 1}


# F21 --------------------------------------------------------------------

STANDARD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "摘要", "对方开户行",
            "交易流水号"]
STANDARD_ROWS = [["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "收", "100.00", "CNY", "货款", "合成银行甲", "SYN-T1"],
                 ["2024-01-06 09:00:00", "SYN-0001", "张三", "SYN-0003", "王五", "付", "20.00", "CNY", "房租", "合成银行乙", "SYN-T2"],
                 ["2024-01-07 09:00:00", "SYN-0001", "张三", "SYN-0004", "赵六", "付", "30.00", "CNY", "餐费", "合成银行丙", "SYN-T3"]]
HEADER_SYNONYMS = [(1, name) for name in ("主账号", "账户账号", "支付账号", "支付账户")] + \
    [(0, name) for name in ("入账日期", "入账时间", "会计日期", "交易日", "受理时间", "处理时间", "记账日期", "记账时间",
                            "TXN_DATE")] + \
    [(6, name) for name in ("发生额", "人民币金额", "TRX_AMT")] + [(5, name) for name in ("资金流向", "进出标志", "DR_CR")] + \
    [(3, name) for name in ("对方账户账号", "CPTY_ACCT")] + \
    [(4, name) for name in ("收/付方名称", "对方账户名", "对方帐户名称")] + \
    [(7, "货币代号"), (8, "交易说明"), (9, "对方开户机构"), (10, "交易订单号")]
# 收/付方账号 may hold either side, so it is suggested and never read (test_payer_and_payee_heading; ruling of 2026-12-29).
# A posting, acceptance or processing time alone is read as the day (P1).
DATE_ONLY_HEADINGS = {"入账日期", "入账时间", "会计日期", "受理时间", "处理时间", "记账日期", "记账时间"}


def test_common_header_synonyms_place_every_field(client, make_case):
    for column, name in HEADER_SYNONYMS:
        case = make_case(name)
        head = list(STANDARD)
        head[column] = name
        view = preview(client, case, lines(head, *STANDARD_ROWS))
        summary = view["table_summary"]
        assert (summary["accepted"], summary["unresolved"]) == (3, 0), (name, summary["reason_counts"])
        assert summary["currency_totals"] == {"CNY": "150.00"}, name
        assert name in view["mapping"].values(), (name, view["mapping"])
        _job, flows, _stats = committed(client, case, view)
        inflow, outflow = sorted(flows, key=lambda row: row["trade_time"])[:2]
        assert (inflow["amount"], outflow["amount"]) == ("100.00", "20.00"), name
        assert (inflow["payee_account"], inflow["payee_name"], inflow["payer_account"], inflow["payer_name"],
                inflow["payer_bank"]) == ("SYN-0001", "张三", "SYN-0002", "李四", "合成银行甲"), name
        assert (outflow["payer_account"], outflow["payee_account"], outflow["payee_name"]) == ("SYN-0001", "SYN-0003", "王五"), name
        assert (inflow["trade_no"], inflow["summary"], inflow["currency"]) == ("SYN-T1", "货款", "CNY"), name
        day, _, clock = inflow["trade_time"].replace("T", " ").partition(" ")
        assert day == "2024-01-05" and clock[:8] in (("", "00:00:00") if name in DATE_ONLY_HEADINGS else ("09:00:00",)), name


def test_a_counterparty_account_and_its_account_name_keep_their_own_columns(client, make_case):
    for name in ("对方账户名", "对方帐户名称"):
        case = make_case(name)
        head = ["交易时间", "本方账号", "对方账号", name, "收付标志", "交易金额"]
        rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "李四", "收", "100.00"]]
        view = preview(client, case, lines(head, *rows))
        assert view["table_summary"]["accepted"] == 1, view["table_summary"]
        assert (view["mapping"]["counter_account"], view["mapping"]["counter_name"]) == ("对方账号", name)
        _job, flows, _stats = committed(client, case, view)
        assert (flows[0]["payer_account"], flows[0]["payer_name"]) == ("SYN-0002", "李四")


def test_an_own_account_name_and_an_available_balance_are_not_misplaced(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "账户名", "对方账号", "对方户名", "收付标志", "交易金额", "可用余额"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "收", "100.00", "1100.00"]]
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 1
    assert view["mapping"]["self_name"] == "账户名" and view["mapping"]["counter_name"] == "对方户名"
    assert view["mapping"]["amount"] == "交易金额" and "可用余额" not in view["mapping"].values()


def test_an_online_balance_is_the_balance_and_an_available_balance_is_not(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "联机余额", "可用余额"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "收", "100.00", "1100.00", "1050.00"]]
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 1 and view["mapping"]["balance"] == "联机余额"
    assert "可用余额" not in view["mapping"].values()
    _job, flows, _stats = committed(client, case, view)
    assert flows[0]["balance"] == "1100.00"


def test_a_remitter_account_of_a_two_party_table_is_the_payer(client, make_case):
    case = make_case()
    head = ["交易时间", "汇款人账号", "汇款人名称", "收款人账号", "收款人名称", "交易金额"]
    rows = [["2024-01-05 09:00:00", "SYN-0002", "李四", "SYN-0001", "张三", "100.00"]]
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 1 and view["mode"] == "A"
    _job, flows, _stats = committed(client, case, view)
    assert (flows[0]["payer_account"], flows[0]["payer_name"], flows[0]["payee_account"]) == ("SYN-0002", "李四", "SYN-0001")


def test_merchant_order_and_teller_numbers_are_not_the_transaction_number(client, make_case):
    case = make_case()
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "商家订单号", "银行柜员流水号"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "SYN-0002", "收", "100.00", "SYN-M1", "SYN-G1"]]
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 1 and "trade_no" not in view["mapping"]


# F48 --------------------------------------------------------------------

def payment_account_workbook(card_heading="卡号"):
    book = Workbook()
    notes = book.active
    notes.title = "查询说明"
    notes.append(["报文类型", "明细查询操作的传入参数", "查询类型说明", "查询卡号"])
    notes.append(["A00301", "02", "银行卡号", "SYN-QUERY-CARD"])
    ledger = book.create_sheet("支付账户交易明细")
    ledger.append(["支付账号", card_heading, "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "商户名称", "对方账号"])
    ledger.append(["SYN-WALLET-1", "SYN-QUERY-CARD", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "合成甲户", "SYN-CREDIT"])
    ledger.append(["SYN-WALLET-2", "SYN-QUERY-CARD", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "合成乙户", "SYN-DEBIT"])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_a_card_queried_for_payment_accounts_is_not_their_own_account(client, make_case):
    # The reviewer's I20/MIN2 shape: two wallets found by one bound card.
    case = make_case()
    view = preview(client, case, payment_account_workbook(), "wallets.xlsx")
    assert view["table_summary"]["accepted"] == 2
    assert view["mapping"]["self_account"] == "支付账号" and view["mapping"]["self_card"] == "卡号"
    _job, flows, _stats = committed(client, case, view)
    edges = sorted((row["payer_account"], row["payee_account"], row["amount"]) for row in flows)
    assert edges == [("SYN-CREDIT", "SYN-WALLET-1", "100.10"), ("SYN-WALLET-2", "SYN-DEBIT", "25.45")]
    response = client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in flows]})
    assert response.status_code == 200, response.text
    graph = client.get("/api/graph", params={"case_id": case}).json()
    nodes = {node["account"] for node in graph["nodes"]}
    assert {"SYN-WALLET-1", "SYN-WALLET-2"} <= nodes and "SYN-QUERY-CARD" not in nodes
    assert not any("SYN-QUERY-CARD" in (edge["source"], edge["target"]) for edge in graph["edges"])


def test_a_payment_account_column_alone_books_its_rows(client, make_case):
    case = make_case()
    head = ["支付账号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-WALLET-1", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"],
            ["SYN-WALLET-1", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "SYN-DEBIT"]]
    summary = preview(client, case, lines(head, *rows))["table_summary"]
    assert summary["accepted"] == 2 and summary["currency_totals"] == {"CNY": "125.55"}


def test_a_query_card_beside_an_explicit_own_account_changes_nothing(client, make_case):
    # The reviewer's I07 shape.
    case = make_case()
    head = ["交易账号", "查询卡号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-PAY-A", "SYN-QUERY-CARD", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"],
            ["SYN-PAY-A", "SYN-QUERY-CARD", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "SYN-DEBIT"]]
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 2 and view["mapping"]["self_account"] == "交易账号"
    # The same-class reading (I1) registers the query card as a lower-tier own
    # card: it fills only a blank row and never becomes the row's own card (B1).
    assert view["mapping"]["self_card"] == "查询卡号"
    _job, flows, _stats = committed(client, case, view)
    assert sorted((row["payer_account"], row["payee_account"]) for row in flows) == [
        ("SYN-CREDIT", "SYN-PAY-A"), ("SYN-PAY-A", "SYN-DEBIT")]
    from app import db
    assert db.q("select card from card_account_bindings where case_id=?", [case]) == []
    # The former reading, kept for sessions prepared before it, left it out.
    with identity_complement.reading(False):
        former = table_import.parse(io.BytesIO(lines(head, *rows)), suffix=".csv", _structure_reading=True)
    assert len(former["rows"]) == 2 and "查询卡号" not in former["mapping"].values()


def test_a_query_card_column_is_the_own_card_only_with_one_value(client, make_case):
    head = ["查询卡号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-CARD-1", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"],
            ["SYN-CARD-1", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "SYN-DEBIT"]]
    case = make_case()
    view = preview(client, case, lines(head, *rows))
    assert view["table_summary"]["accepted"] == 2 and view["mapping"]["self_card"] == "查询卡号"
    _job, flows, _stats = committed(client, case, view)
    assert sorted((row["payer_account"], row["payee_account"]) for row in flows) == [
        ("SYN-CARD-1", "SYN-DEBIT"), ("SYN-CREDIT", "SYN-CARD-1")]
    rows[1][0] = "SYN-CARD-2"
    # Since the same-class reading (I1, ruling of 2026-12-10) a query card
    # holding several values is read row by row.
    summary = preview(client, make_case("two cards"), lines(head, *rows))["table_summary"]
    assert summary["accepted"] == 2 and not summary["documents"][0].get(table_structure_reading.PENDING_FIELD)
    # The former reading (F48) left the own card for a selection.
    with identity_complement.reading(False):
        former = table_import.parse(io.BytesIO(lines(head, *rows)), suffix=".csv", _structure_reading=True)
    assert not former["rows"]
    [pending] = former["documents"][0][table_structure_reading.PENDING_FIELD]
    assert [(cell["row"], cell["value"]) for cell in pending["cells"]] == [(2, "SYN-CARD-1"), (3, "SYN-CARD-2")]



# F23 --------------------------------------------------------------------

LEDGER = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易前账面余额", "交易后账面余额", "摘要"]


def ledger_rows(count=6):
    rows, balance = [], 1000
    for number in range(1, count + 1):
        amount = 10 * number
        direction = "收" if number % 2 else "付"
        after = balance + amount if direction == "收" else balance - amount
        rows.append([f"2024-01-{number:02d} 09:00:00", "SYN-0001", f"SYN-{number:04d}", direction, f"{amount}.00",
                     f"{balance}.00", f"{after}.00", f"摘要{number}"])
        balance = after
    return rows


def raw_lines(*rows):
    return ("\n".join(row if isinstance(row, str) else ",".join(row) for row in rows) + "\n").encode()


def test_a_bare_comma_in_a_middle_summary_is_read_back_when_the_balances_close(client, make_case):
    case = make_case()
    rows = ledger_rows()
    rows[2] = ",".join(rows[2][:7]) + ",货款,首付"
    view = preview(client, case, raw_lines(LEDGER, *rows))
    summary = view["table_summary"]
    assert summary["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert (summary["accepted"], summary["unresolved"]) == (6, 0)
    _job, flows, _stats = committed(client, case, view)
    assert {row["amount"]: row["summary"] for row in flows}["30.00"] == "货款,首付"
    third = records(client, case, view)[2]
    assert basis(third)["misaligned_row"] == {"line": 4, "merged_column": 8}


def test_a_misaligned_middle_row_without_closing_balances_is_only_that_rows_matter(client, make_case):
    case = make_case()
    head = [name for name in LEDGER if "账面余额" not in name]
    rows = [[cell for index, cell in enumerate(row) if index not in (5, 6)] for row in ledger_rows()]
    rows[2] = ",".join(rows[2][:5]) + ",货款,首付"
    view = preview(client, case, raw_lines(head, *rows))
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (5, 1)
    assert summary["reason_counts"] == {"transaction_valid": 5, "row_width": 1}
    [held] = summary["unresolved_examples"]
    assert held["source_row"] == 4
    _job, flows, _stats = committed(client, case, view)
    assert len(flows) == 5 and "30.00" not in {row["amount"] for row in flows}
    third = records(client, case, view)[2]
    assert third["disposition"] == "unresolved" and "文件第 4 行" in third["details"]["reason"]
    assert basis(third)["misaligned_row"] == {"line": 4, "text": "2024-01-03 09:00:00,SYN-0001,SYN-0003,收,30.00,货款,首付"}


def test_an_extra_cell_beside_the_amount_is_not_guessed(client, make_case):
    case = make_case()
    rows = ledger_rows()
    third = rows[2]
    rows[2] = ",".join([*third[:4], "1", "000.00", *third[5:]])
    summary = preview(client, case, raw_lines(LEDGER, *rows))["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (5, 1)
    assert summary["reason_counts"] == {"transaction_valid": 5, "row_width": 1}


# F25 --------------------------------------------------------------------

def test_an_account_in_the_file_name_is_the_own_account(client, make_case):
    case = make_case()
    view = preview(client, case, lines(OWN_HEAD, *OWN_ROWS), "0000222233334444_明细.csv")
    summary = view["table_summary"]
    assert view["automatic"] and (summary["accepted"], summary["unresolved"]) == (2, 0)
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats, own="0000222233334444")
    assert records(client, case, view)[0]["details"]["source_account_column"] == "文件名"


def test_an_account_as_the_sheet_name_is_the_own_account(client, make_case):
    book = Workbook()
    book.active.title = "0000222233334444"
    for row in (OWN_HEAD, *OWN_ROWS):
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    case = make_case()
    view = preview(client, case, stream.getvalue(), "statement.xlsx")
    assert view["table_summary"]["accepted"] == 2
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats, own="0000222233334444")
    assert records(client, case, view)[0]["details"]["source_account_column"] == "工作表名"


def test_two_account_numbers_in_the_file_name_are_not_guessed(client, make_case):
    case = make_case()
    summary = preview(client, case, lines(OWN_HEAD, *OWN_ROWS), "0000222233334444-0000555566667777.csv")["table_summary"]
    assert summary["accepted"] == 0
    [pending] = summary["documents"][0][table_structure_reading.PENDING_FIELD]
    assert [cell["value"] for cell in pending["cells"]] == ["0000222233334444", "0000555566667777"]


def test_a_payment_account_column_wins_over_the_file_name(client, make_case):
    case = make_case()
    head = ["支付账号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-WALLET-1", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"]]
    view = preview(client, case, lines(head, *rows), "0000222233334444.csv")
    assert view["table_summary"]["accepted"] == 1
    _job, flows, _stats = committed(client, case, view)
    assert flows[0]["payee_account"] == "SYN-WALLET-1"


def test_a_counterparty_number_in_the_file_name_is_not_the_own_account(client, make_case):
    case = make_case()
    head = list(OWN_HEAD)
    rows = [list(row) for row in OWN_ROWS]
    rows[0][1] = "0000222233334444"
    summary = preview(client, case, lines(head, *rows), "0000222233334444.csv")["table_summary"]
    assert summary["accepted"] == 0


# F27 --------------------------------------------------------------------

def test_a_summary_sheet_beside_the_details_is_not_pending(client, make_case):
    book = Workbook()
    book.active.title = "交易明细"
    for row in (HEAD, *ROWS):
        book.active.append(row)
    summary_sheet = book.create_sheet("收支汇总")
    for row in (["类别", "笔数", "金额"], ["收入", "1", "100.00"], ["支出", "1", "20.00"]):
        summary_sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    case = make_case()
    summary = preview(client, case, stream.getvalue(), "book.xlsx")["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["currency_totals"] == {"CNY": "120.00"}
    assert summary["reason_counts"] == {"transaction_valid": 2, "auxiliary_table": 2}


def test_a_standalone_freeze_receipt_and_a_query_notice_are_auxiliary(client, make_case):
    freeze = lines(["银行名称", "账号", "冻结措施类型", "冻结金额", "冻结机关", "冻结开始日期", "冻结截止日期", "措施序号", "备注"],
                   ["合成银行", "SYN-0001", "合成措施", "9999.99", "合成机关", "2025-02-01", "2025-03-01", "SYN-FR-01", "测试"])
    book = Workbook()
    book.active.title = "查询事项"
    for row in (["查询账号", "查询内容", "查询开始日期", "查询结束日期", "通知书编号"],
                ["SYN-0001", "合成查询账户交易明细", "2025-01-01", "2025-02-01", "SYN-NOTICE-01"]):
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    for payload, filename in ((freeze, "freeze.csv"), (stream.getvalue(), "notice.xlsx")):
        case = make_case(filename)
        summary = preview(client, case, payload, filename)["table_summary"]
        assert (summary["accepted"], summary["unresolved"], summary["auxiliary"]) == (0, 0, 1), (filename, summary)
        assert summary["currency_totals"] == {}


def test_the_query_sheet_of_a_bound_card_statement_is_not_pending(client, make_case):
    case = make_case()
    summary = preview(client, case, payment_account_workbook(), "wallets.xlsx")["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)


def test_case_packages_restore_auxiliary_material_read_by_this_reading(client, database, make_case):
    case = make_case()
    book = Workbook()
    book.active.title = "交易明细"
    for row in (HEAD, *ROWS):
        book.active.append(row)
    totals = book.create_sheet("收支汇总")
    for row in (["类别", "金额"], ["收入", "100.00"]):
        totals.append(row)
    stream = io.BytesIO()
    book.save(stream)
    notice = lines(["查询账号", "查询内容", "查询开始日期", "查询结束日期", "通知书编号"],
                   ["SYN-0001", "合成查询", "2025-01-01", "2025-02-01", "SYN-NOTICE-01"])
    for payload, filename, booked in ((stream.getvalue(), "book.xlsx", 2), (notice, "notice.csv", 0)):
        job = complete(client, case, preview(client, case, payload, filename))
        assert job["stage"] == "done" and job["result"]["ok"] == booked, job
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    query = "select source_row,disposition,reason_code,details_json from import_records where case_id=?"
    ordered = lambda rows: sorted(rows, key=lambda row: tuple(map(str, row.values())))
    assert ordered(database.q(query, [restored])) == ordered(database.q(query, [case]))
    assert {row["disposition"] for row in database.q(query, [restored])} == {"imported", "auxiliary"}


# F51 --------------------------------------------------------------------

GROUP_HEAD = ["客户账号", "交易时间", "交易金额", "收付标志", "余额", "对方户名", "对方账号", "备注", "交易流水号", "交易币种"]


def grouped_workbook(*, merged=False, keyless=False):
    """The reviewer's I03/I16/I14 shapes: each transaction written over three rows."""
    book = Workbook()
    sheet = book.active
    sheet.append(GROUP_HEAD)
    for number, (time, amount, direction, balance, name, counter) in enumerate((
            ("2025-01-03 10:12:13", "100.10", "入", "1100.10", "合成甲户", "SYN-CREDIT"),
            ("2025-01-03 11:23:24", "25.45", "出", "1074.65", "合成乙户", "SYN-DEBIT")), 1):
        key = f"SYN-CLR-{number:06d}"
        second, third = ("" if merged or keyless else key), ("" if merged else key)
        sheet.append(["SYN-SELF", time, "", "", "", "", "", "", key, "CNY"])
        sheet.append(["", "", amount, "", balance, "", "", "", second, ""])
        sheet.append(["", "", "", direction, "", name, counter, "合成测试", third, ""])
        if merged:
            first = sheet.max_row - 2
            sheet.merge_cells(f"I{first}:I{first + 2}")
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_one_transaction_written_over_three_rows_with_one_key_is_read_as_one(client, make_case):
    for merged in (False, True):
        case = make_case(f"merged {merged}")
        view = preview(client, case, grouped_workbook(merged=merged), "grouped.xlsx")
        summary = view["table_summary"]
        assert (summary["accepted"], summary["unresolved"]) == (2, 0), (merged, summary["reason_counts"])
        assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.ROW_GROUP_REASON: 4}
        _job, flows, _stats = committed(client, case, view)
        edges = sorted((row["payer_account"], row["payee_account"], row["amount"], row["balance"], row["trade_no"])
                       for row in flows)
        assert edges == [("SYN-CREDIT", "SYN-SELF", "100.10", "1100.10", "SYN-CLR-000001"),
                         ("SYN-SELF", "SYN-DEBIT", "25.45", "1074.65", "SYN-CLR-000002")]
        first = records(client, case, view)[0]
        group = basis(first)["row_group"]
        assert group["rows"] == [2, 3, 4] and group["fields"]["amount"] == [3, 3]
        assert group["fields"]["trade_time"] == [2, 2] and group["fields"]["direction"] == [4, 4]


def test_a_group_missing_its_key_in_a_row_is_not_joined(client, make_case):
    case = make_case()
    summary = preview(client, case, grouped_workbook(keyless=True), "grouped.xlsx")["table_summary"]
    assert summary["accepted"] == 0 and summary["currency_totals"] == {}


def test_two_complete_rows_with_one_number_are_not_joined(client, make_case):
    case = make_case()
    rows = [["SYN-SELF", "2025-01-03 10:12:13", "100.10", "入", "1100.10", "合成甲户", "SYN-CREDIT", "合成", "SYN-CLR-1", "CNY"],
            ["SYN-SELF", "2025-01-03 10:12:14", "25.45", "出", "1074.65", "合成乙户", "SYN-DEBIT", "合成", "SYN-CLR-1", "CNY"]]
    summary = preview(client, case, lines(GROUP_HEAD, *rows))["table_summary"]
    assert summary["accepted"] == 2 and summary["currency_totals"] == {"CNY": "125.55"}
    assert table_structure_reading.ROW_GROUP_REASON not in summary["reason_counts"]


def test_case_packages_restore_grouped_rows(client, database, make_case):
    case = make_case()
    job = complete(client, case, preview(client, case, grouped_workbook(merged=True), "grouped.xlsx"))
    assert job["stage"] == "done" and job["result"]["ok"] == 2, job
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    query = "select source_row,disposition,reason_code,details_json from import_records where case_id=?"
    ordered = lambda rows: sorted(rows, key=lambda row: tuple(map(str, row.values())))
    assert ordered(database.q(query, [restored])) == ordered(database.q(query, [case]))


# Carriers ---------------------------------------------------------------
# A ZIP member, or a file under the directory entry, is read exactly like the
# same table imported alone (D3 and the carrier rulings).

# A plain ZIP still refuses workbook members (F20, intake group); workbooks
# compare alone with the directory entry until then.
WORKBOOK_CARRIERS = ("alone", "directory")


def carried(client, make_case, filename, payload, carriers=None):
    """{carrier: (booked, unresolved, reasons, totals, flows)} after committing each carrier."""
    import zipfile
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(filename, payload)
    results = {}
    carriers = carriers or (WORKBOOK_CARRIERS if filename.endswith(".xlsx") else ("alone", "zip", "directory"))
    for carrier in carriers:
        case = make_case(f"{carrier} {filename}")
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", (filename, payload))])
        else:
            upload = (filename, payload) if carrier == "alone" else ("carrier.zip", zipped.getvalue())
            response = client.post(base + "/preview", files={"file": upload})
        assert response.status_code == 200, (carrier, response.text)
        view = response.json()
        summary = view["stats"]
        job = complete(client, case, view)
        assert job["stage"] == "done", (carrier, job)
        flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
        # Container flows may name endpoints by evidence entity; the raw
        # endpoints are the source's own values.
        results[carrier] = (summary["ok"], summary.get("unresolved"), summary.get("reason_counts"),
                            summary.get("currency_totals"),
                            sorted((row["raw_payer_account"], row["raw_payee_account"], row["amount"],
                                    row["trade_time"].replace("T", " ")[:19], row["summary"]) for row in flows))
    return results


def assert_same_everywhere(results, accepted):
    assert results["alone"][0] == accepted, results["alone"]
    assert all(result == results["alone"] for result in results.values()), results


def workbook_bytes(sheets):
    book = Workbook()
    book.remove(book.active)
    for title, rows in sheets:
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_carriers_read_trailing_cells_and_closing_lines_alike(client, make_case):
    payload = lines(HEAD, *(row + [""] for row in ROWS), ["打印时间：2024-02-01 10:00:00"])
    assert_same_everywhere(carried(client, make_case, "trailing.csv", payload), 2)


def test_carriers_read_an_own_account_above_the_header_alike(client, make_case):
    payload = lines(["户名：张三", "账号：0000222233334444"], OWN_HEAD, *OWN_ROWS)
    assert_same_everywhere(carried(client, make_case, "own.csv", payload), 2)


def test_carriers_read_split_headings_alike(client, make_case):
    assert_same_everywhere(carried(client, make_case, "split.csv", split_table("入账金额", "出账金额")), 2)
    assert_same_everywhere(carried(client, make_case, "tiered.xlsx", tiered_workbook("发生额", "收入", "支出")), 2)


def test_carriers_read_footer_lines_alike(client, make_case):
    # A 付 total sums the 付 rows (L10); the worded 本页合计 below sums the column.
    total = ["2024-01-07 10:02:00", "SYN-0001", "张三", "", "", "付", "20.00", "CNY", "", "本页合计"]
    payload = lines(HEAD, *ROWS, total, *footer_rows())
    assert_same_everywhere(carried(client, make_case, "footer.csv", payload), 2)


def test_carriers_read_header_spellings_and_the_posting_day_alike(client, make_case):
    for number, (column, name) in enumerate(((0, "记账日期"), (0, "受理时间"), (3, "对方账户账号"), (4, "对方账户名"),
                                             (1, "支付账号"))):
        head = list(STANDARD)
        head[column] = name
        assert_same_everywhere(carried(client, make_case, f"spelling-{number}.csv", lines(head, *STANDARD_ROWS)), 3)


def test_carriers_read_a_misaligned_middle_row_alike(client, make_case):
    rows = ledger_rows()
    rows[2] = ",".join(rows[2][:7]) + ",货款,首付"
    assert_same_everywhere(carried(client, make_case, "misaligned.csv", raw_lines(LEDGER, *rows)), 6)
    head = [name for name in LEDGER if "账面余额" not in name]
    rows = [[cell for index, cell in enumerate(row) if index not in (5, 6)] for row in ledger_rows()]
    rows[2] = ",".join(rows[2][:5]) + ",货款,首付"
    assert_same_everywhere(carried(client, make_case, "held.csv", raw_lines(head, *rows)), 5)


def test_carriers_read_an_account_in_the_file_name_alike(client, make_case):
    payload = lines(OWN_HEAD, *OWN_ROWS)
    assert_same_everywhere(carried(client, make_case, "0000222233334444_明细.csv", payload), 2)


def test_carriers_read_auxiliary_material_alike(client, make_case):
    freeze = lines(["银行名称", "账号", "冻结措施类型", "冻结金额", "冻结机关", "冻结开始日期", "冻结截止日期", "措施序号", "备注"],
                   ["合成银行", "SYN-0001", "合成措施", "9999.99", "合成机关", "2025-02-01", "2025-03-01", "SYN-FR-01", "测试"])
    notice = lines(["查询账号", "查询内容", "查询开始日期", "查询结束日期", "通知书编号"],
                   ["SYN-0001", "合成查询", "2025-01-01", "2025-02-01", "SYN-NOTICE-01"])
    summary_book = workbook_bytes([("交易明细", [HEAD, *ROWS]), ("收支汇总", [["类别", "金额"], ["收入", "100.00"]])])
    for filename, payload, accepted in (("freeze.csv", freeze, 0), ("notice.csv", notice, 0), ("book.xlsx", summary_book, 2)):
        assert_same_everywhere(carried(client, make_case, filename, payload), accepted)


def test_carriers_read_payment_accounts_and_query_conditions_alike(client, make_case):
    assert_same_everywhere(carried(client, make_case, "wallets.xlsx", payment_account_workbook()), 2)
    head = ["查询卡号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "对方账号"]
    rows = [["SYN-CARD-1", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "SYN-CREDIT"],
            ["SYN-CARD-1", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "SYN-DEBIT"]]
    assert_same_everywhere(carried(client, make_case, "query.csv", lines(head, *rows)), 2)


def test_carriers_read_a_transaction_over_three_rows_alike(client, make_case):
    assert_same_everywhere(carried(client, make_case, "grouped.xlsx", grouped_workbook(merged=True)), 2)
    assert_same_everywhere(carried(client, make_case, "keyed.xlsx", grouped_workbook()), 2)


def test_carriers_read_a_workbook_member_of_a_zip_alike(client, make_case):
    # F20 landed: a workbook member of a plain ZIP is read like the same workbook alone.
    results = carried(client, make_case, "tiered.xlsx", tiered_workbook("发生额", "收入", "支出"),
                      carriers=("alone", "zip", "directory"))
    assert_same_everywhere(results, 2)



# Review fixes -----------------------------------------------------------

CARD_HEAD = ["交易时间", "交易卡号", "交易账号", "对方账号", "收付标志", "交易金额", "币种", "摘要"]
CARD_ROWS = [["2024-01-05 09:00:00", "SYN-C1", "SYN-A1", "SYN-X1", "收", "100.00", "CNY", "转账"],
             ["2024-01-06 09:00:00", "SYN-C1", "SYN-A1", "SYN-X2", "付", "20.00", "CNY", "转账"]]


def test_b1_a_footer_is_no_endpoint_evidence_on_any_carrier(client, make_case):
    closing = ["打印时间：2024-02-01 10:00:00"]
    for name, payload in (("card-footer.csv", lines(CARD_HEAD, *CARD_ROWS, closing)),
                          ("card-blank-below.csv", lines(CARD_HEAD, CARD_ROWS[0], ["以下空白"], CARD_ROWS[1]))):
        results = carried(client, make_case, name, payload)
        assert_same_everywhere(results, 2)
        assert results["alone"][2] == {"transaction_valid": 2, table_structure_reading.FOOTER_REASON: 1}
        assert results["alone"][3] == {"CNY": "120.00"}
    head = ["交易时间", "交易卡号", "交易账号", "对方账号", "存入金额", "支出金额", "币种", "摘要"]
    rows = [["2024-01-05 09:00:00", "SYN-C1", "SYN-A1", "SYN-X1", "100.00", "", "CNY", "转账"],
            ["2024-01-06 09:00:00", "SYN-C1", "SYN-A1", "SYN-X2", "", "20.00", "CNY", "转账"]]
    results = carried(client, make_case, "deposit-footer.csv", lines(head, *rows, closing))
    assert_same_everywhere(results, 2)
    assert results["alone"][3] == {"CNY": "120.00"}


@pytest.mark.parametrize("headings,profile", [((), table_import.VOUCHER_REFERENCE_PROFILE),
                                              (("对方卡号",), table_import.TYPED_ENDPOINT_PROFILE)], ids=["ordinary", "endpoints"])
def test_b1_an_endpoint_table_with_a_footer_commits_what_it_previewed(client, make_case, headings, profile):
    # The headings choose the endpoint layout (v158): a row with the card but
    # no account does not (F85), and counts by its card in either.
    rows = [CARD_ROWS[0], ["2024-01-06 09:00:00", "SYN-C1", "", "SYN-X2", "付", "20.00", "CNY", "转账"]]
    case = make_case()
    view = preview(client, case, lines([*CARD_HEAD, *headings], *([*row, *[""] * len(headings)] for row in rows),
                                       ["打印时间：2024-02-01 10:00:00"]))
    summary = view["table_summary"]
    assert summary["profile"] == profile and summary["accepted"] == 2
    assert summary["reason_counts"].get(table_structure_reading.FOOTER_REASON) == 1
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    again = client.post(base + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
    assert again.status_code == 200, again.text
    again = again.json()
    assert again["table_summary"]["reason_counts"] == summary["reason_counts"]
    body = {"mode": again["mode"], "mapping": again["mapping"], "mark_accounts": [],
            "ready_revision": again["layout_review"]["revision"]}
    committed_response = client.post(base + "/commit", json=body)
    assert committed_response.status_code == 200, committed_response.text
    from test_reported_endpoint_refresh import poll
    job = poll(client, case, view["import_id"])
    assert job["stage"] == "done" and job["result"]["ok"] == summary["accepted"], job


def feedback_table(columns, footer):
    import csv
    rows = [{"交易卡号": "SYN-CARD", "交易账号": "SYN-A", "交易时间": f"2026-01-0{number} 10:00:00", "交易金额": amount,
             "交易余额": "100.00", "收付标志": direction, "交易对手账卡号": f"SYN-B{number}", "对手户名": "张三",
             "交易币种": "CNY", "交易是否成功": "1", "交易流水号": f"SYN-T{number}", "摘要说明": "转账",
             "查询反馈结果原因": "成功"} for number, direction, amount in ((1, "进", "100.00"), (2, "出", "20.00"))]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(columns)
    writer.writerows([row.get(column, "") for column in columns] for row in rows)
    if footer:
        writer.writerow(["打印时间：2026-02-01 10:00:00"])
    return stream.getvalue().encode()


def test_l8_registered_28_and_32_column_layouts_read_alike_alone_and_in_containers(client, make_case):
    from app.feedback_import import COLUMNS
    for label, columns in (("28", list(COLUMNS)), ("32", sorted(table_import.BANK_FEEDBACK_32_COLUMNS))):
        for footer in (False, True):
            results = carried(client, make_case, f"feedback-{label}-{footer}.csv", feedback_table(columns, footer))
            assert_same_everywhere(results, 2)
            assert results["alone"][2].get(table_structure_reading.FOOTER_REASON) == (1 if footer else None), label
            assert results["alone"][3] == {"CNY": "120.00"}


WECHAT_HEAD = ["交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "支付方式", "当前状态", "交易单号", "商户单号", "备注"]
WECHAT_ROWS = [["2024-01-05 09:00:00", "转账", "李四", "/", "收入", "¥100.00", "零钱", "已存入零钱", "SYN-W1", "", "/"],
               ["2024-01-06 09:00:00", "商户消费", "合成商户", "合成商品", "支出", "¥20.00", "零钱", "支付成功", "SYN-W2", "SYN-M2", "/"],
               ["2024-01-07 09:00:00", "商户消费", "合成商户", "合成商品", "支出", "¥61.15", "零钱", "交易关闭", "SYN-W3", "SYN-M3", "/"]]


def test_b2_numbers_in_a_file_name_that_are_no_account_are_not_taken(client, make_case):
    for name in ("20240101-20240131_明细.csv", "明细_202401011200.csv", "导出20240105093015.csv",
                 "110101199001011234_流水.csv", "11010119900101123X_流水.csv", "0000 2222 3333 4444_明细.csv",
                 "流水2024010120240131.csv"):
        case = make_case(name)
        summary = preview(client, case, lines(OWN_HEAD, *OWN_ROWS), name)["table_summary"]
        # No own account: the rows stay outside the money, as without a name.
        assert (summary["accepted"], summary["currency_totals"]) == (0, {}), (name, summary)
        assert not any(document.get(table_structure_reading.PENDING_FIELD) for document in summary["documents"]), name


def test_b2_a_third_party_bill_never_takes_its_own_account_from_the_file_name(client, make_case):
    for name in ("微信支付账单(20240101-20240131).csv", "0000222233334444.csv"):
        results = carried(client, make_case, name, lines(WECHAT_HEAD, *WECHAT_ROWS))
        assert_same_everywhere(results, 0)
        assert "61.15" not in json.dumps(results, ensure_ascii=False)


def test_b2_an_account_in_the_file_name_is_cited_as_such(client, make_case):
    name = "0000222233334444_明细.csv"
    results = carried(client, make_case, name, lines(OWN_HEAD, *OWN_ROWS))
    assert_same_everywhere(results, 2)
    case = make_case("cited")
    view = preview(client, case, lines(OWN_HEAD, *OWN_ROWS), name)
    assert view["table_summary"]["documents"][0]["own_account_basis"] == "本方账号取自文件名"
    committed(client, case, view)
    assert basis(records(client, case, view)[0])["own_account"]["basis"] == "本方账号取自文件名"
    masked = preview(client, make_case("masked"), lines(OWN_HEAD, *OWN_ROWS), "0000********4444_明细.csv")["table_summary"]
    assert masked["accepted"] == 0 and masked["documents"][0][table_structure_reading.PENDING_FIELD]


# B3 / B5 summary sheets ------------------------------------------------

DAILY = [["日期", "收入", "支出"], ["2024-01-05", "100.00", ""], ["2024-01-06", "", "20.00"]]


def test_b3_a_summary_sheet_never_inherits_the_file_name_account(client, make_case):
    book = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("每日汇总", DAILY)])
    results = carried(client, make_case, "0000222233334444.xlsx", book)
    assert_same_everywhere(results, 2)
    # The summary rows count nothing; they may stay pending (second review, ruling 1).
    assert results["alone"][3] == {"CNY": "120.00"}
    noted = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("每日汇总", [["账号：0000999988887777"], *DAILY])])
    results = carried(client, make_case, "0000222233334444-noted.xlsx", noted)
    assert_same_everywhere(results, 2)
    # The summary rows count nothing; they may stay pending (second review, ruling 1).
    assert results["alone"][3] == {"CNY": "120.00"}


def test_b5_a_statistics_sheet_with_real_rows_stays_pending(client, make_case):
    # Rows of their own, not the detail sheet's day totals (those are summary rows, ruling 5).
    other = [["2024-01-08 09:00:00", "SYN-0004", "赵六", "收", "300.00", "CNY", "1380.00", "转账"],
             ["2024-01-09 09:00:00", "SYN-0005", "钱七", "付", "50.00", "CNY", "1330.00", "转账"]]
    book = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("资金统计", [OWN_HEAD, *other])])
    results = carried(client, make_case, "0000222233334444.xlsx", book)
    assert_same_everywhere(results, 2)
    assert results["alone"][1:3] == (2, {"transaction_valid": 2, "unknown_table": 2})
    copied = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("资金统计", [OWN_HEAD, *OWN_ROWS])])
    results = carried(client, make_case, "0000222233334444-copied.xlsx", copied)
    assert_same_everywhere(results, 2)
    assert results["alone"][1:4] == (0, {"transaction_valid": 2, table_structure_reading.SUMMARY_ROW_REASON: 2},
                                      {"CNY": "120.00"})
    lone = workbook_bytes([("流水统计", [OWN_HEAD, *OWN_ROWS])])
    results = carried(client, make_case, "0000222233334444-lone.xlsx", lone)
    assert_same_everywhere(results, 0)
    assert results["alone"][1:3] == (2, {"unknown_table": 2})
    control = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("Sheet2", [OWN_HEAD, *OWN_ROWS])])
    assert_same_everywhere(carried(client, make_case, "0000222233334444-control.xlsx", control), 4)


# M6 posting day per column ---------------------------------------------

def test_m6_a_row_without_its_transaction_time_does_not_take_the_posting_day(client, make_case):
    """P1 reads a posting-only column; a table with a transaction time column keeps it per row."""
    head = ["交易时间", "记账日期", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "摘要"]
    rows = [["2024-01-05 09:00:00", "2024-01-05", "SYN-0002", "李四", "收", "100.00", "CNY", "转账"],
            ["", "2024-01-06", "SYN-0003", "王五", "付", "20.00", "CNY", "转账"]]
    above = [["账号：0000222233334444"]]
    results = carried(client, make_case, "posted.csv", lines(*above, head, *rows))
    assert_same_everywhere(results, 1)
    booked, unresolved, _reasons, totals, flows = results["alone"]
    assert (unresolved, totals) == (1, {"CNY": "100.00"})
    assert [flow[2:4] for flow in flows] == [("100.00", "2024-01-05 09:00:00")]


# M7 row groups ---------------------------------------------------------

def group_rows(*transactions, key_heading="交易流水号"):
    """Each transaction written over two rows: time and parties, then amount and balance."""
    head = [key_heading if name == "交易流水号" else name for name in GROUP_HEAD]
    rows = []
    for time, amount, direction, balance, key in transactions:
        rows.append(["SYN-SELF", time, "", direction, "", "合成甲户", "SYN-CREDIT", "合成", key, "CNY"])
        rows.append(["", "", amount, "", balance, "", "", "", key, ""])
    return lines(head, *rows)


def test_m7_two_identical_transactions_under_one_number_are_two(client, make_case):
    payload = group_rows(*[("2025-01-03 10:12:13", "100.00", "入", "", "SYN-CLR-1")] * 2)
    results = carried(client, make_case, "twice.csv", payload)
    assert_same_everywhere(results, 2)
    assert results["alone"][1:4] == (0, {"transaction_valid": 2, table_structure_reading.ROW_GROUP_REASON: 2},
                                      {"CNY": "200.00"})


def test_m7_transactions_of_one_number_at_different_times_are_all_read(client, make_case):
    payload = group_rows(("2025-01-03 10:12:13", "100.00", "入", "1100.00", "SYN-CLR-1"),
                         ("2025-01-03 11:00:00", "20.00", "出", "1080.00", "SYN-CLR-1"))
    results = carried(client, make_case, "times.csv", payload)
    assert_same_everywhere(results, 2)
    booked, unresolved, _reasons, totals, flows = results["alone"]
    assert (unresolved, totals) == (0, {"CNY": "120.00"})
    assert sorted(flow[2:4] for flow in flows) == [("100.00", "2025-01-03 10:12:13"), ("20.00", "2025-01-03 11:00:00")]


def test_m7_rows_sharing_an_original_order_number_are_not_joined(client, make_case):
    """An original order number links a refund to a purchase; it is no row-group key (F47)."""
    payload = group_rows(("2025-01-03 10:12:13", "100.00", "入", "", "SYN-ORDER-1"), key_heading="原订单号")
    summary = preview(client, make_case(), payload)["table_summary"]
    assert (summary["accepted"], summary["currency_totals"]) == (0, {})
    assert table_structure_reading.ROW_GROUP_REASON not in summary["reason_counts"]


# L10 totals by direction -------------------------------------------------

def test_l10_a_total_line_must_sum_the_rows_of_its_own_direction(client, make_case):
    """A 付 line of 120.00 beside a 收 100.00 and a 付 20.00 is no 付 total; its balance left blank beside
    written ones, it moved nothing either (F82): it is held, never counted."""
    total = ["2024-01-07 10:02:00", "SYN-0001", "张三", "", "", "付", "120.00", "CNY", "", "本页合计"]
    results = carried(client, make_case, "mixed.csv", lines(HEAD, *ROWS, total))
    assert_same_everywhere(results, 2)
    assert results["alone"][1:4] == (1, {"transaction_valid": 2, table_structure_reading.TOTAL_PENDING_REASON: 1}, {"CNY": "120.00"})
    same_side = [["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "付", "20.00", "CNY", "", "转账"],
                 ["2024-01-06 09:00:00", "SYN-0001", "张三", "SYN-0003", "王五", "付", "30.00", "CNY", "", "转账"],
                 ["2024-01-07 09:00:00", "SYN-0001", "张三", "", "", "付", "50.00", "CNY", "", "本页合计"]]
    results = carried(client, make_case, "paid.csv", lines(HEAD, *same_side))
    assert_same_everywhere(results, 2)
    assert results["alone"][1:4] == (0, {"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1},
                                      {"CNY": "50.00"})


def test_l10_a_debit_or_credit_total_with_a_time_is_counted_only_where_it_is_not_the_sum(client, make_case):
    """借方合计 and 贷方合计 state a total like 合计 (F82): the sum of the rows above is not a payment, another amount
    under its own clock and with no balance to ask is counted and marked as before (X23)."""
    for word in ("借方合计", "贷方合计"):
        for amount, accepted, currencies in (("50.00", 2, {"CNY": "50.00"}), ("51.00", 3, {"CNY": "101.00"})):
            rows = [["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "付", "20.00", "CNY", "", "转账"],
                    ["2024-01-06 09:00:00", "SYN-0001", "张三", "SYN-0003", "王五", "付", "30.00", "CNY", "", "转账"],
                    ["2024-01-07 09:00:00", "SYN-0001", "张三", "", "", "付", amount, "CNY", "", word]]
            results = carried(client, make_case, f"{word}{accepted}.csv", lines(HEAD, *rows))
            assert_same_everywhere(results, accepted)
            assert results["alone"][3] == currencies, word


# B4 sessions saved before the structure reading ------------------------

def former_ready(client, database, case, filename, payload, carrier):
    """A ready preview whose saved session predates the structure reading."""
    if carrier == "zip":
        import zipfile
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as target:
            target.writestr(filename, payload)
        filename, payload = "carrier.zip", zipped.getvalue()
    view = preview(client, case, payload, filename)
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    assert stored["_readings"].pop(table_structure_reading.RECEIPT_KEY) == table_structure_reading.VERSION
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    return view


def renamed(column, name):
    head = list(STANDARD)
    head[column] = name
    return lines(head, *STANDARD_ROWS)


@pytest.mark.parametrize("carrier", ["alone", "zip"])
def test_b4_a_former_session_the_reading_reads_otherwise_needs_a_new_preview(client, database, make_case, carrier):
    payment = lines(["支付账号", "卡号", "交易时间", "交易金额", "收付标志", "交易流水号", "交易币种", "商户名称", "对方账号"],
                    ["SYN-WALLET-1", "SYN-CARD", "2025-01-03 10:12:13", "100.10", "入", "SYN-CLR-1", "CNY", "合成甲户", "SYN-CREDIT"],
                    ["SYN-WALLET-2", "SYN-CARD", "2025-01-03 11:23:24", "25.45", "出", "SYN-CLR-2", "CNY", "合成乙户", "SYN-DEBIT"])
    for filename, payload in (("posted.csv", renamed(0, "记账日期")), ("synonym.csv", renamed(1, "主账号")),
                              ("payment.csv", payment)):
        case = make_case(f"{carrier} {filename}")
        view = former_ready(client, database, case, filename, payload, carrier)
        assert view["stats"]["ok"] >= 2, (filename, view["stats"])
        job = complete(client, case, view)
        assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", table_structure_reading.REPREVIEW, True), (
            filename, job)
        assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0, filename


@pytest.mark.parametrize("carrier", ["alone", "zip"])
def test_b4_a_former_session_read_alike_by_both_readings_commits(client, database, make_case, carrier):
    case = make_case()
    view = former_ready(client, database, case, "plain.csv", lines(STANDARD, *STANDARD_ROWS), carrier)
    job = complete(client, case, view)
    assert (job["stage"], job["result"]["ok"]) == ("done", 3), job


# The reading recorded with each committed source ------------------------

def test_a_committed_source_records_its_reading_through_a_package_round_trip(client, database, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *ROWS))
    job = complete(client, case, view)
    # Each reading the session used is recorded: the cell reading and the amount-sign reading share
    # the readings layer, and the duplicate reading of a table source is recorded beside them (review of
    # 8fd8bad, L3, on ft-cx1).
    from app.services import import_posting_overlap
    expected = {table_structure_reading.RECEIPT_KEY: table_structure_reading.POLICY,
                table_import.CELL_READING_RECEIPT_KEY: table_import.cell_reading_policy(table_import.CELL_READING_VERSION),
                "posting_identity": import_posting_overlap.POSTING_IDENTITY_READING,
                "amount_sign": "amount-sign-reading-v35",
                # The balance column was read by the balance reading (T3).
                table_import.BALANCE_READING_RECEIPT_KEY: table_import.BALANCE_READING,
                "unit_statement": "unit-statement-reading-v11"}
    assert job["stage"] == "done" and job["result"]["readings"] == expected, job
    page = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records").json()
    assert page["readings"] == expected
    # The session expiring leaves the source's own record.
    database.x("delete from import_sessions where import_id=?", [view["import_id"]])
    assert client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records").json()["readings"] == expected
    archive = client.get(f"/api/cases/{case}/export").content
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", archive)})
    assert restored.status_code == 200, restored.text
    restored_case = restored.json()["case_id"]
    [source] = database.q("select source_id, readings_json from import_sources where case_id=?", [restored_case])
    assert json.loads(source["readings_json"]) == expected
    page = client.get(f"/api/v1/cases/{restored_case}/imports/{source['source_id']}/records").json()
    assert page["readings"] == expected and page["total"] == 2



# X23 ruling: an uncounted total row stays visible -----------------------

X23_HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "摘要"]
X23_ROWS = [["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "24.50", "CNY", "SYN-01", "合成消费甲"],
            ["2026-01-05 10:01:00", "SYN-SRC", "SYN-DST", "出", "15.50", "CNY", "SYN-02", "合成消费乙"]]


def test_x23_an_uncounted_total_row_says_why_on_its_record(client, make_case):
    case = make_case()
    total = ["2026-01-05 10:02:00", "SYN-SRC", "", "出", "40.00", "CNY", "", "本页合计"]
    view = preview(client, case, lines(X23_HEAD, *X23_ROWS, total))
    _job, _flows, stats = committed(client, case, view)
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "40.00"}]
    record = records(client, case, view)[2]
    assert (record["source_row"], record["disposition"], record["reason_code"]) == (
        4, "non_transaction", table_structure_reading.TOTAL_REASON)
    assert record["details"]["reason"] == "合计行，未计入：摘要写明「本页合计」，金额等于本页收付为「出」的各行之和（40.00）"
    # sum_basis: the total agreed with the counted rows as booked (absolute amount, S0 direction).
    assert basis(record)["total_row"] == {"direction": "出", "currency": "CNY", "word_column": 8,
                                          "columns": [{"column": 5, "stated": "40.00", "rows_sum": "40.00"}],
                                          "sum_basis": "booked"}
    assert "total_check" not in basis(record)


def test_x23_only_a_stated_total_with_a_direction_is_left_out(client, make_case):
    """总计 and 累计 rows, and a total row without a direction, with a time are not left out."""
    for word, direction, booked in (("总计", "出", 3), ("累计", "出", 3), ("本页合计", "", 2)):
        total = ["2026-01-05 10:02:00", "SYN-SRC", "", direction, "40.00", "CNY", "", word]
        summary = preview(client, make_case(word + direction), lines(X23_HEAD, *X23_ROWS, total))["table_summary"]
        assert summary["accepted"] == booked, (word, direction, summary["reason_counts"])
        assert table_structure_reading.TOTAL_REASON not in summary["reason_counts"], word


def rewritten_meta(archive, **changes):
    """The package with its meta.json fields changed (None removes a field)."""
    import zipfile
    source, target = zipfile.ZipFile(io.BytesIO(archive)), io.BytesIO()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "meta.json":
                meta = json.loads(data)
                for key, value in changes.items():
                    meta.pop(key, None) if value is None else meta.__setitem__(key, value)
                data = json.dumps(meta).encode()
            out.writestr(item.filename, data)
    return target.getvalue()


def package_meta(archive):
    import zipfile
    return json.loads(zipfile.ZipFile(io.BytesIO(archive)).read("meta.json"))


def test_a_package_carrying_source_readings_is_format_10_and_older_ones_restore(client, database, make_case):
    case = make_case()
    complete(client, case, preview(client, case, lines(HEAD, *ROWS)))
    archive = client.get(f"/api/cases/{case}/export").content
    meta = package_meta(archive)
    assert (*uncelled(meta), meta["base_format"]) == (case_packages.READINGS_FORMAT, ["readings"], 6), meta
    # Without the readings column the same case exports its former format and
    # restores sources that record no reading.
    former = make_case("former")
    complete(client, former, preview(client, former, lines(HEAD, *ROWS)))
    database.x("update import_sources set readings_json=null where case_id=?", [former])
    database.x("delete from import_identity_cells where case_id=?", [former])
    old_archive = client.get(f"/api/cases/{former}/export").content
    assert package_meta(old_archive)["format"] == 6 and "base_format" not in package_meta(old_archive)
    restored = client.post("/api/cases/import", files={"file": ("old.fundcase", old_archive)})
    assert restored.status_code == 200, restored.text
    assert [row["readings_json"] for row in database.q(
        "select readings_json from import_sources where case_id=?", [restored.json()["case_id"]])] == [None]
    # The column and the format go together; a newer format is named as such.
    for payload, message in ((rewritten_meta(without_cells(archive), format=6, base_format=None, layers=None), "来源读法列须随读法层声明提供"),
                             (rewritten_meta(old_archive, format=10, base_format=6, layers=["readings"]),
                              "来源读法列须随读法层声明提供"),
                             (rewritten_meta(old_archive, format=10, base_format=6), "格式 10 须声明所带的层"),
                             (rewritten_meta(archive, format=LATEST_FORMAT + 1), "案件包版本较新，请升级")):
        refused = client.post("/api/cases/import", files={"file": ("tampered.fundcase", payload)})
        assert refused.status_code == 400 and message in refused.text, refused.text


# Second review ----------------------------------------------------------

def test_r2_a_transaction_sheet_is_never_auxiliary_by_its_name(client, make_case):
    """Ruling 1: a recognised transaction header with dated amounts is never a summary by name."""
    head = ["交易时间", "本方账号", "收入", "支出", "余额", "摘要"]
    rows = [["2024-01-05 09:00:00", "SYN-0001", "100.00", "", "1100.00", "转账"],
            ["2024-01-06 09:00:00", "SYN-0001", "", "20.00", "1080.00", "转账"]]
    for title in ("交易明细报表", "资金汇总", "收支统计"):
        results = carried(client, make_case, f"{title}.xlsx", workbook_bytes([(title, [head, *rows])]))
        assert_same_everywhere(results, 2)
        assert results["alone"][1:4] == (0, {"transaction_valid": 2}, {"CNY": "120.00"}), title


def test_r2_phone_numbers_timestamps_and_old_id_numbers_in_a_name_are_no_account(client, make_case):
    """Ruling 2: 12-25 digits; no mobile number, 2000-2100 Unix time or 15-digit ID number is selected."""
    for name in ("张三_13800138000.csv", "export_1704418200.csv", "export_1704418200123.csv", "张三_110101900101123.csv"):
        summary = preview(client, make_case(name), lines(OWN_HEAD, *OWN_ROWS), name)["table_summary"]
        assert (summary["accepted"], summary["currency_totals"]) == (0, {}), (name, summary["reason_counts"])


def test_r2_a_former_session_differing_only_in_its_balance_needs_a_new_preview(client, database, make_case):
    """Item 4: every written field is compared, the balance included (联机余额)."""
    for carrier in ("alone", "zip"):
        case = make_case(carrier)
        head = list(STANDARD) + ["联机余额"]
        rows = [row + [balance] for row, balance in zip(STANDARD_ROWS, ("1100.00", "1080.00", "1050.00"))]
        view = former_ready(client, database, case, "balance.csv", lines(head, *rows), carrier)
        job = complete(client, case, view)
        assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW), (carrier, job)
        assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


@pytest.mark.parametrize(("pending", "code"), [
    ((table_structure_reading.RECEIPT_KEY,), table_structure_reading.REPREVIEW),
    ((table_structure_reading.RECEIPT_KEY, "cell_reading"), "reading_repreview"),
], ids=["structure", "structure-and-cell"])
def test_r2_a_former_session_the_reading_cannot_parse_needs_a_new_preview(client, database, make_case, monkeypatch,
                                                                          pending, code):
    """Item 5: a former table-v158 session whose endpoint scope this reading reads otherwise is refused as 409.

    The former reading took the closing print-time line as endpoint evidence
    and pinned table-v158; this reading no longer does. Review of 26da7f0
    (low 2): which of several pending readings fails cannot be told, so a
    session from before both is refused as reading_repreview naming them.
    """
    from contextlib import contextmanager
    current = table_structure_reading.reading

    @contextmanager
    def former(enabled, source_name="", fixed=None, days=False, *, reversal_spelling=None):
        with current(False, source_name, reversal_spelling=False):
            yield

    case = make_case()
    with monkeypatch.context() as patch:
        patch.setattr(table_structure_reading, "reading", former)
        view = preview(client, case, lines(CARD_HEAD, *CARD_ROWS, ["打印时间：2024-02-01 10:00:00"]))
    assert view["table_summary"]["profile"] == table_import.TYPED_ENDPOINT_PROFILE
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    for name in pending:
        stored["_readings"].pop(name)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    response = client.post(base + "/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
                                                   "ready_revision": view["layout_review"]["revision"]})
    assert response.status_code == 200, response.text
    from test_reported_endpoint_refresh import poll
    job = poll(client, case, view["import_id"])
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", code, True), job
    if len(pending) > 1:
        assert "单元格读法" in job["error"] and "表格结构读法" in job["error"]
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


def test_r2_a_total_word_in_the_first_or_another_text_column_is_judged_alike(client, make_case):
    """Items 6 and 9: 本页合计 in the first column or in 交易类型 is the same total row."""
    head = ["摘要", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号"]
    rows = [["合成消费甲", "2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "24.50", "CNY", "SYN-01"],
            ["合成消费乙", "2026-01-05 10:01:00", "SYN-SRC", "SYN-DST", "出", "15.50", "CNY", "SYN-02"],
            ["本页合计", "2026-01-05 10:02:00", "SYN-SRC", "", "出", "40.00", "CNY", ""]]
    results = carried(client, make_case, "first.csv", lines(head, *rows))
    assert_same_everywhere(results, 2)
    assert results["alone"][2:4] == ({"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1}, {"CNY": "40.00"})
    typed = ["交易类型", *X23_HEAD]
    rows = [["消费", *X23_ROWS[0]], ["消费", *X23_ROWS[1]],
            ["本页合计", "2026-01-05 10:02:00", "SYN-SRC", "", "出", "40.00", "CNY", "", ""],
            ["消费", "2026-01-05 10:03:00", "SYN-SRC", "", "出", "9.00", "CNY", "", "本页合计说明"]]
    results = carried(client, make_case, "typed.csv", lines(typed, *rows))
    # A long text merely containing the word is no total: that row is a payment.
    assert_same_everywhere(results, 3)
    assert results["alone"][2:4] == ({"transaction_valid": 3, table_structure_reading.TOTAL_REASON: 1}, {"CNY": "49.00"})
    # The reason names the column that states the total (third review, item 6).
    case = make_case("typed reason")
    view = preview(client, case, lines(typed, *rows))
    committed(client, case, view)
    total = records(client, case, view)[2]
    assert total["source_row"] == 4 and total["details"]["reason"].startswith("合计行，未计入：交易类型写明「本页合计」"), total


def test_r2_a_total_line_without_a_time_or_direction_is_checked_not_pending(client, make_case):
    """Item 7 (X24): a dateless, directionless total line is checked against the rows and recorded."""
    for total, check in (("120.00", None), ("130.00", [{"column": 7, "stated": "130.00", "computed": "120.00", "currency": "CNY"}])):
        case = make_case(total)
        view = preview(client, case, lines(HEAD, *ROWS, ["", "", "", "", "", "", total, "", "", "本页合计"]))
        summary = view["table_summary"]
        assert (summary["accepted"], summary["unresolved"]) == (2, 0), summary["reason_counts"]
        assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.TOTAL_REASON: 1}
        committed(client, case, view)
        record = records(client, case, view)[2]
        assert (record["disposition"], record["reason_code"]) == ("non_transaction", table_structure_reading.TOTAL_REASON)
        assert basis(record).get("total_check") == check, total


def test_r2_each_declared_layer_is_checked_on_its_own(client, make_case):
    """A package declares its layers; each brings its own tables or column, at or above its format number."""
    case = make_case()
    complete(client, case, preview(client, case, lines(HEAD, *ROWS)))
    archive = without_cells(client.get(f"/api/cases/{case}/export").content)
    for payload, message in ((rewritten_meta(archive, layers=["readings", "synthetic"]), "案件包声明的层无效或高于其格式号"),
                             (rewritten_meta(archive, format=9), "案件包声明的层无效或高于其格式号"),
                             (rewritten_meta(archive, base_format=None), "格式 10 缺少有效的基础格式"),
                             (rewritten_meta(archive, layers=["mirror", "readings"]), "同笔认定层的两张表须随声明成对提供"),
                             (rewritten_meta(archive, layers=["same_side", "readings"]), "同侧待核层的数据须随声明提供"),
                             (rewritten_meta(archive, format=LATEST_FORMAT + 1), "案件包版本较新，请升级")):
        refused = client.post("/api/cases/import", files={"file": ("tampered.fundcase", payload)})
        assert refused.status_code == 400 and message in refused.text, refused.text


# Third review ------------------------------------------------------------

def test_r3_a_summary_row_equal_to_the_details_day_total_is_a_visible_summary_row(client, make_case):
    """Ruling 5: a 每日汇总 row equal to the detail sheet's same day, side and currency sum is not counted."""
    book = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("每日汇总", DAILY)])
    results = carried(client, make_case, "0000222233334444.xlsx", book, carriers=WORKBOOK_CARRIERS)
    assert_same_everywhere(results, 2)
    assert results["alone"][1:4] == (0, {"transaction_valid": 2, table_structure_reading.SUMMARY_ROW_REASON: 2},
                                      {"CNY": "120.00"})
    case = make_case("visible")
    view = preview(client, case, book, "0000222233334444.xlsx")
    committed(client, case, view)
    summary_rows = [record for record in records(client, case, view)
                    if record["reason_code"] == table_structure_reading.SUMMARY_ROW_REASON]
    assert [record["disposition"] for record in summary_rows] == ["non_transaction"] * 2
    assert summary_rows[0]["details"]["reason"] == (
        "汇总行，未计入：金额等于同一工作簿明细表当天同方向同币种各行之和（2024-01-05 收入 CNY 100.00（明细 1 行））")
    assert basis(summary_rows[1])["summary_row"] == [
        {"day": "2024-01-06", "side": "out", "currency": "CNY", "amount": "20.00", "detail_rows": 1}]


def test_r3_a_summary_row_that_differs_from_the_details_stays_pending(client, make_case):
    daily = [DAILY[0], ["2024-01-05", "90.00", ""], DAILY[2]]
    book = workbook_bytes([("明细", [OWN_HEAD, *OWN_ROWS]), ("每日汇总", daily)])
    results = carried(client, make_case, "0000222233334444.xlsx", book, carriers=WORKBOOK_CARRIERS)
    assert_same_everywhere(results, 2)
    assert results["alone"][1:4] == (1, {"transaction_valid": 2, table_structure_reading.SUMMARY_ROW_REASON: 1,
                                         "unknown_table": 1}, {"CNY": "120.00"})


FIXTURES = Path(__file__).parent / "fixtures" / "packages"


@pytest.mark.parametrize("name,flows", [("format6", 2), ("format8", 2), ("format9", 2)])
def test_r3_packages_written_by_the_former_exporter_restore_unchanged(client, database, name, flows):
    """Format 6, 8 and 9 packages written by main 0fde171's exporter (scripts/package_format_compat.py)."""
    content = (FIXTURES / f"{name}.package.zip").read_bytes()
    assert package_meta(content)["format"] == int(name[-1])
    restored = client.post("/api/cases/import", files={"file": (f"{name}.fundcase", content)})
    assert restored.status_code == 200, restored.text
    case = restored.json()["case_id"]
    assert client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["total"] == flows
    tables = {"format8": "mirror_decisions", "format9": "same_side_decisions"}
    if name in tables:
        assert database.q(f"select count(*) n from {tables[name]} where case_id=?", [case])[0]["n"] >= 1
    assert database.q("select count(*) n from import_sources where case_id=? and readings_json is not null", [case])[0]["n"] == 0


@pytest.mark.parametrize("name,changes,message", [
    ("format6", {"layers": ["readings"]}, "案件包声明的层无效或高于其格式号"),
    ("format6", {"layers": []}, "格式 6 不能声明层"),
    ("format8", {"layers": ["same_side"]}, "案件包声明的层无效或高于其格式号"),
    ("format8", {"layers": ["mirror", "same_side"]}, "案件包声明的层无效或高于其格式号"),
    ("format9", {"layers": ["mirror"]}, "格式 9 声明的层与其格式号不符"),
    ("format9", {"layers": [["same_side"]]}, "案件包声明的层无效或高于其格式号"),
    ("format9", {"layers": [{}]}, "案件包声明的层无效或高于其格式号"),
    ("format8", {"base_format": 9}, "格式 8 缺少有效的基础格式"),
    ("format8", {"format": 10}, "格式 10 须声明所带的层"),
    ("format8", {"format": 10, "layers": []}, "格式 10 须声明所带的层"),
    ("format6", {"format": 10, "base_format": 6, "layers": ["readings"]}, "来源读法列须随读法层声明提供"),
    ("format9", {"format": LATEST_FORMAT + 1}, "案件包版本较新，请升级"),
])
def test_r3_tampered_former_packages_are_refused(client, name, changes, message):
    content = rewritten_meta((FIXTURES / f"{name}.package.zip").read_bytes(), **changes)
    refused = client.post("/api/cases/import", files={"file": (f"{name}.fundcase", content)})
    assert refused.status_code == 400 and message in refused.text, refused.text


@pytest.mark.parametrize("name,layers", [("format8", ["mirror"]), ("format9", ["same_side"])])
def test_r3_a_former_package_may_write_exactly_its_implied_layers(client, name, layers):
    content = rewritten_meta((FIXTURES / f"{name}.package.zip").read_bytes(), layers=layers)
    restored = client.post("/api/cases/import", files={"file": (f"{name}.fundcase", content)})
    assert restored.status_code == 200, restored.text


# v6 (H1): an account and a card both stated above the header.
def test_an_account_and_a_card_above_the_header_are_the_owner_and_its_card(client, make_case):
    content = lines(["账号：6230000000000101"], ["卡号：6222000011112223"], HEAD[:1] + HEAD[3:], *(
        row[:1] + row[3:] for row in ROWS))
    case = make_case()
    view = preview(client, case, content)
    assert view["table_summary"]["reason_counts"] == {"preamble": 2, "transaction_valid": 2}
    _job, flows, _stats = committed(client, case, view)
    # The account keys every row; the card is kept beside it as the own card.
    assert {row["self_account"] for row in flows} == {"6230000000000101"}
    assert {row["self_display_account"] for row in flows} == {"6222000011112223"}
    # Both numbers are registered as the own cells, stated above the header.
    from app import db
    cells = db.q_raw("""select account_value,card_value,key_from from import_identity_cells
                        where case_id=? and side='self'""", [case])
    assert {(row["account_value"], row["card_value"], row["key_from"]) for row in cells} == {
        ("6230000000000101", "6222000011112223", "above_header")}


@pytest.mark.parametrize("above", [
    [["账号：6230000000000101"], ["账号：6230000000000202"]],          # two accounts
    [["账号：6230000000000101"], ["卡号：6222****11112223"]],          # a masked card
    [["账号/卡号：6230000000000101"], ["卡号：6222000011112223"]],      # a joined label beside a card
    [["查询账号：6230000000000101"], ["查询卡号：6222000011112223"]],    # query conditions
    [["卡号：6222000011112223"], ["卡号：6217000011112222"]],            # two cards
])
def test_other_numbers_above_the_header_leave_the_owner_for_selection(client, make_case, above):
    content = lines(*above, HEAD[:1] + HEAD[3:], *(row[:1] + row[3:] for row in ROWS))
    view = preview(client, make_case(str(above)), content)
    assert view["table_summary"]["accepted"] == 0


def test_a_counterparty_card_above_the_header_is_never_the_own_card(client, make_case):
    content = lines(["账号：6230000000000101"], ["对方卡号：6222000011112223"], HEAD[:1] + HEAD[3:], *(
        row[:1] + row[3:] for row in ROWS))
    case = make_case()
    view = preview(client, case, content)
    _job, flows, _stats = committed(client, case, view)
    assert {row["self_account"] for row in flows} == {"6230000000000101"}
    assert "6222000011112223" not in {row["self_display_account"] for row in flows}


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
def test_every_carrier_reads_the_units_of_a_later_table_alike(client, make_case, suffix):
    """A container lets its rows go as they are read, but keeps each header: the 万元 below the second one was
    booked as yuan in an archive and in a folder."""
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额"]
    rows = [[*head, ""], ["2026-01-05 10:00:00", "SYN-OWN-1", "SYN-PEER-1", "进", "100.00", "100.00", ""],
            [*head, "单位"], ["2026-01-06 10:00:00", "SYN-OWN-2", "SYN-PEER-1", "进", "50.00", "50.00", "万元"],
            ["2026-01-07 10:00:00", "SYN-OWN-2", "SYN-PEER-1", "出", "5.00", "45.00", "万元"]]
    if suffix == "csv":
        text = io.StringIO()
        csv.writer(text).writerows(rows)
        payload = text.getvalue().encode()
    else:
        payload = workbook_bytes([("Synthetic", rows)])
    for carrier, (*_rest, flows) in carried(client, make_case, "units." + suffix, payload).items():
        assert sorted(float(flow[2]) for flow in flows) == [100, 50000, 500000], carrier
