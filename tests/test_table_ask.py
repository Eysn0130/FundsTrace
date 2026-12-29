"""One unread table as a whole: what is asked, who learns what, what ends it, and that it only ever fills in the form. Synthetic rows."""
from decimal import Decimal
import json

import pytest

from app import db
from app.services import desktop_model_trial as native, model_runtime
from app.services.decisions import import_queue, investigate, review, table_ask, table_layout, table_question
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_import_column_decision import repreview
from test_table_layout import PROFILE, WAYS, csv, offered, sheet
from test_table_shape import AFTER, IN, OUT, SUM, SUMS

# A count beside the payment: no layout is offered without asking what it is.
COLUMNS = {"划转": SUM, "件数": lambda *row: f"{row[4] * 7 + 3}.50", "余额": AFTER, **WAYS}
RIGHT = {table_ask.DOCUMENT: "BANK", "划转": "SUM", "件数": "OTHER", "余额": "HELD"}
FIRST = ("d1-2b", "d3-nano")


def asked(columns=COLUMNS, **more):
    found = sheet(columns, **more)
    return found, table_ask.question(found, PROFILE, 2)


def judges(question, one, other):
    return {place: dict(zip(FIRST, (one.get(place), other.get(place)))) for place in question.places}


def right(question):
    names = {**question.shape.headings, table_ask.DOCUMENT: table_ask.DOCUMENT}
    return {place: RIGHT[names[place]] for place in {*question.places, question.shape.reading.balance}}


def test_only_what_the_rules_leave_open_is_asked_and_only_where_an_answer_can_settle_it():
    found, question = asked()
    assert question.places == (table_ask.DOCUMENT, 3, 4) and question.known == {5: "HELD"}
    assert set(question.packets()) == {table_ask.DOCUMENT, 3, 4, 5}  # the review is asked about the balance all the same
    for columns, title, reason in (({**COLUMNS, "余额": lambda *_: "7.00"}, "合成银行 账号：甲", "table_no_balance_closes"),
                                   (COLUMNS, "合成银行 信用卡账单 卡号：甲", "table_debt_not_adopted")):
        assert asked(columns, title=title)[1] == reason


@pytest.mark.parametrize("title", ["银行存款日记账", "银行存款明细账", "合成银行 账户明细"])
@pytest.mark.parametrize("closing", [True, False], ids=["with-balance", "without-balance"])
def test_a_cash_book_read_the_wrong_way_round_is_neither_filled_in_nor_asked(title, closing):
    """Under 借方 a company's own book has the money that came in; the rules read it as money out."""
    found = sheet({"借方": IN, "贷方": OUT, **({"余额": AFTER} if closing else {}), **WAYS}, title=title)
    assert table_layout.uses(table_layout._read(found), PROFILE).get(3) == "expense_amt" if closing else True
    assert table_layout.columns(found, PROFILE, 2) == {}
    assert isinstance(table_ask.question(found, PROFILE, 2), str)


def test_a_reading_with_another_sum_for_one_row_is_refused():
    moved = {row: way * Decimal(text) for row, (text, way) in enumerate(SUMS, 3)}
    def plan(turned=None):
        return {"records": [{"record_no": row, "source_row": row, "member_path": "m", "disposition": "accepted"} for row in moved],
                "rows": [{"_source_row": row, "amount": str(abs(sum_)), "self_account": "甲",
                          "payer_account": "甲" if (sum_ < 0) != (row == turned) else "", "payee_account": ""} for row, sum_ in moved.items()]}
    assert table_ask.agrees(plan(), "m", 2, 99, moved) == len(moved)
    assert table_ask.agrees(plan(5), "m", 2, 99, moved) is None
    assert table_ask.agrees(plan(5), "m", 2, 99, {**moved, 5: None}) == len(moved)
    assert table_ask.agrees(plan(), "m", 2, 99, {row: sum_ for row, sum_ in moved.items() if row != 6}) is None


def test_document_and_balance_need_all_three_and_another_heading_one_judge_and_the_review():
    _, question = asked()
    true = right(question)
    def state(one, other, reviewed=true):
        return table_ask.settled(question, judges(question, one, other), reviewed)[0].state
    assert state(true, true) == "supported"
    assert state({**true, 3: None}, true) == "supported" == state(true, {**true, 4: "SUM"})
    assert state({**true, 3: None}, {**true, 3: None}) != "supported"
    assert state({**true, table_ask.DOCUMENT: None}, true) != "supported"
    for place in (table_ask.DOCUMENT, 5):
        assert state(true, true, {**true, place: None}) != "supported"
    assert table_ask.candidates(question, judges(question, true, {**true, 3: None}))
    assert not table_ask.candidates(question, judges(question, {**true, 3: "BEFORE"}, {**true, 3: "BEFORE"}))


