"""Bulk tracing draws only proven destinations (F31, P4).

``ledger_navigation.proven`` decides each step. A step it cannot decide draws
nothing; its anchor is kept in ``trace_pending`` for the canvas and carries a
dot that opens the trace review. The dot goes only when that anchor's own
question is answered: the rule, deciding it again, proves the step; the user
judges it in the review opened at the anchor (``trace_judgments``, which then
precedes the rule, also when traced again or restored from a package); or
the anchor leaves the canvas (it shows again when the anchor returns).
Another record the rule considered put on the canvas answers nothing: it
only has the step decided again. A judgment whose chosen record is gone
sleeps and shows its dot again (``JUDGMENT_GONE``) until judged anew. A
record the user removed from a canvas is kept in ``untracked_flows`` and never
put back by an automatic step. Callers own the case transaction.
"""
import json

from app import account_keys, counterparty, db, ledger_navigation

# An import decides at most this many new automatic steps under its write lock; a batch
# with more owes them all, and the background refresh draws them in chunks (ruling on 88545dc).
BATCH_STEP_LIMIT = 10
# The tracing rule's version: a case decided by another one, or whose
# re-decision failed, is decided again (Mid 1 ruling A: the decision reads its
# window only).
# Recheck saved routes and pending steps under the current balance and
# posting-order proofs, including previously missed balance statements.
# v9 checks retained clock cells and confirmed amounts before reusing a route.
# v11: an original counterparty cell writing another number in full refutes
# the record (counterparty_value_mismatch); spellings of one number support it.
# v12: a joint account-or-card counterparty column (账卡号) is checked by the
# written number's shape (account_keys.identifier_shape).
# v13: an exact opposite balance movement vetoes both directions of an amount match.
# v14: a closed ledger can establish retention up to (but not including) the next debit.
# v15: a single book printed in separate blocks can supply a verified time chain.
# v16: recheck the original posting, mirror changes and both orientations of a printed book.
# v17: unposted rivals, all feasible orders, and the actual traced ledger of a mirrored entry.
# v18: every automatic route checks ambiguous posting order and the original rival accounts.
# v19: recheck original currency gaps, separate card columns and two-entry order disputes.
# v20: compare full printed runs and refresh historical steps after late card evidence.
# v21: shared order declarations, alternative physical numbers and missing currency at either end.
# v22: include order witnesses and repeated source memberships in revalidation.
# v23: retain conflicting order witnesses and check extended closing runs.
# v24: a complete alternative posting order can refute either direction.
# v25: recompute retained requests after source and representative changes, including undrawn steps.
# v26: reconsider conflicting order excerpts and verified single-row package members.
TRACE_POLICY = "trace-window-v26"
# The reason of a dot whose judgment sleeps: the record the user chose is gone.
JUDGMENT_GONE = "judgment_record_gone"


def adopt(case_id, decisions, anchors, *, originals=True):
    """Check the proven destinations of all ``decisions`` against their originals before any is drawn (F32).

    One batched check writes each result back to its record (verified when
    the original supports its counterparty column), naming the anchor of its
    decision (``anchors``, in the same order). A step an original contradicts
    is returned undecided instead of drawn. A restored case has no originals
    (``originals=False``): it keeps the receipts its package carried and reads
    nothing again."""
    from .trace_review import auto_verify, carried_verifications
    steps = {int(row["id"]): int(anchor) for decision, anchor in zip(decisions, anchors, strict=True)
             if decision["status"] == "proven" for row in decision["rows"]}
    receipts = (auto_verify if originals else carried_verifications)(case_id, list(steps), steps)
    return [{**decision, "status": "pending", "rule": "original_refuted", "rows": []}
            if decision["status"] == "proven" and any(receipts[int(row["id"])]["evidence_status"] == "refuted"
                                                     for row in decision["rows"]) else decision
            for decision in decisions]


def record(case_id, canvas_id, anchor_id, direction, decision, shown=()):
    """Keep an undecided step for the canvas; a decided or empty step clears it.

    Its candidates are the records the rule considered and those the review
    shows (``shown``): putting any of them on the canvas has the step decided
    again (``reconsider``); it does not settle the dot."""
    db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
         [case_id, canvas_id, anchor_id, direction])
    if decision["status"] == "pending":
        candidates = {int(row["id"]) for row in [*decision.get("candidates", ()), *shown]}
        db.x("""insert into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
                values (?,?,?,?,?,?)""",
             [case_id, canvas_id, anchor_id, direction, decision["rule"], json.dumps(sorted(candidates))])


def pending_on_canvas(case_id, canvas_id):
    """Undecided steps whose anchor is on the canvas, the user's judgments applied.

    A step the user judged shows no dot; one whose judgment sleeps shows its
    dot with ``JUDGMENT_GONE``."""
    dots = {(row["anchor_id"], row["direction"]): row["reason"] for row in db.q(
        """select p.anchor_id,p.direction,p.reason from trace_pending p
           join tracked_flows t on t.case_id=p.case_id and t.canvas_id=p.canvas_id and t.flow_id=p.anchor_id
           where p.case_id=? and p.canvas_id=?""", [case_id, canvas_id])}
    # An automatic step's inflow is its account's own record; the canvas may show the other ledger's record
    # of the same transfer (folded with it): the dot goes there (v21).
    away = db.q("""select p.anchor_id,p.direction,p.reason from trace_pending p where p.case_id=? and p.canvas_id=?
        and not exists(select 1 from tracked_flows t where t.case_id=p.case_id and t.canvas_id=p.canvas_id
                       and t.flow_id=p.anchor_id)""", [case_id, canvas_id])
    if away:
        tracked = {row["flow_id"] for row in db.q("select flow_id from tracked_flows where case_id=? and canvas_id=?",
                                                  [case_id, canvas_id])}
        for row in away:
            shown = sorted(_fold_mates(case_id, [row["anchor_id"]]) & tracked)
            if shown:
                dots.setdefault((shown[0], row["direction"]), row["reason"])
    judged = [row["anchor_id"] for row in db.q("""select distinct j.anchor_id from trace_judgments j
        join tracked_flows t on t.case_id=j.case_id and t.flow_id=j.anchor_id where j.case_id=? and t.canvas_id=?""",
                                                [case_id, canvas_id])]
    for key, judgment in _judgments(case_id, judged).items():
        if judgment["state"] == "active":
            dots.pop(key, None)
        else:
            dots[key] = JUDGMENT_GONE
    return [{"anchor_id": str(anchor), "direction": direction, "reason": reason}
            for (anchor, direction), reason in sorted(dots.items())]


def reconsider(case_id, canvas_id, flow_ids, skip=()):
    """Records put on the canvas that an undecided step considered: decide those steps again.

    The rule reads the ledger, not the canvas, so a step stays undecided (and
    keeps its dot and reason) unless the ledger changed meanwhile; then it
    may be proven, and its dot goes. Nothing is drawn."""
    added, skip = set(map(int, flow_ids)), set(map(int, skip))
    if not added:
        return
    rejudge(case_id, [(canvas_id, row["anchor_id"], row["direction"]) for row in db.q(
        "select anchor_id,direction,candidate_ids from trace_pending where case_id=? and canvas_id=?", [case_id, canvas_id])
        if row["anchor_id"] not in skip and added & set(json.loads(row["candidate_ids"]))])


def judged(case_id, canvas_id, anchor_id, flow_ids):
    """The user put records on the canvas from the review opened at ``anchor_id``: a judgment on its step.

    Records on the step's side (paid from the anchor's payee, for a
    destination; paid to its payer, for a source) answer a step that shows a
    dot on this canvas or was judged before. The judgment is kept, bound to the
    original rows of the anchor and the chosen records, and replaces an
    earlier one; the step's dots go on every canvas."""
    anchor_id = int(anchor_id or 0)
    ids = sorted(set(map(int, flow_ids)) - {anchor_id})
    if not anchor_id or not ids:
        return
    anchor = db.q("select payer_account,payee_account from effective_flows where case_id=? and id=?", [case_id, anchor_id])
    if not anchor:
        return
    added = db.q("select id,payer_account,payee_account from effective_flows where case_id=? and id in (select unnest(?::bigint[]))",
                 [case_id, ids])
    sides = {"target": [row["id"] for row in added if row["payer_account"] and row["payer_account"] == anchor[0]["payee_account"]],
             "source": [row["id"] for row in added if row["payee_account"] and row["payee_account"] == anchor[0]["payer_account"]]}
    for direction, chosen in sides.items():
        open_question = db.q("""select 1 from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?
            union all select 1 from trace_judgments where case_id=? and anchor_id=? and direction=? limit 1""",
                             [case_id, canvas_id, anchor_id, direction, case_id, anchor_id, direction])
        if not chosen or not open_question:
            continue
        identities = _identities(case_id, [anchor_id, *chosen])
        db.x("delete from trace_judgments where case_id=? and anchor_id=? and direction=?", [case_id, anchor_id, direction])
        for flow in sorted(chosen):
            db.x("""insert into trace_judgments(case_id,anchor_id,direction,chosen_id,anchor_identity,chosen_identity,judged_at,state)
                    values (?,?,?,?,?,?,current_timestamp at time zone 'UTC','active')""",
                 [case_id, anchor_id, direction, flow, json.dumps(identities[anchor_id]), json.dumps(identities[flow])])
        db.x("delete from trace_pending where case_id=? and anchor_id=? and direction=?", [case_id, anchor_id, direction])
        # The judgment answers the case: every canvas that traced the step draws the choice (Low 2 of the re-review).
        rows = db.q("select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))", [case_id, chosen])
        for request in db.q("""select canvas_id,origin from trace_requests where case_id=? and anchor_id=? and direction=?
                and canvas_id<>?""", [case_id, anchor_id, direction, canvas_id]):
            if not db.q("select 1 from tracked_flows where case_id=? and canvas_id=? and flow_id=?",
                        [case_id, request["canvas_id"], anchor_id]) and request["origin"] != "auto":
                continue
            requested(case_id, request["canvas_id"], anchor_id, direction, {"status": "judged", "rows": rows},
                      origin=request["origin"])
            removed = {row["flow_id"] for row in db.q(
                "select flow_id from untracked_flows where case_id=? and canvas_id=?", [case_id, request["canvas_id"]])}
            db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
                    select ?,f.id,? from effective_visible_flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))
                      and {counterparty.SQL_DRAWABLE}""",
                 [case_id, request["canvas_id"], case_id, [flow for flow in chosen if not _fold_mates(case_id, [flow]) & removed]])


def _identities(case_id, flow_ids):
    """Each record's identity for a judgment: its original row, else its content."""
    from .trace_review import flow_identities
    ids = sorted({int(flow) for flow in flow_ids})
    found = {flow: ["row", *identity] for flow, identity in flow_identities(case_id, ids).items()}
    missing = [flow for flow in ids if flow not in found]
    if missing:
        for row in db.q("""select id,cast(trade_time as varchar) clock,cast(amount as varchar) amount,currency,
                payer_account,payee_account from flows where case_id=? and id in (select unnest(?::bigint[]))""",
                        [case_id, missing]):
            found[row["id"]] = ["content", row["clock"], row["amount"], row["currency"], row["payer_account"], row["payee_account"]]
    return found


