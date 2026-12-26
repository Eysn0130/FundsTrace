"""A result read in parts never ends early unseen: a statement in between makes the next part raise (app/duckdb_engine.py)."""
import duckdb
import pandas as pd
import pytest

from app import duckdb_engine
from app.duckdb_engine import ResultReplaced

# More rows than two of the engine's own parts of 2,048 hold: fewer can be handed over before the second statement runs.
ROWS = 5000
NUMBERS = f"select n from range({ROWS}) t(n) order by n"


@pytest.fixture
def plain(monkeypatch):
    """The guard as the product runs it."""
    monkeypatch.setattr(duckdb_engine, "strict", False)


@pytest.fixture
def connection():
    connection = duckdb_engine.connect()
    connection.execute("create table kept(n bigint)")
    yield connection
    connection.close()


def test_the_engine_itself_still_cuts_a_result_without_a_word(connection):
    """What the guard is for. Once an engine keeps or refuses such a result by itself, the guard can go."""
    engine = connection._engine
    reader = engine.execute(NUMBERS)
    read = len(reader.fetchmany(1024))
    engine.execute("select 1 where false")
    while rows := reader.fetchmany(1024):
        read += len(rows)
    assert read < ROWS


STATEMENTS = {
    "query": lambda c: c.execute("select 1").fetchall(),
    "write": lambda c: c.execute("insert into kept values (1)"),
    "many": lambda c: c.executemany("insert into kept values (?)", [[1], [2]]),
    "frame": lambda c: c.execute_on_frame("insert into kept select n from _funds_trace_insert_frame", pd.DataFrame({"n": [1]})),
    "begin": lambda c: c.begin(),
    "commit": lambda c: (c.begin(), c.commit()),
    "rollback": lambda c: (c.begin(), c.rollback()),
    "checkpoint": lambda c: c.checkpoint(),
    "complete": lambda c: c.complete(),
    "abort": lambda c: c.abort(),
    "table": lambda c: c.table("kept"),
    "sql": lambda c: c.sql("select 1"),
    "chained": lambda c: c.begin().execute("select 1"),
    "refused": lambda c: pytest.raises(Exception, c.execute, "select * from no_such_table"),
}


@pytest.mark.parametrize("read", ["fetchmany", "fetchone", "fetchall", "fetch_df_chunk"])
@pytest.mark.parametrize("statement", STATEMENTS)
def test_a_statement_in_between_makes_the_next_part_raise(plain, connection, statement, read):
    result = connection.execute(NUMBERS)
    assert len(result.fetchmany(1024)) == 1024
    STATEMENTS[statement](connection)
    with pytest.raises(ResultReplaced):
        getattr(result, read)()


def test_a_result_is_read_whole_beside_a_cursor_of_its_own(plain, connection):
    result, other, read = connection.execute(NUMBERS), connection.cursor(), []
    while rows := result.fetchmany(1024):
        read += [n for n, in rows]
        assert other.execute("select 7").fetchall() == [(7,)]
    assert read == list(range(ROWS))


def test_a_statement_run_through_what_another_returned_is_seen_too(plain, connection):
    begin, result = connection.begin, connection.execute(NUMBERS)
    result.fetchmany(1024)
    begin()
    with pytest.raises(ResultReplaced):
        result.fetchmany(1024)
    returned = connection.commit()
    result = connection.execute(NUMBERS)
    result.fetchmany(1024)
    returned.execute("select 1")
    with pytest.raises(ResultReplaced):
        result.fetchmany(1024)


def test_the_engine_itself_refuses_a_lazy_query_beside_an_open_result(plain, connection):
    lazy, result = connection.sql("select 1"), connection.execute(NUMBERS)
    read = len(result.fetchmany(1024))
    with pytest.raises(duckdb.Error):
        lazy.fetchall()
    while rows := result.fetchmany(1024):
        read += len(rows)
    assert read == ROWS


def test_what_leaves_a_result_whole_does_not_hinder_it(plain, connection):
    result = connection.execute(NUMBERS)
    read = len(result.fetchmany(1024))
    connection.extract_statements("select 1")
    while rows := result.fetchmany(1024):
        read += len(rows)
    assert read == ROWS


def test_a_part_that_ends_with_the_last_row_raises_when_asked_again_after_a_statement(plain, connection):
    """The engine would give the rows of the other statement here."""
    result = connection.execute("select n from range(4) t(n)")
    assert len(result.fetchmany(4)) == 4
    connection.execute("select 99")
    with pytest.raises(ResultReplaced):
        result.fetchmany(4)


def test_a_connection_let_go_is_freed_at_once():
    import weakref
    connection = duckdb_engine.connect()
    connection.execute("select 1")
    gone = weakref.ref(connection)
    del connection
    assert gone() is None


def test_a_read_given_up_and_a_finished_one_do_not_hinder_the_next(plain, connection):
    given_up = connection.execute(NUMBERS)
    assert given_up.fetchone() == (0,)
    finished = connection.execute("select 1")
    assert finished.fetchmany(5) == [(1,)]
    assert connection.execute("select count(*) from kept").fetchone() == (0,)
    assert finished.fetchmany(5) == [] and finished.fetchone() is None and finished.fetchall() == []


def test_the_test_run_finds_the_same_fault_with_one_row(connection):
    assert duckdb_engine.strict
    result = connection.execute("select 1")
    assert result.fetchmany(1024) == [(1,)]
    connection.execute("select 2")
    with pytest.raises(ResultReplaced):
        result.fetchmany(1024)


def test_rows_are_never_read_through_the_connection_itself(connection):
    connection.execute(NUMBERS)
    for name in ("fetchall", "fetchone", "fetchmany", "df", "description"):
        with pytest.raises(NotImplementedError):
            getattr(connection, name)
    for name in ("to_arrow_reader", "fetch_record_batch", "pl"):
        with pytest.raises(NotImplementedError):
            getattr(connection.execute(NUMBERS), name)


@pytest.mark.parametrize("snapshot", [False, True])
def test_raw_rows_raises_instead_of_ending_early(plain, database, snapshot):
    from contextlib import nullcontext
    with database.read_snapshot() if snapshot else nullcontext():
        read = 0
        with pytest.raises(ResultReplaced):
            with database.raw_rows(NUMBERS) as rows:
                for _ in rows:
                    read += 1
                    if read == 1:
                        database.q_raw("select 1 as one")
        assert 0 < read < ROWS
        with database.raw_rows(NUMBERS) as rows:
            assert sum(1 for _ in rows) == ROWS
