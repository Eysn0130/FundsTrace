"""What accounts paid each other, as a canvas states it on the relations between them.

The canvas and every other place that states such a figure read it here, so they cannot differ: ``records``
chooses the records and ``funds_projection.graph_summaries``, the canvas's own sum, adds them up.
"""
from collections import defaultdict
from decimal import Decimal, localcontext

from . import db, funds_projection, transaction_time
from .counterparty import leaf_source

# Each record beside the payment it was identified as; a record identified as none is absent.
PAYMENTS = """select flow_id,'event '||event_id::varchar payment from event_members where case_id=? and status='confirmed'
    union all select unnest([flow_id,kept_id]),'record '||kept_id::varchar from fact_fold_members where case_id=?"""


def records(case_id, canvas_id=None):
    """``(sql, params)``: the records counted on a canvas, or in the whole case where ``canvas_id`` is None.

    A counterparty known by name only is keyed by its leaf under the own account (F37)."""
    if canvas_id is None:
        return leaf_source("select f.* from effective_flows f where f.case_id=?"), [case_id]
    return leaf_source("""select f.* from effective_flows f join tracked_flows t
        on t.case_id=f.case_id and t.flow_id=f.id
        where f.case_id=? and t.canvas_id=?"""), [case_id, canvas_id]


def within(clauses, params, include_undated):
    """The condition a window sets on records ``f``: its clauses, and whether a record without a time is inside."""
    if clauses:
        return " and ((" + " and ".join(clauses) + ")" + (" or f.trade_time is null)" if include_undated else ")"), list(params)
    return "" if include_undated else " and f.trade_time is not null", []


def relation_totals(case_id, account, counterparty, direction, **selection):
    """The payments one side made the other: ``{cnt, amount_totals, total, undecided_groups}``.

    ``account`` and ``counterparty`` are account keys as the canvas's nodes carry them, or collections of
    them (one party's several accounts). ``direction`` "out" is what the account paid the counterparty,
    "in" what it was paid; the two are never added together. ``selection`` is that of ``all_relation_totals``."""
    if direction not in ("out", "in"):
        raise ValueError("direction must be out or in")
    one, other = ({side} if isinstance(side, str) else set(side) for side in (account, counterparty))
    payers, payees = map(sorted, (one, other) if direction == "out" else (other, one))
    with db.read_lock():
        source, params, currency = _selected(case_id, **selection)
        # Which record represents a payment depends on all its records inside the selection, and on no others.
        involved = [row["id"] for row in db.q_raw(f"""with payments as ({PAYMENTS}), named as (
                select f.id from ({source}) f where f.payer_account in (select unnest(?::varchar[]))
                    and f.payee_account in (select unnest(?::varchar[])))
            select id from named union select q.flow_id from payments p join payments q on q.payment=p.payment
                where p.flow_id in (select id from named)""", [case_id, case_id, *params, payers, payees])]
        source, params = _among(source, params, involved)
        found = {pair: figures for pair, figures in _relations(source, params, currency, sorted({*payers, *payees})).items()
                 if pair[0] in payers and pair[1] in payees}
        undecided = _undecided(case_id, source, params, currency)
        [groups] = funds_projection.undecided_among(case_id, [[fact for pair in found for fact in undecided.get(pair, ())]])
    return {**_together(found.values()), "undecided_groups": groups}


def all_relation_totals(case_id, *, canvas_id=None, start=None, end=None, include_undated=True, currency=None, flow_ids=None):
    """Every relation at once: ``[{payer, payee, cnt, amount_totals, total, undecided_groups}]``.

    A side is None where no record names it (cash, a fee): the canvas shows those as the other side's
    subtotal. Both are for moves inside one account that state no way (own_transfers), all such accounts on
    one row. So the rows add up to the whole selection, each payment on one of them.

    Without ``canvas_id`` the whole case is read, with it exactly what that canvas draws. Both bounds belong
    to the window, a date-only end to its last instant. ``currency`` "" is the unstated one. ``flow_ids``
    keeps only those records, for a condition of the caller's own (an amount, a summary's words).

    A payment stated by both ledgers counts once, on the relation of the record that represents it inside the
    selection. Records not yet decided to be one payment count apart: ``undecided_groups`` is how many such
    groups a row holds. An amount no record states leaves its currency's total None, never short."""
    with db.read_lock():
        source, params, currency = _selected(case_id, canvas_id=canvas_id, start=start, end=end,
                                             include_undated=include_undated, currency=currency, flow_ids=flow_ids)
        found = _relations(source, params, currency)
        undecided = _undecided(case_id, source, params, currency)
        groups = dict(zip(undecided, funds_projection.undecided_among(case_id, list(undecided.values()))))
    return [{"payer": payer, "payee": payee, **_together([figures]), "undecided_groups": groups.get((payer, payee), 0)}
            for (payer, payee), figures in sorted(found.items(), key=lambda item: tuple(side or "" for side in item[0]))]


