"""Every copied row, card, time, pending link and total is independent of the physical plan."""
import pytest

from app import account_identity, db, native
from app.services import case_database as records
from test_case_database import cases
from test_case_database_drill import books
from test_canvas_query import desktop
from test_own_account_transfers import _card_stated, _csv, _import, BOOK, FLAGGED


pytestmark = pytest.mark.skipif(native.core is None, reason="build the native case reader")


def _content(case):
    snap = records.build(case, store="file")
    try:
        snap.clocks()
        tables = set(records.TABLES) | set(records.canvas_sums.TABLES) | {"flow_sides"}
        return {table: snap.connection.execute(f"select * from {table} order by all").fetchall() for table in tables}
    finally:
        snap.close()


@pytest.mark.parametrize("combine", [True, False])
def test_both_snapshot_readings_agree_with_full_sources(books, client, make_case, monkeypatch, combine):
    cid = books[0]["case_id"]
    other = make_case("SYN separate snapshot")
    for case in (cid, other):
        _import(client, case, "book.csv", _csv(FLAGGED, BOOK))
        _card_stated(client, case)
    assert account_identity.wait_idle(60)
    with monkeypatch.context() as reference:
        reference.setattr(native, "core", None)
        control = _content(cid)
    monkeypatch.setattr(records, "_combine", lambda reader, case: combine)
    result = _content(cid)
    assert result == control
    assert result["pending_members"] and result["source_records"] and result["accounts"]


def test_single_pass_clock_extraction_preserves_missing_values_and_quotes(database, make_case):
    import json
    case = make_case("SYN time headers")
    items = [
        {}, {"source_time_evidence": "日 \"合成\""}, {"source_time_evidence_limited": "false"},
        {"source_ledger_evidence": json.dumps({"row": {"trade_time": "2050-06-07"}, "header_scope": 7})},
        {"source_ledger_evidence": json.dumps({"row": {}, "header_scope": "0002"}),
         "source_time_evidence": json.dumps([1, 3]), "source_time_evidence_limited": "true"},
    ]
    with db.transaction():
        database.executemany("""insert into import_records values (?,'SYN fixture',?,'SYN book',?,'SYN',
            'unresolved','test',?)""", [(case, i, i+3, json.dumps(item)) for i, item in enumerate(items)])
        def read(text):
            return database.q_raw(text.format(case=case) + " order by record_no")
        assert read(records._RECORD_CLOCKS) == read(records._RECORDS_SQL)


def test_only_certified_support_queries_can_leave_the_rest_unread(cases, monkeypatch):
    case = cases[0]
    assert account_identity.wait_idle(60)
    control = records.build(case)
    monkeypatch.setattr(records, "LARGE", 0)
    selected = records.build(case, store="file")
    try:
        first, middle, last = [r[0] for r in control.connection.execute(
            "select flow_no from source_records order by flow_no").fetchall()]

        def waiting():
            return [r[0] for r in selected.connection.execute(
                "select flow_no from record_clocks order by flow_no").fetchall()]

        def compare(sql):
            # The independent, fully populated snapshot stays untouched.
            assert records.query(selected, sql) == records.query(control, sql)

        assert waiting() == [first, middle, last] and selected.unread
        compare("select count(*) from source_records")
        compare("select file,src_row,disposition,source_id,record_no from source_records order by flow_no")
        assert waiting() == [first, middle, last] and selected.unread
        compare(f"select source_time,time_precision,header_row from source_records where flow_no={middle}")
        assert waiting() == [first, last] and selected.unread
        compare(f"select * from source_records r where r.flow_no in ({middle},{first},{middle}) order by r.src_row")
        assert waiting() == [last] and selected.unread
        # A source row with no financial ID remains in the full denominator.
        compare(f"select * from source_records where flow_no={first} or flow_no is null or header_row is not null")
        assert not waiting() and not selected.unread
    finally:
        control.close()
        selected.close()


