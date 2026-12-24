"""What the user may answer where a table leaves it open: units, blank unit cells, the balance's unit, day order.

The parser lists each open place with the answers its cells leave possible (``question``) and reads the table
again with the one given (``table_import.region_readings``). An answer stands where the source would have
written it: a unit in the heading of its columns, or in the blank cells of its unit column. What the source
or its balances state is never asked, and an answer is offered as long as the cells do not rule it out:

- under a unit in which not one of at least ``DECIMALS`` amounts with decimals reads to the cent;
- beside a balance whose heading writes its unit, where another unit closes ``MIN_STEPS`` steps or more and
  ten times as many as this one. A step two units close, or either row beside it, tells nothing.
"""
import re
from decimal import Decimal

from . import import_balance_proof
from . import table_import as source

UNIT, BLANK, BALANCE, DAY = "unit", "unit_blank", "balance_unit", "day_order"
READINGS = (UNIT, BLANK, BALANCE, DAY)
WORDS = ("元", "角", "分", "千元", "万元")
# The balance in the unit of the amounts beside it.
SAME = "same"
VALUES = {UNIT: WORDS, BLANK: WORDS, BALANCE: ("元", SAME), DAY: ("dmy", "mdy")}
DECIMALS, TIMES = 5, 10
MIN_STEPS = import_balance_proof.MIN_STEPS
_SILENT = "元/默认基础单位"
_MOVEMENT = ("amount", "income_amt", "expense_amt")


def money_columns(candidates, noted=False):
    """The columns (from 0) that wait for a unit: the heading announces one and names none, or, under a note on
    units nobody could bind (``noted``), writes nothing of it. The balance is left to its own steps."""
    found = set()
    for field in (*_MOVEMENT, *(("balance", "balance_before") if not noted else ())):
        if candidates.get(field + "_unit"):
            continue
        for item in candidates.get(field, ()):
            if "index" in item and (item.get("factor") is None and item.get("unit") in source._NEUTRAL_UNIT_WORDS
                                    or noted and field in _MOVEMENT and item.get("unit") == _SILENT):
                found.add(item["index"])
    return tuple(sorted(found))


def with_units(candidates, columns):
    """``candidates`` as if the headings of ``columns`` {column from 0: unit} wrote it."""
    fields = {*source.table_financial.MONEY_FIELDS, *source.table_contracts.MONEY_FIELDS}
    return {field: [{**item, "factor": source._UNIT[columns[item["index"]]], "unit": columns[item["index"]],
                     "unit_answered": True} if item.get("index") in columns else item for item in items]
            if field in fields else items for field, items in candidates.items()}


def blank_columns(candidates):
    """{unit column: (the money columns it measures, the units it writes)}, from 0, of the unit columns whose blank
    cells wait. None of a column that writes a unit no answer could name (美元, 百万元)."""
    found = {}
    for field in _MOVEMENT:
        for item in candidates.get(field + "_unit", ()):
            if item.get("blank_yuan") is not False or item.get("unit_unread"):
                continue
            words = {word if word in source._UNIT else source._short_unit(word) for word in item.get("words", ())}
            if None in words:
                continue
            factors = {source._UNIT[word] for word in words} | {Decimal(1)}
            places = {money["index"] for money in candidates.get(field, ()) if "index" in money}
            if places:
                columns, kept = found.setdefault(item["index"], (set(), set()))
                columns |= places
                kept |= {word for word in WORDS if source._UNIT[word] in factors}
    return {index: (tuple(sorted(columns)), tuple(word for word in WORDS if word in kept))
            for index, (columns, kept) in found.items()}


def balance_columns(candidates):
    """The balance columns (from 0) whose unit neither a heading nor the balances themselves tell."""
    return tuple(sorted({item["index"] for field in ("balance", "balance_before") for item in candidates.get(field, ())
                         if "index" in item and "scale_open" in item}))


def _postings(rows, header_row, headers, candidates, profile):
    from .table_movement_units import line_kind

    heading, inside = [source._text(cell) for cell in headers], False
    for number, row in enumerate(rows, 1):
        if number < header_row or not row:
            continue
        if [source._text(cell) for cell in row] == heading:
            inside = True
        elif inside and source._later_header(row, candidates, profile):
            inside = False
        elif inside and line_kind(row, candidates, -1) == "posting":
            yield row


