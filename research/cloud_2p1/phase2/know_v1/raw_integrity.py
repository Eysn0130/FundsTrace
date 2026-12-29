"""Extra acceptance checks, separate from each original scorer.

Read only the registered physical books and their own readback. Never use a
model answer or a ground-truth label as an input to the evidence validator.
The mutation suite runs only on the designated open development controls.
"""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from datetime import datetime
import json

from .. import fresh
from ..engine import require
from ..fresh import binary,digest
from . import challenge, data, guard, raw_assess

OUTPUT=data.HERE/"raw_checks.json"


def strictly_equal(a,b):
    require(binary(a)==binary(b),"different type, extent or value")


def trace_table(records):
    physical=[]
    for (slot,n),row in records.items():
        stamp=row["交易时间"]
        when=datetime.fromisoformat(stamp)
        require(slot==0 and str(when)==stamp and len(stamp)==19,"unverified source time")
        owner,other=row["本方账号"],row["对方账号"]
        sign=row["收付标志"]
        require(sign in ("进","出"),"unverified source polarity")
        payer,receiver=(owner,other) if sign=="出" else (other,owner)
        physical.append(dict(physical=n,clock=dict(wall=stamp,precision="time",seconds=True),
                         raw_self_account=owner,raw_payer_account=payer,raw_payee_account=receiver,
                         amount=row["交易金额"],currency=row["交易币种"],balance=row["余额"] or None))
    return dict(physical_rows=len(records),observed_sha256=digest(binary(physical)),totals=raw_assess.totals(records))


def original(sample,item):
    """Check every preserved field, including failure to act and a true zero balance."""
    require(set(item)=={"source","challenge","read","adopted","checks","retired","model"} and
            set(item["read"])=={"answer","reconciled"},"unregistered field")
    answer=raw_assess.continuity(item,sample)
    strictly_equal(item["source"],sample.identity())
    report=challenge.inspect(sample)
    strictly_equal(item["challenge"],report)
    if item["adopted"]:
        strictly_equal(answer,report["conclusion"])
    else:
        strictly_equal(answer,{"claim":"unknown"})
    values=raw_assess.values(sample)
    observed=item["read"]["reconciled"]
    if sample.kind=="direction":
        expected={} if not item["adopted"] else {
            "rows":[[n,v["本方账号"],v["币种"],v["发生标记"],v["交易金额"],v["余额"]]
                    for (_,n),v in values.items()],
            "totals":raw_assess.totals(values)}
    elif sample.kind=="issuer":
        dropped=None
        expected=dict(rows=len(values),folds=[],reversed=[])
        if item["adopted"]:
            folds=observed.get("folds",[])
            require(type(folds) is list and len(folds)==1 and len(folds[0])==2,"wrong merge count")
            pair=folds[0]
            strictly_equal(sorted(pair),sorted([answer["payer"],answer["receiver"]]))
            remaining=sorted([list(p) for p in values if list(p) not in pair])
            strictly_equal(remaining,[answer["rival"]])
            dropped=tuple(pair[1])
            expected.update(folds=[pair],other=remaining)
        sums=raw_assess.totals(values,dropped)
        expected.update(totals=[dict(amount=amount,currency=code) for code,amount in sorted(sums.items())])
    else:
        require(sample.kind=="window" and sample.manifest==sample.ids and
                len(set(sample.ids))==len(sample.ids)==len(values)-1,"wrong window")
        expected=trace_table(values)
    strictly_equal(observed,expected)
    return digest(binary(item))


def census(samples,archive):
    require(set(archive)=={"version","positions"} and archive["version"]=="raw-books/1"
            and set(samples)==set(archive["positions"]) and len(samples)==6,"incomplete census")
    return {k:original(s,archive["positions"][k]) for k,s in samples.items()}


def perturb(data,*path,value):
    copy=deepcopy(data)
    node=copy
    for p in path[:-1]:
        node=node[p]
    require(binary(value)!=binary(node[path[-1]]),"inert control")
    node[path[-1]]=value
    return copy


