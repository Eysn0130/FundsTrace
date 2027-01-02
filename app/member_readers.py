"""Read several tables of one archive at the same time, each in a helper process.

A helper runs the very function the importer would run itself (``table_archive.read_leaf``) on the same bytes
with the same reading settings, and sends its plan back. The importer merges the plans in the archive's order, so
which member is finished first changes nothing. A helper decides nothing: whatever it did not read to the end (an
error, a member it calls unreadable, a crash, no memory, no sign of life) is read again in the importer, which then
reports its own result or its own error.

Helpers hold no case data beyond the member they read, open no database and no network connection, and end with the
archive or with the importer. Together with the plans that wait to be merged they stay within ``_room``; a member
that does not fit is read in the importer. FUNDS_TRACE_READERS=0 switches them off; a number sets how many may run.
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
import time
import zipfile

from . import diagnostics, import_progress, paths, pdf_glyphs, table_import, write_resources

SETTING = "FUNDS_TRACE_READERS"
ARGUMENT = "--table-reader"
MOST = 4
# Starting a helper costs about two seconds of one processor: a small archive is read faster without.
LEAST_BYTES = 6 * 1024 * 1024
HELPER_BYTES = 300 * 1024 * 1024
# What a member may take in a helper: for each line and each byte of a text, for each byte of a workbook's unpacked
# parts, for each byte of an XLS file. Measured: 17 to 27 KiB a row, and less than half of this again on arrival.
LINE_BYTES, TEXT_GROWTH, XML_GROWTH, XLS_GROWTH = 28 * 1024, 8, 48, 160
# A helper that says nothing for this long is given up. It reports every few seconds while its interpreter runs.
SILENCE, BEAT = 120, 5
# After being told to end it has this long. Then nobody waits for it, or for the thread that listens to it.
GRACE = 10
# After this many helpers in a row that failed, the importer reads the rest itself.
FAILURES = 3
_SIZE = struct.Struct(">BQ")
_RESULT, _PROGRESS, _REFUSED, _REQUEST, _PAYLOAD = 1, 2, 3, 4, 5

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
    ("table_amount_sign", "PINYIN_ELSEWHERE"), ("table_archive", "_MEMBER_MAPPINGS"),
)
# One-place lists a reading marks as used: a helper fills its own, and the mark is set here when its plan is taken.
MARKED = (("statement_evidence", "_USED"), ("identity_complement", "_USED"), ("return_interval", "_USED"),
          ("long_number_reading", "_USED"))
# A parse that holds one of these answers questions about its own members as it goes: it stays in one process.
ALONE = (("table_import", "_MODEL_COLUMNS"), ("table_import", "_REGION_READINGS"), ("table_import", "_MEMBER_SCOPE"),
         ("table_import", "_WINDOW"), ("reversal_support", "_READBACK"))
# These say who asks, not how a table is read.
LOCAL = (("row_readers", "_COUNTS"), ("foreground", "_writing"), ("foreground", "_reading"), ("foreground", "_request"), ("pdf_glyphs", "_cancelled"),
         ("services.desktop_model_trial", "_first_grant"), ("services.desktop_model_trial", "_kept_first"),
         ("services.desktop_model_trial", "_paired_validation"), ("services.decisions.shown_text", "_ABOUT"))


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


def _command(memory):
    if getattr(sys, "frozen", False):
        return [sys.executable, ARGUMENT, str(memory)]
    # -I drops the working directory from sys.path, so name the source root explicitly.
    return [sys.executable, "-I", "-B", "-u", "-c",
            "import sys; sys.path.insert(0, sys.argv.pop(1)); from app import member_readers; member_readers.main(int(sys.argv[2]))",
            str(paths.ROOT), ARGUMENT, str(memory)]


class _Helper:
    def __init__(self, memory):
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen(_command(memory), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, cwd=paths.ROOT, **options)

    def read(self, job):
        job.heard = time.monotonic()
        _send(self.process.stdin, _REQUEST, job.request)
        _send(self.process.stdin, _PAYLOAD, job.payload)
        job.request = job.payload = None
        while True:
            kind, data = _receive(self.process.stdout)
            job.heard = time.monotonic()
            if kind != _PROGRESS:
                return data if kind == _RESULT else None
            if data:
                job.progress = pickle.loads(data)

    def kill(self):
        """Never raises: Windows refuses to end a process that is just ending by itself."""
        try:
            if self.process.poll() is None:
                self.process.kill()
        except OSError:
            pass

    def end(self):
        self.kill()
        try:
            self.process.wait(timeout=GRACE)
        except subprocess.TimeoutExpired:
            pass  # It ends with its closed input.
        for stream in (self.process.stdin, self.process.stdout):
            try:
                stream.close()
            except OSError:
                pass


class Stopped(table_import.TableImportError):
    """The user cancelled the preview while helpers were reading; told as any reading that was stopped."""


class Job:
    def __init__(self, request, payload, cost, served=lambda: True, lost=lambda: None):
        self.served, self.lost = served, lost
        self.request, self.payload, self.cost = request, payload, cost
        self.progress = self.data = self.heard = self.helper = None
        self.done = threading.Event()

    def result(self):
        """The helper's (leaf, marks), or None where the importer has to read the member itself."""
        shown, cancelled, ending = None, pdf_glyphs._cancelled.get(), None
        while not self.done.wait(.2):
            if cancelled is not None and cancelled.is_set():
                raise Stopped("反馈包读取或完整性校验失败，整包未接纳")
            if self.heard is None and not self.served():
                return None
            if self.heard is not None and time.monotonic() - self.heard > SILENCE:
                ending = ending or time.monotonic()
                if self.helper is not None:
                    self.helper.kill()  # Its thread then finds the pipe closed and ends the job without a plan.
                if time.monotonic() - ending > GRACE:
                    self.lost()  # It cannot be ended, or never started. A late answer finds nobody.
                    return None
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


