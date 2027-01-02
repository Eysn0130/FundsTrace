"""Read-only evidence tools of the import review steps on synthetic originals (2+1)."""
from datetime import datetime
from decimal import Decimal
import json

import pytest

from app import balance_chain, db, import_originals
from app.services.decisions import evidence, evidence_import
from app.services.decisions.evidence_import import (
    chain_steps, column_profile, compare_columns, declarations, direction_balance, region, settle)
from test_automatic_table_import import preview

_M = "SYN/ledger.csv"
_HEADINGS = {1: "交易时间", 2: "借贷标志", 3: "交易金额", 4: "余额", 5: "对方账号", 6: "查询账号"}


def _rows(*rows, start=4):
    return [(number, dict(zip(range(1, 7), row))) for number, row in enumerate(rows, start)]


_LEDGER = region(_M, 3, _HEADINGS, _rows(
    ("T1", "贷", "100.00", "100.00", "6222020200112233445", "001"),
    ("T2", "借", "30", "70.00", "6222020200112233445", "001"),
    ("T3", "借", "1,000.00", "-930", " 0012 ", "０01"),
    ("T4", "", "5", "-925", None, "001"),
), outside=((1, {1: "户名：甲方 账号：001"}), (2, {1: "币种:", 3: "人民币"}),
            (9, {2: "打印时间：2026-01-01 10:00:00"})),
    decided={1: "trade_time", 3: "amount", 4: "balance"},
    steps={5: "down", 6: "down", 7: "up"}, chain=None, segments=1)


def test_column_profile_counts_the_whole_column_and_shows_whole_values():
    found = column_profile(_LEDGER, 5)

    assert found.text == ("列5「对方账号」共4行：非空3，纯数字3（19位2、4位1），不同值2，15至19位校验位合格0/2；"
                          "高频值 \"6222020200112233445\"×2、\" 0012 \"×1。")
    assert found.numbers == {"rows": 4, "nonempty": 3, "numeric_cells": 0, "digits_only": 3, "distinct": 2,
                             "card_length": 2, "card_check_ok": 0, "top_counts": "2,1", "length_19": 2, "length_4": 1}
    assert found.cited == ((_M, 3, 5), (_M, 4, 5), (_M, 6, 5))
    assert not found.truncated


def test_column_profile_counts_check_digits_and_number_cells():
    found = column_profile(region(_M, 1, {1: "卡号"}, [(2, {1: "4111111111111111"}), (3, {1: "4111111111111112"})],
                                  numeric={1: 2}), 1)

    assert found.numbers["card_check_ok"] == 1
    assert found.text.startswith("列1「卡号」共2行：非空2（数值格2），纯数字2")


def test_compare_columns_separates_same_spelling_only_one_sided_and_different_rows():
    found = compare_columns(_LEDGER, 6, 5)

    assert found.text == ("列6「查询账号」对列5「对方账号」共4行：相同0，不同3，仅列6有值1，仅列5有值0，都空0；"
                          "首个不同在第4行。")
    assert found.numbers["first_differ_row"] == 4
    assert found.cited == ((_M, 3, 6), (_M, 3, 5), (_M, 4, 6), (_M, 4, 5))


def test_compare_columns_counts_spelling_differences_as_same_and_says_so_but_not_case():
    found = compare_columns(region(_M, 1, {1: "本方账号", 2: "查询账号"}, [
        (2, {1: "6222 0000 1111", 2: "622200001111"}), (3, {1: "001", 2: "001"}), (4, {1: "", 2: "001"}),
        (5, {1: "abc", 2: "ABC"})]), 1, 2)

    assert found.text == ("列1「本方账号」对列2「查询账号」共4行：相同2（其中仅写法不同1，如空格、全半角、分隔符），不同1，"
                          "仅列1有值0，仅列2有值1，都空0；首个不同在第5行。")
    assert found.numbers["first_differ_row"] == 5


def test_declarations_read_each_statement_whole_and_name_every_matching_column():
    found = declarations(_LEDGER)

    assert found.text == ("表外声明4条：第1行「户名：甲方」（无列相等）；第1行「账号：001」（列6相等4/4）；"
                          "第2行「币种:」「人民币」（无列相等）；第9行「打印时间：2026-01-01 10:00:00」（无列相等）。")
    assert found.numbers == {"declared": 4, "rows": 4, "item1_equal": "", "item2_equal": "6:4", "item3_equal": "",
                             "item4_equal": ""}
    assert found.cited == ((_M, 1, 1), (_M, 1, 1), (_M, 2, 1), (_M, 2, 3), (_M, 9, 2))


def test_a_declared_value_with_spaces_is_kept_whole_and_matched_by_its_spelling():
    found = declarations(region(_M, 3, {1: "本方账号", 2: "户名"}, [(4, {1: "6222020200112233445", 2: "ZHANG SAN"})],
                                outside=((1, {1: "账号：6222 0202 0011 2233 445   户名：ZHANG SAN"}),)))

    assert found.text == ("表外声明2条：第1行「账号：6222 0202 0011 2233 445」（列1相等1/1）；"
                          "第1行「户名：ZHANG SAN」（列2相等1/1）。")


