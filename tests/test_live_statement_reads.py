"""Source retention can change between two reads without any case write."""
from contextlib import contextmanager
from threading import Event

from app import account_identity as ledger, analysis_snapshot, db
from app.services import imports
from benchmarks import upgrade_books as books
from test_cases import exported, import_package
from test_cross_source_support import register
from test_dual_statement_proof import _answer, _check, _settled
from test_ledger_publication import _check_screen, _positions
from test_ledger_witness import _absent
from test_statement_retained import _replacement
import test_statement_offsets as offsets


def _old_export(client, case, revision):
    return client.get("/api/export/tracked.xlsx", params={"case_id": case, "expected_revision": revision})


@contextmanager
def _hold(monkeypatch, case, name, calls):
    entered, release = Event(), Event()
    operation = getattr(ledger, name)

    def paused(cid):
        if int(cid) == case:
            assert not db.in_read_snapshot()
            calls.append(name)
            entered.set()
            assert release.wait(60)
        return operation(cid)

    with monkeypatch.context() as fault:
        fault.setattr(ledger, name, paused)
        try:
            yield entered
        finally:
            release.set()
            assert ledger.wait_idle(60)


def _blocked(client, case, stamp):
    first = client.get("/api/stats", params={"case_id": case})
    second = client.get(f"/api/v1/cases/{case}/stats")
    assert first.status_code == second.status_code == 409
    tag = first.headers["X-FundsTrace-Canvas-Error"]
    assert tag in ("statement-pending", "statement-unavailable")
    assert second.headers["X-FundsTrace-Canvas-Error"] == tag
    assert second.json()["error"]["code"] == tag.replace("-", "_")
    assert client.get("/api/graph", params={"case_id": case}).status_code == 409
    assert _old_export(client, case, stamp).status_code == 409
    assert client.get(f"/api/cases/{case}/export").status_code == 409


def test_readers_retire_lost_evidence_once_then_restore_without_a_case_write(
        client, database, make_case, monkeypatch):
    case = int(make_case("SYN live retention"))
    neighbour = int(make_case("SYN other open view"))
    sample = books._exports(books._statement())[0]
    registered = register(client, case, sample)
    _check(case, client, [sample], inspect_export=True)
    initial = analysis_snapshot.revision(case)
    original_ids = [r["id"] for r in _positions(case, registered)]
    previous = exported(client, case)
    calls = []
    with _absent(case, registered):
        with _hold(monkeypatch, case, "_verify_retention", calls) as entered:
            assert _old_export(client, case, initial).status_code == 409
            assert entered.wait(10)
            _blocked(client, case, initial)
            response = client.get("/api/v1/cases", params={"with_counts": True}).raise_for_status().json()
            items = {int(x["id"]): x for x in response["items"]}
            assert items[case]["ledgers_unread"] == "pending" and items[case].get("flow_count") is None
            assert items[neighbour]["flow_count"] == 0
        assert calls == ["_verify_retention"]
        missing = _check_screen(client, case, registered, pending=None, questions=44, exported=True)
        assert missing != initial
        assert _old_export(client, case, initial).status_code == 409
        assert client.get(f"/api/cases/{case}/export").status_code == 409
        _answer(client, case, "separate")
        _settled(case)
        answered = _check_screen(client, case, registered, pending=None, questions=43, answer="separate")
    with _hold(monkeypatch, case, "_compared", calls) as entered:
        assert client.get("/api/graph", params={"case_id": case}).status_code == 409
        assert entered.wait(30)
        provisional = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert provisional["ledgers_unread"] == "pending"
        assert provisional["funds"]["observation_count"] == 88
        assert provisional["analysis_revision"] != answered
    assert calls == ["_verify_retention", "_compared"]
    _check_screen(client, case, registered, pending=None, questions=43, answer="separate", exported=True)
    _answer(client, case, "open", "separate")
    _check(case, client, [sample], inspect_export=True)
    assert [r["id"] for r in _positions(case, registered)] == original_ids
    assert _old_export(client, case, initial).status_code == 409
    restored = int(import_package(client, previous).raise_for_status().json()["case_id"])
    _check(restored, client, [sample], inspect_export=True)


