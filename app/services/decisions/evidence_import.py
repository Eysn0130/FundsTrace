"""Read-only evidence on one table region for the review's import steps (2+1, column use).

The review model proposes; these tools only count. Each answers in one short
Chinese sentence with a few numbers, within its limit (and marked when cut),
and cites the original cells it counted from by member path, physical row and
column. The same region and target give the same bytes every time.

The text goes to the local review model only (it reads original values, by
the maintainer's decision); `numbers` and `cited` carry no cell content and
are what receipts keep.

The tools read a `Region`: the heading row, the region's ledger rows (the rows
the import rules read as records, not blank, repeated-heading, summary or
preamble rows) as original cell texts by column, the rows outside the table
where a statement declares the holder, account or currency, and the balance
steps the shared balance chain proves for each ledger row. Values are shown
whole, with their spaces and leading zeros (JSON quoted); a value longer than
`_VALUE_CHARS` is shown by its start and its length.

A region is one heading row's table: a statement printed page by page is
several regions, and a count here covers one page.
"""
from collections import Counter, OrderedDict
import csv
from datetime import datetime
from decimal import Decimal
import json
import re
import threading
from xml.etree.ElementTree import ParseError
from typing import Mapping, NamedTuple
import unicodedata
import zipfile
import zlib

from ... import account_keys, balance_chain, table_amount_sign, table_financial, table_structure_reading as structure, \
    table_tiered_headers
from . import shown_text
from .evidence import Finding, OriginalCells, Tool, Unavailable, render


# v12: an active investigation retains its exact read grant across a rule commit.
# v13: the granted columns of the region can be queried with a read-only SELECT (`RegionRows`).
# v14: a cell of a column the question is not about is shown only where it cannot carry words (`shown_text`).
# v15: such a cell that is one whole business word is written as that word (`shown_text.business`).
# v16: where a column's numbers stand elsewhere in the table (`value_places`) and how they run (`number_run`).
# v17: both go by the rows' own times, a row of the same time apart; they name the columns left out and the hits
# to expect by chance; a grouping needs a base.
# v18: how far the times tell the rows apart, and the rows without one; a clock column of its own; repeats to
# expect by chance within the column.
# v19: a row with a time told less exactly than most is not said to have none; the repeats to expect by chance are
# counted as the repeats beside them are.
VERSION = "evidence-import-v19"
SHORT = 300
# A list longer than this is reported by its count past the first items.
MAX_ITEMS = 12
# Original cells read for one region (rows above it included); past this the
# region is refused rather than held in memory beside the models. It bounds the
# cells only: the import plan the rules parse for the preview is held while
# the region is read, as it is for the preview itself.
MAX_CELLS = 3_000_000
_TOP_VALUES = 5
_VALUE_CHARS = 32
_HEADING_CHARS = 20
_STATED_CHARS = 40
_DIGITS = re.compile(r"[0-9]+")
# 标签：, starting a cell or after a blank or a separating mark, the label holding a
# letter (not a clock like 10:00); a value runs to the next such label.
_SEPARATORS = "，,；;、。（(｜|）)"
_LABEL = re.compile(rf"(?:^|(?<=[\s{_SEPARATORS}]))([^\s:：{_SEPARATORS}]{{1,20}})\s*[:：]")
_LETTER = re.compile(r"[^\W\d_]")
_DECLARED = ("户名", "姓名", "名称", "账号", "帐号", "卡号", "账户", "帐户", "币种", "币别", "货币")
# Heading rows are neither ledger rows nor statements.
_HEADING_ROWS = frozenset({"repeated_header", table_tiered_headers.PARENT_REASON, structure.UPPER_HEADER_REASON})
# Record reasons of rows that are not ledger rows: they stay outside the table.
# A row held as a possible total (TOTAL_PENDING_REASON) may be a transaction and stays a ledger row.
_NOT_LEDGER = frozenset({"blank_record", "repeated_header", "preamble", "auxiliary_table", "feedback_only",
                         table_tiered_headers.PARENT_REASON, structure.UPPER_HEADER_REASON,
                         structure.ROW_GROUP_REASON, structure.SUMMARY_ROW_REASON, structure.FOOTER_REASON,
                         structure.TOTAL_REASON})
# The rows the rules' balance chain reads (table_import._chain_amounts); other
# rows are skipped, not breaks.
_CHAIN_DISPOSITIONS = frozenset({"accepted", "unresolved", "non_monetary"})
# A row the rules read as a transaction but whose time they could not read
# may be a statement head (户名：..) misread as a row; it does not end a page.
_TIME_FAILED = frozenset({"invalid_time", "missing_time"})
_SIGNED = re.compile(r"^[+\-]|[+\-]$|\.")
# Where a statement stands: just above this region, after the table, or at the head of the sheet.
NEAR, FOOTER, SHEET_HEAD, WITHIN = 0, 1, 2, 3
_PLACE_MARK = {FOOTER: "（表后）", SHEET_HEAD: "（表首）", WITHIN: "（表内）"}
_STEP = {1: "up", -1: "down", 0: "flat"}
# A row whose chain step runs against the direction the rules read as written
# (or that the rules record as a chain breakpoint, D4 step 6) is not proven.
CONFLICT = "conflict"
_STEPS = ("up", "down", "flat", CONFLICT, None)
_SHOWN_STEP = {"up": "增", "down": "减", "flat": "平", CONFLICT: "反", None: "未证"}


class Posting(NamedTuple):
    """The preview's own reading of one physical line, never sent to a judge."""
    number: str
    amount: Decimal
    currency: str
    wall: datetime
    utc: datetime | None
    seconds: bool
    account: str


class Region(NamedTuple):
    """One table region of one original, column by column.

    `headings` maps a physical column (from 1) to its heading text. `rows` are
    the physical numbers of the region's ledger rows in order; `cells` maps a
    column to its texts on those rows (None where the row has no cell);
    `numeric` counts the cells stored as numbers per column (a workbook number
    is shown in its stored decimal form). `outside` holds `(row, {column:
    text}, place)`: the rows just above this region (NEAR), its non-ledger rows
    between ledger rows (WITHIN) and after them (FOOTER) and, for a later page,
    the sheet's head (SHEET_HEAD); a pair without its place is NEAR. `decided` maps a column to the field the rules gave it in this
    region. `steps` maps a ledger row to the movement the balance chain proves
    for it ("up", "down", "flat"), or is None with `chain` naming why the
    balance cannot be read as a chain; `segments` counts the closed segments;
    `timed_rows` names the proven rows of segments ordered by two or more times of day;
    `timed` gives their count. `written` holds the already settled own-account directions;
    `doubted` the steps left unproven because their segment, not ordered by the clock, meets
    a settled direction the other way (see `settle`).
    """
    member_path: str
    header_row: int
    headings: Mapping[int, str]
    rows: tuple
    cells: Mapping[int, tuple]
    outside: tuple = ()
    decided: Mapping[int, str] = {}
    numeric: Mapping[int, int] = {}
    steps: Mapping[int, str] | None = None
    chain: str | None = "no_balance_column"
    segments: int = 0
    timed_rows: frozenset[int] = frozenset()
    written: Mapping[int, str] = {}
    accepted_rows: frozenset[int] = frozenset()
    doubted: int = 0
    postings: Mapping[int, Posting] | None = None
    # Veto only. An objection is not a settled direction or a proved step.
    balance_objections: frozenset[int] = frozenset()
    structure_reading: bool | int = False

    @property
    def timed(self):
        return len(self.timed_rows)


def region(member_path, header_row, headings, rows, **parts):
    """A Region from rows `(row, {column: text})`; every column of the heading row or any row gets a cell tuple."""
    columns = sorted({*headings, *(column for _row, cells in rows for column in cells)})
    return Region(member_path, header_row, {column: headings.get(column) or "" for column in columns},
                  tuple(row for row, _cells in rows),
                  {column: tuple(cells.get(column) for _row, cells in rows) for column in columns}, **parts)


def _blank(text):
    return text is None or not str(text).strip()


def _key(text):
    """The comparison form: an account spelling's letters and digits (account_keys, F15), else the
    width-folded text without blanks. A signed or decimal value, wrapped or not, is never an account spelling."""
    text = str(text)
    unwrapped = account_keys._unwrapped(text).strip()
    key = None if _SIGNED.search(unwrapped) else account_keys.spelling_key(text)
    return ("account", key) if key else ("text", re.sub(r"\s+", "", unwrapped))


def _same(left, right):
    """Whether two written values are one value: same key, and an account spelling split at the
    same places or not split at all on one side (account_keys)."""
    key = _key(left)
    if key != _key(right):
        return False
    if key[0] == "text":
        return True
    places, other = account_keys._splits(left), account_keys._splits(right)
    return places == other or not places or not other


def _show(text):
    text = str(text)
    if len(text) <= _VALUE_CHARS:
        return json.dumps(text, ensure_ascii=False)
    return json.dumps(text[:_VALUE_CHARS], ensure_ascii=False) + f"…共{len(text)}字"


def _seen(region, column, text, asked):
    """One written cell as a review's tool writes it: as `_read_as`, and a cell of another column that is one
    whole business word as that word. Such a cell is not told (`_told`)."""
    from . import import_columns

    seen = _read_as(region, column, text, asked)
    word = shown_text.business(text, seen, import_columns.spelled())
    return seen if word == seen else _show(word)


