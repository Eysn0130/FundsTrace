"""What the user says about a table of an import, at the original row that asks for it.

One kind of thing with several fields: ``{member_path, source_row, field, value}``, value None taking the answer back.
``direction`` ("in", "out") is read with the original again and may turn the other rows of its table
(``import_row_direction_answer``). So is ``account``: whether the account printed above a table is the holder's own
("statement") or another party's ("dealings"), whose rows then wait for want of an own account. And so is ``status``: whether
one row counts ("counted", "not_counted"). And ``unit``: what the amounts of a table count in, where a sheet beside it, a
line above it or its own total names a larger unit (``table_question_scope.UNITS``). And ``orientation``: whether the rows
with a minus under named payers and payees moved as listed or the other way. And ``written_currency``: which currency it is
that a table writes so that nobody can read it, or leaves open, as ``booked_currency`` of the amount beside a 原币金额
(``table_currency_answer``). And ``party``: what a column that names the other party holds, and ``party_number``: which of
its numbers counts (``table_party_answer``). Every other field is a ``Field`` that its own module registers: its answer changes
nothing in the import, is kept and is read by ``told``. All stand in one list of the import's request
(``import_column_decision.ROWS``), which every new reading of the original carries over; an answer also stands in the
details of the row it was given at (``FIELD``), so that a case package holds it.
"""
from bisect import bisect_left
from contextlib import contextmanager
import importlib
import json
from typing import Callable, NamedTuple

from app import db, table_currency_answer, table_party_answer, table_question_scope, table_status
from app.table_amount_sign import ANSWER, ANSWER_AGAINST, DIRECTION_ASKED_BY, PARTY_FIELD, QUESTION, TOLD_ORDERS, USER_ANSWERS as FIELD, choice, valid_question

from . import import_column_decision, import_row_direction_answer, imports
from .cases import ServiceError

DIRECTION = "direction"
ACCOUNT = import_column_decision.ACCOUNT
STATUS = import_column_decision.STATUS
UNIT = import_column_decision.UNIT
ORIENTATION = import_column_decision.ORIENTATION
WRITTEN_CURRENCY, BOOKED_CURRENCY = table_currency_answer.FIELDS
PARTY, PARTY_NUMBER = table_party_answer.FIELDS
READ_AGAIN = {DIRECTION: ("in", "out"), ACCOUNT: ("statement", "dealings"), STATUS: ("counted", "not_counted"),
              UNIT: tuple(table_question_scope.UNITS), ORIENTATION: ("as_listed", "reversed"), WRITTEN_CURRENCY: (), BOOKED_CURRENCY: (),
              PARTY: (), PARTY_NUMBER: ()}   # of these four the question says which answers it takes
# {answered once for a whole table (``table_questions``): what its rows call the question}
TABLES = {UNIT: "unit", ORIENTATION: "orientation", WRITTEN_CURRENCY: "currency", BOOKED_CURRENCY: "currency", PARTY: "party", PARTY_NUMBER: "party"}


class Field(NamedTuple):
    valid: Callable        # (value) -> bool, never asked about None
    may_answer: Callable   # (case_id, source_id, member_path, source_row) -> bool, asked before an answer is stored
    derive: Callable = None  # (case_id), in the same write once an answer is stored or taken back: what follows from it
    # (case_id, source_id, member_path, source_row, value) -> {source_id: {(member_path, source_row): value or None}}, where
    # the answer is kept if not at the row it is given at, and what it takes back; None where this row takes none.
    kept_at: Callable = None
    stands: Callable = None  # (case_id, source_id, member_path, source_row, value) -> bool, asked after ``derive``: whether it took effect


FIELDS = {}   # {field: Field} beside those of READ_AGAIN


def _of(module, name):
    """A function of a module that itself reads the answers of this one."""
    def call(*args):
        return getattr(importlib.import_module(f"app.{module}"), name)(*args)
    return call


