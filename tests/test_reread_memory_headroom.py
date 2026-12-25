"""An upgrade re-read's write runs with memory headroom and leaves the case whole when it fails (RR, 2026-12-11).

The write keeps a case's new and withdrawn rows in one transaction; under the
interactive 1 GiB budget its queries ran at the limit. It now runs under
``db.memory_headroom`` (up to a quarter of physical memory, at most 4 GiB, never
below the current budget), reset however it ends. A write that fails rolls
back whole: the old batches, flows, links and reading labels stay, and the
comparison tables are dropped after the rollback, so an aborted transaction
records no second (cleanup) failure. Synthetic statements only.
"""
import io
import json
import threading
import time

import pytest

from app import db, diagnostics
from app.services import imports, upgrade_reread
from test_upgrade_reread import revert_current, HEADER, ROWS, load, status, upgrade

GiB = 1024**3


def _limit():
    return db.q_raw("select memory_limit from pragma_database_size()")[0]["memory_limit"]


@pytest.fixture(autouse=True)
def _available_memory(monkeypatch):
    """The machine-size and restoration controls run with ample free memory.

    The ledgers of a written case are read afterwards in the background under a loan of its own. It is
    off here, so that the budget seen after a write is the one that write left, whatever the threads do;
    ``test_the_ledger_reading_after_a_write_returns_its_own_loan`` has it on."""
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "off")


def test_the_ledger_reading_after_a_write_returns_its_own_loan(client, database, make_case, monkeypatch, machine):
    from app import account_identity
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on")
    compared, seen = account_identity._compared, []

    def observe(case_id):
        seen.append(_limit())
        return compared(case_id)
    monkeypatch.setattr(account_identity, "_compared", observe)
    load(client, make_case("Synthetic ledger reading"), HEADER + ROWS)
    assert account_identity.wait_idle(60)
    assert seen and set(seen) == {"4.0 GiB"} and _limit() == "1.0 GiB"


@pytest.fixture
def machine(database, monkeypatch, former_amount_sign_reading):
    """Run restoration paths from the earlier explicit 1 GiB budget."""
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))


@pytest.mark.parametrize("physical,expected", [(16, 4 * GiB), (8, 2 * GiB), (64, 4 * GiB), (2, 1 * GiB)])
def test_the_headroom_is_a_quarter_of_memory_at_most_4_gib_never_below_the_budget(monkeypatch, physical, expected):
    monkeypatch.setattr(db, "_engine_memory", int(physical * GiB * 0.8))
    assert db.headroom_bytes(1 * GiB) == expected
    monkeypatch.setattr(db, "_engine_memory", None)
    assert db.headroom_bytes(1 * GiB) == 1 * GiB


def test_available_memory_counts_only_used_buffers_and_never_rounds_up(monkeypatch):
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * .8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 4 * GiB)
    # Only 2 GiB of growth is available. A partly used budget is not cash in hand.
    assert db.headroom_bytes(2 * GiB, used=0) == 2 * GiB
    assert db.headroom_bytes(2 * GiB, used=GiB - 1) == 2 * GiB + 768 * 1024**2
    assert db.headroom_bytes(2 * GiB, used=GiB) == 3 * GiB
    assert db.headroom_bytes(2 * GiB, used=2 * GiB) == 4 * GiB
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    assert db.headroom_bytes(2 * GiB, used=2 * GiB) == int(2.5 * GiB)


_KEPT = {
    "batches": "select id,filename,mode,rows_total,rows_imported,rows_skipped,rows_dup from batches where case_id=? order by id",
    "flows": "select * exclude(case_id) from flows where case_id=? order by id",
    "flow_sources": "select source_id,source_row,flow_id,disposition from flow_sources where case_id=? order by all",
    "import_sources": "select source_id,parser_version,readings_json from import_sources where case_id=? order by source_id",
    "import_records": "select source_id,record_no,disposition,reason_code,details_json from import_records where case_id=? order by all",
    "operations": "select source_id,batch_id,active from import_source_operations where case_id=? order by all",
}


def _kept(cid):
    return {name: db.q_raw(sql, [cid]) for name, sql in _KEPT.items()}


def _events():
    log = diagnostics.path()
    return [json.loads(line) for line in log.read_text(encoding="ascii").splitlines()] if log.exists() else []


def _temporary():
    return db.q_raw("select table_name from duckdb_tables() where temporary and table_name like 'reread_%'")


