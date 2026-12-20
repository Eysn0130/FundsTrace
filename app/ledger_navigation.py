"""Bounded chronological exploration using source evidence, never import IDs."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from itertools import groupby
import operator

from . import account_keys, db, event_resolution, principal_ledger, time_precision, transaction_time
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


def trace_anchor(case_id, account, anchor, direction):
    """Place a folded transfer at its posting on the ledger being traced.

    Use that whole observation, including its clock and source identity. The
    selected original still owns the request and any judgment. A mirror is
    not an event bridge for the principal calculation in own_anchor.
    """
    if not account or anchor.get("self_account") == account:
        return anchor
    side = "payer_account" if direction == "source" else "payee_account"
    # A same-side copy reaches the mirror through its payment's representative.
    rows = db.q(f"""select f.* from fact_fold_members a
        join mirror_pairs m on m.case_id=a.case_id and m.kept_id=a.kept_id
        join {db.case_flows(case_id)} f on f.case_id=m.case_id and f.id=m.flow_id
        where a.case_id=? and a.flow_id=? and f.self_account=? and f.{side}=?
          and f.payer_account is distinct from f.payee_account and f.currency=? and f.amount=?""",
        [case_id, anchor["id"], account, account, anchor.get("currency"), anchor.get("amount")])
    return rows[0] if len(rows) == 1 else anchor


def neighbors(case_id, account, anchor, direction, count, *, own_entry=...):
    """Return nearest proved earlier credits/later debits on the own ledger.

    Entire timestamp groups are read before choosing a boundary. A stable ID
    may order presentation within a fully included tie, but never selects a
    subset of that tie or places it before/after the anchor.
    """
    if own_entry is ...:
        anchor = trace_anchor(case_id, account, anchor, direction)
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
PROOF_WINDOW = 200


def proven(case_id, account, anchor, direction):
    """The anchor's destinations (sources) the rule proves (F31, P4), whatever N the user shows.

    The rule reads a fixed window of the account's own ledger in the anchor's
    currency: from the anchor up to the next record of its kind (the next
    inflow, for a destination; the previous outflow, for a source), at most
    PROOF_WINDOW records, nearest first. Proved:

    * ``exact_amount``: exactly one record of the window has exactly the
      anchor's amount;
    * ``exact_sum`` (整进散出: 连续、紧随、合计恰等于入账): none has, and the
      records right after the anchor (before it, for a source), at most
      EXACT_SUM_LIMIT of them, add up to exactly its amount; no record of
      another currency lies among them; and no other unbroken run of the
      window adds up to exactly that amount.

    Both need uniqueness the other way too: no other record of the anchor's
    kind that could equally have funded (spent) the step has the same amount
    (``reverse_ambiguous``). When records of one time whose order the
    sources do not state could make or break a run in some order (a run
    through part of them), or the clocks do not place a window boundary, the
    step is ``order_unknown``: import IDs never settle a tie. A run that takes
    all of such records holds in every order. Several equal amounts
    (``several_exact_amounts``), a record of the anchor's kind arriving before
    any candidate (``window_empty``), a window past its bound
    (``window_limit``) or anything else (``no_exact_amount``) leave the step
    undecided. An opposite balance movement vetoes the step even when
    the amounts match. An empty target window can establish retention up
    to the next debit, never a share of it. ``candidates`` are the records
    the rule considered.
    """
    with db.read_lock():
        return _proven(case_id, account, anchor, direction)


def _proven(case_id, account, anchor, direction):
    from . import balance_chain
    from .money import money_decimal

    def pending(rule, candidates=()):
        return {"status": "pending", "rule": rule, "rows": [], "candidates": list(candidates)}
    before = direction == "source"
    anchor = trace_anchor(case_id, account, anchor, direction)
    currency = anchor.get("currency") or ""
    if currency.strip().casefold() in principal_ledger.UNKNOWN_CURRENCIES or transaction_time.clock(anchor) is None:
        return pending("order_unknown")
    anchor = {**anchor, "trade_time": transaction_time.text(transaction_time.clock(anchor))}
    at = transaction_time.clock(anchor)
    same, other = ("out", "in") if before else ("in", "out")
    # An anchor another ledger books shares no proven clock with the account's own ledger (W3t): an own
    # record within the skew of it may stand on either side, and the step is unplaced (v21, external
    # review 4, T1).
    if (anchor.get("self_account") or "") != account and _keeps_ledger(case_id, account):
        width = timedelta(seconds=59, microseconds=999_999) if time_precision.whole_minutes(
            case_id, {int(anchor["id"]): anchor["trade_time"]}) else timedelta(microseconds=999_999)
        start = at
        if at.microsecond:
            width = timedelta()
        if int(anchor["id"]) in _dated(case_id, [anchor]):
            start, width = datetime.combine(at.date(), time.min), timedelta(days=1, microseconds=-1)
        if _ledger_records(case_id, account, anchor, "any", ">=", _shift(start, -_SKEW - timedelta(microseconds=999_999)),
                           until=_shift(start, _SKEW + width + timedelta(microseconds=999_999)), limit=1):
            return {**pending("order_unknown"), "note": OTHER_LEDGER}
    ledger = _StepLedger(case_id, account, anchor)
    if ledger.undated:
        return pending("order_unknown")
    # A record that states only its date may fall anywhere in that day (H1).
    day = datetime.combine(at.date(), time.min)
    day_end = day + timedelta(days=1, microseconds=-1)
    same_day = ledger.records(same, ">=", day, until=day_end)
    boundary = ledger.records(same, "<=" if before else ">=", at, order="desc" if before else "asc", limit=1)
    dated = _dated(case_id, [anchor, *boundary, *same_day])
    anchor_dated = int(anchor["id"]) in dated
    minutes = _minutes(case_id, [anchor, *boundary, *same_day])
    anchor_span = _clock_span(anchor, dated, minutes)
    # A record of the anchor's kind that may come on either side of it leaves the window unplaced.
    if any(_overlap(anchor_span, _clock_span(row, dated, minutes)) for row in same_day):
        return pending("order_unknown")
    # Include the full uncertain boundary in either reading direction.
    edge_span = _clock_span(boundary[0], dated, minutes) if boundary else None
    far = None
    if edge_span:
        # A candidate stored at :00 may overlap a boundary later in that minute.
        far = edge_span[0].replace(second=0, microsecond=0) if before else edge_span[1]
    # Records with a stated offset and bare ones share no clock: a record of the other basis that could
    # fall, under some local zone, between the reverse bound (the record of the other kind beyond which no
    # equal record of the anchor's kind competes) and the window's far end leaves the step unplaced
    # (external review of 2026-12-10, item 1; advisor review of 0d84cd5).
    reverse, reverse_dated = _reverse_bound(case_id, ledger, anchor, before, at, anchor_dated)
    near = None if not reverse else datetime.combine(transaction_time.clock(reverse[0]).date(), time.max if before else time.min)
    if ledger.mixed and _other_basis_between(case_id, account, currency, anchor.get("trade_time_utc") is not None,
                                             far if before else near, near if before else far):
        return pending("order_unknown")
    if before:
        today = ledger.records(other, ">=", day, until=day_end, order="desc", full=True,
                                limit=MAX_NEIGHBORS + 1)
        earlier = ledger.records(other, "<", day, until=far, order="desc", full=True,
                                  limit=PROOF_WINDOW + 1)
    else:
        today = ledger.records(other, ">=", day, until=min(day_end, far) if far else day_end,
                                full=True, limit=MAX_NEIGHBORS + 1)
        earlier = ledger.records(other, ">", day_end, until=far, full=True,
                                  limit=PROOF_WINDOW + 1)
    if len(today) > MAX_NEIGHBORS:
        return pending("window_limit")
    if before and far is not None:
        today = [row for row in today if transaction_time.clock(row) >= far]
    dated |= _dated(case_id, [*today, *earlier])
    minutes |= _minutes(case_id, [*today, *earlier])
    if before and edge_span:
        today = [r for r in today if _clock_span(r, dated, minutes)[1] >= edge_span[0]]
        earlier = [r for r in earlier if _clock_span(r, dated, minutes)[1] >= edge_span[0]]
    # Records of the anchor's day whose order against it no clock proves are
    # placed by the posting order; with none, each may fall inside or outside
    # the window, and every placement is weighed (Mid 1 of the re-review).
    tied = any(_overlap(anchor_span, _clock_span(row, dated, minutes)) for row in today)
    own = own_anchor(case_id, account, anchor) if tied else None
    metadata = event_resolution.ledger_metadata(case_id, [row["id"] for row in today] + [own["id"]]) if own else {}
    placed, unplaced = [], []
    for row in today:
        clock = transaction_time.clock(row)
        if _overlap(anchor_span, _clock_span(row, dated, minutes)):
            pair = principal_ledger.source_order([{"id": str(own["id"])}, {"id": str(row["id"])}], metadata) if own else None
            if pair is None:
                unplaced.append(row)
            elif (pair[0]["id"] == str(row["id"])) == before:
                placed.append(row)
        elif (clock < at) if before else (clock > at):
            placed.append(row)
    if 2 ** len(unplaced) > _PLACEMENT_BUDGET:
        return {**pending("order_unknown", [*today, *earlier]), "note": "tie_budget_exceeded"}
    # Nothing of the other kind past the anchor at all: nothing to decide (Mid 2 of the re-review).
    beyond = bool(earlier or placed or unplaced) or bool(ledger.records(
        other, "<" if before else ">", at, order="desc" if before else "asc", limit=1))

    def judge(rows):
        """The decision on one placement of the window."""
        # A window mixing zoned and bare times has no common clock.
        if len({row.get("trade_time_utc") is None for row in [anchor, *rows]}) > 1:
            return pending("order_unknown", rows)
        window = []
        for row in rows:
            if edge_span and _overlap(edge_span, _clock_span(row, dated, minutes)):
                return pending("order_unknown", rows)
            window.append(row)
        window = _source_ordered(case_id, window, before)
        if len(window) > PROOF_WINDOW:
            return pending("window_limit", window)
        if not window:
            if not (boundary and beyond):
                return {"status": "none", "rule": None, "rows": [], "candidates": []}
            if not before and not unplaced and (until := _retained_until(ledger, anchor_span)):
                return {"status": "none", "rule": "retained_until", "until": until, "rows": [], "candidates": []}
            return pending("window_empty")
        if _direction_contradicted(ledger, anchor, window):
            return pending("direction_contradicted", window)
        own_rows = [row for row in [anchor, *window] if row.get("self_account") == account]
        ids = [row["id"] for row in [*own_rows, *boundary, *reverse]]
        orders = balance_chain.checked_orders(case_id, event_resolution._explicit_metadata(case_id, ids)) if ids else {}
        if (principal_ledger.disputed_order(case_id, own_rows, orders=orders)
                or _crossed_limits(orders, boundary, reverse, before, anchor, window)):
            return {**pending("order_unknown", window), "_disputed_order": True}
        amount = money_decimal(anchor["amount"])
        amounts = [money_decimal(row["amount"]) for row in window]
        exact = [row for row, value in zip(window, amounts) if value == amount]
        if len(exact) > 1:
            return pending("several_exact_amounts", window)
        if exact:
            chosen, rule = exact, "exact_amount"
        else:
            verdict = _sum_verdict(case_id, window, amounts, amount, dated)
            if verdict is None:
                # Too many unordered records to weigh every order (L4).
                return {**pending("order_unknown", window), "note": "tie_budget_exceeded"}
            if verdict == "order_unknown":
                return pending("order_unknown", window)
            if verdict == "none":
                return pending("no_exact_amount", window)
            chosen, rule = [window[index] for index in verdict], "exact_sum"
            # A date-only record of the run may stand anywhere in its day.
            reach = [_clock_span(row, dated, minutes)[0 if before else 1] for row in chosen]
            last = min(reach) if before else max(reach)
            low, high = (last, anchor_span[1]) if before else (anchor_span[0], last)
            # A different currency cannot match an explicit amount, but
            # it can interrupt a continuous run. Include adjacent days
            # before converting bare and offset clocks to the same basis.
            margin = timedelta(days=1) if ledger.mixed else timedelta()
            foreign = ledger.records("any", ">=", _shift(datetime.combine(low.date(), time.min), -margin),
                                      until=_shift(datetime.combine(high.date(), time.max), margin), other_currency=True)
            foreign_dated = _dated(case_id, foreign)
            foreign_minutes = _minutes(case_id, foreign)
            for row in foreign:
                span = _on_basis(*_clock_span(row, foreign_dated, foreign_minutes),
                                 row.get("trade_time_utc") is not None, anchor.get("trade_time_utc") is not None)
                if _overlap((low, high), span):
                    return {**pending("no_exact_amount", window), "_currency_break": True}
        # Another ledger of the case may record the account's money moving between the anchor and the chosen
        # records, which the account's own ledger does not show (a net-zero pair leaves its balances whole):
        # the step is then not proven (second external review of 2026-12-10, item 1).
        # A record that states only its date may stand anywhere in its day (anchor and chosen alike).
        ends = [_clock_span(row, dated, minutes) for row in [anchor, *chosen]]
        # A record of another ledger that may be the anchor's or a chosen record's own counterpart, not folded
        # with it, may as well be another transfer: it counts too (the pair waits with its dot).
        shown = [int(row["id"]) for row in [anchor, *chosen]]
        if _other_ledgers_between(case_id, account, anchor, min(low for low, _ in ends), max(high for _, high in ends),
                                  shown, others=ledger.others):
            return {**pending("order_unknown", window), "note": OTHER_LEDGER}
        # Nor may another ledger hold a record of the anchor's amount (for a run, of any amount) anywhere the
        # account's own ledger would have to show one for the match to stay unique (its reverse bound to the
        # window's far end, within the days the own ledger covers): there it would make several equal amounts,
        # another run or a reverse competitor (advisor reviews of c017792 and 11ffce8).
        if _other_ledgers_between(case_id, account, anchor, far if before else near, near if before else far,
                                  shown, amount=anchor["amount"] if rule == "exact_amount" else None, others=ledger.others):
            return {**pending("order_unknown", window), "note": OTHER_LEDGER}
        if _reverse_competitors(case_id, ledger, anchor, before, at, amount, anchor_dated, reverse, reverse_dated):
            return pending("reverse_ambiguous", window)
        return {"status": "proven", "rule": rule, "rows": chosen, "candidates": window}

    from itertools import combinations
    order = {int(row["id"]): position for position, row in enumerate(today)}
    decisions = []
    for size in range(len(unplaced) + 1):
        for inside in combinations(unplaced, size):
            day_rows = sorted([*placed, *inside], key=lambda row: order[int(row["id"])])
            decision = judge([*day_rows, *earlier])
            decisions.append(decision)
            if len({(item["status"], item["rule"], tuple(int(row["id"]) for row in item["rows"])) for item in decisions}) > 1:
                return pending("order_unknown", [*today, *earlier])
    # A currency break in any possible ordering also vetoes a balance
    # proposal, even when every ordering has the same public pending code.
    result = next((item for item in decisions if item.get("_currency_break")), decisions[0])
    if (not before and result["status"] == "pending" and result["candidates"]
            and anchor.get("balance") is not None and currency != "CNY"):
        # An original-backed balance route must include every possible debit
        # up to the next receipt, even after the final visible candidate.
        window = (anchor_span[0], edge_span[1] if edge_span else datetime.max)
        if _currency_competes(case_id, account, anchor, window):
            return {**result, "_currency_break": True}
    if result["status"] == "proven":
        # The selected IDs agree in every placement. Use the actual bounds,
        # not the whole days used to preselect posted records.
        reverse_span = _clock_span(reverse[0], reverse_dated, _minutes(case_id, reverse)) if reverse else None
        left, right = (edge_span, reverse_span) if before else (reverse_span, edge_span)
        limits = (left[0] if left else datetime.min, right[1] if right else datetime.max)
        ends = [_clock_span(row, dated, minutes) for row in [anchor, *result["rows"]]]
        step = (min(low for low, _ in ends), max(high for _, high in ends))
        amount = money_decimal(anchor["amount"]) if result["rule"] == "exact_amount" else None
        # A default CNY posting can compete with a foreign book in either
        # direction: it may be the rival, or one of the selected entries.
        selected = [int(row["id"]) for row in [anchor, *result["rows"]]]
        defaulted = currency == "CNY" and bool(principal_ledger.source_currency_gaps(case_id, account, selected))
        if (_currency_competes(case_id, account, anchor, step, defaulted=defaulted)
                or _currency_competes(case_id, account, anchor, limits, amount, defaulted=defaulted)):
            return {**pending("order_unknown", result["candidates"]), "_currency_break": True}
        if db.q_raw("""select 1 from import_records where case_id=? and disposition in ('unresolved','review')
                limit 1""", [case_id]) and _unposted_competes(
                    case_id, account, anchor, step, limits, amount, defaulted=defaulted):
            return {**pending("order_unknown", result["candidates"]), "_unposted": True}
    return result


def _currency_competes(case_id, account, anchor, span, amount=None, *, defaulted=False):
    currency = anchor["currency"]
    if currency == "CNY" and not defaulted:
        return False  # Other defaults already participate in the ordinary CNY window.
    zone = timezone.utc if anchor.get("trade_time_utc") is not None else None
    start, end = (stamp.replace(tzinfo=zone) for stamp in span)
    if defaulted:
        return bool(principal_ledger.other_currency_postings(case_id, account, currency, start, end, amount))
    return bool(principal_ledger.source_currency_gaps(case_id, account, start=start, end=end, amount=amount))


# A bare clock is some local time, from UTC-12 to UTC+14: the instant of a bare clock L lies in
# [L - 14 h, L + 12 h].
_AHEAD, _BEHIND = timedelta(hours=14), timedelta(hours=12)


def _other_basis_between(case_id, account, currency, zoned, low, high):
    """Whether the account's own ledger (as _ledger_records reads it) has a record of the other clock basis
    (bare, for a ``zoned`` anchor; with a stated offset otherwise) that could lie between ``low`` and
    ``high`` (the anchor's clocks; None: unbounded) under some local zone."""
    clauses, params = [], [case_id, currency, account, account, account]
    # Bare bounds against offset instants, or offset bounds against bare clocks.
    before, after = (_BEHIND, _AHEAD) if zoned else (_AHEAD, _BEHIND)
    if low is not None:
        clauses.append(f"{transaction_time.sql_clock()} >= cast(? as timestamp)")
        params.append(transaction_time.text(low - before))
    if high is not None:
        clauses.append(f"{transaction_time.sql_clock()} <= cast(? as timestamp)")
        params.append(transaction_time.text(high + after))
    return bool(db.q_raw(f"""select 1 from effective_flows where case_id=? and currency=?
        and (self_account=? or coalesce(self_account,'')='')
        and (payer_account=? or payee_account=?) and payer_account is distinct from payee_account
        and trade_time is not null and trade_time_utc is {'null' if zoned else 'not null'}
        {''.join(' and ' + clause for clause in clauses)} limit 1""", params))


def _other_ledgers_between(case_id, account, anchor, low, high, shown, amount=None, *, others=None):
    """Whether another ledger of the case records a transfer of the account in the anchor's currency, folded
    with none of the account's own records, that may stand between ``low`` and ``high`` (the anchor's clocks;
    None: no bound, the own ledger gives none there). Each record is read at what it states: its second
    (two ledgers' clocks may differ by _SKEW), its whole day when it states only its date, any zone when its
    clock basis is not the anchor's, anywhere when it states no time. With ``amount``, only that amount."""
    zoned = anchor.get("trade_time_utc") is not None
    if others is None:
        rows = _other_ledger_rows(case_id, account, anchor, low, high, shown, amount)
    else:
        rows = [row for row in others if row["id"] not in shown and
                (amount is None or row["amount"] is not None and Decimal(row["amount"]) == Decimal(str(amount)))]
    if any(row["stamp"] is None for row in rows) or _untimed(case_id, account, anchor.get("currency") or "", amount):
        return True
    return any((high is None or first <= high) and (low is None or last >= low)
               for _, first, last in _opposing_spans(case_id, rows, zoned))


def _opposing_spans(case_id, rows, zoned):
    """Possible times in the receiving book, including precision, zone and skew."""
    dated = _dated(case_id, [{"id": row["id"], "trade_time": row["stamp"], "trade_time_utc": row["trade_time_utc"]}
                             for row in rows])
    minutes = time_precision.whole_minutes(case_id, {int(row["id"]): row["stamp"] for row in rows})
    for row in rows:
        key = int(row["id"])
        first, last = _written_span(transaction_time.parsed(row["stamp"]), key in dated, key in minutes)
        first, last = _on_basis(first, last, row["trade_time_utc"] is not None, zoned)
        yield str(row["id"]), _shift(first, -_SKEW), _shift(last, _SKEW)


def _on_basis(first, last, utc, zoned):
    if utc == zoned:
        return first, last
    before, after = (_AHEAD, _BEHIND) if zoned else (_BEHIND, _AHEAD)
    return _shift(first, -before), _shift(last, after)


def group_competition(case_id, account, observations):
    """Read other books once, then check only the time span of each group."""
    anchor = observations[0]
    dated, minutes = _dated(case_id, observations), _minutes(case_id, observations)
    spans = {str(row["id"]): _clock_span(row, dated, minutes) for row in observations}
    low, high = min(x for x, _ in spans.values()), max(y for _, y in spans.values())
    rows = _other_ledger_rows(case_id, account, anchor, low, high, [], None)
    unknown = any(row["stamp"] is None for row in rows) or _untimed(case_id, account, anchor["currency"])
    timed = [row for row in rows if row["stamp"] is not None]
    return spans, list(_opposing_spans(case_id, timed, anchor.get("trade_time_utc") is not None)), unknown


def competing_accounts(case_id):
    """Posted candidates kept distinct by F15 or by a contested card binding.

    These are direct edges only. Neither common names nor an overlap in
    candidate sets establishes a new edge or puts a row in the own book.
    """
    links = defaultdict(set)
    for row in db.q_raw("""select coalesce(s.account,m.raw) candidate,m.account
            from account_spelling_matches m left join account_spellings s using(case_id,raw)
            where m.case_id=?
            union select s.account,m.account from account_partial_matches m
                join account_partials s using(case_id,flow_id,raw) where m.case_id=?
            union select card,unnest(accounts) from card_account_conflicts where case_id=?
            union select member,ledger from ledger_identities where case_id=?""", [case_id] * 4):
        a, b = row["candidate"], row["account"]
        if a != b:
            links[a].add(b)
            links[b].add(a)
    return links


def posted_cards(case_id, ids=None):
    """Recall the actual numbers on either side of each linked observation.

    The primary account is already an endpoint. A card, a joined field
    or a further column can give another reading of this row only. Keep
    the legacy typed cards for sources without physical identity cells.
    """
    limit = "and flow_id in (select unnest(?::bigint[]))" if ids is not None else ""
    rows = db.q_raw(f"""select distinct flow_id,number from (
            select flow_id,own_card number from flow_source_cards where case_id=?
            union all
            select fs.flow_id,unnest(list_concat([
                       case when c.key_from is distinct from 'account' then c.account_value end,
                       c.card_value,c.joined_value],json_extract_string(c.others_json,'$[*].value')))
            from import_identity_cells c join flow_sources fs
              on fs.case_id=c.case_id and fs.source_id=c.source_id and fs.source_row=c.record_no
            where c.case_id=? and (c.card_value<>'' or c.joined_value<>'' or c.others_json<>'[]'
                or c.key_from is distinct from 'account' and c.account_value<>'')
        ) where number<>'' {limit}""", [case_id, case_id, *([list(ids)] if ids is not None else [])])
    cards = defaultdict(set)
    for row in rows:
        cards[int(row["flow_id"])].add(account_keys.competition_key(row["number"]))
    return cards


def card_competitors(case_id, account):
    """Return candidate movement IDs without declaring a card-to-ledger mapping."""
    cards = posted_cards(case_id)
    if not cards or not account:
        return []
    keys = set(map(account_keys.competition_key, ledger_numbers(case_id, [account])[account]))
    return [key for key, values in cards.items() if keys.intersection(values)]


def _other_ledger_rows(case_id, account, anchor, low, high, shown, amount):
    clock = transaction_time.sql_clock("f")
    # Records with no own column are another clock when the account keeps its own ledger (v21, T4).
    bare = " or coalesce(f.self_account,'')=''" if _keeps_ledger(case_id, account) else ""

    def margins(low, high):
        start = None if low is None else (low.date() - timedelta(days=2)).isoformat() if low.year > 1 else None
        end = None if high is None else (high.date() + timedelta(days=2)).isoformat() if high.year < 9999 else None
        return [start, start, end, end]
    # Share one narrow projection across the own-book and opposing-book
    # checks. An own or shown row can be a fold witness even when neither
    # endpoint names this account. Keep it regardless of time and currency.
    accounts = [account, *competing_accounts(case_id)[account]]
    return db.q_raw(f"""with rivals as (select unnest(?::varchar[]) account),
        card_rows as (select unnest(?::bigint[]) id), related as materialized (
            select id,self_account,payer_account,payee_account,currency,amount,trade_time,trade_time_utc
            from effective_flows where case_id=? and (self_account=? or payer_account in (select account from rivals)
                or payee_account in (select account from rivals) or id in (select id from card_rows)
                or id in (select unnest(?::bigint[])))),
        own as (select id from related where self_account=? or coalesce(self_account,'')=''
            or id in (select unnest(?::bigint[]))),
        joined as (
            select m.flow_id from fact_fold_members m join fact_fold_members o on o.case_id=m.case_id and o.kept_id=m.kept_id
            where m.case_id=? and o.flow_id in (select id from own)
            union all
            select m.flow_id from event_members m join event_members o on o.case_id=m.case_id and o.event_id=m.event_id
            where m.case_id=? and m.status='confirmed' and o.status='confirmed' and o.flow_id in (select id from own))
        select f.id,f.trade_time_utc,cast({clock} as varchar) stamp from related f
        where (coalesce(f.self_account,'')<>'' and f.self_account<>?{bare})
        and (f.payer_account in (select account from rivals) or f.payee_account in (select account from rivals)
             or f.id in (select id from card_rows))
        and f.payer_account is distinct from f.payee_account
        and f.currency=? and f.id not in (select flow_id from joined) and f.id not in (select unnest(?::bigint[])){' and f.amount=cast(? as decimal(18,2))' if amount is not None else ''}
        -- A coarse cut by date (two days' margin covers a whole day, a zone and the skew); the exact reading follows.
        and (f.trade_time is null or ((? is null or cast({clock} as date)>=cast(? as date))
             and (? is null or cast({clock} as date)<=cast(? as date))))""",
        [accounts, card_competitors(case_id, account), case_id, account, shown, account, shown, case_id, case_id, account,
         anchor.get("currency") or "", shown, *([str(amount)] if amount is not None else []), *margins(low, high)])


def _keeps_ledger(case_id, account):
    """Whether the case holds records of the account's own ledger (its own column names it)."""
    return bool(db.q_raw("select 1 from flows where case_id=? and self_account=? limit 1", [case_id, account]))


def ledger_numbers(case_id, accounts):
    """Original number candidates of each ledger. A hit can veto, never identify a party.

    Distinct spellings need not have joined as graph nodes. A card can also
    belong to several ledgers. Retain every direct claim without joining
    their holders transitively.
    """
    numbers = {account: {account} for account in accounts if account}
    if not numbers:
        return numbers
    candidates = account_keys.competition_aliases(case_id)
    for account, values in numbers.items():
        # Expand the book once. Its attached cards can recall the rows
        # naming those cards, never the other holders' entire ledgers.
        values.update(candidates.get(account_keys.competition_key(account), ()))
    for row in db.q_raw("""with wanted as (select unnest(?::varchar[]) account)
            select distinct f.self_account account, f.raw_self_account raw, f.self_source_card card,
                   f.self_card typed_card, f.self_source_account typed_account
            from effective_flows f join wanted on f.self_account=wanted.account where f.case_id=?""",
            [list(numbers), case_id]):
        numbers[row["account"]].update(filter(None, row.values()))
    return numbers


def _unposted_competes(case_id, account, anchor, step, limits, amount, *, local_proof=False, defaulted=False):
    """Check intervening movements and rivals in one pass over the same physical rows as mirror proofs."""
    from . import balance_chain, mirror_unposted

    own = anchor.get("raw_self_account") if anchor.get("self_account") == account else None
    own = own or account
    digest = balance_chain.account_key(own)
    numbers = ledger_numbers(case_id, [account])[account] | {own}
    keys = {account_keys.competition_key(number) for number in numbers}
    digests = {balance_chain.account_key(number) for number in numbers}
    currency, zoned = anchor["currency"], anchor.get("trade_time_utc") is not None
    for key, endpoints, raw, issues, value, record in mirror_unposted.journal_movements(case_id):
        if local_proof and (issues & {"conflicting_field", "missing_identity"} or not key):
            # Only a separate check of a remote original day can exclude
            # a gap whose roles or own account are themselves unresolved.
            return True
        if not defaulted and key and key[1] not in (currency, ""):
            continue
        local = key and key[0] == digest
        if not (key and key[0] in digests or keys.intersection(map(account_keys.competition_key, endpoints))):
            if not local_proof or _separate_accounts(endpoints, raw, record):
                continue
            return True
        utc, first, last = mirror_unposted.reach(raw, issues, record)
        span = _on_basis(first, last, utc, zoned)
        if not local:
            span = _shift(span[0], -_SKEW), _shift(span[1], _SKEW)
        # Any intervening movement breaks the proof, even a different
        # amount. In the wider reverse window only a possible rival does.
        if _overlap(span, step):
            return True
        if (amount is None or "conflicting_amount" in issues or value is None or Decimal(value).copy_abs() == amount):
            if _overlap(span, limits):
                return True
    return False


def _separate_accounts(endpoints, raw, record):
    from . import counterparty
    own = raw.get("self_account") or record["own"]
    peer = record["peer"] or (next(iter(record["peers"])) if len(record["peers"]) == 1 else None)
    return (own != peer and all(counterparty.given(value) and not account_keys.unusable_identifier(value)
                                and not account_keys.partial_number(value) for value in (own, peer, *endpoints)))


def local_gap(case_id, account, currency, start, end):
    """May an active waiting row affect this particular balance proof?

    The registered identity, currency and clock belong to one source.
    A package, altered upload or over-budget scan cannot clear a gap.
    """
    from .services import imports
    from .services.cases import ServiceError
    from .services.decisions import pending_clock

    members = pending_clock._members(case_id)
    if members is None:
        return True
    if not members:
        return False
    for source in {member["source_id"] for member in members}:
        try:
            stream, _ = imports.get_source_file(case_id, source)
            stream.close()
        except (ServiceError, OSError):
            return True
    zoned = start.tzinfo is not None
    if zoned:
        start, end = transaction_time.utc_bound(start), transaction_time.utc_bound(end)
    anchor = {"currency": currency, "trade_time_utc": start if zoned else None}
    return _unposted_competes(case_id, account, anchor, (start, end), (start, end), None, local_proof=True)


def _untimed(case_id, account, currency, amount=None):
    """Whether an imported row of the account in this currency stays out of the flows for want of a time:
    it may stand anywhere, so it competes with every step (v21, external review 4, T3). Read from the
    import journal of the sources still in the case."""
    from . import balance_chain
    for item in balance_chain.untimed_records(db.q_raw(balance_chain.UNTIMED_SQL, [case_id])):
        if account not in (item.get("payer_account"), item.get("payee_account")) or item.get("payer_account") == item.get("payee_account"):
            continue
        if (item.get("currency") or "") != currency:
            continue
        try:
            if amount is not None and Decimal(str(item.get("amount"))) != Decimal(str(amount)):
                continue
        except InvalidOperation:
            continue
        return True
    return False


def _shift(stamp, delta):
    """``stamp + delta``, held at the calendar's ends."""
    try:
        return stamp + delta
    except OverflowError:
        return datetime.max if delta > timedelta(0) else datetime.min


_SKEW = timedelta(seconds=120)


def _source_ordered(case_id, window, before):
    """The window with each same-time group whose sources state its posting order in that order (reversed
    for a source, read backwards): never the import order of a file exported newest first. Groups with no
    stated order keep their place; _unordered_groups weighs them."""
    if len({transaction_time.clock(row) for row in window}) == len(window):
        return window
    metadata = event_resolution.ledger_metadata(case_id, [row["id"] for row in window])
    result = []
    for _, group in groupby(window, key=transaction_time.clock):
        group = list(group)
        stated = principal_ledger.source_order([{**row, "id": str(row["id"])} for row in group], metadata)
        if stated is None:
            result.extend(group)
            continue
        by_id = {str(row["id"]): row for row in group}
        ordered = [by_id[row["id"]] for row in stated]
        result.extend(reversed(ordered) if before else ordered)
    return result


def _unordered_groups(case_id, window):
    """Positions of each same-time group of the window whose sources state no order (B2)."""
    metadata = event_resolution.ledger_metadata(case_id, [row["id"] for row in window])
    groups = []
    for _, group in groupby(enumerate(window), key=lambda item: transaction_time.clock(item[1])):
        group = list(group)
        if len(group) > 1 and principal_ledger.source_order(
                [{**row, "id": str(row["id"])} for _, row in group], metadata) is None:
            groups.append([index for index, _ in group])
    return groups


# The orders of date-only records, and the work weighing every order of the
# unordered blocks, a step may take (L4).
_PLACEMENT_BUDGET = 512
_TIE_BUDGET = 100_000


def _placements(window, dated):
    """Every order of the window its unknown parts allow (Mid 1).

    Records with a time keep their order; a record that states only its date
    may stand anywhere among the records of its day, and several such records
    of a day in any order. None past _PLACEMENT_BUDGET."""
    floating = [index for index, row in enumerate(window) if int(row["id"]) in dated]
    order = [index for index in range(len(window)) if index not in set(floating)]
    if not floating:
        return [order]
    days = [transaction_time.clock(row).date() for row in window]
    rising = len(window) < 2 or days[0] <= days[-1]
    found = []

    def place(sequence, rest):
        if len(found) > _PLACEMENT_BUDGET:
            return
        if not rest:
            found.append(sequence)
            return
        index, rest = rest[0], rest[1:]
        for position in range(len(sequence) + 1):
            before = days[sequence[position - 1]] if position else None
            after = days[sequence[position]] if position < len(sequence) else None
            fits = ((before is None or (before <= days[index] if rising else before >= days[index]))
                    and (after is None or (days[index] <= after if rising else days[index] >= after)))
            if fits:
                place(sequence[:position] + [index] + sequence[position:], rest)
    place(order, floating)
    return found if len(found) <= _PLACEMENT_BUDGET else None


def _sum_verdict(case_id, window, amounts, amount, dated):
    """The run that makes the anchor's amount (整进散出), the same in every order the window allows.

    Returns the run's positions, ``"none"`` when no single run from the
    anchor makes it, ``"order_unknown"`` when the answer depends on an order
    nobody stated (B2, Mid 1), or None past a budget (L4)."""
    timed = [index for index, row in enumerate(window) if int(row["id"]) not in dated]
    minutes = _minutes(case_id, [window[index] for index in timed])
    spans = sorted({_clock_span(window[i], dated, minutes) for i in timed})
    # Exact ties continue through the posting-order solver. A wider
    # timestamp may also overlap the next, more precise, stored clock.
    if any(left[0] != right[0] and _overlap(left, right) for left, right in zip(spans, spans[1:])):
        return "order_unknown"
    groups = _unordered_groups(case_id, [window[index] for index in timed])
    group_of = {timed[position]: number for number, group in enumerate(groups) for position in group}
    timed_set = set(timed)
    orders = _placements(window, dated)
    if orders is None:
        return None
    verdicts = set()
    for order in orders:
        # Consecutive members of one unordered group form a block; a date-only
        # record placed among them joins it, its order there being unknown too.
        blocks, open_group = [], None
        for position, index in enumerate(order):
            if index in group_of:
                if open_group == group_of[index]:
                    blocks[-1].append(index)
                else:
                    blocks.append([index])
                open_group = group_of[index]
            elif open_group is not None and next((group_of.get(item) for item in order[position + 1:]
                                                  if item in timed_set), None) == open_group:
                blocks[-1].append(index)
            else:
                blocks.append([index])
                open_group = None
        runs, split = _exact_runs(blocks, amounts, amount)
        if split is None:
            return None
        if split:
            return "order_unknown"
        verdicts.add(tuple(sorted(runs[0][1])) if len(runs) == 1 and runs[0][0] == 0 else "none")
        if len(verdicts) > 1:
            return "order_unknown"
    return verdicts.pop()


def _exact_runs(blocks, amounts, amount):
    """Unbroken runs of 2 to EXACT_SUM_LIMIT records adding up to ``amount``, whatever the unknown orders.

    A run meets a block of unknown order in any of its members (a suffix of
    the first block it meets, a prefix of the last, in some order of each).
    Returns ``(runs, split)``: the runs of whole blocks as ``(first block,
    positions)``, the same in every order of the blocks, and whether some
    order of a block makes a run through part of it, so that the answer
    depends on an order nobody stated (B2). When weighing every order would
    exceed _TIE_BUDGET, ``split`` is None: undecided, and said so (L4)."""
    from itertools import combinations
    from math import comb
    counts = [sum(comb(len(block), size) for size in range(1, min(len(block), EXACT_SUM_LIMIT) + 1)) for block in blocks]
    if sum(count * (1 + sum(counts[index + 1:index + EXACT_SUM_LIMIT + 1])) for index, count in enumerate(counts)) > _TIE_BUDGET:
        return [], None
    sums = [{(size, sum(amounts[index] for index in chosen))
             for size in range(1, min(len(block), EXACT_SUM_LIMIT) + 1) for chosen in combinations(block, size)}
            for block in blocks]
    runs, split = [], False
    for first in range(len(blocks)):
        for size, total in sums[first]:
            if size >= 2 and total == amount:
                if size == len(blocks[first]):
                    runs.append((first, tuple(blocks[first])))
                else:
                    split = True
        middle_size, middle_total = 0, 0
        for last in range(first + 1, len(blocks)):
            for head_size, head in sums[first]:
                for tail_size, tail in sums[last]:
                    if (head_size + middle_size + tail_size <= EXACT_SUM_LIMIT
                            and head + middle_total + tail == amount):
                        if head_size == len(blocks[first]) and tail_size == len(blocks[last]):
                            runs.append((first, tuple(index for block in blocks[first:last + 1] for index in block)))
                        else:
                            split = True
            middle_size += len(blocks[last])
            middle_total += sum(amounts[index] for index in blocks[last])
            if middle_size >= EXACT_SUM_LIMIT - 1:
                break
    return sorted(set(runs)), split


def _dated(case_id, rows):
    """IDs of the records that state no time of day (a bare midnight its source does not prove)."""
    stamps = {int(row["id"]): transaction_time.text(transaction_time.clock(row)) for row in rows
              if row.get("trade_time_utc") is None and transaction_time.clock(row) is not None}
    return {int(key) for key in time_precision.day_only(case_id, stamps)} if stamps else set()


def _minutes(case_id, rows):
    return time_precision.whole_minutes(case_id, {int(r["id"]): transaction_time.clock(r) for r in rows})


def _clock_span(row, dated, minutes):
    key = int(row["id"])
    return _written_span(transaction_time.clock(row), key in dated, key in minutes)


def _written_span(stamp, day, minute):
    if day:
        return datetime.combine(stamp.date(), time.min), datetime.combine(stamp.date(), time.max)
    if minute:
        return stamp, stamp.replace(second=59, microsecond=999999)
    # A displayed second is truncated. Only a retained subsecond
    # distinguishes postings within that second.
    return stamp, stamp if stamp.microsecond else stamp.replace(microsecond=999999)


def _overlap(left, right):
    return left[0] <= right[1] and right[0] <= left[1]


def _reverse_bound(case_id, ledger, anchor, before, at, anchor_dated):
    """The record of the other kind beyond which no record of the anchor's kind competes for its step
    (the last outflow certainly before a destination's anchor, the first inflow certainly after a source's),
    as ``([row] or [], dated ids)``: one on the anchor's day that the clocks do not place gives way to the
    nearest one on another day."""
    other = "in" if before else "out"
    day = datetime.combine(at.date(), time.min)
    edge = ledger.records(other, ">" if before else "<", at,
                           order="asc" if before else "desc", limit=1)
    dated = _dated(case_id, edge)
    minutes = _minutes(case_id, [anchor, *edge])
    if anchor_dated:
        dated.add(int(anchor["id"]))
    if edge and _overlap(_clock_span(anchor, dated, minutes), _clock_span(edge[0], dated, minutes)):
        # Not certainly beyond the anchor: the bound is the nearest one on another day.
        edge = ledger.records(other, ">=" if before else "<",
                               day + timedelta(days=1) if before else day, order="asc" if before else "desc", limit=1)
        dated = _dated(case_id, edge)
    return edge, dated


def _crossed_limits(orders, boundary, reverse, before, anchor, window):
    """A later debit can precede the next receipt by number (and vice versa).

    The two selected postings need not themselves be inverted. Re-read
    both cuts in each conflicting declaration, keeping the two sides of
    a transfer symmetric. A rearrangement beyond the next same-kind
    entry cannot introduce an additional equal match.
    """
    if not any(note.get("disputed_books") for note in orders.values()):
        return False
    total = principal_ledger.units(anchor["amount"])
    amounts = [principal_ledger.units(row["amount"]) for row in window]
    for edge, backwards, primary in ((boundary, before, True), (reverse, not before, False)):
        if not edge:
            continue
        edge_id = int(edge[0]["id"])
        for group in orders.get(str(edge_id), {}).get("disputed_books", ()):
            if group is None:  # An unfinished search cannot exclude rivals across the cut.
                return True
            # Read outwards from the anchor. In a partial statement the
            # edge itself is still evidence against excluding a movement.
            ordered = group[::-1] if backwards else group
            limit = next(n for n, key, _, _ in ordered if key == edge_id)
            at = transaction_time.clock(edge[0])
            start = next((i + 1 for i, (_, key, _, _) in enumerate(ordered) if key == int(anchor["id"])), 0)
            tail = amounts[-EXACT_SUM_LIMIT:] if primary and total not in amounts else []
            # Never let the storage order of duplicate numbers settle
            # whether the rival or the boundary posting comes first.
            basis = "utc" if edge[0].get("trade_time_utc") is not None else "wall"
            for number, tied in groupby(ordered[start:], key=lambda item: item[0]):
                if (number < limit if backwards else number > limit):
                    break
                crossing = [value for _, key, moment, value in tied
                            if key != edge_id and moment and moment[0] == basis
                            and (moment[1] < at if backwards else moment[1] > at)]
                if not crossing:
                    continue
                if None in crossing:
                    return True
                rivals = [principal_ledger.units(value.copy_abs()) for value in crossing if (value > 0) == backwards]
                if total in rivals or (tail and rivals and len(crossing) > 1):
                    return True
                if len(rivals) != len(crossing):
                    break
                if tail:
                    tail.extend(rivals)
                    if any(sum(tail[-size:]) == total for size in range(2, min(len(tail), EXACT_SUM_LIMIT) + 1)):
                        return True
                    tail = tail[-EXACT_SUM_LIMIT:]
    return False


def _reverse_competitors(case_id, ledger, anchor, before, at, amount, anchor_dated, edge, edge_dated):
    """Other records of the anchor's kind that could equally have funded (spent) its step with its amount.

    A destination's competitors are the inflows since the last outflow
    certainly before the anchor; a source's, the outflows until the next
    inflow certainly after it. A record whose order against a bound is not
    proved (the same time, or a date-only record on its day) counts (H1)."""
    from .money import money_decimal
    same = "out" if before else "in"
    day = datetime.combine(at.date(), time.min)
    dated = set(edge_dated)
    bound = transaction_time.clock(edge[0]) if edge else None
    far = datetime.combine(bound.date(), time.min) + (timedelta(days=1, microseconds=-1) if before else timedelta()) if edge else None
    near = day if before else day + timedelta(days=1, microseconds=-1)
    low, high = (near, far) if before else (far, near)
    rows = ledger.records(same, ">=", low, until=high)
    rows = [row for row in rows if money_decimal(row["amount"]) == amount]
    dated |= _dated(case_id, rows)

    minutes = _minutes(case_id, [anchor, *edge, *rows])
    if anchor_dated:
        dated.add(int(anchor["id"]))
    start = _clock_span(anchor, dated, minutes)
    end = _clock_span(edge[0], dated, minutes) if edge else None

    def competes(row):
        span = _clock_span(row, dated, minutes)
        if before:
            return start[0] <= span[1] and (end is None or span[0] <= end[1])
        return span[0] <= start[1] and (end is None or end[0] <= span[1])
    return [row for row in rows if competes(row)]


_NOT_THE_ANCHOR = """f.id<>? and f.id not in (select m.flow_id from fact_fold_members m join fact_fold_members a
        on a.case_id=m.case_id and a.kept_id=m.kept_id where a.case_id=? and a.flow_id=?)
    and f.id not in (select m.flow_id from event_members m join event_members a on a.case_id=m.case_id
        and a.event_id=m.event_id where a.case_id=? and a.flow_id=? and a.status='confirmed' and m.status='confirmed')"""


_COMPARISONS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


def _retained_until(ledger, anchor_span):
    """No debit before this cutoff. This proves nothing about funding the debit itself."""
    from . import balance_chain
    anchor, case_id, account = ledger.anchor, ledger.case_id, ledger.account
    if anchor.get("self_account") != account or anchor.get("balance") is None:
        return None
    following = ledger.records("out", ">", anchor_span[1], limit=1, full=True)
    if not following:
        return None
    [debit] = following
    start, end = anchor_span[0], transaction_time.clock(debit)
    if _other_ledgers_between(case_id, account, anchor, start, end, [int(anchor["id"])], others=ledger.others):
        return None
    rows = balance_chain.closed_rows_by_time(case_id, account, ledger.currency, start, end, after=True)
    if not rows or [rows[1]["id"], rows[-2]["id"]] != [int(anchor["id"]), int(debit["id"])]:
        return None
    if any(row["payee_account"] != account for row in rows[1:-2]):
        return None
    if not balance_chain.closed_by_time(case_id, [(account, ledger.currency, start, end)])[0]:
        return None
    return transaction_time.text(end)


def _direction_contradicted(ledger, anchor, window):
    """Veto a step only for an exact opposite movement of the anchor or a window row.

    The first leg needs the preceding balance, including across midnight. Read whole boundary
    days so an imprecise third clock cannot be hidden behind a more precise neighbour. Neither
    the opening witness nor earlier records are themselves movements under review.
    """
    from . import balance_chain
    from .money import money_decimal
    account, case_id = ledger.account, ledger.case_id
    own = {int(row["id"]): row for row in [anchor, *window] if row.get("self_account") == account}
    if not any(row.get("balance") is not None for row in own.values()):
        return False
    ordered = sorted(own.values(), key=transaction_time.clock)
    first, last = transaction_time.clock(ordered[0]), transaction_time.clock(ordered[-1])
    previous = ledger.records("any", "<", first, order="desc", limit=1, full=True)
    # Most steps have no opposite movement. Only expand the boundary days
    # to check for hidden ties if the arithmetic first finds a possible veto.
    possible = set()
    stretch = previous + ordered
    for left, right in zip(stretch, stretch[1:]):
        if (left.get("balance") is None or right.get("balance") is None
                or left.get("self_account") != account
                or (left.get("trade_time_utc") is None) != (right.get("trade_time_utc") is None)):
            continue
        amount = money_decimal(right["amount"])
        movement = -amount if right.get("payer_account") == account else amount
        if movement and money_decimal(left["balance"]) - money_decimal(right["balance"]) == movement:
            possible.add((int(left["id"]), int(right["id"])))
    if not possible or _untimed(case_id, account, ledger.currency):
        return False
    start = transaction_time.clock(stretch[0])
    rows = ledger.records("any", ">=", datetime.combine(start.date(), time.min),
                          until=datetime.combine(last.date(), time.max), full=True)
    if int(anchor["id"]) in own:
        rows.append(anchor)
    dated, minutes = _dated(case_id, rows), _minutes(case_id, rows)
    spans = sorted((_clock_span(row, dated, minutes), int(row["id"])) for row in rows)
    # A whole day/minute can overlap several otherwise distinct records.
    latest, prior, pairs = None, None, []
    for index, ((low, high), key) in enumerate(spans):
        isolated = (key not in dated and (latest is None or latest < low)
                    and (index + 1 == len(spans) or high < spans[index + 1][0][0]))
        if (isolated and (prior, key) in possible
                and spans[index - 1][0][0].replace(microsecond=0) != low.replace(microsecond=0)):
            pairs.append((prior, key))
        prior = key if isolated else None
        latest = max(latest, high) if latest else high
    if not pairs:
        return False
    ids = {key for pair in pairs for key in pair}
    if balance_chain.unregistered(case_id, ids):
        return True
    statements = balance_chain._statements(case_id)
    for key, stream, positions in balance_chain.trace_streams(case_id, ids):
        for left, right in pairs:
            a, b = positions.get(left), positions.get(right)
            if a is None or b is None or abs(a - b) != 1:
                continue
            if statements:
                points = sorted((*balance_chain._wall_span(stream[i][0]), stream[i][0]["flow_id"]) for i in (a, b))
                if balance_chain._withheld_segments(case_id, {"pair": (*key, points)}, statements):
                    continue
            return True
    return False


class _StepLedger:
    """Read a small account once, for exactly one anchor in the caller's locked view.

    The cap bounds the copy, never the evidence. A partial account uses the original
    ordered SQL ranges. Keep all clocks, currencies and opposing ledgers in the probe,
    including the records excluded from the own-ledger ranges by the anchor's folds.
    """

    def __init__(self, case_id, account, anchor):
        self.case_id, self.account, self.anchor = case_id, account, anchor
        self.currency = anchor.get("currency") or ""
        self.own = self.others = None
        self.mixed = True
        self.undated = False
        if not account:
            return
        rows = db.q(f"""select f.*,cast({transaction_time.sql_clock("f")} as varchar) _clock,
                ({_NOT_THE_ANCHOR}) _candidate
            from effective_flows f where case_id=? and (payer_account=? or payee_account=?)
                and payer_account is distinct from payee_account limit ?""",
            [anchor["id"], case_id, anchor["id"], case_id, anchor["id"], case_id, account, account, PROOF_WINDOW + 1])
        if len(rows) > PROOF_WINDOW:
            self.undated = bool(db.q_raw(f"""select 1 from {db.case_flows(case_id)} where case_id=?
                and self_account=? and currency=? and trade_time is null limit 1""", [case_id, account, self.currency]))
            return
        keeps = _keeps_ledger(case_id, account)
        self.mixed = any((row["trade_time_utc"] is None) != (anchor.get("trade_time_utc") is None) for row in rows)
        self.own, others = [], []
        for row in rows:
            clock, candidate = row.pop("_clock"), row.pop("_candidate")
            if row["self_account"] == account or not keeps and not row["self_account"]:
                if clock is None and row["currency"] == self.currency:
                    self.undated = True
                if candidate and clock is not None:
                    row["trade_time"] = clock
                    self.own.append((transaction_time.parsed(clock), row))
            elif row["currency"] == self.currency:
                others.append({"id": row["id"], "trade_time_utc": row["trade_time_utc"],
                               "stamp": clock, "amount": row["amount"]})
        self.own.sort(key=lambda item: (item[0], item[1]["id"]))
        # An opposing row in a confirmed event or fold needs the complete SQL
        # membership check, including own records outside this account's endpoints.
        if competing_accounts(case_id).get(account) or card_competitors(case_id, account):
            # The fast endpoint probe can omit other spellings or separately reported cards.
            return
        ids = [row["id"] for row in others]
        if not ids or not db.q_raw("""select 1 from fact_fold_members where case_id=? and flow_id in (select unnest(?::bigint[]))
                union all select 1 from event_members where case_id=? and status='confirmed'
                and flow_id in (select unnest(?::bigint[])) limit 1""", [case_id, ids, case_id, ids]):
            self.others = others

    def records(self, kind, comparison, at, *, until=None, order="asc", limit=None, other_currency=False, full=False):
        if self.own is None:
            return _ledger_records(self.case_id, self.account, self.anchor, kind, comparison, at,
                                   until=until, order=order, limit=limit, other_currency=other_currency, full=full)
        found = []
        compare = _COMPARISONS[comparison]
        for stamp, row in reversed(self.own) if order == "desc" else self.own:
            if ((kind == "in" and row["payee_account"] != self.account)
                    or (kind == "out" and row["payer_account"] != self.account)):
                continue
            if (row["currency"] != self.currency) != other_currency:
                continue
            if at is not None and not compare(stamp, at):
                continue
            if until is not None and (stamp > until if comparison.startswith(">") else stamp < until):
                continue
            found.append(row)
            if limit and len(found) >= limit:
                break
        return found


def _ledger_records(case_id, account, anchor, kind, comparison, at, *, until=None, order="asc", limit=None,
                    other_currency=False, full=False):
    """The account's own-ledger records of one kind on one side of ``at`` (up to ``until``), not the anchor's own.

    ``kind`` is ``in`` (the account receives), ``out`` (it pays) or ``any``;
    the anchor's currency, or with ``other_currency`` every other one."""
    endpoint = {"in": "payee_account=?", "out": "payer_account=?", "any": "(payer_account=? or payee_account=?)"}[kind]
    params = [case_id, account, *([account] * (2 if kind == "any" else 1)), anchor.get("currency") or ""]
    # Records with no own column are the account's ledger only when it keeps none of its own (v21, T4).
    bare = "" if _keeps_ledger(case_id, account) else " or coalesce(self_account,'')=''"
    clauses = []
    if at is not None:
        clauses.append(f"trade_time {comparison} cast(? as timestamp)")
        params.append(transaction_time.text(at))
    if until is not None:
        clauses.append(f"trade_time {'<=' if comparison.startswith('>') else '>='} cast(? as timestamp)")
        params.append(transaction_time.text(until))
    rows = _query(f"""select {'f.*' if full else 'f.id,f.amount,f.currency,f.trade_time_utc'},cast(trade_time as varchar) _clock
        from effective_flows f where case_id=? and (self_account=?{bare}) and {endpoint}
          and {"currency is distinct from ?" if other_currency else "currency=?"}
          and payer_account is distinct from payee_account and trade_time is not null
          {''.join(' and ' + clause for clause in clauses)} and {_NOT_THE_ANCHOR}
        order by trade_time {order},id {order} {f'limit {int(limit)}' if limit else ''}""",
        [*params, anchor["id"], case_id, anchor["id"], case_id, anchor["id"]])
    for row in rows:
        row["trade_time"] = row.pop("_clock")
    return rows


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


# Why a step is not proven when another ledger's records bar it (a counterpart clock, records the own
# ledger does not show): the canvas shows its dot even for an automatic step (v21, coordinator 12-11).
OTHER_LEDGER = "other_ledger"


# A unique amount match can be strong even when no part of the debit must
# come from the selected credits. Scores are not percentages of principal.
BALANCE_PROVEN, BALANCE_PARTIAL, AMOUNT_MATCH = "balance_proven", "balance_partial", "amount_match"
GRADE_SCORES = {BALANCE_PROVEN: 100, BALANCE_PARTIAL: 70, AMOUNT_MATCH: 95}


def _figure(units, currency):
    """A program-computed amount for a sentence: grouped, two decimals, its currency."""
    text = f"{units // 100:,}.{units % 100:02d}"
    return f"{text}元" if currency in ("CNY", "RMB", "人民币") else f"{text} {currency}"


def proof(case_id, account, anchor, decision, direction):
    """Grade the correspondence; return conditional bounds only for a closed book.

    The complete outgoing run is one target: the separate extremes of its
    members need not be jointly attainable. Only a forced whole debit gets
    full marks. A positive lower bound can prove a smaller share. A zero
    lower bound means the selected inflows need not fund the debit at all,
    unlike an unknown bound when the book or its ordering cannot be proved.
    The decision itself is unchanged, and the grade is never stored.
    """
    with db.read_lock():
        return _proof(case_id, account, anchor, decision, direction)


def _proof(case_id, account, anchor, decision, direction):
    from . import balance_chain, principal, principal_ledger
    if decision.get("status") != "proven" or decision.get("rule") not in ("exact_amount", "exact_sum"):
        return None
    anchor = trace_anchor(case_id, account, anchor, direction)
    chosen = [int(row["id"]) for row in decision["rows"]]
    before = direction == "source"
    currency = anchor.get("currency") or ""
    basis = "exact_amount_unique" if decision["rule"] == "exact_amount" else "exact_sum_run"
    total = sum(principal_ledger.units(row["amount"]) for row in decision["rows"])
    result = {"grade": AMOUNT_MATCH, "score": GRADE_SCORES[AMOUNT_MATCH], "basis": basis, "balance": "unverified",
              "certain": None, "total": principal_ledger.money(total), "currency": currency}

    def unverified():
        if before:
            what = "唯一等额入账" if len(chosen) == 1 else f"紧前{len(chosen)}笔入账合计"
        else:
            what = "唯一等额出账" if len(chosen) == 1 else f"紧随{len(chosen)}笔出账合计"
        return {**result, "sentence": f"余额未能逐笔核对，{what}{_figure(total, currency)}按金额对应。"}

    # An absent or negative chosen balance cannot support a closed, non-negative
    # book. Check the actual rows, never a balance supplied by the caller.
    if db.q_raw("""select 1 from flows where case_id=? and id in (select unnest(?::bigint[]))
                   and (balance is null or balance<0) limit 1""", [case_id, chosen]):
        return unverified()
    # Only a confirmed event can bridge to a different own record. Preserve
    # the visible-ledger ambiguity check then. Otherwise the anchor itself
    # must pass the same effective-flow check as every chosen record.
    own_id = int(anchor["id"])
    if db.q_raw("select 1 from event_members where case_id=? and flow_id=? and status='confirmed' limit 1",
                [case_id, own_id]):
        bridge = own_anchor(case_id, account, anchor)
        if not bridge:
            return unverified()
        own_id = int(bridge["id"])
    ids = [own_id, *chosen]
    effective = {int(row["id"]): row for row in db.q_raw(
        """select id,trade_time,amount,self_account,payer_account,payee_account from effective_flows
           where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, ids])}
    own = effective.get(own_id)
    if not own or own.get("self_account") != account or own.get("payer_account" if before else "payee_account") != account:
        return unverified()
    clocks = {key: row["trade_time"] for key, row in effective.items()}
    if len(clocks) != len(ids) or any(value is None for value in clocks.values()) or _dated(case_id, [
            {"id": key, "trade_time": value, "trade_time_utc": None} for key, value in clocks.items()]):
        return unverified()
    rows, chain = balance_chain.closed_rows_read(case_id, account, currency, min(clocks.values()), max(clocks.values()))
    if rows is None:
        return None if chain == "readings_disagree" else unverified()
    # A physically consecutive chain can bypass the time reader. The
    # amount match may stand, but a gap inside its balance witnesses
    # still prevents certifying a share.
    if chain == "posting":
        if len(transaction_time.domains(rows)) != 1:
            return unverified()
        zone = timezone.utc if rows[0].get("trade_time_utc") is not None else None
        stamps = [transaction_time.clock(row).replace(tzinfo=zone) for row in rows]
        if (principal_ledger.source_currency_gaps(case_id, account, ids, start=min(stamps), end=max(stamps))
                or local_gap(case_id, account, currency, min(stamps), max(stamps))):
            return unverified()
    try:
        signed = [principal_ledger.units(row["amount"]) * (1 if row["payee_account"] == account else -1) for row in rows]
        balances = [principal_ledger.units(row["balance"]) for row in rows]
    except (TypeError, ValueError):
        # No balance, a negative one or an amount past the cent: not a non-negative book here.
        return unverified()
    position = {int(row["id"]): index for index, row in enumerate(rows)}
    if any(key not in position for key in ids) or any((row["payee_account"] == account) == (row["payer_account"] == account)
                                                      for row in rows):
        return unverified()
    # Check each leg before combining outgoing entries. The aggregate must
    # not disguise an opposite movement or an unequal event bridge.
    if (total <= 0 or abs(signed[position[own_id]]) != total
            or any(signed[position[key]] != (1 if before else -1) * principal_ledger.units(row["amount"])
                   for key, row in zip(chosen, decision["rows"]))):
        return unverified()
    entries = [{"id": str(row["id"]), "direction": "in" if amount > 0 else "out", "amount": abs(amount),
                "post_balance": balance} for row, amount, balance in zip(rows, signed, balances)]
    # The earlier neighbour's balance opens the interval.
    opening, entries = balances[0], entries[1:]
    places = sorted(position[key] - 1 for key in chosen)
    # The chosen records lie past the anchor (before it, for a source); an anchor reached through a
    # confirmed event may stand elsewhere in its own ledger.
    if any((position[key] > position[int(own["id"])]) == before for key in chosen):
        return unverified()
    if before:
        sources, target = {str(key) for key in chosen}, str(own["id"])
    else:
        if places != list(range(places[0], places[0] + len(places))):
            return unverified()
        # The run as one debit (its joint lower bound); the ledger moves the same.
        run = entries[places[0]:places[-1] + 1]
        entries[places[0]:places[-1] + 1] = [{"id": "run", "direction": "out", "amount": sum(e["amount"] for e in run),
                                              "post_balance": run[-1]["post_balance"]}]
        sources, target = {str(own["id"])}, "run"
    try:
        allocated = principal.allocate_ledger(opening, entries, sources, [target])
    except ValueError:
        return unverified()
    if allocated["status"] != "ok":
        return unverified()
    if chain == "time":
        result["chain"] = chain
    bounds = allocated["targets"][0]
    lower, upper = bounds["min"], bounds["max"]
    result.update(lower=principal_ledger.money(lower), upper=principal_ledger.money(upper))
    if lower:
        result["certain"] = result["lower"]
    index = position[own_id]
    first = min(position[key] for key in chosen) if before else index
    prior = balances[first] - signed[first]
    source = "所选入账" if before else "本笔入账"
    if lower == upper == total:
        result.update(grade=BALANCE_PROVEN, score=GRADE_SCORES[BALANCE_PROVEN],
                      basis="balance_certain", balance="whole")
        if before:
            sentence = f"出账后余额{_figure(balances[index], currency)}，本笔出账中至少{_figure(lower, currency)}来自所选入账。"
        else:
            sentence = f"入账前余额{_figure(prior, currency)}，出账{_figure(total, currency)}全部来自本笔入账。"
        if len(sentence) > 60:
            sentence = f"按账面，出账{_figure(total, currency)}全部来自{source}。"
    elif upper == 0:
        result["balance"] = "excluded"
        sentence = "金额对应，但按账面余额，所选入账无法解释这笔出账。"
    else:
        low, high = _figure(lower, currency), _figure(upper, currency)
        if lower:
            result.update(grade=BALANCE_PARTIAL, score=GRADE_SCORES[BALANCE_PARTIAL],
                          basis="balance_range", balance="part")
            reason = f"入账前余额{_figure(prior, currency)}" if prior else "期间另有入账"
            sentence = f"{reason}，出账中至少{low}、至多{high}来自{source}。"
        else:
            result["balance"] = "covers"
            reason = (f"入账前余额{_figure(prior, currency)}已够支付" if prior >= total else
                      "原有余额和其他入账合计已够支付" if prior else "其余入账已够支付")
            sentence = f"{reason}，金额对应，{source}可解释{low}至{high}。"
        if len(sentence) > 60:
            sentence = f"资金混同，{source}可解释{result['lower']}至{result['upper']}，币种同本笔。"
    return {**result, "sentence": sentence}
