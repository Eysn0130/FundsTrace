"""After a file is withdrawn, the files judged beside it are judged again without it.

An import reads its rows beside the files the case holds by then: a row that prints a booked payment joins it and takes
its facts (a balance, a serial number), one that contradicts it waits or counts as another payment, one that may repeat it
is asked about. Once the other file is withdrawn, none of that may stand on what it alone stated. So the files imported
after it that may have met one of its rows are withdrawn with it and imported again: from the originals they keep, under
the request the user confirmed, in their order. What remains is what these files alone would have given. An earlier file
never met the withdrawn one and stays as it is, and so does a later one that only repeats its payments word for word.

Each keeps its registration, its place in the order and its answers, and canvases and verdicts follow its rows as they do
after a re-read (``upgrade_reread``).
"""
from __future__ import annotations

import json

from .. import analysis_snapshot, db, diagnostics, foreground, table_import
from . import import_column_decision, import_posting_overlap, imports, upgrade_reread

# Held because of another file; ``conflicting_field`` may also be a conflict within the file itself.
_HELD = (*import_posting_overlap.HOLD_TEXTS, "conflicting_field", "cancellation_historical_conflict")
_HELD_BESIDE = (import_posting_overlap.BASIS, table_import.HISTORY_CONFLICT_BASIS, table_import.ARCHIVE_HISTORY_CONFLICT_BASIS)
# What a registration wrote of its own; its original, session, label and answers stay.
_WRITTEN = ("import_records", "import_members", "flow_sources", "import_identity_cells", "source_number_cells",
            "source_number_members", "source_number_unnamed", "evidence_sources", "import_source_operations", "import_sources")
# Worked out again beside the files that remain.
_FROZEN = (imports.UPGRADE_REREAD_KEY, imports.REREAD_REPLACES_KEY, imports._REPLACEMENT_BINDING, imports._RESUMED_AFTER_RESTART,
           imports._RESUMED_UPDATED, import_posting_overlap.HOLD, import_posting_overlap.HOLD_REASONS,
           import_posting_overlap.BALANCED_HERE, import_column_decision.ANSWERING, import_column_decision.FIRST_READING)


# The same transfer whatever its balance: that may have been the withdrawn file's.
_PAIR = tuple(column for column in upgrade_reread._PAIR_COLUMNS if column != "balance")


class Refused(Exception):
    """Files that cannot be imported again beside those that remain: the withdrawal is done without judging them again."""

    def __init__(self, sources):
        super().__init__(sources)
        self.sources = sources


_ROWS = "withdrawal_rows"


def _read_rows(case_id, sources):
    """What the rows of these registrations move, each under its own account and under the card printed beside it.

    ``mark``: 2 joined a payment written otherwise, or waits because of another file; 1 counts; 0 repeats a payment
    word for word, or waits for a reason of its own."""
    key = "nullif(upper(regexp_replace(coalesce({},''),'[^0-9A-Za-z]','','g')),'')"
    db.x(f"drop table if exists {_ROWS}")
    db.x(f"""create temp table {_ROWS} as
        with wanted as (select unnest(?::varchar[]) source_id),
        booked as (
            select s.source_id,f.id,f.self_account,f.amount,f.trade_time,case when s.disposition='imported' then 1
                when contains(r.details_json,'duplicate_support') then 2 else 0 end mark
            from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
            join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
            where s.case_id=? and s.source_id in (select source_id from wanted)),
        held as (
            select source_id,json(json_extract_string(details_json,'$.source_ledger_evidence')) said,
                case when reason_code in (select unnest(?::varchar[])) and (reason_code<>'conflicting_field'
                    or json_extract_string(details_json,'$.counterparty_basis') in (select unnest(?::varchar[]))) then 2 else 0 end mark
            from import_records where case_id=? and source_id in (select source_id from wanted) and disposition='unresolved'),
        read as (
            select source_id,self_account own,amount,trade_time,mark from booked
            union all
            select b.source_id,c.own_card,b.amount,b.trade_time,b.mark from booked b join flow_source_cards c
                on c.case_id=? and c.flow_id=b.id and c.own_account=b.self_account
            union all
            select source_id,unnest([said->>'$.row.self_account',said->>'$.own_card']),try_cast(said->>'$.row.amount' as decimal(20,2)),
                try_cast(said->>'$.row.trade_time' as timestamp),mark from held)
        select distinct source_id,{key.format('own')} own,abs(amount) amount,cast(trade_time as date) as day,mark from read""",
         [sources, case_id, list(_HELD), list(_HELD_BESIDE), case_id, case_id])


