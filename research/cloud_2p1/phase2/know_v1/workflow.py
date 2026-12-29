"""New application per split and a new interpreter for each cold phase."""
from argparse import ArgumentParser
import json
import os
import subprocess
import sys

from .. import candidate, compare, composition, fresh, last_reopen, settlement
from ..engine import require
from . import data

ORDER = ("apply", "cold", "revoked", "empty")


def plan(folder):
    composition.check(folder)
    design = fresh.read(folder/"reuse.json")
    records = data.packets(design["split"])
    require(design["inputs"] == fresh.digest(fresh.binary(records)), "different edition")
    return design, records


def enroll(folder, split, catalog=None):
    composition.check(folder)
    require((split == "unseen") == bool(catalog), "wrong authority")
    records = data.packets(split)
    fresh.save(folder/"reuse.json", dict(split=split, inputs=fresh.digest(fresh.binary(records)), catalog=catalog))


def previous(folder, stage, entries):
    saved = fresh.read(folder/(stage+".complete"))
    require(saved.keys() == entries.keys(), "incomplete phase")
    values = {}
    for key, expected in saved.items():
        item = fresh.read(folder/f"{stage}-{key}.json")
        require(fresh.digest(fresh.binary(item)) == expected, "altered private observation")
        values[key] = item
    return values


def exercise(folder, stage):
    design, records = plan(folder)
    split = design["split"]
    registry = None
    if split == "unseen":
        from .registry import Catalog
        registry = Catalog.open(design["catalog"])
    if stage != "apply":
        previous(folder, ORDER[ORDER.index(stage)-1], records)
        first = previous(folder, "apply", records)
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    complete = {}
    with candidate.session(folder) as app:
        from app import db
        from . import business, origin
        from .. import intake
        origin.initialize()
        compare.authorization()
        if stage == "empty":
            for table in last_reopen.CLEARED:
                require(not db.q_raw(f"select 1 from {table} limit 1"), "last reopen not empty")
            for table in ("import_source_operations","evidence_sources"):
                require(not db.q_raw(f"select 1 from {table} where active limit 1"), "active source")
            require(len(db.q_raw("select 1 from cloud2_v1_origin")) == len(records), "unbound case evidence")
        for key, packet in records.items():
            target = folder/f"{stage}-{key}.json"
            print("start", stage, split, packet["kind"], flush=True)
            if stage == "apply":
                case = origin.Case.stage(app, split, key)
                result = business.application(app, case, registry)
            elif stage == "empty":
                case = origin.Case(**first[key]["case"])
                require(case.original() == packet, "cold source history")
                empty = intake.checked(app.client.get("/api/graph", params={"case_id":case.number}))
                require(not empty["tracked_ids"] and not empty["trace_pending"], "visible invalid route")
                history = db.q_raw("select source_id,batch_id from import_source_operations where case_id=?",
                                   [case.number])
                expected = business.sources(first[key]["audit"]) if "audit" in first[key] else ()
                require(sorted((e["source_id"],str(e["batch_id"])) for e in history) ==
                        sorted((s.upload,s.batch) for s in expected), "ghost payment or missing history")
                result = dict(inactive=len(expected), retained=len(packet["documents"]), empty=True)
            else:
                result = business.restart(app, first[key], stage, registry)
            compare.authorization()
            complete[key] = fresh.save(target, result)
            print("done", stage, split, packet["kind"], flush=True)
    fresh.save(folder/(stage+".complete"), complete)


def observe(folder):
    from . import interchange
    design, records = plan(folder)
    groups = {s:previous(folder,s,records) for s in ORDER}
    out = {}
    for key, packet in records.items():
        apply, cold, final, after = [groups[s][key] for s in ORDER]
        answer = apply["answer"]
        require(apply["packet"] == fresh.digest(fresh.binary(packet)) and
                answer["status"] == cold["status"] == final["status"] and after["empty"], "changed result")
        result = dict(kind=packet["kind"], source=apply["packet"], answer=answer, final=after,
                      authority=apply["authority"], baseline="unrecognized_layout",
                      raw_layout_regions=0, original_rechecked=True)
        if "reason" in apply:
            require(after["inactive"] == 0 and answer == {"status":"withheld"}, "withhold wrote a payment")
            result.update(reason=apply["reason"], checks=["no_write","cold_withheld","cold_empty"])
        else:
            proof = interchange.investigate(packet)
            require(apply["binding"] == proof.binding and apply["coverage"] == json.loads(proof.ledger),
                    "wrong source or projected posting")
            lifecycle = dict(answer=answer, receipt=final, checks=final["checks"]+[settlement.LAST])
            settlement.check(proof.sample, lifecycle)
            result.update(lifecycle, binding=proof.binding, coverage=apply["coverage"], cells=apply["cells"])
            result["checks"].extend(["case_scope","physical_original","approval_epoch","revision_moved",
                                     "projected_positions","cold_raw","idempotence","cold_idempotence"])
        out[key] = result
    return dict(split=design["split"], inputs=design["inputs"], positions=out)


def run(folder, *, begin="apply"):
    print("application", folder.name, flush=True)
    for stage in ORDER[ORDER.index(begin):]:
        require(not (folder/(stage+".complete")).exists(), "already complete")
        require(not list(folder.glob(stage+"-*.json")), "preserve partial stage for separate recovery")
        subprocess.run([sys.executable,"-B","-u","-m",__spec__.name,"--worker",folder.name,stage], check=True)
    results = observe(folder)
    print("observations", fresh.save(folder/"observations.json",results), flush=True)


def main():
    parser = ArgumentParser()
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--open", choices=("discovery","validation"))
    selection.add_argument("--worker", nargs=2)
    selection.add_argument("--continue-open", nargs=2)
    args = parser.parse_args()
    os.umask(0o077)
    if args.worker:
        basename, stage = args.worker
        require(stage in ORDER, "unknown stage")
        return exercise(composition.RUNS/basename, stage)
    if args.continue_open:
        basename, stage = args.continue_open
        folder = composition.RUNS/basename
        require(plan(folder)[0]["split"] in ("discovery","validation") and stage in ORDER[1:], "open stage only")
        return run(folder, begin=stage)
    folder = composition.create()
    enroll(folder, args.open)
    run(folder)


if __name__ == "__main__":
    main()
