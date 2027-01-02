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
import contextlib
from decimal import Decimal
import json
import threading
from datetime import datetime, time, timedelta

from app import counterparty, db, ledger_navigation, principal_ledger, scoped_flows, time_precision, transaction_time
from .decisions import registry

registry.register_reasons({ledger_navigation.PAYMENT_RETURNED}, kind="improvable")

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
# v13: a closed own ledger that shows only credits up to the next debit keeps the whole amount until then.
# v14: more than six records of one time chain when the ledger rebuilt from its balances closes.
# v16: a single debit that spends the account to zero carries the whole credit,
# and a debit whose original names no one is drawn once its share is proved.
# v17: only a column whose heading names the other party or an account may write the party.
# v18: a move inside the account is a debit or a credit of its ledger; one that states no way may be either.
# Also v18: mixed money whose shares the ledger bounds answers with the range, without a dot.
# v19: where the source's own order does not carry the balances, the whole ledger rebuilt from them does.
# v20: credits of the inflow's own time, and debits of the next credit's, stand where that ledger's balances place them.
# v21: of payments and receipts only counted as one group, none is read as another's other side.
# v22: what another ledger books is read from the account's own record of it, or not at all.
# v23: where a heading states a time zone nobody read, neither shares within one file nor an equal amount or run
# is settled by the written clocks.
# v24: a record whose way or amount only the balances tell proves no ledger whole.
# v25: an account's ledger whose outermost records of one undecided time come back to where they began, with none
# beyond them, is not proved whole; and a record that states only its day stands at any time of it, together with all
# whose times touch it, no longer at midnight.
# v26: a ledger whose flags all say the opposite of its balances is read from its own cells too.
# v27: a ledger that begins with the inflow needs no record before it: the inflow's own balance says what it found.
# v28: a table without a currency column and a blank currency cell are in CNY, as the maintainer rules: no open currency.
# v29: an unread column headed as the other end names the party where its whole cell is a complete number or company name.
# v30: and only where the cell shows both ends of that name; a word glued to it may be the name's own.
# v31: and only a company name that a name column of the case writes too, or that fills a cell headed as a name.
# v32: nor one that begins with a word of the sentence such as 误 or 冲正. A labelled account number, or a
# name the case knows, counts beside what was paid too. A column headed 查询账号 holds the holder's own number.
# v33: a number under an account heading in other words (户口号, 户头号, ACNO, 手续费账号) keeps the step open too, and no rule reads it.
# v34: a waiting row in another ledger of the case that writes none of the account's numbers, and an unread table whose
# original lists no postings, hide no money of the account: they no longer hold its steps open.
# v35: what the journal holds and the ledger does not post holds back the ranges of the accounts it could change alone.
# v36: an open row of no amount, or that closed balances show to be missing nowhere, holds nothing back; one is no ledger of its own.
# v37: a posted record whose own account is not settled holds back the accounts it could belong to alone.
# v38: a waiting or reversed row stands at the time its cell writes, as an import reads it: 2026年3月2日10:00:00 was the 21st.
# v39: an equal amount or sum is proven only where the balances show that the whole of it came from the anchor.
# v41: the same rules in train 4, whose trials also bore v40.
# v42: a receipt that is the first record of its ledger states by its own balance what was there before it.
# v44: a posting two joined exports print is read once there, and a ledger not read to its next balance proves nothing.
# v46: finish the counter check on a cut day and honor declared order at the next balance (v45 was a trial).
# v47: respect a declared opening counter at tied times. The inventory
# record of a retained unsupported attachment is not a possible posting.
# v48: a booked return may contradict an otherwise fully funded destination.
# Preserve the open question when only an earlier copy of its anchor survives withdrawal.
# v50: a printed order that the balance before it contradicts places nothing: a day printed upside down is asked about.
TRACE_POLICY = "trace-window-v50"
# The reason of a dot whose judgment sleeps: the record the user chose is gone.
JUDGMENT_GONE = "judgment_record_gone"


def _anchors(case_id):
    """What to read in place of effective_flows for the anchors of the case's steps and dots alone, once those are
    written: an anchor with neither yet is read by its id (``effective_flows_among``)."""
    case = int(case_id)
    return (f"effective_flows_among({case},(select list(anchor_id) from (select anchor_id from trace_requests where case_id={case}"
            f" union select anchor_id from trace_pending where case_id={case})))")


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
    """Keep an undecided step for the canvas; a decided or empty step clears it, and so does one that answers
    with a range nobody could make more exact (``range_settled``): its receipt keeps the question.

    Its candidates are the records the rule considered and those the review
    shows (``shown``): putting any of them on the canvas has the step decided
    again (``reconsider``); it does not settle the dot."""
    db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
         [case_id, canvas_id, anchor_id, direction])
    if decision["status"] == "pending" and not range_settled(decision):
        _begin(case_id)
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
    # The answer to an automatic step whose dot stands at the other record of the payment sleeps there too.
    away = {(row["anchor_id"], row["direction"]) for row in db.q("""select distinct j.anchor_id,j.direction from trace_judgments j
        join trace_requests r using(case_id,anchor_id,direction) where j.case_id=? and r.canvas_id=? and r.origin='auto'
        and not exists(select 1 from tracked_flows t where t.case_id=j.case_id and t.canvas_id=r.canvas_id
                       and t.flow_id=j.anchor_id)""", [case_id, canvas_id])}
    if away:
        tracked = {row["flow_id"] for row in db.q("select flow_id from tracked_flows where case_id=? and canvas_id=?",
                                                  [case_id, canvas_id])}
        for key, judgment in _judgments(case_id, [anchor for anchor, _ in away]).items():
            shown = sorted(_fold_mates(case_id, [key[0]]) & tracked) if key in away and judgment["state"] != "active" else []
            if shown:
                dots.setdefault((shown[0], key[1]), JUDGMENT_GONE)
    for key, judgment in _judgments(case_id, {*judged, *(anchor for anchor, _ in dots)}).items():
        if key not in dots and key[0] not in judged:
            continue  # Answered at the other record of the payment; nothing is asked here.
        if judgment["state"] == "active":
            dots.pop(key, None)
        else:
            dots[key] = JUDGMENT_GONE
    return [{"anchor_id": str(anchor), "direction": direction, "reason": reason}
            for (anchor, direction), reason in sorted(dots.items())]


def range_settled(decision):
    """Whether the step answers with a range that leaves nothing for the user to decide."""
    from .decisions import trace_route
    return (decision["status"], decision.get("rule")) == ("none", ledger_navigation.SHARED) or (
        decision["status"] == "pending" and trace_route.settled_range(decision.get("_route")))


def reconsider(case_id, canvas_id, flow_ids, skip=(), back=(), direction=None):
    """Records put on the canvas that an undecided step considered: decide those steps again.

    The rule reads the ledger, not the canvas, so a step stays undecided (and
    keeps its dot and reason) unless the ledger changed meanwhile; then it
    may be proven, and its dot goes. Nothing is drawn.

    ``back``: those the user had taken off (``restored``). No change was followed for the steps the user
    traced from them meanwhile, so these are decided again whole, with what they draw. ``skip`` are the anchors
    whose step in ``direction`` was just decided."""
    added, skip = set(map(int, flow_ids)), set(map(int, skip))
    if not added:
        return
    if back:
        steps = db.q("""select r.canvas_id,r.anchor_id,r.direction,case when r.direction='target' then a.payee_account
            else a.payer_account end account from trace_requests r join effective_flows_among(?,?) a on a.id=r.anchor_id
            where r.case_id=? and r.canvas_id=? and r.origin='user'""",
                     [case_id, sorted(back), case_id, canvas_id])
        steps = [row for row in steps if row["anchor_id"] not in skip or row["direction"] != direction]
        if steps:
            rederive(case_id, {row["account"] for row in steps}, limit=BATCH_STEP_LIMIT,
                     only={(row["canvas_id"], row["anchor_id"], row["direction"]) for row in steps})
    rejudge(case_id, [(canvas_id, row["anchor_id"], row["direction"]) for row in db.q(
        "select anchor_id,direction,candidate_ids from trace_pending where case_id=? and canvas_id=?", [case_id, canvas_id])
        if row["anchor_id"] not in skip and added & set(json.loads(row["candidate_ids"]))])


def judged(case_id, canvas_id, anchor_id, flow_ids):
    """The user put records on the canvas from the review opened at ``anchor_id``: a judgment on its step.

    Records on the step's side (paid from the anchor's payee, for a
    destination; paid to its payer, for a source) answer a step that shows a
    dot on this canvas, was judged before, or was traced here and has
    nothing to show (its money still kept in the account). The judgment is kept, bound to the
    original rows of the anchor and the chosen records, and replaces an
    earlier one; the step's dots go on every canvas."""
    anchor_id = int(anchor_id or 0)
    ids = sorted(set(map(int, flow_ids)) - {anchor_id})
    if not anchor_id or not ids:
        return
    anchor = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows_among(?,[?::bigint])", [case_id, anchor_id])
    if not anchor:
        return
    added = db.q("select id,payer_account,payee_account from effective_flows_among(?,?)",
                 [case_id, ids])
    sides = {"target": [row["id"] for row in added if row["payer_account"] and row["payer_account"] == anchor[0]["payee_account"]],
             "source": [row["id"] for row in added if row["payee_account"] and row["payee_account"] == anchor[0]["payer_account"]]}
    same = sorted(_same_payment(case_id, [anchor_id]))
    for direction, chosen in sides.items():
        open_question = (anchor_id, direction) in _judgments(case_id, [anchor_id]) or db.q(
            "select 1 from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
            [case_id, canvas_id, anchor_id, direction])
        if not chosen:
            continue
        if not open_question:
            # Drew nothing may also mean that the proven record was already on the canvas: ask the step itself.
            if not db.q("""select 1 from trace_requests where case_id=? and canvas_id=? and anchor_id=? and direction=?
                    and origin='user' and drawn_ids='[]'""", [case_id, canvas_id, anchor_id, direction]):
                continue
            account = anchor[0]["payer_account" if direction == "source" else "payee_account"]
            if decide(case_id, account, _anchor(dict(anchor[0])), direction, canvas_id=canvas_id)["status"] == "proven":
                continue
        beside = _judge(case_id, anchor_id, direction, chosen)
        # The judgment answers the case: every canvas that traced the step draws the choice (Low 2 of the re-review).
        rows = db.q("select * from effective_flows_among(?,?)", [case_id, chosen])
        for request in db.q("""select canvas_id,anchor_id,origin from trace_requests where case_id=? and direction=?
                and anchor_id in (select unnest(?::bigint[])) and (canvas_id<>? or anchor_id<>?)""",
                            [case_id, direction, same, canvas_id, anchor_id]):
            if not db.q("select 1 from tracked_flows where case_id=? and canvas_id=? and flow_id=?",
                        [case_id, request["canvas_id"], request["anchor_id"]]) and request["origin"] != "auto":
                continue
            requested(case_id, request["canvas_id"], request["anchor_id"], direction, {"status": "judged", "rows": rows},
                      origin=request["origin"])
            removed = {row["flow_id"] for row in db.q(
                "select flow_id from untracked_flows where case_id=? and canvas_id=?", [case_id, request["canvas_id"]])}
            db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
                    select ?,f.id,? from effective_visible_flows_among(?,?) f where {counterparty.SQL_DRAWABLE}""",
                 [case_id, request["canvas_id"], case_id, [flow for flow in chosen if not _fold_mates(case_id, [flow]) & removed]])
        _decide_beside(case_id, beside, anchor[0]["payee_account"])


def _judge(case_id, anchor_id, direction, chosen):
    """Keep the user's judgment of one step, bound to the original rows, in place of an earlier one. The anchor chosen
    alone says that no record shows where its money went, or came from. It replaces what was answered at any record of the
    payment. Returns the steps at other anchors that stood on a judged party of this one."""
    same = sorted(_same_payment(case_id, [anchor_id]))
    identities = _identities(case_id, [anchor_id, *chosen])
    beside = {step for step in _refuse_parties(case_id, same, direction) if step[1] not in same}
    db.x("delete from trace_judgments where case_id=? and anchor_id in (select unnest(?::bigint[])) and direction=?", [case_id, same, direction])
    for flow in sorted(chosen):
        db.x("""insert into trace_judgments(case_id,anchor_id,direction,chosen_id,anchor_identity,chosen_identity,judged_at,state)
                values (?,?,?,?,?,?,current_timestamp at time zone 'UTC','active')""",
             [case_id, anchor_id, direction, flow, json.dumps(identities[anchor_id]), json.dumps(identities[flow])])
    db.x("delete from trace_pending where case_id=? and anchor_id in (select unnest(?::bigint[])) and direction=?", [case_id, same, direction])
    return beside


def _asked_at(case_id, canvas_id, anchor_id, direction):
    """The anchor of the step shown at this record in this direction: itself, or where it asks nothing of its own, the
    other record of the same payment whose automatic step shows its dot, or had it answered, here (``pending_on_canvas``)."""
    anchor_id = int(anchor_id)
    mates = sorted(_fold_mates(case_id, [anchor_id]) - {anchor_id})
    if not mates:
        return anchor_id
    steps = {row["anchor_id"]: row for row in db.q_raw("""select r.anchor_id,r.origin,exists(select 1 from trace_pending p
            where p.case_id=r.case_id and p.canvas_id=r.canvas_id and p.anchor_id=r.anchor_id and p.direction=r.direction) dot
        from trace_requests r where r.case_id=? and r.canvas_id=? and r.direction=? and r.anchor_id in (select unnest(?::bigint[]))""",
        [case_id, canvas_id, direction, [anchor_id, *mates]])}
    answers = {key[0]: judgment["state"] for key, judgment in _judgments(case_id, list(steps)).items() if key[1] == direction}
    if anchor_id in answers or anchor_id in steps and steps[anchor_id]["dot"]:
        return anchor_id
    for mate in mates:
        if mate in steps and steps[mate]["origin"] == "auto" and (
                steps[mate]["dot"] or answers.get(mate) == "dormant" or mate in answers and anchor_id not in steps):
            return mate
    return anchor_id


def _judged_receipt(case_id, canvas_id, anchor_id, direction):
    receipt = route_receipt(case_id, canvas_id, anchor_id) if direction == "target" else None
    return receipt if receipt and receipt.get("judged") else None


def party_refused(case_id, judged):
    """Whether the user took this judgment of another party back, or answered the step otherwise: that this text of this
    original row is the party is not written again, on any canvas, nor after a new reading of the original."""
    return any(_holds(case_id, judged["row_id"], json.loads(row["identity"])) for row in db.q_raw(
        "select identity from trace_party_refusals where case_id=? and cell=?", [case_id, _party_cell(judged)]))


def text_refused(case_id, row_id, cell_sha256):
    """Whether the user took back a judgment made on this cell of this original row: no rule reads the party from it either."""
    return any(_holds(case_id, row_id, json.loads(row["identity"])) for row in db.q_raw(
        "select identity from trace_party_refusals where case_id=? and starts_with(cell,?)", [case_id, cell_sha256 + ":"]))


def _party_cell(judged):
    return f"{judged['cell_sha256']}:{judged['start']}-{judged['end']}"


def _refuse_parties(case_id, anchor_ids, direction):
    """Keep that the user does not follow the judgments the step at these records of one payment stands on. Returns every step that stands on one of them."""
    if direction != "target":
        return set()
    held = [(row["canvas_id"], row["anchor_id"], json.loads(row["judged"])) for row in db.q_raw(
        """select canvas_id,anchor_id,json_extract(route_receipt_json,'$.judged')::varchar judged from trace_requests
           where case_id=? and direction='target' and json_extract(route_receipt_json,'$.judged') is not null""", [case_id])]
    refused = {(judged["row_id"], _party_cell(judged)) for _, anchor, judged in held if anchor in anchor_ids}
    from .trace_review import flow_identities
    for row_id, cell in refused:
        # Every original row the record stands on: withdrawing one file must not bring the judgment back.
        for identity in flow_identities(case_id, [row_id], every=True).get(int(row_id), ()):
            db.x("insert or ignore into trace_party_refusals(case_id,cell,identity) values (?,?,?)",
                 [case_id, cell, json.dumps(["row", *identity])])
    return {(canvas, anchor, direction) for canvas, anchor, judged in held if (judged["row_id"], _party_cell(judged)) in refused}


def _decide_beside(case_id, steps, account):
    """Decide the steps again that stood on a judgment refused at another one."""
    for canvas, anchor, direction in steps:
        for row in db.q_raw("""select r.origin from trace_requests r where r.case_id=? and r.canvas_id=? and r.anchor_id=? and r.direction=?
                and r.origin<>'auto' and not exists(select 1 from tracked_flows t where t.case_id=r.case_id
                    and t.canvas_id=r.canvas_id and t.flow_id=r.anchor_id)""", [case_id, canvas, anchor, direction]):
            requested(case_id, canvas, anchor, direction, {"status": "none", "rule": None, "rows": []}, origin=row["origin"])
    if steps:
        rederive(case_id, {account}, only=steps)


def _mark(judgment, receipt=None):
    """What the user, or a judgment of the other party, answered a step, in the words an answer given later names it by:
    "" where nothing was."""
    if not judgment and receipt:
        return f"judged:{','.join(receipt['row_ids'])}"
    return f"{judgment['state']}:{','.join(map(str, judgment['chosen']))}" if judgment else ""


def answered(case_id, canvas_id, anchor_id, direction):
    """The records the user's standing answer to the step shown here names."""
    anchor_id = _asked_at(case_id, canvas_id, anchor_id, direction)
    judgment = _judgments(case_id, [anchor_id]).get((anchor_id, direction))
    return {flow for flow in judgment["chosen"] if flow != anchor_id} if judgment and judgment["state"] == "active" else set()


