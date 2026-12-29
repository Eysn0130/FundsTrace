"""Rules-first business comparison in independent disposable application stores.

In this revision the same-payment and trace model paths are closed. The
calibration registry has no unit permitting an automatic model write. Model
observations have no financial authority. The live measurement is bound by
source digest at each phase. Each arm must independently pass the product
lifecycle. No outcome is inferred from a response or a local journal.
"""
from argparse import ArgumentParser
import importlib
from pathlib import Path
import subprocess
import sys

from . import fresh, last_reopen
from .composition import RUNS, application, check, create
from .engine import require

STAGES = ("apply", "cold", "revoked")


def development(kind):
    from .fixtures import carriers, challenges, holdout
    factory = {"issuer": challenges.issuer_deck, "direction": holdout.decks, "window": challenges.window_deck}[kind]
    tasks, truth = factory(seed=771553)
    rows = list(tasks.items())
    positive = next((k,s) for k,s in rows if truth[k] and (kind != "window" or s.opening > 0))
    if kind != "window":
        negative = next((k,s) for k,s in rows if not truth[k])
    else:
        from dataclasses import replace
        sample = positive[1]
        revised = replace(sample.rows[-1], post=sample.rows[-1].post+1)
        negative = ("conflict", replace(sample, rows=(*sample.rows[:-1], revised)))
    result = {}
    for key, item in (positive, negative):
        files = carriers(kind, item)
        result[key] = fresh.Sample(files.kind, files.bodies, files.ids, files.manifest)
    return result


def prefix(name, kind):
    if name == "pilot":
        return development(kind)
    samples = fresh.verify(fresh.folder(name))
    return {k:v for k,v in samples.items() if v.kind == kind}


def authorization():
    from app.services.decisions import calibration, card_queue, pair_group, trace_route
    require(not calibration.ENTRIES and not card_queue.PAIR_MODEL_PATH
            and not pair_group.MODEL_PATH and not trace_route.MODEL_PATH, "admission policy changed")
    return "no_model_write_authority"


def registered(trial, key, sample, arm):
    """Validate the live comparator without replaying any model response into another case."""
    if arm == "rules":
        return None
    from .seal import arm_reference, check_model
    loc = fresh.folder(trial)
    record = fresh.read(loc / f"native-{key}.json")
    require(record == fresh.read(loc / "observed.json")[key], "different measurement")
    check_model(record, sample)
    return arm_reference(record, arm)


def worker(folder, stage):
    check(folder)
    sys.path.insert(0, str(Path.cwd() / "tests"))
    plan = fresh.read(folder / "cohort.json")
    kind, arm = plan["kind"], plan["arm"]
    module = fresh.POLICY[kind]
    require(stage in STAGES and arm in fresh.ARMS, "invalid run")
    with application(folder, policy=module) as client:
        from .readback import normalize
        exercise = importlib.import_module("." + module + "_audit", __package__)
        tasks = prefix(plan["trial"], kind)
        permission = authorization()
        records = {}
        for key, sample in tasks.items():
            locator = registered(plan["trial"], key, sample, arm)
            path = folder / f"{stage}-{key}.json"
            if path.exists():
                complete = fresh.read(path)
                require(complete["sources"] == sample.identity() and complete["measurement"] == locator
                        and complete["stage"] == stage,
                        "changed completed record")
                records[key] = fresh.digest(fresh.binary(complete))
                continue
            print("start", stage, arm, kind, key, flush=True)
            if stage == "apply":
                # The domain reader rechecks admission, attempts a real rollback,
                # adopts only supported rules and queries the application itself.
                result = exercise.apply(client, sample)
                answer = normalize(client, result, sample)
            else:
                warm = fresh.read(folder / f"apply-{key}.json")
                prior = warm["audit"]
                if stage == "cold":
                    answer = normalize(client, prior, sample)
                    require(answer == warm["answer"], "cold answer changed")
                    result = exercise.cold(client, sample, prior)
                else:
                    cold = fresh.read(folder / f"cold-{key}.json")
                    answer = cold["answer"]
                    require(cold["stage"] == "cold" and warm["answer"] == answer, "not a cold answer")
                    # A second fresh interpreter checks the effects of the withdrawal.
                    result = exercise.revoked(client, sample, prior)
            require(result["status"] == answer["status"] and authorization() == permission, "different admission")
            entry = dict(sources=sample.identity(), stage=stage, answer=answer, audit=result, authority=permission,
                         measurement=locator)
            records[key] = fresh.save(path, entry)
            print("done", stage, arm, kind, key, flush=True)
    fresh.save(folder / (stage + ".complete"), records)


