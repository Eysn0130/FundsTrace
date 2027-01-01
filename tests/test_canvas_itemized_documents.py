"""Synthetic published evidence for compound line item and total questions."""
import pytest

from app import analysis_snapshot
from app.services import case_database, canvas_library
from test_canvas_asked import told  # noqa: F401
from test_canvas_questions import PAPERS, _file, book, judge
from test_canvas_query import desktop  # noqa: F401
from test_event_import import csv_rows
from test_folder_evidence import accepted


@pytest.fixture
def books(client, make_case, monkeypatch):
    cid = make_case("Synthetic published fees")
    rows, files, _ = book("papers")
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    _file(monkeypatch, PAPERS)
    yield {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    case_database.release(cid)


def test_a_search_only_in_transaction_descriptions_cannot_replace_a_published_fee_answer(told):
    rows, _, questions = book("papers")
    [(_, question, wanted, *_)] = [q for q in questions if q[0] == "p3"]
    _, text = told(question, {"summary": "设备押金"})
    assert not judge("p3", text, wanted, rows), text
    assert "费用清单.xlsx" in text and "没有查到符合条件的流水" not in text


def _known(*chapters):
    return canvas_library.Known(None, [({"id": str(i), "name": f"合成项目明细{i}.xlsx"}, parts)
                                       for i, parts in enumerate(chapters)])


def test_only_the_two_supported_lines_in_one_document_are_found():
    items = ["报价页", "装卸费：人民币 530.65 元", "结算总计 1,245.56 元"]
    lines = ["别的项目 88.00 元"] * 20
    known = _known([*lines, *items], ["无关项目 2026.01 元"])
    for question in ("装卸费多少钱，结算总计是多少？", "结算总计为多少元？装卸费是多少？"):
        _, pairs = canvas_library.titled(known, question)
        assert pairs == [(known.all[0][0], items[1:])]


@pytest.mark.parametrize("other", [
    "装卸费 40.00 元", "结算总计 899.00 元", "装卸费用 900.00 元",
])
def test_a_competing_document_prevents_an_implicit_price_selection(other):
    known = _known(["装卸费 20.00 元", "结算总计 150.00 元"], [other])
    assert not canvas_library.titled(known, "装卸费多少？结算总计多少？")[1]


@pytest.mark.parametrize("amount", [
    "5000 3000 元", "40元另加20元", "4.5万元", "5,00.00 元", "￥3.488", "2026-02-01", "90美元",
    "待核", "1900.00 元，已被修改", "500 元\n另一人 300 元", "0000201500130323",
])
def test_an_ambiguous_figure_or_unit_cannot_select_a_price_list(amount):
    known = _known([f"运杂费 {amount}", "税费合计 1,200.00 元"])
    assert not canvas_library.titled(known, "运杂费多少？税费合计多少？")[1]


def test_a_ledger_question_or_a_missing_original_never_turns_into_a_quotation():
    lines = ["设备款 123.00 元", "付款总额 456.00 元"]
    known = _known(lines)
    assert not canvas_library.titled(known, "实际转账多少钱？流水合计是多少？")[1]
    assert not canvas_library.titled(_known(lines[:1], lines[1:]), "设备款是多少钱？付款总额是多少？")[1]
    known.all[0][0]["unavailable"] = True
    assert not canvas_library.titled(known, "设备款是多少钱？付款总额是多少？")[1]
