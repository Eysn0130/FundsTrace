# -*- coding: utf-8 -*-
"""DuckDB 存储层：连接、建表、旧库迁移、线程安全的通用查询"""
import datetime
import decimal
import json
import os
import re
import sys
import threading
import time
from contextlib import ExitStack, contextmanager, nullcontext, suppress

import duckdb

from . import disk_space, duckdb_engine, foreground, write_resources
from .paths import ROOT, BUNDLE_DIR, DATA_DIR

DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "fund.duckdb"

LOCK_CHECKS = os.environ.get("FUND_DB_LOCK_CHECKS") in ("raise", "report")
lock_violations = []  # (kind, site) seen under LOCK_CHECKS; the test run fails on any
_reported = set()
_APP_DIR = os.path.dirname(os.path.abspath(__file__)) + os.sep


def _violation(kind, *, product_only=False):
    """A database use that can wait on itself: tests fail on it, the product records it once a site.
    With ``product_only``, only a use from the application's own code counts (a test may use the
    connection of its own single thread directly)."""
    # The nearest caller outside this module (and contextlib): cheap, since a use the product
    # already recorded returns here on every call.
    frame = sys._getframe(1)
    while frame is not None and (frame.f_code.co_filename == __file__
                                 or frame.f_code.co_filename.endswith("contextlib.py")):
        frame = frame.f_back
    filename = frame.f_code.co_filename if frame is not None else "?"
    if product_only and not filename.startswith(_APP_DIR):
        return
    site = f"{os.path.basename(filename)}:{frame.f_lineno if frame is not None else 0}"
    if LOCK_CHECKS:
        lock_violations.append((kind, site))
        if os.environ.get("FUND_DB_LOCK_CHECKS") == "raise":
            raise RuntimeError(f"{kind} at {site}")
        return
    if (kind, site) not in _reported:
        _reported.add((kind, site))
        from . import diagnostics
        diagnostics.record("database_lock_order", code=kind, site=site)


class _WritersLock:
    """The writers' lock. Taken within a read snapshot it waits for a writer that waits for the snapshot
    to end (``read_snapshot`` holds ``_read_admission``, which a writer takes after this lock)."""

    def __init__(self):
        self._inner = threading.RLock()
        self._parting = threading.Lock()  # taken by the holder to let go, and to look at who holds it
        self.owner = None  # the ident of the thread holding it, None while free
        self._depth = 0

    def acquire(self, blocking=True, timeout=-1):
        if in_read_snapshot():
            _violation("writers_lock_in_read_snapshot")
        elif (_read_admission._is_owned() or _brief_admission._is_owned()) and not self._inner._is_owned():
            _violation("writers_lock_after_read_admission")
        return self._take(blocking, timeout)

    def _take(self, blocking, timeout):
        acquired = self._inner.acquire(blocking=False)
        if not acquired and blocking:
            with foreground.waiting():
                if timeout != -1 or foreground.patient():
                    acquired = self._inner.acquire(timeout=timeout)
                else:  # A request does not wait for background work that holds the lock for minutes (``pages_beside``).
                    since = time.monotonic()
                    while not (acquired := self._inner.acquire(timeout=0.1)):
                        since = foreground.waited(self.owner, since)
        if acquired:
            foreground.begun()
            if self.owner == threading.get_ident():
                self._depth += 1
            else:
                self.owner, self._depth = threading.get_ident(), 1
        return acquired

    def release(self):
        # Changed only by the holder, before it lets go.
        if self.owner == threading.get_ident():
            self._depth -= 1
            if not self._depth:
                with self._parting:
                    self.owner = None
        self._inner.release()

    @contextmanager
    def held_by(self, owner):
        """Whether the thread ``owner`` holds the lock; it does not let go of it within the block."""
        with self._parting:
            yield self.owner == owner

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()

    def _is_owned(self):
        return self._inner._is_owned()


class _LoansLock(_WritersLock):
    """Held for one memory loan (``memory_headroom``): the budget is the instance's, so one borrower
    at a time. Taken before the writers' lock, never after it or within a read snapshot: the order is
    loans, writers, read admission, so a borrower that waits for another holds nothing a writer
    needs, and a writer that does not borrow never waits for a loan."""

    def acquire(self, blocking=True, timeout=-1):
        # A try that does not wait cannot wait on itself: it is taken in any order (``memory_headroom``).
        if blocking and not self._inner._is_owned():
            if in_read_snapshot():
                _violation("loans_lock_in_read_snapshot")
            elif _lock._is_owned():
                _violation("loans_lock_after_writers_lock")
            elif _read_admission._is_owned():
                _violation("loans_lock_after_read_admission")
        return self._take(blocking, timeout)


_lock = _WritersLock()
_loans = _LoansLock()
_con = None
_closed = False  # set by close(): the process ends its database and no thread opens it again
_transaction_state = threading.local()
_read_state = threading.local()
_read_ready = None
_read_admission = threading.RLock()
# Readers of a few rows (``brief_snapshot``). Taken after read admission and held for milliseconds.
_brief_admission = threading.RLock()


@contextmanager
def _between_readers():
    """No private reader is open within the block: settings of the shared instance change here."""
    with _read_admission, _brief_admission:
        yield


@contextmanager
def _lock_between_readers():
    """The writers' lock and no private reader open: gives the connection, for settings of the shared instance.

    A read may last minutes. The one open now is waited for without the writers' lock, so that whoever changes no such
    setting reads and writes meanwhile. Only once: if another writer has the lock then, this one waits for its turn and
    for the readers with the lock in hand, or a steady run of pages and writes would keep it away. A caller that holds
    the lock already waits with it."""
    waits = not _lock._is_owned()
    with ExitStack() as held:
        held.enter_context(_lock)
        con()  # Opened before the admission, which its own rebuilds take.
        if waits and _read_admission.acquire(blocking=False):
            held.callback(_read_admission.release)
        elif waits:
            held.pop_all().close()
            with _read_admission:
                # The lock comes before the admission: here it is only tried, never waited for.
                if _lock._take(False, -1):
                    held.callback(_lock.release)
                    held.enter_context(_read_admission)
            if not _lock._is_owned():
                held.enter_context(_lock)
        with _between_readers():
            yield con()


_resting_policy = None  # (connection, disabled optimizers, threads) to put back, while an import's are in force


def _rest():
    """Put the settings back that an import changed. Called under the writers' lock, between the readers."""
    global _resting_policy
    if _resting_policy is not None and _resting_policy[0] is _con:
        c, (_, optimizers, threads) = con(), _resting_policy
        c.execute("set disabled_optimizers=?", [optimizers])
        if c.execute("select current_setting('threads')").fetchone()[0] != threads:
            c.execute("set threads=?", [threads])
    _resting_policy = None


def _rest_now():
    """``_rest`` where no page is open: the holder of the writers' lock does not wait for one."""
    if _read_admission.acquire(blocking=False):
        try:
            with _brief_admission:
                _rest()
        finally:
            _read_admission.release()


def _rest_later():
    """``_rest`` once the open page has ended, where ``_rest_now`` could not. Writers go on meanwhile; an import among
    them runs under its own settings and puts back the same ones. If that import has its turn first, this one, already
    committed, returns after it."""
    if _resting_policy is not None:
        try:
            with _lock_between_readers():
                _rest()
        except RuntimeError:
            if not _closed:  # The settings ended with the database.
                raise


def _connect(path):
    # This must be set at open, before DuckDB creates a 2.0-only file.
    # Readers sharing the same instance must use an identical configuration.
    # Disable overflow before WAL recovery as well as before normal writes.
    connection = duckdb_engine.connect(str(path), config={"storage_compatibility_version": "v1.5.0", "temp_directory": ""})
    try:
        # Local to each connection. Native query progress must never share
        # stdout with the startup protocol or a recovery process's JSON.
        connection.execute("set enable_progress_bar_print=false")
        return connection
    except Exception:
        connection.close()
        raise


def in_read_snapshot():
    return getattr(_read_state, "connection", None) is not None


def _require_writable():
    if in_read_snapshot():
        raise RuntimeError("Write/shared connection access is forbidden in a read snapshot")


def _require_snapshot_entry():
    if in_read_snapshot() or getattr(_transaction_state, "depth", 0):
        raise RuntimeError("Cannot nest a read snapshot or enter from a write transaction")


@contextmanager
def read_lock():
    """Keep the normal lock unless this thread already owns a private snapshot."""
    if in_read_snapshot():
        yield
    else:
        with _lock:
            yield


def after_db_scope(callback, *args):
    """Persist an independent observation after the outer transaction (even on
    rollback) or after releasing read admission. Never write from a reader."""
    if in_read_snapshot():
        _read_state.after.callback(callback, *args)
    elif getattr(_transaction_state, "depth", 0):
        _transaction_state.after.callback(callback, *args)
    else:
        callback(*args)


def brief_snapshot():
    """A read snapshot that does not wait for the pages' reads, which take turns and may each last seconds.

    Only for a few rows of small tables (the list of cases): it is outside the budget the turns keep."""
    return read_snapshot(_brief_admission)


def brief_reading():
    """The caller's own reading (a snapshot, or the writers' lock with what it wrote so far), otherwise a brief snapshot."""
    return nullcontext() if in_read_snapshot() or _lock._is_owned() else brief_snapshot()


@contextmanager
def read_snapshot(admission=None):
    """One request-owned committed reader, or the complete old locked path.

    Only unsupported READ ONLY syntax falls back. No writable private
    transaction, persistent connection or global optimizer change is used.
    """
    _require_snapshot_entry()
    ready = _read_ready
    if ready is None or ready[0] is not _con or ready[1] != DB_PATH:
        with _lock:  # Initialize before admission: writers acquire _lock first.
            con()
        ready = _read_ready
    if ready is None or ready[0] is not _con or ready[1] != DB_PATH:
        raise RuntimeError("Database initialization has not completed")
    with ExitStack() as after, admission or _read_admission:
        if ready is not _read_ready or ready[0] is not _con or ready[1] != DB_PATH:
            raise RuntimeError("Database binding changed while entering a read snapshot")
        reader = _connect(ready[1])
        try:
            if ready is not _read_ready or ready[0] is not _con or ready[1] != DB_PATH:
                raise RuntimeError("Database binding changed while opening a read snapshot")
            try:
                reader.execute("begin transaction read only")
            except duckdb.ParserException:
                # The declared unlocked dependency includes engines lacking this
                # syntax. Close before waiting for the old shared connection lock.
                unsupported, reader = reader, None
                unsupported.close()
            if reader is not None:
                _read_state.after = after
                _read_state.connection = reader
                _read_state.tables = {}
                try:
                    yield True
                finally:
                    _read_state.connection = None
                    reader.execute("rollback")
                return
        finally:
            if reader is not None:
                reader.close()
    # The unsupported path must not wait for the writer while holding admission.
    with _lock:
        yield False


def snapshot_table(name, sql, params=None):
    """Keep the rows of a SELECT for the rest of this private read snapshot, under a name its connection finds
    before the same name in the database (``case_book``)."""
    reader = _read_state.connection
    statements = reader.extract_statements(sql)
    if len(statements) != 1 or str(statements[0].type) != "StatementType.SELECT":
        raise RuntimeError("Only one SELECT is allowed in a read snapshot")
    reader.execute(f'create temp table "{name}" as ' + sql, params or [])
    _read_state.tables[name] = (sql, list(params or []))


def snapshot_macro(signature, sql):
    """A table macro of this private read snapshot, found before the database's macro of the same name (``case_book``)."""
    _read_state.connection.execute(f"create temp macro {signature} as table " + sql)


def snapshot_tables():
    """What this thread's read snapshot keeps: ``{name: (sql, params)}``."""
    return _read_state.tables if in_read_snapshot() else {}


def restart_snapshot():
    """Leave a failed snapshot for a new one, without the tables kept in it. Only before any fact was read of it."""
    reader = _read_state.connection
    reader.execute("rollback")
    reader.execute("begin transaction read only")
    _read_state.tables = {}


class TransactionRollbackError(RuntimeError):
    """A nested failure prevented the enclosing transaction from committing."""


_MEMORY_UNITS = {'byte': 1, 'bytes': 1, 'KiB': 1024, 'MiB': 1024**2,
                 'GiB': 1024**3, 'TiB': 1024**4, 'PiB': 1024**5, 'EiB': 1024**6}
# The engine's default buffer budget as first read in this process (bytes), None until then.
_engine_memory = None
# (Exact temporary limit, memory-based thread cap), owned by the outer writer under _lock.
_active_headroom = None
# The budget this module set, in exact bytes, and the text the engine shows for it;
# the text of a raise a failed reset left in force (``memory_headroom``).
_memory_limit = _memory_text = _headroom_text = None
# Retain the original ceilings even when the machine is idle.
HEADROOM_SHARE = decimal.Decimal(1) / 4
HEADROOM_CAP = 4 * 1024**3


def memory_bytes(text):
    """Bytes of a DuckDB memory setting as the engine prints it ("1.0 GiB")."""
    amount, unit = text.split()
    return int(decimal.Decimal(amount) * _MEMORY_UNITS[unit])


