"""Write tests/durations.json from the job logs of a complete CI run.

scripts/test.py deals the tests to the machines by these times. They only need renewing when the parts of a full
run end far apart. Save the log of every "python (n)" job of one or more green runs, then:

    gh api repos/OWNER/REPO/actions/jobs/JOB/logs > logs/JOB.txt
    python scripts/test_durations.py logs/*.txt
"""
import argparse
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import re
from statistics import mean

from test import DURATIONS, function_key

TOGETHER = re.compile(r"\[(gw[0-9]+)\] \[ *[0-9]+%\] [A-Z]+ (tests/\S+::.*)")
ALONE = re.compile(r"(tests/\S+?::.*?) ?(?:PASSED|SKIPPED|FAILED|XFAIL|XPASS)\b.*\[ *[0-9]+%\]")
# A function gets a time of its own from here on; quicker ones go by the mean of their file.
OWN_SECONDS = 15.0


def read_log(lines):
    """(test ID, seconds) from one job: the time between two results of one process, set-up and clean-up included."""
    last, started = {}, None
    for line in lines:
        stamp, _, text = line.rstrip("\n").partition(" ")
        try:
            now = datetime.fromisoformat(re.sub(r"(\.[0-9]{6})[0-9]*Z$", r"\1+00:00", stamp)).timestamp()
        except ValueError:
            continue
        if found := TOGETHER.match(text):
            worker, nodeid = found[1], found[2].strip()
        elif found := ALONE.match(text):
            worker, nodeid = "alone", found[1].strip()
        else:
            if "test session starts" in text or text.startswith("collect"):
                last.pop("alone", None)
                started = now
            elif not last and text.startswith("tests/"):
                started = now  # the first test begins here, after the collection
            continue
        yield nodeid, max(0.0, now - last.get(worker, started if started is not None else now))
        last[worker] = now


def summarize(times):
    """The means per slow test function and, of all other tests, per file."""
    functions, files = defaultdict(list), defaultdict(list)
    for nodeid, seconds in times:
        functions[nodeid.split("[", 1)[0]].append(seconds)
    slow = {}
    for name, values in functions.items():
        if mean(values) >= OWN_SECONDS:
            slow[function_key(name)] = round(mean(values))
        else:
            files[name.split("::", 1)[0]] += values
    return {"files": {path: round(mean(values), 1) for path, values in sorted(files.items())},
            "functions": dict(sorted(slow.items()))}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logs", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, default=DURATIONS)
    args = parser.parse_args(argv)
    times = []
    for path in args.logs:
        with path.open(encoding="utf-8-sig", errors="replace") as lines:
            times += read_log(lines)
    if not times:
        parser.error("no test results in these logs")
    args.output.write_text(json.dumps(summarize(times), indent=0) + "\n", encoding="ascii")
    print(f"{len(times)} results, {sum(value for _, value in times) / 3600:.1f} hours")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
