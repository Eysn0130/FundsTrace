"""The list of what one selection asked to import, kept from the moment it is chosen.

A selection of several files is imported one after another. Until a file's turn
comes the service has no session for it, so a stop in between used to lose the
rest without a trace. The list is written before the first file is read; each
entry then points at the import sessions made from it, and what it still owes
is derived from those sessions every time it is asked, never stored twice.

No bytes, parsing or money here: an entry names a file (or one folder group) by
its relative names, sizes and order. `import_intake_files.sha256/stored` and
`import_intake_sessions.part` are for continuing a stopped selection from a
kept copy; nothing writes them yet.
"""
import re
import uuid

from app import db
from . import imports
from .cases import ServiceError

_ID = re.compile(r"[0-9a-f]{32}")
MAX_ENTRIES = 1000  # in one call; a larger selection is listed in several
MAX_FILES = 1000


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
        return {"case_id": str(cid), "items": []}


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
        files = db.q_raw("select relative_name,size_bytes,modified_ms from import_intake_files where entry_id=? order by ordinal",
                         [entry["entry_id"]])
        items.append({"entry_id": entry["entry_id"], "group_id": entry["group_id"], "position": entry["position"],
                      "name": entry["name"], "directory": bool(entry["directory"]), "state": state,
                      "import_ids": [row["import_id"] for row in sessions],
                      "files": [{"relative_name": file["relative_name"], "size_bytes": file["size_bytes"],
                                 **({} if file["modified_ms"] is None else {"modified_ms": file["modified_ms"]})}
                                for file in files]})
    return {"case_id": str(cid), "items": items}
