"""The list of what one selection asked to import, kept from the moment it is chosen.

A selection of several files is imported one after another. Until a file's turn
comes the service has no session for it, so a stop in between used to lose the
rest without a trace. The list is written before the first file is read; each
entry then points at the import sessions made from it, and what it still owes
is derived from those sessions every time it is asked, never stored twice.

No parsing or money here: an entry names a file (or one folder group) by its
relative names, sizes and order. So that a stopped selection can go on without
the user choosing the files again, the page also hands over each file's bytes
as soon as the list is kept; that copy lives under `import-queue/` only until
something was committed from the entry, and is given up rather than fill the
disk. Without a copy the entry is simply listed for the user to choose again.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import uuid

from app import db
from . import imports
from .cases import ServiceError

_ID = re.compile(r"[0-9a-f]{32}")
MAX_ENTRIES = 1000  # in one call; a larger selection is listed in several
MAX_FILES = 1000
# Kept copies of files still waiting, all cases together; and what must stay free once a copy is written,
# because its import then writes the retained original and its working files as well.
STAGED_LIMIT = 2 * 1024 ** 3
FREE_RESERVE = 1024 ** 3


def _root(create=False):
    root = Path(db.DATA_DIR).resolve() / "import-queue"
    if create:
        root.mkdir(exist_ok=True)
    if root.is_symlink() or (root.exists() and root.resolve() != root):
        raise ServiceError(409, "unsafe_upload_storage", "上传存储不可用，请联系维护人员")
    return root


def _kept(entry_id, ordinal=None):
    if not _ID.fullmatch(entry_id):
        raise _missing()
    folder = _root() / entry_id
    return folder if ordinal is None else folder / str(int(ordinal))


def _drop(entry_id):
    """Give up an entry's kept copy; the rows say so before the files go."""
    db.x("update import_intake_files set stored=false where entry_id=?", [entry_id])
    shutil.rmtree(_kept(entry_id), ignore_errors=True)


def sweep():
    """At start and after a removal: no copy outlives the entry that still needs it."""
    root = _root()
    if not root.exists():
        return
    with db.transaction():
        needed = {row["entry_id"] for row in db.q_raw(
            "select distinct f.entry_id from import_intake_files f join import_intake_entries e on e.entry_id=f.entry_id "
            "where f.stored and e.state<>'removed'")}
        for cid in {row["case_id"] for row in db.q_raw("select distinct case_id from import_intake_files where stored")}:
            needed -= {item["entry_id"] for item in _view(cid, "true", [], finished=True)["items"] if item["state"] != "missing"}
        for row in db.q_raw("select distinct entry_id from import_intake_files where stored"):
            if row["entry_id"] not in needed:
                db.x("update import_intake_files set stored=false where entry_id=?", [row["entry_id"]])
    for folder in root.iterdir():
        if folder.name not in needed:
            shutil.rmtree(folder, ignore_errors=True)
        else:
            for part in folder.glob("*.part"):
                part.unlink(missing_ok=True)


def _missing():
    return ServiceError(404, "import_intake_not_found", "这份导入清单已不存在")


