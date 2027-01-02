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

from app import case_packages, table_amount_sign, table_import, table_structure_reading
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
        "code": "total_mismatch_counted", "columns": [
            {"column": 5, "stated": "17.18", "currency": "CNY", "direction": "out", "computed": "14.37"}]}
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


def test_3b_a_total_including_a_failed_row_is_not_counted(client, make_case):
    # Ruling H1: 本页合计 17.18 equals every listed row (failed 14.37 + 2.81): a total, not counted; 1 flow 2.81.
    payload = lines(STATUS, row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲") + ["失败"],
                    row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙") + ["成功"],
                    row(2, "", "出", "17.18", "CNY", "", "本页合计") + ["成功"])
    assert money(carried(client, make_case, "3b.csv", payload)) == (
        1, 0, {"failed_transaction": 1, "transaction_valid": 1, "total_line": 1}, {"CNY": "2.81"})
    case = make_case("basis")
    view = preview(client, case, payload)
    committed(client, case, view)
    total = records(client, case, view)[2]
    assert json.loads(total["details"]["table_structure_basis"])["total_row"]["uncounted_rows"] == [2]
    assert total["details"]["reason"].endswith("（含未计入的第 2 行）")


@pytest.mark.parametrize("bad", ["invalid_time", "negative_amount", "invalid_currency", "failed"])
def test_h1_a_total_beside_an_uncounted_row_is_never_counted(client, make_case, bad):
    # One row not counted for its own reason, 2.81 counted, a timed 本页合计 17.18: only 2.81 is money.
    first = row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲") + ["成功"]
    if bad == "invalid_time":
        first[0] = "2026-13-45 10:00:00"
    elif bad == "negative_amount":
        first[4] = "-14.37"
    elif bad == "invalid_currency":
        first[5] = "XYZ"
    else:
        first[-1] = "失败"
    payload = lines(STATUS, first, row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙") + ["成功"],
                    row(2, "", "出", "17.18", "CNY", "", "本页合计") + ["成功"])
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"h1-{bad}.csv", payload))
    if bad == "negative_amount":
        # Since S0 (#170) a negative sign agreeing with 出 is a payment: -14.37 is counted as 14.37,
        # so both rows are money and 17.18 equals their counted sum.
        assert (booked, totals) == (2, {"CNY": "17.18"}), reasons
    elif bad == "invalid_currency":
        # The row counts in the currency its cell writes (ruling of 2026-12-24); the total still counts nowhere.
        assert (booked, totals) == (2, {"XYZ": "14.37", "CNY": "2.81"}), reasons
    else:
        assert (booked, totals) == (1, {"CNY": "2.81"}), reasons
    # 17.18 equals every listed row (14.37 + 2.81) only where the first row's amount is read as listed.
    # An amount of an unread currency may be in the total's, so it is listed too.
    assert reasons.get("total_line") == 1 and not reasons.get("total_line_pending"), reasons


@pytest.mark.parametrize("second", ["XYZ", "CNY", "USD"])
@pytest.mark.parametrize("total", ["17.18", "2.81", "99.00"])
def test_a_total_beside_a_row_of_an_unread_currency_is_never_money(client, make_case, second, total):
    payload = lines(STATUS, row(0, "000123", "出", "14.37", "XYZ", "SYN-01", "合成消费甲") + ["成功"],
                    row(1, "SYN-DST", "出", "2.81", second, "SYN-02", "合成消费乙") + ["成功"],
                    row(2, "", "出", total, second, "", "本页合计") + ["成功"])
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "open.csv", payload))
    if second == "XYZ" and total != "17.18":
        # The whole page writes one currency, so its total is judged as on a page of yuan: it agrees with no sum, and
        # the row counts and asks (F75).
        yuan = lines(STATUS, row(0, "000123", "出", "14.37", "CNY", "SYN-01", "合成消费甲") + ["成功"],
                     row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙") + ["成功"],
                     row(2, "", "出", total, "CNY", "", "本页合计") + ["成功"])
        case, other = make_case("open asked"), make_case("yuan asked")
        view, control = preview(client, case, payload), preview(client, other, yuan)
        assert view["table_summary"]["question_counts"] == control["table_summary"]["question_counts"] != {}
        assert view["table_summary"]["reason_counts"] == control["table_summary"]["reason_counts"] == reasons
        return
    assert (booked, totals) == (2, {"XYZ": "17.18"} if second == "XYZ" else {"XYZ": "14.37", second: "2.81"}), reasons
    if total == "99.00":
        assert reasons == {"transaction_valid": 2, "total_line_pending": 1}


@pytest.mark.parametrize("word", ["转账合计", "货款合计", "支出合计", "本页合计"])
@pytest.mark.parametrize("written", ["01", "XYZ"])
@pytest.mark.parametrize("version", [True, 14])
def test_a_total_that_writes_no_currency_sums_the_page_of_one_unread_currency(word, written, version):
    text = "账号：6222000000000001,户名：合成户\n交易时间,对方账号,收付标志,交易金额,余额,币种,摘要\n" + "".join(
        f"2026-01-0{day} {clock},{peer},出,{amount},{left},{code},{note}\n" for day, clock, peer, amount, left, code, note in (
            (1, "10:00:00", "6222000000009001", "14.37", "985.63", written, "转账"), (2, "10:00:00", "6222000000009001", "2.81", "982.82", written, "转账"),
            (3, "11:12:13", "", "17.18", "982.82", "", word), (4, "10:00:00", "6222000000009001", "1.00", "981.82", written, "转账")))
    plan = table_import.parse(text.encode(), suffix=".csv", _structure_reading=version, _unit_statement=3, _amount_sign=True,
                              _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True)
    assert [str(entry["amount"]) for entry in plan["rows"]] == ["14.37", "2.81", "1.00"]
    assert [record["reason_code"] for record in plan["records"] if record["reason_code"].startswith("total")] == ["total_line"]


@pytest.mark.parametrize("word, reason", [("货款合计", "transaction_valid"), ("支出合计", "total_line_pending")])
def test_one_row_of_the_same_amount_is_no_total_beside_an_unread_currency(client, make_case, word, reason):
    # 2.81 equals one CNY row only: a payment is never left out in silence.
    payload = lines(STATUS, row(0, "000123", "出", "14.37", "XYZ", "SYN-01", "合成消费甲") + ["成功"],
                    row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙") + ["成功"],
                    ["2026-01-05 10:05:09", "SYN-SRC", "", "出", "2.81", "CNY", "", word, "成功"])
    case = make_case("one row")
    view = preview(client, case, payload)
    committed(client, case, view)
    assert records(client, case, view)[2]["reason_code"] == reason


