"""Plain rows of one table, filled in from rows of the same kind that the full reader has read.

The row loop of ``table_import._parse`` asks some hundred rules of every row. Most rows of a statement differ only in
their time, amount, balance, numbers, remark and the other party: no rule answers differently for two such rows. Here
each row gets a *kind*: its cells as they stand, except that these free cells enter only by how they are written
(``Form``). The first rows of a kind are read in full, and ``_Kind`` learns from them which parts of a result are the
same for the whole kind and which repeat a free cell. A part two explanations still fit is settled by the next row
where they differ, and that row is read in full; so is the first row that differs in a cell, a year, a month, a day or an
hour in which all rows before it were alike. The rules that take a word from a remark or a name are asked of each
new text (``_Kind.worded``). The checks between neighbouring rows stay with the row loop.

FUNDS_TRACE_PLAIN_ROWS: 0 reads every row in full; check fills in and reads in full, and stops at the first difference.
"""
import datetime as dt
import json
import os
import re
from decimal import Decimal

from . import counterparty, identity_complement, source_ledger, table_amount_sign, table_row_doubts, table_status
from . import table_structure_reading as structure

LIMIT = 4096  # More kinds than this cost more than they save.
TRIAL = 256   # So many rows read in full before the kinds must have paid.
SAMPLES = 2   # So many rows of a kind are read in full before one is filled in,
WORDS = 65536  # Answers about words remembered for one heading.
TRIES = 8     # and after so many that taught nothing the kind is left to the full reader.

# Any letters, digits and hyphens up to the last letter or hyphen belong to the kind as they stand; the digits behind are free.
_NUMBER = re.compile(r"((?:[A-Za-z0-9-]{0,39}[A-Za-z-])?)([0-9]{8,40})")
_PARTY = re.compile(r"((?:[A-Za-z0-9-]{0,39}[A-Za-z-])?)([0-9]{4,40})")
_STAMP = re.compile(r"[12][0-9]{3}([-/])[0-9]{2}\1[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?")
_DAY = re.compile(r"([12][0-9]{3}([-/]?)[0-9]{2}\2[0-9]{2})( 00:00:00)?")  # A workbook keeps a day with a midnight.
_CLOCK = re.compile(r"[0-9]{2}(:?)[0-9]{2}\1[0-9]{2}")
_MONEY = re.compile(r"(-?)(?:0|[1-9][0-9]{0,11}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3})(?:\.([0-9]{1,2}))?")

_ONE = {"amount", "income_amt", "expense_amt", "balance", "counter_account", "counter_name"}  # One column at most.
_FREE = _ONE | {"trade_time", "trade_no", "summary"}
# These may have any number of columns: each of their cells belongs to the kind as it stands.
_FIXED = {"direction", "currency", "status", "self_account", "self_card", "self_name", "self_bank", "counter_bank", "channel"}
_PLAIN = {"unit": "元/默认基础单位", "unit_currency": "", "signed": False, "same_entry_before": False, "same_entry_after": False,
          "time_role": "transaction", "time_corroborates": False}
_KNOWN = _PLAIN.keys() | {"index", "source_name", "basis", "factor", "zoned_time", "time_note_indices", "unread_money", "unread_codes", "unread_sides",
                          "identity_kind", "identity_rank", "identity_fill", "identity_tiers", "numeric_status_policy"}
# What a row may note and still be plain: the loop does nothing more for any of these. A new note is read in full until judged.
_NOTES = {"sheet", "source_row", "financial_effect", "source_account_column", "source_contract", "contract_sha256", "amount_model",
          "candidate_scope", "direction_basis", "balance_basis", "flow_sha256", "identity_cells", "source_time_evidence", "reason",
          "resolution_evidence", "source_field_evidence", "currency_basis", "reported_status", "table_structure_basis",
          source_ledger.FIELD, source_ledger.OWN_CARD_FIELD, identity_complement.CONFLICT_FIELD}
_TYPES = (int, float, Decimal, dt.datetime, dt.date, dt.time)
_CENT = Decimal("0.01")
_ONE_TO_ONE = {"factor": Decimal(1)}
_WORDS = {"said", "counter_name"}
_OWN_FACTS = _WORDS | {"row", "amount", "balance", "time", "number", "counter", "cells"}
_RECORD = {"record_no", "member_path", "source_row", "record_key", "disposition", "reason_code", "details"}
_PRIVATE = {"_source_row", "_source_sheet", "_source_row_kind", "_record_key"}
_SPELLINGS = tuple(dict(ensure_ascii=False, separators=(",", ":"), sort_keys=order) for order in (False, True))


