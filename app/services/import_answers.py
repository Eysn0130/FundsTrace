"""What the user says about a table of an import, at the original row that asks for it.

One kind of thing with several fields: ``{member_path, source_row, field, value}``, value None taking the answer back.
``direction`` ("in", "out") is read with the original again and may turn the other rows of its table
(``import_row_direction_answer``). So is ``account``: whether the account printed above a table is the holder's own
("statement") or another party's ("dealings"), whose rows then wait for want of an own account. And so is ``status``: whether
one row counts ("counted", "not_counted"), or which of the two its question names (``table_amount_sign.PAIR_ANSWERS``); and ``rows``: whether all rows of a table that
may be another table's count, said at the one that asks. Every other field is a ``Field`` that its own module registers: its answer changes
nothing in the import, is kept and is read by ``told``. All stand in one list of the import's request
(``import_column_decision.ROWS``), which every new reading of the original carries over; an answer also stands in the
details of the row it was given at (``FIELD``), so that a case package holds it.
"""
import json
from typing import Callable, NamedTuple

from app import db, table_status
from app.table_amount_sign import ALL_LEFT_OUT, ANSWER_AGAINST, PAIR_ANSWERS, QUESTION, USER_ANSWERS as FIELD, valid_question

from . import import_column_decision, import_row_direction_answer, imports
from .cases import ServiceError

DIRECTION = "direction"
ACCOUNT = import_column_decision.ACCOUNT
STATUS = import_column_decision.STATUS
PARTS = import_column_decision.PARTS
READ_AGAIN = {DIRECTION: ("in", "out"), ACCOUNT: ("statement", "dealings"), STATUS: ("counted", "not_counted", *PAIR_ANSWERS), PARTS: ("counted", "not_counted", ALL_LEFT_OUT)}


class Field(NamedTuple):
    valid: Callable        # (value) -> bool, never asked about None
    may_answer: Callable   # (case_id, source_id, member_path, source_row) -> bool, asked before an answer is stored


FIELDS = {}   # {field: Field} beside those of READ_AGAIN


def answer(case_id, source_id, items, accounts=None):
    """Store or take back answers of one field for rows of one import; one of READ_AGAIN starts the import that replaces it."""
    fields = {item["field"] for item in items}
    if len(fields) != 1 or len({(item["member_path"], item["source_row"]) for item in items}) != len(items):
        raise ServiceError(422, "answer_invalid", "一次只能回答同一类问题，同一原行只能回答一次")
    [field] = fields
    if field not in READ_AGAIN and field not in FIELDS or any(item["value"] is not None and not (
            item["value"] in READ_AGAIN[field] if field in READ_AGAIN else FIELDS[field].valid(item["value"])) for item in items):
        raise ServiceError(422, "answer_invalid", "所选内容不是这一问题的答案")
    if accounts is not None and (field != DIRECTION or len(items) != 1):
        raise ServiceError(422, "answer_invalid", "只有一行的收付方向可以同时回答本表其他账号")
    if field == DIRECTION:
        return import_row_direction_answer.answer(case_id, source_id, [
            {"member_path": item["member_path"], "source_row": item["source_row"], "direction": item["value"]} for item in items], accounts)
    if field in (ACCOUNT, PARTS):
        return _answer_table(case_id, source_id, field, {(item["member_path"], item["source_row"]): item["value"] for item in items})
    if field == STATUS:
        return _answer_status(case_id, source_id, {(item["member_path"], item["source_row"]): item["value"] for item in items})
    with db.transaction():
        _, request = import_row_direction_answer.original(case_id, source_id)
        given = {(item["member_path"], item["source_row"]): item["value"] for item in items}
        kept = [item for item in request.get(import_column_decision.ROWS, ())
                if item.get("field", DIRECTION) != field or (item["member_path"], item["source_row"]) not in given]
        if any(value is not None and not FIELDS[field].may_answer(case_id, source_id, *place) for place, value in given.items()):
            raise ServiceError(409, "answer_settled", "所选原行没有这一问题，或已由原件认定，请刷新后核对")
        kept += [{"member_path": path, "source_row": row, "field": field, "value": value, "at": import_row_direction_answer.now()}
                 for (path, row), value in sorted(given.items()) if value is not None]
        request.pop(import_column_decision.ROWS, None)
        if kept:
            request[import_column_decision.ROWS] = kept
        db.x("update import_sessions set request_json=? where case_id=? and import_id=?",
             [json.dumps(request, ensure_ascii=False, separators=(",", ":")), case_id, source_id])
        write(case_id, source_id, request, given)
        from app import analysis_snapshot
        analysis_snapshot.invalidate(case_id)
    return {"case_id": str(case_id), "import_id": source_id, "started": False}


