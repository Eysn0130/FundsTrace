"""A complete pair of registered originals among unrelated rows. No provider or adoption."""
import os
import time
from contextlib import contextmanager

from app import account_identity, analysis_snapshot, db, mirror_pairs
from app.services.decisions import evidence_pair, pair_assessed
from benchmarks.large_ledger import with_supports
from benchmarks.runner import rss_high_water_bytes
from test_pair_assessed import _books


@contextmanager
def _timing(name):
    start = time.perf_counter(), time.process_time()
    try:
        yield
    finally:
        print(f"synthetic {name} wall={time.perf_counter()-start[0]:.5f}"
              f" cpu={time.process_time()-start[1]:.5f} peak_rss_bytes={rss_high_water_bytes()}", flush=True)


def _read(case, payer, payee):
    with _timing("question"):
        with _timing("read"):
            group = evidence_pair.load(case, [payer, payee])
        with _timing("originals"):
            originals = evidence_pair.originals(case, group.records)
        with _timing("competition"):
            reported = evidence_pair.same_amount_rivals(case, group, 1, "10days")
        with _timing("verification"):
            checked = pair_assessed.prove(case, payer, payee)
        with _timing("assessed_verification"):
            target = mirror_pairs._GroupPairs(case, {payer: "payer", payee: "payee"})
            assessed = pair_assessed.verify(case, target, (payer, payee), group.records, originals)
    assert [r.id for r in group.records] == [str(payer), str(payee)]
    assert originals and len(originals) == 2
    assert reported.numbers == {"rows": 1, "own_ledger": 0, "counter_ledger": 1,
                                "other_ledgers": 0, "in_question": 1, "listed": 1}
    assert len(reported.cited) == 2 and not reported.truncated
    # The payer has a later balancing entry. The payee ends at this
    # receipt. A two-closed-book proof must fail, while the separate
    # one-book verification can support only the payer's path. Neither
    # of these checks alone authorizes writing a model decision.
    assert checked.status == "insufficient" and checked.reason == "pair_ledger_open"
    assert assessed.supported and assessed.path == pair_assessed.PAYER_PATH
    assert assessed.scope_digest and assessed.facts and assessed.exclusions
    return group, originals, reported, checked, assessed


def _extend(case):
    assert account_identity.wait_idle(30)
    # The default exercises the same case and boundary as larger local runs.
    # This setting only increases the number of independent rows.
    n = max(4_096, int(os.environ.get("FT_BENCH_JOURNAL_ROWS", "4096")))
    assert n <= 10_000_000, "The isolated journal probe supports at most ten million generated rows"
    with _timing("seed"), db.import_transaction(single_thread=True) as con:
        with_supports(con, case, n)
        analysis_snapshot.invalidate(case, refresh_source_index=False)
    n_rows = db.q_raw("select count(*) n from flows where case_id=?", [case])[0]["n"]
    assert n_rows == n + 5
    print("synthetic journal rows", n_rows)
    return n


def test_closed_question_and_its_entire_competition_survive_a_large_unrelated_journal(client, database, make_case):
    case, payer, payee = _books(client, make_case)
    assert account_identity.wait_idle(30)
    before = _read(case, payer, payee)
    _extend(case)
    for _ in range(2):
        assert _read(case, payer, payee) == before
