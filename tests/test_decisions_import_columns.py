"""First answers on which original column carries a field the rules left open."""
from dataclasses import replace
import json

import pytest

from app.services.decisions import import_columns
from app.services.decisions.import_columns import Column
from app.services.decisions.queue import OVER_BUDGET
from app.services.desktop_model_trial import Choice, ProviderError


def _columns():
    return [
        Column(1, " SYN-记账流水 ", ("SYN-A1", " SYN-A2 ", "SYN-A3", "SYN-A4"), None),
        Column(2, "核算账号", ("0000111122223333", "0000111122223333", "0000111122223333", "0000111122223333"), None),
        Column(3, "交易金额", ("100.00", "50.00", "7.25", "9.00"), "amount"),
        Column(4, "   ", ("x", "y", "z", "w"), None),
        Column(5, "对手户名", ("合成乙", None, "", "合成丁"), None),
    ]


class Models:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def single_choice(self, tag, material, question, options):
        self.calls.append((tag, material, question, dict(options)))
        answer = self.answers[tag]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_material_is_the_measured_text_for_every_headed_column():
    material = import_columns.material("self_account", _columns())

    assert material.text.splitlines() == [
        "只依据当前原表的表头和样值判断各列用途。依据不足时选NONE。",
        '[C1] 列1 表头 SYN-记账流水 样值 ["SYN-A1", "SYN-A2", "SYN-A3"]',
        '[C2] 列2 表头 核算账号 样值 ["0000111122223333", "0000111122223333", "0000111122223333"]',
        '[C3] 列3 表头 交易金额 样值 ["100.00", "50.00", "7.25"]',
        '[C5] 列5 表头 对手户名 样值 ["合成乙", "", ""]',
    ]
    assert material.question == "哪一列是流水所属的本方账号或卡号？"
    assert material.options == {"C1": "[C1] SYN-记账流水", "C2": "[C2] 核算账号", "C3": "[C3] 交易金额",
                                "C5": "[C5] 对手户名", "NONE": "没有足够依据确定是哪一列"}
    assert material.counts == {"columns_total": 5, "columns_sent": 4, "sample_rows": 3, "values_truncated": 0,
                               "headings_truncated": 0}
    # Text, question, options, version and open columns: any change to the measured input moves this.
    assert material.sha256 == "d1546a92b22ddd7b0789356a528ace8e39dfe23028d227436b04d1e29756ec07"


@pytest.mark.parametrize("field,question", [
    ("direction", "哪一列是每笔流水的收支或借贷方向标志？"),
    ("self_account", "哪一列是流水所属的本方账号或卡号？"),
    ("counter_account", "哪一列是每笔流水的对方账号或卡号？"),
    ("self_name", "哪一列是流水所属的本方户名？"),
    ("counter_name", "哪一列是每笔流水的对方户名？"),
])
def test_each_field_has_its_measured_question(field, question):
    assert import_columns.material(field, _columns()).question == question
    assert import_columns.FIELDS == ("direction", "self_account", "counter_account", "self_name", "counter_name")


def test_material_escapes_cell_text_and_counts_what_it_cuts():
    columns = [Column(1, "备" * 50, ('他说"好"\n第二行', "y" * 41, "z"), None),
               Column(2, "对方账号", ("1", "2", "3"), None)]

    material = import_columns.material("counter_account", columns)

    line = material.text.splitlines()[1]
    assert line.startswith("[C1] 列1 表头 " + "备" * 40 + " 样值 ")
    assert json.loads(line.split(" 样值 ", 1)[1]) == ['他说"好"\n第二行', "y" * 40, "z"]
    assert len(material.text.splitlines()) == 3
    assert material.counts["headings_truncated"] == 1 and material.counts["values_truncated"] == 1


def test_what_was_asked_changes_with_a_cell_the_field_or_the_open_columns():
    first = import_columns.material("self_name", _columns())
    changed = _columns()
    changed[4] = Column(5, "对手户名", ("合成丙", None, "", "合成丁"), None)
    decided = _columns()
    decided[1] = decided[1]._replace(decided="self_account")

    assert import_columns.material("self_name", changed).sha256 != first.sha256
    assert import_columns.material("counter_name", _columns()).sha256 != first.sha256
    later = import_columns.material("self_name", decided)
    assert later.text == first.text and later.sha256 != first.sha256


