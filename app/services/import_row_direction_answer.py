"""The user's in or out for single rows whose direction their original leaves open.

Such a row is imported with its question (``table_amount_sign.QUESTION``) and counts nowhere. An answer is
kept with the import (``import_column_decision.ROWS``) and read with its original: the retained file is read
again as it was, every other choice of its import unchanged, and replaces that registration in one write
(``imports.REREAD_REPLACES_KEY``), so that canvases, verdicts and the row's place in its original follow. The
row's journal then holds the answer (``table_amount_sign.ANSWER``) in place of the question, and a new answer
or none replaces it the same way. The answer goes before what the user said of a flag of the whole column.
A row whose original settles its direction takes no answer, but for a minus read as the spelling of a repayment
(``table_amount_sign.REPAID_CONVENTION``) and a flag the balances beside it contradict (``table_amount_sign.doubted_flag``), which count and may be overruled; and one the original comes to settle, as under a later reading, goes by the original.
An answer is about the payment, not about one print of it: every row of the import that is one posting with the
answered one takes it too, and gives it back with it, so that the copies always read alike and stay one posting.
"""
import json
import threading

from app import counterparty, db, owed_tables, source_ledger, table_amount_sign

from . import import_column_decision, import_posting_overlap, imports, upgrade_reread
from .cases import ServiceError


TOGETHER = "with"   # on an answer given for several accounts of a table at once: the row it was said at


def _answerable(case_id, source_id, places, copies=()):
    """{(member, source row): its answer or None} of the rows among ``places`` that take one. ``copies``: those that are
    there as copies of another; each takes what it would take on its own."""
    found = {}
    for row in db.q_raw("""select member_path,source_row,disposition,details_json from import_records
            where case_id=? and source_id=? and source_row in (select unnest(?::bigint[]))""",
                        [case_id, source_id, sorted({row for _, row in places})]):
        place = row["member_path"], int(row["source_row"])
        details = json.loads(row["details_json"])
        # A copy, and an answered row that joined a print before it, stand as the payment they are.
        standing = "imported" if row["disposition"] == "duplicate" and (
            place in copies or _for_its_table(details) or table_amount_sign.answered(details.get(table_amount_sign.ANSWER))) else row["disposition"]
        if (choice := table_amount_sign.choice(standing, details)) is not None:
            found[place] = choice["direction"] if choice["answered"] else None
    return {place: way for place, way in found.items() if place in places}


def _for_its_table(details):
    """Whether a row asks for all of its table that no balance reaches: there is no other row to ask, a copy or not."""
    question = details.get(table_amount_sign.QUESTION)
    return table_amount_sign.valid_question(question) and str(json.loads(question)["reason"]).startswith((
        table_amount_sign.UNREACHED_REASON, table_amount_sign.EITHER_WAY_REASON))


def _marked(case_id, source_id, places):
    """{place: the direction it counts in} of the rows among ``places`` that count and ask, as the balances beside them
    contradict their flag."""
    found = {}
    for row in db.q_raw("""select r.member_path,r.source_row,r.disposition,r.details_json,
                case when f.self_account=f.payer_account then 'out' when f.self_account=f.payee_account then 'in' end way
            from import_records r join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flows f on f.case_id=l.case_id and f.id=l.flow_id and f.payer_account is distinct from f.payee_account
            where r.case_id=? and r.source_id=? and r.source_row in (select unnest(?::bigint[]))""",
                        [case_id, source_id, sorted({row for _, row in places})]):
        place = row["member_path"], int(row["source_row"])
        details = json.loads(row["details_json"])
        if place in places and table_amount_sign.doubted_flag("imported" if _for_its_table(details) else row["disposition"], details):
            found[place] = row["way"]
    return found


def _asking(case_id, source_id, places):
    """The rows among ``places`` that ask of themselves whether the balances beside them are right, counted or folded."""
    return {place for row in db.q_raw("""select member_path,source_row,details_json from import_records
            where case_id=? and source_id=? and source_row in (select unnest(?::bigint[]))""",
                                      [case_id, source_id, sorted({row for _, row in places})])
            if (place := (row["member_path"], int(row["source_row"]))) in places
            and table_amount_sign.doubted_flag("imported", json.loads(row["details_json"]))} if places else set()


