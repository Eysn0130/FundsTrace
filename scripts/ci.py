"""Select source checks and enforce their aggregate GitHub Actions result."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


GROUPS = ("python", "react", "desktop")
# Full Python regressions run only on integration trains (head branch train/...) and
# on PRs labelled full-ci. Other PRs that touch Python run the "affected" job and
# report under the workflow's other name for this gate, so the "PR required" check
# stays absent and main stays closed to them until a full run reports it. So does
# every PR into a train branch, whatever it touches.
REQUIRED_CHECK = "PR required"
JOBS = ("plan", "python", "affected", "upgrade", "react", "desktop")
AWAIT_TRAIN = (
    "This PR's own checks passed. The full Python run comes with an integration train (train/ branch) or the "
    "full-ci label; until then PR required stays pending and the PR cannot be merged."
)
INTO_TRAIN = (
    "This PR's own checks passed; it may join the train branch once its review passed. "
    "The train runs the full Python tests before it enters main."
)
# Keep in step with scripts/test.py and the workflow's Python matrix and outputs.
PYTHON_SHARDS = 40
SHARD_REPORT = re.compile(r"([0-9a-f]{64}) ([0-9]+) ([0-9]+) ([0-9]+(?:,[0-9]+)*) ([0-9]+)")
DOC_MEDIA = {
    ".avif", ".bmp", ".gif", ".ico", ".jpeg", ".jpg", ".png", ".svg",
    ".webp", ".mp4", ".mov", ".webm", ".eot", ".otf", ".ttf", ".woff",
    ".woff2",
}
DESKTOP_INPUTS = {
    "desktop_backend.py", "desktop_synthetic.py", "requirements-desktop.in",
    "requirements-desktop.lock", "scripts/build_desktop_backend.py",
    "scripts/build-windows.ps1", "scripts/test-windows-installer.ps1",
}
# Shipped in the installer; PACKAGED_TEST and desktop/tests read them from the checkout.
PACKAGED_TEST = "tests/test_desktop_resources.py"
PACKAGED_DOCUMENTS = {
    "LICENSE", "THIRD_PARTY_NOTICES.md", "docs/licensing.md", "docs/licensing.en.md",
}
# Tests named after a changed module, on top of the changed tests themselves.
RELATED_PER_FILE = 3
RELATED_LIMIT = 12
PYTHON_SCRIPTS = {
    "scripts/benchmark.py", "scripts/cleanup_imports.py",
    "scripts/patch_g6_validation.py", "scripts/preview_synthetic.py",
}


def classify(paths):
    """Use a small allowlist; unrecognized inputs require every check group."""
    required = set()
    for path in paths:
        name = PurePosixPath(path).name
        suffix = PurePosixPath(path).suffix.lower()
        if (name.lower() in {"agents.md", "agents.override.md", "claude.md"}
                or "/.agents/skills/" in "/" + path.lower()
                or path.startswith("resources/review-skills/")
                or path == "docs/decision-acceptance.md"):
            required.update(GROUPS)
        elif path in PACKAGED_DOCUMENTS:
            required.update(("python", "desktop"))
        elif suffix == ".md":
            continue
        elif path.startswith("docs/") and (
            suffix in DOC_MEDIA
            or (path.startswith("docs/brand/licenses/") and suffix == ".txt")
        ):
            continue
        elif path in DESKTOP_INPUTS or path.startswith("desktop/"):
            required.update(("python", "desktop"))
        elif path.startswith("frontend/knowledge/"):
            required.update(("react", "desktop"))  # desktop/tests imports its citation module
        elif path.startswith("frontend/"):
            required.add("react")
        elif path.startswith("static/"):
            # The React build bundles files from static/, and desktop/tests run its scripts.
            required.update(GROUPS)
        elif path.startswith(("contracts/", "app/api/")) or path == "scripts/export_api_contract.py":
            required.update(("python", "react"))
        elif path.startswith(("app/", "tests/", "benchmarks/")) or path in {
            "run.py", "run.bat", *PYTHON_SCRIPTS,
        }:
            required.add("python")
        else:
            required.update(GROUPS)
    return {group: "true" if group in required else "false" for group in GROUPS}


def changed_paths(base, head, root):
    for label, revision in (("base", base), ("head", head)):
        if not re.fullmatch(r"[0-9a-fA-F]{40}", revision):
            raise ValueError(f"{label} must be a full 40-character commit SHA")
    result = subprocess.run(
        ["git", "diff", "--name-only", "-z", "--no-renames", f"{base}...{head}"],
        cwd=root, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    # Disabling rename detection retains both the deleted and added paths.
    return [os.fsdecode(path) for path in result.stdout.split(b"\0") if path]


def nearest_base(base, head, root):
    """The commit an own check compares with: the last reviewed state the PR was cut from.

    Work for a release starts from its train branches (origin/train/...), while the PR may name main, which can
    be hundreds of commits behind: compared with main, everything the trains hold counts as changed, nearly every
    test is selected and the machines are stopped at their time limit. Only for the choice of the own tests:
    the plan and the gate always compare with the PR's own base.
    """
    def git(*command, check=True):
        return subprocess.run(["git", *command], cwd=root, check=check, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)

    def merge_base(one):
        found = git("merge-base", one, head, check=False)
        return found.stdout.decode().strip() if found.returncode == 0 else ""

    start = merge_base(base)
    if not start:
        return base
    best = (len(changed_paths(start, head, root)), start)
    trains = git("for-each-ref", "--format=%(objectname)", "refs/remotes/origin/train/").stdout.decode().split()
    for train in dict.fromkeys(trains):
        # A train begun on this commit, or moved to it, has only the PR's own commits before it: nothing to compare with.
        if head in git("rev-list", "--first-parent", train).stdout.decode().split():
            continue
        # A train that took this commit in already would leave nothing to test: look at the train before it did.
        while train and git("merge-base", "--is-ancestor", head, train, check=False).returncode == 0:
            parent = git("rev-parse", "--verify", "--quiet", f"{train}^1", check=False)
            train = parent.stdout.decode().strip()
        common = merge_base(train) if train else ""
        # Only a state between the PR's own base and its head can narrow the comparison.
        if common and git("merge-base", "--is-ancestor", start, common, check=False).returncode == 0:
            best = min(best, (len(changed_paths(common, head, root)), common))
    return best[1]


def affected_tests(paths, root):
    """Changed test files, then the tests that mention each changed source file most.

    An early signal for one PR, never a substitute for the full run: the choice
    follows names, not calls.
    """
    root = Path(root)
    tests = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
             for path in sorted((root / "tests").glob("test_*.py"))}
    # The plan job already ran this file, and a deleted test has nothing to run.
    tests.pop("tests/test_ci.py", None)
    selected = [path for path in dict.fromkeys(paths) if path in tests]
    words = {test: Counter(re.findall(r"[\w-]+", text)) for test, text in tests.items()}
    ranked = []
    for path in dict.fromkeys(paths):
        source = PurePosixPath(path)
        if path in PACKAGED_DOCUMENTS:
            ranked.append([PACKAGED_TEST] if PACKAGED_TEST in tests else [])
            continue
        if path in tests:
            # Other test files may take their helpers from this one.
            imports = re.compile(rf"^\s*(?:from|import)\s+(?:tests\.)?{re.escape(source.stem)}\b", re.MULTILINE)
            ranked.append([test for test, text in tests.items() if test != path and imports.search(text)])
            continue
        # The runner's own name, "test", is a word in every file; only test_ci.py covers it.
        if path == "scripts/test.py" or source.suffix.lower() == ".md":
            continue
        name = source.name if source.suffix != ".py" else (
            source.parent.name if source.stem == "__init__" else source.stem)
        if re.fullmatch(r"[\w-]+", name):
            counts = {test: found[name] for test, found in words.items()}
        else:
            mention = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
            counts = {test: len(mention.findall(text)) if name in text else 0 for test, text in tests.items()}
        # A test file named after the source comes first, then the most mentions.
        key = "test_" + source.stem.replace("-", "_")
        ranked.append(sorted((test for test in tests if counts[test]),
                             key=lambda test: (not PurePosixPath(test).stem.startswith(key), -counts[test], test)))
    related = []
    for position in range(RELATED_PER_FILE):
        for candidates in ranked:
            if position < len(candidates) and candidates[position] not in (*selected, *related):
                related.append(candidates[position])
    return selected + related[:RELATED_LIMIT]


def check_gate(needs):
    """Raise unless every selected check passed; True once this commit may enter main."""
    if not isinstance(needs, dict) or set(needs) != set(JOBS):
        raise ValueError("CI_NEEDS must contain exactly " + ", ".join(JOBS))
    if not all(isinstance(needs[job], dict) for job in JOBS):
        raise ValueError("each CI job must have a result object")
    if needs["plan"].get("result") != "success":
        raise ValueError("plan did not succeed")
    outputs = needs["plan"].get("outputs")
    keys = (*GROUPS, "full")
    if not isinstance(outputs, dict) or set(outputs) != set(keys) or any(
        not isinstance(outputs[key], str) or outputs[key] not in {"true", "false"}
        for key in keys
    ):
        raise ValueError("plan outputs must be exactly python/react/desktop/full with true/false strings")
    awaiting = outputs["python"] == "true" and outputs["full"] == "false"
    run = {group: outputs[group] == "true" for group in GROUPS}
    run.update(python=run["python"] and not awaiting, affected=awaiting, upgrade=run["python"])
    for job, selected in run.items():
        expected = "success" if selected else "skipped"
        actual = needs[job].get("result")
        if actual != expected:
            raise ValueError(f"{job} must be {expected}; got {actual!r}")
    if run["python"]:
        check_python_shards(needs["python"].get("outputs"))
    return not awaiting


def check_python_shards(outputs):
    """Each shard ran its own dealt share of one identical collection."""
    names = {f"shard_{shard}" for shard in range(1, PYTHON_SHARDS + 1)}
    if not isinstance(outputs, dict) or set(outputs) != names:
        raise ValueError(f"all {PYTHON_SHARDS} Python shards must each report their tests")
    reports = {name: SHARD_REPORT.fullmatch(value) if isinstance(value, str) else None
               for name, value in outputs.items()}
    if not all(reports.values()):
        raise ValueError("each Python shard report must be a digest, its shard, its test count, all counts and the total")
    # The digest covers the collection and which shard runs which test.
    if len({(report[1], report[4], report[5]) for report in reports.values()}) != 1:
        raise ValueError("Python shards collected or dealt different tests")
    total = int(reports["shard_1"][5])
    if total == 0:
        raise ValueError("Python shards collected no tests")
    counts = [int(count) for count in reports["shard_1"][4].split(",")]
    if len(counts) != PYTHON_SHARDS or sum(counts) != total:
        raise ValueError("the shards were not dealt every collected test")
    for name, report in reports.items():
        shard = int(name.removeprefix("shard_"))
        if int(report[2]) != shard or int(report[3]) != counts[shard - 1]:
            raise ValueError(f"{name} did not run its own share of the collected tests")


def outside_links(head, root):
    """Symbolic links in the head tree whose target is absolute or leaves the repository.

    Working copies may share an environment through a link such as .venv; a committed
    link of that kind points into one machine and must never enter the repository.
    """
    if not re.fullmatch(r"[0-9a-fA-F]{40}", head):
        raise ValueError("head must be a full 40-character commit SHA")
    listing = subprocess.run(
        ["git", "ls-tree", "-r", "-z", "--full-tree", head],
        cwd=root, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ).stdout
    found = []
    for record in listing.split(b"\0"):
        if not record.startswith(b"120000 "):
            continue
        meta, path = record.split(b"\t", 1)
        target = subprocess.run(
            ["git", "cat-file", "blob", meta.split()[2].decode()],
            cwd=root, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ).stdout.decode("utf-8", "replace").replace("\\", "/")
        name = os.fsdecode(path)
        parts = []
        escaped = target.startswith("/") or re.match(r"[A-Za-z]:", target) is not None
        for part in [*PurePosixPath(name).parent.parts, *target.split("/")]:
            if part in ("", "."):
                continue
            if part == "..":
                if not parts:
                    escaped = True
                    break
                parts.pop()
            else:
                parts.append(part)
        if escaped:
            found.append(name)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="select check groups from a commit diff")
    plan.add_argument("--base", required=True)
    plan.add_argument("--head", required=True)
    plan.add_argument("--full", required=True, choices=("true", "false"),
                      help="whether this run may execute the full Python regressions")
    affected = commands.add_parser("affected", help="list the test files a commit diff touches first")
    affected.add_argument("--base", required=True)
    affected.add_argument("--head", required=True)
    gate = commands.add_parser("gate", help="validate CI_NEEDS job results")
    gate.add_argument("--check-name", required=True,
                      help="the name this result is reported under on the pull request")
    gate.add_argument("--base-ref", required=True, help="the branch the pull request merges into")
    args = parser.parse_args(argv)
    try:
        root = Path(__file__).resolve().parents[1]
        if args.command == "affected":
            base = nearest_base(args.base, args.head, root)
            print(f"Compared with {base}", file=sys.stderr)
            print("\n".join(affected_tests(changed_paths(base, args.head, root), root)))
        elif args.command == "plan":
            links = outside_links(args.head, root)
            if links:
                raise ValueError("symbolic links leave the repository: " + ", ".join(links))
            paths = changed_paths(args.base, args.head, root)
            outputs = {**classify(paths), "full": args.full}
            output_file = os.environ.get("GITHUB_OUTPUT")
            if output_file:
                with open(output_file, "a", encoding="utf-8") as output:
                    output.writelines(f"{key}={outputs[key]}\n" for key in (*GROUPS, "full"))
            print(f"CI plan ({len(paths)} changed paths): " + ", ".join(
                f"{key}={outputs[key]}" for key in (*GROUPS, "full")
            ))
        else:
            # A check belongs to its commit, not to its pull request. A PR into a train branch is compared with that
            # branch only, so its commit holds changes no full run has seen: it never reports the required check.
            complete = check_gate(json.loads(os.environ.get("CI_NEEDS", ""))) and args.base_ref == "main"
            if complete != (args.check_name == REQUIRED_CHECK):
                raise ValueError(f"{args.check_name!r} is the wrong name for this result")
            waiting = AWAIT_TRAIN if args.base_ref == "main" else INTO_TRAIN
            print("CI gate passed" if complete else f"::notice title=Full run pending::{waiting}")
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"CI {args.command} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
