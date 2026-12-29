"""Only a background pass of this same case waits between provisional readings."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from app import account_identity
from app.services import tracing


@pytest.mark.parametrize("failure", [True, False])
def test_refresh_yields_to_identity_without_holding_the_writers_lock(database, make_case, monkeypatch, failure):
    cid, other = make_case("SYN priority"), make_case("SYN available")
    started, release, waiting, drawn, unrelated = (Event() for _ in range(5))
    before = account_identity.before_drawing

    def reading(case_id):
        assert case_id == cid
        started.set()
        assert release.wait(10)
        if failure:
            raise RuntimeError("synthetic comparison stopped")

    def admission(case_id, end):
        if case_id == cid:
            waiting.set()
        before(case_id, end)

    def draw(case_id, end):
        with database.transaction():
            (drawn if case_id == cid else unrelated).set()
        return True

    monkeypatch.setattr(account_identity, "_read_case", reading)
    monkeypatch.setattr(account_identity, "before_drawing", admission)
    monkeypatch.setattr(tracing, "needs_refresh", lambda case: True)
    monkeypatch.setattr(tracing, "_refresh", draw)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reading_task = pool.submit(account_identity._read, cid)
        try:
            assert started.wait(5)
            tracing.refresh_later(cid)
            assert waiting.wait(5)
            tracing.refresh_later(other)
            assert unrelated.wait(5)
            assert not drawn.is_set()
        finally:
            release.set()
        if failure:
            with pytest.raises(RuntimeError, match="synthetic comparison stopped"):
                reading_task.result(timeout=5)
        else:
            reading_task.result(timeout=5)
        assert drawn.wait(5)
    assert tracing.stop(5)
    assert cid not in account_identity._comparing


def test_refresh_between_two_chunks_stops_while_the_ledger_is_being_read(database, make_case, monkeypatch):
    cid = make_case("SYN stop between chunks")
    first, inside, waiting, resume, done = (Event() for _ in range(5))
    before = account_identity.before_drawing

    def admission(case_id, end):
        if inside.is_set():
            waiting.set()
        before(case_id, end)

    def reading(case_id):
        inside.set()
        assert waiting.wait(5)
        assert tracing.stop(5)
        resume.set()

    def draw(case_id, end):
        with tracing._redrawing(case_id, end):
            first.set()
        assert inside.wait(5)
        with tracing._redrawing(case_id, end):
            done.set()

    monkeypatch.setattr(account_identity, "_read_case", reading)
    monkeypatch.setattr(account_identity, "before_drawing", admission)
    monkeypatch.setattr(tracing, "needs_refresh", lambda case: True)
    monkeypatch.setattr(tracing, "_pass", draw)
    tracing.refresh_later(cid)
    assert first.wait(5)
    account_identity._read(cid)
    assert resume.is_set() and not done.is_set()
    assert cid not in tracing._asked


def test_import_avoids_empty_projections_but_keeps_pending_and_late_requests(database, make_case, monkeypatch):
    cid, other = make_case("SYN traced"), make_case("SYN unrelated")
    with database.transaction():
        key = database.q_raw("""insert into flows(case_id,payer_account,payee_account,self_account,
            trade_time,amount,currency) values (?,'SYN-A','SYN-B','SYN-B','2040-04-01',3.57,'CNY')
            returning id""", [cid])[0]["id"]
        database.x("insert into trace_requests(case_id,canvas_id,anchor_id,direction) values (?,0,?,'source')",
                   [other, key])
        with monkeypatch.context() as empty:
            def unexpected(*args):
                pytest.fail("An unrelated request triggered a ledger projection")
            empty.setattr(tracing, "_anchors", unexpected)
            empty.setattr(tracing, "changed_records", unexpected)
            assert tracing.watch(cid)["accounts"] == []
            assert tracing.after_import(cid, 1) == 0
        database.x("""insert into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
            values (?,0,?,'target','destination_withdrawn','[]')""", [cid, key])
        try:
            watched = tracing.watch(cid, waiting=True)
            assert watched["accounts"] == ["SYN-B"]
            assert watched["kept"] == {"SYN-B"}
        finally:
            tracing.unwatch()
        database.x("insert into trace_requests(case_id,canvas_id,anchor_id,direction) values (?,0,?,'target')",
                   [cid, key])

        def late(case, *args):
            assert case == cid
            raise RuntimeError("SYN late request reached the ledger")

        monkeypatch.setattr(tracing, "changed_records", late)
        with pytest.raises(RuntimeError, match="late request"):
            tracing.after_import(cid, 1)
