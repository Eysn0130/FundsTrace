"""Same publication barriers as the unit trial, separate fresh direction subjects."""
from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import composition, fresh
from ..engine import require
from ..fresh import binary, digest
from . import data, flag_inputs as subjects, flag_walk, guard
from .flag_practice import STAGES

PLAN = data.HERE / "flag_plan.json"
RECEIPT = data.HERE / "flag_observations.json"
START = subjects.LOCAL / "enrolled.json"
ARCHIVE = subjects.LOCAL / "observations.json"
FILES = ("flag_inputs.py", "flag_spec.py", "flag_guard.py", "flag_checks.py", "flag_walk.py",
         "flag_admission.py", "open_flags.py", "flag_practice.py", "currency_intake.py", "data.py",
         "guard.py", "flag_trial.py", "flag_review.py", "flag_readback.py", "flag_public.json", "FLAG_TRIAL.md")


def build():
    return guard.build(FILES)


def prepare():
    revision = guard.public_head()
    require(not PLAN.exists() and not subjects.LOCAL.exists(), "prior enrollment")
    candidate = build()
    control = guard.committed(data.HERE / "flag_public.json", revision)
    require(binary(control) == binary(dict(schema=subjects.VERSION+"/public", registered=2, movements=52,
            withdrawn=2, no_registration=2, empty=4, altered_receipts_denied=57, inference=False,
            synthetic_only=True, production=False, activation=False)), "public check missing")
    commitment = subjects.create()
    require(revision == guard.public_head(), "head moved")
    stamp = guard.record(PLAN, dict(source=revision, build=candidate, commitment=commitment,
                         stages=list(STAGES), positions=10, synthetic_only=True,
                         activation=False, production=False, inference=False))
    print("registration", stamp)


def enroll():
    head = guard.public_head()
    plan = guard.committed(PLAN, head)
    require(not START.exists() and plan["build"] == build(), "changed or duplicate enrollment")
    scratch = composition.create()
    fresh.save(START, dict(plan=digest(binary(plan)), published=head, local=scratch.name))


def bound():
    run = fresh.read(START)
    plan = guard.check_lock(PLAN, run["published"], run["plan"], build())
    require(plan["positions"] == 10 and plan["stages"] == list(STAGES)
            and plan["activation"] is plan["production"] is plan["inference"] is False
            and plan["synthetic_only"] is True, "wrong authority")
    folder = composition.RUNS / run["local"]
    composition.check(folder)
    return run, plan, folder, subjects.questions(plan["commitment"])


def read_stage(folder, packets, stage, stamp):
    require(fresh.read(folder/(stage+".started")) == {"plan": stamp, "stage": stage}
            and fresh.read(folder/(stage+".exit")) == {"status": 0}, "unconfirmed stage")
    paths = [folder/f"{stage}-{n}.json" for n in range(len(packets))]
    require(set(paths) == set(folder.glob(stage+"-*.json"))
            and fresh.read(folder/(stage+".ok")) == [digest(p.read_bytes()) for p in paths], "changed stage")
    items = []
    for n, path in enumerate(paths):
        event = fresh.read(path)
        require(event == dict(index=n, source=digest(packets[n]), phase=stage, plan=stamp, result=event["result"]),
                "misbound evidence")
        items.append(event["result"])
    return items


def worker(stage):
    entered, _, folder, packets = bound()
    key = entered["plan"]
    require(not RECEIPT.exists() and not ARCHIVE.exists(), "closed trial")
    earlier = {s: read_stage(folder, packets, s, key) for s in STAGES[:STAGES.index(stage)]}
    fresh.save(folder/(stage+".started"), dict(stage=stage, plan=key))
    receipts = []
    with composition.application(folder, policy="observe") as client:
        for i, raw in enumerate(packets):
            result = (flag_walk.apply(client, raw) if not earlier else
                      flag_walk.reopen(client, raw, earlier["apply"][i], stage))
            event = dict(index=i, phase=stage, plan=key, source=digest(raw), result=result)
            receipts.append(fresh.save(folder/f"{stage}-{i}.json", event))
        if stage == "empty":
            from app import db
            from ..last_reopen import CLEARED
            for table in CLEARED:
                require(not db.q_raw(f"select 1 from {table} limit 1"), "residual financial data")
    fresh.save(folder/(stage+".ok"), receipts)


def run(begin):
    if begin == "apply":
        enroll()
    _, _, folder, _ = bound()
    remaining = [s for s in STAGES if not (folder/(s+".exit")).exists()]
    require(remaining and remaining[0] == begin, "duplicate stage")
    for stage in remaining:
        require(not (folder/(stage+".started")).exists(), "prior attempt")
        print("stage", stage, flush=True)
        process = subprocess.run([sys.executable, "-B", "-m", __spec__.name, "--worker", stage])
        fresh.save(folder/(stage+".exit"), dict(status=process.returncode))
        require(process.returncode == 0, "preserve failed observation")


def reconstruct():
    entered, plan, folder, packets = bound()
    results = {s: read_stage(folder, packets, s, entered["plan"]) for s in STAGES}
    require(len({x["case"] for x in results["apply"]}) == len(packets) == 10, "reused case")
    leaves = sorted(digest(binary([entered["plan"], i, digest(raw),
                    [results[s][i] for s in STAGES]])) for i, raw in enumerate(packets))
    require(len(set(leaves)) == 10, "duplicate commitment")
    receipt = dict(schema=subjects.VERSION+"/receipt", plan=entered["plan"], published=entered["published"],
                   positions=10, stages={s: digest(binary(values)) for s, values in results.items()},
                   observations=leaves, archive_sha256=digest(binary(results)),
                   synthetic_only=True, production=False, activation=False, inference=False)
    return receipt, results, plan


def observe():
    receipt, archive, _ = reconstruct()
    if not ARCHIVE.exists():
        fresh.save(ARCHIVE, archive)
    require(ARCHIVE.read_bytes() == binary(archive), "different archive")
    print("commitments", guard.record(RECEIPT, receipt))


def eligible():
    head = guard.public_head()
    committed = guard.committed(RECEIPT, head)
    current, results, plan = reconstruct()
    require(binary(committed) == binary(current) and ARCHIVE.read_bytes() == binary(results)
            and head == guard.public_head(), "changed published run")
    return committed, results, plan


if __name__ == "__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--run", choices=STAGES)
    mode.add_argument("--worker", choices=STAGES)
    mode.add_argument("--observe", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare()
    elif args.run:
        run(args.run)
    elif args.worker:
        worker(args.worker)
    else:
        observe()