def beside(case_id, batch_id):
    """The later files judged beside the batch's, or beside one of these, in the order they were imported."""
    order = "i.imported_at,o.batch_id"
    dropped = db.q_raw(f"""select i.source_id,i.imported_at,o.batch_id from import_source_operations o
        join import_sources i on i.case_id=o.case_id and i.source_id=o.source_id
        where o.case_id=? and o.batch_id=? order by {order}""", [case_id, batch_id])
    if not dropped:
        return []
    later = [row["source_id"] for row in db.q_raw(f"""select i.source_id from import_sources i
        join import_source_operations o on o.case_id=i.case_id and o.source_id=i.source_id and o.active
        where i.case_id=? and o.batch_id<>? and i.imported_at>=? order by {order}""",
        [case_id, batch_id, dropped[0]["imported_at"]])]
    if not later:
        return []
    gone, found = [row["source_id"] for row in dropped], []
    _read_rows(case_id, [*gone, *later])
    try:
        for source in later:
            # A row marked 2 may have met any row of its account: the balances around a payment are read as well. One that
            # counts met those of its amount and day (two prints may differ by a day). Without an own account, any.
            if db.q_raw(f"""with met as (select distinct own,amount,day from {_ROWS} where source_id in (select unnest(?::varchar[]))),
                        mine as (select * from {_ROWS} where source_id=? and mark>0)
                    select 1 from mine join met on mine.own=met.own and (mine.mark=2
                        or mine.amount=met.amount and abs(date_diff('day',mine.day,met.day))<=1)
                    union all select 1 from mine where mark=2 and own is null and not exists (
                        select 1 from {_ROWS} r where r.source_id=mine.source_id and r.mark=2 and r.own is not null)
                    limit 1""", [[*gone, *found], source]):
                found.append(source)
    finally:
        db.x(f"drop table if exists {_ROWS}")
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


def withdraw(case_id, batch_id, left, canvases_beside):
    """Inside the withdrawal's transaction: withdraw the batch and judge again what was judged beside it, but for the
    registrations ``left``. Returns (steps taken off the canvases, registrations judged beside it that stay as read)."""
    found = beside(case_id, batch_id)
    again = {source: session for source in found if source not in left and (session := _again(case_id, source))}
    kept = [source for source in found if source not in again]
    if not again:
        with canvases_beside():
            return imports._withdraw_batch(case_id, batch_id), kept
    if db.q_raw("select 1 from import_sessions where case_id=? and stage in ('parsing','importing') limit 1", [case_id]):
        raise imports.ServiceError(409, "import_in_progress", "请在当前案件的导入结算后撤回。")
    try:
        return _judged_again(case_id, batch_id, again), kept
    except (MemoryError, db.duckdb.OutOfMemoryException) as error:
        raise Refused(set(again)) from error


def _judged_again(case_id, batch_id, again):
    placed = {row["source_id"]: row for row in db.q_raw("""select i.source_id,i.imported_at,o.batch_id from import_sources i
        join import_source_operations o on o.case_id=i.case_id and o.source_id=i.source_id and o.active where i.case_id=?""", [case_id])}
    upgrade_reread._drop_temp()
    upgrade_reread._hold(case_id, {source: source for source in again}, _PAIR)
    steps = imports._withdraw_batch(case_id, batch_id)
    imports._withdraw_batches(case_id, [placed[source]["batch_id"] for source in again])
    upgrade_reread.own_retained_flows(case_id)
    for table in _WRITTEN:
        db.x(f"delete from {table} where case_id=? and source_id in (select unnest(?::varchar[]))", [case_id, list(again)])
    for source, (session, request) in again.items():
        _import_again(case_id, source, request)
        # Every import of one transaction has its time: the order of the files is that of their first import.
        db.x("update import_sources set imported_at=? where case_id=? and source_id=?", [placed[source]["imported_at"], case_id, source])
    upgrade_reread.follow_replacement(case_id, _PAIR)
    analysis_snapshot.invalidate(case_id)
    return steps


def _import_again(case_id, source, request):
    # Its confirmation was of the rows as they were judged then: like an upgrade re-read it asks for no new one.
    frozen = {key: value for key, value in request.items() if key not in _FROZEN}
    db.x("""update import_sessions set stage='parsing',done=0,total=0,result_json=null,error_code=null,owner_token=?,
            request_json=?,updated_at=? where case_id=? and import_id=?""",
         [imports.OWNER_TOKEN, imports._json({**frozen, imports.UPGRADE_REREAD_KEY: source, imports.JUDGED_AGAIN_KEY: True}),
          imports._now(), case_id, source])
    try:
        imports._run(source)
    except (MemoryError, db.duckdb.OutOfMemoryException, db.duckdb.InterruptException, foreground.GaveWay):
        raise
    except Exception as error:
        # Whatever stops one file (a check of its frozen request, say) never stops the withdrawal.
        diagnostics.record("import_failed", error=error, import_id=source, code="withdrawal_rejudge_failed")
        raise Refused({source}) from error
    [ended] = db.q_raw("select stage,request_json from import_sessions where import_id=?", [source])
    if ended["stage"] != "done":
        raise Refused({source})
    written = json.loads(ended["request_json"])
    del written[imports.UPGRADE_REREAD_KEY], written[imports.JUDGED_AGAIN_KEY]
    if imports.UPGRADE_REREAD_KEY in request:
        written[imports.UPGRADE_REREAD_KEY] = request[imports.UPGRADE_REREAD_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [imports._json(written), source])
