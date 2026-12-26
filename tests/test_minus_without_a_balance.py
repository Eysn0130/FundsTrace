"""A minus beside 收付标志 that no balance reads and that no word calls a reversal (2026-12-24): a card's repayments
printed 进 with a minus came in. 进 with a minus like an earlier one took it back and is dotted; a payment like it
before proves nothing of 出 with a minus, which counts as paid and is asked about (2026-12-25)."""

import pytest

from app import source_ledger, table_amount_sign
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _question, _records
from test_review_direction_fixes import _raw_flows, _strict_carriers
from test_table_cancellations import transaction
from test_table_restorations import _facts

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]


def _row(day, party, amount, flag, balance="", number="", text="转账"):
    return [f"2030-06-{day:02d} 09:00:00" if isinstance(day, int) else day, A, party, amount, flag, balance, "CNY",
            number, text]


def _read(rows):
    """{which row: (reason, "in" or "out" or None, details)}"""
    from app import table_import
    plan = table_import.parse(_csv(HEADERS, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == A else "out" for row in plan["rows"]}
    return {record["source_row"] - 1: (record["reason_code"], flows.get(record["record_no"]), record["details"])
            for record in plan["records"]}


def _ways(rows):
    read = _read(rows)
    return [read[n][1] for n in range(1, len(rows) + 1)]


SPENT = [_row(day, C, amount, "出", text="消费") for day, amount in ((1, "101.37"), (2, "233.58"), (3, "412.91"))]
# Each repays payments that stand one after the other: the first two, the last two, all three.
REPAID = [_row(day, "", f"-{amount}", "进", text="还款") for day, amount in ((4, "334.95"), (8, "646.49"), (12, "747.86"))]


def test_a_card_that_prints_its_repayments_with_a_minus_was_repaid():
    rows = [*SPENT, *REPAID, _row(20, "", "20.00", "进", text="还款"), _row(21, C, "4.00", "出", text="消费")]
    read = _read(rows)
    assert [read[n][1] for n in range(1, 9)] == ["out"] * 3 + ["in"] * 4 + ["out"]
    assert not any("possible_reversal_pair" in details for *_, details in read.values())


def test_a_repayment_printed_both_ways_when_the_notation_turns_counts_once():
    twins = [_row(20, "", "20.00", "进", number="SYN-7", text="还款"), _row(20, "", "-20.00", "进", number="SYN-7", text="还款")]
    read = _read([*SPENT, *REPAID, *twins])
    assert [read[n][1] for n in (7, 8)] == ["in", None] and "amount_sign_question" in read[8][2]


def _repaid(*amounts):
    return [_row(4 + day, "", f"-{amount}", "进", text="还款") for day, amount in enumerate(amounts)]


def _paid(*amounts):
    return [_row(f"2030-05-{day:02d} 09:00:00", C, amount, "出", text="消费") for day, amount in enumerate(amounts, 1)]


# Many small round payments: a sum of them meets any whole amount.
ROUND = [_row(f"2030-05-{1 + n // 20:02d} {n % 20:02d}:00:00", C, f"{1 + n % 3}.00", "出", text="消费") for n in range(60)]


@pytest.mark.parametrize("why,rows", [
    ("two rows show no notation", [*SPENT, *REPAID[:2]]),
    ("nothing shows what they paid for", [*SPENT, *_repaid("50.00", "60.00", "70.00")]),
    ("only two repay what was spent", [*SPENT, *REPAID[:2], *_repaid("50.00", "60.00", "70.00")]),
    ("one amount three times is one", [*SPENT, *_repaid("334.95", "334.95", "334.95", "646.49")]),
    ("each is one earlier payment, which it may take back", [*SPENT, *_repaid("101.37", "233.58", "412.91")]),
    ("they stand before what they would repay", [_row(20 + n, C, row[3], "出") for n, row in enumerate(SPENT)] + REPAID),
    ("sums of round payments meet any amount", [*ROUND, *_repaid("20.00", "35.00", "51.00")]),
    ("sums of thousands meet any thousand", [*_paid("1000.00", "2000.00", "3000.00"), *_repaid("3000.00", "5000.00", "6000.00")]),
    ("sums of hundreds do beside an odd payment", [*_paid("300.00", "500.00", "12.34", "200.00", "900.00", "400.00"),
                                                   *_repaid("800.00", "1100.00", "1300.00")]),
    ("sums of one price meet its multiples", [*_paid(*["12.35"] * 9), *_repaid("24.70", "49.40", "61.75")]),
    ("thousands with a fee each meet others", [*_paid(*["1000.00", "5.50", "3000.00", "5.50", "2000.00", "5.50", "4000.00", "5.50"]),
                                               *_repaid("3005.50", "5011.00", "6005.50")]),
    ("one payment was taken back", [*SPENT[:2], _row("2030-06-02 10:00:00", C, "-233.58", "出", text="冲正"), SPENT[2], *REPAID]),
    ("a minus took money back before", [*SPENT, _row("2030-06-03 10:00:00", C, "-9.00", "进", text="冲正"), *REPAID]),
    ("money came in without one before", [_row(1, "", "50.00", "进"), *SPENT, *REPAID]),
    ("出 bears a minus too", [*SPENT, _row(3, C, "-7.00", "出"), *REPAID]),
    ("nothing was paid out", REPAID),
    ("the ledger writes a balance", [*SPENT[:2], _row(3, C, "3.00", "出", balance="90.00"), *REPAID]),
])
def test_a_minus_beside_money_in_waits_where_it_is_no_notation(why, rows):
    read = _read(rows)
    minus = [n for n, row in enumerate(rows, 1) if row[4] == "进" and row[3].startswith("-") and row[-1] != "冲正"]
    assert [read[n][1] for n in minus] == [None] * len(minus), why
    assert all("amount_sign_question" in read[n][2] for n in minus), why


@pytest.mark.parametrize("order", [lambda rows: rows, lambda rows: rows[::-1], lambda rows: rows[1::2] + rows[::2]])
def test_a_repayment_names_the_payments_it_repays_however_the_table_is_printed(order):
    # Two payments of one moment: which of them stands first is nowhere written.
    spent = [*SPENT, _row(3, C, "55.12", "出", text="消费")]
    rows = order([*spent, *_repaid("334.95", "701.61", "802.98"), _row(20, "", "20.00", "进")])
    place = {row[3]: n for n, row in enumerate(rows, 2)}
    read = _read(rows)
    a, b, c, d = (place[row[3]] for row in spent)
    covered = {"-334.95": {a, b}, "-701.61": {b, c, d}, "-802.98": {a, b, c, d}}
    for amount, payments in covered.items():
        _, way, details = read[place[amount] - 1]
        note = details.get("sign_convention", "")
        assert way == "in" and note.startswith(table_amount_sign.REPAID_CONVENTION)
        own = f"第 {place[amount]} 行等于第 {'、'.join(map(str, sorted(payments)))} 行付款的合计"
        assert note.split("：", 1)[1].split("；")[0] == own and note.count("行等于第") == 3


@pytest.mark.parametrize("status,way", [("成功", "in"), ("处理中", None), ("失败", None)])
def test_only_a_payment_that_was_made_shows_what_was_repaid(status, way):
    from app import table_import
    rows = [[*row, status if row is SPENT[1] else "成功"] for row in (*SPENT, *REPAID)]
    plan = table_import.parse(_csv([*HEADERS, "交易状态"], rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == A else "out" for row in plan["rows"]}
    read = {record["source_row"]: flows.get(record["record_no"]) for record in plan["records"]}
    assert [read[n] for n in (5, 6, 7)] == [way] * 3


@pytest.mark.parametrize("why,first,ways", [
    ("money came in there before without a minus", _row("2030-05-01 09:00:00", C, "50.00", "进"), [None] * 3),
    ("money came in there afterwards", _row(28, C, "50.00", "进"), ["in"] * 3),
    ("a balance stands there", _row("2030-05-01 09:00:00", C, "50.00", "出", balance="90.00"), [None] * 3),
    ("one of them is printed there without its minus", _row(12, C, "747.86", "进"), ["in", "in", None]),
    ("another account's money", [*_row("2030-05-01 09:00:00", A, "50.00", "进", balance="90.00")[:1], C, A, "50.00", "进", "90.00", "CNY", "", "转账"], ["in"] * 3),
])
def test_what_another_table_of_the_file_says_of_the_account_counts(why, first, ways):
    # The heading again, in another order, begins another table.
    from app import table_import
    other = [HEADERS[:3] + [HEADERS[5], HEADERS[3], HEADERS[4]] + HEADERS[6:]]
    lines = [first[:3] + [first[5], first[3], first[4]] + first[6:]]
    body = _csv(other[0], [*lines, HEADERS, *SPENT, *REPAID])
    plan = table_import.parse(body, suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == A else "out" for row in plan["rows"]}
    read = {record["source_row"]: flows.get(record["record_no"]) for record in plan["records"]}
    assert [read[n] for n in (4, 5, 6)] == ["out"] * 3 and [read[n] for n in (7, 8, 9)] == ways, why


def test_a_row_read_as_a_repayment_moves_otherwise_where_the_user_says_so():
    rows = [*SPENT, *REPAID]
    details = _read(rows)[4][2]
    assert table_amount_sign.choice("imported", details, "in") == {"direction": "in", "answered": False}
    assert table_amount_sign.choice("imported", _read(rows)[1][2], "out") is None
    facts = _facts(rows)
    for way in ("in", "out"):
        read = table_amount_sign.decide(facts, set(), answers={("table.csv", 5): way, ("table.csv", 2): "in"})["direction"]
        assert read["table.csv", 5][:3] == ("direction", way, table_amount_sign.ANSWER_BASIS)
        assert read["table.csv", 6][1] == "in" and ("table.csv", 2) not in read


def test_a_second_print_is_not_the_row_before_a_minus():
    """20.00 came back twice in one moment, and the table prints every row twice. From the 120.00 of a second print down
    to 100.00 the first would have been paid."""
    back = [_row("2030-06-04 09:00:00", B, "-20.00", "出", balance, number) for balance, number in (("100.00", "SYN-1"), ("120.00", "SYN-2"))]
    rows = [_row(1, B, "20.00", "出", "100.00"), _row(2, B, "20.00", "出", "80.00"), *back, _row(5, C, "3.00", "出", "117.00"),
            _row(6, C, "4.00", "进", "121.00"), _row(7, C, "5.00", "出", "116.00"), _row(8, C, "6.00", "出", "110.00")]
    ways = _ways([row for row in rows for _ in range(2)])
    assert ways == [way for way in ("out", "out", "in", "in", "out", "in", "out", "out") for _ in range(2)]


PAID = [_row(1, B, "20.00", "出"), _row(2, C, "7.00", "出")]


@pytest.mark.parametrize("balance", ["", "500.00"])
def test_a_like_payment_before_it_proves_no_minus_taken_back(balance):
    rows = [*PAID, _row(3, C, "3.00", "出", balance=balance), _row(4, B, "-20.00", "出")]
    read = _read(rows)
    assert [read[n][1] for n in range(1, 5)] == ["out"] * 4
    assert _asked(rows, 1, 2, 3, 4) == [("out", False)] * 3 + [("out", True)]
    assert not any("possible_reversal_pair" in details for *_, details in read.values())


def test_a_minus_takes_back_the_like_receipt_before_it():
    read = _read([_row(1, B, "20.00", "进"), _row(2, C, "7.00", "进"), _row(3, B, "-20.00", "进")])
    assert [read[n][1] for n in (1, 2, 3)] == ["in", "in", "out"]
    assert read[3][2]["possible_reversal_pair"] == "2" and "reversal_role" not in read[3][2]
    assert read[3][2]["possible_reversal_reason"] == "负数没有余额可核，按退回第 2 行计入"


def test_one_receipt_is_taken_back_once():
    read = _read([_row(1, B, "20.00", "进"), _row(2, C, "7.00", "进"), _row(3, C, "8.00", "进"), _row(4, B, "-20.00", "进"),
                  _row(5, B, "-20.00", "进")])
    assert read[4][1] == "out" and read[5][1] is None


@pytest.mark.parametrize("why,rows", [
    ("another party", [*PAID, _row(3, C, "-20.00", "出")]),
    ("another amount", [*PAID, _row(3, B, "-19.00", "出")]),
    ("paid only afterwards", [PAID[1], _row(2, C, "8.00", "出"), _row(3, B, "-20.00", "出"), _row(4, B, "20.00", "出")]),
    ("a table that writes payments with a minus", [PAID[0], _row(2, C, "-7.00", "出"), _row(3, B, "-20.00", "出")]),
])
def test_a_minus_beside_money_out_is_paid_where_nothing_like_it_stands_before(why, rows):
    read = _read(rows)
    n = next(n for n, row in enumerate(rows, 1) if row[2:4] in (["%s" % row[2], "-20.00"], ["%s" % row[2], "-19.00"]))
    # It names no row it takes back. Where the ledger writes its payments without a minus, it is asked about (2026-12-24).
    assert read[n][1] == "out" and not read[n][2].get("possible_reversal_pair"), why
    assert ("possible_reversal_reason" in read[n][2]) is (why != "a table that writes payments with a minus"), why


@pytest.mark.parametrize("after,way", [("60.00", "out"), ("100.00", "in")])
def test_the_balances_around_a_row_without_one_say_how_it_moved(after, way):
    rows = [_row(1, C, "1.00", "出", "100.00"), _row(2, B, "20.00", "出", "80.00"), _row(3, B, "-20.00", "出"),
            _row(4, C, "1.00", "出", f"{float(after) - 1:.2f}"), _row(5, C, "2.00", "进", f"{float(after) + 1:.2f}"),
            _row(6, C, "3.00", "出", f"{float(after) - 2:.2f}")]
    read = _read(rows)
    assert read[3][1] == way and "possible_reversal_pair" not in read[3][2]


def _back(rows, *numbers):
    """The way each of the rows went, and whether it was counted as money that came back."""
    read = _read(rows)
    return [(read[n][1], bool(read[n][2].get("possible_reversal_pair"))) for n in numbers]


def _asked(rows, *numbers):
    """The way each of the rows counts, and whether 2+1 is asked for its direction."""
    read = _read(rows)
    return [(read[n][1], '"field":"direction"' in read[n][2].get("amount_sign_question", "").replace(" ", "")) for n in numbers]


PLAIN = [_row(1, C, "3.00", "出"), _row(2, C, "4.00", "出")]
RECEIVED = [_row(1, C, "3.00", "进"), _row(2, C, "4.00", "进")]


@pytest.mark.parametrize("why,rows,minus", [
    ("two of them were paid", [
        _row(1, C, "1.00", "出", "120.00"), _row(2, B, "20.00", "出", "100.00"), _row(3, B, "20.00", "出", "80.00"),
        _row(4, B, "-20.00", "出"), _row(5, B, "-20.00", "出"), _row(6, C, "1.00", "出", "39.00"),
        _row(7, C, "2.00", "进", "41.00"), _row(8, C, "1.00", "出", "40.00")], (4, 5)),
    ("another row beside it writes none", [
        _row(1, C, "1.00", "出", "120.00"), _row(2, B, "20.00", "出", "100.00"), _row(3, B, "-20.00", "出"),
        _row(4, C, "5.00", "出"), _row(5, C, "1.00", "出", "74.00"), _row(6, C, "2.00", "进", "76.00"),
        _row(7, C, "1.00", "出", "75.00")], (3,)),
    ("nothing moved", [
        _row(1, C, "1.00", "出", "120.00"), _row(2, B, "20.00", "出", "100.00"), _row(3, B, "-20.00", "出"),
        _row(4, C, "1.00", "出", "99.00"), _row(5, C, "2.00", "进", "101.00"), _row(6, C, "1.00", "出", "100.00")], (3,)),
])
def test_a_minus_between_balances_that_do_not_show_it_taken_back_counts_as_paid_and_asks(why, rows, minus):
    """What nothing decides counts by its flag, with a question (2026-12-25): no 出 is left out for its minus."""
    assert _back(rows, *minus) == [("out", False)] * len(minus), why
    assert _asked(rows, *minus) == [("out", True)] * len(minus), why


def test_a_table_printed_again_reads_a_minus_once():
    paid = _row(3, B, "20.00", "出", number="SYN-1")
    again = [_row(4, B, "-20.00", "出", number="SYN-2"), _row(5, C, "6.00", "出", number="SYN-3")]
    assert _asked([*PLAIN, paid, *again, *again], 4, 6) == [("out", True)] * 2
    # Two repayments printed twice are two, no notation.
    repaid = [_row(4, "", "-20.00", "进", number="SYN-2"), _row(5, "", "-30.00", "进", number="SYN-3")]
    assert _back([*PLAIN, *repaid, *repaid], 3, 4, 5, 6) == [(None, False)] * 4


def test_a_table_that_turns_to_writing_payments_with_a_minus_takes_none_back():
    rent = [_row(f"2030-{month:02d}-01 09:00:00", B, "30.00" if month < 7 else "-30.00", "出") for month in range(1, 11)]
    others = [_row(f"2030-{month:02d}-05 09:00:00", C, f"{month}.00", "出") for month in (1, 2, 3)]
    assert _asked([*rent, *others], 7, 8, 9, 10) == [("out", True)] * 4
    # A payment written without one afterwards: the table did not turn.
    assert _asked([*rent, *others, _row("2030-11-05 09:00:00", C, "5.00", "出")], 7, 8, 9, 10) == [("out", True)] * 4


def test_a_minus_takes_back_the_row_that_names_its_party_first():
    rows = [*RECEIVED, _row(3, B, "20.00", "进"), _row(4, "", "20.00", "进"), _row(5, B, "-20.00", "进"), _row(6, C, "-20.00", "进")]
    read = _read(rows)
    assert [(read[n][1], read[n][2]["possible_reversal_pair"]) for n in (5, 6)] == [("out", "4"), ("out", "5")]


def test_a_minus_takes_back_the_last_receipt_before_it_however_the_table_is_ordered():
    rows = [_row(5, B, "-20.00", "进"), _row(6, B, "20.00", "进"), _row(3, B, "20.00", "进"), _row(1, B, "20.00", "进")]
    assert _read(rows)[1][2]["possible_reversal_pair"] == "4"


@pytest.mark.parametrize("why,like", [
    ("it says it is a reversal", _row(3, B, "20.00", "出", text="冲正")),
    ("it was taken back by one", _row(3, B, "20.00", "出", number="SYN-9")),
])
def test_a_row_of_a_reversal_is_not_taken_back(why, like):
    undone = [_row(4, B, "-20.00", "出", number="SYN-9", text="冲正")] if like[7] else []
    rows = [*PLAIN, _row(3, C, "5.00", "出"), like, *undone, _row(5, B, "-20.00", "出")]
    assert _back(rows, len(rows))[0][1] is False, why


@pytest.mark.parametrize("refund", [_row(5, B, "20.00", "进", text="退款"), _row(5, B, "-20.00", "出", text="退款")])
def test_a_payment_a_refund_gave_back_is_not_taken_back_again(refund):
    paid, minus = _row(4, B, "20.00", "出"), _row(6, B, "-20.00", "出")
    # 退款 beside 出 and a minus is a clue alone.
    came = "in" if refund[4] == "进" else "out"
    assert _back([*PLAIN, _row(3, C, "5.00", "出"), paid, refund, minus], 5, 6) == [(came, False), ("out", False)]
    assert _asked([*PLAIN, _row(3, C, "5.00", "出"), paid, refund, minus], 6) == [("out", True)]
    # Another payment like it proves nothing either.
    assert _asked([*PLAIN, _row(3, B, "20.00", "出"), paid, refund, minus], 6) == [("out", True)]


@pytest.mark.parametrize("why,rows,expected", [
    ("the balances show it paid", [_row(1, C, "1.00", "出", "100.00"), _row(2, B, "20.00", "出", "80.00"),
                                   _row(3, B, "-20.00", "出"), _row(4, C, "1.00", "出", "59.00")], "out"),
    ("the balances show that nothing moved", [_row(1, C, "1.00", "出", "100.00"), _row(2, B, "20.00", "出", "80.00"),
                                              _row(3, B, "-20.00", "出"), _row(4, C, "1.00", "出", "79.00")], "out"),
    ("the table writes payments with a minus", [_row(1, C, "-1.00", "出"), _row(2, C, "-3.00", "出"), _row(3, C, "-5.00", "出"),
                                                _row(4, B, "20.00", "出"), _row(5, B, "-20.00", "出")], "out"),
    ("only a payment like it stands before", [*PLAIN, _row(3, B, "20.00", "出"), _row(4, B, "-20.00", "出")], "out"),
])
def test_the_word_refund_never_changes_how_a_minus_moved(why, rows, expected):
    place = next(n for n, row in enumerate(rows, 1) if row[3] == "-20.00")
    for text in ("转账", "退款"):
        worded = [list(row) for row in rows]
        worded[place - 1][-1] = text
        way, marks = _read(worded)[place][1:3]
        assert way == expected, (why, text)
        assert "possible_reversal_pair" not in marks or not marks["possible_reversal_pair"], (why, text)


def test_a_refund_does_not_hide_the_other_print_of_a_repayment():
    twins = [_row(20, B, amount, "进", number="SYN-7", text="还款") for amount in ("20.00", "-20.00")]
    assert _back([*SPENT, *REPAID, *twins, _row(22, B, "20.00", "出", text="退款")], 7, 8) == [("in", False), (None, False)]


def test_the_balances_still_tell_of_a_minus_after_a_refund():
    rows = [_row(1, C, "1.00", "出", "120.00"), _row(2, B, "20.00", "出", "100.00"), _row(3, B, "20.00", "进", "120.00", text="退款"),
            _row(4, B, "-20.00", "出"), _row(5, C, "1.00", "出", "99.00"), _row(6, C, "2.00", "进", "101.00"), _row(7, C, "1.00", "出", "100.00")]
    assert _back(rows, 4) == [("out", False)]


def test_a_waiting_row_beside_it_tells_nothing_of_a_minus():
    # 进 -10 contradicts itself and waits: read as its flag it would leave the balances a payment of 10 for the row before it.
    rows = [_row(1, C, "1.00", "出", "120.00"), _row(2, B, "10.00", "出", "110.00"), _row(3, C, "1.00", "出", "109.00"),
            _row(4, B, "-10.00", "出"), _row(5, "", "-10.00", "进", "109.00"), _row(6, C, "2.00", "进", "111.00"),
            _row(7, C, "1.00", "出", "110.00")]
    assert _asked(rows, 4, 5) == [("out", True), (None, True)]


def test_a_reversal_with_its_original_gives_no_other_payment_back():
    rows = [*PLAIN, _row(3, C, "5.00", "出"), _row(4, B, "20.00", "出", number="SYN-1"), _row(5, B, "20.00", "出", number="SYN-2"),
            _row(6, B, "-20.00", "出", number="SYN-2", text="冲正"), _row(7, B, "-20.00", "出")]
    assert _asked(rows, 7) == [("out", True)]
    # Nor of receipts: the minus takes back the one that no reversal did.
    read = _read([[*row[:4], "进", *row[5:]] for row in rows])
    assert read[7][1] == "out" and read[7][2]["possible_reversal_pair"] == "5"


def test_two_prints_of_a_minus_share_what_the_balances_show_of_one():
    # Beside the first print the balances fall by the amount; the second ends the table.
    rows = [_row(1, C, "1.00", "出", "120.00"), _row(2, B, "20.00", "出", "100.00", "SYN-1"), _row(3, B, "-20.00", "出", number="SYN-2"),
            _row(4, C, "1.00", "出", "79.00", "SYN-3"), _row(5, C, "2.00", "进", "81.00", "SYN-4")]
    assert _back([*rows, *rows[1:3]], 3, 7) == [("out", False)] * 2


@pytest.mark.parametrize("why,first,ways", [
    ("one without a time", _row("", C, "50.00", "进"), [None] * 3),
    ("a later one does", _row(20, C, "50.00", "进"), ["in"] * 3),
])
def test_a_receipt_written_without_a_minus_before_the_repayments_denies_the_notation(why, first, ways):
    read = _read([first, *SPENT, *REPAID])
    assert [read[n][1] for n in (5, 6, 7)] == ways, why


def test_only_the_minus_rows_before_the_first_receipt_without_one_show_the_notation():
    rows = [*SPENT, *REPAID[:2], _row(10, "", "50.00", "进"), *REPAID[2:]]
    read = _read(rows)
    assert [read[n][1] for n in (4, 5, 7)] == [None] * 3


@pytest.mark.parametrize("written", [True, False])
def test_a_bank_feedback_minus_does_not_take_back_what_a_reversal_did(client, make_case, written):
    balance = (lambda value: value) if written else (lambda value: "")
    rows = [transaction(**{"交易时间": f"2026-01-01 10:0{n}:00", "交易金额": amount, "交易余额": balance(left),
                           "交易流水号": number, "摘要说明": text})
            for n, (amount, left, number, text) in enumerate([
                ("1.00", "100.00", "SYN-P0", ""), ("10.00", "90.00", "SYN-P1", ""), ("-10.00", "100.00", "SYN-P1", "冲正"),
                ("-10.00", "", "SYN-P2", "")])]
    for carrier, case_id, view in _strict_carriers(client, make_case, f"Taken {written}", rows):
        records = _records(client, case_id, view)
        assert not records[5]["details"].get("possible_reversal_pair") or records[5]["disposition"] == "cancelled", carrier
        assert ("SYN-COUNTER", "SYN-OWN", "10.00") not in _raw_flows(client, case_id), carrier


@pytest.mark.parametrize("status,way", [("", "out"), ("处理中", None)])
def test_a_minus_takes_nothing_back_where_nobody_knows_that_the_receipt_went_through(status, way):
    """A blank status is no record (2026-12-24): that receipt went through. Else 进 with a minus contradicts itself."""
    from app import table_import
    rows = [[*row, "成功"] for row in (*RECEIVED, _row(3, B, "20.00", "进"), _row(4, B, "-20.00", "进"))]
    rows[2][-1] = status
    plan = table_import.parse(_csv([*HEADERS, "交易是否成功"], rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [record["disposition"] for record in plan["records"]] == ["accepted"] * 3 + ["accepted" if way else "unresolved"]
    assert [("in" if row["payee_account"] == A else "out") for row in plan["rows"]] == ["in"] * 3 + [way] * bool(way)


def test_a_row_taken_back_is_dotted_and_counted_in_exports_and_survives_a_case_package(client, make_case):
    from test_export_pending_note import descriptions
    from test_mirror_pending_groups import export_import
    case_id = make_case("Taken back")
    _import(client, case_id, "back.csv", _csv(HEADERS, [_row(1, B, "20.00", "进"), _row(2, C, "7.00", "进"), _row(3, B, "-20.00", "进")]))
    flows = [(A, B, "20.00"), (B, A, "20.00"), (C, A, "7.00")]
    assert _money_flows(client, case_id) == flows
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{case_id}/flows",
                                                params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": case_id, "flow_ids": ids}).status_code == 200
    edges = client.get("/api/graph", params={"case_id": case_id}).json()["edges"]
    marked = [edge["possible_reversal"] for edge in edges if edge.get("possible_reversal")]
    assert [mark["count"] for mark in marked] == [1]
    assert source_ledger.reversal_suspect_note(int(case_id), marked[0]["ids"][0]) == (
        "原第 4 行：负数没有余额可核，按退回第 2 行计入。原表没有写冲正，请核对。")
    png, _ = descriptions(client, case_id, [str(value) for value in ids])
    assert "本案 1 条负数记录没有余额可核，已按退回计入" in png and "冲正" not in png
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == flows
    assert source_ledger.reversal_counts(int(restored))["taken_back"] == 1


@pytest.mark.parametrize("balance", ["", "100.00"])
def test_a_bank_feedback_row_that_names_no_reversal_is_not_refused_as_one(client, make_case, balance):
    rows = [transaction(**{"交易余额": balance}),
            transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "", "交易流水号": "SYN-P1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "交易余额": "", "交易流水号": "SYN-P2"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "-5.00", "收付标志": "进", "交易余额": "",
                           "交易流水号": "SYN-P3"})]
    for carrier, case_id, view in _strict_carriers(client, make_case, f"No word {balance}", rows):
        records = _records(client, case_id, view)
        assert _raw_flows(client, case_id) == [("SYN-OWN", "SYN-COUNTER", "1.00"), ("SYN-OWN", "SYN-COUNTER", "10.00"),
                                               ("SYN-OWN", "SYN-COUNTER", "10.00")], carrier
        assert "amount_sign_question" in records[4]["details"], carrier
        assert records[5]["reason_code"] == "negative_amount", carrier
        assert _question(records[5])["reason"] == "金额符号与收付标志矛盾", carrier
        assert not any("cancellation" in record["details"].get("validation_issues", "") for record in records.values()), carrier


def test_a_bank_feedback_minus_counted_by_its_flag_is_asked_about(client, make_case):
    """Nothing it could take back stands before it: it counts as paid, with a dot that names no other row."""
    rows = [transaction(), transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-P1"}),
            transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "-7.00", "交易余额": "", "交易流水号": "SYN-P2"})]
    for carrier, case_id, view in _strict_carriers(client, make_case, "Minus asked", rows):
        assert ("SYN-OWN", "SYN-COUNTER", "7.00") in _raw_flows(client, case_id), carrier
        details = _records(client, case_id, view)[4]["details"]
        assert details["possible_reversal_reason"].endswith("可能是退回的款项") and "reversal_role" not in details, carrier