def test_reversal_witness_at_the_same_time_and_length_is_checked_both_ways(client, make_case):
    case = int(make_case("SYN live reversal"))
    samples = offsets._split()
    first, second = [register(client, case, sample) for sample in samples]
    linked = offsets._check(client, case, full=True)
    initial = analysis_snapshot.revision(case)
    with _replacement(case, second, samples[1][1]):
        assert not imports.statement_witness(case, second["source_id"])
        assert client.get(f"/api/v1/cases/{case}/stats").status_code == 409
        assert ledger.wait_idle(60)
        offsets._no_proof(client, case, offsets._book(), "40.14")
        missing = analysis_snapshot.revision(case)
        assert missing != initial
        assert client.get(f"/api/cases/{case}/export").status_code == 409
    assert client.get("/api/stats", params={"case_id": case}).status_code == 409
    assert ledger.wait_idle(60)
    assert offsets._check(client, case, full=True) == linked
    assert analysis_snapshot.revision(case) not in (initial, missing)
    offsets._twice(client, case, first)

def test_one_book_does_not_gain_a_second_owner_by_losing_its_upload(client, make_case):
    case = int(make_case("SYN single owner"))
    rows = books._busy(88)
    source = register(client, case, books._export("SYN-one.csv", rows, owns=(books.ACCOUNT,)))

    def check(cid):
        _settled(cid)
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert stats["flows"] == 88 and stats["undecided_groups"] == []
        assert stats["amount_totals"] == [{"currency": "CNY", "amount": books._total(rows)}]
        facts = db.q_raw("""select f.self_account,f.trade_no,f.amount,f.balance,f.currency,
                     f.payer_account,f.payee_account,r.source_row
                from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                where f.case_id=? order by r.source_row""", [cid])
        assert len(facts) == len(rows)
        for i, (item, (_, other, way, amount, balance, serial)) in enumerate(zip(facts, rows), 2):
            ends = (other, books.ACCOUNT) if way == "贷" else (books.ACCOUNT, other)
            assert (item["source_row"], item["self_account"], item["trade_no"], item["amount"], item["balance"],
                    item["currency"], item["payer_account"], item["payee_account"]) == (
                        i, books.ACCOUNT, serial, amount, balance, "CNY", *ends)

    check(case)
    with _absent(case, source):
        assert not imports.statement_witness(case, source["source_id"])
        check(case)
        restored = import_package(client, exported(client, case)).raise_for_status().json()["case_id"]
        check(int(restored))


def test_worker_not_started_then_retirement_rolled_back_does_not_renew_a_grant(
        client, database, make_case, monkeypatch):
    from threading import Thread
    from test_ledger_witness import _open, _pending

    case = int(make_case("SYN interrupted retirement"))
    sample = books._exports(books._statement())[0]
    registered = register(client, case, sample)
    _check(case, client, [sample])
    stamp = analysis_snapshot.revision(case)
    attempts = []
    start = Thread.start
    retire = ledger.retire_statement

    def cannot_start(thread):
        if thread.name == "ledger-identity":
            attempts.append("start")
            raise RuntimeError("synthetic worker not started")
        return start(thread)

    def interrupted(cid):
        retire(cid)
        if cid == case:
            attempts.append("retire")
            raise MemoryError("synthetic failure before commit")

    def rejected(tag):
        reply = client.get(f"/api/v1/cases/{case}/stats")
        assert reply.status_code == 409
        assert reply.headers["X-FundsTrace-Canvas-Error"] == tag
        assert reply.json()["error"]["code"] == tag.replace("-", "_")

    with _absent(case, registered):
        with monkeypatch.context() as fault:
            fault.setattr(Thread, "start", cannot_start)
            rejected("statement-pending")
        assert attempts == ["start"] and ledger.wait_idle(0)
        assert analysis_snapshot.revision(case) == stamp
        with monkeypatch.context() as fault:
            fault.setattr(ledger, "retire_statement", interrupted)
            assert _old_export(client, case, stamp).status_code == 409
            assert ledger.wait_idle(60)
        assert attempts == ["start", "retire"]
        assert ledger.unread(case) == "memory"
        assert analysis_snapshot.revision(case) == stamp
        rejected("statement-unavailable")
        _blocked(client, case, stamp)
        assert ledger.wait_idle(0) and attempts == ["start", "retire"]
        _open(database)
        _pending(case, client)
        assert analysis_snapshot.revision(case) != stamp
        assert _old_export(client, case, stamp).status_code == 409
    _open(database)
    _check(case, client, [sample], inspect_export=True)
