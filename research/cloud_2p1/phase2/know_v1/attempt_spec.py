"""Public FT-AUDIT-2-1229 golden outcomes and adversarial variations only."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import RLock

from ..engine import require
from ..fresh import binary, digest
from . import attempt_crosswalk as join, data, guard, semantic as v1, semantic_spec as first

GOLD="31ae00d81aebd25a9fff473e80e64f36ed1f77031dd7d3f344f375d0a98cf109"
OUTPUT=data.HERE/"attempt_checks.json"


def check_code(run,expected):
    try:
        result=run()
    except v1.Refusal as e:
        require(str(e)==expected and expected in v1.Refusal.reasons,"wrong refusal "+expected+" / "+str(e))
        return
    raise ValueError("accepted "+expected if result is not None else "silent rejection")


def negotiate(wanted):
    source=first.load()
    counts={}
    for kind,guards in first.RULE_FIELDS.items():
        common=sorted(first.SHARED|set(guards))
        for event,reason in wanted.items():
            header=join.project(source,("schema","evidence_revision","operator",*v1.FLAGS))
            header.update(kind=kind,correlation_id="syn-ft25-check",capabilities=list(reversed(common)))
            offered=set(common)
            if event=="offered_extra":
                offered.add("other")
            elif event=="required_extra_even_offered":
                header["capabilities"].append("other")
                offered.add("other")
            elif event=="offered_gap":
                offered.remove(guards[-1])
            elif event=="required_gap":
                header["capabilities"].remove(guards[0])
            elif event=="duplicate_required":
                header["capabilities"].append(common[-1])
            elif event=="invalid_id":
                header["correlation_id"]="invalid"
            elif event=="missing_id":
                del header["correlation_id"]
            elif event=="unknown_kind":
                header["kind"]="new"
            elif event=="unknown_revision":
                header["evidence_revision"]="synthetic-interchange-rule/2"
            elif event=="unknown_operator":
                header["operator"]="other"
            else:
                require(event=="exact","unknown example")
            if reason=="supported":
                v1.supported(header,offered)
            else:
                check_code(lambda:v1.supported(header,offered),reason)
            if event in ("invalid_id","missing_id"):
                refused=v1.inspect(binary(header),frozenset(offered),None,None)
                first.refusal(refused,reason)
                require(refused["correlation_id"] is None,"invented alias")
        counts[kind]=len(wanted)
    return counts


class Exercise:
    """Synthetic clock and permission for public historical reads only."""
    def __init__(self):
        self.lock=RLock()
        self.before=join.Read(join.SOURCE,edition=2,epoch=4,grant=3,expires=25,deadline=20)
        self.state=self.before
        self.wall,self.monotonic,self.status=10,2,"active"
        self.at=0
        self.change=None

    @contextmanager
    def live(self):
        with self.lock:
            self.at+=1
            if self.at==2 and self.change:
                self.change()
            yield self.state,self.status,self.wall,self.monotonic


def exercise(raw,event,expected):
    session=Exercise()
    reader=join.Comparison(raw,session.before)
    rows=reader.observations()
    side=rows["runtime"]
    record=side[0]
    other=next(r for r in side if r["kind"]==record["kind"] and r["name"]!=record["name"])
    require(record["request_sha256"]==other["request_sha256"] and
            record["tool_chain_sha256"]!=other["tool_chain_sha256"],"missing same-payload test")
    labels={n:{join.identity(r):r["correlation_id"] for r in batch} for n,batch in rows.items()}
    require(labels["business"].keys()==labels["runtime"].keys() and
            all(v!=labels["runtime"][key] for key,v in labels["business"].items()),"lost aliases")
    tools=record["tools"]
    version=join.PROFILE
    wrong="b"*64
    if event in ("distinct_producer_aliases","same_input_distinct_orders"):
        if event=="same_input_distinct_orders":
            side.reverse()
    elif event=="same_input_crossed_orders":
        record["order"]=other["order"]
    elif event=="wrong_archive":
        record["archive"]=other["archive"]
    elif event=="moved_revision":
        record["revision"]=join.RUNTIME[0]
    elif event=="changed_input":
        record["request_sha256"]=wrong
    elif event=="changed_source":
        record["source"]["digests"][0]=wrong
    elif event=="missing_case":
        side.pop()
    elif event=="missing_tool":
        tools.pop()
    elif event=="wrong_arm":
        record["arm"]="single"
    elif event=="ambiguous_alias":
        other["correlation_id"]=record["correlation_id"]
    elif event=="duplicate_attempt":
        # Even two individually valid different IDs in the same namespace cannot split one attempt.
        side.append(dict(record,correlation_id="syn-ft25-new-alias"))
    elif event=="replay":
        reader.reconcile(rows,session.live)
    elif event=="duplicate_result":
        tools[1]["result_sha256"]=tools[0]["result_sha256"]
        record["tool_chain_sha256"]=digest(binary(tools))
    elif event=="reordered_results":
        tools[2],tools[3]=tools[3],tools[2]
        record["tool_chain_sha256"]=digest(binary(tools))
    elif event=="unknown_as_failed":
        record["verified"]=False
    elif event=="delivery_as_verified":
        record["verified"]=record["delivered"]
    elif event=="verified_as_write":
        record.update(verified=True,adopted=True)
    elif event=="stale_grant":
        session.change=lambda:setattr(session,"state",replace(session.before,grant=4))
    elif event=="withdrawn_during_use":
        session.change=lambda:setattr(session,"status","revoked")
    elif event=="expired_during_use":
        session.change=lambda:setattr(session,"wall",session.before.expires)
    elif event=="deadline_during_use":
        session.change=lambda:setattr(session,"monotonic",session.before.deadline)
    elif event=="cancelled_during_use":
        session.change=lambda:setattr(session,"status","cancelled")
    elif event=="unknown_join":
        version="ft25-attempt/2"
    else:
        raise ValueError("unknown condition")
    run=lambda:reader.reconcile(rows,session.live,version)
    if expected=="matched":
        result=run()
        require(session.at==2,"no late check")
        return result
    check_code(run,expected)
    if session.change or event=="replay":
        require(session.at==2,"wrong refusal boundary")
    check_code(run,"unsupported_scope")


def adverse(raw):
    """Corrupt every field in every ordered receipt, even after recomputing the local chain."""
    initial=join.inventory(*raw)
    denials=Counter()
    for party,rows in initial.items():
        expected={(r["name"],r["kind"]):r for r in rows}
        def negative(slots,code):
            check_code(lambda:join.index(slots,expected),code)
            denials[party]+=1
        for i,row in enumerate(rows):
            for n,tool in enumerate(row["tools"]):
                for field,value in tool.items():
                    test=deepcopy(rows)
                    entry=test[i]
                    wrong={"name":"unused","turn":1}.get(field,"f"*64)
                    require(wrong!=value,"inert edit")
                    entry["tools"][n][field]=wrong
                    entry["tool_chain_sha256"]=digest(binary(entry["tools"]))
                    negative(test,"unverified")
            for field in row:
                test=deepcopy(rows)
                del test[i][field]
                negative(test,"missing_constraint")
            for field in ("proposed","delivered","verified","adopted","terminal_match","gate_passed"):
                test=deepcopy(rows)
                test[i][field]=0 if row[field] is False else 1 if row[field] is True else False
                negative(test,"unverified")
            for key in ("syn-ft25-","syn-ft25-A","syn-ft25-"+"a"*33,"synthetic"):
                test=deepcopy(rows)
                test[i]["correlation_id"]=key
                negative(test,"unsupported_scope")
    for field in ("grant","edition","epoch","source","clock","evidence"):
        session=Exercise()
        reader=join.Comparison(raw,session.before)
        rows=reader.observations()
        def change():
            if field=="evidence":
                rows["runtime"][0]["tools"].clear()
            elif field=="clock":
                session.monotonic-=1
            else:
                session.state=replace(session.before,**{field:"a"*64 if field=="source" else 99})
        session.change=change
        check_code(lambda:reader.reconcile(rows,session.live),"stale")
        require(session.at==2,"missing release check")
        denials["in_flight"]+=1
    return denials


def run(raw):
    vectors=(data.HERE/"attempt_vectors.json").read_bytes()
    require(digest(vectors)==GOLD,"changed expectations")
    expected=v1.parse(vectors)
    results=[]
    for name,state in expected["join"].items():
        row=exercise(raw,name,state)
        if row is not None:
            results.append(row)
    first_read,second_read=results
    require(binary(first_read)==binary(second_read),"reader order dependence")
    rows=first_read["observations"]
    require([[r["name"][-2:],r["kind"],r["tools"],r["business"]["terminal_match"],
              r["business"]["reason"],r["proof"]] for r in rows]==expected["expect"],"different disposition")
    for r in rows:
        for where in ("business","runtime"):
            require(r[where]["verified"] is expected[where+"_verified"],"coerced proof")
        require(r["measured_financial_write"] is expected["measured_financial_write"] and
                r["recorded_adoptions"]==expected["recorded_adoptions"] and r["arm"]==expected["arm"],
                "unexpected application claim")
    return dict(**first_read,business_revision=join.BUSINESS,runtime_revisions=list(join.RUNTIME),
                business_source=join.LOCAL,runtime_source=join.SIDE,golden=GOLD,
                join_cases=len(expected["join"]),v1_cases=negotiate(expected["v1"]),denials=adverse(raw))


if __name__=="__main__":
    cli=ArgumentParser()
    cli.add_argument("public",type=Path,nargs=5)
    cli.add_argument("--record",action="store_true")
    args=cli.parse_args()
    item=run(tuple(p.read_bytes() for p in args.public))
    if args.record:
        guard.record(OUTPUT,item)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(item),"changed comparison")
    print("verified",digest(binary(item)),len(item["observations"]),item["denials"])
