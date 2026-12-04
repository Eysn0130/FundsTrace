"""Bounded chronological exploration using source evidence, never import IDs."""
from datetime import datetime, time, timedelta
from itertools import groupby

from . import db, event_resolution, principal_ledger, transaction_time
import re

MAX_NEIGHBORS = 4096


def _ordered_group(group, account, metadata):
    """A posting sequence is local to one own ledger and currency."""
    if len(group) <= 1:
        return list(group)
    if any(row.get("self_account") != account for row in group):
        return None
    currencies = {row.get("currency") or "" for row in group}
    if len(currencies) != 1 or next(iter(currencies)).strip().casefold() in principal_ledger.UNKNOWN_CURRENCIES:
        return None
    ordered = principal_ledger.source_order([{**row, "id": str(row["id"])} for row in group], metadata)
    by_id = {str(row["id"]): row for row in group}
    return [by_id[row["id"]] for row in ordered] if ordered is not None else None


LIMITED = "limited"


def _anchor_day(case_id, anchor, source, params):
    """A bare anchor's whole day when clocks do not order it against the anchor, else None.

    ``source`` is the candidates' ``from ... where ...`` clause. A record with no
    proved time of day (time_precision.day_only: a date, or a midnight without an
    offset) lies somewhere in its day, so on the anchor's day it and the anchor
    are ordered only by posting evidence, as a tie. Such a day is read whole here
    and kept out of the nearest-N ranks of the other days, so however many
    records it holds they neither take those ranks nor are left out. Returns
    LIMITED past MAX_NEIGHBORS; ``ties`` are the rows at another time tied with
    the anchor (rows at its own time are ties already).
    """
    from . import time_precision
    if anchor.get("trade_time_utc") is not None or not anchor.get("trade_time"):
        return None
    start = datetime.combine(transaction_time.parsed(anchor["trade_time"]).date(), time.min)
    midnights = _query("select f.id, f.trade_time_utc, cast(trade_time as varchar) _precise_time " + source +
                       " and trade_time=cast(? as timestamp) limit ?", [*params, start, MAX_NEIGHBORS + 1])
    if len(midnights) > MAX_NEIGHBORS:
        return LIMITED
    dated = time_precision.day_only(case_id, {
        **{int(row["id"]): row["_precise_time"] for row in midnights if row["trade_time_utc"] is None},
        int(anchor["id"]): anchor["trade_time"]})
    if not dated:
        return None
    end = start + timedelta(days=1)
    rows = _query("select f.*, cast(trade_time as varchar) _precise_time " + source +
                  " and trade_time>=cast(? as timestamp) and trade_time<cast(? as timestamp) order by trade_time,id limit ?",
                  [*params, start, end, MAX_NEIGHBORS + 1])
    if len(rows) > MAX_NEIGHBORS:
        return LIMITED
    for row in rows:
        row["trade_time"] = row.pop("_precise_time")
    ties = {int(row["id"]) for row in rows if row["trade_time"] != anchor["trade_time"] and int(row["id"]) != int(anchor["id"])
            and (int(anchor["id"]) in dated or int(row["id"]) in dated)}
    return {"start": start, "end": end, "rows": rows, "ties": ties}


def _open_cut(case_id, anchor, source, params, selected):
    """Whether a full nearest-N selection was cut inside a day holding a record with no proved time of day.

    ``selected`` runs nearest first. Every chosen record lies on its side of the
    anchor; but a record of the cut day with no proved time of day may be nearer
    than a chosen one of that day, so the cut is not proved when that day holds
    another record. The day is read from the ledger, not from the ranked rows,
    which may stop before it ends.
    """
    from . import time_precision
    last = selected[-1]
    if last.get("trade_time_utc") is not None or not last.get("trade_time"):
        return False
    start = datetime.combine(transaction_time.parsed(last["trade_time"]).date(), time.min)
    rows = _query("select f.id, f.trade_time_utc, cast(trade_time as varchar) _precise_time " + source +
                  " and trade_time>=cast(? as timestamp) and trade_time<cast(? as timestamp) limit ?",
                  [*params, start, start + timedelta(days=1), MAX_NEIGHBORS + 1])
    chosen = {str(row["id"]) for row in selected} | {str(anchor["id"])}
    if all(str(row["id"]) in chosen for row in rows):
        return False
    return bool(time_precision.day_only(case_id, {int(row["id"]): row["_precise_time"] for row in rows
                                                   if row["trade_time_utc"] is None
                                                   and transaction_time.parsed(row["_precise_time"]).time() == time.min}))


