"""A row that says 冲正, 撤销, 冲销 or 抹账 is a reversal, and no other row is (maintainer, 2026-12-24)."""

import pytest

from app import table_amount_sign
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _records

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
BEFORE, AFTER = ("08:00:00", C, "5.00", "进", "105.00", "SYN-0", "转账"), ("23:00:00", C, "1.00", "出", None, "SYN-9", "转账")
OUT, BACK = (A, B, "20.00"), (B, A, "20.00")


def _read(client, make_case, rows, headers=HEADERS, name="Reversal"):
    """The rows a pair takes out, the flows left, and every record."""
    case_id = make_case(name)
    view, _ = _import(client, case_id, "book.csv", _csv(headers, rows))
    records = _records(client, case_id, view)
    return {row for row, record in records.items() if record["reason_code"] == "reversal_pair"}, _money_flows(client, case_id), records


def _book(client, make_case, rows, after="104.00"):
    """The rows of one ledger between a receipt and a payment of another party; only B's flows are given back."""
    table = [[clock if clock.startswith("2030") else f"2030-06-01 {clock}", A, other, amount, flag, balance, "CNY", number, text]
             for clock, other, amount, flag, balance, number, text in (BEFORE, *rows, (*AFTER[:4], after, *AFTER[5:]))]
    paired, flows, records = _read(client, make_case, table)
    return paired, [flow for flow in flows if C not in flow], records


@pytest.mark.parametrize("why,rows,flows", [
    ("one number, the balance straight back", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                               ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")], [OUT, BACK]),
    ("one number, no balance", [("09:00:00", B, "20.00", "出", "", "SYN-LONG-7", "转账"),
                                ("09:00:40", B, "20.00", "进", "", "SYN-LONG-7", "转账")], [OUT, BACK]),
    ("a minus that brings a payment back", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                            ("09:00:40", B, "-20.00", "出", "105.00", "SYN-LONG-7", "转账")], [OUT, BACK]),
    ("a refund", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                  ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "退款")], [OUT, BACK]),
    ("a remittance returned", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "汇款"),
                               ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "退汇")], [OUT, BACK]),
    ("a reversal that failed", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "冲正失败")], [OUT, BACK]),
])
def test_without_the_word_both_rows_count(client, make_case, why, rows, flows):
    paired, booked, _ = _book(client, make_case, rows)
    assert not paired and booked == flows, why


def test_a_minus_in_an_income_column_without_the_word_counts_the_other_way(client, make_case):
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额", "交易币种", "交易流水号", "摘要"]
    rows = [["2030-06-01 08:00:00", A, C, "10.00", "", "10.00", "CNY", "SYN-0", "转账"],
            ["2030-06-01 09:00:00", A, B, "20.00", "", "30.00", "CNY", "SYN-LONG-7", "转账"],
            ["2030-06-01 10:00:00", A, B, "-20.00", "", "10.00", "CNY", "SYN-LONG-7", "转账"]]
    paired, flows, _ = _read(client, make_case, rows, headers)
    assert not paired and [flow for flow in flows if B in flow] == [OUT, BACK]
    rows[2][-1] = "冲正"
    paired, flows, _ = _read(client, make_case, rows, headers, "Worded")
    assert paired == {3, 4} and flows == [(C, A, "10.00")]


PAID = ("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账")


