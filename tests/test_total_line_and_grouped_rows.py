"""External review of the structure reading (main 8d51757): totals, grouped rows, own account.

Each case is a synthetic table checked on every carrier (alone, ZIP and
directory for CSV; alone and directory for a workbook). Expected values are
counted by hand in the comments. They failed on main 8d51757 and pass with
table-structure-reading-v2 (F75).
"""
import json
import io

from openpyxl import Workbook
import pytest

from app import case_packages, table_structure_reading
from test_table_structure_reading import WORKBOOK_CARRIERS, carried, committed, lines, preview, records

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "交易流水号", "摘要"]


def row(minute, counter, direction, amount, currency, number, summary):
    return [f"2026-01-05 10:0{minute}:00", "SYN-SRC", counter, direction, amount, currency, number, summary]


SPENT = [row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲"),
         row(1, "SYN-DST", "出", "2.81", "USD", "SYN-02", "合成消费乙")]


def money(results):
    """(booked, unresolved, reasons, totals) alone, after checking every carrier agrees."""
    first = results["alone"]
    assert all(result == first for result in results.values()), results
    return first[:4]


def test_1a_a_total_line_sums_its_own_currency(client, make_case):
    # 出 14.37 CNY and 出 2.81 USD; 本页合计 出 14.37 CNY equals the CNY 出 rows: not counted.
    payload = lines(HEAD, *SPENT, row(2, "", "出", "14.37", "CNY", "", "本页合计"))
    assert money(carried(client, make_case, "1a.csv", payload)) == (
        2, 0, {"transaction_valid": 2, "total_line": 1}, {"CNY": "14.37", "USD": "2.81"})


def database_rows(client, case, query):
    from app import db
    return db.q(query, [case])


def test_1b_a_total_matching_no_currency_is_a_payment(client, make_case):
    # 本页合计 出 17.18 CNY matches no CNY sum (14.37): a payment, 3 flows, CNY 14.37 + 17.18 = 31.55.
    payload = lines(HEAD, *SPENT, row(2, "", "出", "17.18", "CNY", "", "本页合计"))
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "1b.csv", payload))
    assert (booked, totals) == (3, {"CNY": "31.55", "USD": "2.81"})
    # Counted, and marked: the receipt counts the question, the record names it.
    case = make_case("marked")
    view = preview(client, case, payload)
    assert view["table_summary"]["question_counts"] == {table_structure_reading.TOTAL_QUESTION_FIELD: 1}
    committed(client, case, view)
    total = records(client, case, view)[2]
    assert total["disposition"] == "imported"
    assert json.loads(total["details"][table_structure_reading.TOTAL_QUESTION_FIELD]) == {
        "code": "total_mismatch_counted", "column": 5, "stated": "17.18", "currency": "CNY", "direction": "out",
        "computed": "14.37"}
    # The mark survives a case package round trip.
    restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
    query = "select source_row, details_json from import_records where case_id=? and source_row=4"
    assert [json.loads(row["details_json"]).get(table_structure_reading.TOTAL_QUESTION_FIELD)
            for row in database_rows(client, restored, query)] == [total["details"][table_structure_reading.TOTAL_QUESTION_FIELD]]


def test_1c_a_dateless_total_is_checked_within_its_currency(client, make_case):
    # A dateless 本页合计 of 14.37 CNY equals the CNY rows: no difference is recorded.
    payload = lines(HEAD, *SPENT, ["", "", "", "", "14.37", "CNY", "", "本页合计"])
    case = make_case()
    view = preview(client, case, payload)
    committed(client, case, view)
    total = records(client, case, view)[2]
    assert total["reason_code"] == "total_line"
    assert "total_check" not in json.loads(total["details"]["table_structure_basis"])
    # Without its currency on a page of two, it gives no match: each currency's sum is recorded.
    payload = lines(HEAD, *SPENT, ["", "", "", "", "14.37", "", "", "本页合计"])
    case = make_case("unclear")
    view = preview(client, case, payload)
    committed(client, case, view)
    total = records(client, case, view)[2]
    assert json.loads(total["details"]["table_structure_basis"])["total_check"] == [
        {"column": 5, "stated": "14.37", "computed_by_currency": {"CNY": "14.37", "USD": "2.81"}}]


def test_2_a_total_sums_one_normalised_direction(client, make_case):
    # 出 14.37 and 付 2.81 are both payments; 出 本页合计 17.18 equals them: 2 flows, CNY 17.18.
    payload = lines(HEAD, row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "SYN-DST", "付", "2.81", "CNY", "SYN-02", "合成消费乙"),
                    row(2, "", "出", "17.18", "CNY", "", "本页合计"))
    assert money(carried(client, make_case, "2.csv", payload)) == (
        2, 0, {"transaction_valid": 2, "total_line": 1}, {"CNY": "17.18"})


STATUS = HEAD + ["交易状态"]


def test_3a_a_failed_row_is_not_in_the_total(client, make_case):
    # 14.37 失败 (not counted), 2.81 成功; 本页合计 2.81 成功 equals the counted rows: 1 flow 2.81.
    payload = lines(STATUS, row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲") + ["失败"],
                    row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙") + ["成功"],
                    row(2, "", "出", "2.81", "CNY", "", "本页合计") + ["成功"])
    assert money(carried(client, make_case, "3a.csv", payload)) == (
        1, 0, {"failed_transaction": 1, "transaction_valid": 1, "total_line": 1}, {"CNY": "2.81"})


