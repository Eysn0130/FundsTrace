"""Which uses the cells of a physical column can still have, read over its whole region.

A question offers a use only where the column's own values allow it. The whole
region is read, never the sample rows a model sees. A use goes where the values
contradict it: every written cell, or more than one and over a fifth of them,
cannot be read as that use. Free text (a summary, a channel) goes only where
every cell is an amount, a date or the like. A few unreadable cells keep the
use and are stated in the question with their places. Blank cells and dashes
written for "none" say nothing. A cell this reader cannot judge, a formula or
the stored number of a workbook's date, never counts against a use.

This only shortens the list of choices. It never decides a use.
"""
from collections import Counter
import re
from typing import NamedTuple

from ... import table_amount_sign, table_financial, table_import, table_status
from . import import_columns

EXAMPLES = 3
# As for a party's accounts (table_import.party_account_values): four cells in five fit.
_FITTING = 5
_NOTHING = re.compile(r"[-—–－_/\\*.]*|无|無|空|暂无|[(<（]?(?:null|none|nil|nan)[)>）]?|n/?a|\\n", re.I)
_LARGE_UNIT = re.compile(r"[+-]?\d[\d,]*(?:\.\d+)?\s*(?:百|千|万|萬|百万|千万|亿|億)[元圆]?")
_CODED_FLAG = re.compile(r"[a-z0-9]{1,3}[-:]([一-鿿]{1,2})")
_FLAG_CODE = re.compile(r"[a-z0-9]{1,3}|[+-]")
# A word for one of two ways: up to four Chinese characters, or as long as a flag's value is shown (Withdrawal).
_FLAG_WORD = re.compile(rf"[一-鿿]{{1,4}}|[^\d一-鿿]{{1,{import_columns.FLAG_CHARS}}}")
# Workbook day numbers from 1954 to 2119.
_DAY_NUMBERS = 20000, 80000
_FREE_TEXT = frozenset({"summary", "channel"})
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


def _codes(values):
    return len(values) == 2 and all(map(_FLAG_CODE.fullmatch, values))


def _may_be_ways(values):
    """Whether two values no rule reads as directions may still be them: two codes, or two short words in any script.
    Words the program knows as a currency, the end of a posting or a yes and a no are not. Offering the use proves
    nothing: which word means in, and whether they mean it at all, no answer of a model settles."""
    return len(values) == 2 and not all(_currency(value.upper()) for value in values) and (_codes(values) or all(
        _FLAG_WORD.fullmatch(value) and any(map(str.isalpha, value))
        and not _currency(value.upper()) and value not in table_status.YES | table_status.NO
        and table_status.status([("", value)]) == "unknown" for value in values))


def _long(text):
    return bool(re.fullmatch(r"\d{8,}", table_import._enum(text)))


def _untold(field, kind, text):
    """Whether this reader cannot say what a cell states for `field`: neither for the use nor against it."""
    if kind == "formula" or text.startswith("="):
        return True
    if field in _MONEY:
        # The digits of an account, a date or a serial, or a sum in cents.
        return _long(text)
    if kind in ("number", "date") and field in ("trade_time", "time_part") and not reads(field, text):
        try:
            number = float(text)
        except ValueError:
            return False
        return 0 <= number < 1 if field == "time_part" else _DAY_NUMBERS[0] <= number < _DAY_NUMBERS[1]
    return False


