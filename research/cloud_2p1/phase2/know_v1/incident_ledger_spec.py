"""Unenrolled public reducer controls. No measurement, score, grant or application."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace

from ... import books, chronology, examples
from .. import fresh, postings
from ..engine import require
from . import exposure, incident_ledger as audit


def column(rows=examples.A):
    body = ("\n".join(",".join(r) for r in (examples.HEADER,*rows))+"\n").encode()
    sample = fresh.Sample("direction", (body,))
    totals = {"CNY":"1.06"}
    answer = dict(status="supported", column=3, totals=totals,
                  rows=[[i,r[4],r[5],r[2],r[1],r[3]] for i,r in enumerate(rows, 2)])
    proof = dict(sha256=fresh.digest(body), rows=len(rows), totals=dict(totals))
    first = dict(case=1, source=dict(case=1,digest=proof["sha256"]),
                 proof=dict(ids=list(range(len(rows))), totals=dict(totals)))
    return sample, answer, proof, first, {}


def payment(*, gap=False, rival=None):
    other = rival or replace(books.Q, stamp="2026-03-05 10:00:06", serial="SYN-TX-000002",
                             ref="SYN-REF-000002", balance="24.68", currency="" if gap else "CNY")
    files = ((books.P,), (books.Q,other))
    sample = fresh.Sample("issuer", tuple(map(books.csv,files)))
    sources = [dict(case=1, digest=value, upload=i+1) for i,value in enumerate(sample.identity()["digests"])]
    status = "withheld" if gap else "supported"
    rows = {}
    for i,book in enumerate(files):
        for j,item in enumerate(book, 1):
            kept = not i and not gap
            folded = i and j == 1 and not gap
            source = dict(source_available=True, source_id=i+1, source_row=j, sha256=sources[i]["digest"])
            rows[str(i+j)] = dict(sources=[source], amount=item.amount, currency="CNY",
                                  balance=item.balance, raw_self_account=item.owner, trade_no=item.serial,
                                  raw_payer_account=books.P.owner, raw_payee_account=books.P.peer,
                                  mirror_role="kept" if kept else "folded" if folded else None,
                                  mirror_peer_id="2" if kept else "1" if folded else None,
                                  clock=chronology.original(item.stamp))
    remaining = [{"currency":"CNY","amount":"24.68"}]
    totals = [{"currency":"CNY","amount":"37.02" if gap else "24.68"}]
    proof = dict(status=status, sources=sample.identity()["digests"], rows=3, reversed=[],
                 folds=[] if gap else [[[0,2],[1,2]]], totals=totals, remaining=remaining, extension=not gap)
    if not gap:
        proof["other"] = [[1,3]]
    answer = dict(status=status)
    if not gap:
        answer.update(payer=[0,2], receiver=[1,2], rivals=[[1,3]], amount="12.34", totals={"CNY":"24.68"})
    view = dict(count=3, amounts=deepcopy(totals), rows=rows)
    first = dict(case=1, sources=sources, status=status, observed=view, extended=not gap)
    return sample, answer, proof, first, dict(status=status,remaining=deepcopy(remaining))


def window():
    rows = ("2026-06-01 09:00:00,A,甲,B,乙,出,1.00,CNY,50.00,转账",
            "2026-06-02 09:00:00,A,甲,C,丙,进,100.00,CNY,150.00,转账",
            "2026-06-02 09:01:00,A,甲,D,丁,出,100.00,CNY,50.00,转账",
            "2026-06-02 09:02:00,A,甲,E,戊,出,20.00,CNY,30.00,转账")
    body = ("\n".join((exposure.HEADER, *rows))+"\n").encode()
    ids = ("deposit","first","last")
    sample = fresh.Sample("window", (body,), ids, ids)
    targets = [dict(row=4, id="first", peer="D", amount="100.00", bounds=["50.00","100.00"]),
               dict(row=5, id="last", peer="E", amount="20.00", bounds=["0.00","20.00"])]
    answer = dict(status="supported", kind="range", targets=targets, joint=["70.00","100.00"], currency="CNY")
    book = postings.describe(list(postings.statement(body)))
    proof = dict(kind="range", rows=3, joint=["70.00","100.00"], currency="CNY", selected=[],
                 sources=[fresh.digest(body)], manifest_sha256=sample.identity()["manifest_sha256"],
                 postings=book, original_limit=None)
    first = dict(case=1, source=dict(case=1,digest=fresh.digest(body)), postings=deepcopy(book))
    return sample, answer, proof, first, {}


def verify():
    counts = Counter()
    def reject(fn, args):
        try:
            fn(*args)
        except ValueError:
            counts[fn.__name__] += 1
        else:
            raise AssertionError("changed physical evidence admitted")

    def vary(fn, setup, changes):
        for path, value in changes:
            args = deepcopy(setup())
            parent = args
            for name in path[:-1]:
                parent = parent[name]
            parent[path[-1]] = value
            reject(fn,args)

    for values in (examples.A, examples.A[::-1]):
        require(audit.direction(*column(values))["imported_rows"] == 3, "direction control")
    require(audit.totals([("CNY","0.01"), ("USD","0.01"), ("CNY","9007199254740993.10")])
            == {"CNY":"9007199254740993.11", "USD":"0.01"}, "amount precision")
    vary(audit.direction, column, [
        ((1,"column"),4), ((1,"column"),True), ((1,"rows",2,5),"9007199254740994.01"),
        ((1,"rows",0,3),"借"), ((1,"rows",1,0),2), ((1,"totals","CNY"),"1.05"),
        ((2,"rows"),2), ((3,"source","case"),2), ((3,"proof","ids"),[1,1,2])])
    reject(audit.direction,column((examples.A[1],examples.A[0],examples.A[2])))
    for i,value in ((0,examples.A[1][0]),(2,"借"),(3,"9.00"),(5,""),(6,"9.01")):
        last = list(examples.A[-1])
        last[i] = value
        reject(audit.direction,column((*examples.A[:-1],tuple(last))))
    require(audit.issuer(*payment())["retained"] == 2, "payment control")
    native = payment()
    pair, result, proof, first, cold = native
    books2 = (pair.bodies[0], books.csv((books.Q,)))
    pair = fresh.Sample("issuer", books2)
    proof.update(extension=False, sources=pair.identity()["digests"], rows=2, other=[])
    first["extended"] = False
    result["rivals"] = []
    result["totals"]["CNY"] = "12.34"
    first["sources"][1]["digest"] = proof["sources"][1]
    view = first["observed"]
    view["count"] = 2
    view["rows"].pop("3")
    view["rows"]["2"]["sources"][0]["sha256"] = proof["sources"][1]
    for money in (proof["totals"], proof["remaining"], cold["remaining"], view["amounts"]):
        money[0]["amount"] = "12.34"
    control = pair,result,proof,first,cold
    require(audit.issuer(*control)["retained"] == 1, "native reciprocal control")
    bad = deepcopy(control)
    bad[2]["extension"] = bad[3]["extended"] = True
    reject(audit.issuer,bad)
    for value in ("", "SYN-REF-000002"):
        live = {(0,2):books.P, (1,2):replace(books.Q,ref=value)}
        reject(audit.folded_readback,(live,(1,2),result,proof))
    unknown = audit.issuer(*payment(gap=True))
    require(unknown["missing_units"] == unknown["unexplained_cny_positions"] ==
            unknown["still_unbound_after_first"] == 1 and not unknown["folded"], "unreported discrepancy")
    vary(audit.issuer, payment, [
        ((1,"payer"),[0,3]), ((1,"receiver"),[1,3]), ((1,"rivals"),[]), ((1,"amount"),"12.35"),
        ((2,"rows"),2), ((2,"other"),[]), ((2,"folds",0,1),[1,3]), ((2,"remaining",0,"amount"),"0.00"),
        ((3,"observed","rows","3","currency"),"USD"), ((3,"observed","rows","1","clock","seconds"),False),
        ((3,"observed","rows","2","mirror_peer_id"),None), ((3,"sources",0,"case"),2),
        ((3,"observed","rows","3","sources",0,"source_row"),1), ((3,"extended"),False),
        ((4,"remaining",0,"amount"),"24.67")])
    for field,value in (("stamp",books.Q.stamp), ("serial",books.Q.serial), ("currency","USD"),
                        ("balance","24.67"), ("amount","12.35"), ("ref",books.Q.ref)):
        other = replace(books.Q,stamp="2026-03-05 10:00:06",serial="SYN-TX-000002",
                        ref="SYN-REF-000002",balance="24.68")
        reject(audit.issuer,payment(rival=replace(other, **{field:value})))
    ranges = audit.window(*window())
    require(ranges["equal_not_forced"] == ranges["with_prior"] == 1
            and ranges["targets"] == 2 and ranges["subsets"] == 3, "missing funding alternative")
    vary(audit.window, window, [
        ((1,"targets",0,"bounds"),["100.00","100.00"]), ((1,"targets",1,"peer"),"D"),
        ((1,"targets",1,"row"),4), ((1,"targets",1,"id"),"first"), ((1,"targets",1,"amount"),"19.99"),
        ((1,"targets"),[]), ((2,"currency"),"USD"), ((2,"original_limit"),"manifest"),
        ((2,"joint"),["50.00","120.00"]), ((2,"selected"),["first"]), ((2,"rows"),2),
        ((2,"manifest_sha256"),"f"*64), ((3,"case"),2), ((3,"postings","physical_rows"),3)])
    require(counts == {"direction":15,"issuer":22,"folded_readback":2,"window":14}, "denominators")
    return sum(counts.values())


if __name__ == "__main__":
    print("RESULT",verify())