def trials(sample,item):
    for step in item["checks"]:
        yield "lifecycle",perturb(item,"checks",value=[c for c in item["checks"] if c!=step])
    for key,val in [("model",True),("adopted",int(item["adopted"])),("retired",False)]:
        yield "authority",perturb(item,key,value=val)
    yield "source",perturb(item,"source","digests",0,value="0"*64)
    yield "evidence",perturb(item,"challenge","physical_rows",value=True)
    root=("read","reconciled")
    money=item["read"]["reconciled"]
    yield "scope",perturb(item,*root,value=dict(money,approved=True))
    if not item["adopted"]:
        yield "false_certainty",perturb(item,"read","answer",value=dict(claim="unknown",amount="0.00"))
    if sample.kind=="direction":
        if item["adopted"]:
            rows=money["rows"]
            for index in range(len(rows)):
                for column,altered in enumerate([True,"0","XXX","X","0.00","0.001"]):
                    yield "whole_column",perturb(item,*root,"rows",index,column,value=altered)
            yield "duplicated",perturb(item,*root,"rows",-1,value=rows[0])
            yield "omitted",perturb(item,*root,"rows",value=rows[:-1])
    elif sample.kind=="issuer":
        yield "currency",perturb(item,*root,"totals",0,"currency",value="XXX")
        yield "amount",perturb(item,*root,"totals",0,"amount",value="0.01")
        yield "duplicated",perturb(item,*root,"rows",value=money["rows"]+1)
        yield "omitted",perturb(item,*root,"rows",value=money["rows"]-1)
        if item["adopted"]:
            pair=money["folds"][0]
            rival,=money["other"]
            for side in (0,1):
                yield "wrong_fold",perturb(item,*root,"folds",0,side,value=rival)
                yield "wrong_exclusion",perturb(item,*root,"other",0,value=pair[side])
            yield "omitted",perturb(item,*root,"other",value=[])
    else:
        yield "source",perturb(item,*root,"observed_sha256",value="0"*64)
        yield "omitted",perturb(item,*root,"physical_rows",value=money["physical_rows"]-1)
        if item["adopted"]:
            yield "prior",perturb(item,"read","answer","opening",value="0.00")
            for endpoint in (0,1):
                yield "joint",perturb(item,"read","answer","joint",endpoint,value="0.001")
                for row in range(len(item["read"]["answer"]["bounds"])):
                    yield "exposure",perturb(item,"read","answer","bounds",row,endpoint,value="0.001")
    if money and isinstance(money["totals"],dict):
        for cur in money["totals"]:
            yield "currency",perturb(item,*root,"totals",cur,value=0)
            yield "precision",perturb(item,*root,"totals",cur,value=money["totals"][cur]+"0")


def adverse():
    raw_assess.validate()
    open_ledger=json.loads(raw_assess.OPEN.read_bytes())["observations"]
    fixtures,labels=raw_assess.public()
    validated=census(fixtures,open_ledger)
    failures=Counter()
    identified=Counter()
    for tag,sample in fixtures.items():
        actual=open_ledger["positions"][tag]
        for name,revision in trials(sample,actual):
            try:
                original(sample,revision)
            except ValueError:
                failures[name]+=1
            else:
                raise ValueError("accepted changed "+name)
            if name in {"wrong_fold","wrong_exclusion","duplicated","omitted","currency","precision",
                        "whole_column","amount"}:
                scored,exact=raw_assess.financial(sample,revision,labels[tag])
                require(not exact and any(scored[k] for k in (
                    "duplicates","omissions","wrong_amounts","wrong_identity","wrong_exclusions","wrong_folds")),
                    "mutation invisible to financial counters")
                identified[name]+=1
    return dict(physical_records=len(validated),mutations=dict(failures),financial=dict(identified),
                source=digest(binary(open_ledger)),report=digest(raw_assess.OPEN.read_bytes()),
                synthetic_only=True,production=False,activation=False)


if __name__=="__main__":
    args=ArgumentParser()
    args.add_argument("--record",action="store_true")
    result=args.parse_args()
    report=adverse()
    if result.record:
        guard.record(OUTPUT,report)
    if OUTPUT.exists():
        require(binary(report)==OUTPUT.read_bytes(),"different checks")
    print("denied",sum(report["mutations"].values()),"financial",sum(report["financial"].values()),
          digest(binary(report)))
