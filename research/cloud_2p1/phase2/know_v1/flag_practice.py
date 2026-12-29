"""Lifecycle of the public two-column checks, using isolated product stores."""
from argparse import ArgumentParser
import os
import subprocess
import sys

from .. import composition, fresh
from ..engine import require
from . import flag_admission, flag_checks, flag_walk as walk, open_flags

STAGES = ("apply", "cold", "retire", "empty")


def withdraw_unspent(client):
    raw = open_flags.body(dict(n=11))
    trial = flag_admission.Review(client)
    _, view, grant = trial.preview(raw)
    require(grant is not None, "no unspent permission")
    trial.revoke()
    walk.block(lambda: trial.post(raw, view, grant), "inactive")
    walk.empty(client, trial.case)
    return trial.case


def worker(folder, stage):
    composition.check(folder)
    path = folder / (stage + ".json")
    require(not path.exists(), "already measured")
    earlier = {s: fresh.read(folder / (s+".json")) for s in STAGES[:STAGES.index(stage)]}
    with composition.application(folder, policy="observe") as client:
        if not earlier:
            print("public", fresh.binary(flag_checks.exercise()).decode(), flush=True)
        cancelled = earlier["apply"]["cancelled"] if earlier else withdraw_unspent(client)
        walk.empty(client, cancelled)
        seen = []
        for n, name in enumerate(("first", "left", "right")):
            raw = open_flags.body(open_flags.PREVIEWS[name][0])
            if not earlier:
                item = walk.apply(client, raw)
                if not n:
                    require(not item["adopted"] and item["reason"] == "neither_closes", "unsafe result")
                else:
                    require(item["adopted"] and item["result"]["column"] == (3 if n == 1 else 8)
                            and len(item["result"]["physical"]) == 26, "missed payment")
            else:
                item = walk.reopen(client, raw, earlier["apply"]["cases"][n], stage)
            seen.append(item)
        if stage == "empty":
            from app import db
            from ..last_reopen import CLEARED
            for table in CLEARED:
                require(not db.q_raw(f"select 1 from {table} limit 1"), "residual row")
    fresh.save(path, dict(cancelled=cancelled, cases=seen))
    print("finished", stage, flush=True)


def main():
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("--worker", choices=STAGES)
    parser.add_argument("--folder")
    args = parser.parse_args()
    if args.worker:
        worker(composition.RUNS / args.folder, args.worker)
        return
    require(not args.folder, "new practice only")
    folder = composition.create()
    print("study", folder.name, flush=True)
    for stage in STAGES:
        subprocess.run([sys.executable, "-B", "-m", __spec__.name, "--folder", folder.name,
                        "--worker", stage], check=True)


if __name__ == "__main__":
    main()