def context_window(case_id, account, anchor, count, *, own_entry):
    """Select before clipping; unresolved ties are whole groups or explicit gaps.

    Before/after each contain at most count observations. Anchor-time unknown
    peers are shown together only up to 2*count+1, explicitly outside that
    directional quota. Larger ties never select arbitrary imported IDs.
    """
    mixed = _mixed_context(case_id, account, anchor, count)
    if mixed is not None:
        return mixed
    at = transaction_time.text(transaction_time.clock(anchor))
    totals = _query("""select count(*) total,
        count(*) filter(where trade_time < cast(? as timestamp)) earlier,
        count(*) filter(where trade_time is null) undated
        from effective_visible_flows where case_id=? and (payer_account=? or payee_account=?)""",
        [at, case_id, account, account])[0]
    output = {"rows": [anchor], "total": totals["total"], "pos": None,
              "ordering": {"status": "unknown", "reasons": ["anchor_time_unknown"]}}
    if not at:
        return output
    source = "from effective_visible_flows f where case_id=? and (payer_account=? or payee_account=?)"
    params = [case_id, account, account]
    # A day whose records the clocks cannot order against the anchor is read whole, apart from the ranks.
    day = _anchor_day(case_id, {**anchor, "trade_time": at}, source, params)
    if day == LIMITED:
        return {**output, "ordering": {"status": "limited", "reasons": ["neighbor_interval_resource_limit"]}}
    outside, outside_params = ((" and (trade_time<cast(? as timestamp) or trade_time>=cast(? as timestamp))",
                                [day["start"], day["end"]]) if day else ("", []))
    rows = _query("""with candidates as (
        select f.*, cast(trade_time as varchar) _precise_time,
          dense_rank() over(partition by trade_time < cast(? as timestamp)
            order by abs(epoch(trade_time)-epoch(cast(? as timestamp)))) time_rank
        """ + source + """ and trade_time is not null""" + outside + """)
        select * from candidates where time_rank<=? order by trade_time,id limit ?""",
        [at, at, *params, *outside_params, count + 1, MAX_NEIGHBORS + 1])
    if len(rows) > MAX_NEIGHBORS:
        return {**output, "ordering": {"status": "limited", "reasons": ["neighbor_interval_resource_limit"]}}
    for row in rows:
        row["trade_time"] = row.pop("_precise_time")
        row.pop("time_rank", None)
    ties = day["ties"] if day else set()
    if day:
        rows = sorted([*rows, *day["rows"]], key=lambda row: (row["trade_time"], int(row["id"])))
    own = own_entry
    metadata = event_resolution.ledger_metadata(case_id, [r["id"] for r in rows] + ([own["id"]] if own else []))
    members = {r["flow_id"]: r for r in event_resolution.members(case_id, [r["id"] for r in rows])}
    event = members.get(str(anchor["id"]), {})
    before, after, peers = [], [], []
    reasons = set()
    for row in rows:
        member = members.get(str(row["id"]), {})
        same_event = event.get("status") == member.get("status") == "confirmed" and event.get("event_id") == member.get("event_id")
        relation = "anchor" if row["id"] == anchor["id"] else "same_transaction" if same_event else None
        if relation is None:
            if row["trade_time"] != at and int(row["id"]) not in ties:
                relation = "before" if row["trade_time"] < at else "after"
            else:
                pair = _ordered_group([own, row], account, metadata) if own and own["id"] != row["id"] else None
                relation = ("before" if pair[0]["id"] == row["id"] else "after") if pair else "same_time"
        row["context_relation"] = relation
        (before if relation == "before" else after if relation == "after" else peers).append(row)
    def nearest(candidates, reverse):
        selected = []
        for _, group in groupby(sorted(candidates, key=lambda r: r["trade_time"], reverse=reverse), key=lambda r: r["trade_time"]):
            group = list(group)
            ordered = _ordered_group(group, account, metadata)
            remaining = count - len(selected)
            if len(group) > remaining and ordered is None:
                reasons.add("neighbor_boundary_order_unknown")
                break
            selected.extend((list(reversed(ordered)) if reverse else ordered)[:remaining] if ordered is not None else group)
            if len(selected) == count:
                if _open_cut(case_id, anchor, source, params, selected):
                    reasons.add("neighbor_boundary_order_unknown")
                break
        return list(reversed(selected)) if reverse else selected
    earlier, later = nearest(before, True), nearest(after, False)
    if any(r["context_relation"] == "same_time" for r in peers):
        reasons.add("posting_order_unknown")
    if len(peers) > 2 * count + 1:
        peers = [row for row in peers if row["id"] == anchor["id"]]
        reasons.add("anchor_tie_window_limit")
    if totals["undated"]:
        reasons.add("undated_context_entries")
    if reasons & {"posting_order_unknown", "anchor_tie_window_limit"}:
        position = None
    elif day:
        # The anchor's day counts where its relations put each record, not by stored clocks.
        earlier_days = _query("select count(*) n " + source + " and trade_time<cast(? as timestamp)", [*params, day["start"]])[0]["n"]
        position = earlier_days + sum(row["context_relation"] == "before" or row["context_relation"] == "same_transaction"
                                      and row["trade_time"] < at for row in day["rows"]) + 1
    else:
        position = totals["earlier"] + sum(row["trade_time"] == at for row in before) + 1
    return {"rows": [_display(row) for row in [*earlier, *peers, *later]], "total": totals["total"], "pos": position,
            "ordering": {"status": "partial" if reasons else "ok", "reasons": sorted(reasons)}}


