"""What an original asks of a whole table and the user answers once for its rows, listed with the rows it is about.

The unit of its amounts (``table_question_scope.unit_question``), and which way the payments with a minus between a named
payer and payee moved. ``import_answers`` keeps the answers. The tables of one sheet or file that ask the same under the
same headings, as on every page of a print, are one question.
"""
import json

from app import analysis_snapshot, db, source_ledger, table_amount_sign, table_question_scope

from . import import_answers, import_column_decision

SHOWN = 5   # of the rows a question is about
_COUNTS = {}


def _sessions(case_id, sources):
    """{source: (its request, the heading rows of its members by path)} of those whose original can be read again."""
    return {row["import_id"]: (json.loads(row["request_json"] or "{}"), import_answers.headings(row["result_json"]))
            for row in db.q_raw("""select s.import_id,s.request_json,s.result_json from import_sessions s join import_source_operations o
                on o.case_id=s.case_id and o.source_id=s.import_id and o.active where s.case_id=? and s.stage='done' and s.source_state='retained'
                and s.import_id in (select unnest(?::varchar[]))""", [case_id, sorted(sources)])} if sources else {}


def _waiting(case_id):
    """The questions no answer and no other book settles, as ``listed`` gives them; of the rows, what ``_about`` needs."""
    asked = {}
    for item in source_ledger.open_questions(case_id):
        if item["field"] in import_answers.TABLES:
            asked.setdefault(item["source_id"], {})[item["record_no"]] = item
    sessions = _sessions(case_id, asked)
    found = {}
    for source_id, records in sorted(asked.items()):
        lines = sessions[source_id][1] if source_id in sessions else {}
        for row in db.q_raw("""select record_no,member_path,source_row,details_json from import_records where case_id=? and source_id=?
                and record_no in (select unnest(?::bigint[])) order by record_no""", [case_id, source_id, sorted(records)]):
            details, path, number = json.loads(row["details_json"]), row["member_path"], int(row["source_row"])
            for field in import_answers.TABLES:
                # Without its import a row still asks, but nobody can say where its table begins.
                if question := import_answers.table_question(field, details, number, lines.get(path) or ((0,) if source_id not in sessions else ())):
                    item = found.setdefault((source_id, path, field, import_answers.alike(question)), {
                        "source_id": source_id, "member_path": path, "source_row": number, "field": field, "reason": question["reason"], "value": None,
                        "candidates": question["choices"], "cells": question["cells"], "answerable": source_id in sessions, "tables": [], "asked": []})
                    item["tables"].append(str(question["table"]))
                    item["asked"].append(records[row["record_no"]])
    return list(found.values())


def _answered(case_id):
    """The same of the answers in force, each with the spans of rows it was given for."""
    sources = {row["source_id"] for field in import_answers.TABLES for row in import_answers.told(case_id, field)}
    found = {}
    for source_id, (request, lines) in _sessions(case_id, sources).items():
        for given in request.get(import_column_decision.ROWS, ()):
            if given.get("field") not in import_answers.TABLES:
                continue
            item = found.setdefault((source_id, given["member_path"], given["field"], given["with"]), {
                "source_id": source_id, "member_path": given["member_path"], "source_row": given["source_row"], "field": given["field"], "reason": given["reason"],
                "value": given["value"], "candidates": given["choices"], "cells": given["cells"], "answerable": True, "spans": []})
            at = given["table"] + 1
            below = next((row for row in lines.get(given["member_path"], ()) if row > given["table"]), 2 ** 62)
            for first, last in [*given.get("except", ()), [below, below]]:
                if at < first:
                    item["spans"].append((at, first - 1))
                at = last + 1
    return list(found.values())


def counts(case_id):
    """``{waiting, answered}`` of ``listed``, None where there is neither."""
    key, revision = (str(db.DB_PATH), int(case_id)), analysis_snapshot.revision(case_id)
    held = _COUNTS.get(key)
    if held is None or held[0] != revision:
        found = {"waiting": len(_waiting(case_id)), "answered": len(_answered(case_id))}
        if len(_COUNTS) >= 32:
            _COUNTS.clear()
        held = _COUNTS[key] = revision, found if any(found.values()) else None
    return held[1]


