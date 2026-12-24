"""A 冲正 that may as well take back a row whose status leaves it open, or that names the number of a row the table
does not hold, takes back no other payment; and 出 beside a minus that no balance reaches counts and is asked about
(rulings of 2026-12-24)."""
import pytest

from test_amount_direction_rules import A, B, C
from test_reversal_needs_evidence import _read
from test_reversal_of_failed import HEADERS


def _row(clock, amount, flag="出", balance="", number="", text="转账", status="成功", party=B, day="2030-06-01"):
    return [f"{day} {clock}", A, party, amount, flag, balance, "CNY", number, text, status]


def _open(record):
    return (record["disposition"] == "imported" and record["details"].get("reversal_role") == "reversal"
            and "possible_reversal_pair" in record["details"] and "reversal_pair_row" not in record["details"])


FIRST = _row("08:00:00", "5.00", "进", party=C, number="SYN-LONG-1")


@pytest.mark.parametrize("status", ["已受理", "处理中"])
@pytest.mark.parametrize("why,waits,paid,back", [
    ("the reversal bears the number of the one that waits", "SYN-LONG-7", "SYN-LONG-8", "SYN-LONG-7"),
    ("no number tells them apart", "", "", ""),
    ("the reversal has a number of its own", "SYN-LONG-7", "SYN-LONG-8", "SYN-LONG-9"),
])
def test_a_reversal_that_may_be_of_a_row_that_waits_takes_back_no_other(client, make_case, status, why, waits, paid, back):
    rows = [FIRST, _row("09:00:00", "20.00", number=waits, status=status), _row("09:01:00", "20.00", number=paid),
            _row("09:02:00", "20.00", "进", number=back, text="冲正")]
    paired, _, records = _read(client, make_case, rows, HEADERS)
    assert not paired and records[4]["disposition"] == "imported" and _open(records[5]), why
    assert "possible_reversal_pair" not in records[4]["details"], why


@pytest.mark.parametrize("why,rows", [
    ("the number of the one that went through", [
        _row("09:00:00", "20.00", number="SYN-LONG-7", status="已受理"), _row("09:01:00", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", number="SYN-LONG-8", text="冲正")]),
    ("the balance returns past it", [
        _row("09:00:00", "20.00", number="SYN-LONG-7", status="已受理"),
        _row("09:01:00", "20.00", balance="85.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", balance="105.00", number="SYN-LONG-9", text="冲正")]),
    ("the one that waits names another party", [
        _row("09:00:00", "20.00", number="SYN-LONG-7", status="已受理", party=C), _row("09:01:00", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", number="SYN-LONG-9", text="冲正")]),
    ("the one that waits is of another amount", [
        _row("09:00:00", "21.00", number="SYN-LONG-7", status="已受理"), _row("09:01:00", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", number="SYN-LONG-9", text="冲正")]),
    ("the one that waits comes after", [
        _row("09:10:00", "20.00", number="SYN-LONG-7", status="已受理"), _row("09:01:00", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", number="SYN-LONG-9", text="冲正")]),
])
def test_otherwise_the_payment_is_taken_back(client, make_case, why, rows):
    first = [*FIRST]
    first[5] = "105.00"
    paired, _, _ = _read(client, make_case, [first, *rows], HEADERS)
    assert paired == {4, 5}, why


@pytest.mark.parametrize("why,paid,text,taken", [
    ("the number named is in no row", "SYN-LONG-8", "冲正 原交易流水号：SYN-LONG-3", False),
    ("the reversal's own number, the text names another", "SYN-LONG-9", "冲正 原交易流水号：SYN-LONG-3", False),
    ("the number named", "SYN-LONG-8", "冲正 原交易流水号：SYN-LONG-8", True),
    ("the payment bears no number to speak against it", "", "冲正 原交易流水号：SYN-LONG-3", True),
])
@pytest.mark.parametrize("balances", [("", "", ""), ("105.00", "85.00", "105.00")])
def test_a_number_the_text_names_is_of_no_other_payment(client, make_case, why, paid, text, taken, balances):
    first, original, back = balances
    rows = [_row("08:00:00", "5.00", "进", first, "SYN-LONG-1", party=C), _row("09:01:00", "20.00", "出", original, paid),
            _row("09:02:00", "20.00", "进", back, "SYN-LONG-9", text)]
    paired, _, records = _read(client, make_case, rows, HEADERS)
    assert paired == ({3, 4} if taken else set()), why
    assert taken or records[3]["disposition"] == "imported" and _open(records[4]), why


@pytest.mark.parametrize("word", ["转账", "退款"])
@pytest.mark.parametrize("why,others,asked", [
    ("every other payment has no minus", ["3.00", "4.00"], True),
    ("the ledger writes its payments with one", ["-3.00", "-4.00"], False),
])
def test_a_minus_no_balance_reads_counts_and_is_asked_about(client, make_case, word, why, others, asked):
    rows = [FIRST, *(_row(f"09:0{at}:00", amount, party=C) for at, amount in enumerate(others)),
            _row("10:00:00", "-20.00", text=word)]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    details = records[5]["details"]
    assert (A, B, "20.00") in flows and records[5]["disposition"] == "imported", why
    assert ("possible_reversal_pair" in details) is asked and "reversal_role" not in details, why
    assert not asked or details["possible_reversal_reason"].endswith("可能是退回的款项"), why


def test_a_minus_of_an_amount_paid_before_counts_and_is_asked_about(client, make_case):
    """The ledger writes a balance and paid the same amount: 出 and its minus still agree (maintainer, 2026-12-04)."""
    rows = [_row("08:00:00", "5.00", "进", "105.00", party=C), _row("09:00:00", "20.00"), _row("10:00:00", "-20.00")]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert flows.count((A, B, "20.00")) == 2 and "possible_reversal_pair" in records[4]["details"]


@pytest.mark.parametrize("columns", ["plain", "strict"])
def test_a_minus_beside_a_receipt_waits_and_says_why(client, make_case, columns):
    """The sign and the flag contradict each other and no balance settles it: never guessed (maintainer, 2026-12-04)."""
    from app import source_ledger
    from test_table_cancellations import COLUMNS, transaction
    if columns == "plain":
        rows, headers = [FIRST, _row("09:00:00", "3.00", party=C), _row("09:01:00", "-20.00", "进")], HEADERS
    else:
        headers = list(COLUMNS)
        rows = [[transaction(**{"交易时间": f"2030-06-01 09:0{at}:00", "交易金额": amount, "交易余额": "", "收付标志": flag,
                                "交易流水号": f"SYN-LONG-{at}", "摘要说明": "转账"})[column] for column in COLUMNS]
                for at, (amount, flag) in enumerate([("5.00", "进"), ("3.00", "出"), ("-20.00", "进")])]
    _, flows, records = _read(client, make_case, rows, headers)
    details = records[4]["details"]
    assert records[4]["disposition"] == "unresolved" and len(flows) == 2
    assert details["reason"].startswith("金额符号与收付标志矛盾") and "冲正" not in details["reason"]
    case_id = client.get("/api/cases").json()
    case_id = max(item["id"] for item in (case_id["cases"] if isinstance(case_id, dict) else case_id))
    ledger = source_ledger.selected_rows(case_id)
    assert len(source_ledger.direction_questions(case_id, [row["id"] for row in ledger])) == 1
