"""Interrupt the real card projection of a registered case, then start it twice.

FT_BENCH_OLD_LEDGER_ROWS=1600000 counts the two uploaded control books too.
No production size gate, legacy declaration or evidence policy is replaced.
"""
from contextlib import ExitStack
from decimal import Decimal
import os
import threading

import duckdb
from fastapi.testclient import TestClient
import pytest

from app import account_identity, analysis_snapshot, balance_chain, event_resolution, main, native
from app.services import tracing, upgrade_reread
from benchmarks.large_ledger import _accepted_identity, controls, with_supports
from test_large_journal_replay import _state
from test_ledger_identity import ACCOUNT, CARD, _busy, _read, _total
from test_ledger_identity_readers import _canvas, _marked_graph, _two_exports
from test_registered_question_scale import _timing


def _settled():
    for task in threading.enumerate():
        if task.name == "trace-refresh":
            task.join(7200)
            assert not task.is_alive()
    upgrade_reread.wait_idle(7200)
    assert upgrade_reread._worker is None or not upgrade_reread._worker.is_alive()


def _close(database):
    with database._lock:
        assert database._con is not None
        balance_chain.release(database._con)
        database._con.close()
        database._con = None


@pytest.mark.skipif(native.core is None, reason="requires the initial Rust ledger comparison")
def test_interrupted_card_upgrade_reopens_with_the_same_canvas_and_all_originals(database, make_case, monkeypatch):
    n = int(os.environ.get("FT_BENCH_OLD_LEDGER_ROWS", "32768"))
    assert account_identity._FIRST_ROWS <= n <= 10_000_000
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on")
    cid = make_case("SYN old registered case")
    entries = _busy()
    links = n - 2 * len(entries)
    expected = controls(links)
    expected["CNY"] = format(Decimal(expected["CNY"]) + Decimal(_total(entries)), ".2f")
    with TestClient(main.app) as client:
        _settled()
        _two_exports(client, cid, entries)
        original = _read(cid)
        assert len(original[0]) == 1 and not original[1] and original[2] == {"records": 120, "legs": 60, "held": 0}
        canvas = _canvas(client, cid)
        assert ACCOUNT in canvas["nodes"] and CARD not in canvas["nodes"]
        assert canvas["unread"] is None and sum(edge[2] for edge in canvas["edges"]) == 60

    with _timing("prepare_old_case"), database.import_transaction(single_thread=True) as con:
        with_supports(con, cid, links)
        for name in ("ledger_identity_state", "ledger_identities", "ledger_identity_pairs", "ledger_leg_folds"):
            database.x(f"delete from {name} where case_id=?", [cid])
        database.x("update resolution_projection_versions set card_version='synthetic-old' where case_id=?", [cid])
        database.x("update resolution_state set revision='synthetic-old' where case_id=?", [cid])
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
        tracing.mark_stale(cid)
    assert tracing.needs_refresh(cid)
    tables = ("flows", "flow_sources", "import_records", "import_sources", "tracked_flows")
    before = _state(cid, tables)
    assert before["flows"][0] == before["flow_sources"][0] == before["import_records"][0] == n
    print("synthetic old ledger rows", n, flush=True)
    _close(database)
    rebuild = event_resolution.rebuild
    first = account_identity.first_read
    calls = []

    def compare(case):
        with _timing("old_case_first_ledger"):
            took_up = first(case)
        calls.append((case, took_up))
        return took_up

    def interrupt(case, **options):
        result = rebuild(case, **options)
        if case == cid and options.get("first_ledger"):
            # A visible mutation after recognition and before transaction
            # commit must not survive this database-open failure.
            database.x("update flows set amount=0 where case_id=? and trade_no='SYN-L-000'", [case])
            changed = database.q_raw("select count(*) n from flows where case_id=? and amount=0", [case])
            assert changed == [{"n": 2}]
            raise RuntimeError("synthetic interrupted card upgrade")
        return result

    monkeypatch.setattr(account_identity, "first_read", compare)
    with monkeypatch.context() as crash, _timing("old_case_interrupted_open"):
        crash.setattr(event_resolution, "rebuild", interrupt)
        with database._lock, pytest.raises(RuntimeError, match="synthetic interrupted card upgrade"):
            database.con()
    assert database._con is None and calls == [(cid, True)]
    # Inspect the durable state before allowing application startup to repair it.
    with duckdb.connect(str(database.DB_PATH), read_only=True) as raw:
        assert raw.execute("select count(*) from flows where case_id=? and amount=0", [cid]).fetchone() == (0,)
        assert raw.execute("select count(*) from ledger_identity_state where case_id=?", [cid]).fetchone() == (0,)
        assert raw.execute("select card_version from resolution_projection_versions where case_id=?",
                           [cid]).fetchall() == [("synthetic-old",)]

    for step in ("recovery", "reopen"):
        with ExitStack() as service:
            with _timing(step + "_to_cases"):
                client = service.enter_context(TestClient(main.app))
                listing = client.get("/api/v1/cases", params={"with_counts": "false"}).raise_for_status().json()
                assert any(str(item["id"]) == str(cid) for item in listing["items"])
            with _timing(step + "_first_page"):
                view = client.get(f"/api/v1/cases/{cid}/flows", params={
                    "granularity": "observations", "page_size": 20}).raise_for_status().json()
                assert view["total"] == n and len(view["items"]) == 20
                assert all(isinstance(row["id"], str) and isinstance(row["amount"], str) for row in view["items"])
            with _timing(step + "_background"):
                _settled()
                _accepted_identity(cid)
                assert not tracing.needs_refresh(cid)
            assert _read(cid) == original and calls == [(cid, True)] * 2
            with _timing(step + "_canvas"):
                assert _marked_graph(client, cid) == canvas
            with _timing(step + "_statistics"):
                stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
                assert (stats["flows"], stats["funds"]["observation_count"]) == (n - 60, n)
                assert {t["currency"]: t["amount"] for t in stats["amount_totals"]} == expected
            assert _state(cid, tables) == before
        _close(database)
