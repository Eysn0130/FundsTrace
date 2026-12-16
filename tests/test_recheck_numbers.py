"""Codex recheck of main 99d0198, items 1 and 2: how two issued numbers compare.

Ruling 2026-12-04: only identical run sequences are the same number. Any
leading-zero difference between digit runs is "possibly" the same, a cell of
digits alone included, and so is an Excel numeric cell (it cannot state a
leading zero). Two spellings whose adjacent runs of one kind, merged on both
sides, read alike are "possibly" the same too (SYN-1-23 beside SYN-12-3).
"Possibly" counts each row as recorded and leaves the pair to the user (a
same-side dot). Every case is synthetic: one payer, one payee, the same
second, CNY 100.
"""
import io

import openpyxl
import pytest

from test_identity_dedup_p0 import PAYMENT_HEAD, PAYMENT_ROW, _table
from test_same_side_pending import _state, _upload

HEAD = [*PAYMENT_HEAD, "支付唯一编号"]


def _csv(number):
    return _table([HEAD, [*PAYMENT_ROW, number]], "csv")


def _numeric_workbook(value):
    """A workbook whose number cell is numeric (General format): it states no leading zero."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(HEAD)
    sheet.append([*PAYMENT_ROW, value])
    for cell in sheet[2][:len(PAYMENT_ROW)]:
        cell.number_format = "@"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _pairs(pending):
    """Each pending group's pairs as sorted (file, row) pairs."""
    return [sorted(sorted(row for side in pair for row in side) for pair in group) for group in pending]


def _two(client, make_case, first, second, swap):
    case_id = make_case()
    for name, blob in (second, first) if swap else (first, second):
        _upload(client, case_id, name, blob)
    return _state(client, case_id)


@pytest.mark.parametrize("swap", [False, True], ids=["in-order", "swapped"])
@pytest.mark.parametrize("first,second", [
    # Codex's minimal input: two text cells of digits alone, leading zeros apart.
    (("a.csv", _csv("0000123")), ("b.csv", _csv("00000123"))),
    # An Excel numeric cell beside a text cell with leading zeros.
    (("a.csv", _csv("000123")), ("b.xlsx", _numeric_workbook(123))),
    # Leading zeros inside a digit run of a written number.
    (("a.csv", _csv("SYN-0001")), ("b.csv", _csv("SYN-01"))),
], ids=["digits-alone", "excel-numeric", "inside-a-number"])
def test_numbers_apart_only_by_leading_zeros_are_counted_each_and_left_to_the_user(client, make_case, first, second, swap):
    """On 99d0198 the first two read as one number: 100, no dot. Now 200, one pending pair."""
    count, total, rows, pending = _two(client, make_case, first, second, swap)
    assert (count, total) == (2, "200.00")
    assert _pairs(pending) == [[sorted([(first[0], 2), (second[0], 2)])]]


@pytest.mark.parametrize("swap", [False, True], ids=["in-order", "swapped"])
def test_an_excel_number_and_the_same_digits_as_text_are_one_number(client, make_case, swap):
    """Identical runs stay the same number: CSV 123 and the Excel numeric cell 123, one payment."""
    count, total, _, pending = _two(client, make_case, ("a.csv", _csv("123")), ("b.xlsx", _numeric_workbook(123)), swap)
    assert (count, total, pending) == (1, "100.00", [])


@pytest.mark.parametrize("swap", [False, True], ids=["in-order", "swapped"])
def test_two_spellings_cut_at_different_places_may_be_one_number(client, make_case, swap):
    """SYN-1-23 and SYN-12-3: merged runs read SYN123 on both sides. On 99d0198, 200 with no dot."""
    count, total, _, pending = _two(client, make_case, ("a.csv", _csv("SYN-1-23")), ("b.csv", _csv("SYN-12-3")), swap)
    assert (count, total) == (2, "200.00")
    assert _pairs(pending) == [[[("a.csv", 2), ("b.csv", 2)]]]


@pytest.mark.parametrize("left,right,relation", [
    ("0000123", "00000123", "possible"), ("000123", "123", "possible"), ("123", "123", "same"),
    ("SYN-1-23", "SYN-12-3", "possible"), ("SYN-1-23", "SYN_1_23", "same"), ("NOVA1", "VA1", "distinct"),
    ("SYN-1-23", "SYN-1-24", "distinct"), ("SYN-01-23", "SYN-12-3", "possible"),
])
def test_the_relation_of_two_numbers(left, right, relation):
    from app.services.import_posting_overlap import number_relation
    assert number_relation(left, right) == number_relation(right, left) == relation
