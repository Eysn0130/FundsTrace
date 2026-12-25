"""Read-only case database (app/services/case_database): snapshot, lock, statement check, results.

Synthetic transactions only. The adversarial statements are run twice: through the
statement check (refused before running), and directly on the locked snapshot
connection (refused by the lock alone), so each layer holds without the other.
"""
import decimal

import duckdb
import pytest

from app.services import case_database
from app.services.decisions import evidence_pair

ROWS = """交易时间,付款账号,收款账号,交易金额,余额,摘要,本方账号
2026-01-01 10:00:00,SYN-A,SYN-B,123.45,876.55,货款,SYN-A
2026-01-02 11:30:00,SYN-C,SYN-A,0.10,876.65,退款 6222000011112222,SYN-A
2026-01-03 09:15:00,SYN-A,SYN-D,1000000.01,,工资,SYN-A
"""
OTHER = """交易时间,付款账号,收款账号,交易金额,本方账号
2026-02-01 10:00:00,OTHER-X,OTHER-Y,9.99,OTHER-X
"""


def _import(client, make_case, text, name):
    from test_case_isolation import finished_import
    cid = make_case(name)
    response = client.post("/api/import/preview", files={"file": (f"{name}.csv", text.encode())})
    assert response.status_code == 200, response.text
    body = response.json()
    payload = {"import_id": body["import_id"], "mode": "A", "case_id": cid,
               "mapping": {**body["mapping"], "self_account": "本方账号"}}
    assert finished_import(client, payload)["stage"] == "done"
    return cid


@pytest.fixture
def cases(client, make_case):
    case_database.release()
    first = _import(client, make_case, ROWS, "syn-first")
    other = _import(client, make_case, OTHER, "syn-other")
    yield first, other
    case_database.release()


def test_snapshot_holds_only_the_case_with_exact_money_and_the_cited_source(cases, database):
    first, _ = cases
    snap = case_database.build(first)
    try:
        rows = snap.connection.execute(
            "select flow_no,source_id,record_no,amount,balance,way,own_account,payee_account,summary "
            "from ledger_rows order by flow_no").fetchall()
        assert [r[3] for r in rows] == [decimal.Decimal("123.45"), decimal.Decimal("0.10"), decimal.Decimal("1000000.01")]
        assert rows[2][4] is None  # unknown balance stays unknown
        assert [r[5] for r in rows] == ["出", "入", "出"]
        assert all(r[6] == "SYN-A" for r in rows)
        assert "OTHER" not in str(rows)
        # The same original record the review evidence tools cite, flow by flow.
        cited = evidence_pair._sources(first, [r[0] for r in rows])
        assert {r[0]: (r[1], r[2]) for r in rows} == {k: v[:2] for k, v in cited.items()}
        assert snap.rows == {"ledger_rows": 3, "accounts": 1, "pairs_known": 0,
                             "source_records": 3, "pending_members": 0}
        account = snap.connection.execute("select account,records,main_mark from accounts").fetchall()
        assert account == [("SYN-A", 3, "auto")]
        assert "case_id" not in case_database.schema_text(snap)
    finally:
        snap.close()


LOCKED = [
    "select * from read_csv('{path}')",
    "select * from glob('{dir}/*')",
    "attach '{dir}/other.duckdb' as other",
    "copy ledger_rows to '{dir}/out.csv'",
    "install httpfs",
    "load httpfs",
    "set enable_external_access=true",
    "set lock_configuration=false",
    "set memory_limit='64GB'",
    "set threads=8",
    "select * from secret_frame",
    "export database '{dir}/dump'",
]


