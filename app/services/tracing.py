"""Bulk tracing draws only proven destinations (F31, P4).

``ledger_navigation.proven`` decides each step. A step it cannot decide draws
nothing; its anchor is kept in ``trace_pending`` for the canvas and carries a
dot that opens the trace review, until the anchor leaves the canvas or one of
its candidates is put on it. Callers own the case transaction.
"""
import json

from app import db, ledger_navigation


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
    return [{"status": "pending", "rule": "original_refuted", "rows": []}
            if decision["status"] == "proven" and any(receipts[int(row["id"])]["evidence_status"] == "refuted"
                                                     for row in decision["rows"]) else decision
            for decision in decisions]


def record(case_id, canvas_id, anchor_id, direction, decision, candidates):
    """Keep an undecided step for the canvas; a decided or empty step clears it."""
    db.x("delete from trace_pending where case_id=? and canvas_id=? and anchor_id=? and direction=?",
         [case_id, canvas_id, anchor_id, direction])
    if decision["status"] == "pending":
        db.x("""insert into trace_pending(case_id,canvas_id,anchor_id,direction,reason,candidate_ids)
                values (?,?,?,?,?,?)""",
             [case_id, canvas_id, anchor_id, direction, decision["rule"],
              json.dumps(sorted(int(row["id"]) for row in candidates))])


def pending_on_canvas(case_id, canvas_id):
    """Undecided anchors on the canvas none of whose candidates the canvas shows."""
    tracked = {row["flow_id"] for row in db.q(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])}
    result = []
    for row in db.q("""select anchor_id,direction,reason,candidate_ids from trace_pending
            where case_id=? and canvas_id=? order by anchor_id,direction""", [case_id, canvas_id]):
        if row["anchor_id"] in tracked and not tracked.intersection(json.loads(row["candidate_ids"])):
            result.append({"anchor_id": str(row["anchor_id"]), "direction": row["direction"], "reason": row["reason"]})
    return result


def _anchor(row):
    precise = row.pop("_precise_time")
    row["trade_time"] = row.get("trade_time_original") or precise
    return row


def between_mains(case_id, *, count=5, limit=200, originals=True):
    """After an import, draw on the default canvas the proven steps between main accounts.

    A main account's outflow to another main account is drawn with the inflow
    it is proved to carry on (the same rule as a user's trace, over the same
    nearest ``count`` records). Destinations to other accounts wait for the
    user's trace. Returns the IDs added.
    """
    mains = sorted(row["account"] for row in db.q(
        "select account from effective_main_accounts where case_id=?", [case_id]))
    if len(mains) < 2:
        return []
    debits = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows f
        where case_id=? and payer_account in (select unnest(?::varchar[])) and payee_account in (select unnest(?::varchar[]))
          and payer_account<>payee_account and (self_account=payer_account or coalesce(self_account,'')='')
        order by id limit ?""", [case_id, mains, mains, limit])]
    main_set, found = set(mains), []
    for debit in debits:
        account = debit["payer_account"]
        for credit in ledger_navigation.neighbors(case_id, account, debit, "source", count)["rows"]:
            decision = ledger_navigation.proven(
                case_id, account, credit, "target", ledger_navigation.neighbors(case_id, account, credit, "target", count))
            steps = decision["rows"]
            if (decision["status"] == "proven" and any(row["id"] == debit["id"] for row in steps)
                    and all(row["payee_account"] in main_set for row in steps)):
                found.append((credit, decision))
    added = set()
    adopted = adopt(case_id, [decision for _, decision in found], [credit["id"] for credit, _ in found], originals=originals)
    for (credit, _), decision in zip(found, adopted):
        if decision["status"] == "proven":
            added.update([credit["id"], *(row["id"] for row in decision["rows"])])
    if added:
        db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
                select ?,id,0 from effective_visible_flows where case_id=? and id in (select unnest(?::bigint[]))""",
             [case_id, case_id, sorted(added)])
    return sorted(added)


def after_restore(case_id, *, count=5, limit=500):
    """Derive again after a restore what can be derived without the originals.

    ``trace_pending`` is derived and stays out of .fundcase; verification
    receipts travel in it (format 10) and were admitted by the restore. The
    same rules run as after an import: the proven steps between main accounts
    (``between_mains``), then, on each canvas, every tracked inflow a main
    account receives from outside the main accounts (at most ``limit``) is
    decided again over the nearest ``count`` records. A drawn proven step
    keeps its carried receipt, or reads pending (``original_unavailable``)
    without one; nothing is read from an original the package does not hold.
    An undecided step none of whose candidates is on the canvas gets its dot
    back. Callers own the transaction.
    """
    between_mains(case_id, count=count, originals=False)
    mains = sorted(row["account"] for row in db.q(
        "select account from effective_main_accounts where case_id=?", [case_id]))
    if not mains:
        return
    for canvas in [row["canvas_id"] for row in db.q(
            "select distinct canvas_id from tracked_flows where case_id=? order by canvas_id", [case_id])]:
        tracked = {row["flow_id"] for row in db.q(
            "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas])}
        anchors = [_anchor(row) for row in db.q("""select f.*,cast(trade_time as varchar) _precise_time
            from effective_flows f join tracked_flows t on t.case_id=f.case_id and t.flow_id=f.id
            where f.case_id=? and t.canvas_id=? and f.payee_account in (select unnest(?::varchar[]))
              and coalesce(f.payer_account,'') not in (select unnest(?::varchar[]))
            order by f.id limit ?""", [case_id, canvas, mains, mains, limit])]
        drawn = []
        for anchor in anchors:
            navigation = ledger_navigation.neighbors(case_id, anchor["payee_account"], anchor, "target", count)
            decision = ledger_navigation.proven(case_id, anchor["payee_account"], anchor, "target", navigation)
            if decision["status"] == "proven" and all(row["id"] in tracked for row in decision["rows"]):
                drawn.append((anchor["id"], decision))
            elif decision["status"] == "pending" and not tracked.intersection(row["id"] for row in navigation["rows"]):
                record(case_id, canvas, anchor["id"], "target", decision, navigation["rows"])
        adopt(case_id, [decision for _, decision in drawn], [anchor for anchor, _ in drawn], originals=False)