@pytest.mark.parametrize("why,rows,minus,way", [
    ("the balances about it close only as received", [
        _row(1, B, "54.00", "出", "946.00"), _row(2, C, "-54.00", "出"), _row(3, B, "21.00", "出", "979.00")], 2, "in"),
    # Two rows like it were received, and still its own balances say paid.
    ("the balances about it close only as paid", [
        _row(1, B, "10.00", "出", "990.00"), _row(2, B, "-10.00", "出", "1000.00"), _row(3, B, "20.00", "出", "980.00"),
        _row(4, B, "-20.00", "出", "1000.00"), _row(5, B, "30.00", "出", "970.00"), _row(6, B, "-30.00", "出", "1000.00"),
        _row(7, C, "4.00", "进", "996.00"), _row(8, B, "3.00", "出", "993.00"), _row(9, C, "-9.00", "出"),
        _row(10, C, "5.00", "进", "989.00")], 9, "out"),
])
def test_a_minus_beside_money_out_counts_as_the_balances_about_it_read(why, rows, minus, way):
    reason, found, details = _read(rows)[minus]
    assert (reason, found, "amount_sign_question" in details) == ("transaction_valid", way, True), why


def test_a_payment_given_back_at_once_in_a_debt_was_received_though_one_balance_is_blank():
    rows = [_row(1, B, "20.00", "出", "1020.00"), _row(2, B, "35.00", "出", "1055.00"), _row(3, B, "10.00", "出"),
            _row(4, B, "-10.00", "出", "1055.00"), _row(5, B, "7.00", "出", "1062.00")]
    read = _read(rows)
    assert [read[n][1] for n in range(1, 6)] == ["out", "out", "out", "in", "out"] and "amount_sign_question" in read[4][2]


