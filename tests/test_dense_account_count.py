"""The wide source plan must count exact endpoints, including between pages."""
from contextlib import contextmanager

import pytest

from app import db, native
from app.services import cases
from test_funds_projection import flow
from test_stats_account_count import account_case

requires_index = pytest.mark.skipif(native.core is None, reason="build the native account index")


@requires_index
def test_page_boundaries_and_rejected_inputs():
    index = native.core.SourceAccounts(1 << 20)
    first = [(f"SYN{i}",) for i in range(8192)]
    assert index.include(first) == 8192
    assert index.additional([first[0], first[-1], ("01",), ("1",)]) == 2
    with pytest.raises(native.core.Declined):
        index.include(first + [("last",)])
    with pytest.raises(native.core.Declined):
        index.additional(first + [("last",)])
    with pytest.raises(TypeError):
        index.include([("not yet",), (1,)])
    keys = [("not yet",), ("  ",), ("账",), ("a\0b",), ("e\u0301",)]
    assert index.include(keys) == len(keys)
    assert index.additional([*keys, (" ",), ("a",), ("a\0",), ("é",)]) == 4
    with pytest.raises(native.core.Declined):
        index.include([first[-1]])
    assert native.core.SourceAccounts(64).include([("Z" * 2000,)]) == 0


def _force(monkeypatch):
    monkeypatch.setattr(cases, "_LARGE_COUNTS", 1)
    monkeypatch.setattr(cases, "_EXTRA_ROWS", 0)
    monkeypatch.setattr(cases, "_DENSE_ACCOUNT_INDEX", True)


@pytest.mark.parametrize("budget", [1, 120, 1 << 20])
def test_source_partitions_include_shared_pivots_once(database, make_case, monkeypatch, budget):
    cid, expected = account_case(database, make_case, ledger=True, nonrepresentative=True)
    for i, (left, right) in enumerate([("A", "LP"), ("X", "a\0b"), ("e\u0301", "é"), ("账", "HIDDEN"),
                                       ("only-internal", "only-internal")], 7):
        flow(db, cid, i, payer=left, payee=right)
        expected.update([left, right])
    db.x("insert into own_transfers values (?,11,'unknown',true)", [cid])
    db.x("insert into source_ledger_index(case_id,flow_id) values (?,8),(?,9)", [cid, cid])
    with monkeypatch.context() as old:
        old.setattr(native, "core", None)
        assert cases.account_count(cid) == len(expected)

    calls = []
    raw = db.raw_rows

    @contextmanager
    def observed(sql, params=None, **options):
        assert options == {"batches": True}
        assert ("ordinary_facts" in sql) != ("effective_visible_flows" in sql)
        assert not calls or calls[-1][1]
        record = ["ordinary_facts" in sql, False, []]
        calls.append(record)
        with raw(sql, params, **options) as pages:
            def record_pages():
                for page in pages:
                    record[2].extend(value for value, in page)
                    yield page

            yield record_pages()
        record[1] = True

    _force(monkeypatch)
    monkeypatch.setattr(cases, "_ACCOUNT_BUDGET", budget)
    monkeypatch.setattr(db, "raw_rows", observed)
    with db.read_snapshot():
        assert cases.account_count(cid) == len(expected)
    if native.core is not None:
        sources = calls[::2]
        facts = calls[1::2]
        assert len(sources) == len(facts) > 0
        assert all(not ordinary and closed for ordinary, closed, _ in sources)
        assert all(ordinary and closed for ordinary, closed, _ in facts)
        assert len(sources) == 1 if budget > 120 else len(sources) > 1
        # Each pivot is excluded below the next source and in both ordinary ranges.
        assert {key for _, _, rows in calls for key in rows} == expected
        assert all(rows == sorted(rows) for _, _, rows in sources)
        if budget == 1:
            pivots = [rows[0] for _, _, rows in sources if rows]
            assert pivots == sorted(set(pivots)) and not set(pivots).intersection(
                key for _, _, rows in facts for key in rows)
    else:
        assert not calls


