"""One number and opposite directions are no reversal (2026-12-23): wording, a minus or the balances must say so."""

from decimal import Decimal

import pytest

from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _records

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
BEFORE, AFTER = ("08:00:00", C, "5.00", "进", "105.00", "SYN-0", "转账"), ("12:00:00", C, "1.00", "出", None, "SYN-9", "转账")


def _book(client, make_case, rows, after="104.00"):
    case_id = make_case("Reversal evidence")
    last = [*AFTER[:4], after, *AFTER[5:]]
    table = [[f"2030-06-01 {clock}" if ":" in clock else clock, A, other, amount, flag, balance, "CNY", number, text]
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
    ("the clock for a number", [("09:00:00", B, "20.00", "出", "85.00", "20300601090000", "转账"),
                               ("09:00:40", B, "20.00", "进", "105.00", "20300601090000", "转账")], "104.00"),
    ("no number, one party, seconds apart", [("09:00:00", B, "20.00", "出", "85.00", "", "转账"),
                                             ("09:00:40", B, "20.00", "进", "105.00", "", "转账")], "104.00"),
    ("no balance to read", [("09:00:00", B, "20.00", "出", "", "SYN-LONG-7", "转账"),
                            ("09:00:40", B, "20.00", "进", "", "SYN-LONG-7", "转账")], "104.00"),
    ("one date, either order", [("2030-06-01", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账"),
                                ("2030-06-01", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                ("2030-06-01", C, "20.00", "进", "105.00", "SYN-6", "转账")], "104.00"),
    ("an amount nobody can read just after", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                              ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账"),
                                              ("09:01:00", C, "待查", "出", "99.00", "SYN-5", "转账")], "98.00"),
    ("a row without a balance between", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                         ("09:00:20", C, "3.00", "出", "", "SYN-5", "转账"),
                                         ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")], "104.00"),
    ("one second, either order", [("09:00:00", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账"),
                                  ("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                  ("09:00:00", C, "20.00", "出", "85.00", "SYN-6", "转账")], "84.00"),
    ("an amount nobody can read between", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"), ("09:00:20", C, "待查", "出", "99.00", "SYN-5", "转账"),
                                           ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")], "104.00"),
    ("an amount nobody can read just before", [("08:59:00", C, "待查", "出", "99.00", "SYN-5", "转账"), ("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"),
                                               ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")], "104.00"),
    ("an amount nobody can read last but one", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"), ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账"),
                                                ("09:01:00", C, "待查", "出", "99.00", "SYN-5", "转账")], "104.00"),
    ("a time nobody can read between", [("09:00:00", B, "20.00", "出", "85.00", "SYN-LONG-7", "转账"), ("时间不详", C, "3.00", "出", "82.00", "SYN-5", "转账"),
                                        ("09:00:40", B, "20.00", "进", "105.00", "SYN-LONG-7", "转账")], "104.00"),
])
def test_without_evidence_both_rows_count(client, make_case, why, rows, after):
    paired, flows = _book(client, make_case, rows, after)
    assert not paired, why
    assert flows == sorted([(C, A, "5.00"), (A, C, "1.00")] + [
        (A, other, amount) if flag == "出" else (other, A, amount) for clock, other, amount, flag, *_ in rows if amount != "待查" and clock != "时间不详"]), why


PAIR = [["2030-06-01 08:00:00", A, C, "5.00", "进", "105.00", "CNY", "SYN-0", "转账"],
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:00:40", A, B, "20.00", "进", "105.00", "CNY", "SYN-LONG-7", "转账"]]


@pytest.mark.parametrize("tail,paired", [
    ([], True),                                                                                         # nothing after
    ([["2030-06-01 10:00:00", A, C, "待查", "出", "99.00", "CNY", "SYN-5", "转账"]], False),             # not read
    ([HEADERS, ["2030-06-01 10:00:00", A, C, "1.00", "出", "64.00", "CNY", "SYN-9", "转账"]], False),   # next page
])
def test_what_ends_the_ledger_behind_the_pair(client, make_case, tail, paired):
    case_id = make_case("Ledger end")
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, [*PAIR, *tail]))
    found = {row for row, record in _records(client, case_id, view).items() if record["reason_code"] == "reversal_pair"}
    assert found == ({3, 4} if paired else set())


def _signed(client, make_case, rows, start="105.00", clocks=("00", "01")):
    """Two rows (flag, amount, balance) under one number after two plain payments; what they came to."""
    case_id = make_case("Minus evidence")
    plain = [["2030-06-01 07:00:00", A, C, "1.00", "出", "109.00", "CNY", "SYN-A", "转账"],
             ["2030-06-01 07:30:00", A, C, "2.00", "出", "107.00", "CNY", "SYN-B", "转账"],
             ["2030-06-01 07:40:00", A, C, "2.00", "出", start, "CNY", "SYN-C", "转账"]]
    body = [[f"2030-06-01 09:{clocks[n]}:00", A, B, amount, flag, balance, "CNY", "SYN-LONG-7", "转账"]
            for n, (flag, amount, balance) in enumerate(rows)]
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, [*plain, *body]))
    paired = {row for row, record in _records(client, case_id, view).items() if record["reason_code"] == "reversal_pair"}
    return paired, [flow for flow in _money_flows(client, case_id) if C not in flow]


@pytest.mark.parametrize("rows,paired,flows", [
    ([("出", "20.00", "85.00"), ("出", "-20.00", "105.00")], True, []),      # paid, taken back
    ([("进", "20.00", "125.00"), ("进", "-20.00", "105.00")], True, []),     # received, taken back
    ([("进", "20.00", "125.00"), ("出", "-20.00", "145.00")], False, [(B, A, "20.00")] * 2),   # received twice
    ([("出", "20.00", "85.00"), ("进", "-20.00", "65.00")], False, [(A, B, "20.00")] * 2),     # paid twice
    ([("出", "20.00", "85.00"), ("出", "-20.00", "65.00")], False, [(A, B, "20.00")] * 2),    # the balance says it was paid again
])
def test_a_minus_pairs_only_the_row_it_takes_back(client, make_case, rows, paired, flows):
    found, booked = _signed(client, make_case, rows)
    assert found == ({5, 6} if paired else set()) and booked == flows


@pytest.mark.parametrize("rows,clocks,paired", [
    ([("出", "-20.00", "125.00"), ("出", "20.00", "105.00")], ("00", "01"), False),   # returned, then paid anew
    ([("出", "-20.00", "125.00"), ("出", "20.00", "105.00")], ("00", "00"), False),   # the balances say the same
    ([("出", "20.00", "85.00"), ("出", "-20.00", "105.00")], ("00", "00"), True),
    ([("出", "-20.00", "105.00"), ("出", "20.00", "85.00")], ("00", "00"), True),     # written the other way up
    ([("出", "20.00", ""), ("出", "-20.00", "")], ("00", "00"), False),               # nothing says which came first
    ([("出", "20.00", ""), ("出", "-20.00", "")], ("00", "01"), True),
])
def test_a_minus_takes_back_only_what_was_paid_before_it(client, make_case, rows, clocks, paired):
    found, flows = _signed(client, make_case, rows, clocks=clocks)
    assert found == ({5, 6} if paired else set())
    assert (A, B, "20.00") not in flows if paired else (A, B, "20.00") in flows


@pytest.mark.parametrize("clock", ["2030-06-01 09:00:00", "2030-06-01"])
@pytest.mark.parametrize("start,rows", [
    ("90.00", [(C, "20.00", "70.00"), (B, "-20.00", "90.00"), (C, "-10.00", "100.00"), (B, "20.00", "80.00")]),  # returned first
    ("105.00", [(C, "20.00", "85.00"), (B, "-20.00", "105.00"), (B, "20.00", "85.00")]),                       # either way
])
def test_a_third_row_of_that_moment_may_be_what_was_taken_back(client, make_case, clock, start, rows):
    case_id = make_case("One moment")
    plain = [[f"2030-05-0{n} 07:00:00", A, C, "1.00", "出", f"{Decimal(start) + 3 - n}", "CNY", f"SYN-P{n}", "转账"] for n in (1, 2, 3)]
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, [*plain, *[
        [clock, A, other, amount, "出", balance, "CNY", "SYN-LONG-7" if other == B else f"SYN-{n}", "转账"]
        for n, (other, amount, balance) in enumerate(rows)]]))
    assert not [row for row, record in _records(client, case_id, view).items() if record["reason_code"] == "reversal_pair"]
    assert (A, B, "20.00") in _money_flows(client, case_id)


def test_a_debt_whose_purchase_comes_straight_back(client, make_case):
    """A card's balance rises with the purchase and falls back with it."""
    case_id = make_case("Debt")
    rows = [("08:00:00", C, "5.00", "出", "1005.00", "SYN-0", "消费"), ("08:10:00", C, "7.00", "出", "1012.00", "SYN-1", "消费"),
            ("08:20:00", C, "9.00", "出", "1021.00", "SYN-2", "消费"), ("08:30:00", C, "4.00", "进", "1017.00", "SYN-3", "还款"),
            ("09:00:00", B, "20.00", "出", "1037.00", "SYN-LONG-7", "转账"), ("09:00:40", B, "20.00", "进", "1017.00", "SYN-LONG-7", "转账"),
            ("10:00:00", C, "3.00", "出", "1020.00", "SYN-4", "消费")]
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, [
        [f"2030-06-01 {clock}", A, other, amount, flag, balance, "CNY", number, text]
        for clock, other, amount, flag, balance, number, text in rows]))
    assert {row for row, record in _records(client, case_id, view).items() if record["reason_code"] == "reversal_pair"} == {6, 7}