def _among(source, params, flow_ids):
    return f"select f.* from ({source}) f where f.id in (select unnest(?::bigint[]))", [*params, sorted(set(map(int, flow_ids)))]


def _selected(case_id, *, canvas_id=None, start=None, end=None, include_undated=True, currency=None, flow_ids=None):
    source, params = records(case_id, canvas_id)
    clause, bounds, basis = transaction_time.window(start, end, "f")
    if basis == "utc" and not db.q_raw(f"select 1 from ({source}) f where f.trade_time_utc is not null limit 1", params):
        raise ValueError("time_basis_incomparable")  # no record of the selection has a stated zone to compare
    condition, bounds = within([clause] if clause else [], bounds, include_undated)
    source, params = f"select f.* from ({source}) f where true{condition}", [*params, *bounds]
    if flow_ids is not None:
        source, params = _among(source, params, flow_ids)
    return source, params, currency


def _relations(source, params, currency, accounts=None):
    """``{(payer, payee): {cnt, amount_totals}}`` of a selection, from the canvas's own sum."""
    _, ledger = funds_projection.graph_summaries(source, params, accounts=accounts)
    relations = defaultdict(list)
    for (kind, payer, payee), figures in ledger.items():
        if kind == 0:
            relations[payer or None, payee or None].append(figures)
    relations = {pair: _together(figures) for pair, figures in relations.items()}
    if currency is None:
        return relations
    counts = {(row["payer"], row["payee"]): row["n"] for row in db.q_raw(funds_projection.cte(source) + """
        select nullif(payer_account,'') payer,nullif(payee_account,'') payee,count(*) n
        from ordinary_facts where coalesce(currency,'')=? group by 1,2""", [*params, currency])}
    return {pair: {"cnt": counts[pair], "amount_totals": [item for item in figures["amount_totals"] if item["currency"] == currency]}
            for pair, figures in relations.items() if pair in counts}


def _undecided(case_id, source, params, currency):
    """``{(payer, payee): facts}``, a fact as its records, for the records in groups nobody has decided."""
    from . import same_side_pairs
    waiting = {row["flow_id"] for row in db.q_raw("""select m.flow_id from mirror_groups g
        join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
        where g.case_id=? and g.verdict is null""", [case_id])}
    waiting |= {int(flow_id) for group in same_side_pairs.undecided_groups(case_id) for flow_id in group["member_ids"]}
    if not waiting:
        return {}
    facts = defaultdict(lambda: defaultdict(list))
    for row in db.q_raw(funds_projection.cte(source) + """, placed as (
            select id,coalesce(fact_currency,'') currency,first_value(id) over w fact,
                first_value(payer_account) over w payer,first_value(payee_account) over w payee
            from _funds_ranked window w as (partition by fact_event_id,
                case when fact_event_id is null then coalesce(fact_rep_id,id) end
                order by _funds_rank rows between unbounded preceding and unbounded following))
            select id,fact,nullif(payer,'') payer,nullif(payee,'') payee from placed
            where id in (select unnest(?::bigint[])) and (?::varchar is null or currency=?)""",
            [*params, sorted(waiting), currency, currency]):
        facts[row["payer"], row["payee"]][row["fact"]].append(row["id"])
    return {pair: list(records.values()) for pair, records in facts.items()}


def _together(relations):
    """Several relations' figures as one: each payment stands on one of them only."""
    count, totals = 0, {}
    with localcontext() as context:
        context.prec = 50
        for relation in relations:
            count += relation["cnt"]
            for item in relation["amount_totals"]:
                before = totals.get(item["currency"], Decimal(0))
                totals[item["currency"]] = (None if before is None or item["amount"] is None
                                            else before + Decimal(item["amount"]))
        amounts = [{"currency": currency, "amount": None if amount is None else f"{amount:.2f}"}
                   for currency, amount in sorted(totals.items())]
    return {"cnt": count, "amount_totals": amounts,
            "total": "0.00" if not count else amounts[0]["amount"] if len(amounts) == 1 and amounts[0]["currency"] else None}