def enabled():
    return os.environ.get("FUNDS_TRACE_PLAIN_ROWS", "1") in {"1", "check"}


def checking():
    """Each filled row against its full reading. What a row leaves for the rows below it (``_parse``) only a comparison of 0
    with 1 proves: here the full reading leaves it too."""
    return os.environ.get("FUNDS_TRACE_PLAIN_ROWS") == "check"


def _number_form(text, form=_NUMBER):
    """What of a number belongs to the kind: all before its last digits, and how many those are. None: read in full."""
    found = form.fullmatch(text)
    if not found or table_amount_sign.placeholder_number(text) or re.search("[0-9][Ee]$", found[1]):
        return None  # 62E12345678 may be a number a spreadsheet wrote.
    return found[1], len(found[2])


def ordinary(table, candidates):
    """Whether no column of this heading is counted or asked about row by row: a party's column still open, an own
    account that may be the other party's."""
    return not (table._open_parties(candidates) or any("own_pair" in item for item in candidates.get("trade_time", ())))


class Form:
    """Which cells of a heading may differ within a kind, and how each must be written."""

    def __init__(self, table, headers, candidates):
        from .evidence_resolution import _text as written  # It imports the row loop itself.
        self.table, self.width, self.written, places = table, len(headers), written, {}
        for field, items in candidates.items():
            if field not in _FREE | _FIXED or not items or field in _ONE and len(items) > 1:
                raise ValueError(field)
            for item in items:
                if (not item.keys() <= _KNOWN or type(item.get("index")) is not int or item["factor"] != 1
                        or any(name in item and item[name] != value for name, value in _PLAIN.items())
                        or any(item["index"] in taken for taken in places.values())):
                    raise ValueError(field)
                places.setdefault(field, []).append(item["index"])
        self.places = places
        self.times, self.numbers, self.remarks = places["trade_time"], places.get("trade_no", []), places.get("summary", [])
        self.one = {field: places[field][0] for field in _ONE if field in places}
        self.split = "income_amt" in self.one and "expense_amt" in self.one
        if (len(self.times) > 2 or len(self.numbers) > 2 or self.split is ("amount" in self.one)
                or ("income_amt" in self.one) is not ("expense_amt" in self.one) or not self.split and "direction" not in places
                or not (places.get("self_account") or places.get("self_card"))):
            raise ValueError("columns")
        self.notes = {index for item in candidates["trade_time"] for index in item.get("time_note_indices", ())}
        self.own = [index for field in ("self_account", "self_card") for index in places.get(field, ())]
        self.own_names = places.get("self_name", [])
        self.words = [*self.remarks, *places.get("counter_name", [])]
        self.quiet, self.forms, self.leaves = {}, {}, {}

    def _kept(self, cache, text, make):
        if (found := cache.get(text, cache)) is cache:
            if len(cache) >= 65536:
                cache.clear()
            found = cache[text] = make(text)
        return found

    def _party(self, text):
        """The form of the other party's number, asked once for each number. None: the text itself is part of the kind."""
        form = _number_form(text, _PARTY)
        return form if form and not self.table._masked_number(text) and counterparty.given(text, name=False) else None

    def _silent(self, text):
        """Whether the rules that look for a total, a balance line, a note or a heading find nothing in this cell."""
        table = self.table
        return bool(text) and text == text.strip() and self.written(text) == text and not (
            table_row_doubts.ditto(text) or table_row_doubts.ditto(text, name=True) or structure.footer_word(text) or any(says(text) for says in (
                structure.total_cell, structure.running_total_cell, structure.kind_total_cell, structure.plain_total_cell))
            or table_row_doubts._HINT.search(text) or table_row_doubts.names_balance(text) or table._no_entry(text)
            or (name := table._norm(text)) in table._REGION_IDENTITY_HEADERS or name in table._ORDINARY_ROLES or table.identity_field(name)
            or table_amount_sign.denies_reversal(text) or not re.search("[^0-9\\W_]", text) or text == table._RECEIPT_TIME_STATEMENT)

    def labels(self, row):
        """Whether a cell of the next row is a party's plain label: then this row may be the upper row of a heading."""
        return any(self._kept(self.leaves, cell, lambda cell: structure.plain(self.table._text(cell)) in structure._PARTY_LEAVES) for cell in row or ())

    def _stamp(self, cells):
        """(the moment, how it is written) or None."""
        if len(self.times) == 1:
            text = cells[self.times[0]]
            if not _STAMP.fullmatch(text):
                return None
            written = re.sub("[0-9]", "0", text)
        else:
            day, clock = (cells[place] for place in self.times)
            if not (one := _DAY.fullmatch(day)) or not (two := _CLOCK.fullmatch(clock)):
                return None
            written, day = (one[2], one[3], two[1]), one[1]
            text = (f"{day[:4]}-{day[4:6]}-{day[6:]}" if not one[2] else day) + " " + (clock if two[1] else f"{clock[:2]}:{clock[2:4]}:{clock[4:]}")
        try:
            stamp = dt.datetime.fromisoformat(text.replace("/", "-"))
        except ValueError:
            return None
        if len(self.times) == 2 and not two[1] and any(
                f"{(stamp + dt.timedelta(near)).year % 100:02d}" in (clock[:2], clock[2:4], clock[4:]) for near in (-1, 1)):
            return None  # 012626 beside 27 January 2026 may be a day written a second time.
        # Midnight may say that only the day is known, and whole minutes that no second is.
        return stamp, (written, stamp.time() == dt.time(), not stamp.second and not stamp.microsecond, not stamp.microsecond)

    def _money(self, text):
        """(the amount, how it is written) or None."""
        if not (found := _MONEY.fullmatch(text)):
            return None
        value = Decimal(text.replace(",", "")).quantize(_CENT)
        return value, (found[1], "," in text, len(found[2] or ""), value == 0)

    def read(self, row):
        """(the kind, the values of the free cells, the texts they may be repeated as, the parts that may differ) of a plain row,
        else None."""
        if type(row) is not list or len(row) != self.width:
            return None
        line, one, typed = list(row), self.one, None
        if not all(type(cell) is str for cell in row):
            if (found := self._typed(row)) is None:
                return None
            row, line, typed = found
            # Of a typed cell only the sums and the times may differ: a number that was stored as a figure may have lost digits.
            if any(typed[at] and row[at] for at in (*self.numbers, *((one["counter_account"],) if "counter_account" in one else ()))):
                return None
        if (when := self._stamp(row)) is None:
            return None
        stamp, line[self.times[0]] = when
        shown = [row[self.times[0]], stamp.isoformat(sep=" ")]
        if len(self.times) == 2:
            line[self.times[1]] = None
            shown.append(row[self.times[1]])
        if self.split:
            place, empty = one["income_amt"], one["expense_amt"]
            if not row[place] or row[empty] and not row[empty].strip("0."):
                place, empty = (place, empty) if row[place] and row[place].strip("0.") else (empty, place)
            if row[empty] not in ("", "0", "0.00"):
                return None
        else:
            place = one["amount"]
        if (money := self._money(row[place])) is None or money[0] <= 0:
            return None
        amount, line[place] = money
        shown += format(amount, ".2f"), row[place]
        balance = None
        if "balance" in one and (text := row[at := one["balance"]]):
            if (money := self._money(text)) is None or abs(money[0]) == amount:
                return None
            balance, line[at] = money
            shown += format(balance, ".2f"), text
        own = {row[at] for at in self.own}
        for at in self.numbers:
            if text := row[at]:
                if (form := _number_form(text)) is None or text in own:
                    return None
                own.add(text)
                line[at] = form
                shown.append(text)
        if (at := one.get("counter_account")) is not None and (text := row[at]) and (form := self._kept(self.forms, text, self._party)):
            if text in own:
                return None
            line[at] = form
            shown.append(text)
        said = []
        for at in (*self.remarks, *((one["counter_name"],) if "counter_name" in one else ())):
            text = row[at]
            if not text or at in self.notes and when[1][1] or not self._kept(self.quiet, text, self._silent):
                continue  # It belongs to the kind as it stands; so does a note beside a day without a clock, which may hold it.
            if text in said or any(text == row[name] for name in self.own_names):
                return None
            said.append(text)
            line[at] = True
            shown.append(text)
        shown += "；".join(dict.fromkeys(filter(None, (row[at] for at in self.remarks)))), stamp.date().isoformat()
        other = row[one["counter_account"]] if "counter_account" in one else ""
        return (tuple(line), typed), (stamp, amount, balance), shown, (
            stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second, other[:6], *shown)

    def _typed(self, row):
        """(the texts of a workbook's cells, the cells as they belong to the kind, their types and number formats)."""
        table, texts, line, typed = self.table, [], [], []
        for cell in row:
            kind = type(cell)
            if kind is str:
                texts.append(cell), line.append(cell), typed.append(None)
            elif cell is None:
                texts.append(""), line.append(None), typed.append(None)
            elif (kind is table._WorkbookValue and type(cell.value) in _TYPES and cell.stored is None
                    and not (cell.formula or cell.invalid_type or cell.formula_text)):
                if type(cell.value) in (int, float, Decimal) and table._shown_factor(cell, _ONE_TO_ONE) != 1:
                    return None  # Its number format shows another number than the cell holds.
                text = table._text(cell)
                texts.append(text), line.append(text), typed.append((type(cell.value).__name__, cell.number_format, cell.date_only))
            else:
                return None
        return texts, line, tuple(typed)


