"""A withdrawn authority must never authorize the next import of the same bytes."""
from pathlib import Path
import sys

from .composition import application, create
from .engine import require


def change_inventory(client, case, f, original, grant):
    """Add a second live ledger after a range. An amount match may not reappear as a definite edge."""
    from app import db, ledger_navigation as ledger
    from app.services import tracing
    from . import intake, routes, routes_audit
    from .inventory import Incomplete, inventory
    anchor = inventory(case, [original]).id((0, 3))
    owner = f.bodies[0].decode().splitlines()[1].split(",")[1]
    body = f.bodies[0].replace(owner.encode(), b"6234780200235566")
    extra = intake.register(client, case, body, "distinct.csv")
    routes_audit.refuse(case, grant)
    try:
        routes.read(case)
    except Incomplete:
        pass
    else:
        raise ValueError("stale allocation remained live")
    with db._lock, ledger.one_reading():
        row, = db.q_raw("select * from effective_flows where case_id=? and id=?", [case,anchor])
        answer = ledger.proven(case, owner, row, "target")
    require(answer["status"] == "pending" and answer["rule"] == routes.STALE and not answer["rows"],
            "amount match escaped stale scope")
    routes_audit.track(client, case, anchor, len(f.ids)-1)
    graph = intake.checked(client.get("/api/graph", params={"case_id": case}))
    require(set(map(int, graph["tracked_ids"])) == {anchor} and graph["trace_pending"]
            and not tracing.route_receipt(case, 0, anchor, reread=True), "stale drawing or receipt")
    intake.checked(extra.withdraw(client))
    routes_audit.refuse(case, grant)
    print("additional active source blocked", flush=True)


def exercise(client, mode):
    from app import db
    from . import intake, issuer, issuer_audit, routes, routes_audit, scopes
    from .fixtures import carriers, challenges
    from ..lifecycle import snapshot
    if mode == "issuer":
        decks, truth = challenges.issuer_deck(seed=815709)
        f = carriers("issuer", next(v for k,v in decks.items() if truth[k]))
        domain, audit = issuer, issuer_audit
    else:
        from ..windows import Line, Window
        ids = tuple(str(9012760430862017+n) for n in range(4))
        rows = tuple(Line(ids[n], f"2026-05-12 11:0{n}:40", value, post, "SYN-"+peer, "USD")
                     for n, (value, post, peer) in enumerate([(5,8,"H"), (2,6,"J"), (5,1,"K"), (1,0,"L")]))
        source = Window(3, rows, ids, "USD")
        f = carriers("window", source)
        domain, audit = routes, routes_audit
    case = intake.new_case(client)
    first = None
    for cycle in range(2):
        print("register", mode, cycle, flush=True)
        sources = tuple(intake.register(client, case, b, f"book{i}.csv") for i,b in enumerate(f.bodies))
        if mode == "routes":
            owner = f.bodies[0].decode().splitlines()[1].split(",")[1]
            from app.services import tracing
            if owner not in tracing.main_accounts(case):
                intake.checked(client.post("/api/main-accounts", json={"case_id": case, "account": owner}))
            grant = routes.offer(case, sources[0], f.ids, f.manifest)
        else:
            grant = issuer.offer(case, sources)
        if first is not None:
            audit.refuse(case, first)
            require(grant and first.scope != grant.scope and first.revision != grant.revision,
                    "no new evidence authorization")
        else:
            require(grant, "no development offer")
            first = grant
        domain.adopt(case, grant)
        proof = domain.read(case)
        require(proof and scopes.get(case, domain.POLICY) == grant.scope, "no readback")
        audit.refuse(case, first)
        if cycle:
            from dataclasses import asdict
            import json
            archived = db.q_raw("select original_scope from cloud_2p1_retired where case_id=?", [case])
            require(len(archived) == 1 and json.loads(archived[0]["original_scope"]) ==
                    json.loads(json.dumps(asdict(first.scope))), "prior scope lost")
        print("readback", mode, cycle, flush=True)
        if mode == "routes" and cycle == 0:
            change_inventory(client, case, f, sources[0], first)
        for upload in sources:
            intake.checked(upload.withdraw(client))
            audit.refuse(case, grant)
            require(scopes.get(case, domain.POLICY) is None, "withdrawn authorization is still active")
        require(snapshot(client, case)["count"] == 0 and not db.q_raw(
            "select 1 from trace_requests where case_id=?", [case]), "ghost ledger")
    print("renewal passed", mode, flush=True)


if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd() / "tests"))
    mode, = sys.argv[1:]
    require(mode in ("issuer", "routes"), "module")
    folder = create()
    print("renewal", mode, folder.name, flush=True)
    with application(folder, policy=mode) as client:
        exercise(client, mode)
