"""What the user says about a table of an import, at the original row that asks for it.

One kind of thing with several fields: ``{member_path, source_row, field, value}``, value None taking the answer back.
``direction`` ("in", "out") is read with the original again and may turn the other rows of its table
(``import_row_direction_answer``). So is ``account``: whether the account printed above a table is the holder's own
("statement") or another party's ("dealings"), whose rows then wait for want of an own account. Every other field is a ``Field`` that its own module registers: its answer changes
nothing in the import, is kept and is read by ``told``. All stand in one list of the import's request
(``import_column_decision.ROWS``), which every new reading of the original carries over; an answer also stands in the
details of the row it was given at (``FIELD``), so that a case package holds it.
"""
from contextlib import contextmanager
import json
from typing import Callable, NamedTuple

from app import db, table_question_scope
from app.table_amount_sign import USER_ANSWERS as FIELD

from . import import_column_decision, import_row_direction_answer, imports
from .cases import ServiceError

DIRECTION = "direction"
ACCOUNT = import_column_decision.ACCOUNT
READ_AGAIN = {DIRECTION: ("in", "out"), ACCOUNT: ("statement", "dealings")}


class Field(NamedTuple):
    valid: Callable        # (value) -> bool, never asked about None
    may_answer: Callable   # (case_id, source_id, member_path, source_row) -> bool, asked before an answer is stored
    derive: Callable = None  # (case_id), in the same write once an answer is stored or taken back: what follows from it


FIELDS = {}   # {field: Field} beside those of READ_AGAIN


def _currency(name):
    """The field of ``assumed_currency``, which itself reads the answers of this module."""
    def call(*args):
        from app import assumed_currency
        return getattr(assumed_currency, name)(*args)
    return call


FIELDS["currency"] = Field(_currency("valid_answer"), _currency("may_answer"), _currency("answered"))


@contextmanager
def _write_of(case_id, field):
    """The transaction an answer is stored in; one that derives anew needs the room of an answer about a pair."""
    if field.derive is None:
        with db.transaction():
            yield
        return
    from . import tracing
    with db.case_headroom("pair_decision", case_id), tracing.following(case_id), db._lock, db.case_transaction(case_id):
        yield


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
    if field == ACCOUNT:
        return _answer_account(case_id, source_id, {(item["member_path"], item["source_row"]): item["value"] for item in items})
    with _write_of(case_id, FIELDS[field]):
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
        if FIELDS[field].derive is not None:
            FIELDS[field].derive(case_id)
        from app import analysis_snapshot
        analysis_snapshot.invalidate(case_id)
    return {"case_id": str(case_id), "import_id": source_id, "started": False}


def account_choice(details):
    """What a row says of the account printed above its table: {"value"} as answered, None where it asks, or None."""
    for item in json.loads(details.get(FIELD) or "[]"):
        if item["field"] == ACCOUNT:
            return {"value": item["value"]}
    return {"value": None} if table_question_scope.account_question(details) else None


def _answer_account(case_id, source_id, given):
    with db.transaction():
        old, _ = import_row_direction_answer.original(case_id, source_id)
    with imports.original_again(old) as new_id, db.transaction():
        old, request = import_row_direction_answer.original(case_id, source_id)
        rows = list(request.get(import_column_decision.ROWS, ()))
        kept = {(item["member_path"], item["source_row"]): item for item in rows if item.get("field") == ACCOUNT}
        others = [item for item in rows if item.get("field") != ACCOUNT]
        for (path, row), value in given.items():
            before = kept.pop((path, row), None)
            found = db.q_raw("""select details_json,disposition from import_records where case_id=? and source_id=? and member_path=?
                and source_row=?""", [case_id, source_id, path, row])
            details = json.loads(found[0]["details_json"]) if len(found) == 1 else {}
            asked = table_question_scope.account_question(details)
            if not details or not before and (not asked or found[0]["disposition"] not in ("imported", "duplicate")):
                raise ServiceError(409, "answer_settled", "所选原行没有这一问题，或已由原件认定，请刷新后核对")
            if (before and account_choice(details) != {"value": before["value"]}
                    or not before and not table_question_scope.valid(details, row)):
                raise ServiceError(409, "answer_settled", "本方账号问题的原行已变化，请刷新后核对")
            if value == (before or {}).get("value"):
                raise ServiceError(409, "answer_unchanged", "所选内容与现有记录相同")
            if value is not None:
                table = (before or asked)["table"]
                scope = before.get("scope") if before else details.get(table_question_scope.OWNER)
                if scope and not scope.startswith(f"{table}/"):
                    raise ServiceError(409, "answer_settled", "本方账号问题的原表区已变化，请刷新后核对")
                kept[path, row] = {"member_path": path, "source_row": row, "field": ACCOUNT, "value": value,
                                   "at": import_row_direction_answer.now(), "table": table, **({"scope": scope} if scope else {})}
        import_row_direction_answer.replace(old, new_id, request, [item for _, item in sorted(kept.items())] + others,
                                            [(path, row, "") for path, row in sorted(given)])
    return import_row_direction_answer.started(case_id, new_id)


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
    active = [row["source_id"] for row in db.q_raw(f"select p.source_id from import_sources p where p.case_id=? and {active_support_sql('p')}", [case_id])]
    said, contained = f"json_extract_string(details_json,'$.{FIELD}') said", f"contains(details_json,'\"{FIELD}\"')"
    return [{**{key: row[key] for key in ("source_id", "record_no", "member_path", "source_row")}, "value": item["value"], "at": item["at"]}
            for row in db.q_raw(f"""with noted as materialized ({db.noted_sql(case_id, active, said, contained)})
                select * from noted order by source_id,record_no""")
            for item in json.loads(row["said"]) if item["field"] == field]
