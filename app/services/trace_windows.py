"""Collect all potential automatic anchors once per committed interpretation.

The Rust index never answers a tracing question. For each chunk, fetch the
current registration set and current anchor rows inside the writer's
transaction. Adjudication, original verification and removals stay there too.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta

from app import db, native, scoped_flows, transaction_time

_CURRENT = ContextVar("trace_drawing", default=None)
_DECLARED = ContextVar("trace_mains", default=None)
_EPOCH = datetime(1970, 1, 1)
_MICROSECOND = timedelta(microseconds=1)
_SMALL = 4096


@contextmanager
def drawing():
    """One refresh, on this execution context only. Never reuse across jobs."""
    token = _CURRENT.set({})
    declarations = _DECLARED.set({})
    try:
        yield
    finally:
        _CURRENT.reset(token)
        _DECLARED.reset(declarations)


def mains(case_id):
    """The main account projection is determined by the declarations and
    the committed ledger reading. Check both after every writer handoff.
    A missing generation can never authorize reuse.
    """
    active = _DECLARED.get()
    stamp = None
    if active is not None and native.core is not None:
        rows = db.q_raw("""select c.created_at,a.revision,
            (select list(account order by account) from main_accounts where case_id=?) accounts
            from cases c join analysis_state a on a.case_id=c.id where c.id=?""", [case_id, case_id])
        if rows and rows[0]["revision"]:
            stamp = (case_id, rows[0])
            if active.get("stamp") == stamp:
                return active["mains"]
    result = sorted(row["account"] for row in db.q_raw(
        "select account from effective_main_accounts where case_id=?", [case_id]))
    if active is not None:
        active.clear()
        if stamp is not None:
            active.update(stamp=stamp, mains=result)
    return result


def _binding(case_id, mains):
    current = _CURRENT.get()
    if current is None:
        return {}
    rows = db.q_raw("""select created_at,revision from cases c join analysis_state a on a.case_id=c.id
        where c.id=?""", [case_id])
    if not rows or not rows[0]["revision"]:
        current.clear()
        return {}
    change = (case_id, rows[0]["created_at"], rows[0]["revision"], tuple(mains))
    if current.get("change") != change:
        current.clear()
        current["change"] = change
    return current


def _spelled(row):
    *values, text = row
    if not text:
        return (*values, None)
    stamp = transaction_time.clock({"trade_time": text})
    return (*values, (stamp - _EPOCH) // _MICROSECOND)


def _read(case_id, mains, active=None):
    """The complete ledger of each possible payer or payee, all currencies.

    For a small change the other ledgers can be omitted only after finding
    *all* the batch's folded mates and both ends of their effective rows.
    """
    table = db.case_flows(case_id) if active is None else scoped_flows.of(case_id, sorted(active))
    windows = native.core.TraceWindows(mains)
    if active is None and _CURRENT.get() is not None:
        windows.navigate([r["flow_id"] for r in db.q_raw("""select flow_id from own_transfers
            where case_id=? and direction='unknown' and own""", [case_id])])
    with db.raw_rows(f"""select id,payer_account,payee_account,self_account,currency,
        epoch_us(trade_time),epoch_us(trade_time_utc),cast(amount::decimal(20,2)*100 as bigint),
        case when trade_time_utc is null then nullif(trade_time_original,'') end from {table}""",
                     batches=True) as rows:
        for batch in rows:
            if any(row[-1] for row in batch):
                batch = [_spelled(row) if row[-1] else row for row in batch]
            windows.extend(batch)
    if active is None:
        with db.raw_rows("select flow_id,kept_id from fact_fold_members where case_id=?",
                         [case_id], batches=True) as rows:
            for batch in rows:
                windows.folds(batch)
        from app import ledger_navigation
        for events, links in (
            (False, f"select flow_id,kept_id from {ledger_navigation.SAME_PAYMENT} where case_id=?"),
            (True, """select flow_id,min(flow_id) over (partition by event_id) from event_members
                where case_id=? and status='confirmed' and event_id is not null"""),
        ):
            with db.raw_rows(links, [case_id], batches=True) as rows:
                for batch in rows:
                    windows.proofs(events, batch)
    windows.seal()
    return windows


def _small(case_id, batch_id, named, mains):
    """Return None to use the full index. _SMALL affects cost only."""
    from .tracing import _fold_mates
    if len(named) > 8 or len(named) == len(mains):
        return None
    sql, params = "select id from flows where case_id=? and batch_id=?", [case_id, batch_id]
    if named:
        sql += f""" union all select id from {scoped_flows.of(case_id, named)}
            where payer_account in (select unnest(?::varchar[])) or payee_account in (select unnest(?::varchar[]))"""
        params += [named, named]
    ids = db.q_raw(f"{sql} limit {_SMALL + 1}", params)
    if len(ids) > _SMALL:
        return None
    selected = _fold_mates(case_id, [row["id"] for row in ids])
    if not selected:
        return []
    related = db.q_raw("""select id,payer_account,payee_account,self_account from effective_flows_among(?,?)
        where payee_account in (select unnest(?::varchar[])) and payer_account is distinct from payee_account""",
                       [case_id, sorted(selected), mains])
    main_set, active = set(mains), set()
    for row in related:
        if row["self_account"] == row["payee_account"] or not row["self_account"]:
            active.add(row["payee_account"])
        if row["payer_account"] in main_set:
            active.add(row["payer_account"])
    if not active:
        return []
    windows = _read(case_id, mains, active)
    windows.include([(row["id"],) for row in related])
    return windows.questions([])


def _questions(case_id, batch_id, named, mains, current):
    if "book" not in current:
        local = _small(case_id, batch_id, named, mains)
        if local is not None:
            return local
        current["book"] = _read(case_id, mains)
    windows = current["book"]
    if len(named) != len(mains):
        # A batch can include a row hidden by a fold. Read its physical
        # IDs even if the projection has no effective record for that ID.
        with db.raw_rows("select id from flows where case_id=? and batch_id=?",
                         [case_id, batch_id], batches=True) as rows:
            for batch in rows:
                windows.include(batch)
    return windows.questions(named)


def _ordered(case_id, ids):
    # SQL's exact DECIMAL(18,2) spelling is the public money_string.
    # DuckDB orders UTF-8 strings by their bytes, as Python orders Unicode.
    # Materialise full rows only for the five decisions due in this chunk.
    if len(ids) < 2:
        return ids
    with db.raw_rows("""select id from effective_flows_among(?,?)
        order by coalesce(nullif(trade_time_original,''),cast(trade_time as varchar),'None'),
            coalesce(cast(amount as varchar),'None'),coalesce(payer_account,''),coalesce(payee_account,''),
            coalesce(trade_no,''),id""", [case_id, ids], batches=True) as rows:
        return [key for batch in rows for key, in batch]


def candidates(case_id, batch_id, named, mains, registered, limit, owe, *, empty=None):
    """Exactly the next complete chunk, and the total still unregistered."""
    from .tracing import _anchor
    current = _binding(case_id, mains)
    scope = (batch_id, tuple(named))
    if current.get("scope") != scope:
        ids = _questions(case_id, batch_id, named, mains, current)
        if empty is not None and "change" in current and "book" in current:
            from app import ledger_navigation
            current["impossible"] = set(current["book"].impossible(ids, ledger_navigation.EXACT_SUM_LIMIT))
        else:
            current.pop("impossible", None)
        if not current or "change" not in current:
            ids = [key for key in ids if key not in registered]
            if owe and len(ids) > limit:
                return [], len(ids)
        current["ids"] = _ordered(case_id, ids)
        current["scope"] = scope
    keys = [key for key in current["ids"] if key not in registered]
    size = len(keys)
    if not keys or (owe and size > limit) or not limit:
        return [], size
    batch = keys[:limit]
    if empty is not None and (impossible := current.get("impossible")):
        # Human judgments, including sleeping ones, take precedence
        # over the amount rule. They are read on every chunk.
        skip = impossible.intersection(batch)
        if skip:
            skip.difference_update(row["anchor_id"] for row in db.q_raw("""select anchor_id from trace_judgments
                where case_id=? and direction='target' and anchor_id in (select unnest(?::bigint[]))""",
                [case_id, sorted(skip)]))
            empty.extend(key for key in batch if key in skip)
            batch = [key for key in batch if key not in skip]
    if not batch:
        return [], size
    rows = _anchors(case_id, current, batch, keys)
    return [rows[key] for key in batch], size


def unchanged(case_id, steps):
    """Already empty automatic steps that provably still draw nothing.

    An old drawing, a dot, a review lease, a receipt, a withdrawal reason
    or a judgment always goes through the normal decision and revocation.
    The empty registration stays in trace_requests in its original scope.
    """
    from app import ledger_navigation
    if not steps or native.core is None or _CURRENT.get() is None:
        return set()
    current = _binding(case_id, mains(case_id))
    if "book" not in current:
        return set()
    ids = [row["anchor_id"] for row in db.q_raw("""select r.anchor_id from trace_requests r
        where r.case_id=? and r.canvas_id=0 and r.direction='target' and r.origin='auto'
            and r.drawn_ids='[]' and r.withdrawn is null and r.review_nonce is null and r.route_receipt_json is null
            and not exists(select 1 from trace_pending p where p.case_id=r.case_id and p.canvas_id=r.canvas_id
                and p.anchor_id=r.anchor_id and p.direction=r.direction)
            and not exists(select 1 from trace_judgments j where j.case_id=r.case_id
                and j.anchor_id=r.anchor_id and j.direction=r.direction)""", [case_id])]
    return set(current["book"].impossible(ids, ledger_navigation.EXACT_SUM_LIMIT))


def _anchors(case_id, current, ids, following):
    from .tracing import _anchor
    if "book" in current and "change" in current:
        page = current.get("anchors", {})
        if all(key in page for key in ids):
            return page
        ids = sorted(set(ids) | set(following[:512]))
    # Copy all anchor fields for the few records nearby. None of the
    # decisions, judgments, untracked entries or requests are cached.
    page = {row["id"]: _anchor(row) for row in db.q(
        "select f.*,cast(trade_time as varchar) _precise_time from effective_flows_among(?,?) f", [case_id, ids])}
    current["anchors"] = page
    return page


@contextmanager
def automatic(case_id, account, anchor, direction):
    from app import trace_navigation
    current = _CURRENT.get()
    if (not current or "book" not in current or direction != "target" or not account
            or anchor.get("self_account") != account or account not in current["change"][3]
            or _binding(case_id, mains(case_id)).get("book") is None):
        yield
        return
    with trace_navigation.reading(case_id, account, current):
        yield
