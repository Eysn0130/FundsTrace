"""After a file is withdrawn, the files judged beside it are judged again without it.

An import reads its rows beside the files the case holds by then: a row that prints a booked payment joins it and takes
its facts (a balance, a serial number), one that contradicts it waits or counts as another payment, one that may repeat it
is asked about. Once the other file is withdrawn, none of that may stand on what it alone stated. So the files imported
after it that may have met one of its rows are withdrawn with it and imported again: from the originals they keep, under
the request the user confirmed, in their order. What remains is what these files alone would have given. An earlier file
never met the withdrawn one and stays as it is, and so does a later one that only repeats its payments word for word.

Each keeps its registration, its batch, its place in the order and its answers, and canvases and verdicts follow its
rows as they do after a re-read (``upgrade_reread``).
"""
from __future__ import annotations

import json
import threading
import time

from .. import analysis_snapshot, db, diagnostics, foreground, import_progress, table_import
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


class Unread(Exception):
    """Files that are to be imported again and whose originals are not read yet: nothing is written meanwhile."""

    def __init__(self, sources):
        super().__init__(sources)
        self.sources = sources


WAIT_ALONE = 30  # Seconds a withdrawal waits for an import that no worker carries on.


class Originals:
    """The originals a withdrawal reads again, read before it holds the write lock, and what it is doing now."""

    def __init__(self):
        self._read, self._at, self._alone = {}, None, 0

    def read(self, again):
        """Read these files ({source: (session, request)}); returns those that cannot be read."""
        refused = set()
        for source, (stamp, _) in list(self._read.items()):
            if source not in again or stamp != again[source][0]["updated_at"]:
                self._drop(source)
        held = sum(int(again[source][0]["total"] or 0) for source, (_, parsed) in self._read.items() if parsed is not None)
        for number, (source, (session, request)) in enumerate(again.items(), 1):
            rows = int(session["total"] or 0)
            stamp = session["updated_at"]
            if source in self._read:
                continue
            # One plan is always held; more only within the budget of a re-read. The others are read at their write.
            if held and held + rows > upgrade_reread._PARSED_RECORDS:
                self._read[source] = stamp, None
                continue
            sink = import_progress.Rows()
            self._at = lambda number=number, name=session["filename"], sink=sink: (
                f"正在重新读取“{name}”（{number}/{len(again)}）" + (f"，{sink.percent}%" if sink.percent else ""))
            try:
                with import_progress.reporting(sink):
                    import_progress.expect(session["size_bytes"])
                    self._read[source] = stamp, imports._parse_committed(session, _frozen(source, True, request))
                held += rows
            except (db.duckdb.InterruptException, foreground.GaveWay):
                raise
            except Exception as error:
                diagnostics.record("import_failed", error=error, import_id=source, code="withdrawal_rejudge_failed")
                refused.add(source)
        self._at = None
        return refused

    def wait(self):
        """Wait a moment for another import of the case, if anything was read that would be lost."""
        # An import whose worker is gone and could not write that it failed stays open until the next start.
        working = any(thread.name.startswith(("import-", "upgrade-reread")) for thread in threading.enumerate())
        self._alone = 0 if working else self._alone + 1
        if not self._read or self._alone > WAIT_ALONE:
            return False
        self._at = lambda: "等待当前案件的导入结算"
        time.sleep(1)
        return True

    def missing(self, again):
        return any(source not in self._read or self._read[source][0] != session["updated_at"]
                   for source, (session, _) in again.items())

    def take(self, source, number, count, name):
        """What was read of a file; its write owns and releases it."""
        self._at = lambda: (f"正在重新核对“{name}”（{number}/{count}）"
                            + (f"，{step}" if (step := import_progress.message_of(source)) else ""))
        return self._read.pop(source, (None, None))[1]

    def step(self):
        at = self._at
        return at() if at else None

    def _drop(self, source):
        imports._close_staging(self._read.pop(source, (None, None))[1])

    def close(self):
        for source in list(self._read):
            self._drop(source)
        self._at = None


_ROWS = "withdrawal_rows"
UNREAD = "*"  # Refused: which files were judged beside it cannot be read, in this memory say.