def spare_memory():
    """Memory another buffer may borrow now: at most half of what is available,
    leaving at least 1 GiB for Python, the local models and other applications.
    Unknown means none."""
    available = write_resources.available_bytes() or 0
    return max(0, min(available // 2, available - 1024**3))


def _write_growth():
    return spare_memory()


def headroom_bytes(current, *, used=0, growth=None):
    """The buffer budget a long write runs under: never below ``current`` (bytes).

    A budget set below the interactive 1 GiB (by an operator, say) is kept: it is not raised.
    """
    if not _engine_memory or current < 1024**3:
        return current
    physical = decimal.Decimal(_engine_memory) / decimal.Decimal("0.8")
    # The engine prints its default truncated ("12.7 GiB" on 16 GiB): the share is
    # rounded to 256 MiB, capping a 16 GiB machine at 4 GiB and an 8 GiB one at 2 GiB.
    step = 256 * 1024**2
    share = int((physical * HEADROOM_SHARE / step).to_integral_value(rounding=decimal.ROUND_HALF_UP)) * step
    # The unfilled part of the resting limit is still available to the OS.
    # Only add buffers actually in use to the permitted growth, rounding down.
    if growth is None:
        growth = _write_growth()
    reachable = (min(current, used) + growth) // step * step
    return max(current, min(share, HEADROOM_CAP, reachable))


def headroom_offer():
    """The budget a long write that has the local models make way would get now, without borrowing it."""
    return headroom_bytes(_memory_limit or _engine_memory or 0, used=0, growth=_write_growth())


def _limit_text(c):
    return c.execute("select current_setting('memory_limit')").fetchone()[0]


def _set_memory_limit(c, limit):
    """Set the buffer budget to exactly ``limit`` bytes and remember it.

    The engine prints its budget with one truncated decimal ("1.4 GiB" for
    1500 MiB): read back and set again, a budget would fall a step each time.
    This module keeps the exact bytes and the text the engine shows for them;
    a budget showing other text was changed elsewhere and is read as shown.
    """
    global _memory_limit, _memory_text
    c.execute(f"set memory_limit='{int(limit)}B'")
    _memory_limit, _memory_text = int(limit), _limit_text(c)


def _current_limit(c):
    """The budget in force, in exact bytes when this module set it."""
    text = _limit_text(c)
    if _memory_limit is not None and text in (_memory_text, _headroom_text):
        # Ours: the resting budget, or a raise a failed reset left behind,
        # which the resting budget is still meant to replace.
        return _memory_limit
    return memory_bytes(text)


# The thread holding the current loan (memory_headroom), None without one.
_headroom_thread = None
# A context factory that releases other local memory for one long write
# (the local models: model_runtime.hold_for_write); it yields True once released.
_memory_relief = None
# On a computer too small for all the models at once a write that passes ``GIVE_WAY`` asks also with memory to spare
# when it starts: a model that started meanwhile would take that memory from it (upgrade_reread.models_give_way).
_relief_always = False
GIVE_WAY = "give_way"


def set_memory_relief(factory, *, always=False):
    """Install (or clear, with None) the release for long writes short of memory, or for every large one (``always``: a small computer)."""
    global _memory_relief, _relief_always
    _memory_relief, _relief_always = factory, always


@contextmanager
def models_away(reason: str):
    """On a small computer, keep the local models stopped for a long step that is no write (reading a large original);
    nested in or around ``memory_headroom`` it asks nothing more. Elsewhere, or when the release fails, nothing."""
    with ExitStack() as relief:
        if _relief_always and _memory_relief is not None:
            try:
                relief.enter_context(_memory_relief())
            except Exception as error:  # noqa: BLE001 - the step goes on beside the models, as it did before
                from . import diagnostics
                diagnostics.record("memory_relief_failed", error=error, code=reason)
        yield


@contextmanager
def memory_headroom(reason: str, *, relieve=False, wait=True):
    """Raise DuckDB's buffer budget for one long write and put back the value it had before.

    An upgrade re-read keeps a whole case's new and withdrawn rows in one
    transaction; under the interactive 1 GiB budget its queries run at the
    limit (review of the RR investigation, 2026-12-11). The budget is global
    to the instance, so it is set and reset as ``import_transaction`` sets its
    optimizer policy: under the write lock and read admission, outside any SQL
    transaction (inside one this raises; also after a transaction a query
    aborted). Only ``memory_limit`` changes, to exact bytes (``_set_memory_limit``).
    Nested, the inner context changes nothing and does not hold the read
    admission while it runs. A failed reset (the engine refuses to lower a
    budget it cannot free) is recorded with ``reason`` and never changes the
    write's outcome: the budget is high for the time being, and the next
    re-read or revert, or a restart, puts back the one from before.
    A read snapshot open elsewhere (which a reader may keep until this write
    returns) is waited for no longer than ``wait`` seconds (True: until it
    closes; False: not at all): then nothing is borrowed, and the context
    yields None.
    """
    global _active_headroom, _headroom_text
    _require_writable()
    relief = ExitStack()
    # A large write (``relieve``) short of the full loan, or one that passes
    # ``GIVE_WAY``, asks the local models to make way first, held until it ends. Asked before taking the lock where
    # the caller does not hold it already: stopping the models can take seconds
    # (at most 5 for each process, model_runtime.hold_for_write), and readers
    # are not kept waiting for it. Ordinary writes never ask: the background
    # review would reload.
    # Only this thread's own loan makes it nested: another thread's loan, read
    # outside the lock, says nothing of the budget this write will find.
    if (relieve and _memory_relief is not None and _headroom_thread != threading.get_ident()
            and not getattr(_transaction_state, "depth", 0)):
        resting = _memory_limit or 0
        if relieve == GIVE_WAY or (resting >= 1024**3 and headroom_bytes(resting, used=0, growth=_write_growth())
                              < headroom_bytes(resting, used=resting, growth=HEADROOM_CAP)):
            try:
                relief.enter_context(_memory_relief())
            except Exception as error:  # noqa: BLE001 - a failed release only forgoes the loan
                from . import diagnostics
                diagnostics.record("memory_relief_failed", error=error, code=reason)
    try:
        # The loan, not the writers' lock, is held while it lasts: a writer that does not borrow
        # commits meanwhile, and a reader that borrows (the ledgers of a case, read one statement
        # at a time) keeps no writer waiting. Set and reset under the writers' lock.
        if getattr(_transaction_state, "depth", 0):
            raise RuntimeError("memory headroom is set outside a transaction")
        # The startup's own rebuilds hold the writers' lock (``con`` opening the database): they borrow
        # only where no other borrower holds the loan, rather than wait for it out of order.
        if not _loans.acquire(blocking=not _lock._is_owned()):
            yield None
            return
        lending = True
        try:
            if _active_headroom is not None:
                # This thread's own loan: the loans lock admits no other thread's.
                yield _active_headroom[0]
                return
            with _headroom(reason, wait=wait) as target:
                if target is None:
                    # Nothing lent (a reader's snapshot holds the admission): another borrower need not wait.
                    _loans.release()
                    lending = False
                yield target
        finally:
            if lending:
                _loans.release()
    finally:
        relief.close()
        if relieve:
            # A large write leaves its peak's objects behind: collect them now
            # rather than at the next allocation (one-time high water, 2026-12-16).
            import gc
            gc.collect()


@contextmanager
def _headroom(reason, *, wait=True):
    """memory_headroom's loan, under the loans lock; see there."""
    global _active_headroom, _headroom_text, _headroom_thread
    with ExitStack() as held:
        if wait is True:
            c, admitted = held.enter_context(_lock_between_readers()), True
        else:
            held.enter_context(_lock)
            c, admitted = con(), _read_admission.acquire(timeout=float(wait))
            if admitted:
                held.callback(_read_admission.release)
        if admitted:
            text = _limit_text(c)
            previous = _current_limit(c)
            if _memory_text is not None and text == _headroom_text:
                # A previous reset failed: put back the budget from before first. While the
                # engine still refuses, nothing is raised further and nothing is reset after.
                try:
                    with _brief_admission:
                        _set_memory_limit(c, previous)
                    _headroom_text = None
                    text = _limit_text(c)
                except Exception as error:  # noqa: BLE001 - retried by the next loan
                    from . import diagnostics
                    diagnostics.record("memory_headroom_reset_failed", error=error, code=reason)
            if _headroom_text is not None and text == _headroom_text:
                target = previous = memory_bytes(text)
                workers = 1
            else:
                growth = _write_growth()
                used = 0
                if growth and previous >= 1024**3:
                    used = c.execute("select coalesce(sum(memory_usage_bytes),0) from duckdb_memory()").fetchone()[0]
                target = headroom_bytes(previous, used=used, growth=growth)
                # Allow one worker per spare 512 MiB, bounded by both actual
                # physical headroom and the unoccupied part of the DuckDB budget.
                workers = max(1, min(growth, target - used) // (512 * 1024**2))
                if target != previous:
                    with _brief_admission:
                        c.execute(f"set memory_limit='{int(target)}B'")
            # Set before a snapshot can open: a page beside this write reads it (analysis_snapshot.beside_writes).
            _active_headroom, _headroom_thread = (target, workers), threading.get_ident()
    if not admitted:
        yield None
        return
    try:
        yield target
    finally:
        _active_headroom = _headroom_thread = None
        if target != previous:
            raised_text = None
            try:
                with _lock_between_readers() as c:
                    raised_text = _limit_text(c)
                    _set_memory_limit(c, previous)
                    _headroom_text = None
            except Exception as error:  # noqa: BLE001 - the write's outcome stands
                _headroom_text = raised_text
                from . import diagnostics
                diagnostics.record("memory_headroom_reset_failed", error=error, code=reason)


def case_headroom(reason, case_id, *, relieve=True):
    """Write headroom for an operation that rebuilds a whole case's projections.

    A large case's rebuild does not fit the resting budget, which may not
    spill. An enclosing operation (or a read snapshot) owns its budget already.
    A large case also asks the local models to make way (upgrade_reread.large_write),
    unless the caller holds them itself (``relieve=False``: a model's own decision).
    """
    if getattr(_transaction_state, "depth", 0) or in_read_snapshot():
        from contextlib import nullcontext
        return nullcontext()
    from .services.upgrade_reread import large_write
    return memory_headroom(reason, relieve=relieve and large_write(case_id))


@contextmanager
def import_transaction(*, single_thread=False):
    """Keep import joins in their declared order while new rows lack statistics.

    The outer operation owns the connection through commit/rollback and restores
    its original settings afterwards, including when a query aborts the SQL
    transaction (when SET itself is no longer allowed).
    """
    _require_writable()
    if getattr(_transaction_state, "depth", 0):
        # An enclosing operation owns both its transaction and query policy.
        with transaction() as c:
            yield c
        return
    global _resting_policy
    with ExitStack() as after, ExitStack() as held:
        # Both settings are global to the instance. Mutate them only between
        # complete private-reader lifetimes, not during optimization.
        with _lock_between_readers() as c:
            held.enter_context(_lock)
            workers = 1 if single_thread else 4
            if _active_headroom is not None and _headroom_thread == threading.get_ident() and workers > 1:
                workers = min(workers, _active_headroom[1])
                if workers > 1:
                    workers = min(workers, write_resources.idle_cpus())
            current = _con.execute(  # Not through ``as_written``, whose order would be taken for the resting one.
                "select current_setting('disabled_optimizers'),current_setting('threads')").fetchone()
            # Those of an import that still waits for a page to put them back are not the ones to go back to.
            if _resting_policy is None or _resting_policy[0] is not _con:
                _resting_policy = (_con, *current)
            _, optimizers, threads = _resting_policy
            after.callback(_rest_later)
            held.callback(_rest_now)
            c.execute("set disabled_optimizers=?", [duckdb_engine.policy(optimizers, "join_order", "build_side_probe_side")])
            if min(threads, workers) != current[1]:
                c.execute("set threads=?", [min(threads, workers)])
        with transaction() as c:
            yield c


def case_transaction(case_id):
    """The transaction of an operation that may rebuild a whole case's projections (mirror_pairs.rebuild).

    On four threads, and with the join order left to the planner, the joins behind
    ``case_effective_flows`` build the case's rows several times over: a case of 1.5 million
    records needs more than 2 GiB for one statement, and about 0.7 GiB as an import runs it.
    A case too large for the budget in force therefore runs as an import does; any other keeps
    the interactive policy. Entered inside the headroom the operation borrows (``case_headroom``).
    """
    if getattr(_transaction_state, "depth", 0) or in_read_snapshot():
        return transaction()
    from .services.upgrade_reread import serial_write
    with _lock:
        limit = _active_headroom[0] if _active_headroom is not None else _current_limit(con())
    return import_transaction(single_thread=True) if serial_write(case_id, limit) else transaction()


@contextmanager
def as_written(case_id):
    """Every query of this thread within the block joins in the order it is written, where the case is too large for
    the budget in force (``case_transaction``): what compares a file with its case, before or while it is written.

    Left to the planner, one join of a case of few large files holds every record's details in memory. The setting is
    the instance's, and a page of such a case read in the written order may hold them as well: it is therefore in force
    for one query at a time, with no page open (``_AsWritten``)."""
    from .services.upgrade_reread import serial_write
    outer = getattr(_transaction_state, "as_written", None)
    if outer is None and not in_read_snapshot():
        with _lock:
            con()
            connection = _con
            # Under an import's settings every statement joins as written already, and no page is waited for.
            if ("join_order" not in connection.execute("select current_setting('disabled_optimizers')").fetchone()[0]
                    and serial_write(case_id, _current_limit(connection))):
                _transaction_state.as_written = _AsWritten(connection)
    try:
        yield
    finally:
        _transaction_state.as_written = outer


class _AsWritten:
    """The shared connection, for a thread within ``as_written``. A page that opens during a query waits for it.
    A data frame named in a statement is not found through it: it is looked up in the frame that calls the engine."""

    _QUERY = re.compile(r"\s*(?:select|with|explain)\b", re.I)

    def __init__(self, connection):
        self._shared = connection

    def __getattr__(self, name):
        return getattr(self._shared, name)

    def execute(self, sql, *parameters):
        if not self._QUERY.match(sql):
            return self._shared.execute(sql, *parameters)
        # The setting goes through a connection of its own: a query that fails aborts the transaction of the shared one.
        with _between_readers(), self._shared.cursor() as beside:
            found = beside.execute("select current_setting('disabled_optimizers')").fetchone()[0]
            beside.execute("set disabled_optimizers=?", [duckdb_engine.policy(found, "join_order", "build_side_probe_side")])
            try:
                return self._shared.execute(sql, *parameters)
            finally:
                beside.execute("set disabled_optimizers=?", [found])


@contextmanager
def single_thread_transaction():
    """One atomic operation whose queries run on one DuckDB thread.

    For wide reads that cannot fit the budget once every thread holds its own
    vectors of long strings (the budget may not spill). Set and restored like
    ``import_transaction``'s thread count, outside any SQL transaction.
    """
    _require_writable()
    with _lock:
        if getattr(_transaction_state, "depth", 0):
            raise RuntimeError("thread count is set outside a transaction")
        c = con()
        with _between_readers():
            threads = c.execute("select current_setting('threads')").fetchone()[0]
            if threads > 1:
                c.execute("set threads=1")
        try:
            with transaction() as c:
                yield c
        finally:
            if threads > 1:
                with _between_readers():
                    c.execute("set threads=?", [threads])


def _rollback(connection):
    """End the open transaction, also while ``interrupt`` ends this thread's statements: a rollback it
    ends leaves the transaction aborted on the shared connection, and every later statement of any
    thread would fail."""
    interrupted = False
    while True:
        try:
            connection.execute("rollback")
            return
        except duckdb.InterruptException:
            interrupted = True
        except duckdb.TransactionException:
            if interrupted:
                return  # The one that was ended had already rolled back.
            raise


@contextmanager
def transaction():
    """Hold the shared connection lock for one atomic, reentrant operation.

    Nested contexts join the outer transaction. A failure escaping any nested
    context marks the whole operation rollback-only, even if its caller catches
    that failure before leaving the outer context.
    """
    _require_writable()
    with _lock, ExitStack() as after:
        c = con()
        state = _transaction_state
        outermost = getattr(state, "depth", 0) == 0
        if outermost:
            try:
                c.execute("begin transaction")
            except duckdb.InterruptException:
                # Ended after it began, or before: either way nothing stays open.
                with suppress(duckdb.TransactionException):
                    _rollback(c)
                raise
            state.after = after
            state.rollback_only = False
        state.depth = getattr(state, "depth", 0) + 1
        body_failed = False
        try:
            yield c
        except BaseException:
            body_failed = True
            state.rollback_only = True
            raise
        finally:
            state.depth -= 1
            if outermost:
                try:
                    if state.rollback_only:
                        _rollback(c)
                        if not body_failed:
                            raise TransactionRollbackError(
                                "Transaction is rollback-only because a nested operation failed"
                            )
                    else:
                        try:
                            c.execute("commit")
                        except BaseException:
                            with suppress(Exception):
                                _rollback(c)
                            raise
                finally:
                    state.rollback_only = False


# Taken to open or close the time canvases may be saved beside a long write, and for each such save.
_canvas_gate = threading.Lock()
# What such saves may still add to the engine's one budget, in characters; none outside that time. The engine
# keeps every version saved until the long write ends, and has no memory to spare for a write at its limit.
CANVASES_BESIDE = 32 * 1024**2
_canvases_beside = 0


@contextmanager
def canvases_beside():
    """Inside the transaction of a long write that uses no canvas row: until this ends, which is before that
    write commits, ``canvas_write`` does not wait for it."""
    global _canvases_beside
    with _canvas_gate:
        _canvases_beside = CANVASES_BESIDE
    try:
        yield
    finally:
        with _canvas_gate:
            _canvases_beside = 0


def canvas_write(operation, size=0):
    """``operation(connection)`` in one transaction. It may read ``cases`` and ``canvases`` and write ``canvases``
    or ``canvas_drafts``, by ``size`` characters.

    Saving a canvas needs a few rows of its own, and waited minutes while an import of a large case held the
    writers' lock. While the holder says so (``canvases_beside``) it runs on a connection of its own instead:
    nobody else can write then, a case or canvas cannot be deleted, and the two transactions share no row.
    Once what was saved beside the holder reaches ``CANVASES_BESIDE``, or memory is short, it waits as before.
    """
    _require_writable()
    if getattr(_transaction_state, "depth", 0):
        with transaction() as connection:
            return operation(connection)
    with foreground.waiting():
        taken, result = _canvas_beside(operation, size)
    if not taken:
        return result
    try:
        with transaction() as connection:
            return operation(connection)
    finally:
        _lock.release()


def _canvas_beside(operation, size):
    """(False, the result) once saved beside the holder of the writers' lock, or (True, None) holding that lock."""
    global _canvases_beside
    beside, since = True, time.monotonic()
    while not _lock.acquire(timeout=0.1 if beside else -1):
        with _canvas_gate:
            if _canvases_beside <= size:
                since = foreground.waited(_lock.owner, since)
                continue
            connection = _connect(DB_PATH)
            try:
                connection.execute("begin transaction")
                result = operation(connection)
                _canvases_beside -= size
                connection.execute("commit")
                return False, result
            except (duckdb.OutOfMemoryException, duckdb.TransactionException):
                beside = False  # Rolled back. A commit short of memory is a TransactionException.
            finally:
                connection.close()  # An open transaction is rolled back.
    return True, None


SCHEMA = """
create sequence if not exists flow_seq;
create sequence if not exists batch_seq;
create sequence if not exists case_seq;

create table if not exists flows (
    id            bigint primary key default nextval('flow_seq'),
    case_id       integer default 1,
    batch_id      bigint,
    trade_no      varchar,
    trade_time    timestamp,
    payer_name    varchar,
    payer_account varchar,
    payer_bank    varchar,
    payee_name    varchar,
    payee_account varchar,
    payee_bank    varchar,
    amount        decimal(18,2),
    balance       decimal(18,2),
    currency      varchar default 'CNY',
    summary       varchar,
    channel       varchar,
    self_account  varchar,
    self_name     varchar,
    created_at    timestamp default current_timestamp
);

create table if not exists batches (
    id            bigint primary key default nextval('batch_seq'),
    case_id       integer default 1,
    filename      varchar,
    mode          varchar,
    rows_total    bigint,
    rows_imported bigint,
    rows_skipped  bigint,
    rows_dup      bigint,
    imported_at   timestamp default current_timestamp
);

create table if not exists cases (
    id         integer primary key default nextval('case_seq'),
    name       varchar unique,
    created_at timestamp default current_timestamp
);

create table if not exists tracked_flows (
    case_id    integer,
    flow_id    bigint,
    canvas_id  integer default 0,
    tracked_at timestamp default current_timestamp,
    primary key (case_id, flow_id, canvas_id)
);

create table if not exists main_accounts (
    case_id   integer,
    account   varchar,
    name      varchar,
    source    varchar default 'manual',
    marked_at timestamp default current_timestamp,
    primary key (case_id, account)
);

create table if not exists account_ids (
    case_id    integer,
    account    varchar,
    id_no      varchar,
    updated_at timestamp default current_timestamp,
    primary key (case_id, account)
);

create table if not exists account_photos (
    case_id    integer,
    account    varchar,
    fname      varchar,
    crop_cx    double,
    crop_cy    double,
    crop_r     double,
    updated_at timestamp default current_timestamp,
    primary key (case_id, account)
);

create table if not exists focus_nodes (
    case_id integer,
    account varchar,
    scale double default 1.6,
    primary key (case_id, account)
);

-- What the user made on a canvas since it was last saved under its name. The default canvas (0) has no name and keeps
-- all of it here. ``revision`` is renewed with every write and every named save, so that a page that read an earlier
-- one cannot write over it. ``draft`` is null once the named save holds the work.
create table if not exists canvas_drafts (
    case_id integer not null,
    canvas_id bigint not null,
    draft varchar,
    revision varchar not null,
    updated_at timestamp default current_timestamp,
    primary key (case_id, canvas_id)
);

-- A traced step the rule could not decide (F31): the anchor's dot on that canvas.
create table if not exists trace_pending (
    case_id integer not null,
    canvas_id bigint not null,
    anchor_id bigint not null,
    direction varchar not null,
    reason varchar not null,
    candidate_ids varchar not null,
    recorded_at timestamp default (current_timestamp at time zone 'UTC'),
    primary key (case_id, canvas_id, anchor_id, direction)
);

-- A record the user removed from a canvas: automatic tracing never puts it back.
create table if not exists untracked_flows (
    case_id integer not null,
    canvas_id bigint not null,
    flow_id bigint not null,
    removed_at timestamp default (current_timestamp at time zone 'UTC'),
    primary key (case_id, canvas_id, flow_id)
);

-- The tracing rule a case's traced steps and dots were last decided by, and
-- whether a re-decision failed since: such a case is decided again on the
-- next start or when it is opened.
create table if not exists trace_status (
    case_id integer primary key,
    policy varchar not null,
    stale boolean not null default false,
    updated_at timestamp default (current_timestamp at time zone 'UTC')
);
-- The write of the case (analysis_state.revision) those steps were decided on.
alter table trace_status add column if not exists basis varchar;

-- An import whose automatic drawing between main accounts did not complete:
-- it is completed on the next start or opening of the case, as the import
-- would have drawn it.
create table if not exists trace_unfinished (
    case_id integer not null,
    batch_id bigint not null,
    import_id varchar,
    accounts varchar not null default '[]',
    primary key (case_id, batch_id)
);

-- A step the user traced (anchor and direction on a canvas) and the records
-- it last drew: a ledger change (a withdrawal, an import) decides it again.
create table if not exists trace_requests (
    case_id integer not null,
    canvas_id bigint not null,
    anchor_id bigint not null,
    direction varchar not null,
    drawn_ids varchar not null default '[]',
    requested_at timestamp default (current_timestamp at time zone 'UTC'),
    origin varchar not null default 'user',
    primary key (case_id, canvas_id, anchor_id, direction)
);
-- A step drawn by the automatic tracing between main accounts is kept as
-- such ('auto'): it is decided again like a traced one, without a dot.
alter table trace_requests add column if not exists origin varchar default 'user';
-- Why an automatic step that drew no longer does (its decision changed), shown in its review.
alter table trace_requests add column if not exists withdrawn varchar;
-- A local, independently verified destination or conditional range. The
-- case package has neither this runtime's decisions nor its original bytes.
alter table trace_requests add column if not exists route_receipt_json varchar;
-- In-flight canvas lease only. Replacing the request or leaving the canvas revokes it.
alter table trace_requests add column if not exists review_nonce varchar;

-- The user's judgment on an undecided traced step: the record chosen in the
-- review opened at the anchor, both bound to their original rows (or their
-- content, without one). It precedes the rule. When a chosen record is gone
-- or no longer that row, the judgment sleeps, visibly, until judged again.
-- One that names its own anchor says that no record of the case shows it.
create table if not exists trace_judgments (
    case_id integer not null,
    anchor_id bigint not null,
    direction varchar not null,
    chosen_id bigint not null,
    anchor_identity varchar not null,
    chosen_identity varchar not null,
    judged_at timestamp not null,
    state varchar not null default 'active',
    primary key (case_id, anchor_id, direction, chosen_id)
);

-- That a sentence of an original names the other party was judged, and the user took it back or answered the step
-- otherwise: the place in the cell and the original row, so that it is written on no canvas and after no new reading.
create table if not exists trace_party_refusals (
    case_id integer not null,
    cell varchar not null,
    identity varchar not null,
    primary key (case_id, cell, identity)
);

-- The original-row check of a record's counterparty, written back to the
-- record (F32), valid while the record keeps the original row it read (the
-- receipt's record identity), or else for the revision it was made at.
create table if not exists trace_verifications (
    case_id integer not null,
    flow_id bigint not null,
    analysis_revision varchar not null,
    receipt_json varchar not null,
    recorded_at timestamp default (current_timestamp at time zone 'UTC'),
    primary key (case_id, flow_id)
);

create sequence if not exists canvas_seq;

create table if not exists canvases (
    id         bigint primary key default nextval('canvas_seq'),
    case_id    integer,
    name       varchar,
    snapshot   varchar,          -- 画布快照 JSON（节点位置/线型/折点/标注位置等）
    updated_at timestamp default current_timestamp
);

create table if not exists import_sessions (
    import_id varchar primary key,
    case_id integer,
    surface varchar not null,
    filename varchar not null,
    suffix varchar not null,
    sha256 varchar not null,
    size_bytes bigint not null,
    mode varchar,
    mapping_json varchar,
    columns_json varchar,
    stage varchar default 'ready',
    done bigint default 0,
    total bigint default 0,
    request_json varchar,
    result_json varchar,
    error_code varchar,
    attempt integer default 0,
    owner_token varchar,
    source_state varchar default 'retained',
    created_at timestamp default (current_timestamp at time zone 'UTC'),
    updated_at timestamp default (current_timestamp at time zone 'UTC'),
    expires_at timestamp
);

-- A verified file conflict retires this grant, not the saved receipt.
alter table import_sessions add column if not exists revoked_revision varchar;

create table if not exists import_sources (
    source_id varchar primary key,
    case_id integer not null,
    filename varchar not null,
    sha256 varchar not null,
    size_bytes bigint not null,
    mode varchar not null,
    mapping_json varchar not null,
    sheet varchar not null,
    parser_version varchar not null,
    origin varchar default 'upload',
    row_kind varchar default 'unknown',
    imported_at timestamp default (current_timestamp at time zone 'UTC'),
    readings_json varchar
);

create table if not exists flow_sources (
    case_id integer not null,
    source_id varchar not null,
    source_row bigint not null,
    flow_id bigint not null,
    disposition varchar not null,
    primary key (case_id, source_id, source_row)
);

create table if not exists import_members (
    case_id integer not null,
    source_id varchar not null,
    member_path varchar not null,
    role varchar not null,
    sha256 varchar not null,
    size_bytes bigint not null,
    encoding varchar not null,
    row_count bigint not null,
    primary key (source_id, member_path)
);

create table if not exists import_records (
    case_id integer not null,
    source_id varchar not null,
    record_no bigint not null,
    member_path varchar not null,
    source_row bigint not null,
    record_key varchar not null,
    disposition varchar not null,
    reason_code varchar not null,
    details_json varchar not null,
    primary key (case_id, source_id, record_no)
);

create table if not exists import_source_operations (
    case_id integer not null, source_id varchar not null, batch_id bigint, active boolean not null,
    primary key (case_id,source_id)
);
create table if not exists material_day_counters (
    import_day varchar primary key, last_batch bigint not null
);
create table if not exists import_material_groups (
    group_id varchar primary key, case_id integer not null,
    import_day varchar not null, batch_no bigint not null, unique(import_day,batch_no)
);
create table if not exists import_materials (
    case_id integer not null, source_id varchar primary key, group_id varchar not null,
    file_no bigint not null, material_name varchar not null unique, origin_name varchar,
    unique(group_id,file_no)
);
create table if not exists evidence_sources (
    case_id integer not null, source_id varchar not null, batch_id bigint, active boolean not null,
    primary key (case_id,source_id)
);
create table if not exists analysis_state (
    case_id integer primary key, revision varchar not null
);
create table if not exists event_state (
    case_id integer primary key, revision varchar not null, summary_json varchar not null
);
create table if not exists resolved_events (
    case_id integer not null, event_id varchar not null,
    payer_account varchar, payee_account varchar, currency varchar,
    amount decimal(18,2), trade_time timestamp, evidence_json varchar,
    primary key (case_id,event_id)
);
create table if not exists event_members (
    case_id integer not null, flow_id bigint not null, event_id varchar,
    status varchar not null, reason varchar not null,
    pending_group varchar,
    primary key (case_id,flow_id)
);
alter table event_members add column if not exists pending_group varchar;
-- Derived two-ledger mirror folds (app/mirror_pairs.py). Rebuilt with events;
-- case packages exclude both tables and rebuild them after restoration.
create table if not exists mirror_pairs (
    case_id integer not null, flow_id bigint not null, kept_id bigint not null,
    peer_id bigint not null, rule varchar not null,
    primary key (case_id,flow_id)
);
-- Records folded by count alone (rule mutual_group): as many payments as receipts, which is whose unknown.
-- Derived with mirror_pairs, never packaged.
create table if not exists mirror_fold_groups (
    case_id integer not null, flow_id bigint not null, group_key varchar not null,
    primary key (case_id, flow_id)
);
-- Two records that may be one payment written unlike in two books (mirror_unequal) while at least one of them stands in
-- another open question, so that this one is not asked yet. Derived with mirror_pairs, never packaged.
create table if not exists mirror_waiting (
    case_id integer not null, payer_id bigint not null, payee_id bigint not null,
    primary key (case_id, payer_id, payee_id)
);
-- One payment two books write in unlike amounts, answered "one payment": the payment's row (side payer) counts only
-- what no receipt (side payee) of its unit in the selection covers. ``single``: what is left (a printed fee, the other
-- currency) is no payment of its own. ``named``: the row names the account that got the receipts, which did not get what
-- is left. Derived with mirror_pairs, never packaged. A payment is named by the record kept for it.
create table if not exists covered_payments (
    case_id integer not null, flow_id bigint not null, unit varchar not null, side varchar not null, single boolean not null,
    named boolean not null, primary key (case_id, flow_id)
);
create table if not exists mirror_state (
    case_id integer primary key, policy varchar not null
);
-- Card-to-account aliases the user's "same" answers state (F34): derived
-- with mirror_pairs from the standing decisions, never packaged.
create table if not exists mirror_card_aliases (
    case_id integer not null, card varchar not null, account varchar not null, decision_id varchar not null,
    primary key (case_id, card, decision_id)
);
-- Spellings of one account number that meet in a case, read as their
-- letters-and-digits key (F15, account_keys): derived, never packaged.
create table if not exists account_spellings (
    case_id integer not null, raw varchar not null, account varchar not null,
    primary key (case_id, raw)
);
-- Spellings of one key that do not join (split at other places, or under
-- conflicting names): each with the accounts the others are read as. Derived.
create table if not exists account_spelling_matches (
    case_id integer not null, raw varchar not null, account varchar not null,
    primary key (case_id, raw, account)
);
-- A record's masked or scientific-notation number (F15/F12, account_keys):
-- the account it is read on, the rule's basis when it is a full number of the
-- case, and every full number its visible digits fit. Derived, never packaged.
create table if not exists account_partials (
    case_id integer not null, flow_id bigint not null, raw varchar not null, account varchar not null,
    basis varchar not null, primary key (case_id, flow_id, raw)
);
create table if not exists account_partial_matches (
    case_id integer not null, flow_id bigint not null, raw varchar not null, account varchar not null,
    primary key (case_id, flow_id, raw, account)
);
-- The account one record's counterparty card is read as, on that record alone, where the other ledger's row proves
-- them one transfer (mirror_cards), and the rows that may be one transfer but wait. alone: each other's only one.
-- Derived with mirror_pairs, never packaged.
create table if not exists mirror_card_ends (
    case_id integer not null, flow_id bigint not null, role varchar not null, account varchar not null,
    basis varchar not null, primary key (case_id, flow_id, role)
);
create table if not exists mirror_card_doubts (
    case_id integer not null, flow_id bigint not null, peer_id bigint not null, account varchar not null,
    alone boolean not null, primary key (case_id, flow_id, peer_id)
);
-- Two records of two books that may be one payment, but meet no nearer than chance brings such rows (mirror_couples):
-- nobody is asked, and the case lists them (mirror_possible). Derived with mirror_pairs, never packaged.
create table if not exists mirror_chances (
    case_id integer not null, payer_id bigint not null, payee_id bigint not null,
    primary key (case_id, payer_id, payee_id)
);
-- Identifiers the originals prove to be one ledger (account_identity,
-- ledger-identity-v5). Each member is read as the ledger key of its class and
-- basis states the evidence in a sentence. Derived, never packaged.
create table if not exists ledger_identities (
    case_id integer not null, member varchar not null, ledger varchar not null, basis varchar not null,
    primary key (case_id, member)
);
-- Every pair of ledger keys whose records coincide, as account_identity read
-- it. verdict is same where a rule joins the pair, else the reason code.
-- shared counts the coinciding records and detail holds counts only. Derived.
create table if not exists ledger_identity_pairs (
    case_id integer not null, left_key varchar not null, right_key varchar not null, verdict varchar not null,
    shared bigint not null, detail varchar not null, primary key (case_id, left_key, right_key)
);
-- Records that state one leg of one ledger more than once (two exports of
-- the ledger, or exports writing the counterparty in two ways). leg names the
-- group by the record that states it most fully. held is null where the group
-- counts once, else the reason the ledger does not show it to be one posting
-- (the canvas marks such a group as possibly counted twice). ledger is the
-- ledger key. payer and payee, on a record counted with another, are the ends
-- its leg's record states (or, where that one leaves the counterparty blank,
-- the fullest that names it), by the keys before ledgers are joined. beside is
-- the group of legs one export states alike more than once: each counts, and
-- the canvas marks them as possibly one. Derived.
create table if not exists ledger_leg_folds (
    case_id integer not null, flow_id bigint not null, leg bigint not null, held varchar, ledger varchar,
    payer varchar, payee varchar, primary key (case_id, flow_id)
);
alter table ledger_leg_folds add column if not exists ledger varchar;
alter table ledger_leg_folds add column if not exists payer varchar;
alter table ledger_leg_folds add column if not exists payee varchar;
alter table ledger_leg_folds add column if not exists beside bigint;
-- The identity policy each case was last read under (account_identity.ensure_all).
-- A write that changes records naming a joined number removes its row with the
-- write, and the identities stand for no reader until the case is read again
-- (standing_ledger_identities, standing_ledger_leg_folds), and print is the digest
-- of those records that tells (account_identity._print). A write that touches
-- none leaves them standing with recheck 'pending' until the read, or the
-- reason ('memory', 'failed') that read did not complete ('memory@<bytes>': the
-- budget it ran under).
create table if not exists ledger_identity_state (
    case_id integer primary key, policy varchar not null
);
alter table ledger_identity_state add column if not exists print varchar;
alter table ledger_identity_state add column if not exists recheck varchar;
-- Pending judgment groups (ticket P0-2): derived with mirror_pairs, never
-- packaged. Members count as recorded until a decision (P0-3).
create table if not exists mirror_groups (
    case_id integer not null, group_key varchar not null,
    stage varchar not null, question varchar not null, candidates varchar not null,
    candidates_complete boolean not null, location_json varchar not null,
    source_revision varchar not null, oversize boolean not null,
    score_same smallint not null, facts_json varchar not null, policy varchar not null,
    verdict varchar,
    primary key (case_id, group_key)
);
create table if not exists mirror_group_members (
    case_id integer not null, flow_id bigint not null, group_key varchar not null,
    side varchar not null,
    primary key (case_id, flow_id)
);
-- Same-pair decisions are case facts: append-only, packaged (format 8).
create table if not exists mirror_decisions (
    case_id integer not null, decision_id varchar not null, seq bigint not null,
    verdict varchar not null, actor varchar not null, score_same smallint,
    basis_json varchar not null, policy varchar not null, created_at_utc timestamp not null,
    supersedes varchar,
    primary key (case_id, decision_id)
);
create table if not exists mirror_decision_members (
    case_id integer not null, decision_id varchar not null, flow_id bigint not null,
    side varchar not null, source_id varchar not null, source_row bigint not null,
    sha256 varchar not null, parser_version varchar not null,
    primary key (case_id, decision_id, flow_id, source_id, source_row)
);
-- Issued numbers and row ordinals an import read from unmapped original
-- cells (app/services/import_posting_overlap.py). A copy of original cells
-- for the same-side analysis, packaged (format 9) since a restored case has
-- no originals to read them again.
create table if not exists source_number_cells (
    case_id integer not null, source_id varchar not null, member_path varchar not null,
    source_row bigint not null, header_row bigint not null, header_width bigint not null,
    column_index integer not null, heading varchar not null, literal varchar not null, kind varchar not null,
    primary key (case_id, source_id, member_path, source_row, column_index)
);
-- Members whose every row had its number cells read: a row of one without
-- cells states no number (M5).
create table if not exists source_number_members (
    case_id integer not null, source_id varchar not null, member_path varchar not null,
    primary key (case_id, source_id, member_path)
);
-- Members whose cells under no heading were read too (review of df74368,
-- H1): a member completed before (by a build that marked a table without
-- number columns complete unread) states unknown unnamed text unless its
-- header names every column. Not packaged yet (the unnamed_numbers layer).
create table if not exists source_number_unnamed (
    case_id integer not null, source_id varchar not null, member_path varchar not null,
    primary key (case_id, source_id, member_path)
);
-- Same-side pending groups and folds (app/same_side_pairs.py): derived with
-- events and mirror folds, never packaged.
create table if not exists same_side_state (
    case_id integer primary key, policy varchar not null, numbers_version varchar not null default ''
);
create table if not exists same_side_groups (
    case_id integer not null, group_key varchar not null, oversize boolean not null, policy varchar not null,
    primary key (case_id, group_key)
);
-- An oversized group stores no pairs: ``settled`` when every pair is judged.
alter table same_side_groups add column if not exists settled boolean default false;
-- Optional, derived compatibility information for the monetary lower bound.
-- Earlier writers omit it. A missing value always uses the source calculation.
alter table same_side_groups add column if not exists amount_links varchar;
create table if not exists same_side_group_members (
    case_id integer not null, group_key varchar not null, flow_id bigint not null,
    primary key (case_id, flow_id)
);
create table if not exists same_side_group_pairs (
    case_id integer not null, group_key varchar not null, left_id bigint not null, right_id bigint not null,
    relation varchar not null, judged varchar,
    primary key (case_id, left_id, right_id)
);
-- Reversals whose original is in another file (case_reversals.py), derived on every import and withdrawal.
create table if not exists case_reversals (
    -- A row whose way is still asked may have no flow, so source_id and record_no name it.
    case_id integer not null, source_id varchar not null, record_no bigint not null, flow_id bigint,
    role varchar not null, paired boolean not null, partner_source varchar not null, partner_record bigint not null,
    primary key (case_id, source_id, record_no)
);
create table if not exists same_side_folds (
    case_id integer not null, flow_id bigint not null, kept_id bigint not null,
    primary key (case_id, flow_id)
);
-- Of the folds above the records that stand for their payment in the ledger of their own account: its kept record is
-- another account's (two accounts whose book one table prints twice), so a reader of one ledger goes by these.
create table if not exists same_side_own_prints (
    case_id integer not null, flow_id bigint not null,
    primary key (case_id, flow_id)
);
-- Payments two prints write a day apart: the record of the day shown, one of the other day, and what told (posting_days.py).
create table if not exists posting_days (
    case_id integer not null, flow_id bigint not null, other_id bigint not null, why varchar not null,
    primary key (case_id, flow_id)
);
-- Rows whose original states no currency, and the currency it probably is (assumed_currency.py): what they are compared in,
-- settled where a row that states it counts them, file names the original that asks whether the row is in it.
create table if not exists assumed_currencies (
    case_id integer not null, flow_id bigint not null, currency varchar not null,
    compared boolean not null, settled boolean not null, file varchar,
    primary key (case_id, flow_id)
);
-- Such rows that another account's book states, or may state, as one payment in a foreign currency: they show that one,
-- ``joined`` where the two are counted once, else while the question between the two books is open. ``told``: the user
-- said the currency of the rows of their file.
create table if not exists lent_currencies (
    case_id integer not null, flow_id bigint not null, currency varchar not null, joined boolean not null, told boolean not null,
    primary key (case_id, flow_id)
);
-- Same-side decisions are case facts: append-only, packaged (format 9). Each
-- side names the original rows (source digest and size, member path and
-- digest, physical row) of one flow when the user answered.
create table if not exists same_side_decisions (
    case_id integer not null, decision_id varchar not null, seq bigint not null,
    verdict varchar not null, actor varchar not null, policy varchar not null,
    created_at_utc timestamp not null, supersedes varchar,
    primary key (case_id, decision_id)
);
-- ``pair``: two flows, sides left and right. ``group``: every row of a group
-- (side ``group``), all of them not one payment with one another.
alter table same_side_decisions add column if not exists scope varchar default 'pair';
create table if not exists same_side_decision_members (
    case_id integer not null, decision_id varchar not null, side varchar not null,
    source_sha256 varchar not null, source_size bigint not null, member_path varchar not null,
    member_sha256 varchar not null, source_row bigint not null, flow_id bigint not null,
    primary key (case_id, decision_id, side, source_sha256, source_size, member_path, member_sha256, source_row)
);
-- Disposable event-maintenance cache. Source journals remain authoritative;
-- case packages exclude these tables and rebuild them after restoration.
create table if not exists event_projection_cache_state (
    case_id integer primary key, version varchar not null, sources_json varchar not null default '{}'
);
alter table event_projection_cache_state add column if not exists sources_json varchar default '{}';
create table if not exists event_observation_cache (
    case_id integer not null, source_id varchar not null, record_no bigint not null,
    reference_key varchar not null, flow_id bigint, effective boolean not null,
    payer_account varchar, payee_account varchar, self_account varchar,
    currency varchar, amount decimal(18,2), trade_time timestamp,
    source_typed boolean not null, typed_accounts boolean not null, evidence varchar not null,
    primary key (case_id,source_id,record_no)
);
create index if not exists event_observation_cache_reference on event_observation_cache(case_id,reference_key);
create index if not exists event_observation_cache_flow on event_observation_cache(case_id,flow_id);
create table if not exists resolution_state (
    case_id integer primary key, revision varchar not null
);
create table if not exists resolution_revisions (
    case_id integer not null, revision varchar not null, summary_json varchar not null,
    decisions_json varchar not null, created_at timestamp default (current_timestamp at time zone 'UTC'),
    primary key (case_id, revision)
);
create table if not exists resolution_entities (
    case_id integer not null, entity_id varchar not null, kind varchar not null,
    account_number varchar not null, display_account varchar not null, bank varchar not null,
    details_json varchar not null, primary key (case_id, entity_id)
);
create table if not exists resolved_endpoints (
    case_id integer not null, flow_id bigint not null, role varchar not null,
    entity_id varchar not null, state varchar not null, reason varchar not null,
    endpoint_account varchar not null default '', endpoint_card varchar not null default '',
    card_state varchar not null default 'missing',
    primary key (case_id, flow_id, role)
);
create table if not exists resolution_projection_versions (
    case_id integer primary key, card_version varchar not null
);
-- Every number judged to be a card or a subaccount, once for the case (evidence_resolution): one row names
-- its node, several are the accounts it may be of, itself included.
create table if not exists card_accounts (
    case_id integer not null, card varchar not null, account varchar not null,
    primary key (case_id, card, account)
);
create table if not exists resolution_subject_aliases (
    case_id integer not null, raw_account varchar not null, account varchar not null,
    primary key (case_id, raw_account)
);

create table if not exists import_file_gc (
    import_id varchar primary key,
    suffix varchar not null,
    sha256 varchar not null,
    delete_after timestamp not null
);
-- What one selection asked to import, kept from the moment it is chosen
-- (services/import_intake_queue). An entry is one file or one folder group;
-- what it still owes is derived from the sessions it points at.
create table if not exists import_intake_entries (
    entry_id varchar primary key, case_id integer not null, group_id varchar not null, position integer not null,
    name varchar not null, directory boolean not null, state varchar not null default 'listed',
    automatic boolean, error varchar, created_at timestamp not null,
    unique (group_id, position)
);
create table if not exists import_intake_files (
    entry_id varchar not null, case_id integer not null, ordinal integer not null, relative_name varchar not null,
    size_bytes bigint not null, modified_ms bigint, sha256 varchar, stored boolean not null default false,
    primary key (entry_id, ordinal)
);
create table if not exists import_intake_sessions (
    entry_id varchar not null, case_id integer not null, part integer not null, import_id varchar not null,
    primary key (entry_id, part)
);
-- 2+1 attempt receipts (decisions.registry): one terminal outcome per item and
-- binding, so the same question is not sent to the models twice. Codes,
-- booleans, counts and digests only, never packaged. The queue itself is
-- runtime state and has no table.
create table if not exists model_attempts (
    case_id integer not null, domain varchar not null, position varchar not null,
    binding_sha256 varchar not null, outcome varchar not null, reason varchar,
    gate_passed boolean, counts_json varchar not null, material_sha256 varchar,
    runtime_revision varchar, recorded_at timestamp not null,
    primary key (case_id, domain, position, binding_sha256)
);
-- Import 2+1 column decisions that passed the first-answer gate, kept until
-- the import's write entry adopts them. Codes, positions, counts and digests
-- only, never cell text (the member path is the original's own file name, as
-- in import_members). Bound to one preview revision of one import.
create table if not exists import_column_decisions (
    case_id integer not null, import_id varchar not null, preview_revision varchar not null,
    position varchar not null, decision_json varchar not null, recorded_at timestamp not null,
    primary key (import_id, position)
);
-- Column uses the user confirmed, keyed by the digest of the whole heading row
-- (every cell in order) and the field. A later preview with the same heading
-- row offers the same column for confirmation again, with no model call.
-- Digests and column numbers only, on this machine, outside every case and
-- case package. Deleting a row forgets it.
create table if not exists import_column_memory (
    header_sha256 varchar not null, field varchar not null, column_number integer not null,
    heading_sha256 varchar not null, confirmed_at timestamp not null,
    primary key (header_sha256, field)
);
-- Column uses the user withdrew after the models agreed on them, by whole
-- heading row: the same column is only suggested again, never adopted. Digests
-- and column numbers only, on this machine, outside every case and package.
create table if not exists import_column_rejections (
    header_sha256 varchar not null, field varchar not null, column_number integer not null,
    rejected_at timestamp not null,
    primary key (header_sha256, field, column_number)
);
-- Decision units the user overturned a conclusion of: they write nothing more on
-- this computer until recalibrated. Digests only, outside every case and package.
create table if not exists paused_decision_units (
    unit_sha256 varchar primary key,
    paused_at timestamp not null
);
-- An upload's original being written before its session exists (registered
-- and committed first, removed with the session insert). run_id is the
-- writing process, and only a later start deletes what an earlier run left.
create table if not exists import_upload_staging (
    import_id varchar primary key,
    suffix varchar not null,
    run_id varchar not null,
    created_at timestamp not null
);
-- Re-reading registered originals after an interpretation upgrade (P5,
-- app/services/upgrade_reread.py), one row per case. snapshot_dir holds the
-- previous revision a revert restores, staging_dir an attempt not yet
-- committed, removed at the next start. code_identity is the program that
-- wrote the snapshot, tracked_digest the canvas references it left,
-- review_json the originals left for review, attempts the starts that began
-- the current re-read, forced a user request past the large-case wait.
-- Local undo history, never packaged.
create table if not exists case_rereads (
    case_id integer primary key, generation integer not null, declined_generation integer not null,
    state varchar not null, snapshot_dir varchar, staging_dir varchar, write_revision varchar,
    summary_json varchar, progress_done integer not null, progress_total integer not null,
    updated_at_utc timestamp not null, code_identity varchar, review_json varchar,
    tracked_digest varchar, attempts integer not null default 0, forced boolean not null default false
);
alter table case_rereads add column if not exists tracked_digest varchar;
alter table case_rereads add column if not exists attempts integer default 0;
alter table case_rereads add column if not exists forced boolean default false;
-- A read of originals that came back, added to this generation's revision (its snapshot stays
-- the revert point), and the file mapping the case's flows back to those before this generation.
alter table case_rereads add column if not exists restore_due boolean default false;
alter table case_rereads add column if not exists mapping_file varchar;
-- The revision the re-read's own write issued. write_revision moves on with what is derived from the case
-- as that write left it (upgrade_reread.same_write). A revert may name either.
alter table case_rereads add column if not exists issued_revision varchar;
-- Revision folders no longer needed, deleted after the commit that released
-- them and again at the next start: never found by scanning.
create table if not exists reread_folder_gc (
    path varchar primary key, registered_at timestamp not null
);
"""

# 索引须在旧库迁移（补 case_id 列）之后创建。
# 注意：不再创建二级索引——DuckDB 1.5.5 在删除带索引表的行时会触发
# "Failed to delete all rows from index" 致命错误并使整个数据库失效；
# 本系统的数据量级（数十万行内）顺序扫描完全够用，删除批次是高频操作，故移除索引。
INDEXES = """
drop index if exists idx_flows_payer;
drop index if exists idx_flows_payee;
drop index if exists idx_flows_time;
drop index if exists idx_flows_trade_no;
drop index if exists idx_flows_case;
"""


def _migrate(c):
    """旧库升级：为 flows / batches 补充 case_id 列（历史数据归入默认案件 1），
    为 main_accounts 补充 source 列；金额/余额由 DOUBLE 升级为 DECIMAL(18,2)（精确到分）；
    account_photos 补充裁剪参数列"""
    for table, col, ddl in (("flows", "case_id", "integer default 1"),
                            ("batches", "case_id", "integer default 1"),
                            ("flows", "self_account", "varchar"),
                            ("flows", "self_name", "varchar"),
                            ("flows", "trade_time_utc", "timestamp"),
                            ("event_observation_cache", "trade_time_utc", "timestamp"),
                            ("flows", "trade_time_original", "varchar"),
                            ("flows", "trade_time_offset", "varchar"),
                            ("main_accounts", "source", "varchar default 'manual'"),
                            ("import_sources", "readings_json", "varchar"),
                            ("resolved_endpoints", "endpoint_account", "varchar default ''"),
                            ("resolved_endpoints", "endpoint_card", "varchar default ''"),
                            ("resolved_endpoints", "card_state", "varchar default 'missing'"),
                            ("import_sources", "readings_json", "varchar")):
        cols = {r[1] for r in c.execute(f"pragma table_info('{table}')").fetchall()}
        if cols and col not in cols:
            c.execute(f"alter table {table} add column {col} {ddl}")

    fcols = {r[1]: (r[2] or "") for r in c.execute("pragma table_info('flows')").fetchall()}
    if fcols:
        for col in ("amount", "balance"):
            if fcols.get(col) and "decimal" not in fcols[col].lower():
                c.execute(f"alter table flows alter column {col} type decimal(18,2)")

    pcols = {r[1] for r in c.execute("pragma table_info('account_photos')").fetchall()}
    if pcols:
        for col in ("crop_cx", "crop_cy", "crop_r"):
            if col not in pcols:
                c.execute(f"alter table account_photos add column {col} double")

    focols = {r[1]: (r[2] or "") for r in c.execute("pragma table_info('focus_nodes')").fetchall()}
    if focols and "scale" not in focols:
        c.execute("alter table focus_nodes add column scale double default 1.6")

    # tracked_flows 升级为多画布结构：同一笔流水可在不同画布分别追踪。
    # 旧表主键不含 canvas_id 且 DuckDB 不能改主键 → 重建表，历史数据归入默认画布(0)。
    tcols = c.execute("pragma table_info('tracked_flows')").fetchall()
    if tcols and "canvas_id" not in {r[1] for r in tcols}:
        c.execute("""create table tracked_flows_new (
            case_id    integer,
            flow_id    bigint,
            canvas_id  integer default 0,
            tracked_at timestamp default current_timestamp,
            primary key (case_id, flow_id, canvas_id))""")
        c.execute("insert into tracked_flows_new(case_id, flow_id, canvas_id, tracked_at) "
                  "select case_id, flow_id, 0, tracked_at from tracked_flows")
        c.execute("drop table tracked_flows")
        c.execute("alter table tracked_flows_new rename to tracked_flows")

    # The default canvas kept its arrangement alone in a table of its own. It is a draft like any other now.
    if c.execute("select 1 from information_schema.tables where table_name='default_canvas_layouts'").fetchone():
        c.execute("insert or ignore into canvas_drafts select case_id, 0, layout, 'arrangement', updated_at from default_canvas_layouts")
        c.execute("drop table default_canvas_layouts")


def _migrate_source_operations(c):
    # Only explicit operation evidence is portable. Never infer ownership from
    # a filename, a financial row's current storage batch, or retained bytes.
    c.execute("""insert into import_source_operations
        select e.* from evidence_sources e
        where not exists (select 1 from import_source_operations o
                          where o.case_id=e.case_id and o.source_id=e.source_id)""")
    rows = c.execute("""select s.case_id,s.source_id,j.result_json from import_sources s
        join import_sessions j on j.case_id=s.case_id and j.import_id=s.source_id
          and j.sha256=s.sha256 and j.size_bytes=s.size_bytes and j.stage='done'
        where not exists (select 1 from import_source_operations o
                          where o.case_id=s.case_id and o.source_id=s.source_id)""").fetchall()
    for case_id, source_id, result in rows:
        try:
            receipt = json.loads(result)
            batch = receipt.get("batch_id")
            if (receipt.get("source_id") != source_id or not isinstance(batch, str)
                    or not batch.isascii() or not batch.isdecimal()
                    or not 0 < int(batch) < 2**63):
                continue
        except (TypeError, ValueError, AttributeError):
            continue
        batch_id = int(batch)
        batch_owner = c.execute("select case_id from batches where id=?", [batch_id]).fetchone()
        if batch_owner and batch_owner[0] != case_id:
            continue
        active = bool(batch_owner)
        c.execute("insert into import_source_operations values (?,?,?,?)", [case_id, source_id, batch_id, active])
        if not active:
            # Older replay withdrawal could leave links behind. The receipt's
            # retired batch is explicit evidence to retire those links, not to
            # recreate any facts previously deleted by that implementation.
            c.execute("""update import_records set disposition='removed',reason_code='flow_deleted'
                where case_id=? and source_id=? and record_no in
                (select source_row from flow_sources where case_id=? and source_id=?)""",
                [case_id, source_id, case_id, source_id])
            c.execute("delete from flow_sources where case_id=? and source_id=?", [case_id, source_id])


def _interactive_gib(engine_bytes):
    """Use a second GiB only when the engine's starting budget is at least six."""
    if engine_bytes < 1024**3:
        return None
    return 2 if engine_bytes >= 6 * 1024**3 else 1


def close(timeout=10):
    """End the process's database: the background reading of ledger identities first, then the
    connection under the writers' lock. A worker still running past ``timeout`` touches the database
    no more (``account_identity.stop``).

    Another write under way is waited for, never ended: an import whose statement is ended reports a
    failure, and only one the process left without a report is redone at the next start. A host that
    does not wait ends the process, which leaves it so."""
    from . import account_identity
    account_identity.stop(timeout)
    global _con, _closed
    with _lock:
        _closed = True
        if _con is not None:
            _con.close()
            _con = None


def interrupt(owner):
    """End the statement the thread ``owner`` runs on the shared connection, if it holds the writers'
    lock (DuckDB raises it in that thread): never one of another writer (``_WritersLock.held_by``)."""
    with _lock.held_by(owner) as held:
        connection = _con
        if held and connection is not None:
            connection.interrupt()


def account_keys_sql(*, unmapped=False):
    """The two ends of a flow, including the own side's exception for placeholder numbers.

    Only a listing that has proved all mapping relations empty for this case can omit the lookups.
    """
    from . import counterparty
    payer_is_counter = ("(f.payer_account = f.payee_account and coalesce(f.payee_name,'') = coalesce(f.self_name,'')"
                        " and coalesce(f.payer_name,'') <> coalesce(f.self_name,''))")

    def key(side, prefix, counter):
        column = f"f.{side}_account"
        untyped = "" if unmapped else f"{prefix}e.entity_id is null and "
        number = column if unmapped else (
            f"coalesce({prefix}e.entity_id,{prefix}a.account,{prefix}p.account,{prefix}s.account,{column})")
        return (f"case when {untyped}({column} is distinct from f.self_account or {counter}) "
                f"and {counterparty.sql_is_placeholder(column)} then '' else {number} end")

    return (key("payer", "p", payer_is_counter),
            key("payee", "q", f"f.payee_account = f.payer_account and not {payer_is_counter}"))


def con():
    global _con, _ckpt_started, _read_ready, _engine_memory, _headroom_text
    _require_writable()
    foreground.may_give_way()
    if not _lock._is_owned():
        # The shared connection is used after this returns: without the lock another thread's
        # transaction may be open on it.
        _violation("shared_connection_without_writers_lock", product_only=True)
    with _lock:
        if _con is None:
            if _closed:
                # A worker that outlived the wait in close() finds the database closed, not reopened.
                raise RuntimeError("The database was closed")
            candidate = _connect(DB_PATH)
            try:
                # Bound per-thread analytical buffers on interactive desktops.
                # Set the shared instance once, before publishing any reader;
                # preserve lower engine settings instead of raising them.
                if int(candidate.execute("select current_setting('threads')").fetchone()[0]) > 4:
                    candidate.execute("set threads=4")
                engine = memory_bytes(candidate.execute("select current_setting('memory_limit')").fetchone()[0])
                if _engine_memory is None:
                    # The engine's own default (80% of physical memory), read
                    # before this process lowers it, bounds the temporary
                    # write budget independently of live availability.
                    _engine_memory = engine
                # The engine formats this value by truncating; equality must
                # also set the cap. Leave room for Python and native vectors,
                # which are outside DuckDB's buffer-manager budget.
                limit = _interactive_gib(engine)
                if limit is not None:
                    _set_memory_limit(candidate, limit * 1024**3)
                _headroom_text = None
                candidate.execute("begin transaction")
                for stmt in SCHEMA.strip().split(";"):
                    if stmt.strip():
                        candidate.execute(stmt)
                _migrate(candidate)
                _migrate_source_operations(candidate)
                # Keep original facts and source links immutable. A versioned
                # paired-cancellation journal excludes the same physical
                # original occurrence from every effective-money reader,
                # including a later reimport under an older parser.
                # Narrow physical links before parsing JSON so metadata hashes
                # cannot become join-build keys over the complete journal.
                # Materialize each lookup before joining the next table: new
                # rows in this transaction can have zero cardinality estimates,
                # otherwise the optimizer joins every flow by case first.
                from . import table_cancellation_links, table_archive, source_ledger, counterparty, counterparty_copies, scoped_flows
                candidate.execute(counterparty_copies.SCHEMA)
                source_ledger.install_source_views(candidate)
                def source_effective_sql(case=None, rows="flows", *, cancellations=True, paired=False):
                    """The source-effective flows; with ``case`` (a SQL expression) only that case's,
                    every lookup started from that case's rows (the same rows as filtering the whole);
                    ``rows``: the relation of the records wanted, when not all of them (scoped_flows).

                    Without ``cancellations``, those of a case holding no import record of the disposition
                    'cancelled'. Every cancelled flow below is derived from one (a02_roots, table_cancel_proofs
                    and feedback_proofs all start there): such a case has none, and need not look.
                    ``paired``: with the rows of a pair that stands in two files (case_reversals)."""
                    scope = (lambda alias: f"and {alias}.case_id={case}") if case is not None else (lambda alias: "")
                    lent, shown = ("", "") if paired else (
                        "left join lent_currencies lent on lent.case_id=f.case_id and lent.flow_id=f.id", "lent.currency,")
                    across = "" if paired else """anti join (select case_id,flow_id from case_reversals
                      where paired and flow_id is not null) x on x.case_id=f.case_id and x.flow_id=f.id"""
                    nonfinancial = f"""nonfinancial as materialized (
                      select l.case_id,l.flow_id from source_ledger_index l join {rows} f
                        on l.case_id=f.case_id and l.flow_id=f.id
                      where (f.amount<=0 or coalesce(f.payer_account,'')='' and coalesce(f.payee_account,'')='') {scope('l')}
                    ), printed_twins as materialized ({source_ledger.open_currency_twins_sql(case)})
                    select f.* replace(coalesce({shown}twin.currency,f.currency) as currency) from {rows} f
                    {lent}
                    left join printed_twins twin on twin.case_id=f.case_id and twin.flow_id=f.id and twin.flow_id=twin.kept_id
                    anti join nonfinancial n on n.case_id=f.case_id and n.flow_id=f.id
                    anti join (select * from printed_twins where flow_id<>kept_id) again on again.case_id=f.case_id and again.flow_id=f.id
                    {across}"""
                    chosen = f"where f.case_id={case}" if case is not None else ""
                    if not cancellations:
                        return f"with {nonfinancial} {chosen}"
                    # A proof cancels a link to the record it names by its key, or to an ordinary CSV with
                    # the digest of its member. Of some records only the proofs their own links can meet are
                    # read: a proof is a JSON document, and finding what it speaks of reads those of the case.
                    linked, copies, met = "", None, ""
                    if rows != "flows":
                        copies, met = "linked_copies", "and c.record_key in (select record_key from linked_records)"
                        linked = f"""linked_positions as materialized (
                          select fs.case_id,fs.source_id,fs.source_row from flow_sources fs
                          join {rows} f on f.case_id=fs.case_id and f.id=fs.flow_id
                        ), linked_records as materialized (
                          select distinct r.record_key from import_records r
                          join linked_positions k on r.case_id=k.case_id and r.source_id=k.source_id and r.record_no=k.source_row
                        ), linked_copies as materialized (
                          select distinct m.sha256 from import_sources s
                          join import_members m on m.case_id=s.case_id and m.source_id=s.source_id
                          where (s.case_id,s.source_id) in (select case_id,source_id from linked_positions)
                            and {table_cancellation_links.ordinary_sql()}
                        ), """
                    return f"""with recursive {linked}{table_cancellation_links.ctes(case=case, copies=copies)},
                    table_cancel_proofs as materialized (
                      select c.case_id,c.record_key,c.member_path,c.source_row,c.details_json,cm.sha256
                      from import_records c
                      join import_sources p on p.case_id=c.case_id and p.source_id=c.source_id
                      join import_members cm on cm.case_id=c.case_id and cm.source_id=c.source_id
                        and cm.member_path=c.member_path
                      where p.row_kind='table_record' and p.parser_version in ({table_cancellation_links._profiles(table_archive.CANCELLATION_PROFILES)})
                        and c.disposition='cancelled' and c.reason_code='matched_cancellation'
                        and {table_cancellation_links.active_support_sql('p')} {scope('c')} {met}
                    ), table_cancel_positions as materialized (
                      select c.*,rm.source_id
                      from table_cancel_proofs c
                      join import_members rm on rm.case_id=c.case_id and rm.member_path=c.member_path and rm.sha256=c.sha256
                    ), table_cancel_records as materialized (
                      select r.case_id,r.source_id,r.record_no,r.details_json source_details_json,
                        c.details_json cancellation_details_json
                      from import_records r
                      join table_cancel_positions c on r.case_id=c.case_id and r.source_id=c.source_id
                        and r.record_key=c.record_key and r.member_path=c.member_path and r.source_row=c.source_row
                    ), table_cancel_source_links as materialized (
                      select r.*,fs.source_row,fs.flow_id
                      from flow_sources fs
                      join table_cancel_records r on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
                    ), table_cancel_candidates as materialized (
                      select r.case_id,r.source_id,r.source_row,r.flow_id,r.source_details_json,
                        r.cancellation_details_json,f.self_account,f.self_name
                      from {rows} f
                      join table_cancel_source_links r on f.case_id=r.case_id and f.id=r.flow_id
                    ), table_same_path_cancelled_links as materialized (
                      select distinct case_id,source_id,source_row,flow_id from table_cancel_candidates
                      where json_extract_string(try_cast(cancellation_details_json as json),'$.cancellation_role')='original'
                        and json_extract_string(try_cast(cancellation_details_json as json),'$.cancellation_policy')='table-paired-cancellation-v1'
                        and json_extract_string(try_cast(source_details_json as json),'$.flow_sha256')=
                            json_extract_string(try_cast(cancellation_details_json as json),'$.flow_sha256')
                        and case when coalesce(self_account,'')='' then '' else sha256(self_account) end=
                            json_extract_string(try_cast(cancellation_details_json as json),'$.cancellation_own_account_sha256')
                        and case when coalesce(self_name,'')='' then '' else sha256(self_name) end=
                            json_extract_string(try_cast(cancellation_details_json as json),'$.cancellation_own_name_sha256')
                    ), table_cancelled_links as materialized (
                      select * from table_same_path_cancelled_links
                      union select * from a02_shared_links
                    ), table_cancelled_flows as materialized (
                      -- A posting with no cancelled link cannot lose all its
                      -- support. For the remaining IDs still count every link.
                      select fs.case_id,fs.flow_id from flow_sources fs
                      semi join table_cancelled_links k on k.case_id=fs.case_id and k.flow_id=fs.flow_id
                      left join table_cancelled_links c on c.case_id=fs.case_id and c.source_id=fs.source_id
                        and c.source_row=fs.source_row and c.flow_id=fs.flow_id
                      group by fs.case_id,fs.flow_id having count(*)=count(c.flow_id)
                    ), feedback_proofs as materialized (
                      -- Start from the cancellation proofs, never hash every
                      -- record key against every link during a small reread.
                      select c.case_id,c.record_key,
                             p.parser_version not in ('funds-trace-bank-feedback-v5','funds-trace-bank-feedback-v6','funds-trace-bank-feedback-v7','funds-trace-bank-feedback-v8','funds-trace-bank-feedback-v9','funds-trace-bank-feedback-v10','funds-trace-bank-feedback-v11','funds-trace-bank-feedback-v12') any_currency,
                             json_extract_string(try_cast(c.details_json as json),'$.canonical_currency') currency
                      from import_records c
                      join import_sources p on p.case_id=c.case_id and p.source_id=c.source_id
                      where p.row_kind='archive_record'
                        and p.parser_version in ('funds-trace-bank-feedback-v3','funds-trace-bank-feedback-v4','funds-trace-bank-feedback-v5','funds-trace-bank-feedback-v6','funds-trace-bank-feedback-v7','funds-trace-bank-feedback-v8','funds-trace-bank-feedback-v9','funds-trace-bank-feedback-v10','funds-trace-bank-feedback-v11','funds-trace-bank-feedback-v12')
                        and c.disposition='cancelled' and c.reason_code='matched_cancellation'
                        and {table_cancellation_links.active_support_sql('p')}
                        and json_extract_string(try_cast(c.details_json as json),'$.cancellation_role')='original'
                        and json_extract_string(try_cast(c.details_json as json),'$.cancellation_policy')='paired-cancellation-v1'
                        {scope('c')} {met}
                    ), feedback_records as materialized (
                      select r.case_id,r.source_id,r.record_no,p.any_currency,p.currency
                      from import_records r join feedback_proofs p on p.case_id=r.case_id and p.record_key=r.record_key
                    ), feedback_links as materialized (
                      select fs.case_id,fs.flow_id,r.any_currency,r.currency
                      from flow_sources fs join feedback_records r on r.case_id=fs.case_id
                        and r.source_id=fs.source_id and r.record_no=fs.source_row
                    ), feedback_cancelled_flows as materialized (
                      select f.case_id,f.id from {rows} f join feedback_links p
                        on p.case_id=f.case_id and p.flow_id=f.id and (p.any_currency or p.currency=f.currency)
                    ), {nonfinancial}
                    anti join feedback_cancelled_flows b on b.case_id=f.case_id and b.id=f.id
                    anti join table_cancelled_flows t on t.case_id=f.case_id and t.flow_id=f.id
                    {chosen}"""
                # With the other party as the prints of the posting that stand name it (counterparty_copies).
                def counted_sql(*args, **choices):
                    return f"select * from {counterparty_copies.filled(f'({source_effective_sql(*args, **choices)})')}"
                candidate.execute("create or replace view source_effective_flows as " + counted_sql())
                # The rows of a ledger as it was kept: those a reversal of another file takes back stand in its
                # balances, though they leave the totals.
                # Each names the other party its own prints write: which rows are one posting is read from them, and
                # what is filled in, or left open, from other rows of one posting must not decide that again.
                candidate.execute("create or replace view source_ledger_flows as select * from "
                                  + counterparty_copies.filled(f"({source_effective_sql(paired=True)})", alone=True))
                candidate.execute("create or replace macro case_source_effective_flows(cid) as table "
                                  + scoped_flows.qualified(candidate, counted_sql("cid")))
                candidate.execute("create or replace macro case_uncancelled_flows(cid) as table "
                                  + scoped_flows.qualified(candidate, counted_sql("cid", cancellations=False)))
                # A placeholder counterparty (counterparty.py) names no account:
                # the key is blank, the original cell stays in raw_* and display.
                # An own account written like a placeholder (000000) keeps its key;
                # a counterparty cell equal to it is still no counterparty, never a
                # loop: the side named for the own account is kept, else the payer.
                # The three endpoint lookups share the same card map.
                # Resolve card-to-account competition once per statement;
                # retaining three copies of the underlying million-row
                # joins can exhaust the import transaction's memory.
                # The three account keys of a record, read by the typed endpoints, the card map, the
                # partial numbers and the spellings. effective_flows and ledger_key_flows share them.
                payer_key, payee_key = account_keys_sql()
                self_key = "coalesce(se.entity_id,sa.account,sp.account,ss.account,f.self_account)"
                endpoint_joins = """left join resolved_endpoints pe on pe.case_id=f.case_id and pe.flow_id=f.id and pe.role='payer'
                    left join resolved_endpoints qe on qe.case_id=f.case_id and qe.flow_id=f.id and qe.role='payee'
                    left join resolved_endpoints se on se.case_id=f.case_id and se.flow_id=f.id and se.role='self'"""
                key_joins = """left join account_spellings ps on pe.entity_id is null and ps.case_id=f.case_id and ps.raw=f.payer_account
                    left join account_spellings qs on qe.entity_id is null and qs.case_id=f.case_id and qs.raw=f.payee_account
                    left join account_spellings ss on se.entity_id is null and ss.case_id=f.case_id and ss.raw=f.self_account
                    left join account_partials pp on pe.entity_id is null and pp.case_id=f.case_id and pp.flow_id=f.id
                      and pp.raw=f.payer_account
                    left join account_partials qp on qe.entity_id is null and qp.case_id=f.case_id and qp.flow_id=f.id
                      and qp.raw=f.payee_account
                    left join account_partials sp on se.entity_id is null and sp.case_id=f.case_id and sp.flow_id=f.id
                      and sp.raw=f.self_account
                    left join aliases pa on pe.entity_id is null and pa.case_id=f.case_id
                      and pa.card=coalesce(pp.account,ps.account,f.payer_account)
                    left join aliases qa on qe.entity_id is null and qa.case_id=f.case_id
                      and qa.card=coalesce(qp.account,qs.account,f.payee_account)
                    left join aliases sa on se.entity_id is null and sa.case_id=f.case_id
                      and sa.card=coalesce(sp.account,ss.account,f.self_account)"""
                # effective_flows also reads a card the other ledger's row proves to be its account's, on that record
                # alone (mirror_cards). ledger_key_flows does not: what it decides comes before the mirror pairs.
                # The identities and repeated legs a reader may use: those of a case read under the
                # current policy since its records last changed (account_identity).
                from . import account_identity
                for table in ("ledger_identities", "ledger_identity_pairs", "ledger_leg_folds"):
                    candidate.execute(f"""create or replace view standing_{table} as
                        select t.* from {table} t join ledger_identity_state s on s.case_id=t.case_id
                        where s.policy='{account_identity.POLICY}'""")
                # Keys that two exports prove one ledger are that ledger for every reader of
                # effective_flows. A record of the ledger that names another of its numbers as the
                # counterparty is a move inside it (own_transfers): one posting, no counterparty. A record
                # counted with another as one leg of the ledger has the ends that record states,
                # so one posting has one pair of ends (the cells as written stay in raw_*).
                # The bank a record writes is its own; only where it writes none does its account's entry give it.
                effective_projection = f"""
                    with aliases as materialized (select * from card_account_aliases), keyed as (
                    select f.* exclude(payer_account,payee_account,self_account,payer_bank,payee_bank),
                      coalesce(pm.account,{payer_key}) payer_account,coalesce(qm.account,{payee_key}) payee_account,{self_key} self_account,
                      coalesce(case when {counterparty.sql_given('f.payer_bank')} then f.payer_bank end,nullif(p.bank,''),f.payer_bank) payer_bank,
                      coalesce(case when {counterparty.sql_given('f.payee_bank')} then f.payee_bank end,nullif(q.bank,''),f.payee_bank) payee_bank,
                      f.payer_account raw_payer_account,f.payee_account raw_payee_account,f.self_account raw_self_account,
                      c.self_card self_source_card,
                      coalesce(case when pe.card_state='confirmed' then nullif(pe.endpoint_card,'') end,
                        c.payer_card,
                        nullif(pe.endpoint_account,''),f.payer_account) payer_display_account,
                      coalesce(case when qe.card_state='confirmed' then nullif(qe.endpoint_card,'') end,
                        c.payee_card,
                        nullif(qe.endpoint_account,''),f.payee_account) payee_display_account,
                      coalesce(case when se.card_state='confirmed' then nullif(se.endpoint_card,'') end,
                        c.self_card,nullif(se.endpoint_account,''),f.self_account) self_display_account,
                      pe.endpoint_card payer_card,qe.endpoint_card payee_card,se.endpoint_card self_card,
                      pe.endpoint_account payer_source_account,qe.endpoint_account payee_source_account,
                      se.endpoint_account self_source_account,
                      pe.card_state payer_card_state,qe.card_state payee_card_state,se.card_state self_card_state,
                      case when pe.entity_id is not null or qe.entity_id is not null then 'typed-account-evidence-v1' else null end resolution_policy,
                      -- One the other ledger proves a transfer to another account is no move inside this one.
                      case when pm.account is null and qm.account is null then ot.direction end _moved,
                      case when pm.account is null and qm.account is null then ot.own end _own
                    from source_effective_flows f
                    left join own_transfers ot on ot.case_id=f.case_id and ot.flow_id=f.id
                    left join flow_source_card_projection c on c.case_id=f.case_id and c.flow_id=f.id
                    {endpoint_joins}
                    left join resolution_entities p on p.case_id=f.case_id and p.entity_id=pe.entity_id
                    left join resolution_entities q on q.case_id=f.case_id and q.entity_id=qe.entity_id
                    left join resolution_entities s on s.case_id=f.case_id and s.entity_id=se.entity_id
                    {key_joins}
                    left join mirror_card_ends pm on pm.case_id=f.case_id and pm.flow_id=f.id and pm.role='payer'
                    left join mirror_card_ends qm on qm.case_id=f.case_id and qm.flow_id=f.id and qm.role='payee'), stated as (
                    -- The way of a record between two numbers of one ledger is read from its own ends.
                    -- A leg is read from what each row writes. Where its prints name the party together, or leave it open,
                    -- each of its records has that one by its own ends already (counterparty_copies).
                    select k.* replace(coalesce(case when np.side is null and kp.side is null then lf.payer end,k.payer_account) as payer_account,
                      coalesce(case when nq.side is null and kq.side is null then lf.payee end,k.payee_account) as payee_account),
                      lf.payer is not null restated_,np.held is not null or nq.held is not null open_,
                      k.payer_account is not distinct from k.self_account payer_is_self_,
                      k.payee_account is not distinct from k.self_account payee_is_self_
                    from keyed k left join standing_ledger_leg_folds lf on lf.case_id=k.case_id and lf.flow_id=k.id
                      and lf.held is null and lf.payer is not null
                    left join counterparty_copies np on np.case_id=lf.case_id and np.flow_id=lf.flow_id and np.side='payer'
                    left join counterparty_copies nq on nq.case_id=lf.case_id and nq.flow_id=lf.flow_id and nq.side='payee'
                    left join counterparty_copies kp on kp.case_id=lf.case_id and kp.flow_id=lf.leg and kp.side='payer'
                    left join counterparty_copies kq on kq.case_id=lf.case_id and kq.flow_id=lf.leg and kq.side='payee'), joined as (
                    -- Whether the two ends are one ledger is settled once, and only where a ledger joins
                    -- either end: written into each end's expression, the optimizer took seconds to plan a
                    -- query of a case none of whose keys is joined (test_closed_side_adversarial).
                    select k.*,coalesce(lp.ledger,k.payer_account) ledger_payer_,
                      coalesce(lq.ledger,k.payee_account) ledger_payee_,coalesce(ls.ledger,k.self_account) ledger_self_,
                      k._moved is null and (lp.ledger is not null or lq.ledger is not null)
                        and coalesce(lp.ledger,k.payer_account)=coalesce(lq.ledger,k.payee_account) one_ledger_
                    from stated k
                    left join standing_ledger_identities lp on lp.case_id=k.case_id and lp.member=k.payer_account
                    left join standing_ledger_identities lq on lq.case_id=k.case_id and lq.member=k.payee_account
                    left join standing_ledger_identities ls on ls.case_id=k.case_id and ls.member=k.self_account)
                    select j.* exclude(ledger_payer_,ledger_payee_,ledger_self_,one_ledger_,payer_is_self_,payee_is_self_,restated_,open_) replace(
                      ledger_payer_ as payer_account,ledger_payee_ as payee_account,ledger_self_ as self_account,
                      -- A leg whose other print names another party is no move inside the account (own_transfers).
                      case when one_ledger_ is not true then case when restated_ and (open_ or coalesce(ledger_payer_,'')<>''
                          and coalesce(ledger_payee_,'')<>'' and ledger_payer_<>ledger_payee_) then null else _moved end
                        when payer_is_self_ and not payee_is_self_ then 'out'
                        when payee_is_self_ and not payer_is_self_ then 'in' else 'unknown' end as _moved,
                      _own or one_ledger_ as _own)
                    from joined j"""
                # A record between two numbers of one account, or of one ledger, is one posting of it (own_transfers).
                from . import own_transfers
                effective_projection = own_transfers.sql_projection(effective_projection)
                # The keys alone, for a reader that needs no number to show (account_identity): the card
                # projection and the entities are not joined, which a case of millions of typed rows
                # cannot afford to do twice under the interactive budget.
                # ledger_book_flows: the same of every row that stands in a ledger's balances.
                for keyed, kept in (("ledger_key_flows", "source_effective_flows"), ("ledger_book_flows", "source_ledger_flows")):
                    candidate.execute(f"""create or replace view {keyed} as
                        with aliases as materialized (select * from card_account_aliases)
                        select f.* exclude(payer_account,payee_account,self_account),
                          {payer_key} payer_account,{payee_key} payee_account,{self_key} self_account,
                          f.payer_account raw_payer_account,f.payee_account raw_payee_account,f.self_account raw_self_account
                        from {kept} f
                        {endpoint_joins}
                        {key_joins}""")
                # The own number alone, of every row: for a reader of a few days of a book that may be most of a case
                # (interval_walk), which cannot afford the other two ends either.
                own_joins = [line for joins in (endpoint_joins, key_joins) for line in joins.split("left join ") if line.split()[1:2] in (
                    ["se"], ["ss"], ["sp"], ["sa"])]
                if len(own_joins) != 4:
                    raise RuntimeError("ledger_own_numbers: the keyed views no longer join the own number by four tables")
                candidate.execute(f"""create or replace view ledger_own_numbers as
                    with aliases as materialized (select * from card_account_aliases)
                    select f.case_id,f.id,{self_key} self_account from flows f left join {" left join ".join(own_joins)}""")
                candidate.execute("create or replace view effective_flows as " + effective_projection)
                # One case's effective flows, computed from that case's rows alone: a reader of one case
                # passes it here instead of filtering effective_flows, whose lookups run over every case.
                case_projection = (effective_projection
                                   .replace("(select * from card_account_aliases)",
                                            "(select * from card_account_aliases where case_id=cid)", 1)
                                   .replace("from source_effective_flows f", "from case_source_effective_flows(cid) f", 1)
                                   .replace("left join flow_source_card_projection c on",
                                            "left join (select * from flow_source_card_projection where case_id=cid) c on", 1))
                if case_projection.count("cid") != 3:
                    raise RuntimeError("case_effective_flows: the effective projection no longer has the three readers this macro scopes")
                candidate.execute("create or replace macro case_effective_flows(cid) as table "
                                  + scoped_flows.qualified(candidate, case_projection))
                # All that is seen of a case whose source-effective records the reader already has (case_book).
                seen = source_ledger.source_visible_sql("(select * from flows where case_id=cid)",
                                                        effective="(select cid case_id,unnest(effective::bigint[]) id)", case="cid")
                text = "from case_source_effective_flows(cid) f"
                if case_projection.count(text) != 1:
                    raise RuntimeError("case_visible_flows: the case projection no longer reads its records once")
                candidate.execute("create or replace macro case_visible_flows(cid,effective) as table " + scoped_flows.qualified(
                    candidate, source_ledger.with_counter_sql(case_projection.replace(text, f"from ({seen}) f"))))
                source_ledger.install_visible_view(candidate, effective_projection)
                candidate.execute(counterparty_copies.OTHER_NUMBERS)
                scoped_flows.install(candidate, effective_projection, source_effective_sql)
                candidate.execute("""create or replace view effective_account_subjects as
                    with aliases as (
                      select distinct f.case_id,f.payer_account raw_account,e.entity_id
                        from flows f join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='payer'
                      union select distinct f.case_id,f.payee_account,e.entity_id
                        from flows f join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='payee'
                      union select distinct f.case_id,f.self_account,e.entity_id
                        from flows f join resolved_endpoints e on e.case_id=f.case_id and e.flow_id=f.id and e.role='self'
                      union select case_id,raw_account,account from resolution_subject_aliases
                      union select case_id,card,account from card_account_aliases
                      union select s.case_id,s.raw,coalesce(a.account,s.account) from account_spellings s
                        left join card_account_aliases a on a.case_id=s.case_id and a.card=s.account
                    ), unique_aliases as (
                      select case_id,raw_account,min(entity_id) entity_id from aliases
                        where coalesce(raw_account,'')<>'' and coalesce(entity_id,'')<>''
                        group by case_id,raw_account having count(distinct entity_id)=1
                    ), declarations as (
                      select case_id,account from main_accounts union select case_id,account from account_ids
                      union select case_id,account from account_photos
                    ), keyed as (
                      select case_id,raw_account,entity_id account from unique_aliases
                      union select d.case_id,d.account,d.account from declarations d
                        where not exists(select 1 from unique_aliases a where a.case_id=d.case_id and a.raw_account=d.account)
                    ) select k.case_id,k.raw_account,coalesce(l.ledger,k.account) account from keyed k
                        left join standing_ledger_identities l on l.case_id=k.case_id and l.member=k.account
                      union select l.case_id,l.member,l.ledger from standing_ledger_identities l
                        where not exists(select 1 from keyed k where k.case_id=l.case_id and k.raw_account=l.member)""")
                candidate.execute("""create or replace view effective_account_ids as
                    with projected as (
                      select i.*,coalesce(s.account,i.account) projected_account from account_ids i
                      left join effective_account_subjects s on s.case_id=i.case_id and s.raw_account=i.account
                    ) select case_id,projected_account account,min(id_no) id_no,max(updated_at) updated_at,
                        min(account) raw_account from projected group by case_id,projected_account
                      having count(distinct id_no)=1""")
                candidate.execute("""create or replace view effective_account_photos as
                    with projected as (
                      select p.*,coalesce(s.account,p.account) projected_account from account_photos p
                      left join effective_account_subjects s on s.case_id=p.case_id and s.raw_account=p.account
                    ) select case_id,projected_account account,min(fname) fname,min(crop_cx) crop_cx,
                        min(crop_cy) crop_cy,min(crop_r) crop_r,max(updated_at) updated_at,min(account) raw_account
                      from projected group by case_id,projected_account
                      having count(distinct (fname,crop_cx,crop_cy,crop_r))=1""")
                candidate.execute("""create or replace view effective_main_account_declarations as
                    select m.case_id,coalesce(s.account,m.account) account,m.name,m.source,m.marked_at,m.account raw_account
                    from main_accounts m left join effective_account_subjects s on s.case_id=m.case_id and s.raw_account=m.account""")
                candidate.execute("""create or replace view effective_main_accounts as
                    with ranked as (
                      select *,row_number() over(partition by case_id,account order by
                        source='manual' desc,marked_at desc,raw_account) choice from effective_main_account_declarations
                    ) select case_id,account,name,source,marked_at,raw_account from ranked where choice=1""")
                own_transfers.refresh(candidate)
                # Every record a fold joins, with the record that represents its
                # fact: a same-side payment judged one (same_side_folds) joins its
                # kept record, and that record its two-ledger mirror (mirror_pairs).
                candidate.execute("""create or replace view fact_fold_members as
                    select s.case_id,s.flow_id,coalesce(mp.kept_id,s.kept_id) kept_id from same_side_folds s
                      left join mirror_pairs mp on mp.case_id=s.case_id and mp.flow_id=s.kept_id
                    union all
                    select mp.case_id,mp.flow_id,mp.kept_id from mirror_pairs mp
                      where not exists(select 1 from same_side_folds s where s.case_id=mp.case_id and s.flow_id=mp.flow_id)""")
                for stmt in INDEXES.strip().split(";"):
                    if stmt.strip():
                        candidate.execute(stmt)
                candidate.execute("insert or ignore into cases(name) values ('默认案件')")
                candidate.execute("commit")
                # DuckDB 1.5.6 can fail WAL replay for startup ALTER statements.
                # Finish the schema checkpoint before accepting runtime writes;
                # import transactions then recover against the persisted catalog.
                candidate.execute("checkpoint")
            except BaseException:
                candidate.close()
                raise
            _con = candidate
            try:
                # Views and the connection must exist before replay uses the
                # normal transaction API. Only stale derived projections replay;
                # immutable earlier revisions and source facts stay untouched.
                # A large case waits for the background instead.
                from . import case_derivation
                case_derivation.at_opening()
            except BaseException:
                _con = None
                candidate.close()
                raise
            _start_ckpt()
            _read_ready = (_con, DB_PATH)
        written, kept = getattr(_transaction_state, "as_written", None), getattr(_transaction_state, "kept", None)
        if kept is not None and kept._shared is _con:
            if written is None:
                return kept
            kept.forget()  # What passes by it from here on could write unseen.
        return written if written is not None and written._shared is _con else _con


_ckpt_started = False
_busy = False   # 导入等大批量写操作进行中（checkpoint 避让，防锁竞争卡导入）


def set_busy(v):
    global _busy
    _busy = bool(v)


def insert_dataframe(table, df, columns):
    """Bulk scan local data without transaction-long registered-view ownership."""
    _require_writable()
    with _lock:
        c = con()
        cols = ",".join(columns)
        # A registered view dropped inside this transaction keeps its pandas
        # dependency in catalog undo until commit, accumulating every chunk.
        # The replacement scan uses this local frame without a catalog entry.
        # Catalog objects resolve first, so reject any colliding table/view.
        if c.execute("select 1 from information_schema.tables where lower(table_name)=? limit 1",
                     ["_funds_trace_insert_frame"]).fetchone():
            raise ValueError("Bulk scan name is already in use")
        _funds_trace_insert_frame = df[columns]
        if c is getattr(_transaction_state, "kept", None):
            # The frame is found only from here, not through the rebuild's stand-in for the connection.
            c.forget(None if "." in table or '"' in table else table.lower())
            c = c._shared
        c.execute(f"insert into {table} ({cols}) select {cols} from _funds_trace_insert_frame")


def _start_ckpt():
    """周期性 checkpoint：把 WAL 合并进主文件并清空 WAL。
    大批量导入期间（_busy）避让，导入完成后再尝试合并。
    磁盘快满时也不合并：合并写到一半失败，DuckDB 会停用整个连接，须重新打开程序。日志留着，重开时照读。
    周期与重试不构成异常断电下的数据损失上限或损坏恢复保证。"""
    global _ckpt_started
    if _ckpt_started:
        return
    _ckpt_started = True

    def loop():
        import time
        while True:
            time.sleep(60)
            try:
                if _busy or disk_space.low():
                    continue
                with _lock:
                    if _con is not None and not getattr(_transaction_state, "depth", 0):
                        _con.execute("checkpoint")
            except Exception:
                pass  # 被打断等：下个周期重试。连接已停用的，由各请求说明（disk_space）

    threading.Thread(target=loop, daemon=True).start()


def clean(v):
    """把 DuckDB 返回值转换为 JSON 安全类型"""
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, datetime.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, datetime.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, decimal.Decimal):
        from .money import money_string
        return money_string(v)
    return v


def q(sql, params=None):
    """查询，返回 list[dict]"""
    rows = q_raw(sql, params)
    from . import transaction_time
    for row in rows:
        if "trade_time" in row and row.get("trade_time_original"):
            row.update(transaction_time.public(row))
    return clean(rows)


def noted_sql(case_id, source_ids, columns, where="true"):
    """The records of these originals with ``columns`` taken from their notes (details_json), for a materialized CTE. A
    join that carries the notes themselves needs room for all of them: several GB in a case of over a million records."""
    named = ",".join("'" + str(source_id).replace("'", "''") + "'" for source_id in sorted(source_ids)) or "null"
    return (f"select source_id,record_no,member_path,source_row,{columns} from import_records"
            f" where case_id={int(case_id)} and source_id in ({named}) and {where}")


def case_flows(case_id):
    """``effective_flows`` of one case, computed from that case's rows alone (``case_effective_flows``)."""
    return f"case_effective_flows({int(case_id)})"


def case_source_flows(case_id):
    """``source_effective_flows`` of one case, computed from that case's rows alone."""
    return f"case_source_effective_flows({int(case_id)})"


def q_raw(sql, params=None):
    """Query without lossy JSON conversion; monetary contracts retain Decimal."""
    with read_lock():
        reader = getattr(_read_state, "connection", None)
        if reader is not None:
            statements = reader.extract_statements(sql)
            if len(statements) != 1 or str(statements[0].type) != "StatementType.SELECT":
                raise RuntimeError("Only one SELECT is allowed in a read snapshot")
        connection = reader if reader is not None else con()
        cur = connection.execute(sql, params or [])
        _stated(connection)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall()
    return [dict(zip(cols, row)) for row in foreground.steps(rows)]


def _stated(connection):
    """Count a statement of this thread on the connection: it replaces the result an open ``raw_rows`` still reads."""
    counts = _read_state.__dict__.setdefault("statements", {})
    connection = getattr(connection, "_shared", connection)
    counts[id(connection)] = counts.get(id(connection), 0) + 1
    return counts


class ReadEnded(RuntimeError):
    """An open ``raw_rows`` was read on after another statement on its connection had ended it."""


@contextmanager
def raw_rows(sql, params=None, *, frames=False):
    """Read raw rows in bounded batches on the current transaction/snapshot.

    With ``frames`` each batch is handed over as a data frame of its columns, not row by row.

    Consume rows only inside this context, without other database operations;
    its borrowed connection owns the active result until the context exits.
    Another statement would end the rows early, as if all were read: reading on raises instead.
    """
    with read_lock():
        reader = getattr(_read_state, "connection", None)
        if reader is not None:
            statements = reader.extract_statements(sql)
            if len(statements) != 1 or str(statements[0].type) != "StatementType.SELECT":
                raise RuntimeError("Only one SELECT is allowed in a read snapshot")
        connection = reader if reader is not None else con()
        cur = connection.execute(sql, params or [])
        counts = _stated(connection)
        connection = getattr(connection, "_shared", connection)
        turn = counts[id(connection)]
        cols = [d[0] for d in cur.description] if cur.description else []
        exhausted = False

        def iterate():
            nonlocal exhausted
            while True:
                if counts[id(connection)] != turn:
                    raise ReadEnded("another statement ended an open read of rows")
                foreground.may_give_way()
                batch = cur.fetch_df_chunk(32) if frames else cur.fetchmany(1024)
                if not len(batch):
                    exhausted = True
                    return
                if frames:
                    yield batch
                    del batch
                    continue
                for row in batch:
                    yield dict(zip(cols, row))
                del row, batch

        rows = iterate()
        body_failed = False
        try:
            yield rows
        except BaseException:
            body_failed = True
            raise
        finally:
            rows.close()
            if not exhausted:
                try:
                    # Replace an abandoned result without closing the shared
                    # connection or draining the rest into Python objects.
                    connection.execute("select 1").fetchone()
                except Exception:
                    if not body_failed:
                        raise


def x(sql, params=None):
    """执行写语句"""
    _require_writable()
    with _lock:
        con().execute(sql, params or [])
        _stated(con())


def executemany(sql, seq):
    _require_writable()
    with _lock:
        con().executemany(sql, seq)
