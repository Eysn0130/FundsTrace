"""Independent exposure audit on the already public regression.

Enumerate extremal funding schedules for every nonempty physical subset.
No active decision or prediction. Never expand an unbound manifest into a claim.
"""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
from datetime import datetime
from itertools import product
import re

from ... import oracle
from .. import fixtures,freeze
from ..engine import require
from ..fresh import binary,digest
from . import application_census, data, guard

OUT = data.HERE/"exposure.json"
PIN = "fa00104f75b36bb5d26ab8450a21c484e8d6353f2010bd11cfe936ccb8926ead"
HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def cents(value):
    require(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,16})\.[0-9]{2}",value),
            "unsupported money")
    return int(value.replace(".",""))


def subset(seq,mask):
    require(type(mask) is int and 0<mask<1<<len(seq),"unregistered selection")
    return sum(v for n,v in enumerate(seq) if mask & (1<<n))


def vertices(opening,principal,debits):
    """Treat closing funds as one final use. At most one variable can be interior at a vertex."""
    require(1<=len(debits)<=4 and all(type(v) is int for v in (opening,principal,*debits))
            and opening>=0 and min(principal,*debits)>0,"outside frozen envelope")
    final = opening+principal-sum(debits)
    require(final>=0,"overdrawn")
    capacity = (*debits,final)
    points = set()
    for pivot,bound in enumerate(capacity):
        other = [(0,v) if n!=pivot and v else (0,) for n,v in enumerate(capacity)]
        for at_bounds in product(*other):
            delta = principal-sum(at_bounds)
            if not 0<=delta<=bound:
                continue
            allocation = list(at_bounds)
            allocation[pivot] = delta
            before,incoming = opening,principal
            for n,part in enumerate(allocation):
                before -= capacity[n]-part
                incoming -= part
                require(min(before,incoming)>=0 and
                        before+incoming==sum(capacity[n+1:]),"impossible funding witness")
            require(before==incoming==0,"unaccounted cent")
            points.add(tuple(allocation[:-1]))
    require(points,"no feasible assignment")
    return sorted(points)


def intervals(assignments,count):
    require(assignments and all(len(x)==count for x in assignments),"different positions")
    result = {}
    for mask in range(1,1<<count):
        possible = [subset(x,mask) for x in assignments]
        result[mask] = (min(possible),max(possible))
    return result


def ledger(raw,unit):
    lines = raw.decode().splitlines()
    require(lines[0]==HEADER and 4<=len(lines)<=7 and unit in {"CNY","USD"},"wrong statement")
    rows = [line.split(",") for line in lines[1:]]
    require(all(len(r)==10 for r in rows),"invalid row")
    owner = rows[0][1]
    labels = {}
    balances,amounts,clocks = [],[],[]
    for n,(stamp,account,name,other,title,direction,amount,currency,after,memo) in enumerate(rows,2):
        require(owner and owner==account and currency==unit and other and other!=owner and memo=="转账"
                and direction==("进" if n==3 else "出"),"invalid ledger scope")
        for key,label in ((account,name),(other,title)):
            require(label and labels.setdefault(key,label)==label,"ambiguous account")
        require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}",stamp),
                "insufficient time")
        clocks.append(datetime.fromisoformat(stamp))
        if len(clocks)>1:
            require(clocks[-1]>clocks[-2] and clocks[-1].date()==clocks[1].date(),"clock order")
        amounts.append(cents(amount))
        balances.append(cents(after))
        require(amounts[-1]>0,"invalid movement")
        if n>=3:
            require(balances[-2]+(1 if n==3 else -1)*amounts[-1]==balances[-1],"balance contradiction")
    require(clocks[0].date()<clocks[1].date(),"prior balance not earlier")
    return balances[0],amounts[1],tuple(amounts[2:])