@pytest.mark.parametrize("statement", LOCKED)
def test_the_lock_alone_refuses_outside_reads_and_setting_changes(cases, tmp_path, statement):
    import pandas as pd
    secret_frame = pd.DataFrame({"x": ["outside"]})  # noqa: F841 - a replacement scan would find it by name
    (tmp_path / "plain.csv").write_text("a\n1\n")
    snap = case_database.build(cases[0])
    try:
        with pytest.raises(duckdb.Error):
            snap.connection.execute(statement.format(path=tmp_path / "plain.csv", dir=tmp_path)).fetchall()
        assert snap.connection.execute("select current_setting('threads')").fetchone()[0] == 1
        assert not (tmp_path / "out.csv").exists() and not (tmp_path / "dump").exists()
    finally:
        snap.close()


REFUSED = [
    ("select 1; select 2", "statements"),
    ("select * from ledger_rows -- x\n; select 1", "statements"),
    ("/* a */ select 1; /* b */ copy ledger_rows to 'out.csv'", "not_select"),
    ("insert into ledger_rows (source_id) values ('x')", "not_select"),
    ("pragma version", "not_select"),
    ("attach 'x.duckdb' as y", "not_select"),
    ("select * from read_csv('/etc/passwd')", "node"),
    ("select * from 'plain.csv'", "table"),
    ("select * from glob('*')", "node"),
    ("select getenv('HOME')", "function"),
    ("select current_setting('threads')", "function"),
    ("select getvariable('x')", "function"),
    ("select * from memory.main.ledger_rows", "qualified"),
    ("select * from main.ledger_rows", "qualified"),
    ("select * from information_schema.tables", "qualified"),
    ("select * from duckdb_columns", "table"),
    ("select * from duckdb_settings()", "node"),
    ("select * from query_table('ledger_rows')", "node"),
    ("with duckdb_columns as (select 1) select * from duckdb_columns", "cte_name"),
    ("with recursive r(n) as (select 1 union all select n+1 from r) select * from r", "node"),
    ("select * from ledger_rows using sample 10%", "sample"),
    ("select now()", "function"),
    ("select random()", "function"),
    ("select list_transform([1], x -> x + 1)", "function"),
    ("select $1", "expression"),
    ("select main.lower(summary) from ledger_rows", "function"),
    ("", "empty"),
    ("select " + "1+" * 5000 + "1", "too_long"),
]


@pytest.mark.parametrize("statement,code", REFUSED)
def test_the_statement_check_refuses_before_running(cases, statement, code):
    snap = case_database.snapshot(cases[0])
    with pytest.raises(case_database.QueryError) as refused:
        case_database.query(snap, statement)
    assert refused.value.code == code


ENDLESS = ("select count(*) from ledger_rows a, ledger_rows b, ledger_rows c, ledger_rows d, ledger_rows e, "
           "ledger_rows f, ledger_rows g, ledger_rows h, ledger_rows i, ledger_rows j, ledger_rows k, "
           "ledger_rows l, ledger_rows m, ledger_rows n, ledger_rows o, ledger_rows p, ledger_rows q, "
           "ledger_rows r, ledger_rows s, ledger_rows t, ledger_rows u where a.summary || b.summary <> 'x'")


@pytest.mark.parametrize("order", ["", " order by 1"])
def test_a_cartesian_product_is_interrupted_by_the_timeout(cases, order):
    import time
    snap = case_database.snapshot(cases[0])
    began = time.monotonic()
    with pytest.raises(case_database.QueryError) as stopped:
        case_database.query(snap, ENDLESS + order, timeout=0.5)
    assert stopped.value.code == "timeout"
    # At the limit, not whenever the statement would have ended, and nobody else is kept waiting.
    assert time.monotonic() - began < 5 and snap.lock.acquire(timeout=1)
    snap.lock.release()
    # The snapshot still answers afterwards.
    assert case_database.query(snap, "select count(*) from ledger_rows").total == 1


