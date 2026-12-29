"""Inspect a genuine interrupted-after-commit import and exercise recovery on an isolated copy."""
from hashlib import file_digest
import json
import shutil
import subprocess
import sys

from . import fresh
from .composition import RUNS, application, check, create
from .engine import require


def inventory(folder):
    require(folder.is_dir() and all(not name.is_symlink() for name in folder.rglob("*")), "unsafe store")
    result = {}
    for item in sorted(folder.rglob("*")):
        if item.is_file():
            with item.open("rb") as fp:
                result[item.relative_to(folder).as_posix()] = file_digest(fp, "sha256").hexdigest()
    return result


def lodged(con, case):
    # Compare the actual monetary rows, sources and receipt. The completion flag and timestamps may change.
    snapshots = {}
    for table in ("flows", "flow_sources", "import_source_operations", "evidence_sources", "import_records"):
        rows = con.execute(f"select to_json(t) from {table} t where t.case_id=?", [case]).fetchall()
        require(rows, "not committed")
        snapshots[table] = {"rows":len(rows), "sha256":fresh.digest(fresh.binary(sorted(v[0] for v in rows)))}
    return snapshots


def copy_store(name):
    import duckdb
    source = RUNS / name
    check(source)
    before = inventory(source / "data")
    original = source / "data/fund.duckdb"
    with duckdb.connect(str(original), read_only=True, config={"threads":1}) as con:
        row, = con.execute("""select i.case_id, i.import_id, cast(o.batch_id as varchar), i.sha256, i.result_json,
              i.attempt from import_sessions i join import_source_operations o
              on i.case_id=o.case_id and i.import_id=o.source_id and o.active
              where i.stage='importing' and i.result_json is not null""").fetchall()
        case, upload, batch, digest, receipt, attempt = row
        facts = lodged(con, case)
        require(facts["flows"]["rows"] == facts["flow_sources"]["rows"] == facts["import_records"]["rows"]
                and facts["import_source_operations"]["rows"] == facts["evidence_sources"]["rows"] == 1,
                "incomplete or duplicated batch")
    folder = create()
    print("recovery copy", folder.name, flush=True)
    shutil.copytree(source / "data", folder / "data")
    require(inventory(source / "data") == inventory(folder / "data") == before, "snapshot changed")
    save = dict(source=dict(case=case, upload=upload, batch=batch, digest=digest), attempt=attempt, facts=facts,
                receipt_sha256=fresh.digest(receipt.encode()), original=name,
                db=before["fund.duckdb"], wal=before.get("fund.duckdb.wal"))
    fresh.save(folder / "pending.json", save)
    print("pending", save["db"], save["wal"], facts["flows"]["rows"], "rows", flush=True)
    return folder


def verify(folder, stage):
    check(folder)
    recorded = fresh.read(folder / "pending.json")
    with application(folder, policy="routes") as client:
        from app import db
        from app.services import imports
        from ..lifecycle import snapshot
        from . import intake
        from .inventory import check_flows, inventory as full
        source = intake.Source(**recorded["source"])
        case = source.case
        if stage == "empty":
            require(snapshot(client, case)["count"] == 0 and not db.q_raw(
                "select 1 from import_source_operations where case_id=? and active", [case]), "withdrawal lost")
        else:
            job = intake.checked(client.get(source.url))
            data = imports._source_session(case, source.upload)
            require(job["stage"] == data["stage"] == "done" and job["result"]["source_id"] == source.upload
                    and str(job["result"]["batch_id"]) == source.batch and data["attempt"] == recorded["attempt"]
                    and fresh.digest(data["result_json"].encode()) == recorded["receipt_sha256"], "wrong repair")
            with db.transaction() as con:
                require(lodged(con, case) == recorded["facts"], "a committed record changed")
            registered = full(case, [source])
            check_flows(case, registered, "window")
            rows = snapshot(client, case, clocks=True)
            require(rows["count"] == len(rows["rows"]) == len(source.records(client))
                    == recorded["facts"]["flows"]["rows"], "omission or duplicate")
            if stage == "withdraw":
                require(source.withdraw(client, batch=str(int(source.batch)+1)).status_code == 409, "stale batch")
                intake.checked(source.withdraw(client))
                require(snapshot(client, case)["count"] == 0, "ghost after withdrawal")
        print("verified", stage, flush=True)
    fresh.save(folder / (stage+".complete"), {"stage":stage})


def recovered(folder):
    check(folder)
    state = fresh.read(folder/"pending.json")
    before = RUNS / state["original"]
    check(before)
    files = inventory(before / "data")
    require(files["fund.duckdb"] == state["db"] and files.get("fund.duckdb.wal") == state["wal"],
            "original altered")
    for phase in ("reopen", "withdraw", "empty"):
        require(fresh.read(folder/(phase+".complete")) == {"stage":phase}, "missing recovery check")
    return dict(source=state["source"]["digest"], attempt=state["attempt"], rows=state["facts"]["flows"]["rows"],
                original_db=state["db"], original_wal=state["wal"], initial="importing_with_committed_receipt",
                checks=["unchanged_receipt", "unchanged_monetary_records", "same_attempt", "cold_readback",
                        "repeat_cold", "stale_withdraw", "withdraw", "cold_empty", "original_preserved"])


if __name__ == "__main__":
    if len(sys.argv) == 3:
        _, name, stage = sys.argv
        require(stage in ("reopen", "withdraw", "empty"), "unknown verification stage")
        verify(RUNS / name, stage)
    else:
        _, source = sys.argv
        folder = copy_store(source)
        for stage in ("reopen", "withdraw", "empty"):
            subprocess.run([sys.executable, "-B", "-u", "-m", __spec__.name, folder.name, stage], check=True)
        result = recovered(folder)
        fresh.save(folder/"recovered.json", result)
        print(json.dumps(result), flush=True)
