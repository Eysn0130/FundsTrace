"""Business observer *inside* the private projection. No key, script or simulated write.

Keep the original application, both independent first decisions, official gateway
and unmodified Cloud 5 adapter. Supplement its wire timeline with the product's
own nontextual tool receipts. No raw conversation, tool argument or private
reasoning is exported.
"""
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic

from .. import composition, fresh, intake
from ..engine import require

OUT=Path("/results")


def record(name,data):
    source=fresh.binary(data)
    with (OUT/name).open("xb") as f:
        f.write(source)
        f.flush()
    return fresh.digest(source)


def load(name):
    body=(OUT/name).read_bytes()
    item=json.loads(body)
    require(fresh.binary(item)==body,"unclosed receipt")
    return item


def summarize(event, response):
    meta=event.get("summary") or {}
    figures={k:v for k,v in meta.get("numbers",{}).items() if type(v) is int}
    cited=meta.get("cited",[])
    cells=[[p[1],p[2]] for p in cited if len(p)==3 and type(p[1]) is int and type(p[2]) is int]
    records=[p[1] for p in cited if len(p)==2 and type(p[1]) is int]
    result=event["result_sha256"]
    return dict(name=event["tool"],call_id_sha256=event["call_id_sha256"],result_sha256=result,
                result_matched=fresh.digest(response.encode())==result, result_chars=len(response),
                numbers=figures, cells=cells, records=records, locators=fresh.digest(fresh.binary(cited)),
                cited=meta.get("cited_total",len(cited)),truncated=meta.get("truncated"),
                accepted=meta.get("accepted"),original_cells=meta.get("original_cells",0),
                finding_match=meta.get("finding_sha256")==result,
                refused=bool(meta.get("refused") or figures.get("refused") or meta.get("accepted") is False))


@contextmanager
def evidence_clock(rows,replace):
    """Observe actual responses. Never interfere with tool execution on a metadata error."""
    from app.services import official_review_gateway as gate
    call=gate._ReviewExchange._run
    def read(exchange,tool):
        response=call(exchange,tool)
        try:
            rows.append(summarize(exchange.tool_receipt,response))
        except (AttributeError,KeyError,ValueError,IndexError,TypeError) as err:
            rows.append(dict(name=tool.name,unverified=type(err).__name__))
        return response
    with replace(gate._ReviewExchange,"_run",read):
        yield


def assert_question(q,item):
    require(q.active() and fresh.digest(q.body)==item["request_sha256"] and len(q.body)==item["request_bytes"]
            and fresh.binary(q.presentation())==fresh.binary(item["presentation"]), "question changed")


@contextmanager
def historical(client,rt,sample,item,expected):
    """For the public reproducer only. Identical code for the two earlier diagnostic questions."""
    from app import analysis_snapshot,db
    from .. import material,ordinary
    from . import readiness
    def registered():
        return {v["case_id"] for v in db.q_raw("select distinct case_id from import_source_operations")}
    before=registered()
    with material.question(client,rt,sample) as q:
        case,=registered()-before
        sources=ordinary.active_sources(case)
        require([s.digest for s in sources]==expected["sources"]["digests"],"different replay books")
        revision=analysis_snapshot.revision(case)
        item.update(case=case,revision=revision,sources=sample.identity(),registered=list(map(asdict,sources)),
                    ready=[],admission="replay",packet=readiness.packet(q,sample))
        assert_question(q,expected)
        yield q
        require(analysis_snapshot.revision(case)==revision and ordinary.active_sources(case)==sources,
                "unrequested application change")