def test_results_are_keyed_fixed_order_bounded_and_replayable(cases):
    snap = case_database.snapshot(cases[0])
    first = case_database.query(snap, "select source_id,record_no,amount,summary from ledger_rows")
    again = case_database.query(snap, "select source_id,record_no,amount,summary from ledger_rows")
    assert first.text == again.text and first.digest == again.digest
    lines = first.text.splitlines()
    assert lines[1].startswith("[") and "123.45" in first.text and "1000000.01" in first.text
    assert lines[-1] == "共 3 行，已列 3 行。" and not first.clue
    assert first.tables == ("ledger_rows",)
    # Without record numbers: a clue only.
    clue = case_database.query(snap, "select own_account,sum(amount) from ledger_rows group by all")
    assert clue.clue and "只作线索" in clue.text and "1000123.56" in clue.text
    # Bounded: rows, characters and each cell.
    many = case_database.query(snap, "select a.source_id,a.record_no,b.summary from ledger_rows a, ledger_rows b",
                               row_limit=4, char_limit=10_000, cell_limit=8)
    assert many.total == 9 and many.listed == 4 and many.text.endswith("共 9 行，已列 4 行。")
    short = case_database.query(snap, "select * from ledger_rows", char_limit=200)
    assert short.listed < 3 and short.text.splitlines()[-1].startswith("共 3 行")


def test_the_snapshot_is_reused_within_a_revision_and_rebuilt_after_a_change(cases, client):
    from app import analysis_snapshot
    first = case_database.snapshot(cases[0])
    assert case_database.snapshot(cases[0]) is first
    analysis_snapshot.invalidate(cases[0])
    second = case_database.snapshot(cases[0])
    assert second is not first and first.closed and second.revision != first.revision
    with pytest.raises(case_database.QueryError) as closed:
        case_database.query(first, "select 1")
    assert closed.value.code == "snapshot_closed"


def test_a_file_snapshot_lives_in_the_data_folder_until_closed_and_orphans_are_swept(cases, database):
    snap = case_database.build(cases[0], store="file")
    assert snap.path.parent == database.DATA_DIR / "case-query" and snap.path.exists()
    assert case_database.query(snap, "select count(*) from ledger_rows").text.startswith("count_star()")
    snap.close()
    assert not snap.path.exists()
    orphan = database.DATA_DIR / "case-query" / ("0" * 32 + ".duckdb")
    orphan.write_bytes(b"synthetic")
    case_database.sweep_orphans()
    assert not orphan.exists()


