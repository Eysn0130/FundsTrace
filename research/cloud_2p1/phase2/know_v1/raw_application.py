"""Controlled write, failpoint, restart and withdrawal over verbatim native control samples."""
from contextlib import contextmanager, ExitStack
from dataclasses import asdict, replace
import os
import sys

from .. import compare, composition, intake, last_reopen
from ..engine import require
from . import challenge


@contextmanager
def session(folder):
    """No user-selected path or settings. Install only here, including on cold startup."""
    composition.check(folder)
    require(__debug__ and "app.db" not in sys.modules and "app.main" not in sys.modules, "fresh interpreter")
    os.environ.update(FUND_DATA_DIR=str(folder/"data"), MPLCONFIGDIR=str(folder/"mpl"),
                      FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
    os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE",None)
    from app.main import app
    from app.services import upgrade_reread
    from fastapi.testclient import TestClient
    from .. import scopes
    from . import raw_posting, raw_books
    composition.controlled()
    from app import paths
    require(paths.DATA_DIR == folder/"data", "wrong application")
    with ExitStack() as stack:
        stack.enter_context(raw_posting.install())
        stack.enter_context(raw_books.install())
        client = stack.enter_context(TestClient(app))
        require(upgrade_reread.wait_idle(120) is not False,"startup")
        scopes.initialize()
        compare.authorization()
        yield client
        compare.authorization()


class Rollback(Exception):
    pass


def refuse(call, why):
    from ..inventory import Incomplete
    try:
        call()
    except Incomplete as error:
        require(str(error)==why, "unexpected stale rejection")
        return
    raise ValueError("replayed invalid grant")


def challenge_permit(case, offer, take, why):
    from app import analysis_snapshot, db
    initial = offer()
    if not initial:
        return None
    with db.transaction():
        analysis_snapshot.invalidate(case,refresh_source_index=False)
    refuse(lambda:take(initial),why)
    current = offer()
    require(current and current!=initial,"revision not enforced")
    if hasattr(current,"scope") and not callable(current.scope):
        refuse(lambda:take(replace(current,scope=replace(current.scope,seal=""))),why)
    else:
        refuse(lambda:take(replace(current,source="0"*64)),why)
        refuse(lambda:take(replace(current,last=current.last-1)),why)
    try:
        with db.transaction():
            take(current)
            raise Rollback
    except Rollback:
        pass
    require(current==offer(),"rollback changed proof")
    return current


def payments(client,sample,case,prior):
    from .. import readback
    from ... import chronology
    from . import raw_posting
    source = intake.Source(**prior["sources"][0])
    proof = raw_posting.read(case,source.upload)
    rows,places,totals = readback._visible(client,case,prior["sources"])
    entries = source.records(client)
    physical = challenge.book(sample.bodies[0],challenge.IMPORT)
    require(len(entries)==len(rows)==len(physical)==proof["rows"], "lost movement")
    actual = []
    for n,(line,receipt) in enumerate(zip(physical,entries,strict=True),2):
        key = receipt["flow_id"]
        row = rows[key]
        require(receipt["disposition"]=="imported" and receipt["reason_code"]=="transaction_valid"
                and receipt["source_row"]==n and places[key]==[0,n] and not row["mirror_peer_id"],
                "lost source")
        chronology.match(row,line[0])
        owner = row["raw_self_account"]
        payer,payee = row["raw_payer_account"],row["raw_payee_account"]
        require((payer,payee) in ((owner,""),("",owner)) and owner, "unresolved side")
        actual.append([n,owner,row["currency"],"借" if payer else "贷",row["amount"],row["balance"]])
    require(proof["evidence"]["totals"]==totals,"totals differ")
    return dict(claim="direction",column=proof["columns"]["direction"],extent=len(rows)),dict(rows=actual,totals=totals)


def physical(case,sample,sources):
    from ..inventory import inventory,check_flows
    current = inventory(case,sources)
    require(current.originals==sample.originals(), "source drift")
    return check_flows(case,current,sample.kind)


def read(client, sample, prior):
    from app import db
    from .. import columns_audit, issuer_audit, postings, readback, routes_audit, scopes
    from . import raw_posting, raw_books
    case = prior["case"]
    sources = tuple(intake.Source(**v) for v in prior["sources"])
    report = challenge.inspect(sample)
    require(report==prior["report"],"case challenge changed")
    adopted = prior["adopted"]
    observed = {"claim":"unknown"}
    checked = {}
    if sample.kind=="direction":
        require(raw_posting.source(case,prior["upload"])==sample,"changed original")
        if adopted:
            observed,checked = payments(client,sample,case,prior)
            require(checked["rows"]==report["evidence"]["rows"] and
                    checked["totals"]==report["evidence"]["totals"],"movement mismatch")
        else:
            columns_audit.untouched(case)
            require(not db.q_raw("select 1 from import_column_decisions where import_id=?",[prior["upload"]]),
                    "unsolicited column decision")
    else:
        physical(case,sample,sources)
        require(not any(db.q_raw(f"select 1 from {t} where case_id=?",[case]) for t in
                        ("mirror_decisions","trace_judgments")), "manual decision")
        if not adopted:
            require(not any(db.q_raw(f"select 1 from {t} where case_id=?",[case]) for t in
                    ("mirror_pairs","trace_requests","trace_pending","tracked_flows")) and
                    all(scopes.get(case,name) is None for name in (raw_books.PAIR,raw_books.WINDOW)),
                    "unexpected financial action")
            require(not raw_books.offer(case,sources,sample),"unreported opportunity")
        if sample.kind=="issuer":
            view,summary = issuer_audit.examine(client,sample,sources)
            require(not summary["reversed"] and len(summary["folds"])==int(adopted),"unexpected fold")
            checked = summary
            if adopted:
                raw_books.read(case,sample)
                details = readback._issuer(client,prior)
                excluded, = details["rivals"]
                currency, = details["totals"]
                observed = dict(claim="event",payer=details["payer"],receiver=details["receiver"],
                                rival=excluded,currency=currency,amount=details["amount"])
                require(details["totals"]==report["evidence"]["totals"],"duplicate payment")
        else:
            source, = sources
            checked = postings.reconcile(client,sample.bodies[0],source)
            if adopted:
                proof = raw_books.read(case,sample)
                detail,query = routes_audit.inspect(client,source,sample,proof)
                require(not detail["selected"] and query==prior["bound"], "stale location")
                # The native tracing endpoint accepts exactly one registered source.
                # Keep the outer lifecycle's plural census for retirement and replay.
                only, = prior["sources"]
                require(only == asdict(source), "wrong window source")
                visible = readback._window(client,dict(prior,source=only),sample)
                require([x["id"] for x in visible["targets"]]==list(sample.ids[1:])
                        and [x["amount"] for x in visible["targets"]]==report["evidence"]["debits"]
                        and [x["peer"] for x in visible["targets"]]==[
                            row[3] for row in challenge.book(sample.bodies[0],challenge.LEDGER)[2:]],
                        "omitted debit or changed party")
                observed = dict(claim=visible["kind"], joint=visible["joint"],currency=visible["currency"],
                                opening=proof["opening"], bounds=[v["bounds"] for v in visible["targets"]])
    require(not adopted or observed==report["conclusion"], "adoption differs from whole-source proof")
    return dict(answer=observed,reconciled=checked)


def again(client,sample,prior):
    from app import db, mirror_pairs
    from .. import routes_audit
    sources = tuple(intake.Source(**s) for s in prior["sources"])
    if prior["adopted"] and sample.kind=="window":
        routes_audit.track(client,prior["case"],prior["bound"]["source_flow_id"],len(sample.ids)-1)
    if prior["adopted"] and sample.kind=="issuer":
        with db.transaction():
            mirror_pairs.rebuild(prior["case"])
    if sample.kind=="direction" and prior["adopted"]:
        reply = intake.checked(client.post(sources[0].url+"/commit",json=prior["request"]))
        require(reply["started"] is False, "repeated intake")
    require(read(client,sample,prior)==prior["readback"],"repeat drift")


def apply(client,sample):
    from app import db
    from .. import issuer_audit, routes_audit, scopes
    from . import raw_books,raw_posting
    case = intake.new_case(client)
    record = dict(case=case,sources=[],report=challenge.inspect(sample),adopted=False)
    if sample.kind=="direction":
        raw, = sample.bodies
        view = intake.preview(client,case,raw,"deposit.csv")
        record["upload"] = view["import_id"]

        def take(value):
            return raw_posting.adopt(case,view,value)

        permit = challenge_permit(case,lambda:raw_posting.offer(case,view),take,"stale posting")
        if permit:
            refuse(lambda:raw_posting.adopt(case+1,view,permit),"stale posting")
            require(not db.q_raw("select 1 from import_column_decisions where import_id=?",[permit.upload]),
                    "residual decision")
            ready = take(permit)
            refuse(lambda:take(permit),"stale posting")
            stored = intake.commit(client,case,ready,raw)
            record.update(adopted=True,sources=[asdict(stored)],request=intake.request(ready))
    else:
        sources = tuple(intake.register(client,case,raw,f"book{i}.csv",window=sample.kind=="window")
                        for i,raw in enumerate(sample.bodies))
        record["sources"] = [asdict(src) for src in sources]
        physical(case,sample,sources)

        def take(value):
            return raw_books.adopt(case,sample,value)

        offer = lambda:raw_books.offer(case,sources,sample)
        permit = challenge_permit(case,offer,take,"stale ledger grant")
        if permit:
            require(not scopes.get(case,permit.scope.policy) and not any(
                db.q_raw(f"select 1 from {t} where case_id=?",[case])
                for t in ("trace_requests","tracked_flows","trace_pending","mirror_pairs")), "residual grant")
            if sample.kind=="issuer":
                require(not raw_books.offer(case,sources[:1],sample),"omitted ledger")
            else:
                require(not raw_books.offer(case,sources,replace(sample,manifest=sample.manifest[:-1])),
                        "excluded debit")
            proof = take(permit)
            refuse(lambda:take(permit),"stale ledger grant")
            require(not offer(),"reissued grant")
            record["adopted"] = True
            if sample.kind=="window":
                _,record["bound"] = routes_audit.inspect(client,sources[0],sample,proof)
        if sample.kind=="issuer":
            record["observed"],_ = issuer_audit.examine(client,sample,sources)
    record["readback"] = read(client,sample,record)
    again(client,sample,record)
    return record


def restart(client,sample,prior,phase):
    from app import db
    from ... import conditional
    from .. import issuer_audit,scopes
    from . import raw_books
    case = prior["case"]
    sources = tuple(intake.Source(**s) for s in prior["sources"])
    require(phase in ("cold","revoked","empty"),"unknown verification phase")
    if phase=="cold":
        require(read(client,sample,prior)==prior["readback"],"changed after restart")
        again(client,sample,prior)
        if sources:
            first = sources[0]
            require(first.withdraw(client,batch=str(int(first.batch)+1)).status_code==409,"stale batch removed")
            require(read(client,sample,prior)==prior["readback"],"failed withdrawal changed record")
            intake.checked(first.withdraw(client))
            if "bound" in prior:
                conditional.retired(client,prior["bound"])
            if sample.kind=="issuer":
                issuer_audit.after_first(client,prior)
        return dict(cold=True,repeat=True,withdrawal=bool(sources))
    if phase=="revoked" and sources:
        require(sources[0].withdraw(client).status_code==409,"duplicate retirement")
        if sample.kind=="issuer":
            issuer_audit.after_first(client,prior)
            for book in sources[1:]:
                intake.checked(book.withdraw(client))
            require(not raw_books.offer(case,sources,sample),"withdrawn fold still possible")
        if "bound" in prior:
            conditional.retired(client,prior["bound"])
    for name in last_reopen.CLEARED:
        require(not db.q_raw(f"select 1 from {name} where case_id=?",[case]),"residual "+name)
    for name in ("evidence_sources","import_source_operations"):
        require(not db.q_raw(f"select 1 from {name} where case_id=? and active",[case]),"active source")
    require(not scopes.get(case,raw_books.PAIR) and not scopes.get(case,raw_books.WINDOW),"surviving grant")
    history = db.q_raw("select source_id,batch_id from import_source_operations where case_id=?",[case])
    require(sorted((s["source_id"],str(s["batch_id"])) for s in history)==
            sorted((s.upload,s.batch) for s in sources), "source inventory changed")
    graph = intake.checked(client.get("/api/graph",params={"case_id":case}))
    require(not graph["tracked_ids"] and not graph["trace_pending"],"ghost conclusion")
    return dict(empty=True,withdrawn=len(sources))
