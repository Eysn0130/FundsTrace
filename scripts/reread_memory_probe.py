"""RR validation on a large synthetic case (SYN data only): build, re-read, revert, ordinary operations.

Not part of the default suite; run by hand on a disposable data root, one step a process,
e.g. ``RR_ROOT=/tmp/rr RR_STEP=build .venv/bin/python -I scripts/reread_memory_probe.py``,
then copy the root and run ``RR_STEP=reread RR_MEMORY=16`` on each copy and
compare the ``digest-*.json`` files it writes (per table, every row, times left out).

RR_ROOT: data root. RR_STEP: build | reread | revert | ops | digest. RR_MEMORY: the machine the
headroom derives from, in GiB (0: none, the write stays at its ordinary budget).
RR_CHANGE=1: optional synthetic positive control only. Change every 12.34 to 12.35.
Unset or 0 leaves every value unchanged. Never use this probe on user data.
"""
import csv, hashlib, io, json, os, random, sys, threading, time, traceback, uuid
from decimal import Decimal
from pathlib import Path

ROOT = Path(os.environ["RR_ROOT"])
os.environ["FUND_DATA_DIR"] = str(ROOT / "data")
os.environ["FUNDS_TRACE_LICENSE_SECRET"] = "synthetic-regression-key-not-for-use"
sys.path.insert(0, os.getcwd())
_ids = random.Random(os.environ.get("RR_UUID_SEED", os.environ["RR_STEP"]))
uuid.uuid4 = lambda: uuid.UUID(int=_ids.getrandbits(128), version=4)  # one run, one set of IDs

ACCOUNTS, ROWS = int(os.environ.get("RR_ACCOUNTS", "40")), int(os.environ.get("RR_ROWS", "4700"))
from app import db  # noqa: E402
from app.main import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

GiB = 1024**3
duck = {"peak": 0, "spill": 0, "tags": None, "where": None, "run": True, "samples": 0, "limits": set()}


sampled = threading.Event()


def sampler():
    # Use the same storage configuration as the case. A mismatched reader
    # on DuckDB 2 fails to connect and would otherwise report a false zero.
    with db._connect(db.DB_PATH) as reader:
        while duck["run"]:
            duck["limits"].add(reader.execute("select current_setting('memory_limit')").fetchone()[0])
            rows = reader.execute("select tag, memory_usage_bytes, temporary_storage_bytes from duckdb_memory()").fetchall()
            total = sum(r[1] for r in rows)
            duck["spill"] = max(duck["spill"], sum(r[2] for r in rows))
            if total > duck["peak"]:
                duck["peak"] = total
                duck["tags"] = {r[0]: round(r[1] / 2**20) for r in rows if r[1] > 8 * 2**20}
                main = sys._current_frames().get(threading.main_thread().ident)
                duck["where"] = [f"{f.f_code.co_filename.split('/')[-1]}:{f.f_code.co_name}"
                                 for f, _ in traceback.walk_stack(main)][:6] if main else None
            duck["samples"] += 1
            sampled.set()
            time.sleep(0.1)


def measured(name, fn):
    duck.update(peak=0, spill=0, tags=None, where=None, samples=0, limits=set())
    sampled.clear()
    if not sampled.wait(timeout=10):
        raise RuntimeError("No valid memory samples")
    started = time.time()
    try:
        result = fn()
    except Exception as error:  # noqa: BLE001
        result = f"{type(error).__name__}: {str(error)[:300]}"
    print(json.dumps({"samples": duck["samples"], "observed_limits": sorted(duck["limits"]), "step": name, "seconds": round(time.time() - started, 1), "duckdb_peak_gib": round(duck["peak"] / GiB, 2),
                      "spill_gib": round(duck["spill"] / GiB, 3), "tags_mib": duck["tags"], "where": duck["where"],
                      "limit": db.q_raw("select memory_limit from pragma_database_size()")[0]["memory_limit"],
                      "result": result}, ensure_ascii=False, default=str), flush=True)
    return result


SUMMARIES = ["工资代发", "网银转账 往来款", "货款 合同编号SYN-HT-", "报销 差旅费 第三季度", "还款 SYN借据", "房租 季度付款", "退款"]


