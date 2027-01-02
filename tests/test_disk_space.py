"""A full disk is named, stops an import before anything is written, and never passes for an unreadable original."""
import errno

import duckdb
import pytest

from app import db, disk_space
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


def test_an_import_is_not_begun_on_a_full_disk(client, make_case, monkeypatch):
    case_id = make_case("甲案")
    ready = _preview(client, case_id).json()
    sessions = db.q_raw("select import_id,stage from import_sessions")
    with monkeypatch.context() as full:
        _free(full, disk_space.RESERVE - 1)
        for answer in (_preview(client, case_id), _commit(client, case_id, ready)):
            assert answer.status_code == 507
            assert answer.json()["error"]["code"] == "disk_full"
            assert "没有写入" in answer.json()["error"]["message"]
        for path in ("/api/cases/import", "/api/cases/import-jobs"):
            answer = client.post(path, files={"file": ("a.fundcase", b"x")})
            assert answer.status_code == 507 and "磁盘剩余空间不足" in answer.json()["detail"]
        # What is already there is still read.
        assert client.get(f"/api/v1/cases/{case_id}/stats").json()["flows"] == 0
        assert db.q_raw("select import_id,stage from import_sessions") == sessions
    assert _commit(client, case_id, ready).status_code == 200


def test_a_disk_that_fills_while_an_original_is_read_is_no_unreadable_original(client, make_case, monkeypatch):
    def fail(*args, **kwargs):
        raise FULL
    monkeypatch.setattr(imports, "_standalone_table", fail)
    answer = _preview(client, make_case("甲案"))
    assert (answer.status_code, answer.json()["error"]["code"]) == (507, "disk_full")


@pytest.mark.parametrize("error,status,words", [(FULL, 507, "磁盘空间不足"), (STOPPED, 503, "重新打开 FundsTrace")])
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
    # Windows names it in its own language, and DuckDB passes on only the words.
    _free(monkeypatch, 0)
    assert disk_space.explain(duckdb.IOException('Could not write file "x": 磁盘空间不足'))[1] == "disk_full"
    assert disk_space.explain(duckdb.OutOfMemoryException("x")) is None


def test_the_log_is_not_merged_on_a_full_disk(monkeypatch):
    """Half a merge ends the engine's connection for every later request."""
    _free(monkeypatch, disk_space.RESERVE - 1)
    assert disk_space.low()
    monkeypatch.setattr(disk_space.shutil, "disk_usage", lambda path: (_ for _ in ()).throw(OSError()))
    assert not disk_space.low()
