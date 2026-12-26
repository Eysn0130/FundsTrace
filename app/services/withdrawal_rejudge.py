"""After a file is withdrawn, the files judged beside it are judged again without it.

An import reads its rows beside the files the case holds by then: a row that prints a booked payment joins it and takes
its facts (a balance, a serial number), one that contradicts it waits, one that may repeat it is asked about. Once the
other file is withdrawn, none of that may stand on what it alone stated. So the files imported after it that were judged
so, and have an account with it, are withdrawn with it and imported again: from the originals they keep, under the
request the user confirmed, in their order. What remains is what these files alone would have given. An earlier file never
met the withdrawn one and stays as it is, and so does a later one whose rows only repeat payments word for word.

Each keeps its registration, its place in the list and its answers, and canvases and verdicts follow its rows as they do
after a re-read (``upgrade_reread``).
"""
from __future__ import annotations

import json

from .. import account_keys, analysis_snapshot, db
from . import import_column_decision, import_posting_overlap, imports, upgrade_reread

_HELD = (*import_posting_overlap.HOLD_TEXTS, "conflicting_field")
# What a registration wrote of its own; its original, session, label and answers stay.
_WRITTEN = ("import_records", "import_members", "flow_sources", "import_identity_cells", "source_number_cells",
            "source_number_members", "source_number_unnamed", "evidence_sources", "import_source_operations", "import_sources")
# Worked out again beside the files that remain.
_FROZEN = (imports.UPGRADE_REREAD_KEY, imports.REREAD_REPLACES_KEY, imports._REPLACEMENT_BINDING, imports._RESUMED_AFTER_RESTART,
           imports._RESUMED_UPDATED, import_posting_overlap.HOLD, import_posting_overlap.HOLD_REASONS,
           import_posting_overlap.BALANCED_HERE, import_column_decision.ANSWERING, import_column_decision.FIRST_READING)


class Refused(Exception):
    """A file that cannot be imported again beside those that remain: the withdrawal is done without judging it again."""


def _numbers(rows):
    return {account_keys.spelling_key(number) or number for row in rows for number in row.values() if number}


def _accounts(case_id, source_id):
    """The own accounts a registration's rows are booked on, and the cards printed beside them."""
    return _numbers(db.q_raw("""select distinct f.self_account,c.own_card from flow_sources s
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        left join flow_source_cards c on c.case_id=f.case_id and c.flow_id=f.id and c.own_account=f.self_account
        where s.case_id=? and s.source_id=?""", [case_id, source_id]))


def beside(case_id, batch_id):
    """The active uploads judged beside the batch's files, or beside one of these, in the order they were imported."""
    dropped = db.q_raw("""select i.source_id,i.imported_at from import_source_operations o
        join import_sources i on i.case_id=o.case_id and i.source_id=o.source_id
        where o.case_id=? and o.batch_id=?""", [case_id, batch_id])
    if not dropped:
        return []
    later = db.q_raw("""select i.source_id from import_sources i
        join import_source_operations o on o.case_id=i.case_id and o.source_id=i.source_id and o.active
        where i.case_id=? and o.batch_id<>? and i.origin='upload' and i.imported_at>=? order by i.imported_at,i.source_id""",
        [case_id, batch_id, min(row["imported_at"] for row in dropped)])
    accounts, found = None, []
    for source in (row["source_id"] for row in later):
        # Rows that joined a payment written otherwise, or wait because of another file.
        judged = db.q_raw("""select distinct json_extract_string(said,'$.row.self_account') own,json_extract_string(said,'$.own_card') card
            from (select json_extract_string(details_json,'$.source_ledger_evidence') said from import_records
                  where case_id=? and source_id=? and (disposition='duplicate' and contains(details_json,'duplicate_support')
                    or disposition='unresolved' and reason_code in (select unnest(?::varchar[]))))""",
            [case_id, source, list(_HELD)])
        if not judged:
            continue
        if accounts is None:
            accounts = set().union(*(_accounts(case_id, row["source_id"]) for row in dropped))
        # A row, or a withdrawn file, that names no account of its own may be of any.
        if not accounts or any(not row["own"] for row in judged) or accounts & _numbers(judged):
            found.append(source)
            accounts |= _accounts(case_id, source) | _numbers(judged)
    return found


def _again(case_id, source_id):
    """The session that imported a registration, if its original can be read now as it was then."""
    rows = db.q_raw("select * from import_sessions where case_id=? and import_id=? and stage='done' and source_state='retained'",
                    [case_id, source_id])
    if not rows:
        return None
    request = json.loads(rows[0]["request_json"] or "{}")
    if ("mode" not in request or request.get(imports.GENERATION_KEY, 0) < upgrade_reread.REREAD_GENERATION
            or imports._pending_readings(request) or not imports._source_available(rows[0])):
        return None
    return rows[0], request


def withdraw(case_id, batch_id, left=()):
    """Inside the withdrawal's transaction: withdraw the batch and judge again what was judged beside it, but for the
    registrations ``left``. Returns (steps taken off the canvases, registrations judged beside it that stay as read)."""
    found = beside(case_id, batch_id)
    again = {source: session for source in found if source not in left and (session := _again(case_id, source))}
    kept = [source for source in found if source not in again]
    if not again:
        return imports._withdraw_batch(case_id, batch_id), kept
    batches = {row["source_id"]: row["batch_id"] for row in db.q_raw(
        "select source_id,batch_id from import_source_operations where case_id=? and active", [case_id])}
    upgrade_reread._drop_temp()
    upgrade_reread._hold(case_id, {source: source for source in again})
    steps = imports._withdraw_batch(case_id, batch_id)
    imports._withdraw_batches(case_id, [batches[source] for source in again])
    upgrade_reread.own_retained_flows(case_id)
    for table in _WRITTEN:
        db.x(f"delete from {table} where case_id=? and source_id in (select unnest(?::varchar[]))", [case_id, list(again)])
    for source, (session, request) in again.items():
        frozen = {key: value for key, value in request.items() if key not in _FROZEN}
        now = imports._now()
        # Its confirmation was of the rows as they were judged then: like an upgrade re-read it asks for no new one.
        db.x("""update import_sessions set stage='parsing',done=0,total=0,result_json=null,error_code=null,owner_token=?,
                request_json=?,updated_at=? where case_id=? and import_id=?""",
             [imports.OWNER_TOKEN, imports._json({**frozen, imports.UPGRADE_REREAD_KEY: source}), now, case_id, source])
        imports._run(source)
        [ended] = db.q_raw("select stage,error_code,request_json from import_sessions where import_id=?", [source])
        if ended["stage"] != "done":
            raise Refused(source, ended["error_code"])
        written = json.loads(ended["request_json"])
        written.pop(imports.UPGRADE_REREAD_KEY)
        db.x("update import_sessions set request_json=? where import_id=?", [imports._json(
            {**written, **{key: request[key] for key in (imports.UPGRADE_REREAD_KEY,) if key in request}}), source])
    upgrade_reread.follow_replacement(case_id)
    analysis_snapshot.invalidate(case_id)
    return steps, kept
