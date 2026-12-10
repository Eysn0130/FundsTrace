"""Freeze a staged 2+1 column use into one import session (the import write-back entry).

The import queue stages model column choices beside a ready preview
(`decisions/import_queue.py`, table `import_column_decisions`). A choice enters
the session only through a repreview of that same preview revision:

- a choice proved against the whole column (`admission` "auto") enters as
  `model_verified`;
- an unproved choice enters only when the user confirms it in its mapping cell
  (`confirmed_by_user`), as the user's own choice (`manual_override`, marked
  `model_suggested`).

The frozen choice is replayed by every later parse of the session (repreview,
the reading gate, the import task and a same-version redo), with no model
call. It fills only a field the rules left without a candidate, in the one
region it was decided for, and passes every guard a mapped column passes
(`table_import._inject_model_columns`). A program update never replays it: the
redo of a proved choice waits for the user (`imports._fresh_upload_reproduces`);
a choice the user confirmed follows the rules of a manual mapping.
"""
from datetime import datetime, timezone
import json

from app import db, table_import

from .cases import ServiceError

KEY = "_column_decision_v1"
VERSION = 1
DECIDED_BY = "two_plus_one"
# Offered again from the user's own earlier confirmation under the same heading row.
REMEMBERED = "remembered_confirmation"
REMEMBERED_BY = "user_memory"
VERIFIED = table_import.MODEL_COLUMN_BASIS
CONFIRMED = "manual_override"


def frozen(request):
    """The session's frozen column uses."""
    return list((request.get(KEY) or {}).get("decisions", ()))


def needs_proof(request):
    """Whether a frozen choice stands on a model proof, which a program update must not replay.
    A choice the user confirmed is the user's own, as a manual mapping is."""
    return any(entry["basis"] == VERIFIED for entry in frozen(request))


def regions(request):
    """The parse input: {(member_path, header_row): {field: (column, basis)}}, or None."""
    chosen = {}
    for entry in frozen(request):
        chosen.setdefault((entry["member_path"], entry["header_row"]), {})[entry["field"]] = (
            entry["column"], entry["basis"])
    return chosen or None


def _store(request, decisions, superseded):
    if decisions or superseded:
        request[KEY] = {"version": VERSION, "decisions": decisions, "superseded": superseded}
    else:
        request.pop(KEY, None)


def supersede(request):
    """The user changed the mapping, the layout or a column's use: frozen choices stop applying."""
    current = request.get(KEY) or {}
    decisions = list(current.get("decisions", ()))
    if decisions:
        _store(request, [], [*current.get("superseded", ()), *decisions][-64:])
        # A confirmation the user went back on is not offered again.
        for entry in decisions:
            if header := entry["decision"].get("header_sha256"):
                db.x("delete from import_column_memory where header_sha256=? and field=? and column_number=?",
                     [header, entry["field"], entry["column"]])


def admit(case_id, import_id, session, request, choices, revision):
    """Freeze the staged choices of preview `revision` into `request`, all or none."""
    if revision is None:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    entries = [_entry(case_id, import_id, session, choice, revision) for choice in choices]
    places = {(entry["member_path"], entry["header_row"], entry["field"]) for entry in entries}
    if len(places) != len(entries):
        raise ServiceError(422, "column_decision_invalid", "同一映射格只能确认一项建议")
    current = request.get(KEY) or {}
    decisions = [item for item in current.get("decisions", ())
                 if (item["member_path"], item["header_row"], item["field"]) not in places] + entries
    columns = [(item["member_path"], item["header_row"], item["column"]) for item in decisions]
    if len(set(columns)) != len(columns):
        raise ServiceError(422, "column_decision_invalid", "同一原列不能确认为两种用途")
    _store(request, decisions, list(current.get("superseded", ())))
    for entry in entries:
        if entry["basis"] == CONFIRMED and entry["decision"].get("header_sha256"):
            _remember(entry)


def _remember(entry):
    """The user's confirmation, for a later preview with the same heading row (in the repreview's transaction)."""
    db.x("""insert into import_column_memory(header_sha256, field, column_number, heading_sha256, confirmed_at)
            values (?,?,?,?,?) on conflict (header_sha256, field) do update set column_number=excluded.column_number,
            heading_sha256=excluded.heading_sha256, confirmed_at=excluded.confirmed_at""",
         [entry["decision"]["header_sha256"], entry["field"], entry["column"], entry["heading_sha256"],
          datetime.now(timezone.utc).replace(tzinfo=None)])


