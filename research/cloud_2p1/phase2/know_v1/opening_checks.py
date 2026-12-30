"""Mutate public copies only. Exercise the acceptance reader before unseen enrollment."""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from decimal import Decimal
import json
import sys

from .. import fresh
from ..engine import require
from ..fresh import binary,digest
from . import data,guard,opening_audit as audit,opening_pair as rule,opening_practice as pilot

TARGET = data.HERE/"opening_controls.json"


def plus_cent(text):
    return format(Decimal(text)+Decimal("0.01"),".2f")


def rejection(fn):
    try:
        fn()
    except ValueError:
        return
    raise ValueError("accepted a public mutation")


def exercise():
    public = pilot.check()
    audit.same(public,guard.committed(pilot.OUTPUT))
    folder,packets,stamp = pilot.bound()
    records = {s:pilot.earlier(folder,s,packets,stamp) for s in pilot.STAGES}
    counts = Counter()
    dispositions = Counter()
    for i,raw in enumerate(packets):
        stages = [records[s][i] for s in pilot.STAGES]
        row = stages[0]
        route = row["route"]
        dispositions[route] += 1
        proposal = rule.inspect(raw)
        prior = rule.prior.inspect(raw)
        if route=="cancel":
            require(i==5 and proposal.route=="opening" and row["adopted"] is False,
                    "invalid cancellation control")
            for s,event in zip(pilot.STAGES[1:],stages[1:],strict=True):
                audit.same(event,dict(stage=s,empty=True))
            rejection(lambda:audit.validate(raw,proposal,prior,*stages))
            counts["cancelled_as_action"] += 1
            continue
        audit.validate(raw,proposal,prior,*stages)

        def mutate(category,edits):
            sample = deepcopy(stages)
            for path,change in edits:
                target = sample
                for name in path[:-1]:
                    target = target[name]
                last = path[-1]
                target[last] = change
            require(binary(stages)!=binary(sample),"unchanged control")
            rejection(lambda:audit.validate(raw,proposal,prior,*sample))
            counts[category] += 1

        def change(category,path,value):
            mutate(category,[(path,value)])

        change("lifecycle",(1,"stage"),"replay")
        change("lifecycle",(2,"stage"),"cold")
        change("lifecycle",(3,"empty"),False)
        change("lifecycle",(3,"empty"),1)
        change("scope",(0,"route"),"unrecognized")
        prefix = (0,) if route=="opening" else (0,"original")
        actual = row.get("original",row)
        if route=="hold":
            change("hold",prefix+("adopted",),True)
            change("hold",prefix+("reason",),"unavailable")
            change("hold",(1,"empty"),False)
            change("hold",(2,"empty"),False)
            continue
        change("lifecycle",(1,"readback"),"")
        change("lifecycle",(2,"withdrawn"),False)
        change("lifecycle",prefix+("adopted",),1)
        grant = prefix+("grant",)
        change("scope",grant+("case",),actual["case"]+1)
        change("scope",grant+("upload",),"")
        change("scope",grant+("analysis",),"stale")
        change("scope",grant+("source",),"0"*64)
        change("scope",prefix+("source","digest"),"0"*64)
        change("scope",prefix+("request","mapping","direction"),"交易金额")
        change("scope",prefix+("request","mapping","trade_time"),"")
        change("scope",prefix+("request","mapping","balance_before"),"余额")
        change("scope",prefix+("request","mark_accounts"),["extra"])
        change("scope",prefix+("request","mode"),"other")
        if route=="opening":
            change("scope",grant+("revision",),actual["request"]["ready_revision"])
            change("scope",grant+("member",),"other.csv")
            change("scope",grant+("fields",),["direction"])
            change("scope",grant+("last",),row["grant"]["last"]-1)
            change("proof",grant+("view",),"0"*64)
            change("proof",(0,"stale_fields"),9)
            change("proof",(0,"repeat"),False)
            change("proof",(0,"rollback"),False)
            for field,value in [("rivals",True),("rivals",0),("amounts",4),("breaks",1),
                                ("rows",1),("steps",20),("version","unknown"),("order","other")]:
                proof = json.loads(row["grant"]["proof"])
                proof[field] = value
                change("proof",grant+("proof",),binary(proof).decode().strip())
            proof = json.loads(row["grant"]["proof"])
            proof["evidence"]["signs"].pop()
            change("proof",grant+("proof",),binary(proof).decode().strip())
        else:
            change("scope",grant+("revision",),"0"*32)
            change("proof",grant+("proof",),"0"*64)
            change("proof",grant+("rule",),"")

        result = actual["result"]
        physical = result["physical"]
        tail = physical[-1]
        ids = result["ids"]
        for path,value in (
            (("ids",),ids[:-1]),(("ids",),ids[:-1]+[ids[0]]),(("ids",),list(reversed(ids))),
            (("column",),11-result["column"]),(("physical",),physical[:-1]),
            (("physical",),physical+[tail]),(("physical",),physical[::-1]),
            (("physical",-1,0),tail[0]-1),(("physical",-1,1),""),
            (("physical",-1,2),plus_cent(tail[2])),(("physical",-1,3),plus_cent(tail[3])),
            (("physical",-1,4),not tail[4]),(("physical",-1,4),int(tail[4])),
            (("totals","CNY"),plus_cent(result["totals"]["CNY"])),
            (("totals","USD"),plus_cent(result["totals"]["USD"])),
            (("totals","USD"),int(result["totals"]["USD"].replace(".",""))),
        ):
            # Even recomputing the cold digest of a forged observation cannot make its numbers correct.
            adjusted = deepcopy(result)
            target = adjusted
            for k in path[:-1]:
                target = target[k]
            target[path[-1]] = value
            mutate("financial",[(prefix+("result",),adjusted),((1,"readback"),digest(binary(adjusted)))])
        lines = raw.decode().splitlines()
        for column,value in ((0,"2026-01-01"),(1,"0.00"),(2,""),(3,"0.00"),(4,""),(5,""),(6,"0.00"),(7,"")):
            cells = lines[-1].split(",")
            require(cells[column]!=value,"identical physical test")
            cells[column] = value
            changed = ("\n".join(lines[:-1]+[",".join(cells)])+"\n").encode()
            rejection(lambda:audit.check_ledger(changed,result))
            rejection(lambda:audit.validate(changed,proposal,prior,*stages))
            counts["physical_tail"] += 1
            counts["source_binding"] += 1
    require(dispositions==dict(cancel=1,opening=2,stock=1,hold=2) and
            counts["financial"]==48 and counts["physical_tail"]==counts["source_binding"]==24,
            "missing controls")
    return dict(schema="ft25-opening-controls/1",public_positions=len(packets),by_category=counts,
                denied=sum(counts.values()),routes=dispositions,pilot=digest(binary(public)),
                synthetic_only=True,activation=False,production=False,inference=False)


if __name__=="__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    args = parser.parse_args()
    result = exercise()
    if args.record:
        guard.record(TARGET,result)
    else:
        audit.same(result,guard.committed(TARGET))
    print("RESULT",digest(binary(result)))