def answer(case_id, canvas_id, anchor_id, direction, flow_ids, mark):
    """The user answers the open step of a dot in the review opened at it: the records its money went to (came from),
    none of them (``[]``), or, with None, takes the earlier answer back, whereupon the rule decides again.

    ``mark`` is the answer the review showed: another one given since is neither replaced nor taken back unseen.
    What an answer draws is the step's own, so it leaves the canvas with the answer. It names records, never amounts.
    Returns whether there was a step to answer."""
    anchor_id = _asked_at(case_id, canvas_id, anchor_id, direction)
    same = sorted(_same_payment(case_id, [anchor_id]))
    ends = {row["id"]: row for row in db.q_raw("select id,payer_account,payee_account from effective_flows_among(?,?)", [case_id, same])}
    anchor, given = ends.get(anchor_id), _judgments(case_id, [anchor_id]).get((anchor_id, direction))
    # The step stands at this record, or at another of the payment, on any canvas.
    requests = db.q_raw("""select r.canvas_id,r.anchor_id,r.origin,exists(select 1 from tracked_flows t where t.case_id=r.case_id
            and t.canvas_id=r.canvas_id and t.flow_id=r.anchor_id) shown
        from trace_requests r where r.case_id=? and r.anchor_id in (select unnest(?::bigint[])) and r.direction=?""", [case_id, same, direction])
    asked = given or flow_ids is not None and db.q_raw(
        "select 1 from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?", [case_id, canvas_id, anchor_id, direction])
    receipt = _judged_receipt(case_id, canvas_id, anchor_id, direction)
    if (not anchor or not (asked or receipt) or canvas_id not in {row["canvas_id"] for row in requests if row["anchor_id"] == anchor_id}
            or mark != _mark(given, receipt)):
        return False
    near, far = ("payer_account", "payee_account") if direction == "source" else ("payee_account", "payer_account")
    if flow_ids is None:
        beside = {step for step in _refuse_parties(case_id, same, direction) if step[1] not in same}
        db.x("delete from trace_judgments where case_id=? and anchor_id in (select unnest(?::bigint[])) and direction=?", [case_id, same, direction])
    else:
        chosen = sorted(set(map(int, flow_ids)))
        rows = db.q_raw(f"select id from effective_flows_among(?,?) where {far}=? and id<>?", [case_id, chosen, anchor[near], anchor_id])
        if len(rows) != len(chosen):
            return False
        beside = _judge(case_id, anchor_id, direction, chosen or [anchor_id])
        restored(case_id, canvas_id, chosen)
    for row in requests:
        if row["origin"] != "auto" and not row["shown"]:
            # ``rederive`` passes over it until its anchor is on that canvas again: what the earlier answer drew goes now.
            requested(case_id, row["canvas_id"], row["anchor_id"], direction, {"status": "none", "rule": None, "rows": []}, origin=row["origin"])
    rederive(case_id, {end[near] for end in ends.values()}, only={(row["canvas_id"], row["anchor_id"], direction) for row in requests})
    _decide_beside(case_id, beside, anchor[near])
    if flow_ids:
        reconsider(case_id, canvas_id, chosen, skip=[anchor_id])
    return True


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


# What the user and the automatic tracing keep on a record, by the record: a new reading of its original
# withdraws the record with it (forget_flows) and brings it back on the record that took its place (carry).
_KEPT = {"trace_requests": "canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn",
         "trace_pending": "canvas_id,anchor_id,direction,reason,candidate_ids",
         "trace_judgments": "anchor_id,direction,chosen_id,anchor_identity,chosen_identity,judged_at,state",
         "untracked_flows": "canvas_id,flow_id",
         "trace_verifications": "flow_id,receipt_json"}
HELD = tuple("reread_" + table for table in _KEPT)


def hold(case_id):
    """Before a new reading withdraws the old one: the case's tracing state as it stands."""
    for table, columns in _KEPT.items():
        db.x(f"create temp table reread_{table} as select {columns} from {table} where case_id=?", [case_id])
    # What is withdrawn and written on the way is followed once, by the refresh after it.
    db.x("update trace_status set basis=null where case_id=?", [case_id])


def carry(case_id):
    """After a new reading wrote its records (``reread_pairs``: old, new, same facts): the held steps, dots,
    judgments, removals and checks against the original go on the records that took the place of theirs.

    A step keeps its question, never its answer: the case waits and the refresh decides it on the new
    records. A judgment stays only where its anchor and every chosen record state the same facts; otherwise
    it sleeps, visibly. A local answer (``route_receipt_json``) named the old rows: it is asked again."""
    if not any(db.q_raw(f"select 1 from {table} limit 1") for table in HELD):
        return
    from collections import defaultdict
    held = {table: db.q_raw(f"select * from reread_{table}") for table in _KEPT}
    named = {int(flow) for row in held["trace_requests"] for flow in (row["anchor_id"], *json.loads(row["drawn_ids"]))} | {
        int(flow) for row in held["trace_pending"] for flow in (row["anchor_id"], *json.loads(row["candidate_ids"]))} | {
        row[key] for row in held["trace_judgments"] for key in ("anchor_id", "chosen_id")} | {
        row["flow_id"] for row in held["untracked_flows"]}
    checks = [(row["flow_id"], json.loads(row["receipt_json"])) for row in held["trace_verifications"]]
    named |= {int(flow) for old, receipt in checks for flow in (old, receipt.get("anchor_id")) if flow}
    successors, same = defaultdict(list), set()
    for row in db.q_raw("""select old_id,new_id,bool_and(same_pair) same_pair from reread_pairs
            where old_id in (select unnest(?::bigint[])) group by old_id,new_id order by old_id,same_pair desc,new_id""",
                        [sorted(named)]):
        successors[row["old_id"]].append(row["new_id"])
        if row["same_pair"]:
            same.add((row["old_id"], row["new_id"]))
    present = {row["id"] for row in db.q_raw("select id from flows where case_id=? and id in (select unnest(?::bigint[]))",
                                             [case_id, sorted(named | {new for news in successors.values() for new in news})])}
    # A record of another original keeps its own identity.
    follow = {old: [new for new in successors.get(old, [old]) if new in present] for old in named}
    canvases = {0} | {row["id"] for row in db.q_raw("select id from canvases where case_id=?", [case_id])}

    def ids(text):
        return {new for old in json.loads(text) for new in follow[int(old)]}

    def unchanged(old):
        return old in present and old not in successors or bool(follow[old]) and (old, follow[old][0]) in same
    from . import trace_review
    # A check is of the original row: it holds for the record that has this row now and states the same facts.
    trace_review.carry_verifications(case_id, [
        (follow[old][0], next(iter(follow[int(receipt["anchor_id"])]), None) if receipt.get("anchor_id") else None, receipt)
        for old, receipt in checks if old in successors and unchanged(old)])
    for row in held["untracked_flows"]:
        if row["canvas_id"] in canvases:
            removed(case_id, row["canvas_id"], follow[row["flow_id"]])
    for row in held["trace_requests"]:
        if row["canvas_id"] not in canvases or not follow[row["anchor_id"]]:
            continue
        key = [case_id, row["canvas_id"], follow[row["anchor_id"]][0], row["direction"]]
        now = db.q_raw("""select drawn_ids,origin from trace_requests
            where case_id=? and canvas_id=? and anchor_id=? and direction=?""", key)
        db.x("""insert or replace into trace_requests(case_id,canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn)
                values (?,?,?,?,?,?,?)""",
             [*key, json.dumps(sorted(ids(row["drawn_ids"]) | {flow for item in now for flow in json.loads(item["drawn_ids"])})),
              "user" if "user" in (row["origin"], *(item["origin"] for item in now)) else "auto", row["withdrawn"]])
    # The question of an anchor that reads otherwise is no reason to keep what its step drew (``rederive``).
    asked = {(row["canvas_id"], row["anchor_id"], row["direction"]) for row in held["trace_requests"]
             if row["drawn_ids"] != "[]" and not unchanged(row["anchor_id"])}
    for row in held["trace_pending"]:
        if row["reason"] == "destination_withdrawn" and not unchanged(row["anchor_id"]):
            continue  # The lost destination was a question about the old facts alone.
        if (row["canvas_id"] in canvases and follow[row["anchor_id"]]
                and (row["canvas_id"], row["anchor_id"], row["direction"]) not in asked):
            db.x("""insert or ignore into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
                    values (?,?,?,?,?,?)""", [case_id, row["canvas_id"], follow[row["anchor_id"]][0], row["direction"],
                                              row["reason"], json.dumps(sorted(ids(row["candidate_ids"])))])
    judgments = defaultdict(list)
    for row in held["trace_judgments"]:
        if follow[row["anchor_id"]]:
            judgments[(follow[row["anchor_id"]][0], row["direction"])].append(row)
    for (anchor_id, direction), rows in judgments.items():
        # Judgments of two records now one do not answer for each other.
        stands = len({row["anchor_id"] for row in rows}) == 1 and all(
            row["state"] == "active" and unchanged(row["anchor_id"]) and unchanged(row["chosen_id"]) for row in rows)
        db.x("delete from trace_judgments where case_id=? and anchor_id=? and direction=?", [case_id, anchor_id, direction])
        identities = _identities(case_id, [anchor_id, *(follow[row["chosen_id"]][0] for row in rows)]) if stands else {}
        for row in rows:
            chosen_id = follow[row["chosen_id"]][0] if follow[row["chosen_id"]] else 0
            db.x("""insert or ignore into trace_judgments(case_id,anchor_id,direction,chosen_id,anchor_identity,chosen_identity,
                    judged_at,state) values (?,?,?,?,?,?,?,?)""",
                 [case_id, anchor_id, direction, chosen_id,
                  json.dumps(identities[anchor_id]) if stands else row["anchor_identity"],
                  json.dumps(identities[chosen_id]) if stands else row["chosen_identity"], row["judged_at"],
                  "active" if stands else "dormant"])
    mark_stale(case_id)


def _judgments(case_id, anchor_ids):
    """The judgments of these anchors by ``(anchor, direction)``: ``{"state", "chosen", "anchor"}``.

    An answer belongs to the payment, whichever of its records (``_same_payment``) it was given at (``anchor``): each of
    them reads the same one. Records answered apart and known as one payment only later sleep where the answers differ.
    A judgment sleeps once marked so, or when its anchor or a chosen record is
    gone or no longer the row it named; nothing here wakes it."""
    anchor_ids = sorted({int(anchor) for anchor in anchor_ids})
    if not anchor_ids or not db.q_raw("select 1 from trace_judgments where case_id=? limit 1", [case_id]):
        return {}
    given = {}
    for row in db.q(f"""with asked as (select unnest(?::bigint[]) id), same as (select id,id mate from asked
              union select a.flow_id,m.flow_id from {ledger_navigation.SAME_PAYMENT} a join {ledger_navigation.SAME_PAYMENT} m
                on m.case_id=a.case_id and m.kept_id=a.kept_id where a.case_id=? and a.flow_id in (select id from asked))
            select s.id,j.anchor_id,j.direction,j.chosen_id,j.anchor_identity,j.chosen_identity,j.state,j.judged_at
            from same s join trace_judgments j on j.case_id=? and j.anchor_id=s.mate order by s.id,j.anchor_id,j.direction,j.chosen_id""",
                    [anchor_ids, case_id, case_id]):
        given.setdefault((row["id"], row["direction"]), {}).setdefault(row["anchor_id"], []).append(row)
    result, rows = {}, []
    for (asked, direction), answers in given.items():
        # The anchor chosen says that no record shows it.
        said = {anchor: sorted(asked if row["chosen_id"] == anchor else row["chosen_id"] for row in kept)
                for anchor, kept in answers.items()}
        last = max(answers, key=lambda anchor: (max(row["judged_at"] for row in answers[anchor]), anchor == asked, anchor))
        result[asked, direction] = {"state": "active" if all(one == said[last] for one in said.values()) else "dormant",
                                    "chosen": said[last], "anchor": last}
        rows += answers[last]
    for row in rows:
        entry = result[row["id"], row["direction"]]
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
    with ledger_navigation.one_reading():
        return _decide(case_id, account, anchor, direction, canvas_id)


def _withdrawn_destination():
    return {"status": "pending", "rule": "destination_withdrawn", "rows": [], "candidates": []}


def _decide(case_id, account, anchor, direction, canvas_id):
    judgment = _judgments(case_id, [anchor["id"]]).get((int(anchor["id"]), direction))
    if judgment is None:
        decision = ledger_navigation.proven(case_id, account, anchor, direction)
        # The first withdrawal pass emptied drawn_ids. A second pass (e.g. a change
        # to the surviving credit's source links) must not turn that loss into
        # "no record". A new answer or competitor always takes precedence.
        if (canvas_id is not None and decision["status"] == "none" and not decision.get("rule")
                and db.q_raw("""select 1 from trace_pending where case_id=? and canvas_id=? and anchor_id=?
                    and direction=? and reason='destination_withdrawn'""", [case_id, canvas_id, anchor["id"], direction])):
            return _withdrawn_destination()
        if canvas_id is not None and direction == "target" and decision["status"] == "pending":
            from .decisions import trace_route
            receipt = route_receipt(case_id, canvas_id, anchor["id"], reread=True)
            if receipt is None:
                receipt = trace_route.direct_result(case_id, canvas_id, anchor, decision)
            if receipt:
                return ledger_navigation.check_returns(case_id, account, _with_route(decision, receipt))
        return decision
    if judgment["state"] == "dormant":
        db.x("update trace_judgments set state='dormant' where case_id=? and anchor_id=? and direction=?",
             [case_id, judgment["anchor"], direction])
        return {"status": "pending", "rule": JUDGMENT_GONE, "rows": [], "candidates": []}
    rows = db.q("""select * from effective_flows_among(?,?)
        order by trade_time,id""", [case_id, [flow for flow in judgment["chosen"] if flow != int(anchor["id"])]])
    return {"status": "judged", "rule": "user_judgment", "rows": rows, "candidates": rows}


def route_receipt(case_id, canvas_id, anchor_id, *, reread=False):
    """A committed local answer, never inferred from a model attempt or a field verification."""
    rows = db.q_raw("""select route_receipt_json from trace_requests where case_id=? and canvas_id=?
        and anchor_id=? and direction='target' and route_receipt_json is not null""", [case_id, canvas_id, anchor_id])
    if rows:
        from .. import analysis_snapshot
        from .decisions import trace_route
        receipt = json.loads(rows[0]["route_receipt_json"])
        if receipt["policy"] == trace_route.POLICY and not (receipt.get("judged") and party_refused(case_id, receipt["judged"])):
            revision = analysis_snapshot.revision(case_id)
            if reread or receipt["analysis_revision"] != revision:
                receipt = trace_route.revalidate(case_id, anchor_id, revision, receipt)
            # A review can read a saved route before the scheduled refresh.
            # The writer checks its candidate rows directly in _decide.
            if (not reread and receipt and receipt["result"] == "destination"
                    and _route_disputed(case_id, list(map(int, receipt["row_ids"])))):
                return None
            return receipt


