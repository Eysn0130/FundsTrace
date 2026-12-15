"""Interactive database concurrency stays bounded across request readers."""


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
    with database.duckdb.connect(':memory:') as fresh:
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
