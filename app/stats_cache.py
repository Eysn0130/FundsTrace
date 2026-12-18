"""Case statistics kept per analysis revision and computed off the request path.

A large case's statistics do not fit the interactive budget of a read snapshot;
under the write headroom they take half a minute (1.6 million records, about
30 s and 7 GB at peak). The statistics routes therefore only read: one stored
answer per case and route (``kind``), keyed by the revision it was computed
under, read in a committed snapshot without the writers' lock or a loan.

- Current answer stored: returned as is (``stats_status`` current).
- A small case computes in its snapshot within the interactive budget, returns
  that, and hands the answer to the worker to store.
- Otherwise the worker is asked to compute; the route returns the previous
  answer marked ``updating``, or ``computing`` (no answer) for a case never
  computed.

The worker computes one case at a time once the write that asked for it has
committed, borrowing the write headroom (``db.memory_headroom``) where a
snapshot runs short or the case is large. It stores in a short transaction
only where the revision is still the one it computed under; otherwise the
answer is dropped and the case queued again. A case waits at most once,
whatever the number of writes since.
"""
import hashlib
import json
import threading

from . import db

CURRENT, UPDATING, COMPUTING = "current", "updating", "computing"
# Bump when a stored answer's shape changes without a policy change below.
FORMAT = "case-stats-cache-v1"
MISSING = object()  # the case does not exist

_computers = {}  # kind -> compute(case_id), in the caller's read view; registered by each route
_guard = threading.Lock()
_pending = {}  # case_id -> kinds asked (None: those stored for the case), in order; guarded by _guard
_stores = {}  # (case_id, kind) -> (key, answer) computed by a request; guarded by _guard
_worker = None  # guarded by _guard
_cancel = threading.Event()


class _Cancelled(Exception):
    """The worker was asked to stop: what it was computing is not stored."""


def register(kind, compute):
    _computers[kind] = compute


def _key(case_id):
    """The revision an answer answers to, in the caller's view; None before the case's first analysis."""
    rows = db.q_raw("""select s.revision generation, r.revision resolution from cases c
        left join analysis_state s on s.case_id=c.id left join resolution_state r on r.case_id=c.id
        where c.id=?""", [case_id])
    if not rows:
        return MISSING
    if rows[0]["generation"] is None:
        return None
    from . import analysis_snapshot, evidence_resolution, funds_projection
    # An account resolution can be rebuilt without moving the analysis revision; the policies change
    # what the same facts count as.
    parts = (FORMAT, analysis_snapshot.POLICY, rows[0]["generation"], rows[0]["resolution"] or "",
             funds_projection.SELECTION_POLICY, evidence_resolution.POLICY)
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def _large(case_id):
    from .services.upgrade_reread import large_write
    return large_write(case_id)


def _compute(case_id, kinds):
    """(key, answers) in one committed view, or None where the interactive budget is short."""
    from . import analysis_snapshot
    try:
        with analysis_snapshot.case_read_snapshot(case_id):
            return _key(case_id), {kind: db.clean(_computers[kind](case_id)) for kind in kinds}
    except db.duckdb.OutOfMemoryException:
        return None


def read(case_id, kind):
    """(answer, status) for a route; (None, COMPUTING) without one; MISSING for a missing case."""
    with db.read_snapshot():
        key = _key(case_id)
        if key is MISSING:
            return MISSING
        rows = db.q_raw("select revision,result_json from case_stats_cache where case_id=? and kind=?",
                        [case_id, kind])
        if rows and key is not None and rows[0]["revision"] == key:
            return json.loads(rows[0]["result_json"]), CURRENT
        large = _large(case_id)
    if not large and (computed := _compute(case_id, [kind])) is not None:
        key, answers = computed
        _store_later(case_id, kind, key, answers[kind])
        return answers[kind], CURRENT
    schedule(case_id, [kind])
    return (json.loads(rows[0]["result_json"]), UPDATING) if rows else (None, COMPUTING)


def _store(case_id, key, answers):
    """Store answers computed under ``key`` if it is still the case's; False where it moved on."""
    with db.transaction():
        if key is None or _key(case_id) != key:
            return False
        for kind, answer in answers.items():
            db.x("""insert into case_stats_cache(case_id,kind,revision,result_json) values (?,?,?,?)
                on conflict(case_id,kind) do update set revision=excluded.revision,result_json=excluded.result_json""",
                 [case_id, kind, key, json.dumps(answer, ensure_ascii=False)])
    return True


def _step():
    if _cancel.is_set() and threading.current_thread() is _worker:
        raise _Cancelled


def _refresh(case_id, kinds):
    from . import analysis_snapshot
    # The write that asked for this holds the writers' lock until it has committed: start after it.
    with db._lock:
        pass
    _step()
    with db.read_snapshot():
        key = _key(case_id)
        if key is MISSING:
            return
        stored = {row["kind"]: row["revision"] for row in db.q_raw(
            "select kind,revision from case_stats_cache where case_id=?", [case_id])}
        # After a write, the routes this case has been read through.
        kinds = [kind for kind in _computers if kind in (stored if kinds is None else kinds)
                 and (key is None or stored.get(kind) != key)]
        large = kinds and _large(case_id)
    if not kinds:
        return
    if key is None:
        with db.transaction():
            analysis_snapshot.revision(case_id)
    _step()
    computed = None if large else _compute(case_id, kinds)
    if computed is None:
        # Queries hold the database statement by statement; the revision checked below covers any
        # write between them.
        with db.memory_headroom("case_stats"):
            _step()
            key = _key(case_id)
            answers = {}
            for kind in kinds:
                answers[kind] = db.clean(_computers[kind](case_id))
                _step()
            computed = key, answers
    if not _store(case_id, *computed):
        schedule(case_id, kinds)


def _work():
    global _worker
    from . import diagnostics
    while True:
        with _guard:
            if _cancel.is_set() or not (_pending or _stores):
                _worker = None
                _cancel.clear()
                return
            stores = dict(_stores)
            _stores.clear()
            case_id = kinds = None
            if not stores:
                case_id = next(iter(_pending))
                kinds = _pending.pop(case_id)
        try:
            for (cid, kind), (key, answer) in stores.items():
                _step()
                _store(cid, key, {kind: answer})  # a revision since then: the next read asks again
            if case_id is not None:
                _refresh(case_id, kinds)
        except _Cancelled:
            pass
        except Exception as error:  # noqa: BLE001 - the case keeps its answer; the next read or write asks again
            diagnostics.record("case_stats_failed", error=error)


def schedule(case_id, kinds=None):
    """Compute the case's statistics in the background (``kinds`` None: the routes it was read through)."""
    with _guard:
        if case_id in _pending:
            known = _pending[case_id]
            _pending[case_id] = None if known is None or kinds is None else sorted({*known, *kinds})
        else:
            _pending[case_id] = kinds
        _start()


def _store_later(case_id, kind, key, answer):
    with _guard:
        _stores[(case_id, kind)] = (key, answer)
        _start()


def _start():
    global _worker
    if _worker is None:
        _worker = threading.Thread(target=_work, name="case-stats", daemon=True)
        _worker.start()


def wait_idle(timeout=None):
    """Wait for the worker to have done what waits; True when none is left running."""
    worker = _worker
    if worker is not None:
        worker.join(timeout)
    return _worker is None


def stop(timeout=None):
    """Before the database closes: drop what waits, end the computation at its next step and wait."""
    with _guard:
        _pending.clear()
        _stores.clear()
        if _worker is not None:
            _cancel.set()
    return wait_idle(timeout)

