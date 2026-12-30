"""Bounded chronological exploration using source evidence, never import IDs."""
from collections import defaultdict
from bisect import bisect_left, bisect_right
from contextlib import contextmanager, suppress
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache, wraps
from itertools import groupby
import operator
import re
from typing import NamedTuple

from . import account_keys, counterparty, db, event_resolution, principal_ledger, scoped_flows, time_precision, transaction_time
import json
import logging
import re
import threading

import duckdb

MAX_NEIGHBORS = 4096


def _ordered_group(group, account, metadata):
    """A posting sequence is local to one own ledger and currency."""
    if len(group) <= 1:
        return list(group)
    if any(row.get("self_account") != account for row in group):
        return None
    currencies = {row.get("currency") or "" for row in group}
    if len(currencies) != 1 or principal_ledger.unknown_currency(next(iter(currencies))):
        return None
    ordered = principal_ledger.source_order([{**row, "id": str(row["id"])} for row in group], metadata)
    by_id = {str(row["id"]): row for row in group}
    return [by_id[row["id"]] for row in ordered] if ordered is not None else None


LIMITED = "limited"
# A destination step answered by a balance: nothing left the account before the time it names.
RETAINED = "retained_until"
COVERED = "debt_covered"
# An equal amount or sum whose share of the anchor the balances bound short of the whole, and one they cannot check.
SHARED, SUM_ALONE = "balance_share", "equal_sum_alone"
# A payment of the step was, or may have been, sent back (``returned``): the way of the money is open.
RETURNED = "payment_returned"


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
                  " and trade_time>=cast(? as timestamp) and trade_time<cast(? as timestamp) order by trade_time,id limit ?",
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
    table = _flows(case_id, account, "effective_visible_flows")
    totals = _query(f"""select count(*) total,
        count(*) filter(where trade_time < cast(? as timestamp)) earlier,
        count(*) filter(where trade_time is null) undated
        from {table} where case_id=? and (payer_account=? or payee_account=? or own_transfer='unknown' and self_account=?)""",
        [at, case_id, account, account, account])[0]
    output = {"rows": [anchor], "total": totals["total"], "pos": None,
              "ordering": {"status": "unknown", "reasons": ["anchor_time_unknown"]}}
    if not at:
        return output
    source = f"from {table} f where case_id=? and (payer_account=? or payee_account=? or own_transfer='unknown' and self_account=?)"
    params = [case_id, account, account, account]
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
    rows = _query(f"""select f.* from {_flows(case_id, account, "effective_visible_flows")} f where f.case_id=? and f.self_account=?
        and (f.id=? or f.id in (
          select m.flow_id from event_members m join event_members a
            on a.case_id=m.case_id and a.event_id=m.event_id
          where a.case_id=? and a.flow_id=? and a.status='confirmed' and m.status='confirmed'))
        order by f.id limit 2""", [case_id, account, anchor["id"], case_id, anchor["id"]])
    return rows[0] if len(rows) == 1 else None


def own_record(case_id, account, anchor):
    """The record a step of ``account`` is read from, and whether its place in the account's ledger is known.

    That is ``anchor`` itself where the account's ledger states it, or where the case holds no ledger of the account;
    otherwise the one record of that ledger known to be the same payment (``SAME_PAYMENT``, a confirmed event, or
    ``ANSWERED_ONE``: from there on the step goes by what that record says arrived or was paid, not by the anchor's amount)."""
    if not {"self_account", "payer_account", "payee_account"} <= anchor.keys():
        [stated] = db.q("select * from effective_flows_among(?,[?::bigint])", [case_id, int(anchor["id"])]) or [
            dict.fromkeys(("self_account", "payer_account", "payee_account"))]
        anchor = {**stated, **anchor}
    if (anchor.get("self_account") or "") == account:
        return anchor, True
    flows, key = _flows(case_id, account), [case_id, anchor["id"]]
    answered = f"""select m.flow_id from {ANSWERED_ONE} m join {ANSWERED_ONE} a on a.case_id=m.case_id and a.unit=m.unit
                           and a.side<>m.side where a.case_id=? and a.flow_id=?"""
    rows = db.q(f"""select f.*,cast(f.trade_time as varchar) _written,f.id in ({answered}) _answered
          from {flows} f where f.case_id=? and f.self_account=?
          and f.id in (select m.flow_id from {SAME_PAYMENT} m join {SAME_PAYMENT} a on a.case_id=m.case_id and a.kept_id=m.kept_id
                       where a.case_id=? and a.flow_id=?
                       union all select m.flow_id from event_members m join event_members a on a.case_id=m.case_id
                           and a.event_id=m.event_id where a.case_id=? and a.flow_id=? and a.status='confirmed' and m.status='confirmed'
                       union all {answered})
          and not {counterparty.SQL_REPEATED_IN_LEDGER.format('f')}
        order by f.id limit 2""", [*key, case_id, account, *key, *key, *key])
    if len(rows) == 1:
        [own] = rows
        written, exchanged = own.pop("_written"), own.pop("_answered")
        own["trade_time"] = own.get("trade_time_original") or written
        # Paid in one currency and received in another, only an answer says that it is one payment.
        if (exchanged or own["currency"] == anchor["currency"]) and all(
                (own[end] == account) == (anchor[end] == account) for end in ("payer_account", "payee_account")):
            return own, True
    return anchor, not rows and not _keeps_ledger(case_id, account)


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
    if principal_ledger.unknown_currency(currency):
        return {"rows": [], "status": "unknown", "reasons": ["currency_evidence_unknown"]}
    if not anchor.get("trade_time"):
        return {"rows": [], "status": "unknown", "reasons": ["anchor_time_unknown"]}
    before = direction == "source"
    endpoint, comparison, order = ("payee_account", "<=", "desc") if before else ("payer_account", ">=", "asc")
    # A record with no counterparty (cash, fees, interest) or a name only is a
    # terminal of the own account, never skipped (F37); the own side must be named.
    # A two-ended table (payer and payee on every row, no own side) is read by
    # endpoint: payer = account is its outflow, payee = account its inflow (F28).
    source = f"""from {_flows(case_id, account)} f where case_id=? and (self_account=? or coalesce(self_account,'')='')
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
    PROOF_WINDOW records, nearest first. Proved is one of these two, and only where the balances show
    that the whole of it came from the anchor (for a source, that the whole anchor came from it; ``_by_balances``):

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
    through part of them), or neither the clocks nor, for a destination, the
    balances of the closed own ledger (``_closed_book``) place a window boundary,
    the step is ``order_unknown``: import IDs never settle a tie. A run that takes
    all of such records holds in every order. Several equal amounts
    (``several_exact_amounts``), a record of the anchor's kind arriving before
    any candidate (``window_empty``), a window past its bound
    (``window_limit``) or anything else (``no_exact_amount``) leave the step
    undecided. No candidate at all is nothing to decide. Where a closed ledger
    shows only credits up to the next debit, an empty destination window is
    answered instead (``retained_until``): the whole amount was still in the
    account then, whatever later debits it may have funded. ``candidates``
    are the records the rule considered.

    A payment that was sent back is no destination: the trace goes on from its return (``_past_returns``).
    """
    with one_reading():
        if direction == "target" and (debt := _covered_debt(case_id, account, anchor)) is not None:
            return {"status": "none", "rule": COVERED, "debt": debt, "rows": [], "candidates": []}
        decision = _by_balances(case_id, account, anchor, _proven(case_id, account, anchor, direction), direction)
        return _past_returns(case_id, account, anchor, decision) if direction == "target" else decision


def _covered_debt(case_id, account, anchor):
    """What the account owed before a receipt that went into that debt whole, or None: nothing of it is left to follow.
    The row right before the receipt prints the debt itself; one that is only worked out leaves the step open."""
    anchor, known = own_record(case_id, account, anchor)
    if (not known or anchor.get("self_account") != account or anchor.get("balance") is None or Decimal(anchor["balance"]) > 0
            or principal_ledger.unknown_currency(anchor.get("currency") or "")):
        return None
    currency = anchor["currency"]
    clocks, own = _once(("own", case_id, account, currency), lambda: _own_ledger(case_id, account, currency))
    place = next((place for place, row in enumerate(own) if row["id"] == int(anchor["id"])), 0)
    if not place or own[place - 1]["balance"] != Decimal(anchor["balance"]) - Decimal(anchor["amount"]):
        return None
    rows = _closed_after(case_id, account, currency, anchor, clocks, own, place - 1, place)
    return -own[place - 1]["balance"] if rows and len(rows) == 2 else None


_RETURN_WORDS = re.compile("退汇|退回|退票|退款|退货|退还|返还|冲正|冲销|撤销|撤消|抹账|拒付|失败|不符")
# What the bank itself sends back or takes back: it may come from an account of the bank's own, whoever was paid.
_SENT_BACK = re.compile("退汇|退回|退票|冲正|冲销|撤销|撤消|抹账|拒付|失败|不符")
_NUMBER_IN_TEXT = re.compile(r"(?<![0-9A-Za-z])[0-9A-Za-z]*[0-9][0-9A-Za-z]*(?![0-9A-Za-z])")


def returns(case_id, account):
    """The receipts of the account whose own text says that money came back. They count as any receipt does: the text
    decides no amount, only where a trace goes on."""
    return [dict(row) for row in _of_case("returns", case_id, lambda: _returns_of(case_id)).get(account, ())]


def _returns_of(case_id):
    """{account: its returns by time}. No projection changes a record's text, so the few that say it are found among the
    records as stored, and only those are read as they count."""
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? and regexp_matches(coalesce(summary,''),?)",
                                         [case_id, _RETURN_WORDS.pattern])]
    found = defaultdict(list)
    for row in db.q_raw("select * from effective_flows_among(?,?) order by trade_time,id", [case_id, ids]) if ids else ():
        if row["trade_time"] is not None and row["payee_account"] and row["self_account"] == row["payee_account"] != row["payer_account"]:
            found[row["payee_account"]].append(row)
    return dict(found)


def _numbers_in(text):
    return {found for found in _NUMBER_IN_TEXT.findall(text) if len(found) >= 6}


def _returned(case_id, account, payments):
    """{payment: its return, or None where one only may be}. The return names the payment's own number, which no other
    payment of the account has, and gives back its whole amount, from the same party where both rows name one. One
    without such a number that fits otherwise (``_may_return``) proves nothing, nor does a number beside another amount or party."""
    found = {}
    for paid in db.q_raw("select * from effective_flows_among(?,?) order by id", [case_id, sorted({int(row["id"]) for row in payments})]):
        if paid["trade_time"] is None:
            continue
        number = (paid.get("trade_no") or "").strip()
        for back in returns(case_id, account):
            if back["trade_time"] < paid["trade_time"] or back["id"] == paid["id"] or back["currency"] != paid["currency"]:
                continue
            numbers = _numbers_in(back["summary"])
            fits = back["amount"] == paid["amount"]
            party = not back["payer_account"] or not paid["payee_account"] or back["payer_account"] == paid["payee_account"]
            if len(number) >= 6 and number in numbers:
                alone = db.q_raw(f"""select count(*) n from {_flows(case_id, account)} where case_id=? and payer_account=?
                    and self_account=? and trim(trade_no)=?""", [case_id, account, account, number])[0]["n"] == 1
                named = [other for other in returns(case_id, account) if number in _NUMBER_IN_TEXT.findall(other["summary"])]
                found[int(paid["id"])] = back if fits and party and alone and len(named) == 1 and back["trade_time"] > paid["trade_time"] else None
                break
            if fits and _may_return(case_id, account, paid, back, numbers):
                found.setdefault(int(paid["id"]), None)
    return found


def _may_return(case_id, account, paid, back, numbers):
    """Whether a receipt of the payment's amount whose text speaks of a return may be that payment's, its number unsaid.

    A number in the text (a date, a batch, an account) speaks against it only where it is another payment's of the account.
    So does a sender the payment did not go to, unless the words are the bank's own or the account never paid it as much:
    then nothing else explains the receipt."""
    paid_out = f"from {_flows(case_id, account)} where case_id=? and self_account=? and payer_account=? and id<>?"
    if numbers and db.q_raw(f"select 1 {paid_out} and trim(trade_no) in (select unnest(?::varchar[])) limit 1",
                            [case_id, account, account, paid["id"], sorted(numbers)]):
        return False
    sender = back["payer_account"]
    return (not sender or not paid["payee_account"] or sender == paid["payee_account"] or bool(_SENT_BACK.search(back["summary"]))
            or not db.q_raw(f"select 1 {paid_out} and payee_account=? and currency=? and amount>=? and trade_time<=? limit 1",
                            [case_id, account, account, paid["id"], sender, back["currency"], back["amount"], back["trade_time"]]))