def test_clock_plan_reads_the_checked_tree_not_spelling(database):
    import duckdb
    with duckdb.connect(config={"threads": 1}) as con:
        def plan(sql):
            tree = records.check.check(con, sql, records.TABLES)
            return native.core.source_clocks(tree.tree)
        assert plan("select 'source_time',count(*) from source_records") == []
        assert plan('select s."RECORD_NO" from SOURCE_RECORDS s') == []
        assert plan("select * from source_records where 9007199254740993=flow_no or flow_no=1") == [1, 9007199254740993]
        assert plan("select source_time from source_records where flow_no in (1,3) and flow_no=2") == [1, 2, 3]
        for sql in (
            "select * from source_records",
            "select s from source_records s",
            "select #10 from source_records",
            "select file from source_records where time_precision='minute'",
            "select disposition from source_records order by header_row",
            "select min(source_time) from source_records where flow_no is null",
            "select * from source_records where flow_no=1 or reason_code='absent'",
            "select * from source_records where flow_no in (3,'4')",
            "select * from source_records where flow_no=9007199254740993.0",
            "select * from source_records where flow_no not in (3,4)",
            "select * from source_records where flow_no=(select max(flow_no) from ledger_rows)",
            "select source_time from source_records t(flow_no) where flow_no=1",
            "select header_row as flow_no from source_records where flow_no=1",
            "with r as (select * from source_records) select source_time from r",
            "select time_precision from source_records join ledger_rows using(flow_no)",
            "select header_row from source_records union all select flow_no from ledger_rows",
        ):
            assert plan(sql) is None, sql
        assert native.core.source_clocks("{") is None


@pytest.mark.parametrize("clock", ["2036-02-29 12:34:56", "2036-02-29 00:00:00"])
def test_registered_second_requires_the_matching_declaration_and_physical_column(monkeypatch, clock):
    import datetime
    import json
    from copy import deepcopy

    stamp = datetime.datetime.fromisoformat(clock)
    cell = dict(column_index=4, column="交易时间", role="transaction", raw=clock, wall_clock=clock,
                basis="source_wall_clock", offset=None, utc=None)
    time = dict(policy="source-time-roles-v2", ordinary_time_role="transaction", values=[cell])
    bound = {"field": "trade_time", "source_role": "transaction_time"}
    document = {"clocks": {("2", "4"): [bound]}}

    def compare(value, table=document, header="2"):
        locator = {"time_evidence": json.dumps(value, ensure_ascii=False), "time_evidence_limited": None}
        args = locator, table, header, stamp, "synthetic"
        with monkeypatch.context() as previous:
            previous.setattr(native, "core", None)
            reference = records._registered_clock(*args)
        assert records._registered_clock(*args) == reference
        return reference

    assert native.core.transaction_second(json.dumps(time), clock) == 4
    assert compare(time) == ("date_or_midnight" if clock.endswith("00:00:00") else "second")
    assert compare(time, header="3") is None
    assert compare(time, {"clocks": {("2", "4"): [bound, bound]}}) is None
    assert compare(time, {"clocks": {("2", "4"): [dict(bound, time_format="YYYYMMDD")]}}) is None
    for column, wrong in (("role", "posting"), ("utc", clock), ("offset", "+08:00"),
                          ("column", 1), ("column_index", True), ("raw", clock + "Z"),
                          ("wall_clock", "2036-02-29 14:45:03"), ("extra", "unexpected")):
        changed = deepcopy(time)
        changed["values"][0][column] = wrong
        assert native.core.transaction_second(json.dumps(changed), clock) is None
        compare(changed)
    for name in ("utc", "offset", "role", "column_index"):
        changed = deepcopy(time)
        del changed["values"][0][name]
        assert native.core.transaction_second(json.dumps(changed), clock) is None
        assert compare(changed) is None
    for proof in (dict(time, values=[cell, cell]), dict(time, policy="unknown"),
                  dict(time, ordinary_time_role="unspecified")):
        assert native.core.transaction_second(json.dumps(proof), clock) is None
        compare(proof)


