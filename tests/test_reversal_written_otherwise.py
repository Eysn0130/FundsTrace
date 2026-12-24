"""冲账 names a reversal only beside an original the balance or the number proves, and a payment of the day may
name its counterparty another way than its reversal does (2026-12-24)."""
import pytest

from app import table_amount_sign
from test_reversal_needs_evidence import A, AFTER, B, BEFORE, C, PAID, _book, _read

BACK_AT = ("09:00:40", B, "20.00", "进", "105.00", "")


@pytest.mark.parametrize("why,rows", [
    ("the balance comes back", [PAID, (*BACK_AT, "冲账")]),
    ("written with another character", [PAID, (*BACK_AT, "当日冲帐")]),
    ("one number, no balance", [(*PAID[:4], "", *PAID[5:]), (*BACK_AT[:4], "", "SYN-LONG-7", "冲账")]),
    ("one number, the balance between", [PAID, ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"),
                                         ("15:00:00", B, "20.00", "进", "102.00", "SYN-LONG-7", "冲账")]),
    ("a reversal, the party written another way", [PAID, (*BACK_AT[:1], C, *BACK_AT[2:], "冲正")]),
    ("冲账, the party written another way", [PAID, (*BACK_AT[:1], C, *BACK_AT[2:], "冲账")]),
    ("a reversal just after, no balance, the party written another way", [
        (*PAID[:4], "", *PAID[5:]), (*BACK_AT[:1], C, *BACK_AT[2:4], "", "", "冲正")]),
])
def test_a_proven_original_is_taken_back(client, make_case, why, rows):
    paired, _, records = _book(client, make_case, rows, "")
    assert paired == {3, len(rows) + 2}, why
    assert {row: records[row]["details"]["reversal_role"] for row in paired} == {3: "reversed", len(rows) + 2: "reversal"}, why


@pytest.mark.parametrize("why,rows,marked", [
    ("冲账, no balance and no number", [(*PAID[:4], "", "", "转账"), (*BACK_AT[:4], "", "", "冲账")], False),
    ("冲账, the balance does not come back", [
        PAID, ("09:00:20", C, "3.00", "出", "82.00", "SYN-8", "转账"), ("15:00:00", B, "20.00", "进", "102.00", "", "冲账")], False),
    ("冲账 with nothing before it", [("09:00:00", B, "20.00", "进", "125.00", "", "冲账")], False),
    ("a 冲账 that failed", [PAID, (*BACK_AT, "冲账失败")], False),
    ("two payments of the day, neither to the party it names", [
        PAID, ("09:00:20", "", "20.00", "出", "65.00", "", "转账"), ("09:00:30", C, "7.00", "出", "58.00", "", "转账"),
        ("09:00:40", "000999", "20.00", "进", "78.00", "", "冲正")], None),
    ("the day before, the party written another way", [
        ("2030-05-31 09:00:00", B, "20.00", "出", "", "", "转账"), ("2030-06-01 07:00:00", C, "20.00", "进", "", "", "冲正")], True),
    ("rows between and no balance, the party written another way", [
        (*PAID[:4], "", "", "转账"), ("09:00:20", "000999", "3.00", "出", "", "SYN-8", "转账"),
        ("09:00:40", C, "20.00", "进", "", "", "冲正")], True),
])
def test_an_unproven_one_counts(client, make_case, why, rows, marked):
    paired, _, records = _book(client, make_case, rows, "")
    if marked is None:
        assert paired == {4, 6}, why  # The one that names no party.
        return
    assert not paired, why
    record = records[len(rows) + 2]
    assert record["disposition"] == "imported" and ("reversal_role" in record["details"]) is marked, why


def test_each_printing_of_a_table_keeps_its_own_pair(client, make_case):
    rows = [[f"2030-06-01 {clock}", A, other, amount, flag, balance, "CNY", number, text]
            for clock, other, amount, flag, balance, number, text in (
                BEFORE, ("09:00:00", B, "20.00", "出", "85.00", "", "转账"), ("09:00:00", B, "20.00", "进", "105.00", "", "冲账"),
                (*AFTER[:4], "104.00", *AFTER[5:]))]
    paired, _, records = _read(client, make_case, rows * 2)
    assert paired == {3, 4, 7, 8}
    assert {row: int(records[row]["details"]["reversal_pair_row"]) for row in paired} == {3: 4, 4: 3, 7: 8, 8: 7}


@pytest.mark.parametrize("text,said", [("冲账", True), ("当日冲账", True), ("存取冲帐", True), ("沖帳", True), ("未冲账", False),
                                       ("冲账失败", False), ("转账", False), ("", False)])
def test_what_says_an_offset(text, said):
    assert table_amount_sign.offset(text) is said and not table_amount_sign.reversal(text)