def test_a_region_too_wide_fully_decided_or_with_a_broken_heading_is_not_asked():
    blank = [Column(200, " ", ("a",), None)]
    assert import_columns.material("self_account", [Column(i, f"栏{i}", (), None) for i in range(1, 129)] + blank).counts[
        "columns_sent"] == 128
    assert import_columns.material("self_account", [Column(i, f"栏{i}", (), None) for i in range(1, 130)]) == "too_many_columns"
    decided = [Column(1, "交易时间", ("t",), "trade_time"), Column(2, "交易金额", ("1",), "amount"),
               Column(3, "", ("1",), None)]
    assert import_columns.material("self_account", decided) == "no_open_columns"
    assert import_columns.material("self_account", [Column(1, "账号", ("1",), None)]).options == {
        "C1": "[C1] 账号", "NONE": "没有足够依据确定是哪一列"}
    for heading in ("对方\n账号", "对方\t账号", "对方\r账号"):
        assert import_columns.material("counter_account", [Column(1, heading, ("1",), None)]) == "heading_not_single_line"
    with pytest.raises(ValueError):
        import_columns.material("amount", _columns())


def test_only_material_no_larger_than_the_largest_measured_one_is_asked():
    def region(value):
        return [Column(i, f"栏目{i:03d}", (value, value, value), None) for i in range(1, 51)]

    def size(asked):
        return len(asked.text) + len(asked.question) + sum(len(k) + len(v) for k, v in asked.options.items())

    fits = import_columns.material("self_account", region("v" * 24))
    assert size(fits) <= import_columns.MAX_MATERIAL_CHARS == 6700
    assert import_columns.material("self_account", region("v" * 40)) == OVER_BUDGET


def test_every_reason_this_module_returns_is_registered():
    returned = {
        import_columns.material("self_account", [Column(i, f"栏{i}", (), None) for i in range(1, 130)]),
        import_columns.material("self_account", [Column(1, "交易时间", ("t",), "trade_time")]),
        import_columns.material("self_account", [Column(1, "账\n号", ("1",), None)]),
        import_columns.refusal(import_columns.material("self_account", _columns()),
                               import_columns.answer(Models({"d1-2b": Choice("C3", 0.9), "d3-nano": Choice("C3", 0.9)}),
                                                     import_columns.material("self_account", _columns()))),
    }
    assert returned == import_columns.REASONS


@pytest.mark.parametrize("confidence,passed", [(0.75, True), (0.7499, False)])
def test_both_first_answers_at_the_gate_name_the_column(confidence, passed):
    models = Models({"d1-2b": Choice("C2", 0.91), "d3-nano": Choice("C2", confidence)})
    material = import_columns.material("self_account", _columns())

    decision = import_columns.answer(models, material)

    assert decision.gate.passed is passed
    assert decision.payload == ({"field": "self_account", "column": 2} if passed else None)
    assert decision.material_sha256 == material.sha256 and decision.counts == material.counts
    assert import_columns.refusal(material, decision) is None
    assert [call[0] for call in models.calls] == ["d1-2b", "d3-nano"]
    assert all(call[1:] == (material.text, material.question, material.options) for call in models.calls)


@pytest.mark.parametrize("second,reason", [
    (Choice("C5", 0.99), "first_disagree"),
    (Choice("C2", None), "confidence_invalid"),
])
def test_a_result_short_of_the_gate_names_no_column(second, reason):
    models = Models({"d1-2b": Choice("C2", 0.99), "d3-nano": second})

    decision = import_columns.answer(models, import_columns.material("self_account", _columns()))

    assert not decision.gate.passed and decision.gate.reason == reason and decision.payload is None


def test_two_answers_of_no_such_column_stay_undecided():
    models = Models({"d1-2b": Choice("NONE", 0.99), "d3-nano": Choice("NONE", 0.99)})

    decision = import_columns.answer(models, import_columns.material("direction", _columns()))

    assert decision.gate.reason == "first_abstained" and decision.payload is None


def test_a_column_the_rules_already_use_is_refused_with_its_gate_kept():
    models = Models({"d1-2b": Choice("C3", 0.99), "d3-nano": Choice("C3", 0.99)})
    material = import_columns.material("self_account", _columns())

    decision = import_columns.answer(models, material)

    assert decision.gate.passed and decision.payload == {"field": "self_account", "column": 3}
    assert import_columns.refusal(material, decision) == "column_already_decided"