def _shared(case_id, source_id, places):
    """The name of another import that holds one of these rows as well, whose copy would count on its own once this one
    moves otherwise, or None."""
    for row in db.q_raw("""select r.member_path,r.source_row,s.filename from import_records r
            join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flow_sources other on other.case_id=l.case_id and other.flow_id=l.flow_id and other.source_id<>l.source_id
            join import_source_operations o on o.case_id=other.case_id and o.source_id=other.source_id and o.active
            join import_sources s on s.case_id=other.case_id and s.source_id=other.source_id
            where r.case_id=? and r.source_id=? and r.source_row in (select unnest(?::bigint[])) order by s.filename""",
                        [case_id, source_id, sorted({row for _, row in places})]):
        if (row["member_path"], int(row["source_row"])) in places:
            return row["filename"]
    return None


def _copies(case_id, source_id, places):
    """{place: the other rows of this import that are one posting with it}: what its answer is about as well."""
    found = {}
    for row in db.q_raw("""select r.member_path,r.source_row,s.member_path other_path,s.source_row other_row from import_records r
            join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flow_sources k on k.case_id=l.case_id and k.source_id=l.source_id and k.flow_id=l.flow_id and k.source_row<>l.source_row
            join import_records s on s.case_id=k.case_id and s.source_id=k.source_id and s.record_no=k.source_row
            where r.case_id=? and r.source_id=? and r.source_row in (select unnest(?::bigint[])) order by s.record_no""",
                        [case_id, source_id, sorted({row for _, row in places})]):
        if (place := (row["member_path"], int(row["source_row"]))) in places:
            found.setdefault(place, []).append((row["other_path"], int(row["other_row"])))
    return found


def accounts_alike(case_id, source_id, members, request=None):
    """{place: [(place, the direction it counts in or its answer)]} of the rows of these members that one answer may
    settle together: the open rows of a table that ask the same for one own account each, and those answered together."""
    if request is None:
        [found] = db.q_raw("select request_json from import_sessions where case_id=? and import_id=?", [case_id, source_id]) or [None]
        request = json.loads(found["request_json"] or "{}") if found else {}
    groups = {}
    for item in request.get(import_column_decision.ROWS, ()):
        if item.get(TOGETHER) and item["member_path"] in members:
            groups.setdefault(("told", item["member_path"], item[TOGETHER]), []).append(((item["member_path"], item["source_row"]), item["direction"]))
    asking = {}
    for row in db.q_raw("""select member_path,source_row,disposition,details_json from import_records where case_id=? and source_id=?
            and member_path in (select unnest(?::varchar[])) and contains(details_json,?) order by source_row""",
                        [case_id, source_id, sorted(members), table_amount_sign.QUESTION]):
        details = json.loads(row["details_json"])
        asked = details.get(table_amount_sign.QUESTION)
        if table_amount_sign.doubted_flag(row["disposition"], details) and owed_tables.asks_of_an_account(asked):
            asking[row["member_path"], int(row["source_row"])] = json.loads(asked).get("table")
    for place, way in _marked(case_id, source_id, asking).items() if len(asking) > 1 else ():
        if asking[place] is not None:
            groups.setdefault(("open", place[0], asking[place]), []).append((place, way))
    return {place: sorted(rows) for rows in groups.values() if len(rows) > 1 for place, _ in rows}


def now():
    return imports._now().isoformat()


def original(case_id, source_id):
    rows = db.q_raw("""select s.* from import_sessions s join import_source_operations o
        on o.case_id=s.case_id and o.source_id=s.import_id and o.active
        where s.case_id=? and s.import_id=? and s.stage='done' and s.source_state='retained'""", [case_id, source_id])
    if not rows:
        raise ServiceError(404, "row_direction_source_missing", "这份导入已撤回或已更新，或原件未留存，请重新打开导入记录")
    request = json.loads(rows[0]["request_json"] or "{}")
    if db.q_raw("""select 1 from import_sessions where case_id=? and stage in ('parsing','importing')
                   and json_extract_string(request_json,'$.' || ?)=?""", [case_id, imports.REREAD_REPLACES_KEY, source_id]):
        raise ServiceError(409, "row_direction_in_progress", "这份文件正在重新入账，请稍候")
    if (request.get(imports.GENERATION_KEY, 0) < upgrade_reread.REREAD_GENERATION or imports._pending_readings(request)
            or any(row["import_id"] == source_id for row in upgrade_reread._eligible(case_id))):
        raise ServiceError(409, "row_direction_reread_first", "这份原件要先按新版本重读，再指定收付方向")
    return rows[0], request


