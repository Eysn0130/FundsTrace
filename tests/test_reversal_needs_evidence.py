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
    ("only a row days before, nothing else to tie them", [
        ("2030-05-29 09:00:00", B, "20.00", "出", "", "", "转账"), ("09:00:00", C, "3.00", "出", "", "SYN-8", "转账"),
        ("09:00:40", B, "20.00", "进", "", "", "冲正")], "104.00"),
    # 50.00 -> 70.00 took back a payment of 20.00 the export leaves out; the receipt of that amount stays.
    ("what it took back is not in the table", [
        ("09:00:00", B, "20.00", "进", "125.00", "SYN-LONG-7", "转账"), ("11:00:00", C, "50.00", "出", "75.00", "SYN-8", "转账"),
        ("11:00:40", B, "20.00", "出", "75.00", "", "冲正")], "74.00"),
    ("another amount", [PAID, ("09:00:40", B, "19.00", "进", "104.00", "", "冲正")], "103.00"),
])
def test_a_reversal_without_an_original_counts_and_is_marked(client, make_case, why, rows, after):
    paired, _, records = _book(client, make_case, rows, after)
    assert not paired, why
    row = next(row + 3 for row, item in enumerate(rows) if item[-1] == "冲正")
    assert records[row]["disposition"] == "imported" and records[row]["details"]["reversal_role"] == "reversal", why
    assert "possible_reversal_pair" in records[row]["details"], why


@pytest.mark.parametrize("why,rows,original", [
    ("the nearest", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "", "转账"), ("10:00:40", B, "20.00", "进", "85.00", "", "冲正")], 4),
    ("its number before the nearest", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "SYN-LONG-8", "转账"),
                                       ("10:00:40", B, "20.00", "进", "85.00", "SYN-LONG-7", "冲正")], 3),
    ("the number its text names before its own", [PAID, ("10:00:00", B, "20.00", "出", "65.00", "SYN-LONG-8", "转账"),
                                                  ("10:00:40", B, "20.00", "进", "85.00", "SYN-LONG-8", "冲正 原交易流水号：SYN-LONG-7")], 3),
    ("written the other way before one written alike", [
        (*PAID[:4], "", "", "转账"), ("10:00:00", B, "20.00", "进", "", "", "转账"), ("10:00:40", B, "20.00", "进", "", "", "冲正")], 3),
    ("the one the balance returns past", [
        ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", B, "20.00", "进", "105.00", "", "转账"),
        ("09:00:40", B, "20.00", "出", "85.00", "", "冲正")], 4),
    ("of one second and two parties, whichever the balance returns past", [
        ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", C, "20.00", "出", "65.00", "", "转账"),
        ("09:00:40", "", "20.00", "进", "85.00", "", "冲正")], None),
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


@pytest.mark.parametrize("kind,text,paired", [
    ("冲正", "转账", True), ("手机银行冲正", "", True), ("冲正/撤销", "", True),
    # One label of two kinds stands on postings of either; the row says nothing of itself.
    ("平台发起冲正（SYN）/联机批交易（SYN）", "通行费", False), ("冲正/转账", "", False), ("转账/冲正", "", False),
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


def test_the_days_of_a_book_without_clocks_run_down_the_page(client, make_case):
    """The two rows of the 1st pair, not the reversal with the like receipt printed after it."""
    rows = [["2030-06-01", A, B, "20.00", "出", "85.00", "CNY", "", "转账"], ["2030-06-01", A, B, "20.00", "出", "105.00", "CNY", "", "冲正"],
            ["2030-06-01", A, B, "20.00", "进", "125.00", "CNY", "", "转账"], ["2030-06-02", A, C, "5.00", "出", "120.00", "CNY", "", "转账"]]
    first = [["2030-05-31", A, C, "5.00", "进", "105.00", "CNY", "", "转账"]]
    paired, flows, _ = _read(client, make_case, first + rows)
    assert paired == {3, 4} and [flow for flow in flows if B in flow] == [BACK]
    paired, flows, _ = _read(client, make_case, (first + rows)[::-1], name="Upwards")
    assert paired == {4, 5} and [flow for flow in flows if B in flow] == [BACK]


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
    ("汇款业务撤销", True), ("POS撤销", True), ("已撤销", True), ("冲销 网银转账", True), ("统一冲抹账", True), ("退款；冲正", True),
    ("冲正失败后重新冲正", True),
    ("未冲正", False), ("冲正失败", False), ("冲正未成功", False), ("冲正处理中", False), ("不可撤销", False), ("撤销协议", False),
    ("协议已撤销", False), ("撤销授信额度", False), ("额度撤销", False), ("撤销预约", False), ("预授权撤销", False), ("消费撤销/退货", False),
    ("退汇", False), ("退款", False), ("退货", False), ("转账", False), ("", False),
])
def test_what_says_a_row_is_a_reversal(text, said):
    assert table_amount_sign.reversal(text) is said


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


def test_two_named_parties_without_accounts_are_no_pair(client, make_case):
    headers = ["交易时间", "本方账号", "对方户名", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
    paired, flows, _ = _read(client, make_case, [
        ["2030-06-01 09:00:00", A, "合成甲", "20.00", "出", "85.00", "CNY", "SYN-LONG-7", "转账"],
        ["2030-06-01 09:00:40", A, "合成乙", "20.00", "进", "105.00", "CNY", "SYN-LONG-7", "冲正"]], headers)
    assert not paired and [amount for *_, amount in flows] == ["20.00", "20.00"]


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
