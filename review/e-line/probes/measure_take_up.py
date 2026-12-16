"""Time and memory of one enabled read of the latest case, step by step (E line).

Prints counts and timings only; the rebuild before the read is not timed.
usage: FUND_DATA_DIR=<copy of the data dir> python measure3.py <code root> <GiB>
Prints counts and timings only.
"""
import sys, time, resource
root, cap = sys.argv[1], float(sys.argv[2])
sys.path.insert(0, root)
from app import account_identity as a, account_keys, db, event_resolution as e, mirror_pairs, same_side_pairs
db.HEADROOM_CAP = int(cap * 1024**3)
if cap < 2:
    db.con(); db._set_memory_limit(db.con(), int(cap * 1024**3))
cid = db.q_raw("select max(id) i from cases")[0]["i"]
# Hide the identities as a write does, deriving the case as written in the same transaction (never
# delete the state row alone: that leaves what was derived under the identities standing).
with db.transaction():
    db.x("update ledger_identity_state set print='' where case_id=?", [cid])  # as if the write touched them
    e.rebuild(cid, force_full=True)
a.stop(600)  # the read is timed below, not by the worker the rebuild queued


def wrap(module, name):
    inner = getattr(module, name)
    def timed(*args, **kw):
        begun = time.monotonic()
        try:
            return inner(*args, **kw)
        finally:
            used = db.q_raw("select coalesce(sum(memory_usage_bytes),0) b from duckdb_memory()")[0]["b"] // 2**20
            print(f"{module.__name__}.{name} {time.monotonic() - begun:.1f} s; engine now {used} MB;"
                  f" rss peak {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB", flush=True)
    setattr(module, name, timed)


for module, name in ((a, "_coinciding"), (a, "_joined"), (a, "_leg_folds"), (a, "refresh"), (a, "_take_up"),
                     (account_keys, "refresh"), (e, "_rebuild_events"), (same_side_pairs, "rebuild"),
                     (mirror_pairs, "rebuild")):
    wrap(module, name)
begun = time.monotonic()
try:
    a._read(cid)
    print("done", round(time.monotonic() - begun, 1), "s")
except Exception as error:
    print("FAILED after", round(time.monotonic() - begun, 1), "s:", type(error).__name__, str(error)[:300])
print("rss peak MB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024)
