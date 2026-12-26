"""A result read in parts never ends early unseen: a statement in between makes the next part raise (app/duckdb_engine.py)."""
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