def _about(case_id, item):
    """How many rows a question is about, and the first of them."""
    if item["field"] == import_answers.ORIENTATION and "asked" in item:
        rows = [{**row, "trade_time": row["written_time"]} for row in source_ledger._stated_rows(case_id, item["asked"][:SHOWN])]
        return {"count": len(item["asked"]), "rows": [
            {**{key: row[key] for key in ("source_row", "trade_time", "amount", "currency")},
             "printed": next((cell["raw"] for cell in row["cells"] if cell["role"] == "amount"), None)} for row in rows]}
    if "tables" in item:
        scope, given = f"json_extract_string(r.details_json,'$.{table_question_scope.SCALE}') in (select unnest(?::varchar[]))", [item["tables"]]
    else:
        scope = "exists (select 1 from (select unnest(?::bigint[]) low,unnest(?::bigint[]) high) s where r.source_row between s.low and s.high)"
        given = [[low for low, _ in item["spans"]], [high for _, high in item["spans"]]]
        if item["field"] == import_answers.ORIENTATION:
            scope += " and json_extract_string(r.details_json,'$.sign_convention')=?"
            given.append(table_amount_sign.TOLD_ORDERS[item["value"]])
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
    items = [*_waiting(case_id), *_answered(case_id)]
    sources = sorted({item["source_id"] for item in items})
    names = {row["source_id"]: row["filename"] for row in db.q_raw("select source_id,filename from import_sources where case_id=?", [case_id])}
    sheets = {(row["source_id"], row["member_path"]): row["sheet"] or "" for row in db.q_raw("""select source_id,member_path,
        any_value(json_extract_string(details_json,'$.sheet')) sheet from import_records where case_id=? and source_id in (select unnest(?::varchar[]))
        group by all""", [case_id, sources])} if sources else {}
    return [{**{key: value for key, value in item.items() if key not in ("tables", "spans", "asked")}, **_about(case_id, item),
             "filename": names.get(item["source_id"], ""), "sheet": sheets.get((item["source_id"], item["member_path"]), ""),
             "cells": [{"heading": cell["heading"], "raw": cell["raw"]} for cell in item["cells"]]}
            for item in sorted(items, key=lambda item: (item["value"] is not None, names.get(item["source_id"], ""), item["source_id"],
                                                        item["member_path"], item["source_row"]))]


def question_of(case_id, flow_id):
    """What the table of a counted record asks, or was told, as ``import_answers.question_of`` gives a row's own, or None."""
    if not counts(case_id):
        return None
    places = db.q_raw("""select r.source_id,r.member_path,r.source_row,json_extract_string(r.details_json,'$.' || ?) asked,
            json_extract_string(r.details_json,'$.sign_convention') said from flow_sources l
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        where l.case_id=? and l.flow_id=? order by r.source_id,r.record_no""", [table_question_scope.SCALE, case_id, int(flow_id)])
    items = [*_waiting(case_id), *_answered(case_id)]
    for place in places:
        for item in items:
            if (item["source_id"], item["member_path"]) != (place["source_id"], place["member_path"]) or not item["answerable"]:
                continue
            if "tables" in item:
                about = item["field"] == import_answers.UNIT and place["asked"] in item["tables"]
            else:
                about = (any(low <= place["source_row"] <= high for low, high in item["spans"])
                         and (item["field"] != import_answers.ORIENTATION or place["said"] == table_amount_sign.TOLD_ORDERS[item["value"]]))
            if about:
                return {**{key: item[key] for key in ("source_id", "member_path", "source_row", "field", "value", "candidates")},
                        "counted_as": None, "covers": max(0, _about(case_id, item)["count"] - 1), "currency": None}
    return None