def test_declarations_name_all_competing_columns_and_read_label_cells_without_a_colon():
    found = declarations(region(_M, 3, {1: "本方账号", 2: "查询账号", 3: "卡号", 4: "账号"},
                                [(4, {1: "001", 2: "001", 3: "001", 4: "001"})],
                                outside=((1, {1: "账号", 3: "001"}),)))

    assert found.text == "表外声明1条：第1行「账号」「001」（列1相等1/1、列2相等1/1、列3相等1/1，另1列也有相等）。"
    assert found.numbers["item1_equal"] == "1:1,2:1,3:1,4:1"
    assert found.cited == ((_M, 1, 1), (_M, 1, 3))


def test_signed_values_and_accounts_split_elsewhere_are_not_the_same():
    found = compare_columns(region(_M, 1, {1: "甲", 2: "乙"}, [
        (2, {1: "-100", 2: "100"}), (3, {1: "100-", 2: "100"}), (4, {1: "SYN-A1-23", 2: "SYN-A12-3"}),
        (5, {1: "SYN-A1-23", 2: "SYNA123"}), (6, {1: "1.50", 2: "1.5"}), (7, {1: "'-100", 2: "100"}),
        (8, {1: '="-100"', 2: "100"}), (9, {1: "'6222000011112222", 2: "6222000011112222"})]), 1, 2)

    assert (found.numbers["same_rows"], found.numbers["differ_rows"]) == (2, 6)


@pytest.mark.parametrize("left,right,same", [("' -100", "100", False), ("'-100", "-100", True), ('="1.5"', "1.5", True)])
def test_a_wrapped_value_is_compared_unwrapped(left, right, same):
    found = compare_columns(region(_M, 1, {1: "甲", 2: "乙"}, [(2, {1: left, 2: right})]), 1, 2)

    assert found.numbers["same_rows"] == same


def test_a_later_page_lists_its_own_statement_first_and_the_sheet_head_marked():
    found = declarations(region(_M, 9, {1: "本方账号"}, [(10, {1: "0002"})], outside=(
        (1, {1: "账号：0001"}, evidence_import.SHEET_HEAD), (7, {1: "账号：0002"}, evidence_import.NEAR))))

    assert found.text == "表外声明2条：第7行「账号：0002」（列1相等1/1）；第1行（表首）「账号：0001」（无列相等）。"


def test_the_rows_kept_out_of_the_table_are_reasons_the_rules_give():
    from app import table_import

    assert evidence_import._NOT_LEDGER <= table_import.REASON_CODES
    assert evidence_import._TIME_FAILED <= table_import.REASON_CODES


def test_statements_inside_and_after_the_table_are_marked():
    found = declarations(region(_M, 3, {1: "本方账号"}, [(4, {1: "001"}), (6, {1: "001"})], outside=(
        (5, {1: "备注：承前页"}, evidence_import.WITHIN), (8, {1: "打印人：乙"}, evidence_import.FOOTER))))

    assert found.text == "表外声明2条：第8行（表后）「打印人：乙」（无列相等）；第5行（表内）「备注：承前页」（无列相等）。"


@pytest.mark.parametrize("cell,expected", [
    ("户名：SYN甲，账号：SYN-0000000000000000001，币种：人民币",
     "表外声明3条：第1行「户名：SYN甲」（无列相等）；第1行「账号：SYN-0000000000000000001」（列1相等1/1）；"
     "第1行「币种：人民币」（无列相等）。"),
    ("户名：张三；账号：6222021234567890123（币种：人民币）",
     "表外声明3条：第1行「户名：张三」（无列相等）；第1行「账号：6222021234567890123」（无列相等）；"
     "第1行「币种：人民币」（无列相等）。"),
    ("账号:6222021234567890123币种:人民币",
     "表外声明1条：第1行「账号:6222021234567890123币种:人民币」（无列相等）。"),
])
def test_a_statement_value_runs_to_the_next_label_after_a_separator_and_is_never_cut(cell, expected):
    found = declarations(region(_M, 3, {1: "本方账号"}, [(4, {1: "SYN-0000000000000000001"})],
                                outside=((1, {1: cell}),)))

    assert found.text == expected


@pytest.mark.parametrize("cell,value,shown", [
    ("户名：北京某某中心（有限合伙）", "北京某某中心（有限合伙）", "户名：北京某某中心（有限合伙）"),
    ("币种：人民币(CNY)", "人民币(CNY)", "币种：人民币(CNY)"),
    ("户名：某公司(北京)，账号：001", "某公司(北京)", "户名：某公司(北京)"),
    ("户名：（张三）", "（张三）", "户名：（张三）"),
    ("户名：A）B（C）", "A）B（C）", "户名：A）B（C）"),
    ("账号：001（币种：人民币）", "001", "账号：001"),
])
def test_a_bracket_ending_a_value_stays_when_it_closes_a_pair(cell, value, shown):
    found = declarations(region(_M, 3, {1: "户名"}, [(4, {1: value})], outside=((1, {1: cell}),)))

    assert found.text.startswith(f"表外声明") and f"第1行「{shown}」（列1相等1/1）" in found.text, found.text
    assert evidence_import._statements(region(_M, 3, {1: "户名"}, [], outside=((1, {1: cell}),)))[0][5] == value