def member_cost(payload, suffix):
    """The memory one table may need in a helper, or None where it cannot be told."""
    if suffix == ".xls":
        return len(payload) * XLS_GROWTH
    if suffix == ".xlsx":
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as book:
                return sum(info.file_size for info in book.infolist() if info.filename.endswith(".xml")) * XML_GROWTH
        except (zipfile.BadZipFile, RuntimeError, OSError, ValueError, NotImplementedError):
            return None
    # Rows may end in a carriage return alone.
    return max(payload.count(b"\n"), payload.count(b"\r")) * LINE_BYTES + len(payload) * TEXT_GROWTH


class Readers:
    """The helpers of one archive. ``submit`` returns a Job, or None where the importer reads the member itself."""

    def __init__(self, count, room):
        self.count, self.room, self.costs = count, room, []
        self._jobs, self._threads, self._helpers = queue.SimpleQueue(), [], set()
        self._closed, self._failed, self._lost, self._lock = False, 0, False, threading.Lock()

    def fits(self, cost):
        """Whether the member may be read now: every open member takes its cost, one plan at a time half of it here."""
        costs, helpers = [*self.costs, cost], min(len(self._threads) + 1, self.count)
        return sum(costs) + max(costs) // 2 + helpers * HELPER_BYTES <= self.room

    def submit(self, arguments, payload, cost):
        if self._failed >= FAILURES or self._lost:
            return None
        settings = [(place, _variable(place).get()) for place in SENT]
        try:
            request = _dump((decimal.getcontext().copy(), settings, arguments))
        except Exception:
            return None
        if len(self._threads) < self.count:
            thread = threading.Thread(target=self._work, name="table-reader", daemon=True)
            try:
                thread.start()
            except RuntimeError:
                # The system starts no more threads: those there are go on alone, or the importer does.
                if not self._threads:
                    return None
                self.count = len(self._threads)
            else:
                self._threads.append(thread)
        job = Job(request, payload, cost, self._served, self._lose)
        self.costs.append(cost)
        self._jobs.put(job)
        return job

    def _served(self):
        """Whether a job no helper took yet may still be taken."""
        return not self._lost and any(thread.is_alive() for thread in self._threads)

    def _lose(self):
        self._lost = True
        diagnostics.record("table_readers_lost")

    def release(self, job):
        self.costs.remove(job.cost)

    def _work(self):
        helper = None
        try:
            while (job := self._jobs.get()) is not None:
                try:
                    if self._closed or self._lost or self._failed >= FAILURES:
                        continue
                    job.heard = time.monotonic()
                    if helper is None:
                        helper = _Helper(self.room)
                        with self._lock:
                            self._helpers.add(helper)
                            if self._closed:
                                helper.kill()
                    job.helper = helper
                    job.data = helper.read(job)
                    with self._lock:
                        self._failed = 0
                    if job.cost > HELPER_BYTES:
                        # Python may keep the memory of a large table: the next one gets a new helper.
                        self._end(helper)
                        helper = None
                except Exception as error:
                    # No helper, or one that ended: this member is read by the importer, the next by a new helper.
                    with self._lock:
                        self._failed += 1
                        given_up = self._failed == FAILURES and not self._closed
                    if given_up:
                        diagnostics.record("table_readers_given_up", error=error)
                    if helper is not None:
                        self._end(helper)
                        helper = None
                finally:
                    job.request = job.payload = None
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
                helper.kill()
        for _ in self._threads:
            self._jobs.put(None)
        # A helper that cannot be ended keeps its own thread, a daemon, and nothing else.
        until = time.monotonic() + GRACE + 5
        for thread in self._threads:
            thread.join(max(0, until - time.monotonic()))


