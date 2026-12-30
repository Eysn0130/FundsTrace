"""Independent literal financial readback. Validate without the author, score only after publication."""
from argparse import ArgumentParser
from collections import Counter
from datetime import datetime
from decimal import Decimal,localcontext
import json
import re
import sys

from .. import fresh,intake
from ..engine import require
from ..fresh import binary,digest
from . import data,guard,opening_pair

SCORE = data.HERE/"opening_metrics.json"


def same(a,b):
    require(binary(a)==binary(b),"unverified movement or disposition")


def check_ledger(raw,result):
    """Read all literal physical values again with independent exact arithmetic."""
    require(type(raw) is bytes and raw.endswith(b"\n") and b"\r" not in raw,"wrong source")
    text = raw.decode().splitlines()
    require(text[0]=="交易时间,交易金额,记号甲,余额,本方账号,币种,交易前账面余额,记号乙",
            "unknown reading")
    chosen = result["column"]
    require(type(chosen) is int and chosen in (3,8) and 2<=len(text)<=101,"missing decision")
    other = 8 if chosen==3 else 3
    rows,ledgers,totals,rivals = [],{}, {},[]
    with localcontext() as ctx:
        ctx.prec = 80
        for n,line in enumerate(text[1:],2):
            cells = line.split(",")
            stamp,amount,_,after,account,unit,before,_ = cells
            when = datetime.strptime(stamp,"%Y-%m-%d %H:%M:%S")
            require(str(when)==stamp and not stamp.endswith("00:00:00") and unit in ("CNY","USD")
                    and re.fullmatch("[0-9]{10}",account) and account.strip("0") and
                    all(re.fullmatch(r"(?:0|[1-9][0-9]{0,15})\.[0-9]{2}",v) for v in (amount,after,before)),
                    "wrong time, currency or units")
            x,prior,post = map(Decimal,(amount,before,after))
            incoming = post>prior
            require(abs(post-prior)==x>0 and cells[chosen-1]==("贷" if incoming else "借")
                    and cells[other-1] in ("贷","借"),"incorrect polarity or amount")
            if cells[other-1]!=cells[chosen-1]:
                rivals.append(n)
            totals[unit] = totals.get(unit,Decimal(0))+x
            ledgers.setdefault((unit,account),[]).append((when,n,prior,post))
            rows.append([n,unit,amount,after,incoming])
        heads = []
        order = set()
        for book in ledgers.values():
            ordered = sorted(book)
            require(book in (ordered,ordered[::-1]) and len(book)>=3
                    and {b[3]>b[2] for b in ordered[1:]}=={True,False} and
                    all(a[0]<b[0] and a[3]==b[2] for a,b in zip(ordered,ordered[1:])), "broken book")
            heads.append(ordered[0][1])
            order.add(book==ordered)
        require(len(order)==1 and len(ledgers)==2 and len({k[1] for k in ledgers})==1 and set(totals)=={"CNY","USD"} and rivals and
                len(rows)-len(ledgers)>=20 and len({r[2] for r in rows})>=5,"inadequate population")
    seen = result["ids"]
    require(all(type(s) is str and re.fullmatch("[1-9][0-9]{0,18}",s) for s in seen) and
            len(seen)==len(set(seen))==len(rows),"payment count")
    same(result,dict(ids=sorted(seen),column=chosen,totals={k:format(v,".2f") for k,v in totals.items()},
                     physical=rows))
    return set(rivals)<=set(heads)


def hexproof(value,length=64):
    require(type(value) is str and len(value)==length and re.fullmatch("[a-f0-9]+",value),"missing binding")