def _past_returns(case_id, account, anchor, decision):
    """The decision past a payment that was sent back whole: that of the return, ``_from`` which it is read. The money of
    the receipt is then the money of the return, so only a payment that is the whole receipt is passed. Any other
    payment sent back leaves the step open. So does one that only may have been, where a line would be drawn to it. What the
    balances say of its share is so either way: it left the account, whatever came back later."""
    considered = decision["rows"] or decision["candidates"]
    back = _returned(case_id, account, considered) if considered and returns(case_id, account) else {}
    if not back:
        return decision
    if decision["status"] == "pending" and not any(back.values()):
        return decision
    [first, *more] = considered
    again = back.get(int(first["id"]))
    if decision["status"] == "proven" and not more and again and Decimal(str(first["amount"])) == Decimal(str(anchor["amount"])):
        return {"_from": again, **proven(case_id, account, again, "target")}
    return {"status": "pending", "rule": RETURNED, "rows": [], "candidates": considered}


def may_be_returned(case_id, account, payments):
    """Whether a payment of these was sent back or may have been: no line is drawn to it then."""
    return bool(returns(case_id, account) and _returned(case_id, account, payments))


def return_note(case_id, account, payments):
    """What a range says beside it where money of a payment may have come back: a return without a number, of the same
    party and amount, with no other payment of that amount to that party before it that it could belong to."""
    if not (later := returns(case_id, account)):
        return ""
    paid = db.q_raw("select * from effective_flows_among(?,?) order by trade_time,id", [case_id, sorted({int(row["id"]) for row in payments})])
    found = 0
    for row in paid:
        if row["trade_time"] is None or not row["payee_account"]:
            continue
        back = next((back for back in later if back["trade_time"] > row["trade_time"] and back["payer_account"] == row["payee_account"]
                     and back["amount"] == row["amount"] and back["currency"] == row["currency"]
                     and _may_return(case_id, account, row, back, _numbers_in(back["summary"]))), None)
        found += bool(back) and db.q_raw(f"""select count(*) n from {_flows(case_id, account)} where case_id=? and self_account=? and payer_account=?
            and payee_account=? and amount=? and currency=? and trade_time<=?""",
            [case_id, account, account, row["payee_account"], row["amount"], row["currency"], back["trade_time"]])[0]["n"] == 1
    return f"其中{found}笔支出之后有同一对方的同额退款入账，可能是退回，待核。" if found else ""


def _by_balances(case_id, account, anchor, decision, direction):
    """An equal amount or sum is a candidate, no proof: other money of the account may have paid it. It stands only
    where its least share is the whole (``_proof``). A share the balances bound short of that is the answer for a source,
    which nothing reads further (``SHARED``, with its ``proof``). A destination waits for the reading of the originals, which
    states the range of every payment of the window (``trace_route``). Unchecked balances leave either open (``SUM_ALONE``)."""
    if decision["status"] != "proven":
        return decision
    proof = _proof(case_id, account, anchor, decision, direction)
    if proof["grade"] == BALANCE_PROVEN:
        return decision
    if proof["balance"] == "unverified":
        return {"status": "pending", "rule": SUM_ALONE, "rows": [], "candidates": decision["candidates"]}
    return {"status": "none" if direction == "source" else "pending", "rule": SHARED, "rows": [],
            "candidates": decision["candidates"], "shared": [str(row["id"]) for row in decision["rows"]], "proof": proof}


_reading = threading.local()


@contextmanager
def one_reading(*, copies_in_snapshot=False):
    """Steps decided within it read once what does not depend on the step: an account's own ledger and numbers,
    the other ledgers' records of it, the waiting rows. The connection lock is held throughout and the
    decisions write to no table these come from, so none of it can go out of date before it is let go. Nor do
    they roll a transaction of their own back and go on: the copies made in it (``_flows``) would be gone.

    A read snapshot keeps copies to its end, so in one they are made only for a reader of many questions."""
    with db.read_lock():
        if getattr(_reading, "kept", None) is not None:
            yield
            return
        _reading.kept, _reading.tables, _reading.made = {}, {}, 0
        _reading.copies = copies_in_snapshot or not db.in_read_snapshot()
        try:
            yield
        finally:
            _reading.kept = None
            for name in _reading.tables.values():
                _drop(name)


def _once(key, read):
    kept = getattr(_reading, "kept", None)
    if kept is None:
        return read()
    if key not in kept:
        kept[key] = read()
    return kept[key]


def _of_case(part, case_id, read):
    """``_once``, and for the questions after it too while nothing of the case changes (its analysis revision)."""
    from . import balance_chain
    return _once((part, case_id), lambda: balance_chain.kept(case_id, part, read))


# A round over many accounts keeps the copies of the last few; one step reads at most two accounts, in two views.
_TABLES_KEPT = 8
# What one copied record may take in memory, its names, banks and summary included. Ordinary ones take about 630 bytes.
_COPY_BYTES = 1024


