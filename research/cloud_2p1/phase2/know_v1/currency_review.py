"""Post-publication comparison for the independently bound intake exercise."""
from argparse import ArgumentParser
from collections import Counter
import os

from ... import books
from ..engine import require
from ..fresh import binary,digest
from . import currency_inputs, currency_trial, data, guard, unit_evidence

OUTPUT = data.HERE/"currency_metrics.json"


def recover(bodies):
    original = []
    for body in bodies:
        lines = body.decode().splitlines()
        require(tuple(lines[0].split(","))==books.HEADER,"wrong original")
        payments = []
        for row in lines[1:]:
            stamp,owner,peer,flag,amount,balance,unit,serial,_,_,_,event,_,_,memo = row.split(",")
            payments.append(books.Posting(stamp,owner,peer,flag,balance,serial,event,unit,amount,memo))
        require(books.csv(payments)==body,"not a verbatim posting")
        original.append(payments)
    return original


def expected_survivors(reference):
    if reference["decision"]=="pending":
        return 0
    amount, = reference["remaining"].values()
    count,residue = divmod(unit_evidence.minor(amount),unit_evidence.minor(reference["amount"]))
    require(0<count<=2 and residue==0,"invalid independent remainder")
    return count


def assess(bodies,reference,first,cold,end,empty):
    kind = reference["decision"]
    require(kind in {"pending","reciprocal","mixed"} and empty==dict(status=first["status"],empty=True),
            "wrong final state")
    if kind=="pending":
        member,row = reference["coordinate"]
        require(first==dict(status="pending",case=first["case"],findings=[
                dict(member=member,row=row,column=7,reason=reference["reason"])])
                and cold==end==empty,"incorrect pending evidence")
        return dict(withheld_before_import=1)
    positive = kind=="reciprocal"
    require(first["status"]==cold["status"]==end["status"]==("supported" if positive else "withheld")
            and first["extended"] is end["extension"] is positive,"wrong disposition")
    require(end["sources"]==list(map(digest,bodies)) and end["rows"]==reference["rows"]
            and {k:end[k] for k in first["summary"]}==first["summary"],"wrong payment inventory")
    files = recover(bodies)
    live,folded = unit_evidence.inventory(files,end)
    unit_evidence.check_local(first,cold,end,live,folded)
    require(all(v.amount==reference["amount"] and v.currency in ("CNY","USD") for v in live.values()),
            "wrong original amount or currency")
    require(not unit_evidence.projection({p:v for p,v in live.items() if p!=folded},end["totals"])
            and not unit_evidence.projection({p:v for p,v in live.items() if p[0]},end["remaining"]),
            "not confirmed by explicit units")
    require(binary(end["folds"])==binary(reference["folds"]) and
            binary(end.get("other",[]))==binary(reference["other"]),"wrong fold or lost rival")
    for name in ("totals","remaining"):
        expected = [dict(currency=code,amount=amount) for code,amount in sorted(reference[name].items())]
        require(binary(expected)==binary(end[name]),"incorrect currency projection")
    checks = ["cold","stale_withdraw","withdraw","cold_remaining","withdraw_all"]
    if positive:
        checks += ["rollback","stale","rebuild","complete_census"]
    require(end["checks"]==checks and sum(p[0]==1 for p in live)==expected_survivors(reference),
            "missing lifecycle or remaining observation")
    return dict(fully_checked=len(live),correct_folds=int(positive),remaining_after_first=sum(p[0]==1 for p in live),
                correct_mixed_withholds=int(not positive),withdrawn=len(bodies),excluded=len(reference["other"]))


def score():
    public,ledger,doc,packets = currency_trial.eligible()
    answers = currency_inputs.reference(doc["commitment"])
    require(len(packets)==len(answers)==6 and
            Counter(row["decision"] for row in answers)=={"pending":4,"reciprocal":1,"mixed":1},
            "changed population")
    totals = Counter(positions=0,cold_empty=0,errors=0)
    for n,(bodies,answer) in enumerate(zip(packets,answers,strict=True)):
        totals["positions"] += 1
        try:
            observed = assess(bodies,answer,*(ledger[s][n] for s in ("apply","cold","revoked","empty")))
        except (KeyError,IndexError,TypeError,ValueError):
            totals["errors"] += 1
        else:
            totals.update(observed,cold_empty=1)
    survivors = sum(map(expected_survivors,answers))
    complete = totals==dict(positions=6,cold_empty=6,errors=0,withheld_before_import=4,
                            fully_checked=5,correct_folds=1,remaining_after_first=survivors,
                            correct_mixed_withholds=1,withdrawn=4,excluded=1)
    return dict(schema=currency_inputs.VERSION+"/metrics",receipt=digest(binary(public)),counts=totals,
                complete=complete,synthetic_only=True,production=False,activation=False,inference=False)


if __name__=="__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("--record",action="store_true")
    args = parser.parse_args()
    if not args.record:
        guard.committed(OUTPUT)
    result = score()
    if args.record:
        guard.record(OUTPUT,result)
    require(OUTPUT.read_bytes()==binary(result),"score drift")
    print("verified",digest(binary(result)))
    require(result["complete"],"admission safety failed")