def _seen_limits(monkeypatch, name="_follow"):
    seen = []
    real = getattr(upgrade_reread, name)

    def spy(*args, **options):
        seen.append(_limit())
        return real(*args, **options)
    monkeypatch.setattr(upgrade_reread, name, spy)
    return seen


def _raise_memory():
    raise MemoryError("synthetic")


def _raise_duckdb_memory():
    import duckdb
    raise duckdb.OutOfMemoryException("synthetic")


def _raise_plain():
    raise RuntimeError("synthetic")


def _abort_statement():
    # The engine fails a statement: the write transaction is aborted, as an
    # out-of-memory inside a query aborts it.
    db.x("select error('synthetic')")


@pytest.mark.parametrize("failure", [_raise_memory, _raise_duckdb_memory, _raise_plain, _abort_statement],
                         ids=["memory", "duckdb-memory", "plain", "aborted-transaction"])
def test_a_write_that_fails_keeps_the_case_resets_the_budget_and_cleans_up_once(
        client, database, make_case, monkeypatch, machine, failure):
    cid = make_case(f"Synthetic re-read failure {failure.__name__}")
    load(client, cid, HEADER + ROWS)
    before, budget, seen_events = _kept(cid), _limit(), len(_events())
    upgrade(monkeypatch)
    follow = upgrade_reread._follow
    seen = []

    def failing(*args, **options):
        seen.append(_limit())
        failure()
        return follow(*args, **options)
    monkeypatch.setattr(upgrade_reread, "_follow", failing)
    upgrade_reread.run_pending()
    assert status(client, cid)["state"] == "failed"
    assert seen == ["4.0 GiB"] and _limit() == budget == "1.0 GiB"
    assert _kept(cid) == before
    codes = [event.get("code") for event in _events()[seen_events:] if event.get("event") == "import_failed"]
    assert codes == ["upgrade_reread_failed"]
    assert not _temporary()
    # A failure waits for the user, who applies the reading again.
    monkeypatch.setattr(upgrade_reread, "_follow", follow)
    assert client.post(f"/api/v1/cases/{cid}/reread/apply").status_code == 200
    upgrade_reread.wait_idle(30)
    assert status(client, cid)["state"] == "current" and _limit() == "1.0 GiB"


def test_every_way_a_write_ends_resets_the_budget(client, database, make_case, monkeypatch, machine):
    """current, unchanged, review and waiting (failures above): the budget is the one before."""
    # current: the synthetic upgrade reads the negative row anew.
    cid = make_case("Synthetic re-read current")
    load(client, cid, HEADER + ROWS)
    upgrade(monkeypatch)
    seen = _seen_limits(monkeypatch)
    upgrade_reread.run_pending()
    assert status(client, cid)["state"] == "current" and seen == ["4.0 GiB"] and _limit() == "1.0 GiB"
    # The revert restores the revision under the same headroom, and resets it.
    reverted = _seen_limits(monkeypatch, "_remap_canvases")
    assert revert_current(client, cid).status_code == 200
    assert reverted == ["4.0 GiB"] and _limit() == "1.0 GiB" and not _temporary()


def test_unchanged_review_and_waiting_writes_reset_the_budget(client, database, make_case, monkeypatch, machine):
    plain = "交易时间,本方账号,对方账号,交易金额,收付标志,币种\n2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n"
    held, busy, hold = upgrade_reread._held_at_write, upgrade_reread._busy, upgrade_reread._hold
    for outcome in ("none", "review", "waiting"):
        cid = make_case(f"Synthetic re-read {outcome}")
        load(client, cid, plain)
        monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
        monkeypatch.setattr(upgrade_reread, "_held_at_write", (lambda case_id, new_id: {("synthetic", 1)})
                            if outcome == "review" else held)
        monkeypatch.setattr(upgrade_reread, "_busy", (lambda case_id, own=(): bool(
            getattr(db._transaction_state, "depth", 0)) or busy(case_id, own)) if outcome == "waiting" else busy)
        monkeypatch.setattr(upgrade_reread, "_hold", hold)
        seen = _seen_limits(monkeypatch, "_hold")
        upgrade_reread.reread_case(int(cid))
        assert status(client, cid)["state"] == outcome
        assert seen == ([] if outcome == "waiting" else ["4.0 GiB"]) and _limit() == "1.0 GiB" and not _temporary()


