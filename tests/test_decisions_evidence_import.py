"""Read-only evidence tools of the import review steps on synthetic originals (2+1)."""
import pytest

from app.services.decisions import evidence, evidence_import
from app.services.decisions.evidence_import import (
    Region, column_profile, compare_columns, declarations, direction_balance)

_M = "SYN/ledger.csv"
_HEADINGS = {1: "交易时间", 2: "借贷标志", 3: "交易金额", 4: "余额", 5: "对方账号", 6: "查询账号"}
_DECIDED = {1: "trade_time", 3: "amount", 4: "balance"}


def _rows(*rows, start=4):
    return tuple((number, dict(zip(range(1, 7), row))) for number, row in enumerate(rows, start))


_LEDGER = Region(_M, 3, _HEADINGS, _rows(
    ("T1", "贷", "100.00", "100.00", "6222020200112233445", "001"),
    ("T2", "借", "30", "70.00", "6222020200112233445", "001"),
    ("T3", "借", "1,000.00", "-930", " 0012 ", "０01"),
    ("T4", "", "5", "-925", None, "001"),
), ((1, {1: "户名：甲方 账号：001"}), (2, {1: "币种:", 3: "人民币"}), (9, {2: "打印时间：2026-01-01 10:00:00"})),
    _DECIDED)


def test_column_profile_counts_the_whole_column_and_shows_whole_values():
    found = column_profile(_LEDGER, 5)

    assert found.text == ("列5「对方账号」共4行：非空3，纯数字3（19位2、4位1），不同值2，15至19位校验位合格0/2；"
                          "高频值 \"6222020200112233445\"×2、\" 0012 \"×1。")
    assert found.numbers == {"rows": 4, "nonempty": 3, "digits_only": 3, "distinct": 2, "card_length": 2,
                             "card_check_ok": 0, "length_4": 1, "length_19": 2}
    assert found.cited == ((_M, 3, 5), (_M, 4, 5), (_M, 6, 5))
    assert not found.truncated


def test_column_profile_counts_a_valid_card_check_digit():
    region = Region(_M, 1, {1: "卡号"}, ((2, {1: "4111111111111111"}), (3, {1: "4111111111111112"})))

    assert column_profile(region, 1).numbers["card_check_ok"] == 1


def test_compare_columns_separates_same_format_only_one_sided_and_different_rows():
    found = compare_columns(_LEDGER, 6, 5)

    assert found.text == ("列6「查询账号」对列5「对方账号」共4行：相同0，不同3，仅列6有值1，仅列5有值0，都空0；"
                          "首个不同在第4行。")
    assert found.numbers["first_differ_row"] == 4
    assert found.cited == ((_M, 3, 6), (_M, 3, 5), (_M, 4, 6), (_M, 4, 5))


def test_compare_columns_counts_width_and_blank_differences_as_same_and_says_so():
    region = Region(_M, 1, {1: "本方账号", 2: "查询账号"},
                    ((2, {1: "001", 2: "０01"}), (3, {1: "001", 2: "001"}), (4, {1: "", 2: "001"})))

    found = compare_columns(region, 1, 2)

    assert found.text == ("列1「本方账号」对列2「查询账号」共3行：相同2（其中仅空格或全半角不同1），不同0，"
                          "仅列1有值0，仅列2有值1，都空0。")
    assert found.numbers["first_differ_row"] == 0
    assert found.cited == ((_M, 1, 1), (_M, 1, 2))


def test_declarations_read_label_value_cells_and_label_then_value_cells_and_match_columns():
    found = declarations(_LEDGER)

    assert found.text == ("表外声明4条：第1行「户名：甲方」（无列相等）；第1行「账号：001」（列6相等4/4）；"
                          "第2行「币种:人民币」（无列相等）；第9行「打印时间：2026-01-01」（无列相等）。")
    assert found.numbers == {"declared": 4, "rows": 4, "item1_best_equal": 0, "item2_best_equal": 4,
                             "item3_best_equal": 0, "item4_best_equal": 0}
    assert found.cited == ((_M, 1, 1), (_M, 1, 1), (_M, 2, 1), (_M, 9, 2))


def test_declarations_say_when_there_are_none():
    found = declarations(_LEDGER._replace(outside=()))

    assert found == evidence.Finding("表头以上与表尾没有“标签：值”形式的声明。", {"declared": 0, "rows": 4}, (), False)


def test_direction_balance_counts_balance_steps_per_value_oldest_first():
    found = direction_balance(_LEDGER, 2)

    assert found.text == ("列2「借贷标志」按余额（正序，已证3/4行）：\"借\" 增0 减2 平0 未证0；"
                          "\"贷\" 增0 减0 平0 未证1；空 增1 减0 平0 未证0。")
    assert found.numbers["order"] == "正序" and found.numbers["proven"] == 3
    assert found.cited[:3] == ((_M, 3, 2), (_M, 3, 3), (_M, 3, 4))