FIELDS["currency"] = Field(*(_of("assumed_currency", name) for name in ("valid_answer", "may_answer", "answered")))
FIELDS["date"] = Field(_of("posting_days", "valid_answer"), None, *(_of("posting_days", name) for name in ("answered", "kept_at", "stands")))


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
            not READ_AGAIN[field] or item["value"] in READ_AGAIN[field] if field in READ_AGAIN else FIELDS[field].valid(item["value"])) for item in items):
        raise ServiceError(422, "answer_invalid", "所选内容不是这一问题的答案")
    if accounts is not None and (field != DIRECTION or len(items) != 1):
        raise ServiceError(422, "answer_invalid", "只有一行的收付方向可以同时回答本表其他账号")
    if field == DIRECTION:
        return import_row_direction_answer.answer(case_id, source_id, [
            {"member_path": item["member_path"], "source_row": item["source_row"], "direction": item["value"]} for item in items], accounts)
    if field == ACCOUNT:
        return _answer_account(case_id, source_id, {(item["member_path"], item["source_row"]): item["value"] for item in items})
    if field == STATUS:
        return _answer_status(case_id, source_id, {(item["member_path"], item["source_row"]): item["value"] for item in items})
    if field in TABLES:
        return _answer_table(case_id, source_id, field, {(item["member_path"], item["source_row"]): item["value"] for item in items})
    with _write_of(case_id, FIELDS[field]):
        given, stored = {(item["member_path"], item["source_row"]): item["value"] for item in items}, {}
        if FIELDS[field].kept_at is None:
            stored[source_id] = given
        for place, value in given.items():
            changed = None if FIELDS[field].kept_at is None else FIELDS[field].kept_at(case_id, source_id, *place, value)
            if changed is None and (FIELDS[field].kept_at or value is not None and not FIELDS[field].may_answer(case_id, source_id, *place)):
                raise ServiceError(409, "answer_settled", "所选原行没有这一问题，或已由原件认定，请刷新后核对")
            for source, rows in (changed or {}).items():
                if stored.get(source, {}).keys() & rows.keys():
                    raise ServiceError(422, "answer_invalid", "同一笔交易一次只能认定一个日期")
                stored.setdefault(source, {}).update(rows)
        for source, rows in sorted(stored.items()):
            _store(case_id, source, field, rows)
        if FIELDS[field].derive is not None:
            FIELDS[field].derive(case_id)
        if FIELDS[field].stands is not None and any(value is not None and not FIELDS[field].stands(case_id, source_id, *place, value)
                                                    for place, value in given.items()):
            raise ServiceError(409, "answer_settled", "所选日期与前后余额或已作的认定不符，未作更改")
        from app import analysis_snapshot
        analysis_snapshot.invalidate(case_id)
    return {"case_id": str(case_id), "import_id": source_id, "started": False}


def _store(case_id, source_id, field, given):
    """Keep these answers of a field with their import and at their rows; None takes one back. A source that came with a case
    package has no import: its rows alone hold them."""
    from app.table_cancellation_links import active_support_sql
    if db.q_raw(f"""select 1 from import_sources p where p.case_id=? and p.source_id=? and {active_support_sql('p')}
            and not exists(select 1 from import_sessions s where s.case_id=p.case_id and s.import_id=p.source_id)""", [case_id, source_id]):
        said = {place: [item for item in json.loads(details.get(FIELD) or "[]") if item["field"] != field]
                for place, (_, details) in _status_rows(case_id, source_id, given.keys()).items()}
        for place, value in given.items():
            if value is not None:
                said[place].append({"field": field, "value": value, "at": import_row_direction_answer.now()})
        return _note(case_id, source_id, said)
    _, request = import_row_direction_answer.original(case_id, source_id)
    kept = [item for item in request.get(import_column_decision.ROWS, ())
            if item.get("field", DIRECTION) != field or (item["member_path"], item["source_row"]) not in given]
    kept += [{"member_path": path, "source_row": row, "field": field, "value": value, "at": import_row_direction_answer.now()}
             for (path, row), value in sorted(given.items()) if value is not None]
    request.pop(import_column_decision.ROWS, None)
    if kept:
        request[import_column_decision.ROWS] = kept
    db.x("update import_sessions set request_json=? where case_id=? and import_id=?",
         [json.dumps(request, ensure_ascii=False, separators=(",", ":")), case_id, source_id])
    write(case_id, source_id, request, given)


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


