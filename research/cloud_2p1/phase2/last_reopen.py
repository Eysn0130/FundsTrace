"""Final clean-process check after *all* withdrawals, including the surviving rival books."""
import json
from pathlib import Path
import sys

from . import composition, fresh, intake
from .engine import require

CLEARED = ("flows", "flow_sources", "mirror_pairs", "mirror_decisions", "trace_requests", "tracked_flows",
           "trace_pending", "trace_judgments")


def population(folder):
    composition.check(folder)
    cohort = (folder / "cohort.json").exists()
    require(cohort != (folder / "campaign.json").exists(), "one completed campaign required")
    if cohort:
        mode = fresh.POLICY[fresh.read(folder / "cohort.json")["kind"]]
    else:
        mode = json.loads((folder / "campaign.json").read_bytes())["module"]
        require((folder / "verified.json").is_file(), "campaign not verified")
    keys = None
    originals = {}
    for stage in ("apply","cold","revoked"):
        names = {f.name[len(stage)+1:-5]: f for f in folder.glob(stage+"-*.json")}
        if keys is None:
            keys = set(names)
        require(names and set(names) == keys, "incomplete stage")
        ready = json.loads((folder / (stage+".complete")).read_bytes())
        if cohort:
            require(ready == {k:fresh.digest(p.read_bytes()) for k,p in names.items()}, "changed record")
        else:
            require(ready == {"module":mode}, "different application module")
        if stage == "apply":
            originals = {k:(fresh.read(p)["audit"] if cohort else json.loads(p.read_bytes()))
                         for k,p in names.items()}
    cases = set()
    sources = set()
    for entry in originals.values():
        if "case" not in entry:
            require(entry["status"] == "withheld" and entry["reason"] == "unrepresentable_manifest",
                    "missing case")
            continue
        case = intake.case_id(entry["case"])
        require(case not in cases, "reused case")
        cases.add(case)
        items = [entry["source"]] if "source" in entry else entry.get("sources", [])
        for item in items:
            if type(item) is dict:
                source = intake.Source(**item)
                key = (case,source.upload,source.batch)
                require(source.case == case and key not in sources, "reused source")
                sources.add(key)
    return mode, len(originals), cases, sources


def inspect(folder):
    mode, count, cases, sources = population(folder)
    with composition.application(folder,policy=mode) as client:
        from app import db
        from . import scopes, issuer, routes, ordinary
        for table in CLEARED:
            require(not db.q_raw(f"select 1 from {table} limit 1"), "not empty: "+table)
        for table in ("import_source_operations","evidence_sources"):
            require(not db.q_raw(f"select 1 from {table} where active limit 1"), "active source: "+table)
        rows = db.q_raw("select case_id,source_id,batch_id from import_source_operations")
        require(len(rows) == len(sources) and
                {(r["case_id"],r["source_id"],str(r["batch_id"])) for r in rows} == sources, "history differs")
        for case in sorted(cases):
            for policy in (issuer.POLICY,routes.POLICY,ordinary.POLICY):
                require(scopes.get(case,policy) is None, "live grant")
            graph = intake.checked(client.get("/api/graph",params={"case_id":case}))
            require(not graph["tracked_ids"] and not graph["trace_pending"], "visible route after withdrawal")
    require(population(folder) == (mode,count,cases,sources), "checkpoint drift")
    return dict(module=mode, positions=count, cases=len(cases), withdrawn=len(sources),
                inactive_grants=True, empty_graphs=len(cases), empty_tables=list(CLEARED))


def saved(folder):
    record = fresh.read(folder/"withdrawn.complete")
    mode, count, cases, sources = population(folder)
    require(record == {"module":mode, "positions":count, "cases":len(cases), "withdrawn":len(sources),
                       "inactive_grants":True, "empty_graphs":len(cases), "empty_tables":list(CLEARED)},
            "unverified final cold start")
    return record


if __name__ == "__main__":
    sys.path.insert(0,str(Path.cwd()/"tests"))
    name, = sys.argv[1:]
    home = composition.RUNS/name
    print("last cold start",home.name,flush=True)
    result = inspect(home)
    if not (home/"withdrawn.complete").exists():
        fresh.save(home/"withdrawn.complete",result)
    require(saved(home) == result, "final reopen changed")
    print(json.dumps(result,sort_keys=True),flush=True)