def _read_as(region, column, text, asked):
    """One written cell as a review of the question about column `asked` may read it: the asked column's as
    quoted data, another's only where it cannot carry words or reads as the use the rules gave its column
    (`import_columns.shown_value`). Without a question (`asked` None) the cell is quoted as written: the
    tools of this module are lent to a model only through `_run(..., asked=column)`."""
    if asked is None:
        return _show(text)
    from . import import_columns

    if column == asked:
        return shown_text.as_data(text, limit=_VALUE_CHARS).text
    seen = import_columns.shown_value(text, region.decided.get(column), False)
    return seen if seen in (shown_text.MARK, shown_text.UNREAD) else _show(text)


def _told(region, column, text, asked):
    """Whether the cell's own text is read. A business word written by `_seen` is a lead and does not count."""
    return asked is None or _read_as(region, column, text, asked) not in (
        shown_text.MARK, shown_text.UNREAD, json.dumps(shown_text.OMITTED, ensure_ascii=False))


def _name(region, column, asked=None):
    """A column by its number and heading. Lent to a question (`asked`), the heading is quoted as the first
    packet quotes it: never a sentence that talks about the review."""
    heading = str(region.headings.get(column) or "")
    if asked is not None:
        heading = shown_text.kept(heading)[0]
    heading = re.sub(r"\s+", " ", heading).strip()
    if len(heading) > _HEADING_CHARS:
        heading = heading[:_HEADING_CHARS] + "…"
    return f"列{column}「{heading}」"


def _column(region, column):
    if type(column) is not int or column not in region.headings:
        columns = sorted(region.headings)
        listed = "、".join(map(str, columns[:20])) + ("等" if len(columns) > 20 else "")
        raise ArgumentError(f"所选列不在本表区内，本表区的列：{listed}。")
    return column


def _luhn(digits):
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _fit(head, parts, tail, limit):
    """`head`, then as many of `parts` as fit within `limit`, then `tail(dropped)`.

    At most MAX_ITEMS parts are tried; parts are dropped whole from the end
    before the text itself is cut. Returns (text, cut, parts shown).
    """
    shown = min(len(parts), MAX_ITEMS)
    while True:
        dropped = len(parts) - shown
        text = head + "".join(parts[:shown]) + tail(dropped)
        if len(text) <= limit or shown == 0:
            cut_text, cut = render(text, limit)
            return cut_text, cut or dropped > 0, shown
        shown -= 1


class _ColumnValues(Finding):
    """The reader rendered a nonblank physical value, not just a count or position.

    This is evidence for a column hint only. It does not change gateway
    correction rights or substitute for the whole-column check.
    """
    __slots__ = ()


def shows_column(finding, target, column):
    if not isinstance(finding, (_ColumnValues, OriginalCells)) or finding.truncated:
        return False
    return any(member == target["member_path"] and col == column
               and target["header_row"] < row <= target["region_last_row"]
               for member, row, col in finding.cited)


def column_profile(region, column, *, asked=None):
    """How a column's whole content looks: written, digit-only, lengths, distinct, frequent values, check digits.
    The frequent values are shown as `_seen` shows them to a question about column `asked`."""
    column = _column(region, column)
    seen, first, lengths = Counter(), {}, Counter()
    written = digit_only = card_like = card_valid = 0
    for row, text in zip(region.rows, region.cells[column]):
        if _blank(text):
            continue
        written += 1
        seen[text] += 1
        first.setdefault(text, row)
        bare = unicodedata.normalize("NFKC", text).strip()
        if _DIGITS.fullmatch(bare):
            digit_only += 1
            lengths[len(bare)] += 1
            if 15 <= len(bare) <= 19:
                card_like += 1
                card_valid += _luhn(bare)
    total, numeric = len(region.rows), region.numeric.get(column, 0)
    top = sorted(seen, key=lambda value: (-seen[value], first[value]))[:_TOP_VALUES]
    common = sorted(lengths, key=lambda length: (-lengths[length], length))[:3]
    other = digit_only - sum(lengths[length] for length in common)
    spread = "、".join(f"{length}位{lengths[length]}" for length in common) + (f"、其它{other}" if other else "")
    head = (f"{_name(region, column, asked)}共{total}行：非空{written}"
            + (f"（数值格{numeric}）" if numeric else "") + f"，纯数字{digit_only}"
            + (f"（{spread}）" if digit_only else "") + f"，不同值{len(seen)}"
            + (f"，15至19位校验位合格{card_valid}/{card_like}" if card_like else ""))
    parts = [("；高频值 " if index == 0 else "、") + f"{_seen(region, column, value, asked)}×{seen[value]}"
             for index, value in enumerate(top)]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}个高频值未列）" if dropped else ""),
                            SHORT)
    numbers = {"rows": total, "nonempty": written, "numeric_cells": numeric, "digits_only": digit_only,
               "distinct": len(seen), "card_length": card_like, "card_check_ok": card_valid,
               "top_counts": ",".join(str(seen[value]) for value in top[:shown])}
    numbers.update({f"length_{length}": lengths[length] for length in common})
    cited = ((region.member_path, region.header_row, column),) + tuple(
        (region.member_path, first[value], column) for value in top[:shown])
    result = (_ColumnValues if any(len(value) <= _VALUE_CHARS and _told(region, column, value, asked)
                                   for value in top[:shown]) else Finding)
    return result(text, numbers, cited, cut)


def compare_columns(region, left, right, *, asked=None):
    """Row by row, how two columns of the region agree. No cell is shown; the headings are quoted as `_name`
    quotes them to a question about column `asked`."""
    left, right = _column(region, left), _column(region, right)
    if left == right:
        raise ArgumentError("column 与 other 须是两个不同的列号。")
    same = loose = differ = only_left = only_right = empty = 0
    first_differ = None
    for row, a, b in zip(region.rows, region.cells[left], region.cells[right]):
        if _blank(a) and _blank(b):
            empty += 1
        elif _blank(b):
            only_left += 1
        elif _blank(a):
            only_right += 1
        elif _same(str(a), str(b)):
            same += 1
            loose += a.strip() != b.strip()
        else:
            differ += 1
            first_differ = row if first_differ is None else first_differ
    text = (f"{_name(region, left, asked)}对{_name(region, right, asked)}共{len(region.rows)}行：相同{same}"
            + (f"（其中仅写法不同{loose}，如空格、全半角、分隔符）" if loose else "")
            + f"，不同{differ}，仅列{left}有值{only_left}，仅列{right}有值{only_right}，都空{empty}"
            + (f"；首个不同在第{first_differ}行" if first_differ is not None else "") + "。")
    text, cut = render(text, SHORT)
    cited = ((region.member_path, region.header_row, left), (region.member_path, region.header_row, right))
    if first_differ is not None:
        cited += ((region.member_path, first_differ, left), (region.member_path, first_differ, right))
    numbers = {"rows": len(region.rows), "same_rows": same, "format_only_rows": loose, "differ_rows": differ,
               "only_left_rows": only_left, "only_right_rows": only_right, "empty_rows": empty,
               **({"first_differ_row": first_differ} if first_differ is not None else {})}
    return Finding(text, numbers, cited, cut)


# --- where a column's numbers stand elsewhere, and how they run ------------------------------------------------

# A number worth looking for in other rows: one written number of at least this many letters and digits, this many
# of them digits. Shorter ones, words, dates, amounts and masked numbers meet by chance and are only counted.
_SOUGHT_CHARS, _SOUGHT_DIGITS = 6, 4
_SOUGHT = re.compile(r"[0-9A-Za-z]+(?:[-_/][0-9A-Za-z]+)*|[0-9]+(?:[ \-][0-9]+)*")
_WRITTEN_DATE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:\D.*)?")
_ROW_TIME = re.compile(r"(\d{4})(?:\D(\d{1,2})\D(\d{1,2})|(\d\d)(\d\d))"
                       r"(?:\D+(\d{1,2})\D(\d\d)(?:\D(\d\d))?(?:\D.*)?|\D*(\d\d)(\d\d)(\d\d)?|\D*)")
_HALF_DAY = re.compile(r"上午|下午|[AaPp]\.?[Mm]")
_MONEY_USES = frozenset({"amount", "income_amt", "expense_amt", "balance"})
# A column with one of these uses holds no number of a posting: it is neither asked about nor looked in.
_NO_NUMBER_USES = _MONEY_USES | {"trade_time", "time_part", "direction", "currency"}
# Digits that are all a date or a clock, by their length.
_BARE_TIMES = {6: ("%H%M%S", "%y%m%d"), 8: ("%Y%m%d",), 12: ("%Y%m%d%H%M",), 14: ("%Y%m%d%H%M%S",)}
_DAY_YEARS = range(2000, 2040)  # A single value that is a day of these years is taken for a date.
_RUN_DIGITS = 64  # Longer digits are text here, never a number to compare.
_RUN_GROUPS = 3
_GROUP_STEPS = 3  # A grouping needs this many steps to a group on average, and half of all steps.


def _clock(text):
    """A written time as (its numbers from the year on, how far it is told): 0 to the day, 1 to the minute, 2 to the
    second; None where it does not read as one. Midnight, and a clock that names a half of the day, tell the day."""
    found = _ROW_TIME.fullmatch(str(text).strip())
    if not found:
        return None
    year, month, day, close_month, close_day, *clocks = found.groups()
    hour, minute, second = clocks[:3] if clocks[0] else clocks[3:]
    date = (int(year), int(month or close_month), int(day or close_day))
    if hour is None or _HALF_DAY.search(str(text)) or not (int(hour) or int(minute) or int(second or 0)):
        return date, 0
    return (*date, int(hour), int(minute), int(second or 0)), 1 if second is None else 2