_ALIKE = "with"   # on an answer about a table: the row it was given at, for every table of the member that asks the same


def heading_row(row, headings):
    """The heading row above a row, of those of its member, or None."""
    at = bisect_left(headings, row)
    return headings[at - 1] if at else None


def table_question(field, details, row, headings):
    """What a row asks for its whole table in ``field``, with the heading row of it as ``table`` and the answers to choose
    from as ``choices``, or None. The unit is asked at one row; which way a minus turns a payment, at every row with one."""
    if field == UNIT:
        return table_question_scope.unit_question(details)
    if field in table_currency_answer.FIELDS:
        if (asked := table_currency_answer.question(details)) is None or asked["answers"] != field:
            return None
        # Only which of two amounts was booked is a question of one table; a writing means the same in all of its member.
        table = heading_row(row, headings) if asked["key"] == ["original"] else 0
        return None if table is None else {**asked, "table": table}
    if field in table_party_answer.FIELDS:
        asked = table_party_answer.question(details)
        return None if asked is None or asked["answers"] != field else {**asked, "table": 0 if asked["key"][0] == "damaged" else heading_row(row, headings) or 0}
    asked = json.loads(details[QUESTION]) if valid_question(details.get(QUESTION)) else {}
    if asked.get("field") != field or (table := heading_row(row, headings)) is None:
        return None
    return {**asked, "table": table, "choices": list(READ_AGAIN[field])}


def alike(asked):
    """Tables of one member that ask the same under the same headings, as on every page of a print, are one question."""
    if asked["field"] == PARTY:
        # Which reason a row gives for an open column depends on what else it writes.
        return *asked["key"], *(cell["heading"] for cell in asked["cells"])
    if "key" in asked and asked["key"] != ["original"]:
        return tuple(asked["key"])
    return asked["reason"], tuple(asked["choices"]), tuple((cell["role"], cell["heading"]) for cell in asked["cells"])


def headings(result):
    """{member_path: its heading rows} of a finished import."""
    return {document["member_path"]: sorted(document.get("header_rows") or ()) for document in
            (json.loads(result or "{}").get("table_summary") or {}).get("documents", ())}


def _table_rows(case_id, source_id, field, members, lines):
    """{(member_path, source_row): ``table_question``} of these members."""
    return {(row["member_path"], int(row["source_row"])): asked for row in db.q_raw(f"""select member_path,source_row,details_json from import_records
            where case_id=? and source_id=? and member_path in (select unnest(?::varchar[]))
              and (json_extract_string(json_extract_string(details_json,'$.{QUESTION}'),'$.field')=?
                or ?='{UNIT}' and contains(details_json,'"{table_question_scope.ALSO_SCALE}"')
                or starts_with(?,'{PARTY}') and contains(details_json,'"{PARTY_FIELD}"') and disposition in ('imported','duplicate')) order by source_row""",
            [case_id, source_id, sorted(members), TABLES[field], field, field])
            if (asked := table_question(field, json.loads(row["details_json"]), int(row["source_row"]), lines.get(row["member_path"], ())))}


def _asked_about(case_id, source_id, path, table):
    """[[own account, currency]] of the payments a table asks the unit of, the currency "" where their own cell writes none."""
    return [[row["own"], row["code"]] for row in db.q_raw(f"""select distinct coalesce(f.self_account,'') own,
            case when regexp_matches(coalesce(json_extract_string(r.details_json,'$.currency_basis'),''),'为空|留空|未提供币种|未明确') then ''
                else coalesce(f.currency,'') end code
        from import_records r join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
        join flows f on f.case_id=l.case_id and f.id=l.flow_id
        where r.case_id=? and r.source_id=? and r.member_path=? and r.disposition in ('imported','duplicate')
          and json_extract_string(r.details_json,'$.{table_question_scope.SCALE}')=? order by all""",
                                                                   [case_id, source_id, path, str(table)])]


