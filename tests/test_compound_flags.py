"""A flag that writes several things in one cell (借-人民币, C-贷-CNY, 贷-冲正) says each of them (2026-12-24): the
direction, the currency and the reversal it writes out. A part of no known meaning leaves the way to the balances, and
the row still counts where they prove it."""

import pytest

from app import table_amount_sign, table_import
from test_amount_direction_rules import A, B, _csv, _import, _money_flows, _stats, _totals

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "摘要"]


def _row(day, amount, flag, balance="", currency="", text="转账"):
    return [f"2030-06-{day:02d} 09:00:00", A, B, amount, flag, balance, currency, text]


def _read(rows, headers=HEADERS):
    """[(way or None, currency, reason)] of every row."""
    drop = [HEADERS.index(name) for name in HEADERS if name not in headers]
    rows = [[cell for n, cell in enumerate(row) if n not in drop] for row in rows]
    plan = table_import.parse(_csv(headers, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: ("in" if row["payee_account"] == A else "out", row["currency"]) for row in plan["rows"]}
    read = {record["source_row"] - 1: (*flows.get(record["record_no"], (None, None)), record["reason_code"])
            for record in plan["records"]}
    return [read[n] for n in range(1, len(rows) + 1)]


@pytest.mark.parametrize("paid,received", [
    ("借-人民币", "贷-人民币"), ("D-借-CNY", "C-贷-CNY"), ("借:转账", "贷:现金"), ("人民币／支出", "人民币／收入"),
    ("0-借-正常", "1-贷-正常"), ("借方（人民币）", "贷方（人民币）"), ("D-CNY", "C-CNY")])
def test_a_flag_of_known_parts_states_its_direction_without_a_balance(paid, received):
    assert [read[:2] for read in _read([_row(1, "10.00", received), _row(2, "4.00", paid)])] == [("in", "CNY"), ("out", "CNY")]


@pytest.mark.parametrize("flag", ["借-待定", "借-未冲正", "借-冲正失败", "借-贷-人民币", "C-借-CNY", "贷-撤销委托", "1-转账", "A/C"])
def test_a_flag_with_a_part_of_no_known_meaning_goes_by_the_balances(flag):
    assert table_amount_sign.flag_word(flag.lower(), beside=True) is None
    rows = [_row(1, "10.00", "贷", "10.00"), _row(2, "4.00", flag, "6.00"), _row(3, "2.00", "贷", "8.00")]
    assert [way for way, _, _ in _read(rows)] == ["in", "out", "in"]
    # Without a balance it is asked about, and never guessed.
    assert _read([[*row[:5], "", *row[6:]] for row in rows])[1] == (None, None, "invalid_direction")


@pytest.mark.parametrize("headers", [HEADERS, [name for name in HEADERS if name != "交易币种"]])
def test_the_currency_a_flag_writes_is_the_rows(headers):
    assert [read[:2] for read in _read([_row(1, "10.00", "贷-美元"), _row(2, "4.00", "借-HKD")], headers)] == [
        ("in", "USD"), ("out", "HKD")]
    # Also where the way is told by the balances.
    rows = [_row(1, "10.00", "贷-美元", "10.00"), _row(2, "4.00", "待定-美元", "6.00"), _row(3, "2.00", "贷-美元", "8.00")]
    assert _read(rows, headers)[1][:2] == ("out", "USD")


def test_a_flag_against_the_currency_column_is_not_counted():
    assert _read([_row(1, "10.00", "贷-美元", currency="CNY"), _row(2, "4.00", "借-人民币", currency="CNY")]) == [
        (None, None, "invalid_currency"), ("out", "CNY", "transaction_valid")]


@pytest.mark.parametrize("balances", [("90.00", "60.00", "90.00"), ("", "", "")])
@pytest.mark.parametrize("back", ["借-冲正", "贷-冲正", "贷(冲销)", "冲正-贷"])
def test_a_reversal_a_flag_writes_takes_back_its_payment(balances, back):
    rows = [_row(1, "10.00", "借", balances[0]), _row(2, "30.00", "借", balances[1]), _row(3, "30.00", back, balances[2])]
    assert [read[::2] for read in _read(rows)] == [("out", "transaction_valid"), (None, "reversal_pair"), (None, "reversal_pair")]


def test_a_payment_a_flag_calls_taken_back_does_not_count_where_nothing_moved():
    rows = [_row(1, "10.00", "借-正常", "90.00"), _row(2, "30.00", "借-已冲正", "90.00"), _row(3, "5.00", "借-正常", "85.00")]
    assert [way for way, _, _ in _read(rows)] == ["out", None, "out"]


def test_a_summary_that_reads_like_a_flag_says_nothing():
    assert _read([_row(1, "10.00", "贷", text="借-美元"), _row(2, "4.00", "借", text="贷-港币")]) == [
        ("in", "CNY", "transaction_valid"), ("out", "CNY", "transaction_valid")]


def test_what_a_flag_writes_is_booked(client, make_case):
    cid = make_case("复合收付标志")
    _, job = _import(client, cid, "flags.csv", _csv(HEADERS, [
        _row(1, "10.00", "贷-美元"), _row(2, "4.00", "借-人民币"), _row(3, "30.00", "D-借-CNY"), _row(4, "30.00", "C-贷-冲正")]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, cid) == [(A, B, "4.00"), (B, A, "10.00")]
    assert _totals(_stats(client, cid)) == {"CNY": "4.00", "USD": "10.00"}
