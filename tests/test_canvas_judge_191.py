"""An independently stated magnitude and a full turn history are both required."""
from decimal import Decimal

import pytest

from test_canvas_fact_binding_145 import TOTALS, details, score
from test_canvas_questions import _finished, _selected, book


@pytest.mark.parametrize("wrong", [
    "-66,048.17", "−66,048.17", "负66,048.17", "負 66,048.17", "(66,048.17)", "（66,048.17）",
    "66,048.17千元", "66,048.17 万元", "66,048.17 百万元", "66,048.17 分", "66,048.17 EUR", "66,048.17 欧元",
    "66,048.17 USD", "66,048.17‰", "66,048.17%", "66,048.17 倍", "66,048.17/笔", "66,048.17 及 1 元",
])
def test_a_matching_number_with_a_wrong_sign_currency_or_scale_is_refused(wrong):
    rows, _, _ = book("first")
    assert sum(Decimal(r["amount"]) for r in rows if r["way"] == "出" and r["currency"] == "CNY") == Decimal("66048.17")
    assert not score("total", TOTALS)
    assert score("total", TOTALS.replace("66,048.17", wrong))
    pivot = "|币种|转入|转出|\n|:---|---:|---:|\n|美元|700|3000|\n|人民币|87000|66,048.17|"
    assert not score("total", pivot)
    assert score("total", pivot.replace("66,048.17", wrong))


@pytest.mark.parametrize("location", [
    "二月.csv 第 3 行及第 4 行", "二月.csv 第 3 行及一月.csv 第 5 行", "二月.csv 第 3 行已作废",
    "其他原件.zip · 二月.csv 第 3 行", "二月.csv 第 30 行",
])
def test_a_row_cannot_borrow_a_matching_line_from_a_compound_reference(location):
    original = "二月.csv 第 3 行"
    assert not score("original", details(7).replace(original, "目录原件.zip · " + original))
    assert score("original", details(7).replace(original, location))


@pytest.mark.parametrize("names", ["", "unknown", "total,unknown", ",total", "total,", "total,total"])
def test_one_absent_or_duplicated_selection_fails_the_run(names):
    questions = book("first")[2]
    with pytest.raises(ValueError):
        _selected(questions, names)
    assert _selected(questions, None) == list(questions)
    assert len(_selected(questions, "total,follow")) == 2
    with pytest.raises(ValueError):
        book("unknown")


def test_a_later_answer_does_not_excuse_a_missing_or_aborted_turn():
    end = {"kind": "completed"}
    last = {"id": "follow", "wait": "idle", "end": end}
    assert not _finished(last)
    first, second = ({"turn": turn, "end": end} for turn in (1, 2))
    whole = dict(last, waits=["idle", "idle"], turns=[first, second], answerTurns=[1, 2])
    assert _finished(whole, 2)
    for bad in (dict(turns=[second]), dict(turns=[first, first]), dict(turns=[second, first]),
                dict(turns=[dict(first, end={"kind": "aborted"}), second]),
                dict(waits=["timeout", "idle"]), dict(answerTurns=[2])):
        assert not _finished({**whole, **bad}, 2)
