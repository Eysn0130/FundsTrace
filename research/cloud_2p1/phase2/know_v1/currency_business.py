"""Product-side exercise for the opt-in payment unit boundary.

This module never consumes reference outcomes. Stage files are private,
created once in a new synthetic store and bound to the prior readbacks.
"""
from dataclasses import asdict
from random import Random
import sys

from .. import composition, fresh, intake, last_reopen
from ..engine import require
from ..fresh import binary, digest
from . import currency_intake as gate

STAGES = ("apply","cold","revoked","empty")


def refused(attempt,reason):
    try:
        attempt()
    except ValueError as exc:
        require(str(exc)==reason,"different admission failure")
        return
    raise ValueError("unexpected success")


def verify_empty(client,case):
    from .. import scopes, issuer, ordinary, routes
    gate.empty(case)
    for policy in (issuer.POLICY,ordinary.POLICY,routes.POLICY):
        require(scopes.get(case,policy) is None,"unretired scope")
    graph = intake.checked(client.get("/api/graph",params={"case_id":case}))
    require(not graph["tracked_ids"] and not graph["trace_pending"],"residual graph")


def zero_sources(case):
    from app import db
    gate.empty(case)
    for table in ("import_sessions","import_source_operations","evidence_sources"):
        require(not db.q_raw(f"select 1 from {table} where case_id=? limit 1",[case]),"partial upload")


def practice():
    """Public development data, with no reserved question or answer."""
    from . import currency_inputs
    bodies,_ = currency_inputs.render(Random(991803),"complete")
    return tuple(x.encode() for x in bodies)


def exercise_cancellation(client):
    from app import analysis_snapshot, db
    bodies = practice()
    run = gate.Intake(client)
    other = gate.Intake(client)
    def valid():
        check,ticket = run.offer(bodies)
        require(not check.issues and ticket is not None,"incomplete public control")
        return ticket
    old = valid()
    now = valid()
    refused(lambda:run.submit(old,bodies),"stale intake")
    refused(lambda:other.submit(now,bodies),"stale intake")
    refused(lambda:run.submit(now,bodies[::-1]),"stale intake")
    refused(lambda:run.submit(now,bodies),"stale intake")
    prior = valid()
    with db._lock, db.transaction():
        analysis_snapshot.invalidate(run.case,refresh_source_index=False)
    refused(lambda:run.submit(prior,bodies),"stale intake")
    prior = valid()
    refused(lambda:run.submit(prior,bodies[:1]),"stale intake")
    prior = valid()
    truncated = tuple(b"\n".join(body.split(b"\n")[:-2])+b"\n"
                      if len(body.splitlines())==3 else body for body in bodies)
    refused(lambda:run.submit(prior,truncated),"stale intake")
    for case in (run.case,other.case):
        zero_sources(case)
    # An actual acknowledged product import must be retired when use is cancelled.
    progress = []
    def cancel(n):
        progress.append(n)
        require(n==1,"later book written after cancellation")
        require(len(db.q_raw("select 1 from import_source_operations where case_id=? and active",
                             [run.case]))==1,"no acknowledged import")
        run.revoke()
    ticket = valid()
    refused(lambda:run.submit(ticket,bodies,progress=cancel),"stale intake")
    require(progress==[1],"not an in-use withdrawal")
    refused(lambda:run.submit(ticket,bodies),"stale intake")
    refused(lambda:run.offer(bodies),"closed intake")
    for case in (run.case,other.case):
        verify_empty(client,case)
    return dict(cases=[run.case,other.case],refused=10,acknowledged=1,retired=1)