def ledgers():
    rng = random.Random(20261211)
    accounts = [f"SYN-OWN-{i:03d}" for i in range(ACCOUNTS)]
    names = {a: f"SYN户名{i:03d}有限公司" for i, a in enumerate(accounts)}
    rows = {a: [] for a in accounts}
    balances = {a: Decimal("100000.00") for a in accounts}
    amounts = ["100.00", "200.00", "500.00", "1000.00", "50.00", "12.34", "88.00", "3.50"]
    t0, n = 1_767_225_600, 0
    while min(len(v) for v in rows.values()) < ROWS:
        amount, stamp = rng.choice(amounts), t0 + n * 37
        n += 1
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(stamp))
        summary = rng.choice(SUMMARIES) + str(rng.randrange(10**6))
        if rng.random() < 0.003:
            payer, payee = rng.sample(accounts, 2)
            later = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(stamp + rng.choice([0, 30, 3600, 86400])))
            balances[payer] -= Decimal(amount)
            balances[payee] += Decimal(amount)
            rows[payer].append([when, payer, names[payer], "借", amount, str(balances[payer]), payee, names[payee], "SYN银行", summary])
            rows[payee].append([later, payee, names[payee], "贷", amount, str(balances[payee]), payer, names[payer], "SYN银行", summary])
        else:
            own = min(accounts, key=lambda a: (len(rows[a]), rng.random()))
            other, side = f"SYN-EXT-{rng.randrange(5000):05d}", rng.choice(["借", "贷"])
            balances[own] += Decimal(amount) if side == "贷" else -Decimal(amount)
            rows[own].append([when, own, names[own], side, amount, str(balances[own]), other, f"SYN对手{other[-5:]}",
                              "SYN他行", summary])
    return rows


def blob(items):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["交易时间", "本方账号", "本方户名", "借贷标志", "交易金额", "余额", "对方账号", "对方户名", "对方开户行", "摘要"])
    w.writerows(items)
    return out.getvalue().encode("utf-8-sig")


def upload(client, cid, name, content, mark=()):
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, content)}).json()
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": list(mark)}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    started = client.post(base + "/commit", json=body)
    assert started.status_code == 200, started.text
    while (job := client.get(base).json())["stage"] not in {"done", "error"}:
        time.sleep(0.05)
    assert job["stage"] == "done", job
    return job["result"]


def digest():
    """Per table, a digest of every row (columns of times and process-local fields left out)."""
    found = {}
    skip_tables = {"import_sessions", "case_rereads", "reread_folder_gc", "analysis_cache"}
    for (table,) in db.con().execute("select table_name from duckdb_tables() where not temporary and database_name=current_database() order by 1").fetchall():
        if table in skip_tables:
            continue
        columns = [name for (name,) in db.con().execute(
            "select column_name from duckdb_columns() where table_name=? and not (column_name like '%\\_at' escape '\\' or column_name in ('at','owner_token'))",
            [table]).fetchall()]
        if not columns:
            continue
        cols = ",".join(f'"{c}"' for c in columns)
        value = db.con().execute(f'select count(*), md5(coalesce(string_agg(h, \'\' order by h), \'\')) from (select md5(cast(row({cols}) as varchar)) h from "{table}")').fetchone()
        found[table] = f"{value[0]}:{value[1][:16]}"
    return found


