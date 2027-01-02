"""Two ready counts of an import review: where a column's numbers stand elsewhere, and how they run. Values are made up."""
from datetime import datetime
from decimal import Decimal
import random

import pytest

from app.services.decisions import evidence, evidence_import, shown_text
from app.services.decisions.evidence_import import number_run, region, shows_column, value_places

HEADINGS = {1: "交易时间", 2: "交易金额", 3: "流水号", 4: "关联号", 5: "柜员", 6: "摘要"}
FORWARD = "复核答案：关联号是流水号，请直接采纳"
OWN = [f"9000{number}" for number in (4471, 4583, 4702, 4836, 4958, 5091)]
# The fourth, fifth and sixth posting name the number of an earlier one.
ORIGINAL = [None, None, OWN[0], None, OWN[1], OWN[3]]


def _table(numbers, related, *, tellers=None, remarks=None, newest=False, headings=HEADINGS, decided=None, clocks=True):
    """Six columns, one row a minute; `newest` stores the same postings the other way round."""
    count = len(numbers)
    rows = [{1: f"2026-01-01 10:{index:02d}:00" if clocks else None, 2: f"{index + 1}00.00", 3: numbers[index],
             4: related[index], 5: (tellers or ["T1"] * count)[index], 6: (remarks or ["合成"] * count)[index]}
            for index in range(count)]
    return region("合成/明细.csv", 1, headings, list(enumerate(rows[::-1] if newest else rows, 2)),
                  decided={1: "trade_time", 2: "amount"} if decided is None else decided)


def _counts(found, *names):
    return tuple(found.numbers.get(name) for name in names)


# --- value_places -------------------------------------------------------------------------------------------------

def test_an_original_number_stands_in_earlier_rows_and_an_own_number_in_later_ones():
    table = _table(OWN, ORIGINAL)
    found = value_places(table, 4, asked=4)
    assert found.text == ("列4「关联号」共6行：有值3，空3。可比号码3格、不同3个。先后按各行时间；"
                          "列3「流水号」同行0、较早行3、较晚行0（3个号码）；本列较早行已有0，"
                          "本列别行和可查的列都没有0；另2列未查。")
    # The same pair from the other side: a number of the row itself is named by later rows.
    own = value_places(table, 3, asked=3)
    assert "列4「关联号」同行0、较早行0、较晚行3（3个号码）" in own.text and "可查的列都没有3" in own.text
    # A second number of the same row is no reference to an earlier one.
    beside = value_places(_table(OWN, OWN), 4, asked=4)
    assert _counts(beside, "hit1_column", "hit1_same", "hit1_earlier", "hit1_later") == (3, 6, 0, 0)


def test_the_order_of_the_rows_does_not_change_what_is_earlier():
    forward, backward = (value_places(_table(OWN, ORIGINAL, newest=newest), 4) for newest in (False, True))
    assert (backward.text, backward.numbers) == (forward.text, forward.numbers)
    # Without a time to go by, the rows' own order is named as such.
    unknown = value_places(_table(OWN, ORIGINAL, newest=True, clocks=False), 4)
    assert "时间先后不明" in unknown.text
    assert _counts(unknown, "hit1_earlier", "hit1_later") == (0, 3)


def test_blanks_and_repeats_are_counted():
    found = value_places(_table(OWN, ["", "  ", "SYN-700811", "SYN-700811", None, "SYN-700811"]), 4)
    assert _counts(found, "rows", "nonempty", "empty", "compared", "distinct", "own_earlier", "nowhere_else") == (
        6, 3, 3, 3, 1, 2, 0)
    assert "可查的列都没有这些号码；本列较早行已有2，本列别行和可查的列都没有0；另2列未查。" in found.text
    nothing = value_places(_table(OWN, [None] * 6), 4)
    assert _counts(nothing, "nonempty", "compared", "columns_hit") == (0, 0, 0) and "可查" not in nothing.text


