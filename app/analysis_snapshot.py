"""Case-write generations, shared by facts, identity, events and allocations.

Public writers invalidate within their existing transaction, including no-flow
source changes. A failed write rolls the generation back with the facts. Analysis
readers hold db._lock, or use a complete committed case read snapshot.
Missing generations retain locked initialization and reading.
"""
from uuid import uuid4
import functools
import hashlib
from contextlib import contextmanager

from fastapi import HTTPException

from . import db

# Bump when interpretation changes without a source write. Keep the persisted
# case generation and existing 32-hex wire format; old exports must be refreshed.
POLICY = "source-evidence-analysis-v40-mirror-pairs-v38+62d3-statement-9-history-2"


def invalidate(case_id, *, refresh_source_index=True):
    token = uuid4().hex
    # The index and the revision are one write on the shared connection.
    with db._lock:
        if refresh_source_index:
            from . import own_transfers, source_ledger
            source_ledger.refresh_index(db.con(), case_id)
            # The cards just indexed decide which numbers are one account.
            own_transfers.refresh(db.con(), case_id)
        db.x("insert into analysis_state(case_id,revision) values (?,?) "
             "on conflict(case_id) do update set revision=excluded.revision", [case_id, token])
    return token


def revision(case_id, expected=None):
    if not db.q_raw("select 1 from cases where id=?", [case_id]):
        raise HTTPException(404, "案件不存在")
    rows = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    if not rows and db.in_read_snapshot():
        raise RuntimeError("Analysis revision must be initialized before a read snapshot")
    generation = rows[0]["revision"] if rows else invalidate(case_id)
    current = hashlib.sha256(f"{POLICY}:{generation}".encode()).hexdigest()[:32]
    if expected is not None and expected != current:
        raise HTTPException(409, "来源或关联已更新，请重新分析后导出")
    return current


def beside_writes(reason, *, whole_case=True):
    """Decorates a page's read of one case (its first argument), which then does not wait for a writer.

    It reads the committed state in one private snapshot: what an import, a withdrawal or a rebuild
    has not committed is not there yet, what it has committed always is. It takes the writers' lock, and
    the memory only a writer can borrow, as it always did
    - for a case that has no revision yet;
    - when the budget beside a running write is too short;
    - for a large case while a write runs on borrowed memory: the engine has one budget, and what this
      read takes the write would miss (it cannot spill, and would roll back hours of work). Even one
      flow's sources can take a table of the case then: an import turns the join order off for everyone.
      Only a read that joins none of the case's records passes ``whole_case=False``. A loan starts
      between snapshots (``db.memory_headroom``), so none starts during a read.
    """
    def waits(case_id):
        found = db.q_raw("""select c.id,not exists(select 1 from analysis_state a where a.case_id=c.id) fresh
                            from cases c where cast(c.id as varchar)=?""", [str(case_id)])
        if not found or found[0]["fresh"]:
            return bool(found)
        if not whole_case or db._active_headroom is None:
            return False
        from .services.upgrade_reread import large_write
        return large_write(found[0]["id"])

    def check(case_id):
        if reason == "ledger_status" or whole_case and reason != "case_counts":
            from . import statement_support
            statement_support.require(case_id)

    def decorate(read):
        @functools.wraps(read)
        def reading(case_id, *args, **options):
            if db.in_read_snapshot() or getattr(db._transaction_state, "depth", 0):
                return read(case_id, *args, **options)
            try:
                with db.read_snapshot():
                    if not waits(case_id):
                        check(case_id)
                        return read(case_id, *args, **options)
            except db.duckdb.OutOfMemoryException:
                pass
            with db.memory_headroom(reason), db._lock:
                check(case_id)
                return read(case_id, *args, **options)
        return reading
    return decorate


@contextmanager
def case_read_snapshot(case_id, *, book=False, registration=False):
    """Keep the entire case analysis read in one committed view.

    A new/old case without a generation must initialize under the writer lock,
    before reading its facts; that first request retains the complete old lock
    path. Unsupported engine syntax also retains that path, never a writable
    private connection. Normal populated cases never acquire the writer lock.

    With ``book``, a small case's flows are resolved once for the whole read (case_book): for a page
    that reads them many times, and no other case's.
    """
    def check():
        if not registration:
            from . import statement_support
            statement_support.require(case_id)
    db._require_snapshot_entry()
    with db.read_snapshot() as active:
        check()
        if not active:
            with db.transaction():
                revision(case_id)
            yield
            return
        if db.q_raw("select 1 from analysis_state where case_id=?", [case_id]):
            if book:
                from . import case_book
                case_book.lay_out(case_id)
            yield
            return
    # Leave private-reader admission before waiting for initialization writes.
    with db._lock:
        with db.transaction():
            revision(case_id)
        check()
        yield


@contextmanager
def registration_read(case_id):
    """A short, committed check of case/registry/revision while a writer works.

    Never hold a registration snapshot across a model call, a filesystem
    read, or a second snapshot build. A transaction/reader already admitted
    by this thread supplies its own view. New uninitialized cases keep the
    existing serialized initialization path.
    """
    from . import statement_support
    if db.in_read_snapshot() or db._lock._is_owned():
        yield
        registration = statement_support.capture(case_id)
    else:
        with case_read_snapshot(case_id, registration=True):
            yield
            registration = statement_support.capture(case_id)
    statement_support.authorize(case_id, registration)