@pytest.mark.parametrize("why,rows,after", [
    ("the balance comes back", [PAID, ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "冲正")], "104.00"),
    ("no number", [(*PAID[:5], "", "转账"), ("09:00:40", B, "20.00", "进", "105.00", "", "撤销")], "104.00"),
    ("a number of its own", [PAID, ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-8", "抹账")], "104.00"),
    ("no balance, a short counter", [(*PAID[:4], "", "000123", "转账"), ("09:00:40", B, "20.00", "进", "", "000123", "冲销")], "104.00"),
    ("another posting between", [PAID, ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"),
                                 ("15:00:00", B, "20.00", "进", "102.00", "SYN-LONG-7", "冲正")], "101.00"),
    ("three days later", [PAID, ("2030-06-04 09:00:00", B, "20.00", "进", "105.00", "", "冲正")], ""),
    ("days after, with rows between, the one payment there is", [
        ("2030-05-28 09:00:00", B, "20.00", "出", "", "", "转账"), ("09:00:00", C, "3.00", "出", "", "SYN-8", "转账"),
        ("09:00:40", B, "20.00", "进", "", "", "冲正")], "104.00"),
    ("the next day, one of several of that amount, to the party it names", [
        ("2030-05-31 09:00:00", B, "20.00", "出", "", "", "转账"), ("2030-05-31 09:20:00", C, "20.00", "出", "", "SYN-8", "转账"),
        ("07:00:00", B, "20.00", "进", "", "", "冲正")], "104.00"),
    ("a bank that writes 0 on every row", [
        ("08:30:00", C, "4.00", "出", "0.00", "SYN-7", "转账"),
        ("09:00:00", B, "20.00", "出", "0.00", "", "转账"), ("09:10:00", C, "3.00", "出", "0.00", "SYN-8", "转账"),
        ("09:40:00", "", "20.00", "出", "0.00", "", "冲正")], "0.00"),
    ("a balance the rows between leave as it was", [
        PAID, ("09:10:00", C, "3.00", "出", "85.00", "SYN-8", "转账"), ("09:20:00", C, "4.00", "出", "81.00", "SYN-9", "转账"),
        ("09:30:00", C, "6.00", "出", "81.00", "SYN-10", "转账"), ("09:40:00", B, "20.00", "进", "81.00", "", "冲正")], "80.00"),
    ("the time of day on the reversal alone, which the page puts first", [
        ("15:00:00", B, "20.00", "进", "105.00", "", "交易撤销"), ("2030-06-01", B, "20.00", "出", "85.00", "", "转账")], "104.00"),
    ("the party left blank", [PAID, ("09:00:40", "", "20.00", "进", "105.00", "", "冲正")], "104.00"),
    ("money received, taken back", [("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"),
                                    ("09:00:40", B, "20.00", "出", "105.00", "SYN-LONG-7", "冲正")], "104.00"),
    ("a minus beside the original's flag", [PAID, ("09:00:40", B, "-20.00", "出", "105.00", "SYN-LONG-7", "冲正")], "104.00"),
    ("a refund taken back", [("09:00:00", B, "20.00", "进", "125.00", "", "退款"),
                             ("09:00:40", B, "20.00", "出", "105.00", "", "退款冲正")], "104.00"),
    ("one second, the reversal written first", [("09:00:00", B, "20.00", "进", "105.00", "", "冲正"), PAID], "104.00"),
    # The bank copies the flag, and the balance does not move with the row.
    ("the original's flag copied", [(*PAID[:4], "105.00", "", "网银转账"), ("09:00:01", B, "20.00", "出", "105.00", "", "冲销 网银转账")], "104.00"),
])
def test_a_row_that_says_so_takes_back_the_row_before_it(client, make_case, why, rows, after):
    paired, flows, records = _book(client, make_case, rows, after)
    worded = {row + 3 for row, item in enumerate(rows) if table_amount_sign.reversal(item[-1])}
    assert not flows and len(paired) == 2 and worded < paired, why
    assert {row: records[row]["details"]["reversal_role"] for row in paired} == {
        row: "reversal" if row in worded else "reversed" for row in paired}, why


@pytest.mark.parametrize("why,rows,after", [
    ("the balance says it was received again", [("09:00:00", B, "20.00", "进", "125.00", "", "转账"),
                                                ("09:00:40", B, "20.00", "出", "145.00", "", "冲正")], "144.00"),
    ("both amounts lie between the balances", [("09:00:00", B, "20.00", "进", "", "", "转账"),
                                               ("09:00:40", B, "20.00", "出", "145.00", "", "冲正")], "144.00"),
    ("nothing stands before it", [("09:00:00", B, "20.00", "进", "125.00", "", "冲正"),
                                  ("09:00:40", B, "20.00", "出", "105.00", "", "转账")], "104.00"),
    ("another party", [PAID, ("09:00:40", C, "20.00", "进", "105.00", "", "冲正")], "104.00"),
    ("another party, rows between and the balance elsewhere", [
        PAID, ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"), ("09:00:40", C, "20.00", "进", "102.00", "", "冲正")], "101.00"),
    ("days after payments to two parties, nothing to tell them apart", [
        ("2030-05-28 09:00:00", C, "20.00", "出", "", "", "转账"), ("2030-05-29 09:00:00", "", "20.00", "出", "", "", "转账"),
        ("09:00:00", C, "3.00", "出", "", "SYN-8", "转账"), ("09:00:40", C, "20.00", "进", "", "", "冲正")], "104.00"),
    ("days after the one payment there is, to a party it does not name", [
        ("2030-05-28 09:00:00", B, "20.00", "出", "", "", "转账"), ("09:00:00", C, "3.00", "出", "", "SYN-8", "转账"),
        ("09:00:40", "", "20.00", "进", "", "", "冲正")], "104.00"),
    # Two equal amounts side by side always bring the balance back.
    ("days after the row above it, to a party it does not name", [
        ("2030-04-01 09:00:00", C, "5.00", "进", "100.00", "", "转账"), ("2030-04-20 09:00:00", B, "20.00", "出", "80.00", "", "转账"),
        ("2030-05-28 09:00:00", "", "20.00", "进", "100.00", "", "冲正")], "104.00"),
    ("the next day, no party named", [
        ("2030-05-31 09:00:00", B, "20.00", "出", "", "", "转账"), ("2030-05-31 09:20:00", C, "3.00", "出", "", "SYN-8", "转账"),
        ("07:00:00", "", "20.00", "进", "", "", "冲正")], "104.00"),
    ("a number given out again months later", [
        ("2030-01-15 09:00:00", B, "20.00", "出", "", "SYN-LONG-7", "转账"), ("2030-01-16 09:00:00", C, "3.00", "出", "", "SYN-8", "转账"),
        ("07:00:00", "", "20.00", "进", "", "SYN-LONG-7", "冲正")], "104.00"),
    ("one number and the balance moved on the same way", [
        ("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"), ("09:00:40", B, "20.00", "进", "145.00", "SYN-LONG-7", "冲正")], "144.00"),
    # 50.00 -> 70.00 took back a payment of 20.00 the export leaves out; the receipt of that amount stays.
    ("what it took back is not in the table", [
        ("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"), ("11:00:00", C, "50.00", "出", "75.00", "SYN-8", "转账"),
        ("11:00:40", B, "20.00", "出", "75.00", "", "冲正")], "74.00"),
    *((f"what it took back is not in the table, beside {what}", [
        ("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"), ("11:00:00", C, "50.00", "出", "75.00", "SYN-8", "转账"), row,
        ("11:00:40", B, "20.00", "出", "75.00", "", "冲正")], "74.00") for what, row in {
            "an inquiry": ("11:00:20", C, "0.00", "出", "75.00", "", "查询"),
            "another such reversal": ("11:00:20", C, "7.00", "出", "75.00", "", "撤销"),
            "a payment printed twice": ("11:00:00", C, "50.00", "出", "75.00", "SYN-9", "转账")}.items()),
    ("a balance one row alone between leaves as it was", [
        PAID, ("09:10:00", C, "3.00", "出", "85.00", "SYN-8", "转账"), ("09:20:00", C, "4.00", "出", "81.00", "SYN-9", "转账"),
        ("09:40:00", B, "20.00", "进", "81.00", "", "冲正")], "80.00"),
    # 105.00 -> 85.00 -> 105.00 is the refund; the payment the reversal took back is left out.
    ("what it took back is not in the table, after a refund written as it is", [
        PAID, ("09:00:10", B, "-20.00", "出", "105.00", "", "退款"), ("09:10:00", C, "3.00", "出", "102.00", "SYN-8", "转账"),
        ("09:11:00", C, "3.00", "进", "105.00", "SYN-10", "转账"), ("09:40:00", B, "-20.00", "出", "105.00", "", "冲正")], "104.00"),
    ("rows held and set free between, what it took back is not in the table", [
        ("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"), ("11:00:00", C, "50.00", "出", "75.00", "SYN-8", "转账"),
        ("11:00:10", C, "30.00", "出", "75.00", "", "冻结"), ("11:00:20", C, "30.00", "进", "75.00", "", "解冻"),
        ("11:00:40", B, "20.00", "出", "75.00", "", "冲正")], "74.00"),
    # The row after goes on from the balance the reversal repeats: 85.00 -> 84.00.
    ("the original's flag and balance copied, and nothing came back", [PAID, ("09:00:40", B, "20.00", "出", "85.00", "", "冲正")], "84.00"),
    ("the original's flag and balance copied past a row between, and nothing came back", [
        PAID, ("09:00:10", C, "7.00", "出", "85.00", "SYN-8", "冲销"), ("09:00:40", B, "20.00", "出", "85.00", "", "冲正")], "84.00"),
    ("the flag and balance copied, no balance just above, and nothing came back", [
        ("08:59:50", C, "4.00", "进", "", "SYN-8", "转账"), ("09:00:00", B, "20.00", "出", "89.00", "SYN-LONG-7", "转账"),
        ("09:00:40", B, "20.00", "出", "89.00", "", "冲正")], "88.00"),
    ("the flag and balance copied, no balance just after, and nothing came back", [
        PAID, ("09:00:40", B, "20.00", "出", "85.00", "", "冲正"), ("09:01:00", C, "3.00", "出", "", "SYN-8", "转账")], "81.00"),
    ("the flag and balance copied, a 冲账 that moves the balance after it, and nothing came back", [
        PAID, ("09:00:40", B, "20.00", "出", "85.00", "", "冲正"), ("09:01:00", C, "7.00", "进", "92.00", "SYN-8", "冲账")], "91.00"),
    ("no balance on the reversal, and nothing came back", [PAID, ("09:00:40", B, "20.00", "进", "", "", "冲正")], "84.00"),
    ("the flag and balance of a receipt rows before, and nothing came back", [
        ("09:00:00", B, "20.00", "进", "125.00", "", "转账"), ("09:00:10", C, "5.00", "进", "130.00", "", "转账"),
        ("09:00:20", C, "5.00", "出", "125.00", "", "转账"), ("09:00:40", B, "20.00", "进", "125.00", "", "冲正")], "124.00"),
    ("the time of day on the reversal alone, whose balance follows the row above it", [
        ("15:00:00", B, "20.00", "进", "125.00", "", "冲正"), ("2030-06-01", B, "20.00", "出", "105.00", "", "转账")], "104.00"),
    ("days after payments of that amount to two parties, one of them its own", [
        ("2030-05-28 09:00:00", B, "20.00", "出", "", "", "转账"), ("2030-05-28 10:00:00", C, "20.00", "出", "", "", "转账"),
        ("09:00:40", B, "20.00", "进", "", "", "冲正")], "104.00"),
    ("another amount", [PAID, ("09:00:40", B, "19.00", "进", "104.00", "", "冲正")], "103.00"),
])
def test_a_reversal_without_an_original_counts_and_is_marked(client, make_case, why, rows, after):
    paired, _, records = _book(client, make_case, rows, after)
    assert not paired, why
    row = next(row + 3 for row, item in enumerate(rows) if item[-1] == "冲正")
    assert records[row]["disposition"] == "imported" and records[row]["details"]["reversal_role"] == "reversal", why
    assert "possible_reversal_pair" in records[row]["details"], why


@pytest.mark.parametrize("why,day,back,after,paired", [
    ("the next day, under another number", "2030-05-31", ("20.00", "进", "105.00", "SYN-LONG-8", "冲正"), "104.00", True),
    ("a minus", "2030-05-31", ("-20.00", "出", "105.00", "SYN-LONG-8", "冲正"), "104.00", True),
    ("a week later", "2030-05-25", ("20.00", "进", "105.00", "", "冲正"), "104.00", True),
    ("more than a week later", "2030-05-24", ("20.00", "进", "105.00", "", "冲正"), "104.00", False),
    ("the balance goes on from elsewhere", "2030-05-31", ("20.00", "进", "130.00", "", "冲正"), "129.00", False),
    ("no balance written", "2030-05-31", ("20.00", "进", "", "", "冲正"), "104.00", False),
    ("a 冲账", "2030-05-31", ("20.00", "进", "105.00", "", "冲账"), "104.00", False),
    ("no such word", "2030-05-31", ("20.00", "进", "105.00", "", "转账"), "104.00", False),
])
def test_of_another_day_the_row_just_before_whose_balance_comes_back_is_the_original(
        client, make_case, why, day, back, after, paired):
    """Nothing stands between the two and the reversal names no party (ruling of 2026-12-24)."""
    rows = [("2030-05-01 08:00:00", C, "4.00", "进", "105.00", "SYN-1", "转账"),
            (f"{day} 17:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"), ("2030-06-01 07:00:00", "", *back)]
    table = [[clock, A, other, amount, flag, balance, "CNY", number, text] for clock, other, amount, flag, balance, number, text in (
        *rows, ("2030-06-01 23:00:00", C, "1.00", "出", after, "SYN-9", "转账"))]
    found, _, _ = _read(client, make_case, table)
    assert found == ({3, 4} if paired else set()), why


@pytest.mark.parametrize("why,number,text,between", [
    ("its text names a number the table does not hold", "", "冲正 原交易流水号：SYN-LONG-3", []),
    ("its number stands on a row of another amount", "SYN-1", "冲正", []),
    ("a row between has no time that can be read", "", "冲正", [("2030-13-31 18:00:00", C, "3.00", "出", "", "SYN-8", "转账")])])
def test_of_another_day_a_number_of_another_row_or_a_row_unread_leaves_it_open(client, make_case, why, number, text, between):
    rows = [("2030-05-31 08:00:00", C, "5.00", "进", "105.00", "SYN-1", "转账"), ("2030-05-31 17:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
            *between, ("2030-06-01 07:00:00", "", "20.00", "进", "105.00", number, text)]
    found, flows, _ = _read(client, make_case, [
        [clock, A, party, amount, flag, balance, "CNY", given, words] for clock, party, amount, flag, balance, given, words in rows])
    assert not found and (A, B, "20.00") in flows, why


@pytest.mark.parametrize("why,other,between", [
    ("it names another party", C, []),
    ("a row stands between, and the balance does not come back", "", [("2030-05-31 18:00:00", C, "3.00", "出", "82.00", "SYN-8", "转账")])])
def test_of_another_day_another_party_or_a_row_between_leaves_it_open(client, make_case, why, other, between):
    left = "102.00" if between else "105.00"
    rows = [("2030-05-31 08:00:00", C, "5.00", "进", "105.00", "SYN-1", "转账"), ("2030-05-31 17:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
            *between, ("2030-06-01 07:00:00", other, "20.00", "进", left, "", "冲正")]
    found, _, records = _read(client, make_case, [
        [clock, A, party, amount, flag, balance, "CNY", number, text] for clock, party, amount, flag, balance, number, text in rows])
    assert not found and "possible_reversal_pair" in records[len(rows) + 1]["details"], why


@pytest.mark.parametrize("why,rows,original", [
    ("the nearest", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "", "转账"), ("10:00:40", B, "20.00", "进", "85.00", "", "冲正")], 4),
    ("its number before the nearest", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "SYN-LONG-8", "转账"),
                                       ("10:00:40", B, "20.00", "进", "85.00", "SYN-LONG-7", "冲正")], 3),
    ("the number its text names before its own", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "SYN-LONG-8", "转账"),
                                                  ("10:00:40", B, "20.00", "进", "85.00", "SYN-LONG-8", "冲正 原交易流水号：SYN-LONG-7")], 3),
    ("the original's flag and balance copied past a row between", [
        PAID, ("09:00:10", C, "7.00", "出", "85.00", "SYN-8", "冲销"), ("09:00:40", B, "20.00", "出", "85.00", "", "冲销")], 3),
    ("the nearest of two to its party days ago", [
        ("2030-05-27 09:00:00", B, "20.00", "出", "", "", "转账"), ("2030-05-28 10:00:00", B, "20.00", "出", "", "", "转账"),
        ("09:00:40", B, "20.00", "进", "", "", "冲正")], 4),
    ("the same day before that number of its party months ago", [
        ("2030-01-15 09:00:00", B, "20.00", "出", "", "SYN-LONG-7", "转账"), ("09:00:00", B, "20.00", "出", "", "SYN-LONG-8", "转账"),
        ("09:00:40", B, "20.00", "进", "", "SYN-LONG-7", "冲正")], 4),
    ("the number its text says it is, with a colon", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "SYN-LONG-8", "转账"),
                                                      ("10:00:40", B, "20.00", "进", "85.00", "SYN-LONG-9", "冲正原交易，原流水号为：SYN-LONG-7")], 3),
    ("the number its text says it is", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "SYN-LONG-8", "转账"),
                                        ("10:00:40", B, "20.00", "进", "85.00", "SYN-LONG-9", "冲正原交易,原流水号为SYN-LONG-7")], 3),
    ("the same day before a number given out again", [
        ("2030-01-15 09:00:00", "", "20.00", "出", "", "SYN-LONG-7", "转账"), ("09:00:00", B, "20.00", "出", "", "SYN-LONG-8", "转账"),
        ("09:00:40", "", "20.00", "进", "", "SYN-LONG-7", "冲正")], 4),
    ("written the other way before one written alike", [
        (*PAID[:4], "", "", "转账"), ("10:00:00", B, "20.00", "进", "", "", "转账"), ("10:00:40", B, "20.00", "进", "", "", "冲正")], 3),
    ("the one the balance returns past", [
        ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", B, "20.00", "进", "105.00", "", "转账"),
        ("09:00:40", B, "20.00", "出", "85.00", "", "冲正")], 4),
    ("of one second, alike in all that is counted", [
        ("09:00:00", B, "20.00", "出", "", "", "转账"), ("09:00:00", B, "20.00", "出", "", "", "转账"),
        ("09:00:40", B, "20.00", "进", "", "", "冲正")], 4),
    ("of one second, two parties and nothing to tell", [
        ("09:00:00", B, "20.00", "出", "", "", "转账"), ("09:00:00", C, "20.00", "出", "", "", "转账"),
        ("09:00:40", "", "20.00", "进", "", "", "冲正")], None),
])
def test_which_row_a_reversal_takes_back(client, make_case, why, rows, original):
    paired, *_ = _book(client, make_case, rows, "")
    assert paired == ({original, 5} if original else set()), why