def account_choice(details):
    """What a row says of the account printed above its table: {"value"} as answered, None where it asks, or None."""
    for item in json.loads(details.get(FIELD) or "[]"):
        if item["field"] == ACCOUNT:
            return {"value": item["value"]}
    asked = json.loads(details.get(QUESTION) or "{}")
    return {"value": None} if asked.get("field") == ACCOUNT and asked.get("table") else None


def _answer_table(case_id, source_id, field, given):
    """What is said at one row of its whole table, or of all rows that may be another table's."""
    with db.transaction():
        old, _ = import_row_direction_answer.original(case_id, source_id)
    with imports.original_again(old) as new_id, db.transaction():
        old, request = import_row_direction_answer.original(case_id, source_id)
        rows = list(request.get(import_column_decision.ROWS, ()))
        kept = {(item["member_path"], item["source_row"]): item for item in rows if item.get("field") == field}
        others = [item for item in rows if item.get("field") != field]
        for (path, row), value in given.items():
            before = kept.pop((path, row), None)
            found = db.q_raw("""select details_json from import_records where case_id=? and source_id=? and member_path=?
                and source_row=?""", [case_id, source_id, path, row])
            asked = json.loads(json.loads(found[0]["details_json"]).get(QUESTION) or "{}") if found else {}
            stated = "table" if field == ACCOUNT else "lines"   # What the answer is said of.
            meant = before[stated] if before else asked.get(stated) if asked.get("field") == field else None
            if meant is None:
                raise ServiceError(409, "answer_settled", "所选原行没有这一问题，或已由原件认定，请刷新后核对")
            if field == PARTS and value is not None and value not in (_part_answers(before["value"]) if before else asked["candidates"]):
                raise ServiceError(422, "answer_invalid", "所选内容不是这一问题的答案")
            if value == (before or {}).get("value"):
                raise ServiceError(409, "answer_unchanged", "所选内容与现有记录相同")
            if value is not None:
                kept[path, row] = {"member_path": path, "source_row": row, "field": field, "value": value,
                                   "at": import_row_direction_answer.now(), stated: meant}
        import_row_direction_answer.replace(old, new_id, request, [item for _, item in sorted(kept.items())] + others,
                                            [(path, row, "") for path, row in sorted(given)])
    return import_row_direction_answer.started(case_id, new_id)


def _part_answers(value):
    """The answers open to rows that ``value`` was said of."""
    return [ALL_LEFT_OUT] if value == ALL_LEFT_OUT else ["counted", "not_counted"]


