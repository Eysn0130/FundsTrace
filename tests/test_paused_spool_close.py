"""SQLite statements must be finalized before Windows removes a paused plan."""
from contextlib import closing
from pathlib import Path
import sqlite3
import weakref

import pytest

from app import import_staging as staging
from test_stage_batches_106 import rows


@pytest.fixture
def busy_at_close(monkeypatch):
    # Observe real SQLite cursors. Unix unlinks the file with an active statement,
    # so checking the pathname alone would miss the Windows failure.
    observations = []

    class Cursor(sqlite3.Cursor):
        streaming = False

        def __iter__(self):
            self.streaming = True
            return super().__iter__()

        def close(self):
            self.streaming = False
            super().close()

    class Connection(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            self.issued = weakref.WeakSet()
            super().__init__(*args, **kwargs)

        def execute(self, command, *args):
            statement = self.cursor(factory=Cursor)
            self.issued.add(statement)
            return statement.execute(command, *args)

        def close(self):
            observations.append(sum(cursor.streaming for cursor in self.issued))
            super().close()

    connect = sqlite3.connect
    monkeypatch.setattr(staging.sqlite3, "connect", lambda *a, **kw: connect(*a, factory=Connection, **kw))
    return observations


def location(store):
    return Path(store._con.execute("pragma database_list").fetchone()[2]).parent


def test_two_readers_and_key_iterator_are_finalized_before_closing(database, busy_at_close):
    with closing(staging.PlanStore()) as store:
        folder = location(store)
        payments = store.sequence("rows")
        payments.extend(rows(6))
        keys = store.mapping()
        keys.update({"a": 1, "b": 2, "c": 3})
        streams = [iter(payments), payments.select(lower=1, upper=6), iter(keys)]
        assert [next(s)["_source_row"] for s in streams[:2]] == [1, 1]
        assert next(streams[2]) in {"a", "b", "c"}
        assert sum(cur.streaming for cur in store._con.issued) == 3
        store.close()
        assert busy_at_close == [0]
        assert not folder.exists()
        for s in streams:
            with pytest.raises(ValueError, match="closed"):
                next(s)
            s.close()


def test_temporary_lookup_closes_without_affecting_the_plan_or_other_store(database, busy_at_close):
    with closing(staging.PlanStore()) as store:
        folder = location(store)
        payments = store.sequence("rows")
        payments.extend(rows(3))
        reader = iter(payments)
        assert next(reader)["_source_row"] == 1
        with store.working_maps():
            lookup = store.mapping()
            other = location(lookup.store)
            lookup.update({"a": 1, "b": 2, "c": 3})
            suspended = iter(lookup)
            next(suspended)
            assert sum(cur.streaming for cur in lookup.store._con.issued) == 1
        assert busy_at_close == [0] and not other.exists() and folder.exists()
        with pytest.raises(ValueError, match="closed"):
            next(suspended)
        assert [p["_source_row"] for p in reader] == [2, 3]
        assert list(payments) == list(rows(3))
    assert busy_at_close == [0, 0] and not folder.exists()
