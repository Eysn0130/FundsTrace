"""The pages of a large case beside background work that holds the engine's memory for minutes.

After an update a large case is derived again (``case_derivation``), and its books are compared after that, as after a
withdrawal or an answer about its payments (``account_identity``; an import compares them itself before it ends). Either borrows memory for its whole run (``db.memory_headroom``). The engine has
one budget: what a page of a large case (``upgrade_reread.large_write``) read beside it takes, the work would miss. Such
a page used to wait for the work, half an hour on a case of 108 files. Now no read waits:

- What opens the case, its totals, the first page of its transactions and its canvases, is read just before the work
  borrows (``prepared``) and answered from there: one state, the one before the work, which says that it waits. It is
  dropped with the commit of the derivation, however the work ends, and once anything else has written to the case.
- Any other guarded read of such a case says at once that the case is being recalculated (``foreground.KeptWaiting``).
- So does, after a moment, a read of any case that finds the writers' lock taken by the work (``db._WritersLock``).
  Work on a small case, one the opening would derive, is over in seconds: whoever finds the lock taken by it waits,
  and is told so only after a minute.

A canvas is saved beside the derivation. Anything else a user writes makes it give way, or, once it does not any more,
is refused in the same words before any of it is written, and the page keeps what was entered. Imports and restores wait.
Beside a write of the user's, an import with its own comparison above all, and a re-read nothing changes: a page of a
large case waits for them.
"""
from contextlib import contextmanager, nullcontext
import functools
import pickle
import threading
import time

from . import db, foreground

# The canvases of a case are read before the work, those saved last first, for no longer than this.
CANVAS_SECONDS = 60.0
# What is kept of all cases together. A canvas that does not fit is not kept.
KEPT_BYTES = 64 * 1024**2
# Whatever moves what the kept pages show, beside the analysis revision and the marks of the canvas.
_TABLES = ("tracked_flows", "trace_requests", "trace_pending", "import_source_operations", "ledger_identity_state")

# One such work at a time: the pages are read while none holds the memory. Taken before a loan, and waited for as one: an
# import that waits for the derivation makes it give way.
_turn = db._LoansLock()
_kept = {}  # {(name, case, arguments): the pickled answer}
_states = {}  # {case: its state when the answers were read}
_local = threading.local()


def _key(name, case_id, args, options):
    return name, str(case_id), args, tuple(sorted(options.items()))


def refuse(case_id):
    """In the snapshot of a page that reads the case's records: none of a large case is read beside work that holds
    the memory. A loan starts between two snapshots (``db.memory_headroom``), so what this lets through is through."""
    from .services import upgrade_reread
    work = foreground.work
    if (work is not None and db._active_headroom is not None and db._headroom_thread == work.thread
            and foreground.reads() and upgrade_reread.large_write(int(case_id))):
        raise foreground.KeptWaiting(same=int(case_id) == work.case)


def _state(case_id):
    """What the kept pages were read from. A canvas checks this in its response snapshot."""
    from . import account_identity, graph_transfer
    with nullcontext() if db.in_read_snapshot() or db._lock._is_owned() else db.read_snapshot():
        revision = db.q_raw("select a.revision from cases c join analysis_state a on a.case_id=c.id where c.id=?", [case_id])
        return revision and (revision[0]["revision"], account_identity.unread(case_id), graph_transfer._decorations(case_id), *(
            tuple(db.q_raw(f"select count(*) n,bit_xor(hash(t)) h from {table} t where case_id=?", [case_id])[0].values())
            for table in _TABLES)) or None


class _SavedCanvas:
    """Keep the live watch outside the pickle, with the answer it watched."""

    def __init__(self, answer):
        self.data = pickle.dumps(dict(answer))
        self.drawing, self.support = answer.drawing, answer.support
        self.size = len(self.data) + (len(pickle.dumps(self.support.stamps)) if self.support else 0)

    def __len__(self):
        return self.size

    def read(self, case_id, canvas_id, revision):
        from . import analysis_snapshot, graph_transfer
        from .services import trace_review
        answer = graph_transfer.Canvas(pickle.loads(self.data), self.drawing, self.support, kept=True)
        if (answer["analysis_revision"] != analysis_snapshot.shown(revision)
                or not self.drawing.matches(case_id, canvas_id, trace_review.canvas_membership(case_id, canvas_id))):
            work = foreground.work
            raise foreground.KeptWaiting(same=work is None or case_id == work.case)
        answer.check()
        return answer


