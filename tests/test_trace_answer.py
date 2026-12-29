"""The user answers the open step of a dot in the review opened at it: records, none of them, or the answer taken back."""
from pathlib import Path
import json
import subprocess

import pytest

from app import db
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_barred_dot import statement as closing
from test_trace_review import review
from test_trace_route import _reopen
from test_trace_refresh import restored_from

ROWS = [("2026-05-19 09:00:00", B, "进", "100.00"), ("2026-05-19 10:00:00", C, "出", "70.00"),
        ("2026-05-19 11:00:00", D, "出", "60.00"), ("2026-05-19 12:00:00", E, "进", "5.00")]


OPEN = {"open": True, "mark": ""}


@pytest.fixture
def open_step(client, make_case):
    """100.00 came in and 70.00 and 60.00 went out, no balance written: nothing says which of them it paid."""
    cid = make_case("SYN answered step")
    job = imported(client, cid, statement(A, *ROWS), "book.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.00"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    return cid, anchor, ids[A, C, "70.00"], ids[A, D, "60.00"], job


def _step(client, cid, anchor):
    [step] = [step for step in review(client, cid, anchor, x=5)["review"]["trace_steps"] if step["direction"] == "target"]
    return step


def _answer(client, cid, anchor, verdict, ids=(), status=200, seen=None, **changes):
    seen = seen or review(client, cid, anchor, x=5)["review"]
    marks = [step["answer"]["mark"] for step in seen["trace_steps"] if step["direction"] == "target" and "answer" in step]
    body = {"case_id": cid, "anchor_id": anchor, "direction": "target", "verdict": verdict, "flow_ids": list(ids),
            "review_token": seen["token"], "mark": marks[0] if marks else "", **changes}
    response = client.post("/api/track/answer", json=body)
    assert response.status_code == status, response.text


def _shown(client, cid):
    shown = graph(client, cid)
    return set(shown["tracked_ids"]), [dot["anchor_id"] for dot in shown["trace_pending"]]


def test_an_answer_clears_the_dot_draws_the_records_and_can_be_taken_back(client, open_step):
    cid, anchor, first, second, _ = open_step
    assert _shown(client, cid) == ({int(anchor)}, [anchor]) and _step(client, cid, anchor)["answer"] == OPEN
    _answer(client, cid, anchor, "chosen", [first])
    for cold in (False, True):
        if cold:
            _reopen()
        assert _shown(client, cid) == ({int(anchor), int(first)}, [])
        step = _step(client, cid, anchor)
        assert (step["status"], step["answer"]) == ("judged", {"open": False, "mark": f"active:{first}", "row_ids": [first]}) and "proof" not in step
    # Stored with the original row of the anchor and of the record.
    [kept] = db.q_raw("select anchor_identity,chosen_identity from trace_judgments where case_id=?", [cid])
    assert [json.loads(kept[key])[0] for key in kept] == ["row", "row"]
    _answer(client, cid, anchor, "chosen", [second])
    assert _shown(client, cid) == ({int(anchor), int(second)}, [])
    _answer(client, cid, anchor, "open")
    assert _shown(client, cid) == ({int(anchor)}, [anchor]) and _step(client, cid, anchor)["answer"] == OPEN
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def test_no_record_shows_it_is_an_answer_too_and_travels_with_the_case(client, open_step):
    cid, anchor, _, _, job = open_step
    _answer(client, cid, anchor, "unknown")
    assert _shown(client, cid) == ({int(anchor)}, [])
    step = _step(client, cid, anchor)
    assert (step["status"], step["answer"]) == ("judged", {"open": False, "mark": f"active:{anchor}", "row_ids": []})
    # Another import decides the ledger again; the answer stands.
    imported(client, cid, statement(A, ("2026-05-20 09:00:00", E, "进", "3.00")), "later.csv")
    assert _shown(client, cid) == ({int(anchor)}, [])
    other = restored_from(client, cid)
    kept = rows_by(client, other)[B, A, "100.00"]
    assert _shown(client, other) == ({int(kept)}, [])
    assert _step(client, other, kept)["answer"] == {"open": False, "mark": f"active:{kept}", "row_ids": []}
    _answer(client, cid, anchor, "open")
    assert _shown(client, cid) == ({int(anchor)}, [anchor])


def test_an_answer_goes_with_the_record_it_names(client, make_case):
    cid = make_case("SYN answered record withdrawn")
    imported(client, cid, statement(A, *ROWS[:1], *ROWS[2:]), "book.csv")
    batch = imported(client, cid, statement(A, ROWS[1]), "part.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.00"]
    trace(client, cid, anchor)
    _answer(client, cid, anchor, "chosen", [ids[A, C, "70.00"]])
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert _shown(client, cid) == ({int(anchor)}, [anchor])
    assert _step(client, cid, anchor)["answer"] == {"open": True, "mark": f"dormant:{ids[A, C, '70.00']}"}
    _answer(client, cid, anchor, "open")
    assert _step(client, cid, anchor)["answer"] == OPEN
    assert _shown(client, cid) == ({int(anchor)}, [anchor])


def test_only_the_open_step_of_the_current_review_is_answered(client, open_step, make_case):
    cid, anchor, first, _, _ = open_step
    came = rows_by(client, cid)[E, A, "5.00"]
    _answer(client, cid, anchor, "chosen", [came], status=409)       # received, not paid
    _answer(client, cid, anchor, "chosen", [anchor], status=409)
    _answer(client, cid, anchor, "chosen", [], status=422)
    _answer(client, cid, anchor, "unknown", [first], status=422)
    _answer(client, cid, anchor, "open", status=409)                 # nothing was answered yet
    _answer(client, cid, anchor, "unknown", direction="source", status=409)
    _answer(client, cid, anchor, "unknown", review_token="0" * 32, status=409)
    _answer(client, cid, anchor, "unknown", case_id=make_case("SYN another"), status=409)
    assert _shown(client, cid) == ({int(anchor)}, [anchor])


def test_a_review_opened_before_another_answer_cannot_replace_it(client, open_step):
    cid, anchor, first, second, _ = open_step
    early = review(client, cid, anchor, x=5)["review"]
    # "No record shows it" changes nothing on the canvas, so the early review itself is still in order.
    _answer(client, cid, anchor, "unknown")
    _answer(client, cid, anchor, "chosen", [second], status=409, seen=early)
    late = review(client, cid, anchor, x=5)["review"]
    _answer(client, cid, anchor, "open")
    _answer(client, cid, anchor, "open", status=409, seen=late)
    assert _step(client, cid, anchor)["answer"] == OPEN


def test_an_answer_taken_back_takes_its_records_even_where_its_anchor_was_removed(client, open_step):
    cid, anchor, first, second, _ = open_step
    _answer(client, cid, anchor, "chosen", [first])
    client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [anchor]}).raise_for_status()
    assert _shown(client, cid) == ({int(first)}, [])
    _answer(client, cid, anchor, "open")
    assert _shown(client, cid) == (set(), [])
    client.post("/api/track", json={"case_id": cid, "flow_ids": [anchor]}).raise_for_status()
    assert _shown(client, cid) == ({int(anchor)}, [anchor])