def test_of_one_second_and_two_parties_the_balance_settles_the_total_and_the_party_is_asked(client, make_case):
    """105 - 20 - 20 + 20 = 85: one payment stands. Which of the two came back the rows do not say (ruling of 2026-12-27)."""
    paired, _, records = _book(client, make_case, [
        ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", C, "20.00", "出", "65.00", "", "转账"),
        ("09:00:40", "", "20.00", "进", "85.00", "", "冲正")], "")
    assert paired == {4, 5} and "冲正没有写明冲正哪一笔" in str(records[3]["details"])


@pytest.mark.parametrize("kind,text,paired", [
    ("冲正", "转账", True), ("手机银行冲正", "", True), ("冲正/撤销", "", True),
    # One label of two kinds stands on postings of either; the row says nothing of itself.
    ("平台发起冲正（SYN）/联机批交易（SYN）", "通行费", False), ("冲正/转账", "", False), ("转账/冲正", "", False),
    ("冲正、转账", "", False), ("冲正或转账", "", False), ("冲正、撤销", "", True),
    ("平台发起冲正（SYN）/联机批交易（SYN）", "冲正", True), ("转账", "冲正/转账", True),
])
def test_what_the_banks_own_kind_of_posting_says(client, make_case, kind, text, paired):
    rows = [["2030-06-01 09:00:00", A, B, "20.00", "出", "85.00", "CNY", "", "转账", "转账"],
            ["2030-06-01 09:00:40", A, B, "20.00", "进", "105.00", "CNY", "", text, kind]]
    found, flows, _ = _read(client, make_case, rows, [*HEADERS, "交易类型"])
    assert (found, flows) == (({2, 3}, []) if paired else (set(), [OUT, BACK]))


