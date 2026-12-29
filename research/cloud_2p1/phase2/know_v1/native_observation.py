"""Close FT25 observations without opening truth. Publish content commitments only."""
from collections import defaultdict

from .. import fresh
from ..engine import require
from ..fresh import binary,digest
from . import guard,native_facts as facts,native_lock as lock,native_wire as wire,raw_integrity,raw_replay


def controller(home,cohort,inputs,expected):
    """Consume peer receipts if selected. No scheduling, cache or transport implementation."""
    path=home/"rust_trace"
    if cohort["mode"]=="registered":
        require(not path.exists(),"unexpected treatment")
        return None
    calls=wire.load(path)
    hello=calls[0]
    require(hello["op"]=="hello" and hello["result"]["plan"]==cohort["mode"]
            and hello["result"]["release"]=="0.2.0" and hello["executable"]==expected,
            "unreviewed treatment")
    packets=defaultdict(list)
    for item in calls[1:]:
        packets[item["case"],item["arm"]].append(item)
    require(list(packets)==[(k,arm) for k in cohort["order"] for arm in inputs[k]["arms"]],
            "unauthorized treatment")
    events=wire.load(home/"timeline")
    issued_grants=set()
    for (key,arm),records in packets.items():
        entry=inputs[key]["arms"][arm]
        grant=records[0]["result"]["authority"]
        require(records[0]["op"]=="bind" and records[-1]["op"]=="revoke" and grant and
                binary(grant) not in issued_grants and
                binary(records[-1]["result"]["revoked"])==binary(grant) and
                all(binary(r["result"]["authority"])==binary(grant) for r in records[:-1]),
                "missing or stale authority")
        issued_grants.add(binary(grant))
        signals=defaultdict(list)
        for e in records:
            signals[e["op"]].append(e)
        require(len(signals["bind"])==len(signals["revoke"])==1 and
                len(signals["open"])==int(bool(signals["send"])),"duplicate treatment")
        issued=[e for e in wire.selected(events,"send") if (e["case"],e["arm"])==(key,arm)
                and e["path"]!=wire.calls.TOKEN]
        responses={e["seq"]:e for e in wire.selected(events,"response")}
        finished=[]
        for request,grant in zip(issued,signals["send"],strict=True):
            result=grant["result"]
            owner=result["worker"]
            wire.match(owner,request,("pid","role","port"))
            require(owner["birth"]==request["born_ticks"] and result["sha256"]==request["sha256"],
                    "unmatched subject request")
            ack=responses.get(request["seq"])
            if ack and "sha256" in ack and not ack["error"]:
                finished.append((result,ack))
        for (result,reply),marker in zip(finished,signals["finish"],strict=True):
            wire.match(result,marker["result"],("worker","sha256","params"))
            require(marker["result"]["response_sha256"]==reply["sha256"] and
                    marker["result"]["response_bytes"]==reply["size"],"different response")
        for record,marker in zip(entry["tool_receipts"],signals["tool"],strict=True):
            approved=marker["receipt"]
            wire.match(approved,record,wire.calls.KEYS)
            require(approved["accepted"] is (record["accepted"] is True),"wrong tool acceptance")
    return digest(path.read_bytes())


def application():
    sample=lock.samples()
    folder=lock.application("business")
    history=fresh.read(folder/"observations.json")
    facts.same(raw_replay.entries(folder),history,"changed products")
    raw_integrity.census(sample,history)
    return history


def packets(group,history,selected):
    root=lock.application(group)
    cohort=lock.cohort(group)
    results,hashes=facts.collect(root,cohort)
    home=root/"result"
    if group!="historical":
        for key,ledger in history["positions"].items():
            entry=results[key]
            facts.same(ledger["source"],entry["item"]["sources"],"different inputs")
            facts.same(ledger["challenge"],entry["challenge"],"different original challenge")
    receipt=controller(home,cohort,results,selected["executable"])
    checks=wire.read(root,cohort,results)
    require(set(checks)==set(results)==set(cohort["order"]),"lost comparison")
    # A single commitment includes all files, also any unavailable case without a model response.
    body={p.name:digest(p.read_bytes()) for p in home.iterdir()}
    marker=dict(positions=len(results),cohort=digest(binary(cohort)),stages=digest(binary(hashes)),
                control=receipt,timeline=body["timeline"],archive=digest(binary(body)),
                observations=digest(binary(results)),validation=digest(binary(checks)))
    return marker,results,checks


def rebuild():
    lock.locked.cache_clear()
    plan=lock.verify()
    choice=lock.decision()
    history=application()
    groups=["registered"]
    if choice["disposition"]!="not_selected":
        groups.extend(("historical","controls"))
    records={}
    sources={}
    for group in groups:
        marker,cases,checks=packets(group,history,choice)
        records[group]=marker
        sources[group]=(cases,checks)
    if "controls" in sources:
        for key in sources["registered"][0]:
            a,b=(sources[g][0][key]["item"] for g in ("registered","controls"))
            for prop in ("admission","rules","reason","packet","edition","sources"):
                facts.same(a.get(prop),b.get(prop),"not an identical treatment")
    receipt=dict(schema=lock.PROTOCOL,plan=digest(binary(plan)),inputs=plan["inputs"],
                 declared=plan["commitment"],treatment=digest(binary(choice)),
                 groups=records,positions=plan["positions"],business=digest(binary(history)),
                 activation=False,synthetic_only=True,production=False)
    return receipt,history,sources


def publish():
    require(not lock.OBSERVED.exists(),"already sealed")
    head=guard.public_head()
    guard.committed(lock.CHOICE,head)
    guard.committed(lock.PLAN,head)
    doc,_,_=rebuild()
    require(guard.public_head()==head,"publication moved")
    print("closed observations",guard.record(lock.OBSERVED,doc))


def published():
    head=guard.public_head()
    document=guard.committed(lock.OBSERVED,head)
    record,history,sources=rebuild()
    facts.same(document,record,"unpublished observations")
    require(guard.public_head()==head,"different publication")
    return history,sources