def found(name, case_id, *args, **options):
    """The answer read before the work, as a copy of the caller's own; ``KeptWaiting`` where there is none any more."""
    work, answer, state = foreground.work, _kept.get(_key(name, case_id, args, options)), _states.get(int(case_id))
    if answer is None or state is None or _state(int(case_id)) != state:
        raise foreground.KeptWaiting(same=work is None or int(case_id) == work.case)
    if isinstance(answer, _SavedCanvas):
        return answer.read(case_id, *args, revision=state[0])
    return pickle.loads(answer)


def served(name):
    """Decorates a page's read of one case (its first argument) that calls ``refuse`` in its snapshot."""
    def decorate(read):
        @functools.wraps(read)
        def reading(case_id, *args, **options):
            try:
                answer = read(case_id, *args, **options)
            except foreground.KeptWaiting:
                return found(name, case_id, *args, **options)
            if (reading := getattr(_local, "reading", None)) is not None:
                kept = _SavedCanvas(answer) if name == "canvas" else pickle.dumps(answer)
                if sum(map(len, reading.values())) + len(kept) <= KEPT_BYTES:
                    reading[_key(name, case_id, args, options)] = kept
            return answer
        return reading
    return decorate


def _open(case_id, canvases):
    """Read what a user sees on opening the case. A page that fails is left out: it says then that it waits."""
    from . import case_derivation, diagnostics, main
    from .services import cases
    listed = [0, *(row["id"] for row in db.q_raw(
        "select id from canvases where case_id=? order by updated_at desc,id desc", [case_id]))] if canvases else []
    until = time.monotonic() + CANVAS_SECONDS
    totals = (lambda: cases.stats(str(case_id)), lambda: cases.first_page(str(case_id)), lambda: cases._case_counts(case_id),
              lambda: main.case_totals(case_id))
    for at, read in enumerate((*totals, *(functools.partial(main.whole_graph, case_id, canvas) for canvas in listed))):
        if case_derivation.ending() or at > len(totals) and time.monotonic() > until:
            break
        try:
            read()
        except Exception as error:  # noqa: BLE001 - the work goes on without it
            diagnostics.record("page_not_kept", error=error, case_id=case_id)


def _keep(cases, canvases):
    """Each page is read in a snapshot of its own, so that the user's pages have their turn between two. They are of one
    state: the case is as it was before the first of them. If it was written to meanwhile, once more, then not at all."""
    global _kept, _states
    kept, states = {}, {}
    for case_id in cases:
        for _ in range(2):
            _local.reading = dict(kept)
            try:
                before = _state(case_id)
                _open(case_id, canvases)
                if before is not None and _state(case_id) == before:
                    kept, states[case_id] = _local.reading, before
                    break
            finally:
                _local.reading = None
    _retire_canvases()
    _kept, _states = kept, states


def _retire_canvases():
    # A request can already have a detached copy when the work commits.
    for page in _kept.values():
        if isinstance(page, _SavedCanvas):
            page.drawing.retired.set()


def drop():
    """From here on the case is read as it stands. Called as the derivation commits, under the writers' lock."""
    global _kept, _states
    _retire_canvases()
    foreground.work, _kept, _states = None, {}, {}


@contextmanager
def prepared(case_id, *, whole, gives_way=False):
    """Around background work on the case that borrows memory.

    ``whole``: the work is one transaction, as the derivation is, and reads and writes all the while. No canvas of a
    large case is read beside it either. Otherwise the canvas is read as it stands. With ``gives_way`` it
    ends for a write of the user's; without, the write is refused (``foreground.waited``)."""
    from . import case_derivation
    from .services import upgrade_reread
    if db._headroom_thread == threading.get_ident():
        yield  # Within a write that borrowed for more than this: an import.
        return
    with _turn:
        others = [row["case_id"] for row in db.q_raw(
            "select distinct case_id from import_records where case_id<>? order by case_id", [case_id])] if whole else []
        brief = case_derivation.records(case_id) <= case_derivation.OPENING_ROWS
        if cases := [case for case in (case_id, *others) if upgrade_reread.large_write(case)]:
            _keep(cases, whole)
        foreground.work = foreground.Work(threading.get_ident(), int(case_id), whole, gives_way, brief)
        try:
            yield
        finally:
            drop()