def test_a_label_left_empty_takes_no_cell_that_is_itself_a_statement_nor_bare_punctuation():
    found = declarations(region(_M, 3, {1: "本方账号"}, [(4, {1: "001"})], outside=(
        (1, {1: "备注：", 2: "户名：张三"}), (2, {1: "备注：。", 2: "001"}), (3, {1: "户名", 2: "账号：002"}),
        (5, {1: "户名：", 2: "。"}), (6, {1: "户名", 2: "。"}))))

    assert found.text == "表外声明2条：第1行「户名：张三」（无列相等）；第3行「账号：002」（无列相等）。"


def test_a_label_followed_by_another_label_is_no_statement():
    found = declarations(region(_M, 3, {1: "本方账号"}, [(4, {1: "001"})],
                                outside=((1, {1: "户名：", 2: "账号：", 3: "001"}), (2, {1: "户名", 2: "账号"}))))

    assert found.text == "表外声明1条：第1行「账号：」「001」（列1相等1/1）。"


def test_steps_against_the_written_direction_are_counted_apart():
    found = direction_balance(_LEDGER._replace(steps={5: "down", 6: evidence_import.CONFLICT, 7: "up"}), 2)

    assert found.text == ("列2「借贷标志」按余额链（已证2/4行，1段，未按时刻定序；另1行余额与规则已定方向相反或为余额断点，不计）：\"借\" 增0 减1 平0 反1 未证0；"
                          "\"贷\" 增0 减0 平0 未证1；空 增1 减0 平0 未证0。")
    assert (found.numbers["proven"], found.numbers["conflict"], found.numbers["value1_conflict"]) == (2, 1, 1)


def test_declarations_say_when_there_are_none():
    found = declarations(_LEDGER._replace(outside=()))

    assert found == evidence.Finding("表外没有读出户名、账号、币种等声明。", {"declared": 0, "rows": 4}, (), False)


def test_direction_balance_counts_the_chain_steps_per_value():
    found = direction_balance(_LEDGER, 2)

    assert found.text == ("列2「借贷标志」按余额链（已证3/4行，1段，未按时刻定序）：\"借\" 增0 减2 平0 未证0；"
                          "\"贷\" 增0 减0 平0 未证1；空 增1 减0 平0 未证0。")
    assert (found.numbers["proven"], found.numbers["value1_down"], found.numbers["rest_up"]) == (3, 2, 0)
    assert found.cited == ((_M, 3, 2), (_M, 3, 3), (_M, 3, 4), (_M, 5, 2), (_M, 4, 2), (_M, 7, 2))
    assert direction_balance(_LEDGER, 3).cited[:2] == ((_M, 3, 3), (_M, 3, 4))


def test_direction_balance_says_why_a_balance_is_not_read():
    found = direction_balance(_LEDGER._replace(steps=None, chain="balance_not_post_book"), 2)

    assert found.text == "余额列不是交易后余额（如可用余额），不入余额链，无法按余额计数。"
    assert found.numbers == {"rows": 4, "proven": 0, "chain": "balance_not_post_book"}


def _both(row, amount, balance, clock=None):
    amount = Decimal(amount)
    return row, ("A", "CNY"), balance_chain.Entry(Decimal(balance), (amount, -amount), clock)


def test_chain_steps_read_each_segment_in_its_own_order():
    # Oldest first for rows 1-4, then newest first: the link from row 7 to 8
    # closes only by row 7's amount, so rows 5-8 post 8, 7, 6, 5 and the three
    # equal receipts of 200 are read up, not down as one order would read them.
    entries = [_both(1, 10, 110), _both(2, 5, 105), _both(3, 20, 125), _both(4, 7, 118),
               _both(5, 200, 900), _both(6, 200, 700), _both(7, 200, 500), _both(8, 13, 300)]

    steps, segments = chain_steps(entries)

    assert [steps.get(row) for row in range(1, 9)] == [None, "down", "up", "down", "up", "up", "up", None]
    assert segments == 2


def _dated(row, amount, balance):
    return _both(row, amount, balance, balance_chain.clock(datetime(2026, 1, 1)))


def test_a_date_ordered_segment_meeting_a_settled_direction_the_other_way_proves_nothing():
    # The balance is the one before each row; dates only, so the chain reads it
    # as the one after each row, against the rules' 贷 = up on rows 1, 3, 5.
    entries = [_dated(1, 10, 100), _dated(2, 5, 110), _dated(3, 20, 105), _dated(4, 7, 125), _dated(5, 3, 118)]
    written = {1: "up", 3: "up", 5: "up"}

    steps, segments, timed, doubted = settle(entries, written, set())

    assert {row for row, step in steps.items() if step == evidence_import.CONFLICT} == {1, 3}
    assert len(steps) == 2 and (segments, timed, doubted) == (1, frozenset(), 2)