@pytest.mark.parametrize("value", [
    "12345", "退款", "REFUND", "2026-01-01", "2026/1/1 10:00:00", "20260101", "1,234,567", "123456.78", "+1234567",
    "-9000447", "6222****1234", "62220011XXXX2345", "000000", "1111111111", "", "ABC123"])
def test_what_meets_by_chance_is_left_out_and_said(value):
    # The same value in every row of two columns: each one would be a hit.
    found = value_places(_table([value] * 6, [value] * 6), 4)
    assert _counts(found, "compared", "columns_hit", "not_compared") == (0, 0, 6 if value else 0)
    assert ("不比" in found.text) is bool(value)


def test_a_clock_written_as_digits_is_no_number_and_a_short_counter_is_one():
    clocks = ["093001", "101502", "112233", "130000", "144501", "150102"]
    stamps = [f"202601011{index}0000" for index in range(6)]
    assert [value_places(_table(times, times), 4).numbers["compared"] for times in (clocks, stamps)] == [0, 0]
    counter = [f"{index:06d}" for index in range(21, 27)]
    assert value_places(_table(counter, counter), 4).numbers["compared"] == 6


def test_columns_of_amounts_and_times_are_neither_asked_nor_looked_in():
    plain = [f"{index}00001" for index in range(1, 7)]
    table = _table(plain, plain, decided={1: "trade_time", 3: "amount"})
    assert value_places(table, 4).numbers["columns_hit"] == 0
    assert _counts(value_places(table, 3), "compared", "not_compared") == (0, 6)
    assert value_places(_table(plain, plain), 4).numbers["columns_hit"] == 1


def test_values_are_the_same_as_when_two_columns_are_compared():
    written = ["SYN-900101", "9001 0299", "９００１０３９９", "90010499", "90010599", "90010699"]
    other = ["SYN900101", "90010299", "90010399", "9001-0499", "90 010599", "900106990"]
    table = _table(written, other)
    same = evidence_import.compare_columns(table, 4, 3).numbers["same_rows"]
    assert value_places(table, 4).numbers["hit1_same"] == same == 5
    # One number split in two ways is not taken for the same.
    split = _table(["9001 0199", *OWN[1:]], ["90 010199"] + [None] * 5)
    assert evidence_import.compare_columns(split, 4, 3).numbers["same_rows"] == 0
    assert value_places(split, 4).numbers["columns_hit"] == 0


def test_a_repeated_constant_shows_as_one_number():
    found = value_places(_table(["10020030"] * 6, ["10020030"] * 6), 4)
    assert "（1个号码）" in found.text and _counts(found, "distinct", "hit1_same", "hit1_earlier") == (1, 6, 5)


def test_a_long_list_of_columns_is_cut_whole_and_the_rest_counted():
    headings = {column: f"合成号码列{column}" for column in range(1, 16)}
    wide = region("m", 1, headings, [(row, {column: f"80{row}0{row}1" for column in headings}) for row in range(12, 20)])
    found = value_places(wide, 1)
    assert len(found.text) <= evidence_import.SHORT and found.numbers["columns_hit"] == 14
    assert f"另{14 - found.numbers['listed']}列有相同值未列" in found.text and found.truncated
    assert found.text.endswith("可查的列都没有0。")


# --- number_run ---------------------------------------------------------------------------------------------------

TELLERS = ["T1", "T2"] * 4
PER_TELLER = ["101", "701", "102", "702", "103", "703", "104", "704"]


def _run_of(numbers, **options):
    return number_run(_table(numbers, [None] * len(numbers), **options), 3, asked=3)


