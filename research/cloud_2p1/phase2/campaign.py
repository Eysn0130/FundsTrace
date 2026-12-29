"""Linux integration driver. Immutable local checkpoints and a new interpreter per phase."""
import importlib
import json
from pathlib import Path
import subprocess
import sys

from .composition import RUNS, application, check, create
from .engine import require

STAGES = ("apply", "cold", "revoked")
MODULES = {"columns": ("import", "direction"), "issuer": ("pair", "issuer"), "routes": ("trace", "window")}


def write(path, result):
    with path.open("x") as stream:
        print(json.dumps(result, sort_keys=True, separators=(",", ":"), ensure_ascii=False), file=stream)


def worker(folder, module, stage):
    check(folder)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tests"))
    with application(folder, policy=module) as client:
        from .fixtures import carriers, inputs
        from .freeze import checked
        exercise = importlib.import_module("." + module + "_audit", __package__)
        tasks = inputs()
        index = checked()["groups"]
        # Scheduling only. No answer, key or score is handed to the application.
        for tier in ("priority", "baseline", "withheld"):
            for group in MODULES[module]:
                for key in index[group][tier]:
                    name = group + "-" + key
                    f = carriers(group, tasks[group][key])
                    path = folder / f"{stage}-{name}.json"
                    if path.is_file():
                        # Local recovery only for a fully acknowledged item, never a partial write.
                        complete = json.loads(path.read_bytes())
                        require(complete["status"] in ("supported", "withheld"), "incomplete checkpoint")
                        print("retained", stage, name, flush=True)
                        continue
                    print("start", stage, name, flush=True)
                    if stage == "apply":
                        result = exercise.apply(client, f)
                    else:
                        prior = json.loads((folder / f"apply-{name}.json").read_bytes())
                        result = getattr(exercise, stage)(client, f, prior)
                    write(path, result)
                    print("done", stage, name, result.get("status"), flush=True)
        write(folder / f"{stage}.complete", {"module": module})


def run(module, folder=None):
    require(module in MODULES, "unknown campaign")
    if folder is None:
        folder = create()
        write(folder / "campaign.json", {"module": module})
    else:
        check(folder)
        require(json.loads((folder / "campaign.json").read_bytes()) == {"module": module}, "wrong store")
    print("run", module, folder.name, flush=True)
    for stage in STAGES:
        if (folder / f"{stage}.complete").exists():
            continue
        subprocess.run([sys.executable, "-B", "-u", "-m", __spec__.name,
                        module, folder.name, stage], check=True)
    from .freeze import checked
    index = checked()["groups"]
    results = {}
    for group in MODULES[module]:
        for key in index[group]["all"]:
            steps = [json.loads((folder / f"{s}-{group}-{key}.json").read_bytes()) for s in STAGES]
            result = steps[-1]
            require((result["status"] == "supported") == (key not in index[group]["withheld"]),
                    f"{group}/{key} eligibility changed")
            results.setdefault(group, {})[key] = result
    write(folder / "verified.json", results)
    print("verified", module, folder.name, flush=True)


if __name__ == "__main__":
    if len(sys.argv) in (2, 3):
        run(sys.argv[1], RUNS / sys.argv[2] if len(sys.argv) == 3 else None)
    else:
        _, name, root, stage = sys.argv
        require(name in MODULES and stage in STAGES, "invalid phase")
        worker(RUNS / root, name, stage)