@pytest.mark.parametrize("times", [
    [datetime(2026, 1, 1, 10)] * 5,
    [datetime(2026, 1, 1), datetime(2026, 1, 1, 12), datetime(2026, 1, 1), datetime(2026, 1, 1), datetime(2026, 1, 1)],
])
def test_one_time_of_day_orders_no_segment(times):
    entries = [_both(row, amount, balance, balance_chain.clock(stamp)) for (row, amount, balance), stamp
               in zip([(1, 10, 100), (2, 5, 110), (3, 20, 105), (4, 7, 125), (5, 3, 118)], times)]

    steps, _segments, timed, doubted = settle(entries, {1: "up", 3: "up", 5: "up"}, set())

    assert all(step == evidence_import.CONFLICT for step in steps.values()) and (timed, doubted) == (frozenset(), 2)


def test_one_wrong_flag_on_a_timed_ledger_blames_only_its_own_row():
    def at(minute):
        return balance_chain.clock(datetime(2026, 1, 1, 10, minute))
    entries = [_both(1, 10, 110, at(1)), _both(2, 5, 105, at(2)), _both(3, 20, 125, at(3)), _both(4, 7, 118, at(4))]

    steps, _segments, timed, doubted = settle(entries, {3: "down"}, set())

    assert steps == {2: "down", 3: evidence_import.CONFLICT, 4: "down"}
    assert (timed, doubted) == ({2, 4}, 0)


def test_a_breakpoint_the_rules_record_is_never_a_proven_step():
    def at(minute):
        return balance_chain.clock(datetime(2026, 1, 1, 10, minute))
    entries = [_both(1, 10, 110, at(1)), _both(2, 5, 105, at(2)), _both(3, 20, 125, at(3)), _both(4, 7, 118, at(4))]

    steps, _segments, timed, doubted = settle(entries, {}, {4})

    assert steps == {2: "down", 3: "up", 4: evidence_import.CONFLICT} and (timed, doubted) == ({2, 3}, 0)


def test_a_ledger_ordered_by_dates_only_says_so():
    found = direction_balance(_LEDGER, 2)

    assert "，未按时刻定序）" in found.text and found.numbers["timed"] == 0


def test_chain_steps_do_not_read_a_balance_against_its_clock():
    def at(minute):
        return balance_chain.clock(datetime(2026, 1, 1, 10, minute))
    # The balance is the one before each row: read oldest first it closes backwards.
    entries = [_both(1, 10, 100, at(1)), _both(2, 5, 110, at(2)), _both(3, 20, 105, at(3))]

    steps, _segments = chain_steps(entries)

    assert steps == {}


def test_a_row_with_no_account_read_breaks_its_neighbours_chain():
    def account(row, amount, balance, key):
        amount = Decimal(amount)
        return row, key, balance_chain.Entry(Decimal(balance), (amount, -amount))
    entries = [account(1, 50, 1050, ("P", "CNY")), account(2, 100, 1150, None), account(3, 7, 1057, ("P", "CNY"))]

    steps, _segments = chain_steps(entries)

    assert steps == {}


def test_a_long_value_shows_its_start_and_its_length():
    found = column_profile(region(_M, 1, {1: "摘要"}, [(2, {1: "X" * 60 + "01"})]), 1)

    assert found.text.endswith(f'高频值 "{"X" * 32}"…共62字×1。')
    assert not found.truncated


def test_a_long_list_drops_whole_items_says_how_many_and_cites_only_what_it_shows():
    rows = [(row, {1: f"取值{row:02d}" * 3, 2: "1", 3: str(row)}) for row in range(2, 42)]
    many = region(_M, 1, {1: "方向", 2: "金额", 3: "余额"}, rows,
                  outside=tuple((row, {1: f"户名{row}：某某某某某某某某某某某某"}) for row in range(-30, 0)),
                  steps={row: "up" for row in range(3, 42)}, chain=None, segments=1)

    for found, item in ((direction_balance(many, 1), "个取值未列）"), (declarations(many), "条未列）")):
        assert len(found.text) <= evidence_import.SHORT
        assert found.truncated and found.text.endswith(item) and "（已截断）" not in found.text

    shown = direction_balance(many, 1)
    listed = shown.text.count("未证")
    assert len(shown.cited) - 1 == listed
    assert shown.numbers["rest_up"] + sum(shown.numbers[f"value{index}_up"] for index in range(1, listed + 1)) == 39