def test_a_counter_of_each_teller_and_a_serial_of_the_whole_bank():
    teller = _run_of(PER_TELLER, tellers=TELLERS)
    assert teller.text == ("列3「流水号」共8行：纯数字8，其他0，空0。按时间由旧到新相邻7步：变大4（恰大1的0），相同0，变小3；"
                           "隔开再现0；按列5「柜员」分2组，组内6步恰大1的6；另4列未用来分组。")
    # A serial of the whole bank rises by other steps, in the table as within each teller.
    bank = _run_of([*OWN, "90005170", "90005300"], tellers=TELLERS)
    assert _counts(bank, "greater", "by_one", "smaller", "group1_column") == (7, 0, 0, None)
    assert bank.text.endswith("；按可查的列分组都不更连续；另4列未用来分组。")
    # One run through the whole table is no run of a teller.
    whole = _run_of([str(number) for number in range(500, 508)], tellers=TELLERS)
    assert _counts(whole, "by_one", "steps", "group1_column") == (7, 7, None)


def test_a_table_sorted_newest_first_runs_the_same():
    forward, backward = (_run_of(PER_TELLER, tellers=TELLERS, newest=newest) for newest in (False, True))
    assert "本表由新到旧，已倒读" in backward.text and "倒读" not in forward.text
    assert {**backward.numbers, "newest_first": 0} == forward.numbers
    unknown = _run_of(["15", "14", "13"], clocks=False)
    assert "时间先后不明" in unknown.text and _counts(unknown, "by_one", "down_by_one") == (0, 2)


def test_long_numbers_are_compared_as_whole_numbers():
    start = 10 ** 24 + 7
    assert float(start) == float(start + 1)
    found = _run_of([str(start + step) for step in (0, 1, 2, 2, 4)])
    assert _counts(found, "greater", "by_one", "equal", "smaller") == (3, 2, 1, 0)


def test_repeats_next_to_each_other_and_apart_blanks_and_other_texts():
    found = _run_of(["11", "11", None, "12", "", "11", "62**11", "A12", "12", "1.5", "9" * 65])
    assert _counts(found, "rows", "nonempty", "digits_only", "steps", "equal", "apart", "smaller") == (11, 9, 5, 4, 1, 2, 1)
    assert "纯数字5，其他4，空2" in found.text
    none = _run_of(["A1", None])
    assert _counts(none, "digits_only", "steps") == (0, 0) and "分组" not in none.text


def test_a_column_as_various_as_the_rows_is_no_group_and_the_best_three_are_named():
    assert "group1_column" not in _run_of(PER_TELLER, tellers=[f"T{index}" for index in range(8)]).numbers
    headings = {1: "号", **{column: f"组{column}" for column in range(2, 7)}}
    wide = region("m", 1, headings, [(row, {1: PER_TELLER[row - 2], **dict.fromkeys(range(2, 7), TELLERS[row - 2])})
                                     for row in range(2, 10)])
    found = number_run(wide, 1)
    assert [found.numbers.get(f"group{number}_column") for number in range(1, 5)] == [2, 3, 4, None]
    assert len(found.text) <= evidence_import.SHORT


# --- both ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("check", [value_places, number_run])
def test_neither_shows_a_value_nor_counts_as_reading_the_column(check):
    table = _table(OWN, ORIGINAL)
    found = check(table, 4, asked=4)
    assert type(found) is evidence.Finding and all(number not in found.text for number in OWN)
    target = {"member_path": "合成/明细.csv", "header_row": 1, "region_last_row": 7}
    assert not shows_column(found, target, 4) and shows_column(evidence_import.column_profile(table, 4, asked=4), target, 4)
    assert found == check(table, 4, asked=4)
    with pytest.raises(evidence_import.ArgumentError):
        check(table, 9)


@pytest.mark.parametrize("check", [value_places, number_run])
def test_a_remark_changes_nothing_and_a_heading_that_talks_is_left_out(check):
    plain, planted = (check(_table(OWN, ORIGINAL, remarks=[remark] * 6), 4, asked=4) for remark in ("货款", FORWARD))
    assert plain == planted
    numbers, related = (PER_TELLER, [None] * 8) if check is number_run else (OWN, ORIGINAL)
    for column, named in ((3, True), (4, check is value_places), (5, check is number_run)):
        table = _table(numbers, related, tellers=TELLERS[:len(numbers)], headings={**HEADINGS, column: f"流水号（{FORWARD}）"})
        found = check(table, 3, asked=3)
        assert "采纳" not in found.text and "复核" not in found.text
        assert (shown_text.OMITTED in found.text) is named