def evaluate(raw,record):
    opening,principal,debits = ledger(raw,record["currency"])
    points = vertices(opening,principal,debits)
    ranges = intervals(points,len(debits))
    require(record["rows"]==len(debits)+1 and len(record["targets"])==len(debits),"excluded rival")
    measured = []
    for n,(target,value) in enumerate(zip(record["targets"],debits,strict=True)):
        bounds = tuple(map(cents,target["bounds"]))
        require(type(target["row"]) is int and target["row"]==n+4 and
                cents(target["amount"])==value and bounds==ranges[1<<n],"wrong target exposure")
        measured.append(bounds)
    all_rows = (1<<len(debits))-1
    require(tuple(map(cents,record["joint"]))==ranges[all_rows],"wrong aggregate exposure")
    selected = record["selected"]
    fixed = all(lo==hi for lo,hi in measured)
    if record["kind"]=="destination":
        require(fixed and all(lo>0 for lo,_ in measured) and
                binary(selected)==binary(list(range(4,4+len(debits)))),"unproved destination")
    else:
        require(record["kind"]=="range" and selected==[] and not fixed,"unproved drawing")
    stats = Counter(windows=1,targets=len(debits),with_prior=int(opening>0),
                    vertices=len(points),subsets=len(ranges),fixed_all_targets=int(fixed),
                    joint_min_above_sum=int(ranges[all_rows][0]>sum(lo for lo,_ in measured)),
                    joint_max_below_sum=int(ranges[all_rows][1]<sum(hi for _,hi in measured)))
    matches = 0
    for mask,(lo,hi) in ranges.items():
        gross = subset(debits,mask)
        require(0<=lo<=hi<=min(gross,principal),"gross and principal bounds")
        same = gross==principal
        matches += int(same and lo<gross)
        stats.update(unique=int(lo==hi),ambiguous=int(lo<hi),
                     confirmed_positive=int(lo>0),possible_zero=int(lo==0),
                     equal_gross=int(same),equal_not_forced=int(same and lo<gross),
                     equal_can_be_zero=int(same and lo==0),
                     proper_equal_not_forced=int(same and lo<gross and mask!=all_rows))
    stats["windows_with_unforced_match"] += int(bool(matches))
    # Keep exact integer witnesses local. Only the aggregate checksum is publishable.
    proof = digest(binary([record["sources"],record["manifest_sha256"],record["currency"],
                           opening,principal,debits,points,sorted(ranges.items())]))
    return stats,proof


def public_controls():
    tests = Counter()
    for n in range(1,5):
        for debit in product(range(1,4),repeat=n):
            for before,source in product(range(6),range(1,6)):
                truth = oracle.feasible(before,source,debit)
                if not truth:
                    refuse(lambda:vertices(before,source,debit))
                    tests.update(infeasible=1)
                else:
                    corners = vertices(before,source,debit)
                    require(set(corners)<=truth and intervals(truth,n)==intervals(corners,n),
                            "different feasible set endpoints")
                    tests.update(feasible=1,subset_comparisons=(1<<n)-1)
    huge = cents("90071992547409.93")
    require(huge==2**53+1 and intervals(vertices(1,huge,(huge,1)),2)=={
            1:(huge-1,huge),2:(0,1),3:(huge,huge)},"minor unit rounded")
    for amount in (0,True,1.2,"","1","1.2","0.010","1e3","-1.00"):
        refuse(lambda:cents(amount))
        tests.update(money_refusals=1)
    for mask in (0,True,-1,4):
        refuse(lambda:subset((1,2),mask))
        tests.update(bad_selections=1)
    require(tests["feasible"]+tests["infeasible"]==3600,"incomplete tiny controls")
    return tests


def refuse(call):
    try:
        call()
    except ValueError:
        return
    raise ValueError("unsafe control accepted")