def test_every_tool_keeps_within_its_limit_and_answers_the_same_bytes_twice():
    values = {column: [f"值{row}-{column}" * 6 for row in range(200)] for column in range(1, 7)}
    big = region(_M, 1, {column: f"表头{column}\n" * 3 for column in range(1, 7)},
                 [(row + 2, {column: values[column][row] for column in values}) for row in range(200)],
                 outside=tuple((1, {column: f"标签{column}：{values[column][0]}"}) for column in range(1, 7)),
                 steps={}, chain=None)
    for call in (lambda: column_profile(big, 2), lambda: compare_columns(big, 1, 2),
                 lambda: declarations(big), lambda: direction_balance(big, 5)):
        first, second = call(), call()
        assert first == second
        assert len(first.text) <= evidence_import.SHORT
        assert "\n" not in first.text


@pytest.mark.parametrize("call", [
    lambda: column_profile(_LEDGER, 7),
    lambda: column_profile(_LEDGER, True),
    lambda: compare_columns(_LEDGER, 5, 5),
    lambda: direction_balance(_LEDGER, 0),
])
def test_a_column_outside_the_region_is_refused(call):
    with pytest.raises(evidence_import.ArgumentError):
        call()


def test_tools_are_registered_with_their_limits_and_descriptions():
    assert {name: tool.limit for name, tool in evidence_import.TOOLS.items()} == {
        "column_profile": 300, "compare_columns": 300, "declarations": 300, "direction_balance": 300,
        "value_places": 300, "number_run": 300}
    assert evidence_import.DESCRIPTIONS.keys() == evidence_import.TOOLS.keys()


def test_schema_closes_each_column_key_to_the_question_candidates():
    assert evidence_import.schema("compare_columns", [6, 5, 5]) == {
        "type": "object", "properties": {"column": {"type": "integer", "enum": [5, 6]},
                                         "other": {"type": "integer", "enum": [5, 6]}},
        "required": ["column", "other"], "additionalProperties": False}
    assert evidence_import.schema("declarations", [])["properties"] == {}
    assert evidence_import.schema("compare_columns", [5]) is None


@pytest.mark.parametrize("name,target,columns,message", [
    ("column_profile", {"column": 9}, [5, 2], 'column 须是本题可查的列号之一：2、5。例：{"column": 2}'),
    ("column_profile", {"col": 2}, [5, 2], 'column_profile 参数只要 column，例：{"column": 2}。'),
    ("column_profile", {"column": "x"}, [5, 2], 'column 须是本题可查的列号之一：2、5。例：{"column": 2}'),
    ("compare_columns", {"column": 2, "other": 2}, [5, 2], "column 与 other 须是两个不同的列号，可选：2、5。"),
    ("compare_columns", {"column": 2}, [5, 2], 'compare_columns 参数只要 column、other，例：{"column": 2, "other": 5}。'),
    ("compare_columns", {"column": 2, "other": 5}, [2], "本题可查的列不足2列，不能用 compare_columns。"),
    ("declarations", {"column": 2}, [5, 2], "declarations 不带参数，传 {}。"),
    ("lookup", {}, [5, 2], "没有这个工具，可用：column_profile、compare_columns、declarations、direction_balance、value_places、number_run。"),
])
def test_a_wrong_call_gets_one_line_saying_what_to_send(name, target, columns, message):
    with pytest.raises(evidence_import.ArgumentError) as raised:
        evidence_import.check(name, target, columns)

    assert str(raised.value) == message


def test_check_returns_only_the_keys_the_tool_takes_and_reads_a_written_number():
    assert evidence_import.check("compare_columns", {"other": "2", "column": 5}, [2, 5]) == {"column": 5, "other": 2}


def test_run_checks_the_question_candidates_before_reading(monkeypatch):
    reads = []
    monkeypatch.setattr(evidence_import, "_read", lambda binding: reads.append(binding) or _LEDGER)

    with pytest.raises(evidence_import.ArgumentError):
        evidence_import.TOOLS["column_profile"].run({"columns": [5, 6]}, {"column": 2})
    assert reads == []
    assert evidence_import.TOOLS["compare_columns"].run({"columns": [5, 6]}, {"column": 6, "other": 5}) == \
        compare_columns(_LEDGER, 6, 5)


def test_a_binding_without_its_region_is_refused():
    with pytest.raises(ValueError):
        evidence_import.TOOLS["column_profile"].run({"case_id": 1}, {"column": 1})


def _binding(view, header=None):
    [stored] = db.q_raw("select case_id, sha256, request_json from import_sessions where import_id=?",
                        [view["import_id"]])
    manifest = json.loads(stored["request_json"])["_ready_evidence_v1"]
    entry = manifest["layout_members"][0]
    rows = entry["document"]["header_rows"]
    header = rows[0] if header is None else header
    last = min((row - 1 for row in rows if row > header), default=entry["scope"]["source_rows"])
    return {"case_id": stored["case_id"], "import_id": view["import_id"], "preview_revision": manifest["revision"],
            "source_sha256": stored["sha256"], "member_path": entry["scope"]["member_path"], "header_row": header,
            "region_last_row": last}


