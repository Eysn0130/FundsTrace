"""Preserve the original registration failure and all unmodified application evidence."""
from hashlib import sha256
import os
import re

from .. import compare, composition, fresh, last_reopen, seal
from ..engine import require
from ..fresh import binary, digest, read
from . import data, guard, incident_reader as reader

VERSION = "ft2-incident-application/1"
BASE = data.ROOT / "incident-application-v1"
ARMS = ("single", "two")
STAGES = (*compare.STAGES, "withdrawn")
FILES = ("INCIDENT.md", "incident_reader.py", "incident_spec.py", "transport_incident.json",
         "incident_boundary.py", "incident_application.py", "incident_closure.py", "incident_checks.py",
         "guard.py", "data.py", "closed_comparison.py", "outcomes.py", "timing.py")


def build():
    state = guard.build(FILES)
    require(state["original"]["source_sha256"] == reader.fixed()["original_source"]
            and fresh.ARMS == ("rules", *ARMS) and list(fresh.POLICY) == ["direction", "issuer", "window"]
            and fresh.POLICY["window"] == "routes", "changed original application")
    return state


def published(revision):
    require(re.fullmatch("[0-9a-f]{40}", revision)
            and fresh.git("merge-base", reader.PUBLISHED, revision) == reader.PUBLISHED
            and fresh.git("merge-base", revision, "HEAD") == revision
            and not fresh.git("diff", "--name-only", revision, "HEAD", "--",
                              *(guard.name(data.HERE/name) for name in FILES)), "different published sources")


def private():
    require(BASE.resolve() == BASE and BASE.is_dir() and BASE.stat().st_uid == os.getuid()
            and not BASE.stat().st_mode & 0o077, "wrong recovery directory")


def store(home, arm, kind):
    require(arm in fresh.ARMS and kind in fresh.POLICY, "unknown original arm")
    ref = read(home/f"store-{arm}-{kind}.json")
    folder = composition.RUNS/ref["name"]
    composition.check(folder)
    require(ref == {"name":folder.name} and read(folder/"cohort.json") ==
            dict(trial=home.name, arm=arm, kind=kind), "cohort not enrolled")
    return folder


def file_id(path):
    require(path.resolve() == path and path.is_file(), "uncontrolled store file")
    checksum = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1 << 20), b""):
            checksum.update(block)
    return checksum.hexdigest()


def empty(folder):
    """Inspect the stopped store without application startup, repair or write access."""
    import duckdb
    composition.check(folder)
    require(not list(folder.glob("*.complete")) and not list(folder.glob("*.started"))
            and set(folder.glob("*.json")) == {folder/"cohort.json"}, "financial attempt already recorded")
    db = folder/"data"/"fund.duckdb"
    wal = db.with_suffix(".duckdb.wal")
    require(not wal.is_symlink(), "unexpected log")

    def signature():
        return [file_id(db), file_id(wal) if wal.exists() else None]

    initial = signature()
    with duckdb.connect(str(db), read_only=True, config={"temp_directory":""}) as conn:
        require(conn.execute("select name from cases").fetchall() == [("默认案件",)],
                "registered financial case")
        for table in ("import_source_operations", "evidence_sources", *last_reopen.CLEARED):
            require(not conn.execute(f"select 1 from {table} limit 1").fetchall(), "nonempty stopped store")
    require(initial == signature(), "stopped store changed")
    return initial


def intact(folder, tasks):
    rows = compare.completed(folder)
    require(set(rows) == set(tasks) and len(rows) == 8, "missing original cohort")
    for stage in compare.STAGES:
        require(set(folder.glob(stage+"-*.json")) == {folder/f"{stage}-{k}.json" for k in tasks},
                "extra application evidence")
    after = last_reopen.saved(folder)
    require(after["positions"] == after["empty_graphs"] == 8 and after["inactive_grants"] is True,
            "missing final reopen")
    return rows


def distinct(items):
    values = list(items)
    require(values and len(set(values)) == len(values)
            and len({(p.stat().st_dev,p.stat().st_ino) for p in values}) == len(values), "reused store")


def original(home, arm, samples, verdicts):
    """Return the intact stores and the untouched tracing boundary for a failed comparator."""
    require(arm in ARMS and not (home/f"business-{arm}.json").exists(), "unexpected original completion")
    folders = {k:store(home, arm, k) for k in fresh.POLICY}
    distinct(folders.values())
    good = {}
    for kind in ("direction", "issuer"):
        tasks = {k:s for k,s in samples.items() if s.kind == kind}
        require(all(verdicts[k] == reader.ORIGINAL for k in tasks), "rejection outside window")
        good.update(intact(folders[kind], tasks))
    windows = {k:s for k,s in samples.items() if s.kind == "window"}
    first = next(iter(windows))
    require(len(good) == 16 and len(windows) == 8 and verdicts[first] == reader.FAILURE,
            "unexpected application boundary")
    try:
        compare.registered(home.name, first, windows[first], arm)
    except ValueError as failure:
        require(failure.args == ("credited failure",), "different registration refusal")
    else:
        raise ValueError("original guard did not stop the comparator")
    marker = dict(original={k:f.name for k,f in folders.items()}, stopped=empty(folders["window"]),
                  intact=digest(binary(good)),
                  checkpoints={k:[file_id(f/(s+".complete")) for s in STAGES]
                               for k,f in folders.items() if k != "window"})
    return good, marker


def arm_binding(home, arm, samples, verdicts, revision):
    published(revision)
    good, prior = original(home, arm, samples, verdicts)
    binding = dict(schema=VERSION, revision=revision, build=build(), incident=reader.PIN, prior=prior,
                   trial=home.name, arm=arm, kind="window", authority=reader.NO_AUTHORITY,
                   activation=False, production=False, synthetic_only=True)
    return good, binding


def stages(folder, until):
    require(until in STAGES, "unknown stage")
    return {s:file_id(folder/(s+".complete")) for s in STAGES[:STAGES.index(until)]}