def test_s0_a_negative_payment_sums_as_its_absolute_amount(client, make_case):
    # -14.37 and -2.81 written 出 are payments of 14.37 and 2.81 (S0, #170): 本页合计 17.18 is their sum.
    payload = lines(HEAD, row(0, "000123", "出", "-14.37", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "SYN-DST", "出", "-2.81", "CNY", "SYN-02", "合成消费乙"),
                    row(2, "", "出", "17.18", "CNY", "", "本页合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "s0-negative-out.csv", payload))
    assert (booked, totals) == (2, {"CNY": "17.18"}), reasons
    assert reasons.get("total_line") == 1 and not reasons.get("total_line_pending"), reasons


def test_s0_a_held_negative_income_never_enters_the_counted_sum(client, make_case):
    # -14.37 written 入 conflicts with its sign: S0 holds it, so only 2.81 is counted and a 本页合计
    # 17.18 (14.37 + 2.81) is no counted subtotal.
    payload = lines(HEAD, row(0, "000123", "入", "-14.37", "CNY", "SYN-01", "合成收入甲"),
                    row(1, "SYN-DST", "出", "2.81", "CNY", "SYN-02", "合成消费乙"),
                    row(2, "", "出", "17.18", "CNY", "", "本页合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "s0-negative-in.csv", payload))
    assert (booked, totals) == (1, {"CNY": "2.81"}), reasons
    assert not reasons.get("total_line"), reasons


SPLIT = ["交易时间", "本方账号", "对方账号", "存入金额", "支出金额", "币种", "交易流水号", "摘要"]


def split_row(minute, counter, income, number, summary):
    return [f"2026-01-05 10:0{minute}:00", "SYN-SRC", counter, income, "", "CNY", number, summary]


# Statements whose timed 合计 adds the amounts as written, sign included (S0 books each counted row
# by its absolute amount): the total agrees with the signed sums and is not counted (7e6b479 review).
# Expected (flows, CNY booked): each counted row's absolute amount, the total line never.
SIGNED_TOTALS = {
    # 出 -10.00 and 出 -5.00 are payments of 10 and 5; 合计 出 -15.00 is their signed sum: 2 flows, 15.00.
    "both_negative": (HEAD, [row(0, "000123", "出", "-10.00", "CNY", "SYN-01", "合成消费甲"),
                             row(1, "SYN-DST", "出", "-5.00", "CNY", "SYN-02", "合成消费乙"),
                             row(2, "", "出", "-15.00", "CNY", "", "合计")]),
    # 出 -10 and 出 5 (payments of 10 and 5); 合计 出 -5 is the signed sum.
    "mixed": (HEAD, [row(0, "000123", "出", "-10", "CNY", "SYN-01", "合成消费甲"),
                     row(1, "SYN-DST", "出", "5", "CNY", "SYN-02", "合成消费乙"),
                     row(2, "", "出", "-5", "CNY", "", "合计")]),
    # 出 10 and 出 -3 (payments of 10 and 3); 合计 出 7 is the net amount.
    "net": (HEAD, [row(0, "000123", "出", "10", "CNY", "SYN-01", "合成消费甲"),
                   row(1, "SYN-DST", "出", "-3", "CNY", "SYN-02", "合成消费乙"),
                   row(2, "", "出", "7", "CNY", "", "合计")]),
    # One number 出 10 then 出 -10, then 出 5 (3 flows, 25.00 booked); 合计 出 5 is the signed sum.
    "same_number": (HEAD, [row(0, "000123", "出", "10", "CNY", "SYN-01", "合成消费甲"),
                           row(1, "000123", "出", "-10", "CNY", "SYN-01", "合成消费甲"),
                           row(2, "SYN-DST", "出", "5", "CNY", "SYN-02", "合成消费乙"),
                           row(3, "", "出", "5", "CNY", "", "合计")]),
    # Split columns: 存入 500, 存入 -100 (booked as 100 by S0), 存入 20; 合计 存入 420 is the signed sum.
    "split": (SPLIT, [split_row(0, "000123", "500", "SYN-01", "合成收入甲"),
                      split_row(1, "SYN-DST", "-100", "SYN-02", "合成收入乙"),
                      split_row(2, "SYN-OTH", "20", "SYN-03", "合成收入丙"),
                      split_row(3, "", "420", "", "合计")]),
    # Control: 出 -10.00 and 出 -5.00, 合计 出 15.00 written as the absolute sum agrees as booked.
    "absolute": (HEAD, [row(0, "000123", "出", "-10.00", "CNY", "SYN-01", "合成消费甲"),
                        row(1, "SYN-DST", "出", "-5.00", "CNY", "SYN-02", "合成消费乙"),
                        row(2, "", "出", "15.00", "CNY", "", "合计")]),
}
SIGNED_EXPECTED = {"both_negative": (2, "15.00", "signed"), "mixed": (2, "15.00", "signed"),
                   "net": (2, "13.00", "signed"), "same_number": (3, "25.00", "signed"),
                   "split": (3, "620.00", "signed"), "absolute": (2, "15.00", "booked")}


def signed_workbook(rows):
    book = Workbook()
    for values in rows:
        book.active.append(values)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


@pytest.mark.parametrize("shape", list(SIGNED_TOTALS))
def test_s0_a_total_written_with_signs_still_closes_its_rows(client, make_case, shape):
    head, body = SIGNED_TOTALS[shape]
    count, amount, basis = SIGNED_EXPECTED[shape]
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"signed-{shape}.csv", lines(head, *body)))
    assert (booked, totals, reasons.get("total_line")) == (count, {"CNY": amount}, 1), reasons
    case = make_case(f"signed-{shape}-basis")
    view = preview(client, case, lines(head, *body))
    committed(client, case, view)
    total = records(client, case, view)[-1]
    assert total["reason_code"] == "total_line"
    assert json.loads(total["details"]["table_structure_basis"])["total_row"]["sum_basis"] == basis
    assert table_structure_reading.TOTAL_QUESTION_FIELD not in total["details"]


@pytest.mark.parametrize("shape", ["both_negative", "split"])
def test_s0_a_signed_total_closes_its_rows_in_a_workbook(client, make_case, shape):
    head, body = SIGNED_TOTALS[shape]
    count, amount, _basis = SIGNED_EXPECTED[shape]
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"signed-{shape}.xlsx",
                                                         signed_workbook([head, *body]), carriers=WORKBOOK_CARRIERS))
    assert (booked, totals, reasons.get("total_line")) == (count, {"CNY": amount}, 1), reasons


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


OWN = ["账号：0000111122223333"]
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
    assert stored["_readings"][table_structure_reading.RECEIPT_KEY] == table_structure_reading.VERSION
    stored["_readings"][table_structure_reading.RECEIPT_KEY] = 1
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", table_structure_reading.REPREVIEW), job
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


# Independent review of dd415fc --------------------------------------------

def reprint_with(middle, first=OWN):
    return lines(first, REPRINT, ["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"], middle,
                 REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"])


@pytest.mark.parametrize("middle,first", [
    (["户名：合成乙", "账号：0000999988887777", "币种：人民币"], OWN),
    (["户名", "合成乙", "账号", "0000999988887777"], OWN),
    (["户名", "合成乙", "账号", "0000999988887777", "人民币"], OWN),
    (["账号：SYN-OTHER"], OWN),
    (["户名：合成乙"], ["户名：合成甲", "账号：0000111122223333"]),
    (["账号 0000999988887777"], OWN),
    (["以下为账号0000999988887777的交易明细"], OWN),
], ids=["labelled", "four-cells", "full-width", "unread-account", "other-holder", "no-colon", "sentence"])
def test_b1_a_reprint_after_another_account_is_a_new_region(client, make_case, middle, first):
    # Only R3 is the first account's: 1 flow CNY 14.37; the second page waits for its own account,
    # or takes the one its first line states (F89).
    results = carried(client, make_case, "other.csv", reprint_with(middle, first))
    booked, unresolved, _reasons, totals = money(results)
    if any(cell in ("0000999988887777", "账号：0000999988887777", "账号 0000999988887777") for cell in middle):
        assert (booked, totals, unresolved) == (2, {"CNY": "14.37", "USD": "2.81"}, 0)
        assert [flow[0] for flow in results["alone"][-1]] == [first[-1].removeprefix("账号："), "0000999988887777"]
    else:
        assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


def test_b1_a_reprint_in_a_workbook_after_split_labels_is_a_new_region(client, make_case):
    book = Workbook()
    for values in (["账号", "0000111122223333", None, None, None], REPRINT,
                   ["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"], ["账号", "0000999988887777", None, None, None],
                   REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"]):
        book.active.append(values)
    stream = io.BytesIO()
    book.save(stream)
    results = carried(client, make_case, "other.xlsx", stream.getvalue(), carriers=WORKBOOK_CARRIERS)
    booked, _unresolved, _reasons, totals = money(results)
    # The second page is the account's its first line states (F89).
    assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})
    assert [flow[0] for flow in results["alone"][-1]] == ["0000111122223333", "0000999988887777"]


