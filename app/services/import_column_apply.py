"""Use 2+1 column suggestions that arrived after the import (the "确认后直接采用" entry).

The questions of an imported preview keep being answered (`import_queue`); the
user confirms the late suggestions of one source in its result, and this entry
reads the retained original again as an upload replacing that registration
(the confirmed review path of the upgrade re-read, `REREAD_REPLACES_KEY`):

1. Only a source read under this program's reading, previewed as a plain
   upload of its original, still active and retained.
2. The new preview, before any of the batch, must read the original as the
   import did: the same mode and mapping, previewed without the user (a manual
   layout, a hold or any other decision of the user's would need it again).
   Otherwise nothing is written and the reason is returned.
3. The column uses frozen in the import and the confirmed batch are staged on
   the new preview revision and frozen through the ordinary write entry, with
   every guard and the all-or-none rule.
4. When the batch is only the user's own confirmations, the import is
   committed at once (one click: the user confirmed these columns for this
   import). A column the models adopted on their own waits for the user's
   "导入" (AGENTS, the import exception). The old registration is replaced in
   the import's own write, so a failure leaves it as it was.

A failure before the commit retires the new session and its copy of the original.
"""
import json

from app import db

from . import import_column_decision, imports, upgrade_reread
from .cases import ServiceError
from .decisions import import_queue

ORIGIN = "late_answer_of"


def _old(case_id, import_id):
    with db._lock:
        rows = db.q_raw("""select s.* from import_sessions s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.import_id and o.active
            where s.case_id=? and s.import_id=? and s.stage='done' and s.source_state='retained'""",
                        [int(case_id), import_id])
        if not rows:
            raise ServiceError(404, "column_apply_source_missing", "这份导入已撤回或原件未留存，无法采用模型映射")
        old = rows[0]
        frozen = json.loads(old["request_json"] or "{}")
        if old["surface"] != "v1" or not imports.plain_upload_shape(old, frozen):
            raise ServiceError(409, "column_apply_unsupported", "此来源暂不支持采用晚到的模型映射")
        if frozen.get(imports.GENERATION_KEY, 0) < upgrade_reread.REREAD_GENERATION or any(
                row["import_id"] == import_id for row in upgrade_reread._eligible(int(case_id))):
            raise ServiceError(409, "column_apply_reread_first", "这份原件要先按新版本重读，再采用模型映射")
        revision = frozen.get(import_queue.COMMITTED_REVISION)
        if revision is None:
            raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
        return old, frozen, revision


def _late(case_id, import_id, revision, choices):
    """The staged suggestions of the imported preview the batch names, all of them or none."""
    rows = {row["position"]: json.loads(row["decision_json"]) for row in db.q_raw(
        """select position, decision_json from import_column_decisions
           where case_id=? and import_id=? and preview_revision=?""", [int(case_id), import_id, revision])}
    missing = [choice.receipt_id for choice in choices if choice.receipt_id not in rows]
    if missing:
        raise ServiceError(409, "column_apply_stale", "部分模型映射建议已失效，请刷新后再确认")
    if any(choice.rejected_by_user for choice in choices):
        raise ServiceError(422, "column_decision_invalid", "已入账来源的建议只能确认")
    return [(choice, rows[choice.receipt_id]) for choice in choices]


def _differs(old, frozen, preview):
    """Codes for how the new preview reads the original otherwise than the import did."""
    reasons = []
    if preview.get("mode") != frozen.get("mode") or preview.get("mapping") != frozen.get("mapping"):
        reasons.append("mapping_changed")
    if preview.get("automatic") is not True:
        reasons.append("needs_user")
    before = (json.loads(old["result_json"] or "{}").get("table_summary") or {}).get("accepted")
    after = (preview.get("table_summary") or {}).get("accepted")
    if before is None or str(before) != str(after):
        reasons.append("rows_changed")
    return reasons


def _restage(case_id, new_id, revision, sources):
    """Stage (decision, origin import, origin position) on the new preview; returns the new positions."""
    positions = []
    with db.transaction():
        for decision, origin, position in sources:
            staged = {**decision, "scope": {**decision["scope"], "preview_revision": revision},
                      "origin": {"import_id": origin, "position": position}}
            import_queue._stage(case_id, new_id, revision, position, staged)
            positions.append(position)
    return positions


def apply_sync(cancelled, case_id, import_id, choices):
    """Returns {"import_id", "committed", "preview", "changed"} for the replacing session."""
    from app.api.models import ColumnDecisionChoice, CommitRequest, RepreviewRequest

    old, frozen, revision = _old(case_id, import_id)
    batch = _late(case_id, import_id, revision, choices)
    earlier = import_column_decision.frozen(frozen)
    with imports._source(old, snapshot=True) as stream:
        preview = imports._upload_sync(cancelled, str(case_id), stream, old["filename"], old["surface"],
                                       replacing=frozenset({import_id}), review_of=import_id)
    new_id = preview["import_id"]
    try:
        imports.share_original(old, new_id)
        changed = _differs(old, frozen, preview)
        if "mapping_changed" in changed or "needs_user" in changed:
            # The user's own reading of the import cannot be reproduced here: nothing is kept.
            raise ServiceError(409, "column_apply_needs_review", "原件按当前读法与入账时不同，请撤回该文件后重新导入")
        new_revision = (preview.get("ready_evidence") or {}).get("revision")
        if new_revision is None:
            raise ServiceError(409, "column_apply_needs_review", "原件按当前读法与入账时不同，请撤回该文件后重新导入")
        sources = ([(entry["decision"], import_id, entry["receipt_id"]) for entry in earlier]
                   + [(decision, import_id, choice.receipt_id) for choice, decision in batch])
        _restage(case_id, new_id, new_revision, sources)
        confirmed = {choice.receipt_id: choice.confirmed_by_user for choice, _decision in batch}
        confirmed.update({entry["receipt_id"]: entry["basis"] == import_column_decision.CONFIRMED for entry in earlier})
        body = RepreviewRequest(mode=preview["mode"], mapping=preview["mapping"], ready_revision=new_revision,
                                column_decisions=[ColumnDecisionChoice(receipt_id=receipt, confirmed_by_user=mine)
                                                  for receipt, mine in confirmed.items()])
        second = imports.repreview(case_id, new_id, body)
        request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                      [new_id])[0]["request_json"] or "{}")
        agreed = any(entry["basis"] == import_column_decision.AGREED for entry in import_column_decision.frozen(request))
        if changed or agreed:
            # Rows read otherwise than the import (only the batch's columns may change them) or a
            # column the models adopted: the user looks before the import.
            return {"import_id": new_id, "committed": False, "preview": second, "changed": changed}
        ready = (second.get("ready_evidence") or {}).get("revision")
        imports.commit(case_id, new_id, CommitRequest(
            mode=second["mode"], mapping=second["mapping"], self_accounts=frozen.get("self_accounts") or [],
            mark_accounts=frozen.get("mark_accounts"), **({"ready_revision": ready} if ready else {})))
        return {"import_id": new_id, "committed": True, "preview": second, "changed": []}
    except BaseException:
        with db.transaction():
            # Only a session that never started its import: a started one is the import's own.
            if db.q_raw("select 1 from import_sessions where import_id=? and stage='ready'", [new_id]):
                upgrade_reread._retire(new_id)
        imports.purge_deleted_case_uploads()
        raise
