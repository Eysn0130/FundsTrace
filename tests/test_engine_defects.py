"""DuckDB 2.0.1 bounds a left join whose right side cannot match at no rows (app/duckdb_engine.py).

The expected values are counted from the rows each test writes, never read back from the engine.
"""
from pathlib import Path
import re
import subprocess

import duckdb
import pytest

from app import duckdb_engine

ROOT = Path(__file__).resolve().parents[1]
ROWS = 500
# 500 movements in 5 groups, the lowest amount 0: each group sums above 1000, all of them to 124750.
MOVEMENTS = f"""create table movements as select i id, i % 5 g, i::decimal(18,2) amount from range({ROWS}) t(i)"""
# No endpoint has the role asked for: the lookup is empty, or it holds 300 rows of another role.
LOOKUPS = {
    "empty": "create table endpoints(flow_id bigint,role varchar,entity varchar)",
    "other role": "create table endpoints as select i::bigint flow_id,'self' role,'SYN-'||i entity from range(300) t(i)",
}
JOINED = """(select m.*,coalesce(e.entity,'') entity from movements m
    left join endpoints e on e.flow_id=m.id and e.role='counter')"""
STATEMENTS = {
    "limit": (f"select id from {JOINED} limit 7", 7),
    "ordered limit": (f"select id from {JOINED} order by id desc limit 7", 7),
    "limit inside": (f"select id from (select * from {JOINED} limit 7)", 7),
    "having": (f"select g from {JOINED} group by g,entity having sum(amount)>0", 5),
    "counted having": (f"select g from {JOINED} group by g,entity having sum(case when amount>=0 then 1 else 0 end)=100", 5),
    "filter over the sum": (f"select * from (select g,sum(amount) total,min(entity) from {JOINED} group by g) where total>=1000", 5),
    "judged sum": (f"select 1 from (select case when sum(amount)>0 then 'in' else 'none' end word,min(entity) from {JOINED}) where word='in'", 1),
    "sum joined": (f"""select * from (select g,sum(amount) total,min(entity) from {JOINED} group by g) s
        join (select 1000 floor union all select 200000) f on s.total>f.floor""", 5),
    "not exists": (f"select id from movements where not exists (select 1 from {JOINED} j where j.id+0>400 and j.entity='')", 0),
}


def _wrong(connection, lookup):
    connection.execute(MOVEMENTS)
    connection.execute(LOOKUPS[lookup])
    found = {}
    for name, (sql, expected) in STATEMENTS.items():
        rows = len(connection.execute(sql).fetchall())
        if rows != expected:
            found[name] = rows, expected
    return found


@pytest.mark.parametrize("lookup", LOOKUPS)
def test_limits_and_judged_sums_hold_over_a_lookup_without_a_match(lookup):
    with duckdb_engine.connect() as connection:
        assert _wrong(connection, lookup) == {}


@pytest.mark.parametrize("lookup", LOOKUPS)
def test_the_engine_still_needs_the_switch(lookup):
    """Fails with the first engine that counts these right by itself: DISABLED_OPTIMIZERS can then go."""
    right = {"empty": {"ordered limit"}, "other role": {"ordered limit", "not exists"}}[lookup]
    with duckdb.connect() as connection:
        assert set(_wrong(connection, lookup)) == set(STATEMENTS) - right


def _policy(connection):
    return set(connection.execute("select current_setting('disabled_optimizers')").fetchone()[0].split(","))


def test_every_connection_to_the_case_library_keeps_the_switch(database):
    kept = set(duckdb_engine.DISABLED_OPTIMIZERS)
    with database._lock:
        shared = database.con()
        assert kept <= _policy(shared) and kept <= _policy(shared.cursor())
        with database.import_transaction() as writing:
            assert kept | {"join_order", "build_side_probe_side"} <= _policy(writing)
        assert _policy(shared) == kept
        # A connection that asks for other passes is refused, so it cannot bring the defect back.
        with pytest.raises(duckdb.Error):
            duckdb.connect(str(database.DB_PATH), config={"storage_compatibility_version": "v1.5.0", "temp_directory": ""})
    with database.read_snapshot() as active:
        assert active and kept <= _policy(database._read_state.connection)
    with database._lock:
        database._con.close()
        database._con = None
        assert kept <= _policy(database.con())


def test_the_agent_snapshot_keeps_the_switch(database, make_case):
    from app.services import case_database
    cid = make_case("SYN engine switch")
    for store in ("memory", "file"):
        snapshot = case_database.build(cid, store=store)
        try:
            assert set(duckdb_engine.DISABLED_OPTIMIZERS) <= _policy(snapshot.connection)
        finally:
            snapshot.close()


VIEWS = ("flows", "source_effective_flows", "source_visible_flows", "ledger_key_flows", "effective_flows",
         "effective_visible_flows")


