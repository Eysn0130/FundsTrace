"""A lost completion report is republished in-process without replaying money."""
from decimal import Decimal
import asyncio
import io
import json
import threading
import time

from fastapi import UploadFile
import pytest

from app.services import imports
from app.services.cases import ServiceError
from test_import_tasks import body, poll, upload

SMALL = ("交易时间,付款人账号,收款人账号,交易金额,本方账号\n"
         "2026-03-01 10:00:00,000SYN-P,000SYN-Q,1.25,000SYN-P\n"
         "2026-03-01 11:00:00,000SYN-P,000SYN-R,4.50,000SYN-P\n").encode()


def upload_small(cid):
    file = UploadFile(filename="synthetic-small.csv", file=io.BytesIO(SMALL))
    return asyncio.run(imports.upload(str(cid), file))


def wait_for_worker(iid):
    deadline = time.monotonic() + 60
    while any(thread.name == f"import-{iid[:8]}" for thread in threading.enumerate()):
        assert time.monotonic() < deadline, "Synthetic import did not finish"
        time.sleep(.01)


def money(database, cid):
    return database.q("""select batch_id,amount,currency from flows where case_id=?
                         order by batch_id,amount""", [cid])


def lose_completion_report_once(database, monkeypatch, cid, preview):
    real_x, failures = database.x, []

    def refuse_once(sql, params=None):
        if "set stage='done',updated_at=? where import_id=?" in sql and not failures:
            failures.append(sql)
            raise RuntimeError("Synthetic completion failure")
        return real_x(sql, params)

    monkeypatch.setattr(database, "x", refuse_once)
    assert imports.commit(str(cid), preview["import_id"], body(preview))["started"]
    wait_for_worker(preview["import_id"])
    # The background reading of ledger identities the import queued takes the writers' lock too:
    # once it is done, the lock is the test's own to hold and release.
    from app import account_identity
    assert account_identity.wait_idle(60)
    assert len(failures) == 1
    return failures


def test_a_lost_completion_report_is_published_without_blocking_another_source(database, make_case, monkeypatch):
    cid = make_case("Synthetic lost completion report")
    earlier = upload(cid)
    imports.commit(str(cid), earlier["import_id"], body(earlier))
    earlier_job = poll(cid, earlier["import_id"])
    assert earlier_job["stage"] == "done"
    later = upload_small(cid)
    iid = later["import_id"]
    lose_completion_report_once(database, monkeypatch, cid, later)
    # The facts and their receipt are durable; only the report was lost.
    raw = database.q_raw("select stage,attempt,result_json from import_sessions where import_id=?", [iid])[0]
    assert raw["stage"] == "importing" and raw["result_json"]
    receipt = json.loads(raw["result_json"])
    before = money(database, cid)
    assert [(row["amount"], row["currency"]) for row in before if str(row["batch_id"]) == receipt["batch_id"]] == [
        ("1.25", "CNY"), ("4.50", "CNY")]
    batches = database.q("select id from batches where case_id=? order by id", [cid])
    # Another original of the same case can be withdrawn at once.
    withdrawn = imports.withdraw_source(str(cid), earlier["import_id"], earlier_job["result"]["batch_id"])
    assert withdrawn["source_id"] == earlier["import_id"]
    job = imports.progress(str(cid), iid)
    assert (job["stage"], job["done"], job["total"], job["result"]["ok"]) == ("done", 2, 2, 2)
    assert job["result"]["batch_id"] == receipt["batch_id"]
    assert [item["stage"] for item in imports.list_sessions(str(cid))["items"] if item["import_id"] == iid] == ["done"]
    # Nothing was replayed: same batch, same attempt, same cents.
    assert imports.commit(str(cid), iid, body(later))["started"] is False
    assert database.q_raw("select attempt from import_sessions where import_id=?", [iid])[0]["attempt"] == raw["attempt"]
    assert money(database, cid) == [row for row in before if str(row["batch_id"]) == receipt["batch_id"]]
    assert [row["id"] for row in database.q("select id from batches where case_id=? order by id", [cid])] == [
        row["id"] for row in batches if str(row["id"]) == receipt["batch_id"]]
    assert sum(Decimal(row["amount"]) for row in money(database, cid)) == Decimal("5.75")


def test_the_report_is_not_published_while_its_worker_is_still_running(database, make_case, monkeypatch):
    cid = make_case("Synthetic worker still running")
    preview = upload_small(cid)
    iid = preview["import_id"]
    from app import import_preview_cache
    leaving, release = threading.Event(), threading.Event()
    real_discard = import_preview_cache.discard

    def linger(import_id=None):
        if threading.current_thread().name == f"import-{iid[:8]}":
            leaving.set()
            assert release.wait(10)
        return real_discard(import_id)

    monkeypatch.setattr(import_preview_cache, "discard", linger)
    real_x, failures = database.x, []

    def refuse_once(sql, params=None):
        if "set stage='done',updated_at=? where import_id=?" in sql and not failures:
            failures.append(sql)
            raise RuntimeError("Synthetic completion failure")
        return real_x(sql, params)

    monkeypatch.setattr(database, "x", refuse_once)
    assert imports.commit(str(cid), iid, body(preview))["started"]
    try:
        assert leaving.wait(10)
        job = imports.progress(str(cid), iid)
        assert (job["stage"], job["result"]) == ("importing", None)
    finally:
        release.set()
    wait_for_worker(iid)
    job = imports.progress(str(cid), iid)
    assert (job["stage"], job["result"]["ok"]) == ("done", 2)
    assert len(failures) == 1
    assert [row["amount"] for row in money(database, cid)] == ["1.25", "4.50"]


