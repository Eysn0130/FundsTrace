"""A payment taken back under the same flag (2026-12-24): the balances must say so, and one more thing."""

import json

import pytest

from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _records

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
LONG = "SYN-LONG-7"


def _read(client, make_case, rows, headers=HEADERS):
    """({paired rows}, flows, details) of rows (clock, party, amount, flag, balance, number, text)."""
    case_id = make_case("Restorations")
    table = [row if len(row) == len(headers) else
             [f"2030-06-01 {row[0]}" if ":" in row[0] and " " not in row[0] else row[0], A, *row[1:5], "CNY", *row[5:]] for row in rows]
    view, _ = _import(client, case_id, "book.csv", _csv(headers, table))
    records = _records(client, case_id, view)
    details = {row: json.loads(record["details_json"]) if "details_json" in record else record["details"]
               for row, record in records.items()}
    return ({row for row, record in records.items() if record["reason_code"] == "reversal_pair"},
            _money_flows(client, case_id), details)


OPEN, CLOSE = ("08:00:00", C, "5.00", "进", "105.00", "SYN-0", "转账"), ("12:00:00", C, "1.00", "出", "104.00", "SYN-9", "转账")
PAID = ("09:00:00", B, "20.00", "出", "85.00", "", "转账")
KEPT = [(A, C, "1.00"), (C, A, "5.00")]


def _back(**changes):
    row = dict(zip(("clock", "party", "amount", "flag", "balance", "number", "text"),
                   ("09:00:40", B, "20.00", "出", "105.00", "", "转账")), **changes)
    return tuple(row.values())


@pytest.mark.parametrize("why,first,back", [
    ("a like payment, seconds apart", PAID, _back()),
    ("with a minus", PAID, _back(amount="-20.00")),
    ("with a minus, one long number, an hour later", (*PAID[:5], LONG, PAID[6]),
     _back(clock="10:00:00", amount="-20.00", number=LONG)),
    ("one long number, an hour later", (*PAID[:5], LONG, PAID[6]), _back(clock="10:00:00", number=LONG)),
    ("reversal wording, an hour later", PAID, _back(clock="10:00:00", text="冲正")),
    ("the second row names no party", PAID, _back(party="")),
])
def test_a_payment_taken_back_under_its_own_flag_counts_in_neither_row(client, make_case, why, first, back):
    paired, flows, details = _read(client, make_case, [OPEN, first, back, CLOSE])
    assert paired == {3, 4} and flows == KEPT, why
    assert [details[row]["reversal_role"] for row in (3, 4)] == ["reversed", "reversal"]
    assert [details[row]["reversal_pair_row"] for row in (3, 4)] == ["4", "3"]


def test_money_received_and_taken_back_counts_in_neither_row(client, make_case):
    paired, flows, _ = _read(client, make_case, [OPEN, ("09:00:00", B, "20.00", "进", "125.00", "", "转账"),
                                                 ("09:00:40", B, "20.00", "进", "105.00", "", "转账"), CLOSE])
    assert paired == {3, 4} and flows == KEPT


@pytest.mark.parametrize("why,rows,flows", [
    ("two like payments", [PAID, _back(balance="65.00"), (*CLOSE[:4], "64.00", *CLOSE[5:])], [(A, B, "20.00")] * 2),
    ("a receipt of twice the amount in the table", [
        PAID, ("09:00:20", B, "40.00", "进", "125.00", "", "转账"), _back(), CLOSE], [(A, B, "20.00")] * 2 + [(B, A, "40.00")]),
    ("another party", [PAID, _back(party=C), CLOSE], [(A, B, "20.00"), (A, C, "20.00")]),
    ("an hour apart and nothing else", [PAID, _back(clock="10:00:00"), CLOSE], [(A, B, "20.00")] * 2),
    ("a counter for a number", [(*PAID[:5], "000123", PAID[6]), _back(clock="10:00:00", number="000123"), CLOSE],
     [(A, B, "20.00")] * 2),
    ("a refund", [PAID, _back(text="退款"), CLOSE], [(A, B, "20.00"), (B, A, "20.00")]),
])
def test_without_every_proof_both_rows_count(client, make_case, why, rows, flows):
    paired, booked, _ = _read(client, make_case, [OPEN, *rows])
    assert not paired, why
    assert booked == sorted([*KEPT, *flows]), why


def test_a_number_of_a_batch_is_no_witness(client, make_case):
    """Many exports write one number on every row of a batch."""
    paired, flows, details = _read(client, make_case, [
        OPEN, (*PAID[:5], LONG, PAID[6]), ("09:30:00", C, "2.00", "出", "83.00", LONG, "转账"),
        ("09:40:00", C, "2.00", "进", "85.00", "SYN-LONG-8", "转账"), _back(clock="10:00:00", number=LONG), CLOSE])
    assert not paired and flows.count((A, B, "20.00")) == 2
    assert "可能为冲正对（与第 3 行）" in details[6]["reversal_note"] and "possible_reversal_pair" not in details[6]


def test_payments_tried_again_until_one_holds(client, make_case):
    rows, clock = [], 0
    for _ in range(3):
        for balance in ("85.00", "105.00"):
            rows.append((f"09:00:{clock:02d}", B, "20.00", "出", balance, "", "转账"))
            clock += 5
    paired, flows, _ = _read(client, make_case, [OPEN, *rows, ("09:01:00", B, "20.00", "出", "85.00", "", "转账"),
                                                 (*CLOSE[:4], "84.00", *CLOSE[5:])])
    assert len(paired) == 6 and flows == sorted([*KEPT, (A, B, "20.00")])


def test_a_transfer_and_its_fee_returned_together(client, make_case):
    paired, flows, _ = _read(client, make_case, [
        OPEN, ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", "", "2.00", "出", "83.00", "", "手续费"),
        ("09:00:20", B, "20.00", "出", "103.00", "", "转账"), ("09:00:20", "", "2.00", "出", "105.00", "", "手续费"), CLOSE])
    assert paired == {3, 4, 5, 6} and flows == KEPT


def test_every_copy_of_a_row_reads_as_its_first(client, make_case):
    body = [OPEN, PAID, _back(), CLOSE]
    paired, flows, details = _read(client, make_case, [*body, *body])
    assert paired == {3, 4, 7, 8} and flows == KEPT
    assert [details[row]["reversal_pair_row"] for row in (3, 4, 7, 8)] == ["4", "3", "8", "7"]