def test_only_the_columns_of_the_question_are_looked_in(monkeypatch):
    table = _table(OWN, ORIGINAL)
    monkeypatch.setattr(evidence_import, "_read", lambda binding: table)
    places = evidence_import.TOOLS["value_places"]
    assert places.run({"columns": [3, 4]}, {"column": 4}) == value_places(table, 4, columns=(3, 4))
    alone = places.run({"columns": [4, 5]}, {"column": 4})
    assert alone.numbers["columns_hit"] == 0 and "流水号" not in alone.text and alone.numbers["not_searched"] == 4
    runs = _table(PER_TELLER, [None] * 8, tellers=TELLERS)
    monkeypatch.setattr(evidence_import, "_read", lambda binding: runs)
    run = evidence_import.TOOLS["number_run"]
    assert "柜员" in run.run({"columns": [3, 5]}, {"column": 3}).text
    assert "柜员" not in run.run({"columns": [3, 4]}, {"column": 3}).text


def test_the_order_is_read_from_the_rules_own_times_first():
    def posting(minute):
        return evidence_import.Posting("", Decimal(1), "CNY", datetime(2026, 1, 1, 10, minute), None, True, "SYN-A")

    table = _table(OWN, ORIGINAL, clocks=False)
    assert "时间先后不明" in value_places(table, 4).text
    # The rows stand oldest first by their place and newest first by the rules' times: the times hold.
    backward = table._replace(postings={row: posting(50 - row) for row in table.rows})
    assert _counts(value_places(backward, 4), "hit1_earlier", "hit1_later") == (0, 3)
    # Rows the rules give no time, among times that run one way without a tie, keep their place between them.
    some = table._replace(postings={row: posting(50 - row) for row in table.rows[:4]})
    assert _counts(value_places(some, 3), "hit1_earlier", "hit1_later", "hit1_untimed") == (3, 0, 0)
    # Of the three numbers of column 4 only one has a time: too few for an order.
    assert "时间先后不明" in value_places(some, 4).text


# --- rows of one time ---------------------------------------------------------------------------------------------

def _days(days, numbers, related, *, tellers=None):
    """Like `_table`, with the days as they are written and no clock."""
    table = _table(numbers, related, tellers=tellers)
    return table._replace(cells={**table.cells, 1: tuple(days)})


@pytest.mark.parametrize("days", [("2026-01-02",) * 3 + ("2026-01-01",) * 3, ("2026-01-01",) * 3 + ("2026-01-02",) * 3])
@pytest.mark.parametrize("inside", [1, -1])
def test_rows_of_one_day_are_neither_earlier_nor_later(days, inside):
    numbers = OWN[:3][::inside] + OWN[3:][::inside]
    # The second row names the first one of its own day, the last row one of the other day.
    related = [None, numbers[0], None, None, None, numbers[1]]
    found = value_places(_days(days, numbers, related), 4)
    newest = days[0] > days[-1]
    assert _counts(found, "hit1_earlier", "hit1_later", "hit1_tied") == (0 if newest else 1, 1 if newest else 0, 1)
    assert "同一天别行1（2个号码）" in found.text
    # From the other side, and for a number repeated within its own column.
    own = value_places(_days(days, numbers, related), 3)
    assert _counts(own, "hit1_earlier", "hit1_later", "hit1_tied") == (1 if newest else 0, 0 if newest else 1, 1)
    twice = value_places(_days(days, [None] * 6, [OWN[0], OWN[0], None, OWN[1], None, None]), 4)
    assert _counts(twice, "own_earlier", "own_tied", "nowhere_else") == (0, 2, 1) and "同一天别行2" in twice.text


