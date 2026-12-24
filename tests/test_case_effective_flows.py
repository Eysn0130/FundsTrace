"""case_effective_flows(case) is effective_flows filtered to that case, computed from the case alone."""
import pytest

from app import analysis_snapshot, case_book, db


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


def _laid_out(case_id):
    """A read that resolves the case once finds the views' rows, columns and types under the views' names."""
    names = ("source_effective_flows", "effective_visible_flows", "effective_flows", "effective_main_accounts")
    analysis_snapshot.revision(case_id)

    def read():
        order = {"effective_main_accounts": "account"}
        return {name: (db.q_raw(f"select * from {name} where case_id=? order by {order.get(name, 'id')}", [case_id]),
                       db.q_raw(f"select column_name,column_type from (describe select * from {name})")) for name in names}

    with analysis_snapshot.case_read_snapshot(case_id):
        views = read()
    with analysis_snapshot.case_read_snapshot(case_id, book=True):
        assert set(names) <= set(db.snapshot_tables())
        assert {row["case_id"] for name in names for row in db.q_raw(f"select distinct case_id from {name}")} <= {case_id}
        assert read() == views
    assert not db.q_raw("select 1 from duckdb_tables() where temporary and table_name in (select unnest(?::varchar[]))", [list(names)])
    return True


def test_one_case_reads_as_the_whole_filtered(database, make_case):
    first, second = make_case("SYN scope one"), make_case("SYN scope two")
    for cid, amount in ((first, 10), (second, 20)):
        database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency)
            values (?,timestamp '2026-01-01 09:00:00','SYN-A','SYN-B','SYN-A',?,'CNY'),
                   (?,timestamp '2026-01-01 10:00:00','','','SYN-A',?,'CNY')""", [cid, amount, cid, amount])
    for cid in (first, second):
        same, count = _same(cid)
        assert same and count == 2 and _laid_out(cid)


def test_a_record_of_the_ledger_alone_is_seen_and_not_counted(database, make_case):
    cid = make_case("SYN seen only")
    database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency)
        values (?,timestamp '2026-01-01 09:00:00','SYN-A','SYN-B','SYN-A',10,'CNY'),
               (?,timestamp '2026-01-01 10:00:00','SYN-A','SYN-B','SYN-A',0,'CNY')""", [cid, cid])
    analysis_snapshot.revision(cid)  # The first one rebuilds the index stated here.
    database.x("insert into source_ledger_index(case_id,flow_id) select case_id,id from flows where case_id=? and amount=0", [cid])
    seen, counted = (database.q_raw(f"select count(*) n from {view} where case_id=?", [cid])[0]["n"]
                     for view in ("effective_visible_flows", "effective_flows"))
    assert (seen, counted) == (2, 1) and _laid_out(cid)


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
        assert same and _laid_out(cid)


@pytest.fixture
def canvas(client, database, make_case, flow_row):
    from test_cases import insert_flow
    cid, other = make_case("SYN canvas once"), make_case("SYN beside it")
    for case, amount in ((cid, "10.00"), (other, "900.00")):
        for number, (payer, payee) in enumerate((("A", "B"), ("B", "C"), ("A", "B"))):
            flow = insert_flow(database, case, flow_row, trade_no=f"SYN-{number}", amount=amount, payer_account=payer,
                               payee_account=payee, self_account=payer, trade_time=f"2026-01-0{number + 1} 09:00:00")
            database.x("insert into tracked_flows(case_id,canvas_id,flow_id) values (?,0,?)", [case, flow])
        database.x("insert into main_accounts(case_id,account,name) values (?,'A','SYN')", [case])
        analysis_snapshot.invalidate(case)

    def read():
        found = client.get("/api/graph", params={"case_id": cid})
        assert found.status_code == 200, found.text
        body = found.json()
        for name, key in (("nodes", ("account",)), ("edges", ("source", "target"))):
            body[name].sort(key=lambda row: [row[field] for field in key])
        return body
    return cid, read


def test_a_small_canvas_resolves_its_case_once_and_draws_the_same(database, canvas, monkeypatch):
    """Every statement of the canvas prepared the whole rule again: ten times 0.15 seconds for three records."""
    cid, read = canvas
    with monkeypatch.context() as larger:
        larger.setattr(case_book, "MOST_RECORDS", 2)  # The case holds three.
        larger.setattr(database, "snapshot_table", lambda *read: pytest.fail("a larger case is not copied"))
        views = read()
    assert {edge["total"] for edge in views["edges"]} == {"10.00", "20.00"}
    kept, held = [], database.snapshot_table
    monkeypatch.setattr(database, "snapshot_table", lambda name, *read: (kept.append(name), held(name, *read)))
    assert read() == views
    assert sorted(kept) == sorted(["source_effective_flows", "effective_visible_flows", "effective_flows",
                                   "effective_main_accounts", "selected_flows_4"])
    # Kept for one request only: the next one reads what was written since.
    database.x("update flows set amount=30 where case_id=? and payer_account='B'", [cid])
    assert {edge["total"] for edge in read()["edges"]} == {"20.00", "30.00"}


def test_a_canvas_without_memory_for_the_tables_reads_the_views(database, canvas, monkeypatch):
    import duckdb
    cid, read = canvas
    held, restart, left = database.snapshot_table, database.restart_snapshot, []

    def short(name, *read):
        if name != "effective_flows":
            return held(name, *read)
        # As the engine leaves it: the transaction is aborted. A write is committed before the next one starts.
        with pytest.raises(duckdb.Error):
            database._read_state.connection.execute("select error('synthetic')")
        writer = database._connect(database.DB_PATH)
        writer.execute("update flows set amount=30 where case_id=? and payer_account='B'", [cid])
        writer.close()
        raise duckdb.OutOfMemoryException("synthetic")

    def restarted():
        restart()
        left.append((database.snapshot_tables(), database.q_raw("select table_name from duckdb_tables() where temporary")))

    monkeypatch.setattr(database, "snapshot_table", short)
    monkeypatch.setattr(database, "restart_snapshot", restarted)
    assert {edge["total"] for edge in read()["edges"]} == {"20.00", "30.00"}
    assert left == [({}, [])]
