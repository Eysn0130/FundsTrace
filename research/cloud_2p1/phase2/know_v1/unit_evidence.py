"""Independent evidence for the currency boundary of the two original payment campaigns.

Reconcile physical rows, folds and post-withdrawal totals without inferring
a missing unit. The product default is a separately measured discrepancy.
"""
from argparse import ArgumentParser
from collections import Counter
from copy import deepcopy
import json
import re

from ... import pairing
from .. import composition, fixtures, freeze, regression, results
from ..engine import require
from ..fresh import binary, digest
from . import data, guard

PUBLIC = freeze.HERE/"issuer.json"
OUTPUT = data.HERE/"unit_exposure.json"
PIN = "32d64c8a87ad08a17e0a8219a2dae3c47c5f23166a756c31fd7d6acff9d74242"
UNITS = frozenset(("CNY","USD"))


def minor(amount):
    require(type(amount) is str and re.fullmatch(r"(0|[1-9][0-9]{0,14})\.[0-9]{2}",amount),
            "unsupported precision or magnitude")
    value = int(amount.replace(".",""))
    require(value>0,"nonpositive amount")
    return value


def more(amount):
    major,minor_units = divmod(minor(amount)+1,100)
    return f"{major}.{minor_units:02d}"


def vector(rows):
    seen = {}
    require(type(rows) is list,"expected ledger")
    for row in rows:
        require(type(row) is dict and set(row)=={"currency","amount"} and row["currency"] in UNITS
                and row["currency"] not in seen,"duplicate or unrecognized unit")
        seen[row["currency"]] = minor(row["amount"])
    return seen


def inventory(files,record):
    lookup = {(m,n):r for m,rows in enumerate(files) for n,r in enumerate(rows,2)}
    removed = pairing.cancellations(files)
    reversed_rows = [pos for i,pos in enumerate(lookup) if i in removed]
    require(binary(record["reversed"])==binary(reversed_rows),"wrong reversal")
    live = {pos:r for pos,r in lookup.items() if pos not in reversed_rows}
    require(type(record["rows"]) is int and record["rows"]==len(live),"payment disappeared")
    require(record["status"] in ("supported","withheld") and type(record["folds"]) is list
            and len(record["folds"])==int(record["status"]=="supported"),"unsupported fold")
    folded = None
    if record["folds"]:
        pair, = record["folds"]
        require(len(pair)==2 and all(len(p)==2 and all(type(x) is int for x in p)
                and tuple(p) in live for p in pair),"wrong fold coordinates")
        kept,folded = map(tuple,pair)
        left,right = live[kept],live[folded]
        require(kept[0]!=folded[0] and left.flag=="借" and right.flag=="贷"
                and (left.owner,left.peer)==(right.peer,right.owner)
                and left.amount==right.amount and left.currency==right.currency and left.currency in UNITS
                and all(r.currency in UNITS for r in live.values()),"unresolved money or identity")
        expect = sorted(set(live)-{kept,folded})
        require(binary(record["other"])==binary(expect),"changed rivals")
    else:
        require("other" not in record,"unproved rival exclusion")
    return live,folded


def projection(rows,totals):
    # Never mix units, even among unknowns. These public discrepancies each involve one blank.
    certain = Counter()
    blank = []
    for pos,row in rows.items():
        units = minor(row.amount)
        if row.currency=="":
            blank.append((pos,units))
        else:
            require(row.currency in UNITS,"unrecognized unit")
            certain[row.currency] += units
    booked = vector(totals)
    if not blank:
        require(dict(certain)==booked,"incorrect unit total")
        return False
    require(len(blank)==1,"ambiguous blank allocation")
    _,raw = blank[0]
    residual = {code:booked.get(code,0)-certain.get(code,0) for code in UNITS}
    require(residual=={"CNY":raw,"USD":0},"unexplained ledger difference")
    return True


def check_local(first,cold,record,live,folded):
    require(first["status"]==cold["status"]==record["status"]
            and binary(record["remaining"])==binary(cold["remaining"])
            and binary(record["sources"])==binary([s["digest"] for s in first["sources"]]),
            "different application checkpoint")
    view = first["observed"]
    sources = first["sources"]
    uploads = {item["upload"]:m for m,item in enumerate(sources)}
    require(len(uploads)==len(sources) and len(view["rows"])==view["count"]==len(live)
            and all(s["case"]==first["case"] for s in sources)
            and vector(view["amounts"])==vector(record["totals"]),"wrong source or payment count")
    seen = {}
    for ident,value in view["rows"].items():
        ref, = value["sources"]
        require(ref["source_available"] is True and ref["source_id"] in uploads
                and type(ref["source_row"]) is int,"unavailable original")
        m = uploads[ref["source_id"]]
        pos = m,ref["source_row"]+1
        require(ref["sha256"]==sources[m]["digest"] and pos in live and pos not in seen,"wrong posting")
        row = live[pos]
        require(row.amount==value["amount"] and row.owner==value["raw_self_account"]
                and row.serial==value["trade_no"] and value["currency"] in UNITS,"different physical value")
        if row.currency:
            require(row.currency==value["currency"],"unexpected currency")
        else:
            require(value["currency"]=="CNY" and not first["extended"] and folded is None,
                    "different discrepancy")
        seen[pos] = ident
    require(set(seen)==set(live),"omitted payment")
    kept = tuple(record["folds"][0][0]) if folded else None
    for pos,ident in seen.items():
        role,peer = ("kept",seen[folded]) if pos==kept else (
            ("folded",seen[kept]) if pos==folded else (None,None))
        actual = view["rows"][ident]
        require((actual["mirror_role"],actual["mirror_peer_id"])==(role,peer),"incorrect live relation")


