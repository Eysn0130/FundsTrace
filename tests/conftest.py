"""Synthetic in-process API fixtures; never attach to an existing server."""
import os
from pathlib import Path
import sys
import tempfile

import pytest

# Set these before importing any application module, including during collection.
# Override inherited values even when pytest is run without scripts/test.py.
_sandbox = tempfile.TemporaryDirectory(prefix="funds-trace-pytest-")
os.environ["FUND_DATA_DIR"] = str(Path(_sandbox.name) / "data")
os.environ["MPLCONFIGDIR"] = str(Path(_sandbox.name) / "matplotlib")
os.environ["FUNDS_TRACE_LICENSE_SECRET"] = "synthetic-regression-key-not-for-use"
os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
# A tester's own settings for the review never reach the suite: no trace into their folder, no other reviewer.
os.environ.pop("FUNDS_TRACE_REVIEW_TRACE_DIR", None)
os.environ.pop("FUNDS_TRACE_REVIEW_REASONING", None)
os.environ.pop("FUNDS_TRACE_HELD_OUT_RUN", None)
# A database use that can wait on itself fails the test that made it, in whichever thread (app/db.py).
os.environ["FUND_DB_LOCK_CHECKS"] = "raise"

from app import db, license as licensing  # noqa: E402
from app.main import app  # noqa: E402
# Define provider subclasses (official_review_gateway subclasses
# desktop_model_trial._LoopbackProvider) before any test replaces the base
# with a stub; a first import under such a patch fails, so a test's outcome
# would depend on which test imported the module first.
from app.services import ordinary_posting_review  # noqa: E402,F401
from fastapi.testclient import TestClient  # noqa: E402


_SURVEY = {}


@pytest.fixture(autouse=True)
def _database_lock_order(request):
    db.lock_violations.clear()
    yield
    found, db.lock_violations[:] = sorted(set(db.lock_violations)), []
    if os.environ["FUND_DB_LOCK_CHECKS"] == "report":
        for item in found:
            _SURVEY.setdefault(item, [0, request.node.nodeid])[0] += 1
        return
    assert not found, f"database lock order: {found}"


@pytest.fixture(autouse=True)
def _originals_may_be_damaged(request):
    """Many tests damage a kept original to see it refused; the read-only mark has tests of its own.

    Not through the ``monkeypatch`` fixture: asked for here it would outlive ``tmp_path``, and a test that
    replaces ``os.scandir`` would then break the removal of its own folder."""
    with pytest.MonkeyPatch.context() as patch:
        if request.node.path.name not in ("test_originals.py", "test_import_cleanup_cli.py"):
            from app import originals
            patch.setattr(originals, "keep", lambda path: None)
        yield


def pytest_terminal_summary(terminalreporter):
    for (kind, site), (count, first) in sorted(_SURVEY.items()):
        terminalreporter.write_line(f"LOCK-SURVEY {kind} {site} tests={count} first={first}")


@pytest.fixture
def legacy_feedback_reader(monkeypatch):
    """Create pinned feedback sessions through their historical upload route.

    New native28 uploads use table profiles. Compatibility tests explicitly
    select the feedback reader rather than changing their original source facts.
    """
    from app import table_archive
    select = table_archive.should_parse
    monkeypatch.setattr(table_archive, "should_parse", lambda source, **_: select(source, native_observations=False))


def _reset_first_screen():
    # The startup redo gate remembers which first-screen requests this process
    # has answered. Each test is a fresh start: a page opened by an earlier test
    # must not hold a later test's redo back for the full limit.
    from app.services import imports
    imports._activity.update(page=None, expected=False, done=set())
    # Nor does the user of an earlier test hold back a later test's upgrade re-read.
    from app import foreground
    foreground.reset()


@pytest.fixture
def remark_headings_left_open(monkeypatch):
    """Leave a heading that plainly names a remark (业务附言, 交易摘要信息) to the models, as before reading 25, which reads each
    of them by rule: how their answer about a column is asked for, proved and kept is tested on such a heading."""
    from app import table_structure_reading
    monkeypatch.setattr(table_structure_reading, "remark_heading", lambda _name: False)


@pytest.fixture
def former_clock_reading(monkeypatch):
    """Rows of a case brought in before times with an offset were read into China's time (2026-12-30): two clocks."""
    from app import table_structure_reading
    monkeypatch.setattr(table_structure_reading, "one_clock", lambda: False)


@pytest.fixture
def former_amount_sign_reading(monkeypatch):
    """Import tables as releases before 2026-12-04 did: a negative is a no-money
    source observation. Old cases keep such observations (they are not
    replayed), so the source-ledger regressions still exercise them."""
    from app.services import imports
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", False)


def _still_at_work(request, what):
    """The message for work that outlived its test. The stacks of all threads go to the log now: the next test may wait
    for what that work holds and never end."""
    import faulthandler
    print(f"\n{what} outlived its test: {request.node.nodeid.encode('ascii', 'backslashreplace').decode()}", file=sys.__stderr__, flush=True)
    faulthandler.dump_traceback(file=sys.__stderr__, all_threads=True)
    return f"{what} outlived its test"