@requires_index
def test_current_reader_and_replay_after_a_declined_page(database, make_case, monkeypatch):
    cid, expected = account_case(database, make_case, ledger=True, nonrepresentative=True)
    _force(monkeypatch)
    core = native.core
    seen = []

    class Interrupted:
        def __init__(self, budget):
            self.index = core.SourceAccounts(budget)

        def include(self, page):
            seen.append(self.index.include(page))
            raise core.Declined()

    from types import SimpleNamespace
    with monkeypatch.context() as trial:
        trial.setattr(native, "core", SimpleNamespace(SourceAccounts=Interrupted, Declined=core.Declined))
        with db.read_snapshot():
            assert cases.account_count(cid) == len(expected)
            assert db.q_raw("select 1 value_kept") == [{"value_kept": 1}]
    assert len(seen) == 1 and seen[0] > 0
    with pytest.raises(RuntimeError, match="synthetic undo"):
        with db.transaction():
            db.x("update flows set self_account='CHANGED' where case_id=? and id=3", [cid])
            db.x("insert into source_ledger_index(case_id,flow_id) values (?,6)", [cid])
            assert cases.account_count(cid) == len(expected)
            flow(db, cid, 10, payer="SYN-TEMP", payee="CHANGED")
            assert cases.account_count(cid) == len(expected) + 1
            raise RuntimeError("synthetic undo")
    assert cases.account_count(cid) == len(expected)


def test_dense_counter_runs_on_case_statistics(client, database, make_case, monkeypatch):
    cid, expected = account_case(database, make_case, ledger=True, nonrepresentative=True)
    path = f"/api/v1/cases/{cid}/stats"
    before = client.get(path).raise_for_status().json()
    assert before["accounts"] == len(expected)
    _force(monkeypatch)
    seen = []
    dense = cases._dense_count

    def record(case):
        result = dense(case)
        seen.append((int(case), result))
        return result

    monkeypatch.setattr(cases, "_dense_count", record)
    with monkeypatch.context() as held:
        held.setattr(cases, "_DENSE_ACCOUNT_INDEX", False)
        assert client.get(path).raise_for_status().json() == before
        assert not seen
    assert client.get(path).raise_for_status().json() == before
    assert seen == ([(int(cid), len(expected))] if native.core is not None else [])


def test_real_wide_count_uses_pages_for_sources_and_facts(database, make_case, monkeypatch):
    """Each payee is unique. Payers overlap, and only the ledger adds a third party."""
    import os
    import time
    from benchmarks.runner import rss_high_water_bytes

    count = int(os.environ.get("FT_BENCH_ACCOUNT_ROWS", "32771"))
    assert 32768 <= count <= 10_000_000
    cid = int(make_case("SYN wide account projection"))
    with db.import_transaction(single_thread=True) as con:
        con.execute("""insert into flows(id,case_id,payer_account,payee_account,self_account,
                                        amount,currency,balance,trade_time)
                       select i,?, 'SYN-P-'||(i%127), 'SYN-Q-'||i, 'SYN-S-'||i,
                              0.01, if(i%2=0,'CNY','USD'), 3.45, timestamp '2041-05-01'
                       from range(1,?) r(i)""", [cid, count + 1])
        con.execute("""insert into source_ledger_index(case_id,flow_id)
                       select ?,i from range(3,?,3) r(i)""", [cid, count + 1])

    monkeypatch.setattr(cases, "_DENSE_ACCOUNT_INDEX", True)
    seen = [0, 0]
    if native.core is not None:
        kernel = native.core.SourceAccounts

        class Observed:
            def __init__(self, budget):
                self.index = kernel(budget)

            def include(self, page):
                assert 0 < len(page) <= 8192
                seen[0] += 1
                return self.index.include(page)

            def additional(self, page):
                assert 0 < len(page) <= 8192
                seen[1] += 1
                return self.index.additional(page)

        monkeypatch.setattr(native.core, "SourceAccounts", Observed)

    with db.read_snapshot():
        start = time.perf_counter(), time.process_time()
        actual = cases.account_count(cid)
        elapsed = time.perf_counter() - start[0], time.process_time() - start[1]
        assert actual == count + 127 + count // 3
        if native.core is not None:
            assert min(seen) > 1
        print(f"synthetic wide_accounts rows={count} accounts={actual} wall={elapsed[0]:.5f}"
              f" cpu={elapsed[1]:.5f} peak_rss_bytes={rss_high_water_bytes()}"
              f" sources={seen[0]} facts={seen[1]}", flush=True)