def test_b1_the_same_account_reprinted_is_a_region_note(client, make_case):
    # The page repeats 账号：0000111122223333 above its header: one statement, 2 flows, nothing pending.
    assert money(carried(client, make_case, "same.csv", reprint_with(OWN))) == (
        2, 0, {"preamble": 2, "transaction_valid": 2, "repeated_header": 1}, {"CNY": "14.37", "USD": "2.81"})


B2_HEAD = ["客户账号", "交易时间", "收付标志", "对方户名", "对方账号", "交易金额", "交易流水号", "交易币种", "摘要"]


def test_b2_two_transactions_under_one_unmerged_number_stay_two(client, make_case):
    # R2+R3 (USD, 3.19, no counterparty) and R4+R5 (to SYN-CQ, USD, 5.00): 2 flows, USD 8.19.
    payload = lines(B2_HEAD, ["SYN-SELF", "2025-01-03 10:12:13", "出", "", "", "", "SYN-G1", "USD", ""],
                    ["", "", "", "", "", "3.19", "SYN-G1", "", ""],
                    ["SYN-SELF", "2025-01-03 10:12:13", "出", "合成乙户", "SYN-CQ", "", "SYN-G1", "USD", ""],
                    ["", "", "", "", "", "5.00", "SYN-G1", "", ""])
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "b2.csv", payload))
    assert (booked, unresolved, totals) == (2, 0, {"USD": "8.19"})


def test_m4_a_later_summary_alone_does_not_unbind_a_group(client, make_case):
    # R2 (USD) + R3 (3.19) make the transaction; R4 adds only a summary: 1 flow USD 3.19.
    payload = lines(B2_HEAD, ["SYN-SELF", "2025-01-03 10:12:13", "出", "合成甲户", "SYN-CP", "", "SYN-G1", "USD", ""],
                    ["", "", "", "", "", "3.19", "SYN-G1", "", ""], ["", "", "", "", "", "", "SYN-G1", "", "合成补记"])
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "m4.csv", payload))
    assert (booked, totals) == (1, {"USD": "3.19"})


@pytest.mark.parametrize("spelling", ["￥", "¥", "人民幣"])
def test_b3_a_total_reads_its_currency_like_its_rows(client, make_case, spelling):
    # 出 10.00 and 20.00 CNY; 本页合计 出 30.00 with the currency written as ¥, ￥ or 人民幣: 2 flows CNY 30.00.
    payload = lines(HEAD, row(0, "000123", "出", "10.00", spelling, "SYN-01", "合成消费甲"),
                    row(1, "SYN-DST", "出", "20.00", spelling, "SYN-02", "合成消费乙"),
                    row(2, "", "出", "30.00", spelling, "", "本页合计"))
    assert money(carried(client, make_case, f"b3-{len(spelling)}.csv", payload))[::3] == (2, {"CNY": "30.00"})


def test_b4_only_this_pages_currencies_tell_a_bare_total(client, make_case):
    # Page 1: USD 2.81 and its USD total; page 2: CNY 10 + 20 and a 本页合计 30.00 without a currency: 3 flows.
    payload = lines(HEAD, row(0, "SYN-DST", "出", "2.81", "USD", "SYN-01", "合成消费甲"),
                    row(1, "", "出", "2.81", "USD", "", "本页合计"),
                    row(2, "000123", "出", "10.00", "CNY", "SYN-02", "合成消费乙"),
                    row(3, "000124", "出", "20.00", "CNY", "SYN-03", "合成消费丙"),
                    row(4, "", "出", "30.00", "", "", "本页合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "b4.csv", payload))
    assert (booked, totals) == (3, {"CNY": "30.00", "USD": "2.81"}) and reasons["total_line"] == 2


@pytest.mark.parametrize("order", ["CNY first", "USD first"])
def test_h2_two_totals_on_one_page_in_either_order(client, make_case, order):
    totals_rows = [row(2, "", "出", "14.37", "CNY", "", "本页合计"), row(3, "", "出", "2.81", "USD", "", "本页合计")]
    if order == "USD first":
        totals_rows.reverse()
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"h2-{order}.csv",
                                                        lines(HEAD, *SPENT, *totals_rows)))
    assert (booked, totals, reasons["total_line"]) == (2, {"CNY": "14.37", "USD": "2.81"}, 2)


SPLIT = ["交易时间", "本方账号", "对方账号", "收入", "支出", "币种", "交易流水号", "摘要"]


@pytest.mark.parametrize("order", ["expense first", "income first"])
def test_h2_split_totals_in_either_order(client, make_case, order):
    # 支出 35.00 and 收入 8.00, each closed by its own timed 本页合计: 2 flows, CNY 43.00.
    totals_rows = [["2026-01-05 10:02:00", "SYN-SRC", "", "", "35.00", "CNY", "", "本页合计"],
                   ["2026-01-05 10:03:00", "SYN-SRC", "", "8.00", "", "CNY", "", "本页合计"]]
    if order == "income first":
        totals_rows.reverse()
    payload = lines(SPLIT, ["2026-01-05 10:00:00", "SYN-SRC", "000123", "", "35.00", "CNY", "SYN-01", "合成消费甲"],
                    ["2026-01-05 10:01:00", "SYN-SRC", "SYN-DST", "8.00", "", "CNY", "SYN-02", "合成收款乙"], *totals_rows)
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"split-{order}.csv", payload))
    assert (booked, totals, reasons["total_line"]) == (2, {"CNY": "43.00"}, 2)
    case = make_case("reason")
    view = preview(client, case, payload)
    committed(client, case, view)
    reasons_text = {record["details"]["reason"] for record in records(client, case, view)
                    if record["reason_code"] == "total_line"}
    assert any("支出" in text for text in reasons_text) and any("收入" in text for text in reasons_text), reasons_text


def merged_workbook(rows, merge):
    book = Workbook()
    sheet = book.active
    sheet.append(GROUP)
    for values in rows:
        sheet.append(values)
    sheet.merge_cells(merge)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def test_m1_a_merge_whose_rows_do_not_all_join_books_nothing(client, make_case):
    # A currency conflict inside the merge (CNY, then USD), or a fourth row naming another counterparty:
    # no part of the merge is booked.
    conflict = merged_workbook([GROUP_ROWS[0][:7] + ["CNY"], GROUP_ROWS[1], GROUP_ROWS[2]], "G2:G4")
    four = merged_workbook([*GROUP_ROWS, [None, None, None, "合成乙户", None, None, None, None]], "G2:G5")
    for name, payload in (("conflict.xlsx", conflict), ("four.xlsx", four)):
        booked, _unresolved, _reasons, totals = money(carried(client, make_case, name, payload,
                                                              carriers=WORKBOOK_CARRIERS))
        assert (booked, totals) == (0, {}), name