@pytest.fixture
def database(request, tmp_path, monkeypatch):
    """One database per test, with no checkpoint thread sharing a closed handle."""
    _reset_first_screen()
    # A re-read starts at once after a test's own requests; the pauses have tests of their own.
    from app import foreground
    monkeypatch.setattr(foreground, "AFTER_WRITE", 0.0)
    monkeypatch.setattr(foreground, "AFTER_IMPORT", 0.0)
    with db._lock:
        if db._con is not None:
            db._con.close()
        db._con, db._closed = None, False
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        monkeypatch.setattr(db, "DATA_DIR", data_dir)
        monkeypatch.setattr(db, "DB_PATH", data_dir / "fund.duckdb")
        monkeypatch.setattr(db, "_start_ckpt", lambda: None)
        monkeypatch.setattr(licensing, "LICENSE_PATH", str(data_dir / "license.dat"))
        db.con()
    from app.services import imports
    # The startup redo's worker is process state: a test (or a stand-in it
    # installed) never leaves one behind for the next test's re-read.
    monkeypatch.setattr(imports, "_resume_worker", None)
    from app.services import tracing
    tracing.begin()  # the test before may have ended the program
    yield db
    from app.services import upgrade_reread
    upgrade_reread.wait_idle(30)  # a re-read a test started ends with its database
    worker = upgrade_reread._worker
    assert upgrade_reread._running is None and (worker is None or not worker.is_alive()), (
        _still_at_work(request, "a background re-read"))
    # Background tracing refreshes finish on this database, never on the next test's.
    import threading
    for thread in threading.enumerate():
        if thread.name.startswith("trace-refresh") and thread is not threading.current_thread():
            thread.join(timeout=120)
            assert not thread.is_alive(), _still_at_work(request, "a background tracing refresh")
    from app import account_identity
    assert account_identity.stop(120), _still_at_work(request, "a background reading of ledger identities")
    with db._lock:
        if db._con is not None:
            db._con.close()
        db._con = None
    from app.services import tracing
    with tracing._refresh_guard:
        tracing._unreported.clear()
    # Process memory of returned commits belongs to the database just closed.
    from app.services import imports
    with imports._unreported_lock:
        imports._unreported.clear()
        imports._report_failures.clear()
    _reset_first_screen()


@pytest.fixture
def client(database):
    # Exercise normal startup without writing a product license.
    with TestClient(app) as test_client:
        # The start's background re-read (P5) has nothing to read in a new
        # database; it ends before the test begins, never during it.
        from app.services import upgrade_reread
        upgrade_reread.wait_idle(30)
        assert upgrade_reread._running is None, "the start's background re-read did not end"
        yield test_client


@pytest.fixture
def make_case(database):
    def create(name="Synthetic case"):
        return database.q("insert into cases(name) values (?) returning id", [name])[0]["id"]
    return create


@pytest.fixture
def flow_row():
    def create(**overrides):
        row = {
            "trade_no": "SYN-001", "trade_time": "2026-01-01 10:00:00",
            "payer_name": "Synthetic sender", "payer_account": "SYN-A", "payer_bank": "",
            "payee_name": "Synthetic recipient", "payee_account": "SYN-B", "payee_bank": "",
            "amount": 123.45, "balance": 1000.00, "currency": "CNY", "summary": "synthetic",
            "channel": "test", "self_account": "SYN-A", "self_name": "Synthetic sender",
        }
        row.update(overrides)
        return row
    return create


def pytest_sessionfinish(session, exitstatus):
    with db._lock:
        if db._con is not None:
            db._con.close()
            db._con = None
    _sandbox.cleanup()


@pytest.fixture(params=[1, 0], ids=["account alone", "case whole"])
def read_from(request, monkeypatch):
    """An account's records are read alone, or with the whole case where it holds much of it: the answers are the same."""
    from app import scoped_flows
    monkeypatch.setattr(scoped_flows, "LARGEST_SHARE", request.param)


@pytest.fixture
def records_read_alone(database):
    """Every record read by its ID alone counts as reading the whole case counts it: asked when called, and after the test.

    The proofs of cancellation are read for the records asked for only (scoped_flows, db.source_effective_sql)."""
    def check():
        with database._lock:  # One state for all of them: ledger identities are still read in the background.
            for view in ("effective_flows", "effective_visible_flows"):
                whole = {(row["case_id"], row["id"]) for row in database.q_raw(f"select case_id,id from {view}")}
                flows = [(row["case_id"], row["id"]) for row in database.q_raw("select case_id,id from flows")]
                alone = {key for key in flows if database.q_raw(f"select id from {view}_among(?,?)", [key[0], [key[1]]])}
                assert alone == whole, view

    yield check
    check()
