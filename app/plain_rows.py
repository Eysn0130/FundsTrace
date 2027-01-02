"""Fill in a plain row from an earlier row of the same kind that the full reader read.

Two rows are of one kind when the Rust window proved both and every cell that could decide anything is the same text:
the flag, the currency, the state, names, remarks and all columns nobody mapped. Only these cells may differ, and only
within one written form: the serial number, the time, the amount, the balance and the other party's number. They are
values, and no rule of the reader takes a word from them. A remark and the other party's name may differ too: the rules
that take a word from them are then asked of the new text itself (``_Kind._worded``), not copied. Whatever is not proved
here is read in full.

The caller keeps what looks from row to row: it runs the same checks on neighbouring rows for a filled-in row.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re

from . import counterparty, printed_figures, source_ledger, table_amount_sign, table_row_doubts, table_status
from . import table_structure_reading as structure

# More kinds than this, each met once, cost more than they save.
LIMIT = 4096
TRIAL = 256
TRIES = 3

# Any letters, digits and hyphens up to the last letter or hyphen belong to the kind as they stand; the digits behind are free.
_NUMBER = re.compile(r"((?:[A-Za-z0-9-]{0,39}[A-Za-z-])?)([0-9]{8,40})")
_PARTY = re.compile(r"((?:[A-Za-z0-9-]{0,39}[A-Za-z-])?)([0-9]{4,40})")
_TIME = re.compile(r"[12][0-9]{3}[-/][0-9]{2}[-/][0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?")
_FREE = ("trade_no", "trade_time", "amount", "balance", "counter_account")
_RECORD = {"record_no", "member_path", "source_row", "record_key", "disposition", "reason_code", "details"}
_PRIVATE = {"_source_row", "_source_sheet", "_source_row_kind", "_record_key"}
# What a row writes that is the same for every row of its kind.
_SAME = {"sheet", "financial_effect", "reason", "source_account_column", "direction_basis", "balance_basis", "reported_status",
         "currency_basis", "amount_model", "candidate_scope", "contract_sha256", "evidence_family", "family_member_sha256", "source_contract"}
_MARK = "\x00%d\x00"


def enabled():
    return os.environ.get("FUNDS_TRACE_PLAIN_ROWS", "1") in {"1", "check"}


def checking():
    """For tests: each row is filled in and read in full as well, and the first difference stops the import."""
    return os.environ.get("FUNDS_TRACE_PLAIN_ROWS") == "check"


def _number_form(text, form=_NUMBER):
    """What of a number belongs to the kind: all before its last digits, and how many those are. None: read in full."""
    found = form.fullmatch(text)
    if not found or not text.strip("0-") or re.search("[0-9][Ee]$", found[1]):
        return None  # 62E12345678 may be a number a spreadsheet wrote.
    return found[1], len(found[2])


def _clock_form(stamp):
    return stamp.time() == dt.time(), not stamp.second and not stamp.microsecond


class _Text:
    """A JSON text of the first row, cut at the values that differ. The values need no quoting (``_number_form``)."""

    def __init__(self, text, edit, options, values):
        found = json.loads(text)
        edit(found)
        parts = re.split("\x00([0-9])\x00", json.dumps(found, **options).replace('"\\u0000', "\x00").replace('\\u0000"', "\x00").replace("\\u0000", "\x00"))
        self.fixed, self.places = parts[::2], [int(place) for place in parts[1::2]]
        if self.write(values) != text:
            raise ValueError("another writing")

    def write(self, values):
        out = [self.fixed[0]]
        for place, fixed in zip(self.places, self.fixed[1:]):
            out += values[place], fixed
        return "".join(out)


_SORTED = dict(ensure_ascii=False, sort_keys=True, separators=(",", ":"))
_WRITTEN = dict(ensure_ascii=False, separators=(",", ":"))


def _quoted(value):
    return "null" if value is None else f'"{value}"'


class _Kind:
    """One row read in full, and where the values of another row of its kind go."""

    def __init__(self, table, row, candidates, columns, fields, direction, result, details, fact, book):
        if {name: value for name, value in result.items() if name not in _PRIVATE} != fields or result.keys() - fields.keys() != _PRIVATE:
            raise ValueError("fields")
        self.counter = "payer" if direction == "in" else "payee"
        self.names = {name: result[name] for name in _PRIVATE - {"_source_row", "_record_key"}}
        values = self._values(fields, row[columns["trade_time"]])
        self.same, self.texts = {}, {}
        for name, text in details.items():
            if name in _SAME:
                self.same[name] = text
            elif name in {"source_row", "flow_sha256", "identity_cells"}:
                self.same[name] = None
            elif edit := getattr(self, "_" + name, None):
                self.same[name] = None
                self.texts[name] = _Text(text, edit, _WRITTEN if name in {"source_time_evidence", "source_field_evidence"} else _SORTED, values)
            else:
                raise ValueError(name)
        self.fact, self.words = dict(fact), {(fields["summary"], fields[self.counter + "_name"]): fact}
        self.candidates, self.direction, self.book = candidates, direction, book
        self.sign = table_amount_sign.classify(negative=False, flag=direction, signed=False, sign_direction="in", off=False,
                                               text="", kind="", coded=False)
        worded = self._worded(table, row, fields)
        for made in (self._fact(table, fact["row"], row, fields, fact), worded and self._fact(table, fact["row"], row, fields, worded)):
            if made != fact or list(made) != list(fact):
                raise ValueError("fact")

    def _values(self, fields, clock):
        return (_quoted(fields["trade_no"]), _quoted(clock), _quoted(fields["trade_time"].isoformat(sep=" ")), _quoted(format(fields["amount"], ".2f")),
                _quoted(None if fields["balance"] is None else format(fields["balance"], ".2f")), _quoted(fields[self.counter + "_account"]),
                json.dumps(fields[self.counter + "_name"], ensure_ascii=False), json.dumps(fields["summary"], ensure_ascii=False))

    def _source_ledger_evidence(self, found):
        found["row"].update(trade_no=_MARK % 0, trade_time=_MARK % 2, amount=_MARK % 3, balance=_MARK % 4)
        found["row"].update({self.counter + "_account": _MARK % 5, self.counter + "_name": _MARK % 6, "summary": _MARK % 7})
        found["signed_amount"] = _MARK % 3

    def _resolution_evidence(self, found):
        found["endpoints"][self.counter].update(account=_MARK % 5, name=_MARK % 6)

    def _source_time_evidence(self, found):
        [value] = found["values"]
        value.update(raw=_MARK % 1, wall_clock=_MARK % 1)  # Without an offset it is the cell itself.

    def _source_field_evidence(self, found):
        [value] = [item for item in found if item["field"] == "trade_no"]
        if len(found) != 1:
            raise ValueError("other cells")
        value["raw"] = _MARK % 0

    def _fact(self, table, index, row, fields, like):
        balance, counter = fields["balance"], fields[self.counter + "_account"]
        return {**like, "row": index, "amount": format(fields["amount"], ".2f"), "balance": None if balance is None else format(balance, ".2f"),
                "time": fields["trade_time"].isoformat(sep=" "), "number": fields["trade_no"], "counter": counter,
                "cells": table_amount_sign.cells_digest(row)}

    def _worded(self, table, row, fields):
        """The facts of a row whose remark or party name is new, from the very rules the full reader asks; None: read in full."""
        text, uncertain = table._sign_reading(row, self.candidates)
        if (uncertain or table._reversal_warning(row, self.candidates)
                or table_status.action("；".join(filter(None, (fields["summary"], fields["channel"])))) in {"hold", "unclear"}):
            return None
        notes = {"source_account_column": self.same["source_account_column"]}
        table._amount_sign_fact(row, self.candidates, notes, self.sign, [], amount=fields["amount"],
                                fields={**fields, "counter_account": fields[self.counter + "_account"], "counter_name": fields[self.counter + "_name"]},
                                currency=fields["currency"], times=[fields["trade_time"]], zoned={}, balance=fields["balance"], before=None,
                                text=text, negative=False, coded=False, book=self.book)
        found = notes.pop(table_amount_sign.FACT)
        if len(notes) != 1:
            return None  # The row asks something, or keeps a cell beside its amount.
        return {**found, **{name: value for name, value in self.fact.items() if name not in found}}

    def asked(self, table, row, fields):
        """The facts this row's words give, once for each remark and name; None: read in full."""
        words = fields["summary"], fields[self.counter + "_name"]
        if words not in self.words:
            if len(self.words) >= 1024:
                self.words.clear()
            self.words[words] = self._worded(table, row, fields)
        return self.words[words]

    def fill(self, table, index, row, clock, fields, identity, like):
        """(the details and the facts of this row), each as the full reader writes them."""
        values = self._values(fields, clock)
        details = dict(self.same)
        details["source_row"], details["flow_sha256"] = str(index), table.flow_digest(fields)
        if "identity_cells" in details:
            details["identity_cells"] = identity
        for name, text in self.texts.items():
            details[name] = text.write(values)
        return details, self._fact(table, index, row, fields, like)


