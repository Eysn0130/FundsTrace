"""Public regression comparison, plus optional whole-store validation on the originating VM."""
import argparse
import json

from . import composition, fresh, last_reopen, results
from .engine import require
from .freeze import HERE, checked


def local(folder):
    composition.check(folder)
    final = last_reopen.saved(folder)
    mode = final["module"]
    data = json.loads((folder/"verified.json").read_bytes())
    scores = results.validate(mode, data)
    require(sum(summary["positions"] for summary in scores.values()) == final["positions"], "wrong population")
    for group, entries in data.items():
        for key, item in entries.items():
            end = json.loads((folder/f"revoked-{group}-{key}.json").read_bytes())
            require(item == end, "different terminal record")
            for stage in ("apply","cold"):
                piece = json.loads((folder/f"{stage}-{group}-{key}.json").read_bytes())
                require(piece["status"] == item["status"], "changed disposition")
    return mode, data, final


def verified(mode, batch, last):
    details = results.validate(mode, batch)
    groups = checked()["groups"]
    before, correct, priority, expected = (set() for _ in range(4))
    count = 0
    members = set()
    for name, group in batch.items():
        count += details[name]["positions"]
        frozen = groups[name]
        members.update((name,k) for k in frozen["all"])
        before.update((name,k) for k in frozen["baseline"])
        priority.update((name,k) for k in frozen["priority"])
        expected.update((name,k) for k in frozen["all"] if k not in frozen["withheld"])
        correct.update((name,k) for k,v in group.items() if v["status"] == "supported")
    require(priority == expected-before and correct == expected and len(members) == count, "different support")
    unrepresented = {(g,k) for g,k in members if batch[g][k].get("reason")=="unrepresentable_manifest"}
    legacy = json.loads((HERE.parent/"evidence.json").read_bytes())["evidence"]
    manifests = {(name,k) for name, table in (("trace",legacy["routes"]),
                 ("window",legacy["open_readers"]["window"])) for k,item in table.items() if "unrepresented" in item}
    require(len(manifests) == 18 and len([k for g,k in manifests if g == "trace"]) == 2
            and unrepresented == (manifests & members), "carrier coverage")
    require(last["module"] == mode and last["positions"] == count and last["cases"] == last["empty_graphs"]
            == count and last["inactive_grants"] and last["empty_tables"] == list(last_reopen.CLEARED),
            "final withdrawal coverage")
    require(len(before) == sum(d["before"] for d in details.values()), "changed baseline")
    return dict(positions=count, application_cases=last["cases"], external_manifest_conflicts=len(unrepresented),
                previously_complete=len(before),
                supported=len(expected), correct_autonomous=len(correct), new=len(correct-before),
                priorities=len(priority), withheld=len(members-correct), incorrect_adoptions=len(correct-expected),
                supported_omissions=len(expected-correct))


def report(closures):
    summary = {}
    hashes = {}
    for mode in results.PARTS:
        raw = (HERE/(mode+".json")).read_bytes()
        summary[mode] = verified(mode, json.loads(raw), closures[mode])
        hashes[mode] = fresh.digest(raw)
    summary["total"] = {k:sum(s[k] for s in summary.values()) for k in summary["columns"]}
    require(summary["total"]["positions"] == 127 and summary["total"]["priorities"] == 33, "truncated controls")
    return dict(original=checked()["sha256"], dispositions=summary, receipts_sha256=hashes,
                final_reopen=closures, units="whole column, payment group, allocation window")


def main():
    ap = argparse.ArgumentParser()
    opt = ap.add_mutually_exclusive_group()
    opt.add_argument("--store", help="check one fresh campaign against its public receipt")
    opt.add_argument("--assemble", nargs=3, metavar=("COLUMNS","ISSUER","ROUTES"))
    args = ap.parse_args()
    if args.store:
        mode,batch,last = local(composition.RUNS/args.store)
        require(batch == json.loads((HERE/(mode+".json")).read_bytes()), "different regression receipt")
        print(json.dumps(verified(mode,batch,last), sort_keys=True))
    elif args.assemble:
        closures = {}
        for mode, name in zip(results.PARTS,args.assemble,strict=True):
            actual,batch,last = local(composition.RUNS/name)
            require(actual == mode and batch == json.loads((HERE/(mode+".json")).read_bytes()),
                    "unmatched result")
            closures[mode] = last
        print(json.dumps(report(closures), sort_keys=True, indent=2))
    else:
        item = json.loads((HERE/"regression.json").read_bytes())
        require(report(item["final_reopen"]) == item, "changed regression summary")
        print(json.dumps(item["dispositions"], sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