def question(folder,client,rt,trace,kind,key,sample,expected):
    from app.services.decisions.evidence import Unavailable
    from .. import compare, measure, ordinary
    from ..inventory import Incomplete
    from . import readiness
    item={}
    admitted=False
    print("start",kind,sample.kind,flush=True)
    compare.authorization()
    try:
        manager=(historical(client,rt,sample,item,expected) if kind=="historical" else
                 readiness.registered(folder,client,rt,sample,item))
        with manager as q:
            if q:
                admitted=True
                assert_question(q,item["packet"])
                trace.inputs[key]=item["packet"]
                record(key+"-bound.json",item)
                for arm in (() if kind=="rehearsal" else ("single","two")):
                    assert_question(q,item["packet"])
                    print("start",arm,sample.kind,flush=True)
                    observed=measure.observe(rt,q,arm)
                    record(key+"-"+arm+".json",observed)
                    print("done",arm,sample.kind,flush=True)
                    require(q.active(),"question moved")
    except (Incomplete,Unavailable) as result:
        require(kind in ("controls","rehearsal") and not admitted and "admission" not in item, "registration failed after opening")
        item.update(admission="unavailable",reason=str(result))
    compare.authorization()
    require([asdict(s) for s in ordinary.active_sources(item["case"])]==item["registered"],"extra sources")
    token=record(key+"-case.json",item)
    print("done",kind,sample.kind,flush=True)
    return token


def measure_batch(folder,client,mode,cohort,samples):
    from .. import linux_pins, linux_review, linux_runtime, measure
    from . import delivery
    from clock_v1 import Timeline, replace
    from app.services import official_review_wire as wire
    require(wire.DECISION_SECONDS==1800,"unapproved deadline")
    host=linux_review.LinuxReview()
    trace=Timeline(OUT,assert_question,{})
    evidence=[]
    def observe(rt,q,arm):
        require(trace.key in samples,"no registered case")
        evidence.clear()
        result=delivery.observe(rt,q,arm,samples[trace.key].kind)
        return dict(**result,tool_receipts=list(evidence))

    completed={}
    try:
        with linux_runtime.engine(review_host=host) as runtime:
            require(runtime.status()["review"]["state"]=="ready","CLI unavailable")
            with ExitStack() as stack:
                stack.enter_context(replace(measure,"observe",observe))
                stack.enter_context(evidence_clock(evidence,replace))
                stack.enter_context(trace.attach(runtime,host))
                if mode in ("reference","pinned"):
                    from bridge_v2 import Controller
                    controller=Controller(mode,trace,runtime,linux_pins)
                    stack.enter_context(controller.attach())
                started=monotonic()
                for k in cohort["order"]:
                    with trace.work(k):
                        completed[k]=question(folder,client,runtime,trace,cohort["kind"],k,samples[k],
                                              cohort.get("bindings",{}).get(k))
                if mode=="rehearsal":
                    require(not runtime._processes and not host.events,"inference during rehearsal")
                runtime.close()
                require(not runtime._processes and host.running is None,"surviving process")
                trace.log("measured",elapsed_s=round(monotonic()-started,3))
    finally:
        trace.stream.close()
    record("complete.json",dict(completed=completed,mode=mode,cohort=cohort["kind"]))


def preview(case,item,sample):
    """A direction position here is an uncommitted preview. No batch to withdraw."""
    from app import db
    from app.services import imports
    key,=item["ready"]
    row=imports._session(case,key)
    body,=sample.bodies
    require(int(row["case_id"])==case and row["stage"]=="ready" and
            row["sha256"]==fresh.digest(body) and row["suffix"]==".csv","preview changed on restart")
    with imports._source(row,snapshot=True) as source:
        require(source.read()==body,"changed cold original")
    proof=json.loads(row["request_json"])["_ready_evidence_v1"]
    require(proof["layout_source_rows"]==len(body.decode().splitlines()) and
            len(db.q_raw("select 1 from import_sessions where case_id=?",[case]))==1 and
            not db.q_raw("select 1 from import_column_decisions where import_id=?",[key]),"preview scope changed")


def library_end(folder,item,kind,*,empty):
    from app.services.knowledge import lookup,library
    from . import local_library as lib
    if "edition" not in item:
        require(item["admission"]!="open","lost approval history")
        return False
    case=item["case"]
    with lib.session(folder) as select:
        grant=select(case)
        if not empty:
            require(grant.head and lib.verify(case,kind,grant)==item["edition"],"cold publication mismatch")
            with grant.publication_lock:
                require(lookup.bind(case)==grant,"stale before rollback")
                library.rollback(grant.root,library.state(grant.root),engine=None)
                require(not lookup.bind(case).head and lookup.bind(case).sequence>grant.sequence,
                        "authority not retired")
        require(not lookup.bind(case).head,"retired edition returned")
    return True