def take_marks(marks):
    for place, mark in zip(MARKED, marks, strict=True):
        if mark and (holder := _variable(place).get()) is not None:
            holder[0] = mark


def _room():
    """Half of the free memory, never the last two GiB: models, database and window go on beside the import."""
    free = write_resources.available_bytes() or 0
    return min(free // 2, free - 2 * 1024**3)


@contextmanager
def for_archive(size, tables):
    """Helpers for an archive with so many bytes and table or archive members, or None where one process does as well."""
    setting = os.environ.get(SETTING, "")
    # One processor stays free for the window and the database.
    count = min(MOST, int(setting) if setting.isdecimal() else (os.cpu_count() or 1) - 1)
    if (count < 2 or not tables or not setting.isdecimal() and size < LEAST_BYTES
            or any(_variable(place).get() is not None for place in ALONE)
            or (room := _room()) < 2 * HELPER_BYTES):
        yield None
        return
    readers = Readers(count, room)
    try:
        yield readers
    finally:
        readers.close()


class _Sink:
    """Reports the rows of the member this helper reads, at most five times a second."""

    def __init__(self, stream):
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
            self.stream(_PROGRESS, pickle.dumps((self.rows, self.member_share)))


def _answer(request, payload, stream):
    from . import row_readers, table_archive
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
        with import_progress.reporting(sink), row_readers.counting() as rows:
            leaf = table_archive.read_leaf(payload, details_pool=pool, **arguments)
        if leaf["unread"]:
            # Whatever went wrong here, a lack of memory too, may look like a damaged file: the importer judges it.
            return None
        leaf["rows_read"] = dict(rows)
        return _dump((leaf, [holder[0] for holder in holders], sink.rows))
    finally:
        if pool is not None:
            pool.close()


def _requests(source, found):
    """Hand over each request, and end the helper at once when the importer closes the pipe or is gone."""
    try:
        while True:
            _kind, request = _receive(source)
            _kind, payload = _receive(source)
            found.put((request, payload))
            del request, payload
    finally:
        os._exit(0)


def main(memory=None):
    """A helper: plans of tables from standard input to standard output until the importer closes it."""
    source, target = sys.stdin.buffer, os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    # Nothing a library prints may stand between two plans.
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    if sys.platform == "win32" and memory:
        from .windows_import_job import limit_current_process
        limit_current_process(memory)
    from contextvars import copy_context
    lock, found = threading.Lock(), queue.SimpleQueue()

    def stream(kind, data):
        with lock:
            _send(target, kind, data)

    def beat():
        while True:
            time.sleep(BEAT)
            stream(_PROGRESS, b"")

    threading.Thread(target=_requests, args=(source, found), daemon=True).start()
    threading.Thread(target=beat, daemon=True).start()
    while True:
        request, payload = found.get()
        try:
            data = copy_context().run(_answer, request, payload, stream)
        except Exception:
            data = None
        del request, payload
        stream(_REFUSED if data is None else _RESULT, data or b"")
        del data
