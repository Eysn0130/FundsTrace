"""Allocate the full mixed-money window, including when an amount match covers only a subset.

The amount result remains recorded in the grant digest. A separate question about
every debit is open only when the actual source-backed range can answer it. Native
direct_result and revalidate perform their usual checks before and after the write.
"""
from contextlib import contextmanager

from app import analysis_snapshot, db, ledger_navigation as ledger
from app.services import tracing
from app.services.decisions import trace_route as routes

from . import intake, scopes
from .composition import controlled
from .engine import evaluate
from .inventory import Incomplete, check_flows, digest, ensure, inventory

POLICY = "complete_original_allocation_v1"
REASON = "amount_match_requires_allocation"
STALE = "allocation_scope_changed"
EXACT = ("exact_amount", "exact_sum")


def _correspondence(answer):
    return (answer["status"] == "proven" and answer["rule"] in EXACT and not answer.get("_currency_break")
            and 0 < len(answer["rows"]) <= len(answer["candidates"])
            and {int(r["id"]) for r in answer["rows"]} <= {int(r["id"]) for r in answer["candidates"]})


def complete_ledger(case, source, ids, manifest):
    current = inventory(case, [source])
    result = evaluate("window", current.originals, ids=ids, manifest=manifest)
    ensure(result["status"] == "supported", result.get("reason"))
    proof = result["proof"]
    table = check_flows(case, current, "window")
    rows = [table[current.id((0, n))] for n in range(3, len(current.cells)+2)]
    ensure(len(rows) == len(ids), "unexplained posting")
    ensure(not db.q_raw("select 1 from trace_judgments where case_id=?", [case]), "judged")
    ensure(not db.q_raw("select 1 from mirror_pairs where case_id=?", [case]), "other ledger")
    ensure(rows[0]["self_account"] == rows[0]["payee_account"] and
           rows[0]["self_account"] in tracing.main_accounts(case)
           and intake.automatic_owner(case, rows[0]["self_account"]), "not the automatic main account")
    return current, proof, rows


def _registered(case, source, ids, manifest):
    checked = complete_ledger(case, source, ids, manifest)
    ensure(checked[1]["kind"] == "range", "outside range policy")
    return checked


def _scope(case, source, ids, manifest, registered, answer):
    inventory_, rust, rows = registered
    ensure(_correspondence(answer) and [int(r["id"]) for r in answer["candidates"]] ==
           [r["id"] for r in rows[1:]], "subset outside original window")
    # The original question and every member of both answers are part of the authorization.
    seal = digest([rust, answer["rule"], [str(r["id"]) for r in answer["rows"]]])
    return scopes.Scope(case, POLICY, (source,), inventory_.seal, seal, tuple(ids), tuple(manifest))


def _match(result, proof, rows):
    ensure(routes.settled_range(result), "not a settled range")
    allocations(result, proof, rows)


def allocations(result, proof, rows):
    data = result["proof"]
    ensure(result["row_ids"] == [str(r["id"]) for r in rows[1:]] and data["currency"] == proof["currency"]
           and [data["lower"], data["upper"]] == proof["joint"], "joint range differs")
    supplied = data["allocations"]
    ensure(len(supplied) == len(proof["targets"]) == len(rows)-1, "partial allocation")
    for cell, row, target in zip(supplied, rows[1:], proof["targets"], strict=True):
        ensure(str(cell["flow_id"]) == str(row["id"]) and cell["source_row"] == target["row"]
               and format(row["amount"], ".2f") == target["amount"]
               and [cell["lower"], cell["upper"]] == target["bounds"], "wrong target")


def offer(case, source, ids, manifest):
    controlled()
    try:
        with db._lock, ledger.one_reading():
            ensure(not scopes.get(case, POLICY), "already bound")
            revision = analysis_snapshot.revision(case)
            data = _registered(case, source, ids, manifest)
            _, proof, rows = data
            anchor = rows[0]
            ensure(not db.q_raw("select 1 from trace_requests where case_id=?", [case]), "existing request")
            account = anchor["self_account"]
            answer = ledger.proven(case, account, anchor, "target")
            scope = _scope(case, source, ids, manifest, data, answer)
            window = routes._originals(case, revision, rows)
            ensure(window is not None, "incomplete original window")
            _match(routes.rule_result(case, window), proof, rows)
            ensure(analysis_snapshot.revision(case) == revision, "changed revision")
            return scopes.Grant(revision, scope)
    except Incomplete:
        return None


@contextmanager
def install():
    controlled()
    standard, pending = ledger.proven, routes._PENDING

    def full_window(case_id, account, anchor, direction):
        answer = standard(case_id, account, anchor, direction)
        if direction != "target":
            return answer
        active = scopes.get(case_id, POLICY)
        if active is None:
            return answer
        source, = active.sources
        # This product records physical row 3 as record 2, after the CSV heading.
        if not db.q_raw("""select 1 from flow_sources where case_id=? and source_id=?
                           and source_row=2 and flow_id=?""", [case_id, source.upload, int(anchor["id"])]):
            return answer
        try:
            data = _registered(case_id, source, active.ids, active.manifest)
            ensure(int(anchor["id"]) == data[2][0]["id"] and account == data[2][0]["self_account"]
                   and _scope(case_id, source, active.ids, active.manifest, data, answer) == active,
                   "stale subset")
        except Incomplete:
            # Do not fall through from a stale range to an apparent exact-amount edge.
            # This reason deliberately cannot trigger an automatic route proof.
            return {**answer, "status": "pending", "rule": STALE, "rows": []}
        # The amount match proves a correspondence. It does not allocate the remaining funds.
        # Leave the complete question to the original-backed balance proof, never draw a range.
        return {**answer, "status": "pending", "rule": REASON, "rows": []}

    ledger.proven = full_window
    routes._PENDING = pending | {REASON}
    try:
        yield
    finally:
        ledger.proven, routes._PENDING = standard, pending


def read(case):
    scope = scopes.get(case, POLICY)
    ensure(scope is not None, "no window scope")
    _, proof, rows = _registered(case, scope.sources[0], scope.ids, scope.manifest)
    anchor = rows[0]["id"]
    receipt = tracing.route_receipt(case, 0, anchor, reread=True)
    ensure(receipt and receipt["actor"] == "rule" and receipt["pending_reason"] == REASON, "no live route")
    _match(receipt, proof, rows)
    ensure(not db.q_raw("select 1 from trace_pending where case_id=?", [case]), "pending after proof")
    drawn = db.q_raw("select flow_id from tracked_flows where case_id=?", [case])
    ensure([r["flow_id"] for r in drawn] == [anchor], "range drew a payment")
    return receipt


def adopt(case, permit):
    from app.main import BulkTrackIn, track_bulk
    controlled()
    with db.transaction():
        ensure(isinstance(permit, scopes.Grant) and permit.scope.case == case
               and permit.revision == analysis_snapshot.revision(case), "stale window grant")
        scope = permit.scope
        ensure(len(scope.sources) == 1 and
               offer(case, scope.sources[0], scope.ids, scope.manifest) == permit, "stale window grant")
        anchor = inventory(case, scope.sources).id((0, 3))
        scopes.bind(scope)
        result = track_bulk(BulkTrackIn(case_id=case, flow_ids=[anchor], direction="target", x=len(scope.ids)-1, expected_ids=[]))
        ensure(result["ok"] and len(result["detail"]) == 1 and result["detail"][0]["reason"] == "range"
               and not result["detail"][0]["picked_ids"], "unexpected destination")
        return read(case)
