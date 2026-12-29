"""Privacy-preserving readback of the separate open six-case application exercise."""
from argparse import ArgumentParser
from collections import Counter
import json

from .. import composition, fresh
from ..engine import require
from ..fresh import digest,binary
from . import data,guard,raw_assess,raw_integrity,raw_replay

OUTPUT=data.HERE/"raw_summary.json"


def summary(ledger):
    samples,labels=raw_assess.public()
    visits=raw_integrity.census(samples,ledger)
    public=raw_assess.score(samples,labels,ledger)
    envelope=dict(observations=ledger,report=public)
    checks=json.loads(raw_integrity.OUTPUT.read_bytes())
    require(checks["report"]==digest(binary(envelope)) and
            checks["source"]==digest(binary(ledger)) and len(visits)==checks["physical_records"]==6,
            "changed development evidence")
    domains=public["counts"]
    exercises={kind:Counter() for kind in domains}
    for ref,sample in samples.items():
        row=ledger["positions"][ref]
        exercises[sample.kind].update(row["checks"])
        operations=int(row["adopted"]) if sample.kind=="direction" else len(sample.bodies)
        require(row["model"] is False and type(row["retired"]) is int and row["retired"]==operations
                and visits[ref]==public["checked"][ref]["measurement"],"wrong source count")
    return dict(counts=domains,complete=public["complete"],checks=exercises,source=checks["source"],
                mutations=digest(raw_integrity.OUTPUT.read_bytes()),protocol=ledger["version"],
                inputs="public-development-probe",production=False,activation=False,synthetic_only=True,
                inference=False,independent_holdout=False)


def verify(item):
    require(item["independent_holdout"] is False and item["inference"] is False and
            item["activation"] is False and item["production"] is False and
            item["synthetic_only"] is True and item["protocol"]=="raw-books/1" and item["complete"] is True
            and item["mutations"]==digest(raw_integrity.OUTPUT.read_bytes()),"unverified exercise")
    require(set(item["counts"])==set(item["checks"])==set(fresh.POLICY),"missing domain")
    for kind,r in item["counts"].items():
        hits=r["correct_autonomous"]
        total=r["positions"]
        require(set(r)==set(raw_assess.GOALS) and all(type(x) is int and x>=0 for x in r.values())
                and total==2 and hits==r["supported"]==r["correctly_withheld"]==r["unknown"]==1 and
                r["source_operations"]==r["withdrawn_sources"] and not r["model_adoptions"] and
                not any(v for k,v in r.items() if k.startswith("wrong_") or
                        k in ("duplicates","omissions","avoidable_abstentions")),"financial mismatch")
        expected=Counter({k:total for k in raw_assess.BASE})
        expected.update({k:hits for k in raw_assess.APPLIED})
        expected.update({k:hits if kind=="direction" else total for k in raw_assess.RETIRED})
        actual=item["checks"][kind]
        require(binary(actual)==binary(expected),"incomplete lifecycle counts")


def main():
    cli=ArgumentParser()
    action=cli.add_mutually_exclusive_group()
    action.add_argument("--record",action="store_true")
    action.add_argument("--application")
    args=cli.parse_args()
    if args.record:
        raw_assess.validate()
        body=summary(json.loads(raw_assess.OPEN.read_bytes())["observations"])
        verify(body)
        guard.record(OUTPUT,body)
    public=json.loads(OUTPUT.read_bytes())
    verify(public)
    require(binary(public)==OUTPUT.read_bytes(),"noncanonical")
    if args.application:
        folder=composition.RUNS/args.application
        composition.check(folder)
        require(fresh.read(folder/"raw-protocol.json")["mode"]=="open","public application only")
        recorded=fresh.read(folder/"observations.json")
        require(binary(raw_replay.entries(folder))==binary(recorded) and
                binary(summary(recorded))==OUTPUT.read_bytes(),"different persistent evidence")
    print("verified",digest(binary(public)),sum(v["registered_rows"] for v in public["counts"].values()))


if __name__=="__main__":
    main()
