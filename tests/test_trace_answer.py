"""The user answers the open step of a dot in the review opened at it: records, none of them, or the answer taken back."""
from pathlib import Path
import json
import subprocess

import pytest

from app import db
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_review import review
from test_trace_route import _reopen
from test_trace_refresh import restored_from

ROWS = [("2026-05-19 09:00:00", B, "进", "100.00"), ("2026-05-19 10:00:00", C, "出", "70.00"),
        ("2026-05-19 11:00:00", D, "出", "60.00"), ("2026-05-19 12:00:00", E, "进", "5.00")]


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


def _answer(client, cid, anchor, verdict, ids=(), status=200, **changes):
    token = review(client, cid, anchor, x=5)["review"]["token"]
    body = {"case_id": cid, "anchor_id": anchor, "direction": "target", "verdict": verdict, "flow_ids": list(ids), "review_token": token, **changes}
    response = client.post("/api/track/answer", json=body)
    assert response.status_code == status, response.text


def _shown(client, cid):
    shown = graph(client, cid)
    return set(shown["tracked_ids"]), [dot["anchor_id"] for dot in shown["trace_pending"]]


def test_an_answer_clears_the_dot_draws_the_records_and_can_be_taken_back(client, open_step):
    cid, anchor, first, second, _ = open_step
    assert _shown(client, cid) == ({int(anchor)}, [anchor]) and _step(client, cid, anchor)["answer"] == {"open": True}
    _answer(client, cid, anchor, "chosen", [first])
    for cold in (False, True):
        if cold:
            _reopen()
        assert _shown(client, cid) == ({int(anchor), int(first)}, [])
        step = _step(client, cid, anchor)
        assert (step["status"], step["answer"]) == ("judged", {"open": False, "row_ids": [first]}) and "proof" not in step
    # Stored with the original row of the anchor and of the record.
    [kept] = db.q_raw("select anchor_identity,chosen_identity from trace_judgments where case_id=?", [cid])
    assert [json.loads(kept[key])[0] for key in kept] == ["row", "row"]
    _answer(client, cid, anchor, "chosen", [second])
    assert _shown(client, cid) == ({int(anchor), int(second)}, [])
    _answer(client, cid, anchor, "open")
    assert _shown(client, cid) == ({int(anchor)}, [anchor]) and _step(client, cid, anchor)["answer"] == {"open": True}
    assert not db.q_raw("select 1 from trace_judgments where case_id=?", [cid])


def test_no_record_shows_it_is_an_answer_too_and_travels_with_the_case(client, open_step):
    cid, anchor, _, _, job = open_step
    _answer(client, cid, anchor, "unknown")
    assert _shown(client, cid) == ({int(anchor)}, [])
    step = _step(client, cid, anchor)
    assert (step["status"], step["answer"]) == ("judged", {"open": False, "row_ids": []})
    # Another import decides the ledger again; the answer stands.
    imported(client, cid, statement(A, ("2026-05-20 09:00:00", E, "进", "3.00")), "later.csv")
    assert _shown(client, cid) == ({int(anchor)}, [])
    other = restored_from(client, cid)
    kept = rows_by(client, other)[B, A, "100.00"]
    assert _shown(client, other) == ({int(kept)}, [])
    assert _step(client, other, kept)["answer"] == {"open": False, "row_ids": []}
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
    assert _step(client, cid, anchor)["answer"] == {"open": True}
    _answer(client, cid, anchor, "open")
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


def test_the_buttons_of_the_panel():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(["node", "--test", str(root / "tests/trace_answer_harness.mjs")],
                            cwd=root, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