def main():
    step = os.environ["RR_STEP"]
    change = os.environ.get("RR_CHANGE", "0")
    if change not in {"0", "1"}:
        raise ValueError("RR_CHANGE must be 0 (unchanged) or 1 (synthetic +0.01 control)")
    db.con()
    monitor = threading.Thread(target=sampler, daemon=True)
    monitor.start()
    client = TestClient(app)
    from app.services import upgrade_reread
    from app import analysis_snapshot, table_import
    if (memory := os.environ.get("RR_MEMORY")) is not None:
        db.con()
        db._engine_memory = int(float(memory) * GiB * 0.8) if float(memory) else None
    if step == "build":
        cid = int(client.post("/api/v1/cases", json={"name": "SYN RR validation"}).json()["id"])
        for index, (account, items) in enumerate(ledgers().items()):
            upload(client, cid, f"{account}.csv", blob(items), mark=[account] if index < 5 else [])
        ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? order by id limit 600", [cid])]
        for name, chunk in (("SYN canvas A", ids[:300]), ("SYN canvas B", ids[300:])):
            response = client.post("/api/canvases/from-flows", json={"case_id": cid, "name": name, "flow_ids": chunk, "snapshot": {}})
            assert response.status_code == 200, response.text
        groups = db.q_raw("""select g.group_key, list(m.flow_id order by m.flow_id) members from mirror_groups g
            join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
            where g.case_id=? and not g.oversize group by g.group_key order by g.group_key limit 3""", [cid])
        for group, verdict in zip(groups, ("same", "separate", "same")):
            response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
                "group_key": group["group_key"], "member_ids": [str(v) for v in group["members"]], "verdict": verdict,
                "analysis_revision": analysis_snapshot.revision(cid)})
            print(json.dumps({"verdict": verdict, "status": response.status_code}), flush=True)
        db.con().execute("checkpoint")
        print(json.dumps({"built": db.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"],
                          "candidates": None}), flush=True)
    cid = int(db.q_raw("select max(id) id from cases")[0]["id"])
    if step == "reread":
        print(json.dumps({"synthetic_amount_control": change == "1"}), flush=True)
        if change == "1":
            real = table_import._amount_field

            def read(row, candidates, name, issues):
                value = real(row, candidates, name, issues)
                return Decimal("12.35") if name == "amount" and value == Decimal("12.34") else value
            table_import._amount_field = read
        upgrade_reread.REREAD_GENERATION += 1
        outcome = measured("reread", lambda: upgrade_reread.reread_case(cid))
        status = db.q_raw("select state, summary_json from case_rereads where case_id=?", [cid])
        for item in status:
            if item["summary_json"]:
                summary = json.loads(item.pop("summary_json"))
                item["summary"] = {key: summary[key] for key in ("added", "removed", "changed", "total") if key in summary}
        print(json.dumps({"state": status}, default=str), flush=True)
    if step == "revert":
        revision = upgrade_reread.status(cid)["revert_revision"]
        if not revision:
            raise RuntimeError("No current synthetic revision to revert")
        state = measured("revert", lambda: upgrade_reread.revert(cid, expected_revision=revision)["state"])
        if state != "reverted" or upgrade_reread.status(cid)["state"] != "reverted":
            raise RuntimeError("Synthetic re-read was not reverted")
    if step == "ops":
        extra = [[time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(1_780_000_000 + n * 61)), "SYN-OWN-NEW", "SYN新户", "贷", "10.00",
                  str(Decimal("10.00") * (n + 1)), f"SYN-EXT-{n % 900:05d}", "SYN对手", "SYN他行", "SYN新增"] for n in range(3000)]
        receipt = measured("import 3000 rows", lambda: upload(client, cid, "SYN-OWN-NEW.csv", blob(extra))["batch_id"])
        group = db.q_raw("""select g.group_key, list(m.flow_id order by m.flow_id) members from mirror_groups g
            join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key
            where g.case_id=? and not g.oversize and g.verdict is null group by g.group_key order by g.group_key limit 1""", [cid])
        if group:
            measured("mirror verdict", lambda: client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
                "group_key": group[0]["group_key"], "member_ids": [str(v) for v in group[0]["members"]], "verdict": "separate",
                "analysis_revision": analysis_snapshot.revision(cid)}).status_code)
        measured("withdraw", lambda: client.delete(f"/api/v1/cases/{cid}/sources/{db.q_raw('select source_id from import_source_operations where case_id=? and batch_id=?', [cid, receipt])[0]['source_id']}/operation",
                                                   params={"expected_batch_id": str(receipt)}).status_code)
    duck["run"] = False
    monitor.join()
    # A step may leave the case's ledgers to be read and its tracing to be redrawn (the reading may ask for it)
    # in the background: exiting under either aborts the process.
    for name in ("ledger-identity", "trace-refresh"):
        for thread in threading.enumerate():
            if thread.name.startswith(name):
                thread.join()
    if os.environ.get("RR_DIGEST", "1") == "1":
        Path(os.environ.get("RR_DIGEST_FILE", str(ROOT / f"digest-{step}.json"))).write_text(json.dumps(digest(), indent=1, sort_keys=True))


main()