def status_choice(details, disposition=None):
    """What a row says of whether it counts, or the rows it speaks for: {"field", "value", "candidates", "against", "reason"},
    ``value`` None where it asks, or None. ``disposition``: of its record; no text says "counts" of one that doesn't.
    ``reason``: why it asks. ``against``: what its original says otherwise, as it is read now."""
    asked = json.loads(details[QUESTION]) if valid_question(details.get(QUESTION)) else {}
    said = next((item for item in json.loads(details.get(FIELD) or "[]") if item["field"] in (PARTS, STATUS)), None)
    if said is None and asked.get("field") not in (PARTS, STATUS):
        return None
    # An answer that the original speaks against asks to be confirmed (``ANSWER_AGAINST`` says what it is).
    asks = asked.get("field") in (PARTS, STATUS)
    against = details.get(ANSWER_AGAINST)
    if said and not asks and said["value"] in ("counted", "both_counted", "other_not_counted") and disposition in ("non_transaction", "cancelled", "auxiliary"):
        against = table_status.STILL_OUT.format(details.get("reason") or "")
    return {"field": (asked if asks else said)["field"], "value": None if asks else said["value"],
            "candidates": asked["candidates"] if asks else sorted(PAIR_ANSWERS) if said["value"] in PAIR_ANSWERS else _part_answers(said["value"]),
            "against": against, "reason": asked["reason"] if asks else None}


def _status_rows(case_id, source_id, places):
    """{place: (disposition, details)} of the rows at ``places``."""
    return {place: (row["disposition"], json.loads(row["details_json"])) for row in db.q_raw(
        """select member_path,source_row,disposition,details_json from import_records where case_id=? and source_id=?
           and source_row in (select unnest(?::bigint[]))""", [case_id, source_id, sorted({row for _, row in places})])
        if (place := (row["member_path"], int(row["source_row"]))) in places}


def _answer_status(case_id, source_id, given):
    """Say whether rows count, or take it back. Every other print of a payment in this import takes its answer too
    (``of``: the row it was said at), so that none of them counts on by itself."""
    with db.transaction():
        old, _ = import_row_direction_answer.original(case_id, source_id)
    with imports.original_again(old) as new_id, db.transaction():
        old, request = import_row_direction_answer.original(case_id, source_id)
        rows = list(request.get(import_column_decision.ROWS, ()))
        kept = {(item["member_path"], item["source_row"]): item for item in rows if item.get("field") == STATUS}
        others = [item for item in rows if item.get("field") != STATUS]
        # An answer that came with that of another print of the payment, or of the row that names this one, is changed
        # where it was given.
        at = {place: tuple(kept[place]["of"]) if kept.get(place, {}).get("of") else place for place in given}
        for place, lead in at.items():
            if place != lead and kept[lead].get("other") == place[1] and given[place] is not None:
                given[place] = {"counted": "both_counted", "not_counted": "other_not_counted"}.get(given[place])
                if given[place] is None:
                    raise ServiceError(422, "answer_invalid", "所选内容不是这一问题的答案")
        if len(set(at.values())) != len(at):
            raise ServiceError(422, "answer_invalid", "一次只能回答同一类问题，同一原行只能回答一次")
        given = {at[place]: value for place, value in given.items()}
        found, changed, out = _status_rows(case_id, source_id, set(given)), set(given), set()
        copied = import_row_direction_answer._copies(case_id, source_id, given)
        now = import_row_direction_answer.now()
        for place, value in given.items():
            before = kept.pop(place, None)
            details = found[place][1] if place in found else {}
            asked = json.loads(details[QUESTION]) if valid_question(details.get(QUESTION)) else {}
            if before is None and asked.get("field") != STATUS:
                raise ServiceError(409, "answer_settled", "所选原行没有这一问题，或已由原件认定，请刷新后核对")
            asks = asked.get("field") == STATUS
            other = asked.get("other") if asks else before.get("other")
            if value is not None and value not in (PAIR_ANSWERS if other else ("counted", "not_counted")):
                raise ServiceError(422, "answer_invalid", "所选内容不是这一问题的答案")
            if value == (before or {}).get("value") and not (asks and value):
                raise ServiceError(409, "answer_unchanged", "所选内容与现有记录相同")
            for copy in [copy for copy, item in kept.items() if tuple(item.get("of") or ()) == place]:
                kept.pop(copy)
                changed.add(copy)
            if value is None:
                continue
            said = {"field": STATUS, "at": now}
            kept[place] = {"member_path": place[0], "source_row": place[1], "value": value, **said, **({"other": other} if other else {}),
                           # Said again of a row since read as a total: asked no more.
                           **({"confirmed": True} if before and (asks or before.get("confirmed")) and value == "counted" else {})}
            partner = (place[0], other) if other else None
            gone = {place} if value in ("not_counted", "neither_counted") else set()
            if value in ("neither_counted", "other_not_counted"):
                gone.add(partner)
            out |= gone
            rows_said = {place, *([partner] if partner else ())}
            prints = {**copied, **import_row_direction_answer._copies(case_id, source_id, rows_said - {place})}
            asking = _status_rows(case_id, source_id, {copy for row in rows_said - gone for copy in prints.get(row, ())})
            if partner:
                # What was said of the other row before gives way, and its row shows what holds now.
                if partner in given:
                    raise ServiceError(422, "answer_invalid", "同一笔的两行不能分别回答")
                for copy in [copy for copy, item in kept.items() if tuple(item.get("of") or ()) == partner]:
                    kept.pop(copy)
                    changed.add(copy)
                kept[partner] = {"member_path": partner[0], "source_row": partner[1], "value": "not_counted" if partner in gone else "counted",
                                 **said, "of": list(place)}
                changed.add(partner)
            for row in rows_said:
                for copy in prints.get(row, ()):
                    if copy in given or copy == place:
                        raise ServiceError(422, "answer_invalid", "同一笔的两行不能分别回答")
                    # A print that asks nothing counts by itself, which an answer that it counts leaves as it is.
                    if row in gone or (json.loads(asking[copy][1].get(QUESTION) or "{}")).get("field") == STATUS:
                        kept[copy] = {"member_path": copy[0], "source_row": copy[1], "value": "not_counted" if row in gone else "counted",
                                      **said, "of": list(place)}
                        changed.add(copy)
        if shared := _counts_elsewhere(case_id, source_id, out | {place for place in changed if kept.get(place, {}).get("value") == "not_counted"}):
            raise ServiceError(409, "answer_shared", f"“{shared}”里也有这一笔，那一份没有疑问，仍会计入。请先核对或撤回那一份导入，再指定不计入")
        import_row_direction_answer.replace(old, new_id, request, [item for _, item in sorted(kept.items())] + others,
                                            [(path, row, "") for path, row in sorted(changed)])
    return import_row_direction_answer.started(case_id, new_id)


