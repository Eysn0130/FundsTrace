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

from . import import_column_decision, import_value_answers, imports, upgrade_reread
from .cases import ServiceError
from .decisions import import_agreement, import_queue

# The user's own decisions in an import's request that a plain preview does not
# reproduce and this entry does not replay: the source then needs the user.
# Every request key that records a user's own decision belongs here: the entry cannot replay one.
_USER_DECISIONS = ("_source_column_edits_v1", "_owner_selected_posting_rows_v1", "_ordinary_book_direction_receipt",
                   "_confirmed_layout_v1", "_trial_layout_decision_v1", "reference_policy",
                   "_source_posting_holds_v1", "_manual_mapping_evidence_v1")


def _old(case_id, import_id):
    with db._lock:
        rows = db.q_raw("""select s.*,o.batch_id active_batch_id from import_sessions s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.import_id and o.active
            where s.case_id=? and s.import_id=? and s.stage='done' and s.source_state='retained'""",
                        [int(case_id), import_id])
        if not rows:
            raise ServiceError(404, "column_apply_source_missing", "这份导入已撤回或原件未留存，无法采用映射")
        old = rows[0]
        frozen = json.loads(old["request_json"] or "{}")
        if old["surface"] != "v1" or not imports.plain_upload_shape(old, frozen):
            raise ServiceError(409, "column_apply_unsupported", "此来源暂不支持采用晚到的映射")
        if any(frozen.get(key) for key in _USER_DECISIONS):
            raise ServiceError(409, "column_apply_needs_review", "这份导入含有你手动确认过的读法，请撤回该文件后重新导入")
        if db.q_raw("""select 1 from import_sessions where case_id=? and stage in ('parsing', 'importing')
                       and json_extract_string(request_json, '$.' || ?)=?""",
                    [int(case_id), imports.REREAD_REPLACES_KEY, import_id]):
            raise ServiceError(409, "column_apply_in_progress", "这份文件正在按确认的映射重新入账，请稍候")
        if frozen.get(imports.GENERATION_KEY, 0) < upgrade_reread.REREAD_GENERATION or any(
                row["import_id"] == import_id for row in upgrade_reread._eligible(int(case_id))):
            raise ServiceError(409, "column_apply_reread_first", "这份原件要先按新版本重读，再采用映射")
        revision = frozen.get(import_queue.COMMITTED_REVISION)
        if revision is None:
            raise ServiceError(409, "ready_evidence_stale", "原件核对对应的预览已更新，请重新预览")
        return old, frozen, revision


def _late(session, revision, choices):
    """The staged suggestions of the imported preview the batch names, all of them or none."""
    selected = {choice.receipt_id for choice in choices}
    rows = {row["position"]: import_column_decision.suggestion(
        session, revision, row["position"], json.loads(row["decision_json"])) for row in db.q_raw(
        """select position, decision_json from import_column_decisions
           where case_id=? and import_id=? and preview_revision=?""",
        [session["case_id"], session["import_id"], revision]) if row["position"] in selected}
    if any(not rows.get(position) for position in selected):
        raise ServiceError(409, "column_apply_stale", "部分映射建议已失效，请刷新后再确认")
    if any(choice.rejected_by_user for choice in choices):
        raise ServiceError(422, "column_decision_invalid", "已入账来源的建议只能确认")
    # A suggestion the models did not adopt needs the user before a replacement is prepared.
    if any(not choice.confirmed_by_user and rows[choice.receipt_id]["admission"] != "auto"
           for choice in choices):
        raise ServiceError(422, "column_decision_unproven", "这项映射尚未核证，请在映射格确认后使用")
    return [(choice, rows[choice.receipt_id]) for choice in choices]


def _needs_review():
    return ServiceError(409, "column_apply_needs_review", "原件按当前读法与入账时不同，请撤回该文件后重新导入")


