"""Whole-case rebuilds outside an import borrow write headroom (P5, 2026-12-16)."""
from app import db
from app.services import upgrade_reread


def test_a_whole_case_rebuild_borrows_headroom_unless_an_operation_owns_it(database, make_case, monkeypatch):
    cid = make_case("Synthetic headroom owner")
    seen = []
    original = db.memory_headroom

    def spy(reason, *, relieve=False):
        seen.append((reason, relieve))
        return original(reason, relieve=relieve)

    monkeypatch.setattr(db, "memory_headroom", spy)
    with db.case_headroom("pair_decision", cid):
        pass
    assert seen == [("pair_decision", False)]
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**6)
    with db.case_headroom("pair_decision", cid):
        pass
    assert seen[-1] == ("pair_decision", True)
    with db.case_headroom("pair_decision", cid, relieve=False):
        pass
    assert seen[-1] == ("pair_decision", False)
    with db.transaction():
        with db.case_headroom("pair_decision", cid):
            pass
    assert len(seen) == 3


def test_user_and_startup_rebuild_entries_take_case_headroom():
    import inspect
    from app import event_resolution, evidence_resolution, mirror_pairs, same_side_pairs
    from app.services import trial_pair_decision

    for function in (mirror_pairs.decide, same_side_pairs.decide, same_side_pairs.ensure,
                     evidence_resolution.ensure_card_projection, event_resolution.ensure_bank_projection,
                     trial_pair_decision.adopt):
        assert "db.case_headroom(" in inspect.getsource(function), function.__qualname__



def test_a_large_case_decision_gets_the_loan_and_asks_the_models_before_the_lock(database, make_case, monkeypatch):
    from contextlib import contextmanager

    GiB = 1024**3
    cid = make_case("Synthetic large decision")
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**6)
    held = []

    @contextmanager
    def hold():
        held.append(db._lock._is_owned())
        monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
        yield True

    monkeypatch.setattr(db, "_memory_relief", hold)
    with db.case_headroom("pair_decision", cid) as limit:
        assert limit == 4 * GiB and db._current_limit(db.con()) == 4 * GiB
    assert held == [False]
    held.clear()
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10)
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    with db.case_headroom("pair_decision", cid):
        pass
    assert held == []


def test_another_threads_loan_does_not_stop_a_large_write_asking_the_models(database, make_case, monkeypatch):
    import threading
    from contextlib import contextmanager

    GiB = 1024**3
    cid = make_case("Synthetic concurrent loan")
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**6)
    asked, loaned, release = [], threading.Event(), threading.Event()

    @contextmanager
    def hold():
        asked.append(threading.get_ident())
        monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
        yield True

    monkeypatch.setattr(db, "_memory_relief", hold)

    def import_in_progress():
        with db.memory_headroom("import"):
            loaned.set()
            release.wait(10)

    def decide():
        with db.case_headroom("pair_decision", cid) as limit:
            result.append(limit)

    result = []
    other = threading.Thread(target=import_in_progress)
    decision = threading.Thread(target=decide)
    other.start()
    try:
        assert loaned.wait(10)
        decision.start()
        for _ in range(100):
            if asked:
                break
            threading.Event().wait(0.05)
        assert asked and asked[0] == decision.ident  # asked before queueing on the lock
    finally:
        release.set()
        other.join(10)
        if decision.ident is not None:
            decision.join(10)
    assert not other.is_alive() and not decision.is_alive()
    assert result == [4 * GiB]  # its own loan, not the other thread's
    assert db._current_limit(db.con()) == GiB


def test_a_nested_large_write_asks_the_models_once(database, make_case, monkeypatch):
    from contextlib import contextmanager

    GiB = 1024**3
    cid = make_case("Synthetic nested loan")
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**6)
    events = []

    @contextmanager
    def hold():
        events.append("hold")
        monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
        try:
            yield True
        finally:
            events.append("release")

    monkeypatch.setattr(db, "_memory_relief", hold)
    with db.memory_headroom("reread", relieve=True) as outer:
        monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
        with db.case_headroom("pair_decision", cid) as inner:
            assert inner == outer
        assert events == ["hold"]
    assert events == ["hold", "release"]
    assert db._current_limit(db.con()) == GiB