def test_a_revert_failing_in_an_aborted_transaction_reports_its_own_error(
        client, database, make_case, monkeypatch, machine):
    cid = make_case("Synthetic revert failure")
    load(client, cid, HEADER + ROWS)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert status(client, cid)["state"] == "current"
    before, seen_events = _kept(cid), len(_events())
    monkeypatch.setattr(upgrade_reread, "_remap_canvases", lambda *args, **kwargs: _abort_statement())
    import duckdb
    with pytest.raises(duckdb.Error) as raised:
        upgrade_reread.revert(cid, expected_revision=status(client, cid)["revert_revision"])
    # The engine's own error, never the drop of a comparison table refused by the aborted transaction.
    assert "synthetic" in str(raised.value)
    assert _kept(cid) == before and status(client, cid)["state"] == "current"
    assert _limit() == "1.0 GiB" and not _temporary()
    assert not [event for event in _events()[seen_events:] if event.get("code") == "upgrade_reread_cleanup_failed"]


@pytest.mark.parametrize("engine,current,expected", [
    ("12.7 GiB", 1 * GiB, 4 * GiB),   # a 16 GiB machine, as the engine prints its default (truncated)
    ("6.3 GiB", 1 * GiB, 2 * GiB),    # an 8 GiB machine
    ("12.7 GiB", 512 * 1024**2, 512 * 1024**2),  # a budget set below 1 GiB is kept
    ("12.7 GiB", 6 * GiB, 6 * GiB),   # never below the current budget
])
def test_the_headroom_reads_the_engine_default_as_printed(monkeypatch, engine, current, expected):
    monkeypatch.setattr(db, "_engine_memory", db.memory_bytes(engine))
    assert db.headroom_bytes(current) == expected


def test_the_first_connection_records_the_engine_default(database, monkeypatch):
    from app import duckdb_engine
    default = db.memory_bytes(duckdb_engine.connect().execute("select current_setting('memory_limit')").fetchone()[0])
    with db._lock:
        db._con.close()
        db._con = None
        monkeypatch.setattr(db, "_engine_memory", None)
        db.con()
    assert db._engine_memory == default
    assert db.memory_bytes(_limit()) == (2 * GiB if default >= 6 * GiB else min(default, GiB))


def test_a_reset_the_engine_refuses_is_recorded_and_the_next_write_puts_the_budget_back(
        database, monkeypatch, machine):
    """Another connection (no read admission) holds memory the engine cannot free: lowering fails."""
    import duckdb
    seen = len(_events())
    other = db._connect(db.DB_PATH)
    with db.memory_headroom("synthetic") as budget:
        assert budget == 4 * GiB
        spill = other.execute("select current_setting('temp_directory')").fetchone()[0]
        other.execute("set temp_directory=''")
        other.execute("create temp table pinned as select range i, repeat('x', 100) || range s from range(15000000)")
    assert [(event["event"], event.get("code")) for event in _events()[seen:]] == [
        ("memory_headroom_reset_failed", "synthetic")]
    # High for the time being; the write's outcome is untouched.
    assert _limit() == "4.0 GiB"
    other.execute("drop table pinned")
    other.execute("set temp_directory=?", [spill])
    other.close()
    # The next write puts back the budget from before the first one.
    with db.memory_headroom("synthetic") as budget:
        assert budget == 4 * GiB and _limit() == "4.0 GiB"
    assert _limit() == "1.0 GiB"


def test_a_failed_reset_does_not_lend_stale_memory_to_a_later_constrained_write(
        database, machine, monkeypatch):
    def refuse(*args):
        raise db.duckdb.OutOfMemoryException("synthetic")

    with monkeypatch.context() as patch:
        patch.setattr(db, "_set_memory_limit", refuse)
        with db.memory_headroom("first"):
            assert _limit() == "4.0 GiB"
    assert _limit() == "4.0 GiB"
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: GiB)
    with db.memory_headroom("next") as budget:
        assert budget == GiB and _limit() == "1.0 GiB"
    assert _limit() == "1.0 GiB"


