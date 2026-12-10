"""Run the complete synthetic regression suite without using business state."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


PYTHON_SHARDS = 18


def pytest_addoption(parser):
    parser.addoption("--ci-shard", type=int, choices=range(1, PYTHON_SHARDS + 1),
                     help=f"run one of the {PYTHON_SHARDS} Python/G6 CI shards")
    parser.addoption("--ci-shard-report",
                     help="write the collection digest and this shard's test count to this file")


def shard_report(items, shard, selected):
    """Digest of the whole collection, this shard, its test count and the whole count."""
    collected = json.dumps([item.nodeid for item in items]).encode("ascii")
    return f"{hashlib.sha256(collected).hexdigest()} {shard} {len(selected)} {len(items)}"


def pytest_collection_modifyitems(config, items):
    shard = config.getoption("--ci-shard")
    if shard is None:
        return
    # Deal tests by sorted node ID so neighbouring parametrizations of a slow
    # test land on different shards; each shard keeps the collection order.
    ranked = sorted(range(len(items)), key=lambda index: items[index].nodeid)
    kept = set(ranked[shard - 1::PYTHON_SHARDS])
    selected = [item for index, item in enumerate(items) if index in kept]
    report = config.getoption("--ci-shard-report")
    if report:
        Path(report).write_text(shard_report(items, shard, selected) + "\n", encoding="ascii")
    deselected = [item for index, item in enumerate(items) if index not in kept]
    if deselected:
        config.hook.pytest_deselected(items=deselected)
    items[:] = selected


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="funds-trace-tests-") as temporary:
        env = dict(os.environ)
        env["FUND_DATA_DIR"] = str(Path(temporary) / "data")
        env["MPLCONFIGDIR"] = str(Path(temporary) / "matplotlib")
        # Public synthetic fixture configuration, never an inherited real key.
        env["FUNDS_TRACE_LICENSE_SECRET"] = "synthetic-regression-key-not-for-use"
        env.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.call(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "scripts.test", *sys.argv[1:]],
            cwd=root, env=env,
        )


if __name__ == "__main__":
    raise SystemExit(main())
