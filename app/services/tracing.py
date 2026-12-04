"""Bulk tracing draws only proven destinations (F31, P4).

``ledger_navigation.proven`` decides each step. A step it cannot decide draws
nothing; its anchor is kept in ``trace_pending`` for the canvas and carries a
dot that opens the trace review, until the anchor leaves the canvas or one of
its candidates is put on it. Callers own the case transaction.
"""
import json

from app import db, ledger_navigation


def adopt(case_id, decision):
    """Check each proven destination against its original before it is drawn (F32).

    The check is written back to the record (verified when the original
    supports its counterparty column). An original that contradicts a step
    leaves the step undecided instead of drawing it."""
    if decision["status"] != "proven":
        return decision
    from .trace_review import auto_verify
    receipts = [auto_verify(case_id, int(row["id"])) for row in decision["rows"]]
    if any(receipt["evidence_status"] == "refuted" for receipt in receipts):
        return {"status": "pending", "rule": "original_refuted", "rows": []}
    return decision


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


def between_mains(case_id, *, count=5, limit=200):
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
    main_set, added = set(mains), set()
    for debit in debits:
        account = debit["payer_account"]
        for credit in ledger_navigation.neighbors(case_id, account, debit, "source", count)["rows"]:
            decision = ledger_navigation.proven(
                case_id, account, credit, "target", ledger_navigation.neighbors(case_id, account, credit, "target", count))
            steps = decision["rows"]
            if (decision["status"] == "proven" and any(row["id"] == debit["id"] for row in steps)
                    and all(row["payee_account"] in main_set for row in steps)
                    and adopt(case_id, decision)["status"] == "proven"):
                added.update([credit["id"], *(row["id"] for row in steps)])
    if added:
        db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
                select ?,id,0 from effective_visible_flows where case_id=? and id in (select unnest(?::bigint[]))""",
             [case_id, case_id, sorted(added)])
    return sorted(added)