def memory():
    """What this machine remembers, newest first: digests, fields and column numbers only."""
    return [{"header_sha256": row["header_sha256"], "field": row["field"], "column": row["column_number"],
             "heading_sha256": row["heading_sha256"], "confirmed_at": row["confirmed_at"].isoformat() + "Z"}
            for row in db.q_raw("""select * from import_column_memory order by confirmed_at desc, header_sha256, field""")]


def forget(header_sha256, field):
    """Forget one remembered confirmation. False when there was none."""
    with db.transaction() as con:
        found = con.execute("select count(*) from import_column_memory where header_sha256=? and field=?",
                            [header_sha256, field]).fetchone()[0]
        con.execute("delete from import_column_memory where header_sha256=? and field=?", [header_sha256, field])
    return bool(found)


def _entry(case_id, import_id, session, choice, revision):
    rows = db.q_raw("""select preview_revision, decision_json from import_column_decisions
                       where case_id=? and import_id=? and position=?""",
                    [int(case_id), import_id, choice.receipt_id])
    if not rows:
        raise ServiceError(422, "column_decision_invalid", "没有这项模型映射建议，请重新预览")
    staged = json.loads(rows[0]["decision_json"])
    scope = staged["scope"]
    if rows[0]["preview_revision"] != revision or scope["preview_revision"] != revision:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
    if scope["source_sha256"] != session["sha256"] or staged["field"] not in table_import.MODEL_COLUMN_FIELDS:
        raise ServiceError(422, "column_decision_invalid", "模型映射建议与本次原件不符")
    proved = staged["proof"]["kind"] != "none" and staged["admission"] == "auto"
    if not proved and choice.confirmed_by_user is not True:
        raise ServiceError(422, "column_decision_unproven", "这项模型映射尚未核证，请在映射格确认后使用")
    remembered = staged["basis"] == REMEMBERED
    return {"member_path": scope["member_path"], "header_row": scope["header_row"],
            "field": staged["field"], "column": staged["column"], "heading_sha256": staged["heading_sha256"],
            "basis": VERIFIED if proved else CONFIRMED, "model_suggested": not (proved or remembered),
            "decided_by": REMEMBERED_BY if remembered else DECIDED_BY, "receipt_id": choice.receipt_id,
            "proof_kind": staged["proof"]["kind"], "decision": staged}


def check_applied(request, plan):
    """Every frozen choice must be read as decided in its own region; otherwise nothing is frozen."""
    evidence = {(item.get("member_path"), item.get("header_row"), item.get("field"), item.get("column_index"),
                 item.get("basis"))
                for item in (plan or {}).get("mapping_evidence", ())}
    for entry in frozen(request):
        if (entry["member_path"], entry["header_row"], entry["field"], entry["column"], entry["basis"]) not in evidence:
            raise ServiceError(422, "column_decision_not_applied", "模型映射未能用于所指表区，请重新预览")


def mapping_without_frozen(request, mapping):
    """The request mapping with the frozen fields' own echo removed, so they keep their basis.

    Defensive: a changed mapping supersedes the frozen choices first, and a
    session mapped by hand asks no questions; an echo of the same mapping is
    not passed to the parser at all."""
    chosen = {entry["field"] for entry in frozen(request)}
    return {field: column for field, column in mapping.items() if field not in chosen}


def receipt(request):
    """Codes only, for the source's receipt and the staged view."""
    return [{"field": entry["field"], "member_path": entry["member_path"], "header_row": entry["header_row"],
             "column": entry["column"], "basis": entry["basis"], "model_suggested": entry["model_suggested"],
             "decided_by": entry["decided_by"], "proof_kind": entry["proof_kind"]}
            for entry in frozen(request)]


def listed(request):
    """Frozen and superseded choices in the staged view's shape."""
    current = request.get(KEY) or {}
    return [{"position": entry["receipt_id"], **entry["decision"], "status": status}
            for status, items in (("frozen", current.get("decisions", ())),
                                  ("superseded", current.get("superseded", ())))
            for entry in items]