def _holds(case_id, flow_id, identity):
    """Whether the record is still the one the identity names."""
    from .trace_review import holds_identity
    if not isinstance(identity, list) or not identity:
        return False
    if identity[0] == "row":
        return len(identity) == 5 and holds_identity(case_id, flow_id, identity[1:])
    return _identities(case_id, [flow_id]).get(int(flow_id)) == identity


def _judgments(case_id, anchor_ids):
    """The judgments of these anchors by ``(anchor, direction)``: ``{"state", "chosen"}``.

    A judgment sleeps once marked so, or when its anchor or a chosen record is
    gone or no longer the row it named; nothing here wakes it."""
    anchor_ids = sorted({int(anchor) for anchor in anchor_ids})
    if not anchor_ids:
        return {}
    result = {}
    for row in db.q("""select anchor_id,direction,chosen_id,anchor_identity,chosen_identity,state from trace_judgments
            where case_id=? and anchor_id in (select unnest(?::bigint[])) order by anchor_id,direction,chosen_id""",
                    [case_id, anchor_ids]):
        entry = result.setdefault((row["anchor_id"], row["direction"]), {"state": "active", "chosen": []})
        entry["chosen"].append(row["chosen_id"])
        try:
            holds = (row["state"] == "active" and _holds(case_id, row["anchor_id"], json.loads(row["anchor_identity"]))
                     and _holds(case_id, row["chosen_id"], json.loads(row["chosen_identity"])))
        except (TypeError, ValueError):
            holds = False
        if not holds:
            entry["state"] = "dormant"
    return result


def decide(case_id, account, anchor, direction, *, canvas_id=None):
    """The step's answer: the user's judgment when there is one, else the rule's.

    A sleeping judgment is kept asleep and answers ``JUDGMENT_GONE`` (pending):
    the rule never takes its place silently."""
    judgment = _judgments(case_id, [anchor["id"]]).get((int(anchor["id"]), direction))
    if judgment is None:
        # Keep the request on the selected observation. Both the amount
        # window and the original-backed route must use the same posting.
        posting = ledger_navigation.trace_anchor(case_id, account, anchor, direction)
        decision = ledger_navigation.proven(case_id, account, posting, direction)
        if canvas_id is not None and direction == "target" and decision["status"] == "pending":
            from .decisions import trace_route
            receipt = route_receipt(case_id, canvas_id, anchor["id"], reread=True)
            if receipt is None:
                receipt = trace_route.direct_destination(case_id, canvas_id, posting, decision)
            if receipt:
                return _with_route(decision, receipt)
        return decision
    if judgment["state"] == "dormant":
        db.x("update trace_judgments set state='dormant' where case_id=? and anchor_id=? and direction=?",
             [case_id, int(anchor["id"]), direction])
        return {"status": "pending", "rule": JUDGMENT_GONE, "rows": [], "candidates": []}
    rows = db.q("""select * from effective_flows where case_id=? and id in (select unnest(?::bigint[]))
        order by trade_time,id""", [case_id, judgment["chosen"]])
    return {"status": "judged", "rule": "user_judgment", "rows": rows, "candidates": rows}


def route_receipt(case_id, canvas_id, anchor_id, *, reread=False):
    """A committed local answer, never inferred from a model attempt or a field verification."""
    rows = db.q_raw("""select route_receipt_json from trace_requests where case_id=? and canvas_id=?
        and anchor_id=? and direction='target' and route_receipt_json is not null""", [case_id, canvas_id, anchor_id])
    if rows:
        from .. import analysis_snapshot
        from .decisions import trace_route
        receipt = json.loads(rows[0]["route_receipt_json"])
        if receipt["policy"] == trace_route.POLICY:
            revision = analysis_snapshot.revision(case_id)
            if reread or receipt["analysis_revision"] != revision or needs_refresh(case_id):
                # A mirror may have been separated or assigned to another
                # posting since the receipt. Never follow a stored peer ID.
                anchors = db.q_raw("""select id,self_account,payee_account,currency,amount from effective_flows
                    where case_id=? and id=?""", [case_id, anchor_id])
                if anchors:
                    posting = ledger_navigation.trace_anchor(case_id, anchors[0]["payee_account"], anchors[0], "target")
                    return trace_route.revalidate(case_id, posting["id"], revision, receipt)
                return None
            return receipt


def _with_route(decision, receipt):
    if decision.get("_disputed_order") or decision.get("_unposted") or decision.get("_currency_break") or (
            receipt["row_ids"] != [str(row["id"]) for row in decision["candidates"]]):
        return decision
    if receipt["result"] == "destination":
        decision = {**decision, "status": "proven", "rule": "verified_balance_route", "rows": decision["candidates"]}
    return {**decision, "_route": receipt}


def publish_route(case_id, canvas_id, anchor_id, receipt, verdicts):
    """Commit under the queue transaction. A range leaves both the question and its dot intact."""
    from . import trace_review
    ids = list(map(int, receipt["row_ids"]))
    if _fold_mates(case_id, [anchor_id, *ids]) & _removed(case_id, canvas_id):
        return False
    if receipt["result"] == "destination":
        decision = {"status": "proven", "rule": "verified_balance_route", "rows": [{"id": key} for key in ids],
                    "_route": receipt}
        requested(case_id, canvas_id, anchor_id, "target", decision)
        drawn = _draw_auto(case_id, canvas_id, {"id": anchor_id}, decision, set())
        if not set(ids) <= drawn:
            return False
        record(case_id, canvas_id, anchor_id, "target", decision)
        reconsider(case_id, canvas_id, ids, skip=[anchor_id])
    else:
        db.x("""update trace_requests set route_receipt_json=? where case_id=? and canvas_id=?
                and anchor_id=? and direction='target'""",
             [json.dumps(receipt, ensure_ascii=False), case_id, canvas_id, anchor_id])
    trace_review._store_verification(case_id, *(verdicts[key] for key in ids))
    return True


def removed(case_id, canvas_id, flow_ids):
    """The user took these records off the canvas: no automatic step puts them back."""
    if flow_ids:
        db.x("""insert or ignore into untracked_flows(case_id,canvas_id,flow_id)
                select ?,?,unnest(?::bigint[])""", [case_id, canvas_id, sorted(set(map(int, flow_ids)))])


def restored(case_id, canvas_id, flow_ids):
    """The user put these records on the canvas again."""
    if flow_ids:
        db.x("delete from untracked_flows where case_id=? and canvas_id=? and flow_id in (select unnest(?::bigint[]))",
             [case_id, canvas_id, sorted(set(map(int, flow_ids)))])


def _fold_mates(case_id, ids):
    """The records and every record folded with one of them (a two-ledger mirror, a same-side fold)."""
    ids = sorted(set(map(int, ids)))
    mates = {row["flow_id"] for row in db.q("""select m.flow_id from fact_fold_members m join fact_fold_members a
            on a.case_id=m.case_id and a.kept_id=m.kept_id where a.case_id=? and a.flow_id in (select unnest(?::bigint[]))""",
                                             [case_id, ids])} if ids else set()
    return set(ids) | mates


def _anchor(row):
    precise = row.pop("_precise_time")
    row["trade_time"] = row.get("trade_time_original") or precise
    return row


