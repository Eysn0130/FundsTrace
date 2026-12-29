"""Ledger, route receipt, review drawer, principal witnesses and withdrawal checks."""
from dataclasses import asdict, replace
from decimal import Decimal

from app import db
from app.services import tracing
from app.services.decisions import trace_route
from .. import conditional, windows
from ..lifecycle import snapshot
from . import fresh, intake, ordinary, postings, routes, scopes
from .engine import evaluate, require
from .inventory import Incomplete, check_flows, inventory


class Abort(Exception):
    pass


def refuse(case, permit):
    native = permit.scope.policy == ordinary.POLICY
    try:
        (ordinary if native else routes).adopt(case, permit)
    except Incomplete as error:
        reason = "stale native trace grant" if native else "stale window grant"
        require(str(error) == reason, "unexpected refusal")
    else:
        raise ValueError("stale window accepted")


def scope(f, source):
    return dict(sources=[o.digest for o in f.originals()], case=source.case, source=asdict(source))


def movements(f, source):
    current = inventory(source.case, [source])
    table = check_flows(source.case, current, "window")
    links = {str(current.id([0, row])): ident for row, ident in enumerate(f.ids, 3)}
    require(len(links) == len(table)-1 and tuple(links.values()) == f.manifest, "coverage")
    return current, links


def terms(f, current):
    opening = conditional.units(current.cells[0, 2][8])
    rows = []
    for i, ident in enumerate(f.ids, 3):
        raw = current.cells[0, i]
        rows.append(windows.Line(ident, raw[0], conditional.units(raw[6]), conditional.units(raw[8]), raw[3], raw[7]))
    return windows.Window(opening, tuple(rows), f.manifest, rows[0].currency)


def inspect(client, source, f, proof):
    case = source.case
    current, links = movements(f, source)
    anchor, *targets = links
    ledger = terms(f, current)
    physical = {n: {"flow_id": key} for n, key in enumerate(links, 3)}
    request = conditional.request(case, current.cells[0, 3][1], ledger.currency, physical, day=ledger.rows[0].clock[:10])
    principal = conditional.read(client, request)
    detail = conditional.inspect(principal, request, ledger, links)
    require(detail["status"] == "ok" and detail["opening"] == proof["opening"], "opening or principal")
    actual = [(r["id"], r["amount"], [r["min"], r["max"]]) for r in detail["targets"]]
    expected = [(r["id"], r["amount"], r["bounds"]) for r in proof["targets"]]
    require(actual == expected, "not the whole ledger")
    visible = intake.checked(client.get(f"/api/context/{anchor}", params=dict(case_id=case, canvas_id=0,
                             x=len(targets), review="true")))["review"]
    step, = [v for v in visible["trace_steps"] if v["direction"] == "target"]
    shown = visible["principal"]["target"]
    require(shown["status"] == "ok" and sorted((links[t["id"]], t["amount"], [t["min"], t["max"]])
            for t in shown["targets"]) == sorted(expected), "incomplete visible shares")
    canvas = intake.checked(client.get("/api/graph", params={"case_id": case}))
    tracked = set(map(str, canvas["tracked_ids"]))
    require(not canvas["trace_pending"] and not db.q_raw("select 1 from trace_judgments where case_id=?", [case]),
            "pending or answered by user")
    receipt = tracing.route_receipt(case, 0, int(anchor), reread=True)
    if receipt:
        require(receipt["actor"] == step["route_actor"] == "rule" and step["route_result"] == receipt["result"]
                and step["proof"] == receipt["proof"] and step["row_ids"] == receipt["row_ids"] == targets,
                "unverified stored rule")
    if proof["kind"] == "range":
        require(tracked == {anchor} and step["status"] == "pending" and trace_route.settled_range(receipt),
                "range drawn or unresolved")
        routes._match(receipt, proof, [dict(id=int(i), amount=Decimal(row.amount) / 100) for i, row in
                                     zip(links, ledger.rows, strict=True)])
    else:
        require(tracked == set(links) and step["status"] == "proven", "missing destination")
        if receipt:
            require(receipt["result"] == "destination", "wrong destination")
    records = db.q_raw("select anchor_id,direction,origin from trace_requests where case_id=?", [case])
    require(records == [dict(anchor_id=int(anchor), direction="target", origin="user")], "duplicate trace")
    return (dict(kind=proof["kind"], rows=len(links), targets=[dict(id=t["id"], bounds=[t["min"], t["max"]],
                 amount=t["amount"]) for t in detail["targets"]], joint=proof["joint"], currency=ledger.currency,
                 rule=step["rule"], selected=[links[t] for t in targets if t in tracked]),
            {**request, "expected_revision": principal["revision"]})


def track(client, case, anchor, count):
    out = intake.checked(client.post("/api/track/bulk", json=dict(case_id=case, direction="target",
                                                                  flow_ids=[int(anchor)], x=count)))
    detail, = out["detail"]
    require(out["ok"] and detail["is_main"], "unreadable trace")
    return detail


def sidecar(f):
    """Compare the external source-record inventory to the physical order before authorizing a trace."""
    reason = None
    if len(set(f.ids)) != len(f.ids):
        reason = "repeated_source_id"
    elif f.ids != f.manifest:
        reason = "missing_manifest_member"
    return dict(original_limit=reason, manifest_sha256=fresh.digest(fresh.binary([f.ids, f.manifest])))


