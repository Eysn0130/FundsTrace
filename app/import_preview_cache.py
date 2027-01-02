"""One process-owned pure parser result, kept while its preview is read, and a smaller one beside it for a short time;
never a durable receipt.

Only a byte-identical plan before and after case-bound preview is eligible.
Taking ownership is destructive. Missing entries recompute; corrupt entries
fail closed. No plan is loaded or replayed after process restart.
"""
import atexit
import hashlib
import json
import os
import shutil
import stat
import threading
import time

from . import import_staging, write_resources

# Kept this long whatever the computer has left. Reading a preview through takes longer: a computer with room keeps the
# result on, and looks again each time whether it still has the room, for models or another program may need it.
TTL_SECONDS = 60
KEPT_SECONDS = 30 * 60
ROOMY_BYTES = 24 * 1000 ** 3  # What a computer sold with 24 GB reports, less than 24 GiB, is enough.
SPARE_BYTES = 6 * 1024 ** 3
_lock = threading.Lock()
_slot = _beside = None


def close(parsed):
    if parsed is not None:
        for name in ("table_plan", "feedback_plan"):
            plan = parsed[0].attrs.get(name)
            if plan is not None:
                for field in ("_details_pool", "_plan_store"):
                    owner = plan.pop(field, None)
                    if owner is not None:
                        owner.close()


def stamp(parsed):
    """Hash complete persisted payloads and all effective in-memory metadata."""
    frame, sheet, mode, mapping, rows, stats = parsed
    plan = frame.attrs.get("table_plan")
    if plan is None or "_plan_store" not in plan:
        return None
    store = plan["_plan_store"]
    sequences = ("records", "rows", "cancelled_rows", "cancellations")
    if rows is not plan.get("rows"):
        return None
    for kind in sequences:
        if kind not in plan:
            if kind in ("records", "rows") or store._counts.get(kind, 0):
                return None
        elif (not isinstance(plan[kind], import_staging.StagedSequence)
              or plan[kind].store is not store or plan[kind].kind != kind):
            return None
    store.flush()
    store._con.commit()
    # Number cells, complete members and the imported files it repeats are what one binding read
    # from the case; every binding pops and reads them again
    # (import_posting_overlap.held_rows, evidence_resolution.repeated_members), so they are no part of the parse.
    from .evidence_resolution import MEMBER_REPEATS
    from .services.import_posting_overlap import NUMBER_CELLS, NUMBER_MEMBERS
    metadata = {key: value for key, value in plan.items()
                if key not in (*sequences, "_plan_store", "_details_pool", NUMBER_CELLS, NUMBER_MEMBERS, MEMBER_REPEATS)}
    metadata.update(_present_sequences=tuple(kind for kind in sequences if kind in plan),
                    _frame_columns=list(frame.columns), _sheet=sheet, _mode=mode, _mapping=mapping,
                    _stats=stats, _counts=store._counts, _ends=store._ends,
                    _member_details=store._member_details, _details_version=store._details_version,
                    _frame_attrs={key: value for key, value in frame.attrs.items() if key != "table_plan"})
    encoded = import_staging._encode_value(metadata)
    if len(encoded) > 16 * 1024 * 1024:
        return None
    path = store._con.execute("pragma database_list").fetchone()[2]
    content, same_file = _read_scratch(path)
    # exFAT, FAT32 and network volumes round a fresh file's times when it reaches the disk
    # and may number the same file anew: there the bytes themselves say whether it changed.
    if not same_file and _read_scratch(path)[0] != content:
        raise ValueError("preview scratch changed while reading")
    return hashlib.sha256(encoded + content).digest()


def _read_scratch(path):
    """(digest of the scratch file, whether its number, size and time stayed the same while it was read)."""
    digest, size = hashlib.sha256(), 0
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > import_staging.MAX_SPOOL_BYTES:
            raise ValueError("invalid preview scratch file")
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
        after = os.fstat(stream.fileno())
        current = os.stat(path, follow_symlinks=False)
    if size != before.st_size or size != after.st_size or size != current.st_size or not stat.S_ISREG(current.st_mode):
        raise ValueError("preview scratch changed while reading")
    return digest.digest(), (before.st_mtime_ns == after.st_mtime_ns
                             and (before.st_dev, before.st_ino) == (current.st_dev, current.st_ino))


