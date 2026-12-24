"""The own account written once in a cell merged down its rows (user ruling of 2026-12-24). All values are synthetic."""
import io

import pytest
from openpyxl import Workbook

from app import table_import

FIRST, SECOND, PEER = "6200990000000001", "6200990000000002", "6200990000000009"
HEAD = ["本方账号", "本方户名", "交易时间", "收付标志", "交易金额", "余额", "对方账号"]


def flow(own, name, day, flag, amount, balance=None):
    return [own, name, f"2026-07-0{day} 10:00:00", flag, amount, balance, PEER]


def read(rows, merges, number_format=None):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    if number_format:
        for cell in book.active["A"][1:]:
            cell.number_format = number_format
    for area in merges:
        book.active.merge_cells(area)
    raw = io.BytesIO()
    book.save(raw)
    plan = table_import.parse(raw.getvalue(), suffix=".xlsx", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)
    counted = {row["_source_row"]: (row["self_account"], row["self_name"]) for row in plan["rows"]}
    return [counted.get(record["record_no"], record["reason_code"]) for record in plan["records"]]


BLOCKS = [HEAD, flow(FIRST, "甲", 1, "进", "100.00", "100.00"), flow(None, None, 2, "出", "20.00", "80.00"),
          flow(None, None, 3, "出", "10.00", "70.00"), flow(SECOND, "乙", 1, "进", "50.00", "50.00"),
          flow(None, None, 2, "出", "5.00", "45.00")]


@pytest.mark.parametrize("balances", [True, False])
def test_every_row_of_the_merge_is_that_accounts(balances):
    rows = BLOCKS if balances else [BLOCKS[0], *([*row[:5], None, row[6]] for row in BLOCKS[1:])]
    assert read([*rows, ["合计", None, None, None, "185.00"]], ["A2:A4", "B2:B4", "A5:A6", "B5:B6"]) == [
        *[(FIRST, "甲")] * 3, *[(SECOND, "乙")] * 2, "total_line"]


def test_a_blank_cell_outside_the_merge_is_no_part_of_it():
    rows = [HEAD, flow(FIRST, "甲", 1, "进", "100.00"), flow(None, None, 2, "出", "20.00"), flow(None, None, 3, "出", "10.00")]
    assert read(rows, ["A2:A3"]) == [(FIRST, "甲"), (FIRST, ""), "missing_identity"]
    assert read(rows, []) == [(FIRST, "甲"), "missing_identity", "missing_identity"]


def test_a_merge_that_covers_the_heading_or_another_column_gives_no_account():
    rows = [HEAD, flow(None, None, 1, "进", "100.00"), flow(None, None, 2, "出", "20.00")]
    assert read(rows, ["A1:A3"]) == ["missing_identity"] * 2
    rows = [HEAD, flow(None, None, 1, "进", "100.00"), flow(None, None, 2, "出", "20.00")]
    assert read(rows, ["G2:G3"]) == ["missing_identity"] * 2


@pytest.mark.parametrize("own,number_format", [
    (6217000000000001234, None), (1234567890, "000000000000"), (621700000000, "0"), ('="62009900"&"00000001"', None)])
def test_a_number_or_a_formula_is_read_as_if_every_row_wrote_it(own, number_format):
    def rows(others):
        return [HEAD, flow(own, "甲", 1, "进", "100.00"), flow(others, "甲", 2, "出", "20.00"), flow(others, "甲", 3, "出", "10.00")]
    assert read(rows(None), ["A2:A4"], number_format) == read(rows(own), [], number_format)


def test_a_heading_printed_again_is_no_account():
    rows = [HEAD, flow(FIRST, "甲", 1, "进", "100.00"), HEAD, flow(None, None, 2, "出", "20.00")]
    assert (FIRST, "甲") in (got := read(rows, ["A3:A4"])) and ("本方账号", "") not in got