def test_rows_printed_again_are_no_second_proof_that_a_minus_was_received():
    rows = [_row(1, B, "-58.00", "出", "51142.00"), _row(2, B, "-58.00", "出", "51200.00"), _row(3, C, "-64.00", "出"),
            _row(4, C, "64.00", "出", "51072.00")]
    once, again = _ways(rows), _ways([*rows, *rows])
    assert once == ["out", "in", "out", "out"] and again == [*once, *once]


def test_one_row_proved_received_and_printed_again_explains_no_other_minus():
    rows = [_row(1, B, "64.00", "出", "936.00"), _row(2, B, "58.00", "出", "878.00"), _row(3, B, "-58.00", "出", "936.00"),
            _row(4, B, "30.00", "出", "906.00"), _row(5, C, "-9.00", "出"), _row(6, C, "5.00", "进", "1500.00")]
    once, again = _ways(rows), _ways([*rows, *rows])
    assert once == ["out", "out", "in", "out", "out", "in"] and again == [*once, *once]


@pytest.mark.parametrize("why,rows,ways,asked", [
    ("nothing tells", [("出", "", "10.00", ""), ("出", "", "20.00", ""), ("出", "", "-7.00", ""), ("进", "5.00", "", "")],
     ["out", "out", "out", "in"], [2]),
    ("the balances about it close only as received",
     [("出", "", "20.00", "970.00"), ("出", "", "-7.00", ""), ("出", "", "5.00", "972.00")], ["out", "in", "out"], [1]),
    ("two rows like it were received", [
        ("出", "", "10.00", "990.00"), ("出", "", "-10.00", "1000.00"), ("出", "", "20.00", "980.00"),
        ("出", "", "-20.00", "1000.00"), ("出", "", "9.00", "991.00"), ("出", "", "-7.00", ""), ("进", "5.00", "", "1500.00")],
     ["out", "in", "out", "in", "out", "in", "in"], [5]),
])
def test_a_minus_in_the_paid_column_beside_money_out_counts_and_asks(why, rows, ways, asked):
    from app import table_import
    raw = _csv(["交易时间", "本方账号", "对方账号", "收付标志", "收入金额", "支出金额", "余额", "交易币种"],
               [[f"2030-06-{day:02d} 09:00:00", A, B, *cells, "CNY"] for day, cells in enumerate(rows, 1)])
    plan = table_import.parse(raw, suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [("in" if row["payee_account"] == A else "out") for row in plan["rows"]] == ways, why
    records = plan["records"][-len(rows):]
    assert [n for n, record in enumerate(records) if "amount_sign_question" in record["details"]] == asked, why


@pytest.mark.parametrize("rows,ways,asked", [
    # A reversal takes back what its flag and its column name.
    ([("20.00", "970.00", "消费"), ("-7.00", "", "冲正"), ("5.00", "972.00", "消费")], ["out", "in", "out"], [1]),
    # The column writes its payments with a minus: a plus beside 出 is a payment still.
    ([("-10.00", "", "消费"), ("-20.00", "", "消费"), ("-30.00", "", "消费"), ("5.00", "", "消费")], ["out"] * 4, [3]),
])
def test_a_sign_unlike_its_paid_column_beside_money_out_counts_and_asks(rows, ways, asked):
    from app import table_import
    raw = _csv(["交易时间", "本方账号", "对方账号", "收付标志", "收入金额", "支出金额", "余额", "摘要", "交易币种"],
               [[f"2030-06-{day:02d} 09:00:00", A, B, "出", "", *cells, "CNY"] for day, cells in enumerate(rows, 1)])
    plan = table_import.parse(raw, suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [("in" if row["payee_account"] == A else "out") for row in plan["rows"]] == ways
    assert [n for n, record in enumerate(plan["records"][-len(rows):]) if "amount_sign_question" in record["details"]] == asked


TWICE = [("5.00", "出", "1000.00", 1), ("20.00", "出", "980.00", 2), ("20.00", "出", "960.00", 3)]
SAME_SECOND = {
    "like rows came back": [*TWICE, ("-7.00", "出", "967.00", 4), ("-8.00", "出", "975.00", 5),
                            ("-30.00", "出", "1005.00", 6), ("-30.00", "出", "1035.00", 6),
                            ("9.00", "出", "1026.00", 7), ("6.00", "进", "1032.00", 8)],
    "no like row": [*TWICE, ("-30.00", "出", "990.00", 6), ("-30.00", "出", "1020.00", 6),
                    ("9.00", "出", "1011.00", 7), ("6.00", "进", "1017.00", 8)],
}


@pytest.mark.parametrize("prints", [1, 2, 3])
@pytest.mark.parametrize("why", SAME_SECOND)
def test_a_block_printed_again_reads_as_its_first_print(why, prints):
    """Two alike of one second between balances 60.00 apart both came in, however often the block is printed."""
    rows = [_row(day, B, amount, flag, balance) for amount, flag, balance, day in SAME_SECOND[why]]
    ways = ["in" if row[3].startswith("-") or row[4] == "进" else "out" for row in rows]
    assert _ways(rows * prints) == ways * prints


@pytest.mark.parametrize("state", ["处理中", "00"])
def test_a_minus_whose_row_already_asks_how_it_ended_says_that_its_way_is_open(state):
    from app import table_import
    rows = [[*row, word] for row, word in zip([*PAID, _row(4, B, "-20.00", "出")], ("成功", "成功", state))]
    plan = table_import.parse(_csv([*HEADERS, "交易状态"], rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    details = next(record["details"] for record in plan["records"] if record["source_row"] == 4)
    assert next(row for row in plan["rows"] if row["_source_row"] == next(
        record["record_no"] for record in plan["records"] if record["source_row"] == 4))["payer_account"] == A
    assert "amount_sign_question" in details and "可能是退回" in details["possible_reversal_reason"]


def test_one_row_printed_twice_at_once_moves_one_way():
    """Its balance shows the first print received; the second, alike in every cell, does not join it and counts alike."""
    again = _row(2, B, "-26.00", "出", "732.00")
    rows = [_row(1, B, "32.00", "进"), _row(2, B, "26.00", "出", "706.00"), again, list(again),
            _row(2, B, "46.00", "出", "686.00"), _row(2, B, "30.00", "出"), _row(4, B, "-83.00", "出"),
            _row(4, B, "-45.00", "出", "795.00"), _row(5, B, "-83.00", "出")]
    assert _ways(rows)[:6] == ["in", "out", "in", "in", "out", "out"]


def _split_columns(rows):
    from app import table_import
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "收付标志", "余额", "交易币种"]
    table = [[f"2030-06-{day:02d} 09:00:00", A, B, amount if flag == "进" else "", amount if flag == "出" else "", flag, balance, "CNY"]
             for amount, flag, balance, day in rows]
    plan = table_import.parse(_csv(headers, table), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == A else "out" for row in plan["rows"]}
    return [(flows.get(record["record_no"]), "amount_sign_question" in record["details"])
            for record in plan["records"] if record["disposition"] != "auxiliary"]


def test_a_block_of_two_amount_columns_printed_again_reads_as_its_first_print():
    rows = [*TWICE, ("-20.00", "出", "", 4), ("6.00", "进", "986.00", 5)]
    once = _split_columns(rows)
    assert once == [("out", False)] * 3 + [("in", True), ("in", False)] and _split_columns(rows * 2) == once * 2


def test_a_row_printed_twice_with_one_balance_reads_as_its_first():
    """The balance admits one of the two received: the other is the same row printed again."""
    rows = [("91.00", "进", "791.00", 1), ("29.00", "出", "762.00", 2), ("-29.00", "出", "791.00", 3),
            ("-29.00", "出", "791.00", 3), ("14.00", "出", "777.00", 4), ("7.00", "出", "770.00", 5)]
    assert _split_columns(rows)[2:4] == [("in", False)] * 2


def test_a_block_printed_again_whose_first_print_a_reversal_takes_back_is_read():
    block = [_row(4, B, "8.00", "进", number="S4"), _row(3, B, "-7.00", "出", number="S3"),
             _row(2, B, "-6.00", "出", number="S2"), _row(1, B, "5.00", "进", number="S1")]
    read = _read([_row(5, B, "-6.00", "出", number="S5", text="冲正"), *block, *block])
    assert [read[n][1] for n in (2, 3, 5, 6, 7, 9)] == ["in", "out", "in"] * 2


def test_two_payments_and_a_return_alike_in_every_cell_keep_what_their_balances_show():
    """Of three rows 出 -20 or 20 alike, the balances show the last came back: it does not follow its twin."""
    rows = [_row(1, B, "50.00", "进", "150.00"), _row(2, B, "30.00", "出", "120.00"), _row(3, B, "-20.00", "出", "100.00"),
            _row(3, B, "20.00", "出", "80.00"), _row(3, B, "-20.00", "出", "100.00"), _row(4, B, "7.00", "出", "93.00"),
            _row(5, B, "5.00", "出", "88.00")]
    assert _asked(rows, 3, 4, 5) == [("out", False), ("out", False), ("in", True)]


def test_a_part_printed_again_turns_no_row_of_the_whole():
    """Printed twice, the rows at the foot of a page would outnumber the payments without a minus and join balances
    that never followed each other."""
    rows = [_row(3, B, "13.00", "出", "312.00", "S6"), _row(3, B, "-63.00", "出", "325.00", "S5"),
            _row(2, B, "-63.00", "出", "262.00", "S3"), _row(1, B, "63.00", "出", "325.00", "S2"),
            _row(1, "", "88.00", "进", "388.00", "S1")]
    assert _ways(rows) == ["out", "in", "out", "out", "in"]
    assert _ways([*rows, *rows[1:]]) == ["out", "in", "out", "out", "in", "in", "out", "out", "in"]


@pytest.mark.parametrize("newest", [False, True])
def test_two_overlapping_exports_under_a_header_each_count_every_row(newest):
    """The rows the second export shares with the first join its first new row to a balance."""
    from app import table_import
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种"]
    first = [(1, "50.00", "1050.00", "in"), (2, "30.00", "1020.00", "out"), (3, "20.00", "1000.00", "out"),
             (4, "40.00", "1040.00", "in"), (5, "7.00", "1033.00", "out")]
    second = [*first[3:], (6, "9.00", "1024.00", "out"), (7, "60.00", "964.00", "out"), (8, "25.00", "989.00", "in")]
    days = [*second[::-1], None, *first[::-1]] if newest else [*first, None, *second]
    rows = [headers if day is None else [f"2030-06-{day[0]:02d} 09:00:00", A, B, day[1], day[2], "CNY"] for day in days]
    plan = table_import.parse(_csv(headers, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    at = {record["record_no"]: record["source_row"] - 2 for record in plan["records"]}
    ways = {(days[at[row["_source_row"]]][0], "in" if row["payee_account"] == A else "out") for row in plan["rows"]}
    assert ways == {(day, way) for day, _, _, way in {*first, *second} if day > 1}


@pytest.mark.parametrize("flip", [False, True])
def test_a_part_printed_a_third_time_parts_no_row_from_the_one_before(flip):
    """Under one header each posting stands once in the chain, or the row after the part follows the wrong balance."""
    from app import table_import
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    rows, balance = [], 1000
    for day, moved in enumerate((50, -30, -20, 40, -7, -9, 60 if flip else -60, 25, -11), 1):
        balance += moved
        rows.append([f"2030-06-{day:02d} 09:00:00", A, B, f"{abs(moved)}.00", f"{balance}.00", "CNY", "冲正" if day == 7 else "转账"])
    table = [*rows[:4], headers, *rows[2:6], *rows[2:9]]
    plan = table_import.parse(_csv(headers, table), suffix=".csv", _amount_sign=True, _structure_reading=True)
    at = {record["record_no"]: record["source_row"] - 2 for record in plan["records"]}
    ways = ["in" if row["payee_account"] == A else "out" for row in plan["rows"] if table[at[row["_source_row"]]] == rows[6]]
    assert ways == ["in" if flip else "out"]


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("before", [[], [0, 1, 2, 3, 4, None]])
def test_a_part_printed_before_the_whole_loses_no_row_after_it(before, flip):
    """Each posting once would leave the row after the part without the one before it: the table as printed tells."""
    from app import table_import
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种", "摘要"]
    rows, balance = [], 1000
    for day, moved in enumerate((50, -30, -20, 40, -7, 9 if flip else -9, -60, 25, -11), 1):
        balance += moved
        rows.append([f"2030-06-{day:02d} 09:00:00", A, B, f"{abs(moved)}.00", f"{balance}.00", "CNY", "冲正" if day == 6 else "转账"])
    table = [headers if at is None else rows[at] for at in (*before, 2, 3, 4, *range(9))]
    plan = table_import.parse(_csv(headers, table), suffix=".csv", _amount_sign=True, _structure_reading=True)
    at = {record["record_no"]: record["source_row"] - 2 for record in plan["records"]}
    ways = ["in" if row["payee_account"] == A else "out" for row in plan["rows"] if table[at[row["_source_row"]]] == rows[5]]
    assert ways == ["in" if flip else "out"]


def test_a_row_after_a_part_and_the_whole_follows_the_row_printed_before_it():
    """Leaving the copies out would join 10.00 paid to the balance before the part, 20.00 lower: as if received."""
    from app import table_import
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "余额", "交易币种"]
    rows, balance = [], 1000
    for day, moved in enumerate((30, 15, 5, -10, -7, 12), 1):
        balance += moved
        rows.append([f"2030-06-{day:02d} 09:00:00", A, B, f"{abs(moved)}.00", f"{balance}.00", "CNY"])
    plan = table_import.parse(_csv(headers, [*rows[1:3], *rows]), suffix=".csv", _amount_sign=True, _structure_reading=True)
    at = {record["record_no"]: record["source_row"] - 2 for record in plan["records"]}
    assert ["in" if row["payee_account"] == A else "out" for row in plan["rows"] if at[row["_source_row"]] == 5] == ["out"]


def _long_ledger(rows=500):
    """[(row, way)]: payments 出, receipts 进, returns 出 with a minus; every 40th posting two alike of one second."""
    import random
    from datetime import datetime, timedelta
    chance, when, balance, ledger = random.Random(7), datetime(2030, 1, 1, 9), 900000, []

    def post(amount, flag, moved, party):
        nonlocal balance
        balance += amount if moved == "in" else -amount
        ledger.append(([str(when), A, party, f"{'-' if flag == '出' and moved == 'in' else ''}{amount}.00", flag,
                        f"{balance}.00", "CNY", "", "转账"], moved))
    while len(ledger) < rows:
        when += timedelta(minutes=chance.randint(1, 300))
        party, kind = chance.choice([B, C]), chance.random()
        if len(ledger) % 40 > 37:
            amount = chance.randint(10, 99) * 5
            post(amount, "出", "in", party)
            post(amount, "出", "in", party)
        else:
            post(chance.randint(1, 900), "进" if .05 < kind < .3 else "出", "in" if kind < .3 else "out", party)
    return ledger


def _seconds(ledger, turn):
    from itertools import groupby
    return [row for _, rows in groupby(ledger, key=lambda row: row[0][0]) for row in turn(list(rows))]


@pytest.mark.parametrize("why", ["another account between", "the latest first", "each row twice", "each second twice",
                                 "a second turned", "some left out"])
def test_rows_printed_again_at_no_steady_distance_read_as_one_print(why):
    """However far a row stands from its copy, the balances join it once, and both prints move one way."""
    import random
    ledger, chance = _long_ledger(1200 if why == "another account between" else 500), random.Random(3)
    again = {"another account between": lambda: [
                 *ledger, *(each for row in ledger for each in (row, *([([row[0][0], C, B, "1.00", "出", "", "CNY", "", ""], None)]
                                                                      if chance.random() < .4 else [])))],
             "the latest first": lambda: [*ledger[::-1], *ledger],
             "each row twice": lambda: [row for row in ledger for _ in range(2)],
             "each second twice": lambda: _seconds(ledger, lambda rows: rows * 2),
             "a second turned": lambda: [*ledger, *_seconds(ledger, lambda rows: rows[::-1])],
             "some left out": lambda: [*ledger, *(row for row in ledger if chance.random() < .8)]}[why]()
    read = _read([row for row, _ in again])
    assert [n for n, (row, way) in enumerate(again, 1) if way and read[n][1] != way] == []


@pytest.mark.parametrize("newest", [False, True])
def test_two_alike_of_one_second_printed_against_their_order_both_came_in(newest):
    ledger = _seconds(_long_ledger(400), lambda rows: rows[::-1])
    ledger = ledger[::-1] if newest else ledger
    assert _ways([row for row, _ in ledger]) == [way for _, way in ledger]


@pytest.mark.parametrize("flag", ["出", None])
def test_a_payment_its_return_and_the_payment_again_are_no_copies(flag):
    """The first and the last read alike in every cell, the balance too: without one of them the next does not follow."""
    rows = [_row(1, B, "50.00", "进", "150.00"), _row(2, B, "30.00", "出", "120.00"), _row(3, B, "20.00", "出", "100.00"),
            _row(3, B, "-20.00", "出", "120.00"), _row(3, B, "20.00", "出", "100.00"), _row(4, B, "7.00", "出", "93.00")]
    paid_twice = [*rows[:3], _row(3, B, "20.00", "出", "80.00"), _row(3, B, "20.00", "出", "100.00"), rows[5]]
    if flag:
        assert _ways(rows) == ["in", "out", "out", "in", "out", "out"]
    else:
        from app import table_import
        cut = [[*row[:4], *row[5:]] for row in paid_twice]
        plan = table_import.parse(_csv([*HEADERS[:4], *HEADERS[5:]], cut), suffix=".csv", _amount_sign=True, _structure_reading=True)
        assert ["in" if row["payee_account"] == A else "out" for row in plan["rows"]] == ["out", "out", "out", "in", "out"]


@pytest.mark.parametrize("clock", [False, True])
def test_a_payment_tried_again_is_no_copy_where_the_balances_close_either_way(clock):
    """Half of it came back the next day: without the second payment the balances would close too, with that half paid."""
    rows = [_row(18, C, "5.00", "出", "99500.00"), _row(19, B, "200.00", "出", "99300.00"), _row(19, B, "-200.00", "出", "99500.00"),
            _row(19, B, "200.00", "出", "99300.00"), _row(20, B, "-100.00", "出", "99400.00"), _row(21, C, "7.00", "出", "99393.00")]
    rows = rows if clock else [[row[0][:10], *row[1:]] for row in rows]
    assert _ways(rows) == ["out", "out", "in", "out", "in", "out"]


@pytest.mark.parametrize("why", ["once", "each row twice", "twice over"])
def test_a_row_printed_again_is_no_second_proof_of_what_a_sign_means(why):
    """A bill that names itself nowhere: one repayment alone shows its minus as paid. Printed twice it still is one, and
    the table asks what its signs mean."""
    from app import table_import
    rows, balance = [], 800
    for day in range(1, 21):
        amount = 300 if day == 10 else -(23 + day * 7)
        balance -= amount
        rows.append([f"2030-01-{day:02d} 10:00:00", A, B, f"{-amount}.00", "还款" if day == 10 else "消费", f"{balance}.00"])
    table = {"once": rows, "each row twice": [row for row in rows for _ in range(2)], "twice over": rows * 2}[why]
    plan = table_import.parse(_csv(["交易时间", "卡号", "商户名称", "交易金额", "摘要", "余额"], table), suffix=".csv",
                              _amount_sign=True, _structure_reading=True)
    assert any("amount_sign_question" in record["details"] for record in plan["records"])


def _signed_ways(headers, table):
    """[(the row, the way it counts or None)]"""
    from app import table_import
    plan = table_import.parse(_csv(headers, table), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == "0000CARD1" else "out" for row in plan["rows"]}
    return [flows.get(record["record_no"]) for record in plan["records"] if record["disposition"] != "auxiliary"]


def test_a_table_with_a_row_of_no_account_reads_alike_printed_twice():
    """The latest first and each row twice: only the second print stands beside the row before it."""
    rows, balance = [], 3000
    for at in range(12):
        moved = (1 if at % 3 == 2 else -1) * (20 + 7 * at)
        balance += moved
        rows.append([f"2030-01-{at + 1:02d} 10:00:00", "" if at == 5 else "0000CARD1", B, f"{moved}.00", "转账", f"{balance}.00"])
    headers = ["交易时间", "卡号", "商户名称", "交易金额", "摘要", "余额"]
    once = _signed_ways(headers, rows[::-1])
    assert sum(map(bool, once)) == 11
    assert _signed_ways(headers, [row for row in rows[::-1] for _ in range(2)]) == [way for way in once for _ in range(2)]


def test_a_row_printed_again_under_a_header_of_its_own_moves_as_its_first():
    """No row beside the copies names what the balance is; the first print has told."""
    rows, balance = [], 3000
    for at in range(12):
        balance += 20 + 7 * at
        rows.append([f"2030-01-{at + 1:02d} 10:00:00", "0000CARD1", B, f"{20 + 7 * at}.00", "消费" if at in (4, 6, 7) else "转账",
                     f"{balance}.00"])
    headers = ["交易时间", "卡号", "商户名称", "交易金额", "交易类型", "余额"]
    ways = _signed_ways(headers, [*rows, headers, rows[2], rows[3]])
    assert ways[1:12] == ["out"] * 11 and ways[-2:] == ["out", "out"]


def test_a_row_printed_again_that_nothing_beside_it_tells_counts_as_its_first():
    """The first print has its balances about it; the three rows under the second header have none."""
    rows, balance = [], 3000
    kinds = ["转账", "冲正", "消费", "消费", "转账", "转账", "转账", "还款", "还款", "冲正", "消费", "转账"]
    for at, (kind, moved) in enumerate(zip(kinds, [98, -84, 26, 84, 43, 94, 99, -97, -68, -52, 5, 22])):
        balance += moved
        rows.append([f"2030-01-{at + 1:02d} 10:00:00", "0000CARD1", f"SYN-S{at % 3}", f"{moved}.00", kind, f"{balance}.00"])
    headers = ["交易时间", "卡号", "商户名称", "交易金额", "交易类型", "余额"]
    ways = _signed_ways(headers, [*rows, headers, rows[3], rows[8], rows[10]])
    assert [ways[3], ways[8], ways[10]] == ["out", "in", "out"] and ways[-3:] == ["out", "in", "out"]


@pytest.mark.parametrize("balance_written", [True, False])
@pytest.mark.parametrize("state", ["处理中", "已冲正", "待核"])
@pytest.mark.parametrize("kinds", [("消费", "还款"), ("转账", "转账")])
def test_a_row_that_does_not_count_does_not_count_printed_again(kinds, state, balance_written):
    rows, balance = [], 3000
    amounts = [98, -84, 26, 84, 43, 94, 99, -97, -68, -52, 5, 22, 41, -33, 17, 61, -12, 38, 5, 72, -33, 19]
    for at, moved in enumerate(amounts):
        waits = at in (18, 20)
        balance += 0 if waits else moved
        rows.append([f"2030-01-{at + 1:02d} 10:00:00", "0000CARD1", f"SYN-S{at % 3}", f"{moved}.00", kinds[moved < 0],
                     f"{balance}.00" if balance_written or not waits else "", state if waits else "成功"])
    headers = ["交易时间", "卡号", "商户名称", "交易金额", "交易类型", "余额", "交易状态"]
    once = _signed_ways(headers, rows)
    assert once[18] is None and once[20] is None
    ways = _signed_ways(headers, [*rows, headers, rows[3], rows[18], rows[19], rows[20]])
    assert ways[-4:] == [once[3], None, once[19], None]
