"""The details of a few rows are read without holding those of a whole case in memory (release blocker of 2026-12-26: a
case of 1.56 million rows, 4.6 GB of details, did not open at a limit of 4 GB)."""
from contextlib import nullcontext

import duckdb
import pytest

from app import db, same_side_pairs
from test_balances_close import before, row, table
from test_posting_prints import load

PATHS = ("$.direction_basis", "$.row_direction_answer")
ROWS = 24000


def _plain(case, flows, paths):
    """The same question asked in plain words, however much it reads: the reference."""
    return [(one["flow_id"], one["balance"], [one["one"], one["two"]]) for one in db.q_raw("""
        select l.flow_id,f.balance,json_extract_string(r.details_json,?) one,json_extract_string(r.details_json,?) two
        from flow_sources l join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where l.case_id=? and l.flow_id in (select unnest(?::bigint[])) and r.disposition in ('imported','duplicate')""",
        [*paths, case, flows])]


def _read(case, flows, paths=PATHS):
    return [(one["flow_id"], one["balance"], list(one["texts"])) for one in same_side_pairs._stored(case, flows, paths)]


def test_the_rows_read_are_those_of_the_plain_question(client, make_case):
    """Two files of one book, one withdrawn beside them: every active row of the flows asked for, no other."""
    case = int(make_case("SYN stored details"))
    rows = [*before(), row("2030-06-01 09:00:00", "出", 20, 1020, number="SYNLONG0000001"), row("2030-06-02 09:00:00", "出", 20, 1000, number="SYNLONG0000002")]
    load(client, case, ("a.csv", table(rows)))
    load(client, case, ("b.csv", table([[*line[:8], "", *line[9:]] for line in rows])))
    load(client, case, ("c.csv", table(rows[-5:])))
    [last] = db.q_raw("select max(id) id from batches where case_id=?", [case])
    assert client.delete(f"/api/batches/{last['id']}", params={"case_id": case}).status_code == 200
    flows = sorted(one["id"] for one in db.q_raw("select id from flows where case_id=?", [case]))
    asked = flows[1::2]
    found = _read(case, asked)
    assert len(found) == 2 * len(asked) and {flow for flow, _, _ in found} == set(asked)
    assert any(basis for _, _, (basis, _) in found)
    assert sorted(found, key=repr) == sorted(_plain(case, asked, PATHS), key=repr)
    with db.import_transaction():  # Joins in their written order, as an import reads.
        assert sorted(_read(case, asked), key=repr) == sorted(found, key=repr)


@pytest.fixture()
def long_case(client, make_case):
    """A case whose details are several times larger than the memory of the test."""
    case = int(make_case("SYN large details"))
    db.x("insert into import_source_operations values (?,'SYN-long',1,true)", [case])
    db.x("""insert into import_records select ?,'SYN-long',n,'long.csv',n+1,'SYN-key-'||n,'imported','transaction_valid',
            '{"direction_basis":"SYN-'||n||'","text":"'||repeat(md5(n::varchar),800)||'"}' from range(1,?) t(n)""", [case, ROWS + 1])
    db.x("insert into flow_sources select ?,'SYN-long',n,n,'imported' from range(1,?) t(n)", [case, ROWS + 1])
    db.x("insert into flows(id,case_id,balance) select n,?,n from range(1,?) t(n)", [case, ROWS + 1])
    return case


@pytest.mark.parametrize("declared", [True, False], ids=["joins as written", "joins as planned"])
def test_a_few_rows_of_a_large_case_are_read_within_a_small_memory(long_case, declared):
    """At a limit where the plain question runs out of memory, whichever way the joins run."""
    [before] = db.q_raw("select current_setting('memory_limit') m,current_setting('threads') t")
    db.x("set memory_limit='250MB'")
    db.x("set threads=2")
    try:
        with db.import_transaction() if declared else nullcontext():
            found = _read(long_case, [7, ROWS])
        with pytest.raises(duckdb.OutOfMemoryException), db.import_transaction() if declared else nullcontext():
            _plain(long_case, [7, ROWS], PATHS)
    finally:
        db.x(f"set memory_limit='{before['m']}'")
        db.x(f"set threads={before['t']}")
    assert sorted(found) == [(7, 7, ["SYN-7", None]), (ROWS, ROWS, [f"SYN-{ROWS}", None])]


def test_a_book_in_many_files_that_write_the_day_alone_is_read_within_a_small_memory(client, make_case, monkeypatch):
    """156 exports of one book of 32 rows without a time, and 60,000 timed rows of the account (reported 2026-12-26: out
    of memory at 4 GB). Each pair of files meets its own rows, not every row of the account; the earlier join needed
    more than 400 MB here."""
    case, files, rows, timed = int(make_case("SYN many files of days")), 156, 32, 60000
    db.x("insert into import_source_operations select ?,'SYN-'||f,f,true from range(?) t(f)", [case, files + 1])
    db.x("""insert into import_members(case_id,source_id,member_path,role,encoding,row_count,sha256,size_bytes)
            select ?,'SYN-'||f,'a.csv','transactions','utf-8',1,md5(f::varchar),1 from range(?) t(f)""", [case, files + 1])
    # The last file holds the timed rows.
    db.x("""create temp table syn_rows as select n+1 id,least(n//?,?) file,n-least(n//?,?)*? line from range(?) t(n)""",
         [rows, files, rows, files, rows, files * rows + timed])
    try:
        db.x("insert into import_records select ?,'SYN-'||file,line+1,'a.csv',line+2,'k'||id,'imported','transaction_valid','{}' from syn_rows", [case])
        db.x("insert into flow_sources select ?,'SYN-'||file,line+1,id,'imported' from syn_rows", [case])
        db.x("""insert into flows(id,case_id,self_account,payer_account,payee_account,currency,amount,trade_time,balance)
                select id,?,'6222000000000018','6222000000000018','6222000000000026','CNY',if(file<?,100,900)+line,
                  if(file<?,timestamp '2026-01-01'+to_days((line%28)::int),timestamp '2026-01-01 00:00:01'+to_seconds((line*24)%2000000)),
                  if(file<?,null,line) from syn_rows""", [case, files, files, files])
    finally:
        db.x("drop table syn_rows")
    met, read = [], db.q_raw

    def reading(sql, params=None):
        found = read(sql, params)
        if found and "needed" in found[0]:
            met.extend(found)
        return found

    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    monkeypatch.setattr(db, "q_raw", reading)
    db.x("set memory_limit='250MB'")
    try:
        with db.import_transaction():
            same_side_pairs._dated(case)
    finally:
        db.x(f"set memory_limit='{limit}'")
    # Every row beside the same row of every other file, each pair of files holding 32 of the 32 rows it needs.
    assert len(met) == rows * files * (files - 1) // 2
    assert {(row["held"], row["weighed"], row["needed"]) for row in met} == {(rows, 0, rows)}