def test_a_nested_headroom_changes_nothing_and_only_memory_limit_moves(database, machine):
    settings = "select current_setting('temp_directory') t, current_setting('threads') n, current_setting('preserve_insertion_order') p"
    before = db.q_raw(settings)
    with db.memory_headroom("outer") as outer:
        assert outer == 4 * GiB and _limit() == "4.0 GiB"
        with db.memory_headroom("inner") as inner:
            assert inner == 4 * GiB and _limit() == "4.0 GiB"
        assert _limit() == "4.0 GiB"
        assert db.q_raw(settings) == before
    assert _limit() == "1.0 GiB" and db.q_raw(settings) == before


def test_the_inner_headroom_does_not_hold_the_read_admission(database, machine):
    import threading
    admitted = []

    def admit():
        if db._read_admission.acquire(timeout=5):
            admitted.append(True)
            db._read_admission.release()
    with db.memory_headroom("outer"):
        with db.memory_headroom("inner"):
            other = threading.Thread(target=admit)
            other.start()
            other.join(10)
    assert admitted == [True]


def test_a_headroom_inside_a_transaction_is_refused(database, machine):
    with db.transaction():
        with pytest.raises(RuntimeError):
            with db.memory_headroom("synthetic"):
                pass
    assert _limit() == "1.0 GiB"


@pytest.mark.parametrize("resting", [1500, 1700, 3840])
def test_a_budget_of_no_round_figure_comes_back_exact_round_after_round(database, machine, resting):
    with db._lock, db._read_admission:
        db._set_memory_limit(db.con(), resting * 1024**2)
    shown = _limit()
    for _ in range(4):
        with db.memory_headroom("synthetic"):
            assert _limit() == "4.0 GiB"
        assert _limit() == shown and db._memory_limit == resting * 1024**2
    with db._lock, db._read_admission:
        db._set_memory_limit(db.con(), GiB)

@pytest.mark.parametrize("initial,expected", [("6.3 GiB", "2.0 GiB"), ("12.7 GiB", "4.0 GiB")])
def test_new_budget_covers_the_actual_reread_and_returns_to_two_gib(
        client, database, make_case, monkeypatch, former_amount_sign_reading, initial, expected):
    monkeypatch.setattr(db, "_engine_memory", db.memory_bytes(initial))
    db._set_memory_limit(db.con(), 2 * GiB)
    cid = make_case("SYN bounded re-read")
    load(client, cid, HEADER + ROWS)
    before = _kept(cid)
    seen = _seen_limits(monkeypatch)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert status(client, cid)["state"] == "current"
    assert seen == [expected] and _limit() == "2.0 GiB"
    assert db.con().execute("select current_setting('temp_directory')").fetchone() == ("",)
    assert upgrade_reread.revert(cid, expected_revision=status(client, cid)["revert_revision"])["state"] == "reverted"
    assert _limit() == "2.0 GiB" and _kept(cid) == before


def test_large_journal_uses_one_snapshot_writer_and_restores_parallelism(
        client, database, make_case, monkeypatch, machine):
    cid = make_case("SYN memory constrained snapshot")
    load(client, cid, HEADER + ROWS)
    upgrade(monkeypatch)
    monkeypatch.setattr(db, "_engine_memory", int(8 * GiB * .8))
    db.x("set threads=3")
    snapshot = upgrade_reread._snapshot
    seen = []

    def observe(*args):
        seen.append((_limit(), db.q_raw("select current_setting('threads') n")[0]["n"]))
        return snapshot(*args)

    monkeypatch.setattr(upgrade_reread, "_snapshot", observe)
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case: 480000)
    upgrade_reread.run_pending()
    assert seen == [("2.0 GiB", 1)]
    assert db.q_raw("select current_setting('threads') n")[0]["n"] == 3
    assert _limit() == "1.0 GiB" and status(client, cid)["state"] == "current"


def test_trace_memory_failure_is_not_hidden_by_a_secondary_transaction_error(
        client, database, make_case, monkeypatch, machine):
    from app.services import imports, tracing

    cid = make_case("SYN re-read with an exhausted trace query")
    load(client, cid, HEADER + ROWS)
    prior = _kept(cid)
    unreported = set(imports._unreported)
    upgrade(monkeypatch)

    def abort(*args):
        raise db.duckdb.OutOfMemoryException("SYN bounded trace")

    with monkeypatch.context() as patch:
        patch.setattr(tracing, "after_import", abort)
        upgrade_reread.run_pending()
    failure = status(client, cid)
    assert failure["state"] == "failed" and "内存不足" in failure["message"]
    assert set(imports._unreported) == unreported and _kept(cid) == prior
    assert not _temporary() and _limit() == "1.0 GiB"
    assert client.post(f"/api/v1/cases/{cid}/reread/apply").status_code == 200
    upgrade_reread.wait_idle(30)
    assert status(client, cid)["state"] == "current"