def test_cold_ledger_copy_checks_all_rows_then_opens_the_other_tables_on_demand(cases, monkeypatch, database):
    import duckdb
    from app import analysis_snapshot
    first, _ = cases
    assert account_identity.wait_idle(60)
    sql = "select * from ledger_rows order by flow_no"
    monkeypatch.setattr(records, "LARGE", 0)
    with monkeypatch.context() as legacy:
        legacy.setattr(native, "core", None)
        control = records.build(first, store="file")
    try:
        with monkeypatch.context() as cold:
            cold.setattr(records.canvas_sums, "load", lambda *a: pytest.fail("unasked canvas"))
            snap = records.snapshot(first, query=sql)
            assert snap.rows == {"ledger_rows": 3} and snap.ledger_only
            for query in (sql, "select source_id,record_no,flow_no,amount from ledger_rows order by all",
                          "select count(*),min(amount),max(amount) from ledger_rows",
                          "select * from ledger_rows where own_account='OTHER-X'",
                          "select l.flow_no,r.amount from ledger_rows l join ledger_rows r using(flow_no) order by 1"):
                assert records.snapshot(first, query=query) is snap
                assert records.query(snap, query, guard_totals=True) == records.query(control, query, guard_totals=True)
            with pytest.raises(duckdb.Error):
                snap.connection.execute("set enable_external_access=true")
            for refused in ("select * from source_records", "select * from parties",
                            "with sided_rows as (select * from ledger_rows) select * from sided_rows"):
                with pytest.raises(records.QueryError):
                    records.query(snap, refused)
        assert not records._ledger_request("select * from source_records where file='ledger_rows'")
        assert not records._ledger_request("select * from ledger_rows, accounts")
        assert not records._ledger_request("select * from ledger_rows; select * from ledger_rows")
        full = records.snapshot(first, query="select count(*) from source_records")
        assert not full.ledger_only and records.snapshot(first, query=sql) is full
        assert records.query(full, sql) == records.query(control, sql)
        assert records.query(full, "select * from source_records") == records.query(control, "select * from source_records")
        with database.transaction():
            analysis_snapshot.invalidate(first)
        new = records.snapshot(first, query=sql)
        assert new.ledger_only and new.revision != snap.revision
        assert full.closed and snap.closed
        assert not full.path.exists() and not snap.path.exists()
        records.release(first)
        assert new.closed and not new.path.exists()
    finally:
        control.close()


def test_a_late_full_copy_cannot_replace_or_use_a_newer_ledger_copy(cases, monkeypatch, database):
    from app import analysis_snapshot
    case = cases[0]
    assert account_identity.wait_idle(60)
    monkeypatch.setattr(records, "LARGE", 0)
    build, copies = records.build, []
    sql = "select * from ledger_rows"

    def overtaken(case_id, **kw):
        old = build(case_id, **kw)
        monkeypatch.setattr(records, "build", build)
        with database.transaction():
            analysis_snapshot.invalidate(case_id)
        copies.extend([old, records.snapshot(case_id, query=sql)])
        return old

    monkeypatch.setattr(records, "build", overtaken)
    with pytest.raises(records.SnapshotError, match="案件已更新"):
        records.snapshot(case)
    old, new = copies
    assert old.closed and not old.path.exists() and new.ledger_only
    assert records.snapshot(case, query=sql) is new and not new.closed


def test_a_ledger_only_request_cannot_omit_an_unlinked_flow(cases, database, flow_row, monkeypatch):
    from app import analysis_snapshot
    from test_cases import insert_flow
    first = cases[0]
    assert account_identity.wait_idle(60)
    insert_flow(database, first, flow_row, trade_no="SYN-no-source")
    analysis_snapshot.invalidate(first)
    monkeypatch.setattr(records, "LARGE", 0)
    with pytest.raises(records.SnapshotError) as failed:
        records.snapshot(first, query="select amount from ledger_rows where false")
    assert failed.value.code == "ledger_incomplete" and "1 条" in str(failed.value)


def test_posting_query_proves_the_whole_selection(database):
    from app import duckdb_engine
    with duckdb_engine.connect(config={"threads": 1}) as con:
        def accepts(sql):
            tree = records.check.check(con, sql, records.TABLES)
            return native.core.posting_query(tree.tree)
        assert accepts("select amount from ledger_rows where own_account='SYN' order by amount")
        assert accepts('select s."FLOW_NO",min(s.amount) from LEDGER_ROWS s group by s.flow_no')
        assert accepts("select count(*),max(fact_amount),min(balance) from ledger_rows")
        assert accepts("select 'summary',cast(currency as varchar) from ledger_rows")
        for sql in (
            "select * from ledger_rows",
            "select s.* from ledger_rows s",
            "select ledger_rows from ledger_rows",
            "select amount from ledger_rows amount",
            "select s from ledger_rows s",
            "select #2 from ledger_rows",
            "select amount from ledger_rows s(amount)",
            "select amount from ledger_rows where own_name is not null",
            "select amount from ledger_rows order by trade_no",
            "select max(amount) over (partition by peer_name) from ledger_rows",
            "select amount from ledger_rows where flow_no in (select flow_no from ledger_rows)",
            "with k as (select * from ledger_rows) select amount from k",
            "select a.amount from ledger_rows a join ledger_rows b using(flow_no)",
            "select flow_no from source_records",
        ):
            assert not accepts(sql), sql
        assert not native.core.posting_query("{}")
        assert not native.core.posting_query("invalid")


