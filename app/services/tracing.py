"""Bulk tracing draws only proven destinations (F31, P4).

``ledger_navigation.proven`` decides each step. A step it cannot decide draws
nothing; its anchor is kept in ``trace_pending`` for the canvas and carries a
dot that opens the trace review. The dot goes only when that anchor's own
question is answered: the rule, deciding it again, proves the step; the user
judges it in the review opened at the anchor; or the anchor leaves the canvas
(it shows again when the anchor returns). Another record the rule considered
put on the canvas answers nothing: it only has the step decided again. A
record the user removed from a canvas is kept in ``untracked_flows`` and never
put back by an automatic step. Callers own the case transaction.
"""
import json

from app import counterparty, db, ledger_navigation

# A batch whose steps between main accounts exceed this is not drawn at all.
BATCH_STEP_LIMIT = 200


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
    """Undecided steps whose anchor is on the canvas."""
    return [{"anchor_id": str(row["anchor_id"]), "direction": row["direction"], "reason": row["reason"]}
            for row in db.q("""select p.anchor_id,p.direction,p.reason from trace_pending p
                join tracked_flows t on t.case_id=p.case_id and t.canvas_id=p.canvas_id and t.flow_id=p.anchor_id
                where p.case_id=? and p.canvas_id=? order by p.anchor_id,p.direction""", [case_id, canvas_id])]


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

    A record on the step's side (paid from the anchor's payee, for a
    destination; paid to its payer, for a source) settles that dot."""
    ids = sorted(set(map(int, flow_ids)) - {int(anchor_id or 0)})
    if not anchor_id or not ids:
        return
    anchor = db.q("select payer_account,payee_account from effective_flows where case_id=? and id=?", [case_id, int(anchor_id)])
    if not anchor:
        return
    added = db.q("select payer_account,payee_account from effective_flows where case_id=? and id in (select unnest(?::bigint[]))",
                 [case_id, ids])
    sides = {"target": any(row["payer_account"] and row["payer_account"] == anchor[0]["payee_account"] for row in added),
             "source": any(row["payee_account"] and row["payee_account"] == anchor[0]["payer_account"] for row in added)}
    for direction in (direction for direction, answered in sides.items() if answered):
        db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
             [case_id, canvas_id, int(anchor_id), direction])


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


def between_mains(case_id, batch_id):
    """After an import, draw on the default canvas the proven steps between main accounts that touch the batch.

    A step is an inflow of a main account and its proven destinations, all of
    them paid to main accounts, the inflow or a destination being a record of
    the batch (or folded with one). Destinations to other accounts wait for
    the user's trace; a record the user removed from the default canvas is
    never put back. A batch with more than BATCH_STEP_LIMIT inflows to decide
    draws nothing, and says how many (its result is then not order-dependent).
    Returns ``{"added": [ids], "skipped": count or None}``.
    """
    mains = sorted(row["account"] for row in db.q(
        "select account from effective_main_accounts where case_id=?", [case_id]))
    if len(mains) < 2:
        return {"added": [], "skipped": None}
    batch = _fold_mates(case_id, [row["id"] for row in db.q(
        "select id from flows where case_id=? and batch_id=?", [case_id, batch_id])])
    if not batch:
        return {"added": [], "skipped": None}
    related = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows f
        where f.case_id=? and f.id in (select unnest(?::bigint[])) and f.payee_account in (select unnest(?::varchar[]))
          and f.payer_account is distinct from f.payee_account""", [case_id, sorted(batch), mains])]
    credits = {}
    for row in related:
        if row["payer_account"] in mains and (row["self_account"] == row["payer_account"] or not row["self_account"]):
            # A payment between main accounts: the step that may carry it starts at the payer's last inflow.
            earlier = ledger_navigation.neighbors(case_id, row["payer_account"], row, "source", 1)
            if earlier["status"] == "ok" and earlier["rows"]:
                credits.setdefault(int(earlier["rows"][0]["id"]), earlier["rows"][0])
        if row["self_account"] == row["payee_account"] or not row["self_account"]:
            credits.setdefault(int(row["id"]), row)
    if len(credits) > BATCH_STEP_LIMIT:
        return {"added": [], "skipped": len(credits)}
    removed_ids = {row["flow_id"] for row in db.q(
        "select flow_id from untracked_flows where case_id=? and canvas_id=0", [case_id])}
    main_set, found = set(mains), []
    # Content order, never import IDs: every step is decided on its own anyway.
    for credit in sorted(credits.values(), key=lambda row: (
            str(row["trade_time"]), str(row["amount"]), row["payer_account"] or "", row["payee_account"] or "",
            row.get("trade_no") or "")):
        decision = ledger_navigation.proven(case_id, credit["payee_account"], credit, "target")
        steps = decision["rows"]
        ids = {int(credit["id"]), *(int(row["id"]) for row in steps)}
        if (decision["status"] == "proven" and all(row["payee_account"] in main_set for row in steps)
                and ids & batch and not _fold_mates(case_id, ids) & removed_ids):
            found.append((credit, decision))
    added = set()
    adopted = adopt(case_id, [decision for _, decision in found], [credit["id"] for credit, _ in found])
    for (credit, _), decision in zip(found, adopted):
        if decision["status"] == "proven":
            added.update([int(credit["id"]), *(int(row["id"]) for row in decision["rows"])])
    if added:
        db.x(f"""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
                select ?,f.id,0 from effective_visible_flows f where f.case_id=? and f.id in (select unnest(?::bigint[]))
                  and {counterparty.SQL_DRAWABLE}""",
             [case_id, case_id, sorted(added)])
        reconsider(case_id, 0, added)
    return {"added": sorted(added), "skipped": None}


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
        decision = ledger_navigation.proven(case_id, account, anchor, direction)
        if decision["status"] == "pending":
            record(case_id, canvas_id, anchor_id, direction, decision, shown)