_ORIGINAL = ("户名：SYN甲,,,,,\n"
             "账号：SYN-001,,,,,\n"
             "交易时间,交易金额,标记,余额,对方账号,本方账号\n"
             "2026-01-01 10:00:00,100.00,J,1100.00,SYN-B,SYN-001\n"
             "2026-01-01 10:05:00,20.00,D,1080.00,SYN-C,SYN-001\n"
             "2026-01-01 10:07:00,3.00,D,1077.00,,SYN-001\n"
             "合计,123.00,,,,\n").encode()


def test_tools_read_the_bound_region_of_a_ready_preview_and_refuse_a_moved_preview(client, make_case):
    binding = _binding(preview(client, make_case("SYN evidence"), _ORIGINAL, filename="SYN-ledger.csv"))

    declared = evidence_import.TOOLS["declarations"].run(binding, {})
    marks = evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})
    profile = evidence_import.TOOLS["column_profile"].run(binding, {"column": 5})

    assert declared.text == "表外声明2条：第1行「户名：SYN甲」（无列相等）；第2行「账号：SYN-001」（列6相等3/3）。"
    assert marks.text == ("列3「标记」按余额链（已证2/3行，1段）：\"D\" 增0 减2 平0 未证0；"
                          "\"J\" 增0 减0 平0 未证1。")
    assert profile.numbers["rows"] == 3
    with pytest.raises(evidence.Unavailable):
        evidence_import.TOOLS["declarations"].run({**binding, "preview_revision": "0" * 64}, {})


def test_every_cached_tool_checks_retained_bytes_even_at_the_same_size(client, make_case, tmp_path):
    binding = _binding(preview(client, make_case(), _ORIGINAL))
    source = tmp_path / "data" / "uploads" / (binding["import_id"] + ".csv")
    assert source.read_bytes() == _ORIGINAL
    tools = [("column_profile", {"column": 3}), ("compare_columns", {"column": 2, "other": 3}),
             ("direction_balance", {"column": 3}), ("declarations", {})]
    before = [evidence_import.TOOLS[name].run(binding, args) for name, args in tools]
    source.write_bytes(_ORIGINAL.replace(b",J,", b",X,"))
    for name, args in tools:
        with pytest.raises(evidence.Unavailable, match="stale"):
            evidence_import.TOOLS[name].run(binding, args)
    source.write_bytes(_ORIGINAL)
    assert [evidence_import.TOOLS[name].run(binding, args) for name, args in tools] == before


def test_a_later_page_reads_the_sheet_head_not_the_previous_page(client, make_case):
    head = "交易时间,交易金额,备注,余额\n"
    page = "".join(f"2026-01-01 10:{minute:02d}:00,1.00,货款{minute},{100 + minute}.00\n" for minute in range(1, 5))
    original = ("户名：SYN甲,,,\n" + head + page + head
                + page.replace("10:", "11:").replace(",10", ",20")).encode()
    view = preview(client, make_case("SYN pages"), original, filename="SYN-pages.csv")
    [entry] = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])["_ready_evidence_v1"]["layout_members"]
    second = entry["document"]["header_rows"][1]

    found = evidence_import.TOOLS["declarations"].run(_binding(view, second), {})

    assert found.text == "表外声明1条：第1行（表首）「户名：SYN甲」（无列相等）。"


def test_a_failed_transaction_between_rows_does_not_break_the_chain(client, make_case):
    original = ("交易时间,交易金额,收付标志,余额,本方账号,交易状态\n"
                "2026-01-01 10:00:00,10.00,X,110.00,SYN-A,成功\n"
                "2026-01-01 10:01:00,5.00,X,105.00,SYN-A,成功\n"
                "2026-01-01 10:02:00,9.00,X,105.00,SYN-A,失败\n"
                "2026-01-01 10:03:00,7.00,X,112.00,SYN-A,成功\n").encode()
    binding = _binding(preview(client, make_case("SYN failed"), original, filename="SYN-failed.csv"))

    found = evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})

    assert found.numbers["segments"] == 1
    assert (found.numbers["value1_down"], found.numbers["value1_up"]) == (1, 1)


def test_rows_with_no_own_account_read_are_not_chained_across_accounts(client, make_case):
    original = ("交易时间,交易金额,标记,余额,对方账号,交易账户\n"
                "2026-01-01 10:00:00,50.00,J,1050.00,SYN-B,P\n"
                "2026-01-01 10:01:00,100.00,J,1100.00,SYN-C,Q\n"
                "2026-01-01 10:02:00,7.00,J,1057.00,SYN-D,P\n").encode()
    binding = _binding(preview(client, make_case("SYN accounts"), original, filename="SYN-accounts.csv"))

    found = evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})

    assert found.numbers["proven"] == 0
    assert "减1" not in found.text


