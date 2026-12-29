"""A table read by its cells alone: the headings here are words no rule knows."""
from decimal import Decimal

import pytest

from app.services.decisions import table_shape

SUMS = (("12.30", 1), ("450.00", -1), ("88.05", 1), ("1200.00", -1), ("67.41", -1), ("3500.00", 1), ("9.90", -1), ("730.25", 1))


def rows(columns, sums=SUMS, *, start="10000.00", head=1, day="2025-03-{:02d}"):
    """A sheet of the given columns, each {heading: value of (sum, way, balance before, balance after, place)}."""
    balance, sheet = Decimal(start), {head: {at: name for at, name in enumerate(["甲日", *columns], 1)}}
    for place, (text, way) in enumerate(sums):
        before, balance = balance, balance + way * Decimal(text)
        cells = [day.format(place + 1), *(make(text, way, before, balance, place) for make in columns.values())]
        sheet[head + 1 + place] = {at: value for at, value in enumerate(cells, 1) if value is not None}
    return sheet


def told(shape, sums=SUMS, skip=()):
    return [moved for row, moved in sorted(shape.moved.items())] == [
        None if place in skip else way * Decimal(text) for place, (text, way) in enumerate(sums)]


IN = lambda text, way, *_: text if way > 0 else None
OUT = lambda text, way, *_: text if way < 0 else None
SUM = lambda text, *_: text
SIGNED = lambda text, way, *_: text if way > 0 else f"-{text}"
AFTER = lambda text, way, before, after, place: str(after)
BEFORE = lambda text, way, before, after, place: str(before)


@pytest.mark.parametrize("columns,skip", [
    ({"乙": OUT, "丙": IN, "丁": AFTER}, ()),
    ({"乙": SIGNED, "丁": AFTER}, ()),
    ({"乙": SUM, "丁": AFTER}, (0,)),
    ({"乙": SUM, "丙": BEFORE, "丁": AFTER}, ()),
    ({"乙": AFTER, "丁": SUM}, (0,)),
])
def test_the_balance_tells_the_columns_and_the_ways(columns, skip):
    shape = table_shape.read(rows(columns))
    assert shape.header == 1 and shape.reading and not shape.one_way and told(shape, skip=skip)


def test_the_first_row_of_unsigned_sums_is_never_guessed():
    """All received, no sign printed: the first row's way is told by nothing."""
    shape = table_shape.read(rows({"乙": SUM, "丁": AFTER}, [(text, 1) for text, _ in SUMS]))
    assert shape.moved[2] is None and shape.one_way


def test_a_running_total_is_flagged_as_going_one_way():
    totals = [str(sum(Decimal(text) for text, _ in SUMS[:place + 1])) for place in range(len(SUMS))]
    shape = table_shape.read(rows({"乙": SUM, "丁": lambda *row: totals[row[4]]}))
    assert shape.one_way


def test_a_printed_sign_is_never_passed_over():
    totals = [str(sum(Decimal(text) for text, _ in SUMS[:place + 1])) for place in range(len(SUMS))]
    assert table_shape.read(rows({"乙": SIGNED, "丁": lambda *row: totals[row[4]]})).reading is None


def test_a_rival_with_few_different_sums_still_objects():
    """The balance beside a running total closes with four different sums: too few to be read, enough to object."""
    sums = [("700.00", 1), ("2600.00", 1), ("2700.00", -1), ("5200.00", -1), ("2700.00", 1), ("1400.00", -1), ("2600.00", 1)]
    totals = [str(sum(Decimal(text) for text, _ in sums[:place + 1])) for place in range(len(sums))]
    assert table_shape.read(rows({"乙": SUM, "丙": lambda *row: totals[row[4]], "丁": AFTER}, sums)).reading is None


@pytest.mark.parametrize("columns", [
    {"乙": OUT, "丙": IN},
    {"乙": OUT, "丙": IN, "丁": lambda text, way, before, after, place: str(after + (5 if place == 4 else 0))},
])
def test_no_balance_or_one_broken_step_leaves_no_reading(columns):
    assert table_shape.read(rows(columns)).reading is None