@pytest.mark.parametrize("contradicted", [True, False])
def test_m2_a_total_never_cites_rows_downgraded_later(client, make_case, contradicted):
    # 币种：美元 above a table whose currency cells say CNY: the rows are not counted, nor summed as counted.
    # Without a currency column they count, their currency open (ruling of 2026-12-24), and the total holds them.
    code = ["CNY"] if contradicted else []
    payload = lines(["币种：美元"], ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "摘要", *(["币种"] if contradicted else [])],
                    ["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "合成消费甲", *code],
                    ["2026-01-05 10:01:00", "SYN-SRC", "SYN-DST", "出", "20.00", "合成消费乙", *code],
                    ["2026-01-05 10:02:00", "SYN-SRC", "", "出", "30.00", "本页合计", *code])
    case = make_case()
    view = preview(client, case, payload)
    committed(client, case, view)
    found = records(client, case, view)
    assert view["table_summary"]["accepted"] == (0 if contradicted else 2)
    assert "CNY" not in view["table_summary"]["currency_totals"]
    total = found[-1]
    # The timed total equals both listed rows (10.00 + 20.00): a total line, citing both where they are not counted.
    assert total["reason_code"] == "total_line", total
    basis = json.loads(total["details"]["table_structure_basis"])["total_row"]
    assert basis.get("uncounted_rows") == ([3, 4] if contradicted else None), basis
    assert view["table_summary"].get("question_counts", {}).get(table_structure_reading.TOTAL_QUESTION_FIELD, 0) == 0


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_a_row_v1_registered_differently_is_held_until_its_source_is_withdrawn(client, database, make_case, carrier):
    """F75 中d: the same physical rows, registered by v1 as other money (CNY 2.81 where v2 reads USD 2.81, and a
    total where v2 reads a payment of 17.18), are held, never booked a second time: withdraw the old source first."""
    import zipfile
    payload = lines(HEAD, *SPENT, row(2, "", "出", "17.18", "CNY", "", "本页合计"))
    case = make_case(carrier)

    def upload():
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", ("spent.csv", payload))])
        elif carrier == "zip":
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as target:
                target.writestr("spent.csv", payload)
            response = client.post(base + "/preview", files={"file": ("spent.zip", stream.getvalue())})
        else:
            response = client.post(base + "/preview", files={"file": ("spent.csv", payload)})
        assert response.status_code == 200, response.text
        view = response.json()
        committed(client, case, view)
        return records(client, case, view)

    upload()
    # What a v1 reading registered: R3 as CNY 2.81, R4 as a total line with no flow.
    database.x("update import_sources set readings_json=? where case_id=?",
               [json.dumps({"table_structure": "table-structure-reading-v1"}), case])
    database.x("update flows set currency='CNY' where case_id=? and trade_no='SYN-02'", [case])
    total = database.q("""select s.flow_id from flow_sources s join import_records r on r.case_id=s.case_id
                          and r.source_id=s.source_id and r.record_no=s.source_row where s.case_id=? and r.source_row=4""",
                       [case])[0]["flow_id"]
    database.x("delete from flow_sources where case_id=? and flow_id=?", [case, total])
    database.x("delete from flows where case_id=? and id=?", [case, total])
    database.x("update import_records set disposition='non_transaction',reason_code='total_line' "
               "where case_id=? and source_row=4", [case])
    again = upload()
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (2, [{"currency": "CNY", "amount": "17.18"}])
    assert [(record["source_row"], record["disposition"]) for record in again] == [
        (2, "duplicate"), (3, "unresolved"), (4, "unresolved")], [r["reason_code"] for r in again]
    assert all("撤回旧来源" in record["details"]["reason"] for record in again[1:]), [
        record["details"]["reason"] for record in again[1:]]


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_a_source_recorded_by_v1_with_the_same_facts_is_a_duplicate(client, database, make_case, carrier):
    """Rows a v1 source registered with the same money facts are duplicates, never booked twice or held."""
    import zipfile
    payload = lines(HEAD, *SPENT)
    case = make_case(carrier)

    def upload():
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", ("spent.csv", payload))])
        elif carrier == "zip":
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as target:
                target.writestr("spent.csv", payload)
            response = client.post(base + "/preview", files={"file": ("spent.zip", stream.getvalue())})
        else:
            response = client.post(base + "/preview", files={"file": ("spent.csv", payload)})
        assert response.status_code == 200, response.text
        view = response.json()
        committed(client, case, view)
        return records(client, case, view)

    upload()
    database.x("update import_sources set readings_json=? where case_id=?",
               [json.dumps({"table_structure": "table-structure-reading-v1"}), case])
    again = upload()
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (
        2, [{"currency": "CNY", "amount": "14.37"}, {"currency": "USD", "amount": "2.81"}])
    assert {record["disposition"] for record in again} == {"duplicate"}, [r["reason_code"] for r in again]


# Second review of b8c7795 ------------------------------------------------

@pytest.mark.parametrize("variant", ["invalid_time", "reversal", "reversal_pair", "only_uncounted_blank"])
def test_a_blank_currency_beside_an_uncounted_row_never_rejects_the_table(client, make_case, variant):
    # 阻断1: 出 10.00 counted, 出 20.00 not counted, a dateless 本页合计 30.00, currency cells blank:
    # the preview reads (no 400); 1 flow CNY 10.00. A reversal whose original is not in the table counts (2026-12-24).
    counted = row(0, "000123", "出", "10.00", "", "SYN-01", "合成消费甲")
    uncounted = row(1, "SYN-DST", "出", "20.00", "", "SYN-02", "合成消费乙")
    if variant == "invalid_time":
        uncounted[0] = "2026-13-45 10:00:00"
    elif variant == "reversal":
        uncounted[4], uncounted[-1] = "-20.00", "冲正"
    elif variant == "reversal_pair":
        uncounted = [row(1, "SYN-DST", "出", "20.00", "", "SYN-02", "合成消费乙"), row(2, "SYN-DST", "出", "-20.00", "", "SYN-02", "冲正")]
    else:
        counted[5] = "CNY"
        uncounted[0] = "2026-13-45 10:00:00"
    payload = lines(HEAD, counted, *(uncounted if variant == "reversal_pair" else [uncounted]), ["", "", "", "", "30.00", "", "", "本页合计"])
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, f"blank-{variant}.csv", payload))
    assert (booked, totals) == ((2, {"CNY": "30.00"}) if variant == "reversal" else (1, {"CNY": "10.00"}))


def test_one_rows_notes_never_fail_the_whole_table():
    # Notes with a key of no text are still written: a row's detail cannot reject its table.
    text = table_structure_reading.detail({"total_check": [{"computed_by_currency": {None: "1.00", "CNY": "2.00"}}]})
    assert json.loads(text)["total_check"] == [{"computed_by_currency": {"None": "1.00", "CNY": "2.00"}}]


@pytest.mark.parametrize("middle", [
    ["打印日期：2025-01-04", "账号：0000999988887777"],
    ["打印机构：合成支行 账号：0000999988887777 户名：合成乙"],
    ["客户号", "0000999988887777", "姓名", "合成乙"],
    ["Account No: 0000999988887777"],
    ["A/C 0000999988887777"],
    ["0000999988887777"],
    ["００００９９９９８８８８７７７７"],
    ["6222 0000 1111 2222"],
    ["以下为另一客户 合成乙 的交易明细"],
], ids=["footer-two-cells", "footer-one-cell", "customer-number", "english", "a-c", "bare-number", "full-width",
        "card-shape", "another-customer"])
def test_b1_a_reprint_after_a_footer_or_unlabelled_account_is_a_new_region(client, make_case, middle):
    # 阻断2: a line between the pages naming or writing another account: only R3 is the first account's.
    # One whose 账号：… begins the page keeps its own rows (F89).
    results = carried(client, make_case, "other.csv", reprint_with(middle))
    booked, unresolved, _reasons, totals = money(results)
    # A single account number after an unfamiliar account label counts and asks once (2026-12-30).
    if middle[0].startswith("打印机构") or middle[0] in ("Account No: 0000999988887777", "A/C 0000999988887777"):
        assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})
        assert [flow[0] for flow in results["alone"][-1]] == ["0000111122223333", "0000999988887777"]
    else:
        assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


@pytest.mark.parametrize("middle", [
    ["打印日期：2025-01-04", "账号：0000999988887777", "户名：合成乙"],
    ["打印机构：合成支行 账号：0000999988887777 户名：合成乙"],
    ["客户号", "0000999988887777", "姓名", "合成乙"],
    ["Account No: 0000999988887777"],
    ["0000999988887777"],
    [6222000011112222],
    ["以下为另一客户 合成乙 的交易明细"],
], ids=["footer-three-cells", "footer-one-cell", "customer-number", "english", "bare-text", "bare-number",
        "another-customer"])