def key(session, profile, overrides):
    # Frozen column uses, units and day orders change what the same original reads as.
    request = json.loads(session.get("request_json") or "{}")
    return tuple(session.get(field) for field in (
        "import_id", "case_id", "surface", "filename", "suffix", "sha256", "size_bytes",
        "mode", "mapping_json", "columns_json")) + (profile, overrides,
            request.get("reference_policy"),
            json.dumps(request.get("_column_decision_v1"), sort_keys=True),
            json.dumps(request.get("_direction_values_v1"), sort_keys=True),
            json.dumps(request.get("_party_columns_v1"), sort_keys=True),
            json.dumps(request.get("_member_mappings_v1"), sort_keys=True),
            json.dumps(request.get("_row_directions_v1"), sort_keys=True))


def _give_up(which):
    """Close the kept results this holds for; the caller holds the lock. A slot never names a closed result."""
    global _slot, _beside
    for entry in (_slot, _beside):
        if entry is not None and which(entry):
            if entry is _slot:
                _slot = None
            else:
                _beside = None
            entry[3].cancel()
            close(entry[1])


def discard(import_id=None):
    with _lock:
        _give_up(lambda entry: import_id is None or entry[0][0] == import_id)


def holds(cache_key):
    """Whether the sealed preview for this exact session reading is still owned here."""
    with _lock:
        return any(entry is not None and entry[0] == cache_key for entry in (_slot, _beside))


def _scratch(parsed):
    return parsed[0].attrs["table_plan"]["_plan_store"]._con.execute("pragma database_list").fetchone()[2]


def _roomy(parsed):
    """Whether the computer can go on keeping this result without anything else going short of memory or disk."""
    try:
        total, free = write_resources.total_bytes(), write_resources.available_bytes()
        return (total is not None and total >= ROOMY_BYTES and free is not None and free >= SPARE_BYTES
                and shutil.disk_usage(os.path.dirname(_scratch(parsed))).free >= SPARE_BYTES)
    except Exception:  # A question that cannot be answered ends the keeping, never the program.
        return False


def _larger(kept, parsed):
    """Whether the kept result's file is the larger one, which takes longer to read again."""
    try:
        return os.path.getsize(_scratch(kept)) > os.path.getsize(_scratch(parsed))
    except Exception:
        return False


def make_way():
    """Before another file is read: a computer without room gives up first what it kept."""
    with _lock:
        _give_up(lambda entry: entry is _beside or not _roomy(entry[1]))


def _watch(parsed, until):
    # The identity token prevents a delayed timer from evicting a replacement.
    timer = threading.Timer(TTL_SECONDS, _expire, args=(parsed, until))
    timer.daemon = True
    timer.start()
    return timer


def retain(cache_key, parsed, original_stamp):
    global _slot, _beside
    if original_stamp is None or stamp(parsed) != original_stamp:
        return False
    with _lock:
        _give_up(lambda entry: entry is _beside or entry[0][0] == cache_key[0])
        if _slot is not None and _larger(_slot[1], parsed) and _roomy(_slot[1]):
            # A smaller file read while the larger one waits is kept beside it, for the short time only.
            _beside = cache_key, parsed, original_stamp, _watch(parsed, 0)
            return True
        _give_up(lambda entry: True)
        _slot = cache_key, parsed, original_stamp, _watch(parsed, time.monotonic() + KEPT_SECONDS)
    return True


def _expire(parsed, until=0):
    global _slot
    with _lock:
        if _slot is not None and _slot[1] is parsed and time.monotonic() < until and _roomy(parsed):
            try:
                _slot = *_slot[:3], _watch(parsed, until)
                return
            except RuntimeError:  # No thread left to watch it.
                pass
        _give_up(lambda entry: entry[1] is parsed)


def take(cache_key):
    global _slot, _beside
    with _lock:
        if _slot is not None and _slot[0] == cache_key:
            (_key, parsed, original_stamp, timer), _slot = _slot, None
        elif _beside is not None and _beside[0] == cache_key:
            (_key, parsed, original_stamp, timer), _beside = _beside, None
        else:
            return None
        timer.cancel()
    try:
        if stamp(parsed) != original_stamp:
            raise ValueError("preview scratch failed integrity verification")
    except BaseException:
        close(parsed)
        raise
    parsed[0].attrs["table_plan"]["_plan_store"].seal = original_stamp
    return parsed


def unchanged(parsed):
    """Whether a plan given back by ``take`` still is, byte for byte, the one its preview compared with the case."""
    plan = parsed[0].attrs.get("table_plan")
    store = plan.get("_plan_store") if plan is not None else None
    try:
        return store is not None and store.seal is not None and stamp(parsed) == store.seal
    except (OSError, ValueError):
        return False  # Not proven: the caller compares again.


atexit.register(discard)