def reads(field, text):
    """Whether one written cell can be read as `field`."""
    if field in _MONEY:
        return _money(text)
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
        # Words alone, a decimal, a date or a clock are no number of a posting.
        return bool(re.search(r"[0-9A-Za-z]", text)) and not (re.fullmatch(r"[+-]?[\d,]*\.\d+", text)
                    or re.search(r"[-/:.年时]", text) and (_timed(text) or table_financial.clock(text)))
    if field == "channel" and re.fullmatch(r"\d{1,4}", text):
        return True  # a bank's own code of a channel
    if field in _FREE_TEXT:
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
        self.written = self._long = 0
        self.unread, self.untold, self.examples = Counter(), Counter(), {field: [] for field in fields}
        self.values = set()  # the first few different ones
        self._first = {}  # the first few different texts and the row of each: what the user is shown of the column
        # A flag's first few values: the first two rows of each, every one followed by the postings beside it.
        self._places, self._before, self._open = {}, None, None
        self._numbers = table_import.RowNumbers() if "trade_no" in fields else None
        self._known = {}  # what a repeated text says, for this column's lifetime only

    def add(self, row, text, kind="text"):
        original = "" if text is None else str(text)
        text = original.strip()
        if text and len(self._first) < EXAMPLES:
            self._first.setdefault(text, row)
        before, self._before = self._before, row
        if self._open is not None:
            self._open.append(row)
            self._open = None
        # A minus sign is a flag as well as a dash for nothing: its places are shown beside those of the
        # other values, and it still counts for nothing.
        if "direction" in self.examples and (text == "-" or text and not _NOTHING.fullmatch(text)) and (
                len(text) <= import_columns.FLAG_CHARS
                and (len(self._places.keys() - {"-"}) < import_columns.FLAG_VALUES or text == "-" or text in self._places)):
            if len(places := self._places.setdefault(text, [])) < 2:
                self._open = [row] if before is None else [row, before]
                places.append(self._open)
        if kind != "formula" and (not text or _NOTHING.fullmatch(text)):
            return
        self.written += 1
        self._long += kind != "formula" and _long(text)
        if self._numbers is not None:
            self._numbers.add(text)
        if len(self.values) < 3:
            self.values.add(table_import._enum(text))
        said = self._known.get((kind, text))
        if said is None:
            said = {field: None if _untold(field, kind, text) else reads(field, text) for field in self.examples}
            if len(self._known) < 1024:
                self._known[kind, text] = said
        for field, fits in said.items():
            if fits is None:
                self.untold[field] += 1
            elif not fits:
                self.unread[field] += 1
                if len(self.examples[field]) < EXAMPLES:
                    self.examples[field].append((row, original))

    @property
    def places(self):
        """For each of the first different values of a column that may be a flag, in the order met: its first two
        rows, each followed by the postings before and after it."""
        return list(self._places.values())

    @property
    def first_rows(self):
        """The rows on which its first different values stand."""
        return list(self._first.values())

    @property
    def blank(self):
        return not self.written

    @property
    def counts_rows(self):
        """Whether its numbers could only count rows (1, 2, 3): they are no posting's own, and no question."""
        return self._numbers is not None and self._numbers.counts()

    def speaks_for(self, field):
        """Whether nearly every written cell reads as `field`, whatever the heading says."""
        return bool(self.written) and (self.unread[field] + self.untold[field]) * _FITTING <= self.written and self.allows(field)

    @property
    def only_words(self):
        """Whether a direction is open only as the column holds two short words no rule knows (``_may_be_ways``): under
        a heading that names another use (附言, 渠道) they are that."""
        return bool(self.written) and not _codes(self.values) and _may_be_ways(self.values) and not self._mostly("direction")

    def allows(self, field, *, whole=True):
        """Whether the values leave `field` open. Rows seen only in part refute a use no cell fits, nothing less."""
        untold = self.untold[field]
        if not self.written:
            return True
        if whole and field in _MONEY and self._long == self.written:
            return False  # long digits throughout: every later check of the column refuses them as sums
        if whole and field == "trade_no" and not untold and self.written > 2 and len(self.values) == 1:
            return False  # one number throughout is no posting's own
        if whole and field == "trade_no" and self.counts_rows:
            return False
        if field == "direction" and _may_be_ways(self.values):
            return True
        return self._mostly(field, whole)

    def _mostly(self, field, whole=True):
        bad = self.unread[field]
        return bad != self.written and (not whole or field in _FREE_TEXT or bad < 2 or bad * _FITTING <= self.written)

    def stated(self, field):
        """`Unread` of an offered use, or None where no written cell is known to be anything else.

        Free text may hold a number or a date: such a cell is no sign against it."""
        if field in _FREE_TEXT:
            return None
        if not (bad := self.unread[field]) or field == "direction" and bad == self.written:
            return None
        return Unread(bad, self.written, tuple(self.examples[field]))


def first_rows(rows, texts):
    """The rows on which a column's first different values stand (`Column.first_rows`), of a region already read."""
    column = Column(())
    for row, text in zip(rows, texts):
        column.add(row, text)
    return column.first_rows


def survey(session, wanted, live=lambda: True):
    """{(member, header row): {column: `Column`}} over the posting rows of whole regions, all in one parse.

    `wanted` is {(member, header row): (last row, {column: fields})}. A region
    that cannot be read whole is left out. Nothing is kept but counts and the
    few cells a question states. It stops once `live` says no."""
    from ... import import_originals
    from .. import import_column_values, imports
    from ..cases import ServiceError
    from . import evidence_import, import_queue

    errors, found = (*import_queue._READ_ERRORS, ServiceError), {}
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
            # The regions one reading of a member serves, so that many tables in one file cost one pass.
            passes = {}
            for (member, header), (last, columns) in wanted.items():
                entry, document = members.get(member), documents.get((member, header))
                if (entry is None or document is None
                        or entry["encoding"] not in {"xlsx", "xls", *import_originals.CSV_ENCODINGS}):
                    continue
                passes.setdefault((member, id(document)), (entry, document, []))[2].append(
                    (header, last, {column: Column(fields) for column, fields in columns.items()}))
            for (member, _document), (entry, document, regions) in passes.items():
                rows, regions = ledger[member], sorted(regions, key=lambda region: region[0])
                ends, place = [last for _header, last, _read in regions], 0
                try:
                    for count, (row, cells) in enumerate(import_originals.iter_region_rows(
                            source, session["suffix"], entry, document, profile, regions[0][0] + 1, max(ends))):
                        if count % 4096 == 0 and not live():
                            return {}
                        while place < len(regions) and row > ends[place]:
                            found[member, regions[place][0]] = regions[place][2]  # read whole, whatever follows it
                            place += 1
                        if place == len(regions):
                            break
                        header, _last, read = regions[place]
                        if row in rows and row > header:
                            for column, counted in read.items():
                                # A cell the original does not have is a posting all the same.
                                kind, text = cells.get(column, ("text", None))
                                counted.add(row, text, kind)
                except errors:
                    continue
                found.update({(member, header): read for header, _last, read in regions})
    except (*errors, table_import.TableImportError):
        return found
    finally:
        if parsed is not None:
            imports._close_staging(parsed)
    return found