def ordinary(table, candidates):
    """Whether no column of this heading is counted or asked about row by row: a party's column still open, own numbers
    read by rank, a column of units, an own account that may be the other party's, a balance before the payment."""
    return not (table._open_parties(candidates) or table._ranked(candidates) or candidates.get("balance_before")
                or any("own_pair" in item for item in candidates.get("trade_time", ()))
                or any("words" in item for field, items in candidates.items() if field.endswith("_unit") for item in items))


class Kinds:
    """The kinds of one heading of one sheet."""

    def __init__(self, table, scope, row_columns):
        self.table, self.scope = table, scope
        self.columns = {name: row_columns[name] for name in _FREE if name in row_columns}
        self.kinds, self.met, self.filled, self.missed, self.numbers, self.quiet, self.leaves = {}, {}, 0, 0, {}, {}, {}
        self.expected = None
        self.wording = [row_columns[name] for name in ("summary", "counter_name") if name in row_columns]

    def of(self, scope):
        """Whether these kinds were read under the same heading, mapping, book and stated currency."""
        return all(a is b for a, b in zip(self.scope[:5], scope)) and self.scope[5:] == scope[5:]

    def over(self):
        return self.missed >= TRIAL and self.filled < 2 * self.missed or len(self.kinds) >= LIMIT

    def _party(self, text):
        """The form of the other party's number, asked once for each number. None: the text itself is part of the kind."""
        if text not in self.numbers:
            if len(self.numbers) >= 65536:
                self.numbers.clear()
            form = _number_form(text, _PARTY)
            self.numbers[text] = form if form and not self.table._masked_number(text) and counterparty.given(text, name=False) else None
        return self.numbers[text]

    def _silent(self, text):
        """Whether the rules that look for a total, a balance line, a note or a heading find nothing in this cell."""
        if text not in self.quiet:
            if len(self.quiet) >= 65536:
                self.quiet.clear()
            table, reading = self.table, structure
            self.quiet[text] = bool(text) and not (
                reading.footer_word(text) or any(says(text) for says in (
                    reading.total_cell, reading.running_total_cell, reading.kind_total_cell, reading.plain_total_cell))
                or table_row_doubts._HINT.search(text) or table_row_doubts.names_balance(text) or table._no_entry(text)
                or (name := table._norm(text)) in table._REGION_IDENTITY_HEADERS or name in table._ORDINARY_ROLES or table.identity_field(name)
                or table_amount_sign.denies_reversal(text) or not re.search("[^0-9\\W_]", text))
        return self.quiet[text]

    def expect(self, index, record, fact, result):
        self.expected = index, {**record, "details": dict(record["details"])}, dict(fact), dict(result)

    def compare(self, index, record, fact, result):
        """In check mode: what the full reader left of the row that was filled in."""
        if self.expected is None:
            return
        expected, self.expected, self.filled = self.expected, None, self.filled + 1
        read = (index, {**record, "details": dict(record["details"])}, fact, {name: value for name, value in result.items() if name not in _PRIVATE}
                ) if result is not None and fact is not None else (index, record, fact, result)
        if read != expected or list(read[1]["details"]) != list(expected[1]["details"]):
            raise AssertionError(f"row {expected[0]} filled in from its kind differs from the full reading")

    def labels(self, row):
        """Whether a cell of the next row is a party's plain label: then this row may be the upper row of a heading."""
        for cell in row or ():
            if (found := self.leaves.get(cell)) is None:
                if len(self.leaves) >= 65536:
                    self.leaves.clear()
                found = self.leaves[cell] = structure.plain(self.table._text(cell)) in structure._PARTY_LEAVES
            if found:
                return True
        return False

    def key(self, projection):
        """The kind of a row the Rust window proved, or None where one of its values could say more."""
        cells, fields, direction, _identity, *_plain = projection
        if _plain:
            return None  # A workbook's typed cells: read in full.
        columns, amount, balance = self.columns, fields["amount"], fields["balance"]
        clock = cells[columns["trade_time"]]
        if not _TIME.fullmatch(clock) or balance is not None and abs(balance) == amount:
            return None
        line = list(cells)
        line[columns["trade_time"]] = re.sub("[0-9]", "0", clock), *_clock_form(fields["trade_time"])
        line[columns["amount"]] = None
        if "balance" in columns:
            line[columns["balance"]] = None if balance is not None else ""
        if "trade_no" in columns and (number := cells[columns["trade_no"]]):
            if (form := _number_form(number)) is None or number in (fields["payer_account"], fields["payee_account"]):
                return None
            line[columns["trade_no"]] = form
        for place in self.wording:
            if self._silent(cells[place]):
                line[place] = True
        place = columns["counter_account"]
        line[place] = self._party(cells[place]) or cells[place]
        return direction, *line

    def learn(self, key, row, candidates, projection, result, details, fact, record, options):
        """Keep a row the full reader read as the first of its kind, if everything it left is understood."""
        self.missed += 1
        if key in self.kinds or self.met.get(key, 0) >= TRIES:
            return  # The first rows of a table may carry a question that is asked once; the next ones do not.
        self.met[key] = self.met.get(key, 0) + 1
        table, reading = self.table, structure
        _cells, fields, direction, _identity = projection
        fields = {name: value for name, value in fields.items() if name not in _PRIVATE}  # The reader booked this very dict.
        if (record.keys() != _RECORD or not result["self_account"] or not fact["flag"]
                or any(not table._flag_read(flag, options, item) for item in candidates.get("direction", ())
                       if "index" in item and (flag := table._text(table._value(row, item))))
                or any(table._total_word_cell(row, candidates, says) is not None for says in (
                    reading.total_cell, reading.running_total_cell, reading.kind_total_cell, reading.plain_total_cell))
                or reading.footer_word(next((text for cell in row if (text := table._text(cell))), ""))
                or printed_figures.FIELD in details or source_ledger.FIELD not in details):
            return
        try:
            self.kinds[key] = _Kind(table, row, candidates, self.columns, fields, direction, result, details, fact, options["book"])
        except (ValueError, KeyError, TypeError):
            return  # Something in this kind is not understood: each of its rows is read in full.