def validate(raw,proposal,previous,row,cold,retire,empty):
    """Reconstruct the complete grant shape. Stage digests additionally bind the opaque revisions."""
    route = row["route"]
    require(route==proposal.route and route in ("opening","stock","hold"),"different route")
    first = row.get("original",row)
    case = intake.case_id(first["case"])
    same(empty,dict(stage="empty",empty=True))
    if route=="hold":
        # Holds delegate to the original policy. Its persisted reason and the diagnostic can differ.
        require(previous.column is None and proposal.column is None and proposal.reason,"ambiguous hold")
        same(row,dict(route=route,original=dict(case=case,reason=previous.reason,adopted=False)))
        same(cold,dict(stage="cold",empty=True))
        same(retire,dict(stage="retire",empty=True))
        return case,None
    source = intake.Source(**first["source"])
    require(source.case==case and source.digest==digest(raw) and first["adopted"] is True,"unbound write")
    grant = first["grant"]
    revision = first["request"]["ready_revision"]
    hexproof(grant["analysis"],32)
    hexproof(grant["revision"],32)
    hexproof(revision,32)
    base = dict(case=case,upload=source.upload,source=source.digest,analysis=grant["analysis"],
                revision=grant["revision"])
    chosen = proposal.column
    mapping = dict(amount="交易金额",balance="余额",balance_before="交易前账面余额",currency="币种",
                   direction="记号甲" if chosen==3 else "记号乙",self_account="本方账号",trade_time="交易时间")
    request = dict(mode="B",mark_accounts=[],mapping=mapping,ready_revision=revision)
    observation = first["result"]
    if route=="opening":
        hexproof(row["frozen"])
        hexproof(grant["view"])
        require(revision!=grant["revision"],"stale opening revision")
        detail = json.loads(proposal.proof)
        size = len(raw.decode().splitlines())
        require(detail["version"]==opening_pair.VERSION and detail["original"]==source.digest and
                detail["chosen"]==chosen and detail["rivals"]==1 and detail["rows"]==size-1
                and detail["steps"]==size-3 and detail["amounts"]>=5,"wrong physical proof")
        proof = dict(kind="balance_chain_rule",version=opening_pair.VERSION,source_sha256=source.digest,
                     rows=size-1,steps=size-3,amounts=detail["amounts"],breaks=0,order=detail["order"],
                     rivals=1,fields=["direction"],evidence=detail,
                     columns=dict(amount=2,balance=4,balance_before=7,direction=chosen))
        fields = ["counter_account","counter_name","direction"]
        authority = dict(**base,view=grant["view"],member="table.csv",last=size,fields=fields,
                         proof=binary(proof).decode().rstrip("\n"))
        same(row,dict(case=case,grant=authority,original_preview=grant["view"],route="opening",adopted=True,
                      source=first["source"],request=request,frozen=row["frozen"],result=observation,
                      rollback=True,repeat=True,stale_fields=10))
    else:
        hexproof(grant["rule"])
        hexproof(grant["preview"])
        require(grant["revision"]==revision and proposal.reason=="eligible","stock proof changed")
        authority = dict(**base,proof=digest(proposal.proof),preview=grant["preview"],rule=grant["rule"])
        same(row,dict(route="stock",original=dict(case=case,grant=authority,reason="eligible",adopted=True,
                                                 source=first["source"],request=request,result=observation)))
    require(previous.column==(chosen if route=="stock" else None),"incorrect prior eligibility")
    require(observation["column"]==chosen and check_ledger(raw,observation)==(route=="opening"),
            "wrong physical coordinate or prior assignment")
    same(cold,dict(stage="cold",readback=digest(binary(observation))))
    same(retire,dict(stage="retire",withdrawn=True))
    return case,source.upload


def check(raw,*stages):
    return validate(raw,opening_pair.inspect(raw),opening_pair.prior.inspect(raw),*stages)