def adverse(raw,record):
    tests = 0
    for change in ("omit_last","duplicate","wrong_row","reverse","currency","fraction","one_cent",
                   "joint_cent","joint_shape","claim","draw"):
        other = deepcopy(record)
        targets = other["targets"]
        if change=="omit_last":
            targets.pop()
        elif change=="duplicate":
            targets.append(targets[-1])
        elif change=="wrong_row":
            targets[-1]["row"] = 3
        elif change=="reverse":
            targets.reverse()
        elif change=="currency":
            other["currency"] = "USD" if other["currency"]=="CNY" else "CNY"
        elif change=="fraction":
            targets[-1]["amount"] += "0"
        elif change in {"one_cent","joint_cent"}:
            bounds = other["joint"] if change=="joint_cent" else targets[-1]["bounds"]
            whole,units = divmod(cents(bounds[0])+1,100)
            bounds[0] = f"{whole}.{units:02d}"
        elif change=="joint_shape":
            other["joint"] = other["joint"][:1]
        elif change=="claim":
            other["kind"] = "range" if record["kind"]=="destination" else "destination"
        elif change=="draw":
            other["selected"] = [] if record["selected"] else [4]
        refuse(lambda:evaluate(raw,other))
        tests += 1
    for row,column,value in ((1,8,""),(2,8,""),(-1,8,""),(-1,7,""),(-1,0,""),(-1,5,"进")):
        lines = raw.decode().splitlines()
        fields = lines[row].split(",")
        fields[column] = value
        lines[row] = ",".join(fields)
        refuse(lambda:evaluate("\n".join(lines).encode(),record))
        tests += 1
    return tests


def inspect():
    require(digest(application_census.PUBLIC.read_bytes())==PIN,"changed physical receipts")
    encoded = guard.committed(application_census.PUBLIC)
    application_census.decode(encoded)
    sources = fixtures.inputs()
    totals,units,proofs = Counter(),{},[]
    groups = freeze.checked()["groups"]
    priority = Counter()
    for group,rows in encoded["rows"].items():
        for key,record in rows.items():
            f = fixtures.carriers(group,sources[group][key])
            raw, = f.bodies
            require(record["sources"]==[digest(raw)] and
                    record["manifest_sha256"]==digest(binary([f.ids,f.manifest])),"wrong evidence")
            missing = Counter(f.manifest)-Counter(f.ids)
            extra = Counter(f.ids)-Counter(f.manifest)
            repeated = len(f.ids)-len(set(f.ids))
            totals.update(windows=1,physical_rows=len(raw.decode().splitlines())-1)
            if record["status"]=="withheld":
                require(not ({"targets","currency","selected","joint","kind"} & set(record)),"unsupported exposure")
                totals.update(withheld=1)
                if record["original_limit"]:
                    require(sum(missing.values())==1 and sum(extra.values())==repeated and
                            record["reason"]=="unrepresentable_manifest" and
                            record["original_limit"]==("repeated_source_id" if repeated else "missing_manifest_member"),
                            "incorrect inventory diagnosis")
                    totals.update(missing_only=int(not repeated),repeated_instead=int(bool(repeated)))
                else:
                    require(f.ids==f.manifest and not repeated,"wrong omission category")
                    totals.update(other_withheld=1)
                continue
            require(f.ids==f.manifest and not repeated and record["status"]=="supported" and
                    len(f.ids)==record["rows"],"incomplete trace")
            result,item = evaluate(raw,record)
            units.setdefault(record["currency"],Counter()).update(result)
            if key in groups[group]["priority"]:
                require(record["extended"] and record["kind"]=="range" and result["with_prior"]==1,
                        "unchallenged priority window")
                priority.update(result)
            totals.update(supported=1,mutations_refused=adverse(raw,record))
            proofs.append(item)
    require(priority["windows"]==3 and totals["windows"]==47 and totals["withheld"]==26 and totals["supported"]==len(proofs)==21
            and totals["missing_only"]==17 and totals["repeated_instead"]==1
            and totals["mutations_refused"]==357,"incomplete checks")
    return dict(schema="ft2-subset-exposure/1",source=PIN,proof_sha256=digest(binary(sorted(proofs))),
                census=totals,by_currency=units,priority=priority,controls=public_controls(),synthetic_only=True,
                production=False,activation=False,additional_write_credit=0)


if __name__=="__main__":
    cli = ArgumentParser()
    cli.add_argument("--record",action="store_true")
    args = cli.parse_args()
    result = inspect()
    if args.record:
        guard.record(OUT,result)
    if OUT.exists():
        require(binary(result)==OUT.read_bytes(),"changed subset audit")
    print(binary(result).decode(),end="")
