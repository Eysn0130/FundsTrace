"""Rehearse the new private projection on different public synthetic inputs.

Three original registrations, one per domain. No request or answer may enter a
model, no controller, no grant to write decisions. Rehearsal has a distinct mode.
"""
from argparse import ArgumentParser
import json
import os

from .. import fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, guard, native_author, native_box as box, readiness

SEED="public-source-retirement-probe-v1"
OUTPUT=data.HERE/"native_practice.json"
STEPS=("measure","withdraw","empty")


def public():
    tables,_=native_author.generate(SEED)
    by_domain={}
    for k in sorted(tables):
        src=tables[k]
        by_domain.setdefault(src["kind"],src)
    return dict(kind="rehearsal",mode="rehearsal",order=sorted(by_domain),questions=by_domain)


def inspect(root):
    group=public()
    require(fresh.read(root/"questions.json")==group,"different rehearsal")
    samples=readiness.samples(group["questions"])
    inventory=digest(binary(box.identities()))
    for stage in STEPS:
        start=fresh.read(root/(stage+"-start.json"))
        exit_record=fresh.read(root/(stage+"-exit.json"))
        require(start["stage"]==stage and start["mode"]=="rehearsal" and start["mount"]==inventory and
                start["cases"]==digest(binary(group)) and exit_record["exit"]==0 and
                exit_record["log"]==digest((root/(stage+".log")).read_bytes()) and
                all(exit_record[k]==v for k,v in start.items()),"invalid startup or exit")
    home=root/"result"
    summary=fresh.read(home/"complete.json")
    require(summary["cohort"]==summary["mode"]=="rehearsal" and
            set(summary["completed"])==set(fresh.POLICY)==set(samples),"incomplete observation")
    require(not any(home.glob("*-single.json")) and not any(home.glob("*-two.json"))
            and not (home/"rust_trace").exists(),"measurement during rehearsal")
    events=list(map(json.loads,(home/"timeline").read_bytes().splitlines()))
    require(events and events[0]["event"]=="verified" and events[-1]["event"]=="measured"
            and not any(e["event"] in {"send","arm","lease","start","ready","cli_start","tool_start"}
                        for e in events),"unexpected dispatch")
    retired=fresh.read(home/"withdraw.json")
    cold=fresh.read(home/"empty.json")
    require(set(retired)==set(cold)==set(samples),"incomplete retirement")
    results={}
    for key,sample in samples.items():
        item=fresh.read(home/(key+"-case.json"))
        require(item["sources"]==sample.identity() and
                digest(binary(item))==summary["completed"][key],"changed original")
        receipt=dict(empty=True,retired=0 if key=="direction" else len(sample.bodies),reopened=False,
                     publication=item["admission"]=="open",preview=key=="direction")
        require(retired[key]==receipt and cold[key]==dict(receipt,reopened=True),"cold retirement mismatch")
        results[key]=dict(source=sample.identity(),admission=item["admission"],
                          request_sha256=item.get("packet",{}).get("request_sha256"),**cold[key])
    require(sum(v["publication"] for v in results.values())>=1,"missing review publication")
    return dict(seed=SEED,domains=results,projection=inventory,inference=False,adoptions=0,controller=False,
                synthetic_only=True,production=False,activation=False)


def main():
    os.umask(0o077)
    cli=ArgumentParser()
    action=cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--exercise")
    action.add_argument("--resume")
    action.add_argument("--record")
    action.add_argument("--check")
    args=cli.parse_args()
    if args.exercise:
        root=box.create(args.exercise)
        fresh.save(root/"questions.json",public())
    else:
        root=box.scratch(args.resume or args.record or args.check)
    if args.exercise or args.resume:
        for stage in STEPS:
            proof=root/(stage+"-exit.json")
            if not proof.exists():
                box.execute(root,stage,"rehearsal")
            require(fresh.read(proof)["exit"]==0,"failed stage retained")
    report=inspect(root)
    if args.record:
        guard.record(OUTPUT,report)
    if OUTPUT.exists():
        require(OUTPUT.read_bytes()==binary(report),"readback drift")
    print("rehearsal",digest(binary(report)))


if __name__=="__main__":
    main()