def test_b1_a_workbook_reprint_after_another_account_is_a_new_region(client, make_case, middle):
    book = Workbook()
    for values in (["账号：0000111122223333"], REPRINT, ["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"], middle,
                   REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"]):
        book.active.append(values)
    stream = io.BytesIO()
    book.save(stream)
    results = carried(client, make_case, "other.xlsx", stream.getvalue(), carriers=WORKBOOK_CARRIERS)
    booked, unresolved, _reasons, totals = money(results)
    # F89 and the 2026-12-30 ruling apply to the same labels in workbooks and CSV.
    own = str(middle[0]).startswith("打印") or middle == ["Account No: 0000999988887777"]
    assert (booked, totals) == ((2, {"CNY": "14.37", "USD": "2.81"}) if own else (1, {"CNY": "14.37"}))
    assert [flow[0] for flow in results["alone"][-1]] == ["0000111122223333", "0000999988887777"][:booked]
    if not own:
        assert unresolved >= 1


@pytest.mark.parametrize("label", ["Account No: 0000999988887777", "A/C 0000999988887777", "账号 0000999988887777"])
@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_b1_only_the_new_account_is_asked_about_after_a_reprint(label, suffix):
    # Before the expanded heading rule this page waited. The 2026-12-30 ruling counts it under R4,
    # with one ownership question on R6. R3 and both original clocks keep their original roles.
    payload = reprint_with([label]) if suffix == ".csv" else reprint_book([label])
    first = ("0000111122223333", "SYN-CP1", "CNY", "14.37", "2025-01-03 10:00:00")
    second = ("0000999988887777", "SYN-CP2", "USD", "2.81", "2025-01-04 10:00:00")
    for version in (27, True):
        plan = table_import.parse(payload, suffix=suffix, _structure_reading=version, _amount_sign=True,
                                  _ordinary_source_posting=True, _source_name="other" + suffix)
        assert [(row["payer_account"], row["payee_account"], row["currency"], str(row["amount"]),
                 str(row["trade_time"])) for row in plan["rows"]] == ([first, second] if version is True else [first])
        by_row = {record["source_row"]: record for record in plan["records"]}
        if version == 27:
            assert by_row[6]["disposition"] == "unresolved"
            continue
        assert json.loads(by_row[6]["details"]["table_structure_basis"])["own_account"] == {
            "row": 4, "column": 1, "value": "0000999988887777"}
        asked = [(record["source_row"], json.loads(record["details"][table_amount_sign.QUESTION]))
                 for record in plan["records"] if table_amount_sign.QUESTION in record["details"]]
        assert [(row, question["field"], question["table"], question["reason"]) for row, question in asked] == [
            (6, "account", 5, table_import.UNSAID_LABEL_REASON)]


@pytest.mark.parametrize("middle", ["Beneficiary Account No: 0000999988887777", "Account No: 00009999****7777",
                                    "客服电话：+86 0755 8888 99999", "客服电话：+86 0755 8888 9999 合成乙"])
def test_b1_neither_a_doubtful_owner_nor_a_non_neutral_service_line_continues_the_page(middle):
    # A beneficiary, a masked number, 13 local digits or another name cannot authorize this payer.
    plan = table_import.parse(reprint_with([middle]), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _ordinary_source_posting=True, _source_name="other.csv")
    assert [(row["payer_account"], row["payee_account"], row["currency"], str(row["amount"])) for row in plan["rows"]] == [
        ("0000111122223333", "SYN-CP1", "CNY", "14.37")]
    assert [record["disposition"] for record in plan["records"] if record["source_row"] == 6] == ["unresolved"]


def test_b1_a_footer_and_a_pending_row_keep_the_statement(client, make_case):
    # Positive evidence: a footer note without an account, and a row left pending that wrote its amount,
    # keep one statement: 2 flows, CNY 14.37 and USD 2.81.
    payload = reprint_with(["打印日期：2025-01-04"])
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "footer.csv", payload))
    assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})
    payload = reprint_with(["2025-13-45 10:00:00", "SYN-CP3", "出", "1.00", "CNY"])
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "pending.csv", payload))
    assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})


@pytest.mark.parametrize("shape", ["blank-row", "repeated-row", "four-rows"])
def test_a_merge_joins_every_row_that_writes_anything(client, make_case, shape):
    # 高3: G2:G5 over time and parties, 3.19, then a blank row and USD; or a third row repeating the first
    # (with USD on it); or four rows, the fourth repeating the counterparty account: one flow USD 3.19.
    if shape == "blank-row":
        rows, merge = [GROUP_ROWS[0], GROUP_ROWS[1], [None] * 8, GROUP_ROWS[2]], "G2:G5"
    elif shape == "repeated-row":
        first = GROUP_ROWS[0][:7] + ["USD"]
        rows, merge = [first, GROUP_ROWS[1], list(first)], "G2:G4"
    else:
        rows, merge = [*GROUP_ROWS, [None, None, None, None, "SYN-CP", None, None, None]], "G2:G5"
    booked, unresolved, _reasons, totals = money(carried(client, make_case, f"{shape}.xlsx", merged_workbook(rows, merge),
                                                         carriers=WORKBOOK_CARRIERS))
    assert (booked, unresolved, totals) == (1, 0, {"USD": "3.19"})