def score():
    """This is the only reference read. Requires a published plan, all observed stages and an exact ref match."""
    from . import opening_trial as trial
    marker,plan,records = trial.eligible()
    packets = trial.inputs(plan)
    require(digest(trial.REFERENCE.read_bytes())==plan["reference_digest"],"unbound signed events")
    truth = fresh.read(trial.REFERENCE)
    require(set(truth)=={"salt","positions"} and re.fullmatch("[a-f0-9]{64}",truth["salt"]),
            "unexpected reference")
    counts = Counter()
    controls = Counter()
    recorded_holds,diagnosed_holds = Counter(),Counter()
    totals = Counter()
    routed = {"opening":Counter(),"stock":Counter()}
    for raw,source,entry in zip(packets,truth["positions"],records["apply"],strict=True):
        require(source["source"]==digest(raw),"different author position")
        reference = source["truth"]
        baseline = opening_pair.prior.inspect(raw)
        observed = entry.get("original",entry)
        adopted = observed["adopted"]
        require(type(adopted) is bool and type(reference["asserted"]) is bool and type(reference["baseline"]) is bool,
                "untyped eligibility")
        counts["positions"] += 1
        counts["eligible"] += int(reference["asserted"])
        counts["reference_movements"] += len(reference["physical"]) if reference["asserted"] else 0
        counts["baseline"] += int(baseline.column is not None)
        counts["baseline_wrong_disposition"] += int(reference["baseline"]!=(baseline.column is not None))
        counts["baseline_incorrect_column"] += int(baseline.column is not None and
                                                   baseline.column!=reference["column"])
        counts["correct_baseline"] += int(reference["baseline"] and baseline.column==reference["column"])
        counts["wrong_disposition"] += int(adopted!=reference["asserted"])
        counts["unsupported_action"] += int(adopted and not reference["asserted"])
        counts["eligible_withheld"] += int(not adopted and reference["asserted"])
        if not reference["asserted"]:
            controls[reference["family"]] += 1
        if not adopted:
            counts["held"] += 1
            recorded_holds[observed["reason"]] += 1
            diagnosed_holds[opening_pair.inspect(raw).reason] += 1
            continue
        counts["actions"] += 1
        verified = observed["result"]
        exact = all(binary(verified[k])==binary(reference[k]) for k in ("physical","column","totals"))
        counts["incorrect_assignment"] += int(verified["column"]!=reference["column"])
        counts["incorrect_postings"] += int(binary(verified["physical"])!=binary(reference["physical"]))
        counts["incorrect_amounts"] += int(binary(verified["totals"])!=binary(reference["totals"]))
        counts["observed_movements"] += len(verified["physical"])
        counts["correct_actions"] += int(exact and reference["asserted"])
        counts["retained"] += int(exact and reference["baseline"] and entry["route"]=="stock")
        counts["new"] += int(exact and reference["asserted"] and baseline.column is None)
        counts["withdrawals"] += 1
        group = routed[entry["route"]]
        group["actions"] += 1
        group["movements"] += len(verified["physical"])
        group["physical_"+str(verified["column"])] += 1
        for _,currency,amount,_,incoming in verified["physical"]:
            totals[currency] += int(amount.replace(".",""))
            group["credits" if incoming else "debits"] += 1
    require(counts["positions"]==20 and counts["eligible"]==6 and len(controls)==14 and
            sum(controls.values())==14 and counts["actions"]+counts["held"]==20,
            "missing comparison")
    amounts = {k:str(v//100)+"."+str(v%100).zfill(2) for k,v in totals.items()}
    errors = ("wrong_disposition","unsupported_action","eligible_withheld","incorrect_assignment",
              "incorrect_postings","incorrect_amounts","baseline_wrong_disposition","baseline_incorrect_column")
    passed = (not any(counts[k] for k in errors) and counts["correct_actions"]==6
              and counts["correct_baseline"]==counts["retained"]==2 and counts["new"]==4
              and counts["reference_movements"]==counts["observed_movements"])
    return dict(schema="ft25-independent-opening/1/metrics",passed=passed,observations=digest(binary(marker)),
                measures=dict(counts),exercise=routed,totals_by_currency=amounts,
                hold_receipts=recorded_holds,hold_diagnostics=diagnosed_holds,
                readback_phases=4,empty=len(records["empty"]),control_populations=controls,
                synthetic_only=True,activation=False,production=False,inference=False,model_write_credit=0)


if __name__=="__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    args = parser.parse_args()
    publication = guard.public_head()
    checked = score()
    require(publication==guard.public_head(),"changed study")
    if args.record:
        guard.record(SCORE,checked)
    else:
        same(checked,guard.committed(SCORE,publication))
    print("RESULT",digest(binary(checked)))
