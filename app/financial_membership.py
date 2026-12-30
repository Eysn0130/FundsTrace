"""Reuse source admission inside one uninterrupted, single-case operation.

The registered journals, raw records, links and cancellations stay fixed in
these phases. Endpoints, aliases, identities and folds can change. Never
cache a projected value or stamp: each query applies the live view again.
The writers' lock or a single private reader must cover the entire scope.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from threading import get_ident

from . import native

_MIN_ROWS = 64
_MAX_EXCLUDED = 65_536
_MAX_COINCIDING = 65_536
_SCOPE = ContextVar("frozen_financial_membership", default=None)


def install(connection, qualified, case_projection, key_projection, ledger_changes):
    """Use the same readers for the keys and the final endpoints."""
    connection.execute("""create or replace macro scoped_source_rows(cid,excluded_ids) as table
        select f.* from main.flows f anti join (select unnest(excluded_ids::bigint[]) id) missing
            on f.id=missing.id where f.case_id=cid""")
    for name, sql, text in (("scoped_case_rows", case_projection, "case_source_effective_flows(cid)"),
                            ("scoped_ledger_keys", key_projection, "source_effective_flows")):
        original = "from " + text + " f"
        if sql.count(original) != 1:
            raise RuntimeError("The scoped projection must have one source reader")
        sql = sql.replace(original, "from scoped_source_rows(cid,excluded_ids) f")
        connection.execute(f"create or replace macro {name}(cid,excluded_ids) as table " + qualified(connection, sql))
    # With no key changes before ledger interpretation, this is the
    # exact subset of effective_flows needed for the two mirror probes.
    from . import own_transfers
    base = """with keyed as (
        select f.case_id,f.id,f.amount,f.currency,f.self_name,f.payer_account,f.payee_account,f.self_account,
               f.payer_account raw_payer_account,f.payee_account raw_payee_account,
               ot.direction _moved,ot.own _own
        from scoped_source_rows(cid,excluded_ids) f
        left join own_transfers ot on ot.case_id=f.case_id and ot.flow_id=f.id)"""
    sql = own_transfers.sql_projection(base + ledger_changes)
    connection.execute("create or replace macro scoped_mirror_keys(cid,excluded_ids) as table "
                       + qualified(connection, sql))

    # For pair display the original cell, each displayed spelling and
    # the effective account are separate. Even without aliases, apply
    # all ledger restatements and internal movements to the keys.
    members = """with keyed as (
        select f.*, f.payer_account raw_payer_account, f.payee_account raw_payee_account,
               f.self_account raw_self_account, f.payer_account payer_display_account,
               f.payee_account payee_display_account, f.self_account self_display_account,
               null::varchar payer_card, null::varchar payee_card, null::varchar self_card,
               null::varchar self_source_card, ot.direction _moved, ot.own _own
        from case_uncancelled_flows(cid) f
        left join own_transfers ot on ot.case_id=f.case_id and ot.flow_id=f.id)"""
    sql = own_transfers.sql_projection(members + ledger_changes)
    connection.execute("create or replace macro unmapped_pair_rows(cid) as table " + qualified(connection, sql))


def _connection():
    from . import db
    if db.in_read_snapshot():
        return db._read_state.connection
    if db._lock._is_owned():
        return db._con
    return None


@dataclass
class _Selection:
    thread: int
    case: int
    connection: object
    omitted: str
    transaction: object
    cancelled: bool
    cache: dict = field(default_factory=dict)
    active: bool = True


def _transaction():
    from . import db
    state = db._transaction_state
    return state.after if getattr(state, "depth", 0) else None


def _binding(case_id):
    snapshot = _SCOPE.get()
    if (snapshot and snapshot.active and case_id is not None and snapshot.case == int(case_id)
            and snapshot.thread == get_ident() and snapshot.connection is _connection()
            and snapshot.transaction is _transaction()):
        return snapshot


def scoped(case_id, name):
    if snapshot := _binding(case_id):
        return f"{name}({snapshot.case},'{snapshot.omitted}'::bigint[])"


def physical_page(case_id):
    """List originals, keeping the counted set separate in the same read.

    In the absence of legacy cancellations the only exclusions are
    non-financial ledger rows and statement returns. Both sets appear
    in visible_ledger_index. Otherwise each excluded id needs its own
    visible witness. The payload reader still resolves every page row.
    """
    snapshot = _binding(case_id)
    if not snapshot:
        return
    listed = f"select f.* from main.flows f where f.case_id={snapshot.case}"
    if snapshot.cancelled and snapshot.omitted != "[]":
        listed += f""" and (f.id not in (select unnest('{snapshot.omitted}'::bigint[]))
            or exists (select 1 from visible_ledger_index v
                       where v.case_id=f.case_id and v.flow_id=f.id))"""
    return listed, scoped(case_id, "scoped_source_rows")


def source_cache(case_id):
    """Only immutable journal facts of the current write. In particular,
    never hold resolved keys, event or mirror membership or a user decision."""
    snapshot = _binding(case_id)
    if snapshot and snapshot.transaction is not None:
        return snapshot.cache


def _has_mappings(case_id):
    from . import db
    # The card view can emit nothing without either an original card
    # or a live mirror alias. Test both before building its joins.
    return bool(db.q_raw("""select 1 from account_spellings where case_id=?
             union all select 1 from account_partials where case_id=?
             union all select 1 from resolved_endpoints where case_id=?
             union all select 1 from mirror_card_aliases where case_id=?
             union all select 1 from flow_source_cards where case_id=? limit 1""", [case_id] * 5))


def pair_members(case_id, ids):
    """Projection for exactly these IDs, only under the caller's current view."""
    from . import counterparty, db
    if native.core is None or _connection() is None or not ids or len(ids) > _MAX_EXCLUDED:
        return
    if _has_mappings(case_id) or db.q_raw("""select 1 from import_records
            where case_id=? and disposition='cancelled' limit 1""", [case_id]):
        return
    if db.q_raw(f"""select 1 from flows where case_id=? and id in (select unnest(?::bigint[]))
             and id between ?::bigint and ?::bigint
             and ({counterparty.sql_is_placeholder("payer_account")}
                or {counterparty.sql_is_placeholder("payee_account")}) limit 1""",
                [case_id, ids, ids[0], ids[-1]]):
        return
    return f"unmapped_pair_rows({int(case_id)})"