def test_money_views_of_a_case_with_no_lookups_answer_by_the_rows_asked_for(database, make_case):
    """40 payments of 0 to 39: nothing names an entity, a card, a mirror or a main account of theirs."""
    cid = make_case("SYN empty lookups")
    database.x("""insert into flows(case_id,trade_time,payer_account,payee_account,self_account,amount,currency)
        select ?,timestamp '2026-01-01 09:00:00'+interval (i) minute,'SYN-A','SYN-B'||(i%4),'SYN-A',i,'CNY'
        from range(40) t(i)""", [cid])
    for view in (*VIEWS, f"case_effective_flows({cid})", f"case_source_effective_flows({cid})"):
        def count(tail, columns="*"):
            return len(database.q_raw(f"select {columns} from {view} where case_id=? {tail}", [cid]))
        assert (count(""), count("limit 1"), count("limit 7"), count("order by id limit 7")) == (40, 1, 7, 7), view
        # Each payee holds ten payments; the four totals are 180, 190, 200 and 210.
        assert count("group by payee_account having sum(amount)>0", "payee_account") == 4, view
        assert count("group by payee_account having sum(amount)>=200", "payee_account") == 2, view
        assert count("group by payee_account having sum(case when amount>=0 then 1 else 0 end)=10", "payee_account") == 4, view


# Every way to a connection of the module's own, in Python files and in the Python that scripts and
# tests hold as text. A test may still replace ``database.duckdb.connect``.
OPENERS = re.compile(r"\bduckdb\s*\.\s*(?:connect|sql|query|execute|cursor|default_connection|table|view|values|df|arrow"
                     r"|DuckDBPyConnection|from_\w+|read_\w+)\s*(?P<call>\()"
                     r"|(?<![.\w])duckdb\s*\.\s*connect\b"
                     r"|\bfrom\s+duckdb\s+import\b|\bimport\b[^\n;]*\bduckdb\s+as\b"
                     r"|\b(?:__import__|import_module)\s*\(\s*['\"]duckdb['\"]")
SUFFIXES = {".py", ".ps1", ".cjs", ".mjs", ".js", ".yml", ".sh"}
# The fixture generator reads whole parquet files, without a join, a limit or a sum, and its bytes are pinned by
# scripts/upgrade_baseline.py: any other use of the engine there changes that digest first.
OWNERS = {"app/duckdb_engine.py", "tests/test_engine_defects.py", "scripts/windows_import_fixtures.py"}


def _arguments(text, opening):
    depth = 0
    for at in range(opening, len(text)):
        depth += (text[at] in "([{") - (text[at] in ")]}")
        if not depth:
            return text[opening:at + 1]
    return text[opening:]


def _openings(text):
    for found in OPENERS.finditer(text):
        call = _arguments(text, found.start("call")).replace('"', "'") if found["call"] else ""
        # A script that must not import the application names the switch itself.
        if not all(f"'{name}'" in call for name in ("disabled_optimizers", *duckdb_engine.DISABLED_OPTIMIZERS)):
            yield text.count("\n", 0, found.start()) + 1


def test_no_connection_is_opened_around_the_switch():
    tracked = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, check=True,
                             capture_output=True, text=True).stdout.splitlines()
    scanned = [name for name in tracked if Path(name).suffix in SUFFIXES and name not in OWNERS and (ROOT / name).is_file()]
    assert {"app/db.py", "app/services/case_database.py", "scripts/test-windows-installer.ps1"} <= set(scanned)
    texts = {name: (ROOT / name).read_text(encoding="utf-8", errors="replace") for name in scanned}
    assert [f"{name}:{line}" for name, text in texts.items() for line in _openings(text)] == []
    # The list is one for all connections of an instance, and ``reset`` empties it.
    assert [name for name, text in texts.items() if name.startswith("app/")
            and re.search(r"\b(?:set|reset)\s+(?:\w+\s+)?disabled_optimizers\b", text, re.I)] == ["app/db.py"]


@pytest.mark.parametrize("text,lines", [
    ("import duckdb\ncon = duckdb.connect(path, read_only=True)", [2]),
    ("rows = db.duckdb.sql('select 1')", [1]),
    ("from duckdb import connect", [1]),
    ("import duckdb as engine", [1]),
    ("import json, duckdb as engine", [1]),
    ("open_ = duckdb.connect\ncon = open_(path)", [1]),
    ("engine = __import__('duckdb')", [1]),
    ("rows = duckdb.values([1])", [1]),
    ("duckdb.connect(path, config={'disabled_optimizers': 'statistics_propagation'})", []),
    ("duckdb.connect(path, config={'disabled_optimizers': 'join_order'})", [1]),
    ("a = duckdb.connect(path)\nb = duckdb.connect(config={'disabled_optimizers': 'statistics_propagation'})", [1]),
    ("connection = duckdb_engine.connect(path)\nexcept duckdb.Error:", []),
    ("connect = database.duckdb.connect", []),
])
def test_the_scan_sees_each_way_around_the_switch(text, lines):
    assert list(_openings(text)) == lines