@pytest.mark.parametrize("flag,amount,balance,moved", [
    ("出", "-20.00", "", BACK), ("出", "-20.00", "125.00", BACK), ("进", "20.00", "", BACK), ("出", "20.00", "125.00", BACK),
    ("进", "-20.00", "", OUT),
])
def test_a_reversal_without_an_original_moves_as_its_balance_or_its_flag_says(client, make_case, flag, amount, balance, moved):
    """By its balance; without one a minus takes back what its flag names, and a plain amount moves as flagged."""
    paired, flows, _ = _book(client, make_case, [("09:00:00", B, amount, flag, balance, "", "冲正")], "")
    assert not paired and flows == [moved]


def test_two_rows_that_both_say_so_and_moved_one_way_are_two_reversals(client, make_case):
    paired, _, records = _book(client, make_case, [
        ("09:00:00", B, "20.00", "进", "", "SYN-LONG-7", "转账撤销"), ("15:00:00", B, "20.00", "进", "", "SYN-LONG-7", "转账撤销")], "")
    assert not paired and {records[row]["details"]["reversal_role"] for row in (3, 4)} == {"reversal"}


def test_a_payment_after_the_reversal_is_never_its_original(client, make_case):
    """Interest posted at midnight does not take the clocks from the other rows of its day (review of a2bdcd8b, 1)."""
    rows = [["2030-06-01 00:00:00", A, C, "1.00", "进", "", "CNY", "", "结息"], ["2030-06-01 09:00:00", A, B, "20.00", "进", "", "CNY", "", "冲正"],
            ["2030-06-01 12:00:00", A, C, "3.00", "出", "", "CNY", "", "转账"], ["2030-06-01 15:00:00", A, B, "20.00", "出", "", "CNY", "", "转账"]]
    paired, flows, records = _read(client, make_case, rows)
    assert not paired and [flow for flow in flows if B in flow] == [OUT, BACK]
    assert records[3]["details"]["reversal_role"] == "reversal"
    rows[1], rows[3] = [rows[1][0], *rows[3][1:]], [rows[3][0], *rows[1][1:]]
    paired, flows, _ = _read(client, make_case, rows, name="In order")
    assert paired == {3, 5} and not [flow for flow in flows if B in flow]