def _route_disputed(case_id, ids):
    rows = db.q_raw("""select id,self_account,payer_account,payee_account,trade_no,trade_time,trade_time_utc,currency,amount
        from effective_visible_flows_among(?,?)""", [case_id, ids])
    if not rows or len(rows) != len(ids):
        return True
    account = rows[0]["payer_account"]
    return (not account or any(row["payer_account"] != account or row["self_account"] != account for row in rows)
            or ledger_navigation.return_disputes(case_id, account, rows))


def _with_route(decision, receipt):
    if receipt["row_ids"] != [str(row["id"]) for row in decision["candidates"]]:
        return decision
    if receipt["result"] == "destination":
        decision = {**decision, "status": "proven", "rule": "verified_balance_route", "rows": decision["candidates"]}
    return {**decision, "_route": receipt}


def publish_route(case_id, canvas_id, anchor_id, receipt, verdicts):
    """Commit under the queue transaction. A range draws nothing; its dot goes only when nothing is left to decide."""
    from . import trace_review
    ids = list(map(int, receipt["row_ids"]))
    if _fold_mates(case_id, [anchor_id, *ids]) & _removed(case_id, canvas_id):
        return False
    if receipt["result"] == "destination":
        decision = {"status": "proven", "rule": "verified_balance_route", "rows": [{"id": key} for key in ids],
                    "_route": receipt}
        if _route_disputed(case_id, ids):
            return False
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
        if range_settled(decision := {"status": "pending", "_route": receipt}):
            record(case_id, canvas_id, anchor_id, "target", decision)
    trace_review._store_verification(case_id, *(verdicts[key] for key in ids))
    return True


def removed(case_id, canvas_id, flow_ids):
    """The user took these records off the canvas: no automatic step puts them back."""
    if flow_ids:
        db.x("""insert or ignore into untracked_flows(case_id,canvas_id,flow_id)
                select ?,?,unnest(?::bigint[])""", [case_id, canvas_id, sorted(set(map(int, flow_ids)))])


def restored(case_id, canvas_id, flow_ids):
    """The user put these records on the canvas again. Returns those the user had taken off it."""
    if not flow_ids:
        return []
    key = [case_id, canvas_id, sorted(set(map(int, flow_ids)))]
    where = "from untracked_flows where case_id=? and canvas_id=? and flow_id in (select unnest(?::bigint[]))"
    back = [row["flow_id"] for row in db.q_raw(f"select flow_id {where}", key)]
    if back:
        db.x(f"delete {where}", key)
    return back


def _same_payment(case_id, ids):
    """The records and every record known to be the same payment as one of them. Payments and receipts only equal in
    number (``ledger_navigation.GROUPED``) are not told apart: an answer about one says nothing of another."""
    ids = sorted(set(map(int, ids)))
    return set(ids) | {row["flow_id"] for row in db.q_raw(f"""select m.flow_id from {ledger_navigation.SAME_PAYMENT} a
        join {ledger_navigation.SAME_PAYMENT} m on m.case_id=a.case_id and m.kept_id=a.kept_id
        where a.case_id=? and a.flow_id in (select unnest(?::bigint[]))""", [case_id, ids])} if ids else set()


def _fold_mates(case_id, ids):
    """The records and every record counted as one with one of them (a two-ledger mirror, a same-side fold): what the
    canvas shows once. Not evidence of which record is another's other side (``ledger_navigation.SAME_PAYMENT``)."""
    ids = sorted(set(map(int, ids)))
    mates = {row["flow_id"] for row in db.q("""select m.flow_id from fact_fold_members m join fact_fold_members a
            on a.case_id=m.case_id and a.kept_id=m.kept_id where a.case_id=? and a.flow_id in (select unnest(?::bigint[]))""",
                                             [case_id, ids])} if ids else set()
    return set(ids) | mates


def _anchor(row):
    precise = row.pop("_precise_time")
    row["trade_time"] = row.get("trade_time_original") or precise
    return row


# The next steps an owed drawing takes, found once for many chunks: every chunk decides REFRESH_CHUNK of them, and
# finding them reads the whole ledger of each main account. {case: (what they were found from, registered, steps, all)}
_found = {}
FOUND_STEPS = 2000


def _found_from(case_id, batch_id, named, mains):
    return _generation(case_id), batch_id, tuple(named), tuple(mains)


def _keep_steps(case_id, batch_id, named, mains, registered, ordered):
    _found[case_id] = _found_from(case_id, batch_id, named, mains), frozenset(registered), ordered[:FOUND_STEPS], len(ordered)


def _found_steps(case_id, batch_id, named, mains, registered):
    """``(steps, number)`` still to register of those an earlier chunk found, or None where they are found anew: the
    ledger or the main accounts changed, a registered step was given up, or the steps kept are used up. It rests on
    every write that changes what ``_new_steps`` reads issuing a new revision or changing the main accounts."""
    source, before, steps, number = _found.get(case_id, (None, frozenset(), (), 0))
    waiting = [row for row in steps if int(row["id"]) not in registered]
    if not waiting or not before <= registered or source != _found_from(case_id, batch_id, named, mains):
        _found.pop(case_id, None)
        return None
    return waiting, number - len(steps) + len(waiting)


def _new_steps(case_id, batch_id, named, mains, registered):
    """The inflows that touch the batch (``between_mains``) and could start a step not registered yet, in the order of
    their content."""
    considered = _fold_mates(case_id, [row["id"] for row in db.q(
        f"""select id from flows where case_id=? and batch_id=? union select id from {scoped_flows.of(case_id, named)}
           where payer_account in (select unnest(?::varchar[])) or payee_account in (select unnest(?::varchar[]))""",
        [case_id, batch_id, named, named])])
    if not considered:
        return []
    related = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows_among(?,?) f
        where f.payee_account in (select unnest(?::varchar[]))
          and f.payer_account is distinct from f.payee_account""", [case_id, sorted(considered), mains])]
    credits = {int(row["id"]): row for row in related
               if row["self_account"] == row["payee_account"] or not row["self_account"]}
    # A payment between main accounts, in whichever ledger it is read: the step
    # that may carry it starts at the payer's last inflow before it.
    credits.update(_last_inflows(case_id, [row for row in related if row["payer_account"] in mains]))
    possible = _possible_steps(case_id, credits, mains)
    # Content order, never import IDs: every step is decided on its own anyway.
    return sorted((row for key, row in credits.items() if key in possible and key not in registered), key=lambda row: (
        str(row["trade_time"]), str(row["amount"]), row["payer_account"] or "", row["payee_account"] or "",
        row.get("trade_no") or "", int(row["id"])))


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
    registered = {row["anchor_id"] for row in db.q(
        "select anchor_id from trace_requests where case_id=? and canvas_id=0 and direction='target'", [case_id])}
    found = None if owe else _found_steps(case_id, batch_id, named, mains, registered)
    if found is None:
        ordered = _new_steps(case_id, batch_id, named, mains, registered)
        waiting = len(ordered)
        if not owe and waiting > limit and _generation(case_id) is not None:
            _keep_steps(case_id, batch_id, named, mains, registered, ordered)
    else:
        ordered, waiting = found
    if not ordered:
        return nothing
    if owe and waiting > limit:
        # Owed, never dropped: the refresh completes it in chunks (High 1).
        _owe(case_id, batch_id, import_id, accounts)
        return {"added": [], "skipped": waiting, "remaining": waiting}
    chunk = [dict(credit) for credit in ordered[:limit]]
    if waiting <= limit:
        _found.pop(case_id, None)
    removed = _removed(case_id, 0)
    main_set = set(mains)
    with ledger_navigation.one_reading():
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
    return {"added": sorted(added), "skipped": None, "remaining": waiting - len(chunk)}


# Drawing owed by a change that is no import (a withdrawal, a main account marked or unmarked):
# it names accounts only, never a batch, so that a package carries it (High of the review of d1151cd).
ACCOUNTS_ONLY = 0


def _owe(case_id, batch_id, import_id, accounts):
    """Keep drawing owed for a batch (or ACCOUNTS_ONLY), adding to what is owed already."""
    before = db.q("select accounts from trace_unfinished where case_id=? and batch_id=?", [case_id, int(batch_id)])
    named = set(filter(None, accounts)) | {account for row in before for account in json.loads(row["accounts"])}
    db.x("insert or replace into trace_unfinished(case_id,batch_id,import_id,accounts) values (?,?,?,?)",
         [case_id, int(batch_id), import_id, json.dumps(sorted(named))])


def main_accounts(case_id):
    return {row["account"] for row in db.q("select account from effective_main_accounts where case_id=?", [case_id])}


def mains_changed(case_id, accounts):
    """Main accounts were marked or unmarked: register and decide again as an import does (Mid of the
    review of d1151cd). The automatic steps are decided again, those of an account no longer main or
    paid to one are taken off; the marked accounts' steps are registered. The steps the user traced from an
    account marked now are decided again too: no change was followed for them while it was none. Past the limit, the whole
    case waits for the background refresh. Returns how many automatic steps it took off."""
    accounts = sorted(set(filter(None, accounts)))
    if not accounts:
        return 0
    marked = main_accounts(case_id) & set(accounts)
    steps = [row for row in db.q(f"""select r.canvas_id,r.anchor_id,r.direction,r.origin,case when r.direction='target'
            then a.payee_account else a.payer_account end account from trace_requests r
        join {_anchors(case_id)} a on a.id=r.anchor_id where r.case_id=?""", [case_id])
        if row["origin"] == "auto" or row["account"] in marked]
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


def mains_marked(case_id, accounts):
    """An import marked these accounts main, which they were not: the automatic steps registered on them, or on an
    account that pays them, are decided again, since nothing of the batch need reach those (``between_mains`` leaves
    a registered step alone). Past the limit the whole case waits for the background refresh. Returns how many
    automatic steps it took off the canvas."""
    if not accounts:
        return 0
    accounts = sorted(accounts)
    steps = db.q(f"""select r.canvas_id,r.anchor_id,r.direction,a.payee_account account from trace_requests r
        join {_anchors(case_id)} a on a.id=r.anchor_id
        where r.case_id=? and r.origin='auto' and (a.payee_account in (select unnest(?::varchar[])) or a.payee_account in
            (select payer_account from {scoped_flows.of(case_id, accounts)} where payee_account in (select unnest(?::varchar[]))))""",
                 [case_id, accounts, accounts])
    return rederive(case_id, {row["account"] for row in steps}, limit=BATCH_STEP_LIMIT,
                    only={(row["canvas_id"], row["anchor_id"], row["direction"]) for row in steps}) if steps else 0


def clone(case_id, canvas_id, new_id):
    """A canvas saved as another carries its steps, dots and removals: a ledger change decides them there too."""
    db.x("""insert or ignore into trace_requests(case_id,canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn,route_receipt_json)
            select case_id,?,anchor_id,direction,drawn_ids,origin,withdrawn,route_receipt_json from trace_requests
            where case_id=? and canvas_id=?""", [new_id, case_id, canvas_id])
    db.x("""insert or ignore into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
            select case_id,?,anchor_id,direction,reason,candidate_ids from trace_pending where case_id=? and canvas_id=?""",
         [new_id, case_id, canvas_id])
    db.x("insert or ignore into untracked_flows(case_id,canvas_id,flow_id) select case_id,?,flow_id from untracked_flows "
         "where case_id=? and canvas_id=?", [new_id, case_id, canvas_id])


def _removed(case_id, canvas_id):
    return {row["flow_id"] for row in db.q(
        "select flow_id from untracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}


def _barred(decision):
    """A step another ledger's records keep from being proven (``ledger_navigation.OTHER_LEDGER``)."""
    return decision["status"] == "pending" and decision.get("note") == ledger_navigation.OTHER_LEDGER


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
    found = {row["id"] for row in db.q(f"""select f.id from effective_visible_flows_among(?,?) f where {counterparty.SQL_DRAWABLE}""", [case_id, draw])}
    db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
            select ?,unnest(?::bigint[]),?""", [case_id, sorted(found), canvas_id])
    return found


def _may_stand(clock):
    """The first and last moment a record stored at ``clock`` may have come, whatever its source states of it: its
    minute, or its day when no time of day is stored."""
    if clock.time() == time.min:
        return clock, datetime.combine(clock.date(), time.max)
    return clock.replace(second=0, microsecond=0), clock.replace(second=59, microsecond=999_999)


# Ledgers of many accounts are read together, up to about so many records at a time.
LEDGERS_AT_ONCE = 200_000


def _together(case_id, accounts):
    """The accounts in groups whose ledgers are read by one query: each query computes the names of its records anew, so
    that one for every account of a case with hundreds of main accounts took most of an import. A group of too many
    records is halved, down to single accounts; they are counted as they are read, also those printed by card number."""
    accounts, groups = sorted(accounts), []
    waiting = [accounts[at:at + scoped_flows.MANY_ACCOUNTS] for at in range(0, len(accounts), scoped_flows.MANY_ACCOUNTS)][::-1]
    while waiting:
        group = waiting.pop()
        if len(group) > 1 and db.q_raw("select count(*) n from account_flow_ids(?,?)", [case_id, group])[0]["n"] > LEDGERS_AT_ONCE:
            waiting += [group[len(group) // 2:], group[:len(group) // 2]]
        else:
            groups.append(group)
    return groups


def _last_inflows(case_id, payments):
    """For each payment, its payer's own-ledger inflows that may be the last before it, by ID: back to the latest
    that certainly came before it, and those of that one's own day."""
    from bisect import bisect_right
    from collections import defaultdict
    from app import transaction_time
    by_payer = defaultdict(list)
    for row in payments:
        by_payer[row["payer_account"]].append(row)
    found = set()
    for accounts in _together(case_id, by_payer):
        received = defaultdict(list)
        for row in scoped_flows.found_of(case_id, accounts, [("""select f.id,f.payee_account,f.trade_time_utc,f.trade_time_original,
                cast(trade_time as varchar) _precise_time from {flows} f where payee_account in (select unnest(?::varchar[]))
              and (self_account=payee_account or coalesce(self_account,'')='')
              and payer_account is distinct from payee_account and trade_time is not null""", [accounts])]):
            clock = transaction_time.clock(_anchor(row))
            if clock is not None:
                received[row["payee_account"]].append((clock, int(row["id"])))
        for account in accounts:
            inflows = sorted(received[account])
            clocks = [clock for clock, _ in inflows]
            # Payments that may stand at the same moments have the same last inflows (none is an inflow of its own payer).
            for paid in {_may_stand(at) for at in map(transaction_time.clock, by_payer[account]) if at is not None}:
                latest = None
                for position in reversed(range(bisect_right(clocks, paid[1]))):
                    if latest and clocks[position] < latest:
                        break
                    found.add(inflows[position][1])
                    # One stored without a time of day stands first in its day, and may have come last.
                    if latest is None and _may_stand(clocks[position])[1] < paid[0]:
                        latest = datetime.combine(clocks[position].date(), time.min)
    return {int(row["id"]): _anchor(row) for row in db.q(
        "select f.*,cast(trade_time as varchar) _precise_time from effective_flows_among(?,?) f", [case_id, sorted(found)])} if found else {}