def _copy_room():
    """How many more records may be copied: the engine holds temporary tables in memory, a dropped one until its
    transaction ends, so what they hold now is measured and all of them together may take an eighth of its limit."""
    [now] = db.q_raw("""select current_setting('memory_limit') most,(select coalesce(sum(memory_usage_bytes),0)
        from duckdb_memory() where tag='IN_MEMORY_TABLE') held""")
    return max(0, int((db.memory_bytes(now["most"]) // 8 - now["held"]) // _COPY_BYTES))


def _drop(name):
    if db.in_read_snapshot():
        return  # It goes with the snapshot's connection.
    # One made in a transaction that failed has gone with it.
    with suppress(duckdb.Error):
        db.con().execute(f"drop table if exists {name}")


def _flows(case_id, account, view="effective_flows", ids=()):
    """What to read the account's records of ``view`` from: every record it is an end or the own side of,
    computed from those records alone (scoped_flows), and within ``one_reading`` kept in a temporary table.

    The same questions are put to either. An account with more records than there is room for is not kept.
    ``ids``: records the question needs whatever their accounts are; those the account's do not hold are added."""
    if not account:
        return view
    ids = sorted(set(map(int, ids)))
    if getattr(_reading, "kept", None) is None or not _reading.copies or scoped_flows.laid_out() or not (table := _kept_copy(case_id, account, view)):
        return scoped_flows.of(case_id, [account], view, ids)
    if ids:
        held = {row["id"] for row in db.q_raw(f"select id from {table} where id in (select unnest(?::bigint[]))", [ids])}
        if missing := [item for item in ids if item not in held]:
            return f"(select * from {table} union all select * from {scoped_flows.among(case_id, missing, view)})"
    return table


def _kept_copy(case_id, account, view):
    """The temporary table of the account's records of ``view``, or None when there is no room for it."""
    if view == "effective_visible_flows" and not _kept_copy(case_id, account, "effective_flows"):
        # The effective records are asked for the most, and what is visible is no less.
        return None
    key = view, case_id, account

    def copy():
        if len(_reading.tables) >= _TABLES_KEPT:
            oldest = next(iter(_reading.tables))
            _drop(_reading.tables.pop(oldest))
            del _reading.kept[oldest]
        # Counted before it is copied: in a transaction, a copy made too large would keep its memory. The
        # records that may be the account's are no fewer than those that are.
        if not (room := _copy_room()) or db.q_raw(
                "select count(*) n from account_flow_ids(?,?)", [case_id, [account]])[0]["n"] > room:
            return None
        _reading.made += 1
        # A snapshot keeps the copies of an earlier reading in it, names included.
        name = f"temp.trace_read_{1 + len(db.snapshot_tables()) if db.in_read_snapshot() else _reading.made}"
        rows = f"select * from {scoped_flows.of(case_id, [account], view)}"
        if db.in_read_snapshot():
            db.snapshot_table(name.removeprefix("temp."), rows)
        else:
            db.con().execute(f"create or replace temp table {name} as {rows}")
        _reading.tables[key] = name
        return name
    return _once(key, copy)


def _proven(case_id, account, anchor, direction):
    from .money import money_decimal

    def pending(rule, candidates=()):
        return {"status": "pending", "rule": rule, "rows": [], "candidates": list(candidates)}
    before = direction == "source"
    currency = anchor.get("currency") or ""
    if principal_ledger.unknown_currency(currency) or transaction_time.clock(anchor) is None:
        return pending("order_unknown")
    # What another ledger books shares no proven clock with the account's own ledger (W3t): the step is read from the
    # account's own record of the payment, and is unplaced while its ledger is not known to show one.
    anchor, known = own_record(case_id, account, anchor)
    if not known or transaction_time.clock(anchor) is None:
        return {**pending("order_unknown"), "note": OTHER_LEDGER}
    # What stands before or after the anchor rests on clocks of one zone.
    if zone_unread(case_id, account, anchor):
        return pending("order_unknown")
    anchor = {**anchor, "trade_time": transaction_time.text(transaction_time.clock(anchor))}
    at = transaction_time.clock(anchor)
    same, other = ("out", "in") if before else ("in", "out")
    ledger = _StepLedger(case_id, account, anchor)
    # A record that states only its date may fall anywhere in that day (H1).
    day = datetime.combine(at.date(), time.min)
    day_end = day + timedelta(days=1, microseconds=-1)
    same_day = ledger.records(same, ">=", day, until=day_end)
    boundary = ledger.records(same, "<=" if before else ">=", at, order="desc" if before else "asc", limit=1)
    dated = _dated(case_id, [anchor, *boundary, *same_day])
    anchor_dated = int(anchor["id"]) in dated
    minutes = _minutes(case_id, [anchor, *boundary, *same_day])
    anchor_span = _clock_span(anchor, dated, minutes)
    # A record of the anchor's kind that may come on either side of it leaves the window unplaced, unless the balances
    # show that all of them came before it.
    if tied := [row for row in same_day if _overlap(anchor_span, _clock_span(row, dated, minutes))]:
        if before or ledger.mixed and _other_basis_between(case_id, account, anchor.get("trade_time_utc") is not None, day, None):
            return pending("order_unknown")
        spans = [anchor_span, *(_clock_span(row, dated, minutes) for row in tied)]
        book = _closed_book(ledger, min(low for low, _ in spans), max(high for _, high in spans), [anchor, *tied])
        if book is None or any(book.order(int(row["id"]), int(anchor["id"])) != "before" for row in tied):
            # Whichever of them came first, the ledger may show all of this one still there.
            if until := _retained_among_credits(ledger, anchor_span, day, day_end):
                return {"status": "none", "rule": RETAINED, "until": until, "rows": [], "candidates": []}
            return pending("order_unknown")
        passed = {int(row["id"]) for row in tied}
        boundary = [row for row in ledger.records(same, ">=", at, limit=len(tied) + 1) if int(row["id"]) not in passed][:1]
        dated |= _dated(case_id, boundary)
        minutes |= _minutes(case_id, boundary)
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
    if ledger.mixed and _other_basis_between(case_id, account, anchor.get("trade_time_utc") is not None,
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
    mixed_in = any(_overlap(anchor_span, _clock_span(row, dated, minutes)) for row in today)
    own = own_anchor(case_id, account, anchor) if mixed_in else None
    metadata = event_resolution.ledger_metadata(case_id, [row["id"] for row in today] + [own["id"]]) if own else {}
    # The printed order is no evidence where the balances printed beside it contradict it. The balances of the closed
    # ledger then place the records, as they do those no source orders.
    beside = [row for row in today if _overlap(anchor_span, _clock_span(row, dated, minutes))]
    misprinted = bool(own) and _misprinted(case_id, account, ledger, own, anchor_span)

    @lru_cache(maxsize=None)
    def book():
        spans = [anchor_span, *(_clock_span(row, dated, minutes) for row in beside)]
        return None if before else _closed_book(ledger, min(low for low, _ in spans), max(high for _, high in spans), [anchor, *beside])
    placed, unplaced = [], []
    for row in today:
        clock = transaction_time.clock(row)
        if _overlap(anchor_span, _clock_span(row, dated, minutes)):
            pair = principal_ledger.source_order([{"id": str(own["id"])}, {"id": str(row["id"])}], metadata) if own and not misprinted else None
            side = ("before" if pair[0]["id"] == str(row["id"]) else "after") if pair else book() and book().order(int(row["id"]), int(anchor["id"]))
            if side not in ("before", "after"):
                unplaced.append(row)
            elif (side == "before") == before:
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
        at_edge = [row for row in rows if edge_span and _overlap(edge_span, _clock_span(row, dated, minutes))]
        inside = set() if not at_edge else None if before else _before_next_credit(ledger, anchor_span, edge_span, at_edge)
        if inside is None:
            return pending("order_unknown", rows)
        window = [row for row in rows if row not in at_edge or int(row["id"]) in inside]
        window = _source_ordered(case_id, window, before)
        if len(window) > PROOF_WINDOW:
            return pending("window_limit", window)
        if not window:
            if not (boundary and beyond):
                return {"status": "none", "rule": None, "rows": [], "candidates": []}
            if not before and not unplaced and (until := _retained_until(ledger, anchor_span)):
                return {"status": "none", "rule": RETAINED, "until": until, "rows": [], "candidates": []}
            return pending("window_empty")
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
            # Another currency's record between: one that states only its date may stand anywhere in its day.
            foreign = ledger.records("any", ">=", datetime.combine(low.date(), time.min),
                                      until=datetime.combine(high.date(), time.max), other_currency=True)
            foreign_dated = _dated(case_id, foreign)
            foreign_minutes = _minutes(case_id, foreign)
            if any(_overlap((low, high), _clock_span(row, foreign_dated, foreign_minutes)) for row in foreign):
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
    return next((item for item in decisions if item.get("_currency_break")), decisions[0])


def _misprinted(case_id, account, ledger, own, span):
    """Whether the records that may share the anchor's time run on from the balance before them, but not in the order
    their source prints them: a payment listed above the receipt it was paid from, where only days are written.

    A printed run is taken for posting order because its balances run on inside it. Upside down it may do so too (out
    to 0, in 100 to 100), and only the balance before it says that nothing was there to pay from."""
    from . import balance_chain
    low, high = datetime.combine(span[0].date(), time.min), datetime.combine(span[1].date(), time.max)
    rows = {int(row["id"]): row for row in [*ledger.records("any", ">=", low, until=high, full=True), own]}
    dated, minutes = _dated(case_id, list(rows.values())), _minutes(case_id, list(rows.values()))
    beside = [key for key, row in rows.items() if _overlap(span, _clock_span(row, dated, minutes))]
    clocks, known = _once(("own", case_id, account, ledger.currency), lambda: _own_ledger(case_id, account, ledger.currency))
    if not (place := bisect_left(clocks, low)):
        return False
    held = {row["balance"] for row in known[bisect_left(clocks, clocks[place - 1]):place]}
    moves = {row["id"]: row for row in db.q_raw("select id,payee_account,amount,balance from effective_flows_among(?,?)", [case_id, beside])}
    if None in held or len(moves) != len(beside) or any(row["balance"] is None for row in moves.values()):
        return False
    steps = [(row["id"], row["balance"] - (row["amount"] if row["payee_account"] == account else -row["amount"]), row["balance"])
             for row in moves.values()]
    printed = principal_ledger.source_order([{"id": str(key)} for key in beside], event_resolution.ledger_metadata(case_id, beside))
    if printed is None or dict((str(key), found) for key, found, _ in steps)[printed[0]["id"]] in held:
        return False

    def runs_on(balance, left):
        return not left or any(found == balance and runs_on(after, left - {item}) for item in left for _, found, after in [steps[item]])
    # Past a handful of records no order is looked for: the print does not join, and nothing is taken from it.
    return len(steps) > 8 or any(runs_on(balance, frozenset(range(len(steps)))) for balance in held)


# A bare clock is some local time, from UTC-12 to UTC+14: the instant of a bare clock L lies in
# [L - 14 h, L + 12 h].
_AHEAD, _BEHIND = timedelta(hours=14), timedelta(hours=12)


def _other_basis_between(case_id, account, zoned, low, high):
    """Whether the account's own ledger (as _ledger_records reads it) has a record of the other clock basis
    (bare, for a ``zoned`` anchor; with a stated offset otherwise) that could lie between ``low`` and
    ``high`` (the anchor's clocks; None: unbounded) under some local zone."""
    clauses, params = [], [case_id, account, account, account]
    # Bare bounds against offset instants, or offset bounds against bare clocks.
    before, after = (_BEHIND, _AHEAD) if zoned else (_AHEAD, _BEHIND)
    if low is not None:
        clauses.append(f"{transaction_time.sql_clock()} >= cast(? as timestamp)")
        params.append(transaction_time.text(low - before))
    if high is not None:
        clauses.append(f"{transaction_time.sql_clock()} <= cast(? as timestamp)")
        params.append(transaction_time.text(high + after))
    return bool(db.q_raw(f"""select 1 from {_flows(case_id, account)} where case_id=? and (self_account=? or coalesce(self_account,'')='')
        and (payer_account=? or payee_account=?) and payer_account is distinct from payee_account
        and trade_time is not null and trade_time_utc is {'null' if zoned else 'not null'}
        {''.join(' and ' + clause for clause in clauses)} limit 1""", params))


def _other_ledgers_between(case_id, account, anchor, low, high, shown, amount=None, *, others=None):
    """Whether another ledger of the case records a transfer of the account in the anchor's currency, folded
    with none of the account's own records, that may stand between ``low`` and ``high`` (the anchor's clocks;
    None: no bound, the own ledger gives none there). Each record is read at what it states: its second
    (two ledgers' clocks may differ by _SKEW), its whole day when it states only its date, any zone when its
    clock basis is not the anchor's, anywhere when it states no time. With ``amount``, only that amount.
    A move inside the account whose way nothing states counts as one: it may have taken money out or put it back.
    One the account's own ledger has a record of its own for is none (``_without_own_twin``)."""
    zoned = anchor.get("trade_time_utc") is not None
    if others is None:
        rows = _other_ledger_rows(case_id, account, anchor, low, high, shown, amount)
    else:
        # Cut by date with the query's two days of margin; the exact reading follows.
        early = "" if low is None else _shift(low, timedelta(days=-2)).date().isoformat()
        late = "9999-12-31" if high is None else _shift(high, timedelta(days=2)).date().isoformat()
        rows = [row for row in others if row["id"] not in shown and (row["stamp"] is None or early <= row["stamp"][:10] <= late) and
                (amount is None or row["amount"] is not None and Decimal(row["amount"]) == Decimal(str(amount)))]
    rows = [*_without_own_twin(case_id, account, rows, zoned), *(row for row in _unsettled_moves(case_id, account, anchor.get("currency") or "")
                     if amount is None or row["amount"] is not None and Decimal(row["amount"]) == Decimal(str(amount)))]
    if any(row["stamp"] is None for row in rows) or _untimed(case_id, account, anchor.get("currency") or "", amount):
        return True
    return any((high is None or first <= high) and (low is None or last >= low)
               for _, first, last in _opposing_spans(case_id, rows, zoned))


def _without_own_twin(case_id, account, rows, zoned):
    """Of the other ledgers' records of the account, those its own ledger has no record for.

    Whether the two records are one payment may be open, and stays so: nothing here joins them. But the own ledger
    already shows a movement of the same two accounts, amount and currency at a time the other record may mean. Read as
    one, there is nothing more to it. Read as two, the own ledger lacks a payment, which balances that run on from row to
    row do not leave room for. Either way the own balances say the same, and the steps ask them. Each own record
    answers for one record only, and none that is already joined with another ledger's."""
    timed = [row for row in rows if row["stamp"] is not None]
    if not timed:
        return rows
    others = {row["id"]: row for row in db.q_raw(
        "select id,payer_account,payee_account,amount,currency from effective_flows_among(?,?)", [case_id, sorted(row["id"] for row in timed)])}

    ends = lambda row: (row["payer_account"], row["payee_account"], row["amount"], row["currency"])
    asked = {ends(row) for row in others.values() if row["payer_account"] and row["payee_account"]}
    # Only the own records that could answer are read, and only their joins: a large account has many of either.
    own = [row for row in db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.amount,f.currency,f.trade_time,f.trade_time_utc
        from {_flows(case_id, account)} f where f.case_id=? and f.self_account=? and f.trade_time is not null and f.balance is not null
          and f.payer_account is distinct from f.payee_account and not {counterparty.SQL_REPEATED_IN_LEDGER.format("f")}
          and f.amount in (select cast(unnest(?::varchar[]) as decimal(38,8)))""",
        [case_id, account, sorted({str(key[2]) for key in asked})]) if ends(row) in asked and (row["trade_time_utc"] is not None) == zoned] if asked else []
    joined = {row["mine"] for table, key, confirmed in (("fact_fold_members", "kept_id", "true"), ("event_members", "event_id", "status='confirmed'"),
                                                            (ANSWERED_ONE, "unit", "true"))
              for row in db.q_raw(f"""with mine as (select flow_id,{key} from {table}
                      where case_id=? and flow_id in (select unnest(?::bigint[])) and {confirmed})
                  select distinct mine.flow_id mine from mine join (select * from {table} where case_id=? and {confirmed}) other using({key})
                  join flows t on t.case_id=? and t.id=other.flow_id where coalesce(t.self_account,'')<>?""",
                                  [case_id, [row["id"] for row in own], case_id, case_id, account])} if own else set()
    dated, minutes, held = _dated(case_id, own), _minutes(case_id, own), defaultdict(list)
    for row in own:
        if row["id"] not in joined:
            held[ends(row)].append((*_clock_span(row, dated, minutes), row["id"]))
    taken, twins = set(), set()
    spans = {int(key): (first, last) for key, first, last in _opposing_spans(case_id, timed, zoned)}
    for row in sorted(timed, key=lambda row: (spans[int(row["id"])][1], int(row["id"]))):
        first, last = spans[int(row["id"])]
        other = others.get(row["id"])
        if mine := next((key for low, high, key in sorted(held.get(ends(other), ())) if key not in taken and low <= last and high >= first)
                        if other else (), None):
            taken.add(mine)
            twins.add(row["id"])
    return [row for row in rows if row["id"] not in twins]


def _unsettled_moves(case_id, account, currency):
    """The moves inside the account that state no way (own_transfers): neither end names the account."""
    def read():
        if not db.q_raw("""select 1 from own_transfers where case_id=? and direction='unknown'
                union all select 1 from standing_ledger_identities where case_id=? limit 1""", [case_id, case_id]):
            return []
        return db.q_raw(f"""select f.id,f.trade_time_utc,cast({transaction_time.sql_clock("f")} as varchar) stamp,f.amount,f.currency
            from {_flows(case_id, account)} f where f.case_id=? and f.self_account=? and f.own_transfer='unknown'""", [case_id, account])
    return [row for row in _once(("unsettled", case_id, account), read) if (row["currency"] or "") == currency]


def _opposing_spans(case_id, rows, zoned):
    """Possible times in the receiving book, including precision, zone and skew."""
    dated = _dated(case_id, [{"id": row["id"], "trade_time": row["stamp"], "trade_time_utc": row["trade_time_utc"]}
                             for row in rows])
    minutes = time_precision.whole_minutes(case_id, {int(row["id"]): row["stamp"] for row in rows})
    for row in rows:
        first = last = transaction_time.parsed(row["stamp"])
        if int(row["id"]) in dated:
            first, last = datetime.combine(first.date(), time.min), datetime.combine(first.date(), time.max)
        elif first.microsecond == 0:
            # Shown times are cut: a second, or a whole minute when the cell writes none (v21, T2).
            last = _shift(first, timedelta(seconds=59, microseconds=999_999) if int(row["id"]) in minutes
                          else timedelta(microseconds=999_999))
        if (row["trade_time_utc"] is not None) != zoned:
            first, last = (_shift(first, -_AHEAD), _shift(last, _BEHIND)) if zoned else (_shift(first, -_BEHIND), _shift(last, _AHEAD))
        yield str(row["id"]), _shift(first, -_SKEW), _shift(last, _SKEW)


def group_competition(case_id, account, observations):
    """Read other books once, then check only the time span of each group."""
    anchor = observations[0]
    dated, minutes = _dated(case_id, observations), _minutes(case_id, observations)
    spans = {str(row["id"]): _clock_span(row, dated, minutes) for row in observations}
    low, high = min(x for x, _ in spans.values()), max(y for _, y in spans.values())
    rows = [*_without_own_twin(case_id, account, _other_ledger_rows(case_id, account, anchor, low, high, [], None),
                               anchor.get("trade_time_utc") is not None),
            *_unsettled_moves(case_id, account, anchor.get("currency") or "")]
    unknown = any(row["stamp"] is None for row in rows) or _untimed(case_id, account, anchor["currency"])
    timed = [row for row in rows if row["stamp"] is not None]
    # The first of them are cited: in order of time, not as the engine happens to find them.
    return spans, sorted(_opposing_spans(case_id, timed, anchor.get("trade_time_utc") is not None),
                         key=lambda found: (found[1], int(found[0]))), unknown


def _other_ledger_rows(case_id, account, anchor, low, high, shown, amount, *, bare=False):
    """``bare``: records with no own column are never the account's own, whatever their event or fold joins them to."""
    clock = transaction_time.sql_clock("f")
    # Records with no own column are another clock when the account keeps its own ledger (v21, T4).
    apart = " or coalesce(f.self_account,'')=''" if bare or _keeps_ledger(case_id, account) else ""

    def margins(low, high):
        start = None if low is None else (low.date() - timedelta(days=2)).isoformat() if low.year > 1 else None
        end = None if high is None else (high.date() + timedelta(days=2)).isoformat() if high.year < 9999 else None
        return [start, start, end, end]
    # Share one narrow projection across the own-book and opposing-book
    # checks. An own or shown row can be a fold witness even when neither
    # endpoint names this account. Keep it regardless of time and currency.
    return db.q_raw(f"""with related as materialized (
            select id,self_account,payer_account,payee_account,currency,amount,trade_time,trade_time_utc
            from {_flows(case_id, account, ids=shown)} where case_id=? and (self_account=? or payer_account=? or payee_account=?
                or id in (select unnest(?::bigint[])))),
        own as (select id from related where self_account=?{"" if bare else " or coalesce(self_account,'')=''"}
            or id in (select unnest(?::bigint[]))),
        joined as (
            select m.flow_id from fact_fold_members m join fact_fold_members o on o.case_id=m.case_id and o.kept_id=m.kept_id
            where m.case_id=? and o.flow_id in (select id from own)
            union all
            select m.flow_id from event_members m join event_members o on o.case_id=m.case_id and o.event_id=m.event_id
            where m.case_id=? and m.status='confirmed' and o.status='confirmed' and o.flow_id in (select id from own)
            union all
            select m.flow_id from {ANSWERED_ONE} m join {ANSWERED_ONE} o on o.case_id=m.case_id and o.unit=m.unit and o.side<>m.side
            where m.case_id=? and o.flow_id in (select id from own))
        select f.id,f.trade_time_utc,cast({clock} as varchar) stamp from related f
        where (coalesce(f.self_account,'')<>'' and f.self_account<>?{apart})
        and (f.payer_account=? or f.payee_account=?) and f.payer_account is distinct from f.payee_account
        and f.currency=? and f.id not in (select flow_id from joined) and f.id not in (select unnest(?::bigint[])){' and f.amount=cast(? as decimal(18,2))' if amount is not None else ''}
        -- A coarse cut by date (two days' margin covers a whole day, a zone and the skew); the exact reading follows.
        and (f.trade_time is null or ((? is null or cast({clock} as date)>=cast(? as date))
             and (? is null or cast({clock} as date)<=cast(? as date))))""",
        [case_id, account, account, account, shown, account, shown, case_id, case_id, case_id, account, account, account,
         anchor.get("currency") or "", shown, *([str(amount)] if amount is not None else []), *margins(low, high)])


def _keeps_ledger(case_id, account):
    """Whether the case holds records of the account's own ledger (its own column names it, however it is written), one
    whose records all came to nothing included."""
    return _once(("keeps", case_id, account), lambda: any(db.q_raw(
        f"select 1 from {flows} where case_id=? and self_account=? limit 1", [case_id, account])
        for flows in ("flows", _flows(case_id, account))))


def told_by_balances(case_id, account, rows):
    """Whether the balances of the ledger gave any of the ``rows`` its direction or amount: they then prove no ledger
    whole, since a row it lacks may have turned that record's way (``balance_chain.read_from_balances``)."""
    told = _told(case_id, account)
    return bool(told) and any(int(row["id"]) in told for row in rows)


def _told(case_id, account):
    """``balance_chain.read_from_balances`` but for the payments whose own flag says out, in a ledger that writes every
    payment with a minus and no receipt with one: there the original states the way, and the balances only agree."""
    from . import balance_chain
    minus = "starts_with(coalesce(json_extract_string(r.details_json,'$.source_signed_amount'),''),'-')"

    def read():
        # The account's own records as the case knows it, whatever each original writes.
        told = balance_chain.read_from_balances(case_id, [row["id"] for row in db.q_raw(
            f"select id from {_flows(case_id, account)} where case_id=? and self_account=?", [case_id, account])])
        flagged = db.q_raw(f"""select s.flow_id id,r.source_id,r.member_path from flow_sources s join import_records r
                on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) and {minus}
              and json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.direction')='out'""",
                           [case_id, sorted(told)]) if told else []
        if not flagged:
            return told
        written = db.q_raw(f"""with book as (select f.id,f.self_account,r.source_id,r.member_path,coalesce(f.payer_account=f.self_account,false) paid,{minus} minus
                from import_records r join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
                join flows f on f.case_id=s.case_id and f.id=s.flow_id
                where r.case_id=? and r.source_id in (select unnest(?::varchar[])) and f.self_account in (f.payer_account,f.payee_account))
            select id,source_id,member_path from book
            window ledger as (partition by source_id,member_path,self_account)
            qualify count(*) filter (paid and minus) over ledger>1 and count(*) filter (paid<>minus) over ledger=0""",
                           [case_id, sorted({row["source_id"] for row in flagged})])
        same = lambda rows: {(row["id"], row["source_id"], row["member_path"]) for row in rows}  # noqa: E731
        return told - {key for key, *_ in same(flagged) & same(written)}
    return _once(("told", case_id, account), read)


def _movements(case_id, key):
    """The ``_movement_index`` of one own ledger, in which a record ``told_by_balances`` closes nothing."""
    from . import balance_chain

    def read():
        *index, withheld, reach = balance_chain._movement_index(case_id, {key})
        return *index, withheld | _told(case_id, key[0]), reach
    return _once(("movements", case_id, *key), read)


def closed_from(case_id, key, credit_id, start, end, index, rebuilt):
    """Where the account's ledger closes by time (``balance_chain.closed_by_time``) over [start, end]: "before", from
    the record before the credit written at ``start``; "credit", from that credit on, the ledger's first record; None
    where it does not.

    What the account held before its first record is that record's written balance less its amount, and what is not in
    the ledger left before it. So the credit is its own near end, where its original states the way: one the balances
    told, or a flag turned by them, states none, and a reversal's flag may be that of the payment it takes back
    (``balance_chain.off_chain``). No balance before it confirms its way or amount: both rest on its own cells. Where a
    record stands before the credit and does not join it, one of their balances or amounts says otherwise, and nothing
    is closed."""
    from . import balance_chain
    if balance_chain.closed_by_time(case_id, [(*key, start, end)], index=index, rebuilt=rebuilt)[0]:
        return "before"
    records, reach = index[0].get(key, ([], []))[1], index[4]
    if (not records or records[0]["id"] != credit_id or len(records) > 1 and _overlap(reach(records[0]), reach(records[1]))
            or credit_id not in balance_chain._written_ways(case_id, [credit_id])[0]
            or balance_chain.off_chain(case_id, [credit_id])):
        return None
    after = reach(records[0])[1] + timedelta(microseconds=1)
    return "credit" if after <= end and balance_chain.closed_by_time(
        case_id, [(*key, after, end)], index=index, rebuilt=rebuilt)[0] else None


def _retained_until(ledger, anchor_span):
    """The written time of the next debit when the account's own closed ledger shows the whole anchor still
    there, or None.

    It claims nothing about that debit or any later one. Every own record the ledger posted after the
    anchor and before that debit is a credit, a transfer between two numbers of the account included, and
    leaves at least the anchor's amount. The ledger chains by its balances from the record before the
    anchor, or the anchor itself (closed_from), to the one after the debit, in posting order
    (balance_chain.closed_rows; to the debit itself where the ledger ends with it) or in the order of its times
    (closed_by_time)."""
    from . import balance_chain
    anchor, case_id, account = ledger.anchor, ledger.case_id, ledger.account
    amount = Decimal(anchor["amount"])
    if anchor.get("self_account") != account or anchor.get("balance") is None or Decimal(anchor["balance"]) < amount:
        return None
    clocks, own = _once(("own", case_id, account, ledger.currency), lambda: _own_ledger(case_id, account, ledger.currency))
    start = transaction_time.clock(anchor)
    first = bisect_left(clocks, start)
    debit = next((row for row in own[first:] if row["payer_account"] == account != row["payee_account"]), None)
    if debit is None or debit["_clock"] <= anchor_span[1]:
        return None
    end = debit["_clock"]
    # A transfer to the account's own number is a debit too; at the very time of the next one it takes nothing before it.
    if any(row["payer_account"] == account for row in own[first:bisect_left(clocks, end)]):
        return None
    rows = own[first:bisect_right(clocks, end)]
    written = next((row["trade_time"] for row in rows if row["id"] == anchor["id"]), None)
    if written is None or _dated(case_id, [debit]):
        return None
    if any(row["balance"] is None or Decimal(row["balance"]) < amount for row in rows
           if row["_clock"] < end and row["id"] != anchor["id"]):
        return None
    # The chain is read in the ledger's written times: they and the instants agree only within one offset.
    if len({row["trade_time"] - row["trade_time_utc"] if row["trade_time_utc"] is not None else None for row in rows}) != 1:
        return None
    # The rows the import kept waiting refuse the most steps, and at the least cost.
    if unposted_may_cancel(case_id, account, ledger.currency, anchor_span[0], end):
        return None
    if not db.q_raw(f"select 1 from flows f where f.case_id=? and f.id=? and {_NOT_THE_ANCHOR}",
                    [case_id, debit["id"], anchor["id"], case_id, anchor["id"], case_id, anchor["id"]]):
        return None
    others = ledger.others if ledger.others is not None and _keeps_ledger(case_id, account) else _once(
        ("others", case_id, account, ledger.currency), lambda: _other_ledger_rows(
            case_id, account, {"currency": ledger.currency}, None, None, [], None, bare=True))
    if _other_ledgers_between(case_id, account, anchor, anchor_span[0], end, [int(anchor["id"])], others=others):
        return None
    span = written, debit["trade_time"]
    index = _movements(case_id, (account, ledger.currency))
    # Either order will do; the times are the quicker one to read.
    rebuilt = _once("rebuilt", dict)
    if not (closed_from(case_id, (account, ledger.currency), anchor["id"], *span, index, rebuilt)
            or (rows := balance_chain.closed_rows(case_id, account, ledger.currency, *span, after=bisect_right(clocks, end) < len(own),
                                                  opening=anchor["id"])) and not told_by_balances(case_id, account, rows)):
        return None
    return debit["trade_time_original"] or transaction_time.text(debit["trade_time"])


def later_shares(case_id, account, anchor):
    """What the balances prove of the payments after a receipt that was still there whole (``RETAINED``): for each, up to
    the one that empties the account, the least and most of it that can be the receipt's. A reading for the detail, made
    when it is shown: it draws nothing, decides nothing and is never stored. None where the ledger does not close over
    the whole stretch, a payment in it was sent back, or anything else may have moved money there unseen."""
    from . import balance_chain
    with one_reading():  # Opened again before the case changes, it is not worked out again.
        [found] = balance_chain.kept(case_id, ("later shares", account, int(anchor["id"])), lambda: (_later_shares(case_id, account, anchor),))
    return found and {**found, "proof": dict(found["proof"])}


# How many payments after the receipt are listed, and the shorter stretches asked for where the longer does not close:
# a payment's share depends on the rows before it alone, so a doubt further on takes nothing from it.
_LATER_PAYMENTS = 30, 10, 3, 1


def _later_shares(case_id, account, anchor):
    from . import principal, principal_ledger
    anchor, known = own_record(case_id, account, anchor)
    currency, own_id = anchor.get("currency") or "", int(anchor["id"])
    if not known or anchor.get("self_account") != account or anchor.get("balance") is None:
        return None
    clocks, own = _once(("own", case_id, account, currency), lambda: _own_ledger(case_id, account, currency))
    first = next((place for place, row in enumerate(own) if row["id"] == own_id), None)
    if first is None:
        return None
    debits = []
    for place in range(first + 1, min(len(own), first + PROOF_WINDOW)):
        if own[place]["balance"] is None:
            break
        if own[place]["payer_account"] == account != own[place]["payee_account"]:
            debits.append(place)
            if own[place]["balance"] <= 0 or len(debits) == _LATER_PAYMENTS[0]:
                break
    def closed(count):
        return _closed_after(case_id, account, currency, anchor, clocks, own, first, debits[count - 1])

    rows, failed = None, len(debits) + 1
    for count in dict.fromkeys(min(most, len(debits)) for most in _LATER_PAYMENTS):
        if count and (rows := closed(count)):
            break
        failed = count
    # As far as the ledger closes, not only to the lengths tried first.
    while rows and failed - count > 1:
        middle = (count + failed) // 2
        if longer := closed(middle):
            rows, count = longer, middle
        else:
            failed = middle
    if not rows:
        return None
    paid = [row for row in rows if row["payer_account"] == account]
    if not paid or returns(case_id, account) and any(_returned(case_id, account, paid).values()):
        return None
    # The last payment may take the account below zero: what the account held went into it, the rest is credit.
    if rows[-1]["balance"] < 0:
        rows = [*rows[:-1], {**rows[-1], "amount": rows[-1]["amount"] + rows[-1]["balance"], "balance": Decimal(0)}]
    try:
        entries = [{"id": str(row["id"]), "direction": "in" if row["payee_account"] == account else "out",
                    "amount": principal_ledger.units(row["amount"]), "post_balance": principal_ledger.units(row["balance"])} for row in rows]
        amount = entries[0]["amount"]
        shares = principal.allocate_ledger(entries[0]["post_balance"] - amount, entries, {str(own_id)}, [str(row["id"]) for row in paid])
    except (TypeError, ValueError):
        return None
    if shares["status"] != "ok":
        return None
    # At most the least the account held since can still be there of the receipt; the rest of it was paid.
    least = amount - min(amount, *(entry["post_balance"] for entry in entries))
    printed = {row["id"]: row["source_row"] for row in db.q_raw("""select s.flow_id id,min(r.source_row) source_row from flow_sources s
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where s.case_id=? and s.flow_id in (select unnest(?::bigint[])) group by s.flow_id""", [case_id, [row["id"] for row in paid]])}
    money, grade = principal_ledger.money, BALANCE_PARTIAL if least else "balance_range"
    return {"used_up": least == amount, "row_ids": [share["id"] for share in shares["targets"]], "proof": {
        "grade": grade, "score": GRADE_SCORES.get(grade, 0), "certain": money(least) if least else None, "basis": "balance_range",
        "lower": money(least), "upper": money(min(amount, sum(share["amount"] for share in shares["targets"]))),
        "total": money(sum(share["amount"] for share in shares["targets"])), "currency": currency,
        "sentence": (f"按账面余额，之后的{len(paid)}笔支出中，合计至少{_figure(least, currency)}来自本笔入账。" if least else
                    "原有余额或其他入账也够支付之后的支出，本笔没有可确定的最低份额。") + return_note(case_id, account, paid),
        "allocations": [{"flow_id": share["id"], "lower": money(share["min"]), "upper": money(share["max"]),
                         "source_row": printed.get(int(share["id"]))} for share in shares["targets"]]}}


def payments_after(case_id, account, anchor, shown):
    """How many payments of the ledger after the receipt are none of those ``shown``."""
    anchor, _ = own_record(case_id, account, anchor)
    _, own = _once(("own", case_id, account, anchor.get("currency") or ""), lambda: _own_ledger(case_id, account, anchor.get("currency") or ""))
    place = next((place for place, row in enumerate(own) if row["id"] == int(anchor["id"])), len(own))
    return sum(row["payer_account"] == account != row["payee_account"] and str(row["id"]) not in shown for row in own[place + 1:])


def _closed_after(case_id, account, currency, anchor, clocks, own, first, last):
    """The records of the ledger from the anchor (place ``first`` in ``own``) to the payment at ``last`` in posting order,
    where nothing is missing among them and nothing else may have moved money there unseen, else None."""
    from . import balance_chain, ledger_sequences
    own_id, end = own[first]["id"], own[last]["id"]
    span, low, high = (own[first]["trade_time"], own[last]["trade_time"]), clocks[first], clocks[last]
    if (len({row["trade_time"] - row["trade_time_utc"] if row["trade_time_utc"] is not None else None for row in own[first:last + 1]}) != 1
            or _dated(case_id, own[first:last + 1]) or unposted_may_cancel(case_id, account, currency, low, high)
            or undone_between(case_id, account, currency, low, high)
            or _other_ledgers_between(case_id, account, anchor, low, high, [own_id])):
        return None
    # The payment's own balance follows from the one before it: what comes later, attached or not, changes no share of it.
    rows = balance_chain.closed_rows(case_id, account, currency, *span, after=False, opening=own_id)
    if not rows:
        # No file orders them all: the balances of the whole ledger may, one record right after the other.
        key, index, kept = (account, currency), _movements(case_id, (account, currency)), _once("rebuilt", dict)
        if not closed_from(case_id, key, own_id, *span, index, kept) or not (ledger := balance_chain.rebuilt_ledger(case_id, key, index, kept)):
            return None
        after = {proof.prior: row_id for row_id, proof in ledger.proofs.items() if proof.verdict == ledger_sequences.ONLY}
        order = [own_id]
        while order[-1] != end and order[-1] in after and len(order) <= PROOF_WINDOW:
            order.append(after[order[-1]])
        within = {row["id"]: row for row in own[first:last + 1]}
        # All of the stretch is in it, a record of the last one's second beside.
        if order[-1] != end or not {row_id for row_id, row in within.items() if low < transaction_time.clock(row) < high} <= set(order) <= set(within):
            return None
        found = {row["id"]: row for row in db.q_raw("select * from effective_flows_among(?,?)", [case_id, order])}
        rows = [found[row_id] for row_id in order if row_id in found]
        from .services.decisions import trace_route
        if (len(rows) != len(order) or balance_chain.off_chain(case_id, order) or principal_ledger.source_currency_gaps(case_id, account, order)
                or not trace_route._declared_in_order(case_id, order)):
            return None
    if told_by_balances(case_id, account, rows):
        return None
    ids = [int(row["id"]) for row in rows]
    if own_id not in ids or end not in ids:
        return None
    rows = rows[ids.index(own_id):ids.index(end) + 1]
    if any((row["payee_account"] == account) == (row["payer_account"] == account) for row in rows):
        return None
    return rows


def _retained_among_credits(ledger, anchor_span, day, day_end):
    """``_retained_until`` for an anchor whose place among other credits of its time is unknown, unless a debit
    may stand among them too."""
    debits = ledger.records("out", ">=", day, until=day_end)
    dated, minutes = _dated(ledger.case_id, debits), _minutes(ledger.case_id, debits)
    if any(_overlap(anchor_span, _clock_span(row, dated, minutes)) for row in debits):
        return None
    return _retained_until(ledger, anchor_span)


# Records looked through on either side for one that stands alone at its time.
_ALONE = 200


def _closed_book(ledger, low, high, records):
    """The account's own ledger rebuilt from its balances (``ledger_sequences.Ledger``), to ask in which order the
    ``records`` standing between two clocks came; None unless it is closed there and holds them all.

    What pins that order is the balance the nearest record standing alone at its time leaves before them, and the one
    the nearest such record after them begins with: the ledger must close, and neither a waiting row nor a payment
    undone since, which posts nothing, hide money, from the one to the other."""
    from . import balance_chain
    case_id, key = ledger.case_id, (ledger.account, ledger.currency)
    if ledger.anchor.get("self_account") != ledger.account:
        return None
    clocks, own = _once(("own", case_id, *key), lambda: _own_ledger(case_id, *key))
    first, last = bisect_left(clocks, low), bisect_right(clocks, high)
    if not {int(row["id"]) for row in records} <= {row["id"] for row in own[first:last]}:
        return None

    def alone(place, step):
        """The nearest place from here on whose record shares its minute with no other, nor its day where one of that
        day is stored without a time of day; None when there is none among the nearest _ALONE."""
        for place in range(place, len(own) if step > 0 else -1, step)[:_ALONE]:
            day = datetime.combine(clocks[place].date(), time.min)
            start = clocks[place].replace(second=0, microsecond=0)
            end = start + timedelta(minutes=1)
            if clocks[bisect_left(clocks, day)] == day:
                start, end = day, _shift(day, timedelta(days=1))
            if bisect_left(clocks, end) - bisect_left(clocks, start) == 1:
                return place
    first, last = alone(first - 1, -1), alone(last, 1)
    if first is None or last is None:
        return None
    rows, low, high = own[first + 1:last], clocks[first], clocks[last]
    # As in _retained_until: written times and instants agree only within one offset.
    if len({row["trade_time"] - row["trade_time_utc"] if row["trade_time_utc"] is not None else None for row in rows}) != 1:
        return None
    if unposted_may_cancel(case_id, *key, low, high) or undone_between(case_id, *key, low, high):
        return None
    # A move inside the account that states no way takes whichever the balances ask for: they place nothing beside it.
    if any(not row["payer_account"] and not row["payee_account"] for row in own[first + 1:last + 1]):
        return None
    index = _movements(case_id, key)
    rebuilt = _once("rebuilt", dict)
    written = [row["trade_time"] for row in rows]
    if not balance_chain.closed_by_time(case_id, [(*key, min(written), max(written))], index=index, rebuilt=rebuilt)[0]:
        return None
    return balance_chain.rebuilt_ledger(case_id, key, index, rebuilt)


def _before_next_credit(ledger, anchor_span, edge_span, debits):
    """Ids of those ``debits``, standing at the time of the next credit, that left before it, or None where the
    balances do not place every one of them."""
    credits = ledger.records("in", ">=", edge_span[0], until=edge_span[1])
    book = _closed_book(ledger, anchor_span[0], edge_span[1], [ledger.anchor, *credits, *debits])
    if book is None:
        return None
    inside = set()
    for row in debits:
        places = {book.order(int(row["id"]), int(credit["id"])) for credit in credits}
        if places == {"before"}:
            inside.add(int(row["id"]))
        elif "after" not in places:
            return None
    return inside


def _own_ledger(case_id, account, currency):
    """The account's own timed records in this currency, in the order of their clocks: (clocks, records)."""
    clock = transaction_time.sql_clock()
    rows = db.q_raw(f"""select id,payer_account,payee_account,balance,trade_time,trade_time_utc,trade_time_original,{clock} _clock
        from {_flows(case_id, account)} where case_id=? and self_account=? and currency=? and {clock} is not null order by _clock,id""",
                    [case_id, account, currency])
    return [row["_clock"] for row in rows], rows


# Distinct sums weighed when asking whether waiting rows could cancel one another out.
_CANCEL_BUDGET = 100_000
# A row kept waiting for these alone, its amount read, moves that one amount one way. Any other reason, one this
# list does not know included, leaves open whether it writes money in and money out.
_ONE_WAY = {"missing_identity", "missing_direction", "invalid_direction", "missing_time", "invalid_time",
            "conflicting_time", "invalid_currency", "unknown_status"}
# Nor does the sign of an amount that was read: the money moves one way or the other, by what stands there.
_SIGNED = {"negative_amount", "sign_direction_conflict"}
_UNCLOCKED = {"conflicting_time", "invalid_time", "missing_time"}
# Two days cover any zone, a clock's own imprecision and a date without a time.
WAITING_SLACK = timedelta(days=2)


class _Waiting(NamedTuple):
    """What a source row still waiting outside the ledger states of itself; None where it does not say."""
    currency: str | None
    clock: datetime | None
    ends: frozenset         # the numbers it writes
    units: int | None       # None: it may write any amount, both ways
    owner: str | None       # the digest of the own number it writes, only where it keeps what its other end writes too
    table: tuple | None     # (source, member) of a line whose cells answer to no column
    single: bool = False        # its table has one column of amounts: it moves money once, one way, also by an amount nobody read
    own: str = ""           # the own number it writes
    balance: str | None = None  # and the balance beside it
    place: tuple = ()           # (source, member) it stands in
    line: int | None = None     # and its line there


# What the import notes of a row whose counterparty's account is blank.
_NO_OTHER_END = "来源未提供对手账号；保留为空，不以姓名代造账号"
# Lines kept waiting because nobody could read their table, or them under its headings.
_UNREAD_TABLE = {"unknown_table", "column_count_mismatch"}


def waiting_rows(case_id, *, batch_id=None):
    """The rows of the case (or of one batch, withdrawn or not) the ledger does not post."""
    from . import balance_chain, table_import
    found, tables = [], {}
    for row in db.q_raw(f"""with waiting as materialized (select r.* from import_records r
                left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
                where r.case_id=? and r.disposition in ('unresolved','review')
                  and {'o.active is distinct from false' if batch_id is None else 'o.batch_id=?'}),
            cells as (select i.source_id,i.record_no,count(distinct i.side)=2 told,
                    max(coalesce(nullif(i.account_value,''),nullif(i.card_value,''))) filter (where i.side='self') own,
                    list_concat(list(i.account_value),list(i.card_value),list(i.joined_value),
                        flatten(list(coalesce(json_extract_string(i.others_json,'$[*].value'),[])))) written
                from import_identity_cells i join waiting w on w.source_id=i.source_id and w.record_no=i.record_no
                where i.case_id=? group by all)
            select r.source_id,r.member_path,r.source_row,r.reason_code,c.told,c.written,c.own,
                json_extract_string(r.details_json,'$.source_ledger_evidence') e,
                json_extract_string(r.details_json,'$.balance_chain_row') facts,
                json_extract_string(r.details_json,'$.canonical_currency') canonical,
                json_extract_string(r.details_json,'$.counterparty_basis') other_end,
                json_extract_string(r.details_json,'$.amount_sign_question') question,
                json_extract_string(r.details_json,'$.source_time_evidence') clocks,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') clocks_limited,
                concat_ws(',',r.reason_code,json_extract_string(r.details_json,'$.validation_issues')) issues
            from waiting r left join cells c on c.source_id=r.source_id and c.record_no=r.record_no""",
                        [case_id, *([] if batch_id is None else [batch_id]), case_id]):
        try:
            data, facts = json.loads(row["e"] or "{}"), json.loads(row["facts"] or "{}")
            clocks = {item.get("utc") or item.get("wall_clock") for item in json.loads(row["clocks"] or "{}").get("values", ())
                      if item["role"] in {"transaction", "unspecified"}}
        except ValueError:
            data, facts, clocks = {}, {}, set()
        raw, issues = data.get("row") or {}, {*row["issues"].split(","), *(data.get("issues") or ())}
        stamp = raw.get("trade_time_utc") or raw.get("trade_time")
        if not raw and len(clocks) == 1 and not row["clocks_limited"]:
            stamp = table_import._time(next(iter(clocks)) or "")
        stamp = transaction_time.parsed(stamp).replace(tzinfo=None) if stamp and not issues & _UNCLOCKED else None
        ends = [raw.get(name) for name in ("self_account", "payer_account", "payee_account")]
        named = all(ends) and not issues & {"missing_identity", "conflicting_field"} and not any(
            account_keys.unusable_identifier(end) or account_keys.partial_number(end) for end in ends)
        if row["source_id"] not in tables:
            tables[row["source_id"]] = _columns(row["source_id"])
        one_party, counter, single = tables[row["source_id"]]
        table = ((row["source_id"], row["member_path"]) if row["reason_code"] in _UNREAD_TABLE and not raw and not facts else None)
        single = single and table is None
        # The facts write 0 where the amount is blank or unreadable as well: only the reasons tell a printed zero.
        value = (raw.get("amount") or facts.get("amount") or "").removeprefix("-" if single else "")
        try:
            units = principal_ledger.units(value) if value and issues - {""} <= _ONE_WAY | (_SIGNED if single else set()) else None
        except (TypeError, ValueError, InvalidOperation):
            units = None
        # A table without a balance column keeps no facts for the chain; the row's own cells say whose it is.
        owner = facts.get("account") or balance_chain.account_key(raw.get("self_account") or row["own"])
        # Without cells of its own, the import's note tells that the counterparty's column is blank.
        kept = (named or one_party and (row["told"] or counter and row["other_end"] == _NO_OTHER_END)) and "conflicting_field" not in issues
        found.append(_Waiting(_printed_metal(row["question"]) if "invalid_currency" in issues else raw.get("currency") or facts.get("currency") or row["canonical"], stamp,
                              frozenset(account_keys.spelling_key(end) or end for end in (*ends, *(row["written"] or ())) if end),
                              units, owner if kept else None, table, single,
                              account_keys.spelling_key(raw.get("self_account") or row["own"]) or "", facts.get("balance"),
                              (row["source_id"], row["member_path"]), row["source_row"]))
    return found


def _printed_metal(question):
    """The gold or other metal the currency cells of a row alone write, whose currency the import could not read: its
    question keeps those cells. Beside another code, a flag that writes a currency included, it is not known."""
    from . import table_amount_sign
    if not table_amount_sign.valid_question(question):
        return None
    cells = json.loads(question)["cells"]
    if any((table_amount_sign.compound_flag(cell.get("raw")) or {}).get("currencies") for cell in cells if cell.get("role") == "flag"):
        return None
    written = {code for cell in cells if cell.get("role") == "currency" and (code := (cell.get("raw") or "").strip().upper())}
    return next(iter(written)) if len(written) == 1 and written <= set(principal_ledger.METALS) else None


def _columns(source_id):
    """Of the tables of a source, as the import read them: whether they name the other end in no payer's or payee's
    column, which a posted row takes it from too while the journal leaves out what an open one writes there; whether
    they have a counterparty's column; and whether one column holds the amounts."""
    fields = set()
    for row in db.q_raw("""select s.mapping_json own,cast(json_extract(i.result_json,'$.table_summary.documents[*].mapping') as varchar[]) each,
                json_extract_string(i.result_json,'$.table_summary.mapping_evidence[*].field') later
            from import_sources s left join import_sessions i on i.case_id=s.case_id and i.import_id=s.source_id where s.source_id=?""",
                        [source_id]):
        # A document's mapping is of its first heading; the evidence has the headings further down as well.
        fields.update(filter(None, row["later"] or ()))
        for text in (row["own"], *(row["each"] or ())):
            try:
                fields |= {field for field, column in json.loads(text or "{}").items() if column}
            except (AttributeError, ValueError):
                return False, False, False
    ends = {field.split("_")[0] for field in fields if field.startswith(("payer_", "payee_", "counter_")) and field.endswith(("account", "card"))}
    return (bool(fields) and ends <= {"counter"}, "counter" in ends,
            "amount" in fields and not fields & {"income_amt", "expense_amt"})


class NumbersUnread(Exception):
    """The numbers of an account are not read (``numbers_unread``)."""


@contextmanager
def numbers_unread():
    """What this thread decides here reads no account's numbers and holds the account back wherever they would tell: the
    last resort for a write that ran out of memory over them, which has undone its transaction (``held_if_unread``)."""
    _reading.unread = True
    try:
        yield
    finally:
        _reading.unread = False


def _numbers_wanted():
    if getattr(_reading, "unread", False):
        raise NumbersUnread


def held_if_unread(answer):
    """For a reader that asks whether something may stand in the way: where the memory is short for what it has to read,
    such as an account's numbers, nobody knows, and it gives the ``answer`` that holds the account back.

    Not within a transaction or a snapshot: the engine has given it up with the failure, and whoever opened it reads
    again with more memory, or with ``numbers_unread``."""
    def of(read):
        @wraps(read)
        def reading(*args, **named):
            try:
                return read(*args, **named)
            except NumbersUnread:
                return answer
            except duckdb.OutOfMemoryException:
                if db.in_read_snapshot() or getattr(db._transaction_state, "depth", 0):
                    raise
                logging.getLogger(__name__).warning("%s: short of memory, the account is held back", read.__name__)
                return answer
        return reading
    return of


def known_numbers(case_id, accounts):
    """{account: every number that may be its own}: its written spellings, cards and joined numbers, and a
    card other accounts claim as well. Nobody knows whose that card is, so it is not nobody's concern."""
    accounts = sorted(accounts)
    if not accounts:
        return {}
    _numbers_wanted()
    known = {account: {account_keys.spelling_key(account) or account} for account in accounts}
    # Kept while it runs are the names written another way alone: those of all records of a large case would not fit.
    wanted = "with wanted as (select unnest(?::varchar[]) account)"
    written = [(wanted + """,
            named as materialized (select distinct unnest([self_account,payer_account,payee_account]) account,
                unnest([raw_self_account,raw_payer_account,raw_payee_account]) raw from {flows}
                where (self_account,payer_account,payee_account) is distinct from (raw_self_account,raw_payer_account,raw_payee_account))
        select account,raw from named where account in (select * from wanted)""", [accounts])]
    if db.q_raw("select 1 from flow_source_cards where case_id=? limit 1", [case_id]):
        written.append((wanted + """ select distinct f.self_account account,c.own_card raw from flow_source_cards c join {flows} f on f.id=c.flow_id
            where c.case_id=? and c.own_account=f.raw_self_account and f.self_account in (select * from wanted)""", [accounts, case_id]))
    found = scoped_flows.found_of(case_id, accounts, written)
    found += db.q_raw("""with wanted as (select unnest(?::varchar[]) account)
        select account,raw_account raw from effective_account_subjects where case_id=? and account in (select * from wanted)
        union select account,card from (select unnest(accounts) account,card from card_account_conflicts where case_id=?)
            where account in (select * from wanted)
        union select entity_id,unnest([endpoint_account,endpoint_card]) from resolved_endpoints
            where case_id=? and entity_id in (select * from wanted)""", [accounts, *[case_id] * 3])
    for row in found:
        if row["raw"]:
            known[row["account"]].add(account_keys.spelling_key(row["raw"]) or row["raw"])
    return known


def own_numbers(case_id, account):
    """Every number the case knows the account by (``known_numbers``)."""
    def read():
        # Asked of one account it often reads all of the case's records, as asked of every own account: those are read
        # together where the answer is kept, which it is not within a transaction.
        together = {} if getattr(db._transaction_state, "depth", 0) else _of_case(
            "numbers", case_id, lambda: known_numbers(case_id, _own_accounts(case_id)))
        return together[account] if account in together else known_numbers(case_id, [account])[account]
    return _once(("numbers", case_id, account), read)


# Of more accounts than this the numbers are read one account at a time.
_ACCOUNTS_TOGETHER = 1000


def _own_accounts(case_id):
    """The accounts the case has records of, as its ledgers name them; none where they are too many to be asked together."""
    found = db.q_raw("""select distinct entity_id account from resolved_endpoints where case_id=? and role='self'
        union select distinct coalesce(l.ledger,f.self_account) from (select distinct self_account from flows where case_id=?) f
            left join standing_ledger_identities l on l.case_id=? and l.member=f.self_account""", [case_id] * 3)
    return [row["account"] for row in found if row["account"]] if len(found) <= _ACCOUNTS_TOGETHER else []


def _concerning(case_id, account, currency, rows):
    """Those of the waiting rows that may be of this account in this currency, by what their originals state.

    A row in another ledger of the case (``written_books``) that writes no number this account may have is that
    ledger's, whoever its other party is: one it leaves out is none of this account's. One under a number no ledger is
    booked under may be: neither another number nor another holder's name shows that it is not. A row of no amount and
    lines of a table whose original lists no postings (``unread_postings.may_list_postings``) move no money."""
    rows = [row for row in rows if row.units != 0]
    numbers = own_numbers(case_id, account) if rows else set()
    rows = [row for row in rows if not principal_ledger.another_currency(row.currency, currency)]
    if owners := {row.owner for row in rows if row.owner}:
        booked = _of_case("books", case_id, lambda: written_books(case_id))
        # Two books that may be one share what either of them lacks.
        one = maybe_one(case_id, numbers)
        others = {owner for owner in owners if owner in booked and booked[owner] not in one}
        rows = [row for row in rows if row.owner not in others or _may_name(row, one)]
    if any(row.table for row in rows):
        silent = _silent_tables(case_id, {row.table for row in rows if row.table})
        rows = [row for row in rows if row.table not in silent]
    return rows


def maybe_one(case_id, numbers):
    """``numbers`` and those of every book the case holds to be one with theirs, or may yet (``speaks_against``)."""
    from . import account_identity
    pairs = _of_case("identities", case_id, lambda: account_identity.maybe_one(case_id))
    found = set(numbers)
    while more := {number for pair in pairs if pair & found for number in pair} - found:
        found = found.union(more, *(own_numbers(case_id, number) for number in more))
    return found


def _balances_at(records, clock):
    """The balances an account had on the day of ``clock``, by its records in time order: with none, ever."""
    printed = [(row["trade_time"], Decimal(row["balance"])) for row in records if row["balance"] is not None and row["trade_time"]]
    if clock is None:
        return {balance for _, balance in printed}
    day = clock.date()
    return {balance for stamp, balance in printed if stamp.date() == day} | {
        balance for _, balance in [item for item in printed if item[0].date() < day][-1:]}


def balances_close(case_id, account, currency, rows, start, end, others=None):
    """Whether the account's own balances show that none of the open rows is missing between ``start`` and ``end``, of
    which ``rows`` are its records: they close from the record before those to the one after, and what a closed chain
    cannot show, open rows that take each other back, there is none of (``unposted_may_cancel``). ``others(low, high)``:
    the units of posted rows between two times that may be of the account as well, None where they are too many."""
    from . import balance_chain
    key = account, currency
    # The chain is read in written times: they and the instants agree only within one offset.
    if not rows or any(row["trade_time"] is None for row in rows) or len(
            {row["trade_time_utc"] and row["trade_time_wall"] - row["trade_time_utc"] for row in rows}) != 1:
        return False
    clocks = [clock.replace(tzinfo=None) for clock in (start, end, *(row["trade_time"] for row in rows))]
    beside = others(_shift(min(clocks), -WAITING_SLACK), _shift(max(clocks), WAITING_SLACK)) if others else ()
    if beside is None or unposted_may_cancel(case_id, *key, min(clocks), max(clocks), beside):
        return False
    index = _movements(case_id, key)
    if not {str(row["id"]) for row in rows} <= {str(row["id"]) for row in index[0].get(key, ([], []))[1]}:
        return False
    written = [row["trade_time_wall"] for row in rows]
    return balance_chain.closed_by_time(case_id, [(*key, min(written), max(written))], index=index, rebuilt=_once("rebuilt", dict))[0]


# A whole number and which of several under it: "6222000011112222_1". Its digits before the mark are read with the others'.
_NUMBERED_WITHIN = re.compile(f"[0-9]{{{account_keys.FULL_DIGITS},}}[_-][0-9]{{1,2}}")


def _declared_under(case_id):
    """{subaccount: the numbers of the account it is declared under, and of those above that one}. One declared under
    itself is an account of its own. None is given for one declared under two, or under one nothing is known above of."""
    above = {row["entity_id"]: row for row in db.q_raw("""select e.entity_id,e.kind,e.account_number number,
        json_extract_string(e.details_json,'$.parent_entity_id') parent from resolution_entities e where e.case_id=?""", [case_id])}
    found = {}
    for entity, row in above.items():
        numbers, seen = [], set()
        while row["kind"] == "subaccount" and row["parent"] in above and row["entity_id"] not in seen:
            seen.add(row["entity_id"])
            top = row["parent"] == row["entity_id"]
            row = above[row["parent"]]
            numbers.append(row["number"] or "")
            if top or row["kind"] == "account":
                found[entity] = tuple(numbers)
                break
    return found


def unsettled_may_be(case_id, account, entries):
    """Whether posted rows whose own account is not settled may be of this account, one answer an entry: True for one of
    it, or of one it shares a number with, that writes a part of its number, or that may be one book with it; None for
    one that does not say whose it is; else False.

    ``entries``: the entity of the row, its kind, and how the row was read and what numbers it writes. An account number
    written whole is another account's unless the case ties the two. So is a subaccount's own whole number, where a source
    declares whose it is and that account is written whole and is another one (``_declared_under``). A card alone, or a
    number not known to be an account's, is nobody's yet."""
    if not entries:
        return []
    numbers = maybe_one(case_id, own_numbers(case_id, account))
    # Read together: a large case has many such accounts, and each would read all of its records.
    known = _of_case("unsettled numbers", case_id, lambda: known_numbers(case_id, [row["entity_id"] for row in db.q_raw(
        f"""select distinct s.entity_id from resolved_endpoints s left join resolution_entities e
            on e.case_id=s.case_id and e.entity_id=s.entity_id
            where s.case_id=? and s.role='self' and {principal_ledger.UNSETTLED}""", [case_id])]))

    def fits(number):
        """Whether a spelling may be of the account: None where it says nothing of it."""
        if _written_in(number, numbers):
            return True
        if (not number.strip("-—–/\\ ") or number.startswith("fte_")  # The program's own key of an entity.
                or account_keys.partial_number(number) is not None or _whole(number) and len(number) >= account_keys.FULL_DIGITS
                or _NUMBERED_WITHIN.fullmatch(number)):
            return False
        ending = re.search(r"([0-9]{3,})[^0-9]*$", number)  # The last digits, however the others are left out.
        if ending and any(whole.endswith(ending[1]) for whole in numbers):
            return True
        # Another ending says no only where it is all the text writes: "6222000011…" or "尾号0001 2026" may still fit.
        return False if ending and re.fullmatch(r"[^0-9]*[0-9]+", number) else None

    @lru_cache(maxsize=None)
    def tied(entity, *written):
        answers = {fits(number) for number in {account_keys.spelling_key(value) or value for value in written if value} | known[entity]}
        return True if entity == account or True in answers else None if None in answers else False

    def answer(entry):
        if (tie := tied(entry["entity_id"], entry["account"], entry["card"], entry["own"])) is not False:
            return tie
        above = _of_case("declared under", case_id, lambda: _declared_under(case_id)).get(entry["entity_id"], ()) \
            if entry["kind"] == "subaccount" else ()
        stated = ((entry["kind"] == "account" or bool(above) and all(
                      _whole(number) and len(number) >= account_keys.FULL_DIGITS and fits(number) is False for number in above))
                  and entry["state"] in ("conflict", "unscoped", "resolved")
                  and entry["reason"] != "mixed_identifier_undetermined" and _whole(entry["account"] or ""))
        return False if stated and _whole(account) else None

    return [answer(entry) for entry in entries]


def unposted_of(case_id, account, currency, rows, start, end, others=None):
    """What the journal holds and the ledger does not post, asked of one account in one currency:
    (why its ledger cannot be read as whole, how many rows that write a number of its state another currency, how many
    more the balances leave aside between ``start`` and ``end``, of which ``rows`` are the records: ``balances_close``).

    A payment and what cancelled it are of the account they are booked in alone: the other side has its own record. Of
    a waiting row see ``_concerning``. What does not say whose it is may be anyone's, and what the waiting rows say
    stands only while their originals do; one that cannot be read for now does not."""
    from . import balance_chain
    from .services.cases import ServiceError
    from .services.decisions import pending_clock
    held = {row["disposition"] for row in _of_case("held", case_id, lambda: db.q_raw("""
        select distinct case when r.disposition='cancelled' then 'cancelled' else 'waiting' end disposition from import_records r
        left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        where r.case_id=? and r.disposition in ('cancelled','review','unresolved') and o.active is distinct from false""", [case_id]))}
    reasons, beside, closed = [], 0, 0
    if "cancelled" in held:
        owners = {owner for owner, unit in _of_case("cancelled", case_id, lambda: balance_chain.cancelled_apart(case_id))
                  if not principal_ledger.another_currency(unit, currency)}
        if owners and undone_owners(case_id, account, own_numbers(case_id, account), owners):
            reasons.append("cancellation_availability_not_established")
    if "waiting" in held:
        records, rows = rows, _of_case("waiting", case_id, lambda: waiting_rows(case_id))
        numbers = own_numbers(case_id, account)
        beside = sum(bool(row.ends & numbers) and principal_ledger.another_currency(row.currency, currency) for row in rows)
        try:
            concerning = _concerning(case_id, account, currency, rows)
            stand = _once(("waiting originals", case_id), lambda: pending_clock.originals_stand(case_id)) and (
                not concerning or balances_close(case_id, account, currency, records, start, end, others))
            closed = len(concerning)
        except (ServiceError, OSError):
            stand = False
        if not stand:
            reasons.append("unresolved_source_records")
    return reasons, beside, 0 if reasons else closed


def _tables_of_all(case_id, account, currency, first, last):
    """{table: (whether it prints the oldest first, its first and last line of them)} for the tables that each print every
    record of the ledger between two times, with a time of day, and all their records of the ledger in the order of time.
    Their clocks are of one column: a row such a table prints past those records, with a later clock, moved its money later."""
    clocks, own = _once(("own", case_id, account, currency), lambda: _own_ledger(case_id, account, currency))
    rows = own[bisect_left(clocks, first):bisect_right(clocks, last)]
    if not rows or any(row["_clock"].time() == time.min for row in rows) or _dated(case_id, rows):
        return {}
    asked, stamp, tables, found = {row["id"] for row in rows}, {row["id"]: row["_clock"] for row in own}, defaultdict(list), {}
    for row in db.q_raw("""with asked as (select distinct r.source_id,r.member_path from flow_sources s
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                where s.case_id=? and s.flow_id in (select unnest(?::bigint[])))
            select r.source_id,r.member_path,r.source_row,s.flow_id from import_records r join asked using(source_id,member_path)
            join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
            where r.case_id=? order by r.source_id,r.member_path,r.source_row,r.record_no""", [case_id, sorted(asked), case_id]):
        if row["flow_id"] in stamp:
            tables[row["source_id"], row["member_path"]].append((row["source_row"], row["flow_id"]))
    for table, printed in tables.items():
        times, lines = [stamp[flow] for _, flow in printed], [line for line, flow in printed if flow in asked]
        if {flow for _, flow in printed} >= asked and times[0] != times[-1]:
            oldest_first = times[0] < times[-1]
            if times == sorted(times, reverse=not oldest_first):
                found[table] = oldest_first, min(lines), max(lines)
    return found


@held_if_unread(True)
def unposted_may_cancel(case_id, account, currency, low, high, beside=()):
    """Whether waiting source rows could move money of a closed ledger between two times without its balances showing it.

    Each balance of a closed ledger is the previous one moved by the amount, so what it does not show must
    bring its sum back to nothing: one row that writes money both ways, as one whose amounts nobody could
    read may, or several. One that moves money once does not alone, whatever its amount, but beside any other.
    Rows of another account, currency or period are left out by what their own originals state (``_concerning``),
    and so is one of no amount; the rest must have no signed sum of zero, those ``beside`` (their units) included."""
    first, last = low.replace(tzinfo=None), high.replace(tzinfo=None)
    low, high = _shift(first, -WAITING_SLACK), _shift(last, WAITING_SLACK)
    rows = [row for row in _of_case("waiting", case_id, lambda: waiting_rows(case_id))
            if row.units != 0 and (row.clock is None or low <= row.clock <= high)]
    # A row that both its clock and its line place after them all moved its money after them.
    if later := [row for row in rows if row.line is not None and row.clock is not None and row.clock.replace(second=0) > last
                 and row.clock.time() != time.min]:
        written = _once(("written in", case_id, account, currency, first, last), lambda: _tables_of_all(case_id, account, currency, first, last))
        past = {row for row in later if row.place in written and (
            row.line > written[row.place][2] if written[row.place][0] else row.line < written[row.place][1])}
        rows = [row for row in rows if row not in past]
    # One that does not name its account may be of any: this one's numbers are read only where they decide.
    if any(row.units is None and not (row.owner or row.table or row.single)
           and not principal_ledger.another_currency(row.currency, currency) for row in rows):
        return True
    rows = _concerning(case_id, account, currency, rows)
    # One under a number of the account prints the balance the account had, or the closed ledger is not all of it.
    if own := [row for row in rows if row.balance is not None and row.own in own_numbers(case_id, account)]:
        records = _movements(case_id, (account, currency))[0].get((account, currency), ([], []))[1]
        if any(Decimal(row.balance) not in _balances_at(records, row.clock) for row in own):
            return True
    if any(row.units is None for row in rows):
        return len(rows) + len(beside) > 1 or not rows[0].single
    sums = set()
    for units in (*(row.units for row in rows), *beside):
        reached = {units, -units} | {total + move for total in sums for move in (units, -units)}
        if 0 in reached:
            return True
        sums |= reached
        if len(sums) > _CANCEL_BUDGET:
            return True
    return False


# The own accounts of the records that are booked: those an open row alone states of itself make no book.
_POSTED = """with waiting as materialized (select source_id,record_no from import_records
        where case_id=? and disposition in ('unresolved','review')),
    stated as materialized (select fs.flow_id from flow_sources fs join waiting w on w.source_id=fs.source_id and w.record_no=fs.source_row
        where fs.case_id=?),
    posted as (select fs.flow_id from flow_sources fs left join waiting w on w.source_id=fs.source_id and w.record_no=fs.source_row
        where fs.case_id=? and fs.flow_id in (select flow_id from stated) and w.source_id is null)
    select distinct self_account from flows where case_id=? and coalesce(self_account,'')<>''
        and (id not in (select flow_id from stated) or id in (select flow_id from posted))"""


def written_books(case_id, batch_id=None):
    """{digest: spelling key} of the whole numbers the case's records (or one batch's) write as their own account.
    Read as stored: the ledger each belongs to would take seconds a step on a large case, and a number that may be
    of the account asked about is among its ``known_numbers``. What an open row states of itself can be stored there
    too (``source_ledger``), and makes no book."""
    from . import balance_chain
    return {balance_chain.account_key(row["self_account"]): account_keys.spelling_key(row["self_account"]) or row["self_account"]
            for row in db.q_raw(f"""{_POSTED} {'' if batch_id is None else 'and batch_id=?'}""",
                                [*[case_id] * 4, *([] if batch_id is None else [batch_id])])
            if _whole(row["self_account"])}


def booked_owners(case_id, batch_id=None, *, others=False):
    """The digest of every own account the case's records (or one batch's, or with ``others`` those of all but that
    batch) write, a number or not (``undone_owners``)."""
    from . import balance_chain
    return {balance_chain.account_key(row["self_account"]) for row in db.q_raw(
        f"""{_POSTED} {'' if batch_id is None else f"and batch_id is {'' if others else 'not '}distinct from ?"}""",
        [*[case_id] * 4, *([] if batch_id is None else [batch_id])])}


def _whole(number):
    """Whether a cell writes one account number whole, no digit of it hidden in whatever way."""
    return account_keys.whole_number(number) and account_keys.spelling_key(number) is not None and not account_keys.masked(number)


def _written_in(end, numbers):
    """Whether a cell writes one of these numbers: alone, with a currency, a sub-account or anything else beside it, or
    a part of it that fits."""
    if end in numbers or any(number in end for number in numbers if len(number) >= account_keys.FULL_DIGITS):
        return True
    part = account_keys.partial_number(end)
    return part is not None and any(map(part[2], numbers))


def _may_name(row, numbers):
    """Whether an end of a waiting row writes one of these numbers, or anything but a whole number that may be one."""
    for end in row.ends:
        if not end.strip("-—–/\\ "):
            continue  # A dash for no one.
        if _written_in(end, numbers) or account_keys.partial_number(end) is None and not _whole(end):
            return True
        elif len(end) < account_keys.FULL_DIGITS and any(number.endswith(end) for number in numbers):
            return True  # The last digits alone.
    return False


def _silent_tables(case_id, tables):
    """Those of the tables nobody could read whose originals list no postings, dated or not. One that cannot be read
    now, for whatever reason, may list some; it is asked again the next time."""
    from .services.cases import ServiceError
    from .services.decisions import unread_postings

    def may_list(table):
        try:
            return unread_postings.may_list_postings(case_id, *table, undated=True)
        except (ServiceError, OSError):
            return True
    return {table for table in sorted(tables) if not _once(("postings", case_id, table), lambda table=table: may_list(table))}


def read_unread_tables(case_id, *, end=None):
    """Read the originals of the tables nobody could read and of the other waiting rows, which are then remembered: call it outside the
    connection lock before steps are decided, so that a large file is not read within it. Nothing is read once
    ``end`` is set, also where it was set while another writer was waited for."""
    if end is not None and end.is_set():
        return
    # Without a traced step, two main accounts are what makes the first ones.
    if not db.q_raw("""select 1 from trace_requests where case_id=?
            union all (select 1 from main_accounts where case_id=? offset 1) limit 1""", [case_id, case_id]):
        return
    if end is None or not end.is_set():
        from .services.cases import ServiceError
        from .services.decisions import pending_clock
        _silent_tables(case_id, {row.table for row in waiting_rows(case_id) if row.table})
        try:
            pending_clock.check_originals(case_id)
        except (ServiceError, OSError):
            pass  # Asked again where it decides.


def undone_owners(case_id, account, numbers, owners):
    """Of the ``owners`` that rows posting nothing state (``balance_chain.reversed_apart``: the digest of a number as
    written, or None), those that may be this account, known by ``numbers``: all but a whole number only other
    ledgers of the case write as their own. One written in part, or as no ledger here writes its own, may be."""
    from . import balance_chain
    _numbers_wanted()
    written = _of_case("spellings", case_id, lambda: [
        (row["self_account"], account_keys.spelling_key(number) or number, balance_chain.account_key(number)) for row in scoped_flows.found(
            case_id, "select distinct self_account,raw_self_account from {flows}", [], view="effective_flows")
        for number in (row["self_account"], row["raw_self_account"]) if number])
    # Under another name one number spelled apart is two accounts of the case: the number decides, as for the waiting rows.
    ours = {digest for holder, number, digest in written if holder == account or number in numbers}
    return owners - ({digest for _, number, digest in written if not account_keys.partial_number(number)} - ours)


@held_if_unread(True)
def undone_between(case_id, account, currency, low, high):
    """Whether a payment and what undid it, which post nothing, could stand among the records between two times: the
    account held less, or more, for a while, and the balances that follow one another then do not show in which order."""
    from . import balance_chain
    low, high = _shift(low.replace(tzinfo=None), -WAITING_SLACK), _shift(high.replace(tzinfo=None), WAITING_SLACK)
    owners = {owner for owner, unit, first, last in _of_case("reversed", case_id, lambda: balance_chain.reversed_apart(case_id))
              if not principal_ledger.another_currency(unit, currency) and (first is None or first <= high and last >= low)}
    return bool(owners) and bool(undone_owners(case_id, account, own_numbers(case_id, account), owners))


def zone_unread(case_id, account, anchor):
    """Whether a file with a record any ledger states of the account, the anchor's among them, may state a time zone
    that no import read into its times (``trace_group_evidence.zoned_members``), and one of the two is a bare time: the
    anchor, its window and what bars it are placed by the clocks of all of them, and by such a one nothing is. The
    headings are kept with the import: a case restored from a package has none to read."""
    from .services import trace_group_evidence
    zoned, bare = _once(("zones", case_id), lambda: trace_group_evidence.zoned_members(case_id)), anchor.get("trade_time_utc") is None

    def read():
        found = db.q_raw(f"""select distinct s.source_id,r.member_path from {_flows(case_id, account)} f
            join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where f.case_id=? and (f.self_account=? or f.payer_account=? or f.payee_account=?)
              and (f.trade_time_utc is null or ?)""", [case_id, account, account, account, bare])
        return any({(row["source_id"], row["member_path"]), (row["source_id"], None)} & zoned for row in found)
    return bool(zoned) and _once(("zone unread", case_id, account, bare), read)


@held_if_unread(True)
def _untimed(case_id, account, currency, amount=None):
    """Whether an imported row of the account in this currency stays out of the flows for want of a time:
    it may stand anywhere, so it competes with every step (v21, external review 4, T3). Read from the
    import journal of the sources still in the case."""
    from . import balance_chain
    items = _once(("untimed", case_id), lambda: list(balance_chain.untimed_records(db.q_raw(balance_chain.UNTIMED_SQL, [case_id]))))
    numbers = own_numbers(case_id, account) if items else ()
    for item in items:
        ends = {account_keys.spelling_key(end) or end for end in (item.get("payer_account"), item.get("payee_account")) if end}
        if not ends & numbers or item.get("payer_account") == item.get("payee_account"):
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
    stamp = transaction_time.clock(row)
    if int(row["id"]) in dated:
        return datetime.combine(stamp.date(), time.min), datetime.combine(stamp.date(), time.max)
    if int(row["id"]) in minutes:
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


# Records counted as one that are known to be one payment (fact_fold_members without the groups whose payments and
# receipts are equal in number but not told apart: there kept_id only counts, and names no record's other side).
GROUPED = "mutual_group"
# The records of one payment two books write in unlike amounts, answered "one payment" (covered_payments), every print of
# each. The receipts say what arrived; what they leave of the payment's own row stays with the payer.
ANSWERED_ONE = """(select c.case_id,coalesce(s.flow_id,c.flow_id) flow_id,c.unit,c.side from covered_payments c
        left join same_side_folds s on s.case_id=c.case_id and s.kept_id=c.flow_id)"""
SAME_PAYMENT = f"""(select s.case_id,s.flow_id,coalesce(p.kept_id,s.kept_id) kept_id from same_side_folds s
        left join mirror_pairs p on p.case_id=s.case_id and p.flow_id=s.kept_id and p.rule<>'{GROUPED}'
    union all select p.case_id,p.flow_id,p.kept_id from mirror_pairs p where p.rule<>'{GROUPED}'
        and not exists(select 1 from same_side_folds s where s.case_id=p.case_id and s.flow_id=p.flow_id))"""


_NOT_THE_ANCHOR = f"""f.id<>? and f.id not in (select m.flow_id from {SAME_PAYMENT} m join {SAME_PAYMENT} a
        on a.case_id=m.case_id and a.kept_id=m.kept_id where a.case_id=? and a.flow_id=?)
    and f.id not in (select m.flow_id from event_members m join event_members a on a.case_id=m.case_id
        and a.event_id=m.event_id where a.case_id=? and a.flow_id=? and a.status='confirmed' and m.status='confirmed')"""


# What a step may go on by: a payment stands once in a ledger, however often it is printed there.
_CANDIDATE = f"""{_NOT_THE_ANCHOR}
    and not {counterparty.SQL_REPEATED_IN_LEDGER.format('f')}"""


_COMPARISONS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}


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
        if not account:
            return
        rows = db.q(f"""select f.*,cast({transaction_time.sql_clock("f")} as varchar) _clock,
                ({_CANDIDATE}) _candidate
            from {_flows(case_id, account)} f where case_id=? and (payer_account=? or payee_account=?)
                and payer_account is distinct from payee_account limit ?""",
            [anchor["id"], case_id, anchor["id"], case_id, anchor["id"], case_id, account, account, PROOF_WINDOW + 1])
        if len(rows) > PROOF_WINDOW:
            return
        keeps = _keeps_ledger(case_id, account)
        self.mixed = any((row["trade_time_utc"] is None) != (anchor.get("trade_time_utc") is None) for row in rows)
        self.own, others = [], []
        for row in rows:
            clock, candidate = row.pop("_clock"), row.pop("_candidate")
            if row["self_account"] == account or not keeps and not row["self_account"]:
                if candidate and clock is not None:
                    row["trade_time"] = clock
                    self.own.append((transaction_time.parsed(clock), row))
            elif row["currency"] == self.currency:
                others.append({"id": row["id"], "trade_time_utc": row["trade_time_utc"],
                               "stamp": clock, "amount": row["amount"]})
        self.own.sort(key=lambda item: (item[0], item[1]["id"]))
        # An opposing row in a confirmed event, a fold or an answered payment needs the complete SQL
        # membership check, including own records outside this account's endpoints.
        ids = [row["id"] for row in others]
        if not ids or not db.q_raw(f"""select 1 from fact_fold_members where case_id=? and flow_id in (select unnest(?::bigint[]))
                union all select 1 from event_members where case_id=? and status='confirmed'
                and flow_id in (select unnest(?::bigint[]))
                union all select 1 from {ANSWERED_ONE} where case_id=? and flow_id in (select unnest(?::bigint[])) limit 1""",
                [case_id, ids] * 3):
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
        from {_flows(case_id, account)} f where case_id=? and (self_account=?{bare}) and {endpoint}
          and {"currency is distinct from ?" if other_currency else "currency=?"}
          and payer_account is distinct from payee_account and trade_time is not null
          {''.join(' and ' + clause for clause in clauses)} and {_CANDIDATE}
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
    table = _flows(case_id, account, "effective_visible_flows")
    kinds = db.q_raw(f"""select count(*) total,bool_or(trade_time_utc is not null) zoned,
        bool_or(trade_time_utc is null and trade_time is not null) bare from {table}
        where case_id=? and (payer_account=? or payee_account=? or own_transfer='unknown' and self_account=?)""", [case_id, account, account, account])[0]
    if not (kinds["zoned"] and kinds["bare"]):
        return None
    rows = db.q(f"""select * from {table} where case_id=?
        and (payer_account=? or payee_account=? or own_transfer='unknown' and self_account=?)
        order by id limit ?""", [case_id, account, account, account, 2 * count + 1])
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
GRADE_SCORES = {BALANCE_PROVEN: 100, BALANCE_PARTIAL: 70, AMOUNT_MATCH: 0}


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
        past = decision.get("_from")
        graded = _proof(case_id, account, past or anchor, decision, direction)
        return {**graded, "sentence": "先付出的一笔已按原流水号核对为退回，退回后：" + graded["sentence"]} if past and graded else graded


def _proof(case_id, account, anchor, decision, direction):
    from . import balance_chain, principal, principal_ledger
    if decision.get("status") != "proven" or decision.get("rule") not in ("exact_amount", "exact_sum"):
        return None
    anchor, known = own_record(case_id, account, anchor)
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

    if not known:
        return unverified()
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
        """select id,trade_time,amount,self_account,payer_account,payee_account from effective_flows_among(?,?)""", [case_id, ids])}
    own = effective.get(own_id)
    if not own or own.get("self_account") != account or own.get("payer_account" if before else "payee_account") != account:
        return unverified()
    clocks = {key: row["trade_time"] for key, row in effective.items()}
    if len(clocks) != len(ids) or any(value is None for value in clocks.values()) or _dated(case_id, [
            {"id": key, "trade_time": value, "trade_time_utc": None} for key, value in clocks.items()]):
        return unverified()
    # A credit that opens the ledger states by its own balance what was there before it.
    rows = balance_chain.closed_rows(case_id, account, currency, min(clocks.values()), max(clocks.values()), after=False,
                                     opening=chosen if before else own_id)
    if rows is None or told_by_balances(case_id, account, rows):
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
    # The earlier neighbour's balance opens the interval, or what the ledger's first record found.
    neighbour = 0 if (min(position[key] for key in chosen) if before else position[own_id]) == 0 else 1
    opening, entries = balances[0] - (0 if neighbour else signed[0]), entries[neighbour:]
    places = sorted(position[key] - neighbour for key in chosen)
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
