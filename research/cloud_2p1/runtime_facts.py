"""Receipts for this Linux fixture. The packaged platforms have distinct verification."""
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess

from .verify import ROOT, require

PROJECT = ROOT.parents[1]
BASE = "bdb6ea4567e3e54f00f3291c40e76a43e4cfded3"
RECOVERED = "3130f1a27ec6371ccc3d827d14c996c3d9bab79a"


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def experiment_id():
    # A commit cannot contain its own hash. Bind measurements to the exact
    # executable inputs, excluding this report and the continuation record.
    files = {p.name: hash_file(p) for p in ROOT.glob("*.py")}
    return sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def version(binary):
    return subprocess.check_output([binary, "--version"], text=True).strip().removeprefix("v")


def original_repository():
    """Pin the unchanged product tree and only the imported public test fixtures."""
    fixtures = ["cross_source_support", "decisions_import_proofs", "official_review_mcp",
                "official_review_tools", "proven_destinations", "trace_proof_grades", "trace_review"]
    paths = ["app", "desktop/package.json", "desktop/harness/runtime", "desktop/review-runtime/profile",
             "resources/review-skills", "requirements-dev.lock", "scripts/test.py",
             *("tests/test_"+item+".py" for item in fixtures)]

    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", *args], cwd=PROJECT)

    require(git("rev-list", "--count", BASE+".."+RECOVERED).strip() == b"11", "recovery count")
    git("merge-base", "--is-ancestor", BASE, RECOVERED)
    git("merge-base", "--is-ancestor", RECOVERED, "HEAD")
    git("diff", "--no-ext-diff", "--quiet", BASE, "--", *paths)
    manifest = git("ls-tree", BASE, "--", *paths)
    require(len(manifest.splitlines()) == len(paths) and manifest == git("ls-tree", "HEAD", "--", *paths),
            "application or fixture changed")
    version = json.loads((PROJECT/"desktop/package.json").read_text())["version"]
    require(version == "0.2.1", "desktop version")
    return {"desktop_version": version, "recovered_commits": 11, "paths": paths,
            "git_entries_sha256": sha256(manifest).hexdigest()}


def inventory():
    from app.services import official_review_runtime as runtime
    from app.services.decisions import calibration, card_queue, gates, import_columns, pair_group, trace_route

    path = PROJECT / "desktop/harness/runtime"
    fixture = ROOT / ".local/dsh"
    profile = PROJECT / "desktop/review-runtime/profile"
    files = ("package.json", "package-lock.json")
    require(all((fixture/f).read_bytes() == (path/f).read_bytes() for f in files), "DSH lock drift")
    requirements = json.loads((path / "package.json").read_text())
    installed = json.loads((fixture / "node_modules/@deepseek-ai/dsh/package.json").read_text())
    require(requirements["dependencies"]["@deepseek-ai/dsh"] == runtime.VERSION == installed["version"],
            "DSH version")
    engines = {key: version(key) for key in ("node", "npm")}
    require(engines == requirements["engines"], "harness engines")
    digests = {name: hash_file(profile / name) for name in runtime.PROFILE_FILES}
    require(digests == runtime.PROFILE_FILES, "DSH profile")
    require(not (pair_group.MODEL_PATH or trace_route.MODEL_PATH or card_queue.PAIR_MODEL_PATH)
            and not calibration.ENTRIES, "re-evaluate model availability")
    require(import_columns.THRESHOLD == card_queue._THRESHOLD == .75, "threshold changed")
    return {"system": platform.system(), "machine": platform.machine(), "inputs": original_repository(),
            "python": platform.python_version(), "python_lock": hash_file(PROJECT/"requirements-dev.lock"),
            "dsh": {"package": installed["version"], **engines, "cli": hash_file(fixture / runtime.CLI),
                    "lock": hash_file(path/"package-lock.json"), "profile": digests, "packaged_platform": False},
            "models": {"providers": "scripted loopback", "inference": False, "first": list(gates.FIRST),
                       "first_vote_threshold": import_columns.THRESHOLD,
                       "calibrated_units": len(calibration.ENTRIES), "holdout_min": calibration.HOLDOUT_MINIMUM,
                       "review_min": calibration.REVIEW_MINIMUM, "pair_group": pair_group.MODEL_PATH,
                       "pair_card": card_queue.PAIR_MODEL_PATH, "trace_route": trace_route.MODEL_PATH},
            "base": BASE, "recovered": RECOVERED, "research_py_sha256": experiment_id()}


if __name__ == "__main__":
    print(json.dumps(inventory(), indent=2))