def own_anchor(case_id, account, anchor):
    """Only confirmed event membership can bridge an opposite observation."""
    rows = _query("""select f.* from effective_visible_flows f where f.case_id=? and f.self_account=?
        and (f.id=? or f.id in (
          select m.flow_id from event_members m join event_members a
            on a.case_id=m.case_id and a.event_id=m.event_id
          where a.case_id=? and a.flow_id=? and a.status='confirmed' and m.status='confirmed'))
        order by f.id limit 2""", [case_id, account, anchor["id"], case_id, anchor["id"]])
    return rows[0] if len(rows) == 1 else None


def neighbors(case_id, account, anchor, direction, count, *, own_entry=...):
    """Return nearest proved earlier credits/later debits on the own ledger.

    Entire timestamp groups are read before choosing a boundary. A stable ID
    may order presentation within a fully included tie, but never selects a
    subset of that tie or places it before/after the anchor.
    """
    if _mixed_context(case_id, account, anchor, count) is not None:
        return {"rows": [], "status": "unknown", "reasons": ["mixed_time_basis"]}
    anchor = {**anchor, "trade_time": transaction_time.text(transaction_time.clock(anchor))}
    currency = anchor.get("currency") or ""
    if currency.strip().casefold() in principal_ledger.UNKNOWN_CURRENCIES:
        return {"rows": [], "status": "unknown", "reasons": ["currency_evidence_unknown"]}
    if not anchor.get("trade_time"):
        return {"rows": [], "status": "unknown", "reasons": ["anchor_time_unknown"]}
    before = direction == "source"
    endpoint, comparison, order = ("payee_account", "<=", "desc") if before else ("payer_account", ">=", "asc")
    # A record with no counterparty (cash, fees, interest) or a name only is a
    # terminal of the own account, never skipped (F37); the own side must be named.
    # A two-ended table (payer and payee on every row, no own side) is read by
    # endpoint: payer = account is its outflow, payee = account its inflow (F28).
    source = f"""from effective_flows f where case_id=? and (self_account=? or coalesce(self_account,'')='')
          and {endpoint}=? and currency=? and payer_account is distinct from payee_account"""
    params = [case_id, account, account, currency]
    # On the anchor's day a record with no proved time of day, or any record for such an anchor,
    # is a tie placed only by posting order. That day is read whole; the ranks cover the other days.
    day = _anchor_day(case_id, anchor, source, params)
    if day == LIMITED:
        return {"rows": [], "status": "limited", "reasons": ["neighbor_interval_resource_limit"]}
    bound, bound_value = ((f"trade_time {comparison} ?", anchor["trade_time"]) if not day else
                          ("trade_time<cast(? as timestamp)", day["start"]) if before else
                          ("trade_time>=cast(? as timestamp)", day["end"]))
    rows = _query(f"""with candidates as (
        select f.*, cast(trade_time as varchar) _precise_time, dense_rank() over(order by trade_time {order}) time_rank
        {source} and {bound}
        ) select * from candidates where time_rank<=?
          order by trade_time {order},id limit ?""",
        [*params, bound_value, count + 1, MAX_NEIGHBORS + 1])
    for row in rows:
        row["trade_time"] = row.pop("_precise_time")
    if len(rows) > MAX_NEIGHBORS:
        return {"rows": [], "status": "limited", "reasons": ["neighbor_interval_resource_limit"]}
    ties = day["ties"] if day else set()

    def placed(row):
        return anchor["trade_time"] if int(row["id"]) in ties else row["trade_time"]
    if day:
        rows = [*(row for row in day["rows"] if (placed(row) <= anchor["trade_time"] if before
                                                 else placed(row) >= anchor["trade_time"])), *rows]
    rows.sort(key=lambda row: int(row["id"]))
    rows.sort(key=placed, reverse=before)
    own = own_anchor(case_id, account, anchor) if own_entry is ... else own_entry
    metadata = event_resolution.ledger_metadata(case_id, [row["id"] for row in rows] + ([own["id"]] if own else []))
    membership = {row["flow_id"]: row for row in event_resolution.members(case_id, [anchor["id"], *(r["id"] for r in rows)])}
    anchor_event = membership.get(str(anchor["id"]), {})
    candidates = [row for row in rows if row["id"] != anchor["id"] and not (
        anchor_event.get("status") == "confirmed"
        and membership.get(str(row["id"]), {}).get("status") == "confirmed"
        and membership[str(row["id"])]["event_id"] == anchor_event["event_id"])]
    selected, reasons = [], set()
    for stamp, group in groupby(candidates, key=placed):
        group = list(group)
        if stamp == anchor["trade_time"]:
            proved = []
            for row in group:
                pair = principal_ledger.source_order(
                    [{"id": str(own["id"])}, {"id": str(row["id"])}], metadata) if own else None
                if pair is None:
                    reasons.add("posting_order_unknown")
                elif (pair[0]["id"] == str(row["id"])) == before:
                    proved.append(row)
            group = proved
        if not group:
            continue
        ordered = principal_ledger.source_order([{**row, "id": str(row["id"])} for row in group], metadata)
        if ordered is not None:
            by_id = {str(row["id"]): row for row in group}
            group = [by_id[row["id"]] for row in (reversed(ordered) if before else ordered)]
        remaining = count - len(selected)
        if len(group) > remaining and ordered is None:
            reasons.add("neighbor_boundary_order_unknown")
            break
        selected.extend(group[:remaining])
        if len(selected) == count:
            if _open_cut(case_id, anchor, source, params, selected):
                reasons.add("neighbor_boundary_order_unknown")
            break
    return {"rows": [_display(row) for row in selected], "status": "partial" if reasons else "ok", "reasons": sorted(reasons)}