@pytest.mark.parametrize("balance", ["", "500.00"])
def test_a_minus_that_names_a_reversal_keeps_its_flag_where_every_payment_bears_a_minus(client, make_case, balance):
    """The minus is how this table writes a payment, so it takes nothing back by itself. With no original and no balance
    to prove it, the row counts as its flag says and is marked; until 2026-12-24 it was turned round."""
    rows = [["2030-06-01 08:00:00", A, C, "100.00", "进", "100.00", "CNY", "", "转账"]] + [
        [f"2030-06-01 09:0{n}:00", A, C, f"-{n}.00", "出", left, "CNY", "", "转账"] for n, left in ((3, "97.00"), (4, "93.00"), (5, "88.00"))]
    paired, flows, records = _read(client, make_case, [*rows, ["2030-06-01 10:00:00", A, B, "-20.00", "出", balance, "CNY", "", "冲正"]])
    assert not paired and [flow for flow in flows if B in flow] == [OUT]
    details = records[6]["details"]
    assert details["reversal_role"] == "reversal"
    assert table_amount_sign.SUSPECT_FIELD in details, "the canvas marks what this field names"


def test_a_minus_that_names_a_reversal_still_finds_its_original_and_follows_a_balance(client, make_case):
    """The words are followed first: a payment of the amount to that party goes out with it, and a balance that returns
    is believed before the flag."""
    start = ["2030-06-01 08:00:00", A, C, "100.00", "进", "100.00", "CNY", "", "转账"]
    paid = [["2030-06-01 09:03:00", A, C, "-3.00", "出", "97.00", "CNY", "", "转账"],
            ["2030-06-01 09:04:00", A, C, "-4.00", "出", "93.00", "CNY", "", "转账"]]
    paired, flows, _ = _read(client, make_case, [start, *paid, ["2030-06-01 09:30:00", A, B, "-20.00", "出", "73.00", "CNY", "", "转账"],
                                                 ["2030-06-01 10:00:00", A, B, "-20.00", "出", "93.00", "CNY", "", "冲正"]])
    assert paired == {5, 6} and not [flow for flow in flows if B in flow]
    paired, flows, _ = _read(client, make_case, [start, *paid, ["2030-06-01 10:00:00", A, B, "-20.00", "出", "113.00", "CNY", "", "冲正"]],
                             name="Balance")
    assert not paired and [flow for flow in flows if B in flow] == [BACK]