def unit_options(rows, header_row, headers, candidates, columns, profile):
    """The units the cells of ``columns`` leave possible, in the order they are offered."""
    def read(row, column, word):
        cell = row[column] if column < len(row) else ""
        value, error = source._money(cell, {"factor": source._UNIT[word]}) if source._text(cell) else (None, None)
        return None if error or value is None else abs(value)

    balances = [item for item in candidates.get("balance", ()) if "index" in item]
    stated = balances[0] if len(balances) == 1 and balances[0].get("factor") and balances[0]["unit"] != _SILENT and (
        balances[0]["index"] not in columns) and not candidates.get("balance_unit") else None
    owners = [item["index"] for field in ("self_account", "self_card", "currency") for item in candidates.get(field, ()) if "index" in item]
    decimals, readable, steps, last = dict.fromkeys(columns, 0), {column: set() for column in columns}, dict.fromkeys(WORDS, 0), {}
    for row in _postings(rows, header_row, headers, candidates, profile):
        sums = {}
        for column in columns:
            text = source._text(row[column]) if column < len(row) else ""
            values = {word: read(row, column, word) for word in WORDS} if text else {}
            if "." in text and any(value is not None for value in values.values()):
                decimals[column] += 1
                readable[column] |= {word for word, value in values.items() if value is not None}
            for word, value in values.items():
                if value:
                    sums.setdefault(word, set()).add(value)
        if stated is None:
            continue
        balance, error = source._money(row[stated["index"]], stated) if stated["index"] < len(row) and source._text(
            row[stated["index"]]) else (None, None)
        key = tuple(source._text(row[index]) if index < len(row) else "" for index in owners)
        before, last[key] = last.get(key), (None if error else balance, sums)
        if before and before[0] is not None and last[key][0] is not None and before[0] != balance:
            moved = abs(balance - before[0])
            closing = [word for word in WORDS if moved in sums.get(word, ()) or moved in before[1].get(word, ())]
            if len(closing) == 1:
                steps[closing[0]] += 1
    out = {word for column in columns if decimals[column] >= DECIMALS for word in WORDS if word not in readable[column]}
    most = max(WORDS, key=steps.get)
    if steps[most] >= MIN_STEPS:
        out |= {word for word in WORDS if word != most and steps[most] >= TIMES * steps[word]}
    return tuple(word for word in WORDS if word not in out) or WORDS


# A note that names a scale or a currency no answer covers.
_BEYOND = re.compile(r"[十百][万萬]|亿|億|[美欧歐港日澳加韩泰]元|美金|英镑|外币|原币|[$€£]|(?<![a-z])(?:usd|eur|hkd|jpy|gbp|usdt)(?![a-z])|['’]000", re.I)
_SAID = {UNIT: "第 {} 列单位由用户选定为「{}」", BALANCE: "第 {} 列余额由用户选定{}", DAY: "第 {} 列日期由用户选定为{}"}
_SAYS = {"元": "按元计", SAME: "按金额的单位计", "dmy": "日在前、月在后", "mdy": "月在前、日在后"}


def _unscaled(candidates):
    return {field: [{key: value for key, value in item.items() if key != "scale_open"} for item in items]
            if field in ("balance", "balance_before") else items for field, items in candidates.items()}


def _written(row, column):
    return column < len(row) and bool(source._text(row[column]))