def completed(folder):
    check(folder)
    plan = fresh.read(folder / "cohort.json")
    tasks = prefix(plan["trial"], plan["kind"])
    after = last_reopen.saved(folder)
    require(after["positions"] == after["cases"] == len(tasks), "missing final read")
    results = {}
    for stage in STAGES:
        checked = fresh.read(folder / (stage + ".complete"))
        require(set(checked) == set(tasks), "stage with missing cases")
        for key, sample in tasks.items():
            item = fresh.read(folder / f"{stage}-{key}.json")
            require(fresh.digest(fresh.binary(item)) == checked[key] and item["stage"] == stage
                    and item["sources"] == sample.identity(), "changed observation")
            locator = registered(plan["trial"],key,sample,plan["arm"])
            require(item.get("measurement") == locator and ("measurement" in item or plan["trial"]=="pilot"),
                    "different arm measurement")
            data = dict(sources=item["sources"], answer=item["answer"], authority=item["authority"],
                        measurement=locator)
            require(results.setdefault(key, data) == data, "inconsistent lifecycles")
            if stage == "revoked":
                from . import settlement
                data["receipt"] = item["audit"]
                data["checks"] = [*item["audit"].get("checks", []), settlement.LAST]
                settlement.check(sample, data)
                results[key] = data
    return results


def campaign(name, kind, arm):
    plan = dict(trial=name, kind=kind, arm=arm)
    path = fresh.folder(name) / f"store-{arm}-{kind}.json" if name != "pilot" else None
    if path and path.exists():
        folder = RUNS / fresh.read(path)["name"]
        check(folder)
        require(fresh.read(folder / "cohort.json") == plan, "different campaign")
    else:
        folder = create()
        fresh.save(folder / "cohort.json", plan)
        if path:
            fresh.save(path, dict(name=folder.name))
    print("store", arm, kind, folder.name, flush=True)
    for stage in STAGES:
        if (folder / (stage + ".complete")).exists():
            continue
        subprocess.run([sys.executable, "-B", "-u", "-m", __spec__.name, "--worker", folder.name, stage],
                       check=True)
    if not (folder / "withdrawn.complete").exists():
        subprocess.run([sys.executable, "-B", "-u", "-m", last_reopen.__name__, folder.name], check=True)
    return completed(folder)


def run(name, arm):
    home = fresh.folder(name)
    samples = fresh.verify(home)
    target = home / f"business-{arm}.json"
    require(not target.exists(), "already completed")
    results = {}
    for kind in fresh.POLICY:
        records = campaign(name, kind, arm)
        require(not results.keys() & records.keys(), "repeated subject")
        results.update(records)
    require(set(samples) == set(results) and fresh.verify(home) == samples, "incomplete arm")
    print("business", arm, fresh.save(target, results), flush=True)


def main():
    parser = ArgumentParser()
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--initialize", action="store_true")
    option.add_argument("--trial")
    option.add_argument("--pilot", nargs="+", choices=fresh.POLICY)
    option.add_argument("--worker", nargs=2)
    parser.add_argument("--arm", choices=fresh.ARMS, default="rules")
    args = parser.parse_args()
    sys.path.insert(0, str(Path.cwd() / "tests"))
    if args.initialize:
        print(fresh.create().name, flush=True)
    elif args.worker:
        worker(RUNS / args.worker[0], args.worker[1])
    elif args.pilot:
        require(args.arm == "rules", "pilot has no measured comparison")
        for kind in args.pilot:
            rows = campaign("pilot", kind, args.arm)
            require(sorted(v["answer"]["status"] for v in rows.values()) == ["supported", "withheld"], "pilot")
            print("pilot", kind, len(rows), flush=True)
    else:
        run(args.trial, args.arm)


if __name__ == "__main__":
    main()
