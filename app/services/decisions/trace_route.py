"""One pending destination on the user's canvas, independent of the visible neighbour count.

The question covers the whole rule window. A vote can propose a set of
outflows or a conditional range. The product rereads the bound originals
and computes all feasible shares before publishing, never using FIFO or
a counterparty-column receipt as a destination.
"""
from hashlib import sha256
from typing import NamedTuple
from uuid import uuid4

from fastapi import HTTPException

from ... import analysis_snapshot, balance_chain, db, ledger_navigation, principal, principal_ledger
from ... import source_ledger, table_import, transaction_time
from .. import import_report, trace_group_evidence, trace_review, tracing
from ..cases import ServiceError
from . import card_queue, evidence_trace, registry


POLICY = "trace-balance-route-v1"
_SESSION = uuid4().hex
_QUESTION = ("本笔入账后到下一笔同币种入账之前，按所列完整本方账面记录和非负余额，"
             "哪些出账必定全部来自本笔？按原行选择完整去向。本笔可以有余款。若资金混同，"
             "只能给出条件区间，选区间。不得按金额相似、先入先出或对手列猜测。")
_PENDING = {"no_exact_amount", "several_exact_amounts", "reverse_ambiguous"}


class _Window(NamedTuple):
    rows: list
    material: dict
    digest: str
    verdicts: dict
    cited: tuple


def _tickets(case_id, canvas_id, anchor_ids, revision):
    """The anchor's tracking timestamp retires an in-flight ticket even after removal and undo."""
    rows = db.q_raw("""select p.anchor_id,p.reason,p.candidate_ids,p.recorded_at,r.requested_at,t.tracked_at,f.batch_id,r.review_nonce
        from trace_pending p join trace_requests r using(case_id,canvas_id,anchor_id,direction)
        join tracked_flows t on t.case_id=p.case_id and t.canvas_id=p.canvas_id and t.flow_id=p.anchor_id
        join effective_flows f on f.case_id=p.case_id and f.id=p.anchor_id
        where p.case_id=? and p.canvas_id=? and p.anchor_id in (select unnest(?::bigint[])) and p.direction='target'
          and r.origin='user' and p.reason in (select unnest(?::varchar[]))
          and (p.canvas_id=0 or exists(select 1 from canvases where case_id=p.case_id and id=p.canvas_id))
          and exists(select 1 from effective_main_accounts where case_id=p.case_id and account=f.payee_account)
          and not exists(select 1 from trace_judgments where case_id=p.case_id and anchor_id=p.anchor_id
                           and direction='target')""", [case_id, canvas_id, list(anchor_ids), sorted(_PENDING)])
    found = {}
    for row in rows:
        key = [_SESSION, POLICY, case_id, canvas_id, revision, *map(str, row.values())]
        found[row["anchor_id"]] = {**row, "ticket": sha256(card_queue._json(key).encode()).hexdigest()}
    return found


def issue(case_id, canvas_id, detail):
    """Freeze the trigger in the bulk transaction. No model job exists before the first graph read."""
    ids = [item["anchor_id"] for item in detail if item.get("reason") == "pending"]
    if not ids:
        return []
    db.x("""update trace_requests set review_nonce=? where case_id=? and canvas_id=? and direction='target'
            and anchor_id in (select unnest(?::bigint[]))""", [uuid4().hex, case_id, canvas_id, ids])
    current = _tickets(case_id, canvas_id, ids, analysis_snapshot.revision(case_id))
    return [{"anchor_id": str(key), "ticket": current[key]["ticket"]} for key in ids if key in current]


def revoke(case_id, canvas_id, tickets):
    """Revoke exactly these requests. A stale tab cannot cancel a later visit."""
    current = _tickets(case_id, canvas_id, [t.anchor_id for t in tickets], analysis_snapshot.revision(case_id))
    ids = [t.anchor_id for t in tickets if (current.get(t.anchor_id) or {}).get("ticket") == t.ticket]
    if ids:
        db.x("""update trace_requests set review_nonce=null where case_id=? and canvas_id=? and direction='target'
                and anchor_id in (select unnest(?::bigint[]))""", [case_id, canvas_id, ids])