class Open:
    """What one member of a source leaves for the user, and the answers given ({header row: {(reading, column): value}},
    from 1). The tables of one heading are one place, named by the first row that prints it: one answer holds for all."""

    def __init__(self, answers):
        self.answers, self._first, self._rows, self._asked, self._units, self._blanks = answers, {}, {}, {}, {}, {}

    def _at(self, header_row):
        return self._rows.get(header_row, header_row)

    def answer(self, header_row, reading, column):
        """The answer given for a column (from 0) of this table, or None."""
        return self.answers.get(self._at(header_row), {}).get((reading, column + 1))

    def ask(self, header_row, reading, columns, options):
        """List a question about ``columns`` (from 0) once. It is put where a row waits for it (``wait``) or an answer stands.
        ``options``: the answers left, or how to find them, asked once: a statement prints its header on every page."""
        place = (self._at(header_row), reading, columns[0] + 1)
        if place not in self._asked:
            self._asked[place] = {
                "reading": reading, "header_row": place[0], "column": place[2], "columns": [column + 1 for column in columns],
                "options": list(options() if callable(options) else options),
                "value": self.answer(header_row, reading, columns[0]), "rows": 0}
        return self._asked[place]

    def wait(self, header_row, reading):
        """Count a row that waits for the question of this table."""
        for (first, name, _column), question in self._asked.items():
            if (first, name) == (self._at(header_row), reading):
                question["rows"] += 1

    def region(self, header_row, candidates, rows, headers, profile, seen, claims, held, settled):
        """``candidates`` of the table below ``header_row`` read with the user's units. ``claims``: what notes say of units
        (table_movement_units.collect); ``held``: a note of the workbook holds the sheet; ``settled``: a rule read the unit."""
        from . import table_movement_units as units

        headings = tuple(source._text(cell) for cell in headers)
        self._rows[header_row] = self._first.setdefault(headings, header_row)
        notes = claims.get((header_row, 0), ())
        beyond = any(claim[5] or claim[4] and claim[4] not in source._UNIT or _BEYOND.search(claim.text) for claim in notes)
        noted = held or bool(notes) and units.apply({(header_row, 0): notes}, header_row, 0, [], candidates)[1] == "unknown_unit"
        columns = () if settled or beyond else money_columns(candidates, noted)
        if columns:
            self.ask(header_row, UNIT, columns, lambda: unit_options(rows, header_row, headers, candidates, columns, profile))
            if word := self.answer(header_row, UNIT, columns[0]):
                self._units[header_row] = dict.fromkeys(columns, word)
                seen = seen.setdefault((UNIT, word), {})
                candidates = units.blank_units(with_units(_unscaled(candidates), self._units[header_row]), headers, rows, profile, seen)
        if places := balance_columns(candidates):
            plain = _unscaled(candidates)
            same = units.blank_units(plain, headers, rows, profile, seen, "unit")
            self.ask(header_row, BALANCE, places, ("元", SAME) if not balance_columns(same) else ("元",))
            if scale := self.answer(header_row, BALANCE, places[0]):
                candidates = same if scale == SAME else plain
        self._blanks[header_row] = blank_columns(candidates)
        return candidates

    def answered(self, header_row):
        """Whether the user gave the unit of this table's amounts: a note on units then holds none of its rows."""
        return header_row in self._units

    def blank(self, header_row, row, merged):
        """The unit column (from 0) whose blank cell this row waits for, or None."""
        return next((column for column, (places, _words) in self._blanks.get(header_row, {}).items()
                     if not _written(row, column) and column not in merged and any(_written(row, place) for place in places)), None)

    def fill(self, waiting, proved):
        """What the user's answers read the blank unit cells as: {row: a cell for table_import._parse's ``chain_amounts``}.

        ``waiting``: {row: (its header row, its unit column)}; ``proved``: {row: the unit its balances prove}, never answered."""
        groups, found = {}, {}
        for number, (header_row, column) in waiting.items():
            groups.setdefault((self._at(header_row), column), []).append((number, header_row))
        for (_first, column), rows in groups.items():
            words = {proved[number] for number, _header in rows if number in proved}
            left = [(number, header) for number, header in rows if number not in proved]
            if not left:
                continue
            options = next(self._blanks[header][column][1] for _number, header in left)
            # Every blank cell its balances read says one and the same unit: no other is offered for the rest.
            question = self.ask(left[0][1], BLANK, (column,), tuple(words) if len(words) == 1 else options)
            question["rows"] = 0 if question["value"] else len(left)
            if word := question["value"]:
                found.update({number: {"column": column, "amount": word, "direction": None, "original": None,
                                       "answered": f"本行单位格空白，由用户选定按「{word}」计"} for number, _header in left})
        return found

    def day_orders(self, header_row):
        """{column from 1: the order the user gave}."""
        return {column: value for (reading, column), value in self.answers.get(self._at(header_row), {}).items() if reading == DAY}

    def said(self, header_row, row, candidates, days):
        """What the user's answers did to this row, for its record. ``days``: the columns (from 0) read in an answered order."""
        texts = [_SAID[UNIT].format(column + 1, word) for column, word in self._units.get(header_row, {}).items() if _written(row, column)]
        for item in candidates.get("balance", ()):
            if "index" in item and _written(row, item["index"]) and (scale := self.answer(header_row, BALANCE, item["index"])):
                texts.append(_SAID[BALANCE].format(item["index"] + 1, _SAYS[scale]))
        texts += [_SAID[DAY].format(column + 1, _SAYS[order]) for column, order in days.items() if _written(row, column)]
        return "；".join(texts)

    def blanks(self):
        """This member with no question but those on its blank unit cells."""
        kept = Open(self.answers)
        kept._asked = {place: question for place, question in self._asked.items() if place[1] == BLANK}
        return kept

    def questions(self):
        """The questions of this member, in the order of its rows."""
        return [question for _place, question in sorted(self._asked.items()) if question["rows"] or question["value"]]