class _Places(NamedTuple):
    """Where the rows of a region stand in time (`_moments`)."""
    # Each row's place, or None: rows of one time have one place.
    moments: list
    # Whether the rows go from the newest to the oldest; None where no order by time is claimed.
    newest: bool | None
    # How rows of one time are named: as exactly as the times are written.
    unit: str
    # The rows without a time as exact as most rows have, and whether the order of the file places them.
    undated: int
    by_file: bool
    # A column of clocks that the rules did not read together with the date.
    unread: bool

    def note(self, *first):
        """What is to be said of the order, in brackets; empty where nothing is."""
        undated = (f"{self.undated}行时间不够精确或没有" + ("" if self.newest is None else "，按行序" if self.by_file else "，不比先后")
                   if self.undated and (self.newest is not None or self.undated < len(self.moments)) else "")
        said = [*first, undated, "分列的时刻未读" if self.unread else ""]
        return f"（{'，'.join(item for item in said if item)}）" if any(said) else ""


def _clock_column(region, column):
    """Whether every written value of the column is a clock: with its colons, or six digits under such a heading."""
    texts = [str(text).strip() for text in region.cells[column] if not _blank(text)]
    named = re.search(r"时间|时刻|时分|time", region.headings.get(column) or "", re.I)
    return bool(texts) and all((named or ":" in text) and table_financial.clock(text) for text in texts)


def _moments(region, compared):
    """`_Places` of a region whose rows at the indexes `compared` are to be told apart. A time is the rules' own
    reading of the row, else what the one time column writes, with the clock of the one clock column the rules
    read beside it. It is told as far as most rows tell it; a row that tells less has none. The order of the
    file decides alone where fewer than half of the compared rows have a time (`newest` is then None), and it
    places the rows without one only where all times run one way without a tie."""
    days, parts = ([column for column, field in region.decided.items() if field == use and column in region.cells]
                   for use in ("trade_time", "time_part"))
    written = region.cells[days[0]] if len(days) == 1 else ()
    beside = region.cells[parts[0]] if written and len(parts) == 1 else ()
    clocks = []
    for index, row in enumerate(region.rows):
        posting = (region.postings or {}).get(row)
        if posting is not None:
            clocks.append((posting.wall.timetuple()[:6], 2 if posting.seconds else 1))
            continue
        clock = _clock(written[index]) if written and not _blank(written[index]) else None
        if clock and not clock[1] and beside and not _blank(beside[index]):
            text = str(beside[index]).strip()
            part = table_financial.clock(text)
            if part and (part.hour or part.minute or part.second):
                clock = (*clock[0], part.hour, part.minute, part.second), 1 if text.count(":") == 1 else 2
        clocks.append(clock)
    told = Counter(clock[1] for clock in clocks if clock)
    level = max(told, key=lambda item: (told[item], -item)) if told else 0
    cut, unit = ((3, "同一天"), (5, "同一分钟"), (6, "同一时刻"))[level]
    clocks = [clock[0][:cut] if clock and clock[1] >= level else None for clock in clocks]
    timed = [clock for clock in clocks if clock]
    undated = len(clocks) - len(timed)
    # A clock column the rules read with the date is no longer open; any other is told where only days are known.
    opened = [column for column in region.cells if region.decided.get(column) in (None, "time_part")
              and not (beside and column == parts[0])]
    unread = not level and any(_clock_column(region, column) for column in opened)
    if not timed or 2 * sum(clocks[index] is not None for index in compared) < len(compared):
        return _Places(list(range(len(clocks))), None, unit, undated, True, unread)
    up = sum(after > before for before, after in zip(timed, timed[1:]))
    down = sum(after < before for before, after in zip(timed, timed[1:]))
    newest = down > up
    if len(timed) > 1 and max(up, down) == len(timed) - 1:
        places = range(len(clocks))
        places = [len(clocks) - 1 - place for place in places] if newest else list(places)
        return _Places(places, newest, unit, undated, True, unread)
    ranks = {clock: rank for rank, clock in enumerate(sorted(set(timed)))}
    return _Places([None if clock is None else ranks[clock] for clock in clocks], newest, unit, undated, False, unread)


def _bare_time(length, values):
    """Whether these digit strings of one length all read as one way to write a date or a clock. A counter that
    stays within one hour (000001 to 000059) also reads as a clock and is none."""
    for form in _BARE_TIMES[length]:
        try:
            for value in values:
                datetime.strptime(value, form)
        except ValueError:
            continue
        if form != "%H%M%S" or len({value[:2] for value in values}) > 1:
            return True
    return False


def _one_day(text):
    """Whether a value of six or eight digits alone is a day of `_DAY_YEARS`."""
    try:
        return datetime.strptime(text, {6: "%y%m%d", 8: "%Y%m%d"}[len(text)]).year in _DAY_YEARS
    except (KeyError, ValueError):
        return False


def _shape(text):
    """How many letters and digits a number has, and how many digits."""
    return sum(char.isalnum() for char in text), len(text) if text.isdigit() else sum(char.isdigit() for char in text)


def _by_chance(asked, cells):
    """How many of the compared values (their count by `_shape`) would stand among `cells` if all numbers of one
    shape were drawn evenly: the values times the different numbers there, by 10 to the power of the digits."""
    there = Counter()
    for text in {text for text in cells if text is not None and len(text) >= _SOUGHT_CHARS}:
        bare = text if text.isascii() else unicodedata.normalize("NFKC", text)
        if _SOUGHT.fullmatch(bare.strip()):
            there[_shape(bare)] += 1
    return round(sum(count * there[shape] / 10 ** shape[1] for shape, count in asked.items()))


def _own_by_chance(sought, moments):
    """What `value_places` would count within the column itself, earlier, of the same time and of unknown time
    together, if all numbers of one shape were drawn evenly. Two equal numbers at two known times count once, for
    the later row; of one time, or where a time is not known, they count for both rows."""
    shapes = {}
    for index, key, _splits in sought:
        numbers, places = shapes.setdefault(_shape(key[1]), (set(), Counter()))
        numbers.add(key)
        places[moments[index]] += 1
    expected = 0
    for (_chars, digits), (numbers, places) in shapes.items():
        rows = sum(places.values())
        if rows < 2:
            continue
        timed = rows - places[None]
        once = timed ** 2 - sum(count ** 2 for place, count in places.items() if place is not None)
        twice = 1 - once / (rows * (rows - 1))
        expected += rows * (len(numbers) - 1) / 2 * (1 + twice) / 10 ** digits
    return round(expected)


def _place_key(text):
    """`_key` of a value, and where its spelling is split: together they say what `_same` says of two values."""
    key = _key(text)
    return key, () if key[0] == "text" or text.isalnum() else account_keys._splits(text)


def _sought(region, column):
    """The column's numbers worth looking for, as `(index, key, splits)` of their rows, and how many values are
    written in all."""
    found, written, digits = [], 0, {}
    for index, text in enumerate(region.cells[column]):
        if _blank(text):
            continue
        written += 1
        bare = unicodedata.normalize("NFKC", str(text)).strip()
        if (region.decided.get(column) in _NO_NUMBER_USES or not _SOUGHT.fullmatch(bare)
                or sum(char.isdigit() for char in bare) < _SOUGHT_DIGITS
                or sum(char.isalnum() for char in bare) < _SOUGHT_CHARS
                or len({char for char in bare if char.isalnum()}) == 1
                or _WRITTEN_DATE.fullmatch(bare) or bare.isdigit() and _one_day(bare)
                or account_keys.masked(bare)):
            continue
        timed = len(bare) if len(bare) in _BARE_TIMES and bare.isdigit() else 0
        if timed:
            digits.setdefault(timed, set()).add(bare)
        found.append((timed, (index, *_place_key(str(text)))))
    times = {length for length, values in digits.items() if _bare_time(length, values)}
    return [item for timed, item in found if timed not in times], written