def _rows_changed(old, preview):
    """["rows_changed"] when the preview prepares another number of rows than the import did."""
    before = (json.loads(old["result_json"] or "{}").get("table_summary") or {}).get("accepted")
    after = (preview.get("table_summary") or {}).get("accepted")
    return [] if before is not None and str(before) == str(after) else ["rows_changed"]


def _freeze(case_id, new_id, preview, items, origin, *, replay_frozen=False):
    """Stage (decision, receipt, confirmed) on the preview's revision and freeze them through the write entry."""
    from app.api.models import ColumnDecisionChoice, RepreviewRequest

    # A source no heading was recognised in shows no revision: its session keeps the one it was read under.
    revision = (preview.get("ready_evidence") or {}).get("revision") or import_queue._stored_revision(
        imports._session(case_id, new_id))
    if revision is None:
        raise _needs_review()
    # Replaying a user's own confirmation never transfers the automatic
    # authority of the old preview into this replacement.
    _restage(case_id, new_id, revision, [
        (import_agreement.current(decision, ready=False) if mine and decision["field"] == "summary" else decision,
         origin, receipt) for decision, receipt, mine in items])
    return imports.repreview(case_id, new_id, RepreviewRequest(
        mode=preview["mode"], mapping=preview["mapping"], ready_revision=revision,
        column_decisions=[ColumnDecisionChoice(receipt_id=receipt, confirmed_by_user=mine)
                          for _decision, receipt, mine in items]), replay_frozen=replay_frozen)


def _replay_answers(case_id, new_id, preview, answers):
    """Give the new preview the answers the user gave the import, through the entry that took them."""
    from app.api.models import RegionValue, RepreviewRequest

    revision = (preview.get("ready_evidence") or {}).get("revision")
    if revision is None:
        raise _needs_review()
    return imports.repreview(case_id, new_id, RepreviewRequest(
        mode=preview["mode"], mapping=preview["mapping"], ready_revision=revision,
        region_values=[RegionValue(**{key: entry[key] for key in RegionValue.model_fields}) for entry in answers]))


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


