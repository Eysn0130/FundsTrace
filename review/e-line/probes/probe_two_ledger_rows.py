"""Where _two_ledger_rows runs out of memory once identities stand (E line, for the F line).

usage: FUND_DATA_DIR=<copy of a data dir whose case was read> python probe_two_ledger_rows.py <code root> <GiB> [case_id]

Runs the two queries of mirror_pairs._two_ledger_rows (rule path) alone, outside any write, with the
case's identities as stored. Prints counts, seconds and the engine's peak only; no record value.
Run once on a copy read with identities standing and once on one read with FUND_LEDGER_IDENTITY=off:
alone, under the same budget, it tells whether the query itself grew or what the transaction
before it held.
"""
import sys, threading, time
root, cap = sys.argv[1], float(sys.argv[2])
sys.path.insert(0, root)
from app import db, mirror_pairs
db.con(); db._set_memory_limit(db.con(), int(cap * 1024**3))
cid = int(sys.argv[3]) if len(sys.argv) > 3 else db.q_raw("select max(id) i from cases")[0]["i"]
peak = [0]
stop = threading.Event()


def watch():
    reader = db.con().cursor()
    while not stop.wait(0.2):
        try:
            peak[0] = max(peak[0], reader.execute(
                "select coalesce(sum(memory_usage_bytes),0) from duckdb_memory()").fetchone()[0])
        except Exception:
            pass


def run(label):
    peak[0] = 0
    begun = time.monotonic()
    calls = []
    inner = db.q_raw

    def counted(sql, params=None, **kw):
        started = time.monotonic()
        rows = inner(sql, params, **kw)
        calls.append((len(rows), round(time.monotonic() - started, 1), peak[0] // 2**20))
        return rows
    db.q_raw = counted
    try:
        rows = mirror_pairs._two_ledger_rows(cid, None, cross_basis=False)
        print(label, "rows", len(rows), "queries (rows, s, engine MB)", calls, "total",
              round(time.monotonic() - begun, 1), "s", flush=True)
    except Exception as error:
        print(label, "FAILED after", round(time.monotonic() - begun, 1), "s:", type(error).__name__,
              "queries so far", calls, "engine peak MB", peak[0] // 2**20, flush=True)
    finally:
        db.q_raw = inner


threading.Thread(target=watch, daemon=True).start()
print("state", db.q_raw("select policy from ledger_identity_state where case_id=?", [cid]))
for table in ("ledger_identities", "ledger_leg_folds", "same_side_folds"):
    print(table, db.q_raw(f"select count(*) n from {table} where case_id=?", [cid])[0]["n"])
run("standing")
stop.set()
