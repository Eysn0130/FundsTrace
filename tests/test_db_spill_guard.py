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


def test_all_case_connections_disable_spill_at_open(database, tmp_path):
    with database._connect(tmp_path / "separate.duckdb") as connection:
        assert connection.execute("select current_setting('temp_directory')").fetchone() == ("",)


def test_package_validation_does_not_spill_or_publish_on_pressure(client, database, make_case, flow_row, monkeypatch):
    from app import case_packages
    from test_cases import exported, import_package, populated_case

    source = populated_case(database, make_case, flow_row)
    package = exported(client, source)
    before = database.q_raw("select * from cases order by id")
    original = case_packages._parquet_row_count
    seen = []

    def check_budget(connection, path):
        seen.append(connection.execute("select current_setting('temp_directory')").fetchone())
        connection.execute("set memory_limit='16MiB'")
        connection.execute("create table pending as select repeat(md5(i::varchar), 10) details from range(200000) t(i)")
        return original(connection, path)

    with monkeypatch.context() as patch:
        patch.setattr(case_packages, "_parquet_row_count", check_budget)
        failed = import_package(client, package)
    assert seen == [("",)]
    assert failed.status_code == 400 and "内存不足" in failed.json()["detail"]
    assert database.q_raw("select * from cases order by id") == before
    assert [folder.name for folder in (database.DATA_DIR / "photos").iterdir()] == [f"c{source}"]
    assert import_package(client, package).status_code == 200


def test_wide_package_is_checked_in_bounded_groups_without_losing_rows(database, tmp_path, monkeypatch):
    from app import case_packages
    from test_cases import archive_of

    original = case_packages._parquet_row_count

    def low_budget(connection, path):
        connection.execute("set memory_limit='64MiB'")
        return original(connection, path)

    # 96 MiB of summaries alone cannot fit in the validation database.
    monkeypatch.setattr(case_packages, "_parquet_row_count", low_budget)
    flows = tmp_path / "SYN-flows.parquet"
    values = {"id": "i", "summary": "repeat(md5(i::varchar),64)", "amount": "1.23"}
    columns = ", ".join(f"{values.get(name, 'null')} as {name}"
                        for name in case_packages.CASE_PKG_COLS["flows"].split(", "))
    database.con().sql(f"select {columns} from range(1,49153) r(i)").write_parquet(str(flows), row_group_size=2048)
    package = archive_of({"meta.json": b'{"name":"SYN-wide","format":1}', "flows.parquet": flows.read_bytes()})
    _, paths, _, _ = case_packages._validate_package(package, tmp_path)
    assert database.con().execute("""
        select count(*), count(distinct id), min(id), max(id), sum(length(summary)),
               count(*) filter (where summary is distinct from repeat(md5(id::varchar),64))
        from read_parquet(?)""", [str(paths["flows"])]).fetchone() == (49152, 49152, 1, 49152, 49152 * 2048, 0)


def test_package_validation_budget_follows_spare_memory_within_bounds(monkeypatch):
    from app import case_packages, write_resources

    GiB, MiB = 1024**3, 1024**2
    for available, expected in ((None, 256 * MiB), (GiB, 256 * MiB), (3 * GiB, 1536 * MiB),
                                (int(3.3 * GiB), 1536 * MiB), (16 * GiB, 2 * GiB)):
        monkeypatch.setattr(write_resources, "available_bytes", lambda value=available: value)
        assert case_packages._validation_memory() == expected
