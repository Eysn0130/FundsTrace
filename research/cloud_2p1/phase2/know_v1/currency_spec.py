"""Public deterministic input controls. No reserved trial or application result is read here."""
from collections import Counter
from random import Random

from ..engine import Original,evaluate,require
from ..fresh import binary
from . import currency_inputs as author,currency_intake as gate,currency_review as reviewer


def check():
    rng = Random(482761)
    totals = Counter()
    order = set()
    for _ in range(12):
        for treatment in ("complete","payer","payee","tail","cross_currency","unsupported"):
            original,expected = author.render(rng,treatment)
            bodies = tuple(x.encode() for x in original)
            files = reviewer.recover(bodies)
            check = gate.inspect(bodies)
            measured = evaluate("issuer",tuple(Original.upload(b) for b in bodies))
            require(check.positions==sum(map(len,files)),"column coverage")
            if expected["decision"]=="pending":
                member,n = expected["coordinate"]
                require(measured["status"]=="withheld"
                        and check.issues==(gate.Finding(member,n,7,expected["reason"]),),"false intake")
                totals.update(refusals=1)
                continue
            remaining = reviewer.expected_survivors(expected)
            require(remaining==len(files[1]) and not check.issues,"amount or unit drift")
            if treatment=="cross_currency":
                require(measured["status"]=="withheld" and {v.currency for f in files for v in f}=={"CNY","USD"},
                        "currency conflict missed")
                totals.update(mixed=1)
                continue
            require(measured["status"]=="supported","missing complete proof")
            proof = measured["proof"]
            pair = [proof["payer"],proof["receiver"]]
            require([pair]==expected["folds"] and [x["position"] for x in proof["excluded"]]==expected["other"]
                    and proof["amount"]==expected["amount"]
                    and {proof["currency"]:proof["total"]}==expected["totals"],"different independent expectation")
            order.add((pair[0][0],pair[1][1]))
            totals.update(complete=1)
    require(len(order)==4 and totals==dict(complete=12,mixed=12,refusals=48),"coverage")
    return dict(**totals,orderings=len(order),financial_credit=0,synthetic_only=True,production=False,activation=False)


if __name__=="__main__":
    print(binary(check()).decode(),end="")
