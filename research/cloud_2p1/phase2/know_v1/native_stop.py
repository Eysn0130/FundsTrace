"""Commit only public counts and digests of the failed registered stage, never its contents."""
import os
from pathlib import Path
import shutil

from .. import fresh
from ..engine import require
from ..fresh import binary, digest, read
from . import data, guard, native_box, native_lock as lock

ROOT = data.ROOT/"native-incident-v1"
COPY = ROOT/"frozen"
PUBLIC = data.HERE/"native_stop.json"
SOURCE = "a117409a12b7f0dc945ee63a340073dfec6b577c"
PLAN = "cd88c9beb9f7b6aebf621ad4b3784c1acf4aa02de1a2794e3f74c724ba4a33c2"


def inventory(root):
    require(root.is_dir() and root.resolve() == root and root.is_relative_to(data.ROOT)
            and not root.stat().st_mode & 0o077, "unexpected workspace")
    rows = {}
    for p in sorted(root.rglob("*")):
        require(p.resolve() == p and not p.is_symlink(), "outside projection")
        if not p.is_dir():
            require(p.is_file() and p.stat().st_nlink == 1, "unowned or special evidence")
            rows[str(p.relative_to(root))] = digest(p.read_bytes())
    return rows


def original():
    plan = lock.verify()
    require(digest(binary(plan)) == digest(binary(guard.committed(lock.PLAN, SOURCE))) == PLAN
            and not lock.OBSERVED.exists(), "different study")
    box = lock.application("registered")
    cohort = lock.cohort("registered")
    result = box/"result"
    require(binary(read(box/"questions.json")) == binary(cohort) and not (result/"complete.json").exists(),
            "completed or different cohort")
    launch = native_box.command(box, stage="measure", mode="registered")
    measured = digest(binary(native_box.identities(measurement=True)))
    start = dict(stage="measure", mode="registered", mount=measured, cases=digest(binary(cohort)),
                 command=digest(binary(list(map(str,launch)))))
    require(read(box/"measure-start.json") == start, "different native invocation")
    stop = read(box/"measure-exit.json")
    log = (box/"measure.log").read_bytes()
    require(type(stop["elapsed"]) in (float,int) and stop["elapsed"] > 0 and
            binary(stop) == binary(dict(**start, elapsed=stop["elapsed"], exit=1, log=digest(log)))
            and log.splitlines().count(b"ValueError: unexpected autonomous model path") == 1
            and b"measure.py\", line 192, in _two" in log, "different exception")
    require(not any((box/(s+"-start.json")).exists() or (box/(s+"-exit.json")).exists()
                    for s in ("withdraw","empty")), "additional run")
    expected = {"application.json", "timeline"}
    require(len(set(cohort["order"])) == len(cohort["order"]) == 6, "lost population")
    for i,k in enumerate(cohort["order"]):
        if i < 3:
            expected.update((k+"-bound.json", k+"-single.json"))
        if i < 2:
            expected.update((k+"-case.json", k+"-two.json"))
    require({p.name for p in result.iterdir()} == expected, "different interruption boundary")
    app = read(result/"application.json")
    folder = box/"cases"/app["application"]
    require(folder.parent == box/"cases" and app["source"] == start["cases"] and app["mode"] == "registered"
            and set((box/"cases").iterdir()) == {folder} and (folder/"data/fund.duckdb").is_file(),
            "unbound original database")
    return box,cohort,stop


def snapshot(store=False):
    box,cohort,stop = original()
    files = inventory(box)
    require(ROOT.resolve() == ROOT and COPY.resolve() == COPY, "unsafe incident scope")
    if store:
        ROOT.mkdir(mode=0o700, exist_ok=True)
        if not COPY.exists():
            shutil.copytree(box,COPY,symlinks=True)
    require(inventory(COPY) == files == inventory(box), "incomplete recovery copy")
    return dict(schema="ft25-native-stop/1", launched_from=SOURCE, plan=PLAN, stage="measure",
                original_exit=stop["exit"], elapsed_s=stop["elapsed"], positions=6,
                bindings=3, singles=3, complete_pairs_on_disk=2, complete_case_records=2,
                interrupted_pair=1, untouched=3, inventory_sha256=digest(binary(files)),
                files=len(files), cohort_sha256=digest(binary(cohort)), mount_sha256=stop["mount"],
                reason="unexpected_autonomous_model_path", gate_passed=None, assessed_proof=None,
                measured_model_adoption=None, original_complete=False, reference_opened=False,
                original_disclosure=False, score=None, synthetic_only=True, production=False, activation=False)


if __name__ == "__main__":
    os.umask(0o077)
    value = snapshot(store=not PUBLIC.exists())
    if not PUBLIC.exists():
        guard.record(PUBLIC,value)
    require(binary(value) == PUBLIC.read_bytes(), "different native incident")
    print("RESULT", digest(binary(value)))
