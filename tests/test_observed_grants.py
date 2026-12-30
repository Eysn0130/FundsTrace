"""Only the exact import grants seen by the committed reader are retired."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from hashlib import sha256
import json

import pytest

from app import db
from app.services import imports
from app.services.decisions.import_queue import COMMITTED_REVISION


def _request(revision, replaces=None):
    message = {COMMITTED_REVISION: revision}
    if replaces:
        message[imports.REREAD_REPLACES_KEY] = replaces
    return json.dumps(message)


def _register(case):
    digest = sha256(b"SYN").hexdigest()
    source = "a" * 32
    rows = [(source, "done", _request("first")),
            ("b" * 32, "parsing", _request("next", source)),
            ("c" * 32, "done", _request("first"))]
    for key, stage, request in rows:
        db.x("""insert into import_sessions(import_id,case_id,stage,surface,filename,
                    suffix,sha256,size_bytes,request_json)
                values (?,?,?,'v1','SYN.csv','.csv',?,3,?)""", [key, case, stage, digest, request])
    return {"case_id": case, "import_id": source, "source_state": "retained",
            "suffix": ".csv", "sha256": digest, "size_bytes": 3}


def _retired(case):
    return [r["revoked_revision"] for r in db.q_raw(
        "select revoked_revision from import_sessions where case_id=? order by import_id", [case])]


def _lost(session, inside=False):
    with db.read_snapshot() if inside else nullcontext():
        assert not imports.session_available(session, verify=True)


class Interrupted(Exception):
    pass


@pytest.mark.parametrize("commit", [True, False])
def test_repeated_observation_does_not_wait_or_retire_a_new_grant(
        database, make_case, monkeypatch, commit):
    case = int(make_case("SYN old permission"))
    session = _register(case)
    saved = db._save_notices
    counts = []

    def persist(connection, notices):
        assert db._lock._is_owned() and db._transaction_state.depth == 0
        counts.append(len(notices))
        return saved(connection, notices)

    monkeypatch.setattr(db, "_save_notices", persist)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with nullcontext() if commit else pytest.raises(Interrupted):
            with db.import_transaction(single_thread=True):
                db.x("update import_sessions set request_json=? where import_id=?",
                     [_request("new"), session["import_id"]])
                with db.transaction():
                    for inside in (False, True, False):
                        pool.submit(_lost, session, inside).result(timeout=5)
                assert not counts and _retired(case) == [None, None, None]
                if not commit:
                    raise Interrupted
    assert counts == [1]
    assert _retired(case) == [None if commit else "first", "next", None]
    _lost(session)
    assert _retired(case) == ["new" if commit else "first", "next", None]


@pytest.mark.parametrize("next_step", ["snapshot", "second_failure", "reopen"])
def test_interrupted_revocation_does_not_report_a_committed_write_as_failed(
        database, make_case, monkeypatch, next_step):
    case = int(make_case("SYN retry observation"))
    session = _register(case)
    saved = db._save_notices
    attempted = []

    def interrupted(connection, notices):
        attempted.append(len(notices))
        if len(attempted) == 1 or (next_step == "second_failure" and len(attempted) == 2):
            raise MemoryError("SYN after commit")
        return saved(connection, notices)

    monkeypatch.setattr(db, "_save_notices", interrupted)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.transaction():
            db.x("update import_sessions set done=3 where import_id=?", [session["import_id"]])
            pool.submit(_lost, session).result(timeout=5)
    assert attempted == [1]
    if next_step == "second_failure":
        with pytest.raises(MemoryError), db.read_snapshot():
            pytest.fail("the old grant cannot be read")
    if next_step == "reopen":
        db.close()
        assert attempted == [1, 1] and db._retry_notices is None
        with db.duckdb.connect(str(database.DB_PATH), read_only=True) as reopened:
            rows = reopened.execute("""select revoked_revision,done from import_sessions
                    where case_id=? order by import_id""", [case]).fetchall()
            assert rows == [("first", 3), ("next", 0), (None, 0)]
        return
    with db.read_snapshot():
        assert _retired(case) == ["first", "next", None]
        assert db.q_raw("select done from import_sessions where import_id=?", [session["import_id"]]) == [{"done": 3}]
    assert attempted == [1] * (3 if next_step == "second_failure" else 2)
    assert db._retry_notices is None
