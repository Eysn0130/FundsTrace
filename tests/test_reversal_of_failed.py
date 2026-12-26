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
    ("another number, no balance to tell by", {"number": "SYN-LONG-6", "balance": ""}, {"balance": ""}),
    ("no number and no balance to tell by", {"number": "", "balance": ""}, {"number": "", "balance": ""}),
    ("another amount", {"amount": "21.00"}, {}),
    ("another party", {"party": C}, {}),
    ("after the reversal", {"clock": "09:10:00"}, {}),
    ("two days before, no balance to tell by", {"clock": "2030-05-30 09:00:00", "balance": ""}, {"balance": ""}),
    ("the balance shows that money came in", {}, {"balance": "125.00"}),
    ("no word", {}, {"text": "转账"}),
])
def test_otherwise_the_row_counts(client, make_case, why, paid, back):
    paired, _, records = _read(client, make_case, _rows(paid, back), HEADERS)
    assert not paired and records[4]["disposition"] == "imported", why


@pytest.mark.parametrize("why,paid,back", [
    ("another number", {"number": "SYN-LONG-6"}, {}),
    ("no number", {"number": ""}, {"number": ""}),
    ("two days before", {"clock": "2030-05-30 09:00:00"}, {}),
])
def test_a_balance_that_stands_still_says_the_failed_payment_was_taken_back(client, make_case, why, paid, back):
    """Tied by a balance as by a number, neither row counts, written 失败 or by its code (2026-12-24)."""
    paired, _, records = _read(client, make_case, _rows(paid, back), HEADERS)
    assert paired == {4} and records[3]["disposition"] == "non_transaction", why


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


SECOND = ["2030-06-01 09:00:20", A, B, "20.00", "出", "", "CNY", "SYN-LONG-8", "转账", "成功"]


@pytest.mark.parametrize("why,back", [
    ("its own number", {}), ("the number the text names", {"number": "SYN-LONG-9X", "text": "冲正 原交易流水号：SYN-LONG-7"})])
@pytest.mark.parametrize("first", [False, True])
def test_the_second_try_that_went_through_is_not_taken_back(client, make_case, first, why, back):
    rows = _rows({"balance": ""}, {"balance": "", **back})
    rows[0][5] = ""
    rows.insert(1 if first else 2, [*SECOND])
    if first:
        rows[1][0] = "2030-06-01 08:59:00"
    paired, flows, records = _read(client, make_case, rows, HEADERS)
    assert paired == {5} and len(flows) == 3, why
    assert records[3 if first else 4]["disposition"] == "imported", why


def test_a_balance_that_returns_past_the_second_try_takes_that_one_back(client, make_case):
    rows = _rows({}, {})  # 105.00, the first try fails, the second leaves 85.00, the reversal 105.00.
    rows.insert(2, [*SECOND])
    rows[2][5] = "85.00"
    paired, _, _ = _read(client, make_case, rows, HEADERS)
    assert paired == {4, 5}


@pytest.mark.parametrize("why,first,paid,back,last,counted", [
    ("the failed row opens the table and the balance rises after it", None, "105.00", "125.00", "", True),
    ("the row above writes no balance and it rises after the failed one", "", "105.00", "125.00", "", True),
    ("no balance on the reversal, and the next row shows that money came in", "105.00", "105.00", "", "124.00", True),
    ("no balance on the reversal, and the next row shows that none did", "105.00", "105.00", "", "104.00", False),
    ("no balance on the reversal, the failed payment debited and returned", "105.00", "85.00", "", "104.00", False),
    ("a balance with nothing to compare it with", "", "", "105.00", "", True),
    ("the failed row's own balance goes on", "", "105.00", "105.00", "", False),
])
def test_where_the_balances_do_not_show_that_nothing_moved_the_reversal_counts(
        client, make_case, why, first, paid, back, last, counted):
    rows = _rows({"balance": paid}, {"balance": back})
    rows[-1][5] = last
    rows = rows[1:] if first is None else [[*rows[0][:5], first, *rows[0][6:]], *rows[1:]]
    paired, _, records = _read(client, make_case, rows, HEADERS)
    [row] = [row for row, record in records.items() if record["details"].get("reversal_role") == "reversal"]
    assert paired == (set() if counted else {row}), why
    assert ("possible_reversal_pair" in records[row]["details"]) is counted, why


def test_the_record_says_that_the_original_failed(client, make_case):
    _, _, records = _read(client, make_case, _rows({}, {}), HEADERS)
    assert "没有办成" in records[4]["details"]["reason"] and "没有办成" in records[4]["details"]["reversal_note"]


@pytest.mark.parametrize("why,failed,numbers", [
    ("two payments that failed, each reversed", ["SYN-LONG-6", "SYN-LONG-7"], ["SYN-LONG-7", "SYN-LONG-6"]),
    ("one that failed, reversed twice", ["SYN-LONG-7"], ["SYN-LONG-7", "SYN-LONG-7"])])
def test_no_reversal_of_a_failed_payment_takes_back_the_one_that_went_through(client, make_case, why, failed, numbers):
    first, paid, back, last = _rows({"balance": ""}, {"balance": ""})
    first[5] = last[5] = ""
    rows = [first, *([*paid[:7], number, *paid[8:]] for number in failed), [*SECOND],
            *([f"2030-06-01 09:3{at}:00", *back[1:7], number, *back[8:]] for at, number in enumerate(numbers)), last]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert (A, B, "20.00") in flows and "reversal_role" not in records[3 + len(failed)]["details"], why


def test_in_the_columns_the_strict_pairing_reads_the_second_try_counts_too(client, make_case):
    from test_table_cancellations import COLUMNS, transaction
    rows = [transaction(**{"交易时间": f"2030-06-01 09:0{at}:00", "交易金额": amount, "交易余额": "", "交易流水号": number,
                           "摘要说明": text, "交易是否成功": status})
            for at, (amount, number, text, status) in enumerate([
                ("1.00", "SYN-LONG-1", "转账", "成功"), ("20.00", "SYN-LONG-7", "转账", "失败"), ("20.00", "SYN-LONG-8", "转账", "成功"),
                ("-20.00", "SYN-LONG-7", "冲正", "成功")])]
    _, _, records = _read(client, make_case, [[row[column] for column in COLUMNS] for row in rows], list(COLUMNS))
    assert records[3]["reason_code"] == "failed_transaction"
    assert records[4]["disposition"] == "imported" and "reversal_role" not in records[4]["details"]