def _read_rows(case_id, sources):
    """What the rows of these registrations move, each under its own account and under the card printed beside it.

    ``mark``: 2 joined a payment written otherwise, or waits because of another file; 1 counts; 0 repeats a payment
    word for word, or waits for a reason of its own."""
    key = "nullif(upper(regexp_replace(coalesce({},''),'[^0-9A-Za-z]','','g')),'')"
    # The details run to kilobytes a row: only what is asked of them reaches a join.
    db.x(f"""create or replace temp table {_ROWS}_joined as select source_id,record_no from import_records
        where case_id=? and source_id in (select unnest(?::varchar[])) and disposition='duplicate'
          and contains(details_json,'duplicate_support')""", [case_id, sources])
    db.x(f"""create or replace temp table {_ROWS} as
        with derived as (
            -- A retained D6 row was withheld by its own file. The case
            -- projection lent it a link, never a new import decision.
            select r.source_id,r.record_no from import_records r
            where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
              and r.disposition='non_transaction' and r.reason_code='reversal_pair'
              and (contains(r.details_json,'"reversal_support"') or exists (
                  select 1 from reversal_readbacks v where v.case_id=r.case_id
                    and v.source_id=r.source_id and v.record_no=r.record_no))
        ), booked as (
            select s.source_id,f.id,f.self_account,f.amount,f.trade_time,
                case when d.record_no is not null then 0 when s.disposition='imported' then 1
                     when j.record_no is not null then 2 else 0 end mark
            from flows f join (select * from flow_sources where case_id=? and source_id in (select unnest(?::varchar[]))) s on f.id=s.flow_id
            left join {_ROWS}_joined j on j.source_id=s.source_id and j.record_no=s.source_row
            left join derived d on d.source_id=s.source_id and d.record_no=s.source_row
            where f.case_id=?),
        held as (
            select source_id,json(json_extract_string(details_json,'$.source_ledger_evidence')) said,
                case when reason_code in (select unnest(?::varchar[])) and (reason_code<>'conflicting_field'
                    or json_extract_string(details_json,'$.counterparty_basis') in (select unnest(?::varchar[]))) then 2 else 0 end mark
            from import_records where case_id=? and source_id in (select unnest(?::varchar[])) and disposition='unresolved'),
        read as (
            select source_id,self_account own,amount,trade_time,mark from booked
            union all
            select b.source_id,c.own_card,b.amount,b.trade_time,b.mark from booked b
                join (select * from flow_source_cards where case_id=?) c on c.flow_id=b.id and c.own_account=b.self_account
            union all
            select source_id,said->>'$.row.self_account',try_cast(said->>'$.row.amount' as decimal(20,2)),
                try_cast(said->>'$.row.trade_time' as timestamp),mark from held
            union all
            select source_id,said->>'$.own_card',try_cast(said->>'$.row.amount' as decimal(20,2)),
                try_cast(said->>'$.row.trade_time' as timestamp),mark from held where coalesce(said->>'$.own_card','')<>'')
        select distinct source_id,{key.format('own')} own,abs(amount) amount,cast(trade_time as date) as day,mark from read""",
         [case_id, sources, case_id, sources, case_id, list(_HELD), list(_HELD_BESIDE), case_id, sources, case_id])
    db.x(f"drop table {_ROWS}_joined")


def _files(case_id):
    """{registration: its times}, active ones and those of the batch, in the order of import.

    A file judged again keeps its place in that order, and was written beside files that came after it. ``first`` is when
    its original first came, if that registration is gone: an answer or a new reading registers it anew, and others met
    it before that. (What another took from a copy that remains stays.)
    ``written`` is unknown for a file of a case package."""
    return {row["source_id"]: row for row in db.q_raw("""select i.source_id,i.imported_at,o.batch_id,
            case when s.updated_at is not null then greatest(i.imported_at,s.updated_at) end written,b.imported_at listed_at,
            (select min(e.imported_at) from import_sources e
                join import_source_operations g on g.case_id=e.case_id and g.source_id=e.source_id and not g.active
                where e.case_id=i.case_id and e.sha256=i.sha256 and e.size_bytes=i.size_bytes) first
        from import_sources i join import_source_operations o on o.case_id=i.case_id and o.source_id=i.source_id and o.active
        left join batches b on b.case_id=o.case_id and b.id=o.batch_id
        left join import_sessions s on s.case_id=i.case_id and s.import_id=i.source_id
        where i.case_id=? order by i.imported_at,o.batch_id""", [case_id])}


def _met(files, source, other):
    """Whether a file may have been judged beside another. Where nobody knows, it may."""
    one, another = files[source], files[other]
    first = min(another["first"] or another["imported_at"], another["imported_at"])
    return one["written"] is None or one["imported_at"] >= another["imported_at"] or one["written"] > first


def _later(files, batch_id):
    """The registrations of the batch, and all that may have been judged beside one of them or beside what follows."""
    gone = [source for source, file in files.items() if file["batch_id"] == batch_id]
    left, asked = files.keys() - set(gone), list(gone)
    later = set()
    while asked and left:
        other = asked.pop()
        new = {source for source in left if _met(files, source, other)}
        left -= new
        later |= new
        asked.extend(new)
    return gone, later