def value_places(region, column, *, asked=None, columns=None):
    """Where else in the table the column's numbers stand: in the same row, an earlier or a later row, another row
    of the same time, of each other column of `columns` (all by default), and in another row of the column itself.
    Values are compared as `compare_columns` compares them, rows as `_moments` places them. No value is shown."""
    column = _column(region, column)
    total = len(region.rows)
    sought, written = _sought(region, column)
    order = _moments(region, [index for index, _key, _splits in sought])
    moments = order.moments
    wanted = {key for _index, key, _splits in sought}

    def stand(cells):
        """{key: {splits: [first place, last place, rows, {place: rows}]}} of the wanted keys, and the rows they
        stand in. The rows by place are kept from the second row on."""
        places, rows = {}, {}
        for index, text in enumerate(cells):
            if text is None or len(text) < _SOUGHT_CHARS:
                continue
            if text.isascii() and text.isalnum():  # Its own key: nearly every cell, without reading it closely.
                key, splits = ("account", text), ()
                if key not in wanted:
                    continue
            else:
                key, splits = _place_key(text)
                if key not in wanted:
                    continue
            at, rows[index] = moments[index], (key, splits)
            span = places.setdefault(key, {}).get(splits)
            if span is None:
                places[key][splits] = [at, at, 1, None]
                continue
            if span[3] is None:
                span[3] = Counter((span[0],))
            span[2] += 1
            span[3][at] += 1
            if at is not None:
                span[0] = at if span[0] is None else min(span[0], at)
                span[1] = at if span[1] is None else max(span[1], at)
        return places, rows

    def found(places, key, splits, at, beside):
        """Whether the value stands in an earlier row, a later one, another of the same time, and one whose time
        or the row's own is not known. `beside` is 1 where the row itself is among them."""
        spans = [span for other, span in places.get(key, {}).items() if not splits or not other or splits == other]
        if at is None:
            return False, False, False, sum(span[2] for span in spans) > beside
        rows = lambda place: sum((span[0] == place) if span[3] is None else span[3][place] for span in spans)
        timed = [span for span in spans if span[0] is not None]
        return (any(span[0] < at for span in timed), any(span[1] > at for span in timed), rows(at) > beside,
                rows(None) > 0)

    own, _rows = stand(region.cells[column]) if wanted else ({}, {})
    elsewhere, repeated, twin, unknown = set(), 0, 0, 0
    for index, key, splits in sought:
        stands = found(own, key, splits, moments[index], 1)
        repeated, twin, unknown = repeated + stands[0], twin + stands[2], unknown + stands[3]
        if any(stands):
            elsewhere.add(index)
    others = [other for other in sorted(region.cells) if other != column]
    searched = [other for other in others if wanted and (columns is None or other in columns)
                and region.decided.get(other) not in _NO_NUMBER_USES]
    hits = []
    for other in searched:
        places, rows = stand(region.cells[other])
        same, counts, cells, values, example = 0, [0, 0, 0, 0], 0, set(), None
        for index, key, splits in sought if places else ():
            at = rows.get(index)
            beside = int(bool(at and at[0] == key and (not splits or not at[1] or splits == at[1])))
            stands = found(places, key, splits, moments[index], beside)
            if not beside and not any(stands):
                continue
            same += beside
            counts = [count + stand for count, stand in zip(counts, stands)]
            cells, example = cells + 1, index if example is None else example
            values.add(key)
            elsewhere.add(index)
        if cells:
            hits.append((cells, other, same, counts, len(values), example))
    hits.sort(key=lambda hit: (-hit[0], hit[1]))
    shapes = Counter(_shape(key[1]) for _index, key, _splits in sought)
    own_chance = _own_by_chance(sought, moments)
    chances = [_by_chance(shapes, region.cells[hit[1]]) for hit in hits[:MAX_ITEMS]]
    left, alone, skipped = written - len(sought), len(sought) - len(elsewhere), len(others) - len(searched)
    head = (f"{_name(region, column, asked)}共{total}行：有值{written}，空{total - written}。可比号码{len(sought)}格、"
            f"不同{len(wanted)}个" + (f"，另{left}格为短号、文字、日期、金额或掩码等，不比" if left else "")
            + ("。先后按行序" + order.note("时间先后不明") if order.newest is None else "。先后按各行时间" + order.note()))
    parts = [f"；{_name(region, other, asked)}同行{same}、较早行{earlier}、较晚行{later}"
             + (f"、{order.unit}别行{tied}" if tied else "") + (f"、时间不明{untimed}" if untimed else "")
             + f"（{values}个号码" + (f"，按位数偶然约{chance}" if chance else "") + "）"
             for (_cells, other, same, (earlier, later, tied, untimed), values, _example), chance in zip(hits, chances)]
    dropped_hits = len(hits) - len(parts)
    none = "" if hits or not wanted else "；可查的列都没有这些号码" if searched else "；没有可查的列"
    own_text = (f"；本列较早行已有{repeated}" + (f"、{order.unit}别行{twin}" if twin else "")
                + (f"、时间不明{unknown}" if unknown else "") + (f"（按位数偶然合计约{own_chance}）" if own_chance else "")
                + f"，本列别行和可查的列都没有{alone}" + (f"；另{skipped}列未查" if skipped else "")) if wanted else ""
    text, cut, shown = _fit(head, parts, lambda dropped: (
        f"；另{dropped + dropped_hits}列有相同值未列" if dropped + dropped_hits else "") + none + own_text + "。", SHORT)
    numbers = {"rows": total, "nonempty": written, "empty": total - written, "compared": len(sought),
               "distinct": len(wanted), "not_compared": left, "own_earlier": repeated, "own_tied": twin,
               "own_untimed": unknown, "own_by_chance": own_chance, "undated": order.undated,
               "nowhere_else": alone, "columns_hit": len(hits), "not_searched": skipped if wanted else len(others),
               "listed": shown}
    cited = [(region.member_path, region.header_row, column)]
    for number, (hit, chance) in enumerate(zip(hits[:shown], chances), 1):
        cells, other, same, (earlier, later, tied, untimed), values, example = hit
        numbers.update({f"hit{number}_column": other, f"hit{number}_cells": cells, f"hit{number}_same": same,
                        f"hit{number}_earlier": earlier, f"hit{number}_later": later, f"hit{number}_tied": tied,
                        f"hit{number}_untimed": untimed, f"hit{number}_values": values,
                        f"hit{number}_by_chance": chance})
        cited += [(region.member_path, region.header_row, other), (region.member_path, region.rows[example], column)]
    return Finding(text, numbers, tuple(dict.fromkeys(cited)), cut or dropped_hits > 0)


def number_run(region, column, *, asked=None, columns=None):
    """How the column's numbers run from row to row, oldest first as `_moments` places the rows: rising, by exactly
    one, equal, falling; repeated next to each other or apart; and whether they rise by one within the rows that
    share a value of another column of `columns`. A step between rows of one time has no direction: it is counted
    apart, as the file writes the two rows. Whole numbers are compared, whatever their length. No value is shown."""
    column = _column(region, column)
    total, found, written = len(region.rows), [], 0
    for index, text in enumerate(region.cells[column]):
        if _blank(text):
            continue
        written += 1
        bare = unicodedata.normalize("NFKC", str(text)).strip()
        if len(bare) <= _RUN_DIGITS and _DIGITS.fullmatch(bare):
            found.append((index, int(bare)))
    places = _moments(region, [index for index, _value in found])
    moments, newest, digits = places.moments, places.newest, len(found)
    run = [(moments[index], index, value) for index, value in found if moments[index] is not None]
    untimed = digits - len(run)
    # Rows of one time stay next to each other as the file has them, read the way the table is sorted.
    run.sort(key=lambda item: (item[0], -item[1] if newest else item[1]))
    greater = one = equal = smaller = less = apart = tied = 0
    beside = Counter()  # The differences of the steps within one time, in the order of the file.
    seen, before = set(), None
    for moment, _index, value in run:
        if before is not None:
            step = value - before[1]
            if before[0] == moment:
                tied += 1
                beside[max(-2, min(2, -step if newest else step))] += 1
            else:
                greater += step > 0
                one += step == 1
                equal += step == 0
                smaller += step < 0
                less += step == -1
        apart += value in seen and value != before[1]
        seen.add(value)
        before = moment, value
    steps = greater + equal + smaller
    others = [other for other in sorted(region.cells) if other != column]
    usable, groups = 0, []
    for other in others if run else ():
        if columns is not None and other not in columns or region.decided.get(other) in _MONEY_USES:
            continue
        cells, last, inside, rising, within, up, down = region.cells[other], {}, 0, 0, 0, 0, 0
        for moment, index, value in run:
            if _blank(cells[index]):
                continue
            key = cells[index].strip()
            if key in last:
                step = value - last[key][1]
                if last[key][0] == moment:
                    within += 1
                    up += step == (-1 if newest else 1)
                    down += step == (1 if newest else -1)
                else:
                    inside += 1
                    rising += step == 1
            elif (_GROUP_STEPS + 1) * (len(last) + 1) > len(run):
                break  # Too many different values for `_GROUP_STEPS` steps to a group.
            last[key] = moment, value
        else:
            covered, explained = inside + within, rising + max(up, down)
            if len(last) < 2 or covered < _GROUP_STEPS * len(last) or 2 * covered < steps + tied:
                continue
            usable += 1
            # Only where the groups run closer than the whole table does.
            if explained * (steps + tied) > (one + max(beside[1], beside[-1])) * covered:
                groups.append((explained, covered, other, len(last), inside, rising, within, up, down))
    groups.sort(key=lambda group: (-group[0], group[1], group[2]))
    skipped = len(others) - usable
    order = ("按行序" + places.note("时间先后不明") if newest is None
             else "按时间由旧到新" + places.note("本表由新到旧，已倒读" if newest else ""))
    head = (f"{_name(region, column, asked)}共{total}行：纯数字{digits}，其他{written - digits}，空{total - written}。{order}"
            f"相邻{steps}步：变大{greater}（恰大1的{one}），相同{equal}，变小{smaller}" + (f"（恰小1的{less}）" if less else "")
            + (f"；{places.unit}内另{tied}步按行序：变大{beside[1] + beside[2]}（恰大1的{beside[1]}），相同{beside[0]}，"
               f"变小{beside[-1] + beside[-2]}（恰小1的{beside[-1]}）" if tied else "")
            + (f"；{untimed}格时间不明未计" if untimed else "") + f"；隔开再现{apart}")
    parts = [f"；按{_name(region, other, asked)}分{count}组，组内{inside}步恰大1的{rising}"
             + (f"，{places.unit}内{within}步恰大1的{up}、恰小1的{down}" if within else "")
             for _explained, _covered, other, count, inside, rising, within, up, down in groups[:_RUN_GROUPS]]
    none = "" if groups or not steps + tied else "；按可查的列分组都不更连续" if usable else "；没有可用来分组的列"
    tail = f"；另{skipped}列未用来分组" if skipped and steps + tied else ""
    text, cut, shown = _fit(head, parts, lambda dropped: (f"；另{dropped}种分组未列" if dropped else "")
                            + none + tail + "。", SHORT)
    numbers = {"rows": total, "nonempty": written, "digits_only": digits, "steps": steps, "greater": greater,
               "by_one": one, "equal": equal, "smaller": smaller, "down_by_one": less, "apart": apart,
               "tied_steps": tied, "tied_by_one": beside[1], "tied_down_by_one": beside[-1], "untimed": untimed, "undated": places.undated,
               "not_grouped": skipped}
    if newest is not None:
        numbers["newest_first"] = int(newest)
    cited = [(region.member_path, region.header_row, column)]
    for number, (_explained, _covered, other, count, inside, rising, within, up, down) in enumerate(groups[:shown], 1):
        numbers.update({f"group{number}_column": other, f"group{number}_groups": count, f"group{number}_steps": inside,
                        f"group{number}_by_one": rising, f"group{number}_tied": within,
                        f"group{number}_tied_by_one": up, f"group{number}_tied_down_by_one": down})
        cited.append((region.member_path, region.header_row, other))
    return Finding(text, numbers, tuple(cited), cut)


