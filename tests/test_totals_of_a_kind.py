"""Totals that name what they sum (转账合计, 7月份货款合计) (F90, ruling of 2026-12-24). All values are synthetic."""
import csv
import io

import pytest

from app import table_import

OWN, PEER = "6200990000000001", "6200990000000009"
HEAD = ["交易时间", "收付标志", "交易金额", "余额", "对方账号", "摘要"]
ROWS = [["2026-07-01 10:00:00", "出", "100.00", "900.00", PEER, ""], ["2026-07-02 10:00:00", "出", "20.00", "880.00", PEER, ""],
        ["2026-07-02 11:00:00", "进", "5.00", "885.00", PEER, ""]]
NEXT = ["2026-07-04 10:00:00", "出", "1.00", "884.00", PEER, ""]


def total(text, amount, balance="", peer="", time="2026-07-03 00:00:00"):
    return [time, "出", amount, balance, peer, text]


def outcome(rows, balances=True):
    """What becomes of the row whose summary holds a total word: "total", "asked", "counted" or its reason."""
    text = io.StringIO()
    place = next(index for index, row in enumerate(rows) if row[-1])
    table = [["账号：" + OWN, *[""] * 5], HEAD, *rows]
    csv.writer(text).writerows(row if balances else [*row[:3], *row[4:]] for row in table)
    plan = table_import.parse(text.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)
    others = [record["disposition"] for index, record in enumerate(plan["records"][1:]) if index != place]
    assert set(others) == {"accepted"}
    record = plan["records"][place + 1]
    if record["disposition"] != "accepted":
        return {"total_line": "total"}.get(record["reason_code"], record["reason_code"])
    return "asked" if "total_line_question" in record["details"] else "counted"


@pytest.mark.parametrize("text", ["转账合计", "7月份货款合计", "货款小计：", "轉賬合計", "网银转账合计2笔"])
def test_an_unmoved_balance_and_the_sum_of_its_rows_make_a_total(text):
    assert outcome([*ROWS, total(text, "120.00", "885.00"), NEXT]) == "total"
    assert outcome([*ROWS, total(text, "120.00", "885.00", PEER), NEXT]) == "total"
    # The balance moves by it: a payment, whatever the payer wrote.
    assert outcome([*ROWS, total(text, "120.00", "765.00")]) == "counted"


def test_without_a_balance_the_row_must_name_nobody():
    for balances in (True, False):
        assert outcome([*ROWS, total("转账合计", "120.00")], balances) == "total"
        assert outcome([*ROWS, total("转账合计", "120.00", "", PEER)], balances) == "asked"
        assert outcome([*ROWS, total("转账合计", "110.00", "", PEER)], balances) == "counted"
        assert outcome([*ROWS, total("转账合计", "110.00")], balances) == "asked"
        # One row of the same amount is no sum.
        assert outcome([ROWS[0], total("货款合计", "100.00")], balances) == "asked"


def test_a_sum_that_differs_is_counted_and_asked():
    assert outcome([*ROWS, total("转账合计", "100.00", "885.00"), NEXT]) == "asked"


def test_a_total_may_be_its_months():
    june = ["2026-06-05 10:00:00", "出", "7.00", "1000.00", PEER, ""]
    assert outcome([june, *ROWS, total("7月份货款合计", "120.00", "885.00"), NEXT]) == "total"
    assert outcome([june, *ROWS, total("7月份货款合计", "120.00", time="2026-08-01 00:00:00")], False) == "total"
    assert outcome([june, *ROWS, total("6月份货款合计", "120.00", time="2026-08-01 00:00:00")], False) == "asked"


def test_a_balance_that_never_moves_proves_nothing():
    rows = [["2026-07-01 10:00:00", "出", "50.00", "0.00", PEER, ""], ["2026-07-04 10:00:00", "出", "3.00", "0.00", PEER, ""]]
    for peer in (PEER, ""):
        assert outcome([rows[0], total("货款合计", "50.00", "0.00", peer), rows[1]]) == "asked"
        assert outcome([rows[0], rows[0], total("货款合计", "100.00", "0.00", peer), rows[1]]) == "asked"


def test_words_that_do_not_end_in_a_total_are_a_payers():
    assert outcome([*ROWS, total("合计转入说明", "120.00", "885.00"), NEXT]) == "counted"


def test_an_earlier_reading_keeps_what_it_read():
    text = "\n".join(",".join(row) for row in (["账号：" + OWN, *[""] * 5], HEAD, *ROWS, total("转账合计", "120.00", "885.00")))
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=12)
    assert len(plan["rows"]) == 4