@pytest.mark.parametrize("bad", ["chinese_numerals", "empty_amount", "row_width"])
def test_a_timed_total_beside_an_unreadable_row_is_held(client, make_case, bad):
    # 高4: 出 10.00 counted; a row whose amount cannot be read (贰拾元, blank, or a misaligned record);
    # a timed 本页合计 30.00 is held: 1 flow CNY 10.00.
    second = row(1, "SYN-DST", "出", "20.00", "CNY", "SYN-02", "合成消费乙")
    if bad == "chinese_numerals":
        second[4] = "贰拾元"
    elif bad == "empty_amount":
        second[4] = ""
    else:
        second = second[:4] + ["20", "00"] + second[5:]
    payload = lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"), second,
                    row(2, "", "出", "30.00", "CNY", "", "本页合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"h4-{bad}.csv", payload))
    assert (booked, totals, reasons.get("total_line_pending")) == (1, {"CNY": "10.00"}, 1), reasons


def test_a_timed_total_of_no_tellable_currency_is_held(client, make_case):
    # 高5: 入 10.00 CNY, 出 2.00 USD, a timed 小计 出 2.00 with no currency: 2 flows, the total held.
    payload = lines(HEAD, row(0, "000123", "入", "10.00", "CNY", "SYN-01", "合成收款甲"),
                    row(1, "SYN-DST", "出", "2.00", "USD", "SYN-02", "合成消费乙"),
                    row(2, "", "出", "2.00", "", "", "小计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "h5.csv", payload))
    assert (booked, totals, reasons.get("total_line_pending")) == (2, {"CNY": "10.00", "USD": "2.00"}, 1), reasons
    case = make_case("text")
    view = preview(client, case, payload)
    committed(client, case, view)
    held = records(client, case, view)[-1]
    assert "币种或收付方向判不出" in held["details"]["reason"] and "本页另有" not in held["details"]["reason"]


def test_a_total_block_ends_the_page(client, make_case):
    # 中a: 出 14.37 CNY and 2.81 USD closed by two totals; then 出 5.00 CNY closed by a timed 本页合计 5.00:
    # the block ended the first page, so 5.00 matches its own page: 3 flows, CNY 19.37, USD 2.81.
    payload = lines(HEAD, *SPENT, row(2, "", "出", "2.81", "USD", "", "本页合计"),
                    row(3, "", "出", "14.37", "CNY", "", "本页合计"),
                    row(4, "000125", "出", "5.00", "CNY", "SYN-03", "合成消费丙"),
                    row(5, "", "出", "5.00", "CNY", "", "本页合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "block.csv", payload))
    assert (booked, totals, reasons.get("total_line")) == (3, {"CNY": "19.37", "USD": "2.81"}, 3), reasons


def test_two_three_row_transactions_under_one_number_book_nothing(client, make_case):
    # 中b: main row, 3.19, USD, then main row 2, 5.00, EUR under one unmerged number: no row writes its own
    # time after the first, so the later parts cannot be bound: nothing booked, never as CNY.
    payload = lines(B2_HEAD, ["SYN-SELF", "2025-01-03 10:12:13", "出", "合成甲户", "SYN-CP", "", "SYN-G1", "", ""],
                    ["", "", "", "", "", "3.19", "SYN-G1", "", ""], ["", "", "", "", "", "", "SYN-G1", "USD", ""],
                    ["SYN-SELF", "2025-01-03 10:12:14", "出", "合成乙户", "SYN-CQ", "", "SYN-G1", "", ""],
                    ["", "", "", "", "", "5.00", "SYN-G1", "", ""], ["", "", "", "", "", "", "SYN-G1", "EUR", ""])
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "two-three.csv", payload))
    assert (booked, totals) == (0, {})


def test_a_question_on_a_row_downgraded_later_is_not_counted(client, make_case):
    # 中c: 币种：美元 above a table whose currency cells say CNY downgrades every row, the mismatching
    # timed total included: no question is counted.
    payload = lines(["币种：美元"], ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "摘要"],
                    ["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "CNY", "合成消费甲"],
                    ["2026-01-05 10:02:00", "SYN-SRC", "", "出", "99.00", "CNY", "本页合计"])
    view = preview(client, make_case(), payload)
    assert view["table_summary"]["accepted"] == 0
    assert view["table_summary"].get("question_counts", {}).get(table_structure_reading.TOTAL_QUESTION_FIELD, 0) == 0


def test_a_mismatching_total_below_a_foreign_note_counts_with_its_question_in_no_currency(client, make_case):
    # Without a currency column the rows count, their currency open (ruling of 2026-12-24); 99.00 agrees with no sum.
    payload = lines(["币种：美元"], ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "摘要"],
                    ["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "合成消费甲"],
                    ["2026-01-05 10:02:00", "SYN-SRC", "", "出", "99.00", "本页合计"])
    summary = preview(client, make_case(), payload)["table_summary"]
    assert summary["accepted"] == 2 and "CNY" not in summary["currency_totals"]
    assert summary["question_counts"][table_structure_reading.TOTAL_QUESTION_FIELD] == 1


# Review of f80a096 --------------------------------------------------------

PAGED = ["交易时间", "对方户名", "收付标志", "交易金额", "币种", "备用栏"]


def paged(layout, pages=10, size=20, footer=()):
    """10 pages of 20 payments of 1.00 under one own account, the header reprinted on every page.

    Each line of ``footer`` closes every page as a one-cell line.
    """
    lines_out = [OWN]
    for page in range(1, pages + 1):
        lines_out.append(PAGED)
        for number in range(size):
            stamp = f"2025-{page:02d}-{number + 1:02d} 10:00:00"
            spare = f"{page:02d}{number:02d}0000111122223333" if layout == "serials" else ""
            counter = "合成客户服务部" if layout == "customer" else f"合成乙{number}"
            lines_out.append([stamp, counter, "出", "1.00", "CNY", spare])
        if layout in ("customer", "serials"):
            # A row left pending (its amount unreadable) whose counterparty names a 客户, or whose unmapped
            # column holds a long serial.
            lines_out.append([f"2025-{page:02d}-28 10:00:00", "合成客户服务部" if layout == "customer" else "合成丙",
                              "出", "壹元", "CNY", f"{page:02d}990000111122224444" if layout == "serials" else ""])
        if layout == "page-marks":
            lines_out.append([f"第 {page} 页 共 {pages} 页"])
            lines_out.append([f"— {page} —"])
            lines_out.append(["过次页"])
        if layout == "stamps":
            lines_out.append(["打印时间20250104102030"])
            lines_out.append(["客服电话：95599"])
        lines_out.extend([line] for line in footer)
    return lines(*lines_out)


@pytest.mark.parametrize("layout", ["page-marks", "stamps", "customer", "serials"])
def test_ten_reprinted_pages_of_one_statement_are_all_counted(client, make_case, layout):
    # 中1: page marks, a compact print stamp and a service line, a pending row naming a 客户 in its
    # counterparty, or long serials in an unmapped column never stop the statement: 200 flows, CNY 200.00.
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, f"{layout}.csv", paged(layout)))
    assert (booked, totals) == (200, {"CNY": "200.00"})


def test_a_later_page_reprinting_the_own_account_continues_the_statement(client, make_case):
    # 中1: page 2 states another account and is that one's (F89); page 3 reprints the first account: pages 1 and 3
    # are its own, CNY 15.00.
    payload = lines(OWN, REPRINT, ["2025-01-03 10:00:00", "SYN-CP1", "出", "10.00", "CNY"],
                    ["账号：0000999988887777"], REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"],
                    OWN, REPRINT, ["2025-01-05 10:00:00", "SYN-CP3", "出", "5.00", "CNY"])
    results = carried(client, make_case, "resume.csv", payload)
    booked, unresolved, _reasons, totals = money(results)
    assert (booked, totals, unresolved) == (3, {"CNY": "15.00", "USD": "2.81"}, 0)
    assert sorted(flow[0] for flow in results["alone"][-1]) == ["0000111122223333"] * 2 + ["0000999988887777"]


@pytest.mark.parametrize("order", ["小计 first", "合计 first"])
def test_two_totals_of_one_key_in_a_block_both_close_the_page(client, make_case, order):
    # 中3: 出 10, 出 20, then timed 小计 出 30 and 合计 出 30: both totals, 2 flows CNY 30.00.
    closing = [row(2, "", "出", "30.00", "CNY", "", "小计"), row(3, "", "出", "30.00", "CNY", "", "合计")]
    if order == "合计 first":
        closing.reverse()
    payload = lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "000124", "出", "20.00", "CNY", "SYN-02", "合成消费乙"), *closing)
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"block2-{order}.csv", payload))
    assert (booked, totals, reasons.get("total_line")) == (2, {"CNY": "30.00"}, 2), reasons


@pytest.mark.parametrize("order", ["小计 first", "合计 first"])
def test_a_later_page_after_a_two_total_block_closes_alike(client, make_case, order):
    # 中3: page 1 出 10 + 20 with 小计 30 and 合计 30; page 2 出 5 + 7 with 小计 12 and 合计 42 (the
    # statement so far): 4 flows, CNY 42.00.
    first = [row(2, "", "出", "30.00", "CNY", "", "小计"), row(3, "", "出", "30.00", "CNY", "", "合计")]
    second = [row(6, "", "出", "12.00", "CNY", "", "小计"), row(7, "", "出", "42.00", "CNY", "", "合计")]
    if order == "合计 first":
        first.reverse()
        second.reverse()
    payload = lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "000124", "出", "20.00", "CNY", "SYN-02", "合成消费乙"), *first,
                    row(4, "000125", "出", "5.00", "CNY", "SYN-03", "合成消费丙"),
                    row(5, "000126", "出", "7.00", "CNY", "SYN-04", "合成消费丁"), *second)
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"pages-{order}.csv", payload))
    assert (booked, totals, reasons.get("total_line")) == (4, {"CNY": "42.00"}, 4), reasons