@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_a_second_reversal_of_one_original_is_marked_in_the_registered_table(client, make_case, carrier):
    """The original went to the first; the second counts and waits for 2+1 (review of a2bdcd8b, 3)."""
    from test_table_cancellations import source, transaction
    blobs = source([transaction(), transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "", "收付标志": "", "交易流水号": "SYN-PAIR1"}),
                    *[transaction(**{"交易时间": f"2026-01-01 10:0{n}:00", "交易金额": "-10.00", "交易余额": "", "摘要说明": "冲正", "交易流水号": "SYN-PAIR1"})
                      for n in (2, 3)]])
    case_id = make_case("Second reversal")
    view, _ = _import(client, case_id, f"book.{carrier}", blobs[carrier == "zip"])
    records = _records(client, case_id, view)
    assert [records[row]["details"].get("reversal_role") for row in (3, 4, 5)] == ["reversed", "reversal", "reversal"]
    assert records[5]["disposition"] == "imported" and records[5]["details"]["possible_reversal_pair"] == ""


@pytest.mark.parametrize("amount,flag", [("20.00", "进"), ("-20.00", "出")])
def test_a_debt_whose_purchase_is_reversed(client, make_case, amount, flag):
    """A card's balance rises with the purchase and falls back with its reversal."""
    rows = [("08:00:00", C, "5.00", "出", "1005.00", "消费"), ("08:10:00", C, "7.00", "出", "1012.00", "消费"),
            ("08:20:00", C, "9.00", "出", "1021.00", "消费"), ("08:30:00", C, "4.00", "进", "1017.00", "还款"),
            ("09:00:00", B, "20.00", "出", "1037.00", "转账"), ("09:00:40", B, amount, flag, "1017.00", "冲正"),
            ("10:00:00", C, "3.00", "出", "1020.00", "消费")]
    paired, flows, _ = _read(client, make_case, [[f"2030-06-01 {clock}", A, other, much, way, left, "CNY", "", text]
                                                 for clock, other, much, way, left, text in rows])
    assert paired == {6, 7} and not [flow for flow in flows if B in flow]


@pytest.mark.parametrize("amount,flag", [("-20.00", "进"), ("20.00", "出")])
def test_a_ledger_flagged_the_wrong_way_round_pairs_as_it_moved(client, make_case, amount, flag):
    """Every flag stands against the balances: 进 20 was paid, and what came back stands as 进 -20 or 出 20."""
    interest = [[f"2030-0{month}-01 08:00:00", A, C, "0.01", "出", left, "CNY", "", "结息"]
                for month, left in ((2, "99.97"), (3, "99.98"), (4, "99.99"), (5, "100.00"))]
    rows = [("08:00:00", C, "50.00", "出", "150.00", "转账"), ("08:10:00", C, "7.00", "进", "143.00", "消费"),
            ("08:20:00", C, "9.00", "进", "134.00", "取现"), ("08:30:00", C, "4.00", "进", "130.00", "消费"),
            ("08:40:00", C, "20.00", "出", "150.00", "转账"), ("08:50:00", C, "10.00", "出", "160.00", "转账"),
            ("09:00:00", B, "20.00", "进", "140.00", "转账"), ("09:00:40", B, amount, flag, "160.00", "冲正"),
            ("10:00:00", C, "3.00", "进", "157.00", "消费")]
    paired, flows, _ = _read(client, make_case, interest + [[f"2030-06-01 {clock}", A, other, much, way, left, "CNY", "", text]
                                                            for clock, other, much, way, left, text in rows])
    assert paired == {12, 13} and not [flow for flow in flows if B in flow]


def test_the_days_of_a_book_without_clocks_run_down_the_page(client, make_case):
    """The two rows of the 1st pair, not the reversal with the like receipt printed after it."""
    rows = [["2030-06-01", A, B, "20.00", "出", "85.00", "CNY", "", "转账"], ["2030-06-01", A, B, "20.00", "出", "105.00", "CNY", "", "冲正"],
            ["2030-06-01", A, B, "20.00", "进", "125.00", "CNY", "", "转账"], ["2030-06-02", A, C, "5.00", "出", "120.00", "CNY", "", "转账"]]
    first = [["2030-05-31", A, C, "5.00", "进", "105.00", "CNY", "", "转账"]]
    paired, flows, _ = _read(client, make_case, first + rows)
    assert paired == {3, 4} and [flow for flow in flows if B in flow] == [BACK]
    paired, flows, _ = _read(client, make_case, (first + rows)[::-1], name="Upwards")
    assert paired == {4, 5} and [flow for flow in flows if B in flow] == [BACK]


def test_a_table_printed_twice_pairs_each_copy(client, make_case):
    """The copy of the reversal above it is no row whose balance it left as it was."""
    rows = [["2030-06-01 09:00:00", A, B, "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
            ["2030-06-01 09:00:20", A, C, "3.00", "出", "82.00", "CNY", "SYN-8", "转账"],
            ["2030-06-01 09:00:40", A, B, "20.00", "进", "102.00", "CNY", "", "冲正"]]
    paired, flows, _ = _read(client, make_case, rows + rows)
    assert paired == {2, 4, 5, 7} and not [flow for flow in flows if B in flow]


@pytest.mark.parametrize("carrier", ["csv", "xlsx"])
def test_a_file_imported_again_by_another_reading_never_adds_a_row_a_pair_took_out(client, database, make_case, monkeypatch, carrier):
    """The pair stays out when the same file comes again and is read without its reversal (review of 9c16600a, 2)."""
    from test_signed_amount_direction import _xlsx
    case_id = make_case("Again")
    rows = [["2030-06-01 09:00:00", A, B, "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
            ["2030-06-01 09:00:40", A, B, "20.00", "进", "105.00", "CNY", "SYN-LONG-7", "冲正"],
            ["2030-06-01 10:00:00", A, C, "3.00", "出", "102.00", "CNY", "SYN-8", "转账"]]
    blob = _csv(HEADERS, rows) if carrier == "csv" else _xlsx(HEADERS, rows, text=True)
    _import(client, case_id, f"book.{carrier}", blob)
    assert _money_flows(client, case_id) == [(A, C, "3.00")]
    monkeypatch.setattr(table_amount_sign, "reversal", lambda text: False)
    _import(client, case_id, f"again.{carrier}", blob)
    assert _money_flows(client, case_id) == [(A, C, "3.00")]


def test_a_column_that_marks_reversals_says_so_too(client, make_case):
    paired, flows, _ = _read(client, make_case, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "", "CNY", "000123", "转账", "否"],
        ["2030-06-01 09:00:40", A, B, "20.00", "进", "", "CNY", "000123", "转账", "是"]], [*HEADERS, "是否冲正"])
    assert paired == {2, 3} and not flows


