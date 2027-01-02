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
def test_a_reversal_of_the_number_of_a_row_whose_status_is_open_takes_back_that_row(client, make_case, status):
    """Such a row counts and is asked about, so its own number pairs it as any other."""
    rows = [FIRST, _row("09:00:00", "20.00", number="SYN-LONG-7", status=status), _row("09:01:00", "20.00", number="SYN-LONG-8"),
            _row("09:02:00", "20.00", "进", number="SYN-LONG-7", text="冲正")]
    paired, flows, _ = _read(client, make_case, rows, HEADERS)
    assert paired == {3, 5} and flows.count((A, B, "20.00")) == 1 and (B, A, "20.00") not in flows


CODED = [*HEADERS[:-1], "是否成功"]


@pytest.mark.parametrize("headers,done,not_done", [(HEADERS, "成功", "失败"), (CODED, "1", "2"), (CODED, "是", "否")])
@pytest.mark.parametrize("why,failed,paid,back,paired,backs", [
    ("the failed one is nearer", "09:01:00", "09:00:00", ("09:02:00", "", ""), set(), True),
    ("the three stand in one moment", "09:00:00", "09:00:00", ("09:00:00", "", ""), set(), True),
    ("the failed one stands in the moment of the reversal", "09:02:00", "09:00:00", ("09:02:00", "", ""), set(), True),
    ("the failed one comes after the reversal", "09:03:00", "09:00:00", ("09:02:00", "", ""), {"paid", "back"}, False),
    ("the payment is nearer", "09:00:00", "09:01:00", ("09:02:00", "", ""), {"paid", "back"}, False),
    ("the reversal bears the number of the payment", "09:01:00", "09:00:00", ("09:02:00", "SYN-LONG-8", ""), {"paid", "back"}, False),
    ("the balance returns past the payment", "09:01:00", "09:00:00", ("09:02:00", "", "105.00"), {"paid", "back"}, False),
])
@pytest.mark.parametrize("printed", ["forwards", "backwards"])
def test_a_reversal_that_may_be_of_a_failed_row_takes_back_no_payment(
        client, make_case, headers, done, not_done, why, failed, paid, back, paired, backs, printed):
    """Written 失败 or by its code, the same: only what came before is taken back, and where the order leaves open
    which row that was, the reversal counts and is marked (2026-12-24)."""
    clock, number, balance = back
    left = "85.00" if balance else ""
    rows = {"first": _row("08:00:00", "5.00", "进", "105.00" if balance else "", "SYN-LONG-1", party=C, status=done),
            "paid": _row(paid, "20.00", "出", left, "SYN-LONG-8" if number else "", status=done),
            "failed": _row(failed, "20.00", "出", left, "SYN-LONG-7" if number else "", status=not_done),
            "back": _row(clock, "20.00", "进", balance, number, "冲正", done),
            "last": _row("23:00:00", "1.00", "出", "104.00" if balance else "", "SYN-LONG-9", party=C, status=done)}
    order = sorted(rows, key=lambda name: rows[name][0])
    order = order if printed == "forwards" else order[::-1]
    line = {name: at for at, name in enumerate(order, 2)}
    found, flows, records = _read(client, make_case, [rows[name] for name in order], headers)
    assert found == {line[name] for name in paired}, why
    assert flows.count((A, B, "20.00")) == flows.count((B, A, "20.00")) == (1 if backs else 0), why
    assert not backs or _open(records[line["back"]]), why