def test_a_ledger_written_the_wrong_way_round_pairs_as_it_moved(client, make_case):
    """Every flag against the balances: 进 20 was paid, 进 -20 came back; 出 10 was received."""
    case_id = make_case("Wrong way round")
    interest = [[f"2030-0{month}-01 08:00:00", A, C, "0.01", "出", balance, "CNY", f"SYN-I{month}", "结息"]
                for month, balance in ((2, "99.97"), (3, "99.98"), (4, "99.99"), (5, "100.00"))]
    rows = [("08:00:00", C, "50.00", "出", "150.00", "SYN-0", "转账"), ("08:10:00", C, "7.00", "进", "143.00", "SYN-1", "消费"),
            ("08:20:00", C, "9.00", "进", "134.00", "SYN-2", "取现"), ("08:30:00", C, "4.00", "进", "130.00", "SYN-3", "消费"),
            ("08:40:00", C, "20.00", "出", "150.00", "SYN-4", "转账"),
            ("08:50:00", C, "10.00", "出", "160.00", "SYN-6", "转账"),
            ("09:00:00", B, "20.00", "进", "140.00", "SYN-LONG-7", "转账"), ("09:00:40", B, "-20.00", "进", "160.00", "SYN-LONG-7", "转账"),
            ("10:00:00", C, "3.00", "进", "157.00", "SYN-5", "消费")]
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, [*interest, *[
        [f"2030-06-01 {clock}", A, other, amount, flag, balance, "CNY", number, text]
        for clock, other, amount, flag, balance, number, text in rows]]))
    assert {row for row, record in _records(client, case_id, view).items() if record["reason_code"] == "reversal_pair"} == {12, 13}
    assert not [flow for flow in _money_flows(client, case_id) if B in flow]


