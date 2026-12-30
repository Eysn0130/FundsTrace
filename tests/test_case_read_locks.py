"""Bound a lock-order cycle between independent ledger readers on Python 3.11."""
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from app import db, mirror_candidates, mirror_pairs, native
from app.services.decisions import pair_books


def _roster(case):
    return mirror_candidates.Roster(case, {})


@pytest.mark.parametrize("factory,field", [
    (pair_books.Case, "names"),
    (mirror_pairs._Classes, "reversals"),
    (lambda case: mirror_pairs._VoucherCounts(case, 1), "numbers"),
    pytest.param(_roster, "selection", marks=pytest.mark.skipif(native.core is None, reason="native roster")),
])
def test_other_instance_can_read_inside_write(database, make_case, monkeypatch, factory, field):
    first, second = (factory(make_case(f"SYN reads {i}")) for i in (1, 2))
    assert field not in vars(first) and field not in vars(second)
    pending = threading.Event()
    entered = threading.Event()
    writer = threading.current_thread()
    worker = None
    acquire = db._lock.acquire

    def watched(blocking=True, timeout=-1):
        if threading.current_thread() is worker and not pending.is_set():
            assert blocking and not acquire(False)
            pending.set()
            # While the writer owns the DB lock, the other instance must be
            # able to reach its own DB call. Break the cycle if it cannot.
            if not entered.wait(3):
                raise TimeoutError("the writer could not enter its independent reader")
        elif threading.current_thread() is writer and pending.is_set():
            entered.set()
        return acquire(blocking, timeout)

    def read():
        nonlocal worker
        worker = threading.current_thread()
        return getattr(first, field)

    monkeypatch.setattr(db._lock, "acquire", watched)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db._lock:
            future = pool.submit(read)
            assert pending.wait(5)
            inside = getattr(second, field)
            assert entered.is_set()
        outside = future.result(timeout=5)
    assert getattr(first, field) is outside
    assert getattr(second, field) is inside


def test_only_successful_reads_belong_to_this_instance(monkeypatch):
    calls = []

    def names(case):
        calls.append(case)
        if len(calls) == 1:
            raise LookupError("interrupted")
        return {"SYN": {str(len(calls))}}

    monkeypatch.setattr(pair_books, "holder_names", names)
    book = pair_books.Case(1, revision="SYN-A")
    with pytest.raises(LookupError, match="interrupted"):
        _ = book.names
    assert "names" not in vars(book)
    current = book.names
    assert book.names is current and current == {"SYN": {"2"}}
    assert pair_books.Case(1, revision="SYN-B").names == {"SYN": {"3"}}
    assert pair_books.Case(2, revision="SYN-A").names == {"SYN": {"4"}}
    assert calls == [1, 1, 1, 2] and book.names is current


def test_a_late_read_cannot_attach_its_serials_to_a_different_result(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    entered, finish = threading.Event(), threading.Event()
    current = threading.current_thread()

    transaction = threading.local()
    held = SimpleNamespace(owned=True)
    transaction.after, transaction.depth = [], 1

    class Reading:
        def __init__(self):
            self.own = 2 if threading.current_thread() is current else 1

        def collect(self, page):
            assert page == [2]
            if self.own == 1:
                transaction.after, transaction.depth = [], 1

        def complete(self):
            if self.own == 1:
                entered.set()
                assert finish.wait(5)
            return [], [], [], [self.own]

        def literals(self):
            return {}

        def reused(self, representatives, ignored):
            return [self.own]

    # Both calls enter before either succeeds. The faster result wins,
    # including its auxiliary serial reader and transaction ownership.
    def rows(sql, *args, **kwargs):
        return nullcontext(iter([[2]] if "from synthetic " in sql else []))

    synthetic = SimpleNamespace(raw_rows=rows, _transaction_state=transaction,
                                _lock=SimpleNamespace(_is_owned=lambda: held.owned))
    monkeypatch.setattr(mirror_candidates, "db", synthetic)
    monkeypatch.setattr(mirror_candidates, "native",
                        SimpleNamespace(core=SimpleNamespace(MirrorRoster=Reading)))
    monkeypatch.setattr(mirror_candidates, "_eligible", lambda _: True)
    monkeypatch.setattr(mirror_candidates, "_sparse", lambda *_: None)
    monkeypatch.setattr(mirror_candidates.mirror_relations, "comparison_source",
                        lambda *a, **kw: ("synthetic", []))
    roster = _roster(1)
    assert roster.retained(1) is None
    with ThreadPoolExecutor(max_workers=1) as pool:
        late = pool.submit(getattr, roster, "selection")
        try:
            assert entered.wait(5)
            first = roster.selection
            assert first[3] == [2]
        finally:
            finish.set()
        assert late.result(timeout=5) is first
    assert roster.selection is first
    assert roster.repeated(lambda n: n) == frozenset(first[3])

    assert roster.retained(1).own == 2
    assert roster.retained(2) is None
    transaction.depth = 0
    assert roster.retained(1) is None
    transaction.depth = 1
    held.owned = False
    assert roster.retained(1) is None
    held.owned = True
    transaction.after = []  # equal contents, different write
    assert roster.retained(1) is None