def answer(case_id, source_id, answers, accounts=None):
    """Give rows of one import a direction, or take it back; returns the import that replaces it, started.

    ``accounts``: the one row given speaks for this many own accounts of its table that ask the same, itself among them:
    each is confirmed or turned as it is. Taken back so, all that were answered together are."""
    given = {(item["member_path"], item["source_row"]): item["direction"] for item in answers}
    if len(given) != len(answers):
        raise ServiceError(422, "row_direction_invalid", "同一原行只能指定一个收付方向")
    with db.transaction():
        old, _ = original(case_id, source_id)
    with imports.original_again(old) as new_id, db.transaction():
        old, request = original(case_id, source_id)
        together = None
        if accounts is not None:
            [(lead, way)] = given.items()
            alike = dict(accounts_alike(case_id, source_id, {lead[0]}, request).get(lead, ()))
            if len(alike) != accounts:
                raise ServiceError(409, "row_direction_settled", "这张表里提同一问题的账号已有变化，请刷新后核对")
            confirms, together = way == alike[lead], lead[1] if way else None
            given = {place: way and (stands if confirms else {"in": "out", "out": "in"}[stands]) for place, stands in alike.items()}
            answers = [{"member_path": path, "source_row": row} for path, row in given]
        copied = _copies(case_id, source_id, given)
        for place, way in list(given.items()):
            for copy in copied.get(place, ()):
                if given.setdefault(copy, way) != way:
                    raise ServiceError(422, "row_direction_invalid", "同一笔的两行不能指定相反的收付方向")
        before = _answerable(case_id, source_id, given, {copy for copies in copied.values() for copy in copies})
        if any((item["member_path"], item["source_row"]) not in before for item in answers):
            raise ServiceError(409, "row_direction_settled", "所选原行的收付方向已由原件认定，或不在这份导入中，请刷新后核对")
        # A row the balances contradict takes its copies with it: each prints the same flag. To confirm it as it
        # counts leaves every other print of it right.
        marked = _marked(case_id, source_id, given)
        copies = {copy for place in marked for copy in copied.get(place, ())}
        asking = _asking(case_id, source_id, copies)
        for place in marked:
            for copy in copied.get(place, ()):
                if copy[0] == place[0] or copy in asking:
                    before.setdefault(copy, None)
        confirmed = {at for place, way in marked.items() if given[place] == way for at in (place, *copied.get(place, ()))}
        # A copy whose own print states the direction takes no answer: the payment moves as it says.
        for place, copies in copied.items():
            if place not in confirmed and given[place] and place in before and given[place] != before[place] and any(copy not in before for copy in copies):
                raise ServiceError(409, "row_direction_opposed", imports._errors["row_direction_opposed"])
        given = {place: way for place, way in given.items() if place in before}
        changed = {place: way for place, way in given.items() if way != before[place]}
        if not changed:
            raise ServiceError(409, "row_direction_unchanged", "所选收付方向与现有记录相同")
        if shared := _shared(case_id, source_id, {place for place, way in changed.items() if way and place not in confirmed}):
            raise ServiceError(409, "row_direction_shared", f"“{shared}”里也有这一笔。请先收回那一份里对它的指定，或撤回其中一份导入，再指定收付方向")
        said = {(item["member_path"], item["source_row"]): item
                for item in request.get(import_column_decision.ROWS, ()) if "direction" in item}
        others = [item for item in request.get(import_column_decision.ROWS, ()) if "direction" not in item]
        said.update({(path, row): {"member_path": path, "source_row": row, "direction": way, **({TOGETHER: together} if together else {})}
                     for (path, row), way in changed.items()})
        replace(old, new_id, request, others + [item for _, item in sorted(said.items()) if item["direction"]],
                [(path, row, changed[path, row]) for path, row in sorted(changed)])
    return started(case_id, new_id)


