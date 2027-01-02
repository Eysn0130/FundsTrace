"""What an original asks of a whole table and the user answers once for its rows, listed with the rows it is about.

The unit of its amounts (``table_question_scope.unit_question``), which way the payments with a minus between a named
payer and payee moved, which currency it writes so that nobody can read it (``table_currency_answer``), and whose number a column holds
(``table_party_answer``). ``import_answers`` keeps the answers. The tables of one sheet or file that ask the same under the
same headings, as on every page of a print, are one question.
"""
import json

from app.table_cancellation_links import active_support_sql
from app import analysis_snapshot, db, source_ledger, table_amount_sign, table_currency_answer, table_import, table_party_answer, table_question_scope, unit_statement_reading

from . import import_answers, import_column_decision

SHOWN = 5   # of the rows a question is about
_COUNTS = {}
# {field: answer -> (the detail of each row the answer holds for, what it says)}
_TOLD = {import_answers.UNIT: lambda value: (table_question_scope.TOLD_UNIT, value),
         import_answers.ORIENTATION: lambda value: ("sign_convention", table_amount_sign.TOLD_ORDERS[value])}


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
        if item["field"] in import_answers.TABLES.values():
            asked.setdefault(item["source_id"], {}).setdefault(item["record_no"], {}).setdefault(item["field"], item)
    # This one stands beside what else a row asks, and changes no total (``source_ledger.reversal_suspects``).
    for row in db.q_raw(f"""select r.source_id,r.record_no from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
            where r.case_id=? and contains(r.details_json,'"{table_amount_sign.PARTY_FIELD}"') and r.disposition in ('imported','duplicate')
              and {active_support_sql('p')}""", [case_id]):
        asked.setdefault(row["source_id"], {}).setdefault(row["record_no"], {})["party"] = {**row, "currency": ""}
    sessions = _sessions(case_id, asked)
    found = {}
    for source_id, records in sorted(asked.items()):
        lines = sessions[source_id][1] if source_id in sessions else {}
        for row in db.q_raw("""select record_no,member_path,source_row,details_json from import_records where case_id=? and source_id=?
                and record_no in (select unnest(?::bigint[])) order by record_no""", [case_id, source_id, sorted(records)]):
            details, path, number = json.loads(row["details_json"]), row["member_path"], int(row["source_row"])
            for field, name in import_answers.TABLES.items():
                if name not in records[row["record_no"]]:
                    continue
                # Without its import a row still asks, but nobody can say where its table begins.
                if question := import_answers.table_question(field, details, number, lines.get(path) or ((0,) if source_id not in sessions else ())):
                    item = found.setdefault((source_id, path, field, import_answers.alike(question)), {
                        "source_id": source_id, "member_path": path, "source_row": number, "field": field, "reason": question["reason"], "value": None,
                        "candidates": question["choices"], "cells": question["cells"], "answerable": source_id in sessions, "tables": [], "asked": [],
                        "key": question.get("key")})
                    item["tables"].append(str(question["table"]))
                    item["asked"].append(records[row["record_no"]][name])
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
                "value": given["value"], "candidates": given["choices"], "cells": given["cells"], "answerable": True, "spans": [], "key": given.get("key"), "counted": 0, "numbers": []})
            item["counted"] += given.get("asked", {}).get("count", 0)
            item["numbers"] += given.get("asked", {}).get("rows", ())
            item["spans"].append((given["table"] + 1, next((row for row in lines.get(given["member_path"], ()) if row > given["table"]), 2 ** 62) - 1))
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


# What tells the rows one answer holds for: how each states its currency, and the account or the line beside the table it is open for.
_STATED = f"""concat_ws(chr(31),json_extract_string(r.details_json,'$.currency_basis'),
    case when starts_with(json_extract_string(r.details_json,'$.currency_basis'),'{table_import.TOLD_OPEN_CURRENCY_BASIS[:5]}')
      then json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.row.self_account') else '' end,
    case when json_extract_string(r.details_json,'$.currency_basis')='{table_import.UNBOUND_CURRENCY_BASIS}'
      then coalesce(json_extract_string(r.details_json,'$.{unit_statement_reading.CURRENCY_QUESTION_FIELD}'),json_extract_string(r.details_json,'$.reason'),'')
      else '' end)"""


def _open_alike(case_id, item):
    """Every ``_STATED`` of the member that leaves the currency open as the asking row does."""
    found = []
    for row in db.q_raw(f"""select distinct {_STATED} stated from import_records r where r.case_id=? and r.source_id=? and r.member_path=?
            and r.disposition in ('imported','duplicate')""", [case_id, item["source_id"], item["member_path"]]):
        basis, own, line = (row["stated"].split("\x1f") + ["", ""])[:3]
        details = {"currency_basis": basis, "source_ledger_evidence": {"row": {"self_account": own}},
                   **({unit_statement_reading.CURRENCY_QUESTION_FIELD: line} if line.startswith("{") else {"reason": line})}
        if table_currency_answer.key(details) == item["key"]:
            found.append(row["stated"])
    return found