def test_a_model_failure_reaches_the_caller():
    models = Models({"d1-2b": Choice("C2", 0.99), "d3-nano": ProviderError("model transport or response failed")})

    with pytest.raises(ProviderError):
        import_columns.answer(models, import_columns.material("self_account", _columns()))


def test_column_question_keeps_original_values_positions_and_the_single_target():
    columns = [
        Column(1, "交易金额", ("10.0500", "", None), "amount"),
        Column(2, " 原\n列 ", (" 00001 ", None, ""), None),
        Column(3, " 原\n列 ", ("0" * 60, "  ", "17"), None),
    ]

    def ask(number, rows=(8, 10, 13)):
        return import_columns.column_material(number, columns, ("direction", "counter_account"),
                                              header_row=7, sample_rows=rows)

    packet = ask(2)
    assert '已定 R7C1表头="交易金额" 样值 R8C1="10.0500" R10C1="" R13C1=null' in packet.text
    assert '待判 R7C2表头=" 原\\n列 " 样值 R8C2=" 00001 " R10C2=null R13C2=""' in packet.text
    assert 'R8C3="' + "0" * 60 + '" R10C3="  "' in packet.text
    assert packet.column == 2 and packet.open_columns == {2, 3}
    assert set(packet.options) == {"direction", "counter_account", "NEW", "NONE"}
    assert ask(1) == "column_already_decided"
    assert ask(3).sha256 != packet.sha256 != ask(2, (8, 9, 13)).sha256
    with pytest.raises(ValueError):
        ask(2, (8, 9))
    with pytest.raises(ValueError):
        ask(2, (7, 9, 11))
    provider = Models({"d1-2b": Choice("counter_account", 0.81), "d3-nano": Choice("counter_account", 0.98)})
    decision = import_columns.answer(provider, packet)
    assert decision.payload == {"field": "counter_account", "column": 2}
    other = replace(decision, payload={"field": "counter_account", "column": 3})
    assert import_columns.refusal(packet, other) == "column_already_decided"
    assert [call[0] for call in provider.calls] == ["d1-2b", "d3-nano"]
    assert all(call[1:] == (packet.text, packet.question, packet.options) for call in provider.calls)
    assert decision.first["d1-2b"].confidence == 0.81 and decision.first["d3-nano"].confidence == 0.98


def test_a_wide_source_can_drop_context_but_never_a_target_or_part_of_a_value():
    # Figures of sixty digits fill the budget; a cell with words is shown only in the asked column.
    wide = 70
    columns = [Column(n, f"原列{n}", ("9" * 60, f"原文{n}", None), None) for n in range(1, wide + 1)]

    def ask(n):
        return import_columns.column_material(n, columns, ("direction",), header_row=4, sample_rows=[5, 6, 7])

    for n in (1, 35, wide):
        asked = ask(n)
        assert 1 <= asked.counts["columns_sent"] < asked.counts["columns_total"] == wide
        assert asked.counts["columns_omitted"] == wide - asked.counts["columns_sent"]
        assert asked.open_columns == asked.shown_columns < asked.review_columns == set(range(1, wide + 1))
        assert asked.counts["review_columns_omitted"] == wide - len(asked.shown_columns)
        assert f'待判 R4C{n}表头="原列{n}" 样值 R5C{n}="' + "9" * 60 + '"' in asked.text
        assert f'R6C{n}="原文{n}"' in asked.text and asked.text.count('="原文') == 1
        assert len(asked.text + asked.question) + sum(len(k + v) for k, v in asked.options.items()) <= 6700
    # A heading is quoted whole: one too long for the budget drops its column, and as the target ends the question.
    columns[-1] = Column(wide, "过长" * 3500, ("1", "", None), None)
    assert ask(wide) == OVER_BUDGET
    assert "过长" not in ask(wide - 1).text
    # The asked column's own text is quoted whole as well; beside another question it is one marker.
    columns[-1] = Column(wide, f"原列{wide}", ("单" * 7000, "", None), None)
    assert ask(wide) == OVER_BUDGET and f'"原列{wide}"' in ask(wide - 1).text and "单单" not in ask(wide - 1).text