def unmapped(case_id, *, mirror=False):
    """Exact keys in a fixed source scope, for immediate use under its lock.

    Check every live lookup used by account_keys_sql on every call. Only
    the presence of placeholders in the original cells is immutable. A
    single possible replacement sends the whole query to the public rules.
    The mirror probe still applies the ledger and internal-transfer rules.
    """
    from . import counterparty, db
    snapshot = _binding(case_id)
    if not snapshot or not native.core:
        return
    if _has_mappings(case_id):
        return
    if "placeholders" not in snapshot.cache:
        # A non-zero ASCII digit survives removal of punctuation. It
        # cannot occur in a zero run or any of today's placeholder words.
        def possible(field):
            test = counterparty.sql_is_placeholder(field)
            if any(c in "123456789" for word in counterparty.WORDS for c in word):
                return test
            return f"case when regexp_matches({field},'[1-9]') then false else {test} end"

        snapshot.cache["placeholders"] = bool(db.q_raw(f"""select 1 from flows where case_id=?
            and ({possible("payer_account")} or {possible("payee_account")}) limit 1""", [case_id]))
    if snapshot.cache["placeholders"]:
        return
    if mirror:
        return scoped(case_id, "scoped_mirror_keys")
    source = scoped(case_id, "scoped_source_rows")
    return f"""(select f.* exclude(payer_account,payee_account,self_account),
                  f.payer_account,f.payee_account,f.self_account,f.payer_account raw_payer_account,
                  f.payee_account raw_payee_account,f.self_account raw_self_account from {source} f)"""