def _scope(case_id, item):
    """(SQL on a counted row ``r`` of the member, its parameters): whether the question or its answer is about it."""
    if "tables" in item:
        if item["field"] == import_answers.UNIT:
            return f"json_extract_string(r.details_json,'$.{table_question_scope.SCALE}') in (select unnest(?::varchar[]))", [item["tables"]]
        if item["field"] in table_currency_answer.FIELDS and item["key"][0] not in ("row", "original"):
            return f"{_STATED} in (select unnest(?::varchar[]))", [_open_alike(case_id, item)]
        return "r.record_no in (select unnest(?::bigint[]))", [[row["record_no"] for row in item["asked"]]]
    within = "exists (select 1 from (select unnest(?::bigint[]) low,unnest(?::bigint[]) high) s where r.source_row between s.low and s.high)"
    if item["field"] in table_party_answer.FIELDS:
        return "r.source_row in (select unnest(?::bigint[]))", [item["numbers"]]
    spans = [[low for low, _ in item["spans"]], [high for _, high in item["spans"]]]
    if item["field"] in _TOLD:
        detail, said = _TOLD[item["field"]](item["value"])
        return f"{within} and json_extract_string(r.details_json,'$.{detail}')=?", [*spans, said]
    if item["field"] in table_currency_answer.FIELDS:
        told = "json_extract_string(r.details_json,'$.currency_basis')=?"
        said = table_currency_answer.basis(item["key"], item["value"])
        if item["key"][0] == "original":
            return f"{within} and {told}", [*spans, said]
        if item["key"][0] == "account":
            return told + " and json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.row.self_account')=?", [said, item["key"][1]]
        return told, [said]
    return within, spans


def _about(case_id, item):
    """How many rows a question is about, and the first of them."""
    if "asked" in item and (item["field"] == import_answers.ORIENTATION or item["key"] and item["key"][0] == "row"):
        rows = [{**row, "trade_time": row["written_time"]} for row in source_ledger._stated_rows(case_id, item["asked"][:SHOWN])]
        return {"count": len(item["asked"]), "rows": [
            {**{key: row[key] for key in ("source_row", "trade_time", "amount", "currency")},
             "printed": next((cell["raw"] for cell in row["cells"] if cell["role"] in ("amount", "income", "expense") and cell["raw"]), None)} for row in rows]}
    scope, given = _scope(case_id, item)
    rows = db.q_raw(f"""select r.source_row,f.trade_time,f.amount,f.currency,count(*) over () n from import_records r
        join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where r.case_id=? and r.source_id=? and r.member_path=? and r.disposition in ('imported','duplicate') and {scope}
        order by r.source_row limit {SHOWN}""", [case_id, item["source_id"], item["member_path"], *given])
    return {"count": item.get("counted") or (rows[0]["n"] if rows else 0), "rows": [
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
    return [{**{key: value for key, value in item.items() if key not in ("tables", "spans", "asked", "key", "counted", "numbers")}, **_about(case_id, item),
             "filename": names.get(item["source_id"], ""), "sheet": sheets.get((item["source_id"], item["member_path"]), ""),
             "cells": [{"heading": cell["heading"], "raw": cell["raw"]} for cell in item["cells"]]}
            for item in sorted(items, key=lambda item: (item["value"] is not None, names.get(item["source_id"], ""), item["source_id"],
                                                        item["member_path"], item["source_row"]))]


def question_of(case_id, flow_id):
    """What the table of a counted record asks, or was told, as ``import_answers.question_of`` gives a row's own, or None."""
    if not counts(case_id):
        return None
    places = db.q_raw("""select r.source_id,r.member_path,r.record_no from flow_sources l
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        where l.case_id=? and l.flow_id=? order by r.source_id,r.record_no""", [case_id, int(flow_id)])
    items = [item for item in (*_waiting(case_id), *_answered(case_id)) if item["answerable"]]
    for place in places:
        for item in items:
            if (item["source_id"], item["member_path"]) != (place["source_id"], place["member_path"]):
                continue
            scope, given = _scope(case_id, item)
            if db.q_raw(f"select 1 from import_records r where r.case_id=? and r.source_id=? and r.record_no=? and {scope}",
                        [case_id, place["source_id"], place["record_no"], *given]):
                return {**{key: item[key] for key in ("source_id", "member_path", "source_row", "field", "value", "candidates")},
                        "counted_as": None, "covers": max(0, _about(case_id, item)["count"] - 1), "currency": None}
    return None
