"""A full disk is named, stops an import before anything is written, and never passes for an unreadable original."""
import errno
import sqlite3
import time

import duckdb
import pytest

from app import db, disk_space
from app.api import v1
from app.services import imports

TABLE = ("交易时间,本方账号,对方账号,收付标志,交易金额,余额,币种\n"
         "2026-01-05 09:00:00,11000000000000000011,33000000000000000022,进,100.00,100.00,CNY\n"
         "2026-01-05 10:00:00,11000000000000000011,33000000000000000022,出,40.00,60.00,CNY\n").encode()
FULL = OSError(errno.ENOSPC, "No space left on device")
STOPPED = duckdb.FatalException("FATAL Error: Failed: database has been invalidated because of a previous fatal error.")


def _free(monkeypatch, size):
    monkeypatch.setattr(disk_space.shutil, "disk_usage", lambda path: type("Usage", (), {"free": size})())


def _preview(client, case_id):
    return client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("a.csv", TABLE)})


def _commit(client, case_id, preview):
    body = {"mode": preview["mode"], "mapping": preview["mapping"], "mark_accounts": []}
    if evidence := preview.get("ready_evidence") or preview.get("layout_review"):
        body["ready_revision"] = evidence["revision"]
    return client.post(f"/api/v1/cases/{case_id}/imports/{preview['import_id']}/commit", json=body)


def _sqlite_full():
    connection = sqlite3.connect(":memory:")
    connection.execute("create table t(x)")
    connection.execute("pragma max_page_count=2")
    with pytest.raises(sqlite3.OperationalError) as caught:
        connection.execute("insert into t values (zeroblob(100000))")
    return caught.value


def test_an_import_is_not_begun_on_a_full_disk(client, make_case, monkeypatch):
    case_id = make_case("甲案")
    ready = _preview(client, case_id).json()
    sessions = db.q_raw("select import_id,stage from import_sessions")
    with monkeypatch.context() as full:
        _free(full, disk_space.RESERVE - 1)
        for answer in (_preview(client, case_id), _commit(client, case_id, ready)):
            assert answer.status_code == 409  # A certain no: the page does not wait for an outcome.
            assert answer.json() == {"error": {"code": "disk_low", "message": disk_space.REFUSED}}
        for path in ("/api/cases/import", "/api/cases/import-jobs", "/api/import/preview"):
            answer = client.post(path, files={"file": ("a.fundcase", b"x" * 3_000_000)})
            assert (answer.status_code, answer.json()) == (409, {"detail": disk_space.REFUSED})
        # What is already there is still read.
        assert client.get(f"/api/v1/cases/{case_id}/stats").json()["flows"] == 0
        assert db.q_raw("select import_id,stage from import_sessions") == sessions
    assert _commit(client, case_id, ready).status_code == 200


def test_every_route_that_books_an_original_is_refused(monkeypatch):
    """The list names only routes there are, and every one that previews, commits or restores."""
    from app.main import app
    _free(monkeypatch, 0)
    posts = {route.path for route in (*app.routes, *v1.router.routes) if "POST" in (getattr(route, "methods", None) or ())}
    refused = {path for path in posts if disk_space.refuses("POST", path)}
    assert refused == {path for path in posts if path.startswith(("/api/v1/cases/", "/api/import/", "/api/cases/import"))
                       and path.endswith(("/preview", "/repreview", "/commit", "/apply", "/answers", "/row-directions",
                                          "/cases/import", "/cases/import-jobs"))}
    assert len(refused) == 17
    assert not disk_space.refuses("GET", "/api/v1/cases/1/imports/abc/preview")


@pytest.mark.parametrize("error", [FULL, _sqlite_full(), duckdb.IOException("Could not write file: No space left on device")])
def test_a_disk_that_fills_while_an_original_is_read_is_no_unreadable_original(client, make_case, monkeypatch, error):
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(imports, "_standalone_table", fail)
    answer = _preview(client, make_case("甲案"))
    assert (answer.status_code, answer.json()["error"]["code"]) == (507, "disk_full")


def test_a_body_that_cannot_be_spooled_is_no_bad_request(client, make_case, monkeypatch):
    import tempfile

    def fail(*args, **kwargs):
        raise FULL
    case_id = make_case("甲案")
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "write", fail)
    assert _preview(client, case_id).json()["error"]["code"] == "disk_full"
    answer = client.post("/api/cases/import", files={"file": ("a.fundcase", b"x")})
    assert (answer.status_code, answer.json()["detail"]) == (507, disk_space.FULL)


