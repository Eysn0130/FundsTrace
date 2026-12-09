"""Select source checks and enforce their aggregate GitHub Actions result."""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


SOURCE_GROUPS = ("python", "react", "desktop")
GROUPS = (*SOURCE_GROUPS, "harness")
HARNESS_INPUTS = {
    ".github/workflows/pull-request.yml", "scripts/ci.py", "tests/test_ci.py",
    "desktop/main.cjs", "desktop/preload.cjs", "desktop/window-shell.cjs",
    "desktop/host-policy.cjs", "desktop/backend.cjs", "desktop/package.json",
    "desktop/package-lock.json", "desktop_backend.py", "desktop_synthetic.py",
    "static/app.js", "static/app-navigation.js", "static/index.html", "requirements-dev.lock",
}
# Keep in step with scripts/test.py and the workflow's Python matrix and outputs.
PYTHON_SHARDS = 12
SHARD_REPORT = re.compile(r"([0-9a-f]{64}) ([0-9]+) ([0-9]+) ([0-9]+)")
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
PYTHON_SCRIPTS = {
    "scripts/benchmark.py", "scripts/cleanup_imports.py",
    "scripts/patch_g6_validation.py", "scripts/preview_synthetic.py",
}


def classify(paths):
    """Unknown inputs retain all general checks. The macOS job covers its integration inputs."""
    required = set()
    for path in paths:
        name = PurePosixPath(path).name
        suffix = PurePosixPath(path).suffix.lower()
        if path in HARNESS_INPUTS or (path.startswith("desktop/harness/") and suffix != ".md"):
            required.add("harness")
        if name.lower() in {"agents.md", "claude.md"}:
            required.update(SOURCE_GROUPS)
        elif suffix == ".md" or path == "LICENSE":
            continue
        elif path.startswith("docs/") and (
            suffix in DOC_MEDIA
            or (path.startswith("docs/brand/licenses/") and suffix == ".txt")
        ):
            continue
        elif path in DESKTOP_INPUTS or path.startswith("desktop/"):
            required.update(("python", "desktop"))
        elif path.startswith("frontend/"):
            required.add("react")
        elif path.startswith(("contracts/", "app/api/")) or path == "scripts/export_api_contract.py":
            required.update(("python", "react"))
        elif path.startswith(("app/", "static/", "tests/", "benchmarks/")) or path in {
            "run.py", "run.bat", *PYTHON_SCRIPTS,
        }:
            required.add("python")
        else:
            required.update(SOURCE_GROUPS)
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


def check_gate(needs):
    jobs = {"plan", *GROUPS}
    if not isinstance(needs, dict) or set(needs) != jobs:
        raise ValueError("CI_NEEDS must contain the planner and every check group")
    if not all(isinstance(needs[job], dict) for job in jobs):
        raise ValueError("each CI job must have a result object")
    if needs["plan"].get("result") != "success":
        raise ValueError("plan did not succeed")
    outputs = needs["plan"].get("outputs")
    if not isinstance(outputs, dict) or set(outputs) != set(GROUPS) or any(
        not isinstance(outputs[group], str) or outputs[group] not in {"true", "false"}
        for group in GROUPS
    ):
        raise ValueError("plan must select every check group with true/false strings")
    for group in GROUPS:
        expected = "success" if outputs[group] == "true" else "skipped"
        actual = needs[group].get("result")
        if actual != expected:
            raise ValueError(f"{group} must be {expected}; got {actual!r}")
    if outputs["python"] == "true":
        check_python_shards(needs["python"].get("outputs"))


def check_python_shards(outputs):
    """Each shard ran its own dealt share of one identical collection."""
    names = {f"shard_{shard}" for shard in range(1, PYTHON_SHARDS + 1)}
    if not isinstance(outputs, dict) or set(outputs) != names:
        raise ValueError(f"all {PYTHON_SHARDS} Python shards must each report their tests")
    reports = {name: SHARD_REPORT.fullmatch(value) if isinstance(value, str) else None
               for name, value in outputs.items()}
    if not all(reports.values()):
        raise ValueError("each Python shard report must be a digest, its shard and two test counts")
    if len({(report[1], report[4]) for report in reports.values()}) != 1:
        raise ValueError("Python shards collected different tests")
    total = int(reports["shard_1"][4])
    if total == 0:
        raise ValueError("Python shards collected no tests")
    for name, report in reports.items():
        shard = int(name.removeprefix("shard_"))
        # Tests are dealt in turn, so shard k runs positions k-1, k-1+N, ...
        if int(report[2]) != shard or int(report[3]) != len(range(shard - 1, total, PYTHON_SHARDS)):
            raise ValueError(f"{name} did not run its own share of the collected tests")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="select check groups from a commit diff")
    plan.add_argument("--base", required=True)
    plan.add_argument("--head", required=True)
    commands.add_parser("gate", help="validate CI_NEEDS job results")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            paths = changed_paths(args.base, args.head, Path(__file__).resolve().parents[1])
            outputs = classify(paths)
            output_file = os.environ.get("GITHUB_OUTPUT")
            if output_file:
                with open(output_file, "a", encoding="utf-8") as output:
                    output.writelines(f"{group}={outputs[group]}\n" for group in GROUPS)
            print(f"CI plan ({len(paths)} changed paths): " + ", ".join(
                f"{group}={outputs[group]}" for group in GROUPS
            ))
        else:
            check_gate(json.loads(os.environ.get("CI_NEEDS", "")))
            print("CI gate passed")
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"CI {args.command} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