def test_no_copy_of_a_case_outlives_the_case_or_the_program(cases, client, database, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    folder = database.DATA_DIR / "case-query"
    monkeypatch.setattr(case_database, "LARGE", 0)
    kept, gone = (case_database.snapshot(case) for case in reversed(cases))
    assert gone.path.exists() and kept.path.exists()
    assert client.delete(f"/api/cases/{cases[0]}").status_code == 200
    assert gone.closed and [one.name for one in folder.iterdir()] == [kept.path.name]
    case_database.release()
    left, other = "0" * 32, folder / "notes.duckdb"
    for name in (left + ".duckdb", left + ".duckdb.wal", other.name):
        (folder / name).write_bytes(b"synthetic")
    for name in (left + ".duckdb.tmp", left + ".parts"):
        (folder / name).mkdir()
        (folder / name / "part").write_bytes(b"synthetic")
    try:
        with TestClient(app):
            assert [*folder.iterdir()] == [other]
            opened = case_database.snapshot(cases[1])
            assert opened.path.exists()
        assert opened.closed and not opened.path.exists()
    finally:
        other.unlink()


def test_a_file_the_system_holds_on_to_stops_neither_a_deletion_nor_a_start(cases, client, database, monkeypatch):
    from pathlib import Path
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setattr(case_database, "LARGE", 0)
    snap = case_database.snapshot(cases[0])
    unlink = Path.unlink

    def held(path, missing_ok=False):
        if path.parent.name == "case-query":
            raise PermissionError(32, "in use")
        return unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as windows:
        windows.setattr(Path, "unlink", held)
        assert client.delete(f"/api/cases/{cases[0]}").status_code == 200
        with TestClient(app):
            assert snap.closed and snap.path.exists()
    case_database.sweep_orphans()
    assert not snap.path.exists()


def test_a_second_program_on_the_same_folder_removes_nothing_the_first_reads(cases, database, monkeypatch):
    import os
    import subprocess
    import sys
    monkeypatch.setattr(case_database, "LARGE", 0)
    snap = case_database.snapshot(cases[0])
    second = subprocess.run([sys.executable, "-c", "from fastapi.testclient import TestClient\nfrom app.main import app\nwith TestClient(app): print('started')"],
                            env={**os.environ, "FUND_DATA_DIR": str(database.DATA_DIR)}, capture_output=True, text=True, timeout=120)
    assert second.returncode and "started" not in second.stdout and "lock" in second.stderr.lower()
    assert snap.path.exists() and case_database.query(snap, "select count(*) from ledger_rows").text


def test_neither_a_withdrawn_import_nor_a_restored_package_is_read_from_an_earlier_copy(cases, client, database, monkeypatch):
    monkeypatch.setattr(case_database, "LARGE", 0)
    case = cases[0]

    def flows(case_id):
        snap = case_database.snapshot(case_id)
        return snap, {row[0] for row in snap.connection.execute("select flow_no from ledger_rows").fetchall()}

    first, before = flows(case)
    package = client.get(f"/api/cases/{case}/export")
    [batch] = client.get("/api/batches", params={"case_id": case}).json()
    assert len(before) == 3 and client.delete(f"/api/batches/{batch['id']}", params={"case_id": case}).status_code == 200
    second, after = flows(case)
    assert first.closed and not first.path.exists() and second.revision != first.revision and after == set()
    known = {row["id"] for row in database.q_raw("select id from cases")}
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [new] = {row["id"] for row in database.q_raw("select id from cases")} - known
    third, back = flows(new)
    assert third is not second and third.case_id == new and len(back) == 3
    assert back == {row["id"] for row in database.q_raw("select id from flows where case_id=?", [new])}
    client.delete(f"/api/cases/{new}")


def test_reading_the_clocks_ends_at_the_time_limit_and_when_the_case_is_closed(cases, monkeypatch):
    import threading
    import time
    sql = "select flow_no,source_time,time_precision from source_records order by 1"
    expected = case_database.query(case_database.snapshot(cases[0]), sql).text
    case_database.release()
    monkeypatch.setattr(case_database, "LARGE", 0)
    snap, real, reading = case_database.snapshot(cases[0]), case_database._source_record, threading.Event()

    def slow(row, documents):
        reading.set()
        time.sleep(0.4)
        return real(row, documents)
    with monkeypatch.context() as patch:
        patch.setattr(case_database, "_source_record", slow)
        with pytest.raises(case_database.QueryError) as late:
            case_database.query(snap, sql, timeout=0.2)
        assert late.value.code == "timeout" and snap.unread
        reading.clear()
        closer = threading.Thread(target=lambda: (reading.wait(20), case_database.release(cases[0])))
        closer.start()
        with pytest.raises(case_database.QueryError) as closed:
            case_database.query(snap, sql)
        closer.join(20)
        assert closed.value.code == "snapshot_closed" and snap.closed and not snap.path.exists()
    # Begun, stopped and begun again, it reads the same.
    assert case_database.query(case_database.snapshot(cases[0]), sql).text == expected


def test_a_limit_that_falls_between_two_statements_still_ends_the_read(cases):
    import time
    snap = case_database.snapshot(cases[0])
    slow = "select count(*) from range(100000000) a, range(1000) b where (a.range*b.range)%7=3"
    began = time.monotonic()
    with pytest.raises(case_database.QueryError) as late:
        with case_database.checked_read(snap, "select flow_no from ledger_rows", timeout=0.2):
            time.sleep(0.35)
            snap.connection.execute(slow).fetchall()
    assert late.value.code == "timeout" and time.monotonic() - began < 10
    # The next read has its own limit and is not reached by the last one's.
    for _ in range(20):
        with case_database.checked_read(snap, "select flow_no from ledger_rows", timeout=30):
            assert snap.connection.execute("select count(*) from ledger_rows").fetchone()[0] == 3


def test_a_copy_finished_late_neither_closes_a_newer_one_nor_outlives_its_case(cases, client, database, monkeypatch):
    from app import analysis_snapshot
    monkeypatch.setattr(case_database, "LARGE", 0)
    case, build, newer = cases[0], case_database.build, []

    def overtaken(case_id, **given):
        old = build(case_id, **given)
        monkeypatch.setattr(case_database, "build", build)
        with database.transaction():
            analysis_snapshot.invalidate(case_id)
        newer.extend([case_database.snapshot(case_id), old])
        return old
    monkeypatch.setattr(case_database, "build", overtaken)
    assert case_database.snapshot(case) is newer[0] and not newer[0].closed
    assert newer[1].closed and not newer[1].path.exists() and newer[0].revision != newer[1].revision
    case_database.release(case)

    revision, calls = analysis_snapshot.revision, []

    def deleted(case_id, *given):
        found = revision(case_id, *given)
        calls.append(case_id)
        if len(calls) == 2:
            monkeypatch.setattr(analysis_snapshot, "revision", revision)
            assert client.delete(f"/api/cases/{case}").status_code == 200
        return found
    monkeypatch.setattr(analysis_snapshot, "revision", deleted)
    with pytest.raises(Exception) as gone:
        case_database.snapshot(case)
    assert gone.value.status_code == 404
    assert not [key for key in case_database._cache if key[0] == case] and not [*(database.DATA_DIR / "case-query").iterdir()]


def test_closing_a_case_ends_the_query_that_reads_it(cases):
    import threading
    import time
    snap, ended = case_database.snapshot(cases[0]), []

    def ask():
        try:
            case_database.query(snap, ENDLESS, timeout=60)
        except case_database.QueryError as error:
            ended.append(error.code)
    reader = threading.Thread(target=ask)
    reader.start()
    while not snap.lock.locked():
        time.sleep(0.01)
    time.sleep(0.3)
    began = time.monotonic()
    case_database.release(cases[0])
    assert time.monotonic() - began < 5 and snap.closed
    reader.join(5)
    assert ended == ["snapshot_closed"]


@pytest.mark.parametrize("sql", [
    "select flow_no,amount,summary from ledger_rows",
    "select flow_no,amount from ledger_rows order by amount desc,flow_no",
    "select currency,count(*),sum(amount) from ledger_rows group by currency",
    "select 'it''s; drop table ledger_rows; --' note, $$a'b$$ other, '中文' word from ledger_rows limit 1",
    "with chosen as (select * from ledger_rows where amount > 1) select count(*) n from chosen",
    "select flow_no from ledger_rows union all select flow_no from ledger_rows",
])
def test_the_checked_tree_is_what_runs(cases, sql):
    """The same rows, names and order as when the engine's own table function runs the tree."""
    from app.services import case_database_check
    snap = case_database.snapshot(cases[0])
    checked = case_database_check.check(snap.connection, sql, case_database.TABLES, snap.reserved)
    expected = snap.connection.execute("select * from json_execute_serialized_sql(?)" + ("" if checked.ordered else " order by all"), [checked.tree])
    names, rows = [column[0] for column in expected.description], expected.fetchall()
    result = case_database.query(snap, sql)
    assert (list(result.columns), list(result.rows)) == (names, rows) and rows
    assert case_database.query(snap, "select count(*) from ledger_rows").text


@pytest.mark.parametrize("written", [
    "select * from duckdb_settings()", "select getenv('HOME') from ledger_rows", "select 1; drop table ledger_rows",
    "drop table ledger_rows", "select flow_no from ledger_rows) t order by all; drop table ledger_rows; --",
    "select count(*) from ledger_rows where false"])
@pytest.mark.parametrize("order", ["", " order by 1"])
def test_a_text_that_does_not_read_back_as_the_checked_tree_never_runs(cases, written, order):
    snap = case_database.snapshot(cases[0])
    real, ran = snap.connection, []

    class Miswriting:
        def __getattr__(self, name):
            return getattr(real, name)

        def execute(self, sql, *args):
            if "json_deserialize_sql" in sql:
                return real.execute("select ?", [written])
            ran.append(sql)
            return real.execute(sql, *args)

    snap.connection = Miswriting()
    try:
        with pytest.raises(case_database.QueryError) as refused:
            case_database.query(snap, "select count(*) from ledger_rows" + order)
    finally:
        snap.connection = real
    assert refused.value.code == "rewrite" and {sql.split("(")[0] for sql in ran} == {"select json_serialize_sql"}
    assert case_database.query(snap, "select count(*) from ledger_rows").rows == ((3,),)


@pytest.mark.parametrize("order", ["", " order by 2"])
def test_columns_of_one_name_are_refused(cases, order):
    snap = case_database.snapshot(cases[0])
    head = "select l.source_id,l.record_no,999 {},'x' other from source_records l"
    with pytest.raises(case_database.QueryError) as refused:
        case_database.query(snap, head.format("RECORD_NO") + order)
    assert refused.value.code == "columns" and "record_no" in str(refused.value)
    assert case_database.query(snap, head.format("made_up") + order).total == 3


@pytest.mark.parametrize("name", ["chosen_flows", "incoming"])
def test_a_subquery_cannot_take_the_name_of_what_the_program_registers(cases, name):
    with pytest.raises(case_database.QueryError) as refused:
        case_database.query(case_database.snapshot(cases[0]), f"with {name} as (select 1 a) select a from {name}")
    assert refused.value.code == "cte_name"


def test_a_pattern_with_an_escape_runs(cases):
    snap = case_database.snapshot(cases[0])
    found = case_database.query(snap, r"select count(*) from ledger_rows where 'a_b' like 'a\_b' escape '\' and 'axb' not like 'a\_b' escape '\'")
    assert found.rows == ((3,),)


@pytest.mark.parametrize("terms", [300, 900])
def test_a_statement_nested_too_deep_is_refused_as_such(cases, terms):
    snap = case_database.snapshot(cases[0])
    with pytest.raises(case_database.QueryError) as refused:
        case_database.query(snap, "select " + "+".join(["1"] * terms) + " total from ledger_rows")
    assert refused.value.code == "too_deep"
    assert case_database.query(snap, "select count(*) from ledger_rows").rows == ((3,),)


def test_a_selection_nested_too_deep_is_refused_as_such(cases):
    from app.services import case_database_drill
    snap = case_database.snapshot(cases[0])
    deep = "select flow_no from ledger_rows where " + "not (" * 300 + "amount > 0" + ")" * 300
    with pytest.raises(case_database.QueryError) as refused:
        with case_database.checked_read(snap, deep) as checked, case_database_drill._chosen(snap.connection, checked):
            pass
    assert refused.value.code == "too_deep"


def test_many_small_sources_and_a_large_one_are_written_in_one_order(cases, monkeypatch):
    def rows():
        snap = case_database.build(cases[0])
        try:
            return [snap.connection.execute(f"select * from {table}").fetchall() for table in ("ledger_rows", "source_records")]
        finally:
            snap.close()
    whole = rows()
    monkeypatch.setattr(case_database, "STRETCH", 2)
    assert rows() == whole
    assert case_database._together([("a", 1), ("b", 1), ("c", 5), ("d", 1), ("e", 1), ("f", 1)]) == [["a", "b"], ["c"], ["d", "e"], ["f"]]


def test_the_local_record_holds_no_statement_or_value(cases, database):
    snap = case_database.snapshot(cases[0])
    result = case_database.query(snap, "select * from ledger_rows where summary like '%6222000011112222%'")
    case_database.record(cases[0], digest_text=result.digest, tables=result.tables, rows=result.total, outcome="ok")
    text = (database.DATA_DIR / "logs" / "case-query.jsonl").read_text(encoding="utf-8")
    assert result.digest in text and '"rows": 1' in text
    assert "6222000011112222" not in text and "summary" not in text and "SYN-" not in text


def test_a_limit_without_order_reads_the_same_rows_from_every_snapshot_of_a_revision(cases):
    # Single thread over a static snapshot: an unordered LIMIT is stable (an engine behavior,
    # held here), and the rows it returns are then put in a fixed order.
    statement = "select source_id,record_no,amount from ledger_rows limit 2"
    texts = set()
    for store in ("memory", "file", "memory"):
        snap = case_database.build(cases[0], store=store)
        try:
            texts.add(case_database.query(snap, statement).text)
        finally:
            snap.close()
    assert len(texts) == 1


def test_every_table_of_a_snapshot_is_written_in_its_own_key_order(client, make_case):
    # A statement naming no order reads the rows as written. The plan that loads the snapshot may
    # change with an engine setting or its threads; what the Agent reads must not.
    case_database.release()
    lines = [f"2026-01-{1 + n % 28:02d} 10:{n % 60:02d}:00,SYN-{n % 7},SYN-P{n % 11},{n}.10,,第{n}笔,SYN-{n % 7}" for n in range(1, 241)]
    cid = _import(client, make_case, ROWS.splitlines()[0] + "\n" + "\n".join(lines) + "\n", "syn-order")
    held = []
    for store in ("memory", "file"):
        snap = case_database.build(cid, store=store)
        try:
            held.append({table: snap.connection.execute(f"select * from {table}").fetchall() for table in case_database.TABLES})
            assert snap.connection.execute("select flow_no from ledger_rows").fetchall() == sorted(
                snap.connection.execute("select flow_no from ledger_rows").fetchall())
        finally:
            snap.close()
    assert held[0] == held[1]
    assert len(held[0]["ledger_rows"]) == 240
    assert [row[:2] for row in held[0]["source_records"]] == sorted(row[:2] for row in held[0]["source_records"])
    assert [row[0] for row in held[0]["accounts"]] == sorted(f"SYN-{n}" for n in range(7))


def test_a_two_ledger_fold_is_listed_with_its_rule_and_who_decided(client, database, make_case, flow_row):
    from test_import_main_mirror_integration import seed_tracked_source
    case_database.release()
    cid, _, ids = seed_tracked_source(client, database, make_case, flow_row, ["SYN-A", "SYN-B"])
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])[0]["n"] == 1
    snap = case_database.build(cid)
    try:
        pairs = snap.connection.execute("select flow_no,kept_flow_no,kind,basis,decided_by from pairs_known").fetchall()
        assert len(pairs) == 1
        flow, kept, kind, basis, decided_by = pairs[0]
        assert {flow, kept} == set(ids) and kind == "两侧账本同笔" and basis == "120s" and decided_by == "rule"
        assert snap.rows["ledger_rows"] == 2
    finally:
        snap.close()


