"""Whole-case rebuilds outside an import borrow write headroom (P5, 2026-12-16), and a large case's run as an import's."""
import threading

import pytest

from app import db, evidence_resolution, mirror_pairs
from app.services import imports, upgrade_reread
from test_cross_source_support import withdraw
from test_mirror_pending_groups import LATER, decide, pending, setup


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
        source = inspect.getsource(function)
        assert "db.case_headroom(" in source and "db.case_transaction(" in source, function.__qualname__


def test_no_operation_borrows_for_a_whole_case_and_then_opens_a_plain_transaction():
    """Whatever borrows for a rebuild takes its transaction from ``case_transaction``, the review queue included."""
    import ast
    from pathlib import Path

    found = []
    for path in Path(db.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.With):
                entered = [ast.unparse(item.context_expr) for item in node.items]
                if any("case_headroom(" in item for item in entered):
                    found.append(path.name)
                    assert any("case_transaction(" in item for item in entered), (path, entered)
                    assert not any("db.transaction()" in item for item in entered), (path, entered)
    assert len(found) == 9


LARGE_CASE = ("1", {"join_order", "build_side_probe_side"})


@pytest.fixture
def policies(database, monkeypatch):
    """(threads, optimizers off) at each rebuild of the two-ledger pairs."""
    seen, rebuild = [], mirror_pairs.rebuild
    monkeypatch.setattr(db.write_resources, "idle_cpus", lambda: 4)  # an import takes no more threads than are idle
    monkeypatch.setattr(db, "_write_growth", lambda: 8 * 1024**3)  # nor than the spare memory of this computer allows

    def spy(case_id):
        threads, off = db.con().execute(
            "select current_setting('threads')::varchar,current_setting('disabled_optimizers')").fetchone()
        seen.append((threads, set(off.split(",")) & LARGE_CASE[1]))
        return rebuild(case_id)

    monkeypatch.setattr(mirror_pairs, "rebuild", spy)
    return seen


def _stale_card_projection(cid):
    db.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
    evidence_resolution.ensure_card_projection()


@pytest.mark.parametrize("large", [True, False])
@pytest.mark.parametrize("operation", ["card_projection", "pairs_policy", "pair_decision", "withdrawal"])
def test_a_large_cases_rebuild_runs_as_an_imports_does(client, make_case, monkeypatch, policies, operation, large):
    cid, sources = setup(client, make_case, "Synthetic large rebuild", ["2026-01-02 10:00:00"], [LATER])
    [group] = pending(client, cid)["mirror_pending"]
    with db._lock:  # A background reading of ledger identities may use the connection.
        resting = db.con().execute("select current_setting('threads')::varchar").fetchone()[0]
    assert resting != LARGE_CASE[0]
    if large:
        monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**7)
    policies.clear()
    if operation == "card_projection":
        _stale_card_projection(cid)
    elif operation == "pairs_policy":
        db.x("update mirror_state set policy='' where case_id=?", [cid])
        mirror_pairs.ensure()
    elif operation == "pair_decision":
        assert decide(client, cid, group, "same").status_code == 200
    else:
        assert withdraw(client, cid, sources[0]) == 200
    assert policies
    if large or operation == "pairs_policy":
        assert policies == [LARGE_CASE] * len(policies)
    else:
        assert policies == [(resting, LARGE_CASE[1] if operation == "withdrawal" else set())] * len(policies)
    with db._lock:  # A background reading of ledger identities may use the connection.
        assert db.con().execute("select current_setting('threads')::varchar").fetchone()[0] == resting


@pytest.mark.parametrize("records,borrowed,alone", [(300_000, True, False), (300_000, False, True), (1_000_000, True, True)])
def test_a_case_is_large_against_the_budget_the_operation_holds(database, make_case, monkeypatch, records, borrowed, alone):
    """1.4 GiB of records: too many for the resting 1 GiB, not for the 4 GiB lent."""
    from contextlib import nullcontext

    GiB = 1024**3
    cid = make_case("Synthetic budget in force")
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: records)
    with db.case_headroom("pair_decision", cid, relieve=False) if borrowed else nullcontext(), db.case_transaction(cid):
        threads = db.con().execute("select current_setting('threads')::varchar").fetchone()[0]
    assert (threads == "1") is alone


@pytest.mark.parametrize("large", [True, False])
def test_a_large_cases_revert_runs_as_an_imports_does(database, make_case, monkeypatch, large):
    cid, seen, row = make_case("Synthetic large revert"), [], upgrade_reread._row

    def spy(case_id):
        seen.append(db.con().execute("select current_setting('threads')::varchar").fetchone()[0])
        return row(case_id)

    monkeypatch.setattr(upgrade_reread, "_row", spy)
    monkeypatch.setattr(db.write_resources, "idle_cpus", lambda: 4)
    if large:
        monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**7)
    with pytest.raises(upgrade_reread.ServiceError):
        upgrade_reread.revert(cid, expected_revision="SYN")
    assert (seen[0] == "1") is large


@pytest.mark.parametrize("large,busy", [(True, True), (True, False), (False, True), (False, False)])
def test_a_large_withdrawal_waits_a_while_for_a_reader_and_then_goes_on(client, make_case, monkeypatch, policies, large, busy):
    """A reader that ends lets it take the settings a large case needs; one that does not never stops it."""
    cid, sources = setup(client, make_case, "Synthetic large withdrawal", ["2026-01-02 10:00:00"], [LATER])
    if large:
        monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10**7)
    waited, admission = [], db._read_admission

    class Admission:
        def acquire(self, blocking=True, timeout=-1):
            if blocking and threading.current_thread().name != "ledger-identity":  # its own loans, beside the withdrawal
                waited.append(timeout)
            return False if busy else admission.acquire(blocking, timeout)

        def __getattr__(self, name):
            return getattr(admission, name)

        def __enter__(self):
            return admission.__enter__()

        def __exit__(self, *args):
            return admission.__exit__(*args)

    policies.clear()
    monkeypatch.setattr(db, "_read_admission", Admission())
    assert withdraw(client, cid, sources[0]) == 200
    # Asked for the loan and, once it is lent, for the settings; a reader that does not end is waited for once.
    assert waited == [imports.READER_WAIT_SECONDS if large else 0] * (1 if busy else 2) and policies
    # The planner's order is left out of every import; one thread only of a large one.
    assert policies[0][1] == (set() if busy else LARGE_CASE[1])
    assert (policies[0][0] == "1") is (large and not busy)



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
