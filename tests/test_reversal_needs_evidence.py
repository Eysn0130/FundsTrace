"""One number and opposite directions are no reversal (2026-12-23): wording, a minus or the balances must say so."""

import pytest

from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _records

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
BEFORE, AFTER = ("08:00:00", C, "5.00", "进", "105.00", "SYN-0", "转账"), ("12:00:00", C, "1.00", "出", None, "SYN-9", "转账")


def _book(client, make_case, rows, after="104.00"):
    case_id = make_case("Reversal evidence")
    last = [*AFTER[:4], after, *AFTER[5:]]
    table = [[f"2030-06-01 {clock}" if len(clock) < 9 else clock, A, other, amount, flag, balance, "CNY", number, text]
             for clock, other, amount, flag, balance, number, text in (BEFORE, *rows, last)]
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, table))
    records = _records(client, case_id, view)
    return {row for row, record in records.items() if record["reason_code"] == "reversal_pair"}, _money_flows(client, case_id)


def test_a_payment_whose_balance_comes_straight_back_is_a_reversal(client, make_case):
    paired, flows = _book(client, make_case, [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                              ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")])
    assert paired == {3, 4} and flows == [(A, C, "1.00"), (C, A, "5.00")]


@pytest.mark.parametrize("why,rows,after", [
    ("received first, then paid on", [("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"),
                                      ("09:00:40", B, "20.00", "出", "105.00", "SYN-LONG-7", "转账")], "104.00"),
    ("another posting between", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                 ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"),
                                 ("09:00:40", B, "20.00", "进", "102.00", "SYN-LONG-7", "转账")], "101.00"),
    ("a row left out just before", [("09:00:00", B, "20.00", "出", "65.00", "SYN-LONG-7", "转账"),
                                    ("09:00:40", B, "20.00", "进", "85.00", "SYN-LONG-7", "转账")], "84.00"),
    ("a row left out just after", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                   ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")], "64.00"),
    ("a counter for a number", [("09:00:00", B, "20.00", "出", "85.00", "000123", "转账"),
                                ("09:00:40", B, "20.00", "进", "105.00", "000123", "转账")], "104.00"),
    ("the date for a number", [("09:00:00", B, "20.00", "出", "85.00", "20300601090000", "转账"),
                               ("09:00:40", B, "20.00", "进", "105.00", "20300601090000", "转账")], "104.00"),
    ("no number, one party, seconds apart", [("09:00:00", B, "20.00", "出", "85.00", "", "转账"),
                                             ("09:00:40", B, "20.00", "进", "105.00", "", "转账")], "104.00"),
    ("no balance to read", [("09:00:00", B, "20.00", "出", "", "SYN-LONG-7", "转账"),
                            ("09:00:40", B, "20.00", "进", "", "SYN-LONG-7", "转账")], "104.00"),
    ("one second, either order", [("09:00:00", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账"),
                                  ("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                  ("09:00:00", C, "20.00", "出", "85.00", "SYN-6", "转账")], "84.00"),
])
def test_without_evidence_both_rows_count(client, make_case, why, rows, after):
    paired, flows = _book(client, make_case, rows, after)
    assert not paired, why
    assert flows == sorted([(C, A, "5.00"), (A, C, "1.00")] + [
        (A, other, amount) if flag == "出" else (other, A, amount) for _, other, amount, flag, *_ in rows]), why


@pytest.mark.parametrize("number,day,paired", [("000123", "01", True), ("000123", "02", False), ("SYN-LONG-7", "02", True)])
def test_wording_pairs_a_short_counter_only_within_its_day(client, make_case, number, day, paired):
    case_id = make_case("Short counter")
    headers = [name for name in HEADERS if name != "余额"]
    view, _ = _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", number, "转账"],
        ["2030-06-01 09:30:00", A, C, "3.00", "出", "CNY", "SYN-8", "转账"],
        [f"2030-06-{day} 10:00:00", A, B, "20.00", "进", "CNY", number, "冲正"]]))
    assert (len(_money_flows(client, case_id)) == 1) is paired


def test_two_named_parties_without_accounts_are_no_pair(client, make_case):
    case_id = make_case("Named parties")
    headers = ["交易时间", "本方账号", "对方户名", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    view, _ = _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 08:00:00", A, "合成丙", "5.00", "进", "105.00", "CNY", "SYN-0", "转账"],
        ["2030-06-01 09:00:00", A, "合成甲", "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:00:40", A, "合成乙", "20.00", "进", "105.00", "CNY", "SYN-LONG-7", "转账"]]))
    assert not [row for row in _records(client, case_id, view).values() if row["reason_code"] == "reversal_pair"]
