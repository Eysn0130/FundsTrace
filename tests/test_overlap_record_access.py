"""A collision group can join rows many pages apart in a staged journal."""
from app import import_staging
from app.services import import_posting_overlap
from mirror_order_evidence import clearing_register
from test_cross_source_support import register
from test_mirror_free_text_orders import book
from test_mirror_oversize_evidence import at, folded_pairs


def test_balance_clock_candidates_are_read_in_journal_order(database, monkeypatch):
    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 8)
    store = import_staging.PlanStore()
    records = store.sequence("records")
    try:
        records.extend({"record_no": pos, "member_path": "SYN.csv", "details": {}} for pos in range(1, 257))
        rows = {pos: {"_source_row": pos, "trade_time": "2026-01-03 12:30:01", "balance": "1.00",
                      "currency": "CNY", "self_account": f"SYN-{pos % 128}"} for pos in range(1, 257)}
        incoming = {pos: [rows[pos], rows[pos + 128]] for pos in range(1, 129)}
        result = import_posting_overlap._isolated_edge_positions({"records": records}, rows, incoming)
        assert result == set(rows)
        assert store.read_queries <= len(rows) // import_staging.PLAN_CHUNK
    finally:
        store.close()


def test_distant_collision_partners_read_journal_by_page(client, make_case, monkeypatch):
    monkeypatch.setattr(import_staging, "PLAN_CHUNK", 8)
    original = import_posting_overlap.held_rows
    reads = []

    def measure(case, plan, *args, **kwargs):
        store = plan["_plan_store"]
        before = store.read_queries
        result = original(case, plan, *args, **kwargs)
        reads.append((kwargs["commit"], len(plan["records"]), store.read_queries - before))
        return result

    monkeypatch.setattr(import_posting_overlap, "held_rows", measure)
    # A payment at second 60 and the first receipt have the same clock,
    # endpoints and amount. The issuer ties that receipt to payment 0.
    size = 128
    payments = book("payer.csv", "SYN-A-0001", "SYN-B-0002", "借", [
        (at(n), "100.00", f"{900000 - 100 * n}.00", "转账", f"SYN-XFER-{n:03d}") for n in range(size)])
    receipts = book("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷", [
        (at(n + 60), "100.00", f"{1000 + 100 * n}.00", "转账", f"SYN-XFER-{n:03d}") for n in range(size)])
    cid = make_case("Synthetic distant journal rows")
    register(client, cid, clearing_register((payments, range(size)), (receipts, range(size))))
    assert folded_pairs(client, cid) == {
        frozenset((f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}")) for n in range(size)}
    # Include both the financial row scans and the journal reads. Allow
    # two reads per page, independent of the order of the collision keys.
    pages = 2 * size // import_staging.PLAN_CHUNK
    assert {(commit, rows) for commit, rows, _ in reads} == {(False, 2 * size), (True, 2 * size)}
    assert all(queries <= 2 * pages for _, _, queries in reads), reads