def test_the_dot_of_an_automatic_step_is_answered_at_the_record_that_shows_it(client, make_case):
    """The step belongs to 乙's own record of the transfer; the canvas shows 甲's record of it, and the dot there."""
    cid = make_case("SYN answered at the folded record")
    imported(client, cid, closing(C, ("2026-06-01 08:00:00", E, "进", "1.00"), opening="0.00"), "c.csv", mark_own=True)
    # Nothing was left in either account before the 100.00: all of the equal payment is proved to be it (2026-12-29).
    imported(client, cid, closing(A, ("2026-06-16 08:00:00", E, "进", "5.00"), ("2026-06-16 09:00:00", E, "出", "5.00"),
                                  ("2026-06-17 08:00:00", E, "进", "100.00"), ("2026-06-17 08:30:00", B, "出", "100.00"),
                                  ("2026-06-18 08:00:00", E, "进", "5.00"), opening="0.00"), "a.csv", mark_own=True)
    imported(client, cid, closing(B, ("2026-06-16 08:00:00", E, "进", "5.00"), ("2026-06-16 09:00:00", E, "出", "5.00"),
                                  ("2026-06-17 08:30:30", A, "进", "100.00"), ("2026-06-17 10:00:00", C, "出", "100.00"),
                                  ("2026-06-18 08:00:00", E, "进", "5.00"), opening="0.00"), "b.csv", mark_own=True)
    imported(client, cid, statement(E, ("2026-06-17 09:30:00", B, "出", "30.00")), "e.csv")
    ids = rows_by(client, cid)
    paid = ids[B, C, "100.00"]
    [dot] = _shown(client, cid)[1]
    _answer(client, cid, dot, "chosen", [paid])
    shown, dots = _shown(client, cid)
    assert {int(dot), int(paid)} <= shown and dots == []
    [kept] = db.q_raw("select anchor_id from trace_judgments where case_id=?", [cid])
    assert kept["anchor_id"] != int(dot)
    # Asleep, it shows its dot on the same edge, at the record the step drew, and can be taken back at either.
    db.x("update trace_judgments set state='dormant' where case_id=?", [cid])
    assert _shown(client, cid)[1] == [str(kept["anchor_id"])]
    assert [edge["ids"] for edge in graph(client, cid)["edges"] if {dot, str(kept["anchor_id"])} <= set(map(str, edge["ids"]))]
    _answer(client, cid, dot, "open")
    assert _shown(client, cid)[1] == [dot] and _step(client, cid, dot)["answer"] == OPEN
    # A step of the other direction traced from the record itself does not hide this one.
    trace(client, cid, dot, direction="source")
    assert _step(client, cid, dot)["answer"] == OPEN


