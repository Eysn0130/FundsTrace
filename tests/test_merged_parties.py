"""An account written once in a merged cell stands for every payment the cell covers (F91). All data is synthetic."""
import io

import pytest
from openpyxl import Workbook

from app import table_import

FIRST, SECOND, OTHER = "10010000000000000018", "10010000000000000026", "20010000000000000034"
HEAD = ["本方账号", "交易时间", "收付标志", "交易金额", "对方账号", "摘要"]


def _paid(own, day, other=OTHER):
    return [own, f"2024-01-{day:02d} 10:00:00", "出", f"{day}.00", other, ""]


def _read(*rows, merges=(), head=HEAD, version=True):
    book, out = Workbook(), io.BytesIO()
    for row in (head, *rows):
        book.active.append(row)
    for cells in merges:
        book.active.merge_cells(cells)
    book.save(out)
    return table_import.parse(out.getvalue(), suffix=".xlsx", _auto_event_profile=True, _retain_physical_csv=True,
                              _ordinary_source_posting=True, _structure_reading=version, _amount_sign=True)


def _ends(plan):
    return [(str(row["amount"]), row["payer_account"], row["payee_account"]) for row in plan["rows"]]


def _held(plan):
    return [record["source_row"] for record in plan["records"] if record["reason_code"] == "missing_identity"]


def test_each_group_takes_its_own_account():
    rows = [_paid(FIRST, 3), _paid(None, 4), _paid(None, 5), _paid(SECOND, 6), _paid(None, 7)]
    plan = _read(*rows, merges=["A2:A4", "A5:A6"])
    assert _ends(plan) == [("3.00", FIRST, OTHER), ("4.00", FIRST, OTHER), ("5.00", FIRST, OTHER), ("6.00", SECOND, OTHER), ("7.00", SECOND, OTHER)]
    assert ["merged_party_basis" in record["details"] for record in plan["records"]] == [False, True, True, False, True]
    assert _held(_read(*rows, merges=["A2:A4"])) == [6]


def test_a_blank_below_without_a_merge_is_carried_nowhere():
    assert _held(_read(_paid(FIRST, 3), _paid(None, 4), _paid(SECOND, 5), _paid(None, 6))) == [3, 5]


def test_an_earlier_reading_leaves_the_covered_rows_open():
    assert _held(_read(_paid(FIRST, 3), _paid(None, 4), merges=["A2:A3"], version=12)) == [3]


def test_a_total_under_the_merge_is_no_payment():
    plan = _read(_paid(FIRST, 3), _paid(None, 4), [None, "合计", "", "7.00", "", ""], merges=["A2:A4"])
    assert _ends(plan) == [("3.00", FIRST, OTHER), ("4.00", FIRST, OTHER)]


@pytest.mark.parametrize("column, head", [(4, HEAD), (0, ["付款账号", "交易时间", "标记", "交易金额", "收款账号", "摘要"])])
def test_either_end_may_be_merged(column, head):
    rows = [_paid(FIRST, 3), _paid(FIRST, 4)]
    rows[1][column] = None
    letter = "AE"[column // 4]
    assert _ends(_read(*rows, merges=[f"{letter}2:{letter}3"], head=head)) == [("3.00", FIRST, OTHER), ("4.00", FIRST, OTHER)]
