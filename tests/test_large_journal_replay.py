"""Production bank delta versus a forced rebuild, including the user's marked posting.

Scale up with FT_BENCH_BANK_ROWS=32800 FT_BENCH_LINKED_ROWS=1567200.
The large case must cross the real bank index threshold. No threshold or
decision setting is changed for the small regression or the measured run.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import os

import pytest

from app import account_identity, bank_projection, db, event_resolution, evidence_resolution
from app import journal_delta, native, source_ledger
from benchmarks.large_ledger import _accepted_identity, with_supports
from test_bank_posting_pairs import encoded
from test_bank_single_postings import entries
from test_cross_source_support import cold_reopen, register, withdraw
from test_native_journal import _ordinary
from test_registered_question_scale import _timing


def _statement(n):
    # Disjoint 400-entry ledgers. Each debits one yuan per second.
    model = entries()[1]
    start = datetime(2039, 4, 5, 9)
    for i in range(n):
        book, line = divmod(i, 400)
        yield dict(model, 交易账号=f"SYN-BANK-{book}", 交易卡号=f"SYN-CARD-{book}",
                   交易对手账卡号=f"SYN-OTHER-{book}", 交易时间=str(start + timedelta(seconds=i)),
                   交易金额="1.00", 交易余额=f"{999-line}.00", 交易流水号=f"SYN-PAY-{i}",
                   凭证号=f"SYN-DOC-{i}", 日志号=f"SYN-LOG-{i}", 传票号=f"SYN-TICKET-{i}")


# Sorted, fixed-length digests include duplicate multiplicities and every
# column. Keep neither 1.6M-row Python lists nor copies of all tables.
_ACTIVE = (
    "flows", "flow_sources", "flow_source_cards", "source_ledger_index", "own_transfers",
    "ledger_identity_pairs", "standing_ledger_identities", "standing_ledger_leg_folds",
    "account_spellings", "account_spelling_matches", "account_partials", "account_partial_matches",
    "resolved_endpoints", "resolution_entities", "resolution_subject_aliases", "resolution_state",
    "event_state", "event_members", "resolved_events", "same_side_folds", "same_side_groups",
    "same_side_group_members", "same_side_group_pairs", "mirror_pairs", "mirror_groups",
    "mirror_group_members", "mirror_card_aliases", "tracked_flows", "trace_requests",
    "trace_pending", "trace_unfinished",
)
# A withdrawal retains source history. Compare it across the rebuild at
# the same point in time, never demand erasure of the withdrawn operation.
_HISTORY = (
    "import_sources", "import_records", "import_members", "import_source_operations",
    "import_identity_cells", "source_number_cells", "source_number_members", "source_number_unnamed",
    "ledger_identity_state",
)


def _digest(case, table):
    digest = sha256()
    count = 0
    with db.raw_rows(f"""select sha256(to_json(t)) from {table} t where case_id=?
                         order by 1""", [case], batches=True) as pages:
        for page in pages:
            count += len(page)
            digest.update("".join(row[0] for row in page).encode("ascii"))
    return count, digest.hexdigest()


def _state(case, tables):
    return {name: _digest(case, name) for name in tables}


def _verify(case):
    before = _state(case, _ACTIVE + _HISTORY)
    with _timing("force_full"), db.import_transaction(single_thread=True), bank_projection.reuse(case):
        source_ledger.refresh_index(db.con(), case)
        evidence_resolution.rebuild(case)
        assert not account_identity.refresh(case, account_identity._compared(case))
        event_resolution.rebuild(case, force_full=True, ledgers_read=True)
    _accepted_identity(case)
    assert _state(case, _ACTIVE + _HISTORY) == before
    return {table: before[table] for table in _ACTIVE}


@pytest.mark.skipif(native.core is None, reason="requires the Rust journal index")
def test_real_threshold_bank_delta_matches_full_replay(client, database, make_case, monkeypatch):
    n = max(8, int(os.environ.get("FT_BENCH_BANK_ROWS", "8")))
    linked = max(256, int(os.environ.get("FT_BENCH_LINKED_ROWS", "256")))
    assert n <= 100_000 and n + linked <= 10_000_000
    case = make_case("SYN bank journal replay")
    with _timing("linked_seed"), db.import_transaction(single_thread=True) as con:
        with_supports(con, case, linked)
    with _timing("bank_file"):
        seed = register(client, case, ("bank.csv", encoded(_statement(n))), timeout=7200)
        _accepted_identity(case)
    flow = seed["rows"][2]["flow_id"]
    assert flow and client.post("/api/track", json={"case_id": case, "flow_ids": [flow]}).is_success
    baseline = _state(case, _ACTIVE)
    assert baseline["flows"][0] == baseline["flow_sources"][0] == n + linked
    assert baseline["tracked_flows"][0] == 1
    assert db.q_raw("""select sum(amount) total from flows where case_id=? and batch_id=?""",
                    [case, seed["batch_id"]])[0]["total"] == n
    print("synthetic linked and uploaded rows", linked, n, flush=True)
    indexed = bool(db.q_raw("select 1 from bank_projection_scope where case_id=?", [case]))
    assert indexed == (n >= journal_delta._MIN_RECORDS)
    actual = []
    apply = journal_delta.Change.apply

    def observe(change, cid):
        result = apply(change, cid)
        actual.append((bool(result), change.keep_folds))
        return result

    monkeypatch.setattr(journal_delta.Change, "apply", observe)
    cold_reopen(database)
    with _timing("small_append"):
        added = register(client, case, _ordinary(), timeout=7200)
        _accepted_identity(case)
    assert actual == ([(True, True)] if indexed else [])
    cold_reopen(database)
    with _timing("append_comparison"):
        appended = _verify(case)
        assert appended["flows"][0] == appended["flow_sources"][0] == n + linked + 1
        assert appended["tracked_flows"] == baseline["tracked_flows"]
    with _timing("small_withdraw"):
        assert withdraw(client, case, added) == 200
        _accepted_identity(case)
    assert actual == ([(True, True)] * 2 if indexed else [])
    cold_reopen(database)
    with _timing("withdraw_comparison"):
        assert _verify(case) == baseline
    print("synthetic bank delta and fold reuse", actual, flush=True)