def record(case_id, group_id, entries):
    """Keep the whole selection, in order. Repeating the same call changes nothing."""
    with db.transaction():
        cid = int(imports._cid(case_id))
        if not _ID.fullmatch(group_id or ""):
            raise ServiceError(422, "invalid_import_intake", "导入清单无效")
        other = db.q_raw("select 1 from import_material_groups where group_id=? and case_id<>? union all "
                         "select 1 from import_intake_entries where group_id=? and case_id<>? limit 1",
                         [group_id, cid, group_id, cid])
        if other:
            raise ServiceError(409, "material_group_case_mismatch", "导入批次不属于当前案件，请重新选择文件")
        known = {row["position"]: row["entry_id"] for row in db.q_raw(
            "select position,entry_id from import_intake_entries where group_id=?", [group_id])}
        if not entries or len(entries) > MAX_ENTRIES:
            raise ServiceError(422, "invalid_import_intake", "导入清单无效")
        if len({entry["position"] for entry in entries}) != len(entries):
            raise ServiceError(422, "invalid_import_intake", "导入清单无效")
        for entry in entries:
            if entry["position"] in known:
                continue
            files = entry["files"]
            if not files or len(files) > MAX_FILES or (len(files) > 1 and not entry["directory"]):
                raise ServiceError(422, "invalid_import_intake", "导入清单无效")
            entry_id = uuid.uuid4().hex
            db.x("insert into import_intake_entries(entry_id,case_id,group_id,position,name,directory,state,created_at) "
                 "values (?,?,?,?,?,?,'listed',?)",
                 [entry_id, cid, group_id, entry["position"], entry["name"], bool(entry["directory"]), imports._now()])
            for ordinal, file in enumerate(files):
                db.x("insert into import_intake_files(entry_id,case_id,ordinal,relative_name,size_bytes,modified_ms) "
                     "values (?,?,?,?,?,?)",
                     [entry_id, cid, ordinal, file["relative_name"], int(file["size_bytes"]), file.get("modified_ms")])
        positions = [entry["position"] for entry in entries]
        return _view(cid, f"group_id=? and position in ({','.join('?' * len(positions))})", [group_id, *positions], finished=True)


def _entry(cid, entry_id):
    rows = db.q_raw("select * from import_intake_entries where entry_id=? and case_id=?", [entry_id, cid])
    if not rows or rows[0]["state"] == "removed":
        raise _missing()
    return rows[0]


def bind(case_id, entry_id, import_ids, automatic):
    """Point an entry at the sessions its preview made, replacing an earlier attempt.

    The earlier sessions were previews nothing was committed from; they are
    discarded so that the same original cannot be confirmed a second time.
    A session something was committed from keeps its entry.
    """
    stale = []
    with db.transaction():
        cid = int(imports._cid(case_id))
        _entry(cid, entry_id)
        if not import_ids or len(set(import_ids)) != len(import_ids):
            raise ServiceError(422, "invalid_import_intake", "导入清单无效")
        marks = ",".join("?" * len(import_ids))
        found = db.q_raw(f"select import_id from import_sessions where case_id=? and surface='v1' and import_id in ({marks})",
                         [cid, *import_ids])
        taken = db.q_raw(f"select 1 from import_intake_sessions where entry_id<>? and import_id in ({marks}) limit 1",
                         [entry_id, *import_ids])
        if len(found) != len(import_ids) or taken:
            raise ServiceError(409, "import_intake_session_mismatch", "导入记录与这份清单不一致，请重新选择文件")
        previous = db.q_raw("select b.import_id,s.stage from import_intake_sessions b left join import_sessions s "
                            "on s.import_id=b.import_id and s.case_id=b.case_id where b.entry_id=?", [entry_id])
        if any(row["import_id"] not in import_ids and row["stage"] not in (None, "ready") for row in previous):
            raise ServiceError(409, "import_intake_committed", "这个文件已经开始导入，请从导入记录核对")
        stale = [row["import_id"] for row in previous if row["import_id"] not in import_ids and row["stage"] == "ready"]
        db.x("delete from import_intake_sessions where entry_id=?", [entry_id])
        for part, import_id in enumerate(import_ids):
            db.x("insert into import_intake_sessions(entry_id,case_id,part,import_id) values (?,?,?,?)",
                 [entry_id, cid, part, import_id])
        db.x("update import_intake_entries set automatic=? where entry_id=?", [bool(automatic), entry_id])
        value = _view(cid, "entry_id=?", [entry_id], finished=True)
    if stale:
        imports._discard_ready(stale)
    return value


