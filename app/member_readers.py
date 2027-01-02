"""Read several tables of one archive at the same time, each in a helper process.

A helper runs the very function the importer would run itself (``table_archive.read_leaf``) on the same bytes
with the same reading settings, and sends its plan back. The importer merges the plans in the archive's order, so
which member is finished first changes nothing. A helper decides nothing: whatever it cannot return (an error, a
crash, no memory) is read again in the importer, which then reports its own result or its own error.

Helpers hold no case data beyond the member they read, open no database and no network connection, and end with the
archive. FUNDS_TRACE_READERS=0 switches them off; a number sets how many may run.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import copyreg
import decimal
import importlib
import io
import os
import pickle
import queue
import struct
import subprocess
import sys
import threading

from . import import_progress, paths, pdf_glyphs, write_resources

SETTING = "FUNDS_TRACE_READERS"
ARGUMENT = "--table-reader"
MOST = 4
# Starting a helper costs about two seconds of one processor: a small archive is read faster without.
LEAST_BYTES = 6 * 1024 * 1024
# A table's rows take up to this many bytes of memory for each byte of its text, in the helper and again on arrival.
GROWTH = 24
HELPER_BYTES = 300 * 1024 * 1024
_SIZE = struct.Struct(">BQ")
_RESULT, _PROGRESS, _REFUSED = 1, 2, 3

# The settings a reading depends on. Every ContextVar of a module the readers load stands in one of these lists
# (tests/test_member_readers.py), so that a new one is decided here and never silently left at its default.
SENT = (
    ("statement_evidence", "_ACTIVE"), ("pdf_tables", "_ACTIVE"), ("identity_complement", "_VERSION"),
    ("unit_statement_reading", "_VERSION"), ("table_time_formats", "READINGS_OFF"),
    ("table_structure_reading", "_ACTIVE"), ("table_structure_reading", "_SOURCE_NAME"),
    ("table_structure_reading", "_FIXED"), ("table_structure_reading", "_DAYS"),
    ("table_structure_reading", "_PARSING"), ("table_structure_reading", "_REVERSAL_WORDS"),
    ("table_structure_reading", "_PACKAGE_NAME"), ("return_interval", "_ACTIVE"),
    ("table_import", "_BALANCE_READING_OFF"), ("unit_captions", "ELSEWHERE"), ("long_number_reading", "_ENABLED"),
    ("table_amount_sign", "PINYIN_ELSEWHERE"),
)
# One-place lists a reading marks as used: a helper fills its own, and the mark is set here when its plan is taken.
MARKED = (("statement_evidence", "_USED"), ("identity_complement", "_USED"), ("return_interval", "_USED"),
          ("long_number_reading", "_USED"))
# A parse that holds one of these answers questions about its own members as it goes: it stays in one process.
ALONE = (("table_import", "_MODEL_COLUMNS"), ("table_import", "_REGION_READINGS"), ("table_import", "_MEMBER_SCOPE"),
         ("table_import", "_WINDOW"), ("reversal_support", "_READBACK"))
# These say who asks, not how a table is read.
LOCAL = (("foreground", "_writing"), ("foreground", "_reading"), ("foreground", "_request"), ("pdf_glyphs", "_cancelled"))


def _variable(place):
    module, name = place
    found = getattr(importlib.import_module(f"app.{module}"), name)
    assert isinstance(found, ContextVar)
    return found


class _Pickler(pickle.Pickler):
    """Packed notes travel as the plain notes they hold; the importer packs them again as it merges."""
    dispatch_table = copyreg.dispatch_table.copy()


def _dump(value):
    from .import_staging import PackedDetails
    _Pickler.dispatch_table.setdefault(PackedDetails, lambda notes: (dict, (notes.copy(),)))
    out = io.BytesIO()
    _Pickler(out, pickle.HIGHEST_PROTOCOL).dump(value)
    return out.getbuffer()


def _send(stream, kind, data):
    stream.write(_SIZE.pack(kind, len(data)))
    stream.write(data)
    stream.flush()


def _receive(stream):
    head = stream.read(_SIZE.size)
    if len(head) != _SIZE.size:
        raise EOFError("the table reader ended")
    kind, size = _SIZE.unpack(head)
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("the table reader ended")
    return kind, data


def _command():
    if getattr(sys, "frozen", False):
        return [sys.executable, ARGUMENT]
    # -I drops the working directory from sys.path, so name the source root explicitly.
    return [sys.executable, "-I", "-B", "-u", "-c",
            "import sys; sys.path.insert(0, sys.argv.pop(1)); from app import member_readers; member_readers.main()",
            str(paths.ROOT)]


class _Helper:
    def __init__(self):
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen(_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, cwd=paths.ROOT, **options)

    def read(self, job):
        _send(self.process.stdin, _RESULT, job.request)
        job.request = None
        while True:
            kind, data = _receive(self.process.stdout)
            if kind != _PROGRESS:
                return data if kind == _RESULT else None
            job.progress = pickle.loads(data)

    def end(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except OSError:
                pass


class Stopped(RuntimeError):
    """The user cancelled the preview while helpers were reading."""


class Job:
    def __init__(self, request, size):
        self.request, self.size = request, size
        self.progress = self.data = None
        self.done = threading.Event()

    def result(self):
        """The helper's (leaf, marks), or None where the importer has to read the member itself."""
        shown, cancelled = None, pdf_glyphs._cancelled.get()
        while not self.done.wait(.2):
            if cancelled is not None and cancelled.is_set():
                raise Stopped("cancelled")
            if self.progress is not None and self.progress != shown:
                shown = self.progress
                import_progress.rows_read(shown[0])
                import_progress.rows_interpreted(shown[1], 1)
        data, self.data = self.data, None
        if data is None:
            return None
        try:
            leaf, marks, rows = pickle.loads(data)
        except Exception:
            return None
        import_progress.rows_read(rows)
        import_progress.rows_interpreted(1, 1)
        return leaf, marks


