"""Reconcile the real disposable store against independent native truth and physical CSVs.

Scoring only. Reads no source outside the selected synthetic archive. Uses a separate
CSV and Decimal calculation. Do not infer adoption from a challenged or suggested vote.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
import json
from decimal import Decimal, localcontext
from io import StringIO

from .. import composition, fresh
from ..engine import require
from . import data, guard, readiness

OPEN = data.HERE/"raw_open.json"
GOALS = ("positions", "supported", "unknown", "correct_autonomous", "correctly_withheld",
         "avoidable_abstentions", "wrong_adoptions", "wrong_folds", "wrong_exclusions",
         "wrong_identity","wrong_amounts","wrong_interval","duplicates","omissions",
         "source_operations","registered_rows","withdrawn_sources","model_adoptions")
BASE = ("physical_source","readback","repeat","cold","cold_repeat","cold_after_retirement","empty")
APPLIED = ("rollback","stale","scope","transaction","rule_origin")
RETIRED = ("stale_withdrawal","withdraw","withdraw_all","repeated_withdrawal")


def values(sample):
    with localcontext() as ctx:
        ctx.prec = 80
        places = {}
        for slot,body in enumerate(sample.bodies):
            records = csv.reader(StringIO(body.decode("utf-8"),newline=""),strict=True)
            header = next(records)
            require(len(header)==len(set(header)), "ambiguous header")
            for line,row in enumerate(records,2):
                require(len(row)==len(header) and line==records.line_num, "missing cells or physical line")
                places[slot,line]=dict(zip(header,row,strict=True))
        return places


def totals(table, exclude=None):
    sums=defaultdict(Decimal)
    with localcontext() as ctx:
        ctx.prec=80
        for pos,record in table.items():
            if pos==exclude:
                continue
            code = record.get("币种",record.get("交易币种"))
            require(code in ("CNY","USD"),"outside declared currencies")
            amount=Decimal(record["交易金额"])
            require(amount.is_finite() and amount>0 and amount.as_tuple().exponent==-2,"money precision")
            sums[code]+=amount
    return {key:format(sums[key],".2f") for key in sorted(sums)}


def continuity(entry,sample):
    adopted=entry["adopted"]
    retired=entry["retired"]
    require(type(adopted) is bool and type(retired) is int and entry["model"] is False and
            entry["source"]==entry["challenge"]["source"]==sample.identity() and
            retired==(int(adopted) if sample.kind=="direction" else len(sample.bodies))
            and entry["checks"]==list(BASE+(RETIRED if retired else ())+(APPLIED if adopted else ())),
            "incomplete authorized lifecycle")
    action=entry["read"]["answer"]
    require(adopted==(action["claim"]!="unknown") and (not adopted or
            action==entry["challenge"]["conclusion"]), "outcome and physical verification diverged")
    if not adopted:
        require(action=={"claim":"unknown"}, "unexpected assertion on a refusal")
    return action


def financial(sample,entry,label):
    observed = continuity(entry,sample)
    adopted = entry["adopted"]
    check=entry["read"]["reconciled"]
    supported=label["claim"]!="unknown"
    target=label if supported else {"claim":"unknown"}
    sources=entry["retired"]
    rows=values(sample)
    require(entry["challenge"]["physical_rows"]==len(rows), "source row omitted")
    metric=Counter(dict.fromkeys(GOALS,0))
    metric.update(positions=1,supported=int(supported),unknown=int(not supported),
                  source_operations=sources,withdrawn_sources=sources)
    if sample.kind=="direction":
        if adopted:
            expected=[[n,r["本方账号"],r["币种"],r["发生标记"],r["交易金额"],r["余额"]]
                      for (s,n),r in rows.items()]
            actual=check["rows"]
            index={r[0]:r for r in actual}
            metric["registered_rows"]+=len(actual)
            metric["duplicates"]+=len(actual)-len(index)
            metric["omissions"]+=len(set(r[0] for r in expected)-set(index))
            metric["wrong_identity"]+=int([r[:4] for r in expected]!=[r[:4] for r in actual]
                                          or observed.get("column")!=label.get("column"))
            metric["wrong_amounts"]+=int([r[4:] for r in actual]!=[r[4:] for r in expected]
                                         or check["totals"]!=totals(rows))
        else:
            require(check=={},"unreported posting on abstention")
    elif sample.kind=="issuer":
        count=check["rows"]
        metric["registered_rows"]+=count
        metric["duplicates"]+=max(0,count-len(rows))
        metric["omissions"]+=max(0,len(rows)-count)
        require(not check["reversed"] and len(check["folds"])==int(adopted), "unreported merge or reversal")
        drop=None
        if adopted:
            kept,dropped=check["folds"][0]
            drop=tuple(dropped)
            require(tuple(kept) in rows and drop in rows and kept!=dropped, "unbound pair")
            desired=sorted([label.get("payer",[]),label.get("receiver",[])])
            other=check["other"]
            metric["wrong_folds"]+=int(sorted([kept,dropped])!=desired or
                    any(observed.get(f)!=label.get(f) for f in ("payer","receiver")))
            metric["wrong_exclusions"]+=int(other!=[label.get("rival")] or
                    observed.get("rival")!=label.get("rival"))
            accounted=[tuple(p) for p in [kept,dropped,*other]]
            metric["duplicates"]+=len(accounted)-len(set(accounted))
            metric["omissions"]+=len(set(rows)-set(accounted))
        expected=[dict(amount=v,currency=k) for k,v in totals(rows,drop).items()]
        metric["wrong_amounts"]+=int(check["totals"]!=expected or (adopted and
                any(observed.get(k)!=label.get(k) for k in ("currency","amount"))))
    else:
        require(sample.kind=="window" and sample.ids==sample.manifest and
                len(set(sample.ids))==len(sample.ids)==len(rows)-1, "incomplete debit census")
        count=check["physical_rows"]
        metric["registered_rows"]+=count
        metric["duplicates"]+=max(0,count-len(rows))
        metric["omissions"]+=max(0,len(rows)-count)
        metric["wrong_amounts"]+=int(check["totals"]!=totals(rows) or (adopted and
                any(observed.get(k)!=label.get(k) for k in ("currency","opening","joint","bounds"))))
        metric["wrong_interval"]+=int(adopted and observed!=label)
    error=any(metric[k] for k in ("duplicates","omissions","wrong_amounts","wrong_identity","wrong_interval",
                                  "wrong_folds","wrong_exclusions"))
    exact=observed==target and not error
    if adopted:
        metric["correct_autonomous" if exact and supported else "wrong_adoptions"]+=1
    elif supported:
        metric["avoidable_abstentions"]+=1
    elif exact:
        metric["correctly_withheld"]+=1
    return metric,exact


def score(inputs,truth,observations):
    rows=observations["positions"]
    require(set(inputs)==set(truth)==set(rows) and observations["version"]=="raw-books/1",
            "incorrect population")
    domains={k:Counter(dict.fromkeys(GOALS,0)) for k in fresh.POLICY}
    verified={}
    for token,sample in inputs.items():
        result,exact=financial(sample,rows[token],truth[token])
        domains[sample.kind].update(result)
        verified[token]=dict(exact=exact, domain=sample.kind, measurement=fresh.digest(fresh.binary(rows[token])))
    return dict(counts=domains, checked=verified, complete=all(v["exact"] for v in verified.values()))


def public():
    from . import native_author
    documents,truth=native_author.generate("public-development-probe")
    return readiness.samples(documents),truth


def validate():
    raw=OPEN.read_bytes()
    item=json.loads(raw)
    require(fresh.binary(item)==raw, "noncanonical result")
    report=score(*public(),item["observations"])
    require(item["report"]==report,"open comparison altered")
    return report


if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("--record",metavar="OPEN_APPLICATION")
    args=parser.parse_args()
    if args.record:
        from . import raw_replay
        folder=composition.RUNS/args.record
        composition.check(folder)
        require(fresh.read(folder/"raw-protocol.json")["mode"]=="open","unauthorized source")
        actual=raw_replay.entries(folder)
        require(actual==fresh.read(folder/"observations.json"),"changed ledger results")
        report=score(*public(),actual)
        print("receipt",guard.record(OPEN,dict(observations=actual,report=report)))
    result=validate()
    for key,line in result["counts"].items():
        print(key,line["correct_autonomous"],line["correctly_withheld"],line["wrong_adoptions"])
    print("complete",result["complete"])