@pytest.mark.parametrize("legacy", [False, True])
def test_withdrawal_borrows_the_import_budget_and_restores_on_failure_and_success(
        client, database, make_case, monkeypatch, machine, legacy):
    from app.services import imports

    cid = make_case("SYN withdrawal")
    source = load(client, cid, HEADER + ROWS)
    batch = db.q_raw("select batch_id from import_source_operations where source_id=?", [source])[0]["batch_id"]
    before = _kept(cid)
    original = imports._withdraw_batch

    def withdraw():
        if legacy:
            return imports.withdraw_batch(cid, batch)
        return imports.withdraw_source(cid, source, str(batch))

    def failing(*args, **kwargs):
        assert _limit() == "4.0 GiB"
        original(*args, **kwargs)
        raise RuntimeError("SYN interruption")

    with monkeypatch.context() as attempted:
        attempted.setattr(imports, "_withdraw_batch", failing)
        with pytest.raises(RuntimeError, match="SYN interruption"):
            withdraw()
    assert _limit() == "1.0 GiB" and _kept(cid) == before
    withdraw()
    assert _limit() == "1.0 GiB" and not db.q_raw("select 1 from flows where case_id=?", [cid])


def test_nested_withdrawal_failed_case_check_marks_outer_transaction_rollback_only(database):
    from app.services import imports
    from app.services.cases import ServiceError

    with pytest.raises(db.TransactionRollbackError), db.transaction():
        with pytest.raises(ServiceError, match="案件不存在"):
            imports.withdraw_batch(2147483648, 1)


@pytest.mark.parametrize("released", [True, False])
def test_a_write_short_of_memory_asks_the_local_models_to_make_way(database, monkeypatch, released):
    from contextlib import contextmanager

    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    events = []

    @contextmanager
    def hold():
        events.append("hold")
        if released:
            monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
        yield released
        events.append("release")

    monkeypatch.setattr(db, "_memory_relief", hold)
    with db.memory_headroom("test") as limit:
        assert events == [] and limit == GiB  # an ordinary write never asks
    with db.memory_headroom("test", relieve=True) as limit:
        assert events == ["hold"]
        assert limit == (4 * GiB if released else GiB)
    assert events == ["hold", "release"]
    assert db._current_limit(db.con()) == GiB


def test_on_a_small_computer_a_large_write_holds_the_models_even_with_memory_to_spare(database, monkeypatch):
    """With the full loan at hand when it starts, a model starting meanwhile would still take the write's memory."""
    from contextlib import contextmanager
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 12 * GiB)
    held = []

    @contextmanager
    def hold():
        held.append(True)
        yield True
        held.pop()

    monkeypatch.setattr(db, "_memory_relief", None)
    monkeypatch.setattr(db, "_relief_always", False)
    db.set_memory_relief(hold, always=True)
    with db.memory_headroom("test", relieve=db.GIVE_WAY) as limit:
        assert held == [True] and limit == 4 * GiB
        with db.memory_headroom("test", relieve=db.GIVE_WAY):
            assert held == [True]  # the same write asks once
    assert held == []
    with db.memory_headroom("test"):
        assert held == []  # an ordinary write never asks
    with db.memory_headroom("test", relieve=True):
        assert held == []  # nor a single decision that has its memory


@pytest.mark.parametrize("small,rows,asks", [(True, 99_999, False), (True, 100_000, db.GIVE_WAY), (False, 100_000, False),
                                             (False, 419_431, True)])
def test_a_smaller_write_already_asks_on_a_small_computer(database, make_case, monkeypatch, small, rows, asks):
    cid = make_case(f"Synthetic write of {rows} rows")
    monkeypatch.setattr(db, "_relief_always", small)
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: rows - 10)
    assert upgrade_reread.models_give_way(cid, incoming=10) == asks


