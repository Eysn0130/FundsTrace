"""Which observations and amounts are readable on each side of ledger publication."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from decimal import Decimal
from threading import Event

import pytest

from app import account_identity, analysis_snapshot, db, same_side_pairs
from app.main import GraphPdfIn
from app.services import imports
from test_cross_source_support import register, withdraw
from test_dual_statement_proof import _answer, _check, _settled, books, truth
from test_export_integrity import records, workbook
from test_ledger_witness import _absent, _open


def _positions(case, source):
    links = db.q_raw("""select a.source_id,a.source_row record_no,r.source_row original,
             f.id,f.self_account,f.payer_account,f.payee_account,f.trade_time,f.amount,f.balance,
             f.currency,coalesce(f.trade_no,'') serial, coalesce(m.kept_id,f.id) kept
        from flow_sources a join import_source_operations o using(case_id,source_id)
        join import_records r on a.case_id=r.case_id and a.source_id=r.source_id and a.source_row=r.record_no
        join flows f on f.case_id=a.case_id and f.id=a.flow_id
        left join fact_fold_members m on m.case_id=a.case_id and m.flow_id=a.flow_id
        where o.active and a.case_id=? and a.source_id=? order by original""", [case, source["source_id"]])
    assert len(links) == len({row["id"] for row in links}) == 88
    expected, origin = truth(), {}
    for i, row in enumerate(links):
        block, pos = divmod(i, 44)
        own = (books.ACCOUNT, books.THIRD)[block]
        stamp, way, price, balance, unit, peer, serial = expected[pos]
        ends = (own, peer) if way < 0 else (peer, own)
        wanted = (source["source_id"], i + 1, i + 2, own, *ends, stamp, price, balance, unit, serial)
        assert (row["source_id"], row["record_no"], row["original"], row["self_account"],
                row["payer_account"], row["payee_account"], row["trade_time"], row["amount"],
                row["balance"], row["currency"], row["serial"]) == wanted
        origin[row["id"]] = pos
    assert all(origin[row["kept"]] == origin[row["id"]] for row in links)
    return links


def _check_screen(client, case, source, *, pending, questions, answer=None, exported=False):
    links = _positions(case, source)
    keep = {r["kept"] for r in links}
    count = 87 if answer == "same" else 88
    total = "24726.00" if answer == "same" else "25626.00"
    assert len(keep) == count
    assert all(r["id"] == r["kept"] for r in links if answer != "same" or r["record_no"] not in (1, 45))
    if answer == "same":
        assert links[0]["kept"] == links[44]["kept"]
    legacy = client.get("/api/stats", params={"case_id": case}).raise_for_status().json()
    summary = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    graph = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()
    light = client.get("/api/graph/ledgers-unread", params={"case_id": case}).raise_for_status().json()
    stamp = analysis_snapshot.revision(case)
    assert all(result["analysis_revision"] == stamp for result in (legacy, summary, graph, light))
    for result in (legacy, summary):
        assert result["flows"] == count
        assert result["amount_totals"] == [{"currency": "CNY", "amount": total}]
        assert result["funds"]["observation_count"] == 88
        assert result["funds"]["confirmed_event_count"] == 0
        assert result["funds"]["count"] == {"lower": 0, "upper": count}
    assert same_side_pairs.undecided_count(case) == questions
    assert legacy["undecided_groups"] == summary["undecided_groups"] == ([{"currency": "CNY", "count": questions}] if questions else [])
    assert light["ledgers_unread"] == graph["ledgers_unread"] == pending
    assert graph["transaction_count"] == count
    assert set(map(int, graph["tracked_ids"])) == {r["id"] for r in links}
    edges = defaultdict(list)
    for r in links:
        if r["id"] in keep:
            edges[r["payer_account"], r["payee_account"]].append(r["amount"])
    assert sorted((edge["source"], edge["target"], edge["cnt"], Decimal(edge["total"])) for edge in graph["edges"]) == sorted(
        (a, b, len(amounts), sum(amounts)) for (a, b), amounts in edges.items())
    if exported:
        book = workbook(client, case)
        [totals] = records(book["资金统计"])
        assert (totals["修订"], totals["币种"], totals["交易笔数"], Decimal(str(totals["交易金额"])),
                totals["待认定组数"]) == (stamp, "CNY", count, Decimal(total), questions)
        note = dict(list(book["分析修订"].values)[1:]).get("同账核对")
        assert totals.get("同账核对") == note
        described = GraphPdfIn(image="", description="SYN", case_id=case, expected_revision=stamp,
                               canvas_id=0, flow_ids=[row["id"] for row in links]).described()
        if pending:
            assert "暂列笔数和金额可能包含重复记录" in note and note in described
        else:
            assert note is None and "暂列" not in described
        audit = records(book["原始账簿观察"])
        assert Counter(int(row["原流水ID"]) for row in audit) == Counter(r["id"] for r in links)
        effective = records(book["追踪流水"])
        assert Counter(int(row["流水ID"]) for row in effective) == Counter(keep)
        by_id = {r["id"]: r for r in links}
        for item in effective:
            r = by_id[int(item["流水ID"])]
            assert (item["付款账号"], item["收款账号"], item["币种"], Decimal(str(item["交易金额"]))) == (
                r["payer_account"], r["payee_account"], r["currency"], r["amount"])
    # A caller displaying the amount needs the state from this same snapshot.
    assert legacy.get("ledgers_unread") == summary.get("ledgers_unread") == pending
    status = client.get(f"/api/v1/cases/{case}/ledger-status").raise_for_status().json()
    assert status == {"case_id": str(case), **light}
    cases = client.get("/api/v1/cases", params={"with_counts": True}).raise_for_status().json()
    [counted] = [item for item in cases["items"] if item["id"] == str(case)]
    assert counted["flow_count"] == count and counted["ledgers_unread"] == pending
    return stamp


@contextmanager
def _before_compare(case, database, monkeypatch):
    arrived, resume = Event(), Event()
    compare = account_identity._compared

    def paused(cid):
        if int(cid) == case:
            arrived.set()
            assert resume.wait(60)
        return compare(cid)

    with monkeypatch.context() as gate:
        gate.setattr(account_identity, "_compared", paused)
        try:
            _open(database)
            account_identity.ensure_all()
            assert arrived.wait(10)
            yield
        finally:
            resume.set()
            assert account_identity.wait_idle(60)


def test_pending_status_and_different_current_views(client, database, make_case, monkeypatch):
    case = int(make_case("SYN current and pending"))
    sample = books._exports(books._statement())[0]
    source = register(client, case, sample)
    _check(case, client, [sample], inspect_export=True)
    first = analysis_snapshot.revision(case)
    with _absent(case, source):
        with _before_compare(case, database, monkeypatch):
            pending = _check_screen(client, case, source, pending="pending", questions=0, exported=True)
            assert first != pending
        missing = _check_screen(client, case, source, pending=None, questions=44, exported=True)
        assert missing != pending
    with _before_compare(case, database, monkeypatch):
        restored = _check_screen(client, case, source, pending="pending", questions=0, exported=True)
        assert restored != missing
    _check(case, client, [sample], inspect_export=True)
    assert analysis_snapshot.revision(case) != restored


@pytest.mark.parametrize("answer", ["separate", "same"])
def test_recover_receipt_with_missing_original_answer_and_restore(
        client, database, make_case, answer):
    case = int(make_case("SYN completed but not reported"))
    sample = books._exports(books._statement())[0]
    source = register(client, case, sample)
    _check(case, client, [sample], inspect_export=True)
    sid = source["source_id"]
    receipt = db.q_raw("""select result_json from import_sessions where case_id=? and import_id=?
               and stage='done' and result_json is not null""", [case, sid])
    assert len(receipt) == 1
    with db.transaction():
        db.x("update import_sessions set stage='importing',owner_token='SYN-previous' where case_id=? and import_id=?",
             [case, sid])
    with _absent(case, source):
        _open(database)
        for _ in range(2):
            assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
            progress = imports.progress(str(case), sid)
            assert progress["stage"] == "done" and progress["result"]["source_id"] == sid
            assert db.q_raw("select result_json from import_sessions where case_id=? and import_id=?",
                            [case, sid]) == receipt
            _settled(case)
            _check_screen(client, case, source, pending=None, questions=44)
            _open(database)
        _answer(client, case, answer)
        _check_screen(client, case, source, pending=None, questions=43, answer=answer)
    _open(database)
    _answer(client, case, None, answer)
    _check_screen(client, case, source, pending=None, questions=43, answer=answer, exported=True)
    _answer(client, case, "open", answer)
    _check(case, client, [sample])
    assert withdraw(client, case, source) == 200
    _settled(case)
    revision = analysis_snapshot.revision(case)
    assert withdraw(client, case, source) == 404
    _settled(case)
    assert revision == analysis_snapshot.revision(case)
    for table in ("flows", "same_side_folds", "standing_ledger_leg_folds", "batches", "flow_sources"):
        assert not db.q_raw(f"select 1 from {table} where case_id=?", [case])
    replacement = register(client, case, sample)
    assert replacement["source_id"] != sid
    _check(case, client, [sample])


def test_recheck_status_is_not_cached_by_analysis_revision(client, make_case):
    case = int(make_case("SYN recheck while amount is unchanged"))
    assert account_identity.wait_idle(30)
    stamp = analysis_snapshot.revision(case)
    policy, unread = account_identity.POLICY, account_identity._UNREAD
    again = "memory" + account_identity._AGAIN
    for text, recheck, expected in ((policy, None, None), (policy, "pending", "pending"),
                                    (policy, again, "memory"), (policy, "failed", "failed"),
                                    (unread + again, None, "memory"), (unread + "failed", None, "failed"),
                                    (policy, None, None)):
        with db.transaction():
            db.x("insert into ledger_identity_state(case_id,policy,recheck) values (?,?,?) "
                 "on conflict(case_id) do update set policy=excluded.policy,recheck=excluded.recheck",
                 [case, text, recheck])
        counts = client.get("/api/v1/cases?with_counts=true").raise_for_status().json()
        [entry] = [item for item in counts["items"] if item["id"] == str(case)]
        assert entry["flow_count"] == 0 and entry["ledgers_unread"] == expected
        for path in (f"/api/v1/cases/{case}/stats", f"/api/v1/cases/{case}/ledger-status",
                     f"/api/stats?case_id={case}", f"/api/graph/ledgers-unread?case_id={case}"):
            result = client.get(path).raise_for_status().json()
            assert result["analysis_revision"] == stamp
            assert result["ledgers_unread"] == expected
    assert client.get("/api/v1/cases/99999999/ledger-status").status_code == 404