def test_a_kept_file_stays_kept_when_the_disk_fills_during_its_preview(client, make_case, monkeypatch):
    from app.services import import_intake_queue
    given_up, kept = [], []
    monkeypatch.setattr(import_intake_queue, "refused", lambda *args: given_up.append(args))
    monkeypatch.setattr(import_intake_queue, "unclaim", kept.append)

    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(v1, "upload", fail)
    monkeypatch.setattr(import_intake_queue, "claim", lambda *args: ({"directory": False}, [("a.csv", __file__)]))
    case_id = make_case("甲案")
    for error in (FULL, _sqlite_full()):
        answer = client.post(f"/api/v1/cases/{case_id}/imports/selections/{'a' * 32}/preview")
        assert (answer.status_code, answer.json()["error"]["code"]) == (507, "disk_full")
    assert len(kept) == 2 and not given_up


def test_a_package_is_not_called_damaged(monkeypatch, client):
    from app import case_packages

    def fail(*args, **kwargs):
        raise FULL
    monkeypatch.setattr(case_packages, "import_package", fail)
    job = client.post("/api/cases/import-jobs", files={"file": ("a.fundcase", b"x")}).json()
    for _ in range(100):
        state = client.get(f"/api/cases/import-jobs/{job['job_id']}").json()
        if state["stage"] == "failed":
            break
        time.sleep(0.05)
    assert state["error"] == disk_space.FULL


@pytest.mark.parametrize("error,status,words", [(FULL, 507, "磁盘空间不足"), (STOPPED, 503, "关闭并重新打开 FundsTrace")])
def test_both_surfaces_say_why_a_request_failed(client, make_case, monkeypatch, error, status, words):
    from fastapi.testclient import TestClient
    from app.main import app
    case_id = make_case("甲案")
    real = db.q_raw

    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(db, "q_raw", fail)
    quiet = TestClient(app, raise_server_exceptions=False)
    current, older = quiet.get(f"/api/v1/cases/{case_id}/stats"), quiet.get(f"/api/flows?case_id={case_id}")
    monkeypatch.setattr(db, "q_raw", real)
    assert current.status_code == older.status_code == status
    assert words in current.json()["error"]["message"] and words in older.json()["detail"]


def test_other_failures_are_not_called_a_full_disk(monkeypatch):
    _free(monkeypatch, disk_space.RESERVE)
    assert disk_space.explain(ValueError("x")) is None
    assert disk_space.explain(OSError(errno.EACCES, "denied")) is None
    assert disk_space.explain(duckdb.IOException("Could not read file")) is None
    assert disk_space.explain(duckdb.OutOfMemoryException("x")) is None
    assert disk_space.explain(duckdb.IOException('No files found that match the pattern "x"')) is None
    assert "磁盘" not in disk_space.explain(STOPPED)[2]
    assert disk_space.explain(sqlite3.OperationalError("staged import disk budget exhausted"))[1] == "disk_full"
    # Windows names it in its own language, and DuckDB passes on only the words.
    _free(monkeypatch, 0)
    assert disk_space.explain(duckdb.IOException('Could not write file "x": 磁盘空间不足'))[1] == "disk_full"
    assert disk_space.explain(duckdb.OutOfMemoryException("x")) is None
    assert disk_space.explain(duckdb.IOException('No files found that match the pattern "x"')) is None


def test_the_log_is_not_merged_on_a_full_disk(monkeypatch):
    """Half a merge ends the engine's connection for every later request."""
    merged, rounds, loops = [], iter([0, disk_space.RESERVE]), []
    monkeypatch.setattr(db, "_ckpt_started", False)
    monkeypatch.setattr(db, "_con", type("Engine", (), {"execute": lambda self, sql: merged.append((free, sql))})())
    monkeypatch.setattr(db.threading, "Thread", lambda target, daemon: type("Kept", (), {"start": lambda self: loops.append(target)})())
    free = None

    def sleep(seconds):
        nonlocal free
        free = next(rounds)
        _free(monkeypatch, free)
    monkeypatch.setattr(time, "sleep", sleep)
    db._start_ckpt()
    with pytest.raises(StopIteration):
        loops[0]()
    assert merged == [(disk_space.RESERVE, "checkpoint")]