def retire(folder,client,samples,*,empty):
    from app import db, analysis_snapshot
    from .. import compare,last_reopen,ordinary
    from ..inventory import inventory,check_flows
    complete=load("complete.json")["completed"]
    require(set(complete)==set(samples),"incomplete observation population")
    compare.authorization()
    results={}
    for k,sample in samples.items():
        item=load(k+"-case.json")
        require(item["sources"]==sample.identity() and fresh.digest(fresh.binary(item))==complete[k],"source changed")
        case=item["case"]
        sources=tuple(intake.Source(**s) for s in item["registered"])
        require(len(sources)==(0 if sample.kind=="direction" else len(sample.bodies)),"missing source")
        if sample.kind=="direction":
            preview(case,item,sample)
        publication=library_end(folder,item,sample.kind,empty=empty)
        if not empty:
            require(ordinary.active_sources(case)==sources and item["revision"]==analysis_snapshot.revision(case),
                    "different case after restart")
            if sources:
                prior=inventory(case,sources)
                require(prior.originals==sample.originals(),"cold originals")
                check_flows(case,prior,sample.kind)
            for source in sources:
                require(source.withdraw(client,batch=str(int(source.batch)+1)).status_code==409,"stale grant")
                intake.checked(source.withdraw(client))
                require(source.withdraw(client).status_code==409,"duplicate withdrawal")
        require(not ordinary.active_sources(case),"still active")
        for table in last_reopen.CLEARED:
            require(not db.q_raw(f"select 1 from {table} where case_id=?",[case]),"unrequested decision")
        history=db.q_raw("select source_id,batch_id from import_source_operations where case_id=?",[case])
        require(sorted((v["source_id"],str(v["batch_id"])) for v in history)==
                sorted((s.upload,s.batch) for s in sources),"operation history lost")
        results[k]=dict(empty=True,retired=len(sources),reopened=empty,publication=publication,
                        preview=sample.kind=="direction")
    record("empty.json" if empty else "withdraw.json",results)


def run(stage,mode):
    from . import readiness
    raw=Path("/lab/questions.json").read_bytes()
    cohort=json.loads(raw)
    require(fresh.binary(cohort)==raw and cohort["mode"]==mode
            and ((mode in ("registered","reference","pinned") and cohort["kind"] in ("historical","controls"))
                 or mode==cohort["kind"]=="rehearsal"),"unregistered study")
    inputs=cohort["questions"]
    samples=readiness.samples(inputs)
    require(sorted(cohort["order"])==sorted(samples),"missing or duplicated input")
    if cohort["kind"]=="historical":
        require(set(samples)=={"window","issuer"} and all(samples[k].kind==k and
                samples[k].identity()==cohort["bindings"][k]["sources"] for k in samples),"wrong replay")
    elif mode=="rehearsal":
        require(sorted(samples)==sorted(fresh.POLICY) and all(s.kind==k for k,s in samples.items()),
                "public rehearsal only")
    else:
        require(len(samples)==6 and all(sum(s.kind==k for s in samples.values())==2 for k in fresh.POLICY),
                "wrong native population")
    if stage=="measure":
        folder=composition.create()
        record("application.json",dict(application=folder.name,source=fresh.digest(raw),mode=mode))
    else:
        info=load("application.json")
        folder=composition.RUNS/info["application"]
        require(info["mode"]==mode and info["source"]==fresh.digest(raw),"application changed")
        composition.check(folder)
    with composition.application(folder,policy="observe") as client:
        if stage=="measure":
            measure_batch(folder,client,mode,cohort,samples)
        else:
            require(stage in ("withdraw","empty"),"unknown stage")
            retire(folder,client,samples,empty=stage=="empty")