def remove(case_id, entry_id):
    """The user took this file out of the selection: it is not owed any more."""
    with db.transaction():
        cid = int(imports._cid(case_id))
        _entry(cid, entry_id)
        db.x("update import_intake_entries set state='removed' where entry_id=?", [entry_id])
        _drop(entry_id)
        return {"case_id": str(cid), "items": []}


def release(case_id):
    """Drop the kept copies this case no longer needs: once a file's commit began, the import keeps its own original."""
    with db.transaction():
        cid = int(imports._cid(case_id))
        _release(cid)


def _release(cid):
    kept = {row["entry_id"] for row in db.q_raw("select distinct entry_id from import_intake_files where case_id=? and stored", [cid])}
    if not kept:
        return
    needed = {item["entry_id"] for item in _view(cid, "true", [], finished=True)["items"] if item["state"] == "missing"}
    for entry_id in kept - needed:
        _drop(entry_id)


def pending(case_id):
    """What earlier selections of this case still owe, oldest selection first."""
    with (db.read_lock() if db.in_read_snapshot() else db.transaction()):
        cid = int(imports._cid(case_id))
        return _view(cid, "true", [], finished=False)


def _view(cid, where, params, *, finished):
    # Lines every session of which was committed are left out in the query itself: a case keeps them for good.
    owed = "" if finished else (" and (not exists (select 1 from import_intake_sessions b where b.entry_id=e.entry_id) or exists ("
                                "select 1 from import_intake_sessions b join import_sessions s on s.import_id=b.import_id "
                                "and s.case_id=b.case_id where b.entry_id=e.entry_id and s.stage in ('ready','parsing','importing'))"
                                " or not exists (select 1 from import_intake_sessions b join import_sessions s on "
                                "s.import_id=b.import_id and s.case_id=b.case_id where b.entry_id=e.entry_id))")
    entries = db.q_raw(f"select * from import_intake_entries e where case_id=? and state<>'removed' and {where}{owed} "
                       "order by created_at,group_id,position", [cid, *params])
    items = []
    for entry in entries:
        sessions = db.q_raw("select b.import_id,s.stage,s.result_json from import_intake_sessions b join import_sessions s "
                            "on s.import_id=b.import_id and s.case_id=b.case_id where b.entry_id=? order by b.part",
                            [entry["entry_id"]])
        stages = [row["stage"] for row in sessions]
        # A preview nothing was ever committed from is still owed. A committed session is finished, being finished
        # by the start-up redo, or failed in the import records, where it already answers for itself. An archive
        # read as several batches is owed until each batch was committed: the rest wait in the import records.
        state = "missing" if not stages or all(stage == "ready" for stage in stages) else \
            "partial" if any(stage == "ready" for stage in stages) else \
            "working" if any(stage in ("parsing", "importing") for stage in stages) else "settled"
        if state == "settled" and not finished:
            continue
        files = db.q_raw("select relative_name,size_bytes,modified_ms,stored from import_intake_files where entry_id=? order by ordinal",
                         [entry["entry_id"]])
        items.append({"entry_id": entry["entry_id"], "group_id": entry["group_id"], "position": entry["position"],
                      "name": entry["name"], "directory": bool(entry["directory"]), "state": state,
                      "import_ids": [row["import_id"] for row in sessions],
                      # A copy of every file is kept: the entry can go on without being chosen again.
                      "staged": state == "missing" and bool(files) and all(file["stored"] for file in files),
                      "files": [{"relative_name": file["relative_name"], "size_bytes": file["size_bytes"],
                                 **({} if file["modified_ms"] is None else {"modified_ms": file["modified_ms"]})}
                                for file in files]})
    return {"case_id": str(cid), "items": items}


def _unavailable():
    return ServiceError(507, "import_staging_unavailable", "暂存空间不足，文件将直接读取")


