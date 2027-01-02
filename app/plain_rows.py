"""Fill in a plain row from an earlier row of the same kind that the full reader read.

Two rows are of one kind when the Rust window proved both and every cell that could decide anything is the same text:
the flag, the currency, the state, names, remarks and all columns nobody mapped. Only these cells may differ, and only
within one written form: the serial number, the time, the amount, the balance and the other party's number. They are
values, and no rule of the reader takes a word from them. Whatever is not proved here is read in full.

The caller keeps what looks from row to row: it runs the same checks on neighbouring rows for a filled-in row.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re

from . import counterparty, printed_figures, source_ledger, table_amount_sign
from . import table_structure_reading as structure

# More kinds than this, each met once, cost more than they save.
LIMIT = 4096
TRIAL = 256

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
    return os.environ.get("FUNDS_TRACE_PLAIN_ROWS", "1") == "1"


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

    def __init__(self, table, row, candidates, columns, fields, direction, result, details, fact):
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
        self.fact = dict(fact)
        if self._fact(table, fact["row"], row, fields, self.fact) != fact or list(self.fact) != list(fact):
            raise ValueError("fact")

    def _values(self, fields, clock):
        return (_quoted(fields["trade_no"]), _quoted(clock), _quoted(fields["trade_time"].isoformat(sep=" ")), _quoted(format(fields["amount"], ".2f")),
                _quoted(None if fields["balance"] is None else format(fields["balance"], ".2f")), _quoted(fields[self.counter + "_account"]))

    def _source_ledger_evidence(self, found):
        found["row"].update(trade_no=_MARK % 0, trade_time=_MARK % 2, amount=_MARK % 3, balance=_MARK % 4)
        found["row"][self.counter + "_account"] = _MARK % 5
        found["signed_amount"] = _MARK % 3

    def _resolution_evidence(self, found):
        found["endpoints"][self.counter]["account"] = _MARK % 5

    def _source_time_evidence(self, found):
        [value] = found["values"]
        value.update(raw=_MARK % 1, wall_clock=_MARK % 2)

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

    def fill(self, table, index, row, clock, fields, identity):
        """(the details and the facts of this row), each as the full reader writes them."""
        values = self._values(fields, clock)
        details = dict(self.same)
        details["source_row"], details["flow_sha256"] = str(index), table.flow_digest(fields)
        if "identity_cells" in details:
            details["identity_cells"] = identity
        for name, text in self.texts.items():
            details[name] = text.write(values)
        return details, self._fact(table, index, row, fields, self.fact)


class Kinds:
    """The kinds of one heading of one sheet."""

    def __init__(self, table, scope, row_columns):
        self.table, self.scope = table, scope
        self.columns = {name: row_columns[name] for name in _FREE if name in row_columns}
        self.kinds, self.met, self.filled, self.missed, self.numbers = {}, set(), 0, 0, {}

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
        place = columns["counter_account"]
        line[place] = self._party(cells[place]) or cells[place]
        return direction, *line

    def learn(self, key, row, candidates, projection, result, details, fact, record):
        """Keep a row the full reader read as the first of its kind, if everything it left is understood."""
        self.missed += 1
        if key in self.met:
            return
        self.met.add(key)
        table, reading = self.table, structure
        _cells, fields, direction, _identity = projection
        fields = {name: value for name, value in fields.items() if name not in _PRIVATE}  # The reader booked this very dict.
        if (record.keys() != _RECORD or candidates.get("balance_before")
                or any(table._total_word_cell(row, candidates, says) is not None for says in (
                    reading.total_cell, reading.running_total_cell, reading.kind_total_cell, reading.plain_total_cell))
                or reading.footer_word(next((text for cell in row if (text := table._text(cell))), ""))
                or printed_figures.FIELD in details or source_ledger.FIELD not in details):
            return
        try:
            self.kinds[key] = kind = _Kind(table, row, candidates, self.columns, fields, direction, result, details, fact)
            # Such a row above a line of party labels is the upper row of a heading: then the next row is asked too.
            kind.names_party = any(reading._names_party(reading.plain(table._text(cell))) for cell in row)
        except (ValueError, KeyError, TypeError):
            return  # Something in this kind is not understood: each of its rows is read in full.


def booked(result):
    """(the exact amount, its side) as the sums of the page take a plain row."""
    return abs(result["amount"]), "in" if result["self_account"] == result["payee_account"] else "out"