@pytest.fixture
def three(client, monkeypatch):
    """The three models as answers by heading; ``seen`` is what the review is handed."""
    say, seen = {"judges": dict(RIGHT), "review": dict(RIGHT)}, []

    class Host:
        def available(self):
            return None

        def __getattr__(self, name):
            return lambda *args, **more: None

    def told(who, material, question, options):
        if question == table_question.DOCUMENT_QUESTION:
            return say[who][table_ask.DOCUMENT]
        if question != table_question.QUESTION:
            return next(iter(options))
        return say[who][json.loads(material.rsplit("现在只问其中一个表头：", 1)[1].split("\n")[0].rstrip("。"))]

    def look(provider, decision, material, question, *args, **more):
        seen.append(repr((decision.first, decision.counts, material, args)))
        return investigate.AgentResult(told("review", material, question, {}), None, 1, partial=(1, 1),
                                       terminal_matched=True, witness_delivered=True)

    def choice(provider, material, question, options, active=None):
        seen.append(repr((material, question)))
        return told("review", material, question, options)

    runtime = model_runtime.StubRuntime({role: ("127.0.0.1", 9) for role in model_runtime.ROLES}, review_host=Host())
    monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
    monkeypatch.setattr(model_runtime, "_prepare_review", lambda host: None)
    monkeypatch.setattr(native, "_transport_receipts", lambda *args: None)
    monkeypatch.setattr(native, "first_answers", lambda provider, material, question, options, active: {
        tag: native.Choice(told("judges", material, question, options), .99) for tag in FIRST})
    monkeypatch.setattr(review, "ready", lambda provider: True)
    monkeypatch.setattr(review, "choice", choice)
    monkeypatch.setattr(investigate, "agent", look)
    yield say, seen
    import_queue.settle(client.app, 20)
    if (queue := getattr(client.app.state, "decision_queue", None)) is not None:
        queue.close()
        del client.app.state.decision_queue
    runtime.close()


def attempt(client, case):
    assert import_queue.settle(client.app, 20)
    [row] = db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? and position like '%:amount'", [case])
    return row["outcome"], row["reason"], json.loads(row["counts_json"])


def test_right_answers_fill_in_the_form_and_book_nothing_until_confirmed(client, make_case, three):
    case = make_case()
    view = preview(client, case, csv(sheet(COLUMNS)), filename="合成.csv")
    outcome, reason, counts = attempt(client, case)
    assert (outcome, reason, counts["rows_agree"], counts["models_asked"]) == ("suggested", None, len(SUMS) - 1, 1)  # the first row has no balance before it
    assert counts["doc_d1_forward_bank"] == counts["c4_d3_backward_other"] == counts["c5_review_forward_held"] == 1
    found = offered(client, case, view)
    assert [(item["field"], item["column"], item["admission"]) for item in found] == [("amount", 3, "confirm_required")]
    ready = repreview(client, case, view, column_decisions=[
        {"receipt_id": found[0]["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["result"]["ok"] == len(SUMS) - 1


@pytest.mark.parametrize("who,place,answer,stage", [
    ("judges", "划转", "BEFORE", "judges"), ("judges", "件数", "SUM", "judges"), ("judges", table_ask.DOCUMENT, "PARTY", "judges"),
    ("review", table_ask.DOCUMENT, "PARTY", "review"), ("review", "余额", "OWED", "review")])
def test_a_table_that_stays_open_says_what_ended_it(client, make_case, three, who, place, answer, stage):
    say, seen = three
    say[who][place] = answer
    case = make_case()
    view = preview(client, case, csv(sheet(COLUMNS)), filename="合成.csv")
    outcome, _, counts = attempt(client, case)
    assert outcome == "undecided" and counts[f"stopped_by_{stage}"] == 1 and offered(client, case, view) == []
    assert bool(seen) == (stage == "review")


def test_a_measuring_run_asks_the_review_about_a_stopped_table_and_keeps_the_judges_answers_from_it(client, make_case, three, monkeypatch):
    say, seen = three
    monkeypatch.setattr(table_ask, "REVIEW_STOPPED", True)
    say["judges"]["划转"] = "BEFORE"
    case = make_case()
    view = preview(client, case, csv(sheet(COLUMNS)), filename="合成.csv")
    outcome, _, counts = attempt(client, case)
    assert outcome == "undecided" and counts["stopped_by_judges"] == 1 and offered(client, case, view) == []
    assert counts["c3_review_forward_sum"] == 1 and seen
    assert not any("d1_forward" in text or "stopped_by" in text or "0.99" in text for text in seen)