@pytest.mark.parametrize("status", ["已受理", "处理中"])
@pytest.mark.parametrize("why,waits,paid,back", [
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
    ("an earlier state of the same payment, its number borne", [
        _row("09:00:00", "20.00", number="SYN-LONG-8", status="处理中"), _row("09:00:05", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", number="SYN-LONG-8", text="冲正")]),
    ("an earlier state of the same payment, its number named", [
        _row("09:00:00", "20.00", number="SYN-LONG-8", status="处理中"), _row("09:00:05", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", text="冲正 原交易流水号：SYN-LONG-8")]),
    ("an earlier state of the same payment, the reversal of another number", [
        _row("09:00:00", "20.00", number="SYN-LONG-8", status="处理中"), _row("09:00:05", "20.00", number="SYN-LONG-8"),
        _row("09:02:00", "20.00", "进", number="SYN-LONG-9", text="冲正")]),
    *((f"the text names the payment, {named} for {paid}", [
        _row("09:00:00", "20.00", number=waits, status="处理中"), _row("09:01:00", "20.00", number=paid),
        _row("09:02:00", "20.00", "进", number="9", text=f"冲正 原交易流水号：{named}")])
      for waits, paid, named in [("2", "3", "3"), ("", "3", "3"), ("2", "3", "0003"),
                                 ("20300608000087654321", "20300608000012345678", "20300608-0000-12345678")]),
    ("one of days before waits, with no number", [
        _row("09:00:00", "20.00", status="处理中", day="2030-05-28"), _row("09:01:00", "20.00"),
        _row("09:02:00", "20.00", "进", text="冲正")]),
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
    # The number named is of the form of the table's own: it is of a row not at hand (PR 706), so both count, asked.
    ("the payment bears no number, the one named may be of another row", "", "冲正 原交易流水号：SYN-LONG-3", False),
    *((f"the number written {how}", "20300608000012345678", f"冲正 原交易流水号：{named}", True) for how, named in [
        ("with hyphens", "20300608-0000-12345678"), ("with spaces", "20300608 0000 12345678"),
        ("masked", "20300608****5678"), ("by its last eight", "12345678"), ("by its first sixteen", "2030060800001234"),
        ("with zeros before it", "0020300608000012345678")]),
    *((f"the short number {named} is not {paid}", paid, f"冲正 原交易流水号：{named}", False)
      for paid, named in [("13", "3"), ("100013", "13"), ("20300608000012345673", "3")]),
    ("a short number with zeros before it", "13", "冲正 原交易流水号：0013", True),
    ("a long number that is plainly another", "20300608000012345678", "冲正 原交易流水号：20300608000087654321", False),
])
@pytest.mark.parametrize("balances", [("", "", ""), ("105.00", "85.00", "105.00")])
def test_a_number_the_text_names_is_of_no_other_payment(client, make_case, why, paid, text, taken, balances):
    first, original, back = balances
    rows = [_row("08:00:00", "5.00", "进", first, "SYN-LONG-1", party=C), _row("09:01:00", "20.00", "出", original, paid),
            _row("09:02:00", "20.00", "进", back, "SYN-LONG-9", text)]
    paired, _, records = _read(client, make_case, rows, HEADERS)
    assert paired == ({3, 4} if taken else set()), why
    assert taken or records[3]["disposition"] == "imported" and _open(records[4]), why


@pytest.mark.parametrize("why,other", [
    ("it waits, of another amount", _row("09:00:00", "21.00", number="SYN-LONG-7", status="处理中")),
    ("it went through, of another amount", _row("09:00:00", "21.00", number="SYN-LONG-7")),
    ("its time does not read", _row("待补", "20.00", number="SYN-LONG-7", day="")),
    ("its amount is blank", _row("09:00:00", "", number="SYN-LONG-7")),
    ("its direction does not read, of another amount", _row("09:00:00", "21.00", "", number="SYN-LONG-7")),
    ("its direction is no word of one", _row("09:00:00", "20.00", "待查", number="SYN-LONG-7")),
    ("its own account is blank", [*_row("09:00:00", "20.00", number="SYN-LONG-7")[:1], "", *_row("", "20.00", number="SYN-LONG-7")[2:]]),
    ("its currency does not read", [*_row("09:00:00", "20.00", number="SYN-LONG-7")[:6], "??", *_row("", "20.00", number="SYN-LONG-7")[7:]]),
    ("it failed, of another amount", _row("09:00:00", "21.00", number="SYN-LONG-7", status="失败")),
])
@pytest.mark.parametrize("paid", ["SYN-LONG-8", ""])
@pytest.mark.parametrize("back", [("SYN-LONG-7", "冲正"), ("SYN-LONG-9", "冲正 原交易流水号：SYN-LONG-7")])
def test_a_reversal_of_the_number_of_another_row_takes_back_no_other(client, make_case, why, other, paid, back):
    rows = [FIRST, other, _row("09:01:00", "20.00", number=paid), _row("09:02:00", "20.00", "进", number=back[0], text=back[1])]
    paired, _, records = _read(client, make_case, rows, HEADERS)
    assert not paired and records[4]["disposition"] == "imported" and _open(records[5]), why


@pytest.mark.parametrize("why,later,taken", [
    ("that number waits today", _row("08:30:00", "20.00", number="3", status="处理中"), {4, 5}),
    ("that number failed today", _row("08:30:00", "20.00", number="3", status="失败"), set()),
    ("that number waits today, of another amount", _row("08:30:00", "21.00", number="3", status="处理中"), set()),
    ("another number waits today", _row("08:30:00", "20.00", number="2", status="处理中"), {3, 5}),
])
@pytest.mark.parametrize("named", ["3", "0003"])
def test_a_short_number_named_is_of_its_own_day(client, make_case, why, later, taken, named):
    rows = [_row("08:00:00", "5.00", "进", party=C, number="1", day="2030-05-30"), _row("09:00:00", "20.00", number="3", day="2030-05-31"),
            later, _row("09:02:00", "20.00", "进", number="9", text=f"冲正 原交易流水号：{named}")]
    paired, _, records = _read(client, make_case, rows, HEADERS)
    assert paired == taken, why
    assert taken or records[3]["disposition"] == "imported" and _open(records[5]), why


def test_a_reversal_takes_back_the_row_of_its_number_though_its_direction_is_blank(client, make_case):
    rows = [FIRST, _row("09:00:00", "20.00", "", number="SYN-LONG-7"), _row("09:01:00", "20.00", number="SYN-LONG-8"),
            _row("09:02:00", "20.00", "进", number="SYN-LONG-7", text="冲正")]
    assert _read(client, make_case, rows, HEADERS)[0] == {3, 5}


@pytest.mark.parametrize("why,other", [
    ("a fee given back", _row("09:01:30", "0.50", "进", number="SYN-LONG-7", text="手续费")),
    ("a fee", _row("09:01:30", "0.50", number="SYN-LONG-7", text="手续费")),
    ("a payment of months before", _row("09:01:30", "21.00", number="SYN-LONG-7", day="2030-03-01")),
    ("a row of nothing", _row("09:01:30", "0.00", number="SYN-LONG-7")),
    ("a fee whose direction does not read", _row("09:01:30", "0.50", "", number="SYN-LONG-7", text="手续费")),
    ("the row of another account", [*_row("09:01:30", "20.00", number="SYN-LONG-7")[:1], C, B, *_row("", "20.00", number="SYN-LONG-7")[3:]]),
])
def test_a_row_of_that_number_that_cannot_be_the_original_does_not_stand_in_its_way(client, make_case, why, other):
    rows = [FIRST, _row("09:01:00", "20.00", number="SYN-LONG-8"), other,
            _row("09:02:00", "20.00", "进", number="SYN-LONG-7", text="冲正")]
    assert _read(client, make_case, rows, HEADERS)[0] == {3, 5}, why


ENDED = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "交易流水号", "摘要", "交易状态"]


@pytest.mark.parametrize("why,numbers,paired", [
    ("another number waits", ("SYN-LONG-7", "SYN-LONG-8", "SYN-LONG-9"), set()),
    ("no number tells them apart", ("", "", ""), set()),
    ("an earlier state of the same payment", ("SYN-LONG-8", "SYN-LONG-8", "SYN-LONG-9"), {3, 4}),
    ("the reversal bears the number of the one that went through", ("SYN-LONG-7", "SYN-LONG-8", "SYN-LONG-8"), {3, 4}),
])
def test_a_table_of_both_ends_reads_a_row_that_waits_the_same(client, make_case, why, numbers, paired):
    waits, paid, back = numbers
    rows = [["2030-06-01 09:00:00", A, B, "20.00", "CNY", waits, "转账", "处理中"],
            ["2030-06-01 09:01:00", A, B, "20.00", "CNY", paid, "转账", "成功"],
            ["2030-06-01 09:02:00", B, A, "20.00", "CNY", back, "冲正", "成功"]]
    found, _, records = _read(client, make_case, rows, ENDED)
    assert found == paired and records[2]["disposition"] == "imported", why
    assert paired or records[3]["disposition"] == "imported" and _open(records[4]), why


@pytest.mark.parametrize("why,ends,back,paired", [
    ("its payee is blank", (A, ""), (B, A, "20.00"), set()),
    ("its payer is blank", ("", B), (B, A, "20.00"), set()),
    ("its payee is blank, a minus", (A, ""), (A, B, "-20.00"), set()),
    ("the end it writes is another's", (C, ""), (B, A, "20.00"), {3, 4}),
    ("the end it writes is another's, a minus", ("", A), (A, B, "-20.00"), {3, 4}),
])
def test_a_row_that_waits_and_leaves_one_end_blank_may_be_the_original(client, make_case, why, ends, back, paired):
    rows = [["2030-06-01 09:00:00", *ends, "20.00", "CNY", "", "转账", "处理中"],
            ["2030-06-01 09:01:00", A, B, "20.00", "CNY", "", "转账", "成功"],
            ["2030-06-01 09:02:00", *back, "CNY", "", "冲正", "成功"]]
    found, _, records = _read(client, make_case, rows, ENDED)
    assert found == paired and records[2]["disposition"] == "imported", why
    assert paired or records[3]["disposition"] == "imported", why


@pytest.mark.parametrize("word", ["转账", "退款"])
@pytest.mark.parametrize("why,others,asked", [
    ("every other payment has no minus", ["3.00", "4.00"], True),
    ("as many payments have no minus", ["3.00", "-4.00", "6.00"], True),
    ("the ledger writes its payments with one", ["-3.00", "-4.00"], False),
])
def test_a_minus_no_balance_reads_counts_and_is_asked_about(client, make_case, word, why, others, asked):
    rows = [FIRST, *(_row(f"09:0{at}:00", amount, party=C) for at, amount in enumerate(others)),
            _row("10:00:00", "-20.00", text=word)]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    details = records[len(rows) + 1]["details"]
    assert (A, B, "20.00") in flows and records[len(rows) + 1]["disposition"] == "imported", why
    assert ("possible_reversal_pair" in details) is asked and "reversal_role" not in details, why
    assert not asked or details["possible_reversal_reason"].endswith("可能是退回的款项"), why


def test_a_minus_of_an_amount_paid_before_counts_and_is_asked_about(client, make_case):
    """The ledger writes a balance and paid the same amount: 出 and its minus still agree (maintainer, 2026-12-04)."""
    rows = [_row("08:00:00", "5.00", "进", "105.00", party=C), _row("09:00:00", "20.00"), _row("10:00:00", "-20.00")]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert flows.count((A, B, "20.00")) == 2 and "possible_reversal_pair" in records[4]["details"]


def test_a_minus_of_an_amount_paid_before_is_asked_about_where_most_payments_have_one(client, make_case):
    rows = [_row("08:00:00", "5.00", "进", "105.00", party=C), _row("09:00:00", "20.00"), _row("09:30:00", "-3.00"),
            _row("09:40:00", "-4.00"), _row("10:00:00", "-20.00")]
    _, _, records = _read(client, make_case, rows, HEADERS)
    assert records[6]["disposition"] == "imported" and "possible_reversal_pair" in records[6]["details"]


def test_a_minus_that_does_not_count_is_not_marked(client, make_case):
    rows = [FIRST, _row("09:00:00", "3.00", party=C), _row("10:00:00", "-30.00", status="失败")]
    _, _, records = _read(client, make_case, rows, HEADERS)
    assert records[4]["disposition"] == "non_transaction" and "possible_reversal_pair" not in records[4]["details"]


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
    assert len(source_ledger.open_questions(case_id, [row["id"] for row in ledger])) == 1


@pytest.mark.parametrize("not_done", ["失败", "2"])
@pytest.mark.parametrize("why,failed,paid,back,paired,void", [
    ("a long number of two days before", ("2030-05-30", "SYN-LONG-3"), "SYN-LONG-5", "SYN-LONG-3", False, False),
    ("a long number of the day before", ("2030-05-31", "SYN-LONG-3"), "SYN-LONG-5", "SYN-LONG-3", False, True),
    ("a short number of the day before", ("2030-05-31", "3"), "5", "3", False, True),
    ("a short number of a week before", ("2030-05-25", "3"), "5", "3", True, False),
])
def test_a_failed_row_of_the_number_of_a_reversal_is_reached_the_same_however_written(
        client, make_case, not_done, why, failed, paid, back, paired, void):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = [_row("07:00:00", "5.00", "进", party=C, day="2030-05-20", status=done), _row("09:00:00", "20.00", number=failed[1], day=failed[0], status=not_done),
            _row("09:00:30", "20.00", number=paid, status=done),
            _row("09:02:00", "20.00", "进", number=back, text="冲正", status=done)]
    found, flows, _ = _read(client, make_case, rows, headers)
    assert flows.count((A, B, "20.00")) == (0 if paired else 1), why
    assert flows.count((B, A, "20.00")) == (0 if paired or void else 1), why
    assert not paired or found == {4, 5}, why


@pytest.mark.parametrize("not_done", ["失败", "2"])
def test_a_reversal_whose_balance_stands_still_is_of_the_failed_row(client, make_case, not_done):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = [_row("08:00:00", "5.00", "进", "105.00", party=C, status=done), _row("09:00:00", "20.00", balance="85.00", status=done),
            _row("09:01:00", "20.00", balance="85.00", status=not_done), _row("09:02:00", "20.00", "进", "85.00", text="冲正", status=done),
            _row("23:00:00", "1.00", balance="84.00", party=C, status=done)]
    _, flows, _ = _read(client, make_case, rows, headers)
    assert (A, B, "20.00") in flows and (B, A, "20.00") not in flows


def test_a_reversal_told_apart_stays_so_where_another_took_back_a_failed_row(client, make_case):
    """One name for two things made the whole file unreadable."""
    rows = [_row("09:00:00", "20.00", balance="935", status="1", day="2030-06-02"), _row("13:00:00", "20.00", balance="980", status="2", day="2030-06-02"),
            _row("09:00:00", "20.00", "进", "1000", text="冲正", status="1", day="2030-06-03"),
            _row("11:00:00", "30.00", balance="1000", party=C, status="2", day="2030-06-03"),
            _row("12:00:00", "30.00", "进", "1000", text="冲正", party=C, status="1", day="2030-06-03")]
    _, flows, _ = _read(client, make_case, rows, CODED)
    assert (A, B, "20.00") in flows and (C, A, "30.00") not in flows


@pytest.mark.parametrize("why,rows,paired", [
    ("the open one alone, its number", [("09:00:00", "SYN-LONG-7", "处理中"), ("09:02:00", "SYN-LONG-7", "成功")], {2, 3}),
    ("the open one alone, its number named", [("09:00:00", "SYN-LONG-7", "处理中"), ("09:02:00", "", "成功", "冲正 原交易流水号：SYN-LONG-7")], {2, 3}),
    ("the open one alone, no number", [("09:00:00", "", "处理中"), ("09:02:00", "", "成功")], {2, 3}),
    ("a failed one nearer", [("09:00:00", "", "成功"), ("09:01:00", "", "失败"), ("09:02:00", "", "成功")], set()),
    ("a failed one in the moment of the reversal", [("09:00:00", "", "成功"), ("09:02:00", "", "失败"), ("09:02:00", "", "成功")], set()),
    ("a failed one before", [("09:00:00", "", "失败"), ("09:01:00", "", "成功"), ("09:02:00", "", "成功")], {3, 4}),
    ("a failed one after", [("09:00:00", "", "成功"), ("09:03:00", "", "失败"), ("09:02:00", "", "成功")], {2, 4}),
])
def test_a_table_of_both_ends_reads_open_and_failed_rows_as_a_ledger_does(client, make_case, why, rows, paired):
    last = len(rows) - 1
    table = [[f"2030-06-01 {clock}", *((B, A) if at == last else (A, B)), "20.00", "CNY", number,
              text[0] if text else "冲正" if at == last else "转账", status] for at, (clock, number, status, *text) in enumerate(rows)]
    table.append(["2030-06-01 23:00:00", A, C, "1.00", "CNY", "", "转账", "成功"])
    found, _, records = _read(client, make_case, table, ENDED)
    assert found == paired, why
    assert paired or _open(records[last + 2]), why


@pytest.mark.parametrize("not_done", ["失败", "2"])
def test_a_reversal_with_only_a_failed_row_before_it_and_nothing_to_tie_them_counts_and_is_marked(client, make_case, not_done):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = [_row("08:00:00", "5.00", "进", party=C, status=done), _row("09:00:00", "20.00", status=not_done),
            _row("09:02:00", "20.00", "进", text="冲正", status=done)]
    found, flows, records = _read(client, make_case, rows, headers)
    assert not found and (A, B, "20.00") not in flows and flows.count((B, A, "20.00")) == 1 and _open(records[4])


@pytest.mark.parametrize("not_done", ["失败", "2"])
@pytest.mark.parametrize("last,counts", [("124.00", True), ("104.00", False)])
def test_the_balance_after_a_reversal_of_the_number_of_a_failed_row_says_whether_money_came_in(client, make_case, not_done, last, counts):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = [_row("08:00:00", "5.00", "进", "105.00", party=C, status=done),
            _row("09:00:00", "20.00", balance="105.00", number="SYN-LONG-7", status=not_done),
            _row("09:02:00", "20.00", "进", number="SYN-LONG-7", text="冲正", status=done), _row("23:00:00", "1.00", balance=last, party=C, status=done)]
    _, flows, records = _read(client, make_case, rows, headers)
    assert flows.count((B, A, "20.00")) == int(counts) and (not counts or _open(records[4]))


@pytest.mark.parametrize("not_done", ["失败", "2"])
@pytest.mark.parametrize("why,failed,back,last,between", [
    ("the reversal writes its balance", "", "105.00", "104.00", False),
    ("only the row after it does", "", "", "104.00", False),
    ("another failed row stands between", "", "105.00", "104.00", True),
    ("the failed payment was debited and returned", "85.00", "", "104.00", False),
])
def test_a_failed_row_is_no_movement_of_the_balances(client, make_case, not_done, why, failed, back, last, between):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = [_row("08:00:00", "5.00", "进", "105.00", party=C, status=done),
            _row("09:00:00", "20.00", balance=failed, number="SYN-LONG-7", status=not_done),
            *([_row("09:01:00", "33.00", number="SYN-LONG-8", party=C, status=not_done)] if between else []),
            _row("09:02:00", "20.00", "进", back, "SYN-LONG-7", "冲正", status=done), _row("23:00:00", "1.00", balance=last, party=C, status=done)]
    _, flows, _ = _read(client, make_case, rows, headers)
    assert (B, A, "20.00") not in flows and (A, B, "20.00") not in flows, why


@pytest.mark.parametrize("not_done", ["失败", "2"])
def test_a_long_number_days_old_leaves_open_what_a_balance_does_not_show(client, make_case, not_done):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = [_row("09:00:00", "20.00", number="SYN-LONG-3", day="2030-05-30", status=not_done),
            _row("08:00:00", "5.00", "进", "105.00", party=C, status=done), _row("09:00:00", "20.00", number="SYN-LONG-5", status=done),
            _row("09:01:00", "7.00", number="SYN-LONG-7", party=C, status=done),
            _row("09:02:00", "20.00", "进", "98.00", "SYN-LONG-3", "冲正", status=done)]
    found, flows, records = _read(client, make_case, rows, headers)
    assert not found and (A, B, "20.00") in flows and (B, A, "20.00") in flows and _open(records[6])


@pytest.mark.parametrize("not_done", ["失败", "2"])
@pytest.mark.parametrize("why,day,flag", [("a receipt of the day before", "2030-05-31", "进"), ("a payment of the next day", "2030-06-02", "出"),
                                          ("a payment of a week before", "2030-05-25", "出")])
def test_a_short_number_given_again_does_not_hide_the_failed_row(client, make_case, not_done, why, day, flag):
    done, headers = ("成功", HEADERS) if not_done == "失败" else ("1", CODED)
    rows = sorted([_row("09:00:00", "20.00", number="3", status=not_done), _row("09:02:00", "20.00", "进", number="3", text="冲正", status=done),
                   _row("10:00:00", "20.00", flag, number="3", day=day, status=done)])
    _, flows, _ = _read(client, make_case, rows, headers)
    assert flows == [(A, B, "20.00") if flag == "出" else (B, A, "20.00")], why