def _counts_elsewhere(case_id, source_id, places):
    """The name of another import whose print of one of these rows counts and asks nothing about it, or None: that one is
    no doubt of the row's, and would count on. One that asks as well is answered in its own import."""
    for row in db.q_raw("""select r.member_path,r.source_row,s.filename,m.details_json from import_records r
            join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flow_sources other on other.case_id=l.case_id and other.flow_id=l.flow_id and other.source_id<>l.source_id
            join import_source_operations o on o.case_id=other.case_id and o.source_id=other.source_id and o.active
            join import_sources s on s.case_id=other.case_id and s.source_id=other.source_id
            join import_records m on m.case_id=other.case_id and m.source_id=other.source_id and m.record_no=other.source_row
            where r.case_id=? and r.source_id=? and r.source_row in (select unnest(?::bigint[])) order by s.filename""",
                        [case_id, source_id, sorted({row for _, row in places})]) if places else ():
        if (row["member_path"], int(row["source_row"])) in places and (status_choice(json.loads(row["details_json"])) or {"value": ""})["value"] is not None:
            return row["filename"]
    return None


def said_to_count(request):
    """The rows an answer that is just being written says count."""
    given = {(path, row) for path, row, way in request.get(import_column_decision.ANSWERING, ()) if way == ""}
    return {place for item in request.get(import_column_decision.ROWS, ()) if item.get("field") == STATUS
            and item["value"] in ("counted", "both_counted", "other_not_counted") and (place := (item["member_path"], item["source_row"])) in given}