EXACT_SUM_LIMIT = 5


def proven(case_id, account, anchor, direction, navigation):
    """The anchor's destinations (sources) the rule proves among the nearest candidates (F31, P4).

    ``navigation`` is ``neighbors()``'s answer, nearest first, all of the
    anchor's currency on the account's own ledger, at most the user's N. Proved:

    * ``exact_amount``: exactly one candidate of exactly the anchor's amount;
    * ``exact_sum`` (整进散出: 连续、紧随、合计恰等于入账): none is, and the
      candidates right after the anchor (before it, for a source), at most
      EXACT_SUM_LIMIT of them, add up to exactly its amount; no other record
      of the anchor's kind lies between; and no other unbroken run of the
      candidates adds up to exactly that amount.

    Several equal amounts (``several_exact_amounts``), anything else
    (``no_exact_amount``) or an order the ledger cannot prove
    (``order_unknown``) leave the step undecided: nothing is drawn and the
    anchor is marked for review. No candidate at all is nothing to decide.
    """
    from .money import money_decimal
    rows = navigation["rows"]
    if not rows:
        return {"status": "none", "rule": None, "rows": []}
    if navigation["status"] != "ok":
        return {"status": "pending", "rule": "order_unknown", "rows": []}
    amount = money_decimal(anchor["amount"])
    amounts = [money_decimal(row["amount"]) for row in rows]
    exact = [row for row, value in zip(rows, amounts) if value == amount]
    if len(exact) == 1:
        return {"status": "proven", "rule": "exact_amount", "rows": exact}
    if exact:
        return {"status": "pending", "rule": "several_exact_amounts", "rows": []}
    runs = [(start, end) for start in range(len(rows))
            for end in range(start + 2, min(len(rows), start + EXACT_SUM_LIMIT) + 1)
            if sum(amounts[start:end]) == amount]
    # One run only, and it starts right at the anchor.
    if len(runs) == 1 and runs[0][0] == 0:
        end = runs[0][1]
        if not _same_kind_between(case_id, account, anchor, rows[end - 1], direction):
            return {"status": "proven", "rule": "exact_sum", "rows": rows[:end]}
    return {"status": "pending", "rule": "no_exact_amount", "rows": []}