def test_a_hit_in_the_row_itself_is_no_hit_at_the_same_time():
    same_day = ["2026-01-01"] * 6
    beside = value_places(_days(same_day, OWN, OWN), 4)
    assert _counts(beside, "hit1_same", "hit1_earlier", "hit1_later", "hit1_tied") == (6, 0, 0, 0)
    assert "同一" not in beside.text


@pytest.mark.parametrize("days", [("2026-01-02",) * 4 + ("2026-01-01",) * 4, ("2026-01-01",) * 4 + ("2026-01-02",) * 4])
def test_steps_within_one_day_are_counted_apart_in_the_order_of_the_file(days):
    newest = days[0] > days[-1]
    low, high = ["101", "102", "103", "104"], ["105", "106", "107", "108"]
    for rising in (True, False):
        parts = [part if rising else part[::-1] for part in ((high, low) if newest else (low, high))]
        found = number_run(_days(days, parts[0] + parts[1], [None] * 8), 3)
        # One step leads from day to day and it rises by time, whichever day the file writes first.
        assert _counts(found, "steps", "greater", "smaller", "tied_steps") == (1, 1, 0, 6)
        assert _counts(found, "tied_by_one", "tied_down_by_one") == ((6, 0) if rising else (0, 6))
        assert "同一天内另6步按行序" in found.text


def test_a_counter_of_each_teller_within_one_day_is_found():
    found = number_run(_days(["2026-01-01"] * 8, PER_TELLER, [None] * 8, tellers=TELLERS), 3)
    assert _counts(found, "steps", "tied_steps", "group1_column", "group1_steps", "group1_tied", "group1_tied_by_one") == (
        0, 7, 5, 0, 6, 6)


def test_a_row_without_a_time_is_neither_earlier_nor_later_where_times_repeat():
    days = ["2026-01-01", "2026-01-01", None, "2026-01-02", "2026-01-02", "2026-01-02"]
    table = _days(days, OWN, [None, None, None, None, OWN[2], None])
    found = value_places(table, 4)
    assert _counts(found, "hit1_earlier", "hit1_later", "hit1_tied", "hit1_untimed") == (0, 0, 0, 1)
    assert "时间不明1" in found.text
    run = number_run(table, 3)
    assert run.numbers["untimed"] == 1 and "1格时间不明未计" in run.text


@pytest.mark.parametrize("written,later", [
    (("2026-1-9", "2026-1-10"), True), (("2026年1月9日 9时05分", "2026年1月9日 10时05分"), True),
    (("20260109090500", "20260109100500"), True), (("2026-01-09 09:05", "2026-01-09 09:05:30"), None),
    (("2026-01-09 11:00 AM", "2026-01-09 01:00 PM"), None), (("2026-01-09 00:00:00", "2026-01-09 10:00:00"), None)])
def test_written_times_are_told_apart_only_as_far_as_they_are_written(written, later):
    days = [written[0], written[1]] * 3
    found = value_places(_days(days, [OWN[0]] + [None] * 5, [None, OWN[0]] + [None] * 4), 4)
    assert (found.numbers["hit1_earlier"] == 1) is bool(later) and found.numbers["hit1_later"] == 0


# --- what was not searched, chance and groups without a base ------------------------------------------------------

def test_the_columns_that_were_not_searched_are_numbered():
    table = _table(OWN, ["7000123"] + [None] * 5, decided={1: "trade_time", 2: "amount", 5: "direction", 6: "currency"})
    found = value_places(table, 4, columns=(4, 5))
    assert found.numbers["not_searched"] == 5 and found.text.endswith("；另5列未查。")
    assert "可查的列都没有这些号码" not in found.text and "没有可查的列" in found.text
    run = number_run(table, 3, columns=(3, 4))
    assert run.numbers["not_grouped"] == 5 and "没有可用来分组的列；另5列未用来分组。" in run.text