def _asking(asking, question, path):
    rows = [row for (member, row), asked in asking.items() if member == path and asked["table"] == question["table"] and alike(asked) == alike(question)]
    return {"count": len(rows), "rows": rows[:5]}


def _answer_table(case_id, source_id, field, given):
    """An answer holds for every table of its member that asks the same (``alike``) and is kept once for each of them, at the
    first row that asks there."""
    with db.transaction():
        old, _ = import_row_direction_answer.original(case_id, source_id)
    with imports.original_again(old) as new_id, db.transaction():
        old, request = import_row_direction_answer.original(case_id, source_id)
        rows = list(request.get(import_column_decision.ROWS, ()))
        kept = {(item["member_path"], item["source_row"]): item for item in rows if item.get("field") == field}
        others = [item for item in rows if item.get("field") != field]
        lines = headings(old["result_json"])
        asking = _table_rows(case_id, source_id, field, {path for path, _ in given}, lines)
        changed, settled = set(), {}
        for (path, row), value in given.items():
            if before := kept.get((path, row)):
                said, lead = before, before[_ALIKE]
                tables = {place: {key: item[key] for key in ("table", "cells", "about", "key", "asked") if key in item} for place, item in kept.items()
                          if place[0] == path and item[_ALIKE] == lead}
            elif said := asking.get((path, row)):
                tables, held = {}, set()
                for place, asked in asking.items():
                    if place[0] == path and alike(asked) == alike(said) and asked["table"] not in held:
                        held.add(asked["table"])
                        tables[place] = {"table": asked["table"], "cells": asked["cells"], **({"key": asked["key"]} if "key" in asked else {}), **(
                            # Nothing of a row says afterwards that it asked: the first of them are kept, and how many.
                            {"asked": _asking(asking, asked, path)} if field in table_party_answer.FIELDS else {}), **(
                            {"about": _asked_about(case_id, source_id, path, asked["table"])} if field == UNIT else {})}
                lead = min(row for _, row in tables)
            else:
                raise ServiceError(409, "answer_settled", "所选原行没有这一问题，或已由原件认定，请刷新后核对")
            if value is not None and value not in said["choices"]:
                raise ServiceError(422, "answer_invalid", "所选内容不是这一问题的答案")
            if settled.setdefault((path, lead), value) != value:
                raise ServiceError(422, "answer_invalid", "同一问题一次只能有一个答案")
            if value == (before or {}).get("value"):
                raise ServiceError(409, "answer_unchanged", "所选内容与现有记录相同")
            for place, table in tables.items():
                kept.pop(place, None)
                changed.add(place)
                if value is not None:
                    kept[place] = {"member_path": path, "source_row": place[1], "field": field, "value": value, "at": import_row_direction_answer.now(),
                                   **table, _ALIKE: lead, "reason": said["reason"], "choices": said["choices"]}
        import_row_direction_answer.replace(old, new_id, request, [item for _, item in sorted(kept.items())] + others,
                                            [(path, row, "") for path, row in sorted(changed)])
    return import_row_direction_answer.started(case_id, new_id)


