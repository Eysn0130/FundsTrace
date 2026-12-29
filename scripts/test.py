"""Run the complete synthetic regression suite without using business state.

CI adds --ci-workers: the tests then run in several processes at once (pytest-xdist,
requirements-ci.lock), and the files in ALONE follow one at a time in a second pass.
"""
import argparse
import hashlib
import heapq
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
# What each test took on a CI machine: the mean of a file, and of a test function slower than its file by much
# (scripts/test_durations.py writes it from the logs of a run). In a full run only the dealing of the tests uses
# it: a wrong or missing number makes a machine finish later, it never leaves a test out.
DURATIONS = Path(__file__).resolve().parents[1] / "tests" / "durations.json"
UNKNOWN_SECONDS = 5.0
WORKERS = 3
# The longest test took 1,001 s on a CI machine. One that runs longer than this prints where all its threads stand.
# Beside other tests its process then ends: the test fails, a new process takes the rest, and the machine isn't lost.
HANGS_AFTER_SECONDS = 1500
_finished = 0


def pytest_addoption(parser):
    parser.addoption("--ci-pass", choices=PASSES, help="run only the tests of one CI pass")
    parser.addoption("--ci-pass-dir", help="record what this pass collected and finished here")
    parser.addoption("--ci-shard", type=int, choices=range(1, PYTHON_SHARDS + 1),
                     help=f"run one of the {PYTHON_SHARDS} Python/G6 CI shards")
    parser.addoption("--ci-shards", type=int, choices=range(1, PYTHON_SHARDS + 1), default=PYTHON_SHARDS,
                     help="deal the given tests to this many machines instead of the full run's number")
    parser.addoption("--ci-whole",
                     help="a file naming the test files to run whole; of every other file only a sample runs")
    parser.addoption("--ci-shard-report",
                     help="write the collection digest and this shard's test count to this file")


def function_key(nodeid):
    """The key of a test function, all its parameters together, in the file of durations."""
    return hashlib.sha256(nodeid.split("[", 1)[0].encode("utf-8")).hexdigest()[:10]


def expected_seconds(nodeids, path=DURATIONS):
    """What each test is expected to take, from the last measured run."""
    try:
        known = json.loads(Path(path).read_text(encoding="ascii"))
    except FileNotFoundError:
        known = {"files": {}, "functions": {}}
    return [float(known["functions"].get(function_key(nodeid),
                                         known["files"].get(nodeid.split("::", 1)[0], UNKNOWN_SECONDS)))
            for nodeid in nodeids]


def deal(nodeids, seconds, shards):
    """The machine (from 1) of every test: the longest first, each to the machine with the least to do so far.

    Every machine works this out for itself from the same collection and the same file, and gets the same answer."""
    # A test that runs alone keeps the whole machine busy, any other one of its workers.
    cost = [value * (WORKERS if in_pass(nodeid, "alone") else 1) for nodeid, value in zip(nodeids, seconds)]
    # Equal costs go in the order of the IDs, then of the collection: neighbours never share a machine by habit.
    order = sorted(range(len(nodeids)), key=lambda index: (-cost[index], nodeids[index], index))
    # The number of tests settles ties, so that tests without a cost are spread as well.
    machines = [(0.0, 0, shard) for shard in range(1, shards + 1)]
    owner = [0] * len(nodeids)
    for index in order:
        load, count, shard = heapq.heappop(machines)
        owner[index] = shard
        heapq.heappush(machines, (load + cost[index], count + 1, shard))
    return owner


SAMPLE_SECONDS = 15.0


def sample(nodeids, seconds, whole):
    """The positions of the tests an own check runs: the files in ``whole`` completely, and of every other file
    some tests, always the same ones, of ``SAMPLE_SECONDS`` together and never fewer than one.

    Most faults show in files whose names say nothing about the change: of 17 full runs with failures (26 to 29
    December 2026) the files chosen by name alone would have shown 11, with this sample 16."""
    chosen, files = set(), {}
    for index, nodeid in enumerate(nodeids):
        path = nodeid.split("::", 1)[0]
        if path in whole:
            chosen.add(index)
        else:
            files.setdefault(path, []).append(index)
    for members in files.values():
        # By a digest of the ID: spread over the file, and the same choice in every process and on every commit.
        members.sort(key=lambda index: (hashlib.sha256(nodeids[index].encode("utf-8", "backslashreplace")).digest(), index))
        spent = 0.0
        for position, index in enumerate(members):
            if position == 0 or spent + seconds[index] <= SAMPLE_SECONDS:
                chosen.add(index)
                spent += seconds[index]
    return chosen


