"""A memory loan is held apart from the writers' lock (db._loans). Synthetic statements only.

A writer that does not borrow commits while another thread's loan lasts; two borrowers take turns;
a reset the engine refuses is tried again by the next loan, which raises nothing further while the
engine still refuses. Locks are taken in one order: loans, writers, read admission.
"""
import threading

import pytest

from app import db

GiB = 1024**3


def _limit():
    return db.q_raw("select memory_limit from pragma_database_size()")[0]["memory_limit"]


@pytest.fixture
def machine(database, monkeypatch):
    """A 16 GiB machine at the interactive 1 GiB budget, with ample free memory."""
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)


def _lending(started, release):
    with db.memory_headroom("synthetic lender"):
        started.set()
        release.wait(30)


def test_a_writer_commits_while_another_thread_borrows(machine):
    db.x("create table if not exists loan_probe(i integer)")
    started, release = threading.Event(), threading.Event()
    lender = threading.Thread(target=_lending, args=(started, release))
    lender.start()
    try:
        assert started.wait(10) and _limit() == "4.0 GiB"
        committed = threading.Event()

        def write():
            with db.transaction():
                db.x("insert into loan_probe values (1)")
            committed.set()
        writer = threading.Thread(target=write)
        writer.start()
        assert committed.wait(10), "a writer that does not borrow waited for the loan"
        writer.join()
    finally:
        release.set()
        lender.join()
    assert _limit() == "1.0 GiB" and db.q_raw("select count(*) n from loan_probe")[0]["n"] == 1


def test_two_borrowers_take_turns(machine):
    started, release = threading.Event(), threading.Event()
    lender = threading.Thread(target=_lending, args=(started, release))
    lender.start()
    borrowed = threading.Event()

    def borrow():
        with db.memory_headroom("synthetic second"):
            borrowed.set()
    second = threading.Thread(target=borrow)
    try:
        assert started.wait(10)
        second.start()
        assert not borrowed.wait(1), "a second borrower borrowed during the first loan"
    finally:
        release.set()
        lender.join()
    assert borrowed.wait(10)
    second.join()
    assert _limit() == "1.0 GiB"


def test_a_refused_reset_is_tried_again_and_nothing_is_raised_meanwhile(machine, monkeypatch):
    real, refusing = db._set_memory_limit, [True]

    def set_limit(c, limit):
        if refusing[0] and limit == GiB:
            raise db.duckdb.OutOfMemoryException("synthetic: the engine cannot free the buffers")
        real(c, limit)
    monkeypatch.setattr(db, "_set_memory_limit", set_limit)
    monkeypatch.setattr(db, "headroom_bytes", lambda current, **_how: current if current >= 3 * GiB else 3 * GiB)
    with db.memory_headroom("synthetic") as budget:
        assert budget == 3 * GiB
    assert _limit() == "3.0 GiB"  # the reset was refused: high for the time being
    # Still refused: the next loan puts back nothing and raises nothing further.
    monkeypatch.setattr(db, "headroom_bytes", lambda current, **_how: 4 * GiB)
    with db.memory_headroom("synthetic") as budget:
        assert budget == 3 * GiB and _limit() == "3.0 GiB"
    assert _limit() == "3.0 GiB"
    # Once the engine lets go, the next loan puts back the budget first, then lends.
    refusing[0] = False
    with db.memory_headroom("synthetic") as budget:
        assert budget == 4 * GiB and _limit() == "4.0 GiB"
    assert _limit() == "1.0 GiB"


def test_a_loan_is_never_awaited_after_the_read_admission(machine):
    with db._read_admission:
        with pytest.raises(RuntimeError, match="loans_lock_after_read_admission"):
            with db.memory_headroom("synthetic"):
                pass
    db.lock_violations.clear()


def test_under_the_writers_lock_a_loan_is_taken_only_where_free(machine):
    """The startup's rebuilds run while ``con`` opens the database under the writers' lock: they borrow
    where no other borrower holds the loan and never wait for one (that would be the wrong order)."""
    with db._lock:
        with db.memory_headroom("synthetic startup") as budget:
            assert budget == 4 * GiB
    assert _limit() == "1.0 GiB"
    started, release = threading.Event(), threading.Event()
    lender = threading.Thread(target=_lending, args=(started, release))
    lender.start()
    try:
        assert started.wait(10)
        with db._lock:
            with db.memory_headroom("synthetic startup") as budget:
                assert budget is None
    finally:
        release.set()
        lender.join()
    assert db.lock_violations == []


def test_the_writers_lock_is_never_taken_after_the_read_admission(database):
    with db._read_admission:
        with pytest.raises(RuntimeError, match="writers_lock_after_read_admission"):
            with db._lock:
                pass
    db.lock_violations.clear()


def test_a_borrower_that_lends_nothing_keeps_no_other_waiting(machine):
    """A withdrawal while a reader's snapshot holds the admission borrows nothing (``wait=False``):
    another thread borrows at once."""
    admitted, release = threading.Event(), threading.Event()

    def reader():
        with db._read_admission:
            admitted.set()
            release.wait(30)
    holding = threading.Thread(target=reader)
    holding.start()
    borrowed = threading.Event()
    try:
        assert admitted.wait(10)
        with db.memory_headroom("synthetic withdrawal", wait=False) as budget:
            assert budget is None
            release.set()
            holding.join()

            def borrow():
                with db.memory_headroom("synthetic other"):
                    borrowed.set()
            other = threading.Thread(target=borrow)
            other.start()
            assert borrowed.wait(10), "a borrower that lent nothing kept the loans lock"
            other.join()
    finally:
        release.set()
        holding.join()
    assert _limit() == "1.0 GiB"
