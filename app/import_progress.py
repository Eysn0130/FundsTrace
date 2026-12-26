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


def message_of(import_id):
    """The step the write of this import is in now, whichever of its attempts."""
    with _write_lock:
        return next((message for key, message in _writing.items() if str(key[1]) == str(import_id)), None)


class Rows:
    """Rows read so far: finished members plus the furthest row of the current one.

    Also an estimate of how much of the upload has been interpreted, by bytes:
    the finished members' sizes plus the current member's size times the share
    of its rows interpreted, over the expected total (the expanded sizes of an
    archive's members, or the file's size). Once every member is read the
    preview is ``summarizing``: binding, checking and the summary remain.
    """

    def __init__(self):
        self.finished, self.current = 0, 0
        self.bytes_total = self.bytes_finished = self.member_bytes = 0
        self.member_share = 0.0
        self.summarizing = False
        self._peak = 0

    @property
    def total(self):
        return self.finished + self.current

    @property
    def percent(self):
        """0-99 while reading, None before any size is known; never 100 before the preview returns."""
        if not self.bytes_total:
            return None
        done = self.bytes_finished + self.member_bytes * self.member_share
        # A second reading pass (a retry, a reference check) never moves the share back.
        self._peak = max(self._peak, 0, min(99, int(100 * done / self.bytes_total)))
        return self._peak

    def at(self, position):
        self.current = max(self.current, position)

    def next_member(self, size=None):
        self.finished, self.current = self.finished + self.current, 0
        self.bytes_finished += self.member_bytes
        self.member_bytes, self.member_share = size or 0, 0.0


def rows_read(position):
    """The current table has been collected up to this row."""
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.at(position)


def next_member(size=None):
    """An archive moves to its next member, of ``size`` expanded bytes."""
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.next_member(size)


def expect(size, *, archive=False):
    """The bytes this preview will interpret: a file's size, or (``archive``) its members' expanded sizes."""
    sink = getattr(_local, "sink", None)
    if sink is not None and size and (archive or not sink.bytes_total):
        sink.bytes_total = size
        if archive:
            # The archive's own bytes are not interpreted; its members are, one by one.
            sink.bytes_finished, sink.member_bytes, sink.member_share = 0, 0, 0.0
        elif not sink.member_bytes:
            sink.member_bytes = size


def rows_interpreted(index, count):
    """The current table's rows have been interpreted up to ``index`` of ``count``."""
    sink = getattr(_local, "sink", None)
    if sink is not None and count:
        sink.member_share = min(1.0, index / count)


def reading():
    """A reading pass starts (again): the preview is not summarizing until it ends."""
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.summarizing = False


def summarizing():
    """Every member is read; the preview binds, checks and summarizes."""
    sink = getattr(_local, "sink", None)
    if sink is not None:
        sink.summarizing, sink.member_share = True, 1.0


@contextmanager
def reporting(sink):
    previous = getattr(_local, "sink", None)
    _local.sink = sink
    try:
        yield
    finally:
        _local.sink = previous