def require_status(case_id, source_id, request):
    """Inside the write: a row just said to count does, or asks what else it lacks; one said not to is out."""
    given = {(path, row) for path, row, way in request.get(import_column_decision.ANSWERING, ()) if way == ""}
    for item in request.get(import_column_decision.ROWS, ()):
        if item.get("field") == PARTS and item["value"] == "counted" and (item["member_path"], item["source_row"]) in given and not (
                _counted(case_id, source_id, item["member_path"]) > _counted(case_id, request[imports.REREAD_REPLACES_KEY], item["member_path"])):
            raise ServiceError(409, "answer_part_unread", imports._errors["answer_part_unread"])
    items = [item for item in request.get(import_column_decision.ROWS, ()) if item.get("field") == STATUS
             and (item["member_path"], item["source_row"]) in given]
    counted = said_to_count(request)
    left = ({(item["member_path"], item["source_row"]) for item in items} - counted) | {
        (item["member_path"], item["other"]) for item in items if item["value"] in ("neither_counted", "other_not_counted")}
    if not items:
        return
    others = {(item["member_path"], item["other"]) for item in items if item.get("other") and item["value"] == "both_counted"}
    for place, (disposition, details) in _status_rows(case_id, source_id, counted | left).items():
        if place in counted and disposition not in ("imported", "duplicate") and (place in others or not (disposition == "unresolved" and QUESTION in details)):
            code = "answer_pair_unread" if place in others else "answer_unread"
            raise ServiceError(409, code, imports._errors[code])
        if place in left and disposition in ("imported", "duplicate", "unresolved"):
            raise ServiceError(409, "answer_still_counted", imports._errors["answer_still_counted"])


def _counted(case_id, source_id, member_path):
    [row] = db.q_raw("""select count(*) n from import_records where case_id=? and source_id=? and member_path=?
        and disposition in ('imported','duplicate')""", [case_id, source_id, member_path])
    return row["n"]


def write(case_id, source_id, request, places=()):
    """Inside a write: put the kept answers of every field but ``direction`` into the details of their rows. ``places``:
    rows whose answers were just taken back as well."""
    stated = {place: [] for place in places}
    for item in request.get(import_column_decision.ROWS, ()):
        if item.get("field", DIRECTION) != DIRECTION:
            stated.setdefault((item["member_path"], item["source_row"]), []).append({key: item[key] for key in ("field", "value", "at")})
    for (path, row), items in stated.items():
        for record in db.q_raw("""select record_no,details_json from import_records where case_id=? and source_id=? and member_path=?
                and source_row=?""", [case_id, source_id, path, row]):
            details = json.loads(record["details_json"])
            details.pop(FIELD, None)
            if items:
                details[FIELD] = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
            db.x("update import_records set details_json=? where case_id=? and source_id=? and record_no=?",
                 [json.dumps(details, ensure_ascii=False, separators=(",", ":")), case_id, source_id, record["record_no"]])


def told(case_id, field):
    """The answers in force for ``field``: [{source_id, record_no, member_path, source_row, value, at}]."""
    from app.table_cancellation_links import active_support_sql
    return [{**{key: row[key] for key in ("source_id", "record_no", "member_path", "source_row")}, "value": item["value"], "at": item["at"]}
            for row in db.q_raw(f"""select r.source_id,r.record_no,r.member_path,r.source_row,json_extract_string(r.details_json,'$.{FIELD}') said
                from import_records r join import_sources p on p.case_id=r.case_id and p.source_id=r.source_id
                where r.case_id=? and contains(r.details_json,'"{FIELD}"') and {active_support_sql('p')}
                order by r.source_id,r.record_no""", [case_id])
            for item in json.loads(row["said"]) if item["field"] == field]
