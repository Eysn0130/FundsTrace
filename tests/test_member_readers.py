"""Tables of one archive read side by side give exactly the plan of reading them one by one."""
from collections.abc import Mapping
import contextvars
import csv
import decimal
import io
import json
from pathlib import Path
import re
import sys
import threading
import time
import zipfile

import openpyxl
import pytest

import app
from app import import_progress, member_readers, paths, pdf_glyphs, table_archive, table_import
from app.import_staging import StagedSequence

HEAD = ["交易时间", "交易流水号", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "账户余额", "摘要"]


def table(rows, seed, *, currency=None, letters=("借", "贷"), broken=False):
    out, balance = io.StringIO(), 1_000_000
    writer = csv.writer(out)
    writer.writerow(HEAD + (["币种"] if currency else []))
    for number in range(rows):
        paid, cents = number % 3 == 0, 100 * number + seed
        balance += -cents if paid else cents
        row = [f"2026-01-{number % 28 + 1:02d} 10:{number % 60:02d}:{seed % 60:02d}", f"S{seed:03d}{number:05d}", f"62220{seed:011d}",
               "合成甲", f"62280{number % 7:011d}", f"合成乙{number % 7}", letters[0 if paid else 1], f"{cents / 100:.2f}",
               f"{balance / 100:.2f}", ("转账", "冲正", "退款", "")[number % 4], *([currency] if currency else [])]
        writer.writerow(row[:4] + ['"断开'] if broken and number == rows // 2 else row)
    return out.getvalue().encode("utf-8-sig")


def archive(members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name, payload in members:
            target.writestr(name, payload)
    return out.getvalue()


def plain(value):
    """Every value with its type, in the plan's own order."""
    if isinstance(value, Mapping):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, StagedSequence):
        return ["staged", *map(plain, value)]
    if isinstance(value, (list, tuple)):
        return [type(value).__name__, *map(plain, value)]
    if isinstance(value, (set, frozenset)):
        return sorted(map(repr, value))
    return f"{type(value).__name__}:{value!r}"


@pytest.fixture
def read(monkeypatch):
    taken = []
    real = member_readers.Job.result

    def result(job):
        answer = real(job)
        taken.append(answer is not None)
        return answer

    monkeypatch.setattr(member_readers.Job, "result", result)

    # How much memory is free here must not decide which way a test reads.
    monkeypatch.setattr(member_readers.write_resources, "available_bytes", lambda: 64 * 1024**3)

    def run(payload, readers, *, staged=False, kept=True):
        monkeypatch.setenv(member_readers.SETTING, str(readers))
        taken.clear()
        source = io.BytesIO(payload)
        profile = table_archive.evidence_profile(source)
        source.seek(0)
        try:
            plan = table_archive.parse(
                source, profile, structure_reading=True, amount_sign=True, _stage=staged, _operation_scopes=staged,
                member_isolation=table_archive.MEMBER_ISOLATION_POLICY if kept else None,
                member_retention=table_archive.MEMBER_RETENTION_POLICY if kept and profile in table_archive.EVIDENCE_PROFILES else None)
        except table_import.TableImportError as error:
            return str(error), list(taken)
        pool, store = plan.pop("_details_pool", None), plan.pop("_plan_store", None)
        try:
            # json keeps the order of every mapping.
            return json.dumps(plain(plan), ensure_ascii=False), list(taken)
        finally:
            for held in (pool, store):
                if held is not None:
                    held.close()

    return run


MIXED = [("甲.csv", table(70, 1)), ("空.csv", b""), ("说明.txt", "本表金额单位：元\n".encode()), ("图.png", b"\x89PNG"),
         ("坏.csv", table(40, 2, broken=True)), ("包.zip", archive([("乙.csv", table(30, 3)), ("丙.csv", table(65, 4))])),
         (".DS_Store", b"x"), ("坏包.zip", b"PK\x03\x04"), ("丁.csv", table(20, 5))]
# The second pass of these is decided by what one member says of another.
CURRENCY = [("一.csv", table(40, 6)), ("二.csv", table(40, 7, currency="USD")), ("三.txt", "币种：港币\n".encode())]
LETTERS = [("一.csv", table(40, 8, letters=("D", "J"))), ("二.csv", table(40, 9, letters=("D", "D")))]


def workbook(rows, seed):
    book = openpyxl.Workbook()
    for row in csv.reader(io.StringIO(table(rows, seed).decode("utf-8-sig"))):
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


BOOKS = [("一.xlsx", workbook(30, 10)), ("二.csv", table(30, 11)), ("三.xlsx", workbook(25, 12))]


@pytest.mark.parametrize("staged", (False, True), ids=("plain", "staged"))
@pytest.mark.parametrize("members,sent_back", ((MIXED, 2), (CURRENCY, 0), (LETTERS, 0), (BOOKS, 0)), ids=("mixed", "currency", "letters", "books"))
def test_side_by_side_is_one_by_one(read, members, sent_back, staged):
    payload = archive(members)
    alone, taken = read(payload, 0, staged=staged)
    assert not taken and '"records"' in alone
    beside, taken = read(payload, 3, staged=staged)
    assert beside == alone
    # Only what a helper could not read is read again here.
    assert any(taken) and taken.count(False) <= sent_back


def helper(before):
    """A helper that runs ``before`` first."""
    return lambda memory: [sys.executable, "-B", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1))\n"
                           "from app import member_readers, table_archive, table_import\n" + before + "\nmember_readers.main()", str(paths.ROOT)]


