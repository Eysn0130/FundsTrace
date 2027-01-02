"""Interactive database concurrency stays bounded across request readers."""
import pytest

from app import duckdb_engine, write_resources

GiB = 1024**3


def test_query_progress_cannot_mix_with_the_recovery_protocol(database, capfd):
    def exercise():
        assert database.q_raw("select count(*) n from range(10000)") == [{"n": 10000}]
        assert not capfd.readouterr().out
        assert database.q_raw("select current_setting('enable_progress_bar_print') as printing") == [
            {"printing": False}]

    connection = database.con()
    capfd.readouterr()
    connection.execute("set progress_bar_time=0")
    exercise()
    with database.read_snapshot():
        exercise()


def test_initial_thread_budget_is_bounded_and_shared_with_snapshot(database):
    threads = int(database.q_raw("select current_setting('threads') n")[0]['n'])
    assert 1 <= threads <= 4
    with database.read_snapshot():
        assert int(database.q_raw("select current_setting('threads') n")[0]['n']) == threads


def test_existing_lower_thread_budget_is_not_reset_by_later_access(database):
    database.con().execute('set threads=1')
    database.con()
    with database.read_snapshot():
        assert int(database.q_raw("select current_setting('threads') n")[0]['n']) == 1


def test_initial_buffer_budget_is_bounded_and_shared_with_snapshot(database):
    limit = database.q_raw("select current_setting('memory_limit') n")[0]['n']
    with duckdb_engine.connect() as fresh:
        original = fresh.execute("select current_setting('memory_limit')").fetchone()[0]
    value, unit = original.split()
    if unit in {'byte', 'bytes', 'KiB', 'MiB'}:
        assert limit == original
    elif unit == 'GiB' and float(value) < 6:
        assert limit == '1.0 GiB'
    else:
        assert limit == '2.0 GiB'
    with database.read_snapshot():
        assert database.q_raw("select current_setting('memory_limit') n")[0]['n'] == limit


def test_initialization_preserves_a_lower_existing_buffer_budget(database, monkeypatch):
    database._con.close()
    database._con = None
    original = database.duckdb.connect

    def lower_connection(*args, **kwargs):
        connection = original(*args, **kwargs)
        if not kwargs.get('read_only', False):
            connection.execute("set memory_limit='128MiB'")
        return connection

    monkeypatch.setattr(database.duckdb, 'connect', lower_connection)
    assert database.q_raw("select current_setting('memory_limit') n")[0]['n'] == '128.0 MiB'
    with database.read_snapshot():
        assert database.q_raw("select current_setting('memory_limit') n")[0]['n'] == '128.0 MiB'


def test_buffer_cap_uses_the_initial_budget_and_never_raises_small_limits(database):
    gib = 1024**3
    assert database._interactive_gib(gib - 1) is None
    assert database._interactive_gib(gib) == 1
    assert database._interactive_gib(6 * gib - 1) == 1
    assert database._interactive_gib(6 * gib) == 2
    assert database._interactive_gib(100 * gib) == 2


def _settings(database):
    return database.con().execute("""select current_setting('memory_limit'), current_setting('threads'),
        current_setting('disabled_optimizers'), current_setting('temp_directory')""").fetchone()


@pytest.mark.parametrize("available,idle,previous,expected", [
    (None, 8, 4, ("2.0 GiB", 1)),   # missing physical-memory reading
    (GiB, 8, 4, ("2.0 GiB", 1)),    # nothing to lend after the reserve
    (2 * GiB, 8, 4, ("2.0 GiB", 2)),
    (6 * GiB, 8, 4, ("3.0 GiB", 4)),
    (8 * GiB, 1, 4, ("4.0 GiB", 1)),
    (8 * GiB, 3, 4, ("4.0 GiB", 3)),
    (8 * GiB, 8, 2, ("4.0 GiB", 2)),
    (8 * GiB, 8, 1, ("4.0 GiB", 1)),
    (8 * GiB, 8, 8, ("4.0 GiB", 4)),
])
def test_outer_import_adapts_once_and_releases_both_limits(database, monkeypatch, available, idle, previous, expected):
    monkeypatch.setattr(database, "_engine_memory", int(16 * GiB * .8))
    database._set_memory_limit(database.con(), 2 * GiB)
    database.con().execute("set threads=?", [previous])
    memory = iter([available])
    cpus = iter([idle])
    monkeypatch.setattr(write_resources, "available_bytes", lambda: next(memory))
    monkeypatch.setattr(write_resources, "idle_cpus", lambda: next(cpus))
    before = _settings(database)
    with database.memory_headroom("import") as limit:
        with database.memory_headroom("inner") as nested:
            assert nested == limit
            with database.import_transaction():
                assert _settings(database)[:2] == expected
                with database.import_transaction(single_thread=True):
                    assert _settings(database)[:2] == expected
        assert _settings(database)[1:] == before[1:]
    assert _settings(database) == before