def test_few_rows_or_few_different_sums_leave_no_reading():
    columns = {"乙": OUT, "丙": IN, "丁": AFTER}
    assert table_shape.read(rows(columns, SUMS[:6])).reading is None
    assert table_shape.read(rows(columns, [(("5.00", "7.00")[place % 2], way) for place, (_, way) in enumerate(SUMS)])).reading is None


def test_a_charge_beside_the_sum_and_a_sum_in_fen():
    fee = lambda text, way, before, after, place: "2.00"
    sheet, balance = rows({"乙": OUT, "丙": IN, "丁": fee, "戊": AFTER}), Decimal("10000.00")
    for place, (text, way) in enumerate(SUMS):
        balance += way * Decimal(text) - 2
        sheet[2 + place][5] = str(balance)
    shape = table_shape.read(sheet)
    assert shape.reading.fee == 4 and told(shape)
    fen = table_shape.read(rows({"乙": lambda text, way, *_: str(int(Decimal(text) * 100 * way)), "丁": AFTER}))
    assert fen.reading.scale == 1 and told(fen)


def test_rows_with_a_code_that_never_move_the_balance_are_told_apart():
    sheet, balance = rows({"乙": OUT, "丙": IN, "丁": AFTER, "戊": lambda *row: "K" if row[4] == 3 else "A"}), Decimal("10000.00")
    for place, (text, way) in enumerate(SUMS):
        balance += 0 if place == 3 else way * Decimal(text)
        sheet[2 + place][4] = str(balance)
    shape = table_shape.read(sheet)
    assert shape.still == (5, "K") and shape.moved[5] == 0
    assert [moved for row, moved in shape.moved.items() if row != 5] == [way * Decimal(text) for place, (text, way) in enumerate(SUMS) if place != 3]


def test_an_account_with_one_row_stays_untold():
    """One row under another account number: no step proves its sum, whatever the other account shows."""
    sheet = rows({"乙": OUT, "丙": IN, "丁": AFTER, "己": lambda *_: "6200000001"})
    sheet[10] = {1: "2025-03-20", 2: "77.00", 4: "5.00", 5: "6200000002"}
    shape = table_shape.read(sheet)
    assert shape.segment == (5,) and shape.moved.pop(10) is None and told(shape)


def test_newest_first_two_accounts_and_no_heading():
    columns = {"乙": OUT, "丙": IN, "丁": AFTER}
    sheet = rows(columns)
    turned = {1: sheet[1], **{row: sheet[11 - row] for row in range(2, 10)}}
    assert [table_shape.read(turned).moved[row] for row in range(9, 1, -1)] == [way * Decimal(text) for text, way in SUMS]
    first, second = rows({**columns, "己": lambda *_: "6200000001"}), rows({**columns, "己": lambda *_: "6200000002"}, start="50.55")
    both = {1: first[1]}
    for row in range(2, 10):
        both[2 * row - 2], both[2 * row - 1] = first[row], second[row]
    shape = table_shape.read(both)
    assert shape.segment == (5,) and [shape.moved[row] for row in range(2, 18, 2)] == [way * Decimal(text) for text, way in SUMS]
    bare = table_shape.read({row: cells for row, cells in sheet.items() if row != 1})
    assert bare.header is None and told(bare)


def test_a_debt_closes_as_well_and_only_words_can_say_so():
    """What arithmetic never shows: a balance owed closes with every way turned. The word flags it, nothing more."""
    owed = lambda text, way, before, after, place: str(Decimal("90000.00") - after)
    plain, named = (table_shape.read(rows({"乙": OUT, "丙": IN, name: owed})) for name in ("丁", "欠款余额"))
    assert [moved for moved in plain.moved.values()] == [-way * Decimal(text) for text, way in SUMS]
    assert named.owed and not plain.owed


def test_dates_with_the_year_last_keep_both_orders_until_a_day_tells():
    columns = {"乙": OUT, "丙": IN, "丁": AFTER}
    assert set(table_shape.read(rows(columns, day="03-{:02d}-2025")).day_orders[1]) == {"mdy", "dmy"}
    sheet = rows(columns, day="03-{:02d}-2025")
    sheet[9][1] = "03-25-2025"
    assert table_shape.read(sheet).day_orders[1] == ("mdy",)
