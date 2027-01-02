"""What an original asks of a whole table and the user answers once for its rows, listed with the rows it is about.

So far the unit of its amounts (``table_question_scope.unit_question``, ``import_answers``). The tables of one sheet or file
that ask the same, as under a heading printed again on every page, are one question.
"""
import json

from app import analysis_snapshot, db, source_ledger, table_question_scope

from . import import_answers, import_column_decision

SHOWN = 5   # of the rows a question is about
_COUNTS = {}


def _sessions(case_id, sources):
    """{source: (its request, the heading rows of its members by path)} of those whose original can be read again."""
    return {row["import_id"]: (json.loads(row["request_json"] or "{}"), {
        item["member_path"]: item.get("header_rows") or () for item in (json.loads(row["result_json"] or "{}").get("table_summary") or {}).get("documents", ())})
        for row in db.q_raw("""select s.import_id,s.request_json,s.result_json from import_sessions s join import_source_operations o
            on o.case_id=s.case_id and o.source_id=s.import_id and o.active where s.case_id=? and s.stage='done' and s.source_state='retained'
            and s.import_id in (select unnest(?::varchar[]))""", [case_id, sorted(sources)])}


def _open(case_id):
    """{(source, member, reason): [(the row that asks, its question)]} of what no other book settles."""
    asked = {(item["source_id"], item["record_no"]) for item in source_ledger.open_questions(case_id) if item["field"] == "unit"}
    found = {}
    for source_id in sorted({source for source, _ in asked}):
        numbers = sorted(number for source, number in asked if source == source_id)
        for row in db.q_raw("""select member_path,source_row,details_json from import_records where case_id=? and source_id=?
                and record_no in (select unnest(?::bigint[])) order by record_no""", [case_id, source_id, numbers]):
            if question := table_question_scope.unit_question(json.loads(row["details_json"])):
                found.setdefault((source_id, row["member_path"], question["reason"]), []).append((int(row["source_row"]), question))
    return found


def _told(case_id):
    """{(source, member, the row it was given at): [(row, its answer)]} of the units given."""
    sources = {row["source_id"] for row in import_answers.told(case_id, import_answers.UNIT)}
    found = {}
    for source_id, (request, _) in (_sessions(case_id, sources) if sources else {}).items():
        for item in request.get(import_column_decision.ROWS, ()):
            if item.get("field") == import_answers.UNIT:
                found.setdefault((source_id, item["member_path"], item["with"]), []).append((item["source_row"], item))
    return found


def counts(case_id):
    """``{waiting, answered}`` of ``listed``, None where there is neither."""
    key, revision = (str(db.DB_PATH), int(case_id)), analysis_snapshot.revision(case_id)
    held = _COUNTS.get(key)
    if held is None or held[0] != revision:
        found = {"waiting": len(_open(case_id)), "answered": len(_told(case_id))}
        if len(_COUNTS) >= 32:
            _COUNTS.clear()
        held = _COUNTS[key] = revision, found if any(found.values()) else None
    return held[1]


def _spans(tables, headers):
    """[(first, last)] of the rows an answer is about. ``tables``: [(heading row, [[first, last]] of the other rows there)]."""
    found = []
    for table, others in tables:
        at = table + 1
        for first, last in [*others, [next((row for row in sorted(headers) if row > table), 2 ** 62)] * 2]:
            if at < first:
                found.append((at, first - 1))
            at = last + 1
    return found