def test_aborted_write_restores_policy_and_next_write_can_use_idle_cores(database, monkeypatch):
    monkeypatch.setattr(database, "_engine_memory", int(16 * GiB * .8))
    database._set_memory_limit(database.con(), 2 * GiB)
    database.x("set threads=4")
    database.x("create table synthetic_budget(i int)")
    before = _settings(database)
    monkeypatch.setattr(write_resources, "available_bytes", lambda: 8 * GiB)
    cpus = iter([2, 8])
    monkeypatch.setattr(write_resources, "idle_cpus", lambda: next(cpus))
    with pytest.raises(database.duckdb.Error, match="synthetic"):
        with database.memory_headroom("import"), database.import_transaction():
            assert _settings(database)[:2] == ("4.0 GiB", 2)
            database.x("insert into synthetic_budget values (1)")
            database.x("select error('synthetic')")
    assert _settings(database) == before
    with database.memory_headroom("import"), database.import_transaction(single_thread=True):
        assert _settings(database)[:2] == ("4.0 GiB", 1)
    with database.memory_headroom("import"), database.import_transaction():
        assert _settings(database)[:2] == ("4.0 GiB", 4)
        database.x("insert into synthetic_budget values (2)")
    assert database.q_raw("select i from synthetic_budget") == [{"i": 2}]
    assert _settings(database) == before


def test_import_and_ledger_pairing_keep_the_same_evidence_at_both_thread_limits(
        client, database, make_case, monkeypatch):
    from app import mirror_pairs
    from test_ledger_mirror_pairs import counted, pair_case, roles

    monkeypatch.setattr(database, "_engine_memory", int(16 * GiB * .8))
    database._set_memory_limit(database.con(), 2 * GiB)
    database.x("set threads=4")
    before = _settings(database)
    rebuild = mirror_pairs.rebuild
    seen = []

    def observe(cid):
        seen.append(_settings(database)[:2])
        return rebuild(cid)

    monkeypatch.setattr(mirror_pairs, "rebuild", observe)
    monkeypatch.setattr(write_resources, "idle_cpus", lambda: 8)
    for available, expected in ((GiB, ("2.0 GiB", 1)), (8 * GiB, ("4.0 GiB", 4))):
        monkeypatch.setattr(write_resources, "available_bytes", lambda: available)
        seen.clear()
        cid, sources = pair_case(client, make_case, ["2026-01-02 10:00:00"], ["2026-01-02 10:00:03"], numbered=True)
        assert seen == [expected, expected]
        with database._loans:  # What runs in the background after an import may still hold a loan of its own.
            assert _settings(database) == before
        assert counted(client, cid) == (1, [{"currency": "CNY", "amount": "100.00"}], 1)
        assert roles(client, cid) == [("2026-01-02 10:00:00", "SYN-A-0001", "kept"),
                                      ("2026-01-02 10:00:03", "SYN-B-0002", "folded")]
        rows = database.q_raw("select source_id,source_row from flow_sources where case_id=? order by source_id", [cid])
        assert rows == sorted([{"source_id": s["source_id"], "source_row": 1} for s in sources],
                              key=lambda row: row["source_id"])
        with database._loans:
            assert _settings(database) == before


def test_a_single_thread_transaction_runs_on_one_thread_and_restores_the_count(database):
    con = database.con()
    con.execute("set threads=3")
    with database.single_thread_transaction() as c:
        assert c.execute("select current_setting('threads')").fetchone()[0] == 1
        with pytest.raises(RuntimeError):
            with database.single_thread_transaction():
                pass
    assert con.execute("select current_setting('threads')").fetchone()[0] == 3
    with pytest.raises(ValueError):
        with database.single_thread_transaction():
            raise ValueError("synthetic")
    assert con.execute("select current_setting('threads')").fetchone()[0] == 3
