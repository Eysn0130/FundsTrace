"""A row whose original writes no amount, or 0, where money may have moved: what it asks, and what the user says of it.

The row counts nowhere until it is answered. Where the printed balances run on without a break on both sides of it, the
question names the amount and the way their step proves, and one answer takes it. Else the user writes the amount. What is
said stands in the row's own amount cell as if the original wrote it there, so that the import reads the file as one that
states it from the start; ``TOLD`` keeps what the original wrote and what the answer rests on.
"""
import json
import re
from collections import deque
from decimal import Decimal, localcontext

FIELD = "amount"
ASKED = "row_amount_asked"  # {"cells": {way: [column, sign]}, "factor", "raw", "proved": an answer or null}
TOLD = "row_amount_told"
STATED = "stated"           # the way of a row whose own flag, or nothing at all, says which way it moved
WAYS = {"in": "收入", "out": "支出"}
DETAILS = frozenset((ASKED, TOLD))
_ISSUES = frozenset(("missing_amount", "missing_direction", "conflicting_income_expense"))
_ANSWER = re.compile(r"(?:(in|out):)?((?:0|[1-9]\d{0,14})(?:\.\d{1,2})?)")


def read(value):
    """(way or STATED, amount) of an answer as it is stored, "in:25000.50" or "25000.50", or None."""
    found = _ANSWER.fullmatch(value) if isinstance(value, str) else None
    return (found[1] or STATED, Decimal(found[2])) if found and Decimal(found[2]) else None


def _said(way, amount):
    return ("" if way == STATED else f"{way}:") + format(amount, ".2f")


def asked(details):
    """What a row asks of its amount, or None."""
    try:
        item = json.loads(details[ASKED])
        cells = item["cells"]
        fits = (set(item) == {"cells", "factor", "raw", "proved"} and cells and set(cells) <= {*WAYS, STATED} and isinstance(item["raw"], str)
                and all(type(column) is int and column > 0 and sign in ("", "-") for column, sign in cells.values())
                and Decimal(item["factor"]) > 0 and (item["proved"] is None or (proved := read(item["proved"])) and proved[0] in cells))
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        return None
    return item if fits else None


def valid(details):
    return ((ASKED not in details or asked(details) is not None)
            and (TOLD not in details or isinstance(details[TOLD], str) and 0 < len(details[TOLD]) <= 400))


def written(item, value):
    """{"asked", "write": [column, text], "basis"}: what an answer to ``asked`` puts in the cell of the row, or None where
    it is none."""
    if (said := read(value)) is None or said[0] not in item["cells"]:
        return None
    (way, amount), (column, sign) = said, item["cells"][said[0]]
    with localcontext() as context:
        context.prec = 50
        text = sign + format((amount / Decimal(item["factor"])).normalize(), "f")
    proved = item["proved"] and read(item["proved"]) == said
    moved = f"{WAYS.get(way, '')} {amount:,.2f}".strip()
    original = f"原格写「{item['raw']}」" if item["raw"] else "原格空白"
    return {"asked": item, "write": [column, text],
            "basis": f"{original}，按用户认定的金额 {moved} 计入，" + ("本行余额与上一笔恰好相差此数" if proved else "金额由用户填写")}


def _step(held, runs):
    """By how much the balance moved with the row, signed, or None: the balances on both sides of it, each printed one, go on
    to it and from it by the movements of the rows that have one. ``runs``: how many steps of the whole table go on oldest
    first, and newest first; the table is read the way more of them do, and where as many do, one of the two alone must."""
    found = set()
    for older, newer, others in ((held["before"], held["after"], runs[::-1]), (held["after"][::-1], held["before"][::-1], runs)):
        if others[0] > others[1]:
            continue
        older, newer = ([(balance, moved if not isinstance(moved, dict) else Decimal(0) if moved["reason_code"] == "zero_amount" else None)
                         for balance, moved in side] for side in (older, newer))
        # An open row moves by its own step: the one after it then tells whether the balances go on.
        run = [*older[-2:], held["here"], *newer[:2 if newer and newer[0][1] is None else 1]]
        at = len(older[-2:])
        if not at or not newer or any(balance is None for balance, _ in run):
            continue
        steps = [(run[place][0] - run[place - 1][0], run[place][1]) for place in range(1, len(run)) if place != at]
        known = [(step, moved) for step, moved in steps if moved is not None]
        if known and all(step == moved for step, moved in known):
            found.add(run[at][0] - run[at - 1][0])
    step = found.pop() if len(found) == 1 else None
    return step if step and step == round(step, 2) else None