def _possible_steps(case_id, credits, mains):
    """The inflows that could start a step between main accounts (M3, Mid 2 of the review of 88545dc).

    An inflow can when its account pays another main account in its currency
    within the destination rule's own window: before its next inflow of that
    currency arrives. One whose window holds no such payment is not
    registered; a withdrawal that empties the inflows between registers it
    then (``forget_flows``). Records of one time are not ordered here, for the ledger's balances may place them
    (``ledger_navigation._proven``): an outflow at the inflow's time or at the next one's counts, an inflow at
    its time does not close the search."""
    from bisect import bisect_left
    from collections import defaultdict
    from app import transaction_time
    by_account = defaultdict(list)
    for key, row in credits.items():
        by_account[row["payee_account"]].append((key, row))
    found, main_set = set(), set(mains)

    def ledgers():
        """Each account with the records of its own ledger that arrive there or leave for another main account, in time order."""
        for accounts in _together(case_id, by_account):
            held = {account: [] for account in accounts}
            clock = transaction_time.sql_clock("f")
            rows = scoped_flows.found_of(case_id, accounts, [(f"""select f.id,f.payer_account,f.payee_account,f.self_account,f.currency,
                    f.trade_time_utc,cast({clock} as varchar) trade_time from {{flows}} f
                where (payee_account in (select unnest(?::varchar[])) and (self_account=payee_account or coalesce(self_account,'')='')
                    or payer_account in (select unnest(?::varchar[])) and (self_account=payer_account or coalesce(self_account,'')='')
                       and payee_account in (select unnest(?::varchar[])))
                  and payer_account is distinct from payee_account and {clock} is not null""", [accounts, accounts, mains])])
            for row in rows:
                row["_clock"] = transaction_time.clock(row)
            rows.sort(key=lambda row: (row["_clock"], row["id"]))
            for row in rows:
                own = row["self_account"] or ""
                if (account := row["payee_account"]) in held and own in ("", account):
                    held[account].append(row)
                # One that names no own side stands in the ledgers of both its ends.
                if (account := row["payer_account"]) in held and own in ("", account) and row["payee_account"] in main_set:
                    held[account].append(row)
            for account in accounts:
                yield account, held.pop(account)
    for account, ledger in ledgers():
        items = by_account[account]
        # Only records of the credit's currency bear on its step (L1).
        events, own = defaultdict(list), {}
        for row in ledger:
            clock = own[row["id"]] = row["_clock"]
            events[row["currency"]].append((clock, _may_stand(clock)[1], row["payer_account"] == account, row["id"]))
        clocks = {currency: [event[0] for event in rows] for currency, rows in events.items()}

        def pays(currency, first, last, key):
            closes = None
            rows = events.get(currency, ())
            for index in range(bisect_left(clocks.get(currency, ()), datetime.combine(first.date(), time.min)), len(rows)):
                clock, end, outflow, flow_id = rows[index]
                if closes and clock > closes:
                    break
                if end < first or flow_id == key:
                    continue
                if outflow:
                    return True
                if closes is None and clock > last:
                    closes = end
            return False
        # Equal credits have one answer, which is read once: a payroll or a till writes thousands in one minute.
        # The credit's own record closes nothing, and could only where the ledger has it later than the credit itself.
        answers = {}
        for key, credit in items:
            at = transaction_time.clock(credit)
            if at is None:
                continue
            first, last = _may_stand(at)
            asked = (credit.get("currency"), first, last, key if own.get(key, last) > last else None)
            if asked not in answers:
                answers[asked] = pays(*asked)
            if answers[asked]:
                found.add(key)
    return found


def rejudge(case_id, anchors):
    """Decide again the dots of ``(canvas, anchor, direction)``.

    Nothing is drawn: the anchor keeps its dot while its step stays
    undecided, with the reason the rule gives now (shown while the anchor is
    on its canvas), and with the records its review showed still among its
    candidates."""
    with ledger_navigation.one_reading():
        _rejudge(case_id, sorted(set(anchors)))


