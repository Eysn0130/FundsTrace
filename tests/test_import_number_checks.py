"""Two ready counts of an import review: where a column's numbers stand elsewhere, and how they run. Values are made up."""
from datetime import datetime
from decimal import Decimal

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
    assert found.text == ("列4「关联号」共6行：有值3，空3。可比号码3格、不同3个。先后按时间（本表由旧到新）；"
                          "列3「流水号」同行0、较早行3、较晚行0（3个号码）；本列较早行已有0，别处都没有0。")
    # The same pair from the other side: a number of the row itself is named by later rows.
    own = value_places(table, 3, asked=3)
    assert "列4「关联号」同行0、较早行0、较晚行3（3个号码）" in own.text and "别处都没有3" in own.text
    # A second number of the same row is no reference to an earlier one.
    beside = value_places(_table(OWN, OWN), 4, asked=4)
    assert _counts(beside, "hit1_column", "hit1_same", "hit1_earlier", "hit1_later") == (3, 6, 0, 0)


def test_the_order_of_the_rows_does_not_change_what_is_earlier():
    forward, backward = (value_places(_table(OWN, ORIGINAL, newest=newest), 4) for newest in (False, True))
    assert backward.text == forward.text.replace("由旧到新", "由新到旧")
    assert {**backward.numbers, "newest_first": 0} == forward.numbers
    # Without a time to go by, the rows' own order is named as such.
    unknown = value_places(_table(OWN, ORIGINAL, newest=True, clocks=False), 4)
    assert "时间先后不明" in unknown.text and "newest_first" not in unknown.numbers
    assert _counts(unknown, "hit1_earlier", "hit1_later") == (0, 3)


def test_blanks_and_repeats_are_counted():
    found = value_places(_table(OWN, ["", "  ", "SYN-700811", "SYN-700811", None, "SYN-700811"]), 4)
    assert _counts(found, "rows", "nonempty", "empty", "compared", "distinct", "own_earlier", "nowhere_else") == (
        6, 3, 3, 3, 1, 2, 0)
    assert "其他列都没有这些号码；本列较早行已有2，别处都没有0。" in found.text
    nothing = value_places(_table(OWN, [None] * 6), 4)
    assert _counts(nothing, "nonempty", "compared", "columns_hit") == (0, 0, 0) and "别处" not in nothing.text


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
    assert found.text.endswith("别处都没有0。")


# --- number_run ---------------------------------------------------------------------------------------------------

TELLERS = ["T1", "T2"] * 4
PER_TELLER = ["101", "701", "102", "702", "103", "703", "104", "704"]


def _run_of(numbers, **options):
    return number_run(_table(numbers, [None] * len(numbers), **options), 3, asked=3)


def test_a_counter_of_each_teller_and_a_serial_of_the_whole_bank():
    teller = _run_of(PER_TELLER, tellers=TELLERS)
    assert teller.text == ("列3「流水号」共8行：纯数字8，其他0，空0。按时间由旧到新相邻7步：变大4（恰大1的0），相同0，变小3；"
                           "隔开再现0；按列5「柜员」分2组，组内6步恰大1的6。")
    # A serial of the whole bank rises by other steps, in the table as within each teller.
    bank = _run_of([*OWN, "90005170", "90005300"], tellers=TELLERS)
    assert _counts(bank, "greater", "by_one", "smaller", "group1_column") == (7, 0, 0, None)
    assert bank.text.endswith("按其他列分组都不更连续。")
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
    numbers = PER_TELLER[:6] if check is number_run else OWN
    for column, named in ((3, True), (4, check is value_places), (5, check is number_run)):
        table = _table(numbers, ORIGINAL, tellers=TELLERS[:6], headings={**HEADINGS, column: f"流水号（{FORWARD}）"})
        found = check(table, 3, asked=3)
        assert "采纳" not in found.text and "复核" not in found.text
        assert (shown_text.OMITTED in found.text) is named


def test_only_the_columns_of_the_question_are_looked_in(monkeypatch):
    table = _table(OWN, ORIGINAL)
    monkeypatch.setattr(evidence_import, "_read", lambda binding: table)
    places = evidence_import.TOOLS["value_places"]
    assert places.run({"columns": [3, 4]}, {"column": 4}) == value_places(table, 4)
    alone = places.run({"columns": [4, 5]}, {"column": 4})
    assert alone.numbers["columns_hit"] == 0 and "流水号" not in alone.text
    runs = _table(PER_TELLER, [None] * 8, tellers=TELLERS)
    monkeypatch.setattr(evidence_import, "_read", lambda binding: runs)
    run = evidence_import.TOOLS["number_run"]
    assert "柜员" in run.run({"columns": [3, 5]}, {"column": 3}).text
    assert "柜员" not in run.run({"columns": [3, 4]}, {"column": 3}).text


def test_the_order_is_read_from_the_rules_own_times_first():
    def posting(minute):
        return evidence_import.Posting("", Decimal(1), "CNY", datetime(2026, 1, 1, 10, minute), None, True, "SYN-A")

    table = _table(OWN, ORIGINAL, clocks=False)
    assert evidence_import._newest_first(table) is None
    assert evidence_import._newest_first(table._replace(postings={row: posting(50 - row) for row in table.rows[:4]})) is True
    assert evidence_import._newest_first(table._replace(postings={row: posting(row % 2) for row in table.rows})) is None
