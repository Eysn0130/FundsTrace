"""A row that a mark column calls 已冲正 was taken back (2026-12-24): it counts for nothing where the balances show that
it moved none or its reversal is found, and otherwise counts with the yellow dot. 正常, 否, 0 and a blank say nothing."""

import pytest

from app import source_ledger
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]


def _row(day, party, amount, flag, balance="", mark="", number="", text="转账"):
    return [f"2030-06-{day:02d} 09:00:00", A, party, amount, flag, balance, "CNY", number, text, mark]


def _read(rows, heading="冲正标志"):
    """[(reason, "in" or "out" or None, whether it bears the dot)] of every row."""
    from app import table_import
    plan = table_import.parse(_csv([*HEADERS, heading], rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "in" if row["payee_account"] == A else "out" for row in plan["rows"]}
    read = {record["source_row"] - 1: (record["reason_code"], flows.get(record["record_no"]),
                                       "possible_reversal_reason" in record["details"]) for record in plan["records"]}
    return [read[n] for n in range(1, len(rows) + 1)]


def _table(mark, balance, *more):
    """10.00 paid from 100.00, then 30.00 that bears the mark."""
    return [_row(1, C, "10.00", "出", "90.00"), _row(2, B, "30.00", "出", balance, mark), *more]


@pytest.mark.parametrize("heading,mark", [("冲正标志", "已冲正"), ("冲正状态", "已被冲正"), ("撤销标志", "已撤销"), ("是否已冲正", "是")])
def test_a_row_marked_as_taken_back_whose_balance_stands_is_not_counted(heading, mark):
    read = _read(_table(mark, "90.00", _row(3, C, "5.00", "出", "85.00")), heading)
    assert [way for _, way, _ in read] == ["out", None, "out"] and read[1] == ("failed_transaction", None, False)


@pytest.mark.parametrize("mark", ["正常", "否", "0", "", "未冲正", "N"])
@pytest.mark.parametrize("balance", ["90.00", "60.00", ""])
def test_a_mark_that_says_no_leaves_the_row_as_it_is(mark, balance):
    rows = _table(mark, balance)
    assert _read(rows) == _read(_table("", balance)) and _read(rows)[1][1] == "out"


@pytest.mark.parametrize("balance", ["60.00", ""])
def test_a_marked_row_that_moved_counts_with_a_dot_until_its_reversal_is_found(balance):
    after = "55.00" if balance else ""
    assert _read(_table("已冲正", balance, _row(3, C, "5.00", "出", after)))[1][1:] == ("out", True)
    back = _row(3, B, "30.00", "进", "90.00" if balance else "", text="冲正")
    assert _read(_table("已冲正", balance, back))[1:] == [("reversal_pair", None, False)] * 2


@pytest.mark.parametrize("balance", ["60.00", ""])
def test_two_rows_marked_alike_without_a_word_are_one_pair(balance):
    back = _row(3, B, "30.00", "进", "90.00" if balance else "", "已冲正")
    assert _read(_table("已冲正", balance, back))[1:] == [("reversal_pair", None, False)] * 2
    # The way of one alone marked is no reversal of a payment that is not.
    assert [way for _, way, _ in _read(_table("正常", balance, back))] == ["out", "out", "in"]


def test_two_payments_marked_alike_are_two():
    assert [read[1:] for read in _read(_table("已冲正", "", _row(3, B, "30.00", "出", "", "已冲正")))[1:]] == [("out", True)] * 2


def test_a_reversal_takes_back_the_marked_payment_and_not_a_later_like_one():
    rows = _table("已冲正", "", _row(2, B, "30.00", "出", "", "正常"), _row(3, B, "30.00", "进", "", text="冲正"))
    assert [way for _, way, _ in _read(rows)] == ["out", None, "out", None]
    # Unless it bears the number of the other.
    rows = _table("已冲正", "", _row(2, B, "30.00", "出", "", "正常", "SYN0000300"), _row(3, B, "30.00", "进", "", "", "SYN0000300", "冲正"))
    assert [read[1:] for read in _read(rows)] == [("out", False), ("out", True), (None, False), (None, False)]


def test_a_balance_that_never_moves_shows_nothing():
    rows = [[*row[:5], "0.00", *row[6:]] for row in _table("已冲正", "", _row(3, C, "5.00", "出"))]
    assert _read(rows)[1][1:] == ("out", True)


@pytest.mark.parametrize("back", [("", "冲正"), ("已冲正", "转账")])
def test_its_reversal_may_stand_in_another_file(client, make_case, back):
    paid, taken = _csv([*HEADERS, "冲正标志"], _table("已冲正", "")), _csv([*HEADERS, "冲正标志"], [
        _row(2, B, "30.00", "进", "", *back[:1], text=back[1]), _row(4, C, "7.00", "出")])
    cid = make_case("已冲正跨文件")
    _import(client, cid, "a.csv", paid)
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == 1
    _import(client, cid, "b.csv", taken)
    assert sorted(flow[2] for flow in _money_flows(client, cid)) == ["10.00", "7.00"]
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == 0


@pytest.mark.parametrize("heading,mark", [("是否撤销", "是"), ("撤销标志", "是"), ("冲正状态", "是"), ("冲销标志", "Y"), ("撤销状态", "撤销"),
                                          ("冲正状态", "冲正"), ("是否已冲正", "是"), ("冲正标志", "已冲正")])
def test_a_payment_marked_as_taken_back_takes_back_no_money_received(heading, mark):
    rows = [_row(1, B, "30.00", "进", "", "否"), _row(2, B, "30.00", "出", "", mark)]
    assert [read[1:] for read in _read(rows, heading)] == [("in", False), ("out", True)]


def test_a_reversal_takes_back_the_marked_row_that_did_not_move(client, make_case):
    rows = [_row(1, C, "7.00", "出", "93.00"), _row(2, B, "30.00", "出", "63.00"), _row(3, B, "30.00", "出", "63.00", "已冲正"),
            _row(4, B, "30.00", "进", "", text="冲正")]
    assert [read[1:] for read in _read(rows)] == [("out", False), ("out", False), (None, False), (None, False)]
    cid, head = make_case("未动账的已冲正"), [*HEADERS, "冲正标志"]
    _import(client, cid, "a.csv", _csv(head, rows[:3]))
    _import(client, cid, "b.csv", _csv(head, rows[3:] + [_row(9, C, "8.00", "出")]))
    assert sorted(flow[2] for flow in _money_flows(client, cid)) == ["30.00", "7.00", "8.00"]
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == 0


@pytest.mark.parametrize("day", [2, 20])
def test_of_two_like_payments_the_marked_one_came_back_though_the_balance_returns_past_the_later(day):
    """99.00, 69.00 marked, 39.00 unmarked, 69.00 again: the same balance whichever came back, and the column says which."""
    rows = [_row(1, C, "1.00", "出", "99.00"), _row(2, B, "30.00", "出", "69.00", "已冲正"), _row(day, B, "30.00", "出", "39.00"),
            _row(day, B, "30.00", "进", "69.00", text="冲正")]
    assert [read[1:] for read in _read(rows)] == [("out", False), (None, False), ("out", False), (None, False)]


@pytest.mark.parametrize("told,dots", [(False, 1), (True, 0)])
def test_a_file_without_the_column_says_nothing_of_its_payments(client, make_case, told, dots):
    """Its later payment is unmarked for want of a column: there the balance the reversal returns to tells."""
    cid, width = make_case(f"标志列 {told}"), len(HEADERS) + told
    head, marked = [*HEADERS, "冲正标志"], _row(3, C, "4.00", "出", "65.00", "已冲正")
    _import(client, cid, "a.csv", _csv(head, [_row(1, C, "1.00", "出", "99.00"), _row(2, B, "30.00", "出", "69.00", "已冲正")]))
    more = [_row(3, C, "0.00", "出", "69.00"), _row(4, B, "30.00", "出", "39.00")]
    if told:  # The column marks another row of the file, and leaves the payment blank.
        more = [marked, _row(4, B, "30.00", "出", "35.00"), _row(5, C, "4.00", "进", "39.00", text="冲正")]
    _import(client, cid, "b.csv", _csv(head[:width], [row[:width] for row in more]))
    _import(client, cid, "c.csv", _csv(HEADERS, [_row(6, B, "30.00", "进", "69.00", text="冲正")[:-1], _row(7, C, "2.00", "出", "67.00")[:-1]]))
    assert sorted(flow[2] for flow in _money_flows(client, cid)) == ["1.00", "2.00", "30.00"]
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == dots


def test_the_balance_of_the_day_on_every_row_does_not_say_that_a_row_did_not_move():
    rows = [_row(1, C, "7.00", "出", "93.00"), _row(2, C, "3.00", "出", "60.00"), _row(2, B, "30.00", "出", "60.00", "已冲正"),
            _row(3, B, "30.00", "进", "90.00")]
    assert _read(rows)[2][1:] == ("out", True) and _read(rows)[3][1] == "in"


def test_a_marked_zero_asks_nothing():
    assert _read(_table("", "", _row(3, B, "0.00", "出", "", "已冲正")))[2] == ("zero_amount", None, False)


def test_two_marked_rows_far_apart_are_no_pair():
    rows = [_row(1, B, "30.00", "进", "", "已冲正"), _row(20, B, "30.00", "出", "", "已冲正")]
    assert [read[1:] for read in _read(rows)] == [("in", True), ("out", True)]


@pytest.mark.parametrize("why,rows,ways", [
    ("another marked row moved, and the money came back", [
        _row(1, C, "7.00", "出", "93.00"), _row(2, B, "30.00", "出", "93.00", "已冲正"), _row(3, B, "30.00", "出", "63.00", "已冲正"),
        _row(4, B, "30.00", "进", "", text="冲正"), _row(5, C, "5.00", "出", "88.00")], ["out", None, None, None, "out"]),
    ("the same, with no balance after it", [
        _row(1, C, "7.00", "出", "93.00"), _row(2, B, "30.00", "出", "93.00", "已冲正"), _row(3, B, "30.00", "出", "63.00", "已冲正"),
        _row(4, B, "30.00", "进", "", text="冲正")], ["out", None, None, None]),
    ("the money came back: of the payment that moved", [
        _row(1, C, "7.00", "出", "93.00"), _row(2, B, "30.00", "出", "63.00"), _row(3, B, "30.00", "出", "63.00", "已冲正"),
        _row(4, B, "30.00", "进", "", text="冲正"), _row(5, C, "5.00", "出", "88.00")], ["out", None, None, None, "out"]),
    ("no money came back: of the row that did not", [
        _row(1, C, "7.00", "出", "93.00"), _row(2, B, "30.00", "出", "63.00"), _row(3, B, "30.00", "出", "63.00", "已冲正"),
        _row(4, B, "30.00", "进", "", text="冲正"), _row(5, C, "5.00", "出", "58.00")], ["out", "out", None, None, "out"]),
])
def test_the_balances_around_a_reversal_tell_which_row_it_takes_back(client, make_case, why, rows, ways):
    read = _read(rows)
    assert [way for _, way, _ in read] == ways and not any(dot for *_, dot in read), why
    head, cid = [*HEADERS, "冲正标志"], make_case(f"未动账 {why}")
    _import(client, cid, "a.csv", _csv(head, rows[:3]))
    _import(client, cid, "b.csv", _csv(head, rows[3:] + [_row(9, C, "8.00", "出")]))
    assert sorted(flow[2] for flow in _money_flows(client, cid)) == sorted(["8.00", *(row[3] for row, way in zip(rows, ways) if way)]), why
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == 0, why


def test_two_marked_rows_that_did_not_move_one_after_the_other():
    rows = [_row(1, C, "3.00", "出", "97.00"), _row(1, C, "2.00", "出", "95.00"), _row(2, C, "1.00", "出", "94.00"),
            _row(2, B, "30.00", "出", "94.00", "已冲正"), _row(2, B, "20.00", "出", "94.00", "已冲正"), _row(3, C, "5.00", "出", "89.00")]
    assert [read[1:] for read in _read(rows)][3:] == [(None, False), (None, False), ("out", False)]


W, P0 = _row(1, C, "7.00", "出", "93.00"), _row(2, B, "30.00", "出", "63.00")


def _back(day, balance=""):
    return _row(day, B, "30.00", "进", balance, text="冲正")


@pytest.mark.parametrize("heading,why,rows,ways,dots", [
    ("冲正标志", "the marked payment that moved has its own reversal", [
        W, _row(2, B, "30.00", "出", "63.00", "已冲正"), _back(3, "93.00"), _row(4, B, "30.00", "出", "63.00"),
        _row(5, B, "30.00", "出", "63.00", "已冲正"), _back(6)], ["out", None, None, "out", None, None], 0),
    ("冲正标志", "two that did not move and two reversals", [
        W, P0, _row(3, B, "30.00", "出", "63.00", "已冲正"), _row(4, B, "30.00", "出", "63.00", "已冲正"), _back(5), _back(6),
        _row(7, C, "5.00", "出", "58.00")], ["out", "out", None, None, None, None, "out"], 0),
    ("是否成功", "a row that did not succeed after it moved nothing", [
        W, P0, _row(3, B, "30.00", "出", "63.00", "2"), _back(4), _row(5, B, "30.00", "出", "63.00", "2")], ["out", "out", None, None, None], 0),
    ("是否成功", "two reversals and the money of one: which is asked", [
        W, P0, _row(3, B, "30.00", "出", "63.00", "2"), _row(4, B, "30.00", "出", "63.00", "2"), _back(5), _back(6),
        _row(7, C, "5.00", "出", "88.00")], ["out", "out", None, None, "in", "in", "out"], 2),
    ("是否成功", "it came back, and a receipt after it did not succeed", [
        W, P0, _row(3, B, "30.00", "出", "63.00", "2"), _back(4), _row(5, B, "30.00", "进", "", "2"), _row(6, C, "5.00", "出", "88.00")],
     ["out", None, None, None, None, "out"], 0),
    ("是否成功", "the money came in though its only original moved nothing", [
        W, _row(2, B, "30.00", "出", "93.00", "2"), _back(3), _row(4, C, "5.00", "出", "118.00")], ["out", None, "in", "out"], 1),
])
def test_what_did_not_move_is_no_part_of_the_balance_around_a_reversal(client, make_case, heading, why, rows, ways, dots):
    if heading == "是否成功":
        rows = [[*row[:-1], row[-1] or "1"] for row in rows]
    read = _read(rows, heading)
    assert [way for _, way, _ in read] == ways and sum(dot for *_, dot in read) == dots, why
    first = next(n for n, row in enumerate(rows) if row[8] == "冲正" and not row[5])
    head, cid = [*HEADERS, heading], make_case(f"{heading} {why}")
    _import(client, cid, "a.csv", _csv(head, rows[:first]))
    _import(client, cid, "b.csv", _csv(head, rows[first:] + [_row(9, C, "8.00", "出", "", "1" if heading == "是否成功" else "")]))
    assert sorted(flow[2] for flow in _money_flows(client, cid)) == sorted(["8.00", *(row[3] for row, way in zip(rows, ways) if way)]), why
    assert source_ledger.question_counts(int(cid))["possible_reversal"] == dots, why