def test_payment_columns_on_the_registered_ledger_keep_every_support_and_guard(
        books, desktop, client, monkeypatch):
    from test_canvas_query import binding, call, register
    scope, _ = books
    first = scope["case_id"]
    assert account_identity.wait_idle(60)
    records.release(first)
    with monkeypatch.context() as reference:
        reference.setattr(native, "core", None)
        control = records.build(first)
    monkeypatch.setattr(records, "LARGE", 0)
    sql = """select source_id,record_no,flow_no,"time",amount,balance,currency,
        own_account,payer_account,payee_account,utc_time,fact_key,fact_amount,fact_currency,
        event_status,event_reason from ledger_rows order by flow_no"""
    selected, certify = [], native.core.posting_query

    def observe(tree):
        allowed = certify(tree)
        selected.append(allowed)
        return allowed

    monkeypatch.setattr(native.core, "posting_query", observe)
    try:
        grant = register(desktop, binding(client, scope))
        question = "select amount from ledger_rows where own_account is not null order by amount"
        text = call(desktop, grant, "query", sql=question)
        assert selected.count(True) >= 2
        assert text == records.query(control, question, leads_only=True, guard_totals=True).text
        narrow = records.snapshot(first, query=sql)
        assert narrow.scope == records._POSTINGS
        assert narrow.rows == {"ledger_rows": control.rows["ledger_rows"]}
        for statement in (sql, question, "select sum(amount) from ledger_rows",
                          "select source_id,record_no,flow_no,amount from ledger_rows order by 3"):
            def answer(snap):
                try:
                    return records.query(snap, statement, guard_totals=True)
                except records.QueryError as error:
                    assert error.code == "total"
                    return str(error)
            assert answer(narrow) == answer(control)
        for statement in ("select * from ledger_rows", "select summary from ledger_rows", "select * from accounts"):
            with pytest.raises(records.QueryError) as error:
                records.query(narrow, statement)
            assert error.value.code == "table"
        all_fields = records.snapshot(first, query="select * from ledger_rows")
        assert all_fields.scope == records._LEDGER
        assert records.query(all_fields, "select * from ledger_rows") == records.query(control, "select * from ledger_rows")
        assert records.snapshot(first, query=sql) is all_fields
        complete = records.snapshot(first)
        assert complete.scope == records._CASE and records.snapshot(first, query=sql) is complete
        assert narrow.closed
    finally:
        records.release(first)
        control.close()


def test_wide_canvas_pages_keep_labels_competition_and_physical_order(books, monkeypatch):
    from app.services import canvas_sums
    case = books[0]["case_id"]
    assert account_identity.wait_idle(60)
    tables = ("sided_rows", "payer_names", "payee_names", *canvas_sums.TABLES, *records.TABLES)

    def read():
        snap = records.build(case, store="file")
        try:
            return ({table: snap.connection.execute(f"select * from {table}").fetchall() for table in tables},
                    canvas_sums.edges(snap))
        finally:
            snap.close()

    with monkeypatch.context() as old:
        old.setattr(native, "core", None)
        control = read()
    assert control[0]["pending_members"] and len(control[0]["sided_rows"]) > 4
    observed, write = [], canvas_sums._sided_rows

    def pages(connection, stretches):
        observed.extend(stretches)
        return write(connection, stretches)

    monkeypatch.setattr(records, "STRETCH", 2)
    monkeypatch.setattr(canvas_sums, "_sided_rows", pages)
    assert read() == control
    assert len(observed) > 2 and all(a[1] + 1 == b[0] for a, b in zip(observed, observed[1:]))
