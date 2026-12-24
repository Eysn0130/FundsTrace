"""What a page shows is read beside a running write, and never lags one that has been committed."""
from contextlib import contextmanager
import threading
import time

import pytest

from app import account_identity, analysis_snapshot
from app.services import accounts, cases, tracing, upgrade_reread
from test_case_database import ROWS, _import

FIRST = ROWS + "2026-01-04 09:00:00,SYN-A,SYN-B,5.00,,补货,SYN-A\n"


def uncached(patch):
    """Read as a process that has kept no sum of the case."""
    patch.setattr(accounts, "_RANKING", None)
    patch.setattr(cases, "_COUNTS", {})


def recorded(headroom, reasons):
    """The loans made, by reason; one refused because a page is reading is none."""
    @contextmanager
    def borrow(reason, **options):
        with headroom(reason, **options) as target:
            if target is not None:
                reasons.append(reason)
            yield target
    return borrow


@pytest.fixture
def shown(client, make_case, database):
    """The reads of the case list, the two flow panels, the account pages and the import list, by name."""
    cid = _import(client, make_case, FIRST, "syn-shown")
    case, legacy = f"/api/v1/cases/{cid}", {"case_id": cid}
    [source] = [row["source_id"] for row in database.q_raw("select source_id from import_sources where case_id=?", [cid])]
    [flow, *_] = [row["id"] for row in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    reads = {
        "cases": ("/api/v1/cases", {"with_counts": True}), "stats": (case + "/stats", {}), "flows": (case + "/flows", {}),
        "sources": (f"{case}/flows/{flow}/sources", {}), "resolution": (case + "/resolution", {}),
        "imports": (case + "/imports", {}), "records": (f"{case}/imports/{source}/records", {}),
        "registry": ("/api/account-registry", {**legacy, "with_activity": True}),
        "ranked": ("/api/account-registry", {**legacy, "sort": "out_amount", "with_activity": True}),
        "suggestions": ("/api/account-suggestions", {**legacy, "q": "SYN"}),
        "registry profile": ("/api/account-registry/profile", {**legacy, "account": "SYN-A"}),
        "profile": ("/api/accounts/SYN-A/profile", legacy), "batches": ("/api/batches", legacy),
        "identities": ("/api/account-ids/list", legacy),
        "legacy stats": ("/api/stats", legacy), "legacy flows": ("/api/flows", legacy), "graph": ("/api/graph", legacy),
    }

    def read(name):
        path, params = reads[name]
        response = client.get(path, params=params)
        assert response.status_code == 200, (name, response.text)
        return response.json()

    def selected():
        response = client.post("/api/flows/by-ids", json={"case_id": cid, "canvas_id": 0, "flow_ids": [str(flow)], "page": 1, "size": 10})
        assert response.status_code == 200, response.text
        return response.json()

    return cid, {**{name: lambda name=name: read(name) for name in reads}, "selected": selected}


def test_pages_open_while_a_write_is_running_and_show_what_was_committed(shown, database, monkeypatch):
    cid, reads = shown
    before = {name: read() for name, read in reads.items()}
    writing, written = threading.Event(), threading.Event()

    def write():
        with database.transaction():
            database.x("update flows set amount=amount+1 where case_id=?", [cid])
            analysis_snapshot.invalidate(cid)
            writing.set()
            assert written.wait(120)

    writer = threading.Thread(target=write)
    writer.start()
    results = {}
    readers = threading.Thread(target=lambda: results.update((name, read()) for name, read in reads.items()), daemon=True)
    try:
        assert writing.wait(30)
        readers.start()
        readers.join(60)
        waiting = readers.is_alive()
    finally:
        written.set()
        writer.join()
        readers.join(60)
    assert not waiting, f"waited for the writer: {[name for name in reads if name not in results][:1]}"
    assert results == before
    after = {name: read() for name, read in reads.items()}
    for name in ("stats", "flows", "registry", "registry profile", "profile", "selected"):
        assert after[name] != before[name], name  # The committed write is seen at once.
    with monkeypatch.context() as patch:  # What the readers kept of the state before the commit is not shown again.
        uncached(patch)
        assert {name: reads[name]() for name in ("ranked", "cases")} == {name: after[name] for name in ("ranked", "cases")}
    assert after["stats"]["analysis_revision"] == after["flows"]["analysis_revision"] == analysis_snapshot.revision(cid)
    assert after["stats"]["amount_totals"] == after["flows"]["amount_totals"] != before["stats"]["amount_totals"]


def test_every_page_shows_an_operation_as_soon_as_it_is_answered(client, database, make_case, monkeypatch):
    """An import, a verdict, a withdrawal and an import under other columns: the next read is the locked one."""
    from test_identity_dedup_p0 import _table
    from test_same_side_pending import A2, C2, NUMBER_HEAD, REVIEW_FILES, _decide, _numbered, _upload, _withdraw
    cid = make_case("syn-operations")
    paths = [(f"/api/v1/cases/{cid}/stats", {}), (f"/api/v1/cases/{cid}/flows", {}), (f"/api/v1/cases/{cid}/imports", {}),
             ("/api/account-registry", {"case_id": cid, "with_activity": True}), ("/api/batches", {"case_id": cid}),
             *(("/api/account-registry", {"case_id": cid, "sort": sort, "order": order, "with_activity": True})
               for sort in ("count", "in_amount", "out_amount") for order in ("asc", "desc")),
             ("/api/v1/cases", {"with_counts": True})]

    most_paid = ("/api/account-registry", {"case_id": cid, "sort": "out_amount", "order": "desc", "with_activity": True})

    @contextmanager
    def locked():
        with database._lock:
            yield False

    def shown():
        bodies = []
        for path, params in paths:
            response = client.get(path, params=params)
            assert response.status_code == 200, (path, response.text)
            bodies.append(response.json())
        return bodies

    def operate(operation, rows, payments, total, leader):
        result = operation()
        now = shown()
        with monkeypatch.context() as patch:
            patch.setattr(database, "read_snapshot", locked)
            uncached(patch)
            assert now == shown()
        stats, page, listed = now[0], now[1], now[-1]["items"]
        assert stats["amount_totals"] == page["amount_totals"]
        assert stats["analysis_revision"] == page["analysis_revision"]
        assert (page["total"], [row["amount"] for row in stats["amount_totals"]]) == (rows, total)
        assert next(item for item in listed if item["id"] == str(cid))["flow_count"] == payments
        assert now[paths.index(most_paid)]["items"][0]["account"] == leader
        return result

    # SYN-PAY-A pays 100.00 a row, SYN-Q 250.00 once: each step but the last turns their order round.
    operate(lambda: _upload(client, cid, "Q.csv", _table([NUMBER_HEAD, [
        "2026-03-05 09:10:11", "SYN-Q", "SYN-Q2", "250.00", "CNY", "SYN777"]], "csv")), 1, 1, ["250.00"], "SYN-Q")
    first = operate(lambda: _upload(client, cid, "A.csv", _numbered(REVIEW_FILES["A.csv"])), 2, 2, ["350.00"], "SYN-Q")
    second = operate(lambda: _upload(client, cid, "C.csv", _numbered(REVIEW_FILES["C.csv"])), 4, 4, ["550.00"], "SYN-PAY-A")

    def judge(verdict):
        answered = _decide(client, cid, [A2[0], C2[0]], verdict)
        assert answered.status_code == 200, answered.text

    operate(lambda: judge("same"), 4, 3, ["450.00"], "SYN-Q")
    operate(lambda: judge("separate"), 4, 4, ["550.00"], "SYN-PAY-A")
    operate(lambda: _withdraw(client, cid, second), 2, 2, ["350.00"], "SYN-Q")
    operate(lambda: _withdraw(client, cid, first), 1, 1, ["250.00"], "SYN-Q")


@pytest.mark.parametrize("large", [True, False])
def test_a_page_of_a_large_case_leaves_the_borrowed_memory_to_the_write(shown, database, monkeypatch, large):
    """Beside a write on borrowed memory, reads of a large case's records still wait; the write keeps its budget."""
    cid, reads = shown
    monkeypatch.setattr(upgrade_reread, "large_write", lambda case_id, **_: large)
    whole = ("stats", "flows", "registry", "suggestions", "registry profile", "profile", "sources", "resolution", "records")
    light = ("imports", "batches", "identities")
    before = {name: reads[name]() for name in whole + light}
    writing, written, results = threading.Event(), threading.Event(), {}

    def write():
        with database.memory_headroom("synthetic"), database.transaction():
            writing.set()
            assert written.wait(120)

    threads = [threading.Thread(target=write)]
    threads += [threading.Thread(target=lambda name=name: results.update({name: reads[name]()})) for name in whole + light]
    threads[0].start()
    try:
        assert writing.wait(30)
        for reader in threads[1:]:
            reader.start()
        for reader, name in zip(threads[1:], whole + light):
            reader.join(3 if large and name in whole else 60)
        opened = set(results)
    finally:
        written.set()
        for thread in threads:
            thread.join(60)
    assert opened == {*light, *(() if large else whole)}
    assert results == before


@pytest.mark.parametrize("large", [True, False])
def test_withdrawing_from_a_large_case_waits_for_a_reader_to_borrow_its_memory(client, database, make_case, monkeypatch, large):
    cid = _import(client, make_case, FIRST, "syn-withdrawn")
    monkeypatch.setattr(upgrade_reread, "large_write", lambda case_id, **_: large)
    [batch] = [row["id"] for row in database.q_raw("select id from batches where case_id=?", [cid])]
    reading, read, borrowed = threading.Event(), threading.Event(), []
    assert account_identity.wait_idle(60)
    monkeypatch.setattr(database, "_headroom", recorded(database._headroom, borrowed))

    def page():
        with database.read_snapshot():
            reading.set()
            assert read.wait(120)

    reader = threading.Thread(target=page)
    reader.start()
    answer = []
    withdrawal = threading.Thread(target=lambda: answer.append(client.delete(f"/api/batches/{batch}", params={"case_id": cid})))
    try:
        assert reading.wait(30)
        withdrawal.start()
        withdrawal.join(3 if large else 60)
        assert withdrawal.is_alive() is large
    finally:
        read.set()
        reader.join(60)
        withdrawal.join(60)
    assert answer[0].status_code == 200, answer[0].text
    # The ledgers read again after it, in the background, borrow for themselves.
    assert [reason for reason in borrowed if reason != "ledger_identity"] == (["import"] if large else [])
    assert database.q_raw("select count(*) n from effective_flows where case_id=?", [cid])[0]["n"] == 0


@contextmanager
def page_open(database):
    """A page whose snapshot stays open until the block ends."""
    reading, read = threading.Event(), threading.Event()

    def page():
        with database.read_snapshot():
            reading.set()
            assert read.wait(120)

    reader = threading.Thread(target=page)
    reader.start()
    try:
        assert reading.wait(30)
        yield
    finally:
        read.set()
        reader.join(60)


@pytest.mark.parametrize("large", [True, False])
@pytest.mark.parametrize("opened", ["before", "in a statement", "before the loan ends"])
def test_a_user_withdraws_while_a_page_keeps_the_background_reading_of_ledgers_waiting(
        client, database, make_case, monkeypatch, large, opened):
    """The page opens before the reading starts, while one of its statements runs, or once it has read all."""
    cid = _import(client, make_case, FIRST, "syn-background")
    other = _import(client, make_case, FIRST, "syn-withdrawn")
    [batch] = [row["id"] for row in database.q_raw("select id from batches where case_id=?", [other])]
    assert account_identity.wait_idle(60)
    monkeypatch.setattr(upgrade_reread, "large_write", lambda case_id, **_: large and case_id == cid)
    monkeypatch.setattr(account_identity, "READER_WAIT_SECONDS", 1)
    optimizers = database.q_raw("select current_setting('disabled_optimizers') o,current_setting('threads') t")
    arrived, go = threading.Event(), threading.Event()

    def halted(function):
        def run(*args, **kwargs):
            if threading.current_thread().name == "ledger-identity" and not arrived.is_set():
                arrived.set()
                assert go.wait(60)
            return function(*args, **kwargs)
        return run
    if opened == "in a statement":
        monkeypatch.setattr(account_identity, "refresh", halted(account_identity.refresh))
    elif opened == "before the loan ends":
        monkeypatch.setattr(tracing, "needs_refresh", halted(tracing.needs_refresh))
    if opened != "before":
        with database.transaction():
            account_identity.read_later(cid)
        assert arrived.wait(60)
    with page_open(database):
        go.set()
        if opened == "before":
            with database.transaction():
                account_identity.read_later(cid)
        answer = []
        for _ in range(10):                                     # the reading goes on to where the page is in its way
            assert database._lock.acquire(timeout=10)
            database._lock.release()
            time.sleep(0.2)
        withdrawal = threading.Thread(target=lambda: answer.append(
            client.delete(f"/api/batches/{batch}", params={"case_id": other})))
        withdrawal.start()
        withdrawal.join(45)
        assert not withdrawal.is_alive(), "the user's withdrawal waits for the page"
        assert answer[0].status_code == 200, answer[0].text
    assert account_identity.wait_idle(60)
    assert account_identity.unread(cid) is None
    # The settings the reading changed for itself are put back.
    assert database.q_raw("select current_setting('disabled_optimizers') o,current_setting('threads') t") == optimizers
    assert database._settings_owed is None


def test_a_finished_write_leaves_the_reading_of_ledgers_to_the_background_while_a_page_reads(client, database, make_case, monkeypatch):
    cid = _import(client, make_case, FIRST, "syn-reported")
    assert account_identity.wait_idle(60)
    monkeypatch.setattr(account_identity, "WRITER_WAIT_SECONDS", 1)
    queue = account_identity._queue
    monkeypatch.setattr(account_identity, "_queue", lambda case_ids: None)      # the worker comes to it later
    with database.transaction():
        account_identity.read_later(cid)
    monkeypatch.setattr(account_identity, "_queue", queue)
    with page_open(database):
        done = threading.Thread(target=account_identity.read_now, args=(cid,))
        done.start()
        done.join(30)
        assert not done.is_alive(), "the write is not reported while a page reads"
        assert account_identity.unread(cid) is not None
    assert account_identity.wait_idle(60)
    assert account_identity.unread(cid) is None