_OPEN, _CLOSE = "（(", "）)"


def _trim(text):
    """A statement value without the separators after it; a bracket at its end goes only when unpaired."""
    text = text.strip()
    while text:
        last = text[-1]
        if last in _CLOSE and _opened(text[:-1]):
            break
        if last not in _SEPARATORS and not last.isspace():
            break
        text = text[:-1].rstrip()
    return text


def _opened(text):
    """Whether a bracket opened in `text` is still open at its end."""
    depth = 0
    for mark in text:
        if mark in _OPEN:
            depth += 1
        elif mark in _CLOSE and depth:
            depth -= 1
    return depth > 0


def _taken(value):
    """A following cell's text as a value, or None when it is no value of its own (a label, a statement, bare marks)."""
    value = _trim(value)
    if (not value or value in _DECLARED or value[-1] in ":："
            or any(_LETTER.search(label[1]) for label in _LABEL.finditer(value))):
        return None
    return value


def _statements(region):
    """Each statement written outside the table: (place, row, label cell, value cell or None, label, value, shown).

    A cell may hold several 标签：值; a value runs to the next label or the
    cell's end. A label with no value in its cell (标签：), or a cell that is
    exactly a declaration word (户名, 账号 ...), takes the next written cell of
    its row as its value, shown as the two cells.
    """
    found = []
    for row, cells, *place in sorted(region.outside, key=lambda item: item[0]):
        place = place[0] if place else NEAR
        columns = sorted(column for column in cells if not _blank(cells[column]))
        for index, column in enumerate(columns):
            text = str(cells[column]).strip()
            labels = [match for match in _LABEL.finditer(text) if _LETTER.search(match[1])]
            following = columns[index + 1] if index + 1 < len(columns) else None
            if not labels and text in _DECLARED and following is not None:
                value = _taken(str(cells[following]))
                if value is None:
                    continue
                found.append((place, row, column, following, text, value, f"「{text}」「{value}」"))
                continue
            for number, match in enumerate(labels):
                end = labels[number + 1].start() if number + 1 < len(labels) else len(text)
                raw = text[match.end():end].strip()
                value = _trim(raw)
                if value:
                    found.append((place, row, column, None, match[1], value,
                                  f"「{_trim(text[match.start():end])}」"))
                elif not raw and following is not None and number + 1 == len(labels):
                    value = _taken(str(cells[following]))
                    if value is None:
                        continue
                    found.append((place, row, column, following, match[1], value, f"「{match[0]}」「{value}」"))
    return found


def declarations(region):
    """What the rows outside the table declare, and every column that repeats each declared value row by row."""
    found = _statements(region)
    # Holder, account and currency first; then by place: just above the
    # table, after it, the sheet's head, inside it; each in sheet order.
    found.sort(key=lambda item: (not any(word in item[4] for word in _DECLARED), item[0], item[1], item[2]))
    numbers = {"declared": len(found), "rows": len(region.rows)}
    if not found:
        return Finding("表外没有读出户名、账号、币种等声明。", numbers, (), False)
    wanted = {}
    for index, item in enumerate(found):
        wanted.setdefault(_key(item[5]), []).append(index)
    equal = [Counter() for _ in found]
    for column, texts in region.cells.items():
        for text, count in Counter(text for text in texts if not _blank(text)).items():
            for index in wanted.get(_key(text), ()):
                if _same(found[index][5], text):
                    equal[index][column] += count
    parts, cited = [], []
    for index, (place, row, label_cell, value_cell, _label, _value, shown) in enumerate(found):
        columns = sorted(equal[index], key=lambda column: (-equal[index][column], column))
        listed = "、".join(f"列{column}相等{equal[index][column]}/{len(region.rows)}" for column in columns[:3])
        if len(columns) > 3:
            listed += f"，另{len(columns) - 3}列也有相等"
        if len(shown) > _STATED_CHARS:
            shown = shown[:_STATED_CHARS] + f"…共{len(shown)}字"
        parts.append(f"{'；' if index else ''}第{row}行{_PLACE_MARK.get(place, '')}{shown}"
                     f"（{listed or '无列相等'}）")
        cited.append(((region.member_path, row, label_cell),)
                     + (((region.member_path, row, value_cell),) if value_cell is not None else ()))
    text, cut, shown_items = _fit(f"表外声明{len(found)}条：", parts,
                                  lambda dropped: "。" + (f"（另{dropped}条未列）" if dropped else ""), SHORT)
    for index in range(shown_items):
        numbers[f"item{index + 1}_equal"] = ",".join(f"{column}:{equal[index][column]}"
                                                     for column in sorted(equal[index]))
    return Finding(text, numbers, tuple(cell for cells in cited[:shown_items] for cell in cells), cut)


# The columns the chain reads: amounts, balance, own account and currency.
_CHAIN_FIELDS = frozenset({"amount", "income_amt", "expense_amt", "balance", "self_account", "self_card", "currency"})
_CHAIN_NOTES = {"no_balance_column": "本表区没有规则认定的余额列",
                "no_own_account": "规则读不出各行的本方账号，余额链无法分账户",
                "balance_not_post_book": "余额列不是交易后余额（如可用余额），不入余额链",
                "several_balance_columns": "本表区有多个余额列"}


def direction_balance(region, column, *, asked=None):
    """For each value of a candidate direction column, how many rows the balance chain proves up, down or flat.
    The values are shown as `_seen` shows them to a question about column `asked`.

    The steps are the shared balance chain's (balance_chain.analyse over each
    own-account and currency stream, every row offered both ways), so a ledger
    in mixed order, a break or a clock running backwards leaves rows unproven.
    A step against a direction the rules read as written is counted apart
    ("反"), never as proven, and so are the other steps of a date-ordered
    segment it falls in. Known edge (D4): on a ledger with dates only, a
    day's rows may close either way and the chain takes the balance as the
    one after each row, as the rules do; the text then says 未按时刻定序 (or
    how many proven rows are not ordered by the clock), and a caller adopting
    a direction must check `numbers["timed"]` against `numbers["proven"]`.
    """
    column = _column(region, column)
    if region.steps is None:
        note = _CHAIN_NOTES.get(region.chain, "余额不能按余额链读")
        return Finding(f"{note}，无法按余额计数。", {"rows": len(region.rows), "proven": 0, "chain": region.chain},
                       ((region.member_path, region.header_row, column),), False)
    table, first = {}, {}
    for row, text in zip(region.rows, region.cells[column]):
        value = "" if _blank(text) else text.strip()
        table.setdefault(value, Counter())[region.steps.get(row)] += 1
        first.setdefault(value, row)
    values = sorted(table, key=lambda value: (-sum(table[value].values()), first[value]))
    proven = sum(1 for row in region.rows if region.steps.get(row) not in (None, CONFLICT))
    against = sum(1 for row in region.rows if region.steps.get(row) == CONFLICT)
    head = (f"{_name(region, column, asked)}按余额链（已证{proven}/{len(region.rows)}行，{region.segments}段"
            + ("" if proven == region.timed else "，未按时刻定序" if not region.timed
               else f"，其中{proven - region.timed}行未按时刻定序")
            + (f"；另{against}行余额与规则已定方向相反或为余额断点，不计" if against else "")
            + (f"；另{region.doubted}行与之同段、未按时刻定序，不计" if region.doubted else "") + "）：")
    parts = [f"{'；' if index else ''}{'空' if value == '' else _seen(region, column, value, asked)} "
             + " ".join(f"{_SHOWN_STEP[step]}{table[value][step]}" for step in _STEPS
                        if step != CONFLICT or table[value][step])
             for index, value in enumerate(values)]
    text, cut, shown = _fit(head, parts, lambda dropped: "。" + (f"（另{dropped}个取值未列）" if dropped else ""), SHORT)
    numbers = {"rows": len(region.rows), "proven": proven, "conflict": against, "segments": region.segments,
               "timed": region.timed, "doubted": region.doubted,
               "values": len(values)}
    for index, value in enumerate(values[:shown], 1):
        numbers.update({f"value{index}_{step or 'unproven'}": table[value][step] for step in _STEPS})
    rest = values[shown:]
    numbers.update({f"rest_{step or 'unproven'}": sum(table[value][step] for value in rest) for step in _STEPS})
    basis = sorted(other for other, field in region.decided.items() if field in _CHAIN_FIELDS and other != column)
    cited = tuple((region.member_path, region.header_row, item) for item in (column, *basis)) + tuple(
        (region.member_path, first[value], column) for value in values[:shown])
    result = (_ColumnValues if any(0 < len(value) <= _VALUE_CHARS and _told(region, column, value, asked)
                                   for value in values[:shown]) else Finding)
    return result(text, numbers, cited, cut)


