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


def _interrupt(stage):
    import os

    db._start_ckpt = lambda: None
    case = db.q_raw("insert into cases(name) values ('SYN refusal') returning id")[0]["id"]
    session = _register(case)
    db.x("checkpoint")
    stop = db._save_notices

    def cut(connection, notices):
        assert not db._transaction_state.depth
        if stage == "revoked":
            stop(connection, notices)
        os._exit(73)

    db._save_notices = cut
    with db.transaction():
        db.x("update import_sessions set done=3,request_json=? where import_id=?",
             [_request("new"), session["import_id"]])
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_lost, session).result(timeout=5)
        assert _retired(case) == [None, None, None]
        if stage == "writing":
            os._exit(73)


def _reopened(stage):
    db._start_ckpt = lambda: None
    with db.read_snapshot():
        case = db.q_raw("select id from cases where name='SYN refusal'")[0]["id"]
        current = db.q_raw("select done from import_sessions where case_id=? and import_id=?",
                           [case, "a" * 32])
        assert current == [{"done": 0 if stage == "writing" else 3}]
        assert _retired(case) == ["first" if stage == "writing" else None, "next", None]
    db.close()


@pytest.mark.parametrize("stage", ["writing", "committed", "revoked"])
def test_abrupt_stop_does_not_renew_a_lost_permission_or_revoke_a_new_one(tmp_path, stage):
    import os
    from pathlib import Path
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, FUND_DATA_DIR=str(tmp_path / "synthetic"), MPLCONFIGDIR=str(tmp_path / "plots"),
               PYTHONPATH=os.pathsep.join((str(root), str(root / "tests"))))
    for action, expected in (("_interrupt", 73), ("_reopened", 0), ("_reopened", 0)):
        code = f"from test_observed_grants import {action} as run;run({stage!r})"
        result = subprocess.run([sys.executable, "-B", "-c", code], cwd=root, env=env, timeout=60)
        assert result.returncode == expected


def test_visible_refusal_while_the_writer_still_owns_the_connection(database, make_case):
    from app import grant_retirements
    from app.services.decisions import import_queue

    case = int(make_case("SYN visible refusal"))
    session = _register(case)

    def readable():
        with db.read_snapshot():
            rows = [import_queue._session_state(case, name * 32) for name in "abc"]
            first = imports._session(str(case), session["import_id"])
            assert first["revoked_revision"] == rows[0]["revoked_revision"]
            return [row["revoked_revision"] for row in rows]

    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.transaction():
            pool.submit(_lost, session, True).result(timeout=5)
            assert pool.submit(readable).result(timeout=5) == ["first", "next", None]
            assert _retired(case) == [None] * 3
            markers = list(grant_retirements._directory().iterdir())
            assert len(markers) == 2
            assert all(path.stat().st_size == 0 and len(path.name) == 64 for path in markers)
            db.x("update import_sessions set request_json=? where import_id=?",
                 [_request("new"), session["import_id"]])
            assert imports._session(str(case), session["import_id"])["revoked_revision"] is None
    assert readable() == _retired(case) == [None, "next", None]
    assert not grant_retirements.waiting()
    assert not list(grant_retirements._directory().iterdir())


def test_bounded_recovery_can_stop_after_committing_a_page(database, make_case, monkeypatch):
    from app import grant_retirements as journal
    from app.services import import_ready_evidence
    from test_cross_source_support import cold_reopen

    monkeypatch.setattr(journal, "_pending", set())
    case = int(make_case("SYN retirement pages"))
    other = int(make_case("SYN independent grants"))
    rows, pairs, expected = [], [], []
    for i in range(518):
        key = f"{i + 1:032x}"
        rev = f"SYN 修订:{i}"
        if i % 4 == 0:
            stage, request = "ready", {import_ready_evidence._KEY: {"revision": rev}}
        elif i % 4 == 1:
            stage, request = "done", {COMMITTED_REVISION: rev}
        elif i % 4 == 2:
            stage, request = "parsing", {imports._ACCEPTED_REVISION: rev}
        else:
            stage, request = "error", {imports.REREAD_REPLACES_KEY: "a" * 32}
            rev = "unversioned:" + key
        rows.append((key, other if i == 517 else case, stage, json.dumps(request)))
        pairs.append((key, rev))
        expected.append((key, rev if i < 516 else None))
    db.x("""insert into import_sessions(import_id,case_id,stage,surface,filename,suffix,sha256,size_bytes,request_json)
            select unnest(?::varchar[]),unnest(?::integer[]),unnest(?::varchar[]),'v1','SYN.csv','.csv',
                repeat('0',64),3,unnest(?::varchar[])""", [list(values) for values in zip(*rows)])
    db.x("update import_sessions set stage='done',request_json=? where import_id=?",
         [_request("new"), pairs[516][0]])
    notice = journal.Notice(case, pairs)
    notice.record()
    notice.record()
    assert len(list(notice.folder.iterdir())) == 518
    cold_reopen(database)
    sizes = []
    forget = journal._forget

    def interrupted(folder, tokens):
        sizes.append(len(tokens))
        if len(sizes) == 1:
            raise Interrupted
        return forget(folder, tokens)

    monkeypatch.setattr(journal, "_forget", interrupted)
    with pytest.raises(Interrupted), db.read_snapshot():
        pytest.fail("a partially recovered store may not serve a reader")
    for _ in range(2):
        with db.read_snapshot():
            actual = db.q_raw("select import_id,revoked_revision from import_sessions order by import_id")
            assert [(r["import_id"], r["revoked_revision"]) for r in actual] == expected
        cold_reopen(database)
    assert sizes == [512, 512, 6]
    assert not list(notice.folder.iterdir())
    assert not journal.waiting()


def test_writer_observation_also_survives_its_own_rollback(database, make_case):
    from app import grant_retirements

    case = int(make_case("SYN writer refusal"))
    session = _register(case)
    with pytest.raises(Interrupted), db.transaction():
        db.x("update import_sessions set done=3 where case_id=?", [case])
        _lost(session)
        assert grant_retirements.waiting() and _retired(case) == [None, None, None]
        raise Interrupted
    assert _retired(case) == ["first", "next", None]
    assert db.q_raw("select sum(done) n from import_sessions where case_id=?", [case]) == [{"n": 0}]
    assert not grant_retirements.waiting()


def test_recovery_rejects_a_nonempty_marker_without_using_it(database, make_case, monkeypatch):
    from app import grant_retirements as journal

    monkeypatch.setattr(journal, "_pending", set())
    case = int(make_case("SYN invalid marker"))
    session = _register(case)
    notice = journal.Notice(case, [(session["import_id"], "first")])
    notice.record()
    entry, = notice.folder.iterdir()
    entry.write_bytes(b"SYN")
    with db._lock, pytest.raises(OSError, match="Invalid grant retirement entry"):
        journal.recover(db.con())
    assert _retired(case) == [None, None, None]
    assert entry.stat().st_size == 3