def test_a_lack_of_memory_in_a_helper_is_no_damaged_file(read, monkeypatch):
    payload = archive(BOOKS)
    alone, _ = read(payload, 0)
    monkeypatch.setattr(member_readers, "_command", helper(
        "def fail(*args, **options): raise MemoryError()\ntable_import._collect_rows = fail"))
    beside, taken = read(payload, 2)
    assert beside == alone and "一.xlsx" in alone
    assert taken.count(False) >= 2


NUL = HEAD[0].encode() + b",\0\xff\xfe\x81\n1,2\n"


@pytest.mark.parametrize("members", (
    [("a.xlsx", b"PK\x03\x04broken"), ("b.csv", NUL), ("c.csv", table(30, 1)), ("d.csv", table(30, 2))],
    [("a.csv", NUL), ("b.xlsx", b"PK\x03\x04broken"), ("c.csv", table(30, 1)), ("d.csv", table(30, 2))],
    [("a.csv", table(30, 1)), ("b.csv", table(30, 2)), ("c.xlsx", b"PK\x03\x04broken")],
    [("a.csv", table(5, 1)), ("b.csv", NUL), ("../c.csv", table(5, 2))]), ids=("book", "text", "limit", "path"))
def test_the_first_error_of_the_archive_is_the_one_told(read, monkeypatch, members):
    for limit in ("MAX_RECORDS", "EVIDENCE_MAX_RECORDS"):
        monkeypatch.setattr(table_archive, limit, 40)
    payload = archive([("note.xlsx", workbook(2, 9)), *members])  # a workbook beside tables: the reading that takes both
    alone, _ = read(payload, 0, kept=False)
    beside, taken = read(payload, 3, kept=False)
    assert taken and '"records"' not in alone
    assert beside == alone


def test_the_settings_of_a_reading_and_its_marks_travel_with_it(monkeypatch):
    monkeypatch.setattr(member_readers, "_command", helper(
        "def leaf(payload, *, path, details_pool):\n"
        "    for place in member_readers.MARKED: member_readers._variable(place).get()[0] = path == 'marked'\n"
        "    return {'part': [payload, [member_readers._variable(place).get() for place in member_readers.SENT]], 'unread': path == 'unread'}\n"
        "table_archive.read_leaf = leaf"))

    def ask(readers, path):
        job = readers.submit({"path": path, "packed": False}, b"SYN", 1)
        answer = job.result()
        readers.release(job)
        return answer

    def run():
        for number, place in enumerate(member_readers.SENT):
            member_readers._variable(place).set(("SYN", number))
        marks = [[False] for _ in member_readers.MARKED]
        for place, mark in zip(member_readers.MARKED, marks):
            member_readers._variable(place).set(mark)
        readers = member_readers.Readers(1, 2**40)
        try:
            for path, expected in (("plain", False), ("marked", True)):
                leaf, told = ask(readers, path)
                assert leaf["part"] == [b"SYN", [("SYN", number) for number in range(len(member_readers.SENT))]]
                assert told == [expected] * len(marks)
                member_readers.take_marks(told)
                assert marks == [[expected]] * len(marks)
            assert ask(readers, "unread") is None
            assert not readers.costs
        finally:
            readers.close()

    contextvars.copy_context().run(run)