def chain_steps(entries):
    """({row: "up" | "down" | "flat"}, closed segments) the balance chain proves; pure.

    `entries` are `(row, stream key, balance_chain.Entry)` of one member in
    physical order, each row offered both ways (`(+a, -a)`); a None key breaks
    every stream there.
    """
    steps, joined = _chain(entries)
    return steps, len(set(joined.values()))


def _chain(entries):
    """The proven steps and, per proven row, its segment (unique across streams)."""
    steps, joined = {}, {}
    for number, stream in enumerate(balance_chain.streams(
            [(key, row, entry) for row, key, entry in entries]).values()):
        chain = balance_chain.analyse(entry for _row, entry in stream)
        for (row, _entry), movement, segment in zip(stream, chain.movement, chain.segment):
            if movement is not None:
                steps[row] = _STEP[(movement > 0) - (movement < 0)]
                if segment is not None:
                    joined[row] = (number, segment)
    return steps, joined


def settle(entries, written, breaks):
    """(steps, segments, timed_rows, doubted) of a region once the rules' directions are weighed; pure.

    A step against a direction the rules have settled, or on a row they record
    as a chain breakpoint, is CONFLICT. A segment is ordered by the clock only
    when its proven rows read at least two distinct times of day; any other
    segment (dates only, or a single time of day on its proven rows) has taken one
    reading of its order, and once one of its steps is CONFLICT that reading is
    doubtful, so none of its steps stands as proven (`doubted` counts them). A
    clock-ordered segment keeps its other steps: one wrong flag there blames
    only its own row. Keep the physical rows of the proven clock-ordered steps.
    """
    steps, joined = _chain(entries)
    steps = {row: CONFLICT if row in breaks or written.get(row, step) != step else step
             for row, step in steps.items()}
    clocks = {row: entry.clock[:2] for row, _key, entry in entries if entry.clock is not None and not entry.clock[2]}
    times = {}
    for row, step in steps.items():
        if step != CONFLICT and row in clocks and row in joined:
            times.setdefault(joined[row], set()).add(clocks[row])
    ordered = {segment for segment, seen in times.items() if len(seen) >= 2}
    against = {joined[row] for row, step in steps.items() if step == CONFLICT and row in joined}
    doubted = [row for row, step in steps.items() if step != CONFLICT and joined.get(row) in against - ordered]
    for row in doubted:
        del steps[row]
    timed = frozenset(row for row, step in steps.items() if step != CONFLICT and joined.get(row) in ordered)
    return steps, len(set(joined.values())), timed, len(doubted)


class ArgumentError(ValueError):
    """A tool call whose target cannot be read; the message says what to send instead, in one line."""


_READ_ERRORS = (OSError, ValueError, csv.Error, zipfile.BadZipFile, ParseError, zlib.error)
_BOUND = ("case_id", "import_id", "preview_revision", "source_sha256", "member_path", "header_row",
          "region_last_row")
# One investigation reads one region at a time.
_CACHE, _CACHE_SIZE, _CACHE_LOCK = OrderedDict(), 1, threading.Lock()


def _written(plan, member_path, header_row, last):
    """Settled directions, chain breakpoints and all accepted rows, including self-transfers."""
    from ... import table_import, time_precision, transaction_time

    results = {result["_source_row"]: result for result in plan["rows"]}
    written, breaks, accepted, postings = {}, set(), set(), {}
    objections = set()
    for record in plan["records"]:
        if record["member_path"] != member_path or not header_row < record["source_row"] <= last:
            continue
        if table_amount_sign.BREAKPOINT in (record.get("details") or {}):
            breaks.add(record["source_row"])
        if record["disposition"] == "unresolved":
            # Read only the question the pinned parser has just rebuilt
            # from this member. A later remark is not a direction veto.
            raw = (record.get("details") or {}).get(table_amount_sign.QUESTION)
            if raw and table_amount_sign.valid_question(raw):
                question = json.loads(raw)
                if question.get("field") == "direction" and question.get("reason") == table_amount_sign.BOOK_REASON:
                    objections.add(record["source_row"])
        result = results.get(record["record_no"]) if record["disposition"] == "accepted" else None
        if record["disposition"] == "accepted":
            accepted.add(record["source_row"])
        sign = table_import._ledger_sign(result) if result is not None else 0
        if sign:
            written[record["source_row"]] = "up" if sign > 0 else "down"
            # An unscaled input cell, an unqualified midnight and a provisional
            # reading must never supply second-book proof. Keep the very same
            # money, time and ownership that the receipt would book.
            details = record.get("details") or {}
            if (not result.get("currency") or not result.get("trade_no") or not result.get("self_account")
                    or not isinstance(result.get("amount"), Decimal) or result["amount"] <= 0
                    or not table_import.table_question_scope.DETAILS.isdisjoint(details)
                    or any(key.endswith(("_question", "_asked_by")) for key in details)):
                continue
            clock = {"time_evidence": details.get("source_time_evidence"),
                     "time_evidence_limited": details.get("source_time_evidence_limited")}
            stamp = transaction_time.parsed(result.get("trade_time"))
            if time_precision.of(stamp, clock)[0] == "time":
                postings[record["source_row"]] = Posting(
                    result["trade_no"], result["amount"] if sign > 0 else result["amount"].copy_negate(),
                    result["currency"], stamp, transaction_time.parsed(result.get("trade_time_utc")),
                    time_precision.writes_seconds(clock, stamp=stamp), result["self_account"])
    return written, breaks, frozenset(accepted), postings, frozenset(objections)


def _entries(plan, member_path, header_row, last):
    """The chain entries of the region's rows as the rules' chain reads them, each offered both ways.

    The rows and streams are the rules' (table_import._chain_amounts): an
    accepted, unresolved or non-monetary row in its own account and currency
    stream, a pending row by the facts it shows, a reversal or liability row as
    a break of its own stream only; other rows are not in the chain.
    """
    results = {result["_source_row"]: result for result in plan["rows"]}
    entries = []
    for record in plan["records"]:
        if record["member_path"] != member_path or not header_row < record["source_row"] <= last:
            continue
        details = record.get("details") or {}
        reversal = (balance_chain.reversal_break(details)
                    or details.get(balance_chain.BOOK_KIND_FIELD) == balance_chain.LIABILITY_BOOK)
        if record["disposition"] not in _CHAIN_DISPOSITIONS and not reversal:
            continue
        result = results.get(record["record_no"]) if record["disposition"] == "accepted" else None
        if result is not None and result.get("self_account") and result.get("currency"):
            amount = abs(result["amount"])
            stamp = result.get("trade_time_utc") or result["trade_time"]
            key = (balance_chain.account_key(result["self_account"]), result["currency"])
            entry = balance_chain.Entry(result.get("balance"), (amount, -amount) if amount else (amount,),
                                        balance_chain.clock(stamp, result.get("trade_time_utc") is not None))
        else:
            key, entry = balance_chain.pending_entry(details.get(balance_chain.PENDING_FIELD), record["disposition"])
            # The rules only compare a pending row; read as evidence it keeps
            # its written time, so a balance is never read against the clock,
            # and a row whose time cannot be read for sure only breaks its stream.
            clock = _pending_clock(details)
            entry = (balance_chain.Entry(entry.balance, entry.movements, clock) if clock is not None
                     else balance_chain.Entry(None, ()))
        if reversal:
            entry = balance_chain.Entry(None, ())
        entries.append((record["source_row"], key, entry))
    return entries


def _pending_clock(details):
    """The clock of a pending row from its recorded transaction time, or None when it cannot be read for sure.

    One date-time value, or a date-only value beside a clock value, as the
    rules write them; an explicit offset is read as its UTC instant without
    zone, as the rules store it. Anything else (a day-first date, a format the
    column declares) is not guessed: the caller then keeps the row out of any
    proof, since a balance read against its clock would prove the wrong way.
    """
    from ... import table_financial, table_import

    try:
        evidence = json.loads(details.get("source_time_evidence") or "{}")
    except ValueError:
        return None
    values = [value for value in evidence.get("values") or () if value.get("role") in ("transaction", "unspecified")]
    if len(values) == 1 and values[0].get("utc"):
        try:
            instant = datetime.fromisoformat(values[0]["utc"].replace("Z", "+00:00"))
        except ValueError:
            return None
        return balance_chain.clock(instant.replace(tzinfo=None), True)
    # Only a wall clock the source wrote as such; an unknown or invalid offset is not read as local time.
    if any(value.get("basis", "source_wall_clock") != "source_wall_clock" for value in values):
        return None
    raws = [str(value.get("wall_clock") or "").strip() for value in values]
    if len(raws) == 1:
        stamp = table_import._time(raws[0])
        return balance_chain.clock(stamp) if isinstance(stamp, datetime) else None
    if len(raws) == 2:
        for date_text, clock_text in (raws, raws[::-1]):
            day, moment = table_import._time(date_text), table_financial.clock(clock_text)
            # As the rules read a date beside a clock: a date only takes the
            # clock; a date-time stands only where it agrees with the clock.
            if isinstance(day, datetime) and moment is not None and (
                    table_import._date_only(date_text) or day.time() == moment):
                return balance_chain.clock(datetime.combine(day.date(), moment))
    return None