def _places(row, candidates, signs):
    """Where the row writes its amount: {"cells": ``ASKED``'s, "factor", "raw", "flag": the way it prints itself}, or None."""
    from . import table_import
    kinds = {field: [item for item in candidates.get(field, ()) if item.get("index") is not None and item["index"] < len(row)]
             for field in ("amount", "income_amt", "expense_amt")}
    amounts, sides, flag = kinds["amount"], kinds["income_amt"] + kinds["expense_amt"], ""
    if len(amounts) == 1 and not sides:
        column = amounts[0]["index"] + 1
        flag = table_import._sum_category(row, candidates, "amount")
        if candidates.get("direction") or not signs:
            cells = {STATED: [column, ""]}
        elif signs <= {(False, False), (True, True)} and (True, True) in signs:
            cells = {"in": [column, ""], "out": [column, "-"]}
        elif signs <= {(True, False), (False, True)} and (True, False) in signs:
            cells = {"in": [column, "-"], "out": [column, ""]}
        else:
            cells = {STATED: [column, ""]}
    elif not amounts and len(kinds["income_amt"]) == len(kinds["expense_amt"]) == 1:
        cells = {"in": [sides[0]["index"] + 1, ""], "out": [sides[1]["index"] + 1, ""]}
    else:
        return None
    used = amounts or sides
    if len({item["factor"] for item in used}) != 1 or not used[0]["factor"]:
        return None
    return {"cells": cells, "factor": used[0]["factor"], "flag": flag,
            "raw": "、".join(filter(None, (table_import._text(table_import._value(row, item)) for item in used)))[:80]}


def stated(rows, given):
    """The rows of a table with what the user says of their amounts ({source row: ``written``}) in the cells it is about, as
    far as those still write nothing or 0, and {source row: the details that say so} of these."""
    rows, told = list(rows), {}
    for number, item in sorted(given.items()):
        column, text = item["write"]
        row = rows[number - 1] if number <= len(rows) else None
        if row and column <= len(row) and not re.search("[1-9]", str(getattr(row[column - 1], "value", row[column - 1]) or "")):
            rows[number - 1] = [*row[:column - 1], text, *row[column:]]
            told[number] = {TOLD: item["basis"], ASKED: json.dumps(item["asked"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))}
    return rows, told


def choice(details):
    """What a row says of its amount: {"value": as answered or None where it asks, "ways", "proved", "note": what the answer
    rests on, or why it asks}, or None."""
    from . import table_amount_sign
    item = asked(details)
    said = next((one["value"] for one in json.loads(details.get(table_amount_sign.USER_ANSWERS) or "[]") if one["field"] == FIELD), None)
    question = json.loads(details[table_amount_sign.QUESTION]) if table_amount_sign.valid_question(details.get(table_amount_sign.QUESTION)) else {}
    if item is None or said is None and question.get("field") != FIELD:
        return None
    return {"value": said, "ways": sorted(item["cells"]), "proved": item["proved"], "note": details[TOLD] if said else question["reason"]}


def add(case_id, rows):
    """Give each listed payment whose amount the user stated what it rests on, as ``amount_basis``."""
    from . import db
    said, ids = {}, sorted({int(row["id"]) for row in rows})
    for row in db.q_raw(f"""select l.flow_id,r.source_row,json_extract_string(r.details_json,'$.{TOLD}') told
            from flow_sources l join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where l.case_id=? and l.flow_id in (select unnest(?::bigint[])) and contains(r.details_json,'"{TOLD}"')
            order by r.source_id,r.record_no""", [int(case_id), ids]) if ids else ():
        said.setdefault(row["flow_id"], f"原第 {row['source_row']} 行：{row['told']}")
    for row in rows:
        if basis := said.get(int(row["id"])):
            row["amount_basis"] = basis
    return rows