_SPLIT = re.compile("\x00([0-9]+)\x00")


class _Text:
    """A text of the result: the parts all rows of the kind share, and the free cell each other part repeats."""

    def __init__(self, text, shown):
        self.spelling, found = None, text
        if text[:1] in ("{", "["):
            found = json.loads(text)
            self.spelling = next((spelling for spelling in _SPELLINGS if json.dumps(found, **spelling) == text), None)
            if self.spelling is None:
                raise ValueError("another writing")
        self.parts = {}
        self._walk(found, (), self.parts)
        # Each part: its text, and the free cells that say the same so far.
        self.parts = {at: [value, {n for n, cell in enumerate(shown) if type(value) is str and value == cell}] for at, value in self.parts.items()}
        self.found = found
        self._cut()

    def _walk(self, value, at, parts):
        if type(value) is dict:
            for name, inner in value.items():
                self._walk(inner, (*at, name), parts)
            parts[at] = tuple(value)
        elif type(value) is list:
            for name, inner in enumerate(value):
                self._walk(inner, (*at, name), parts)
            parts[at] = len(value)
        else:
            parts[at] = value

    def more(self, text, shown):
        """Another row read in full: an explanation it contradicts is dropped. ValueError where none is left."""
        found, parts = json.loads(text) if self.spelling else text, {}
        if self.spelling and json.dumps(found, **self.spelling) != text:
            raise ValueError("another writing")
        self._walk(found, (), parts)
        if parts.keys() != self.parts.keys():
            raise ValueError("another form")
        for at, value in parts.items():
            part = self.parts[at]
            part[1] = {n for n in part[1] if shown[n] == value and type(value) is str}
            if type(part[0]) is not type(value) or part[0] != value:
                part[0] = _SPLIT  # No row of this kind says it alike.
            if part[0] is _SPLIT and not part[1]:
                raise ValueError("neither the same nor a cell")
        self.found = found
        self._cut()

    def _cut(self):
        """The text in pieces, and what must agree for a row to be filled in: the explanations still open."""
        self.open = []
        for constant, cells in self.parts.values():
            if cells and (constant is not _SPLIT or len(cells) > 1):
                self.open.append((constant, tuple(cells)))

        def marked(value, at=()):
            if type(value) is dict:
                return {name: marked(inner, (*at, name)) for name, inner in value.items()}
            if type(value) is list:
                return [marked(inner, (*at, name)) for name, inner in enumerate(value)]
            cells = self.parts[at][1]
            return f"\x00{min(cells)}\x00" if cells else value
        text = marked(self.found)
        if self.spelling:
            text = json.dumps(text, **self.spelling)
            text = re.sub(r'"\\u0000([0-9]+)\\u0000"', "\x00\\1\x00", text)
        pieces = _SPLIT.split(text)
        self.pieces, self.places = pieces[::2], [int(place) for place in pieces[1::2]]

    def write(self, shown, quoted):
        """The text for a row, or None while two explanations disagree about it."""
        for constant, cells in self.open:
            value = shown[cells[0]]
            if constant is not _SPLIT and constant != value or any(shown[n] != value for n in cells):
                return None
        if not self.places:
            return self.pieces[0]
        cells, out = quoted if self.spelling else shown, [self.pieces[0]]
        for place, piece in zip(self.places, self.pieces[1:]):
            out += cells[place], piece
        return "".join(out)


