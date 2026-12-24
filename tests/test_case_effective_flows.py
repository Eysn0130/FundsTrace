"""case_effective_flows(case) is effective_flows filtered to that case, computed from the case alone."""
from app import db


def _same(case_id):
    view = db.q_raw("select * from effective_flows where case_id=? order by id", [case_id])
    macro = db.q_raw("select * from case_effective_flows(?) order by id", [case_id])
    source = db.q_raw("select * from source_effective_flows where case_id=? order by id", [case_id])
    scoped = db.q_raw("select * from case_source_effective_flows(?) order by id", [case_id])
    # So are the records asked for one by one, and those of the page of the ledger that shows them.
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=?", [case_id])]
    alone = db.q_raw("select * from effective_flows_among(?,?) order by id", [case_id, ids])
    shown = db.q_raw("select * from effective_visible_flows where case_id=? order by id", [case_id])
    page = db.q_raw("select * from visible_flow_rows(?,?) order by id", [case_id, ids])
    return view == macro == alone and source == scoped and shown == page, len(view)


def test_one_case_reads_as_the_whole_filtered(database, make_case):
    first, second = make_case("SYN scope one"), make_case("SYN scope two")
    for cid, amount in ((first, 10), (second, 20)):
        database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency)
            values (?,timestamp '2026-01-01 09:00:00','SYN-A','SYN-B','SYN-A',?,'CNY'),
                   (?,timestamp '2026-01-01 10:00:00','','','SYN-A',?,'CNY')""", [cid, amount, cid, amount])
    for cid in (first, second):
        same, count = _same(cid)
        assert same and count == 2


def test_each_case_keeps_its_own_table_and_feedback_cancellations(database, make_case, flow_row):
    """Both cases hold a table cancellation pair and a feedback cancellation: the
    macro reads each case as the filtered views do, with both exclusions in force."""
    from test_cancelled_analysis import record, source
    from test_cases import insert_flow
    from test_table_cancellation_package import V1, V3, _plan, _seed_plan
    cases = []
    for name in ("SYN cancel one", "SYN cancel two"):
        cid = make_case(name)
        # The pair read by an older profile as two flows, then cancelled by v3.
        shared = {}
        for profile in (V1, V3):
            _seed_plan(database, cid, _plan(profile=profile), shared=shared)
        # A feedback pair (test_cancelled_analysis.seed) under this case's own source ids.
        cancelled = insert_flow(database, cid, flow_row, trade_no="CANCELLED", amount="900.00",
                                trade_time="2026-01-01 10:01:00", payer_account="B",
                                payee_account="CANCELLED-ONLY", self_account="B")
        insert_flow(database, cid, flow_row, trade_no="KEPT", amount="10.00",
                    trade_time="2026-01-01 10:02:00", payer_account="B", payee_account="C", self_account="C")
        original, journal = f"synthetic-v2-{cid}", f"synthetic-v3-{cid}"
        source(database, cid, original, 2)
        record(database, cid, original, 1, "original-key", "imported")
        database.x("""insert into flow_sources(case_id,source_id,source_row,flow_id,disposition)
                       values (?,?,1,?,'imported')""", [cid, original, cancelled])
        source(database, cid, journal, 3)
        metadata = {"cancellation_policy": "paired-cancellation-v1", "cancellation_role": "original"}
        record(database, cid, journal, 1, "original-key", "cancelled", metadata)
        record(database, cid, journal, 2, "reversal-key", "cancelled", {**metadata, "cancellation_role": "reversal"})
        cases.append(cid)
    for cid in cases:
        flows = database.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"]
        same, count = _same(cid)
        kept = {row["trade_no"] for row in database.q_raw(
            "select trade_no from case_effective_flows(?)", [cid])}
        assert "CANCELLED" not in kept and "KEPT" in kept
        assert count < flows - 1  # the table pair is out too
        assert same
