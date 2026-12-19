"""Select source checks and enforce their aggregate GitHub Actions result."""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


GROUPS = ("python", "react", "desktop")
# Full Python regressions run only on integration trains (head branch train/...),
# on PRs labelled full-ci, or never; other PRs get the light checks and wait.
AWAIT_TRAIN = (
    "等待集成车次：本 PR 涉及 Python，全量测试只在车次（train/ 分支）或加 full-ci 标签时运行；"
    "其余检查已通过，成员 PR 在此显示未通过是预期的。"
)


class AwaitTrain(ValueError):
    """Every selected light check passed, but the full Python run was not requested."""
# Keep in step with scripts/test.py and the workflow's Python matrix and outputs.
PYTHON_SHARDS = 28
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


def check_gate(needs):
    """Raise unless every selected check passed; Python counts only when run in full."""
    jobs = {"plan", *GROUPS}
    if not isinstance(needs, dict) or set(needs) != jobs:
        raise ValueError("CI_NEEDS must contain exactly plan, python, react and desktop")
    if not all(isinstance(needs[job], dict) for job in jobs):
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
    for group in GROUPS:
        run = outputs[group] == "true" and not (group == "python" and awaiting)
        expected = "success" if run else "skipped"
        actual = needs[group].get("result")
        if actual != expected:
            raise ValueError(f"{group} must be {expected}; got {actual!r}")
    if awaiting:
        raise AwaitTrain(AWAIT_TRAIN)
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
    commands.add_parser("gate", help="validate CI_NEEDS job results")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            root = Path(__file__).resolve().parents[1]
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
            check_gate(json.loads(os.environ.get("CI_NEEDS", "")))
            print("CI gate passed")
    except AwaitTrain as error:
        # A titled annotation shows on the PR's checks list, not only in the log.
        print(f"::error title=等待集成车次::{error}")
        return 1
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"CI {args.command} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