class _Kind:
    def __init__(self, identity, fact, result, details, told, words):
        self.identity, self.fact, self.seen = identity, fact, 0
        self.told, self.words = told, words  # The columns of words, and the answers of ``worded`` all kinds share.
        self.names, self.labels = tuple(result), tuple(details)
        self.texts = {}

    def learn(self, table, read, candidates, options, row, index, result, details, fact, identity):
        """Take in a row the full reader read. ValueError where it does not fit the rows before it."""
        _key, (stamp, amount, balance), shown, differs = read
        fields = {name: value for name, value in result.items() if name not in _PRIVATE}
        if (tuple(result) != self.names or tuple(details) != self.labels or result.keys() - fields.keys() != _PRIVATE or identity != self.identity
                or type(result["amount"]) is not Decimal or repr((result["trade_time"], result["amount"], result["balance"])) != repr((stamp, amount, balance))
                or details["source_row"] != str(index) or details["flow_sha256"] != table.flow_digest(fields)
                or any(name not in {"trade_time", "amount", "balance"} and type(value) is not str for name, value in fields.items())):
            raise ValueError("fields")
        self.source = {name: result[name] for name in _PRIVATE - {"_source_row", "_record_key"}}
        parts = {**{("row", name): value for name, value in fields.items() if name not in {"trade_time", "amount", "balance"}},
                 **{("details", name): value for name, value in details.items() if name not in {"source_row", "flow_sha256"}}}
        for name, text in parts.items():
            if name in self.texts:
                self.texts[name].more(text, shown)
            else:
                self.texts[name] = _Text(text, shown)
        made = self.worded(table, row, fields, candidates, options, details, fact)
        if made is None or (made := self.facts(made, index, row, fields)) != fact or list(made) != list(fact):
            raise ValueError("fact")
        # A text that two rows of one day share may repeat that day. So each part of a row must have differed among the rows
        # read in full before it may differ in a row that is filled in.
        self.alike = dict(enumerate(differs)) if not self.seen else {at: part for at, part in self.alike.items() if differs[at] == part}
        self.seen += 1

    def worded(self, table, row, fields, candidates, options, details, like):
        """The facts of a row with its remark and its party's name, from the very rules the full reader asks; None: read in full."""
        text, uncertain = table._sign_reading(row, candidates)
        if (uncertain or table._reversal_warning(row, candidates)
                or table_status.action("；".join(filter(None, (fields["summary"], fields["channel"])))) in {"hold", "unclear"}):
            return None
        counter = "payer" if like["direction"] == "in" else "payee"
        sign = (table_amount_sign.classify_columns(flag=like["flag"], column=like["column"], negative=False) if like.get("column") else
                table_amount_sign.classify(negative=False, flag=like["flag"], signed=False, sign_direction="in", off=False, text="", kind="", coded=False))
        notes = {name: details[name] for name in ("source_account_column", "currency_basis") if name in details}
        kept = len(notes)
        table._amount_sign_fact(row, candidates, notes, sign, [], amount=fields["amount"],
                                fields={**fields, "counter_account": fields[counter + "_account"], "counter_name": fields[counter + "_name"]},
                                currency=fields["currency"], times=[fields["trade_time"]], zoned={}, balance=fields["balance"], before=None,
                                text=text, negative=False, coded=False, book=options["book"])
        found = notes.pop(table_amount_sign.FACT)
        if len(notes) != kept:
            return None  # The row asks something, or keeps a cell beside its amount.
        # Rules asked here do not know all a full reading knows (a 是否冲正 cell that says 否 opposes the remark). So words may
        # fill a row only where they say nothing: each fact but the words themselves must be that of the kind.
        if any(name not in _OWN_FACTS and (name not in like or like[name] != value) for name, value in found.items()):
            return None
        return {**like, **{name: found[name] for name in _WORDS if name in found}}

    def facts(self, like, index, row, fields):
        balance = fields["balance"]
        return {**like, "row": index, "amount": format(fields["amount"], ".2f"), "balance": None if balance is None else format(balance, ".2f"),
                "time": fields["trade_time"].isoformat(sep=" "), "number": fields["trade_no"],
                "counter": fields[("payer" if like["direction"] == "in" else "payee") + "_account"], "cells": table_amount_sign.cells_digest(row)}

    def fill(self, table, read, candidates, options, row, index):
        """(the result, the details, the facts) as the full reader writes them, or None: read in full."""
        if self.seen < SAMPLES:
            return None
        _key, (stamp, amount, balance), shown, differs = read
        if any(differs[at] != part for at, part in self.alike.items()):
            return None
        quoted = [json.dumps(text, ensure_ascii=False) for text in shown]
        written = {}
        for name, text in self.texts.items():
            if (found := text.write(shown, quoted)) is None:
                return None
            written[name] = found
        free = {"trade_time": stamp, "amount": amount, "balance": balance}
        result = {name: free[name] if name in free else written["row", name] for name in self.names if name not in _PRIVATE}
        details = {name: written.get(("details", name)) for name in self.labels}
        # Cell by cell: 甲 beside 冲正；乙 and 甲；冲正 beside 乙 join to one summary, and the rules judge each cell by its heading.
        words = self, *(table._text(row[at]) for at in self.told)
        if words not in self.words:
            if len(self.words) >= WORDS:
                self.words.clear()
            self.words[words] = self.worded(table, row, result, candidates, options, details, self.fact)
        if (like := self.words[words]) is None:
            return None
        details["source_row"], details["flow_sha256"] = str(index), table.flow_digest(result)
        return result, details, self.facts(like, index, row, result)


