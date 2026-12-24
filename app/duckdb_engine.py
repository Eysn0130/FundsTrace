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
    return duckdb.connect(database, config=config, **options)


def policy(current, *names):
    """The disabled optimizers ``current`` with ``names``, always those of this module too."""
    disabled = [value for value in current.split(",") if value]
    return ",".join([*disabled, *(name for name in (*DISABLED_OPTIMIZERS, *names) if name not in disabled)])
