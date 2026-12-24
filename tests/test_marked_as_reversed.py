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