def test_a_visible_receipt_alone_is_never_published_by_this_process(database, make_case):
    # Another connection can read a receipt whose commit has not returned.
    cid = make_case("Synthetic receipt without a returned commit")
    complete = upload_small(cid)
    imports.commit(str(cid), complete["import_id"], body(complete))
    assert poll(cid, complete["import_id"])["stage"] == "done"
    receipt = database.q_raw("select result_json from import_sessions where import_id=?",
                             [complete["import_id"]])[0]["result_json"]
    pending = upload_small(cid)["import_id"]
    database.x("update import_sessions set stage='importing',owner_token=?,result_json=? where import_id=?",
               [imports.OWNER_TOKEN, receipt, pending])
    for _ in range(3):
        job = imports.progress(str(cid), pending)
        assert (job["stage"], job["result"]) == ("importing", None)
    assert [item["stage"] for item in imports.list_sessions(str(cid))["items"]
            if item["import_id"] == pending] == ["importing"]
    with pytest.raises(ServiceError) as error:
        imports.withdraw_source(str(cid), complete["import_id"], json.loads(receipt)["batch_id"])
    assert (error.value.status, error.value.code) == (409, "import_in_progress")


def test_a_read_only_request_never_waits_for_the_write_lock_to_publish_the_report(
        database, make_case, monkeypatch):
    cid = make_case("Synthetic busy writer")
    preview = upload_small(cid)
    iid = preview["import_id"]
    lose_completion_report_once(database, monkeypatch, cid, preview)
    holding, release = threading.Event(), threading.Event()

    def writer():
        with database._lock:
            holding.set()
            assert release.wait(10)

    busy = threading.Thread(target=writer)
    busy.start()
    try:
        assert holding.wait(10)
        started = time.monotonic()
        stage = imports.progress(str(cid), iid)["stage"]
        assert time.monotonic() - started < 2
        assert stage == "importing"
    finally:
        release.set()
        busy.join(10)
    assert imports.progress(str(cid), iid)["stage"] == "done"
    assert [row["amount"] for row in money(database, cid)] == ["1.25", "4.50"]


def test_import_has_one_reader_before_reporting_and_no_worker_behind_it(database, make_case, monkeypatch):
    """A second reader queued behind the import could take the write lock
    just as a lost completion report became eligible for recovery.
    """
    from app import account_identity as ledger

    cid = make_case("SYN writer compares once")
    item = upload_small(cid)
    attempts, comparisons = [], []
    read, compare = ledger._read, ledger._compared

    def entered(case):
        if int(case) == int(cid):
            attempts.append(threading.current_thread().name.startswith("import-"))
        return read(case)

    def compared(case, *a, **kw):
        if int(case) == int(cid):
            comparisons.append(threading.current_thread().name.startswith("import-"))
        return compare(case, *a, **kw)

    monkeypatch.setattr(ledger, "_read", entered)
    monkeypatch.setattr(ledger, "_compared", compared)
    assert imports.commit(str(cid), item["import_id"], body(item))["started"]
    wait_for_worker(item["import_id"])
    assert ledger.wait_idle(60)
    job = imports.progress(str(cid), item["import_id"])
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    assert ledger.unread(int(cid)) is None
    assert comparisons == [True]
    assert attempts == [True]


def test_import_interrupted_before_sync_read_is_still_queued(database, make_case, monkeypatch):
    from app import account_identity as ledger

    cid = make_case("SYN writer left after commit")
    preview = upload_small(cid)
    iid = preview["import_id"]
    calls = []
    compare = ledger._compared

    def interrupted(*args):
        raise RuntimeError("Synthetic failure before identity")

    def checked(case, *a, **kw):
        if int(case) == int(cid):
            calls.append(threading.current_thread().name == "ledger-identity")
        return compare(case, *a, **kw)

    monkeypatch.setattr(ledger, "read_now", interrupted)
    monkeypatch.setattr(ledger, "_compared", checked)
    assert imports.commit(str(cid), iid, body(preview))["started"]
    wait_for_worker(iid)
    assert ledger.wait_idle(60)
    assert ledger.unread(int(cid)) is None
    assert calls == [True]
    for _ in range(2):
        job = imports.progress(str(cid), iid)
        assert job["stage"] == "done" and job["result"]["ok"] == 2
        assert [row["amount"] for row in money(database, cid)] == ["1.25", "4.50"]
        assert len(database.q_raw("select id from batches where case_id=?", [cid])) == 1
