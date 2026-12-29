"""One immutable reading of the account keys during ledger comparison.

Short SQL transactions continue to hand the writers' lock back between
statements. A concurrent writer sees only the shared public views. The
reader checks the connection, ledger state and generation before using
its private keys, and the caller still discards a changed case at commit.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import get_ident
from uuid import uuid4

from . import db, financial_membership, native

_KEYS = ContextVar("ledger_comparison_keys", default=None)
_MIN_ROWS = 32768


def _eligible(connection, case_id):
    limit = db.memory_bytes(db._limit_text(connection))
    if limit < 768 * 1024**2:
        return False
    row, = db.q_raw("""select count(*) n, coalesce(sum(strlen(coalesce(payer_account,''))+
        strlen(coalesce(payee_account,''))+strlen(coalesce(self_account,''))),0) chars
        from flows where case_id=?""", [case_id])
    # Three nullable VARCHAR columns, flags and ID. Unchanged numbers
    # need no second copy. Leave most memory to the queries and GUI.
    return row["n"] >= _MIN_ROWS and row["n"] * 96 + row["chars"] <= min(limit // 5, 384 * 1024**2)


@contextmanager
def reading(case_id):
    from .account_identity import _written
    if native.core is None or db.in_read_snapshot() or _KEYS.get() is not None:
        yield
        return
    name = "_ledger_comparison_" + uuid4().hex
    changed, replacements, original = [], [], []
    for end in ("payer", "payee", "self"):
        key = end + "_account"
        changed.append(f"{key} is distinct from raw_{key} as {end}_changed")
        changed.append(f"case when {key} is distinct from raw_{key} then {key} end as {end}_key")
        replacements.append(f"case when p.{end}_changed then p.{end}_key else f.{key} end as {key}")
        original.append(f"f.{key} raw_{key}")
    with db.import_transaction(single_thread=True) as con:
        before = _written(case_id)
        enabled = bool(before[0]) and _eligible(con, case_id)
        direct = None
        if enabled:
            with financial_membership.fixed(case_id):
                direct = financial_membership.unmapped(case_id)
        if enabled and not direct:
            # This projection contains exactly the active record IDs. A
            # missing raw number and a number that became blank differ.
            db.x(f"""create temp table {name} as select id,{','.join(changed)}
                    from ledger_key_flows where case_id=?""", [case_id])
    if not enabled:
        yield
        return
    # Both alternatives have the same revision lease. A writer adding
    # even the first alias forces the next read through the public view.
    view = direct or f"""(select f.* replace({','.join(replacements)}),{','.join(original)}
        from main.flows f join temp.main.{name} p on p.id=f.id where f.case_id={int(case_id)})"""
    token = _KEYS.set((get_ident(), con, case_id, before, view))
    try:
        yield
    finally:
        _KEYS.reset(token)
        # The shared connection can have been closed while stopping the
        # program. Never reopen a database to remove a temporary table.
        with db._lock:
            if not direct and db._con is con and not db._closed:
                con.execute(f"drop table if exists temp.main.{name}")


def statement(sql, params):
    """Called only for the comparison module's own SQL, under its lock."""
    binding = _KEYS.get()
    if not binding or "ledger_key_flows" not in sql:
        return sql
    thread, con, case, before, view = binding
    # Substitute only known, explicitly case-bound clauses. A query for
    # another case (including a second branch of a UNION) reads live keys.
    source = "ledger_key_flows where case_id=?"
    if not isinstance(params, (list, tuple)) or sql.count("ledger_key_flows") != sql.count(source):
        return sql
    pos = sql.find(source)
    while pos != -1:
        index = sql.count("?", 0, pos)
        if index >= len(params) or params[index] != case:
            return sql
        pos = sql.find(source, pos + len(source))
    from .account_identity import _written
    if (not db._lock._is_owned() or db.in_read_snapshot() or thread != get_ident()
            or db._con is not con or _written(case) != before):
        return sql
    return sql.replace("ledger_key_flows", view)


@contextmanager
def rows(sql, params, **kwargs):
    with db.read_lock(), db.raw_rows(statement(sql, params), params, **kwargs) as values:
        yield values
