"""In-memory progress for a preview or an active import attempt.

Readers report how far the current table has been collected; an archive marks
each new member. A table read more than once (for example while choosing its
delimiter) counts its furthest position, not every pass. Only a preview that
installed a sink with reporting() observes row counts. Write phases live only
for the duration of one import attempt and carry no committed row counts.
"""
from contextlib import contextmanager
import threading

_local = threading.local()
_writing = {}
_write_lock = threading.Lock()


def _key(session):
    return tuple(session[key] for key in ("case_id", "import_id", "surface", "owner_token", "attempt"))


@contextmanager
def writing(session):
    """Publish a stage name only. Progress readers never depend on the writer transaction."""
    key = _key(session)

    def phase(message):
        with _write_lock:
            _writing[key] = message

    try:
        yield phase
    finally:
        with _write_lock:
            _writing.pop(key, None)


def write_message(session):
    with _write_lock:
        return _writing.get(_key(session))


class Rows:
    """Rows read so far: finished members plus the furthest row of the current one."""

    def __init__(self):
        self.finished, self.current = 0, 0

    @property
    def total(self):
        return self.finished + self.current

    def at(self, position):
        self.current = max(self.current, position)

    def next_member(self):
        self.finished, self.current = self.finished + self.current, 0


def rows_read(position):
    """The current table has been collected up to this row."""
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.at(position)


def next_member():
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.next_member()


@contextmanager
def reporting(sink):
    previous = getattr(_local, "sink", None)
    _local.sink = sink
    try:
        yield
    finally:
        _local.sink = previous
