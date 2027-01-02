"""A rebuild reads the resolved rows of its case once between two writes, and never an outdated one."""
import re
import threading

import duckdb
import pytest

from app import case_book, db

VIEW = "case_effective_flows"


def _case(rows=2):
    with db._lock:
        [(case_id,)] = db.con().execute("select coalesce(max(id),0)+1 from cases").fetchall()
        db.x("insert into cases(id,name) values (?,?)", [case_id, f"合成案件{case_id}"])
        for _ in range(rows):
            db.x("""insert into flows(id,case_id,trade_time,payer_account,payee_account,self_account,amount,
                    currency) select coalesce(max(id),0)+1,?,timestamp '2030-01-01 08:00:00','A1','B1','A1',
                    10,'CNY' from flows""", [case_id])
    return case_id


def _total(case_id):
    return db.q_raw(f"select count(*) n,sum(amount) total from {db.case_flows(case_id)}")[0]


def test_the_rows_are_computed_once_until_an_input_is_written():
    case_id = _case()
    with db.transaction(), case_book.kept(case_id):
        kept = db._transaction_state.kept
        assert _total(case_id)["n"] == _total(case_id)["n"] == 2
        assert list(kept._tables) == [f"{VIEW}({case_id})"]
        db.x("delete from mirror_pairs where case_id=?", [case_id])
        assert kept._tables, "a table no view reads leaves the rows standing"
        db.x("update flows set amount=11 where case_id=?", [case_id])
        assert not kept._tables
        assert _total(case_id)["total"] == 22


@pytest.mark.parametrize("write", [
    lambda c, case: c.execute("update flows set amount=amount+1 where case_id=?", [case]),
    lambda c, case: c.execute("UPDATE main.flows SET amount=amount+1 WHERE case_id=?", [case]),
    lambda c, case: c.execute('update "flows" set amount=amount+1 where case_id=?', [case]),
    lambda c, case: c.execute("with one as (select 1) update flows set amount=amount+1 where case_id=?", [case]),
    lambda c, case: c.execute("-- a remark\nupdate flows set amount=amount+1 where case_id=?", [case]),
    lambda c, case: c.execute(f"select 1; update flows set amount=amount+1 where case_id={case}"),
    lambda c, case: c.executemany("update flows set amount=amount+1 where case_id=?", [[case]]),
    lambda c, case: c.sql(f"update flows set amount=amount+1 where case_id={case}"),
])
def test_no_way_of_writing_passes_unseen(write):
    case_id = _case()
    with db.transaction() as c, case_book.kept(case_id):
        assert _total(case_id)["total"] == 20
        write(db.con(), case_id)
        assert _total(case_id)["total"] == 22


@pytest.mark.parametrize("view", ["ledger_key_flows", "ledger_book_flows"])
def test_a_ledger_view_is_kept_for_a_statement_that_binds_this_case_alone(view):
    case_id, other = _case(), _case(3)

    def count(where, values):
        return db.q_raw(f"select count(*) n from {view} f where {where}", values)[0]["n"]

    with db.transaction(), case_book.kept(case_id):
        kept = db._transaction_state.kept
        assert count("f.case_id=?", [other]) == 3
        assert count("f.case_id=? or f.case_id=?", [case_id, other]) == 5
        assert count(f"f.case_id={other}", []) == 3
        assert count("amount=? and f.case_id in (select unnest(?::bigint[]))", [10, [case_id, other]]) == 5
        assert not kept._tables
        assert count("amount=? and f.case_id=?", [10, case_id]) == 2
        assert list(kept._tables) == [view]
        db.x("update flows set amount=11 where case_id=?", [case_id])
        assert not kept._tables
        assert count("amount=? and f.case_id=?", [10, case_id]) == 0


def test_a_statement_that_writes_to_what_it_reads_leaves_no_rows_behind():
    case_id = _case()
    with db.transaction(), case_book.kept(case_id):
        for _ in range(2):
            db.x(f"update flows set amount=amount+(select count(*) from {db.case_flows(case_id)}) where case_id=?", [case_id])
            assert not db._transaction_state.kept._tables
        assert _total(case_id)["total"] == 28


def test_another_case_is_read_from_its_view():
    case_id, other = _case(), _case(3)
    with db.transaction(), case_book.kept(case_id):
        assert (_total(case_id)["n"], _total(other)["n"]) == (2, 3)
        assert list(db._transaction_state.kept._tables) == [f"{VIEW}({case_id})"]