@pytest.mark.parametrize("barred", [False, True])
def test_an_automatic_step_with_older_money_draws_nothing_and_its_review_says_so(client, make_case, barred):
    """5.00 was there before the 100.00: 95.00 to 100.00 of the equal payment is proved, so no line and no dot. With
    another file's payment that 乙's book does not show, nothing is proved and the step can be answered in its review."""
    cid = make_case("SYN open automatic step")
    imported(client, cid, closing(C, ("2026-06-01 08:00:00", E, "进", "1.00"), opening="0.00"), "c.csv", mark_own=True)
    imported(client, cid, closing(B, ("2026-06-16 08:00:00", E, "进", "5.00"), ("2026-06-17 08:30:30", A, "进", "100.00"),
                                  ("2026-06-17 10:00:00", C, "出", "100.00"), ("2026-06-18 08:00:00", E, "出", "5.00"), opening="0.00"),
             "b.csv", mark_own=True)
    if barred:
        imported(client, cid, statement(E, ("2026-06-17 09:30:00", B, "出", "30.00")), "e.csv")
    ids = rows_by(client, cid)
    came, paid = ids[A, B, "100.00"], ids[B, C, "100.00"]
    assert _shown(client, cid) == (set(), [])
    step = _step(client, cid, came)
    assert (step["status"], step["origin"]) == ("pending", "auto")
    if barred:
        assert step["answer"] == OPEN and "proof" not in step
        _answer(client, cid, came, "chosen", [paid])
        assert _shown(client, cid) == ({int(came), int(paid)}, [])
    else:
        assert step["conditional_range"]
        parts = {part["flow_id"]: (part["lower"], part["upper"]) for part in step["proof"]["allocations"]}
        assert parts[str(paid)] == ("95.00", "100.00")


def test_one_payment_has_one_answer_whichever_record_it_is_given_at(client, make_case):
    """甲's and 乙's records of one transfer are both traced: an answer at one stands at the other, and is replaced there."""
    cid = make_case("SYN one answer for a payment")
    imported(client, cid, closing(A, ("2026-06-16 08:00:00", E, "进", "5.00"), ("2026-06-17 08:00:00", E, "进", "100.00"),
                                  ("2026-06-17 08:30:00", B, "出", "100.00"), ("2026-06-18 08:00:00", E, "出", "5.00")),
             "a.csv", mark_own=True)
    # Only balances on both sides make the two records one payment; 戊's record, unknown to 乙's ledger, keeps the step open.
    imported(client, cid, closing(B, ("2026-06-16 08:00:00", E, "进", "5.00"), ("2026-06-17 08:30:30", A, "进", "100.00"),
                                  ("2026-06-17 10:00:00", C, "出", "70.00"), ("2026-06-17 11:00:00", D, "出", "30.00"),
                                  ("2026-06-18 08:00:00", E, "出", "5.00")), "b.csv", mark_own=True)
    imported(client, cid, statement(E, ("2026-06-17 09:30:00", B, "出", "30.00")), "e.csv")
    same = [str(row["id"]) for row in db.q_raw("""select id from flows where case_id=? and payer_account=? and payee_account=?
        order by id""", [cid, A, B])]
    ids = rows_by(client, cid)
    first, second = ids[B, C, "70.00"], ids[B, D, "30.00"]
    assert len(same) == 2 and len(tracing._fold_mates(cid, same[:1])) == 2
    for record in same:
        trace(client, cid, record)
    given = lambda: {(str(row["anchor_id"]), str(row["chosen_id"])) for row in db.q_raw(
        "select anchor_id,chosen_id from trace_judgments where case_id=?", [cid])}
    for at, other, chosen in ((same[0], same[1], first), (same[1], same[0], second)):
        _answer(client, cid, at, "chosen", [chosen])
        assert given() == {(at, chosen)}
        for record in (at, other):
            step = _step(client, cid, record)
            assert step["status"] == "judged" and step["answer"]["row_ids"] == [chosen]
        shown, dots = _shown(client, cid)
        assert int(chosen) in shown and not {int(first), int(second)} - {int(chosen)} & shown and dots == []
    # Taken back at the record it was not given at.
    _answer(client, cid, same[0], "open")
    assert not given() and all(_step(client, cid, record)["answer"]["open"] for record in same)
    # That no record shows it is one answer too.
    _answer(client, cid, same[0], "unknown")
    assert given() == {(same[0], same[0])} and not _shown(client, cid)[1]
    assert all(_step(client, cid, record)["status"] == "judged" for record in same)


def test_the_buttons_of_the_panel():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/trace_answer_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