def between_mains(case_id, batch_id, accounts=(), *, limit=None, owe=False, import_id=None):
    """Register and draw on the default canvas the automatic steps between main accounts that touch the batch.

    A step is an inflow of a main account and its proven destinations, all of
    them paid to main accounts. It touches the batch when the inflow is a
    record of the batch (or folded with one) or of an account the batch names
    as main (``accounts``), or when the batch brings a payment by a main
    account, in whichever ledger it is read: then the payer's last inflow
    before it counts. Every inflow that could start a step
    (``_possible_steps``) is registered as an automatic step (``origin``
    'auto') whatever its decision now, proven or not, so that a later ledger
    change decides it again and the canvas does not depend on the order of
    files (High 1 of the review of 2a9c0a7). An inflow already registered is
    left to ``rederive``. A record the user removed from the default canvas is
    never put back. At an import or withdrawal (``owe``), more than ``limit``
    new steps are owed (``trace_unfinished``) and drawn by the background
    refresh in chunks; otherwise at most ``limit`` steps are done.
    Returns ``{"added": [ids], "skipped": count or None, "remaining": count}``.
    """
    nothing = {"added": [], "skipped": None, "remaining": 0}
    limit = BATCH_STEP_LIMIT if limit is None else limit
    mains = sorted(row["account"] for row in db.q(
        "select account from effective_main_accounts where case_id=?", [case_id]))
    if len(mains) < 2:
        return nothing
    named = sorted(set(accounts) & set(mains))
    considered = _fold_mates(case_id, [row["id"] for row in db.q(
        """select id from flows where case_id=? and batch_id=? union select id from effective_flows
           where case_id=? and (payer_account in (select unnest(?::varchar[])) or payee_account in (select unnest(?::varchar[])))""",
        [case_id, batch_id, case_id, named, named])])
    if not considered:
        return nothing
    related = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows f
        where f.case_id=? and f.id in (select unnest(?::bigint[])) and f.payee_account in (select unnest(?::varchar[]))
          and f.payer_account is distinct from f.payee_account""", [case_id, sorted(considered), mains])]
    credits = {int(row["id"]): row for row in related
               if row["self_account"] == row["payee_account"] or not row["self_account"]}
    # A payment between main accounts, in whichever ledger it is read: the step
    # that may carry it starts at the payer's last inflow before it.
    credits.update(_last_inflows(case_id, [row for row in related if row["payer_account"] in mains]))
    possible = _possible_steps(case_id, credits, mains)
    registered = {row["anchor_id"] for row in db.q(
        "select anchor_id from trace_requests where case_id=? and canvas_id=0 and direction='target'", [case_id])}
    # Content order, never import IDs: every step is decided on its own anyway.
    ordered = sorted((row for key, row in credits.items() if key in possible and key not in registered), key=lambda row: (
        str(row["trade_time"]), str(row["amount"]), row["payer_account"] or "", row["payee_account"] or "",
        row.get("trade_no") or "", int(row["id"])))
    if owe and len(ordered) > limit:
        # Owed, never dropped: the refresh completes it in chunks (High 1).
        _owe(case_id, batch_id, import_id, accounts)
        return {"added": [], "skipped": len(ordered), "remaining": len(ordered)}
    chunk = ordered[:limit]
    removed = _removed(case_id, 0)
    main_set = set(mains)
    decisions = [_auto_decision(case_id, decide(case_id, credit["payee_account"], credit, "target"), main_set, removed)
                 for credit in chunk]
    decisions = adopt(case_id, decisions, [credit["id"] for credit in chunk])
    added = set()
    for credit, decision in zip(chunk, decisions):
        requested(case_id, 0, credit["id"], "target", decision, origin="auto")
        added.update(_draw_auto(case_id, 0, credit, decision, removed))
        if _barred(decision):
            record(case_id, 0, credit["id"], "target", decision)
    if added:
        reconsider(case_id, 0, added)
    return {"added": sorted(added), "skipped": None, "remaining": len(ordered) - len(chunk)}


# Drawing owed by a change that is no import (a withdrawal, a main account marked or unmarked):
# it names accounts only, never a batch, so that a package carries it (High of the review of d1151cd).
ACCOUNTS_ONLY = 0


def _owe(case_id, batch_id, import_id, accounts):
    """Keep drawing owed for a batch (or ACCOUNTS_ONLY), adding to what is owed already."""
    before = db.q("select accounts from trace_unfinished where case_id=? and batch_id=?", [case_id, int(batch_id)])
    named = set(filter(None, accounts)) | {account for row in before for account in json.loads(row["accounts"])}
    db.x("insert or replace into trace_unfinished(case_id,batch_id,import_id,accounts) values (?,?,?,?)",
         [case_id, int(batch_id), import_id, json.dumps(sorted(named))])


def mains_changed(case_id, accounts):
    """Main accounts were marked or unmarked: register and decide again as an import does (Mid of the
    review of d1151cd). The automatic steps are decided again, those of an account no longer main or
    paid to one are taken off; the marked accounts' steps are registered. Past the limit, the whole
    case waits for the background refresh. Returns how many automatic steps it took off."""
    accounts = sorted(set(filter(None, accounts)))
    if not accounts:
        return 0
    steps = db.q("""select r.canvas_id,r.anchor_id,r.direction,a.payee_account account from trace_requests r
        join effective_flows a on a.case_id=r.case_id and a.id=r.anchor_id where r.case_id=? and r.origin='auto'""", [case_id])
    if len(steps) > BATCH_STEP_LIMIT:
        mark_stale(case_id)
        _owe(case_id, ACCOUNTS_ONLY, None, accounts)
        refresh_later(case_id)
        return 0
    withdrawn = rederive(case_id, {row["account"] for row in steps},
                         only={(row["canvas_id"], row["anchor_id"], row["direction"]) for row in steps}) if steps else 0
    if between_mains(case_id, ACCOUNTS_ONLY, accounts, owe=True)["skipped"] is not None:
        refresh_later(case_id)
    return withdrawn


def _removed(case_id, canvas_id):
    return {row["flow_id"] for row in db.q(
        "select flow_id from untracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}


def _barred(decision):
    """Evidence against drawing an automatic step stays visible on a tracked anchor."""
    return decision["status"] == "pending" and (
        decision.get("_unposted") or decision.get("note") == ledger_navigation.OTHER_LEDGER
        or decision.get("_disputed_order") or decision.get("_currency_break")
        or decision["rule"] == "direction_contradicted")


def _auto_decision(case_id, decision, mains, removed):
    """What an automatic step draws: its proven destinations when all are paid to main accounts,
    less those the user removed (its inflow stays, as when the user removes one after it was drawn);
    the import and the re-decision read it alike (High 1)."""
    if decision["status"] != "proven":
        return decision
    if not all(row["payee_account"] in mains for row in decision["rows"]):
        return {**decision, "status": "none", "rule": "destination_not_main", "rows": []}
    return {**decision, "rows": [row for row in decision["rows"] if not _fold_mates(case_id, [row["id"]]) & removed]}


def _draw_auto(case_id, canvas_id, anchor, decision, removed):
    """Draw an automatic step's records and its inflow, less what the user removed."""
    if decision["status"] not in ("proven", "judged"):
        return set()
    draw = [int(row["id"]) for row in [*decision["rows"], anchor] if not _fold_mates(case_id, [row["id"]]) & removed]
    found = {row["id"] for row in db.q(f"""select f.id from effective_visible_flows f where f.case_id=?
        and f.id in (select unnest(?::bigint[])) and {counterparty.SQL_DRAWABLE}""", [case_id, draw])}
    db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
            select ?,unnest(?::bigint[]),?""", [case_id, sorted(found), canvas_id])
    return found


def _last_inflows(case_id, payments):
    """For each payment, its payer's own-ledger inflows of the latest time before (or at) it, by ID."""
    from bisect import bisect_right
    from collections import defaultdict
    from app import transaction_time
    by_payer = defaultdict(list)
    for row in payments:
        by_payer[row["payer_account"]].append(row)
    found = {}
    for account, rows in by_payer.items():
        inflows = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time
            from effective_flows f where case_id=? and (self_account=? or coalesce(self_account,'')='') and payee_account=?
              and payer_account is distinct from payee_account and trade_time is not null""", [case_id, account, account])]
        inflows = [row for row in inflows if transaction_time.clock(row) is not None]
        inflows.sort(key=lambda row: (transaction_time.clock(row), int(row["id"])))
        clocks = [transaction_time.clock(row) for row in inflows]
        for payment in rows:
            at = transaction_time.clock(payment)
            position = bisect_right(clocks, at) if at is not None else 0
            if position:
                latest = clocks[position - 1]
                found.update((int(row["id"]), row) for row, clock in zip(inflows, clocks)
                             if clock == latest and int(row["id"]) != int(payment["id"]))
    return found


def _possible_steps(case_id, credits, mains):
    """The inflows that could start a step between main accounts (M3, Mid 2 of the review of 88545dc).

    An inflow can when its account pays another main account in its currency
    within the destination rule's own window: before its next inflow of that
    currency arrives. One whose window holds no such payment is not
    registered; a withdrawal that empties the inflows between registers it
    then (``forget_flows``). Records of one time are not ordered here: an outflow at
    the inflow's time counts, an inflow at it does not close the search."""
    from bisect import bisect_left
    from collections import defaultdict
    from app import transaction_time
    by_account = defaultdict(list)
    for key, row in credits.items():
        by_account[row["payee_account"]].append((key, row))
    found = set()
    for account, items in by_account.items():
        ledger = ledger_navigation._query("""select f.id,f.payer_account,f.currency,f.trade_time_utc,cast(trade_time as varchar) _clock
            from effective_flows f where case_id=? and (self_account=? or coalesce(self_account,'')='')
              and (payee_account=? or payer_account=? and payee_account in (select unnest(?::varchar[])) and payee_account<>?)
              and payer_account is distinct from payee_account and trade_time is not null
            order by trade_time,id""", [case_id, account, account, account, mains, account])
        events = [(transaction_time.clock({**row, "trade_time": row["_clock"]}), row["payer_account"] == account, row["id"],
                   row["currency"]) for row in ledger]
        clocks = [event[0] for event in events]
        for key, credit in items:
            at = transaction_time.clock(credit)
            if at is None:
                continue
            # Only records of the credit's currency bear on its step (L1).
            for clock, outflow, flow_id, currency in events[bisect_left(clocks, at):]:
                if flow_id == key or currency != credit.get("currency"):
                    continue
                if outflow:
                    found.add(key)
                    break
                if clock > at:
                    break
    return found