@pytest.mark.parametrize("reprinted", [False, True], ids=["one-region", "reprinted-header"])
def test_a_running_total_on_every_page_is_not_counted(client, make_case, reprinted):
    # 中3: 出 10 with 小计 10 and 合计 10; then 出 5 with 小计 5 and 合计 15, the statement so far (on the
    # same region, or below a reprinted header): 2 flows, CNY 15.00. A timed 累计 or 总计 stays a payment
    # (X23 ruling), so the running total here is worded 合计.
    page2 = [row(3, "000124", "出", "5.00", "CNY", "SYN-02", "合成消费乙"),
             row(4, "", "出", "5.00", "CNY", "", "小计"), row(5, "", "出", "15.00", "CNY", "", "合计")]
    payload = lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "", "出", "10.00", "CNY", "", "小计"), row(2, "", "出", "10.00", "CNY", "", "合计"),
                    *([HEAD] if reprinted else []), *page2)
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"running-{reprinted}.csv", payload))
    assert (booked, totals, reasons.get("total_line")) == (2, {"CNY": "15.00"}, 4), reasons


def test_a_total_counted_as_a_payment_never_enters_a_later_total(client, make_case):
    # 中3: 出 10; a timed 小计 出 99 matching nothing is a payment (marked); then 出 5 and 合计 出 15 equals
    # the two detail rows, not the marked one: 3 flows, CNY 114.00, one total line.
    payload = lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "", "出", "99.00", "CNY", "", "小计"),
                    row(2, "000124", "出", "5.00", "CNY", "SYN-02", "合成消费乙"),
                    row(3, "", "出", "15.00", "CNY", "", "合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, "marked.csv", payload))
    assert (booked, totals, reasons.get("total_line")) == (3, {"CNY": "114.00"}, 1), reasons


def _uploader(client, case, carrier, filename, payload):
    import zipfile
    base = f"/api/v1/cases/{case}/imports"
    if carrier == "directory":
        response = client.post(base + "/directory/preview", files=[("files", (filename, payload))])
    elif carrier == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as target:
            target.writestr(filename, payload)
        response = client.post(base + "/preview", files={"file": ("pack.zip", stream.getvalue())})
    else:
        response = client.post(base + "/preview", files={"file": (filename, payload)})
    assert response.status_code == 200, response.text
    view = response.json()
    committed(client, case, view)
    return records(client, case, view)


# (heading v2 alone reads, the flow column a v1 reading left empty)
V2_COLUMNS = [("交易说明", "summary"), ("对方账户名", "payee_name"), ("联机余额", "balance"),
              ("对方开户机构", "payee_bank"), ("账户名", "payer_name")]


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
@pytest.mark.parametrize("heading,column", V2_COLUMNS, ids=[heading for heading, _ in V2_COLUMNS])
def test_a_v1_source_read_with_one_more_column_by_v2_is_a_duplicate(client, database, make_case, carrier, heading,
                                                                   column):
    # 中2: a v1 source registered ten payments without the column only v2 names; read again by v2 the
    # money facts are equal and only text or balance differs: ten duplicates, still 10 flows, CNY 55.00.
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", heading]
    values = {"summary": "合成说明", "payee_name": "合成乙", "balance": "100.00", "payee_bank": "合成支行",
              "payer_name": "合成甲"}[column]
    payload = lines(head, *[[f"2026-01-05 10:{number:02d}:00", "SYN-SRC", f"SYN-{number:03d}", "出",
                             f"{number}.00", "CNY", values] for number in range(1, 11)])
    case = make_case(f"{carrier} {heading}")
    _uploader(client, case, carrier, "v2.csv", payload)
    database.x("update import_sources set readings_json=? where case_id=?",
               [json.dumps({"table_structure": "table-structure-reading-v1"}), case])
    database.x(f"update flows set {column}=null where case_id=?", [case])
    again = _uploader(client, case, carrier, "v2.csv", payload)
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (10, [{"currency": "CNY", "amount": "55.00"}])
    assert [record["disposition"] for record in again] == ["duplicate"] * 10, {
        (r["reason_code"], r["details"].get("reason")) for r in again}


# Review of bda31c1 --------------------------------------------------------

# A line between two equal headers that is another account's page, not a page mark: a page number has one
# to four digits, and every written cell of a neutral line is wholly a page mark, a remark or a service line.
# "number-cell": a workbook number cell storing 99998 and showing 000099998 (format 000000000); CSV writes
# the digits the cell stores.
ANOTHER_PAGE = {"nine-digits": ["000099998"], "name-and-number": ["合成乙", "000099998"],
                "eight-digits": ["00009999"], "number-cell": ["99998"], "titled-page": ["合成乙 对账单 第 2 页"]}


def reprint_book(middle, number_format=None):
    book = Workbook()
    for values in (OWN, REPRINT, ["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"], middle,
                   REPRINT, ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"]):
        book.active.append(values)
    if number_format:
        book.active.cell(row=4, column=1).number_format = number_format
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


@pytest.mark.parametrize("middle", ANOTHER_PAGE.values(), ids=ANOTHER_PAGE.keys())
def test_a_reprint_after_a_bare_number_or_a_titled_page_is_a_new_region(client, make_case, middle):
    # Only R3 is the first account's: 1 flow CNY 14.37; the second page waits for its own account.
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "bare.csv", reprint_with(middle)))
    assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


@pytest.mark.parametrize("middle", ANOTHER_PAGE.values(), ids=ANOTHER_PAGE.keys())
def test_a_workbook_reprint_after_a_bare_number_or_a_titled_page_is_a_new_region(client, make_case, middle):
    if middle == ["99998"]:
        payload = reprint_book([99998], "000000000")
    else:
        payload = reprint_book(middle)
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "bare.xlsx", payload,
                                                         carriers=WORKBOOK_CARRIERS))
    assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
def test_page_marks_remarks_and_service_lines_still_keep_the_statement(client, make_case, carrier):
    # Control: each line between the pages is wholly a page mark (1 to 4 digits), a remark or a service
    # line, cell by cell: one statement, 2 flows, CNY 14.37 and USD 2.81.
    middle = [["第 1 页", "共 1200 页"], ["第1页，共2页"], ["- 1 -"], ["承前页"], ["备注：本页为合成样例"],
              ["如有疑问请拨打客服热线 95599"]]
    data = (["2025-01-03 10:00:00", "SYN-CP1", "出", "14.37", "CNY"], ["2025-01-04 10:00:00", "SYN-CP2", "出", "2.81", "USD"])
    if carrier == "csv":
        payload, carriers = lines(OWN, REPRINT, data[0], *middle, REPRINT, data[1]), None
    else:
        book = Workbook()
        for values in (OWN, REPRINT, data[0], *middle, REPRINT, data[1]):
            book.active.append(values)
        stream = io.BytesIO()
        book.save(stream)
        payload, carriers = stream.getvalue(), WORKBOOK_CARRIERS
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, f"marks.{carrier}", payload,
                                                          carriers=carriers))
    assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})


@pytest.mark.parametrize("service", ["客服电话：0755-8888-9999", "服务热线 0755 8888 9999", "联系电话：0755-8888-9999",
                                     "如有疑问请致电咨询电话0755-8888-9999"])
def test_a_four_group_service_number_on_every_page_keeps_the_statement(client, make_case, service):
    # 中: the number after a service label is a phone, not an account: 10 pages, 200 flows, CNY 200.00.
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "service.csv",
                                                          paged("plain", footer=[service])))
    assert (booked, totals) == (200, {"CNY": "200.00"})


def test_an_account_after_a_service_number_is_still_another_account(client, make_case):
    # Control: only the number right after the label is the phone; the account written after it is
    # another account's: 1 flow CNY 14.37.
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "service.csv",
                                                         reprint_with(["客服电话 95599 0000999988887777"])))
    assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