def shard_report(items, shard, selected, owner, shards):
    """Digest of the whole collection and of who runs what, this shard, its test count, the counts of all shards
    in turn and the whole count. scripts/ci.py compares the reports of all shards."""
    dealt = json.dumps([[item.nodeid for item in items], owner]).encode("ascii")
    counts = ",".join(str(owner.count(machine)) for machine in range(1, shards + 1))
    return f"{hashlib.sha256(dealt).hexdigest()} {shard} {len(selected)} {counts} {len(items)}"


def in_pass(nodeid, name):
    return name is None or (nodeid.split("::", 1)[0] in ALONE) == (name == "alone")


def pytest_collection_modifyitems(config, items):
    shard, name = config.getoption("--ci-shard"), config.getoption("--ci-pass")
    if shard is None and name is None:
        return
    shards = config.getoption("--ci-shards")
    if shard is not None and shard > shards:
        raise ValueError(f"shard {shard} does not exist among {shards}")
    if strange := [item.nodeid for item in items if not item.nodeid.startswith("tests/")]:
        raise ValueError(f"test IDs do not start at the repository root: {strange[0]}")
    nodeids = [item.nodeid for item in items]
    seconds = expected_seconds(nodeids)
    named = config.getoption("--ci-whole")
    wanted = range(len(items)) if named is None else sorted(
        sample(nodeids, seconds, set(Path(named).read_text(encoding="utf-8").split())))
    # Dealt by measured time; each shard keeps the collection order.
    owner = deal([nodeids[index] for index in wanted], [seconds[index] for index in wanted], shards)
    dealt = {index for index, machine in zip(wanted, owner) if shard is None or machine == shard}
    kept = {index for index in dealt if in_pass(items[index].nodeid, name)}
    selected = [item for index, item in enumerate(items) if index in kept]
    report = config.getoption("--ci-shard-report")
    if report:
        Path(report).write_text(shard_report(items, shard, dealt, owner, shards) + "\n", encoding="ascii")
    if name is not None:
        # Every worker process collects for itself; main() compares their records.
        worker = os.environ.get("PYTEST_XDIST_WORKER", "main")
        record = {"collected": shard_report(items, shard or 0, selected, owner, shards), "dealt": len(dealt),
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
        parallel = ["-o", f"faulthandler_timeout={HANGS_AFTER_SECONDS}"]
        if name == "together":  # Alone there is no other process that could take the rest.
            parallel += ["-o", "faulthandler_exit_on_timeout=true", "-n", str(workers), "--dist", "worksteal"]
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
            here = dict(env)
            # Half the time of these tests goes into planning small queries, which allocates memory all the time:
            # with jemalloc it takes a third less. Only on the CI machines, which ship nothing, and not for the tests
            # that run alone because they measure memory or tight times; some timed tests with room to spare run here.
            if "--ci-pass=together" in extra and (allocator := os.environ.get("CI_ALLOCATOR")):
                here["LD_PRELOAD"] = allocator
            # Name the root: pytest would otherwise guess it from any argument that is an
            # existing path, a report file included, and then rename every test.
            return subprocess.call(
                [sys.executable, "-m", "pytest", "-c", str(root / "pyproject.toml"), f"--rootdir={root}",
                 "-p", "no:cacheprovider", "-p", "scripts.test", *extra, *arguments], cwd=root, env=here,
            )

        if options.ci_workers is None:
            return run([])
        passes = Path(temporary) / "passes"
        passes.mkdir()
        return run_passes(run, options.ci_workers, passes)


if __name__ == "__main__":
    raise SystemExit(main())