def rejudge(case_id, anchors):
    """Decide again the dots of ``(canvas, anchor, direction)``.

    Nothing is drawn: the anchor keeps its dot while its step stays
    undecided, with the reason the rule gives now (shown while the anchor is
    on its canvas), and with the records its review showed still among its
    candidates."""
    for canvas_id, anchor_id, direction in sorted(set(anchors)):
        before = db.q("select candidate_ids from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
                      [case_id, canvas_id, anchor_id, direction])
        db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
             [case_id, canvas_id, anchor_id, direction])
        rows = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows f
            where f.case_id=? and f.id=?""", [case_id, anchor_id])]
        if not rows:
            continue
        shown = db.q("""select id from effective_flows where case_id=? and id in (select unnest(?::bigint[]))""",
                     [case_id, sorted({int(item) for row in before for item in json.loads(row["candidate_ids"])})])
        anchor = rows[0]
        account = anchor["payer_account" if direction == "source" else "payee_account"]
        if not account or not db.q("select 1 from effective_main_accounts where case_id=? and account=?", [case_id, account]):
            continue
        decision = decide(case_id, account, anchor, direction)
        if decision["status"] == "pending":
            record(case_id, canvas_id, anchor_id, direction, decision, shown)


def requested(case_id, canvas_id, anchor_id, direction, decision, origin="user"):
    """A traced step, kept with the records its decision drew, so that a ledger change decides it again (M1).

    The records the decision draws that were not already on the canvas by the
    user's hand are its own (``drawn_ids``). When it no longer draws one of
    them, that record leaves the canvas, unless another traced step on the
    canvas draws it or it is the anchor of one: the canvas is the current
    decisions plus what the user did, whatever the order of events (Mid 2).
    A step of the automatic tracing between main accounts (``origin`` 'auto',
    High 2 of the re-review) drew its inflow too, and takes it back with the
    rest; a step the user traced stays the user's. An automatic step that
    drew and no longer does because its decision changed keeps why
    (``withdrawn``, Mid 2 of the review of 2a9c0a7): returns True then. Call
    it before drawing the decision's records."""
    before = db.q("""select drawn_ids,origin,withdrawn from trace_requests where case_id=? and canvas_id=? and anchor_id=?
        and direction=?""", [case_id, canvas_id, int(anchor_id), direction])
    old = set(json.loads(before[0]["drawn_ids"])) if before else set()
    origin = "user" if origin == "user" or before and before[0]["origin"] == "user" else "auto"
    tracked = {row["flow_id"] for row in db.q(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}
    rows = {int(row["id"]) for row in decision["rows"]} if decision["status"] in ("proven", "judged") else set()
    if origin == "auto" and decision["status"] in ("proven", "judged"):
        rows.add(int(anchor_id))
    drawn = {flow for flow in rows if flow not in tracked or flow in old}
    others = db.q("""select anchor_id,drawn_ids,origin from trace_requests where case_id=? and canvas_id=?
        and not (anchor_id=? and direction=?)""", [case_id, canvas_id, int(anchor_id), direction])
    keep = ({int(anchor_id)} if origin == "user" else set()) | {
        row["anchor_id"] for row in others if row["origin"] == "user"} | {
        flow for row in others for flow in json.loads(row["drawn_ids"])}
    retract = sorted(old - drawn - keep)
    if retract:
        db.x("delete from tracked_flows where case_id=? and canvas_id=? and flow_id in (select unnest(?::bigint[]))",
             [case_id, canvas_id, retract])
    withdrew = origin == "auto" and bool(old) and not drawn and decision["status"] not in ("proven", "judged")
    withdrawn = (decision.get("rule") or decision["status"]) if withdrew else \
        before[0]["withdrawn"] if before and not drawn else None
    route = decision.get("_route")
    db.x("""insert or replace into trace_requests(case_id,canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn,route_receipt_json)
            values (?,?,?,?,?,?,?,?)""",
         [case_id, canvas_id, int(anchor_id), direction, json.dumps(sorted(drawn)), origin, withdrawn,
          json.dumps(route, ensure_ascii=False) if route else None])
    _current(case_id)
    return withdrew


def _current(case_id):
    """A case whose tracing state is being decided by this rule carries its version."""
    db.x("insert or ignore into trace_status(case_id,policy,stale) values (?,?,false)", [case_id, TRACE_POLICY])


def needs_refresh(case_id):
    """Whether the case's traced steps and dots wait for a re-decision (another rule, or one that failed)."""
    if db.q("select 1 from trace_unfinished where case_id=? limit 1", [case_id]):
        return True
    row = db.q("select policy,stale from trace_status where case_id=?", [case_id])
    if row:
        return bool(row[0]["stale"]) or row[0]["policy"] != TRACE_POLICY
    return bool(db.q("""select 1 from trace_requests where case_id=? union all select 1 from trace_pending where case_id=?
        limit 1""", [case_id, case_id]))


def mark_stale(case_id, batch_id=None, import_id=None, accounts=()):
    """A re-decision failed: keep that, so that it is done on the next start or opening.

    With ``batch_id``, the import's drawing between main accounts did not
    complete either: it is kept to be completed then, as the import would have."""
    db.x("""insert into trace_status(case_id,policy,stale) values (?,'',true)
            on conflict (case_id) do update set stale=true,updated_at=now()""", [case_id])
    if batch_id is not None:
        db.x("insert or replace into trace_unfinished(case_id,batch_id,import_id,accounts) values (?,?,?,?)",
             [case_id, int(batch_id), import_id, json.dumps(sorted(set(filter(None, accounts))))])


# A refresh commits this many steps at a time and lets other writers in between (Mid 1 of the review of 2a9c0a7).
REFRESH_CHUNK = 5
# A refresh whose case changes under it starts over at most this often; then it waits for the next opening.
REFRESH_ATTEMPTS = 3
# How long an asked-for refresh waits for one under way before it answers that the case still waits.
REFRESH_WAIT = 20


def _owed_drawing(case_id):
    """Complete one chunk of the drawing an import owes, in import order; False when nothing is owed."""
    rows = db.q("select batch_id,accounts from trace_unfinished where case_id=? order by batch_id limit 1", [case_id])
    if not rows:
        return False
    traced = between_mains(case_id, rows[0]["batch_id"], json.loads(rows[0]["accounts"]), limit=REFRESH_CHUNK)
    if not traced["remaining"]:
        db.x("delete from trace_unfinished where case_id=? and batch_id=?", [case_id, rows[0]["batch_id"]])
    return True


def _epoch(case_id):
    """What a refresh decided against: the ledger, the main accounts and the tracing state's own marks."""
    return json.dumps([
        [row["revision"] for row in db.q("select revision from analysis_state where case_id=?", [case_id])],
        [row["account"] for row in db.q("select account from effective_main_accounts where case_id=? order by account",
                                        [case_id])],
        [[row["policy"], row["stale"], row["marked"]] for row in db.q(
            "select policy,stale,cast(updated_at as varchar) marked from trace_status where case_id=?", [case_id])],
        [row["batch_id"] for row in db.q("select batch_id from trace_unfinished where case_id=? order by batch_id",
                                         [case_id])]], default=str)


def _decided_by_another(case_id):
    row = db.q("select policy,stale from trace_status where case_id=?", [case_id])
    return bool(row[0]["stale"]) or row[0]["policy"] != TRACE_POLICY if row else bool(db.q(
        "select 1 from trace_requests where case_id=? union all select 1 from trace_pending where case_id=? limit 1",
        [case_id, case_id]))


# Automatically drawn steps a refresh (in the background or asked for) took off the canvas,
# said once by the next answer of POST /api/track/refresh (Mid 1 of the review of 88545dc).
_unreported = {}


def take_withdrawn(case_id):
    with _refresh_guard:
        return _unreported.pop(int(case_id), 0)


def _withdrew(case_id, count):
    if count:
        with _refresh_guard:
            _unreported[int(case_id)] = _unreported.get(int(case_id), 0) + count


def _exists(case_id):
    return bool(db.q("select 1 from cases where id=?", [case_id]))


_refresh_locks = {}
_refresh_guard = __import__("threading").Lock()


def _case_lock(case_id):
    with _refresh_guard:
        return _refresh_locks.setdefault(int(case_id), __import__("threading").Lock())


def refresh_later(case_id):
    """Start the refresh of the case in the background, now (after an import owed its drawing)."""
    import threading

    def run():
        from app import diagnostics
        try:
            refresh(case_id)
        except Exception as error:
            diagnostics.record("trace_refresh_failed", error=error, case_id=case_id)
    threading.Thread(target=run, name=f"trace-refresh-{case_id}", daemon=True).start()


def refresh(case_id, wait=None):
    """One refresh of the case at a time: a caller waits for one under way, then finds the case current.

    With ``wait`` (seconds), a caller gives up waiting after that and finds the case still waiting (Low 2)."""
    lock = _case_lock(case_id)
    if not lock.acquire(timeout=-1 if wait is None else wait):
        return False
    try:
        return _refresh(case_id)
    finally:
        lock.release()


def _refresh(case_id):
    """Complete owed drawing and decide every dot and traced step of the case again under this rule.

    Each chunk of REFRESH_CHUNK steps is its own transaction, so imports and
    edits are not held up for the whole pass. When the case changes between
    chunks (``_epoch``) the pass starts over, since the steps already decided
    may read the change; it gives up after REFRESH_ATTEMPTS and the case
    keeps waiting. Interrupted, the case keeps waiting too, and the next
    refresh does it all again: the result is that of one complete pass.
    Returns whether the case is current. Call it outside a transaction."""
    from app import account_identity

    def waiting_for_ledger():
        # Ownership survives a temporary split so a legitimate rejoin
        # cannot produce a withdrawal. Recheck on every change of epoch.
        return account_identity.unread(case_id) and (needs_refresh(case_id) or suspended_auto(case_id))

    # Each transaction first sees that the case is still there: a deleted case stops the pass (Low 1).
    while True:
        with db.transaction():
            if not _exists(case_id) or waiting_for_ledger():
                return False
            if not _owed_drawing(case_id):
                break
    for _ in range(REFRESH_ATTEMPTS):
        with db.transaction():
            if not _exists(case_id) or waiting_for_ledger():
                return False
            if not _decided_by_another(case_id):
                return not needs_refresh(case_id)
            # Waiting is written down first: a chunk never makes a half-decided case look current.
            db.x("insert or ignore into trace_status(case_id,policy,stale) values (?,'',true)", [case_id])
            epoch = _epoch(case_id)
            dots = sorted({(row["canvas_id"], row["anchor_id"], row["direction"]) for row in db.q(
                "select canvas_id,anchor_id,direction from trace_pending where case_id=?", [case_id])})
            steps = sorted({(row["canvas_id"], row["anchor_id"], row["direction"], row["account"]) for row in db.q(
                """select r.canvas_id,r.anchor_id,r.direction,case when r.direction='target' then a.payee_account
                   else a.payer_account end account from trace_requests r
                   join effective_flows a on a.case_id=r.case_id and a.id=r.anchor_id where r.case_id=?""", [case_id])},
                key=lambda step: step[:3])
        work = [("dot", dots[index:index + REFRESH_CHUNK]) for index in range(0, len(dots), REFRESH_CHUNK)] + \
               [("step", steps[index:index + REFRESH_CHUNK]) for index in range(0, len(steps), REFRESH_CHUNK)]
        changed = False
        for kind, chunk in work:
            withdrawn = 0
            with db.transaction():
                if not _exists(case_id):
                    return False
                if _epoch(case_id) != epoch:
                    changed = True
                    break
                if kind == "dot":
                    rejudge(case_id, chunk)
                else:
                    withdrawn = rederive(case_id, {step[3] for step in chunk}, only={step[:3] for step in chunk})
                epoch = _epoch(case_id)
            # A rollback must not leave a notification behind.
            _withdrew(case_id, withdrawn)
        if changed:
            continue
        with db.transaction():
            if not _exists(case_id):
                return False
            if _epoch(case_id) == epoch:
                db.x("insert or replace into trace_status(case_id,policy,stale) values (?,?,false)",
                     [case_id, TRACE_POLICY])
                return not needs_refresh(case_id)
    return False


def refresh_all():
    """On start: every case whose tracing state waits is decided again, chunk by chunk (``refresh``)."""
    from app import diagnostics
    waiting = db.q("""select id from cases c where exists(select 1 from trace_unfinished u where u.case_id=c.id)
        or exists(select 1 from trace_status s where s.case_id=c.id and (s.stale or s.policy<>?))
        or not exists(select 1 from trace_status s where s.case_id=c.id)
           and (exists(select 1 from trace_requests r where r.case_id=c.id)
                or exists(select 1 from trace_pending p where p.case_id=c.id)) order by id""", [TRACE_POLICY])
    for row in waiting:
        try:
            refresh(row["id"])
        except Exception as error:
            diagnostics.record("trace_refresh_failed", error=error, case_id=row["id"])


def traced_steps(case_id, canvas_id, anchor_id):
    """The current answer of each step the user traced from this anchor on this canvas, read only.

    A step with nothing to decide (no record of either kind past the anchor)
    shows no dot; its basis is named so that it never reads as decided. An
    automatic step says so (``origin``), and one taken off the canvas since
    keeps why (``withdrawn``, Mid 2 of the review of 2a9c0a7)."""
    requests = {row["direction"]: row for row in db.q(
        """select t.direction,t.origin,t.withdrawn,p.reason pending_reason,p.candidate_ids from trace_requests t
           left join trace_pending p using(case_id,canvas_id,anchor_id,direction)
           where t.case_id=? and t.canvas_id=? and t.anchor_id=? order by t.direction""",
        [case_id, canvas_id, int(anchor_id)])}
    directions = sorted(requests)
    rows = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows f
        where f.case_id=? and f.id=?""", [case_id, int(anchor_id)])] if directions else []
    if not rows:
        return []
    mains = {row["account"] for row in db.q("select account from effective_main_accounts where case_id=?", [case_id])}
    judgments = _judgments(case_id, [anchor_id])
    found = []
    for direction in directions:
        account = rows[0]["payer_account" if direction == "source" else "payee_account"]
        if account not in mains:
            continue
        judgment = judgments.get((int(anchor_id), direction))
        if direction == "target" and not judgment and (receipt := route_receipt(case_id, canvas_id, anchor_id)):
            forced = receipt["result"] == "destination"
            found.append({"direction": direction, "status": "proven" if forced else "pending",
                          "rule": "verified_balance_route" if forced else receipt["pending_reason"],
                          **({"route_actor": "rule"} if receipt.get("actor") == "rule" else {}),
                          "route_result": receipt["result"], "row_ids": receipt["row_ids"], "proof": receipt["proof"]})
            continue
        decision = ({"status": "judged", "rule": "user_judgment"} if judgment and judgment["state"] == "active"
                    else {"status": "pending", "rule": JUDGMENT_GONE} if judgment
                    else {"status": "pending", "rule": requests[direction]["pending_reason"]}
                    if requests[direction]["pending_reason"]
                    else ledger_navigation.proven(case_id, account, rows[0], direction))
        step = {"direction": direction, "status": decision["status"], "rule": decision["rule"]}
        if (direction == "target" and not judgment and decision["status"] == "pending"
                and requests[direction]["origin"] == "user"):
            from .decisions import trace_route
            posting = ledger_navigation.trace_anchor(case_id, account, rows[0], direction)
            if bounds := trace_route.conditional_range(case_id, int(posting["id"]), decision["rule"]):
                step.update(conditional_range=True, row_ids=bounds["row_ids"], proof=bounds["proof"])
        if decision["rule"] == "original_refuted":
            from . import trace_review
            candidates = json.loads(requests[direction]["candidate_ids"] or "[]")
            receipts = trace_review._stored(case_id, candidates)
            step["row_ids"] = [str(key) for key, receipt in receipts.items()
                               if receipt["evidence_status"] == "refuted" and receipt.get("anchor_id") == str(anchor_id)]
        if decision["status"] == "none":
            if decision["rule"] == "retained_until":
                step.update(basis="retained_until", until=decision["until"])
            else:
                step["basis"] = "no_record_before" if direction == "source" else "no_record_after"
        if decision["status"] == "proven":
            # Its grade (余额可证 / 等额对应), read here and never stored: it changes no decision (T-A, I3).
            step["row_ids"] = [str(row["id"]) for row in decision["rows"]]
            step["proof"] = ledger_navigation.proof(case_id, account, rows[0], decision, direction)
        if requests[direction]["origin"] == "auto":
            step["origin"] = "auto"
            if requests[direction]["withdrawn"]:
                step["withdrawn"] = requests[direction]["withdrawn"]
        found.append(step)
    return found


def affirmed(case_id, canvas_id, flow_ids):
    """The user put these records on the canvas by hand: no traced step takes them off again (Mid 2)."""
    added = set(map(int, flow_ids))
    if not added:
        return
    for row in db.q("select anchor_id,direction,drawn_ids from trace_requests where case_id=? and canvas_id=?",
                    [case_id, canvas_id]):
        drawn = set(json.loads(row["drawn_ids"]))
        if drawn & added:
            db.x("update trace_requests set drawn_ids=? where case_id=? and canvas_id=? and anchor_id=? and direction=?",
                 [json.dumps(sorted(drawn - added)), case_id, canvas_id, row["anchor_id"], row["direction"]])


# Re-decide only the traced steps a ledger change can reach (L5 of the re-review).
# The full pass stays for comparison in the regressions.
NARROW = True


def _mentioned_books(case_id, numbers):
    """Match original cells to the same effective main accounts as the proof, one hop only."""
    keys = {account_keys.competition_key(value) for value in numbers}
    mains = [row["account"] for row in db.q_raw(
        "select account from effective_main_accounts where case_id=?", [case_id])]
    return {book for book, values in ledger_navigation.ledger_numbers(case_id, mains).items()
            if keys.intersection(map(account_keys.competition_key, values))}


def _changed_records(case_id, where, params):
    """The accounts and times of records an import added or a withdrawal is about to remove."""
    from app import transaction_time
    rows = db.q(f"""select id,self_account,payer_account,payee_account,trade_time_utc,cast(trade_time as varchar) trade_time
        from effective_flows where case_id=? and {where}""", [case_id, *params])
    links = ledger_navigation.competing_accounts(case_id)
    cards = ledger_navigation.posted_cards(case_id, (row["id"] for row in rows)) if rows else {}
    changed = []
    # A late claim can change the relevance of earlier records. The
    # original account spelling may differ from the request's ledger.
    recheck = {number for values in cards.values() for number in values}
    if recheck:
        recheck.update(_mentioned_books(case_id, recheck))
    for row in rows:
        accounts = {row["payer_account"], row["payee_account"]} - {None, ""}
        possible = {other for account in accounts for other in links.get(account, ())}
        if int(row["id"]) in cards and row["self_account"]:
            recheck.add(row["self_account"])
        changed.append({"accounts": accounts | possible, "clock": transaction_time.clock(row),
                        "own": row["self_account"], "zoned": row["trade_time_utc"] is not None})
    if recheck:
        changed.append({"accounts": recheck, "clock": None, "own": None, "zoned": False})
    return changed


def support_changed(case_id, batch_id):
    """An additional print can prove or contradict the order of old postings.

    A duplicate is owned by another batch. On withdrawal that is also true
    for the first print once ownership has moved to a surviving source.
    Read these links before they are removed, while both ends still exist.
    """
    if not db.q_raw("select 1 from trace_requests where case_id=? limit 1", [case_id]):
        return
    linked = db.q_raw("""select distinct s.flow_id from import_source_operations o
        join flow_sources s using(case_id,source_id)
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where o.case_id=? and o.batch_id=? and (f.batch_id is distinct from o.batch_id or s.disposition='duplicate')""",
        [case_id, batch_id])
    if not linked:
        return
    ids = _fold_mates(case_id, (row["flow_id"] for row in linked))
    changed = _changed_records(case_id, "id in (select unnest(?::bigint[]))", [sorted(ids)])
    # The changed row can order other legs of the same book outside its
    # own time window. Include the accounts a card or spelling can name.
    _remember_changes(case_id, {account for item in changed for account in item["accounts"]})


def mirrors_changed(case_id, flow_ids):
    """A third book can unpair two old rows without touching the traced account.

    An import commits before tracing, whereas a withdrawal must first retire
    its requests and judgments. Persist the need to refresh with the fold.
    On the same writer, keep just the affected accounts for the normal pass.
    A restart or failed pass leaves the durable full refresh in force.
    """
    if not db.q_raw("select 1 from trace_requests where case_id=? limit 1", [case_id]):
        return
    # Inspect both endpoints, including any same-side copies. The opposite
    # posting may be days away from the window, so a clock cut is unsafe.
    accounts = db.q_raw(f"""with affected as (
            select unnest([payer_account, payee_account]) as account from {db.case_flows(case_id)}
            where case_id=? and id in (select unnest(?::bigint[])))
        select distinct account from affected where account is not null and account<>''""",
        [case_id, sorted(_fold_mates(case_id, flow_ids))])
    _remember_changes(case_id, {row["account"] for row in accounts})


def _remember_changes(case_id, accounts):
    if not accounts:
        return
    # One commit may change both mirror classes and the printed order of
    # unrelated rows. Only combine hints created by this very transaction.
    if db.q_raw("select 1 from duckdb_tables() where temporary and table_name='trace_mirror_changes'"):
        if db.q_raw("""select 1 from trace_mirror_changes join trace_status using(case_id,updated_at)
                where case_id=? and stale and updated_at=now() limit 1""", [case_id]):
            db.x("""insert into trace_mirror_changes
                select case_id,updated_at,was_current,unnest(?::varchar[]) from (
                    select * from trace_mirror_changes where case_id=? limit 1)""", [sorted(accounts), case_id])
            return
    # Never clear a pre-existing refresh request or a different policy.
    current = not _decided_by_another(case_id)
    mark_stale(case_id)
    db.x("""create or replace temp table trace_mirror_changes as
        select case_id,updated_at,? as was_current,unnest(?::varchar[]) as account
        from trace_status where case_id=?""", [current, sorted(accounts), case_id])


def take_mirror_changes(case_id):
    """Consume the writer's hint in the transaction that redecides the steps."""
    if not db.q_raw("select 1 from duckdb_tables() where temporary and table_name='trace_mirror_changes'"):
        return set()
    changes = db.q_raw("""select account,was_current from trace_mirror_changes
        join trace_status using(case_id,updated_at) where case_id=? and stale""", [case_id])
    if not changes:
        return set()
    # A ledger split can retire steps later in this same transaction.
    # Its timestamp then equals the earlier mirror hint's timestamp. The
    # hint must not clear the pending refresh or settle suspended ownership.
    from app import account_identity
    if changes[0]["was_current"] and not account_identity.unread(case_id):
        db.x("update trace_status set stale=false where case_id=? and policy=?", [case_id, TRACE_POLICY])
    db.x("drop table trace_mirror_changes")
    return {row["account"] for row in changes}


def changed_records(case_id, batch_id):
    """Include every support even when another batch owns the observation.
    Read before the links disappear, including an already deactivated batch.
    """
    return _changed_records(case_id, """(batch_id=? or id in (
        select fs.flow_id from flow_sources fs
        join import_source_operations op using(case_id,source_id)
        where fs.case_id=? and op.batch_id=?))""", [batch_id, case_id, batch_id])


def _reachable(case_id, requests, changed, gone):
    """The traced steps a change can reach (L5, Mid 1 ruling A).

    A step's decision reads its window (the records of the other kind from
    the anchor to the next record of its kind, or the nearest PROOF_WINDOW + 1
    without one) and the reverse-uniqueness range (to the nearest record of
    the other kind certainly beyond the anchor), on the account's own ledger,
    in whole days. Only a changed record of the account inside that, a drawn
    or judged record that is gone, or a record with no time, can change it."""
    from bisect import bisect_left, bisect_right
    from datetime import datetime, time, timedelta
    from app import transaction_time
    judged = {(row["anchor_id"], row["direction"]) for row in db.q(
        "select anchor_id,direction from trace_judgments where case_id=? and chosen_id in (select unnest(?::bigint[]))",
        [case_id, sorted(gone)])} if gone else set()
    reading = ledger_navigation.PROOF_WINDOW + 1
    ledgers, found = {}, []

    def start(clock):
        return datetime.combine(clock.date(), time.min)

    def end(clock):
        return start(clock) + timedelta(days=1)

    for request, anchor, account in requests:
        if gone & set(json.loads(request["drawn_ids"])) or (request["anchor_id"], request["direction"]) in judged:
            found.append((request, anchor, account))
            continue
        relevant = [item for item in changed if account in item["accounts"]]
        if not relevant:
            continue
        if any(item["clock"] is None for item in relevant):
            found.append((request, anchor, account))
            continue
        posting = ledger_navigation.trace_anchor(case_id, account, anchor, request["direction"])
        at = transaction_time.clock(posting)
        if at is None:
            found.append((request, anchor, account))
            continue
        key = (account, anchor.get("currency") or "")
        if key not in ledgers:
            rows = db.q("""select id,payer_account,trade_time_utc,cast(trade_time as varchar) trade_time from effective_flows
                where case_id=? and (self_account=? or coalesce(self_account,'')='') and (payer_account=? or payee_account=?)
                  and payer_account is distinct from payee_account and currency=? and trade_time is not null""",
                        [case_id, account, account, account, key[1]])
            dated = ledger_navigation._dated(case_id, rows)
            sides = {}
            for kind in ("out", "in"):
                chosen = sorted(((transaction_time.clock(row), int(row["id"]) in dated) for row in rows
                                 if (row["payer_account"] == account) == (kind == "out")), key=lambda item: item[0])
                sides[kind] = (chosen, [clock for clock, _ in chosen])
            ledgers[key] = sides
        sides = ledgers[key]
        anchor_dated = bool(ledger_navigation._dated(case_id, [posting]))
        outs, out_clocks = sides["out"]
        ins, in_clocks = sides["in"]

        def certain_next(items, clocks):
            index = bisect_right(clocks, at)
            if index < len(items) and items[index][0].date() == at.date() and (anchor_dated or items[index][1]):
                index = bisect_left(clocks, end(at))
            return items[index][0] if index < len(items) else None

        def certain_previous(items, clocks):
            index = bisect_left(clocks, at) - 1
            if index >= 0 and items[index][0].date() == at.date() and (anchor_dated or items[index][1]):
                index = bisect_left(clocks, start(at)) - 1
            return items[index][0] if index >= 0 else None
        nxt, prv = certain_next(ins, in_clocks), certain_previous(outs, out_clocks)
        if request["direction"] == "target":
            low = start(prv) if prv else None
            if nxt is not None:
                high = end(nxt)
                # An empty window reads whether anything of the other kind follows at all (Mid 2):
                # up to the day of the first one, or without end when there is none (Low 2).
                first = bisect_right(out_clocks, at)
                if bisect_right(out_clocks, high) - first == 0:
                    high = end(out_clocks[first]) if first < len(out_clocks) else None
                if (posting.get("balance") is not None and first < len(out_clocks)
                        and out_clocks[first] > nxt):
                    # Retention also depends on the first posting past the debit.
                    cutoff = out_clocks[first]
                    witnesses = [clocks[i] for clocks in (in_clocks, out_clocks)
                                 if (i := bisect_right(clocks, cutoff)) < len(clocks)]
                    high = end(min(witnesses)) if witnesses else None
            else:
                index = bisect_left(out_clocks, at) + reading - 1
                high = end(out_clocks[index]) if index < len(out_clocks) else None
        else:
            high = end(nxt) if nxt else None
            if prv is not None:
                low = start(prv)
                last = bisect_left(in_clocks, at)
                if last - bisect_left(in_clocks, low) == 0:
                    low = start(in_clocks[last - 1]) if last else None
            else:
                index = bisect_right(in_clocks, at) - reading
                low = start(in_clocks[index]) if index >= 0 else None
        low = None if low is None else min(low, start(at))
        high = None if high is None else max(high, end(at))

        # Include the adjacent day for another book or time basis. Even
        # a date-only entry can overlap midnight with clock skew or a zone
        # offset. The decision checks the exact span.
        earlier = ledger_navigation._shift(low, -timedelta(days=1)) if low else None
        later = ledger_navigation._shift(high, timedelta(days=1)) if high else None

        def reaches(item):
            shared = (item["own"] == account == posting.get("self_account")
                      and item["zoned"] == (posting.get("trade_time_utc") is not None))
            left, right = (low, high) if shared else (earlier, later)
            return (left is None or item["clock"] >= left) and (right is None or item["clock"] < right)

        if any(reaches(item) for item in relevant):
            found.append((request, anchor, account))
    return found


def rederive(case_id, accounts, gone=(), changed=None, only=None):
    """Decide again the steps the user traced whose own ledger changed (M1).

    For each traced step on its canvas whose anchor's account is among
    ``accounts`` (and, with ``changed`` and NARROW, that a changed record can
    reach): a proven (or judged) step draws its records again, except those
    the user removed; an undecided one shows its dot; one whose drawn records
    were withdrawn (``gone``) and has nothing now shows a dot saying so
    (``destination_withdrawn``). The steps' proven records are checked
    against their originals in one pass. With ``only``, just those
    ``(canvas, anchor, direction)``. Returns how many automatic steps it
    took off the canvas (Mid 2 of the review of 2a9c0a7)."""
    accounts, gone = sorted(set(filter(None, accounts))), set(map(int, gone))
    if not accounts:
        return 0
    requests = db.q("""select r.canvas_id,r.anchor_id,r.direction,r.drawn_ids,r.origin from trace_requests r
        join effective_flows a on a.case_id=r.case_id and a.id=r.anchor_id
        where r.case_id=? and case when r.direction='target' then a.payee_account else a.payer_account end
              in (select unnest(?::varchar[])) order by r.canvas_id,r.anchor_id,r.direction""", [case_id, accounts])
    # The anchors, read at once; a step the user traced counts while its anchor is
    # on its canvas, an automatic one always. Only main accounts' steps are decided.
    anchors = {row["id"]: _anchor(row) for row in db.q("""select f.*,cast(f.trade_time as varchar) _precise_time
        from effective_flows f where f.case_id=? and f.id in (select anchor_id from trace_requests where case_id=?)""",
                                                       [case_id, case_id])}
    shown = {(row["canvas_id"], row["flow_id"]) for row in db.q("""select canvas_id,flow_id from tracked_flows
        where case_id=? and flow_id in (select anchor_id from trace_requests where case_id=?)""", [case_id, case_id])}
    mains = {row["account"] for row in db.q("select account from effective_main_accounts where case_id=?", [case_id])}
    steps = []
    for request in requests:
        anchor = anchors.get(request["anchor_id"])
        if anchor is None or request["origin"] != "auto" and (request["canvas_id"], request["anchor_id"]) not in shown:
            continue
        if only is not None and (request["canvas_id"], request["anchor_id"], request["direction"]) not in only:
            continue
        account = anchor["payer_account" if request["direction"] == "source" else "payee_account"]
        if account in mains or request["origin"] == "auto":
            steps.append((request, anchor, account))
    if NARROW and changed is not None:
        steps = _reachable(case_id, steps, changed, gone)
    if only is None and any(request["origin"] == "auto" for request, _, _ in steps):
        # A write can temporarily split a ledger before this very transaction
        # re-derives its steps. Leave the old ownership intact for refresh,
        # which waits for the comparison. Other steps settle in this write.
        from app import account_identity
        if needs_refresh(case_id) and account_identity.unread(case_id):
            waiting = _suspended_steps(case_id)
            steps = [(r, anchor, account) for r, anchor, account in steps
                     if (r["canvas_id"], r["anchor_id"], r["direction"]) not in waiting]
    removals = {}

    def removed_on(canvas_id):
        if canvas_id not in removals:
            removals[canvas_id] = _removed(case_id, canvas_id)
        return removals[canvas_id]
    # An automatic step draws what the import would have drawn (High 1 of the review of 2a9c0a7).
    # An automatic step whose account is no main account any more draws nothing.
    decisions = adopt(case_id, [{"status": "none", "rule": "not_main_account", "rows": [], "candidates": []}
                                if account not in mains else
                                _auto_decision(case_id, decide(case_id, account, anchor, request["direction"]), mains,
                                               removed_on(request["canvas_id"]))
                                if request["origin"] == "auto" else decide(case_id, account, anchor, request["direction"],
                                                                          canvas_id=request["canvas_id"])
                                for request, anchor, account in steps],
                      [request["anchor_id"] for request, _, _ in steps])
    withdrawn = 0
    for (request, anchor, account), decision in zip(steps, decisions):
        canvas_id, anchor_id, direction = request["canvas_id"], request["anchor_id"], request["direction"]
        automatic = request["origin"] == "auto"
        if decision["status"] == "none" and gone & set(json.loads(request["drawn_ids"])) and not automatic:
            decision = {"status": "pending", "rule": "destination_withdrawn", "rows": [], "candidates": []}
        elif automatic and decision["status"] == "none" and not decision.get("rule"):
            # Why an automatic step went is named, never the bare status (Mid 1 of the review of 88545dc).
            decision = {**decision, "rule": "destination_withdrawn" if gone & set(json.loads(request["drawn_ids"]))
                        else "no_record_before" if direction == "source" else "no_record_after"}
        # What it no longer draws leaves the canvas first (Mid 2); then what it draws is drawn.
        withdrawn += requested(case_id, canvas_id, anchor_id, direction, decision, origin=request["origin"])
        if automatic:
            _draw_auto(case_id, canvas_id, anchor, decision, removed_on(canvas_id))
        elif decision["status"] in ("proven", "judged"):
            removed = removed_on(canvas_id)
            draw = [int(row["id"]) for row in decision["rows"] if not _fold_mates(case_id, [row["id"]]) & removed]
            db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
                    select ?,f.id,? from effective_visible_flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))
                      and {counterparty.SQL_DRAWABLE}""", [case_id, canvas_id, case_id, draw])
        # An automatic step shows only what is proven: no dot when it is not (it is simply not drawn), unless
        # other records contradict it; its dot shows when its inflow is on the canvas.
        record(case_id, canvas_id, anchor_id, direction,
               {"status": "none", "rule": None, "rows": [], "candidates": []} if automatic and not _barred(decision)
               else decision)
    return withdrawn


def _statement_accounts(case_id, batch_id):
    """A balance veto can change the order of any posting in its closed segment."""
    from app import balance_chain

    # A registered description has one auxiliary row. Read just this batch's
    # descriptions, including an operation just withdrawn. The balance chain
    # checks the active statements, issuer and period when deciding again.
    notes = db.q_raw(f"""with descriptions as materialized (
            select r.details_json from import_records r join import_source_operations o
              on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and o.batch_id=? and r.disposition='auxiliary'
              and r.reason_code='auxiliary_table' and r.source_row=1)
        select json_extract_string(details_json,'$.{balance_chain.STATEMENT_FIELD}') statement_json
        from descriptions""", [case_id, batch_id])
    scopes = {(note["account"], note["currency"]) for row in notes if row["statement_json"]
              and (note := balance_chain.read_statement(row["statement_json"])) and note["meaning"] == "other"}
    if not scopes:
        return set()
    return _ledger_accounts(case_id, scopes)


def _ledger_accounts(case_id, scopes):
    """Resolve raw ledger digests, including when the request names the opposite observation."""
    from app import balance_chain
    units = {currency for _, currency in scopes}
    books = db.q_raw("""select distinct raw_self_account,self_account,currency from effective_flows
        where case_id=? and self_account<>'' and (? or currency in (select unnest(?::varchar[])))""",
        [case_id, "" in units, sorted(units)])
    return {row["self_account"] for row in books
            if (key := balance_chain.account_key(row["raw_self_account"]))
            and ((key, row["currency"]) in scopes or (key, "") in scopes)}


def _journal_changes(case_id, batch_id):
    """A new journal gap or changed original support can invalidate a route
    even if the same observations and displayed endpoints survive."""
    if batch_id is None or not db.q_raw("select 1 from trace_requests where case_id=? limit 1", [case_id]):
        return set()
    accounts = _statement_accounts(case_id, batch_id)
    if not db.q_raw("""select 1 from import_records r join import_source_operations o
            on r.case_id=o.case_id and r.source_id=o.source_id where r.case_id=? and o.batch_id=?
            and (r.disposition in ('unresolved','review','cancelled','duplicate')
                 or r.disposition='removed' and r.reason_code='flow_deleted') limit 1""", [case_id, batch_id]):
        return accounts
    # Read this batch even on withdrawal. An unresolved posting may have
    # only a raw ledger digest and no flow at all. Its active state is
    # checked by the decision, never inferred from the batch's posted rows.
    scopes, endpoints = set(), set()
    from app import mirror_unposted

    for key, numbers, *_ in mirror_unposted.journal_movements(case_id, batch_id=batch_id):
        endpoints.update(numbers)
        if key:
            scopes.add(key)
    if scopes:
        accounts.update(_ledger_accounts(case_id, scopes))
    if endpoints:
        accounts.update(_mentioned_books(case_id, endpoints))
    # Revisit retained steps (no drawn rows or pending reason) and their
    # still-open counterparts on a new or withdrawn source gap too.
    return accounts | {row["account"] for row in db.q_raw("""select distinct
                case when t.direction='target' then f.payee_account else f.payer_account end account
            from trace_requests t
            join effective_flows f on f.case_id=t.case_id and f.id=t.anchor_id
            left join trace_pending p on p.case_id=t.case_id and p.canvas_id=t.canvas_id
                 and p.anchor_id=t.anchor_id and p.direction=t.direction
            where t.case_id=? and (
                p.reason in ('direction_contradicted','order_unknown')
                or (t.direction='target' and t.origin='user' and (
                    t.route_receipt_json is not null or p.reason in ('no_exact_amount','reverse_ambiguous','several_exact_amounts')
                    or p.reason='window_empty' or (p.reason is null and t.drawn_ids='[]'))))""",
            [case_id])}


def after_import(case_id, batch_id):
    """An import changed these accounts' ledgers: the steps traced on them are decided again (M1).

    Returns how many automatically drawn steps it took off the canvas."""
    changed = changed_records(case_id, batch_id)
    if guard := _journal_changes(case_id, batch_id) | take_mirror_changes(case_id):
        changed.append({"accounts": guard, "clock": None, "zoned": False})
    return rederive(case_id, {account for item in changed for account in item["accounts"]}, changed=changed)


def forget_flows(case_id, flow_ids, accounts=(), changed=None, batch_id=None):
    """A withdrawal removed these records: drop the dots and receipts that name them, then re-decide.

    Called inside the withdrawal's transaction, after the records are gone;
    ``accounts`` are those whose ledgers the withdrawn records were in and
    ``changed`` the records themselves (``changed_records``, read before). A
    receipt goes only with its own record: one whose anchor went stays (L3).
    The main accounts whose ledgers lost records register the automatic
    steps the withdrawal made possible (an inflow between gone). Returns how
    many automatically drawn steps it took off the canvas (Mid 1 of the review
    of 88545dc)."""
    gone = set(map(int, flow_ids))
    guard = _journal_changes(case_id, batch_id) | take_mirror_changes(case_id)
    if guard and changed is not None:
        changed = [*changed, {"accounts": guard, "clock": None, "zoned": False}]
    if not gone:
        return rederive(case_id, set(accounts) | guard, changed=changed)
    affected = []
    for row in db.q("select canvas_id,anchor_id,direction,candidate_ids from trace_pending where case_id=?", [case_id]):
        if row["anchor_id"] in gone or gone & set(json.loads(row["candidate_ids"])):
            db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
                 [case_id, row["canvas_id"], row["anchor_id"], row["direction"]])
            if row["anchor_id"] not in gone:
                affected.append((row["canvas_id"], row["anchor_id"], row["direction"]))
    db.x("delete from trace_verifications where case_id=? and flow_id in (select unnest(?::bigint[]))",
         [case_id, sorted(gone)])
    db.x("delete from untracked_flows where case_id=? and flow_id in (select unnest(?::bigint[]))", [case_id, sorted(gone)])
    # A judgment on a withdrawn anchor goes; one whose chosen record went sleeps, visibly.
    db.x("delete from trace_judgments where case_id=? and anchor_id in (select unnest(?::bigint[]))", [case_id, sorted(gone)])
    db.x("update trace_judgments set state='dormant' where case_id=? and chosen_id in (select unnest(?::bigint[]))",
         [case_id, sorted(gone)])
    db.x("delete from trace_requests where case_id=? and anchor_id in (select unnest(?::bigint[]))", [case_id, sorted(gone)])
    rejudge(case_id, affected)
    withdrawn = rederive(case_id, set(accounts) | guard, gone, changed)
    if batch_id is not None:
        traced = between_mains(case_id, ACCOUNTS_ONLY, sorted(set(filter(None, accounts))), owe=True)
        if traced["skipped"] is not None:
            refresh_later(case_id)
    return withdrawn


# ---------------- tracing state in a case package (format 10) ----------------

def packaged_pending(case_id):
    """The dots a package carries, each bound to the original rows of its anchor and candidates.

    A dot whose records have no registered original row cannot be bound and
    is derived again on restore."""
    rows = db.q("select canvas_id,anchor_id,direction,reason,candidate_ids from trace_pending where case_id=? "
                "order by canvas_id,anchor_id,direction", [case_id])
    # Packages preserve graph membership but have no retained originals or
    # local route receipt. Carry the question for those steps again.
    for item in db.q_raw("""select r.canvas_id,r.anchor_id,r.direction,r.route_receipt_json from trace_requests r
            where r.case_id=? and r.route_receipt_json is not null and not exists(
                select 1 from trace_pending p where p.case_id=r.case_id and p.canvas_id=r.canvas_id
                    and p.anchor_id=r.anchor_id and p.direction=r.direction)""", [case_id]):
        receipt = json.loads(item.pop("route_receipt_json"))
        rows.append({**item, "reason": receipt["pending_reason"],
                     "candidate_ids": json.dumps(list(map(int, receipt["row_ids"])))})
    from .trace_review import flow_identities
    identities = flow_identities(case_id, {flow for row in rows for flow in (row["anchor_id"], *json.loads(row["candidate_ids"]))})
    return [{"canvas_id": row["canvas_id"], "anchor_id": row["anchor_id"], "direction": row["direction"],
             "reason": row["reason"], "candidate_ids": row["candidate_ids"],
             "identities": json.dumps({str(flow): list(identities[flow])
                                       for flow in (row["anchor_id"], *json.loads(row["candidate_ids"])) if flow in identities})}
            for row in rows]


def restore_pending(con, case_id, path, flow_mapping, canvas_mapping):
    """Admit carried dots whose anchor and candidates the restored case holds with the same original rows.

    Any other dot is decided again from the restored ledger, nothing drawn."""
    from .trace_review import holds_identity
    rows = con.execute(f"""select coalesce(c.new_id,0) canvas_id,p.canvas_id old_canvas,p.anchor_id,a.new_id,p.direction,
            p.reason,p.candidate_ids,p.identities from read_parquet(?) p left join {flow_mapping} a on a.old_id=p.anchor_id
        left join {canvas_mapping} c on c.old_id=p.canvas_id order by p.canvas_id,p.anchor_id""", [str(path)]).fetchall()
    mapping = dict(con.execute(f"select old_id,new_id from {flow_mapping}").fetchall())
    rejudged = []
    for canvas_id, old_canvas, old_anchor, anchor_id, direction, reason, candidates, identities in rows:
        if anchor_id is None or old_canvas and not canvas_id:
            continue
        try:
            old_ids = [int(flow) for flow in json.loads(candidates)]
            bound = json.loads(identities)
            trusted = (direction in {"source", "target"} and all(old in mapping for old in old_ids)
                       and all(str(old) in bound and holds_identity(case_id, mapping[old], bound[str(old)])
                               for old in (old_anchor, *old_ids)))
        except (TypeError, ValueError, KeyError):
            trusted = False
        if trusted:
            db.x("""insert or replace into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
                    values (?,?,?,?,?,?)""",
                 [case_id, canvas_id, anchor_id, direction, reason, json.dumps(sorted(mapping[old] for old in old_ids))])
        elif direction in {"source", "target"}:
            rejudged.append((canvas_id, anchor_id, direction))
    rejudge(case_id, rejudged)


def packaged_judgments(case_id):
    return db.q("""select anchor_id,direction,chosen_id,anchor_identity,chosen_identity,judged_at,state from trace_judgments
        where case_id=? order by anchor_id,direction,chosen_id""", [case_id])


def restore_judgments(con, case_id, path, flow_mapping):
    """Admit the judgments of anchors the restored case holds.

    One whose anchor or chosen record is not the row it named, or that slept
    before, sleeps; it never answers for another record."""
    rows = con.execute(f"""select a.new_id,p.direction,c.new_id,p.anchor_identity,p.chosen_identity,p.judged_at,p.state
        from read_parquet(?) p left join {flow_mapping} a on a.old_id=p.anchor_id
        left join {flow_mapping} c on c.old_id=p.chosen_id order by p.anchor_id,p.direction,p.chosen_id""",
                       [str(path)]).fetchall()
    for anchor_id, direction, chosen_id, anchor_identity, chosen_identity, judged_at, state in rows:
        if anchor_id is None or direction not in {"source", "target"}:
            continue
        try:
            active = (state == "active" and chosen_id is not None
                      and _holds(case_id, anchor_id, json.loads(anchor_identity))
                      and _holds(case_id, chosen_id, json.loads(chosen_identity)))
        except (TypeError, ValueError):
            active = False
        db.x("""insert or ignore into trace_judgments(case_id,anchor_id,direction,chosen_id,anchor_identity,chosen_identity,
                judged_at,state) values (?,?,?,?,?,?,?,?)""",
             [case_id, anchor_id, direction, chosen_id or 0, anchor_identity, chosen_identity, judged_at,
              "active" if active else "dormant"])


def packaged_requests(case_id):
    return db.q("select canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn from trace_requests where case_id=? "
                "order by canvas_id,anchor_id,direction", [case_id])


def restore_requests(con, case_id, path, flow_mapping, canvas_mapping):
    mapping = dict(con.execute(f"select old_id,new_id from {flow_mapping}").fetchall())
    rows = con.execute(f"""select case when p.canvas_id=0 then 0 else c.new_id end,a.new_id,p.direction,p.drawn_ids,p.origin,
            p.withdrawn from read_parquet(?) p join {flow_mapping} a on a.old_id=p.anchor_id left join {canvas_mapping} c on c.old_id=p.canvas_id
        order by p.canvas_id,p.anchor_id""", [str(path)]).fetchall()
    for canvas_id, anchor_id, direction, drawn, origin, withdrawn in rows:
        if canvas_id is None or direction not in {"source", "target"}:
            continue
        try:
            drawn = sorted({mapping[int(flow)] for flow in json.loads(drawn) if int(flow) in mapping})
        except (TypeError, ValueError):
            drawn = []
        db.x("""insert or ignore into trace_requests(case_id,canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn)
                values (?,?,?,?,?,?,?)""", [case_id, canvas_id, anchor_id, direction, json.dumps(drawn),
                                           "auto" if origin == "auto" else "user",
                                           str(withdrawn)[:64] if origin == "auto" and withdrawn else None])


def _suspended_steps(case_id):
    """Automatic steps still owning records withheld during ledger review."""
    return {(r["canvas_id"], r["anchor_id"], r["direction"]) for r in db.q_raw("""
        select distinct canvas_id,anchor_id,direction from (
        select canvas_id,anchor_id,direction,unnest(drawn_ids::bigint[]) id from trace_requests
        where case_id=? and origin='auto') d
        where not exists(select 1 from tracked_flows t where t.case_id=?
            and t.canvas_id=d.canvas_id and t.flow_id=d.id)
          and not exists(select 1 from untracked_flows u where u.case_id=?
            and u.canvas_id=d.canvas_id and u.flow_id=d.id)""", [case_id] * 3)}


def suspended_auto(case_id):
    return bool(_suspended_steps(case_id))


def retire_restored_drawings(case_id):
    """The package carries requests, not the ledger identities behind them.

    Check the saved steps against the restored, still separate books before
    the case becomes visible. Only retract here. A later ledger join uses
    the same requests to draw again. Return True if a previously current
    case needs a refresh after commit. Existing owed work stays pending.
    """
    # Even a current package does not carry a proof that a previously
    # empty step is still empty under the restored ledger and clock reading.
    # Preserve user removals. Re-derive through the ordinary adoption path
    # after commit, never turn a saved request into a selection here.
    current = not needs_refresh(case_id)
    waiting = current and bool(db.q_raw("""select 1 from trace_requests r
        where r.case_id=? and r.drawn_ids='[]' and (r.origin='auto' or exists (
            select 1 from tracked_flows t where t.case_id=r.case_id and t.canvas_id=r.canvas_id
                and t.flow_id=r.anchor_id)) limit 1""", [case_id]))
    if waiting:
        mark_stale(case_id)
    requests = db.q("""select r.canvas_id,r.anchor_id,r.direction,r.origin,r.drawn_ids,p.candidate_ids
        from trace_requests r left join trace_pending p using(case_id,canvas_id,anchor_id,direction)
        where r.case_id=? and r.drawn_ids<>'[]'""", [case_id])
    if not requests:
        return waiting
    anchors = {row["id"]: _anchor(row) for row in db.q(f"""
        select f.*,cast(f.trade_time as varchar) _precise_time from {db.case_flows(case_id)} f
        where f.id in (select unnest(?::bigint[]))""", [sorted({r["anchor_id"] for r in requests})])}
    judgments = _judgments(case_id, anchors)
    mains = {row["account"] for row in db.q("select account from effective_main_accounts where case_id=?", [case_id])}
    retired = []
    keep = set()
    for request in requests:
        canvas, key, direction = request["canvas_id"], request["anchor_id"], request["direction"]
        drawn = set(json.loads(request["drawn_ids"]))
        judgment = judgments.get((key, direction))
        if judgment and judgment["state"] == "active" and drawn <= set(judgment["chosen"]) | {key}:
            keep.update((canvas, flow) for flow in drawn)
            continue
        anchor = anchors.get(key)
        account = anchor and anchor["payee_account" if direction == "target" else "payer_account"]
        decision = (decide(case_id, account, anchor, direction) if account in mains else
                    {"status": "none", "rule": "not_main_account", "rows": []})
        if request["origin"] == "auto":
            decision = _auto_decision(case_id, decision, mains, _removed(case_id, canvas))
        allowed = {int(row["id"]) for row in decision["rows"]}
        if decision["status"] == "pending" and request["candidate_ids"] and request["origin"] == "user":
            # A local route travels as a question, without its local
            # authority. Its saved selection must still be in that window.
            window = {int(row["id"]) for row in decision["candidates"]}
            if window == set(json.loads(request["candidate_ids"])):
                allowed = window
        if request["origin"] == "auto" and decision["status"] in ("proven", "judged"):
            allowed.add(key)
        if drawn <= allowed:
            keep.update((canvas, flow) for flow in drawn)
        else:
            retired.append(request)
    # Hide the invalid selection now. Keep automatic ownership until
    # rederive() can compare the final decision with the previous one,
    # including when both books legitimately join again after commit.
    for request in retired:
        canvas, key, direction = request["canvas_id"], request["anchor_id"], request["direction"]
        if request["origin"] == "user":
            requested(case_id, canvas, key, direction, {"status": "none", "rows": []})
        else:
            remove = [flow for flow in json.loads(request["drawn_ids"]) if (canvas, flow) not in keep]
            db.x("""delete from tracked_flows where case_id=? and canvas_id=?
                and flow_id in (select unnest(?::bigint[])) and flow_id not in (
                    select anchor_id from trace_requests where case_id=? and canvas_id=? and origin='user')""",
                 [case_id, canvas, remove, case_id, canvas])
    if retired:
        mark_stale(case_id)
    return waiting or bool(retired) and current


def packaged_status(case_id):
    """The case's tracing state as it stands: the rule that decided it and whether it waits (Low 1 of the
    review of 2a9c0a7). A case never traced is current under this rule."""
    row = db.q("select policy from trace_status where case_id=?", [case_id])
    return [{"policy": row[0]["policy"] if row else TRACE_POLICY, "stale": needs_refresh(case_id)}]


def packaged_unfinished(case_id):
    return db.q("select batch_id,accounts from trace_unfinished where case_id=? order by batch_id", [case_id])


def restore_status(con, case_id, paths, batch_mapping):
    """A restored case waits for a re-decision when its source did, owed a drawing, was decided by
    another rule version, or carries tracing state without saying which rule decided it (High 1 of the
    re-review); else it is current. What the package holds decides, not which files it has (Low 1)."""
    status = con.execute('select "policy","stale" from read_parquet(?)', [str(paths["trace_status"])]).fetchall() \
        if "trace_status" in paths else []
    unfinished = con.execute(f"""select case when p.batch_id=0 then 0 else b.new_id end,p.accounts from read_parquet(?) p
        left join {batch_mapping} b on b.old_id=p.batch_id where p.batch_id=0 or b.new_id is not null
        order by 1""", [str(paths["trace_unfinished"])]).fetchall() if "trace_unfinished" in paths else []
    if not status and not unfinished and not any(
            con.execute("select 1 from read_parquet(?) limit 1", [str(paths[table])]).fetchone()
            for table in ("trace_requests", "trace_pending") if table in paths):
        _current(case_id)
        return
    for batch_id, accounts in unfinished:
        db.x("insert or replace into trace_unfinished(case_id,batch_id,import_id,accounts) values (?,?,null,?)",
             [case_id, batch_id, accounts])
    if not status or status[0][1] or status[0][0] != TRACE_POLICY or unfinished:
        db.x("insert or replace into trace_status(case_id,policy,stale) values (?,?,true)",
             [case_id, status[0][0] if status else ""])
    else:
        _current(case_id)


def packaged_removals(case_id):
    """The user's removals of records the case still holds; a marker of a record gone does not travel (L1)."""
    return db.q("""select canvas_id,flow_id from untracked_flows where case_id=?
        and flow_id in (select id from flows where case_id=?) order by canvas_id,flow_id""", [case_id, case_id])


def restore_removals(con, case_id, path, flow_mapping, canvas_mapping):
    con.execute(f"""insert or ignore into untracked_flows(case_id,canvas_id,flow_id)
        select ?,case when p.canvas_id=0 then 0 else c.new_id end,f.new_id from read_parquet(?) p
        join {flow_mapping} f on f.old_id=p.flow_id left join {canvas_mapping} c on c.old_id=p.canvas_id
        where p.canvas_id=0 or c.new_id is not null""", [case_id, str(path)])