def measure(folder=None):
    require(digest(PUBLIC.read_bytes())==PIN,"different original receipt")
    records = json.loads(PUBLIC.read_bytes())
    results.validate("issuer",records)
    inputs = fixtures.inputs()
    if folder:
        mode,local,final = regression.local(folder)
        require(mode=="issuer" and binary(local)==binary(records),"wrong store")
        regression.verified(mode,local,final)
    counts = Counter()
    for group,batch in records.items():
        for key,record in batch.items():
            files = inputs[group][key]
            carriers = fixtures.carriers(group,files)
            require(record["sources"]==[digest(b) for b in carriers.bodies],"unbound source")
            live,folded = inventory(files,record)
            net = {pos:r for pos,r in live.items() if pos!=folded}
            surviving = {pos:r for pos,r in live.items() if pos[0]}
            issue = projection(net,record["totals"])
            after = projection(surviving,record["remaining"])
            if folder:
                def load(stage):
                    return json.loads((folder/f"{stage}-{group}-{key}.json").read_bytes())
                check_local(load("apply"),load("cold"),record,live,folded)
            counts.update(positions=1,physical=sum(map(len,files)),reversed=len(record["reversed"]),
                          live=len(live),folded=int(folded is not None),projected=len(net),
                          remaining=len(surviving),unknown_unit_rows=sum(not r.currency for r in live.values()),
                          fully_bound=int(not issue),unknown_unit_in_CNY=int(issue),
                          still_unbound_after_first=int(after),folds_with_unknown=int(issue and folded is not None))
    require(counts["physical"]==counts["live"]+counts["reversed"] and
            counts["live"]==counts["projected"]+counts["folded"],"denominator")
    return counts


def challenges():
    records = json.loads(PUBLIC.read_bytes())
    inputs = fixtures.inputs()
    changed = Counter()

    def deny(where, operation):
        try:
            operation()
        except ValueError:
            changed[where] += 1
        else:
            raise AssertionError("accepted corrupted unit or observation")

    for group,batch in records.items():
        for key,record in batch.items():
            files = inputs[group][key]
            live,folded = inventory(files,record)
            for field,selection in (
                ("totals",{p:v for p,v in live.items() if p!=folded}),
                ("remaining",{p:v for p,v in live.items() if p[0]})):
                original = record[field]
                if not original:
                    require(field=="remaining" and len(files)==1 and not selection,
                            "empty ledger without complete withdrawal")
                    deny("phantom_survivor",lambda:projection(selection,record["totals"]))
                    deny("invented_zero",lambda:projection(selection,[dict(currency="CNY",amount="0.00")]))
                    continue
                for label,amount in (("float",1.0),("excess_precision",original[0]["amount"]+"0"),
                                     ("boolean",True),("zero","0.00"),("missing",None),
                                     ("negative","-0.01"),("nonfinite","NaN"),
                                     ("changed_minor",more(original[0]["amount"]))):
                    rows = deepcopy(original)
                    rows[0]["amount"] = amount
                    deny(label,lambda:projection(selection,rows))
                wrong = deepcopy(original)
                wrong[0]["currency"] = "USD" if wrong[0]["currency"]=="CNY" else "CNY"
                deny("different_currency",lambda:projection(selection,wrong))
                deny("omitted_total",lambda:projection(selection,original[1:]))
                deny("duplicate_total",lambda:projection(selection,original+original[:1]))
            deny("lost_row",lambda:inventory(files,dict(record,rows=record["rows"]-1)))
            deny("extra_row",lambda:inventory(files,dict(record,rows=record["rows"]+1)))
            if folded:
                deny("unfolded",lambda:inventory(files,dict(record,folds=[])))
                bad = deepcopy(record)
                bad["other"].append(list(folded))
                deny("wrong_exclusion",lambda:inventory(files,bad))
            else:
                deny("false_fold",lambda:inventory(files,dict(record,folds=[[[0,2],[1,2]]])))
    return changed


def main():
    cli = ArgumentParser()
    cli.add_argument("--stores",nargs=2)
    cli.add_argument("--record",action="store_true")
    cli.add_argument("--check",action="store_true")
    args = cli.parse_args()
    counts = measure()
    repeat = []
    for name in args.stores or []:
        folder = composition.RUNS/name
        composition.check(folder)
        require(folder not in repeat and binary(measure(folder))==binary(counts),"different application")
        repeat.append(folder)
    refusals = challenges()
    require(refusals["phantom_survivor"]==refusals["invented_zero"]==2
            and refusals["wrong_exclusion"]==18 and refusals["false_fold"]==26
            and refusals["changed_minor"]==86,"missing adverse coverage")
    require(counts["positions"]==44 and counts["folded"]==18 and counts["unknown_unit_rows"]==
            counts["unknown_unit_in_CNY"]==4 and counts["still_unbound_after_first"]==2
            and counts["folds_with_unknown"]==0,"public discrepancy changed")
    result = dict(schema="ft2-payment-unit-audit/1",receipt=PIN,counts=counts,denials=refusals,
                  synthetic_only=True,activation=False,production=False,
                  all_currency_bindings_proven=False,unknown_currency_confirmed=False)
    if args.record:
        require(len(repeat)==2 and not args.check,"two independent application readbacks required")
        guard.record(OUTPUT,result)
    if args.check:
        require(binary(result)==OUTPUT.read_bytes(),"different evidence")
    print(json.dumps(dict(**result,local_rechecks=len(repeat)),sort_keys=True))


if __name__=="__main__":
    main()
