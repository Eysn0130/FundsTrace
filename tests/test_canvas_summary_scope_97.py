"""Recorded tool argument shapes on the public synthetic Windows books."""
import pytest

from app import analysis_snapshot
from app.services import case_database
from test_canvas_asked import told  # noqa: F401
from test_canvas_questions import book, judge
from test_canvas_query import desktop  # noqa: F401
from test_event_import import csv_rows
from test_folder_evidence import accepted


@pytest.fixture
def books(client, make_case, request):
    cid = make_case("合成两次收付")
    rows, files, questions = book(request.param)
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    yield {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid), "book": request.param}
    case_database.release(cid)


@pytest.mark.parametrize("books, name, calls", [
    ("second", "q37", [{"party": "本案全部往来"}]),
    ("second", "q37", [{}]),
    ("two", "t5", [{"payee": "林合成", "order": "不列明细"}, {"payer": "林合成", "order": "不列明细"}]),
    ("two", "t5", [{"party": "林合成"}]),
    ("two", "t6", [{"payer": "高示例"}, {"payee": "高示例"}]),
    ("second", "q37", [{"party": "全案所有交易"}]),
], indirect=["books"])
def test_whole_ledger_and_both_directions_are_answered_from_the_original_question(books, told, name, calls):
    rows, _, questions = book(books["book"])
    [(_, question, wanted, *_)] = [q for q in questions if q[0] == name]
    _, text = told(question, *calls)
    wrong = judge(name, text, wanted, rows)
    assert not wrong, (wrong, text[:400])
    if name == "q37":
        assert "本案流水里没有出现" not in text
        assert not text.startswith("**没有查到符合条件的流水**")


@pytest.mark.parametrize("question, prior, known, holders, conditions", [
    ("他跟哪些人有往来？", True, {}, {"合成甲"}, {"party": "本案全部往来"}),
    ("他跟哪些人有往来？", False, {}, {"合成甲", "合成乙"}, {"party": "本案全部往来"}),
    ("他跟哪些人有往来？", False, {}, set(), {"party": "本案全部往来"}),
    ("他跟哪些人有往来？", False, {}, {"合成甲"}, {"party": "本案全部往来", "when": "5月"}),
    ("他跟哪些人有往来？", False, {}, {"合成甲"}, {"party": "本案全部往来", "without": ["合成乙"]}),
    ("他跟哪些人有往来？", False, {}, {"合成甲"}, {"party": "本案全部往来", "currency": "USD"}),
    ("他跟哪些人有往来？", False, {}, {"合成甲"}, {"party": "合成乙"}),
    ("他五月跟哪些人有往来？", False, {}, {"合成甲"}, {"party": "本案全部往来"}),
    ("他跟哪些人有往来？", False, {"合成甲": ["合成甲"]}, {"合成甲"}, {"party": "全案所有交易"}),
    ("他跟哪些人有往来？", False, {}, {"合成甲"}, {"payee": "全案所有交易"}),
    ("查询“本案全部往来”和哪些人有往来", False, {}, {"合成甲"}, {"party": "本案全部往来"}),
])
def test_a_prior_subject_name_or_explicit_condition_cannot_become_the_whole_case(
        question, prior, known, holders, conditions):
    from types import SimpleNamespace
    from app.services import canvas_kept

    facts = SimpleNamespace(question=question, earlier=prior, known=known, holders=holders)
    assert not canvas_kept._whole_book(facts, conditions)


@pytest.mark.parametrize("books", ["two"], indirect=True)
def test_a_totals_question_cannot_borrow_directions_across_names(books, told):
    _, answer = told("林合成一共有几笔流水，付出几笔，收入几笔？",
                     {"payee": "林合成"}, {"payer": "高示例"})
    # These two calls are not the complementary halves of the requested
    # search. The verified result still needs a separate, exact read.
    assert "林合成 共 6 笔" in answer and "172,000.00" in answer and "3,500.00" in answer
    assert answer.index("林合成 共 6 笔") < answer.find("|") or "|" not in answer