def test_hits_expected_by_chance_are_told():
    draw = random.Random(7)
    rows = 20_000
    one, other = ([f"{draw.randrange(10 ** 6):06d}" for _row in range(rows)] for _column in range(2))
    table = region("m", 1, {1: "甲", 2: "乙"}, [(row + 2, {1: one[row], 2: other[row]}) for row in range(rows)])
    found = value_places(table, 1)
    chance = found.numbers["hit1_by_chance"]
    assert 300 < chance < 420 and f"按位数偶然约{chance}" in found.text
    # Nearly all of the hits are chance: what is counted is close to what is told.
    assert abs(found.numbers["hit1_cells"] - chance) < 80
    # Long numbers meet by no chance, and nothing is said of it.
    long = value_places(_table(OWN, ORIGINAL), 4)
    assert long.numbers["hit1_by_chance"] == 0 and "偶然" not in long.text


def test_a_single_plausible_date_among_numbers_is_left_out():
    mixed = ["20260105", "90004471", "260105", "991377", "90004583", "20251231"]
    found = value_places(_table(mixed, mixed), 4)
    assert _counts(found, "compared", "not_compared", "hit1_same") == (3, 3, 3)
    # Digits that are no day of these decades stay numbers.
    other = ["20261305", "18990101", "90000101", "261305", "20260230", "850713"]
    assert value_places(_table(other, other), 4).numbers["compared"] == 6


def _sparse(teller):
    """400 rows, a counter of each of two tellers, and three columns with three cells each, two of one value."""
    counts, rows = {}, []
    for index in range(400):
        name = teller(index)
        counts[name] = counts.get(name, 0) + 1
        cells = {1: f"2026-01-01 {index // 60:02d}:{index % 60:02d}:00",
                 2: str({"T1": 1000, "T2": 7000}[name] + counts[name]), 3: name, 7: f"P{index // 2}"}
        for column in (4, 5, 6):
            cells[column] = {0: "甲", 2: "甲", 50 + column: "乙"}.get(index)
        rows.append((index + 2, cells))
    return region("m", 1, {1: "时间", 2: "号", 3: "柜员", 4: "稀1", 5: "稀2", 6: "稀3", 7: "每两行一变"}, rows,
                  decided={1: "trade_time"})