class Kinds:
    """The kinds of one heading of one sheet."""

    def __init__(self, table, scope, headers, candidates):
        self.table, self.scope, self.candidates = table, scope, candidates
        try:
            self.form = Form(table, headers, candidates) if ordinary(table, candidates) else None
        except (ValueError, KeyError, TypeError):
            self.form = None  # A form of table this does not know: each row is read in full.
        self.kinds, self.failed, self.words, self.filled, self.missed, self.expected = {}, {}, {}, 0, 0, None

    def of(self, scope):
        """Whether these kinds were read under the same heading, mapping, book and stated currency."""
        return all(a is b for a, b in zip(self.scope[:5], scope)) and self.scope[5:] == scope[5:]

    def over(self):
        return self.form is None or self.missed >= TRIAL and self.filled < 2 * self.missed or len(self.kinds) >= LIMIT

    def read(self, row):
        return None if self.over() else self.form.read(row)

    def fill(self, read, row, index, below):
        """(the kind, its result, details and facts) for a plain row, or None: read in full."""
        if (kind := self.kinds.get(read[0])) is None or self.form.labels(below):
            return None
        found = kind.fill(self.table, read, self.candidates, kind.options, row, index)
        return found and (kind, *found)

    def learn(self, read, row, index, result, details, fact, record, options, identity):
        """Take in a row the full reader read, if everything it left is understood."""
        self.missed += 1
        table, candidates, key = self.table, self.candidates, read[0]
        if self.failed.get(key, 0) >= TRIES:
            return
        kind = self.kinds.get(key)
        try:
            if (record.keys() != _RECORD or not result["self_account"] or not (fact["flag"] or fact.get("column"))
                    or any(not table._flag_read(flag, options, item) for item in candidates.get("direction", ())
                           if (flag := table._text(table._value(row, item))))
                    or any(table._total_word_cell(row, candidates, says) is not None for says in (
                        structure.total_cell, structure.running_total_cell, structure.kind_total_cell, structure.plain_total_cell))
                    or structure.footer_word(next((text for cell in row if (text := table._text(cell))), ""))
                    or not details.keys() <= _NOTES or fact["flag"] and source_ledger.FIELD not in details
                    or any(name.startswith("_") for name in fact)):
                raise ValueError("row")
            if kind is None:
                kind = _Kind(identity, fact, result, details, self.form.words, self.words)
                kind.options = options
            kind.learn(table, read, candidates, options, row, index, result, details, fact, identity)
            self.kinds[key] = kind
        except (ValueError, KeyError, TypeError):
            # The first rows of a table may carry a question that is asked once; the next ones do not.
            self.kinds.pop(key, None)
            self.failed[key] = self.failed.get(key, 0) + 1

    def expect(self, index, record, fact, result):
        self.expected = index, {**record, "details": dict(record["details"])}, dict(fact), dict(result)

    def compare(self, index, record, fact, result):
        """In check mode: what the full reader left of the row that was filled in."""
        if self.expected is None:
            return
        expected, self.expected, self.filled = self.expected, None, self.filled + 1
        read = (index, {**record, "details": dict(record["details"])}, fact, {name: value for name, value in result.items() if name not in _PRIVATE}
                ) if result is not None and fact is not None else (index, record, fact, result)
        if repr(read) != repr(expected) or list(read[1]["details"]) != list(expected[1]["details"]) or list(read[2]) != list(expected[2]):
            raise AssertionError(f"row {expected[0]} filled in from its kind differs from the full reading")