def test_a_short_counter_named_by_the_reversal_is_no_original_of_another_day(client, make_case):
    case_id = make_case("Short named original")
    headers = [name for name in HEADERS if name != "余额"]
    _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", "123", "转账"],
        ["2030-06-03 09:00:00", A, B, "20.00", "进", "CNY", "456", "冲正 原交易流水号：123"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (B, A, "20.00")]


def test_rows_that_only_share_a_number_survive_a_case_package(client, make_case):
    from test_mirror_pending_groups import export_import
    case_id = make_case("Package")
    headers = [name for name in HEADERS if name != "余额"]
    _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "进", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:30:00", A, B, "20.00", "出", "CNY", "SYN-LONG-7", "转账"]]))
    assert _money_flows(client, case_id) == [(A, B, "20.00"), (B, A, "20.00")]
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == [(A, B, "20.00"), (B, A, "20.00")]


@pytest.mark.parametrize("number,day,paired", [("000123", "01", True), ("000123", "02", False), ("SYN-LONG-7", "02", True)])
def test_wording_pairs_a_short_counter_only_within_its_day(client, make_case, number, day, paired):
    case_id = make_case("Short counter")
    headers = [name for name in HEADERS if name != "余额"]
    view, _ = _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 09:00:00", A, B, "20.00", "出", "CNY", number, "转账"],
        ["2030-06-01 09:30:00", A, C, "3.00", "出", "CNY", "SYN-8", "转账"],
        [f"2030-06-{day} 10:00:00", A, B, "20.00", "进", "CNY", number, "冲正"]]))
    assert _money_flows(client, case_id) == sorted([(A, C, "3.00")] + ([] if paired else [(A, B, "20.00"), (B, A, "20.00")]))


def test_two_named_parties_without_accounts_are_no_pair(client, make_case):
    case_id = make_case("Named parties")
    headers = ["交易时间", "本方账号", "对方户名", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    view, _ = _import(client, case_id, "book.csv", _csv(headers, [
        ["2030-06-01 08:00:00", A, "合成丙", "5.00", "进", "105.00", "CNY", "SYN-0", "转账"],
        ["2030-06-01 09:00:00", A, "合成甲", "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:00:40", A, "合成乙", "20.00", "进", "105.00", "CNY", "SYN-LONG-7", "转账"]]))
    assert not [row for row in _records(client, case_id, view).values() if row["reason_code"] == "reversal_pair"]
    assert sorted(amount for *_, amount in _money_flows(client, case_id)) == ["20.00", "20.00", "5.00"]