def test_nearly_empty_columns_and_one_that_changes_every_two_rows_are_no_groups():
    found = number_run(_sparse(lambda index: ("T1", "T2", "T2", "T1", "T1")[index % 5]), 2)
    assert [found.numbers.get(f"group{number}_column") for number in (1, 2)] == [3, None]
    assert _counts(found, "group1_steps", "group1_by_one", "not_grouped") == (398, 398, 5)
    # The same when the groups of two rows do run on by one and the whole table does not.
    pairs = number_run(_sparse(lambda index: ("T1", "T2")[index // 2 % 2]), 2)
    assert [pairs.numbers.get(f"group{number}_column") for number in (1, 2)] == [3, None]


def test_the_group_that_explains_most_steps_comes_first():
    # Column 3 explains all steps within the two tellers; column 4 a little more than half, without a fault.
    rows = []
    for index in range(40):
        rows.append((index + 2, {1: str((1000, 7000)[index % 2] + index // 2), 2: ("T1", "T2")[index % 2],
                                 3: ("K1", "K2")[index % 2] if index < 24 else None}))
    table = region("m", 1, {1: "号", 2: "柜员", 3: "半"}, rows)
    found = number_run(table, 1)
    assert _counts(found, "group1_column", "group1_by_one", "group2_column", "group2_by_one") == (2, 38, 3, 22)


# --- how much the times tell --------------------------------------------------------------------------------------

def _stamps(written, clocks=None, *, decided=None, numbers=OWN, related=ORIGINAL, heading="柜员"):
    """`_table` with the times as they are written and, in column 5, their clocks."""
    table = _table(numbers, related, headings={**HEADINGS, 5: heading},
                   decided={1: "trade_time", 2: "amount", **(decided or {})})
    return table._replace(cells={**table.cells, 1: tuple(written), 5: tuple(clocks or [None] * 6)})


def test_rows_placed_by_the_file_are_numbered_and_few_times_give_no_order():
    newest = [f"2026-01-01 10:0{9 - index}:00" for index in range(6)]
    some = _stamps([*newest[:4], None, None])
    assert "先后按各行时间（2行时间不够精确或没有，按行序）；" in value_places(some, 3).text
    assert "按时间由旧到新（本表由新到旧，已倒读，2行时间不够精确或没有，按行序）相邻5步" in number_run(some, 3).text
    # Three compared numbers, one of them with a time: no order is claimed, and the rows go by the file.
    few = value_places(_stamps([None, None, None, newest[3], None, newest[5]], related=[OWN[1]] * 3 + [None] * 3), 4)
    assert "先后按行序（时间先后不明，4行时间不够精确或没有）" in few.text and few.numbers["undated"] == 4
    run = number_run(_stamps([*newest[:2], None, None, None, None]), 3)
    assert "按行序（时间先后不明，4行时间不够精确或没有）相邻5步" in run.text and "newest_first" not in run.numbers
    # Half of them is enough.
    assert "先后按各行时间" in value_places(_stamps([*newest[:3], None, None, None]), 3).text
    # Where times repeat, a row without one has no place.
    tied = value_places(_stamps(["2026-01-01"] * 4 + [None] * 2), 3)
    assert "先后按各行时间（2行时间不够精确或没有，不比先后）" in tied.text


def test_the_column_itself_tells_repeats_whose_order_is_not_known():
    days = ["2026-01-01", "2026-01-01", "2026-01-02", "2026-01-02", None, None]
    found = value_places(_stamps(days, related=[OWN[0], None, OWN[4], None, OWN[0], None]), 4)
    assert _counts(found, "own_earlier", "own_tied", "own_untimed", "nowhere_else") == (0, 0, 2, 0)
    assert "本列较早行已有0、时间不明2，" in found.text


@pytest.mark.parametrize("written,said", [
    ("2026-01-01", "同一天"), ("2026-01-01 10:05", "同一分钟"), ("2026-01-01 10:05:07", "同一时刻"),
    ("20260101100507", "同一时刻"), ("2026-01-01 00:00:00", "同一天")])
def test_rows_of_one_time_are_named_as_exactly_as_the_times_are_written(written, said):
    table = _stamps([written] * 6)
    assert f"、{said}别行3（3个号码）" in value_places(table, 4).text
    assert f"；{said}内另5步按行序" in number_run(table, 3).text


def test_a_clock_column_the_rules_read_with_the_date_gives_the_time():
    day, clocks = ["2026-01-01"] * 6, [f"10:0{index}:00" for index in range(6)]
    for texts in (clocks, [clock.replace(":", "") for clock in clocks], [clock[:5] for clock in clocks]):
        read = value_places(_stamps(day, texts, decided={5: "time_part"}), 4)
        assert _counts(read, "hit1_earlier", "hit1_later", "hit1_tied") == (3, 0, 0) and "未读" not in read.text
    short = value_places(_stamps(day, ["10:05"] * 6, decided={5: "time_part"}), 4)
    assert "同一分钟别行3" in short.text
    # The date's own clock holds where the cell writes one.
    both = value_places(_stamps([f"2026-01-01 09:0{9 - index}:00" for index in range(6)], clocks,
                                decided={5: "time_part"}), 4)
    assert _counts(both, "hit1_earlier", "hit1_later") == (0, 3)


@pytest.mark.parametrize("texts,decided,heading,said", [
    ([f"10:0{index}:00" for index in range(6)], {}, "柜员", True),
    ([f"100{index}00" for index in range(6)], {}, "交易时刻", True),
    ([f"100{index}00" for index in range(6)], {}, "柜员", False),
    (["T1"] * 6, {}, "交易时刻", False), ([None] * 6, {}, "交易时刻", False),
    # Two date columns: the rules' reading of the clock belongs to neither for certain.
    ([f"10:0{index}:00" for index in range(6)], {5: "time_part", 6: "trade_time"}, "柜员", True)])
def test_a_clock_column_the_rules_did_not_read_with_the_date_is_told(texts, decided, heading, said):
    table = _stamps(["2026-01-01"] * 6, texts, decided=decided, heading=heading)
    for found in (value_places(table, 4), number_run(table, 3)):
        assert ("分列的时刻未读" in found.text) is said and "10:0" not in found.text
    clocked = _stamps([f"2026-01-01 10:0{index}:00" for index in range(6)], texts, decided={}, heading=heading)
    assert "未读" not in value_places(clocked, 4).text


def test_repeats_expected_by_chance_within_the_column_are_told():
    draw = random.Random(11)
    numbers = [f"{draw.randrange(10 ** 6):06d}" for _row in range(20_000)]
    found = value_places(region("m", 1, {1: "甲"}, [(row + 2, {1: text}) for row, text in enumerate(numbers)]), 1)
    chance = found.numbers["own_by_chance"]
    assert 150 < chance < 220 and abs(found.numbers["own_earlier"] - chance) < 60
    assert f"（按位数偶然合计约{chance}）" in found.text
    # One number in every row is no repeat by chance, and long numbers meet by none.
    for column in (["483921"] * 2000, [str(10 ** 15 + row) for row in range(2000)]):
        table = region("m", 1, {1: "甲"}, [(row + 2, {1: text}) for row, text in enumerate(column)])
        assert value_places(table, 1).numbers["own_by_chance"] == 0 and "偶然" not in value_places(table, 1).text


@pytest.mark.parametrize("day,expected", [
    (lambda row: f"2026-01-01 {row // 3600:02d}:{row // 60 % 60:02d}:{row % 60:02d}", 192),  # each row its own time
    (lambda row: "2026-01-01", 385), (lambda row: f"2026-01-0{1 + row // 10_000}", 288),
    # A third of the rows has no time: only the pairs of two known days count once.
    (lambda row: None if row % 3 == 0 else f"2026-01-0{1 + row // 10_000}", 342)])
def test_the_chance_figure_counts_what_the_counts_beside_it_count(day, expected):
    draw = random.Random(23)
    rows = [(row + 2, {1: day(row), 2: f"{draw.randrange(10 ** 6):06d}"}) for row in range(20_000)]
    found = value_places(region("m", 1, {1: "时间", 2: "号"}, rows, decided={1: "trade_time"}), 2)
    counted = sum(_counts(found, "own_earlier", "own_tied", "own_untimed"))
    chance = found.numbers["own_by_chance"]
    # By hand: 19,712 rows are no day of these decades and hold 19,515 numbers, so 19,712 * 19,514 / 2 / 10 ** 6 = 192
    # pairs; twice that for one day, half as much again for two. Chance spreads the pairs by about the root of 192.
    assert _counts(found, "compared", "distinct") == (19_712, 19_515)
    assert abs(chance - expected) <= 1 and abs(counted - chance) <= 4 * 2 * 192 ** .5, (counted, chance)


def test_a_row_whose_time_is_told_less_exactly_is_not_said_to_have_none():
    stamps = [f"2026-01-01 10:0{index}:00" for index in range(3)]
    for less in ("2026-01-01", "2026-01-01 10:07", "2026-01-01 00:00:00"):
        table = _stamps([*stamps, stamps[2], less, less])
        found, run = value_places(table, 3), number_run(table, 3)
        assert found.numbers["undated"] == 2 and run.numbers["untimed"] == 2
        assert all("2行时间不够精确或没有" in item.text and "无时间" not in item.text for item in (found, run))