def forget_flows(case_id, flow_ids):
    """A withdrawal removed these records: drop the dots and receipts that name them, then re-decide.

    Called inside the withdrawal's transaction, after the records are gone."""
    gone = set(map(int, flow_ids))
    if not gone:
        return
    affected = []
    for row in db.q("select canvas_id,anchor_id,direction,candidate_ids from trace_pending where case_id=?", [case_id]):
        if row["anchor_id"] in gone or gone & set(json.loads(row["candidate_ids"])):
            db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
                 [case_id, row["canvas_id"], row["anchor_id"], row["direction"]])
            if row["anchor_id"] not in gone:
                affected.append((row["canvas_id"], row["anchor_id"], row["direction"]))
    db.x("""delete from trace_verifications where case_id=? and (flow_id in (select unnest(?::bigint[]))
            or try_cast(json_extract_string(receipt_json,'$.anchor_id') as bigint) in (select unnest(?::bigint[])))""",
         [case_id, sorted(gone), sorted(gone)])
    db.x("delete from untracked_flows where case_id=? and flow_id in (select unnest(?::bigint[]))", [case_id, sorted(gone)])
    rejudge(case_id, affected)


# ---------------- tracing state in a case package (format 10) ----------------

def packaged_pending(case_id):
    """The dots a package carries, each bound to the original rows of its anchor and candidates.

    A dot whose records have no registered original row cannot be bound and
    is derived again on restore."""
    rows = db.q("select canvas_id,anchor_id,direction,reason,candidate_ids from trace_pending where case_id=? "
                "order by canvas_id,anchor_id,direction", [case_id])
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


def packaged_removals(case_id):
    return db.q("select canvas_id,flow_id from untracked_flows where case_id=? order by canvas_id,flow_id", [case_id])


def restore_removals(con, case_id, path, flow_mapping, canvas_mapping):
    con.execute(f"""insert or ignore into untracked_flows(case_id,canvas_id,flow_id)
        select ?,case when p.canvas_id=0 then 0 else c.new_id end,f.new_id from read_parquet(?) p
        join {flow_mapping} f on f.old_id=p.flow_id left join {canvas_mapping} c on c.old_id=p.canvas_id
        where p.canvas_id=0 or c.new_id is not null""", [case_id, str(path)])