def _pairs(case_id, kind):
    snap = case_database.build(case_id)
    try:
        return snap.connection.execute("select flow_no,kept_flow_no,basis,decided_by from pairs_known where kind=? "
                                       "order by flow_no", [kind]).fetchall()
    finally:
        snap.close()


def test_a_user_named_two_ledger_pair_is_listed_with_its_decision(client, database, make_case):
    from test_mirror_pair_naming import all_conflicting, name_pair
    case_database.release()
    cid, graph = all_conflicting(client, make_case)
    group, = graph["mirror_pending"]
    trades = {item["trade_no"]: int(item["id"]) for item in client.get(
        f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]}
    answered = name_pair(client, cid, group, trades["SYN-P2"], trades["SYN-Q1"], "same")
    assert answered.status_code == 200, answered.text
    decision, = database.q_raw("select decision_id from mirror_decisions where case_id=?", [cid])
    listed = _pairs(cid, "两侧账本同笔")
    assert len(listed) == 1
    flow, kept, basis, decided_by = listed[0]
    assert {flow, kept} == {trades["SYN-P2"], trades["SYN-Q1"]}
    assert (basis, decided_by) == (decision["decision_id"], "user")


def test_a_user_same_side_answer_is_listed_with_its_decision(client, database, make_case):
    from test_same_side_pending import A2, C2, REVIEW_FILES, _decide, _numbered, _upload
    case_database.release()
    cid = make_case()
    for name in ("A.csv", "B.csv", "C.csv"):
        _upload(client, cid, name, _numbered(REVIEW_FILES[name]))
    assert _decide(client, cid, [A2[0], C2[0]], "same").status_code == 200
    decision, = database.q_raw("select decision_id from same_side_decisions where case_id=?", [cid])
    listed = _pairs(cid, "同侧重复")
    assert len(listed) == 1 and listed[0][2:] == (decision["decision_id"], "user")


