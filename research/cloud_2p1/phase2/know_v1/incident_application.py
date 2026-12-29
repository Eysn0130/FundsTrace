"""Supplement only untouched windows. No proposal, truth or registration override."""
from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import compare, composition, fresh, last_reopen, seal, settlement
from ..engine import require
from ..fresh import binary, digest, read, save
from . import guard, incident_boundary as boundary, incident_reader as reader
from .incident_boundary import ARMS, BASE, STAGES


def authority():
    require(compare.authorization() == reader.NO_AUTHORITY, "changed admission")


def enrolled(arm):
    boundary.private()
    require(arm in ARMS, "unregistered arm")
    entry = read(BASE/(arm+".json"))
    folder = composition.RUNS/entry["folder"]
    composition.check(folder)
    plan = read(folder/"cohort.json")
    require(entry == dict(folder=folder.name, binding=digest(binary(plan))) and plan["arm"] == arm
            and plan["build"] == boundary.build() and plan["kind"] == "window"
            and plan["schema"] == boundary.VERSION, "unexpected continuation")
    boundary.published(plan["revision"])
    return folder, plan


def provenance(home, arm, samples, verdicts):
    folder, plan = enrolled(arm)
    good, expected = boundary.arm_binding(home, arm, samples, verdicts, plan["revision"])
    require(binary(plan) == binary(expected), "changed registration")
    boundary.distinct([folder, *(composition.RUNS/f for f in plan["prior"]["original"].values())])
    return good, folder


def header(stage, sample, model, arm, status):
    require(arm in ARMS and stage in compare.STAGES and sample.kind == "window"
            and status in (reader.ORIGINAL, reader.FAILURE), "outside application protocol")
    locator = seal.arm_reference(model, arm)
    require(sample.identity() == model["sources"] and (status != reader.FAILURE or arm != "two"
            or locator["status"] == "transport_failed"), "undocumented model authority")
    return dict(stage=stage, sources=sample.identity(), authority=reader.NO_AUTHORITY, measurement=locator,
                original_guard=status, schema=boundary.VERSION)


def checked(item, expected):
    require(set(item) == set(expected) | {"answer", "audit"}
            and binary({k:item[k] for k in expected}) == binary(expected)
            and item["answer"]["status"] == item["audit"]["status"]
            and item["answer"]["status"] in ("supported", "withheld"), "different application receipt")
    return item


def receipt(folder, key, stage, sample, packet, arm, status):
    item = read(folder/f"{stage}-{key}.json")
    require(read(folder/(stage+".complete"))[key] == digest(binary(item)), "partial or changed lifecycle")
    return checked(item, header(stage, sample, packet, arm, status))


def start(folder, stage):
    return dict(stage=stage, cohort=boundary.file_id(folder/"cohort.json"), prior=boundary.stages(folder, stage))


def worker(arm, stage):
    require(stage in compare.STAGES, "unknown financial stage")
    folder, plan = enrolled(arm)
    home = fresh.folder(plan["trial"])
    require(read(folder/(stage+".started")) == start(folder, stage)
            and not list(folder.glob(stage+"-*.json")) and not (folder/(stage+".complete")).exists(),
            "already attempted stage")
    save(folder/(stage+".entered"), start(folder, stage))
    with composition.application(folder, policy="routes") as client:
        from .. import routes_audit
        from ..readback import normalize
        samples, observed, verdicts = reader.archive(home)
        _, expected = provenance(home, arm, samples, verdicts)
        require(folder == expected, "wrong application")
        authority()
        records = {}
        for key, sample in samples.items():
            if sample.kind != "window":
                continue
            packet, status = observed[key], verdicts[key]
            binding = header(stage, sample, packet, arm, status)
            if stage == "apply":
                result = routes_audit.apply(client, sample)
                answer = normalize(client, result, sample)
            else:
                warm = receipt(folder, key, "apply", sample, packet, arm, status)
                prior = warm["audit"]
                if stage == "cold":
                    answer = normalize(client, prior, sample)
                    require(binary(answer) == binary(warm["answer"]), "changed cold read")
                    result = routes_audit.cold(client, sample, prior)
                else:
                    cold = receipt(folder, key, "cold", sample, packet, arm, status)
                    answer = cold["answer"]
                    require(binary(answer) == binary(warm["answer"]), "inconsistent verification")
                    result = routes_audit.revoked(client, sample, prior)
            authority()
            item = checked(dict(**binding, audit=result, answer=answer), binding)
            records[key] = save(folder/f"{stage}-{key}.json", item)
            print("checked", arm, stage, len(records), flush=True)
    require(len(records) == 8, "incomplete window cohort")
    save(folder/(stage+".complete"), records)