def test_a_helper_ends_with_its_importer_in_the_middle_of_a_table():
    reader = member_readers._Helper(0)
    try:
        arguments = {"path": "a.csv", "suffix": ".csv", "profile": table_archive.BANK_SOURCE_EVIDENCE_PROFILE, "packed": False}
        settings = [(place, member_readers._variable(place).get()) for place in member_readers.SENT]
        request = member_readers._dump((decimal.getcontext().copy(), settings, arguments))
        member_readers._send(reader.process.stdin, member_readers._REQUEST, request)
        member_readers._send(reader.process.stdin, member_readers._PAYLOAD, table(60_000, 1))
        # Its first report of rows: it is in the middle of the table.
        while not member_readers._receive(reader.process.stdout)[1]:
            pass
        reader.process.stdin.close()
        assert reader.process.wait(timeout=10) == 0
        with pytest.raises(EOFError):
            while True:
                assert member_readers._receive(reader.process.stdout)[0] == member_readers._PROGRESS
    finally:
        reader.end()


def test_a_helper_without_a_sign_of_life_is_given_up(read, monkeypatch):
    payload = archive([("a.csv", table(30, 1)), ("b.csv", table(30, 2))])
    alone, _ = read(payload, 0)
    monkeypatch.setattr(member_readers, "SILENCE", .5)
    monkeypatch.setattr(member_readers, "_command", lambda memory: [sys.executable, "-c", "import time; time.sleep(60)"])
    assert read(payload, 2) == (alone, [False, False])


