"""Bound the work *before* projecting all names and cards for one question.

The original ID, calendar clock, currency and amount are invariant across
source exclusions and endpoint projection. Use only those fields to find
a superset. The full original predicate still runs on the current effective
rows including every competing ledger and alias. The two steps share the
caller's lock or private committed snapshot. No result survives a question.
"""
from ... import db, scoped_flows

_LIMIT = 16_384


def selected(case_id, sql, params, *, ids=None, predicate=None, values=()):
    """The limit chooses a plan, never a prefix of the evidence."""
    with db.read_lock():
        if ids is None:
            if not predicate:
                raise ValueError("A closed question requires a record selection")
            ids = [r["id"] for r in db.q_raw(f"""select id from flows where case_id=?
                    and ({predicate}) limit {_LIMIT + 1}""", [case_id, *values])]
        if not ids:
            return []
        source = scoped_flows.among(case_id, ids) if len(ids) <= _LIMIT else db.case_flows(case_id)
        return db.q_raw(sql.replace("from effective_flows ", f"from {source} "), params)


def by_id(case_id, sql, ids):
    return selected(case_id, sql, [case_id, ids], ids=ids)


def amount(case_id, sql, params, currency, money):
    # Never prefilter an account by its raw number. A different card,
    # another original spelling, or a resolved endpoint may refer to it.
    return selected(case_id, sql, params, predicate="currency=? and amount=cast(? as decimal(18,2))",
                    values=(currency, money))