@pytest.mark.parametrize("text,said", [
    ("冲正", True), ("沖正", True), ("冲正0001/转账", True), ("转账/冲正", True), ("网银转账冲正/货款", True), ("自动冲正服务", True),
    ("汇款业务撤销", True), ("POS撤销", True), ("已撤销", True), ("冲销 网银转账", True), ("统一冲抹账", True), ("抹帐", True), ("抹帳", True), ("退款；冲正", True),
    ("冲正失败后重新冲正", True), ("无 冲正", True),
    ("未冲正", False), ("无冲正", False), ("冲正失败", False), ("冲正未成功", False), ("冲正处理中", False), ("不可撤销", False), ("撤销协议", False),
    ("协议已撤销", False), ("撤销授信额度", False), ("额度撤销", False), ("撤销预约", False), ("预授权撤销", False), ("消费撤销/退货", False),
    ("退汇", False), ("退款", False), ("退货", False), ("转账", False), ("", False),
])
def test_what_says_a_row_is_a_reversal(text, said):
    assert table_amount_sign.reversal(text) is said


def test_a_reversal_word_in_a_place_or_a_name_says_nothing(client, make_case):
    headers = ["交易时间", "本方账号", "对方账号", "对方户名", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要",
               "商户名称", "交易网点名称", "交易发生地"]
    word = "合成撤销冲正"
    rows = [["2030-06-01 09:00:00", A, B, "合成甲", "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账", "", "", ""],
            *([f"2030-06-01 09:0{at}:00", A, B, word if at == 1 else "合成甲", "20.00", way, balance, "CNY", "SYN-LONG-7", "转账",
               *(word if at == place else "" for place in (2, 3, 4))]
              for at, way, balance in ((1, "进", "105.00"), (2, "出", "85.00"), (3, "进", "105.00"), (4, "出", "85.00")))]
    paired, flows, records = _read(client, make_case, rows, headers)
    assert not paired and len(flows) == 5
    assert not any("reversal_role" in record["details"] for record in records.values())