@pytest.mark.parametrize("word", ["累计", "总计"])
def test_a_timed_running_total_counted_as_a_payment_never_enters_a_later_total(client, make_case, word):
    # 低: 出 10; a timed 累计 (or 总计) 出 10 is a payment (X23 ruling); then 出 5 and 合计 出 15 equals the
    # two detail rows, not the X23 row: 3 flows, CNY 25.00, one total line.
    payload = lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"),
                    row(1, "", "出", "10.00", "CNY", "", word),
                    row(2, "000124", "出", "5.00", "CNY", "SYN-02", "合成消费乙"),
                    row(3, "", "出", "15.00", "CNY", "", "合计"))
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"x23-{word}.csv", payload))
    assert (booked, totals, reasons.get("total_line")) == (3, {"CNY": "25.00"}, 1), reasons


# Review of fa518f1 --------------------------------------------------------

# 高-1: a number of more than 12 digits after a service label is no phone; it is checked as an account.
LONG_AFTER_LABEL = {"contact-run": ["联系电话 0000999988887777"], "service-groups": ["客服电话：0000-9999-8888-7777"],
                    "service-then-card": ["客服电话 95599 0000 9999 8888 7777"]}
# 高-2: a cell naming a service line is neutral only as lead words, the label and its phone, nothing else.
NAMED_SERVICE = {"name-number-service": ["合成乙 000099998 客服电话 95599"], "name-service": ["合成乙 客服电话 95599"],
                 "service-number": ["客服电话 95599 000099998"], "service-title": ["客服电话：95599 合成乙对账单"]}


@pytest.mark.parametrize("middle", [*LONG_AFTER_LABEL.values(), ["打印时间：2025-01-04 联系电话 0000999988887777"],
                                    *NAMED_SERVICE.values(), ["合成乙 联系电话：13800000000"]],
                         ids=[*LONG_AFTER_LABEL, "footer-contact-run", *NAMED_SERVICE, "name-contact"])
def test_a_reprint_after_a_long_number_or_a_name_on_a_service_line_is_a_new_region(client, make_case, middle):
    # Only R3 is the first account's: 1 flow CNY 14.37; the second page waits for its own account.
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "service.csv", reprint_with(middle)))
    assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


@pytest.mark.parametrize("middle", [*LONG_AFTER_LABEL.values(), *NAMED_SERVICE.values()],
                         ids=[*LONG_AFTER_LABEL, *NAMED_SERVICE])
def test_a_workbook_reprint_after_a_long_number_or_a_name_on_a_service_line_is_a_new_region(client, make_case,
                                                                                              middle):
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "service.xlsx", reprint_book(middle),
                                                         carriers=WORKBOOK_CARRIERS))
    assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


@pytest.mark.parametrize("service", ["联系电话：13800000000", "客服电话：(0755)8888-9999", "服务热线 400-888-9999",
                                     "如有疑问，请致电客服电话：95599。", "全国统一客服热线 0755 8888 9999"])
def test_a_service_line_of_lead_words_a_label_and_a_phone_keeps_the_statement(client, make_case, service):
    # Control: lead words, a service label and a phone of at most 12 digits: one statement, 2 flows.
    booked, _unresolved, _reasons, totals = money(carried(client, make_case, "service.csv", reprint_with([service])))
    assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})


def x23_page(word, stated):
    """出 10; a timed ``word`` 出 10 counted as a payment (X23); 出 5; a timed 合计 出 ``stated``."""
    return lines(HEAD, row(0, "000123", "出", "10.00", "CNY", "SYN-01", "合成消费甲"),
                 row(1, "", "出", "10.00", "CNY", "", word),
                 row(2, "000124", "出", "5.00", "CNY", "SYN-02", "合成消费乙"),
                 row(3, "", "出", stated, "CNY", "", "合计"))


@pytest.mark.parametrize("word", ["累计", "总计"])
def test_a_total_including_a_counted_running_total_is_not_counted(client, make_case, word):
    # 中-1: 合计 出 25 is every counted row, the X23 row included: a total line, 3 flows, CNY 25.00.
    booked, _unresolved, reasons, totals = money(carried(client, make_case, f"x23-25-{word}.csv", x23_page(word, "25.00")))
    assert (booked, totals, reasons.get("total_line")) == (3, {"CNY": "25.00"}, 1), reasons


@pytest.mark.parametrize("stated,compared,said", [("25.00", "included", "（含按交易计入的累计、总计行）"),
                                                  ("15.00", "excluded", "（不含按交易计入的累计、总计行）")])
def test_a_total_names_whether_it_compared_the_counted_running_total(client, make_case, stated, compared, said):
    case = make_case(stated)
    view = preview(client, case, x23_page("累计", stated))
    committed(client, case, view)
    total = records(client, case, view)[-1]
    assert total["reason_code"] == "total_line"
    note = json.loads(total["details"]["table_structure_basis"])["total_row"]
    assert note["counted_running_rows"] == compared
    assert note["columns"] == [{"column": 5, "stated": stated, "rows_sum": stated}]
    assert total["details"]["reason"].endswith(said), total["details"]["reason"]


# Follow-up to e554cb4: 24小时 and 7×24小时 as whole lead words, a +86 or 0086 country code not counted.

@pytest.mark.parametrize("service", ["24小时客服热线 95599", "7×24小时服务热线：400-888-9999", "7*24小时客服电话 95599",
                                     "7x24小时客服热线95599", "客服电话：+86 0755 8888 9999",
                                     "服务热线 0086-400-888-9999"])
def test_a_round_the_clock_line_or_a_country_code_keeps_the_statement(client, make_case, service):
    # F75: neither the hours of service nor the country code starts another account.
    results = carried(client, make_case, "service.csv", reprint_with([service]))
    booked, _unresolved, _reasons, totals = money(results)
    assert (booked, totals) == (2, {"CNY": "14.37", "USD": "2.81"})
    assert [flow[:4] for flow in results["alone"][-1]] == [
        ("0000111122223333", "SYN-CP1", "14.37", "2025-01-03 10:00:00"),
        ("0000111122223333", "SYN-CP2", "2.81", "2025-01-04 10:00:00")]


@pytest.mark.parametrize("service", ["24小时客服热线 0000999988887777", "12小时客服热线 95599",
                                     "客服电话：+86 0000 9999 8888 7777"])
def test_a_long_number_or_another_digit_lead_is_still_a_new_region(client, make_case, service):
    # More than 12 digits after the label (the country code not counted), or a lead with other digits:
    # 1 flow CNY 14.37; the second page waits for its own account.
    booked, unresolved, _reasons, totals = money(carried(client, make_case, "service.csv", reprint_with([service])))
    assert (booked, totals) == (1, {"CNY": "14.37"}) and unresolved >= 1


# Boundary of the money-only comparison (full run of ba6bb49) ---------------

@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_a_source_recording_no_reading_is_compared_by_every_fact(client, database, make_case, carrier):
    # Only a source recording an earlier structure reading (v1) is read again as the same money. A source
    # recording none (another profile or mapping) keeps all thirteen facts: the same ten payments
    # registered without their 交易说明 are held, never duplicates: still 10 flows, CNY 55.00.
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "交易说明"]
    payload = lines(head, *[[f"2026-01-05 10:{number:02d}:00", "SYN-SRC", f"SYN-{number:03d}", "出",
                             f"{number}.00", "CNY", "合成说明"] for number in range(1, 11)])
    case = make_case(f"{carrier} no reading")
    _uploader(client, case, carrier, "v2.csv", payload)
    database.x("update import_sources set readings_json=null where case_id=?", [case])
    database.x("update flows set summary=null where case_id=?", [case])
    again = _uploader(client, case, carrier, "v2.csv", payload)
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    assert (stats["flows"], stats["amount_totals"]) == (10, [{"currency": "CNY", "amount": "55.00"}])
    assert [record["disposition"] for record in again] == ["unresolved"] * 10, {
        (r["reason_code"], r["details"].get("reason")) for r in again}