def replace(old, new_id, request, rows, given):
    """Inside a write: the import that reads the original of ``old`` again with the answers ``rows``. ``given``: what was
    just said, as (member, source row, direction), None where one was taken back and "" where it is no direction."""
    for key in (imports.UPGRADE_REREAD_KEY, imports._REPLACEMENT_BINDING, imports._RESUMED_AFTER_RESTART,
                imports._RESUMED_UPDATED, import_column_decision.ROWS, import_posting_overlap.HOLD,
                import_posting_overlap.HOLD_REASONS, import_posting_overlap.BALANCED_HERE):  # what waits is worked out again
        request.pop(key, None)
    if rows:
        request[import_column_decision.ROWS] = rows
    written_at = imports._now()
    # The first reading of the original: one that no answer replaced yet.
    request[import_column_decision.FIRST_READING] = (request.get(import_column_decision.FIRST_READING, old["import_id"])
                                                     if request.get(import_column_decision.ANSWERING) else old["import_id"])
    request.update({imports.REREAD_REPLACES_KEY: old["import_id"], imports._CODE_IDENTITY_KEY: imports.code_identity(),
                    imports._COMMITTED_AT_KEY: written_at.isoformat(), import_column_decision.ANSWERING: [
                        list(place) for place in given]})
    imports.require_replacement({**old, "import_id": new_id}, request, bind=True)
    db.x("""insert into import_sessions(import_id,case_id,surface,filename,suffix,sha256,size_bytes,mode,mapping_json,
              columns_json,request_json,stage,attempt,owner_token,created_at,updated_at,source_state)
            values (?,?,?,?,?,?,?,?,?,?,?,'parsing',1,?,?,?,'retained')""",
         [new_id, *(old[key] for key in ("case_id", "surface", "filename", "suffix", "sha256", "size_bytes", "mode",
                                         "mapping_json", "columns_json")),
          imports._json(request), imports.OWNER_TOKEN, written_at, written_at])
    db.x("delete from import_upload_staging where import_id=?", [new_id])


def started(case_id, new_id):
    threading.Thread(target=imports._run, args=(new_id,), daemon=True, name=f"import-{new_id[:8]}").start()
    return {"import_id": new_id, "started": True, "case_id": str(case_id)}


def require_counted(case_id, source_id, request):
    """Inside the write: a row just given a direction counts, or nothing is written."""
    given = {(path, row) for path, row, way in request.get(import_column_decision.ANSWERING, ()) if way}
    for row in db.q_raw("""select member_path,source_row,disposition from import_records
            where case_id=? and source_id=? and source_row in (select unnest(?::bigint[]))""",
                        [case_id, source_id, sorted({row for _, row in given})]) if given else ():
        if (row["member_path"], int(row["source_row"])) in given and row["disposition"] not in ("imported", "duplicate"):
            raise ServiceError(409, "row_direction_unread", imports._errors["row_direction_unread"])


def draw(case_id, source_id, request):
    """Put the rows just given a direction, or said to count, on every canvas that holds all the other records of their import, which
    named them only as waiting (``open_rows``). A canvas the user chose some records for is left as chosen."""
    from . import import_answers
    places = {(path, row) for path, row, way in request.get(import_column_decision.ANSWERING, ()) if way} | import_answers.said_to_count(request)
    if not places:
        return
    answered = {row["flow_id"] for row in db.q_raw("""select r.member_path,r.source_row,f.flow_id from import_records r
        join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where r.case_id=? and r.source_id=? and r.source_row in (select unnest(?::bigint[]))""",
        [case_id, source_id, sorted({row for _, row in places})]) if (row["member_path"], int(row["source_row"])) in places}
    shown = {row["id"] for row in db.q_raw(f"""select f.id from effective_visible_flows_among(?,
          (select coalesce(list(flow_id),[]) from flow_sources where case_id=? and source_id=?)) f
        where {counterparty.SQL_DRAWABLE}""", [case_id, case_id, source_id])}
    given = shown & answered
    others = shown - given
    if not given or not others:
        return
    db.x("""insert or ignore into tracked_flows(case_id,flow_id,canvas_id)
            select ?,g.flow_id,c.canvas_id from (select unnest(?::bigint[]) flow_id) g,
              (select canvas_id from tracked_flows where case_id=? and flow_id in (select unnest(?::bigint[]))
               group by canvas_id having count(distinct flow_id)=?) c""",
         [case_id, sorted(given), case_id, sorted(others), len(others)])


