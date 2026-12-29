"""Open compatibility and mutation controls. No financial credit or blind inputs."""
from collections import Counter
import json

from .. import fixtures, freeze
from ..engine import require
from ..fresh import binary, digest
from . import currency_intake as gate
from . import unit_evidence


def edit(bodies,m,n,c,value):
    rows = bodies[m].decode().splitlines()
    fields = rows[n-1].split(",")
    fields[c-1] = value
    rows[n-1] = ",".join(fields)
    new = ("\n".join(rows)+"\n").encode()
    return bodies[:m]+(new,)+bodies[m+1:]


def checks():
    src = unit_evidence.PUBLIC.read_bytes()
    require(digest(src)==unit_evidence.PIN,"changed payment baseline")
    records = json.loads(src)
    groups = freeze.checked()["groups"]
    opened = fixtures.inputs()
    stats = Counter()
    for name,rows in records.items():
        for key,record in rows.items():
            bodies = fixtures.carriers(name,opened[name][key]).bodies
            proof = gate.inspect(bodies)
            require(proof.sources==tuple(record["sources"]) and proof.positions==record["rows"]+len(record["reversed"]),
                    "source coverage")
            held = key in groups[name]["withheld"]
            require(held or proof.status=="eligible_for_intake","supported payment blocked")
            stats.update(positions=1,eligible=int(not proof.issues),previously_supported=int(not held),
                         refused=int(bool(proof.issues)),missing=int(any(x.reason=="missing_unit" for x in proof.issues)))
            for m,body in enumerate(bodies):
                lines = body.decode().splitlines()
                for n in range(2,len(lines)+1):
                    for c,value,reason in (
                        (7,"","missing_unit"),(7," ","unsupported_unit"),(7,"¥","unsupported_unit"),
                        (7,"usd","unsupported_unit"),(7,"USD ","unsupported_unit"),(7,"CNY/USD","unsupported_unit"),
                        (5,"-0.01","invalid_amount"),(5,"1.130","invalid_amount"),(5,"1e2","invalid_amount"),
                        (5,"0.00","invalid_amount"),(6,"1.231","invalid_balance"),(4,"","invalid_direction"),
                        (1,"2026-02-29 00:00:00","incomplete_clock"),(1,"2026-02-01","incomplete_clock")):
                        changed = edit(bodies,m,n,c,value)
                        damaged = gate.inspect(changed)
                        require(damaged.status=="withheld" and gate.Finding(m,n,c,reason) in damaged.issues,
                                "wrong unit or position")
                        stats.update(mutated=int(changed!=bodies),unchanged=int(changed==bodies),
                                     last_row=int(n==len(lines) and c==7))
                for c,label in ((5,"币种"),(7,"交易金额"),(7,"结算单位")):
                    result = gate.inspect(edit(bodies,m,1,c,label))
                    require(gate.Finding(m,1,0,"unbound_layout") in result.issues,"wrong heading accepted")
                    stats.update(bad_heading=1)
                for raw,reason in ((body+b"\n","malformed_row"),(body+b"\xff","unsupported_encoding")):
                    result = gate.inspect(bodies[:m]+(raw,)+bodies[m+1:])
                    require(any(v.reason==reason and v.member==m for v in result.issues),"unrecognized input")
                    stats.update(bad_encoding_or_tail=1)
            if len(bodies)==2:
                for damaged,reason in (((bodies[0],),"missing_source"),((bodies[1],)*2,"repeated_source")):
                    result = gate.inspect(damaged)
                    require(any(v.reason==reason for v in result.issues),"changed coverage")
                    stats.update(wrong_set=1)
    require(stats["positions"]==44 and stats["previously_supported"]==18 and stats["missing"]==4
            and stats["mutated"]+stats["unchanged"]==124*14 and stats["last_row"]==86*6 and stats["bad_heading"]==86*3
            and stats["wrong_set"]==84 and stats["bad_encoding_or_tail"]==172,"reduced coverage")
    return stats


def parser_checks():
    """Check the real application parser on every supported original and challenge each binding."""
    from copy import deepcopy
    from io import BytesIO
    from app import table_import
    counts = Counter()
    def rejected(body,plan):
        try:
            gate.reconcile(body,plan)
        except ValueError:
            counts.update(refused=1)
        else:
            raise ValueError("corrupted monetary evidence accepted")

    baseline = json.loads(unit_evidence.PUBLIC.read_bytes())
    opened = fixtures.inputs()
    for group,rows in baseline.items():
        for key,record in rows.items():
            if record["status"]!="supported":
                continue
            bodies = fixtures.carriers(group,opened[group][key]).bodies
            for body in bodies:
                actual = table_import.parse(BytesIO(body),suffix=".csv")
                info = {k:list(actual[k]) for k in ("mapping_evidence","records","rows")}
                info["mode"] = actual["mode"]
                n = gate.reconcile(body,info)
                counts.update(books=1,observations=n)
                for name in ("balance","currency","amount"):
                    for change in ("remove","duplicate","wrong_source","wrong_factor"):
                        test = deepcopy(info)
                        bindings = test["mapping_evidence"]
                        item, = (r for r in bindings if r["field"]==name)
                        if change=="remove":
                            bindings.remove(item)
                        elif change=="duplicate":
                            bindings.append(item)
                        elif change=="wrong_source":
                            item["column_index"] = "4"
                        else:
                            item["unit_factor"] = "10000"
                        rejected(body,test)
                for part,field,value in (
                    ("rows","currency",""),("rows","amount",1.0),("rows","_source_row",0),
                    ("records","source_row",0),("records","disposition","unresolved")):
                    test = deepcopy(info)
                    test[part][-1][field] = value
                    rejected(body,test)
                for part in ("records","rows"):
                    test = deepcopy(info)
                    test[part].pop()
                    rejected(body,test)
                test = deepcopy(info)
                test["records"][-1]["details"]["currency_basis"] = "unknown"
                rejected(body,test)
                counts.update(tail=8)
    require(counts=={"books":36,"observations":52,"refused":720,"tail":288},"incomplete parser controls")
    return counts


def exercise():
    result = dict(profile=gate.PROFILE,source=unit_evidence.PIN,physical=checks(),parser=parser_checks(),
                  synthetic_only=True,activation=False,production=False)
    return result


if __name__=="__main__":
    from argparse import ArgumentParser
    from . import data, guard
    cli = ArgumentParser()
    cli.add_argument("--record",action="store_true")
    args = cli.parse_args()
    target = data.HERE/"currency_controls.json"
    item = exercise()
    if args.record:
        guard.record(target,item)
    if target.exists():
        require(binary(item)==target.read_bytes(),"different open controls")
    print(binary(item).decode(),end="")
