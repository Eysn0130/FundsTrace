"""Lifetime of the tracked population behind a canvas answer or an original link."""
from collections import defaultdict
from contextlib import contextmanager
from threading import Event, Lock
from weakref import WeakSet

from .. import db


_lock = Lock()
_live = WeakSet()  # Only pending selections, their tasks and retained answers keep a drawing alive.


class Drawing:
    """Start watching *before* opening the committed view that selects the rows."""

    def __init__(self, case, canvas):
        self.case, self.canvas = case, canvas
        self.database = db.DB_PATH
        self.retired = Event()
        self.digest = None
        self._first = None
        with _lock:
            _live.add(self)

    def selected(self, digest):
        # A commit can finish before even the first SELECT returns. Compare
        # its digest with the rows actually used, never with a second SELECT.
        self.digest = digest
        self._observe(digest)
        return self

    def _observe(self, digest):
        with _lock:
            if self._first is None:
                self._first = digest
            elif self._first != digest:
                self.retired.set()

    def matches(self, case, canvas, digest):
        """Compare with a fresh database reading, never a digest supplied by a caller."""
        if (db.DB_PATH, case, canvas) != (self.database, self.case, self.canvas):
            return False
        if self.digest != digest:
            self.retired.set()
        return not self.retired.is_set()


@contextmanager
def editing(case, canvas=None):
    """Inside the writing transaction. A case-level judgment can redraw several canvases."""
    yield
    db.after_db_scope(_settled, case, canvas)


def _settled(case, canvas):
    # db.transaction runs this under the writer lock after the outermost commit
    # OR rollback. Only the resulting membership matters, even for nested writes.
    # A new selection starting after this point can only read the settled state.
    views = defaultdict(list)
    with _lock:
        for view in _live:
            if (view.database == db.DB_PATH and view.case == case and not view.retired.is_set()
                    and (canvas is None or canvas == view.canvas)):
                views[view.canvas].append(view)
    for number, pending in views.items():
        try:
            from . import trace_review
            # Deleting an empty named canvas does not change its row digest.
            exists = not number or db.q_raw("select 1 from canvases where case_id=? and id=?", [case, number])
            digest = trace_review.canvas_membership(case, number) if exists else None
        except Exception:
            # The edit already settled. A failed check cannot retry a write or
            # leave an unverified answer in service.
            digest = None
        for view in pending:
            if digest is None:
                view.retired.set()
            else:
                view._observe(digest)