def test_direction_balance_reads_a_newest_first_ledger_backwards():
    rows = tuple(reversed([cells for _number, cells in _LEDGER.rows]))
    region = _LEDGER._replace(rows=tuple(enumerate(rows, 4)))

    found = direction_balance(region, 2)

    assert found.numbers["order"] == "倒序"
    # 借 twice, then the blank (row 4) before 贷 (row 7); the oldest row has no older neighbour.
    assert (found.numbers["value1_down"], found.numbers["value2_up"], found.numbers["value3_unproven"]) == (2, 1, 1)


def test_direction_balance_leaves_every_row_unproven_when_the_order_is_a_tie():
    region = Region(_M, 1, {1: "方向", 2: "金额", 3: "余额"},
                    ((2, {1: "进", 2: "5", 3: "10"}), (3, {1: "出", 2: "5", 3: "5"})), (), {2: "amount", 3: "balance"})

    found = direction_balance(region, 1)

    assert found.numbers["order"] == "次序不明" and found.numbers["proven"] == 0


def test_direction_balance_needs_the_single_amount_and_balance_columns_of_the_rules():
    found = direction_balance(_LEDGER._replace(decided={3: "amount"}), 2)

    assert found.text == "规则未唯一认定金额列与余额列，无法按余额计数。"
    assert found.numbers == {"rows": 4, "proven": 0}


def test_a_long_value_shows_its_start_and_its_length():
    region = Region(_M, 1, {1: "摘要"}, ((2, {1: "X" * 60 + "01"}),))

    found = column_profile(region, 1)

    assert found.text.endswith(f'高频值 "{"X" * 32}"…共62字×1。')
    assert not found.truncated


def test_a_long_list_drops_whole_items_says_how_many_and_cites_only_what_it_shows():
    region = Region(_M, 1, {1: "方向", 2: "金额", 3: "余额"},
                    tuple((row, {1: f"取值{row:02d}" * 3, 2: "1", 3: str(row)}) for row in range(2, 42)),
                    tuple((row, {1: f"户名{row}：某某某某某某某某某某某某"}) for row in range(-30, 0)),
                    {2: "amount", 3: "balance"})

    for found, item in ((direction_balance(region, 1), "个取值未列）"), (declarations(region), "条未列）")):
        assert len(found.text) <= evidence_import.SHORT
        assert found.truncated and found.text.endswith(item + "。") is False and item in found.text
        assert "（已截断）" not in found.text

    shown = direction_balance(region, 1)
    assert len(shown.cited) - 3 == shown.text.count("未证")


def test_every_tool_keeps_within_its_limit_and_answers_the_same_bytes_twice():
    values = {column: [f"值{row}-{column}" * 6 for row in range(200)] for column in range(1, 7)}
    region = Region(_M, 1, {column: f"表头{column}" * 3 for column in range(1, 7)},
                    tuple((row + 2, {column: values[column][row] for column in values}) for row in range(200)),
                    tuple((1, {column: f"标签{column}：{values[column][0]}"}) for column in range(1, 7)),
                    {3: "amount", 4: "balance"})
    for call in (lambda: column_profile(region, 2), lambda: compare_columns(region, 1, 2),
                 lambda: declarations(region), lambda: direction_balance(region, 5)):
        first, second = call(), call()
        assert first == second
        assert len(first.text) <= evidence_import.SHORT


@pytest.mark.parametrize("call", [
    lambda: column_profile(_LEDGER, 7),
    lambda: column_profile(_LEDGER, True),
    lambda: compare_columns(_LEDGER, 5, 5),
    lambda: direction_balance(_LEDGER, 0),
])
def test_a_column_outside_the_region_is_refused(call):
    with pytest.raises(ValueError):
        call()


def test_tools_are_registered_with_their_limits():
    assert {name: tool.limit for name, tool in evidence_import.TOOLS.items()} == {
        "column_profile": 300, "compare_columns": 300, "declarations": 300, "direction_balance": 300}


def test_render_cuts_and_marks():
    assert evidence.render("一二三四五六七八九十", 8) == ("一二三（已截断）", True)
    assert evidence.render("一二", 8) == ("一二", False)


def test_schema_closes_each_column_key_to_the_question_candidates():
    assert evidence_import.schema("compare_columns", [6, 5, 5]) == {
        "type": "object", "properties": {"column": {"type": "integer", "enum": [5, 6]},
                                         "other": {"type": "integer", "enum": [5, 6]}},
        "required": ["column", "other"], "additionalProperties": False}
    assert evidence_import.schema("declarations", [5])["properties"] == {}