def _originals(case_id, revision, rows):
    """One active physical book, including every candidate. Never reuse a prior column verdict."""
    ids = [row["id"] for row in rows]
    locators = {r["flow_id"]: r for r in trace_review._locators(case_id, ids, include_ledger=True, unique=True)}
    if (len(locators) != len(ids) or any(not loc["suffix"] or not loc["ledger_evidence"]
            or loc["disposition"] not in {"imported", "duplicate"} for loc in locators.values())
            or len({(loc["source_id"], loc["member_path"], loc["header_scope"]) for loc in locators.values()}) != 1):
        return
    first = locators[ids[0]]
    source = first["source_id"]
    cells = {}
    entries = [(row, locators[row["id"]]) for row in rows]
    try:
        import_report._scope(case_id, source, first["member_path"], revision)
        verdicts = trace_review._member_verdicts(case_id, source, entries, revision,
                                                dict.fromkeys(ids, ids[0]), {}, original_cells=cells)
    except ServiceError as exc:
        if exc.status in (404, 409):
            return
        raise
    material = []
    for row, loc in entries:
        try:
            raw = source_ledger.validate(loc["ledger_evidence"])
        except ValueError:
            return
        observed = raw["row"]
        if (raw["kind"] != "financial" or raw["direction"] != ("in" if row["id"] == ids[0] else "out")
                or observed["currency"] != row["currency"] or transaction_time.basis(observed) != transaction_time.basis(row)
                or transaction_time.clock(observed) != transaction_time.clock(row)
                or any(observed[key] != row["raw_" + key] for key in ("self_account", "payer_account", "payee_account"))
                or any(observed[key] != str(row[key]) for key in ("amount", "balance"))
                or not cells.get(loc["source_row"])):
            return
        line = cells[loc["source_row"]]
        # Respect the units of the original heading, including cents. A
        # matching calculated balance may not stand in for the physical cells.
        columns = table_import._candidates([cell["header"] for cell in line], loc["parser_version"])
        for field, read_money in (("amount", table_import._money), ("balance", table_import._balance_money)):
            if len(columns.get(field, ())) != 1:
                return
            [column] = columns[field]
            cell = line[column["index"]]
            if cell["kind"] not in {"text", "number"}:
                return
            value, error = read_money(cell["value"], column)
            if error or value is None or (value.copy_abs() if field == "amount" else value) != row[field]:
                return
        material.append({"原行": loc["source_row"], "列号、表头、原值": [
            [cell["column"], cell["header"], cell["value"]] for cell in line]})
    packet = {"成员": first["member_path"], "表头行": first["header_scope"],
              "本笔入账": material[0], "全部候选出账": material[1:]}
    digest = sha256(card_queue._json([source, first["sha256"], first["member_sha256"], first["parser_version"],
                                    ids, packet]).encode()).hexdigest()
    return _Window(rows, packet, digest, verdicts, tuple((source, loc["record_no"]) for _, loc in entries))


def _read(case_id, anchor_id, revision):
    anchor = db.q_raw("select * from effective_visible_flows where case_id=? and id=?", [case_id, anchor_id])
    if not anchor or not anchor[0]["payee_account"] or anchor[0]["self_account"] != anchor[0]["payee_account"]:
        return
    [anchor] = anchor
    decision = ledger_navigation.proven(case_id, anchor["payee_account"], anchor, "target")
    if decision["status"] != "pending" or decision["rule"] not in _PENDING or not decision["candidates"]:
        return
    ids = [int(row["id"]) for row in decision["candidates"]]
    found = {row["id"]: row for row in db.q_raw("""select * from effective_visible_flows
        where case_id=? and id in (select unnest(?::bigint[]))""", [case_id, ids])}
    if len(found) != len(ids):
        return
    rows = [anchor, *(found[key] for key in ids)]
    if any(row["balance"] is None or row["balance"] < 0 or row["self_account"] != anchor["self_account"]
           or row["currency"] != anchor["currency"] for row in rows):
        return
    # The amount rule may already have deferred before checking the other
    # books. A competing posting even after the last listed debit could be
    # another destination in this window. Never silently omit such a book.
    account = anchor["self_account"]
    start = transaction_time.clock(anchor)
    boundary = ledger_navigation._ledger_records(case_id, account, anchor, "in", ">=", start, limit=1)
    end = None
    if boundary:
        end = ledger_navigation._clock_span(boundary[0], ledger_navigation._dated(case_id, boundary),
                                             ledger_navigation._minutes(case_id, boundary))[1]
    if ledger_navigation._other_ledgers_between(case_id, account, anchor, start, end, [anchor_id, *ids]):
        return
    return _originals(case_id, revision, rows)


