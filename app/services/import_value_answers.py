"""The user's answers to what a table leaves open (``app/table_answers``), frozen into one import session.

An answer is given in a repreview of the preview that lists its question (``RepreviewRequest.region_values``)
and kept beside the rules' readings (``import_column_decision.frozen_readings``), marked ``decided_by`` "user".
Every later parse of the session reads with it; the parser refuses one to a question it does not list. One
place holds one answer: another replaces it, an empty one takes it back.

Before anything is written, the original read with the answers is compared row by row with the same original
read without them (``Baseline``): a row booked without the answer keeps its amount, direction, time and
currency, and no booked row is held again. Outside the answered tables the balance stays as well.

An answer belongs to one original, one parser and one reading generation. A program update drops it from an
open preview and asks again (``release_outdated``); a finished import that has one waits for the user.
"""
from bisect import bisect_right
import hashlib

from app import table_answers, table_import

from . import import_column_decision
from .cases import ServiceError

USER = "user"
KIND = "user_answer"
VERSION = "user-answer-v1"
# What a preview waits for before an upload may go in by itself.
AWAITED = frozenset({table_answers.UNIT, table_answers.BLANK, table_answers.DAY})
_INVALID = "column_decision_invalid"


def frozen(request):
    """The session's frozen answers of the user."""
    return [item for item in import_column_decision.frozen_readings(request) if item.get("decided_by") == USER]


def _place(item):
    return item["member_path"], item["header_row"], item["reading"], item["column"]


def _keep(request, readings, decisions=None):
    current = request.get(import_column_decision.KEY) or {}
    kept = list(current.get("decisions", ())) if decisions is None else decisions
    import_column_decision._store(request, kept, list(current.get("superseded", ())), list(current.get("rejected", ())), readings)


def _generation():
    from .upgrade_reread import REREAD_GENERATION

    return REREAD_GENERATION


def outdated(request):
    """The answers given under another reading generation."""
    return [item for item in frozen(request) if item["decision"]["proof"].get("generation") != _generation()]


def release_outdated(request):
    """Drop them: the question is asked again as this program reads the original."""
    if old := outdated(request):
        _keep(request, [item for item in import_column_decision.frozen_readings(request) if item not in old])
        _drop_derived(request, {item["member_path"] for item in old if item["reading"] != table_answers.DAY})
    return bool(old)


def _drop_derived(request, members):
    """What the rules proved in these members stood on the units there: it goes, and is proved again.
    A day order moves no amount and no balance, so nothing stands on one."""
    from .decisions import import_readings

    if not members:
        return
    proved = {import_column_decision.RULE, import_column_decision.VERIFIED}
    _keep(request, [item for item in import_column_decision.frozen_readings(request) if item.get("decided_by") == USER
                    or item["reading"] != import_readings.DAY or item["member_path"] not in members],
          [item for item in import_column_decision.frozen(request)
           if item["member_path"] not in members or item["basis"] not in proved])


def answer(session, request, values, parser):
    """Freeze ``values`` into ``request``, all or none; returns the places answered or taken back."""
    given = {}
    for item in values:
        value = {"member_path": item.member_path, "header_row": item.header_row, "reading": item.reading, "column": item.column}
        if _place(value) in given:
            raise ServiceError(422, _INVALID, "同一处只能选定一个答案")
        given[_place(value)] = {**value, "value": item.value}
    held = {_place(item): item["value"] for item in frozen(request)}
    if gone := [place for place, item in given.items() if item["value"] is None and place not in held]:
        raise ServiceError(422, _INVALID, f"第 {gone[0][1]} 行起的表没有这道已答的题，无法撤回")
    # What a balance's unit may be hangs on the unit of the amounts beside it: with another one it is asked again.
    moved = {place[:2] for place, item in given.items()
             if place[2] in (table_answers.UNIT, table_answers.BLANK) and held.get(place) != item["value"]}
    kept = [item for item in import_column_decision.frozen_readings(request)
            if item.get("decided_by") != USER or _place(item) not in given
            and not (item["reading"] == table_answers.BALANCE and _place(item)[:2] in moved)]
    for place, item in given.items():
        if item["value"] is None:
            continue
        receipt = hashlib.sha256("\x1f".join(map(str, place)).encode()).hexdigest()[:16]
        kept.append({**item, "decided_by": USER, "receipt_id": f"user:{receipt}", "decision": {
            "kind": KIND, "version": 1, "reading": item["reading"], "column": item["column"], "value": item["value"],
            "scope": {"source_sha256": session["sha256"], "member_path": item["member_path"], "header_row": item["header_row"]},
            "proof": {"kind": KIND, "version": VERSION, "parser": parser, "generation": _generation()}}})
    _keep(request, kept)
    _drop_derived(request, {place[0] for place, item in given.items()
                            if place[2] != table_answers.DAY and held.get(place) != item["value"]})
    return frozenset(given)


def without(request, places):
    """``request`` as if these places had no answer: what the answers are compared with."""
    plain = dict(request)
    _keep(plain, [item for item in import_column_decision.frozen_readings(request)
                  if item.get("decided_by") != USER or _place(item) not in places])
    return plain