def test_an_import_its_withdrawal_and_a_restore_ask_as_a_small_computer_does(client, make_case, monkeypatch):
    """The callers themselves: each asks through the row limit, not only when memory is short."""
    from contextlib import contextmanager
    monkeypatch.setattr(db, "_relief_always", True)
    monkeypatch.setattr(upgrade_reread, "SMALL_COMPUTER_ROWS", 1)
    asked, headroom = {}, db.memory_headroom

    @contextmanager
    def seen(reason, *, relieve=False, **options):
        asked.setdefault(reason, []).append(relieve)
        with headroom(reason, relieve=relieve, **options) as limit:
            yield limit

    monkeypatch.setattr(db, "memory_headroom", seen)
    cid = make_case("Synthetic write on a small computer")
    load(client, cid, HEADER + ROWS)
    assert asked["import"] and set(asked["import"]) == {db.GIVE_WAY}
    asked.clear()
    with imports._withdrawal(cid):
        pass
    assert asked == {"import": [db.GIVE_WAY]}
    asked.clear()
    from test_mirror_pending_groups import export_import
    export_import(client, cid)
    assert asked["case_package_import"] == [db.GIVE_WAY]
    # Fewer rows than the limit: only when memory is short, as before.
    asked.clear()
    monkeypatch.setattr(upgrade_reread, "SMALL_COMPUTER_ROWS", 100_000)
    export_import(client, cid)
    assert asked["case_package_import"] == [True]
    asked.clear()
    monkeypatch.setattr(db, "_relief_always", False)
    export_import(client, cid)
    assert asked["case_package_import"] == [True]


@pytest.fixture
def reading(monkeypatch):
    """A small computer: which originals are read, and whether the models are held meanwhile."""
    from contextlib import contextmanager
    held, seen = [], []

    @contextmanager
    def hold():
        held.append(True)
        try:
            yield True
        finally:
            held.pop()

    parse = imports._parse

    def parsed(*args, **options):
        seen.append(bool(held))
        return parse(*args, **options)

    monkeypatch.setattr(imports, "_parse", parsed)
    monkeypatch.setattr(db, "_memory_relief", hold)
    monkeypatch.setattr(db, "_relief_always", True)
    return held, seen


@pytest.mark.parametrize("large", [True, False])
def test_a_large_original_is_read_without_the_models_on_a_small_computer(client, make_case, monkeypatch, reading, large):
    held, seen = reading
    monkeypatch.setattr(imports, "LARGE_READING_BYTES", 10 if large else 10**9)
    monkeypatch.setattr(imports.import_preview_cache, "take", lambda _key: None)  # the confirmed import reads it anew
    cid = make_case("Synthetic large original")
    load(client, cid, HEADER + ROWS)
    assert len(seen) >= 2 and set(seen) == {large}
    for _ in range(200):  # given back last, after the import has said it is done
        if not held:
            break
        time.sleep(0.05)
    assert held == []


def test_a_reading_that_fails_gives_the_models_back(client, make_case, monkeypatch, reading):
    held, _ = reading
    monkeypatch.setattr(imports, "LARGE_READING_BYTES", 10)

    def failing(*args, **options):
        assert held
        raise RuntimeError("synthetic")

    monkeypatch.setattr(imports, "_parse", failing)
    cid = make_case("Synthetic failed reading")
    with pytest.raises(RuntimeError):
        imports._upload_sync(threading.Event(), cid, io.BytesIO((HEADER + ROWS).encode()),
                             "statement.csv", "v1")
    assert held == []


def test_the_unpacked_size_of_an_original_is_read_from_its_member_list():
    import zipfile
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.csv", b"0" * 5000)
        archive.writestr("b.xlsx", b"0" * 300)
    # A workbook under another name is measured as what it is.
    assert {imports._unpacked_size(packed, suffix) for suffix in (".zip", ".xls", "")} == {8000} and packed.tell() == 0
    assert imports._unpacked_size(io.BytesIO(b"0" * 70), ".csv") == 70
    assert imports._unpacked_size(io.BytesIO(b"0" * 70), ".rar") == 700


def test_a_write_with_the_full_loan_leaves_the_local_models_alone(database, monkeypatch):
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))

    def unexpected():
        raise AssertionError("the models were asked to make way")

    monkeypatch.setattr(db, "_memory_relief", unexpected)
    with db.memory_headroom("test", relieve=True) as limit:
        assert limit == 4 * GiB


def test_only_a_large_write_asks_the_models_to_make_way(database, make_case, monkeypatch):
    cid = make_case("Synthetic write size")
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 400_000)
    assert not upgrade_reread.large_write(cid)
    assert upgrade_reread.large_write(cid, incoming=20_000)