def test_nothing_outlasts_the_rebuild_or_its_failure():
    case_id = _case()
    with db.transaction(), case_book.kept(case_id):
        _total(case_id)
    with pytest.raises(LookupError), db.transaction(), case_book.kept(case_id):
        db.x("update flows set amount=99 where case_id=?", [case_id])
        assert _total(case_id)["total"] == 198
        raise LookupError
    with db._lock:
        assert db._transaction_state.kept is None and db.con() is db._con
        assert not db.con().execute("select 1 from duckdb_tables() where table_name like 'kept_%'").fetchall()
        assert _total(case_id)["total"] == 20


def test_a_large_case_and_a_read_outside_a_transaction_keep_the_views(monkeypatch):
    case_id = _case()
    with db._lock, case_book.kept(case_id):
        assert db.con() is db._con
    monkeypatch.setattr(case_book, "MOST_RECORDS", 1)
    with db.transaction(), case_book.kept(case_id):
        assert db.con() is db._con


def test_a_write_the_rule_missed_fails_the_tests(monkeypatch):
    case_id = _case()
    assert case_book.verify, "the suite checks every kept table"
    with pytest.raises(AssertionError, match="changed under a kept table"):
        with db.transaction(), case_book.kept(case_id):
            _total(case_id)
            db._con.execute("update flows set amount=99 where case_id=?", [case_id])


def test_the_kept_rows_are_what_a_query_reads(monkeypatch):
    case_id = _case()
    monkeypatch.setattr(case_book, "verify", False)
    with db.transaction(), case_book.kept(case_id):
        assert _total(case_id)["n"] == 2
        db._con.execute(f"delete from temp.kept_{VIEW}")
        assert _total(case_id)["n"] == 0
        db.x("update flows set amount=amount where case_id=?", [case_id])
        assert _total(case_id)["n"] == 2


def test_a_write_that_fails_or_is_stopped_leaves_no_rows_behind():
    case_id = _case()
    for failure in (KeyboardInterrupt, duckdb.InterruptException):
        with pytest.raises(failure), db.transaction(), case_book.kept(case_id):
            _total(case_id)
            db.x("update flows set amount=50 where case_id=?", [case_id])
            assert _total(case_id)["total"] == 100
            raise failure
        with db.transaction(), case_book.kept(case_id):
            assert _total(case_id)["total"] == 20
    with pytest.raises(duckdb.Error), db.transaction(), case_book.kept(case_id):
        _total(case_id)
        db.x("insert into flows(id,case_id) select id,case_id from flows where case_id=?", [case_id])
    assert db._transaction_state.kept is None
    with db.transaction(), case_book.kept(case_id):
        assert _total(case_id)["total"] == 20


def test_other_threads_and_connections_see_their_own_rows():
    """A page reads what is committed, and what another connection commits is not in this transaction's snapshot."""
    case_id = _case()
    seen = []

    def page():
        with db.read_snapshot():
            seen.append((_total(case_id)["total"], db._transaction_state.__dict__.get("kept")))

    def beside():
        with db._con.cursor() as other:
            other.execute("insert into cases(id,name) values (?,?)", [10**6 + case_id, "合成案件旁"])
            seen.append(other.execute("select count(*) from duckdb_tables() where table_name like 'kept_%'").fetchone()[0])

    with db.transaction(), case_book.kept(case_id):
        db.x("update flows set amount=30 where case_id=?", [case_id])
        assert _total(case_id)["total"] == 60
        for task in (page, beside):
            thread = threading.Thread(target=task)
            thread.start()
            thread.join(30)
            assert not thread.is_alive()
        assert _total(case_id)["total"] == 60
    assert seen == [(20, None), 0]


def test_every_input_of_the_kept_relations_is_known():
    """Each stored table the views are computed from, as the engine itself binds them, counts as an input."""
    case_id = _case()
    with db.transaction(), case_book.kept(case_id):
        kept = db._transaction_state.kept
        for name in (*case_book._ASKED, *case_book._VIEWS):
            asked = f"{name}({case_id})" if name in case_book._ASKED else name
            [(plan,)] = db._con.execute(
                "select json_serialize_plan(?, optimize := false)", [f"select * from {asked}"]).fetchall()
            bound = set(re.findall(r'"table":"(\w+)"', plan)) & {
                name for name, in db._con.execute("select table_name from duckdb_tables()").fetchall()}
            assert "flows" in bound and bound <= kept._read(name)