def _rejudge(case_id, anchors):
    # A destination drawn from an anchor the user took off since is decided when the anchor is back
    # (``reconsider``), against the question it came with: until then the question stays as it is.
    away = {(row["canvas_id"], row["anchor_id"], row["direction"]) for row in db.q(f"""select r.canvas_id,r.anchor_id,r.direction
        from trace_requests r join {_anchors(case_id)} s on s.id=r.anchor_id
        join effective_main_accounts m on m.case_id=r.case_id
            and m.account=case when r.direction='target' then s.payee_account else s.payer_account end
        where r.case_id=? and r.origin='user' and r.drawn_ids<>'[]' and not exists(select 1 from tracked_flows t
            where t.case_id=r.case_id and t.canvas_id=r.canvas_id and t.flow_id=r.anchor_id)""", [case_id])} if anchors else set()
    for canvas_id, anchor_id, direction in anchors:
        if (canvas_id, anchor_id, direction) in away:
            continue
        before = db.q("select reason,candidate_ids from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
                      [case_id, canvas_id, anchor_id, direction])
        db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
             [case_id, canvas_id, anchor_id, direction])
        rows = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows_among(?,[?::bigint]) f""", [case_id, anchor_id])]
        if not rows:
            continue
        shown = db.q("""select id from effective_flows_among(?,?)""",
                     [case_id, sorted({int(item) for row in before for item in json.loads(row["candidate_ids"])})])
        anchor = rows[0]
        account = anchor["payer_account" if direction == "source" else "payee_account"]
        if not account or not db.q("select 1 from effective_main_accounts where case_id=? and account=?", [case_id, account]):
            continue
        decision = decide(case_id, account, anchor, direction)
        if (before and before[0]["reason"] == "destination_withdrawn"
                and decision["status"] == "none" and not decision.get("rule")):
            decision = _withdrawn_destination()
        if decision["status"] == "pending":
            record(case_id, canvas_id, anchor_id, direction, decision, shown)


def requested(case_id, canvas_id, anchor_id, direction, decision, origin="user"):
    """A traced step, kept with the records its decision drew, so that a ledger change decides it again (M1).

    The records the decision draws that were not already on the canvas by the
    user's hand are its own (``drawn_ids``). One that another step drew is
    its own too, so that it stays when that step goes, whichever came first. When it no longer draws one of
    them, that record leaves the canvas, unless another traced step on the
    canvas draws it or it is the anchor of one: the canvas is the current
    decisions plus what the user did, whatever the order of events (Mid 2).
    A step of the automatic tracing between main accounts (``origin`` 'auto',
    High 2 of the re-review) drew its inflow too, and takes it back with the
    rest; a step the user traced stays the user's. An automatic step that
    drew and no longer does because its decision changed keeps why
    (``withdrawn``, Mid 2 of the review of 2a9c0a7): returns True then, to be told to the user. Call
    it before drawing the decision's records."""
    _begin(case_id)
    before = db.q("""select drawn_ids,origin,withdrawn from trace_requests where case_id=? and canvas_id=? and anchor_id=?
        and direction=?""", [case_id, canvas_id, int(anchor_id), direction])
    old = set(json.loads(before[0]["drawn_ids"])) if before else set()
    origin = "user" if origin == "user" or before and before[0]["origin"] == "user" else "auto"
    tracked = {row["flow_id"] for row in db.q(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}
    rows = {int(row["id"]) for row in decision["rows"]} if decision["status"] in ("proven", "judged") else set()
    if origin == "auto" and decision["status"] in ("proven", "judged"):
        rows.add(int(anchor_id))
    others = db.q("""select anchor_id,drawn_ids,origin from trace_requests where case_id=? and canvas_id=?
        and not (anchor_id=? and direction=?)""", [case_id, canvas_id, int(anchor_id), direction])
    shared = {flow for row in others for flow in json.loads(row["drawn_ids"])}
    drawn = {flow for flow in rows if flow not in tracked or flow in old or flow in shared}
    keep = ({int(anchor_id)} if origin == "user" else set()) | {
        row["anchor_id"] for row in others if row["origin"] == "user"} | {
        flow for row in others for flow in json.loads(row["drawn_ids"])}
    retract = sorted(old - drawn - keep)
    if retract:
        db.x("delete from tracked_flows where case_id=? and canvas_id=? and flow_id in (select unnest(?::bigint[]))",
             [case_id, canvas_id, retract])
    gone = bool(old) and not drawn and decision["status"] not in ("proven", "judged")
    withdrew = origin == "auto" and gone
    withdrawn = (decision.get("rule") or decision["status"]) if withdrew else \
        before[0]["withdrawn"] if before and not drawn else None
    route = decision.get("_route")
    db.x("""insert or replace into trace_requests(case_id,canvas_id,anchor_id,direction,drawn_ids,origin,withdrawn,route_receipt_json)
            values (?,?,?,?,?,?,?,?)""",
         [case_id, canvas_id, int(anchor_id), direction, json.dumps(sorted(drawn)), origin, withdrawn,
          json.dumps(route, ensure_ascii=False) if route else None])
    _current(case_id)
    # What the rule drew for a step of the user's own is said too where an equal amount is no longer proof.
    return withdrew or gone and decision.get("rule") in (
        ledger_navigation.SHARED, ledger_navigation.SUM_ALONE, ledger_navigation.PAYMENT_RETURNED)


def _generation(case_id):
    """The case-write generation (``analysis_snapshot``): every write that can change what a step was
    decided on, an import, a withdrawal, a re-read, a same-pair answer or a joined account, issues another."""
    rows = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    return rows[0]["revision"] if rows else None


def _traced(case_id):
    return bool(db.q_raw("""select 1 from trace_requests where case_id=? union all select 1 from trace_pending where case_id=?
        union all select 1 from trace_judgments where case_id=? limit 1""", [case_id, case_id, case_id]))


def _begin(case_id):
    """Before a step or dot is written: the first of a case rests on the ledger as it stands."""
    if not _traced(case_id):
        from app import analysis_snapshot
        analysis_snapshot.revision(case_id)  # issues the first generation of a case that has none
        _current(case_id)
        settle(case_id)


def _current(case_id):
    """A case whose tracing state is being decided by this rule carries its version and the ledger it read."""
    db.x("insert or ignore into trace_status(case_id,policy,stale,basis) values (?,?,false,?)",
         [case_id, TRACE_POLICY, _generation(case_id)])


def follows_ledger(case_id):
    """Whether every step and dot of the case was decided on the ledger as it stands."""
    if not _traced(case_id):
        return True
    row = db.q_raw("select basis from trace_status where case_id=?", [case_id])
    return bool(row) and row[0]["basis"] == _generation(case_id)


def settle(case_id):
    """The writer of the current generation decided again every step it could reach: the rest stand."""
    db.x("update trace_status set basis=? where case_id=?", [_generation(case_id), case_id])


# What answers changed since the steps were decided, by case: {"before", "after"} (generations), "changed" and
# "moved" (``_differ``). Read and written under the writers' lock; worth nothing once the case was written otherwise.
_reach = {}
# The cases an answer is being followed for, under the same lock.
_following = set()


@contextlib.contextmanager
def following(case_id):
    """Around the whole transaction of an answer that joins or parts records of the case, by the user or a
    model: the steps it can reach are decided again once it stands.

    What changed is read, not inferred: the records of the traced and main accounts, with their ends, fold,
    event and sources, and the cards tied to them, before and after. An answer can move records it does not
    name. The answer never fails for its tracing: all of that is outside its transaction, and until it is done
    the case waits. Entered within a transaction (whose owner did not enter it first), it reads nothing, since a
    failure there would undo the answer: the case waits and the background decides all of it after the commit."""
    with db._lock:
        former = _generation(case_id)
        if case_id in _following:
            yield
            return
        if getattr(db._transaction_state, "depth", 0):
            yield
            if _generation(case_id) != former:
                refresh_later(case_id)
            return
        reach = watched = None
        try:
            reach = _reach.get(case_id)
            if reach is None or reach["after"] != former:
                reach = None if needs_refresh(case_id) else {"before": former, "changed": [], "moved": set()}
            watched = reach and watch(case_id, waiting=True)
        except Exception as error:
            reach = None
            _follow_failed(case_id, error)
        _following.add(case_id)
        try:
            yield
        except BaseException:
            unwatch()
            raise
        finally:
            _following.discard(case_id)
        try:
            if _generation(case_id) == former:
                return
            moved = None
            try:
                if reach is not None:
                    changed, ends = _differ(case_id, watched)
                    reach["changed"] += changed
                    reach["moved"] |= ends
                    reach["after"] = _generation(case_id)
                    _reach[case_id] = reach
                    moved = reach["moved"]
                    from . import upgrade_reread
                    # The user does not wait for the steps of a large case.
                    if not upgrade_reread.large_write(case_id) and _catch_up(case_id, report=False):
                        return
            except _Ending:
                pass
            except Exception as error:
                moved = None
                _follow_failed(case_id, error)
            _leave(case_id, moved)
        except Exception as error:
            _follow_failed(case_id, error)
        finally:
            unwatch()


@contextlib.contextmanager
def importing(case_id):
    """Held by an import from before its write until its steps are decided, under the writers' lock: gives what
    ``follow_rest`` compares with, or None where the case is decided whole after it.

    What enters ``following`` meanwhile (accounts found to be one after the write) is the import's to follow. An
    import never fails for its tracing."""
    from app import diagnostics
    watched = None
    try:
        watched = watch(case_id)
    except Exception as error:
        diagnostics.record("import_trace_failed", error=error, case_id=case_id)
    _following.add(case_id)
    try:
        yield watched
    finally:
        _following.discard(case_id)
        unwatch()


def watch(case_id, *, waiting=False):
    """Before a write: what its steps read of the traced and main accounts' records, kept for ``follow_rest``.

    None when the case waits already (unless ``waiting``): its refresh decides everything again. Call under the
    writers' lock."""
    if not waiting and not follows_ledger(case_id):
        return None
    accounts = sorted({row["account"] for row in db.q(f"""select account from effective_main_accounts where case_id=?
        union select case when r.direction='target' then a.payee_account else a.payer_account end account
        from (select anchor_id,direction from trace_requests where case_id=? union select anchor_id,direction from trace_pending
              where case_id=?) r join {_anchors(case_id)} a on a.id=r.anchor_id""", [case_id] * 3)} - {None, ""})
    if accounts:
        db.x("create or replace temp table trace_standing as " + _STANDING.format(flows=db.case_flows(case_id)),
             [case_id, case_id, case_id, accounts, accounts, accounts])
    from .decisions import trace_route
    return {"accounts": accounts, "cards": _cards(case_id, accounts), "kept": _kept_ledgers(case_id, accounts),
            "mains": main_accounts(case_id), "rivals": trace_route.rivalled(case_id),
            "parties": trace_route.known_parties(case_id), "open": _open_records(case_id)}


def unwatch():
    with contextlib.suppress(Exception):  # an aborted outer transaction takes the table with it
        db.x("drop table if exists trace_standing")


# More records than this changed: their accounts are decided again whole instead of record by record.
DIFFER_LIMIT = 5000


def _differ(case_id, watched, *, but=None):
    """What stands otherwise since ``watch``: the changes a step may read, and the accounts whose records have other ends.
    A record that was another account's before is read under the one it has now too.

    ``but``: the batch whose own records the caller follows itself, as it does those that are no more."""
    accounts = watched["accounts"]
    if not accounts:
        return [], set()
    others = "" if but is None else "and id in (select id from flows where case_id=? and batch_id is distinct from ?)"
    ends = "self_account,payer_account,payee_account"
    db.x(f"""create or replace temp table trace_moved as with now as materialized ({_STANDING.format(flows=db.case_flows(case_id))}
                or f.id in (select id from trace_standing)),
            differ as (select * from (select * from trace_standing except select * from now) where true {others}
                union all select * from (select * from now except select * from trace_standing) where true {others})
        select id,{ends},trade_time_utc,trade_time,return_credit,
            count(*) over (partition by id)=2 and count(distinct struct_pack(a:=self_account,b:=payer_account,c:=payee_account)) over (partition by id)=2 ends,
            -- What its sources say of its time and order bears on the steps that read it, as if it came or went.
            count(distinct links) over (partition by id)=2 or count(*) over (partition by id)=1 sources from differ
            order by id""",
         [case_id, case_id, case_id, accounts, accounts, accounts, *([case_id, but] * 2 if but is not None else [])])
    try:
        whole = db.q_raw("select count(*) n from trace_moved where not ends")[0]["n"] > DIFFER_LIMIT
        rows = [] if whole else db.q_raw(f"select {ends},trade_time_utc,trade_time,return_credit from trace_moved where not ends")
        every = {row["account"] for row in db.q_raw(f"""select distinct unnest([{ends}]) account from trace_moved
            where ends or ?""", [whole])} | {account for _, account in watched["cards"] ^ _cards(case_id, accounts)} | (
                watched["kept"] ^ _kept_ledgers(case_id, accounts)) | (
                # Main only now: no change was followed for the steps the user traced from it while it was none.
                main_accounts(case_id) - watched["mains"])
        moved = {row["account"] for row in db.q_raw(f"select distinct unnest([{ends}]) account from trace_moved where ends or sources")}
    finally:
        with contextlib.suppress(Exception):
            db.x("drop table trace_moved")
    from app import transaction_time
    # A whole ledger is another one now (it joined another number's, or is read from other records): every step (no time).
    changed = [{"accounts": {row["payer_account"], row["payee_account"], row["self_account"]} - {None, ""},
                "clock": transaction_time.clock(row), "own": row["self_account"], "return_credit": row["return_credit"],
                "zoned": row["trade_time_utc"] is not None,
                # A move inside the account that states no way: see changed_records.
                **({} if row["payer_account"] or row["payee_account"] else {"slack": timedelta(days=1)})} for row in rows]
    changed += [{"accounts": {account}, "clock": None, "own": None, "zoned": False} for account in sorted(every - {None, ""})]
    if watched["open"] != _open_records(case_id):
        changed += _on_whole_ledgers(case_id)
    # What a step reads of the ledgers of others: whether one may name whom its own row does not, and what the case
    # knows of the party its original names.
    from .decisions import trace_route
    if rows := sorted((watched["rivals"] ^ trace_route.rivalled(case_id)) | {
            key for key, _ in watched["parties"].items() ^ trace_route.known_parties(case_id).items()}):
        changed += changed_records(case_id, "id in (select unnest(?::bigint[]))", [rows])
    return changed, moved - {None, ""}


def follow_rest(case_id, watched, batch_id=-1):
    """After an import (``batch_id``) or withdrawal decided again what its own records reach: what it changed in
    the case's other records is followed too, and the case is current. Returns how many automatic steps it took off."""
    if watched is None:
        return 0
    try:
        withdrawn = _follow(case_id, *_differ(case_id, watched, but=batch_id))
    finally:
        unwatch()
    settle(case_id)
    return withdrawn


# The step the user traced that a dot ``p`` is of, where ``rederive`` decides it: on its canvas, of a main account.
_ITS_STEP = """select 1 from trace_requests r join {anchors} s on s.id=r.anchor_id
    join effective_main_accounts m on m.case_id=r.case_id
        and m.account=case when r.direction='target' then s.payee_account else s.payer_account end
    where r.case_id=p.case_id and r.canvas_id=p.canvas_id and r.anchor_id=p.anchor_id and r.direction=p.direction
      and (r.origin='auto' or exists(select 1 from tracked_flows t
           where t.case_id=r.case_id and t.canvas_id=r.canvas_id and t.flow_id=r.anchor_id))"""


def _follow(case_id, changed, moved):
    touched = sorted({account for item in changed for account in item["accounts"]})
    if not touched:
        return 0
    rejudge(case_id, [(row["canvas_id"], row["anchor_id"], row["direction"]) for row in db.q(
        f"""select p.canvas_id,p.anchor_id,p.direction from trace_pending p
           join {_anchors(case_id)} a on a.id=p.anchor_id where p.case_id=?
             and case when p.direction='target' then a.payee_account else a.payer_account end in (select unnest(?::varchar[]))
             and not exists({_ITS_STEP.format(anchors=_anchors(case_id))})""", [case_id, touched])])
    withdrawn = retire_uncounted(case_id) + rederive(case_id, touched, changed=changed, limit=BATCH_STEP_LIMIT)
    # Folded or parted alone, a record starts no step it did not: which inflows may is read from the ends.
    if moved and between_mains(case_id, ACCOUNTS_ONLY, sorted(moved), owe=True)["skipped"] is not None:
        refresh_later(case_id)
    return withdrawn


def _leave(case_id, moved):
    """The background decides what an answer reaches. A case without a traced step says nowhere that it waits, and what
    is known here (``_reach``) ends with the next import or the program: the steps that may start are written down as
    owed, those of the accounts ``moved``, or of every main account where these are not known."""
    if (moved is None or moved) and not _traced(case_id):
        mains = main_accounts(case_id)
        if len(mains) > 1:
            with db.transaction():
                _owe(case_id, ACCOUNTS_ONLY, None, mains if moved is None else moved)
    refresh_later(case_id)


def _follow_failed(case_id, error):
    from app import diagnostics
    diagnostics.record("trace_refresh_failed", error=error, case_id=case_id)
    refresh_later(case_id)


def _catch_up(case_id, *, report=True, end=None):
    """Decide again the steps the answers since can reach. False when there are none known, or more waits.

    ``report``: the automatic steps it took off are said by the next refresh the page asks for."""
    if case_id not in _reach:
        return False
    with _redrawing(case_id, end):
        reach = _reach.pop(case_id, None)
        if reach is None:
            return not needs_refresh(case_id)
        status = db.q_raw("select policy,stale,basis from trace_status where case_id=?", [case_id])
        if (_generation(case_id) != reach["after"] or _owes(case_id)
                or status and (status[0]["stale"], status[0]["policy"]) != (False, TRACE_POLICY)
                or _traced(case_id) and not (status and status[0]["basis"] == reach["before"])):
            return not needs_refresh(case_id)
        withdrawn = _follow(case_id, reach["changed"], reach["moved"])
        settle(case_id)
        waiting = needs_refresh(case_id)
    if report:
        _withdrew(case_id, withdrawn)
    return not waiting


# What a step reads of a record beside its written facts: its ends, its clock, what it is counted with, and the
# original rows that state it (their precision and order).
_STANDING = """select f.id,f.self_account,f.payer_account,f.payee_account,f.trade_time_utc,cast(f.trade_time as varchar) trade_time,
        (""" + ledger_navigation.RETURN_CREDIT + """) return_credit,
        m.kept_id,s.kept_id own_kept,p.rule='mutual_group' grouped,e.event_id,coalesce(l.links,0) links
    from {flows} f left join fact_fold_members m on m.case_id=? and m.flow_id=f.id
    left join mirror_pairs p on p.case_id=m.case_id and p.flow_id=f.id
    left join same_side_folds s on s.case_id=m.case_id and s.flow_id=f.id
    left join (select flow_id,sum(hash(source_id,source_row,disposition)) links from flow_sources
               where case_id=? group by flow_id) l on l.flow_id=f.id
    left join event_members e on e.case_id=? and e.flow_id=f.id and e.status='confirmed'
    where f.self_account in (select unnest(?::varchar[])) or f.payer_account in (select unnest(?::varchar[]))
       or f.payee_account in (select unnest(?::varchar[]))"""


def _kept_ledgers(case_id, accounts):
    """Those with records of their own ledger. Records with no own column are the ledger of the others only
    (``ledger_navigation._keeps_ledger``): with its first own record, or without its last, an account's changes whole."""
    return {row["self_account"] for row in db.q_raw(f"""select self_account from flows
            where case_id=? and self_account in (select unnest(?::varchar[]))
        union select self_account from {db.case_flows(case_id)} f where self_account in (select unnest(?::varchar[]))""",
        [case_id, accounts, accounts])}


def _open_records(case_id):
    """The records that may keep a whole ledger from being read (``principal_ledger.read``): of an own
    account not settled, or with events that contradict each other."""
    return db.q_raw(f"""select (select sum(hash(s.flow_id,s.entity_id,s.state,s.reason,s.endpoint_account,s.endpoint_card,e.kind,json_extract_string(e.details_json,'$.status'))) from resolved_endpoints s left join resolution_entities e
                on e.case_id=s.case_id and e.entity_id=s.entity_id
            where s.case_id=? and s.role='self' and {principal_ledger.UNSETTLED}) unsettled,
        (select sum(hash(flow_id)) from event_members where case_id=? and status='conflict') conflicting""", [case_id, case_id])


def _cards(case_id, accounts):
    return {(row["card"], row["account"]) for row in db.q_raw("""select card,account from card_account_aliases
        where case_id=? and account in (select unnest(?::varchar[]))
        union select card,unnest(accounts) from card_account_conflicts where case_id=?""", [case_id, accounts, case_id])}


def needs_refresh(case_id):
    """Whether the case's traced steps and dots wait for a re-decision: another rule, one that failed, or a
    ledger written since that no one decided them again on."""
    return _owes(case_id) or _decided_by_another(case_id)


def _owes(case_id):
    return bool(db.q_raw("select 1 from trace_unfinished where case_id=? limit 1", [case_id]))


def waits_on(case_id, canvas_id=None):
    """Whether what this canvas (or, without one, any of the case) shows of its traced steps may be out of date."""
    if not needs_refresh(case_id):
        return False
    if canvas_id is None:
        return True
    return bool(db.q_raw("""select 1 from trace_requests where case_id=? and canvas_id=?
        union all select 1 from trace_pending where case_id=? and canvas_id=?
        union all select 1 from trace_judgments j join tracked_flows t on t.case_id=j.case_id and t.flow_id=j.anchor_id
            where j.case_id=? and t.canvas_id=?
        union all select 1 from trace_unfinished where case_id=? and ?=0 limit 1""",
                         [case_id, canvas_id] * 4))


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
# Seconds between two looks whether the user still imports.
GIVE_WAY_EVERY = 0.2
# A refresh whose case changes under it starts over at most this often; then it waits for the next opening.
REFRESH_ATTEMPTS = 3
# How long an asked-for refresh waits for one under way before it answers that the case still waits.
REFRESH_WAIT = 20


def _owed_drawing(case_id):
    """Complete one chunk of the drawing an import owes, in import order; False when nothing is owed."""
    rows = db.q("select batch_id,accounts from trace_unfinished where case_id=? order by batch_id limit 1", [case_id])
    if not rows:
        _found.pop(case_id, None)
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
    return marked_stale(case_id) or not follows_ledger(case_id)


def marked_stale(case_id):
    """Whether someone said that the steps wait, beside a ledger written since (``follows_ledger``)."""
    row = db.q_raw("select policy,stale from trace_status where case_id=?", [case_id])
    return bool(row) and (bool(row[0]["stale"]) or row[0]["policy"] != TRACE_POLICY)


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
# The cases whose background refresh is asked for and not begun: one does for every change until it begins.
_asked = set()
_refresh_guard = threading.Lock()


# Set when the program ends (``stop``), until a next start in this process: no refresh of it opens a further transaction.
_ending = threading.Event()
_idle = threading.Condition(_refresh_guard)
_running = 0  # refreshes under way or waiting for another one of their case; guarded by _refresh_guard


class _Ending(Exception):
    """The program ends, or an import is written that this may not wait for: the case keeps waiting, and is decided
    after the next start or the import."""


def begin():
    """The program starts: refreshes may run until ``stop`` sets what this returns."""
    global _ending
    with _refresh_guard:
        if _ending.is_set():
            _ending = threading.Event()
        return _ending


def stop(timeout=None):
    """Before the database closes: every refresh ends before its next transaction, its case left waiting.

    Waits for them; True when none is left running. One that outlasts ``timeout`` opens nothing either."""
    with _idle:
        _ending.set()
        return _idle.wait_for(lambda: not _running, timeout)


@contextlib.contextmanager
def _refreshing():
    global _running
    with _idle:
        _running += 1
    try:
        yield
    finally:
        with _idle:
            _running -= 1
            _idle.notify_all()


@contextlib.contextmanager
def _redrawing(case_id, end=None):
    """One transaction of a refresh, or none once ``end`` is set.

    It begins once the user does not import (``foreground.imports``). Beside the writing the two would share the memory,
    and an import that runs out of it is rolled back; beside the reading this would take the lock again before the
    import got it, chunk after chunk. A request does not wait for that: its case keeps waiting, and the page asks again.
    What an answer reaches (``following``) is decided at once: the writers' lock is in hand, and the import waits for it."""
    from app import foreground
    from . import upgrade_reread
    while foreground.imports() and not db._lock._is_owned():
        if foreground.answering() or (end or _ending).wait(GIVE_WAY_EVERY):
            raise _Ending
    # Asked with the writers' lock in hand: the program may have ended while another writer was waited for.
    with db._lock:
        if end is not None and end.is_set():
            raise _Ending
        with db.transaction(), upgrade_reread.redrawing(case_id):
            yield


def _case_lock(case_id):
    with _refresh_guard:
        return _refresh_locks.setdefault(int(case_id), threading.Lock())


def refresh_later(case_id):
    """Start the refresh of the case in the background, now (after an import owed its drawing)."""
    from app import diagnostics
    with _refresh_guard:
        if case_id in _asked:
            return
        _asked.add(case_id)
        end = _ending

    def run():
        with _refreshing(), _case_lock(case_id):
            with _refresh_guard:
                _asked.discard(case_id)
            try:
                if not end.is_set() and (needs_refresh(case_id) or case_id in _reach):  # Asked twice, the first pass did it.
                    _refresh(case_id, end)
            except Exception as error:
                diagnostics.record("trace_refresh_failed", error=error, case_id=case_id)
    threading.Thread(target=run, name=f"trace-refresh-{case_id}", daemon=True).start()


def refresh(case_id, wait=None, *, end=None):
    """One refresh of the case at a time: a caller waits for one under way, then finds the case current.

    With ``wait`` (seconds), a caller gives up waiting after that and finds the case still waiting (Low 2).
    ``end``: what stops it (``begin``), by default the present one."""
    from app import foreground
    if foreground.answering() and foreground.imports():
        refresh_later(case_id)  # after the import, also when the page asks no more
        return False  # the one under way may hold the case for the whole import (``_redrawing``)
    end, lock = end or _ending, _case_lock(case_id)
    with _refreshing():
        if not lock.acquire(timeout=-1 if wait is None else wait):
            return False
        try:
            return _refresh(case_id, end)
        finally:
            lock.release()


def _refresh(case_id, end):
    """``_pass``, or False where the program ends, or an import begins during a request, before it is through.
    Nothing is decided on a case that waits to be derived: its steps are, once it is (``case_derivation.settle``)."""
    from app import case_derivation
    if case_derivation.waits(case_id):
        return False
    try:
        return _pass(case_id, end)
    except _Ending:
        return False


def _pass(case_id, end):
    """Complete owed drawing and decide every dot and traced step of the case again under this rule.

    Each chunk of REFRESH_CHUNK steps is its own transaction, so imports and
    edits are not held up for the whole pass. When the case changes between
    chunks (``_epoch``) the pass starts over, since the steps already decided
    may read the change; it gives up after REFRESH_ATTEMPTS and the case
    keeps waiting. Interrupted, the case keeps waiting too, and the next
    refresh does it all again: the result is that of one complete pass.
    Returns whether the case is current. Call it outside a transaction."""
    ledger_navigation.read_unread_tables(case_id, end=end)
    if _catch_up(case_id, end=end):
        return True
    # Each transaction first sees that the case is still there: a deleted case stops the pass (Low 1).
    with _redrawing(case_id, end):
        if _exists(case_id) and not follows_ledger(case_id):
            # A write no one followed may also have made automatic steps possible.
            mains = [row["account"] for row in db.q("select account from effective_main_accounts where case_id=?", [case_id])]
            if len(mains) > 1:
                _owe(case_id, ACCOUNTS_ONLY, None, mains)
    while True:
        with _redrawing(case_id, end):
            if not _exists(case_id):
                return False
            if not _owed_drawing(case_id):
                break
    for _ in range(REFRESH_ATTEMPTS):
        with _redrawing(case_id, end):
            if not _exists(case_id):
                return False
            if not _decided_by_another(case_id):
                return not needs_refresh(case_id)
            # Waiting is written down first: a chunk never makes a half-decided case look current.
            db.x("insert or ignore into trace_status(case_id,policy,stale) values (?,'',true)", [case_id])
            _withdrew(case_id, retire_uncounted(case_id))
            epoch = _epoch(case_id)
            # The dot beside a drawn destination is decided with its step, which reads the question as it came.
            dots = sorted({(row["canvas_id"], row["anchor_id"], row["direction"]) for row in db.q(
                f"""select canvas_id,anchor_id,direction from trace_pending p where case_id=?
                    and not exists({_ITS_STEP.format(anchors=_anchors(case_id))} and r.drawn_ids<>'[]')""", [case_id])})
            steps = sorted({(row["canvas_id"], row["anchor_id"], row["direction"], row["account"]) for row in db.q(
                f"""select r.canvas_id,r.anchor_id,r.direction,case when r.direction='target' then a.payee_account
                   else a.payer_account end account from trace_requests r
                   join {_anchors(case_id)} a on a.id=r.anchor_id where r.case_id=?""", [case_id])},
                key=lambda step: step[:3])
        work = [("dot", dots[index:index + REFRESH_CHUNK]) for index in range(0, len(dots), REFRESH_CHUNK)] + \
               [("step", steps[index:index + REFRESH_CHUNK]) for index in range(0, len(steps), REFRESH_CHUNK)]
        changed = False
        for kind, chunk in work:
            with _redrawing(case_id, end):
                if not _exists(case_id):
                    return False
                if _epoch(case_id) != epoch:
                    changed = True
                    break
                if kind == "dot":
                    rejudge(case_id, chunk)
                else:
                    _withdrew(case_id, rederive(case_id, {step[3] for step in chunk}, only={step[:3] for step in chunk}))
                epoch = _epoch(case_id)
        if changed:
            continue
        with _redrawing(case_id, end):
            if not _exists(case_id):
                return False
            if _epoch(case_id) == epoch:
                db.x("insert or replace into trace_status(case_id,policy,stale,basis) values (?,?,false,?)",
                     [case_id, TRACE_POLICY, _generation(case_id)])
                return not _owes(case_id)
    return False


def retire_uncounted(case_id):
    """Steps whose anchor counts no more (reversed, or no payment under the current reading) draw nothing, and a
    judgment whose chosen record counts no more, or no longer stands on the step's account, sleeps visibly.

    A step whose anchor states another account than its drawn records do, and is no main account's, draws
    nothing either. Returns how many automatic steps it took off."""
    judged = db.q_raw("select anchor_id,direction,chosen_id from trace_judgments where case_id=? and state='active'", [case_id])
    steps = db.q_raw("""select canvas_id,anchor_id,direction,origin,drawn_ids from trace_requests r where case_id=?
        and (drawn_ids<>'[]' or exists(select 1 from trace_pending p where p.case_id=r.case_id and p.canvas_id=r.canvas_id
             and p.anchor_id=r.anchor_id and p.direction=r.direction))""", [case_id])
    if not judged and not steps:
        return 0
    ends = {row["id"]: row for row in db.q_raw("select id,payer_account,payee_account from effective_flows_among(?,?)", [case_id, sorted(
            {row["anchor_id"] for row in [*judged, *steps]} | {row["chosen_id"] for row in judged}
            | {int(flow) for row in steps for flow in json.loads(row["drawn_ids"])})])}
    mains = {row["account"] for row in db.q_raw("select account from effective_main_accounts where case_id=?", [case_id])}

    def stands(anchor, record, direction):
        near, far = ("payer_account", "payee_account") if direction == "source" else ("payee_account", "payer_account")
        return bool(anchor and record and anchor[near] and record[far] == anchor[near])
    asleep = set()
    for row in judged:
        if (row["anchor_id"] not in ends if row["chosen_id"] == row["anchor_id"] else
                not stands(ends.get(row["anchor_id"]), ends.get(row["chosen_id"]), row["direction"])):
            asleep.add((row["anchor_id"], row["direction"]))
    for anchor_id, direction in sorted(asleep):
        db.x("update trace_judgments set state='dormant' where case_id=? and anchor_id=? and direction=?",
             [case_id, anchor_id, direction])
    withdrawn = 0
    for row in steps:
        anchor = ends.get(row["anchor_id"])
        # A step of an account no longer main is decided no more: it keeps only records its account still states.
        if anchor is None or row["origin"] != "auto" and anchor[
                "payer_account" if row["direction"] == "source" else "payee_account"] not in mains and not all(
                stands(anchor, ends.get(int(flow)), row["direction"]) for flow in json.loads(row["drawn_ids"])):
            nothing = {"status": "none", "rule": "anchor_not_counted", "rows": [], "candidates": []}
            withdrawn += requested(case_id, row["canvas_id"], row["anchor_id"], row["direction"], nothing, origin=row["origin"])
            record(case_id, row["canvas_id"], row["anchor_id"], row["direction"], nothing)
    return withdrawn


def refresh_all(end=None):
    """On start: every case whose tracing state waits is decided again, chunk by chunk (``refresh``)."""
    from app import diagnostics
    end = end or _ending
    with _refreshing():
        cases = [] if end.is_set() else db.q("select id from cases order by id")
        waiting = [row for row in cases if not end.is_set() and needs_refresh(row["id"])]
        for row in waiting:
            try:
                refresh(row["id"], end=end)
            except Exception as error:
                diagnostics.record("trace_refresh_failed", error=error, case_id=row["id"])


def _ledger_end(case_id, account, anchor, direction, others_kind=frozenset()):
    """What the account's own ledger lets a step with no record past the anchor say. None: the case holds none.

    ``state`` is ``seen``: it lists the anchor and, up to ``at`` (the written time of its last record in the
    anchor's currency; its first, before a source), nothing of the other kind; ``mixed`` when anything is known
    of another currency there. Every other state leaves the step undecided: another ledger records
    such a payment of the account (``elsewhere``), a row that may be one waits unposted (``held``), or some of it
    may be missing there (``cut``), as where its balances part.
    A record stands past the anchor when the span its written time leaves it reaches there (``_opposing_spans``).

    ``unread`` beside ``held``: nothing but these tables nobody could read as postings hold it. Whether they may
    be postings their originals say (``unread_postings.may_list_postings``), read outside the lock; asked again
    with those of another kind as ``others_kind``, they hold nothing."""
    from . import export_limits
    before, clock = direction == "source", transaction_time.sql_clock("f")
    currency, zoned = anchor["currency"], anchor.get("trade_time_utc") is not None
    own = "from ledger_key_flows f where f.case_id=? and f.self_account=?"
    rows = db.q_raw(f"""select f.id,f.trade_time,f.trade_time_utc,f.trade_time_original {own}
        and f.currency is not distinct from ? and {clock} is not null
        order by {clock} {'asc' if before else 'desc'},f.id limit 1""", [case_id, account, currency])
    if not rows:
        return None
    ids = [anchor["id"], case_id, anchor["id"], case_id, anchor["id"]]
    # A copy folded into another ledger's record is still one this ledger lists.
    listed = db.q_raw(f"select {clock} as stamp {own} and not ({ledger_navigation._NOT_THE_ANCHOR}) order by stamp limit 1",
                      [case_id, account, *ids])
    first, last = ledger_navigation._clock_span(
        anchor, ledger_navigation._dated(case_id, [anchor]), ledger_navigation._minutes(case_id, [anchor]))

    def past(low, high):
        return low <= last if before else high >= first

    def standing(records):
        """Those that may stand past the anchor; one of no time may stand anywhere."""
        spans = {key: span for key, *span in ledger_navigation._opposing_spans(
            case_id, [row for row in records if row["stamp"] is not None], zoned)}
        return [row for row in records if row["stamp"] is None or past(*spans[str(row["id"])])]

    # Two days cover a whole day, any zone and the skew of two clocks: the exact reading follows.
    near = f"({clock} is null or {clock} {'<=' if before else '>='} ?)"
    edge = ledger_navigation._shift(last if before else first, timedelta(days=2 if before else -2))
    record = f"f.id,f.currency,f.trade_time_utc,cast({clock} as varchar) as stamp"
    others = standing(db.q_raw(f"""select {record} from effective_flows f where f.case_id=? and {'f.payee_account' if before else 'f.payer_account'}=?
        and f.self_account is distinct from ? and f.payer_account is distinct from f.payee_account
        and {near} and {ledger_navigation._NOT_THE_ANCHOR} and f.id not in (
            select m.flow_id from fact_fold_members m join fact_fold_members o on o.case_id=m.case_id and o.kept_id=m.kept_id
                join ledger_key_flows w on w.case_id=o.case_id and w.id=o.flow_id where m.case_id=? and w.self_account=?
            union all select m.flow_id from event_members m join event_members o on o.case_id=m.case_id and o.event_id=m.event_id
                join ledger_key_flows w on w.case_id=o.case_id and w.id=o.flow_id
                where m.case_id=? and w.self_account=? and m.status='confirmed' and o.status='confirmed')""",
        [case_id, account, account, edge, *ids, case_id, account, case_id, account]))
    if any((row["currency"] or currency) == currency for row in others):
        return {"state": "elsewhere"}
    rows_held, unread = _held_rows(case_id, account, zoned)
    held = [written for written, span in rows_held if span is None or past(*span)]
    # CNY may be what the import supplied for a blank cell.
    if any(written in (None, currency, "CNY") for written in held):
        return {"state": "held"}
    if unread := unread - others_kind:
        return {"state": "held", "unread": unread}
    if (not listed or export_limits.ledger_open(case_id, account, "before" if before else "after", anchor["trade_time"])
            or not _balances_meet(case_id, account, currency, listed[0]["stamp"], before)
            or db.q_raw(f"select 1 {own} and f.currency is not distinct from ? and {clock} is null limit 1", [case_id, account, currency])):
        return {"state": "cut"}
    end = rows[0]
    written = transaction_time.public(end)["trade_time"]
    if end["trade_time_utc"] is None and time_precision.day_only(case_id, {end["id"]: transaction_time.clock(end)}):
        written = written[:10]
    beyond = [case_id, account, currency, last if before else first]
    mixed = others or held or db.q_raw(
        f"select 1 {own} and f.currency is distinct from ? and {clock} {'<=' if before else '>='} ? limit 1", beyond) or standing(
        db.q_raw(f"select {record} {own} and f.currency is distinct from ? and {near}", [*beyond[:3], edge]))
    return {"state": "seen", "at": written, **({"mixed": True} if mixed else {})}


def _balances_meet(case_id, account, currency, at, before):
    """Whether no two balances of the account's own ledger, from its record of the anchor to its last (its first),
    differ by other than what it posted between them. Nobody knows the order of records at one time, but the last
    of them left one of their balances, and not one that another of them started from. That much each time says
    once all of its records, or all but one, state theirs. A ledger of what is owed runs the other way, as three
    times or more show; one that writes 0 throughout states none."""
    clock = transaction_time.sql_clock("f")
    [row] = db.q_raw(f"""with book as materialized (
            select {clock} as stamp, f.balance, {clock} {'<=' if before else '>='} ? as within,
                   case when f.payer_account=f.payee_account then 0 when f.payee_account=f.self_account then f.amount else -f.amount end as moved
            from ledger_key_flows f where f.case_id=? and f.self_account=? and f.currency is not distinct from ?
              and {clock} is not null
        ), times as (
            select stamp, any_value(within) as within, count(*)-count(balance) as blank, sum(moved) filter (where balance is null) as unsaid,
                sum(sum(moved)) over (order by stamp rows unbounded preceding) as total
            from book group by stamp
        ), ends as (
            select b.stamp, w.way, b.balance, (b.stamp,b.balance) in (select (o.stamp,o.balance-o.moved*w.way) from book o where o.balance is not null) as passed
            from book b, (values (1),(-1)) w(way) where b.balance is not null
        ), bases as (
            select distinct t.stamp, t.within, e.way, e.balance-t.total*e.way+case x.more when 1 then t.unsaid*e.way else 0 end as base
            from (select *, bool_and(passed) over (partition by stamp,way) as round from ends) e
            join times t on t.stamp=e.stamp join (values (0),(1)) x(more) on x.more=0 or t.blank=1
            where t.blank=1 or t.blank=0 and (e.round or not e.passed)
        )
        select (select count(distinct stamp) from bases where within) as within, (select count(distinct stamp) from bases) as n,
            (select max(n) from (select count(*) as n from bases where within and way=1 group by base)) as assets,
            (select max(n) from (select count(*) as n from bases where way=-1 group by base)) as debts,
            (select count(*) from book where balance<>0) as told""", [at, case_id, account, currency])
    return not row["told"] or not row["within"] or row["assets"] == row["within"] or row["n"] > 2 and row["debts"] == row["n"]


def _held_rows(case_id, account, zoned):
    """([(written currency or None, the span of its time or None where untold)], unread tables) of the rows still
    waiting that may move this account's money: those that write one of its numbers at any end, or no own number
    at all. A table nobody could read as postings is given as its (source, member), where that source lists the
    account; it may hold no postings."""
    from .. import account_keys, table_import
    from . import export_limits
    found, tables, numbers, sources = [], set(), None, None
    unread = {"unknown_table", "ambiguous_region_header"}
    for row in db.q_raw("""with waiting as materialized (
                select r.source_id,r.record_no,r.member_path,r.reason_code,r.details_json
                from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
                where r.case_id=? and r.disposition in ('unresolved','review') and o.active is distinct from false
                  and r.reason_code not in (select unnest(?::varchar[]))),
            cells as (
                select source_id,record_no,list([side,value]) as ends from (
                    select i.source_id,i.record_no,i.side,unnest([i.account_value,i.card_value,i.joined_value]) as value
                    from import_identity_cells i join waiting w on w.source_id=i.source_id and w.record_no=i.record_no
                    where i.case_id=?) where coalesce(value,'')<>'' group by all)
            select r.source_id,r.member_path,r.reason_code,json_extract_string(r.details_json,'$.source_ledger_evidence') e,
                json_extract_string(r.details_json,'$.balance_chain_row') facts,
                json_extract_string(r.details_json,'$.source_time_evidence') clocks,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') limited,
                concat_ws(',',r.reason_code,json_extract_string(r.details_json,'$.validation_issues')) issues,c.ends
            from waiting r left join cells c on c.source_id=r.source_id and c.record_no=r.record_no""",
            [case_id, [reason for reason in export_limits._NOT_LEDGER if reason not in unread], case_id]):
        try:
            raw = json.loads(row["e"] or "{}").get("row") or {}
            facts = json.loads(row["facts"] or "{}")
            clocks = {(item.get("utc") or item.get("wall_clock"), bool(item.get("utc")))
                      for item in json.loads(row["clocks"] or "{}").get("values", ()) if item["role"] in {"transaction", "unspecified"}}
        except (ValueError, KeyError, AttributeError):
            raw, facts, clocks = {}, {}, set()
        ends = [(side, end) for side, end in [*(row["ends"] or ()), *((side, raw.get(side + "_account")) for side in ("self", "payer", "payee"))] if end]
        if ends and numbers is None:
            numbers = ledger_navigation.held_if_unread(())(ledger_navigation.own_numbers)(case_id, account)

        def names(end):
            """Whether a cell writes the account's number; None: it names no one in full, or the numbers are not read (``()``)."""
            if not numbers:
                return None
            if (partial := account_keys.partial_number(end)) is not None:
                return any(map(partial[2], numbers)) or None
            return None if account_keys.unusable_identifier(end) else (account_keys.spelling_key(end) or end) in numbers

        said = [(side, names(end)) for side, end in ends]
        if not any(named for _side, named in said):
            if any(named is False for side, named in said if side == "self") or {
                    side for side, named in said if named is False} >= {"payer", "payee"}:
                continue
            if row["reason_code"] in unread and numbers != ():
                if sources is None:
                    sources = {held["source_id"] for held in db.q_raw("""select distinct s.source_id from flow_sources s
                        join ledger_key_flows f on f.case_id=s.case_id and f.id=s.flow_id where s.case_id=? and f.self_account=?""",
                        [case_id, account])}
                if row["source_id"] not in sources:
                    continue
        if row["reason_code"] == "unknown_table":
            tables.add((row["source_id"], row["member_path"]))
            continue
        issues = set(row["issues"].split(","))
        written = None if "invalid_currency" in issues else raw.get("currency") or facts.get("currency")
        stamp, offset = raw.get("trade_time_utc") or raw.get("trade_time"), bool(raw.get("trade_time_utc"))
        if not raw and len(clocks) == 1 and not row["limited"]:
            [(stamp, offset)] = clocks
            stamp = table_import._time(stamp or "")
        if not stamp or issues & ledger_navigation._UNCLOCKED:
            found.append((written, None))
            continue
        low = high = transaction_time.parsed(stamp).replace(tzinfo=None)
        # What its cell wrote is not kept apart: a bare midnight may be a date, a full minute one without its seconds.
        if not offset and low.time() == time.min:
            high = ledger_navigation._shift(low, timedelta(days=1, microseconds=-1))
        elif not low.microsecond:
            high = low + timedelta(seconds=0 if low.second else 59, microseconds=999_999)
        ahead, behind, skew = ledger_navigation._AHEAD, ledger_navigation._BEHIND, ledger_navigation._SKEW
        if offset != zoned:
            low, high = ((ledger_navigation._shift(low, -ahead), ledger_navigation._shift(high, behind)) if zoned
                         else (ledger_navigation._shift(low, -behind), ledger_navigation._shift(high, ahead)))
        found.append((written, (ledger_navigation._shift(low, -skew), ledger_navigation._shift(high, skew))))
    return found, tables


def _said_end(case_id, account, anchor, direction):
    """``_ledger_end`` from the account's own record of the payment, which the step was decided from, the tables
    nobody could read as postings looked at in their originals where they decide."""
    from .decisions import unread_postings
    with ledger_navigation.one_reading():
        anchor, _ = ledger_navigation.own_record(case_id, account, anchor)
        end = _ledger_end(case_id, account, anchor, direction)
    if end and (unread := end.pop("unread", None)) and not any(
            unread_postings.may_list_postings(case_id, *table) for table in sorted(unread)):
        with ledger_navigation.one_reading():
            end = _ledger_end(case_id, account, anchor, direction, unread)
            if end:
                end.pop("unread", None)
    return end


def traced_steps(case_id, canvas_id, anchor_id):
    """The current answer of each step the user traced from this anchor on this canvas, read only.

    A step with nothing to decide (no record of either kind past the anchor)
    shows no dot; its basis is named so that it never reads as decided. An
    automatic step says so (``origin``), and one taken off the canvas since
    keeps why (``withdrawn``, Mid 2 of the review of 2a9c0a7). ``answer`` says that the user may answer it
    (``open``: it shows a dot) or names the records the user chose, none where nothing shows them."""
    at = {direction: _asked_at(case_id, canvas_id, anchor_id, direction) for direction in ("source", "target")}
    requests = {row["direction"]: row for row in db.q(
        """select t.anchor_id,t.direction,t.origin,t.withdrawn,p.reason pending_reason,p.candidate_ids from trace_requests t
           left join trace_pending p using(case_id,canvas_id,anchor_id,direction)
           where t.case_id=? and t.canvas_id=? and t.anchor_id in (?,?) order by t.direction""",
        [case_id, canvas_id, *at.values()]) if at[row["direction"]] == row["anchor_id"]}
    directions = sorted(requests)
    anchors = {row["id"]: _anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time
        from effective_flows_among(?,?) f""", [case_id, sorted(set(at.values()))])} if directions else {}
    mains = {row["account"] for row in db.q("select account from effective_main_accounts where case_id=?", [case_id])}
    judgments = _judgments(case_id, list(anchors))
    # The reason kept for a dot is no reason while the case waits: the step is read now.
    waiting = needs_refresh(case_id)
    found = []
    for direction in directions:
        anchor_id = at[direction]
        if (anchor := anchors.get(anchor_id)) is None:
            continue
        account = anchor["payer_account" if direction == "source" else "payee_account"]
        if account not in mains:
            continue
        judgment = judgments.get((int(anchor_id), direction))
        if direction == "target" and not judgment and (receipt := route_receipt(case_id, canvas_id, anchor_id)):
            forced = receipt["result"] == "destination"
            found.append({"direction": direction, "status": "proven" if forced else "pending",
                          "rule": "verified_balance_route" if forced else receipt["pending_reason"],
                          **({"route_actor": "rule"} if receipt.get("actor") == "rule" else {}),
                          "route_result": receipt["result"], "row_ids": receipt["row_ids"], "proof": receipt["proof"],
                          # The amounts are the balances'; who was paid is what a judgment of the original's sentence says.
                          **({"party_basis": "judged", "answer": {"open": False, "party": True, "mark": _mark(None, receipt)}}
                             if receipt.get("judged") else
                             {"answer": {"open": True, "mark": ""}} if requests[direction]["pending_reason"] else {})})
            continue
        decision = ({"status": "judged", "rule": "user_judgment"} if judgment and judgment["state"] == "active"
                    else {"status": "pending", "rule": JUDGMENT_GONE} if judgment
                    else {"status": "pending", "rule": requests[direction]["pending_reason"]}
                    if requests[direction]["pending_reason"] and not waiting
                    else ledger_navigation.proven(case_id, account, anchor, direction))
        step = {"direction": direction, "status": decision["status"], "rule": decision["rule"]}
        if decision["status"] == "judged":
            step["answer"] = {"open": False, "mark": _mark(judgment), "row_ids": [str(flow) for flow in judgment["chosen"] if flow != int(anchor_id)]}
        elif decision["status"] == "pending" and (judgment or requests[direction]["pending_reason"]):
            step["answer"] = {"open": True, "mark": _mark(judgment)}
        if (direction == "target" and not judgment and decision["status"] == "pending"
                and requests[direction]["origin"] == "user"):
            from .decisions import trace_route
            if bounds := trace_route.conditional_range(case_id, int(anchor_id), decision["rule"]):
                step.update(conditional_range=True, row_ids=bounds["row_ids"], proof=bounds["proof"])
        if decision["rule"] == "original_refuted":
            from . import trace_review
            candidates = json.loads(requests[direction]["candidate_ids"] or "[]")
            receipts = trace_review._stored(case_id, candidates)
            step["row_ids"] = [str(key) for key, receipt in receipts.items()
                               if receipt["evidence_status"] == "refuted" and receipt.get("anchor_id") == str(anchor_id)]
        if decision["status"] == "none" and decision["rule"] == ledger_navigation.RETAINED:
            step.update(basis=decision["rule"], until=decision["until"])
        elif decision["status"] == "none" and decision["rule"] == ledger_navigation.SHARED:
            step.update(conditional_range=True, row_ids=decision["shared"], proof=decision["proof"])
        elif decision["status"] == "none":
            step["basis"] = "no_record_before" if direction == "source" else "no_record_after"
            if end := _said_end(case_id, account, anchor, direction):
                step["ledger_end"] = end
        if decision["status"] == "proven":
            # Its grade (余额可证 / 等额对应), read here and never stored: it changes no decision (T-A, I3).
            step["row_ids"] = [str(row["id"]) for row in decision["rows"]]
            step["proof"] = ledger_navigation.proof(case_id, account, anchor, decision, direction)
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


def changed_records(case_id, where, params):
    """The accounts and times of records an import added or a withdrawal is about to remove. A move inside one
    account that states no way names it as its own side alone, and is read as another ledger's record would be
    (ledger_navigation._unsettled_moves), with the slack of its clock.

    ``where`` is asked of the stored records (``flows``), which know no account by another name."""
    from app import transaction_time
    rows = db.q(f"""select id,self_account,payer_account,payee_account,own_transfer,amount,trade_time_utc,cast(trade_time as varchar) trade_time,
               ({ledger_navigation.RETURN_CREDIT}) return_credit
        from effective_flows_among(?,(select list(id) from flows where case_id=? and {where})) f""", [case_id, case_id, *params])
    return [{"id": row["id"], "accounts": ({row["self_account"]} if row["own_transfer"] == "unknown" else
                                           {row["payer_account"], row["payee_account"]}) - {None, ""},
             "clock": transaction_time.clock(row), "own": row["self_account"], "zoned": row["trade_time_utc"] is not None,
             "amount": row["amount"], "return_credit": row["return_credit"],
             **({"slack": timedelta(days=1)} if row["own_transfer"] == "unknown" else {})} for row in rows]


def number_ties(case_id, batch_id):
    """The numbers the sources of a batch state to be one account's, an account beside its card.

    Read through every record those sources support, also one another batch stored first. A withdrawal
    reads them before its links go."""
    from app import account_keys
    ties = {frozenset(account_keys.spelling_key(value) or value for value in row.values() if value) for row in db.q_raw("""
        with supported as (select distinct s.flow_id from flow_sources s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.source_id where s.case_id=? and o.batch_id=?)
        select distinct own_account a,own_card b,null c from flow_source_cards
            where case_id=? and flow_id in (select flow_id from supported)
        union select distinct endpoint_account,endpoint_card,entity_id from resolved_endpoints
            where case_id=? and flow_id in (select flow_id from supported)""", [case_id, batch_id, case_id, case_id])}
    return [tie for tie in ties if len(tie) > 1]


def _told_by_payments(case_id, requests, changed):
    """{(canvas, anchor)} of the destination steps that a return disputes, or would but for another payment of the account."""
    own = {item.get("own") for item in changed} - {None, ""}
    steps = [(request, account, set(json.loads(request["drawn_ids"]))) for request, _, account in requests
             if request["direction"] == "target" and account in own]
    if not steps:
        return set()
    waiting = {(row["canvas_id"], row["anchor_id"]) for row in db.q_raw(
        "select canvas_id,anchor_id from trace_pending where case_id=? and direction='target' and reason=?",
        [case_id, ledger_navigation.PAYMENT_RETURNED])}
    drawn = {row["id"]: (row["currency"], Decimal(row["amount"])) for row in db.q_raw(
        "select id,currency,amount from flows where case_id=? and amount is not null and id in (select unnest(?::bigint[]))",
        [case_id, sorted(set().union(*(ids for _, _, ids in steps)))])}
    returns = {account: ledger_navigation.returns_told_by_payments(case_id, account) for account in {account for _, account, ids in steps if ids}}
    return {key for request, account, ids in steps if (key := (request["canvas_id"], request["anchor_id"])) in waiting
            or any(drawn.get(flow) in returns[account] for flow in ids)}


def _reachable(case_id, requests, changed, gone):
    """The traced steps a change can reach (L5, Mid 1 ruling A), and those only the whole ledger lets it reach.

    A step's decision reads its window (the records of the other kind from
    the anchor to the next record of its kind, or the nearest PROOF_WINDOW + 1
    without one) and the reverse-uniqueness range (to the nearest record of
    the other kind certainly beyond the anchor), on the account's own ledger,
    in whole days. Only a changed record of the account inside that, a drawn
    or judged record that is gone, or a record with no time, can change it,
    unless a file of the case states a time zone nobody read: then any changed record of the account can.
    A potential return also reaches earlier destination steps beyond their windows, and so does any record of the
    account where another payment may explain such a return (``_told_by_payments``).
    A destination whose window has records at one time at either end reads the
    whole ledger: its balances place them.
    A step that the account's whole ledger answers, or may (``_routed``), any record of the account can change."""
    from bisect import bisect_left, bisect_right
    from app import transaction_time
    judged = {(row["anchor_id"], row["direction"]) for row in db.q(
        "select anchor_id,direction from trace_judgments where case_id=? and chosen_id in (select unnest(?::bigint[]))",
        [case_id, sorted(gone)])} if gone else set()
    judged |= {(mate, direction) for anchor, direction in judged for mate in _same_payment(case_id, [anchor])}
    routed = {(row["canvas_id"], row["anchor_id"], "target") for row in _routed(case_id)} if requests else set()
    reading = ledger_navigation.PROOF_WINDOW + 1
    ledgers, found, beyond = {}, [], []
    # Where a file states a zone nobody read, no clock says how far a change is from a step.
    from .trace_group_evidence import zoned_members
    unread = bool(requests and zoned_members(case_id))
    told = _told_by_payments(case_id, requests, changed)
    # The other records of the anchor's own payment bound no window (ledger_navigation._NOT_THE_ANCHOR).
    own_payment, ids = {}, [case_id, case_id, sorted({request["anchor_id"] for request, _, _ in requests})]
    for row in db.q(f"""select a.flow_id anchor_id,m.flow_id from {ledger_navigation.SAME_PAYMENT} a join {ledger_navigation.SAME_PAYMENT} m
                on m.case_id=? and m.kept_id=a.kept_id where a.case_id=? and a.flow_id in (select unnest(?::bigint[]))
            union select a.flow_id,m.flow_id from event_members a join event_members m on m.case_id=? and m.event_id=a.event_id
                where a.case_id=? and a.flow_id in (select unnest(?::bigint[])) and a.status='confirmed' and m.status='confirmed'""",
                    [*ids, *ids]):
        own_payment.setdefault(row["anchor_id"], set()).add(row["flow_id"])
    # The step of what another ledger books is read from the account's own record of it (ledger_navigation.own_record).
    stated = {}
    if elsewhere := {mate for _, anchor, account in requests if (anchor.get("self_account") or "") != account
                     for mate in own_payment.get(int(anchor["id"]), ())}:
        stated = {row["id"]: _anchor(row) for row in db.q("""select id,self_account,balance,currency,trade_time,trade_time_utc,
                trade_time_original,cast(trade_time as varchar) _precise_time from effective_flows_among(?,?) f where not """
                + counterparty.SQL_REPEATED_IN_LEDGER.format("f"), [case_id, sorted(elsewhere)])}

    def start(clock):
        return datetime.combine(clock.date(), time.min)

    def end(clock):
        return start(clock) + timedelta(days=1)

    for request, anchor, account in requests:
        if gone & set(json.loads(request["drawn_ids"])) or (request["anchor_id"], request["direction"]) in judged:
            found.append((request, anchor, account))
            continue
        answered = (request["canvas_id"], request["anchor_id"], request["direction"]) in routed
        touching = [item for item in changed if account in item["accounts"]]
        relevant = [item for item in touching if not item.get("whole")]
        if not relevant:
            if touching and answered:
                beyond.append((request, anchor, account))
            continue
        # A row that waits is no record of a window: a whole ledger alone is read against it.
        place = beyond if answered and all(item.get("waiting") for item in relevant) else found
        own = anchor
        if (anchor.get("self_account") or "") != account:
            mine = [stated[mate] for mate in own_payment.get(int(anchor["id"]), ()) if mate in stated
                    and stated[mate]["self_account"] == account]
            own = mine[0] if len(mine) == 1 else anchor
        at = transaction_time.clock(own)
        if at is None or any(item["clock"] is None for item in relevant):
            place.append((request, anchor, account))
            continue
        key = (account, own.get("currency") or "")
        if key not in ledgers:
            rows = db.q(f"""select id,payer_account,trade_time_utc,cast(trade_time as varchar) trade_time
                from {scoped_flows.of(case_id, [account])}
                where (self_account=? or ? and coalesce(self_account,'')='') and (payer_account=? or payee_account=?)
                  and payer_account is distinct from payee_account and currency=? and trade_time is not null""",
                        [account, not ledger_navigation._keeps_ledger(case_id, account), account, account, key[1]])
            dated = ledger_navigation._dated(case_id, rows)
            sides = {}
            for kind in ("out", "in"):
                chosen = sorted(((transaction_time.clock(row), int(row["id"]) in dated, int(row["id"])) for row in rows
                                 if (row["payer_account"] == account) == (kind == "out")), key=lambda item: item[0])
                sides[kind] = (chosen, [item[0] for item in chosen])
            ledgers[key] = sides, {item[2]: (kind, item[0]) for kind, (chosen, _) in sides.items() for item in chosen}
        sides, places = ledgers[key]
        for mate in own_payment.get(request["anchor_id"], set()) & places.keys():
            kind, clock = places[mate]
            chosen, clocks = sides[kind]
            index = bisect_left(clocks, clock)
            while chosen[index][2] != mate:
                index += 1
            sides = {**sides, kind: (chosen[:index] + chosen[index + 1:], clocks[:index] + clocks[index + 1:])}
        anchor_dated = bool(ledger_navigation._dated(case_id, [own]))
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

        def shares(items, clocks, clock, dated):
            """Whether a record of ``items`` may stand at the time of the one stored at ``clock``."""
            first, last = (start(clock), end(clock)) if dated else _may_stand(clock)
            return any((day_only or first <= stamp <= last) and key != int(own["id"])
                       for stamp, day_only, key in items[bisect_left(clocks, start(clock)):bisect_left(clocks, end(clock))])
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
                if own.get("balance") is not None and first < len(out_clocks) and out_clocks[first] > nxt:
                    # What is kept until that debit rests on the balances up to the record after it.
                    after = [clocks[index] for clocks in (in_clocks, out_clocks)
                             if (index := bisect_right(clocks, out_clocks[first])) < len(clocks)]
                    high = end(min(after)) if after else None
            else:
                index = bisect_left(out_clocks, at) + reading - 1
                high = end(out_clocks[index]) if index < len(out_clocks) else None
            # Credits of the inflow's own time, and debits of the next one's, are placed by the balances of the whole
            # ledger (ledger_navigation._closed_book): any record of it may place them otherwise.
            if own.get("balance") is not None and (
                    shares(ins, in_clocks, at, anchor_dated)
                    or nxt is not None and shares(outs, out_clocks, nxt, nxt.time() == time.min)):
                low = high = None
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
        zoned = own.get("trade_time_utc") is not None

        def reaches(item):
            # A return can name an earlier payment even beyond the next credit.
            if request["direction"] == "target" and item["own"] == account and (
                    item.get("return_credit") or (request["canvas_id"], request["anchor_id"]) in told):
                return True
            # Another ledger's clock, or one of another basis, may be up to a day away from this ledger's.
            slack = item.get("slack") or timedelta(days=not (item["own"] == account and item["zoned"] == zoned))
            return ((low is None or item["clock"] >= ledger_navigation._shift(low, -slack))
                    and (high is None or item["clock"] < ledger_navigation._shift(high, slack)))
        if any(map(reaches, relevant)):
            place.append((request, anchor, account))
        elif answered:
            beyond.append((request, anchor, account))
        elif unread:
            found.append((request, anchor, account))
    return found, beyond


def rederive(case_id, accounts, gone=(), changed=None, only=None, limit=None):
    """Decide again the steps the user traced whose own ledger changed (M1).

    For each traced step on its canvas whose anchor's account is among
    ``accounts`` (and, with ``changed`` and NARROW, that a changed record can
    reach): a proven (or judged) step draws its records again, except those
    the user removed; an undecided one shows its dot; one whose drawn records
    were withdrawn (``gone``) and has nothing now shows a dot saying so
    (``destination_withdrawn``). The steps' proven records are checked
    against their originals in one pass. With ``only``, just those
    ``(canvas, anchor, direction)``. More steps than ``limit`` are left to
    the background refresh. Returns how many automatic steps it
    took off the canvas (Mid 2 of the review of 2a9c0a7)."""
    accounts, gone = sorted(set(filter(None, accounts))), set(map(int, gone))
    if not accounts:
        return 0
    requests = db.q(f"""select r.canvas_id,r.anchor_id,r.direction,r.drawn_ids,r.origin from trace_requests r
        join {_anchors(case_id)} a on a.id=r.anchor_id
        where r.case_id=? and case when r.direction='target' then a.payee_account else a.payer_account end
              in (select unnest(?::varchar[])) order by r.canvas_id,r.anchor_id,r.direction""", [case_id, accounts])
    # The anchors, read at once; a step the user traced counts while its anchor is
    # on its canvas, an automatic one always. Only main accounts' steps are decided.
    anchors = {row["id"]: _anchor(row) for row in db.q(
        f"select f.*,cast(f.trade_time as varchar) _precise_time from {_anchors(case_id)} f", [])}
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
    beyond = []
    if NARROW and changed is not None:
        steps, beyond = _reachable(case_id, steps, changed, gone)
        # As many as the user traced on the account: past the limit they wait for the refresh, like the waiting rows' steps.
        if len(beyond) > BATCH_STEP_LIMIT:
            mark_stale(case_id)
            refresh_later(case_id)
            beyond = []
        else:
            steps = sorted(steps + beyond, key=lambda step: tuple(step[0][name] for name in ("canvas_id", "anchor_id", "direction")))
    if limit is not None and len(steps) > limit:
        mark_stale(case_id)
        refresh_later(case_id)
        return 0
    removals = {}

    def removed_on(canvas_id):
        if canvas_id not in removals:
            removals[canvas_id] = _removed(case_id, canvas_id)
        return removals[canvas_id]
    # An automatic step draws what the import would have drawn (High 1 of the review of 2a9c0a7).
    # An automatic step whose account is no main account any more draws nothing.
    with ledger_navigation.one_reading():
        decisions = [{"status": "none", "rule": "not_main_account", "rows": [], "candidates": []}
                     if account not in mains else
                     _auto_decision(case_id, decide(case_id, account, anchor, request["direction"]), mains,
                                    removed_on(request["canvas_id"]))
                     if request["origin"] == "auto" else decide(case_id, account, anchor, request["direction"],
                                                               canvas_id=request["canvas_id"])
                     for request, anchor, account in steps]
    decisions = adopt(case_id, decisions, [request["anchor_id"] for request, _, _ in steps])
    # A restored package holds no originals: a destination its local answer drew came with the open question
    # beside it (``packaged_pending``), and cannot be proven anew. A pass over the whole case leaves it while the
    # question is the one that came: the same reason, no candidate it did not have. So does a change that only the whole
    # ledger lets reach it. A change that reaches it otherwise does not.
    whole, far = changed is None and only is not None, {(request["canvas_id"], request["anchor_id"]) for request, _, _ in beyond}
    asked = {(row["canvas_id"], row["anchor_id"]): (row["reason"], set(json.loads(row["candidate_ids"]))) for row in db.q(
        "select canvas_id,anchor_id,reason,candidate_ids from trace_pending where case_id=? and direction='target'",
        [case_id]) if whole or (row["canvas_id"], row["anchor_id"]) in far} if whole or far else {}
    paid = {row["id"]: row["payer_account"] for row in db.q(
        "select id,payer_account from effective_flows_among(?,?)",
        [case_id, sorted({flow for request, _, _ in steps for flow in json.loads(request["drawn_ids"])
                          if (request["canvas_id"], request["anchor_id"]) in asked})])}
    withdrawn = 0
    for (request, anchor, account), decision in zip(steps, decisions):
        canvas_id, anchor_id, direction = request["canvas_id"], request["anchor_id"], request["direction"]
        automatic = request["origin"] == "auto"
        drawn = json.loads(request["drawn_ids"])
        if (drawn and direction == "target" and not automatic and (canvas_id, anchor_id) in asked
                and decision["status"] == "pending" and decision["rule"] == asked[canvas_id, anchor_id][0]
                and {int(row["id"]) for row in decision["candidates"]} <= asked[canvas_id, anchor_id][1]
                and all(paid.get(flow) == account for flow in drawn)):
            record(case_id, canvas_id, anchor_id, direction, decision, [{"id": flow} for flow in drawn])
            continue
        if decision["status"] == "none" and not decision.get("rule") and gone & set(drawn) and not automatic:
            decision = _withdrawn_destination()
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
                    select ?,f.id,? from effective_visible_flows_among(?,?) f where {counterparty.SQL_DRAWABLE}""", [case_id, canvas_id, case_id, draw])
        # An automatic step shows only what is proven: no dot when it is not (it is simply not drawn), unless
        # another ledger's records bar it; its dot shows when its inflow is on the canvas (v21).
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
    # The statement names a raw account. Trace requests use the corresponding
    # effective account, including for automatic steps and reverse traces.
    books = db.q_raw("""select distinct raw_self_account,self_account,currency from effective_flows
        where case_id=? and self_account<>'' and currency in (select unnest(?::varchar[]))""",
        [case_id, sorted({currency for _, currency in scopes})])
    return {row["self_account"] for row in books
            if (balance_chain.account_key(row["raw_self_account"]), row["currency"]) in scopes}


def _journal_changes(case_id, batch_id):
    """The changes a batch makes beside its records: a new journal gap or changed original support can
    invalidate a route even if the same observations and displayed endpoints survive."""
    if batch_id is None or not db.q_raw("select 1 from trace_requests where case_id=? limit 1", [case_id]):
        return []
    # A card the account register gives to an account, or no longer does, moves the records that name it.
    accounts = _statement_accounts(case_id, batch_id) | {row["account"] for row in db.q_raw("""
        select distinct unnest(json_extract_string(json_extract_string(r.details_json,'$.resolution_evidence'),['$.account','$.card'])) account
        from import_records r join import_source_operations o on r.case_id=o.case_id and r.source_id=o.source_id
        where r.case_id=? and o.batch_id=? and r.disposition in ('auxiliary','removed')
          and json_extract_string(json_extract_string(r.details_json,'$.resolution_evidence'),'$.role')='account'""",
        [case_id, batch_id]) if row["account"]}
    change = {"clock": None, "own": None, "zoned": False}
    found = [{**change, "accounts": accounts}] if accounts else []
    if db.q_raw("""select 1 from import_records r join import_source_operations o
            on r.case_id=o.case_id and r.source_id=o.source_id where r.case_id=? and o.batch_id=?
            and (r.disposition in ('unresolved','review','cancelled','duplicate') or r.reason_code='reversal_pair'
                 or r.disposition='removed' and r.reason_code='flow_deleted') limit 1""", [case_id, batch_id]):
        found += _on_whole_ledgers(case_id)
    return found


def _on_whole_ledgers(case_id):
    """A change to what any whole ledger may hold, whosever it is: only the steps such a ledger answers read it."""
    accounts = {row["account"] for row in _routed(case_id)}
    return [{"accounts": accounts, "clock": None, "own": None, "zoned": False, "whole": True}] if accounts else []


def _routed(case_id):
    """The steps the user traced that the account's whole ledger answers, or may (``trace_route``)."""
    from .decisions import trace_route
    return db.q_raw(f"""select t.canvas_id,t.anchor_id,f.payee_account account from trace_requests t
            join {_anchors(case_id)} f on f.id=t.anchor_id
            left join trace_pending p on p.case_id=t.case_id and p.canvas_id=t.canvas_id
                 and p.anchor_id=t.anchor_id and p.direction=t.direction
            where t.case_id=? and t.direction='target' and t.origin='user'
              and (t.route_receipt_json is not null or p.reason in (select unnest(?::varchar[])))""",
            [case_id, sorted(trace_route._PENDING)])


def _of_changed_books(case_id, batch_id, gone):
    """The waiting rows of the case that a batch gave a ledger to stand in, or took it from: until then, or from
    now on, they may be of any account (``ledger_navigation.unposted_may_cancel``). ``gone``: withdrawn just now."""
    books = ledger_navigation.written_books(case_id, None if gone else batch_id)
    return [row for row in ledger_navigation.waiting_rows(case_id) if row.owner and (row.owner in books) is not gone] if books or gone else []


def _waiting_changed(case_id, batch_id, ties=(), *, gone=False):
    """Decide again the steps that waiting rows can answer otherwise since a batch came or went, returning
    how many automatic steps it took off.

    Its own waiting rows, and its payments undone since, reach the destination steps, any of which may rest on
    balances they could hide from, and a waiting one with no time every step of an account it writes. An account whose numbers the batch
    ties together (``number_ties``) may have gained or lost one: there the waiting rows of every batch
    reach every step, as do those whose own ledger came or went with it. Past the import's limit the whole
    case waits for the background refresh, so that no import holds the writers' lock for every step."""
    from app import balance_chain
    if batch_id is None or not (steps := db.q(f"""select t.canvas_id,t.anchor_id,t.direction,
                case when t.direction='target' then f.payee_account else f.payer_account end account,
                t.direction='target' kept
            from trace_requests t join {_anchors(case_id)} f on f.id=t.anchor_id
            where t.case_id=?""", [case_id])):
        return 0
    brought = ledger_navigation.waiting_rows(case_id, batch_id=batch_id)
    # Whether such a row holds a whole ledger back is asked of every one of the case, whenever it was
    # (``ledger_navigation.unposted_of``): a book that came or went, or a number tied, reaches every destination. One
    # that other imports hold as well neither came nor went.
    beside = _of_changed_books(case_id, batch_id, gone)
    brought += beside
    before = set() if gone else ledger_navigation.booked_owners(case_id, batch_id, others=True)
    moved = any(row.owner not in before for row in beside)
    undone = balance_chain.reversed_apart(case_id, batch_id=batch_id)
    if not moved and (owners := {owner for owner, _ in balance_chain.cancelled_apart(case_id) if owner}):
        books = ledger_navigation.booked_owners(case_id, None if gone else batch_id)
        moved = any((owner in books) is not gone and owner not in before for owner in owners)
    if not brought and not undone and not ties and not moved:
        return 0
    reached, every, others, all_undone = [], set(), None, None
    for account, numbers in ledger_navigation.known_numbers(case_id, {step["account"] for step in steps if step["account"]}).items():
        rows, marks = brought, undone
        one = ledger_navigation.maybe_one(case_id, numbers) if ties else numbers
        if named := [tie for tie in ties if tie & one]:
            every.add(account)
            numbers = numbers.union(*named)
            others = ledger_navigation.waiting_rows(case_id) if others is None else others
            all_undone = balance_chain.reversed_apart(case_id) if all_undone is None else all_undone
            rows, marks = [*brought, *others], [*undone, *all_undone]
        if any(row.clock is None and row.ends & numbers for row in rows):
            every.add(account)
        own = ledger_navigation.undone_owners(case_id, account, numbers, {owner for owner, *_ in marks}) if marks else ()
        clocks = [*([None] if moved or named else ()), *(row.clock for row in rows), *(clock for owner, _, clock, _ in marks if owner in own)]
        for clock in {clock and clock.replace(hour=0, minute=0, second=0, microsecond=0) for clock in clocks}:
            reached.append({"accounts": {account}, "clock": clock, "own": None, "zoned": False, "waiting": True,
                            "slack": ledger_navigation.WAITING_SLACK + timedelta(days=1)})
    return rederive(case_id, {account for item in reached for account in item["accounts"]}, changed=reached, limit=BATCH_STEP_LIMIT,
                    only={(step["canvas_id"], step["anchor_id"], step["direction"]) for step in steps
                          if step["kept"] or step["account"] in every})


def after_import(case_id, batch_id):
    """An import changed these accounts' ledgers: the steps traced on them are decided again (M1).

    Returns how many automatically drawn steps it took off the canvas."""
    changed = [*changed_records(case_id, "batch_id=?", [batch_id]), *_journal_changes(case_id, batch_id)]
    return (rederive(case_id, {account for item in changed for account in item["accounts"]}, changed=changed)
            + _waiting_changed(case_id, batch_id, number_ties(case_id, batch_id)))


def forget_flows(case_id, flow_ids, accounts=(), changed=None, batch_id=None, ties=()):
    """A withdrawal removed these records: drop the dots and receipts that name them, then re-decide.

    Called inside the withdrawal's transaction, after the records are gone;
    ``accounts`` are those whose ledgers the withdrawn records were in and
    ``changed`` the records themselves (``changed_records``, read before),
    ``ties`` the numbers it tied together (``number_ties``, read before). A
    receipt goes only with its own record: one whose anchor went stays (L3).
    The main accounts whose ledgers lost records register the automatic
    steps the withdrawal made possible (an inflow between gone). Returns how
    many automatically drawn steps it took off the canvas (Mid 1 of the review
    of 88545dc)."""
    gone = set(map(int, flow_ids))
    beside = _journal_changes(case_id, batch_id)
    guard = {account for item in beside for account in item["accounts"]}
    if not gone:
        return rederive(case_id, guard, changed=beside) + _waiting_changed(case_id, batch_id, ties, gone=True)
    if changed is not None:
        changed = [*changed, *beside]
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
    withdrawn = rederive(case_id, set(accounts) | guard, gone, changed) + _waiting_changed(case_id, batch_id, ties, gone=True)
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


def packaged_refusals(case_id):
    return db.q("select cell,identity from trace_party_refusals where case_id=? order by cell,identity", [case_id])


def restore_refusals(con, case_id, path):
    """They name original rows by content, never a record: each holds again where the case has that row."""
    for cell, identity in con.execute("select cell,identity from read_parquet(?)", [str(path)]).fetchall():
        db.x("insert or ignore into trace_party_refusals(case_id,cell,identity) values (?,?,?)", [case_id, cell, identity])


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
