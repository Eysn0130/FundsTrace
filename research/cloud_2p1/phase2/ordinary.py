"""Verified readback of native rules that already settle a complete question.

No enrollment grant for a model and no new financial table. For a native trace
the only extra persisted data is the same original census authorization used by
the extension. Existing pair rules need no additional persisted state.
"""
from dataclasses import dataclass

from app import analysis_snapshot, db, ledger_navigation as ledger, mirror_pairs
from app.services import imports, tracing
from app.services.decisions import trace_route

from . import intake, routes, scopes
from .composition import controlled
from .engine import evaluate
from .inventory import Incomplete, check_flows, digest, ensure, inventory

POLICY = "ordinary_complete_window_v1"


@dataclass(frozen=True)
class Fold:
    payer: int
    receiver: int
    kept: int
    rule: str


@dataclass(frozen=True)
class Path:
    anchor: int
    targets: tuple
    tracked: tuple
    rule: str
    receipt: dict | None


def active_sources(case):
    controlled()
    with db._lock:
        rows = db.q_raw("""select source_id,batch_id from import_source_operations
                           where case_id=? and active order by batch_id""", [case])
        return tuple(intake.Source(case, r["source_id"], str(r["batch_id"]),
                     imports._source_session(case,r["source_id"])["sha256"]) for r in rows)


def pair(case, sources):
    """Accept only an extant, symmetric native rule on the two full, registered books."""
    controlled()
    with db._lock:
        if len(sources) != 2:
            return
        try:
            source = inventory(case,sources)
            if len(source.by_id) != 2:
                return
            verified = evaluate("issuer",source.originals)
            if verified["status"] != "supported":
                return
            proof = verified["proof"]
            check_flows(case,source,"issuer")
            a,b = source.id(proof["payer"]), source.id(proof["receiver"])
            ensure({a,b} == set(source.by_id) and not proof["excluded"], "unexpected rival")
            ensure(not db.q_raw("select 1 from mirror_decisions where case_id=?",[case]), "judged")
            stored = db.q_raw("select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=?",[case])
            ensure(len(stored)==2 and {r["flow_id"] for r in stored} == {a,b} and all(
                {r["peer_id"], r["flow_id"]} == {a,b} and r["kept_id"] in (a,b) and r["rule"]
                for r in stored), "missing native fold")
            ensure(len({(r["rule"],r["kept_id"]) for r in stored}) == 1 and
                   set(mirror_pairs.rule_pairs(case,[a,b])) == {a,b}, "inconsistent native fold")
            return Fold(a,b,stored[0]["kept_id"],stored[0]["rule"])
        except Incomplete:
            return


def _cleared(receipt, proof, rows):
    """The debit is larger than the credit. Every cent of this credit went there."""
    ensure(len(rows) == 2 and receipt and receipt["result"] == proof["kind"] == "destination"
           and not receipt.get("open_peer") and not receipt.get("unnamed")
           and receipt["proof"]["basis"] == proof["basis"] == "balance_cleared", "no clearance proof")
    anchor, debit = rows
    credit = format(anchor["amount"], ".2f")
    total = format(debit["amount"], ".2f")
    data = receipt["proof"]
    ensure(debit["balance"] == 0 and debit["amount"] == anchor["balance"] > anchor["amount"] > 0
           and format(debit["amount"]-anchor["amount"], ".2f") == proof["opening"]
           and data["total"] == total and data["certain"] == credit
           and proof["joint"] == [credit,credit], "overstated principal")
    routes.allocations(receipt, proof, rows)
    ensure(proof["targets"][0]["bounds"] == proof["joint"], "wrong cleared share")


