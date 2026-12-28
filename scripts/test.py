"""Run the complete synthetic regression suite without using business state.

CI adds --ci-workers: the tests then run in several processes at once (pytest-xdist,
requirements-ci.lock), and the files in ALONE follow one at a time in a second pass.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


PYTHON_SHARDS = 40
# These measure elapsed time, memory or their own process tree, wait only a second or two
# for another thread, or give a child process a time limit of which one undisturbed run
# already used a fifth, so nothing else may run beside them on a CI machine.
# Known exception: test_upgrade_reread.py times one status read against two seconds, but the
# file is too long to run alone. Move it here if that check ever fails on a busy machine.
ALONE = frozenset(f"tests/test_{name}.py" for name in (
    "account_workspace", "agent_model", "analysis_link", "analysis_workspace", "api_v1",
    "bank_pair_scope_payload", "benchmarks", "canvas_editor", "canvas_paths", "capture_budget", "case_headroom",
    "case_workspace", "context_workspace", "db_spill_guard", "db_thread_budget", "desktop_backend",
    "desktop_model_trial", "evidence_lifetime", "first_screen_refresh", "flow_read_snapshot", "funds_page_payload",
    "graph_benchmark", "graph_expansion_layout", "graph_interaction", "graph_read_snapshot",
    "graph_routing", "graph_small_amounts", "graph_structure_layout", "import_auto_resume", "import_completion_report",
    "import_preview_cache", "import_process_recovery", "import_progress_snapshot",
    "import_queue_benchmark", "import_tasks", "import_upload_benchmark", "intake_formats",
    "intake_markup_safety", "knowledge_desktop", "knowledge_service", "legacy_money",
    "legacy_navigation", "mirror_pending_groups", "model_runtime", "official_review_archive",
    "official_review_runtime", "official_review_tools", "reread_memory_headroom",
    "reread_probe_cents", "reread_revision_guard", "shared_funds_page",
    "table_cancellation_container", "table_container_identity", "table_workspace",
    "trace_anchor_ui", "unit_suspicion", "upgrade_case_retention", "validation_guard",
))
PASSES = ("together", "alone")
_finished = 0


def pytest_addoption(parser):
    parser.addoption("--ci-pass", choices=PASSES, help="run only the tests of one CI pass")
    parser.addoption("--ci-pass-dir", help="record what this pass collected and finished here")
    parser.addoption("--ci-shard", type=int, choices=range(1, PYTHON_SHARDS + 1),
                     help=f"run one of the {PYTHON_SHARDS} Python/G6 CI shards")
    parser.addoption("--ci-shards", type=int, choices=range(1, PYTHON_SHARDS + 1), default=PYTHON_SHARDS,
                     help="deal the given tests to this many machines instead of the full run's number")
    parser.addoption("--ci-shard-report",
                     help="write the collection digest and this shard's test count to this file")


def shard_report(items, shard, selected):
    """Digest of the whole collection, this shard, its test count and the whole count."""
    collected = json.dumps([item.nodeid for item in items]).encode("ascii")
    return f"{hashlib.sha256(collected).hexdigest()} {shard} {len(selected)} {len(items)}"


def in_pass(nodeid, name):
    return name is None or (nodeid.split("::", 1)[0] in ALONE) == (name == "alone")


def pytest_collection_modifyitems(config, items):
    shard, name = config.getoption("--ci-shard"), config.getoption("--ci-pass")
    if shard is None and name is None:
        return
    shards = config.getoption("--ci-shards")
    if shard is not None and shard > shards:
        raise ValueError(f"shard {shard} does not exist among {shards}")
    # Deal tests by sorted node ID so neighbouring parametrizations of a slow
    # test land on different shards; each shard keeps the collection order.
    if strange := [item.nodeid for item in items if not item.nodeid.startswith("tests/")]:
        raise ValueError(f"test IDs do not start at the repository root: {strange[0]}")
    ranked = sorted(range(len(items)), key=lambda index: items[index].nodeid)
    dealt = set(ranked if shard is None else ranked[shard - 1::shards])
    kept = {index for index in dealt if in_pass(items[index].nodeid, name)}
    selected = [item for index, item in enumerate(items) if index in kept]
    report = config.getoption("--ci-shard-report")
    if report:
        share = [item for index, item in enumerate(items) if index in dealt]
        Path(report).write_text(shard_report(items, shard, share) + "\n", encoding="ascii")
    if name is not None:
        # Every worker process collects for itself; main() compares their records.
        worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        record = {"collected": shard_report(items, shard or 0, selected), "dealt": len(dealt),
                  "selected": len(selected)}
        Path(config.getoption("--ci-pass-dir"), f"{name}-{worker}.json").write_text(json.dumps(record))
    deselected = [item for index, item in enumerate(items) if index not in kept]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
    items[:] = selected


def pytest_runtest_logreport(report):
    # Teardown is reported once for every test that ran, whatever its outcome.
    global _finished
    _finished += report.when == "teardown"


def pytest_sessionfinish(session):
    name = session.config.getoption("--ci-pass")
    if name is not None and "PYTEST_XDIST_WORKER" not in os.environ:
        Path(session.config.getoption("--ci-pass-dir"), f"{name}.finished").write_text(str(_finished))


def check_passes(directory):
    """Every dealt test finished in exactly one pass; return how many there were."""
    total, dealt, collections = 0, set(), set()
    for name in PASSES:
        records = [json.loads(path.read_text()) for path in Path(directory).glob(f"{name}-*.json")]
        if not records or any(record != records[0] for record in records):
            raise ValueError(f"the processes of the {name!r} pass did not collect the same tests")
        finished = int(Path(directory, f"{name}.finished").read_text())
        if finished != records[0]["selected"]:
            raise ValueError(f"the {name!r} pass finished {finished} of {records[0]['selected']} tests")
        total += finished
        dealt.add(records[0]["dealt"])
        collections.add(records[0]["collected"].split()[0])
    if len(collections) != 1:
        raise ValueError("the two passes did not collect the same tests")
    if dealt != {total}:
        raise ValueError(f"the passes finished {total} tests; dealt {sorted(dealt)}")
    return total


def run_passes(run, workers, directory):
    """Run both passes even when the first fails, so one CI run shows every failure."""
    codes = []
    for name in PASSES:
        parallel = ["-n", str(workers), "--dist", "worksteal"] if name == "together" else []
        code = run([*parallel, f"--ci-pass={name}", f"--ci-pass-dir={directory}"])
        # pytest exits 5 for an empty selection; check_passes still accounts for every test.
        codes.append(0 if code == 5 else code)
    if any(codes):
        return next(code for code in codes if code)
    try:
        total = check_passes(directory)
    except (OSError, ValueError) as error:
        print(f"CI test accounting failed: {error}", file=sys.stderr)
        return 1
    print(f"CI passes finished all {total} dealt tests")
    return 0 if total else 5


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--ci-workers", type=int)
    options, arguments = parser.parse_known_args(argv)
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="funds-trace-tests-") as temporary:
        env = dict(os.environ)
        env["FUND_DATA_DIR"] = str(Path(temporary) / "data")
        env["MPLCONFIGDIR"] = str(Path(temporary) / "matplotlib")
        # Public synthetic fixture configuration, never an inherited real key.
        env["FUNDS_TRACE_LICENSE_SECRET"] = "synthetic-regression-key-not-for-use"
        env.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        # A tester's own settings for the review never reach the suite.
        env.pop("FUNDS_TRACE_REVIEW_TRACE_DIR", None)
        env.pop("FUNDS_TRACE_REVIEW_REASONING", None)
        env.pop("FUNDS_TRACE_HELD_OUT_RUN", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        def run(extra):
            # Name the root: pytest would otherwise guess it from any argument that is an
            # existing path, a report file included, and then rename every test.
            return subprocess.call(
                [sys.executable, "-m", "pytest", "-c", str(root / "pyproject.toml"), f"--rootdir={root}",
                 "-p", "no:cacheprovider", "-p", "scripts.test", *extra, *arguments], cwd=root, env=env,
            )

        if options.ci_workers is None:
            return run([])
        passes = Path(temporary) / "passes"
        passes.mkdir()
        return run_passes(run, options.ci_workers, passes)


if __name__ == "__main__":
    raise SystemExit(main())