@pytest.mark.parametrize("cards,paired", [(("_1", "_2"), False), (("_1", "_1"), True), (("_1", ""), True), (("", ""), True)])
def test_a_reversal_stays_in_its_subaccount(client, make_case, cards, paired):
    """Each subaccount keeps a balance of its own; a row that names none may stand in any."""
    card = "6200000000000000019"
    found, *_ = _read(client, make_case, [
        ["2030-06-01 07:00:00", A, card + "_2", B, "7.00", "进", "7.00", "CNY", "SYN-LONG-0", "转账"],
        ["2030-06-01 08:00:00", A, card + "_1", B, "100.00", "进", "100.00", "CNY", "SYN-LONG-1", "转账"],
        ["2030-06-01 09:00:00", A, card + cards[0], "", "20.00", "出", "80.00", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:00:20", A, card + cards[1], "", "20.00", "进", "100.00", "CNY", "SYN-LONG-7", "冲正"]],
        ["交易时间", "本方账号", "本方卡号", *HEADERS[2:]])
    assert found == ({4, 5} if paired else set())


def test_two_named_parties_without_accounts_are_a_pair_where_the_balance_comes_back(client, make_case):
    """Whatever party the 冲正 names: the balance is exactly what stood before the payment (ruling of 2026-12-27). The
    whole case settles it, so the file itself leaves both rows in."""
    headers = ["交易时间", "本方账号", "对方户名", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    paired, flows, _ = _read(client, make_case, [
        ["2030-06-01 09:00:00", A, "合成甲", "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:00:40", A, "合成乙", "20.00", "进", "105.00", "CNY", "SYN-LONG-7", "冲正"]], headers)
    assert not paired and flows == []


def test_rows_that_only_share_a_number_survive_a_case_package(client, make_case):
    from test_mirror_pending_groups import export_import
    case_id = make_case("Package")
    headers = [name for name in HEADERS if name != "余额"]
    _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "进", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:30:00", A, B, "20.00", "出", "CNY", "SYN-LONG-7", "转账"]]))
    assert _money_flows(client, case_id) == [OUT, BACK]
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == [OUT, BACK]


@pytest.mark.parametrize("cell", ["", "—", "####"])
@pytest.mark.parametrize("day", ["2030-06-01", "2030-06-01 09:00:00"])
def test_a_row_of_one_moment_without_an_amount_stops_no_other(client, make_case, cell, day):
    """The rows bear one date, so the balances say which way the page runs: a row whose amount is empty or
    broken has none to say, waits, and the others count."""
    paired, flows, _ = _read(client, make_case, [
        [day, A, B, "500.00", "进", "500.00", "CNY", "", "转账"], [day, A, B, cell, "出", "400.00", "CNY", "", "转账"],
        [day, A, B, "30.00", "出", "370.00", "CNY", "", "转账"]])
    assert not paired and sorted(amount for *_, amount in flows) == ["30.00", "500.00"]


@pytest.mark.parametrize("reverse", [False, True])
def test_a_reversal_of_one_moment_pairs_in_a_feedback_table_of_a_folder(client, make_case, reverse):
    # The strict pairing of these columns proves nothing of one moment; the row that says so is paired as anywhere.
    from test_feedback_cancellations import round_trip
    from test_feedback_time_precision import complete, flows, upload
    rows = round_trip()
    for row, value in zip(rows, [".099999", ".1", ".100000"]):
        row["交易时间"] = "2026-01-01 10:00:00" + value
    case_id = make_case("One moment")
    view, _ = upload(client, case_id, "table-directory", rows[::-1] if reverse else rows)
    assert complete(client, case_id, view)["stage"] == "done"
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert sum(record["reason_code"] == "reversal_pair" for record in records) == 2
    assert [item["amount"] for item in flows(client, case_id)["items"]] == ["1.00"]


def test_a_file_without_a_table_of_transactions_is_read(client, make_case):
    from test_automatic_table_import import preview
    case_id = make_case("No transactions")
    freeze = "银行名称,账号,冻结措施类型,冻结金额,冻结机关,冻结开始日期,冻结截止日期,措施序号,备注\n合成银行,SYN-0001,合成措施,9999.99,合成机关,2025-02-01,2025-03-01,SYN-FR-01,冲正\n"
    summary = preview(client, case_id, freeze.encode(), "freeze.csv")["table_summary"]
    assert (summary["accepted"], summary["unresolved"], summary["auxiliary"]) == (0, 0, 1)


NAMED = ["交易时间", "本方账号", "对方账号", "对方户名", "交易金额", "收付标志", "交易币种", "摘要"]


@pytest.mark.parametrize("blank", ["", "-", "0", "无", "NULL"])
def test_a_placeholder_account_makes_no_two_parties_one(client, make_case, blank):
    """The names decide where both accounts are written -, 0 or 无: they name nobody."""
    def row(day, name, amount, way, text="转账"):
        return [f"2030-06-{day} 09:00:00", A, blank, name, amount, way, "CNY", text]
    other = [row("01", "合成丙", "1.00", "出"), row("02", "合成丙", "2.00", "出")]
    paired, _, records = _read(client, make_case, [
        *other, row("04", "合成甲", "20.00", "出"), row("05", "合成乙", "20.00", "进", "冲正")], NAMED, "Two names")
    assert not paired and all(record["disposition"] == "imported" for record in records.values())
    assert table_amount_sign.SUSPECT_FIELD in records[5]["details"]
    same = [row("04", name, "20.00", way, text) for name, way, text in (
        ("合成乙", "出", "转账"), ("合成甲", "出", "转账"), ("合成乙", "进", "冲正"))]
    for hour, line in zip(("09", "10", "11"), same):
        line[0] = f"2030-06-04 {hour}:00:00"
    paired, _, _ = _read(client, make_case, [*other, *same], NAMED, "The named one")
    assert paired == {4, 6}


def test_another_reversal_written_without_a_minus_leaves_the_notation(client, make_case):
    """Every payment of the table bears a minus: a reversal that does not is no payment written otherwise."""
    def row(hour, other, amount, text="转账"):
        return [f"2030-06-01 {hour}:00:00", A, other, "", amount, "出", "CNY", text]
    _, flows, _ = _read(client, make_case, [row("09", C, "-3.00"), row("10", C, "-4.00"), row("11", C, "-5.00"),
                                            row("15", B, "-20.00", "冲正"), row("16", B, "7.00", "冲正")], NAMED)
    assert (A, B, "20.00") in flows


@pytest.mark.parametrize("code", ["2", "02"])
def test_a_table_of_two_amount_columns_with_an_unsuccessful_row_and_no_balance_is_read(client, make_case, code):
    """A row recorded as not successful beside a reversal without its original, in a table without a balance."""
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "是否成功", "交易币种", "摘要"]
    good = code.replace("2", "1")
    rows = [["2030-06-01 08:00:00", A, C, "10.00", "", good, "CNY", "转账"],
            ["2030-06-01 09:00:00", A, C, "", "3.00", good, "CNY", "转账"],
            ["2030-06-01 10:00:00", A, B, "", "20.00", code, "CNY", "转账"],
            ["2030-06-01 11:00:00", A, B, "7.00", "", good, "CNY", "冲正"]]
    paired, flows, records = _read(client, make_case, rows, headers)
    assert not paired and sorted(flows) == sorted([(C, A, "10.00"), (A, C, "3.00"), (B, A, "7.00")])
    assert table_amount_sign.SUSPECT_FIELD in records[5]["details"]


@pytest.mark.parametrize("word", ["冲正", "撤销", "冲账"])
@pytest.mark.parametrize("flags", ["出出", "进进", "出进", "进出"])
@pytest.mark.parametrize("clock", ["09:00:00", "09:00:40"], ids=["one moment", "later"])
def test_two_rows_the_balance_moves_one_way_are_no_reversal(client, make_case, word, flags, clock):
    """300 in and 300 in again: whatever the second says, nothing came back; both count and it is marked."""
    def row(time, amount, way, balance, text="转账"):
        return [f"2030-06-01 {time}", A, "", amount, way, balance, "CNY", "", text]
    table = [row("08:00:00", "700.00", "进", "88700.00"), row("09:00:00", "300.00", flags[0], "89000.00"),
             row(clock, "300.00", flags[1], "89300.00", word)]
    paired, flows, records = _read(client, make_case, table)
    assert not paired and [flow[-1] for flow in flows].count("300.00") == 2, flows
    # 冲账 is also a word for settling a debt: alone it says no reversal and is not marked.
    assert (table_amount_sign.SUSPECT_FIELD in records[4]["details"]) == (word != "冲账")


def test_a_reversal_of_one_moment_that_returns_the_balance_still_pairs(client, make_case):
    def row(time, amount, way, balance, text="转账"):
        return [f"2030-06-01 {time}", A, "", amount, way, balance, "CNY", "", text]
    paired, flows, _ = _read(client, make_case, [
        row("08:00:00", "700.00", "进", "88700.00"), row("09:00:00", "300.00", "出", "88400.00"),
        row("09:00:00", "300.00", "出", "88700.00", "冲正")])
    assert paired == {3, 4} and len(flows) == 1