# What a registration wrote of its own. Labels follow the original to the new one; the rest is derived again.
_REGISTRATION = ("import_records", "import_members", "flow_sources", "import_identity_cells", "source_number_cells",
                 "source_number_members", "source_number_unnamed", "evidence_sources", "import_source_operations", "import_sources")


def forget_replaced(case_id, request, new_id):
    """Inside the write that replaced a registration, once the user's work followed it: drop that registration where
    it only held an earlier answer, so that answering again and again keeps the first reading of the original and the
    current one, not one journal per answer. A case whose journals are more than a package holds
    (``upgrade_reread.over_package_limit``) keeps the current one alone. What the snapshot of an upgrade names stays:
    undoing the upgrade puts it back."""
    replaced, first = request[imports.REREAD_REPLACES_KEY], request.get(import_column_decision.FIRST_READING)
    gone = {replaced} if replaced != first else set()
    if upgrade_reread.over_package_limit(case_id):
        gone.add(first or replaced)
    held = upgrade_reread.snapshot_sources(case_id) if gone else ()
    if held is None:
        return
    found = db.q_raw("""select s.import_id,s.suffix,s.sha256 from import_sessions s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.import_id and not o.active
            where s.case_id=? and s.import_id in (select unnest(?::varchar[]))""", [case_id, sorted(gone.difference(held))])
    if found:
        with source_ledger.index_unmoved(db.con(), case_id):
            for old in found:
                _forget(case_id, old, new_id)


def _forget(case_id, old, new_id):
    old_id = old["import_id"]
    # A verdict about a row that has no flow now still names it here, and is found again by its place in the original
    # (mirror_pairs._rebound): it names that place in the new registration instead.
    db.x("""update mirror_decision_members d set source_id=n.source_id,source_row=n.record_no,parser_version=i.parser_version
            from import_records o join import_records n on n.case_id=o.case_id and n.source_id=? and n.member_path=o.member_path
              and n.source_row=o.source_row join import_sources i on i.case_id=n.case_id and i.source_id=n.source_id
            where d.case_id=? and d.source_id=? and o.case_id=d.case_id and o.source_id=d.source_id and o.record_no=d.source_row
              and not exists (select 1 from mirror_decision_members e where e.case_id=d.case_id and e.decision_id=d.decision_id
                and e.flow_id=d.flow_id and e.source_id=n.source_id and e.source_row=n.record_no)""", [new_id, case_id, old_id])
    for table in _REGISTRATION:
        db.x(f"delete from {table} where case_id=? and source_id=?", [case_id, old_id])
    db.x("delete from import_column_decisions where import_id=?", [old_id])
    db.x("update import_intake_sessions set import_id=? where case_id=? and import_id=?", [new_id, case_id, old_id])
    # Its copy of the original is deleted by its registration, never directly (imports.purge_deleted_case_uploads).
    db.x("insert or ignore into import_file_gc(import_id,suffix,sha256,delete_after) values (?,?,?,?)",
         [old_id, old["suffix"], old["sha256"], imports._now()])
    db.x("delete from import_sessions where import_id=?", [old_id])


PAGE_SIZE = 50


def listed(case_id, page=1):
    """One page of the case's rows whose direction the original leaves open, or whether they count (``row_status``): those
    that wait, then those given a direction."""
    with db.read_lock():
        items = [*({**row, "direction": None} for row in source_ledger.open_rows(case_id)), *source_ledger.answered_rows(case_id)]
    fields = ("source_id", "record_no", "member_path", "source_row", "filename", "trade_time", "amount", "currency", "summary",
              "note", "direction")
    return {"case_id": str(case_id), "page": page, "page_size": PAGE_SIZE, "total": len(items),
            "items": [{**{key: item[key] for key in fields}, **({"row_status": {
                "field": item["field"], "value": None, "candidates": item["candidates"], "reason": item["note"]}} if item.get("field") == "status" else {})} for item in items[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]]}
