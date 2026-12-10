"""First answers on which original column carries a field the rules left open."""
import json

import pytest

from app.services.decisions import import_columns
from app.services.decisions.import_columns import Column
from app.services.desktop_model_trial import Choice


def _columns():
    return [
        Column(1, "SYN-记账流水", ("SYN-A1", "SYN-A2", "SYN-A3"), None),
        Column(2, "核算账号", ("0000111122223333", "0000111122223333", "0000111122223333"), None),
        Column(3, "交易金额", ("100.00", "50.00", "7.25"), "amount"),
        Column(4, "", ("x", "y", "z"), None),
        Column(5, "对手户名", ("合成乙", None, ""), None),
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


def test_material_shows_every_headed_column_once_with_its_values():
    material = import_columns.material("self_account", _columns())

    assert material.text.splitlines() == [
        "只依据当前原表的表头和样值判断各列用途。依据不足时选NONE。",
        '[C1] 列1 表头 SYN-记账流水 样值 ["SYN-A1", "SYN-A2", "SYN-A3"]',
        '[C2] 列2 表头 核算账号 样值 ["0000111122223333", "0000111122223333", "0000111122223333"]',
        '[C3] 列3 表头 交易金额 样值 ["100.00", "50.00", "7.25"]',
        '[C5] 列5 表头 对手户名 样值 ["合成乙", "", ""]',
    ]
    assert material.question == "哪一列是流水所属的本方账号或卡号？"
    assert list(material.options) == ["C1", "C2", "C3", "C5", "NONE"]
    assert material.options["C2"] == "[C2] 核算账号"
    assert material.counts == {"columns_total": 5, "columns_sent": 4, "sample_rows": 3, "values_truncated": 0,
                               "headings_truncated": 0}
    assert len(material.sha256) == 64


def test_material_escapes_cell_text_and_counts_what_it_cuts():
    columns = [Column(1, "备" * 50, ('他说"好"\n第二行', "y" * 41, "z"), None),
               Column(2, "对方账号", ("1", "2", "3"), None)]

    material = import_columns.material("counter_account", columns)

    line = material.text.splitlines()[1]
    assert line.startswith("[C1] 列1 表头 " + "备" * 40 + " 样值 ")
    assert json.loads(line.split(" 样值 ", 1)[1]) == ['他说"好"\n第二行', "y" * 40, "z"]
    assert "\n第二行" not in material.text
    assert material.counts["headings_truncated"] == 1 and material.counts["values_truncated"] == 1


def test_one_cell_changes_the_material_digest():
    first = import_columns.material("self_name", _columns())
    changed = _columns()
    changed[4] = Column(5, "对手户名", ("合成丙", None, ""), None)

    assert import_columns.material("self_name", changed).sha256 != first.sha256
    assert import_columns.material("counter_name", _columns()).sha256 != first.sha256


def test_a_region_too_wide_too_long_or_fully_decided_is_not_asked(monkeypatch):
    wide = [Column(i, f"栏{i}", ("a",), None) for i in range(1, 130)]
    assert import_columns.material("self_account", wide) == "too_many_columns"
    decided = [Column(1, "交易时间", ("t",), "trade_time"), Column(2, "交易金额", ("1",), "amount"),
               Column(3, "", ("1",), None)]
    assert import_columns.material("self_account", decided) == "no_open_columns"
    assert import_columns.material("self_account", [Column(1, "账号", ("1",), None)]).options == {
        "C1": "[C1] 账号", "NONE": "没有足够依据确定是哪一列"}
    monkeypatch.setattr(import_columns, "MAX_MATERIAL_CHARS", 120)
    assert import_columns.material("self_account", _columns()) == "input_over_budget"
    with pytest.raises(ValueError):
        import_columns.material("amount", _columns())


def test_both_first_answers_at_the_gate_name_the_column():
    models = Models({"d1-2b": Choice("C2", 0.91), "d3-nano": Choice("C2", 0.80)})
    material = import_columns.material("self_account", _columns())

    decision = import_columns.answer(models, material)

    assert decision.gate.passed and decision.gate.choice == "C2"
    assert decision.payload == {"field": "self_account", "column": 2}
    assert decision.material_sha256 == material.sha256 and decision.counts == material.counts
    assert [call[0] for call in models.calls] == ["d1-2b", "d3-nano"]
    assert all(call[1:] == (material.text, material.question, material.options) for call in models.calls)


@pytest.mark.parametrize("second,reason", [
    (Choice("C5", 0.99), "first_disagree"),
    (Choice("C2", 0.74), "confidence_below_gate"),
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


def test_a_column_the_rules_already_use_is_never_the_answer():
    models = Models({"d1-2b": Choice("C3", 0.99), "d3-nano": Choice("C3", 0.99)})

    decision = import_columns.answer(models, import_columns.material("self_account", _columns()))

    assert decision == "column_already_decided"
