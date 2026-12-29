"""Load all tables used by the local assistant's canvas summaries, with deterministic journal support."""
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import os

from app import analysis_snapshot, db
from app.services import case_database, canvas_sums
from benchmarks.large_ledger import controls, with_supports
from test_registered_question_scale import _timing


def test_every_labelled_posting_in_a_large_local_snapshot(database, make_case, monkeypatch):
    size = int(os.environ.get("FT_BENCH_CANVAS_ROWS", "1027"))
    assert 28 <= size <= 10_000_000
    case = make_case("SYN local ledger and sides")
    if size < case_database.STRETCH:
        monkeypatch.setattr(case_database, "STRETCH", 127)
    with _timing("canvas_seed"), db.import_transaction(single_thread=True) as con:
        with_supports(con, case, size)
        analysis_snapshot.invalidate(case, refresh_source_index=False)
    with _timing("canvas_build"):
        snap = case_database.build(case, store="file")
    try:
        assert snap.rows["source_records"] == snap.rows["ledger_rows"] == size
        with _timing("canvas_edges"), snap.lock:
            edges = canvas_sums.edges(snap)
        assert sum(edge.count for edge in edges) == size
        amounts = defaultdict(Decimal)
        for edge in edges:
            assert edge.amount is not None and edge.payer and edge.payee
            amounts[edge.currency] += edge.amount
        assert {k: format(v, ".2f") for k, v in amounts.items()} == controls(size)
        # A selected order, row value or link changing across page boundaries
        # must not disappear behind equal counts or equal currency totals.
        con = snap.connection
        assert con.execute("""select count(*),count(distinct flow_no),count(*) filter(where
            record_no<>rowid+1 or src_row<>record_no+1 or flow_no<>record_no or
            pending or fact_amount is distinct from amount or fact_currency is distinct from currency or
            payer_key is distinct from payer_account or payee_key is distinct from payee_account)
            from sided_rows""").fetchone() == (size, size, 0)
        checks = {}
        for table in (*case_database.TABLES, *canvas_sums.TABLES, "sided_rows", "payer_names", "payee_names"):
            checks[table] = con.execute(f"select count(*),sum(hash(t.rowid,t)::hugeint) from {table} t").fetchone()
        print("synthetic canvas tables", len(checks), "edges", len(edges),
              sha256(json.dumps(checks, sort_keys=True).encode()).hexdigest(), flush=True)
    finally:
        snap.close()