def _load(session, member_path, header_row, last):
    """Read one region of the session's preview: its plan, original cells and chain."""
    from ... import import_originals
    from .. import import_column_values, imports

    request = json.loads(session["request_json"] or "{}")
    profile = imports._table_profile(session)
    parsed = import_column_values._plan(session, request, profile)
    try:
        plan = parsed[0].attrs.get("table_plan")
        if plan is None:
            raise Unavailable("region_not_in_preview")
        reading = plan.get(structure.PLAN_FLAG, False)
        document = next((item for item in plan["documents"] if item["member_path"] == member_path
                         and header_row in (item.get("header_rows") or ())), None)
        member = next((item for item in plan["members"] if item["member_path"] == member_path), None)
        if document is None or member is None:
            raise Unavailable("region_not_in_preview")
        if last != min((row - 1 for row in document["header_rows"] if row > header_row),
                       default=document["source_rows"]):
            raise Unavailable("stale")
        if member["encoding"] not in {"xlsx", "xls", *import_originals.CSV_ENCODINGS}:
            raise Unavailable("source_unreadable")
        decided = {}
        for proof in plan.get("mapping_evidence", ()):
            if proof.get("member_path") == member_path and proof.get("header_row") == header_row:
                decided.setdefault(int(proof["column_index"]), proof["field"])
        ledger = {record["source_row"] for record in plan["records"]
                  if record["member_path"] == member_path and header_row < record["source_row"] <= last
                  and record.get("reason_code") not in _NOT_LEDGER}
        headings_read = {record["source_row"] for record in plan["records"]
                         if record["member_path"] == member_path and record.get("reason_code") in _HEADING_ROWS}
        # Just above this region: from after the previous page's last row read
        # as a transaction with its time (or its heading row), whatever the
        # rules made of the rows between; the sheet's head stands apart for a
        # later page.
        first_heading = min(document["header_rows"])
        earlier = [row for row in document["header_rows"] if row < header_row]
        counted = [record["source_row"] for record in plan["records"]
                   if record["member_path"] == member_path and earlier and max(earlier) < record["source_row"] < header_row
                   and (record["disposition"] == "accepted" or record["disposition"] in _CHAIN_DISPOSITIONS
                        and record.get("reason_code") not in _TIME_FAILED)]
        near = 1 if not earlier else max(counted, default=max(earlier)) + 1
        spans = [(near, header_row - 1, NEAR), (header_row, last, FOOTER)]
        if earlier:
            spans.insert(0, (1, first_heading - 1, SHEET_HEAD))
        read, place, numeric, cells_read = {}, {}, Counter(), 0
        with imports._source(session, snapshot=True) as source:
            for first, end, where in spans:
                if first > end:
                    continue
                for row, cells in import_originals.iter_region_rows(source, session["suffix"], member, document,
                                                                    profile, first, end):
                    cells_read += len(cells)
                    if cells_read > MAX_CELLS:
                        raise Unavailable("outside_limits")
                    read[row] = {column: None if text is None else str(text) for column, (_kind, text) in cells.items()}
                    place[row] = where
                    if row in ledger:
                        numeric.update(column for column, (kind, _text) in cells.items() if kind == "number")
        headings = read.pop(header_row, {})
        balances = [column for column, field in decided.items() if field == "balance"]
        chain = (None if len(balances) == 1 and balance_chain.eligible_heading(headings.get(balances[0]) or "")
                 else "no_balance_column" if not balances else "several_balance_columns" if len(balances) > 1
                 else "balance_not_post_book")
        steps, segments, timed, doubted = None, 0, frozenset(), 0
        written, breaks, accepted, postings, objections = _written(plan, member_path, header_row, last)
        if chain is None:
            entries = _entries(plan, member_path, header_row, last)
            if any(key is not None for _row, key, _entry in entries):
                steps, segments, timed, doubted = settle(entries, written, breaks)
            else:
                chain = "no_own_account"
    finally:
        imports._close_staging(parsed)
    rows = [(row, read.get(row, {})) for row in sorted(ledger)]
    # A non-ledger row inside the table is no footer; only one after its last ledger row is.
    end = max(ledger, default=header_row)
    outside = tuple((row, cells, WITHIN if place[row] == FOOTER and row < end else place[row])
                    for row, cells in sorted(read.items()) if row not in ledger and row not in headings_read)
    return region(member_path, header_row, headings, rows, outside=outside, decided=decided,
                  numeric=dict(numeric), steps=steps, chain=chain, segments=segments, timed_rows=timed,
                  written=written, accepted_rows=accepted, doubted=doubted, postings=postings,
                  balance_objections=objections, structure_reading=reading)


def _read(binding, *, allow_committed=False, explain_source=False):
    """The region a binding names, read whole from the retained original of the bound preview.

    The preview revision is checked before and after the read and on every
    cached answer; the source digest and the region's last row must match.
    Unavailable when the preview moved on, the region is not the preview's or
    the original cannot be read back as registered.
    """
    from ... import import_originals
    from ..cases import ServiceError
    from .. import import_ready_evidence, imports

    if not isinstance(binding, Mapping) or not set(_BOUND) <= binding.keys() or not all(
            type(binding[name]) is (int if name in ("case_id", "header_row", "region_last_row") else str)
            for name in _BOUND):
        raise ValueError("an import evidence binding names case, import, preview revision, source and region")
    key = tuple(binding[name] for name in _BOUND)
    case_id, import_id, revision, digest, member_path, header_row, last = key

    def unavailable(error, reason):
        # The field history consumer must distinguish an observed file
        # conflict from a stale choice, even on the final cache-hit check.
        if explain_source and isinstance(error, ServiceError) and error.code in (
                "source_missing", "source_changed", "source_unreadable", "reread_source_changed"):
            raise error
        raise Unavailable(reason) from None

    def current():
        try:
            session = imports._session(case_id, import_id)
            if allow_committed and session["stage"] != "ready":
                # Only the program's late check or an in-flight question bound
                # by import_queue may read beyond ready. No caller-supplied flag.
                from . import import_queue
                if import_queue._bound_revision(session, explain=explain_source) != revision:
                    raise Unavailable("stale")
            else:
                import_ready_evidence.require_revision(session, revision)
        except ServiceError as error:
            unavailable(error, "stale")
        if session["sha256"] != digest:
            raise Unavailable("stale")
        return session

    session = current()
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
    missing = cached is None
    if missing:
        try:
            cached = _load(session, member_path, header_row, last)
        except Unavailable:
            raise
        except (*_READ_ERRORS, ServiceError) as error:
            unavailable(error, "source_unreadable")
    # Verify the retained bytes even on a hit. The preview can be replaced
    # while the file is being read, so check the revision again afterwards.
    try:
        imports._source(session)
    except ServiceError as error:
        unavailable(error, "stale")
    current()
    if missing:
        with _CACHE_LOCK:
            _CACHE[key] = cached
            while len(_CACHE) > _CACHE_SIZE:
                _CACHE.popitem(last=False)
    return cached


# Each tool's target, in the fewest plain keys: what the review steps send and
# what the MCP tool takes. A binding may name the question's candidate columns
# ("columns"); a target is closed to them.
_TARGETS = {
    "column_profile": ("column",),
    "compare_columns": ("column", "other"),
    "declarations": (),
    "direction_balance": ("column",),
    "value_places": ("column",),
    "number_run": ("column",),
}
DESCRIPTIONS = {
    "column_profile": "看一列的整列情况：非空数、纯数字数、位数分布、不同值个数、最常见的值、卡号校验位合格数。",
    "compare_columns": "逐行对照两列：相同、只是写法不同、不同、只有一边有值的行数，以及第一处不同的行号。",
    "declarations": "看表头上方和表尾写的“户名：…”“账号：…”“币种：…”等声明，以及哪些列逐行等于声明的值。",
    "direction_balance": "看一列的每个取值下，余额链证明余额是增、是减还是不变各几行。",
    "value_places": "看一列的号码还出现在本表哪些列的同行、较早行或较晚行，可对照引用前面流水的号码和本行自己的编号。只数相同，不说明原因。",
    "number_run": "看一列纯数字逐行是变大、恰大1、相同还是变小，以及按柜员、日期等列分组后是否连号。连号只说明编号方式，不说明用途。",
}


def schema(name, columns):
    """The tool's input JSON schema with each column key closed to the candidate `columns`, or None when unusable."""
    columns = sorted(set(columns))
    keys = _TARGETS[name]
    if len(columns) < len(keys):
        return None
    return {"type": "object", "properties": {key: {"type": "integer", "enum": columns} for key in keys},
            "required": list(keys), "additionalProperties": False}


def check(name, target, columns):
    """The target as the tool takes it, or ArgumentError naming the fix in one line."""
    if name not in _TARGETS:
        raise ArgumentError(f"没有这个工具，可用：{'、'.join(_TARGETS)}。")
    keys, columns = _TARGETS[name], sorted(set(columns))
    if len(columns) < len(keys):
        raise ArgumentError(f"本题可查的列不足{len(keys)}列，不能用 {name}。")
    allowed = "、".join(map(str, columns[:20])) + ("等" if len(columns) > 20 else "")
    example = json.dumps(dict(zip(keys, columns)))
    if not isinstance(target, Mapping) or set(target) != set(keys):
        wanted = "不带参数，传 {}" if not keys else f"参数只要 {'、'.join(keys)}，例：{example}"
        raise ArgumentError(f"{name} {wanted}。")
    taken = {}
    for key in keys:
        value = target[key]
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value.strip()):
            value = int(value.strip())
        if type(value) is not int or value not in columns:
            raise ArgumentError(f"{key} 须是本题可查的列号之一：{allowed}。例：{example}")
        taken[key] = value
    if len(keys) == 2 and taken[keys[0]] == taken[keys[1]]:
        raise ArgumentError(f"column 与 other 须是两个不同的列号，可选：{allowed}。")
    return taken