def test_a_settlement_notice_pair_is_listed_with_who_decided_unrecorded(client, make_case, monkeypatch):
    from test_trial_pair_decision import create_scope, note, submit
    case_database.release()
    case, request, _, _, _ = create_scope(client, make_case, monkeypatch, note())
    assert submit(client, case, request)["receipt"]["status"] == "accepted"
    listed = _pairs(case, "清算说明同笔")
    assert len(listed) == 2
    assert {row[3] for row in listed} == {"unrecorded"} and all(row[2] for row in listed)


@pytest.mark.parametrize("statement", ["select age(\"time\") from ledger_rows",
                                       "select list_aggr([1, 2], 'sum')"])
def test_functions_that_read_the_clock_or_call_by_name_are_refused(cases, statement):
    snap = case_database.snapshot(cases[0])
    with pytest.raises(case_database.QueryError) as refused:
        case_database.query(snap, statement)
    assert refused.value.code == "function"


def test_a_standing_flow_without_its_original_record_fails_the_build_instead_of_dropping(cases, database, flow_row):
    from test_cases import insert_flow
    insert_flow(database, cases[0], flow_row, trade_no="SYN-NO-SOURCE")
    from app import analysis_snapshot
    analysis_snapshot.invalidate(cases[0])
    with pytest.raises(case_database.SnapshotError) as failed:
        case_database.build(cases[0])
    assert failed.value.code == "ledger_incomplete" and "1 条" in str(failed.value)


def test_a_wrong_column_returns_the_engine_words_to_correct_the_statement(cases):
    snap = case_database.snapshot(cases[0])
    with pytest.raises(case_database.QueryError) as failed:
        case_database.query(snap, "select no_such_column from ledger_rows")
    assert failed.value.code == "failed" and "no_such_column" in str(failed.value)


@pytest.mark.parametrize("error", [duckdb.IOException, duckdb.PermissionException])
def test_a_file_error_never_passes_on_the_engine_words(cases, error):
    snap = case_database.build(cases[0])
    real = snap.connection

    class Spilling:
        def __getattr__(self, name):
            return getattr(real, name)

        def execute(self, sql, *args):
            if "json_deserialize_sql" in sql:
                raise error('Could not write file "/Users/synthetic-person/spill/tmp.block"')
            return real.execute(sql, *args)

    snap.connection = Spilling()
    try:
        with pytest.raises(case_database.QueryError) as failed:
            case_database.query(snap, "select * from ledger_rows")
        assert failed.value.code == "io" and "synthetic-person" not in str(failed.value)
    finally:
        snap.connection = real
        snap.close()