def apply_sync(cancelled, case_id, import_id, choices, preview_only=False, ready_revision=None):
    """Returns {"import_id", "committed", "preview", "changed"} for the replacing session."""
    from app.api.models import CommitRequest

    old, frozen, revision = _old(case_id, import_id)
    if ready_revision is not None and ready_revision != revision:
        raise ServiceError(409, "ready_evidence_stale", "对应的导入修订已更新，请重新打开导入记录")
    manual = choices is None
    if manual and (not preview_only or not ready_revision):
        raise ServiceError(422, "column_decision_invalid", "手动核对须从当前批次重新预览")
    if not manual and old["revoked_revision"] == revision:
        raise ServiceError(409, "ready_evidence_unavailable", "原件曾变化或缺失，请重新核对字段")
    binding = imports.replacement_binding(old)
    batch = [] if manual else _late(old, revision, choices)
    if any(import_column_decision.previous_question(decision) for _, decision in batch):
        if ready_revision is None:
            raise ServiceError(409, "ready_evidence_stale", "请重新打开导入记录后确认旧版建议")
        # The old answer can prepare a replacement. Only an explicit commit
        # of that new preview can replace the active source.
        preview_only = True
    earlier = import_column_decision.frozen(frozen)
    if (any(not choice.confirmed_by_user for choice, _ in batch)
            and any(entry["basis"] == import_column_decision.CONFIRMED for entry in earlier)):
        # The user settled a column of this import by hand: nothing replaces it without them.
        raise ServiceError(409, "column_apply_needs_review", "这份导入含有你手动确认过的读法，请核对后再采用")
    expected = frozen.get("mapping")
    if (manual and len(earlier) == 1 and earlier[0].get("proof_kind") == import_agreement.SUMMARY_KIND
            and earlier[0]["field"] == "summary" and earlier[0]["basis"] == import_column_decision.AGREED):
        # A new review starts from the rule mapping. The admission belonged
        # to the original revision and cannot authorize its replacement.
        expected = {field: column for field, column in expected.items() if field != "summary"}
        earlier = []
    with imports._source(old, snapshot=True) as stream:
        preview = imports._upload_sync(cancelled, str(case_id), stream, old["filename"], old["surface"],
                                       replacing=frozenset({import_id}), review_of=import_id, review_binding=binding)
    new_id = preview["import_id"]
    try:
        imports.share_original(old, new_id)
        current, answers = preview, import_value_answers.frozen(frozen)
        readings = [entry for entry in import_column_decision.frozen_readings(frozen) if entry not in answers]
        headings = [entry for entry in readings if entry["reading"] == "header_row"] if answers else []
        # A heading opens the columns the user answered for; the rules' other readings stood on the answers.
        for part in (headings, answers, [entry for entry in readings if entry not in headings]):
            if part and part is answers:
                current = _replay_answers(case_id, new_id, current, answers)
            elif part:
                # The units the rules settled for the import: proved again on this preview.
                current = _freeze(case_id, new_id, current, [(entry["decision"], entry["receipt_id"], False)
                                                             for entry in part], import_id, replay_frozen=True)
        if readings and not answers:
            current["automatic"] = import_queue.automatic_after_readings(case_id, preview, current)
        # What the user answered for the import, or may answer now, the user looks at again before it replaces anything.
        reviewed = bool(answers) or manual and import_value_answers.asked(current.get("table_summary"))
        preview_only = preview_only or bool(answers)
        if current.get("mode") != frozen.get("mode") or not (current.get("automatic") is True or reviewed):
            raise _needs_review()
        if earlier:
            # First the columns frozen in the import itself: the import's own reading.
            try:
                current = _freeze(case_id, new_id, current, [(entry["decision"], entry["receipt_id"],
                                                             entry["basis"] == import_column_decision.CONFIRMED)
                                                            for entry in earlier], import_id, replay_frozen=True)
            except ServiceError as error:
                if error.status != 422 or error.code != "column_decision_invalid":
                    raise
                # No editable preview exists yet on the receipt page.
                raise ServiceError(422, error.code, "旧映射未通过当前核对，原批次已保留。"
                                   "如需更正，请先核对原件，再撤回该文件并重新导入。") from None
        if current.get("mode") != frozen.get("mode") or current.get("mapping") != expected:
            raise _needs_review()
        changed = _rows_changed(old, current)
        if manual:
            # A new session with its own revision. The prior source stays active
            # until a separate explicit commit wins the replacement transaction.
            return {"import_id": new_id, "committed": False, "preview": {**current, "automatic": False},
                    "changed": changed}
        second = _freeze(case_id, new_id, current, [(decision, choice.receipt_id, choice.confirmed_by_user)
                                                    for choice, decision in batch], import_id)
        request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                      [new_id])[0]["request_json"] or "{}")
        agreed = any(entry["basis"] == import_column_decision.AGREED for entry in import_column_decision.frozen(request))
        if preview_only or changed or agreed:
            # The host can now reserve this ID before it starts the ordinary commit.
            return {"import_id": new_id, "committed": False, "preview": second, "changed": changed}
        ready = (second.get("ready_evidence") or {}).get("revision")
        imports.commit(case_id, new_id, CommitRequest(
            mode=second["mode"], mapping=second["mapping"], self_accounts=frozen.get("self_accounts") or [],
            mark_accounts=frozen.get("mark_accounts"), **({"ready_revision": ready} if ready else {})))
        return {"import_id": new_id, "committed": True, "preview": second, "changed": []}
    except BaseException:
        with db.transaction():
            # Only a session that never started its import: a started one, and its decisions, are the import's own.
            if db.q_raw("select 1 from import_sessions where import_id=? and stage='ready'", [new_id]):
                db.x("delete from import_column_decisions where import_id=?", [new_id])
                upgrade_reread._retire(new_id)
        imports.purge_deleted_case_uploads()
        raise