def column_spec(column, shown, options, contenders, abstain):
    """What the final answer of a column question may name (`investigate.VerdictSpec`): the shown columns ("C3").
    Every use stands on the asked column; `contenders` maps every option of the question to the other columns that
    could hold the same use, its competition ("column:5"). The abstention excludes nothing. The caller injects the
    column procedure itself (`import_queue`), so none is named here."""
    from .investigate import VerdictSpec

    shown = sorted(set(shown))
    if column not in shown or any(other == column or other not in shown
                                  for others in contenders.values() for other in others):
        raise ValueError("a column answer names columns the question shows")
    if set(contenders) != set(options) or abstain not in contenders:
        raise ValueError("every option of a column question states its competition")
    against = {option: tuple(f"column:{other}" for other in sorted(set(others)))
               for option, others in contenders.items()}
    if against.get(abstain):
        raise ValueError("an abstention stands against no column")
    rivals = sorted({rival for others in against.values() for rival in others}, key=lambda rival: int(rival[7:]))
    asked = (f"C{column}",)
    return VerdictSpec(tuple(f"C{number}" for number in shown), tuple(rivals),
                       {option: asked for option in contenders if option != abstain}, abstain=asked,
                       against={**against, abstain: ()})


_ACROSS = {"value_places": value_places, "number_run": number_run}


def _run(name, *, read_region=None, asked=None):
    """The tool `name` over a bound region. A question lends it with `asked`, the column it is about: cell
    text of any other column is then shown only where it cannot carry words (`_seen`)."""
    def run(binding, target):
        candidates = binding.get("columns") if isinstance(binding, Mapping) else None
        if candidates is not None:
            target = check(name, target, candidates)
        bound = (read_region or _read)(binding)
        target = check(name, target, bound.headings)
        if name == "column_profile":
            return column_profile(bound, target["column"], asked=asked)
        if name == "compare_columns":
            return compare_columns(bound, target["column"], target["other"], asked=asked)
        if name == "declarations":
            return declarations(bound)
        if name in _ACROSS:
            # Only the columns this question may read are looked in and named.
            return _ACROSS[name](bound, target["column"], asked=asked, columns=candidates)
        return direction_balance(bound, target["column"], asked=asked)
    return run


def _target_schema(name):
    """The target's JSON schema before a question's candidates are known; `schema` closes the columns per question."""
    keys = _TARGETS[name]
    return {"type": "object", "properties": {key: {"type": "integer", "minimum": 1} for key in keys},
            "required": list(keys), "additionalProperties": False}


TOOLS = {name: Tool(SHORT, _run(name), DESCRIPTIONS[name], _target_schema(name)) for name in _TARGETS}


# --- the region's granted columns as one read-only table ----------------------------------------------------

# The tool the other domains' reviews query the case with, here over this region alone: the preview's rows are
# not in the case yet, so there is no case table to read.
QUERY_TOOL = "case_db_query"
ROWS_TABLE = "import_rows"
QUERY_ROWS, QUERY_CHARS = 50, 1500
# The most memory the table and a query on it may take beside the models.
_ROWS_MEMORY = 512 * 1024 ** 2
_ROWS_BATCH = 8192
# Different texts of one column whose shown form is remembered while its table is built.
_SHOWN_CACHE = 200_000
_QUERY_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["sql"],
                 "properties": {"sql": {"type": "string", "minLength": 1, "maxLength": 2000}}}


class RegionRows:
    """The columns one investigation was granted, of its region's ledger rows, as a table a SELECT can read.

    Built on the first query from the same region every other tool reads (the grant and the preview revision are
    checked by `read_region` on every call), in a database of its own in memory: no file, nothing of the case,
    no other region and no column outside the grant. It is locked like a case snapshot (one thread, a memory
    limit, no access outside it, settings frozen) and read through the case tools' own statement check, which
    admits one SELECT over this one table. A result only locates: it cites no cell, and an answer still stands
    on the column tools. `close` ends it with the investigation.
    """

    def __init__(self, columns, *, withheld=lambda heading: False, asked=None):
        self.columns = tuple(sorted({int(column) for column in columns}))
        # The column the question is about. Its cells are the text the question needs; a cell of another
        # column goes into the table only as a question is shown it (`shown_text`): a remark is one marker.
        self.asked = asked
        # A heading the caller never lends, read again from the region itself when the table is built (the
        # column tools check the same at each read): a column that is the holder's identity stays out even if
        # the grant named its number.
        self._withheld = withheld
        self._lock = threading.Lock()
        self._built = None  # (the region it was built from, its snapshot)
        self._closed = False
        self._shown = {}  # column: {cell text: its shown form}, while the table is built

    def brief(self):
        """What the task says of the table, so that the first query need not ask for it."""
        listed = "、".join(f"c{column}" for column in self.columns)
        return (f"本表区的流水行可用 {QUERY_TOOL} 查：表 {ROWS_TABLE}，每行流水一行，src_row 是原件物理行号，"
                f"{listed} 是同号列读入的文字（都是文字，比较数值先 try_cast）。"
                + (f"待判列以外与本题无关的文字格记作{shown_text.MARK}，"
                   "整格只是一个常见业务词（如退款、转账）的照写，单凭它不作依据。" if self.asked is not None else "")
                + f"只读 SELECT，至多返回 {QUERY_ROWS} 行，"
                "没列完时结果末尾写明下一页。结果只供定位，结论仍须用列工具回查整列。\n")

    def tool(self, read_region):
        def run(binding, target):
            from .. import case_database

            region = read_region(binding)
            snap = self._table(binding, region)
            try:
                result = case_database.query(
                    snap, target["sql"], row_limit=QUERY_ROWS, leads_only=True, tables=(ROWS_TABLE,),
                    char_limit=QUERY_CHARS - case_database.NEXT_PAGE_ROOM)
            except case_database.QueryError as error:
                if error.code in ("snapshot_closed", "io"):
                    raise Unavailable(error.code) from None
                # A refused or failed statement is answered: its one line lets the model write another.
                text, cut = render(str(error), QUERY_CHARS)
                return Finding(text, {"refused": 1}, (), cut)
            text = result.text + case_database.next_page(result, QUERY_ROWS, " src_row ")
            return Finding(text, {"rows": result.total, "listed": result.listed, "more": int(result.more)}, (),
                           result.truncated)

        return Tool(QUERY_CHARS, run,
                    f"用只读 SELECT 查本表区的流水行（表 {ROWS_TABLE}，列见题面），至多返回 {QUERY_ROWS} 行。"
                    "查错可改，没列完按结果末尾的写法取下一页。只供定位。", _QUERY_SCHEMA, ("sql",))

    def _table(self, binding, region):
        import duckdb

        from ... import duckdb_engine
        from .. import case_database

        with self._lock:
            if self._closed:
                # A read that began before the investigation ended builds nothing nobody would close.
                raise Unavailable("stale")
            if self._built is not None and self._built[0] is region:
                return self._built[1]
            self._close()
            columns = [column for column in self.columns
                       if column in region.cells and (column == self.asked or not self._withheld(region.headings.get(column) or ""))]
            connection = duckdb_engine.connect()
            try:
                case_database._bound(connection, min(case_database._memory_budget(), _ROWS_MEMORY))
                connection.execute(f"create table {ROWS_TABLE} (src_row bigint not null"
                                   + "".join(f", c{column} varchar" for column in columns) + ")")
                import pandas as pd
                for start in range(0, len(region.rows), _ROWS_BATCH):
                    stop = start + _ROWS_BATCH
                    case_database._insert(connection, ROWS_TABLE, pd.DataFrame(
                        {"src_row": region.rows[start:stop],
                         **{f"c{column}": self._cells(region, column, start, stop) for column in columns}},
                        dtype=object))
                reserved = frozenset(name.lower() for (name,) in connection.execute(
                    "select view_name from duckdb_views() union select table_name from duckdb_tables()"
                ).fetchall()) | case_database.REGISTERED
                case_database._lock(connection)
            except BaseException as error:
                connection.close()
                if isinstance(error, duckdb.Error):
                    # Too large for the memory it may take, or the engine failed: this lookup is unavailable.
                    raise Unavailable("memory" if isinstance(error, duckdb.OutOfMemoryException) else "io") from None
                raise
            finally:
                self._shown = {}  # Needed only while the cells are put in.
            snap = case_database.Snapshot(int(binding["case_id"]), str(binding["preview_revision"]), "memory",
                                          connection, None, reserved, {ROWS_TABLE: len(region.rows)}, 0.0)
            self._built = (region, snap)
            return snap

    def _cells(self, region, column, start, stop):
        """The column's cells of these rows as the table holds them: the asked column's without a sentence
        that talks about the review, another's as a question is shown it, or as its one business word."""
        cells = region.cells[column][start:stop]
        if self.asked is None:
            return cells
        from . import import_columns, import_options

        known = self._shown.setdefault(column, {})
        decided, asked = region.decided.get(column), column == self.asked

        def seen(text):
            if text is None:
                return None
            text = str(text)
            if text not in known:
                if len(known) >= _SHOWN_CACHE:
                    known.clear()
                known[text] = (shown_text.kept(text)[0] if asked else shown_text.business(text, shown_text.shown(
                    text, words=import_columns._FIXED_WORDS, word_chars=import_columns._READ_AS.get(decided, 0),
                    reads=(lambda value: import_options.reads(decided, value))
                    if decided in import_columns._READ_AS else None), import_columns.spelled()))
            return known[text]

        return tuple(map(seen, cells))

    def _close(self):
        self._shown = {}
        if self._built is not None:
            self._built[1].close()
            self._built = None

    def close(self):
        with self._lock:
            self._closed = True
            self._close()
