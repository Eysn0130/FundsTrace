"""A cached answer needs its statement witnesses even without a cell drill."""
from decimal import Decimal
from threading import Event, Thread

import pytest
from fastapi import HTTPException

from app import account_identity as ledger, analysis_snapshot, db
from app.services import case_database, imports
from benchmarks import upgrade_books as books
from test_canvas_query import binding, call, desktop, register as grant, send
from test_cross_source_support import register
from test_dual_statement_proof import _check
from test_ledger_publication import _positions
from test_ledger_witness import _absent, _pending
from test_live_statement_reads import _hold
from test_statement_retained import _replacement
import test_statement_offsets as offsets


def _owner(client, case):
    return binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})


def _refuse(desktop, method, token):
    result = send(desktop, {"method": method, "grant": token}, 409)
    assert not {"ticket", "content", "current"} & result.keys()


def _snapshot(case, statement, count):
    snap = case_database.snapshot(case)
    assert snap.revision == analysis_snapshot.revision(case)
    links = _positions(case, statement)
    assert len({r["kept"] for r in links}) == count
    expected = [(r["source_id"], r["record_no"], r["original"], r["id"], r["self_account"],
                 r["payer_account"], r["payee_account"], r["amount"], r["currency"], r["balance"],
                 "出" if r["payer_account"] == r["self_account"] else "入", r["trade_time"], r["serial"],
                 "flow:" + str(r["kept"]), r["amount"], r["currency"]) for r in links]
    actual = snap.connection.execute("""select source_id,record_no,src_row,flow_no,own_account,
            payer_account,payee_account,amount,currency,balance,way,"time",coalesce(trade_no,''),
            fact_key,fact_amount,fact_currency from ledger_rows order by src_row""").fetchall()
    # Every source observation survives. A grouping key joins the two
    # original rows of a movement only while the statement is attested.
    assert len(actual) == len(expected) == 88
    assert actual == expected
    groups = {}
    for i, row in enumerate(actual):
        key, value, unit = row[-3:]
        assert groups.setdefault(key, (value, unit, i % 44)) == (value, unit, i % 44)
    assert len(groups) == count
    assert [row[-3] == actual[i + 44][-3] for i, row in enumerate(actual[:44])] == [count == 44] * 44
    assert {unit for _, unit, _ in groups.values()} == {"CNY"}
    assert sum(value for value, _, _ in groups.values()) == Decimal("12813.00") * (count // 44)
    assert not snap.connection.execute("select 1 from ledger_rows where nullif(own_card,'') is not null").fetchall()
    positions = snap.connection.execute("""select source_id,record_no,src_row,flow_no
            from source_records order by src_row""").fetchall()
    assert positions == [row[:4] for row in expected]
    pending = snap.connection.execute("""select kind,group_key,flow_no,candidates_complete
            from pending_members""").fetchall()
    members = {}
    for kind, key, flow, complete in pending:
        assert kind == "same_side" and complete
        members.setdefault(key, []).append(flow)
    wanted = [sorted((links[i]["id"], links[i + 44]["id"])) for i in range(44)] if count == 88 else []
    assert sorted(sorted(group) for group in members.values()) == sorted(wanted)
    relations = snap.connection.execute("""select flow_no,kept_flow_no,kind,basis,decided_by
            from pairs_known order by flow_no""").fetchall()
    assert relations == sorted((r["id"], r["kept"], "同侧重复", "same_ledger_leg", "rule")
                               for r in links if r["id"] != r["kept"])
    return snap


def test_missing_book_rejects_prior_answer_ticket_tools_and_cache(
        client, desktop, make_case, monkeypatch):
    case = int(make_case("SYN retained answer"))
    example = books._exports(books._statement())[0]
    statement = register(client, case, example)
    _check(case, client, [example])
    first = _snapshot(case, statement, 44)
    owner = _owner(client, case)
    access, ticket, tools, answer, issued = [grant(desktop, owner) for _ in range(5)]
    assert send(desktop, {"method": "verify", "grant": access}) == {"current": True}
    assert call(desktop, answer, "summary")
    ready = send(desktop, {"method": "inference", "grant": issued})["ticket"]
    assert not desktop.app.canvas_queries.tasks[issued].sources
    assert case_database.snapshot(case) is first
    calls = []
    with _absent(case, statement):
        with _hold(monkeypatch, case, "_verify_retention", calls) as paused:
            _refuse(desktop, "verify", access)
            assert paused.wait(10)
            assert analysis_snapshot.revision(case) == first.revision
            _refuse(desktop, "inference", ticket)
            call(desktop, tools, "schema", 409)
            call(desktop, answer, "answer", 409, text="SYN")
            send(desktop, {"method": "tools/list", **owner}, 409)
            # The gateway consumes once and checks again before sending.
            queries = desktop.app.canvas_queries
            task = queries.consume(ready)
            assert task is not None and queries.consume(ready) is None
            with pytest.raises(HTTPException) as failed:
                task.verify()
            assert failed.value.status_code == 409
            with pytest.raises(HTTPException) as failed:
                case_database.snapshot(case)
            assert failed.value.status_code == 409
        assert calls == ["_verify_retention"]
        _pending(case, client)
        missing = _snapshot(case, statement, 88)
        assert missing.revision != first.revision
        temporary = grant(desktop, _owner(client, case))
        assert send(desktop, {"method": "verify", "grant": temporary}) == {"current": True}
    _refuse(desktop, "verify", temporary)
    assert ledger.wait_idle(60)
    _check(case, client, [example])
    restored = _snapshot(case, statement, 44)
    assert restored.revision not in (first.revision, missing.revision)
    for token in (access, ticket, tools, answer):
        _refuse(desktop, "verify", token)
    latest = grant(desktop, _owner(client, case))
    assert send(desktop, {"method": "verify", "grant": latest}) == {"current": True}


def test_reversal_answer_rechecks_same_size_and_recovery(client, desktop, make_case):
    case = int(make_case("SYN retained reversal"))
    examples = offsets._split()
    _, second = [register(client, case, sample) for sample in examples]
    pairs = offsets._check(client, case, full=True)
    access = grant(desktop, _owner(client, case))
    snap = case_database.snapshot(case)
    with _replacement(case, second, examples[1][1]):
        with pytest.raises(HTTPException) as failed:
            case_database.snapshot(case)
        assert failed.value.status_code == 409
        _refuse(desktop, "inference", access)
        assert ledger.wait_idle(60)
        offsets._no_proof(client, case, offsets._book(), "40.14")
        changed = case_database.snapshot(case)
        assert changed.revision != snap.revision
        waiting = grant(desktop, _owner(client, case))
    _refuse(desktop, "verify", waiting)
    assert ledger.wait_idle(60)
    assert offsets._check(client, case, full=True) == pairs
    assert case_database.snapshot(case).revision not in (snap.revision, changed.revision)


def test_writer_can_finish_during_verification_without_authorizing_an_old_revision(
        client, desktop, make_case, monkeypatch):
    case = int(make_case("SYN registration race"))
    example = books._exports(books._statement())[0]
    statement = register(client, case, example)
    _check(case, client, [example])
    current = _snapshot(case, statement, 44)
    owner = _owner(client, case)
    token = grant(desktop, owner)
    ready, commit, done = Event(), Event(), Event()
    errors, checked = [], []
    verify = imports._source

    def observe(session, **options):
        if session["import_id"] == statement["source_id"]:
            checked.append((db.in_read_snapshot(), db._lock._is_owned(), options.get("check_name")))
            if len(checked) == 2:
                commit.set()
                assert done.wait(10)
        return verify(session, **options)

    def write():
        try:
            with db.transaction():
                analysis_snapshot.invalidate(case, refresh_source_index=False)
                ready.set()
                assert commit.wait(30)
        except BaseException as error:
            errors.append(error)
        finally:
            done.set()

    worker = Thread(target=write)
    worker.start()
    try:
        assert ready.wait(10)
        with monkeypatch.context() as probe:
            probe.setattr(imports, "_source", observe)
            assert send(desktop, {"method": "verify", "grant": token}) == {"current": True}
            assert not done.is_set()
            with pytest.raises(HTTPException) as failed:
                case_database.snapshot(case)
            assert failed.value.status_code == 409
    finally:
        commit.set()
        worker.join(10)
    assert not worker.is_alive() and not errors
    assert checked == [(False, False, True)] * 2
    assert analysis_snapshot.revision(case) != current.revision
    _refuse(desktop, "verify", token)
    assert _snapshot(case, statement, 44).revision != current.revision


def test_statement_leg_does_not_borrow_another_pairs_decision(database):
    # Exercise the actual assistant query on just its derived relations.
    # Two independent rulings share the kept row. Another two entries in
    # the class have no such ruling, and one has a held ledger claim.
    case = 81
    db.x("insert into ledger_identity_state(case_id,policy) values (?,?)", [case, ledger.POLICY])
    db.x("""insert into same_side_folds(case_id,flow_id,kept_id)
            select ?,unnest([11,12,13,14,15]),11""", [case])
    db.x("""insert into ledger_leg_folds(case_id,flow_id,leg,held)
            select ?,unnest([11,14,15]),11,unnest([null,null,'held'])""", [case])
    for seq, (left, right) in enumerate(((12, 11), (11, 13), (14, 11)), 1):
        key = f"syn-{seq}"
        db.x("""insert into same_side_decisions(case_id,decision_id,seq,verdict,actor,policy,created_at_utc)
                values (?,?,?,'same','user','synthetic','2026-01-01')""", [case, key, seq])
        for side, flow in (("left", left), ("right", right)):
            db.x("""insert into same_side_decision_members(case_id,decision_id,side,
                    source_sha256,source_size,member_path,member_sha256,source_row,flow_id)
                    values (?,?,?,'synthetic',10,'ledger.csv','synthetic',?,?)""", [case, key, side, flow, flow])
    db.x("""insert into same_side_decisions(case_id,decision_id,seq,verdict,actor,policy,created_at_utc,supersedes)
            values (?,'reopened',4,'open','user','synthetic','2026-01-01','syn-3')""", [case])

    def pairs():
        return [(int(r["flow_no"]), int(r["kept_flow_no"]), r["basis"], r["decided_by"])
                for r in db.q_raw(case_database._PAIRS_SQL, [case])]

    assert pairs() == [(12, 11, "syn-1", "user"), (13, 11, "syn-2", "user"),
                       (14, 11, "same_ledger_leg", "rule"), (15, 11, "same_side_group", "unrecorded")]
    db.x("update ledger_identity_state set policy='obsolete' where case_id=?", [case])
    assert pairs()[2:] == [(14, 11, "same_side_group", "unrecorded"), (15, 11, "same_side_group", "unrecorded")]
