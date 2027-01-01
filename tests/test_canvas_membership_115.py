"""A canvas answer belongs to the exact tracked population that produced it."""
import pytest

from app import analysis_snapshot, db
from app.services import canvas_query, case_database
from test_canvas_query import binding, call, desktop, register, send  # noqa: F401
from test_canvas_sums import JIA, YI, DING1, load, track


@pytest.fixture
def payers(client, make_case):
    cid = load(client, make_case, [
        (JIA, "2026-03-01 09:00:00", JIA, YI, "100.00", "CNY"),
        (JIA, "2026-03-02 09:00:00", DING1, JIA, "60000.00", "CNY"),
        (JIA, "2026-03-03 09:00:00", YI, JIA, "30.00", "CNY")])
    ids = [x["id"] for x in db.q_raw("select id from effective_flows where case_id=? order by amount", [cid])]
    assert len(ids) == 3
    try:
        yield cid, ids, binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})
    finally:
        case_database.release(cid)


def _most(desktop, grant, question="画布上谁付出的钱最多？", status=200):
    result = send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": "case_db_summary", "arguments": {"payer": "本方", "by": "对方"}, "question": question}}, status)
    if status == 200:
        return result["content"][0]["text"]
    assert "content" not in result


def test_a_new_leader_before_publication_refuses_the_answer(payers, desktop, monkeypatch):
    cid, ids, owner = payers
    track(db, cid, ids[:2])
    grant = register(desktop, owner)
    previous = canvas_query._Task.remembered
    changed = []

    def after_summing(task):
        reading = previous(task)
        if not changed:
            track(db, cid, ids[2:])
            changed.append(True)
        return reading

    monkeypatch.setattr(canvas_query._Task, "remembered", after_summing)
    _most(desktop, grant, status=409)
    assert changed and analysis_snapshot.revision(cid) == owner["revision"]
    registry = desktop.app.canvas_queries
    assert not registry.read
    assert "60,000.00" in _most(desktop, register(desktop, owner))


def test_a_follow_up_rechecks_members_even_if_the_case_revision_is_the_same(payers, desktop):
    cid, ids, owner = payers
    track(db, cid, ids[:2])
    grant = register(desktop, owner)
    assert "100.00" in _most(desktop, grant)
    track(db, cid, ids[2:])
    assert analysis_snapshot.revision(cid) == owner["revision"]
    send(desktop, {"method": "verify", "grant": grant}, 409)
    following = register(desktop, owner)
    assert desktop.app.canvas_queries.tasks[following].facts.earlier is None
    assert "60,000.00" in _most(desktop, following)
    db.x("delete from tracked_flows where case_id=? and flow_id=?", [cid, ids[2]])
    send(desktop, {"method": "inference", "grant": following}, 409)
    send(desktop, {"method": "verify", "grant": grant}, 409)


def test_an_empty_canvas_does_not_give_the_top_payer_of_the_book(payers, desktop):
    _, _, owner = payers
    grant = register(desktop, owner)
    text = _most(desktop, grant)
    assert "画布" in text and "60,000.00" not in text and "本案全部流水" not in text
    shown = call(desktop, grant, "answer", text="[[R1]]")
    assert "画布" in shown and "60,000.00" not in shown


def test_a_case_wide_ranking_without_any_canvas_result_does_not_expire(payers, desktop):
    cid, ids, owner = payers
    grant = register(desktop, owner)
    text = _most(desktop, grant, "谁付出的钱最多？")
    assert "60,000.00" in text and "当前画布" not in text
    track(db, cid, ids[:2])
    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
    assert "60,000.00" in call(desktop, grant, "answer", text="[[R1]]")


def test_an_unrelated_canvas_cannot_invalidate_this_windows_drawing(payers, client, desktop):
    from test_canvas_management import create_canvas
    cid, ids, owner = payers
    other = create_canvas(client, cid, "Independent view")
    track(db, cid, ids[:2])
    grant = register(desktop, owner)
    assert "100.00" in _most(desktop, grant)
    track(db, cid, ids[2:], other)
    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
    assert "100.00" in call(desktop, grant, "answer", text="[[R1]]")


def test_a_retired_comparison_cannot_return_when_the_rows_return(payers, desktop):
    cid, ids, owner = payers
    track(db, cid, ids[:2])
    old = register(desktop, owner)
    assert "当前画布上显示" in call(desktop, old, "summary")
    waiting = register(desktop, owner)
    assert desktop.app.canvas_queries.tasks[waiting].facts.earlier
    track(db, cid, ids[2:])
    replacement = register(desktop, owner)
    assert desktop.app.canvas_queries.tasks[replacement].facts.earlier is None
    db.x("delete from tracked_flows where case_id=? and flow_id=?", [cid, ids[2]])
    for grant in (old, waiting):
        send(desktop, {"method": "verify", "grant": grant}, 409)
    next_read = register(desktop, owner)
    assert desktop.app.canvas_queries.tasks[next_read].facts.earlier is None
    assert "当前画布上显示" in call(desktop, next_read, "summary")


def test_a_fresh_whole_book_answer_can_replace_an_older_canvas_answer(payers, desktop):
    cid, ids, owner = payers
    track(db, cid, ids[:2])
    assert "100.00" in _most(desktop, register(desktop, owner))
    # This new result uses every row of the chosen party. No partial comparison is needed.
    fresh = register(desktop, owner)
    assert "100.00" in call(desktop, fresh, "summary", payer=JIA[1])
    assert desktop.app.canvas_queries.tasks[fresh].facts.earlier is None
    track(db, cid, ids[2:])
    assert send(desktop, {"method": "verify", "grant": fresh}) == {"current": True}


def test_tracked_id_digest_preserves_order_across_batches():
    import hashlib
    from app.services import canvas_flows
    ids = [*range(1, 8193), 9007199254740993]
    facts = canvas_flows.Facts()
    canvas_flows._remember_drawing(facts, 1, 0, ids)
    assert facts.drawing.digest == hashlib.sha256(",".join(map(str, ids)).encode("ascii")).hexdigest()
    assert not facts.drawing.retired.is_set()
    changed = ids.copy()
    changed[-1] += 1
    canvas_flows._remember_drawing(facts, 1, 0, changed)
    assert facts.drawing.retired.is_set()


def test_first_practice_book_asks_about_a_populated_drawing(client, make_case, desktop):
    from test_canvas_questions import _question_canvas, accepted, book, csv_rows, judge
    from test_canvas_management import tracking
    rows, files, questions = book("first")
    cid = make_case("First practice canvas")
    _, result = accepted(client, cid, [(name, csv_rows(lines)) for name, lines in files.items()], scope_bank=None)
    assert result["ok"] == len(rows)
    drawing = _question_canvas(client, cid, questions, len(rows))
    key, wording, wanted, *_ = next(q for q in questions if q[0] == "payer_most")
    assert len(tracking(db, cid, drawing)) == len(rows)
    assert tracking(db, cid, 0) == []
    revision = {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)}
    try:
        text = _most(desktop, register(desktop, binding(client, revision, canvas=drawing)), wording)
        assert not judge(key, text, wanted, rows), text
        assert "71,000.00" in text
        empty = _most(desktop, register(desktop, binding(client, revision)), wording)
        assert "画布" in empty and "71,000.00" not in empty
    finally:
        case_database.release(cid)