def beside(case_id, batch_id):
    """The files judged beside the batch's, or beside one of these, in the order they were imported."""
    files = _files(case_id)
    gone, left = _later(files, batch_id)
    if not left:
        return []
    found, asked = set(), list(gone)
    _read_rows(case_id, [*gone, *left])
    try:
        while asked and left:
            other = asked.pop()
            # A row marked 2 may have met any row of its account: the balances around a payment are read as well. One
            # that waits and names no account may be of any. One that counts met those of its amount and day (two prints
            # may differ by a day).
            near = {row["source_id"] for row in db.q_raw(f"""
                with met as (select distinct own,amount,day from {_ROWS} where source_id=?)
                select distinct mine.source_id from {_ROWS} mine join met on mine.own=met.own and (mine.mark=2
                    or mine.amount=met.amount and abs(date_diff('day',mine.day,met.day))<=1) where mine.mark>0
                union select source_id from {_ROWS} where mark=2 and own is null""", [other])}
            new = {source for source in near & left if _met(files, source, other)}
            left -= new
            found |= new
            asked.extend(new)
    finally:
        db.x(f"drop table if exists {_ROWS}")
    return [source for source in files if source in found]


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


def withdraw(case_id, batch_id, left, canvases_beside, originals=None):
    """Inside the withdrawal's transaction: withdraw the batch and judge again what was judged beside it, but for the
    registrations ``left``. ``originals``: what is read of these files already, or ``Unread``. Returns (steps taken off the canvases, registrations judged beside it that stay as read)."""
    if UNREAD in left:
        files, again = _files(case_id), {}
        later = _later(files, batch_id)[1]
        found = [source for source in files if source in later]
    else:
        try:
            found = beside(case_id, batch_id)
        except (db.duckdb.InterruptException, foreground.GaveWay):
            raise
        except Exception as error:
            diagnostics.record("import_failed", error=error, code="withdrawal_rejudge_unread")
            raise Refused({UNREAD}) from error
        again = {source: session for source in found if source not in left and (session := _again(case_id, source))}
    kept = [source for source in found if source not in again]
    if not again:
        upgrade_reread.list_unjudged(case_id, kept)
        with canvases_beside():
            return imports._withdraw_batch(case_id, batch_id), kept
    if db.q_raw("select 1 from import_sessions where case_id=? and stage in ('parsing','importing') limit 1", [case_id]):
        raise imports.ServiceError(409, "import_in_progress", "请在当前案件的导入结算后撤回。")
    if originals and originals.missing(again):
        raise Unread(again)
    try:
        steps = _judged_again(case_id, batch_id, again, originals)
        upgrade_reread.list_unjudged(case_id, kept, again)
        return steps, kept
    except (Refused, db.duckdb.InterruptException, foreground.GaveWay):
        raise
    except Exception as error:
        # Too little memory, or a fault of the work around the files: the withdrawal is done as if none could be read.
        diagnostics.record("import_failed", error=error, code="withdrawal_rejudge_failed")
        raise Refused(set(again)) from error


def _judged_again(case_id, batch_id, again, originals):
    placed = _files(case_id)
    upgrade_reread._drop_temp()
    upgrade_reread._hold(case_id, {source: source for source in again}, _PAIR)
    steps = imports._withdraw_batch(case_id, batch_id)
    imports._withdraw_batches(case_id, [placed[source]["batch_id"] for source in again])
    upgrade_reread.own_retained_flows(case_id)
    for table in _WRITTEN:
        db.x(f"delete from {table} where case_id=? and source_id in (select unnest(?::varchar[]))", [case_id, list(again)])
    for number, (source, (session, request)) in enumerate(again.items(), 1):
        parsed = originals.take(source, number, len(again), session["filename"]) if originals else None
        _import_again(case_id, source, request, placed[source]["batch_id"], parsed)
        # Every import of one transaction has its time: the order of the files is that of their first import.
        db.x("update import_sources set imported_at=? where case_id=? and source_id=?", [placed[source]["imported_at"], case_id, source])
        db.x("update batches set imported_at=? where case_id=? and id=?", [placed[source]["listed_at"], case_id, placed[source]["batch_id"]])
    upgrade_reread.follow_replacement(case_id, _PAIR)
    analysis_snapshot.invalidate(case_id)
    return steps


def _frozen(source, batch_id, request):
    # Its confirmation was of the rows as they were judged then: like an upgrade re-read it asks for no new one.
    return {**{key: value for key, value in request.items() if key not in _FROZEN},
            imports.UPGRADE_REREAD_KEY: source, imports.JUDGED_AGAIN_KEY: batch_id}


def _import_again(case_id, source, request, batch_id, parsed):
    db.x("""update import_sessions set stage='parsing',done=0,total=0,result_json=null,error_code=null,owner_token=?,
            request_json=?,updated_at=? where case_id=? and import_id=?""",
         [imports.OWNER_TOKEN, imports._json(_frozen(source, batch_id, request)),
          imports._now(), case_id, source])
    try:
        imports._run(source, parsed)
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