class Readers:
    """The helpers of one archive. ``submit`` returns a Job, or None where the importer reads the member itself."""

    def __init__(self, count):
        self.count = count
        self._jobs, self._threads, self._helpers = queue.SimpleQueue(), [], set()
        self._closed, self._lock = False, threading.Lock()

    def submit(self, arguments):
        settings = [(place, _variable(place).get()) for place in SENT]
        try:
            request = _dump((decimal.getcontext().copy(), settings, arguments))
        except Exception:
            return None
        job = Job(request, len(arguments["payload"]))
        if len(self._threads) < self.count:
            thread = threading.Thread(target=self._work, name="table-reader", daemon=True)
            self._threads.append(thread)
            thread.start()
        self._jobs.put(job)
        return job

    def _work(self):
        helper = None
        try:
            while (job := self._jobs.get()) is not None:
                try:
                    if helper is None:
                        helper = _Helper()
                        with self._lock:
                            self._helpers.add(helper)
                            if self._closed:
                                helper.process.kill()
                    job.data = helper.read(job)
                except Exception:
                    # No helper, or one that ended: this member is read by the importer, the next by a new helper.
                    if helper is not None:
                        self._end(helper)
                        helper = None
                finally:
                    job.request = None
                    job.done.set()
        finally:
            if helper is not None:
                self._end(helper)

    def _end(self, helper):
        with self._lock:
            self._helpers.discard(helper)
        helper.end()

    def close(self):
        with self._lock:
            self._closed = True
            for helper in self._helpers:
                if helper.process.poll() is None:
                    helper.process.kill()
        for _ in self._threads:
            self._jobs.put(None)
        for thread in self._threads:
            thread.join()


def take_marks(marks):
    for place, mark in zip(MARKED, marks, strict=True):
        if mark and (holder := _variable(place).get()) is not None:
            holder[0] = mark


def _wanted():
    setting = os.environ.get(SETTING, "")
    if setting.isdecimal():
        return int(setting), True
    # One processor stays free for the window and the database.
    return min(MOST, (os.cpu_count() or 1) - 1), False


@contextmanager
def for_archive(sizes):
    """Helpers for an archive whose tables have these expanded sizes, or None where one process reads it as fast."""
    count, told = _wanted()
    count = min(count, len(sizes))
    if count < 2 or not told and sum(sizes) < LEAST_BYTES or any(_variable(place).get() is not None for place in ALONE):
        yield None
        return
    if not told:
        # Half of the free memory, never the last two GiB: models, database and window go on beside the import.
        free = write_resources.available_bytes() or 0
        room = min(free // 2, free - 2 * 1024**3)
        while count > 1 and count * HELPER_BYTES + sum(sorted(sizes)[-count:]) * GROWTH > room:
            count -= 1
        if count < 2:
            yield None
            return
    readers = Readers(count)
    try:
        yield readers
    finally:
        readers.close()


class _Sink:
    """Reports the rows of the member this helper reads, at most five times a second."""

    def __init__(self, stream):
        import time
        self.clock, self.stream, self.sent, self.rows, self.member_share = time.monotonic, stream, 0.0, 0, 0.0
        self.bytes_total = self.member_bytes = 1
        self.summarizing = False

    def at(self, position):
        self.rows = max(self.rows, position)
        self._tell()

    def next_member(self, size=None):
        pass

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "member_share" and "summarizing" in self.__dict__:
            self._tell()

    def _tell(self):
        if (now := self.clock()) - self.sent >= .2:
            self.sent = now
            _send(self.stream, _PROGRESS, pickle.dumps((self.rows, self.member_share)))


def _answer(request, stream):
    from . import table_archive
    from .import_staging import DetailsPool
    context, settings, arguments = pickle.loads(request)
    decimal.setcontext(context)
    for place, value in settings:
        _variable(place).set(value)
    holders = [[False] for _ in MARKED]
    for place, holder in zip(MARKED, holders, strict=True):
        _variable(place).set(holder)
    pool = DetailsPool() if arguments.pop("packed") else None
    try:
        sink = _Sink(stream)
        with import_progress.reporting(sink):
            leaf = table_archive.read_leaf(details_pool=pool, **arguments)
        return _dump((leaf, [holder[0] for holder in holders], sink.rows))
    finally:
        if pool is not None:
            pool.close()


def main():
    """A helper: plans of tables from standard input to standard output until the importer closes it."""
    source, target = sys.stdin.buffer, os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    # Nothing a library prints may stand between two plans.
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    from contextvars import copy_context
    while True:
        try:
            _kind, request = _receive(source)
        except EOFError:
            return
        try:
            kind, data = _RESULT, copy_context().run(_answer, request, target)
        except Exception:
            kind, data = _REFUSED, b""
        del request
        _send(target, kind, data)
        del data
