"""Whether the user is at work, for background work that would hold the write lock.

A background worker that takes the lock again as soon as it let it go keeps a
waiting request out: the lock is not handed over in turn. The worker asks here
first. A case it holds already is given up once a write of the user's
waits for it (``kept_waiting``; services.upgrade_reread). Known in this process
only, and nothing here takes the write lock.
"""
from collections import namedtuple
from contextlib import contextmanager
from contextvars import ContextVar
import re
import sys
import threading
import time

from fastapi import HTTPException

# A user's action is several requests, one after another; between them nobody waits.
AFTER_WRITE = 2.0
# Between the files of one import, and while its preview is on screen to be confirmed.
AFTER_IMPORT = 30.0

_WRITES = frozenset(("POST", "PUT", "PATCH", "DELETE"))
_IMPORT_PATH = re.compile(r"/api/(v1/cases/[^/]+/(imports|reread/sources)|import)/")
# Requests that send much and only read.
_READS = re.compile(r"/api/(flows/by-ids|canvas/investigation/\w+|graph/view|track/review|context/(edge|summary)|"
                    r"export/graph\.\w+|analysis/(run|paths|report|principal(/network)?(/export)?))")
# Imports and restores, which show how far they are: these wait.
_WAITS = re.compile(r"/api/cases/import(-jobs)?")
# The threads that write what the user committed or restores (services.imports, services.case_package_jobs).
_WRITERS = re.compile(r"import-[0-9a-f]{8}|case-package-import")

_guard = threading.Lock()
_open = 0
_open_imports = 0  # those of them that write an import
_quiet_from = 0.0  # the monotonic time from which the user's last write no longer holds background work back
imported_at = 0.0  # when an import was last seen at work
_written_at = 0.0  # when the user's last write was answered
_writing = ContextVar("foreground_write", default=False)  # this code answers a write of the user's
_reading = ContextVar("foreground_read", default=False)  # this code answers a request that only reads
_waits = {}  # threads of the user's writes that wait for the write lock -> (since when, whether it only reads)
# Background work that holds the memory, None without one (``pages_beside``). ``brief``: on a small case, over in seconds
# as a rule, which a request waits for; otherwise it takes minutes, and no read waits for it.
Work = namedtuple("Work", "thread case whole gives_way brief")
work = None
# How long a request waits for such work before it says so, a write that the work gives way to, and any for brief work.
SOON, GIVING_WAY, BRIEF = 2.0, 7.0, 60.0
_request = ContextVar("foreground_request", default=None)  # the request this code answers


class GaveWay(Exception):
    """Background work ended before its commit because the user waited for it: nothing of it is written."""


class KeptWaiting(HTTPException):
    """A request that would wait for minutes for background work on a case (``pages_beside``): it says so instead."""

    def __init__(self, same):
        super().__init__(409, f"后台正在核对{'本案' if same else ''}流水，请稍后再试。", headers={"X-FundsTrace-Case": "waits"})


class request:
    """Around one request, until its response begins."""

    def __init__(self, method, path):
        self._writes = method in _WRITES
        self._reads = method in ("GET", "HEAD") or _READS.fullmatch(path) is not None
        # Deleting uploads that have expired is a click like any other.
        self._imports = self._writes and _IMPORT_PATH.match(path) is not None and not path.endswith("/imports/cleanup")
        self._waits = self._imports and method != "DELETE" or _WAITS.fullmatch(path) is not None
        self._begun = False

    def __enter__(self):
        global _open, _open_imports
        self._token = _writing.set(self._writes)
        self._read = _reading.set(self._reads)
        self._this = _request.set(self)
        with _guard:
            _open += 1
            _open_imports += self._imports

    def __exit__(self, *exc):
        global _open, _open_imports
        with _guard:
            _open -= 1
            _open_imports -= self._imports
            if self._writes:
                _ended(self._imports)
        _writing.reset(self._token)
        _reading.reset(self._read)
        _request.reset(self._this)


def _ended(imports):
    global _quiet_from, _written_at, imported_at
    _written_at = now = time.monotonic()
    _quiet_from = max(_quiet_from, now + (AFTER_IMPORT if imports else AFTER_WRITE))
    if imports:
        imported_at = now


def busy():
    """A request is being answered, an import or a restore is being written, or one of them only just ended."""
    writing = any(_WRITERS.fullmatch(thread.name) for thread in threading.enumerate())
    with _guard:
        if writing:
            _ended(True)
        return writing or _open > 0 or time.monotonic() < _quiet_from