class Watch:
    """The rows of one table by own account, as they are read: each open row with the two rows before and after it."""

    def __init__(self):
        self.recent, self.waiting, self.held, self.signs, self.moving = {}, {}, [], set(), False
        self.runs, self.last = [0, 0], {}

    def row(self, ledger, record, balance, moved, row, candidates, negative=None):
        """``moved``: the signed movement, None where it is not known. ``balance`` None breaks the run.
        ``negative``: whether the one amount cell of a table without flags has a minus."""
        self.moving |= bool(moved)
        if negative is not None and moved:
            self.signs.add((negative, moved < 0))
        if balance is not None and ledger in self.last:
            above, above_moved = self.last[ledger]
            self.runs[0] += bool(moved) and balance - above == moved
            self.runs[1] += bool(above_moved) and above - balance == above_moved
        self.last[ledger] = balance, moved
        if balance is None:
            del self.last[ledger]
        # A row of nothing may turn out an open one at the end of the table: until then it is known by its record.
        entry, still = (balance, record if record["reason_code"] == "zero_amount" else moved), []
        for held in self.waiting.get(ledger, ()):
            held["after"].append(entry)
            if len(held["after"]) < 2:
                still.append(held)
            else:
                self._keep(held)
        before = self.recent.setdefault(ledger, deque(maxlen=2))
        if record["reason_code"] in ("zero_amount", "missing_amount"):
            still.append({"record": record, "here": entry, "before": [*before], "after": [], "row": row, "candidates": candidates})
        self.waiting[ledger] = still
        before.append(entry)

    def _keep(self, held):
        # A row of nothing beside which no balance moves stays one (table_import._settle_steps).
        if held["record"]["reason_code"] == "missing_amount" or any(
                beside[0] != held["here"][0] for beside in (*held["before"][-1:], *held["after"][:1])):
            self.held.append(held)

    def finish(self, headers):
        """At the end of the table, once every row has its final reading: put the question at each row whose amount is open."""
        from . import table_amount_sign, table_import
        for held in (held for waiting in self.waiting.values() for held in waiting):
            self._keep(held)
        # Where no row at all states an amount, the column is in doubt and not each of its rows.
        for held in self.held if self.moving else ():
            record, row, candidates = held["record"], held["row"], held["candidates"]
            details = record["details"]
            if (record["reason_code"] != "missing_amount" or record["disposition"] != "unresolved" or table_amount_sign.QUESTION in details
                    or not set(details.get("validation_issues", "").split(",")) <= _ISSUES
                    or (place := _places(row, candidates, self.signs)) is None):
                continue
            step, cells = _step(held, self.runs), place["cells"]
            way = step and ("in" if step > 0 else "out")
            proved = way and place["flag"] in ("", way) and next((kind for kind in (way, STATED) if kind in cells), None)
            reason = (f"本行金额{'写「' + place['raw'] + '」' if place['raw'] else '空白'}，而余额与上一笔相差 {abs(step):,.2f}，前后余额都接得上："
                      f"其间没有漏印别的交易的，按余额应为{WAYS[way]} {abs(step):,.2f}。认定前不计入" if proved
                      else (details.get("reason") or table_import.REASONS["missing_amount"]).rstrip("。") + "。可填写原件另处写明的金额")
            facts = json.loads(table_import._open_row_facts(row, candidates, headers, None))
            details.update({
                table_amount_sign.QUESTION: table_amount_sign.question(cells, table_import._question_cells(row, candidates), reason, field="amount"),
                # What the row moves is not known, whatever its cell writes.
                table_amount_sign.OPEN_ROW: table_import._with_party(table_import._stored_json({**facts, "amount": None}), row, candidates),
                ASKED: table_import._stored_json({"cells": cells, "factor": str(place["factor"]), "raw": place["raw"],
                                                  "proved": _said(proved, abs(step)) if proved else None})})