def status_choice(details, disposition=None):
    """What a row says of whether it counts: {"value", "candidates", "against", "reason"}, ``value`` None where it asks, or
    None. ``disposition``: of its record. ``reason``: why it asks. ``against``: what its original says otherwise as it is
    read now, or why a row said to count still does not."""
    asked = json.loads(details[QUESTION]) if valid_question(details.get(QUESTION)) else {}
    asks = asked.get("field") == STATUS
    said = next((item for item in json.loads(details.get(FIELD) or "[]") if item["field"] == STATUS), None)
    if said is None and not asks:
        return None
    against = details.get(ANSWER_AGAINST)
    if said and said["value"] == "counted" and disposition in ("non_transaction", "cancelled", "auxiliary"):
        against = table_status.STILL_OUT.format(details.get("reason") or "")
    return {"value": said and said["value"], "candidates": list(READ_AGAIN[STATUS]), "against": against,
            "reason": asked["reason"] if asks else None}


def question_of(case_id, flow_id):
    """What may be answered, or was, at the original row of a counted record, or at the row of its table that decides its
    direction: ``{source_id, member_path, source_row, field, value, candidates, counted_as, covers, currency}``, or None.
    ``covers``: how many more rows go by it. ``currency``: of the rows it holds for, where the table states several."""
    from app import posting_days
    rows = db.q_raw(f"""select r.source_id,r.member_path,r.source_row,r.disposition,r.details_json from flow_sources l
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id and o.active
        join import_sessions s on s.case_id=r.case_id and s.import_id=r.source_id and s.stage='done' and s.source_state='retained'
        where l.case_id=? and l.flow_id=? and (contains(r.details_json,'"{QUESTION}"') or contains(r.details_json,'"{ANSWER}"')
            or contains(r.details_json,'"{FIELD}"') or contains(r.details_json,'"{DIRECTION_ASKED_BY}"'))
        order by r.disposition='imported' desc,r.source_id,r.record_no""", [case_id, int(flow_id)])
    for row in rows:
        place, details = (row["member_path"], int(row["source_row"])), json.loads(row["details_json"])
        found = _asks(row["disposition"], details)
        if found is None and DIRECTION_ASKED_BY in details:
            place = place[0], int(details[DIRECTION_ASKED_BY])
            found = next((_asks(*led) for led in _status_rows(case_id, row["source_id"], {place}).values()), None)
        if found is None:
            continue
        booked = {item["source_row"]: item for item in db.q_raw(f"""select r.source_row,f.currency,
                case when f.self_account=f.payer_account then 'out' when f.self_account=f.payee_account then 'in' end way,
                (select count(distinct g.currency) from import_records q
                    join flow_sources k on k.case_id=q.case_id and k.source_id=q.source_id and k.source_row=q.record_no
                    join flows g on g.case_id=k.case_id and g.id=k.flow_id
                    where q.case_id=? and q.source_id=? and q.member_path=?) currencies
            from import_records r join flow_sources l on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where r.case_id=? and r.source_id=? and r.member_path=? and (r.source_row=? or contains(r.details_json,'"{DIRECTION_ASKED_BY}"')
                and json_extract_string(r.details_json,'$.{DIRECTION_ASKED_BY}')=?)""",
            [case_id, row["source_id"], place[0], case_id, row["source_id"], *place, str(place[1])])}
        if found["value"] is not None and (day := posting_days.question_of(case_id, flow_id)) and day["value"] is None:
            return day   # what is still asked goes before what was answered
        lead = booked.get(place[1]) or {}
        return {"source_id": row["source_id"], "member_path": place[0], "source_row": place[1], **found,
                "counted_as": lead.get("way"), "covers": max(0, len(booked) - bool(lead)) if found["field"] == DIRECTION else 0,
                "currency": lead["currency"] if lead.get("currencies", 1) > 1 else None}
    from . import table_questions
    return posting_days.question_of(case_id, flow_id) or table_questions.question_of(case_id, flow_id)