@pytest.mark.parametrize("name,target,message", [
    ("column_profile", {"column": 9}, 'column 须是本题可查的列号之一：2、5。例：{"column": 2}'),
    ("column_profile", {"col": 2}, 'column_profile 参数只要 column，例：{"column": 2}。'),
    ("column_profile", {"column": "2"}, 'column 须是本题可查的列号之一：2、5。例：{"column": 2}'),
    ("compare_columns", {"column": 2, "other": 2}, "column 与 other 须是两个不同的列号，可选：2、5。"),
    ("declarations", {"column": 2}, "declarations 不带参数，传 {}。"),
    ("lookup", {}, "没有工具 lookup；可用：column_profile、compare_columns、declarations、direction_balance。"),
])
def test_a_wrong_call_gets_one_line_saying_what_to_send(name, target, message):
    with pytest.raises(evidence_import.ArgumentError) as raised:
        evidence_import.check(name, target, [5, 2])

    assert str(raised.value) == message


def test_check_returns_only_the_keys_the_tool_takes():
    assert evidence_import.check("compare_columns", {"other": 2, "column": 5}, [2, 5]) == {"column": 5, "other": 2}


def test_run_reads_the_bound_region_and_answers_through_the_same_functions(monkeypatch):
    monkeypatch.setattr(evidence_import, "_read", lambda binding: _LEDGER)

    assert evidence_import.TOOLS["compare_columns"].run({}, {"column": 6, "other": 5}) == compare_columns(_LEDGER, 6, 5)
    assert evidence_import.TOOLS["declarations"].run({}, {}) == declarations(_LEDGER)


def test_split_region_keeps_statement_rows_and_footers_outside_the_data_rows():
    read = [(1, {1: "户名：甲方"}), (2, {1: "交易时间", 2: "交易金额", 3: None}),
            (3, {1: "T1", 2: "1.00"}), (4, {1: "T2", 2: "2.00", 4: "x"}), (5, {1: "合计", 2: ""}),
            (6, {1: "打印人：乙"})]

    region = evidence_import.split_region(_M, 2, read, {2: "amount"})

    assert region.headings == {1: "交易时间", 2: "交易金额", 3: "", 4: ""}
    assert [row for row, _cells in region.rows] == [3, 4]
    assert [row for row, _cells in region.outside] == [1, 5, 6]
    assert [row for row, _cells in evidence_import.split_region(_M, 2, read, {}).rows] == [3, 4, 5, 6]


def test_a_binding_without_its_region_is_refused():
    with pytest.raises(ValueError):
        evidence_import.TOOLS["column_profile"].run({"case_id": 1}, {"column": 1})


_ORIGINAL = ("户名：SYN甲,,,,\n"
             "账号：SYN-001,,,,\n"
             "交易时间,交易金额,标记,余额,对方账号\n"
             "2026-01-01 10:00:00,100.00,J,1100.00,SYN-B\n"
             "2026-01-01 10:05:00,20.00,D,1080.00,SYN-C\n"
             "2026-01-01 10:07:00,3.00,D,1077.00,\n"
             "合计,123.00,,,\n").encode()


def test_tools_read_the_bound_region_of_a_ready_preview_whole_and_refuse_a_moved_preview(client, make_case):
    from app import import_originals

    if not hasattr(import_originals, "iter_region_rows"):
        pytest.skip("the rules' whole-region reader (I1) is not on this branch yet")
    from test_automatic_table_import import preview

    view = preview(client, make_case("SYN evidence"), _ORIGINAL, filename="SYN-ledger.csv")
    [stored] = __import__("app.db", fromlist=["q_raw"]).q_raw(
        "select case_id, sha256, request_json from import_sessions where import_id=?", [view["import_id"]])
    manifest = __import__("json").loads(stored["request_json"])["_ready_evidence_v1"]
    [entry] = manifest["layout_members"]
    header = entry["document"]["header_rows"][0]
    binding = {"case_id": stored["case_id"], "import_id": view["import_id"], "preview_revision": manifest["revision"],
               "source_sha256": stored["sha256"], "member_path": entry["scope"]["member_path"], "header_row": header,
               "region_last_row": entry["scope"]["source_rows"]}

    declared = evidence_import.TOOLS["declarations"].run(binding, {})
    marks = evidence_import.TOOLS["direction_balance"].run(binding, {"column": 3})

    assert declared.text.startswith("表外声明2条：第1行「户名：SYN甲」") and "第2行「账号：SYN-001」" in declared.text
    assert marks.text == "列3「标记」按余额（正序，已证2/4行）：\"D\" 增0 减2 平0 未证0；\"J\" 增0 减0 平0 未证1；空 增0 减0 平0 未证1。"
    with pytest.raises(evidence.Unavailable):
        evidence_import.TOOLS["declarations"].run({**binding, "preview_revision": "0" * 64}, {})
