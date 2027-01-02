"""Tables of one archive read side by side give exactly the plan of reading them one by one."""
import contextvars
import csv
import io
import json
import pkgutil
import sys
import threading
import zipfile

import pytest

import app
from app import import_progress, member_readers, pdf_glyphs, table_archive, table_import
from app.import_staging import PackedDetails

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
    if isinstance(value, (dict, PackedDetails)):
        return {str(key): plain(item) for key, item in value.items()}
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

    def run(payload, readers):
        monkeypatch.setenv(member_readers.SETTING, str(readers))
        taken.clear()
        source = io.BytesIO(payload)
        profile = table_archive.evidence_profile(source)
        source.seek(0)
        try:
            plan = table_archive.parse(
                source, profile, structure_reading=True, member_isolation=table_archive.MEMBER_ISOLATION_POLICY, amount_sign=True,
                member_retention=table_archive.MEMBER_RETENTION_POLICY if profile in table_archive.EVIDENCE_PROFILES else None)
        except table_import.TableImportError as error:
            return str(error), list(taken)
        pool = plan.pop("_details_pool", None)
        try:
            # json keeps the order of every mapping.
            return json.dumps(plain(plan), ensure_ascii=False), list(taken)
        finally:
            if pool is not None:
                pool.close()

    return run


MIXED = [("甲.csv", table(70, 1)), ("空.csv", b""), ("说明.txt", "本表金额单位：元\n".encode()), ("图.png", b"\x89PNG"),
         ("坏.csv", table(40, 2, broken=True)), ("包.zip", archive([("乙.csv", table(30, 3)), ("丙.csv", table(65, 4))])),
         (".DS_Store", b"x"), ("坏包.zip", b"PK\x03\x04"), ("丁.csv", table(20, 5))]
# The second pass of these is decided by what one member says of another.
CURRENCY = [("一.csv", table(40, 6)), ("二.csv", table(40, 7, currency="USD")), ("三.txt", "币种：港币\n".encode())]
LETTERS = [("一.csv", table(40, 8, letters=("D", "J"))), ("二.csv", table(40, 9, letters=("D", "D")))]


@pytest.mark.parametrize("members", (MIXED, CURRENCY, LETTERS), ids=("mixed", "currency", "letters"))
def test_side_by_side_is_one_by_one(read, members):
    payload = archive(members)
    alone, taken = read(payload, 0)
    assert not taken and '"records"' in alone
    beside, taken = read(payload, 3)
    assert beside == alone
    assert taken and all(taken)


def test_an_archive_error_is_the_same(read):
    payload = archive([("a.csv", table(30, 1)), ("b.csv", table(30, 2)), ("../c.csv", table(5, 3))])
    assert read(payload, 3)[0] == read(payload, 0)[0]


def test_a_helper_that_ends_leaves_its_member_to_the_importer(read, monkeypatch):
    payload = archive([(f"{number}.csv", table(30, number)) for number in range(1, 5)])
    alone, _ = read(payload, 0)
    monkeypatch.setattr(member_readers, "_command", lambda: [sys.executable, "-c", "import sys; sys.stdin.buffer.read(9)"])
    beside, taken = read(payload, 2)
    assert beside == alone
    assert taken == [False] * 4


def test_a_cancelled_preview_stops_its_helpers(read, monkeypatch):
    monkeypatch.setattr(member_readers, "_command", lambda: [sys.executable, "-c", "import time; time.sleep(60)"])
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
    large = [member_readers.LEAST_BYTES] * 3
    for sizes, expected in (([10, 10], None), (large[:1], None), (large, 3)):
        with member_readers.for_archive(sizes) as readers:
            assert (readers and readers.count) == expected
    with table_import.member_scope("a.csv"), member_readers.for_archive(large) as readers:
        assert readers is None
    # Without memory to spare one process reads everything; unknown memory counts as none.
    for free in (None, 2 * 1024**3):
        monkeypatch.setattr(member_readers.write_resources, "available_bytes", lambda free=free: free)
        with member_readers.for_archive(large) as readers:
            assert readers is None


def test_every_reading_setting_is_decided_for_the_helpers():
    from app.services import trial_delayed_pair  # noqa: F401 - the last module a member's reading loads
    listed = {*member_readers.SENT, *member_readers.MARKED, *member_readers.ALONE, *member_readers.LOCAL}
    top = {f"app.{module.name}" for module in pkgutil.iter_modules(app.__path__)}
    found = {(name.removeprefix("app."), key) for name, module in list(sys.modules.items()) if name in top
             for key, value in vars(module).items() if isinstance(value, contextvars.ContextVar)}
    # A module that only imports another's variable holds the same object.
    known = {id(member_readers._variable(place)) for place in listed}
    assert not [place for place in found if id(member_readers._variable(place)) not in known]
