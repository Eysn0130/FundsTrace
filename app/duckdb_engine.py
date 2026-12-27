"""The one place this product opens a DuckDB connection.

DuckDB 2.0.1 multiplies the largest possible row counts of a join's two sides, so a left
join, which keeps every left row, is bounded at 0 rows as soon as statistics show that the
right side can give none: an empty table under a filter, or a filled one that holds no such
value, like a role no endpoint has (duckdb issues 27641, 27803, 29456). The
``statistics_propagation`` pass acts on that bound: ``limit n`` without an offset is dropped
and every row comes back, ``sum(x) > 0`` is settled as false so a ``having`` or a filter over
the sum loses whole groups, and ``not exists`` over such a join keeps rows it should drop.
Which lookups a case leaves without a match differs from case to case, so no rewriting of
single statements guards against it. The pass is switched off for the whole engine instance
instead. tests/test_engine_defects.py says when an engine no longer needs this.

A connection holds one result. A statement run while an earlier result is still read in parts
takes that one's place, and the engine reports nothing: the next part comes empty, or holds the
rows of the other statement. Every connection opened here is therefore a ``Connection``, whose
results know that they were replaced and raise ``ResultReplaced`` instead of ending early.
"""
import duckdb

DISABLED_OPTIMIZERS = ("statistics_propagation",)


def connect(database=":memory:", *, config=None, **options):
    """``duckdb.connect`` without the engine's defective passes.

    Set at open: an instance keeps one list for all its connections, and DuckDB refuses a
    second connection to the same file that asks for another one, so none can put it back.
    """
    config = dict(config or {})
    config["disabled_optimizers"] = policy(config.get("disabled_optimizers", ""))
    return Connection(duckdb.connect(database, config=config, **options))


# The test run sets this: reading a finished result again after another statement raises as well, so that a loop that
# asks between two parts is found with a single row and not only with more rows than one part holds.
strict = False


class ResultReplaced(RuntimeError):
    """A result was read on after another statement had taken its place on the connection: rows would be missing."""

    def __init__(self):
        super().__init__("Another statement ran on this connection before the result was read to its end")


class Result:
    """What one statement gave. It reads as the connection itself does, for as long as no other statement ran on it."""

    __slots__ = ("_connection", "_engine", "_turn", "_ended")

    def __init__(self, connection):
        self._connection, self._engine = connection, connection._engine
        self._turn, self._ended = connection._turn, False

    def _standing(self):
        if self._connection._turn != self._turn:
            raise ResultReplaced
        return self._engine

    def fetchmany(self, size=1):
        # A result read to its end stays so, whatever runs next: there is nothing left to lose.
        if self._ended and not strict:
            return []
        rows = self._standing().fetchmany(size)
        self._ended = len(rows) < size
        return rows

    def fetchone(self):
        if self._ended and not strict:
            return None
        row = self._standing().fetchone()
        self._ended = row is None
        return row

    def fetchall(self):
        if self._ended and not strict:
            return []
        rows = self._standing().fetchall()
        self._ended = True
        return rows

    def __getattr__(self, name):
        if name in _UNGUARDED:
            raise NotImplementedError(f"{name} reads on without this guard")
        return getattr(self._standing() if name in _READS else self._connection, name)


# What reads the result of the last statement, beside the three above; the caller asks again after the last part.
_READS = frozenset(("fetch_df_chunk", "fetch_df", "fetchdf", "df", "fetchnumpy", "to_arrow_table", "description", "rowcount"))
# What hands out a reader of its own, which nothing here can follow.
_UNGUARDED = frozenset(("to_arrow_reader", "fetch_record_batch", "arrow", "pl", "tf", "torch"))
# What leaves an open result whole, or is refused by the engine itself while one is open. Anything else counts as a
# statement that takes its place, whatever a later engine adds.
_HARMLESS = frozenset(("extract_statements", "get_table_names", "query_progress", "register", "unregister",
                       "create_function", "remove_function", "load_extension", "install_extension", "interrupt", "close"))


class Connection:
    """An engine connection whose results cannot end early unseen (``ResultReplaced``). All else is the engine's own."""

    __slots__ = ("_engine", "_turn", "__weakref__")

    def __init__(self, engine):
        # The number of the last statement: a result belongs to one of them.
        self._engine, self._turn = engine, 0

    def execute(self, *args, **kwargs):
        # The place is taken even where the statement fails.
        self._turn += 1
        self._engine.execute(*args, **kwargs)
        return Result(self)

    def execute_on_frame(self, statement, _funds_trace_insert_frame):
        """``execute`` of a statement that reads the data frame by this very name. The engine finds it among the local
        names of whoever calls it, which is this function, and leaves no entry in the catalog."""
        self._turn += 1
        self._engine.execute(statement)
        return Result(self)

    def cursor(self):
        """Another connection to the same instance, with a result of its own."""
        return Connection(self._engine.cursor())

    duplicate = cursor

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in _READS or name in _UNGUARDED or name.startswith("fetch"):
            # Read through the connection, the rows of one statement could pass for those of another.
            raise NotImplementedError(f"{name} belongs to the result of execute()")
        found = getattr(self._engine, name)
        if not callable(found):
            return found

        def call(*args, **kwargs):
            if name not in _HARMLESS:
                self._turn += 1
            given = found(*args, **kwargs)
            return self if given is self._engine else given
        return call

    def __enter__(self):
        self._engine.__enter__()
        return self

    def __exit__(self, *exc):
        return self._engine.__exit__(*exc)


def policy(current, *names):
    """The disabled optimizers ``current`` with ``names``, always those of this module too."""
    disabled = [value for value in current.split(",") if value]
    return ",".join([*disabled, *(name for name in (*DISABLED_OPTIMIZERS, *names) if name not in disabled)])