def _proof(case_id, rows, verdicts, *, share_only=False):
    """Check all competing books, original positions, posting order and individual extrema."""
    # The identity of an external party is indispensable for a destination.
    # For a read-only bound within this one verified book only, the debit or
    # credit can be positioned by its original row despite a blank peer ID.
    # Never accept an inconsistent original or publish this as a route.
    for row in rows:
        verdict = verdicts[row["id"]]
        if verdict["evidence_status"] != "supported" and not (
                share_only and verdict["evidence_status"] == "insufficient"
                and verdict["reason"] == "counterparty_role_unproven" and verdict.get("record")):
            return
    anchor, *outgoing = rows
    account = anchor["self_account"]
    interval = trace_group_evidence.prepare(case_id, account, rows, strict_source_clock=True)
    # _originals verified each source-ledger sign independently of the
    # counterparty column. Use only those directions for a read-only bound.
    directions = ({row["id"]: "out" if index else "in" for index, row in enumerate(rows)}
                  if share_only else None)
    group = trace_group_evidence.evidence(account, [anchor], outgoing, interval, retain_scope=True,
                                          proved_directions=directions)
    ids = [str(row["id"]) for row in rows]
    joint = group["conditional_group_share"]
    if not joint or not group["checks"]["order"] or group.get("_range_record_ids") != ids:
        return
    # As for the ordinary proof, include the preceding balance. A chain
    # which starts anew at the credit may conceal a gap just before it.
    times = [row["trade_time"] for row in rows]
    if None in times:
        return
    closed = balance_chain.closed_rows(case_id, account, anchor["currency"], min(times), max(times), after=False)
    if not closed or [str(row["id"]) for row in closed[-len(ids):]] != ids:
        return
    entries = [{"id": str(row["id"]), "direction": "out" if index else "in",
                "amount": principal_ledger.units(row["amount"]), "post_balance": principal_ledger.units(row["balance"])}
               for index, row in enumerate(rows)]
    result = principal.allocate_ledger(principal_ledger.units(group["opening_balance"]), entries, {ids[0]}, ids[1:])
    if result["status"] != "ok":
        return
    forced = all(t["min"] == t["max"] == t["amount"] > 0 for t in result["targets"])
    if share_only and forced:
        return
    ranges = [{"flow_id": t["id"], "lower": principal_ledger.money(t["min"]), "upper": principal_ledger.money(t["max"]),
               "source_row": verdicts[int(t["id"])]["record"][3]} for t in result["targets"]]
    certain = joint["min"] if principal_ledger.units(joint["min"]) else None
    grade = ledger_navigation.BALANCE_PROVEN if forced else ledger_navigation.BALANCE_PARTIAL if certain else "balance_range"
    sentence = (group["judgment"] if forced else "入账前已有余额，按账面只能核算本笔对各项支出的份额。" if certain
                else "原有余额足够支付，本笔可能参与了支出，但没有可确定的最低份额。")
    return {"result": "destination" if forced else "range", "row_ids": ids[1:],
            "proof": {"grade": grade, "score": ledger_navigation.GRADE_SCORES.get(grade, 0), "certain": certain,
                      "score_basis": "已核实程度", "sentence": sentence,
                      "basis": "balance_certain" if forced else "balance_range",
                      "lower": joint["min"], "upper": joint["max"], "total": group["observed_out"],
                      "currency": group["currency"], "allocations": ranges}}


def conditional_range(case_id, anchor_id, reason):
    """The ledger can bound each share without determining a destination.

    This is a read-only calculation. It confers no authority to attach any
    outflow to the graph, and it does not need a model vote.
    """
    if reason not in _PENDING:
        return
    window = _read(case_id, anchor_id, analysis_snapshot.revision(case_id))
    if window:
        checked = _proof(case_id, window.rows, window.verdicts, share_only=True)
        if checked and checked["result"] == "range":
            return checked