def finish(folder, stage):
    marker = start(folder, stage)
    require(read(folder/(stage+".started")) == marker and
            (stage == "withdrawn" or read(folder/(stage+".entered")) == marker), "not a complete new stage")
    return dict(**marker, completed=boundary.file_id(folder/(stage+".complete")))


def windows(folder, arm, samples, observed, verdicts):
    tasks = {k:s for k,s in samples.items() if s.kind == "window"}
    require(len(tasks) == 8, "wrong window population")
    for stage in STAGES:
        require(read(folder/(stage+".finished")) == finish(folder, stage), "interrupted readback")
        if stage != "withdrawn":
            require(set(read(folder/(stage+".complete"))) == set(tasks)
                    and set(folder.glob(stage+"-*.json")) == {folder/f"{stage}-{k}.json" for k in tasks},
                    "different stage coverage")
    after = last_reopen.saved(folder)
    require(after["positions"] == after["cases"] == after["empty_graphs"] == after["withdrawn"] == 8
            and after["inactive_grants"] is True, "incomplete final read")
    results = {}
    for key,sample in tasks.items():
        stages = [receipt(folder, key, s, sample, observed[key], arm, verdicts[key]) for s in compare.STAGES]
        require(len({binary(e["answer"]) for e in stages}) == 1, "changed result after restart")
        final = stages[-1]
        audit = final["audit"]
        record = dict(sources=sample.identity(), answer=final["answer"], authority=final["authority"],
                      measurement=final["measurement"], receipt=audit,
                      checks=[*audit.get("checks", []), settlement.LAST])
        settlement.check(sample, record)
        results[key] = record
    return results


def complete(home, arm, archive, *, save_result=False):
    samples, observed, verdicts = archive
    good, folder = provenance(home, arm, samples, verdicts)
    additional = windows(folder, arm, samples, observed, verdicts)
    require(not good.keys() & additional.keys() and set(good | additional) == set(samples), "missing comparison")
    outcome = dict(schema=boundary.VERSION, arm=arm, full=good | additional, supplement=folder.name,
                   cohort=boundary.file_id(folder/"cohort.json"), stages={s:finish(folder,s) for s in STAGES})
    file = BASE/(arm+"-record.json")
    if save_result:
        save(file, outcome)
    require(binary(read(file)) == binary(outcome), "unverified continuation")
    authority()
    return outcome


def run(home, arm):
    revision = guard.public_head()
    archive = reader.archive(home)
    if arm == "single":
        require(not list(home.glob("store-two-*")) and not BASE.exists(), "out of order")
    else:
        complete(home, "single", archive)
    _, binding = boundary.arm_binding(home, arm, archive[0], archive[2], revision)
    require(guard.public_head() == revision and not (BASE/(arm+".json")).exists(), "different enrollment")
    if arm == "single":
        require(BASE.resolve() == BASE, "invalid recovery path")
        BASE.mkdir(mode=0o700)
    boundary.private()
    folder = composition.create()
    save(folder/"cohort.json", binding)
    save(BASE/(arm+".json"), dict(folder=folder.name, binding=digest(binary(binding))))
    for stage in STAGES:
        save(folder/(stage+".started"), start(folder, stage))
        cmd = [last_reopen.__name__, folder.name] if stage == "withdrawn" else [__spec__.name, "--worker", arm, stage]
        subprocess.run([sys.executable, "-B", "-u", "-m", *cmd], check=True)
        save(folder/(stage+".finished"), finish(folder, stage))
        print("completed", arm, stage, flush=True)
    complete(home, arm, reader.archive(home), save_result=True)


def main():
    os.umask(0o077)
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    parser = ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", nargs=2)
    group.add_argument("--check", nargs=2)
    group.add_argument("--worker", nargs=2)
    args = parser.parse_args()
    arm, name = args.worker or args.check or args.run
    require(arm in ARMS, "unknown experimental arm")
    if args.worker:
        worker(arm, name)
        return
    home = fresh.folder(name)
    if args.run:
        run(home, arm)
    else:
        complete(home, arm, reader.archive(home))
    print("RESULT", arm, 16, 8, flush=True)


if __name__ == "__main__":
    main()
