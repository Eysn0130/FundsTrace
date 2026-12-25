"""Which uses the cells of a physical column can still have, read over its whole region.

A question offers a use only where the column's own values allow it. The whole
region is read, never the sample rows a model sees. A use goes where the values
contradict it: every written cell, or more than one and over a fifth of them,
cannot be read as that use. A few unreadable cells keep the use and are stated
in the question with their places. Blank cells and dashes written for "none"
say nothing. A formula states no value here and leaves every use open.

This only shortens the list of choices. It never decides a use.
"""
from collections import Counter
from functools import lru_cache
import re
from typing import NamedTuple

from ... import table_amount_sign, table_financial, table_import

EXAMPLES = 3
# As for a party's accounts (table_import.party_account_values): four cells in five fit.
_FITTING = 5
_NOTHING = re.compile(r"[-—–_/\\*.]*|无|無|暂无|null|none|nil|n/?a", re.I)
_LARGE_UNIT = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?\s*(?:百|千|万|萬|百万|千万|亿|億)[元圆]?")
_CODED_FLAG = re.compile(r"[a-z0-9]{1,3}[-:]([一-鿿]{1,2})")
_FLAG_CODE = re.compile(r"[a-z0-9]{1,3}|[+-]")
_MONEY = frozenset({"amount", "income_amt", "expense_amt", "balance"})


def _money(text):
    from . import import_queue

    return (import_queue._chain_money(text) is not None or import_queue._figure(text)
            or bool(_LARGE_UNIT.fullmatch(text)))


def _timed(text):
    # A day-first date is a date before its order is settled.
    return any(table_import._time(text, day_month=order) is not None for order in (None, "dmy", "mdy"))


def _currency(text):
    return table_import._source_currency(text) in table_import._ISO_CURRENCIES


def _flag(text):
    from . import import_queue

    marker = table_import._enum(text)
    coded = _CODED_FLAG.fullmatch(marker)
    return any(word in pair for word in (marker, coded and coded[1]) for pair in import_queue._DIRECTION_MARKERS) or (
        table_amount_sign.flag_word(marker) is not None)


@lru_cache(maxsize=65536)
def reads(field, text):
    """Whether one written cell can be read as `field`."""
    if field in _MONEY:
        # The digits of an account, a date or a serial are no sum, as in every later check of the column.
        return _money(text) and not re.fullmatch(r"\d{8,}", table_import._enum(text))
    if field == "trade_time":
        return _timed(text)
    if field == "time_part":
        return bool(table_financial.clock(text))
    if field == "currency":
        return _currency(text) or bool(re.fullmatch(r"[A-Za-z]{3}|\d{3}", text))
    if field == "direction":
        return _flag(text)
    if field == "counter_account":
        return bool(table_import._party_number(text))
    if field == "trade_no":
        return (bool(re.search(r"\d", text)) and not re.search(r"[一-鿿]", text) and not re.fullmatch(r"[+-]?[\d,]*\.\d+", text)
                and not (re.search(r"[-/:.]", text) and (_timed(text) or table_financial.clock(text))))
    if field in ("summary", "channel"):
        return not (_money(text) or _timed(text) or table_financial.clock(text) or _currency(text))
    return True


class Unread(NamedTuple):
    """The cells of one offered use that cannot be read as it."""
    cells: int
    written: int
    # ((physical row, original text), ...), the first few
    examples: tuple


class Column:
    """One column's written cells, counted against each use asked about."""

    def __init__(self, fields):
        self.written = self.opaque = 0
        self.unread, self.examples = Counter(), {field: [] for field in fields}
        self.values = set()  # the first few different ones

    def add(self, row, text):
        original = "" if text is None else str(text)
        text = original.strip()
        if not text or _NOTHING.fullmatch(text):
            return
        if text.startswith("="):
            self.opaque += 1
            return
        self.written += 1
        if len(self.values) < 3:
            self.values.add(table_import._enum(text))
        for field, places in self.examples.items():
            if not reads(field, text):
                self.unread[field] += 1
                if len(places) < EXAMPLES:
                    places.append((row, original))

    @property
    def blank(self):
        return not self.written and not self.opaque

    def speaks_for(self, field):
        """Whether nearly every written cell reads as `field`, whatever the heading says."""
        return bool(self.written) and self.unread[field] < self.written and self.allows(field)

    def allows(self, field, *, whole=True):
        """Whether the values leave `field` open. Rows seen only in part refute a use no cell fits, nothing less."""
        if self.opaque or not self.written:
            return True
        if whole and field == "trade_no" and self.written > 2 and len(self.values) == 1:
            return False  # one number throughout is no posting's own
        if field == "direction" and len(self.values) == 2 and all(map(_FLAG_CODE.fullmatch, self.values)):
            return True  # two codes no rule knows may still be the two directions
        bad = self.unread[field]
        return bad != self.written and (not whole or bad < 2 or bad * _FITTING <= self.written)

    def stated(self, field):
        """`Unread` of an offered use, or None where every written cell can be read as it."""
        if self.opaque or not (bad := self.unread[field]) or field == "direction" and bad == self.written:
            return None
        return Unread(bad, self.written, tuple(self.examples[field]))


def survey(session, wanted):
    """{(member, header row): {column: `Column`}} over the posting rows of whole regions, all in one parse.

    `wanted` is {(member, header row): (last row, {column: fields})}. A region
    that cannot be read whole is left out. Nothing is kept but counts and the
    few cells a question states."""
    from ... import import_originals
    from .. import import_column_values, imports
    from ..cases import ServiceError
    from . import evidence_import

    found = {}
    if not wanted:
        return found
    parsed = None
    try:
        profile = imports._table_profile(session)
        parsed = import_column_values._plan(session, imports.json.loads(session["request_json"] or "{}"), profile)
        plan = parsed[0].attrs.get("table_plan")
        if plan is None:
            return found
        members = {member["member_path"]: member for member in plan["members"]}
        documents = {(document["member_path"], header): document for document in plan["documents"]
                     for header in document.get("header_rows") or ()}
        ledger = {member: set() for member, _header in wanted}
        for record in plan["records"]:
            if record["member_path"] in ledger and record.get("reason_code") not in evidence_import._NOT_LEDGER:
                ledger[record["member_path"]].add(record["source_row"])
        with imports._source(session, snapshot=True) as source:
            for (member, header), (last, columns) in wanted.items():
                entry, document = members.get(member), documents.get((member, header))
                if (entry is None or document is None
                        or entry["encoding"] not in {"xlsx", "xls", *import_originals.CSV_ENCODINGS}):
                    continue
                read = {column: Column(fields) for column, fields in columns.items()}
                rows = ledger[member]
                try:
                    for row, cells in import_originals.iter_region_rows(source, session["suffix"], entry, document,
                                                                        profile, header + 1, last):
                        if row in rows:
                            for column, counted in read.items():
                                if column in cells:
                                    counted.add(row, cells[column][1])
                except (*evidence_import._READ_ERRORS, ServiceError):
                    continue
                found[member, header] = read
    except (*evidence_import._READ_ERRORS, ServiceError, table_import.TableImportError):
        return found
    finally:
        if parsed is not None:
            imports._close_staging(parsed)
    return found
