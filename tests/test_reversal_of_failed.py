"""A 冲正 of a payment whose own status cell says it failed took nothing back (maintainer, 2026-12-24: a blank status is
no record, a written failure is one)."""
import pytest

from test_amount_direction_rules import A, B, C
from test_reversal_needs_evidence import _read

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要", "交易状态"]


def _rows(paid, back):
    base = {"clock": "09:00:00", "party": B, "amount": "20.00", "flag": "出", "balance": "105.00", "number": "SYN-LONG-7",
            "text": "转账", "status": "失败"}
    paid = {**base, **paid}
    back = {**base, "clock": "09:00:40", "flag": "进", "text": "冲正", "status": "成功", **back}
    return [["2030-06-01 08:00:00", A, C, "5.00", "进", "105.00", "CNY", "SYN-LONG-1", "转账", "成功"],
            *([row["clock"] if row["clock"].startswith("20") else f"2030-06-01 {row['clock']}", A, row["party"], row["amount"],
               row["flag"], row["balance"], "CNY", row["number"], row["text"], row["status"]] for row in (paid, back)),
            ["2030-06-03 23:00:00", A, C, "1.00", "出", "", "CNY", "SYN-LONG-9", "转账", "成功"]]


@pytest.mark.parametrize("why,paid,back", [
    ("one number, the balance never moved", {}, {}),
    ("no balance", {"balance": ""}, {"balance": ""}),
    ("the payment debited, then returned", {"balance": "85.00"}, {}),
    ("the payment's flag and a minus", {}, {"flag": "出", "amount": "-20.00"}),
    ("the number the text names", {}, {"number": "SYN-LONG-8", "text": "冲正 原交易流水号：SYN-LONG-7"}),
    ("the day after", {}, {"clock": "2030-06-02 00:10:00"}),
])
def test_the_reversal_of_a_failed_payment_counts_nowhere(client, make_case, why, paid, back):
    paired, flows, records = _read(client, make_case, _rows(paid, back), HEADERS)
    assert paired == {4} and len(flows) == 2, why
    assert records[3]["reason_code"] == "failed_transaction" and "reversal_role" not in records[3]["details"], why
    details = records[4]["details"]
    assert (details["reversal_role"], details["reversal_pair_row"]) == ("reversal", "3"), why


@pytest.mark.parametrize("why,paid,back", [
    ("the status blank: no record of a failure", {"status": "", "text": "转账", "party": C, "number": "SYN-LONG-6"}, {}),
    ("another number", {"number": "SYN-LONG-6"}, {}),
    ("no number", {"number": ""}, {"number": ""}),
    ("another amount", {"amount": "21.00"}, {}),
    ("another party", {"party": C}, {}),
    ("after the reversal", {"clock": "09:10:00"}, {}),
    ("two days before", {"clock": "2030-05-30 09:00:00"}, {}),
    ("the balance shows that money came in", {}, {"balance": "125.00"}),
    ("no word", {}, {"text": "转账"}),
])
def test_otherwise_the_row_counts(client, make_case, why, paid, back):
    paired, _, records = _read(client, make_case, _rows(paid, back), HEADERS)
    assert not paired and records[4]["disposition"] == "imported", why


def test_one_failed_payment_answers_one_reversal(client, make_case):
    rows = _rows({}, {})
    rows.insert(3, [*rows[2]])
    rows[3][0] = "2030-06-01 09:30:00"
    paired, _, records = _read(client, make_case, rows, HEADERS)
    assert paired == {4} and records[5]["disposition"] == "imported"


def test_the_nearest_failure_answers_whichever_way_the_table_is_printed(client, make_case):
    rows = _rows({}, {})
    rows.insert(2, [*rows[1]])
    rows[2][0] = "2030-06-01 09:00:20"
    _, _, upwards = _read(client, make_case, rows[::-1], HEADERS)
    [back] = [record for record in upwards.values() if record["details"].get("reversal_role") == "reversal"]
    assert back["details"]["reversal_pair_row"] == "4"  # That of 09:00:20.