def apply(client,f):
    from app import db
    from .. import issuer,issuer_audit,ordinary,scopes
    adapter = gate.Intake(client)
    case = adapter.case
    inspection,grant = adapter.offer(f.bodies)
    if inspection.issues:
        require(grant is None,"withheld issue yielded authority")
        refused(lambda:adapter.submit(grant,f.bodies),"no current intake")
        adapter.revoke()
        zero_sources(case)
        return dict(case=case,status="pending",findings=[asdict(i) for i in inspection.issues])
    require(grant is not None,"no eligible proposal")
    sources = adapter.submit(grant,f.bodies)
    refused(lambda:adapter.submit(grant,f.bodies),"stale intake")
    require(gate.verify(case,sources,f.bodies)==inspection.positions,"partial payment payload")
    permit = issuer.offer(case,sources)
    if permit:
        require(not issuer.offer(case,sources[:1]),"excluded source")
        from dataclasses import replace
        issuer_audit.refuse(case,replace(permit,revision=""))
        issuer_audit.refuse(case,replace(permit,scope=replace(permit.scope,seal="")))
        try:
            with db.transaction():
                issuer.adopt(case,permit)
                issuer.read(case)
                raise issuer_audit.Abort
        except issuer_audit.Abort:
            pass
        require(scopes.get(case,issuer.POLICY) is None and not db.q_raw(
            "select 1 from mirror_pairs where case_id=?",[case]),"rollback failed")
        issuer.adopt(case,permit)
        issuer_audit.refuse(case,permit)
        require(issuer.offer(case,sources) is None,"reused grant")
    observed,summary = issuer_audit.examine(client,f,sources)
    require(not db.q_raw("select 1 from mirror_decisions where case_id=?",[case]),"non-rule decision")
    if not permit:
        require(bool(ordinary.pair(case,sources))==bool(summary["folds"]),"inconsistent native identity")
    return dict(case=case,status="supported" if summary["folds"] else "withheld",observed=observed,
                summary=summary,sources=[asdict(s) for s in sources],extended=bool(permit))


def resume(client,f,first,stage):
    from .. import issuer_audit
    case = first["case"]
    if first["status"]=="pending":
        zero_sources(case)
        if stage=="empty":
            verify_empty(client,case)
        return dict(status="pending",empty=True)
    if stage=="cold":
        return issuer_audit.cold(client,f,first)
    if stage=="revoked":
        return issuer_audit.revoked(client,f,first)
    require(stage=="empty","unknown phase")
    verify_empty(client,case)
    return dict(status=first["status"],empty=True)


def from_receipts(folder,packets,stage):
    composition.check(folder)
    data = fresh.read(folder/(stage+".complete"))
    require(data["stage"]==stage and len(data["results"])==len(packets),"missing currency observation")
    if stage=="apply":
        require(data["previous"] is None,"unexpected previous run")
    else:
        prior = STAGES[STAGES.index(stage)-1]
        require(data["previous"]==digest((folder/(prior+".complete")).read_bytes()),"prior stage changed")
    result = []
    for n,(receipt,bodies) in enumerate(zip(data["results"],packets,strict=True)):
        value = fresh.read(folder/f"{stage}-{n}.json")
        require(value["position"]==n and value["stage"]==stage and value["sources"]==list(map(digest,bodies))
                and digest(binary(value))==receipt,"moved observation")
        result.append(value["result"])
    return result


def worker(folder,packets,stage):
    composition.check(folder)
    require(stage in STAGES and not (folder/(stage+".complete")).exists(),"invalid or repeated step")
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    past = [from_receipts(folder,packets,s) for s in STAGES[:STAGES.index(stage)]]
    previous = digest((folder/(STAGES[STAGES.index(stage)-1]+".complete")).read_bytes()) if past else None
    saved = []
    with composition.application(folder,policy="issuer") as client:
        from .. import fixtures
        for n,bodies in enumerate(packets):
            f = fixtures.Files("issuer",bodies)
            value = apply(client,f) if not past else resume(client,f,past[0][n],stage)
            event = dict(position=n,stage=stage,sources=list(map(digest,bodies)),result=value)
            saved.append(fresh.save(folder/f"{stage}-{n}.json",event))
        if stage=="empty":
            from app import db
            for table in last_reopen.CLEARED:
                require(not db.q_raw(f"select 1 from {table} limit 1"),"nonempty final ledger")
    fresh.save(folder/(stage+".complete"),dict(stage=stage,previous=previous,results=saved))
    from_receipts(folder,packets,stage)


def open_test(folder,stage):
    composition.check(folder)
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    require(stage in ("first","last"),"unknown control")
    with composition.application(folder,policy="issuer") as client:
        if stage=="first":
            fresh.save(folder/"cut.json",exercise_cancellation(client))
        else:
            prior = fresh.read(folder/"cut.json")
            require(len(set(prior["cases"]))==2 and prior["acknowledged"]==prior["retired"]==1,
                    "wrong public control")
            for case in prior["cases"]:
                verify_empty(client,case)
            fresh.save(folder/"final.json",dict(cases=2,refused=prior["refused"],cold_empty=2,
                                                acknowledged=1,retired=1))