def importing():
    """Another thread writes an import, also one interrupted before (``import-resume``), or a restore: what the user
    waits for, and what needs the memory."""
    this = threading.current_thread()
    return any(thread is not this and (thread.name == "import-resume" or _WRITERS.fullmatch(thread.name))
               for thread in threading.enumerate())


def imports():
    """The user imports: a file is read or written, or was a moment ago and the next may follow.

    Unlike ``busy`` no other request counts: the canvas asks again and again for the very work that waits here."""
    global imported_at
    writing = importing()
    with _guard:
        if writing:
            imported_at = time.monotonic()
        return writing or _open_imports > 0 or imported_at > 0 and time.monotonic() < imported_at + AFTER_WRITE


def answering():
    """This code answers a write of the user's."""
    return _writing.get()


def only_reads():
    """The request this code answers turns out to read only: nothing gives way to it."""
    _reading.set(True)
    if (request := _request.get()) is not None:
        request._reads = True


def reads():
    """This code answers a request that only reads, whatever its method."""
    return _reading.get()


def patient():
    """Whether this code waits for a lock as long as it takes: outside a request, for an import or a restore, and for a
    write that has held a lock before, which is not left half done."""
    request = _request.get()
    return request is None or not request._reads and (request._waits or request._begun)


def begun():
    """The request this code answers holds a lock now."""
    if (request := _request.get()) is not None:
        request._begun = True


def waited(owner, since):
    """A request has waited since then for the lock the thread ``owner`` holds: ``KeptWaiting`` once it is to say so.
    The time from which it waits for background work."""
    now = time.monotonic()
    if work is None or owner != work.thread or not (work.brief or work.whole or _reading.get()):
        return now
    if now - since >= (BRIEF if work.brief else GIVING_WAY if work.gives_way and not _reading.get() else SOON):
        raise KeptWaiting(same=False)
    return since


def idle_for():
    """Seconds since the user's last write was answered."""
    return time.monotonic() - _written_at


@contextmanager
def waiting():
    """Around a wait for the write lock: known here while it is a write of the user's that waits."""
    thread = threading.current_thread()
    if thread in _waits or not (_writing.get() or _WRITERS.fullmatch(thread.name)):
        yield
        return
    _waits[thread] = time.monotonic(), _reading.get()
    try:
        yield
    finally:
        del _waits[thread]


def kept_waiting(seconds):
    """A write of the user's has waited this long for the write lock, or a read sent like one: not beside ``work``, where
    it is answered without the lock."""
    now = time.monotonic()
    return any(now - since >= seconds and not (reads and work is not None) for since, reads in list(_waits.values()))


_round = threading.local()  # ``check``: of the write of this thread that gives way


@contextmanager
def giving_way(check):
    """Around a write of this thread that gives way: ``check`` raises ``GaveWay`` once it is to end."""
    outer, _round.check = getattr(_round, "check", None), check
    try:
        yield
    finally:
        _round.check = outer


def may_give_way():
    """A point of a long calculation at which it may end for the user, as at each of its statements (``db.con``)."""
    if (check := getattr(_round, "check", None)) is not None:
        check()


def steps(items):
    """The items of a long calculation, each of them such a point; the items themselves where nothing gives way."""
    check = getattr(_round, "check", None)
    return items if check is None else _checked(items, check)


def _checked(items, check):
    for item in items:
        check()
        yield item


def take_quick_turns():
    """Requests stay quick while a thread of this process computes, as the reading of an original does for minutes.

    Python runs one thread at a time. A thread that wants its turn waits for the switch interval before
    the running one is asked to stop: 5 ms as delivered, on Windows up to a tick of its clock, about 15.
    One small file sent to a page takes dozens of turns, so a case took half a minute to open.
    """
    # Not less: Windows counts this wait in whole milliseconds and below one does not wait at all. Two computing
    # threads would then take the turn from each other without end, and each be many times slower.
    sys.setswitchinterval(0.001)
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.WinDLL("winmm").timeBeginPeriod(1)  # the clock's tick; the whole system's before Windows 10 2004
        except (OSError, AttributeError):
            pass  # turns then come with the usual tick, as before


def reset():
    """A new start (tests): no request or import of before is remembered."""
    global _quiet_from, _written_at, imported_at
    with _guard:
        _quiet_from = _written_at = imported_at = 0.0