def coinciding_rows(case_id):
    """Physical IDs that share a possible posting time and amount.

    Only a short list is useful. None requests the unrestricted reading,
    () proves the domain empty. Keys, currencies, balances, directions,
    cancellations and both clock bases still need their usual comparison.
    """
    from . import db
    if not native.core or _transaction() is None or not db._lock._is_owned() or db.in_read_snapshot():
        return
    cache = source_cache(case_id)
    if cache is not None and "coinciding_rows" in cache:
        return cache["coinciding_rows"]
    if cache is None and db.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"] < _MIN_ROWS:
        return
    if db.memory_bytes(db._limit_text(db._con)) < 768 * 1024**2:
        return
    # Send non-finite stamps to the original reader, including its errors.
    if db.q_raw("""select 1 from flows where case_id=?
            and (not isfinite(trade_time) or not isfinite(trade_time_utc)) limit 1""", [case_id]):
        return
    # Each selected key supplies at least two rows, so either limit
    # overflowing necessarily selects the full path. Include null groups.
    rows = db.q_raw(f"""with repeated as materialized (
            select coalesce(trade_time_utc,trade_time) moment,amount from flows where case_id=?
            group by all having count(*)>1 limit {_MAX_COINCIDING + 1})
        select f.id from flows f semi join repeated r
            on coalesce(f.trade_time_utc,f.trade_time) is not distinct from r.moment
           and f.amount is not distinct from r.amount
        where f.case_id=? limit {_MAX_COINCIDING + 1}""", [case_id, case_id])
    selected = tuple(row["id"] for row in rows) if len(rows) <= _MAX_COINCIDING else None
    if cache is not None:
        cache["coinciding_rows"] = selected
    return selected


@contextmanager
def fixed(case_id):
    """Take the complement of the complete, unfiltered financial view.

    The ceiling is a planning choice only. If rejection is dense the caller
    uses the public view throughout. A new request cannot reuse an old set.
    """
    from . import db
    connection = _connection()
    if (not native.core or connection is None or scoped(case_id, "scoped_source_rows")
            or db.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"] < _MIN_ROWS):
        yield
        return
    cancelled = db.q_raw("select 1 from import_records where case_id=? and disposition='cancelled' limit 1", [case_id])
    if cancelled:
        rows = db.q_raw(f"""select f.id from flows f anti join case_source_effective_flows(?) x
            on x.id=f.id where f.case_id=? limit {_MAX_EXCLUDED + 1}""", [case_id, case_id])
    else:
        # No cancellation CTE can start without a cancelled record.
        rows = db.q_raw(f"""select f.id from flows f join source_ledger_index i on i.case_id=f.case_id and i.flow_id=f.id
            where f.case_id=? and (f.amount<=0 or coalesce(f.payer_account,'')='' and coalesce(f.payee_account,'')='')
            union all select flow_id from statement_reversal_links where case_id=?
            limit {_MAX_EXCLUDED + 1}""", [case_id, case_id])
    if len(rows) > _MAX_EXCLUDED:
        yield
        return
    # Only signed integer IDs from this transaction enter the typed
    # literal. No user text, and no long series of bound scalar parameters.
    omitted = "[" + ",".join(str(int(item["id"])) for item in rows) + "]"
    selection = _Selection(get_ident(), int(case_id), connection, omitted, _transaction(), bool(cancelled))
    token = _SCOPE.set(selection)
    try:
        yield
    finally:
        selection.active = False
        selection.cache.clear()
        _SCOPE.reset(token)


def changed(case_id):
    """Stop using a frozen set after the writer changes financial membership."""
    if snapshot := _binding(case_id):
        snapshot.active = False
        snapshot.cache.clear()


def during_rebuild(operation):
    @wraps(operation)
    def run(case_id, *args, **kw):
        with fixed(case_id):
            return operation(case_id, *args, **kw)
    return run
