"""The searches over a whole table answer as if every cell were read by itself."""
import datetime as dt
import random
import unicodedata
from decimal import Decimal

import pytest

from app import table_import, table_structure_reading, unit_captions


class Written(str):
    """A cell that only looks like a plain text."""


CELLS = ["", "  ", "2030-01-02", "2030-01-02 10:11:12", "20300102", "2030年1月2日10:00", "100.00", "1,000.00", "0", "5", "-3.00", "000", "1000000",
         "6222000000000001", "6222****0001", "合成甲", "合成分公司", "2万元", "单位：万元", "金额单位:千元", "单位", "万元", "收款500元", "伍佰元整",
         "USD 1000", "10K", "合计：1.20万元", "１００．００", "本页小计", None, 5, 1, 1.0, True, Decimal("100.00"), dt.datetime(2030, 1, 2, 3),
         Written("2万元"), Written("100.00")]
HEADINGS = ["交易时间", "交易金额", "余额", "本方账号", "对方户名", "交易时间2", "交易金额2", "甲", "", "流水号", "发生额(乙)", "发生日(乙)", "备注"]


def unread_cell_by_cell(rows):
    source = unit_captions.source
    for number, row in enumerate(rows, 1):
        if not any(isinstance(source._raw(cell), str) and unit_captions._MAY.search(unicodedata.normalize("NFKC", source._raw(cell))) for cell in row):
            continue
        if any(source._time(cell) is not None for cell in row) and any(source._money_cell(cell) for cell in row if source._time(cell) is None):
            continue
        below = next((rows[at] for at in range(number, min(number + 3, len(rows))) if any(source._text(cell) for cell in rows[at])), ())
        if found := unit_captions.unread_beside(row, below):
            return number, *found
    return None


@pytest.mark.parametrize("seed", range(6))
def test_an_unread_unit_is_found_as_cell_by_cell(seed):
    dice, found = random.Random(seed), 0
    with table_structure_reading.reading(True):
        for _ in range(60):
            few = dice.sample(CELLS, dice.randint(3, 20))
            rows = [[dice.choice(few) for _ in range(dice.randint(1, 8))] for _ in range(dice.choice((1, 5, 80, 300)))]
            expected = unread_cell_by_cell(rows)
            assert unit_captions.unread_lines(rows) == expected
            found += expected is not None
    assert 0 < found < 60


def beside_cell_by_cell(lines, headers, block):
    """The lines on which this block, behind an empty column, writes a time and a sum of its own."""
    t, found = table_import, {}
    for index, row in lines:
        cells = [(place, cell) for place in block if (cell := t._text(row[place]) if place < len(row) else "")]
        times = {place for place, cell in cells if sum(map(str.isdigit, cell)) >= 6 and t._time(cell) is not None}
        if times and any(place not in times and t._SUM_CELL.fullmatch(cell) and (
                not t._SAYS_SOMETHING.search(headers[place]) or t._SAYS_MONEY.search(headers[place]) or cell[-3:-2] == ".") for place, cell in cells):
            found[index] = block[0], block[-1]
    return found


@pytest.mark.parametrize("seed", range(6))
def test_a_payment_beside_is_found_as_cell_by_cell(seed):
    dice, found = random.Random(seed), 0
    cells = [cell for cell in CELLS if not (isinstance(cell, str) and any(word in cell for word in ("元", "USD", "K")))]  # Sums in words are another question.
    with table_structure_reading.reading(True):
        for _ in range(60):
            few = dice.sample(cells, dice.randint(4, 20))
            headers = ["交易时间", "交易金额", "", *(dice.choice(HEADINGS[:7] + HEADINGS[9:]) or "备注" for _ in range(dice.randint(2, 5)))]
            # Every column of the block writes something, and the one between writes nothing.
            lines = [(2, ["2030-01-02", "1.00", "", *["合成"] * (len(headers) - 3)])] + [
                (index, ["2030-01-02", "1.00", "", *(dice.choice(few) for _ in headers[3:])][:dice.randint(4, 9)]) for index in range(3, dice.choice((5, 60)))]
            expected = beside_cell_by_cell(lines, headers, range(3, len(headers)))
            assert table_import._beside(lines, headers, {0, 1}, {0, 1}, {0, 1}) == expected
            found += bool(expected)
    assert 0 < found < 60


def test_a_block_without_a_sum_is_not_read_for_its_time(monkeypatch):
    lines = [(index, ["2030-01-02", "1.00", "", f"SYN{index:09d}", "合成银行"]) for index in range(2, 50)]
    monkeypatch.setattr(table_import, "_time", lambda *_: pytest.fail("no sum stands there"))
    assert table_import._beside(lines, ["交易时间", "交易金额", "", "流水号", "备注"], {0, 1}, {0, 1}, {0, 1}) == {}