def _items(case_id):
    """Every question, those that wait first, with the rows it is about: ``tables`` that ask it, or ``spans`` an answer holds for."""
    waiting, told = _open(case_id), _told(case_id)
    sessions = _sessions(case_id, {source for source, *_ in (*waiting, *told)})
    return [*({"source_id": source_id, "member_path": path, "source_row": asked[0][0], "field": "unit", "reason": reason, "value": None,
               "candidates": asked[0][1]["choices"], "cells": asked[0][1]["cells"], "answerable": source_id in sessions,
               "tables": [str(question["table"]) for _, question in asked]} for (source_id, path, reason), asked in waiting.items()),
            *({"source_id": source_id, "member_path": path, "source_row": given[0][0], "field": "unit", "reason": given[0][1]["reason"],
               "value": given[0][1]["value"], "candidates": given[0][1]["choices"], "cells": given[0][1]["cells"], "answerable": True,
               "spans": _spans([(item["table"], item["except"]) for _, item in given], sessions[source_id][1].get(path, ()))}
              for (source_id, path, _), given in told.items())]


def _about(case_id, item):
    """How many rows that count a question is about, and the first of them."""
    if "tables" in item:
        scope, given = f"json_extract_string(r.details_json,'$.{table_question_scope.SCALE}') in (select unnest(?::varchar[]))", [item["tables"]]
    else:
        scope = "exists (select 1 from (select unnest(?::bigint[]) low,unnest(?::bigint[]) high) s where r.source_row between s.low and s.high)"
        given = [[low for low, _ in item["spans"]], [high for _, high in item["spans"]]]
    rows = db.q_raw(f"""select r.source_row,f.trade_time,f.amount,f.currency,count(*) over () n from import_records r
        join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where r.case_id=? and r.source_id=? and r.member_path=? and r.disposition in ('imported','duplicate') and {scope}
        order by r.source_row limit {SHOWN}""", [case_id, item["source_id"], item["member_path"], *given])
    return {"count": rows[0]["n"] if rows else 0, "rows": [
        {"source_row": row["source_row"], "trade_time": row["trade_time"] and row["trade_time"].isoformat(sep=" "),
         "amount": None if row["amount"] is None else format(row["amount"], ".2f"), "currency": row["currency"] or ""} for row in rows]}


def listed(case_id):
    """The questions that wait, then those answered."""
    items = _items(case_id)
    sources = sorted({item["source_id"] for item in items})
    names = {row["source_id"]: row["filename"] for row in db.q_raw("select source_id,filename from import_sources where case_id=?", [case_id])}
    sheets = {(row["source_id"], row["member_path"]): row["sheet"] or "" for row in db.q_raw("""select source_id,member_path,
        any_value(json_extract_string(details_json,'$.sheet')) sheet from import_records where case_id=? and source_id in (select unnest(?::varchar[]))
        group by all""", [case_id, sources])} if sources else {}
    return [{**{key: value for key, value in item.items() if key not in ("tables", "spans")}, **_about(case_id, item),
             "filename": names.get(item["source_id"], ""), "sheet": sheets.get((item["source_id"], item["member_path"]), ""),
             "cells": [{"heading": cell["heading"], "raw": cell["raw"]} for cell in item["cells"]]}
            for item in sorted(items, key=lambda item: (item["value"] is not None, names.get(item["source_id"], ""), item["source_id"],
                                                        item["member_path"], item["source_row"]))]


def question_of(case_id, flow_id):
    """What the table of a counted record asks, or was told, as ``import_answers.question_of`` gives a row's own, or None."""
    places = db.q_raw("""select r.source_id,r.member_path,r.source_row,json_extract_string(r.details_json,'$.' || ?) asked from flow_sources l
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        where l.case_id=? and l.flow_id=? order by r.source_id,r.record_no""", [table_question_scope.SCALE, case_id, int(flow_id)])
    items = _items(case_id) if counts(case_id) else ()
    for place in places:
        for item in items:
            if (item["source_id"], item["member_path"]) == (place["source_id"], place["member_path"]) and item["answerable"] and (
                    place["asked"] in item["tables"] if "tables" in item else any(low <= place["source_row"] <= high for low, high in item["spans"])):
                return {**{key: item[key] for key in ("source_id", "member_path", "source_row", "field", "value", "candidates")},
                        "counted_as": None, "covers": max(0, _about(case_id, item)["count"] - 1), "currency": None}
    return None