def _asks(disposition, details):
    """The answer a row takes, or has: its direction before whether it counts."""
    if (way := choice(disposition, details)) is not None and (way["answered"] or way["direction"] is None):
        return {"field": DIRECTION, "value": way["direction"], "candidates": list(READ_AGAIN[DIRECTION])}
    if (counted := status_choice(details, disposition)) is not None:
        return {"field": STATUS, "value": counted["value"], "candidates": counted["candidates"]}
    return None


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
        # An answer that came with that of another print of the payment is changed where it was given.
        at = {place: tuple(kept[place]["of"]) if kept.get(place, {}).get("of") else place for place in given}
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
            if value == (before or {}).get("value"):
                raise ServiceError(409, "answer_unchanged", "所选内容与现有记录相同")
            for copy in [copy for copy, item in kept.items() if tuple(item.get("of") or ()) == place]:
                kept.pop(copy)
                changed.add(copy)
            if value is None:
                continue
            said = {"field": STATUS, "value": value, "at": now}
            kept[place] = {"member_path": place[0], "source_row": place[1], **said}
            if value == "not_counted":
                out.add(place)
            copies = copied.get(place, ())
            asking = {} if place in out else _status_rows(case_id, source_id, set(copies))
            for copy in copies:
                if copy in given:
                    raise ServiceError(422, "answer_invalid", "同一笔的两行不能分别回答")
                # A print that asks nothing counts by itself, which an answer that it counts leaves as it is.
                if place in out or json.loads(asking[copy][1].get(QUESTION) or "{}").get("field") == STATUS:
                    kept[copy] = {"member_path": copy[0], "source_row": copy[1], **said, "of": list(place)}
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


def said_to_count(case_id, source_id, request):
    """The rows an answer that is just being written lets count: one said to, those of a table told which way they moved,
    or those told which currency they are in."""
    turned = [item for item in request.get(import_column_decision.ROWS, ()) if item.get("field") in (ORIENTATION, *table_currency_answer.FIELDS)
              and [item["member_path"], item["source_row"], ""] in request.get(import_column_decision.ANSWERING, ())]
    said = [table_currency_answer.basis(item["key"], item["value"]) for item in turned if item["field"] in table_currency_answer.FIELDS]
    moved = db.q_raw("""select member_path,source_row from import_records where case_id=? and source_id=? and member_path in (select unnest(?::varchar[]))
        and (json_extract_string(details_json,'$.sign_convention') in (select unnest(?::varchar[]))
          or json_extract_string(details_json,'$.currency_basis') in (select unnest(?::varchar[])))""",
        [case_id, source_id, sorted({item["member_path"] for item in turned}), sorted(TOLD_ORDERS.values()), said]) if turned else ()
    return {place for place, value in _just_said(request).items() if value == "counted"} | {(row["member_path"], int(row["source_row"])) for row in moved}


def _just_said(request):
    given = {(path, row) for path, row, way in request.get(import_column_decision.ANSWERING, ()) if way == ""}
    return {place: item["value"] for item in request.get(import_column_decision.ROWS, ()) if item.get("field") == STATUS
            and (place := (item["member_path"], item["source_row"])) in given}


def require_status(case_id, source_id, request):
    """Inside the write: a row just said to count does, or asks what else it lacks; one said not to is out."""
    said = _just_said(request)
    for place, (disposition, details) in _status_rows(case_id, source_id, said.keys()).items() if said else ():
        if said[place] == "counted":
            code = None if disposition in ("imported", "duplicate") or disposition == "unresolved" and QUESTION in details else "answer_unread"
        else:
            code = "answer_still_counted" if disposition in ("imported", "duplicate", "unresolved") else None
        if code:
            raise ServiceError(409, code, imports._errors[code])


def write(case_id, source_id, request, places=()):
    """Inside a write: put the kept answers of every field but ``direction`` into the details of their rows. ``places``:
    rows whose answers were just taken back as well."""
    stated = {place: [] for place in places}
    for item in request.get(import_column_decision.ROWS, ()):
        if item.get("field", DIRECTION) != DIRECTION:
            stated.setdefault((item["member_path"], item["source_row"]), []).append({key: item[key] for key in ("field", "value", "at")})
    _note(case_id, source_id, stated)


def _note(case_id, source_id, stated):
    """Put ``{place: its answers}`` into the details of the rows."""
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
