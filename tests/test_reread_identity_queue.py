"""A P5 replacement is one atomic write, including withdrawal and every nested registration."""
import pytest

from app import account_identity as ledger, db
from app.services import upgrade_reread
from test_upgrade_reread import HEADER, ROWS, counted, facts, load, revert_current, status, upgrade


@pytest.mark.parametrize("interrupted", [False, True])
def test_replace_as_one_ledger_request(client, database, make_case, monkeypatch, former_amount_sign_reading, interrupted):
    case = int(make_case("SYN atomic ledger replacement"))
    load(client, case, HEADER + ROWS)
    assert ledger.wait_idle(60)
    before = facts(database, case)
    assert counted(client, case) == (2, "130.00")
    upgrade(monkeypatch)
    entries, requests = [], []
    queue = ledger._queue
    mark = ledger.read_later

    def observed(ids):
        cases = list(ids)
        if case in cases:
            entries.append((getattr(db._transaction_state, "depth", 0), db._lock._is_owned()))
        return queue(cases)

    def changed(cid):
        if cid == case:
            requests.append(getattr(db._transaction_state, "depth", 0))
        return mark(cid)

    def stop():
        assert requests
        raise RuntimeError("synthetic interruption after replacements")

    with monkeypatch.context() as check:
        check.setattr(ledger, "_queue", observed)
        check.setattr(ledger, "read_later", changed)
        if interrupted:
            check.setattr(upgrade_reread, "_diff", stop)
        result = upgrade_reread.run_pending()
        assert ledger.wait_idle(60)
        assert result == {"reread": int(not interrupted), "skipped": int(interrupted)}
        assert requests and min(requests) > 0
        assert entries == [(0, False)]
        assert ledger.unread(case) is None
        if interrupted:
            assert status(client, case)["state"] == "failed"
        else:
            assert status(client, case)["state"] == "current"
            assert counted(client, case) == (3, "150.00")
            entries.clear()
            requests.clear()
            revert_current(client, case).raise_for_status()
            assert ledger.wait_idle(60)
            assert requests and min(requests) > 0
            assert entries == [(0, False)]
            assert status(client, case)["state"] == "reverted"
    assert facts(database, case) == before
    assert counted(client, case) == (2, "130.00")
    assert not ledger.unread(case)


def test_replacements_remain_retryable_if_the_worker_cannot_start(database, make_case, monkeypatch):
    import threading

    case = int(make_case("SYN isolated worker start"))
    other = int(make_case("SYN separate write"))
    assert ledger.wait_idle(60)
    saved = threading.Thread.start
    failed = []

    def start(thread):
        if thread.name == "ledger-identity":
            failed.append(True)
            raise RuntimeError("synthetic start failure")
        return saved(thread)

    with monkeypatch.context() as fault:
        fault.setattr(threading.Thread, "start", start)
        with ledger.replacing_sources(case), db.transaction():
            with ledger.replacing_sources(case):
                ledger.read_later(case)
            ledger.read_later(case)
            assert not failed
    assert failed == [True] and ledger.wait_idle(60)
    assert case not in ledger._pending
    assert ledger.unread(case) is None
    with ledger.replacing_sources(case):
        with db.transaction():
            ledger.read_later(other)
            assert ledger._worker is not None
        assert ledger.wait_idle(60)
    assert ledger.unread(other) is None


def test_each_nested_replacement_defers_its_own_case(database, make_case, monkeypatch):
    a = int(make_case("SYN outer"))
    b = int(make_case("SYN inner"))
    assert ledger.wait_idle(60)
    starts = []
    queue = ledger._queue

    def observed(ids):
        waiting = list(ids)
        starts.extend((i, db._lock._is_owned()) for i in waiting if i in (a, b))
        return queue(waiting)

    monkeypatch.setattr(ledger, "_queue", observed)
    with ledger.replacing_sources(a):
        with db.transaction():
            with ledger.replacing_sources(b):
                ledger.read_later(a)
                ledger.read_later(b)
            ledger.read_later(a)
        assert starts == []
    assert ledger.wait_idle(60)
    assert sorted(starts) == sorted([(a, False), (b, False)])
    assert ledger.unread(a) is ledger.unread(b) is None


def test_an_idle_poll_does_not_wait_for_an_unpublished_worker(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading

    # A worker is being started. With no budget we cannot call the
    # queue idle, or wait for the starter to publish its result.
    guard = threading.Lock()
    monkeypatch.setattr(ledger, "_guard", guard)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with guard:
            assert pool.submit(ledger.wait_idle, 0).result(timeout=2) is False


def test_join_spends_only_the_time_left_after_publication(monkeypatch):
    from types import SimpleNamespace

    clock = SimpleNamespace(now=1.0)
    spent = []

    class Guard:
        def acquire(self, *, timeout):
            spent.append(("reserve", timeout))
            clock.now += 0.25
            return True

        def release(self):
            pass

        def __enter__(self):
            self.acquire(timeout=-1)

        def __exit__(self, *args):
            self.release()

    def join(timeout):
        spent.append(("join", timeout))
        clock.now += timeout

    monkeypatch.setattr(ledger, "monotonic", lambda: clock.now)
    monkeypatch.setattr(ledger, "_guard", Guard())
    monkeypatch.setattr(ledger, "_worker", SimpleNamespace(join=join))
    assert ledger.wait_idle(1) is False
    assert spent == [("reserve", 1.0), ("join", 0.75), ("reserve", 0.0)]