def _labels(document, header):
    columns = document.get("region_columns", {}).get(str(header))
    return tuple(columns if isinstance(columns, list) else document["columns"])


def _tables(plan):
    """{member: (its header rows, {header row: headings})}."""
    return {document["member_path"]: (list(document.get("header_rows") or ()), {
        header: _labels(document, header) for header in document.get("header_rows") or ()}) for document in plan["documents"]}


def narrow(plan):
    """Leave a day-order question only the order its heading is written in elsewhere in the source, where dates or a
    rule tell one: the tables of one heading write their dates one way, whichever member they fill."""
    told, tables = {}, _tables(plan)
    for document in plan["documents"]:
        labels = tables[document["member_path"]][1]
        for header, column, order in document.pop(table_import.TOLD_DAYS, ()):
            told.setdefault((labels.get(header), column), set()).add(order)
    for document in plan["documents"] if told else ():
        for question in document.get(table_import.VALUE_QUESTIONS, ()):
            orders = told.get((tables[document["member_path"]][1].get(question["header_row"]), question["column"]), ())
            if question["reading"] == table_answers.DAY and len(orders) == 1:
                question["options"] = [order for order in question["options"] if order in orders]


def _facts(row):
    return hash((row["amount"], row.get("payer_account"), row.get("payee_account"), row.get("payer_name"),
                 row.get("payee_name"), row.get("self_account"), row.get("trade_time"), row.get("currency"))), hash(row.get("balance"))


def booked(plan):
    """{record number: (its facts, its balance)} of the rows a plan books."""
    return {row["_source_row"]: _facts(row) for row in plan["rows"]}


def check(before, plan, places):
    """Refuse answers that move a row booked without them; returns how many rows other tables gain."""
    after, tables, added = booked(plan), _tables(plan), 0
    answered = {}
    for member, header, _reading, _column in places:
        rows, labels = tables.get(member, ((), {}))
        answered.setdefault(member, set()).update(row for row in rows if labels[row] == labels.get(header))

    def answers(member, row):
        rows = tables.get(member, ((), {}))[0]
        index = bisect_right(rows, row)
        return index > 0 and rows[index - 1] in answered.get(member, ())
    met = 0
    for record in plan["records"]:
        number, member = record["record_no"], record["member_path"]
        old, new = before.get(number), after.get(number)
        met += old is not None
        if old is None and new is None:
            continue
        inside = answers(member, record["source_row"])
        partner = record.get("details", {}).get("reversal_pair_row", "")
        if old is not None and new is None and not inside and record["disposition"] != "unresolved" and partner.isdigit() and answers(member, int(partner)):
            continue  # Its reversal stands in the answered table: read in its unit, the two are one payment taken back.
        if old is None:
            added += not inside
        elif (new is None and (not inside or record["disposition"] == "unresolved")
              or new is not None and (old[0] != new[0] or not inside and old[1] != new[1])):
            raise ServiceError(422, "region_value_changes_booked",
                               f"按这个选项，第 {record['source_row']} 行已能入账的记录会改变，未采用；原预览保持不变")
    if met != len(before):
        raise ServiceError(422, "region_value_changes_booked", "按这个选项，已能入账的记录会缺失，未采用；原预览保持不变")
    return added


def bind(request, plan):
    """Keep with each answer the columns and tables it holds for, as the parse just listed them. The tables of one
    heading write their dates one way in the whole source: two orders among them are refused."""
    tables, orders, bound = _tables(plan), {}, {}
    for document in plan["documents"]:
        rows, labels = tables[document["member_path"]]
        for question in document.get(table_import.VALUE_QUESTIONS, ()):
            if question["value"] is None:
                continue
            if question["value"] not in question["options"]:
                raise ServiceError(422, _INVALID, f"第 {question['header_row']} 行起的表与同表头的另一张表日期顺序不同，请选同一种")
            heading = labels.get(question["header_row"])
            place = (document["member_path"], question["header_row"], question["reading"], question["column"])
            bound[place] = {"columns": question["columns"], "header_rows": [row for row in rows if labels[row] == heading]}
            if question["reading"] == table_answers.DAY and orders.setdefault((heading, question["column"]), question["value"]) != question["value"]:
                raise ServiceError(422, _INVALID, f"第 {question['header_row']} 行起的表与同表头的另一张表日期顺序不同，请选同一种")
    _keep(request, [{**item, **bound.get(_place(item), {})} if item.get("decided_by") == USER else item
                    for item in import_column_decision.frozen_readings(request)])


def asked(summary):
    """Whether a preview lists anything the user may answer, answered or not."""
    return any(document.get(table_import.VALUE_QUESTIONS) for document in (summary or {}).get("documents", ()))


def awaiting(summary):
    """Whether a preview's tables still wait for an answer only the user can give."""
    return any(question["reading"] in AWAITED and question["value"] is None
               for document in (summary or {}).get("documents", ()) for question in document.get(table_import.VALUE_QUESTIONS, ()))