def _same_kind_between(case_id, account, anchor, last, direction):
    """Whether another record of the anchor's kind lies between the anchor and ``last``, ends included.

    The anchor's own other records (its two-ledger mirror, its confirmed
    event) are the anchor, not another record."""
    before = direction == "source"
    endpoint = "payer_account" if before else "payee_account"
    ends = sorted(transaction_time.text(transaction_time.clock(row)) for row in (anchor, last))
    return bool(_query(f"""select f.id from effective_flows f where case_id=? and (self_account=? or coalesce(self_account,'')='')
        and {endpoint}=? and currency=? and payer_account is distinct from payee_account
        and trade_time>=cast(? as timestamp) and trade_time<=cast(? as timestamp) and f.id<>?
        and f.id not in (select m.flow_id from fact_fold_members m join fact_fold_members a
                           on a.case_id=m.case_id and a.kept_id=m.kept_id where a.case_id=? and a.flow_id=?)
        and f.id not in (select m.flow_id from event_members m join event_members a
                           on a.case_id=m.case_id and a.event_id=m.event_id
                         where a.case_id=? and a.flow_id=? and a.status='confirmed' and m.status='confirmed')
        limit 1""",
        [case_id, account, account, anchor.get("currency") or "", *ends, anchor["id"],
         case_id, anchor["id"], case_id, anchor["id"]]))


def _query(sql, params=None):
    sql = re.sub(r"(?<![\w.])(?:f\.)?trade_time\b",
                 lambda match: transaction_time.sql_clock("f" if match[0].startswith("f.") else ""), sql)
    return db.q(sql, params)


def _display(row):
    return {**row, **transaction_time.public(row)} if row.get("trade_time_utc") is not None else row


def _mixed_context(case_id, account, anchor, count):
    kinds = db.q_raw("""select count(*) total,bool_or(trade_time_utc is not null) zoned,
        bool_or(trade_time_utc is null and trade_time is not null) bare from effective_visible_flows
        where case_id=? and (payer_account=? or payee_account=?)""", [case_id, account, account])[0]
    if not (kinds["zoned"] and kinds["bare"]):
        return None
    rows = db.q("""select * from effective_visible_flows where case_id=? and (payer_account=? or payee_account=?)
        order by id limit ?""", [case_id, account, account, 2 * count + 1])
    for row in rows:
        row["context_relation"] = "anchor" if row["id"] == anchor["id"] else "unordered"
    if not any(row["id"] == anchor["id"] for row in rows):
        rows = [{**anchor, "context_relation": "anchor"}, *rows[:2 * count]]
    return {"rows": rows, "total": kinds["total"], "pos": None,
            "ordering": {"status": "unknown", "reasons": ["mixed_time_basis"]}}