def refused(client, f, source):
    from app.services import imports
    case = source.case
    receipt = imports._source_session(case, source.upload)
    require(receipt["sha256"] == source.digest and receipt["stage"] == "done", "missing ledger")
    with imports._source(receipt, snapshot=True) as stream:
        require(stream.read() == f.bodies[0], "different ledger bytes")
    require(intake.automatic_owner(case, intake.window_owner(f.bodies[0])), "explicit owner")
    for policy in (ordinary, routes):
        require(policy.offer(case, source, f.ids, f.manifest) is None
                and not scopes.get(case, policy.POLICY), "unexpected authority")
    for table in ("trace_requests", "trace_judgments", "tracked_flows", "trace_pending"):
        require(not db.q_raw(f"select 1 from {table} where case_id=?", [case]), "unexpected trace")
    graph = intake.checked(client.get("/api/graph", params={"case_id": case}))
    require(not graph["tracked_ids"] and not graph["trace_pending"], "unverified drawing")


def apply(client, f):
    verdict = evaluate("window", f.originals(), ids=f.ids, manifest=f.manifest)
    record = sidecar(f)
    require(bool(record["original_limit"]) == (verdict.get("reason") == "manifest"),
            "inconsistent external manifest")
    case = intake.new_case(client)
    source = intake.register(client, case, f.bodies[0], "matching.csv", window=True)
    require(intake.automatic_owner(case, intake.window_owner(f.bodies[0])), "explicit owner")
    extension = routes.offer(case, source, f.ids, f.manifest)
    native = ordinary.offer(case, source, f.ids, f.manifest)
    require(not (extension and native), "ambiguous authorization")
    permit = extension or native
    if verdict["status"] != "supported":
        require(permit is None and not db.q_raw("select 1 from trace_requests where case_id=?", [case]),
                "trace without full ledger")
        refused(client, f, source)
        reason = "unrepresentable_manifest" if record["original_limit"] else verdict["reason"]
        observed = postings.reconcile(client, f.bodies[0], source)
        return dict(status="withheld", reason=reason, postings=observed, **record, **scope(f, source))
    proof = verdict["proof"]
    _, links = movements(f, source)
    anchor = next(iter(links))
    require(permit, "missing whole-ledger authorization")
    domain = routes if extension else ordinary
    refuse(case, replace(permit, revision=""))
    refuse(case, replace(permit, scope=replace(permit.scope, manifest=permit.scope.manifest[:-1])))
    try:
        with db.transaction():
            domain.adopt(case, permit)
            raise Abort
    except Abort:
        pass
    require(all(scopes.get(case, policy) is None for policy in (routes.POLICY,ordinary.POLICY))
            and all(not db.q_raw(f"select 1 from {table} where case_id=?", [case]) for table in
                    ("trace_requests", "tracked_flows", "trace_pending")), "residual trace")
    domain.adopt(case, permit)
    refuse(case, permit)
    if native:
        track(client, case, anchor, len(links)-1)
    observed, bound = inspect(client, source, f, proof)
    booked = postings.reconcile(client, f.bodies[0], source)
    return dict(status="supported", extended=bool(extension), answer=observed, bound=bound, postings=booked,
                **record, **scope(f, source))


def cold(client, f, prior):
    source = intake.Source(**prior["source"])
    require(all(prior[k] == value for k,value in sidecar(f).items()), "different cold manifest")
    require(postings.reconcile(client, f.bodies[0], source) == prior["postings"], "ledger changed on restart")
    if prior["status"] == "withheld":
        refused(client, f, source)
    else:
        require(prior["status"] == "supported", "unknown trace status")
        proof = evaluate("window", f.originals(), ids=f.ids, manifest=f.manifest)["proof"]
        expected = prior["answer"], prior["bound"]
        (routes if prior["extended"] else ordinary).read(source.case)
        require(inspect(client, source, f, proof) == expected, "cold ledger drift")
        track(client, source.case, prior["bound"]["source_flow_id"], len(f.ids)-1)
        require(inspect(client, source, f, proof) == expected, "trace retry drift")
    require(source.withdraw(client, batch=str(int(source.batch)+1)).status_code == 409, "stale withdrawal")
    intake.checked(source.withdraw(client))
    if "bound" in prior:
        require(not scopes.get(source.case, routes.POLICY) and not scopes.get(source.case,ordinary.POLICY),
                "withdrawn trace authority")
        conditional.retired(client, prior["bound"])
    return dict(status=prior["status"])


def revoked(client, f, prior):
    case = prior["case"]
    source = intake.Source(**prior["source"])
    require(case == source.case and source.withdraw(client).status_code == 409, "duplicate withdrawal")
    require(not intake.checked(client.get("/api/graph", params={"case_id": case}))["tracked_ids"]
            and snapshot(client, case)["count"] == 0
            and not db.q_raw("select 1 from trace_requests where case_id=?", [case]), "surviving route")
    if "bound" in prior:
        conditional.retired(client, prior["bound"])
    common = dict(sources=prior["sources"], postings=prior["postings"], **sidecar(f))
    if prior["status"] == "withheld":
        return dict(status="withheld", **common, reason=prior["reason"],
                    checks=["automatic_owner", "all_postings", "cold_postings", "source_reopened", "refused", "cold_refused",
                            "stale_withdraw", "withdraw", "cold_empty", "duplicate_withdraw"])
    return dict(status="supported", **common, extended=prior["extended"],
                checks=["automatic_owner", "all_postings", "cold_postings", "whole_ledger", "review", "graph", "cold", "repeat", "stale_withdraw", "withdraw",
                        "cold_empty","duplicate_withdraw","rollback","stale","scope_retired"], **prior["answer"])
