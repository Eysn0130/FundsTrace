"""Pressure on a pending write must fail without returning spilled journal data."""
import duckdb
import pytest


def test_case_database_and_readers_do_not_use_an_overflow_directory(database):
    def settings():
        return database.q_raw("select current_setting('temp_directory') as directory")

    assert settings() == [{"directory": ""}]
    with database.read_snapshot():
        assert settings() == [{"directory": ""}]


def test_memory_pressure_rolls_back_wide_pending_rows_and_allows_next_write(database):
    c = database.con()
    c.execute("set threads=1")
    c.execute("set memory_limit='24MiB'")
    c.execute("create table pending_rows (details_json varchar)")
    c.execute("""insert into pending_rows values ('{"source":"before"}')""")
    with pytest.raises(duckdb.OutOfMemoryException):
        with database.transaction() as writer:
            writer.execute("insert into pending_rows select repeat(md5(i::varchar), 10) from range(500000) t(i)")
            writer.execute("select sum(length(details_json)) from pending_rows").fetchall()
    assert not database.DB_PATH.with_suffix('.duckdb.tmp').exists()
    with database.transaction() as writer:
        writer.execute("""insert into pending_rows values ('{"source":"after"}')""")
    assert c.execute("select details_json from pending_rows order by 1").fetchall() == [
        ('{"source":"after"}',), ('{"source":"before"}',)]