def revalidate(case_id, anchor_id, revision, receipt):
    """An unrelated import can change the case revision without revisiting this ledger."""
    window = _read(case_id, anchor_id, revision)
    if window and window.digest == receipt["source_sha256"]:
        checked = _proof(case_id, window.rows, window.verdicts)
        if checked and checked["result"] == receipt["result"] and checked["row_ids"] == receipt["row_ids"]:
            return {**receipt, **checked, "analysis_revision": revision}


def schedule(app, case_id, canvas_id, anchor_id, card=None, *, check_only=False, expected=None):
    """Only tracing or opening a pending step starts a job. Polls are passive."""
    with db._lock:
        if card:
            step = next((item for item in card["review"]["trace_steps"] if item["direction"] == "target"), None)
            if not step:
                return
            if step.get("route_result"):
                return {"domain": "trace", "position": registry.trace_position(canvas_id, anchor_id, "target"),
                        "state": "verified", "result": step["route_result"]}
            if step["status"] != "pending":
                return
        revision = analysis_snapshot.revision(case_id)
        ticket = _tickets(case_id, canvas_id, [anchor_id], revision).get(anchor_id)
        if not ticket or expected is not None and (not ticket["review_nonce"] or ticket["ticket"] != expected):
            return
        if receipt := tracing.route_receipt(case_id, canvas_id, anchor_id):
            return {"domain": "trace", "position": registry.trace_position(canvas_id, anchor_id, "target"),
                    "state": "verified", "result": receipt["result"]}
        token = card["review"]["token"] if card else None
        owner = trace_review._require(token, case_id, canvas_id, anchor_id=anchor_id) if token else object()
        window = _read(case_id, anchor_id, revision)
        if not window:
            return
        material, digest = window.material, window.digest
        positions = [entry["原行"] for entry in material["全部候选出账"]]
        options = {f"R{index}": f"仅原第{number}行的出账全部来自本笔" for index, number in enumerate(positions, 1)}
        cited = "、".join(map(str, positions))
        if len(positions) > 1:
            options["ALL"] = f"原第{cited}行的全部出账均来自本笔"
        options["RANGE"] = f"原第{cited}行只能给出条件区间，不认定唯一去向"
    scope = {"case_id": case_id, "analysis_revision": revision, "anchor_id": str(anchor_id)}

    def active():
        with db._lock:
            try:
                if token:
                    trace_review._require(token, case_id, canvas_id, anchor_id=anchor_id)
                return (analysis_snapshot.revision(case_id) == revision
                        and _tickets(case_id, canvas_id, [anchor_id], revision).get(anchor_id) == ticket)
            except HTTPException:
                return False

    def reread():
        with db._lock:
            if not active():
                return
            current = _read(case_id, anchor_id, revision)
            if current and current.digest == digest:
                if result := _proof(case_id, current.rows, current.verdicts):
                    return result, current

    def check(code, *, publish=False):
        # The queue holds the write transaction across this last reread,
        # publication and the attempt receipt. Tool and first reads never write.
        checked = reread()
        if not checked:
            return "insufficient"
        result, current = checked
        expected = "RANGE" if result["result"] == "range" else "ALL" if len(current.rows) > 2 else "R1"
        if expected != code:
            return "refuted"
        if publish:
            receipt = {**result, "policy": POLICY, "analysis_revision": revision,
                       "pending_reason": ticket["reason"], "source_sha256": digest}
            if not tracing.publish_route(case_id, canvas_id, anchor_id, receipt, current.verdicts):
                return "insufficient"
        return "supported"

    tools = {**evidence_trace.TOOLS, "route_bounds": evidence_trace.route_bounds(reread)}
    # A fresh tracking operation cannot inherit an earlier operation's
    # terminal outcome after the user has removed and re-added the anchor.
    binding = sha256(f"{digest}:{ticket['tracked_at']}".encode()).hexdigest()
    return card_queue._schedule(
        app, "trace", registry.trace_position(canvas_id, anchor_id, "target"), None, revision, binding, POLICY,
        material, _QUESTION, options, tools, {name: tool.target_schema for name, tool in tools.items()}, scope,
        check, lambda code: check(code, publish=True) == "supported",
        check_only=check_only, review_owner=owner, validate=active)