async def store(case_id, entry_id, ordinal, chunks):
    """Keep one listed file's bytes. Refused, never forced, when room is short: the import then reads the file
    directly as it always did, and only the automatic continuation after a stop is lost for it."""
    with db.transaction():
        cid = int(imports._cid(case_id))
        _entry(cid, entry_id)
        rows = db.q_raw("select size_bytes,stored from import_intake_files where entry_id=? and ordinal=?", [entry_id, ordinal])
        if not rows:
            raise _missing()
        size = rows[0]["size_bytes"]
        if rows[0]["stored"] and _kept(entry_id, ordinal).is_file():
            return {"case_id": str(cid), "entry_id": entry_id, "ordinal": ordinal, "stored": True}
        _release(cid)
        held = db.q_raw("select coalesce(sum(size_bytes),0) n from import_intake_files where stored")[0]["n"]
    folder = _root(create=True) / entry_id
    if size > imports._max_upload or held + size > STAGED_LIMIT or shutil.disk_usage(_root()).free < 3 * size + FREE_RESERVE:
        raise _unavailable()
    folder.mkdir(exist_ok=True)
    target, partial = _kept(entry_id, ordinal), folder / f"{int(ordinal)}.part"
    digest, written = hashlib.sha256(), 0
    try:
        with open(partial, "wb") as file:
            async for block in chunks:
                written += len(block)
                if written > size:
                    break
                digest.update(block)
                file.write(block)
            file.flush()
            os.fsync(file.fileno())
        if written != size:
            # Not the file that was listed: it changed, or the transfer was cut short.
            raise ServiceError(409, "import_intake_file_changed", "文件在选定后发生了变化，请重新选择")
        os.replace(partial, target)
    except OSError:
        partial.unlink(missing_ok=True)
        raise _unavailable() from None
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    with db.transaction():
        if not db.q_raw("select 1 from import_intake_entries where entry_id=? and case_id=? and state<>'removed'", [entry_id, cid]):
            target.unlink(missing_ok=True)
            raise _missing()
        db.x("update import_intake_files set stored=true,sha256=? where entry_id=? and ordinal=?", [digest.hexdigest(), entry_id, ordinal])
    return {"case_id": str(cid), "entry_id": entry_id, "ordinal": ordinal, "stored": True}


def claim(case_id, entry_id):
    """The kept files of an entry whose turn has come, or the reason it must wait.

    Imports of one case are committed in the order they were chosen: a later
    file is not even previewed while an earlier commit of the case is running
    (the start-up redo included), because what a preview holds back and what a
    commit counts as a duplicate both depend on what was booked before it.
    """
    with db.transaction():
        cid = int(imports._cid(case_id))
        entry = _entry(cid, entry_id)
        view = _view(cid, "group_id=?", [entry["group_id"]], finished=True)["items"]
        mine = next(item for item in view if item["entry_id"] == entry_id)
        if mine["state"] != "missing":
            raise ServiceError(409, "import_intake_committed", "这个文件已经开始导入，请从导入记录核对")
        if not mine["staged"]:
            raise ServiceError(409, "import_intake_not_staged", "这个文件需要重新选择")
        if db.q_raw("select 1 from import_sessions where case_id=? and stage in ('parsing','importing') limit 1", [cid]) or any(
                item["state"] == "working" or item["state"] == "missing" and item["staged"] and not item["import_ids"]
                for item in view if item["position"] < mine["position"]):
            raise ServiceError(409, "import_intake_wait", "前一个文件尚未导完")
        return entry, [(file["relative_name"], _kept(entry_id, ordinal)) for ordinal, file in enumerate(mine["files"])]


def forget(case_id, entry_id):
    """Give up an entry's kept copy at the user's word; the entry stays listed, to be chosen again."""
    with db.transaction():
        cid = int(imports._cid(case_id))
        _entry(cid, entry_id)
        _drop(entry_id)
        return _view(cid, "true", [], finished=False)


def refused(case_id, entry_id):
    """The kept copy could not be read as a statement: the entry stays listed, to be chosen again or removed."""
    with db.transaction():
        _drop(entry_id)
