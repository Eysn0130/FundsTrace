"""A rebuild reads the resolved rows of its case once between two writes, and never an outdated one."""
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
    with db.transaction(), case_book.kept_for_rebuild(case_id):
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
    with db.transaction() as c, case_book.kept_for_rebuild(case_id):
        assert _total(case_id)["total"] == 20
        write(db.con(), case_id)
        assert _total(case_id)["total"] == 22


def test_another_case_is_read_from_its_view():
    case_id, other = _case(), _case(3)
    with db.transaction(), case_book.kept_for_rebuild(case_id):
        assert (_total(case_id)["n"], _total(other)["n"]) == (2, 3)
        assert list(db._transaction_state.kept._tables) == [f"{VIEW}({case_id})"]


def test_nothing_outlasts_the_rebuild_or_its_failure():
    case_id = _case()
    with db.transaction(), case_book.kept_for_rebuild(case_id):
        _total(case_id)
    with pytest.raises(LookupError), db.transaction(), case_book.kept_for_rebuild(case_id):
        db.x("update flows set amount=99 where case_id=?", [case_id])
        assert _total(case_id)["total"] == 198
        raise LookupError
    with db._lock:
        assert db._transaction_state.kept is None and db.con() is db._con
        assert not db.con().execute("select 1 from duckdb_tables() where table_name like 'kept_%'").fetchall()
        assert _total(case_id)["total"] == 20


def test_a_large_case_and_a_read_outside_a_transaction_keep_the_views(monkeypatch):
    case_id = _case()
    with db._lock, case_book.kept_for_rebuild(case_id):
        assert db.con() is db._con
    monkeypatch.setattr(case_book, "MOST_RECORDS", 1)
    with db.transaction(), case_book.kept_for_rebuild(case_id):
        assert db.con() is db._con


def test_a_write_the_rule_missed_fails_the_tests(monkeypatch):
    case_id = _case()
    assert case_book.verify, "the suite checks every kept table"
    with pytest.raises(AssertionError, match="changed under a kept table"):
        with db.transaction(), case_book.kept_for_rebuild(case_id):
            _total(case_id)
            db._con.execute("update flows set amount=99 where case_id=?", [case_id])


def test_the_kept_rows_are_what_a_query_reads(monkeypatch):
    case_id = _case()
    monkeypatch.setattr(case_book, "verify", False)
    with db.transaction(), case_book.kept_for_rebuild(case_id):
        assert _total(case_id)["n"] == 2
        db._con.execute(f"delete from temp.kept_{VIEW}")
        assert _total(case_id)["n"] == 0
        db.x("update flows set amount=amount where case_id=?", [case_id])
        assert _total(case_id)["n"] == 2
