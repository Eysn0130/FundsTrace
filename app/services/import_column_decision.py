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
import json

from app import db, table_import

from .cases import ServiceError

KEY = "_column_decision_v1"
VERSION = 1
DECIDED_BY = "two_plus_one"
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


def admit(case_id, import_id, session, request, choice, revision):
    """Freeze the staged choice `choice.receipt_id` of preview `revision` into `request`."""
    if revision is None:
        raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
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
    entry = {"member_path": scope["member_path"], "header_row": scope["header_row"],
             "field": staged["field"], "column": staged["column"], "heading_sha256": staged["heading_sha256"],
             "basis": VERIFIED if proved else CONFIRMED, "model_suggested": not proved,
             "decided_by": DECIDED_BY, "receipt_id": choice.receipt_id, "proof_kind": staged["proof"]["kind"],
             "decision": staged}
    current = request.get(KEY) or {}
    place = (entry["member_path"], entry["header_row"], entry["field"])
    kept = [item for item in current.get("decisions", ())
            if (item["member_path"], item["header_row"], item["field"]) != place]
    _store(request, [*kept, entry], list(current.get("superseded", ())))


def check_applied(request, plan):
    """Every frozen choice must be read as decided in its own region; otherwise nothing is frozen."""
    evidence = {(item.get("member_path"), item.get("header_row"), item.get("field"), item.get("column_index"),
                 item.get("basis"))
                for item in (plan or {}).get("mapping_evidence", ())}
    for entry in frozen(request):
        if (entry["member_path"], entry["header_row"], entry["field"], entry["column"], entry["basis"]) not in evidence:
            raise ServiceError(422, "column_decision_not_applied", "模型映射未能用于所指表区，请重新预览")


def mapping_without_frozen(request, mapping):
    """The request mapping with the frozen fields' own echo removed, so they keep their basis."""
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