def test_3b_a_total_including_a_failed_row_is_a_payment(client, make_case):
    # 本页合计 17.18 成功 counts the failed 14.37: it matches no counted sum, so it is a payment (2.81 + 17.18 = 19.99).
    payload = lines(STATUS, row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲") + ["失败"],
                    row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙") + ["成功"],
                    row(2, "", "出", "17.18", "CNY", "", "本页合计") + ["成功"])
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "3b.csv", payload))
    assert (booked, totals) == (2, {"CNY": "19.99"})
    case = make_case("marked")
    view = preview(client, case, payload)
    committed(client, case, view)
    question = json.loads(records(client, case, view)[2]["details"][table_structure_reading.TOTAL_QUESTION_FIELD])
    assert (question["stated"], question["computed"]) == ("17.18", "2.81")


GROUP = ["客户账号", "交易时间", "收付标志", "对方户名", "对方账号", "交易金额", "交易流水号", "交易币种"]
GROUP_ROWS = [["SYN-SELF", "2025-01-03 10:12:13", "出", "合成甲户", "SYN-CP", None, "SYN-G1", None],
              [None, None, None, None, None, "3.19", None, None],
              [None, None, None, None, None, None, None, "USD"]]


def grouped_workbook():
    book = Workbook()
    sheet = book.active
    sheet.append(GROUP)
    for values in GROUP_ROWS:
        sheet.append(values)
    sheet.merge_cells("G2:G4")
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_4a_a_merged_group_takes_the_currency_of_its_third_row(client, make_case):
    # G2:G4 merge one number over three rows: time and parties, 3.19, USD: one flow USD 3.19, nothing pending.
    results = carried(client, make_case, "grouped.xlsx", grouped_workbook(), carriers=WORKBOOK_CARRIERS)
    assert money(results) == (1, 0, {"transaction_valid": 1, "row_group_part": 2}, {"USD": "3.19"})


def test_4b_an_unmerged_repeated_number_never_books_the_first_part_as_cny(client, make_case):
    # The same number written on each row, no merge: the currency row cannot bind, so nothing is booked as CNY.
    payload = lines(GROUP, *([cell or "" for cell in values[:6]] + ["SYN-G1"] + [values[7] or ""] for values in GROUP_ROWS))
    booked, unresolved, reasons, totals = money(carried(client, make_case, "grouped.csv", payload))
    # Each row stays pending for what it misses; nothing is booked.
    assert (booked, unresolved, totals) == (0, 3, {})
    assert set(reasons) <= {"missing_amount", "missing_time"}, reasons


OWN = ["账号：6222000011112222"]
ABOVE = ["交易时间", "交易金额", "收付标志", "对方户名", "对方账号", "交易流水号", "交易币种"]


def test_5_an_own_account_above_the_header_serves_a_row_group(client, make_case):
    # The account above the header is every row's own account; R3 (time, 出, party, USD) and R4 (3.19)
    # under one number read as one flow USD 3.19.
    payload = lines(OWN, ABOVE, ["2025-01-03 10:12:13", "", "出", "合成甲户", "SYN-CP", "SYN-G1", "USD"],
                    ["", "3.19", "", "", "", "SYN-G1", ""])
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "above.csv", payload))
    assert (booked, unresolved, totals) == (1, 0, {"USD": "3.19"})


REPRINT = ["交易时间", "对方账号", "收付标志", "交易金额", "币种"]


def test_6_a_reprinted_header_keeps_the_own_account_above(client, make_case):
    # The same header printed again on the next page continues the statement: 2 flows, CNY 14.37 and USD 2.81.
    payload = lines(OWN, REPRINT, ["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"],
                    REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"])
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "reprint.csv", payload))
    assert (booked, unresolved, totals) == (2, 0, {"CNY": "14.37", "USD": "2.81"})


# Controls --------------------------------------------------------------

def test_a_one_currency_total_without_its_currency_still_matches(client, make_case):
    # One currency on the page: a dateless 本页合计 17.18 without a currency is checked against CNY 17.18.
    payload = lines(HEAD, row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "SYN-DST", "付", "2.81", "CNY", "SYN-02", "合成消费乙"),
                    ["", "", "", "", "17.18", "", "", "本页合计"])
    case = make_case()
    view = preview(client, case, payload)
    committed(client, case, view)
    total = records(client, case, view)[2]
    assert total["reason_code"] == "total_line"
    assert "total_check" not in json.loads(total["details"]["table_structure_basis"])


def test_two_statements_in_either_order_read_alike(client, make_case):
    reprint = lines(OWN, REPRINT, ["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"],
                    REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"])
    grouped = lines(OWN, ABOVE, ["2025-01-05 10:12:13", "", "出", "合成甲户", "SYN-CP", "SYN-G1", "USD"],
                    ["", "3.19", "", "", "", "SYN-G1", ""])
    outcomes = []
    for order in ((("reprint.csv", reprint), ("above.csv", grouped)), (("above.csv", grouped), ("reprint.csv", reprint))):
        case = make_case(order[0][0])
        for name, payload in order:
            committed(client, case, preview(client, case, payload, name))
        stats = client.get(f"/api/v1/cases/{case}/stats").json()
        outcomes.append((stats["flows"], stats["amount_totals"]))
    assert outcomes[0] == outcomes[1] == (3, [{"currency": "CNY", "amount": "14.37"},
                                              {"currency": "USD", "amount": "6.00"}])


def test_a_ready_session_of_the_first_reading_version_needs_a_new_preview(client, database, make_case):
    """F75 changes what the reading reads: a v1 ready session is previewed again, never committed as v2."""
    from test_feedback_import_api import complete
    case = make_case()
    view = preview(client, case, lines(HEAD, *SPENT, row(2, "", "出", "14.37", "CNY", "", "本页合计")))
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    assert stored[table_structure_reading.SESSION_KEY] == table_structure_reading.VERSION == 2
    stored[table_structure_reading.SESSION_KEY] = 1
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW), job
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