def test_a_second_statement_in_one_sheet_reads_its_own_holder(client, make_case):
    head = "交易时间,交易金额,收付标志,余额,对方账号\n"
    original = ("户名：SYN甲,,,,\n账号：0000222233334444,,,,\n" + head
                + "2026-01-01 10:00:00,1.00,收,101.00,SYN-B\n2026-01-01 10:01:00,2.00,收,103.00,SYN-C\n"
                + "户名：SYN乙,,,,\n账号：0000555566667777,,,,\n" + head
                + "2026-01-02 10:00:00,3.00,收,203.00,SYN-D\n2026-01-02 10:01:00,4.00,收,207.00,SYN-E\n").encode()
    view = preview(client, make_case("SYN statements"), original, filename="SYN-statements.csv")
    [entry] = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])["_ready_evidence_v1"]["layout_members"]
    second = entry["document"]["header_rows"][1]

    found = evidence_import.TOOLS["declarations"].run(_binding(view, second), {})

    assert found.text.index("SYN乙") < found.text.index("SYN甲")
    assert "0000555566667777" in found.text and "（表首）「户名：SYN甲」" in found.text


def test_a_page_of_pending_rows_still_ends_where_its_transactions_end(client, make_case):
    head = "交易时间,交易金额,收付标志,余额,摘要\n"
    original = ("户名：SYN甲,,,,\n" + head
                + "2026-01-01 10:00:00,1.00,X,101.00,对方账号：0000999988887777\n"
                + "2026-01-01 10:01:00,2.00,X,103.00,附言：货款\n"
                + "户名：SYN乙,,,,\n" + head
                + "2026-01-02 10:00:00,3.00,X,203.00,\n").encode()
    view = preview(client, make_case("SYN pending pages"), original, filename="SYN-pending.csv")
    [entry] = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])["_ready_evidence_v1"]["layout_members"]
    second = entry["document"]["header_rows"][1]

    found = evidence_import.TOOLS["declarations"].run(_binding(view, second), {})

    assert "0000999988887777" not in found.text and "货款" not in found.text
    assert "「户名：SYN乙」" in found.text


def test_pending_rows_keep_their_time_so_a_balance_before_each_row_proves_nothing(client, make_case):
    original = ("交易时间,交易金额,收付标志,余额,本方账号\n"
                "2026-01-01 10:00:00,10.00,X,100.00,SYN-A\n"
                "2026-01-01 10:01:00,5.00,Y,110.00,SYN-A\n"
                "2026-01-01 10:02:00,20.00,X,105.00,SYN-A\n").encode()
    binding = _binding(preview(client, make_case("SYN before"), original, filename="SYN-before.csv"))

    found = evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})

    assert found.numbers["proven"] == 0


def _direction_proven(client, make_case, original, name):
    binding = _binding(preview(client, make_case(name), original, filename=f"{name}.csv"))
    return evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})


def test_offset_times_of_accepted_and_pending_rows_read_together(client, make_case):
    original = ("交易时间,交易金额,借贷标志,余额,本方账号\n"
                "2026-01-01T10:00:00+08:00,10.00,贷,110.00,SYN-A\n"
                "2026-01-01T10:01:00+08:00,5.00,X,105.00,SYN-A\n"
                "2026-01-01T10:02:00+08:00,20.00,贷,125.00,SYN-A\n").encode()

    found = _direction_proven(client, make_case, original, "SYN-offset")

    assert found.text == ("列3「借贷标志」按余额链（已证2/3行，1段）：\"贷\" 增1 减0 平0 未证1；"
                          "\"X\" 增0 减1 平0 未证0。")


@pytest.mark.parametrize("original", [
    ("交易日期,交易时刻,收付标志,交易金额,余额,本方账号\n"
     "2026-01-01,10:00:00,X,10.00,100.00,SYN-A\n"
     "2026-01-01,10:01:00,Y,5.00,110.00,SYN-A\n"
     "2026-01-01,10:02:00,X,20.00,105.00,SYN-A\n"),
    ("交易时间,交易金额,收付标志,余额,本方账号\n"
     "13/01/2026 10:00:00,10.00,X,100.00,SYN-A\n"
     "13/01/2026 10:01:00,5.00,Y,110.00,SYN-A\n"
     "13/01/2026 10:02:00,20.00,X,105.00,SYN-A\n"),
    ("交易日期,交易时刻,收付标志,交易金额,余额,本方账号\n"
     "20260101100000,10:02:00,X,10.00,100.00,SYN-A\n"
     "20260101100100,10:01:00,Y,5.00,110.00,SYN-A\n"
     "20260101100200,10:00:00,X,20.00,105.00,SYN-A\n"),
])
def test_a_balance_before_each_timed_row_is_not_proven_the_wrong_way(client, make_case, original):
    # Times to the second, read for sure or not at all; a date-only ledger keeps
    # the chain's day-only reading (balance_chain.clock), which may still order a day's rows either way.
    found = _direction_proven(client, make_case, original.encode(), "SYN-split")

    assert found.numbers["proven"] == 0, found.text


def test_a_date_beside_a_clock_is_one_time_and_proves_a_balance_after_each_row(client, make_case):
    original = ("交易日期,交易时刻,收付标志,交易金额,余额,本方账号\n"
                "2026-01-01,10:00:00,X,10.00,110.00,SYN-A\n"
                "2026-01-01,10:01:00,Y,5.00,105.00,SYN-A\n"
                "2026-01-01,10:02:00,X,20.00,125.00,SYN-A\n").encode()
    binding = _binding(preview(client, make_case("SYN split after"), original, filename="SYN-after.csv"))

    found = evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})

    assert found.text == ("列3「收付标志」按余额链（已证2/3行，1段）：\"X\" 增1 减0 平0 未证1；"
                          "\"Y\" 增0 减1 平0 未证0。")


