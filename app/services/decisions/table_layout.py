"""A filled-in layout for a table whose words the rules do not know: its heading row, and what each money column holds.

``table_shape`` reads such a table by its dates, its sums and its running balance. Two things follow, and no more:

- the heading row is taken as the heading, as ``import_readings.open_header`` takes one. Every row below stays held;
- the columns of the one movement that closes are staged as suggestions. The user confirms or changes them in the
  mapping form. Nothing here enters by itself, and the balance-chain rule leaves these tables alone too: a balance
  alone never chooses an amount column.

Nothing is suggested where a balance closes as well for another meaning: a debt, a running total, a balance that is not
plainly money on an account, a further figure beside the payment (units, interest, points), a balance from before the
posting, a unit or a side printed for the balance, or a heading that says the other way in plain words. There the words have to be asked (table_question).
"""
import re

from app import table_import
from . import table_question, table_shape

BASIS = "table_layout"
KIND = "table_layout"
VERSION = "table-layout-v1"
MONEY = ("amount", "income_amt", "expense_amt", "balance")
FIELDS = (*MONEY, "trade_time")
_IN, _OUT = re.compile("收入|转入|汇入|存款|存入"), re.compile("支出|转出|汇出|取款|取现|取出")


def uses(shape, profile):
    """{column: the use the rules know its heading for} of the heading row."""
    from . import import_readings

    known = import_readings._named([shape.headings.get(n, "") for n in range(1, max(shape.headings, default=0) + 1)], profile)
    return {item["index"] + 1: field for field, items in known.items() for item in items if type(item.get("index")) is int}


def _read(rows):
    """The shape of a table under one heading whose movement of money closes one way only, or None."""
    shape = table_shape.read(rows)
    return shape if shape and shape.reading and shape.header is not None and shape.headings and shape.day_orders else None


def alone(shape, rows, profile):
    """Whether the heading's own line names every column once and nothing else in the table is a heading."""
    line = [text for text in map(str.strip, map(str, filter(None, rows[shape.header].values()))) if text]
    if len(set(line)) != len(line) or any(shape.headings.get(column) != str(text).strip()
                                         for column, text in rows[shape.header].items() if text and str(text).strip()):
        return False  # an upper line gives part of the names
    return not any(table_import.other_heading(cells.values(), line) for row, cells in rows.items() if row > shape.header)


def header(rows, profile):
    """The heading row of a member the rules found none in, or None. A table whose time and money the rules both
    know is theirs: what kept them from it is not for this reader to pass over."""
    shape = _read(rows)
    if shape is None or not alone(shape, rows, profile):
        return None
    known = set(uses(shape, profile).values())
    if "trade_time" in known and known & table_import._MODEL_COVERS["amount"]:
        return None
    return shape.header


def columns(rows, profile, at):
    """{field: column} suggested for the table under heading row ``at``, {} where nothing is.

    Only what the rules left open, and the money whole or not at all: one side without the other counts half."""
    shape = _read(rows)
    if shape is None or shape.header != at or not alone(shape, rows, profile):
        return {}
    reading = shape.reading
    if shape.owed or shape.one_way or reading.before or reading.fee or reading.scale != 100 or table_question.doubt(shape, rows) or not table_question.money_held(
            shape, rows, shape.moved) or set(table_question.figures(shape, rows)) - {
            reading.amount, reading.received, reading.paid, reading.balance} - table_question.explained(shape, rows):
        return {}
    if reading.kind == "split" and (_OUT.search(shape.headings.get(reading.received, ""))
                                    or _IN.search(shape.headings.get(reading.paid, ""))):
        return {}
    return _chosen(shape, profile)


def _chosen(shape, profile):
    reading = shape.reading
    chosen = ({"income_amt": reading.received, "expense_amt": reading.paid} if reading.kind == "split"
              else {"amount": reading.amount})
    known = uses(shape, profile)
    if any(known.get(column, field) != field for field, column in chosen.items()) or any(
            field in table_import._MODEL_COVERS["amount"] and column not in chosen.values() for column, field in known.items()):
        return {}
    chosen = {field: column for field, column in {**chosen, **({} if reading.before else {"balance": reading.balance})}.items()
              if column not in known}
    if not set(chosen) & {"amount", "income_amt", "expense_amt"} or "balance" in chosen and "balance" in known.values():
        return {}
    if "trade_time" not in known.values() and len(shape.dates) == 1:
        chosen["trade_time"] = shape.dates[0]
    return chosen


def told(rows, profile, at, said):
    """The same for a table of which the judges and the review said what its words mean (table_ask): ``said`` {column or
    "document": meaning}, held against the arithmetic again."""
    shape = _read(rows)
    if shape is None or shape.header != at or not alone(shape, rows, profile) or table_question.check(
            shape, rows, said, reviewed=said).state != "supported":
        return {}
    return _chosen(shape, profile)


def staged(scope, headings, field, column, chosen, encoding, sheet, said=None):
    """One suggestion as the mapping form reads it: positions and digests, no cell value."""
    from . import import_queue

    digest = import_queue._header_digest(headings)
    return {"kind": "column_use_decision", "version": 1, "scope": scope, "field": field, "column": column,
            "heading_sha256": import_queue._heading_digest(headings[column]), "header_sha256": digest, "basis": BASIS,
            "proof": {"kind": KIND, "version": VERSION, "columns": chosen, "encoding": encoding, "sheet": sheet,
                      **({"said": said} if said else {})},
            "admission": "confirm_required", "agreement": {"admitted": False, "reason": "layout_suggested"},
            "first": [], "review": None, "material_sha256": digest, "material_counts": {}, "runtime_revision": None, "gate": {}}


def holds(source, session, decision, profile):
    """Whether the retained original still gives this suggestion, among the same others."""
    from . import import_queue

    scope, proof = decision["scope"], decision["proof"]
    if proof.get("version") != VERSION or scope["source_sha256"] != session["sha256"]:
        return False
    rows = import_queue.member_rows(source, session, scope["member_path"], proof["encoding"], proof["sheet"],
                                    scope["region_last_row"], profile)
    if not rows:
        return False
    if said := proof.get("said"):
        found = told(rows, profile, scope["header_row"], {int(place) if place.isdigit() else place: meaning for place, meaning in said.items()})
    else:
        found = columns(rows, profile, scope["header_row"])
    return found == proof["columns"] and (
        proof["columns"].get(decision["field"]) == decision["column"]
        and import_queue._header_digest(rows[scope["header_row"]]) == decision["header_sha256"])
