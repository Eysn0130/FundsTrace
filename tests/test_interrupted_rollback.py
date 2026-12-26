"""A thread whose statements are ended (``db.interrupt``) leaves the shared connection usable for the others.

At the end of the process the reading of the ledger identities is ended every tenth of a second until its
thread stops (``account_identity.stop``). One of these may meet the ``begin`` or the ``rollback`` itself. The
transaction then stayed aborted on the one shared connection, and a write that waited for its turn failed.
"""
import threading

import duckdb
import pytest


class _Ended:
    """The shared connection, whose ``word`` statements are ended while they run, the first ``times`` of them."""

    def __init__(self, connection, word, times, *, after):
        self.connection, self.word, self.times, self.after = connection, word, times, after

    def execute(self, sql, *args):
        if self.times and sql == self.word:
            self.times -= 1
            if self.after:
                self.connection.execute(sql, *args)
            else:
                # What an ended rollback leaves: the transaction open and aborted.
                with pytest.raises(duckdb.Error):
                    self.connection.execute("select error('ended')")
            raise duckdb.InterruptException("INTERRUPT Error: Interrupted!")
        return self.connection.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self.connection, name)


@pytest.mark.parametrize("word,after,times", [("begin transaction", True, 1), ("begin transaction", False, 1),
                                              *(("rollback", after, times) for after in (True, False) for times in (1, 3))])
def test_an_ended_begin_or_rollback_leaves_nothing_open(database, monkeypatch, word, after, times):
    with database._lock:
        monkeypatch.setattr(database, "_con", _Ended(database.con(), word, times, after=after))
    # A failed body's own error stands, whatever ended its rollback.
    with pytest.raises(ValueError if word == "rollback" else duckdb.InterruptException):
        with database.transaction():
            database.x("insert into cases(name) values ('ended')")
            raise ValueError("the body failed")
    with database.transaction():
        database.x("insert into cases(name) values ('kept')")
    assert [row["name"] for row in database.q_raw("select name from cases where name in ('ended','kept')")] == ["kept"]


def test_a_thread_ended_at_any_statement_leaves_the_connection_usable(database):
    """The real engine: transactions of one thread, ended at any moment, beside another thread's."""
    done = threading.Event()

    def ended():
        while not done.is_set():
            try:
                with database.transaction():
                    database.q_raw("select count(*) from cases")
                    raise ValueError("the body failed")
            except (ValueError, duckdb.InterruptException):
                pass
    worker = threading.Thread(target=ended)
    worker.start()

    def end():
        while not done.wait(0.0005):
            database.interrupt(worker.ident)
    ender = threading.Thread(target=end)
    ender.start()
    try:
        for number in range(150):
            with database.transaction():
                database.x("insert into cases(name) values (?)", [f"beside {number}"])
    finally:
        done.set()
        worker.join(30)
        ender.join(30)
    assert not worker.is_alive()
    assert database.q_raw("select count(*) n from cases where name like 'beside %'")[0]["n"] == 150