def test_open_members_stay_within_the_memory(monkeypatch, read):
    """Nested tables count as well, and what does not fit is read by the importer."""
    small = table(40, 1)
    cost = member_readers.member_cost(small, ".csv")
    opened, most = [], []
    submit = member_readers.Readers.submit

    def watched(readers, arguments, payload, cost):
        job = submit(readers, arguments, payload, cost)
        opened.append(arguments["path"])
        most.append(sum(readers.costs) + max(readers.costs) // 2 + readers.count * member_readers.HELPER_BYTES)
        assert most[-1] <= readers.room
        return job

    monkeypatch.setattr(member_readers.Readers, "submit", watched)
    payload = archive([("a.csv", small), ("b.zip", archive([("c.csv", table(40, 2)), ("large.csv", table(400, 3))])), ("d.csv", table(40, 4))])
    alone, _ = read(payload, 0)
    monkeypatch.setattr(member_readers, "_room", lambda: 2 * member_readers.HELPER_BYTES + 5 * cost // 2 + 1000)
    beside, taken = read(payload, 2)
    assert beside == alone
    assert opened == ["a.csv", "b.zip/c.csv", "d.csv"] and all(taken)


def test_members_behind_a_slow_table_do_not_pile_up(read, monkeypatch):
    monkeypatch.setattr(table_archive, "_WAITING_BYTES", 3000)
    payload = archive([("a.csv", table(200, 1)), *((f"{number}.png", b"\x89PNG" + bytes(1000)) for number in range(8)), ("b.csv", table(30, 2))])
    order = []
    plan, result = table_archive.import_attachments.plan, member_readers.Job.result
    monkeypatch.setattr(table_archive.import_attachments, "plan", lambda *args, **options: order.append("kept") or plan(*args, **options))
    monkeypatch.setattr(member_readers.Job, "result", lambda job: order.append("table") or result(job))
    alone, _ = read(payload, 0)
    order.clear()
    assert read(payload, 2)[0] == alone
    assert order == ["table", *["kept"] * 8, "table"]


def test_columns_the_user_chose_for_one_file_are_read_by_a_helper_too(read):
    """A helper that does not know the choice would read the file by its own columns, and nobody would see it."""
    members = [(f"{seed}.csv", table(400, seed, currency="CNY")) for seed in (1, 2, 3)]
    mapping = {field: column for field, column in zip(
        ("trade_time", "trade_no", "self_account", "self_name", "counter_account", "counter_name", "direction", "amount", "balance"), HEAD)}

    def both(**changed):
        found = []
        for readers in 2, 0:
            with table_archive.member_mappings({"2.csv": ("B", {**mapping, **changed})}):
                found.append(read(archive(members), readers))
        return found

    (beside, taken), (alone, _) = both(summary="对方户名")
    assert beside == alone and sum(taken) >= 2
    (usual, _) = read(archive(members), 0)
    assert usual != alone, "the chosen column has to change the plan"
    (beside, _), (alone, _) = both(amount="没有这一列")
    assert beside == alone and "ModelColumnError" in str(alone)


def test_an_archive_error_is_the_same(read):
    payload = archive([("a.csv", table(30, 1)), ("b.csv", table(30, 2)), ("../c.csv", table(5, 3))])
    assert read(payload, 3)[0] == read(payload, 0)[0]


def test_a_helper_that_ends_leaves_its_member_to_the_importer(read, monkeypatch):
    payload = archive([(f"{number}.csv", table(30, number)) for number in range(1, 5)])
    alone, _ = read(payload, 0)
    monkeypatch.setattr(member_readers, "_command", lambda memory: [sys.executable, "-c", "import sys; sys.stdin.buffer.read(9)"])
    beside, taken = read(payload, 2)
    assert beside == alone
    # After three in a row the importer starts no more of them.
    assert len(taken) >= 3 and not any(taken)


def test_a_cancelled_preview_stops_its_helpers(read, monkeypatch):
    monkeypatch.setattr(member_readers, "_command", lambda memory: [sys.executable, "-c", "import time; time.sleep(60)"])
    event = threading.Event()
    timer = threading.Timer(.5, event.set)
    timer.start()
    with pdf_glyphs.cancellable(event):
        message, _ = read(archive([("a.csv", table(30, 1)), ("b.csv", table(30, 2))]), 2)
    timer.join()
    assert message == "反馈包读取或完整性校验失败，整包未接纳"
    assert not [thread for thread in threading.enumerate() if thread.name == "table-reader"]


def test_progress_counts_the_rows_of_every_member(read):
    totals = []
    for readers in (0, 2):
        sink = import_progress.Rows()
        with import_progress.reporting(sink):
            read(archive([("a.csv", table(70, 1)), ("b.csv", table(50, 2))]), readers)
        totals.append(sink.total)
    assert totals[0] == totals[1] > 120
    assert sink.percent == 99


def test_small_archives_and_open_answers_stay_in_one_process(monkeypatch):
    monkeypatch.delenv(member_readers.SETTING, raising=False)
    monkeypatch.setattr(member_readers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(member_readers.write_resources, "available_bytes", lambda: 64 * 1024**3)
    large = member_readers.LEAST_BYTES
    for size, tables, expected in ((large - 1, True, None), (large, False, None), (large, True, member_readers.MOST)):
        with member_readers.for_archive(size, tables) as readers:
            assert (readers and readers.count) == expected
    with table_import.member_scope("a.csv"), member_readers.for_archive(large, True) as readers:
        assert readers is None
    # Without memory to spare one process reads everything; unknown memory counts as none.
    for free in (None, 2 * 1024**3):
        monkeypatch.setattr(member_readers.write_resources, "available_bytes", lambda free=free: free)
        with member_readers.for_archive(large, True) as readers:
            assert readers is None


def test_every_reading_setting_is_decided_for_the_helpers():
    """Read from the sources, so that a module loaded late counts as well."""
    listed = {*member_readers.SENT, *member_readers.MARKED, *member_readers.ALONE, *member_readers.LOCAL}
    root = Path(app.__file__).parent
    written = {(".".join(path.relative_to(root).with_suffix("").parts), name) for path in root.rglob("*.py")
               for name in re.findall(r"^(\w+)(?:\s*:[^=\n]+)?\s*=\s*(?:contextvars\.)?ContextVar\(", path.read_text("utf-8"), re.M)}
    assert written and not written - listed
    assert all(isinstance(member_readers._variable(place), contextvars.ContextVar) for place in listed)


def test_a_helper_that_cannot_be_ended_strands_no_table(read, monkeypatch):
    payload = archive([(f"{number}.csv", table(30, number)) for number in range(1, 6)])
    alone, _ = read(payload, 0)
    monkeypatch.setattr(member_readers, "_command", lambda memory: [sys.executable, "-c", "import sys; sys.stdin.buffer.read(9)"])

    def refused(process):
        raise PermissionError("the process is just ending")

    monkeypatch.setattr(member_readers.subprocess.Popen, "kill", refused)
    monkeypatch.setattr(member_readers.subprocess.Popen, "poll", lambda process: None)
    beside, taken = read(payload, 2)
    assert beside == alone and not any(taken)


@pytest.mark.parametrize("started", (0, 1))
def test_a_system_without_more_threads_still_reads(read, monkeypatch, started):
    payload = archive([(f"{number}.csv", table(30, number)) for number in range(1, 5)])
    alone, _ = read(payload, 0)
    start, readers = threading.Thread.start, []

    def limited(thread):
        if thread.name == "table-reader":
            if len(readers) >= started:
                raise RuntimeError("can't start new thread")
            readers.append(thread)
        start(thread)

    monkeypatch.setattr(threading.Thread, "start", limited)
    beside, taken = read(payload, 3)
    assert beside == alone
    assert len(taken) == (4 if started else 0) and all(taken)


def test_a_table_no_reader_will_take_is_left_to_the_importer():
    assert member_readers.Job(b"", b"", 1, lambda: False).result() is None


@pytest.fixture
def stuck(monkeypatch):
    """Helpers that say nothing, stay alive and refuse to be ended."""
    kill, started = member_readers.subprocess.Popen.kill, []

    def refused(process):
        started.append(process)
        raise PermissionError("access denied")

    monkeypatch.setattr(member_readers, "_command", lambda memory: [sys.executable, "-c", "import time; time.sleep(300)"])
    monkeypatch.setattr(member_readers, "SILENCE", 1)
    monkeypatch.setattr(member_readers, "GRACE", 1)
    monkeypatch.setattr(member_readers.subprocess.Popen, "kill", refused)
    yield started
    for process in set(started):
        kill(process)


def test_silent_helpers_that_stay_alive_strand_neither_the_tables_nor_the_archive(read, stuck):
    payload = archive([(f"{number}.csv", table(30, number)) for number in range(1, 7)])
    alone, _ = read(payload, 0)
    begun = time.monotonic()
    beside, taken = read(payload, 2)
    assert beside == alone and not any(taken) and stuck
    assert all(process.poll() is None for process in stuck)
    assert time.monotonic() - begun < 30


def test_cancelling_does_not_wait_for_a_helper_that_stays_alive(stuck):
    cancelled = threading.Event()
    token = member_readers.pdf_glyphs._cancelled.set(cancelled)
    try:
        readers = member_readers.Readers(1, 2**40)
        job = readers.submit((), b"", 1)
        while job.helper is None:
            time.sleep(.05)
        cancelled.set()
        begun = time.monotonic()
        with pytest.raises(member_readers.Stopped):
            job.result()
        readers.close()
        assert stuck
        assert time.monotonic() - begun < 15
    finally:
        member_readers.pdf_glyphs._cancelled.reset(token)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_jobs_behind_a_reader_that_dies_are_left_to_the_importer(monkeypatch):
    monkeypatch.setattr(member_readers, "_Helper", lambda memory: (_ for _ in ()).throw(SystemExit()))
    readers = member_readers.Readers(1, 2**40)
    jobs = [readers.submit((), b"", 1) for _ in range(4)]
    assert [job.result() for job in jobs] == [None] * 4
    readers.close()