def _plan(case, original, ids, manifest):
    current, proof, rows = routes.complete_ledger(case, original, ids, manifest)
    anchor = rows[0]
    native = ledger.proven(case,anchor["self_account"],anchor,"target")
    expected = [r["id"] for r in rows[1:]]
    ensure(not native.get("_currency_break") and
           [int(r["id"]) for r in native.get("candidates",[])] == expected, "incomplete native rivals")
    if native["status"] == "proven":
        # When any prior money can contribute, only the mixed-allocation extension
        # may use an apparent exact match. No subset can authorize the whole.
        ensure(proof["kind"] == "destination" and "basis" not in proof
               and sorted(int(r["id"]) for r in native["rows"]) == sorted(expected), "correspondence only")
    else:
        ensure(native["status"] == "pending", "unresolved ledger")
        window = trace_route._originals(case, analysis_snapshot.revision(case), rows)
        ensure(window and window.material is not None, "missing original")
        assessment = trace_route.rule_result(case,window)
        ensure(assessment and assessment["result"] == proof["kind"] and
               assessment["row_ids"] == list(map(str,expected)), "native check disagrees")
        if proof["kind"] == "range":
            routes._match(assessment,proof,rows)
        elif "basis" in proof:
            _cleared(assessment,proof,rows)
    seal = digest([proof,native["rule"],expected])
    return scopes.Scope(case,POLICY,(original,),current.seal,seal,ids,manifest), proof, rows, native["rule"]


def offer(case, original, ids, manifest):
    controlled()
    try:
        with db._lock, ledger.one_reading():
            revision = analysis_snapshot.revision(case)
            ensure(not scopes.get(case,POLICY) and not scopes.get(case,routes.POLICY) and
                   not db.q_raw("select 1 from trace_requests where case_id=?",[case]), "already traced")
            scope, *_ = _plan(case,original,tuple(ids),tuple(manifest))
            ensure(revision == analysis_snapshot.revision(case),"changed revision")
            return scopes.Grant(revision,scope)
    except Incomplete:
        return None


def read(case):
    controlled()
    with db._lock, ledger.one_reading():
        current = scopes.get(case,POLICY)
        ensure(current and len(current.sources) == 1, "not bound")
        scope,proof,rows,rule = _plan(case,current.sources[0],current.ids,current.manifest)
        ensure(current == scope, "native question changed")
        anchor = rows[0]["id"]
        ids = tuple(row["id"] for row in rows[1:])
        requests = db.q_raw("select anchor_id, direction, origin from trace_requests where case_id=?",[case])
        ensure(requests == [dict(anchor_id=anchor,direction="target",origin="user")]
               and not db.q_raw("select 1 from trace_pending where case_id=?",[case]), "missing settled request")
        drawn = tuple(r["flow_id"] for r in db.q_raw(
            "select flow_id from tracked_flows where case_id=? order by flow_id",[case]))
        receipt = tracing.route_receipt(case,0,anchor,reread=True)
        if receipt:
            ensure(receipt["actor"] == "rule" and receipt["result"] == proof["kind"]
                   and receipt["row_ids"] == list(map(str,ids)), "incomplete rule proof")
        if proof["kind"] == "range":
            ensure(drawn == (anchor,) and receipt, "range drawn or unsettled")
            routes._match(receipt,proof,rows)
        else:
            ensure(drawn == tuple(sorted([anchor,*ids])), "incomplete destination")
            if "basis" in proof:
                _cleared(receipt,proof,rows)
        return Path(anchor,ids,drawn,rule,receipt)


def adopt(case, permit):
    from app.main import BulkTrackIn, track_bulk
    controlled()
    with db.transaction():
        ensure(isinstance(permit,scopes.Grant) and permit.scope.case == case and permit.scope.policy == POLICY
               and permit.revision == analysis_snapshot.revision(case), "stale native trace grant")
        scope = permit.scope
        ensure(len(scope.sources) == 1 and offer(case,scope.sources[0],scope.ids,scope.manifest) == permit,
               "stale native trace grant")
        anchor = inventory(case,scope.sources).id((0,3))
        scopes.bind(scope)
        reply = track_bulk(BulkTrackIn(case_id=case,flow_ids=[anchor],direction="target",
                                      x=len(scope.ids)-1,expected_ids=[]))
        ensure(reply["ok"] and len(reply["detail"]) == 1, "native trace rejected")
        return read(case)