def test_a_dated_ledger_with_the_balance_before_each_row_is_not_proven_against_its_written_direction(
        client, make_case):
    original = ("交易日期,交易金额,借贷标志,余额,本方账号,对方账号\n"
                "2026-01-01,10.00,贷,100.00,SYN-A,SYN-B\n"
                "2026-01-01,5.00,借,110.00,SYN-A,SYN-B\n"
                "2026-01-01,20.00,贷,105.00,SYN-A,SYN-B\n"
                "2026-01-01,7.00,借,125.00,SYN-A,SYN-B\n").encode()

    found = _direction_proven(client, make_case, original, "SYN-dated")

    assert (found.numbers["proven"], found.numbers["conflict"], found.numbers["timed"]) == (0, 3, 0)


def test_unread_flags_in_a_dated_segment_against_its_written_direction_are_not_proven(client, make_case):
    original = ("交易日期,交易金额,借贷标志,余额,本方账号,对方账号\n"
                "2026-01-01,10.00,贷,100.00,SYN-A,SYN-B\n"
                "2026-01-01,5.00,X,110.00,SYN-A,SYN-B\n"
                "2026-01-01,20.00,贷,105.00,SYN-A,SYN-B\n"
                "2026-01-01,7.00,X,125.00,SYN-A,SYN-B\n"
                "2026-01-01,3.00,贷,118.00,SYN-A,SYN-B\n").encode()

    found = _direction_proven(client, make_case, original, "SYN-dated-unread")

    assert found.numbers["proven"] == 0, found.text
    x = next(index for index in range(1, found.numbers["values"] + 1)
             if found.numbers.get(f"value{index}_unproven") == 2 and found.numbers.get(f"value{index}_conflict") == 0)
    assert (found.numbers[f"value{x}_up"], found.numbers[f"value{x}_down"]) == (0, 0)
    assert "未按时刻定序，不计" in found.text


def test_rows_at_one_time_of_day_against_their_written_direction_are_not_proven(client, make_case):
    original = ("交易时间,交易金额,借贷标志,余额,本方账号,对方账号\n"
                + "".join(f"2026-01-01 10:00:00,{amount},{flag},{balance},SYN-A,SYN-B\n" for amount, flag, balance in
                          [("10.00", "贷", "100.00"), ("5.00", "X", "110.00"), ("20.00", "贷", "105.00"),
                           ("7.00", "X", "125.00"), ("3.00", "贷", "118.00")])).encode()

    found = _direction_proven(client, make_case, original, "SYN-one-time")

    assert (found.numbers["proven"], found.numbers["timed"], found.numbers["doubted"]) == (0, 0, 2), found.text


def test_an_unreadable_original_an_oversized_region_and_a_moved_region_are_unavailable(client, make_case, monkeypatch):
    binding = _binding(preview(client, make_case("SYN limits"), _ORIGINAL, filename="SYN-limits.csv"))
    tool = evidence_import.TOOLS["declarations"]
    evidence_import._CACHE.clear()

    with pytest.raises(evidence.Unavailable, match="stale"):
        tool.run({**binding, "region_last_row": binding["region_last_row"] + 1}, {})
    with monkeypatch.context() as patch:
        patch.setattr(evidence_import, "MAX_CELLS", 5)
        with pytest.raises(evidence.Unavailable, match="outside_limits"):
            tool.run(binding, {})

    def broken(*args, **kwargs):
        raise import_originals.ET.ParseError("synthetic")
        yield
    with monkeypatch.context() as patch:
        patch.setattr(import_originals, "iter_region_rows", broken)
        with pytest.raises(evidence.Unavailable, match="source_unreadable"):
            tool.run(binding, {})

    first = tool.run(binding, {})
    evidence_import._CACHE.clear()
    assert tool.run(binding, {}) == first


def test_each_tool_carries_its_description_and_an_open_target_schema_that_schema_closes():
    for name, tool in evidence_import.TOOLS.items():
        closed = evidence_import.schema(name, [1, 2, 3])
        assert tool.limit == evidence_import.SHORT and tool.description == evidence_import.DESCRIPTIONS[name]
        assert tool.target_schema["required"] == closed["required"]
        assert set(tool.target_schema["properties"]) == set(closed["properties"])
        assert tool.target_schema["additionalProperties"] is False


def test_numbers_leave_out_what_is_not_there():
    found = compare_columns(region(_M, 3, {1: "甲", 2: "乙"}, [(4, {1: "1", 2: "1"})]), 1, 2)

    assert "first_differ_row" not in found.numbers and found.numbers["differ_rows"] == 0
    assert all(value is not None for value in found.numbers.values())
