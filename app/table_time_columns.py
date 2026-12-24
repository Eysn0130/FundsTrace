"""The time of a posting under a heading of no known meaning, told by the whole column (F86).

A heading the reader knows keeps its meaning; the cells of its column never change it. Only what the
known headings leave open is looked for here: the clock of a table whose time column holds bare dates,
the date of one whose time column holds bare clocks, or both where no heading names a time at all.

A list in the order of its dates is no ledger by that: contracts, repayment plans and monthly totals run
the same way. So a table that names no time is given one only where its cells write the time of day, in the
order of the rows, and its headings are a posting's; a column of bare dates is left to the questions. A
column of times that is blank somewhere, or whose heading says what else it is (创建时间), is never taken for
the posting's, but still keeps another from being taken in its place.
"""
import re

from . import table_structure_reading, table_time_formats

# Dates and clocks that are not the posting's, by the words of their heading.
OTHER_TIME = re.compile(
    r"开户|開戶|销户|銷戶|出生|生日|到期|有效|起始|开始|截止|终止|结束|签发|签订|签署|合同|发证|证件|登记|注册|打印|导出|查询|反馈|申请|受理|制表|生成|下载|更新|创建|修改"
    r"|起息|计息|计价|估值|对账|首次|末次|最近|最后|最早|最晚|上次|下次|应[还還付收]|约定|约[还還]|预计|预期|计划|还款日|放款日|统计|报表|数据日|账单|归档|扫描|冻结|解冻"
    r"|birth|expir|valid|open|print|export|query|updat|creat|modif|due|sign|plan|report", re.IGNORECASE)
# Six bare digits are a clock only under a heading that speaks of one (业务时刻), and no length of time is.
_CLOCK_NAME = re.compile(r"[时時刻]|time|clock", re.IGNORECASE)
_LENGTH = re.compile(r"[时時][长長限]|[用耗历歷工]时|[用耗历歷工]時|duration|elapsed", re.IGNORECASE)
# Numbers of another kind, which six or eight digits may be by chance.
_NUMBER = re.compile(r"号|號|码|碼|编|編|金额|余额|笔数|次数|数量|no\.?$|num|code|id$", re.IGNORECASE)
MIN_ROWS = 3
HEADER_SCAN = 60


def active():
    """F86 reads only under the current version."""
    return table_structure_reading.times_by_content()


def _source():
    from . import table_import
    return table_import


def _clock(raw):
    from . import table_financial
    return table_financial.clock(raw)


def _read(cell):
    """(kind, value, whether its digits are told from a number by their writing) of a cell, or None."""
    source = _source()
    raw = source._text(cell)
    if not raw:
        return None
    if (clock := _clock(raw)) is not None:
        return "clock", clock, ":" in raw
    if (stamp := source._time(cell)) is None or not 1990 <= stamp.year <= 2100:
        return None
    return ("date" if source._date_only(cell) else "stamp"), stamp, not raw.isdigit()


def written_kind(cells):
    """"date", "clock" or "stamp" where every cell of a whole column writes one, else None."""
    read = [_read(cell) for cell in cells]
    if not read or None in read:
        return None
    kinds = {kind for kind, *_rest in read}
    if kinds == {"clock"}:
        values = [value for _kind, value, _sure in read]
        return "clock" if all(sure for *_rest, sure in read) or _plain_clocks(values) else None
    if "clock" in kinds:
        return None
    timed = any((value.hour, value.minute, value.second) != (0, 0, 0) for kind, value, _sure in read if kind == "stamp")
    return "stamp" if timed else "date"


def _progresses(values):
    """Whether the values run one way with the rows and do not stand still."""
    return (len(set(values)) > 1
            and (all(a <= b for a, b in zip(values, values[1:])) or all(a >= b for a, b in zip(values, values[1:]))))


def _plain_clocks(values):
    """Whether six bare digits are clocks and not numbers of six digits: most by day, not one run of numbers."""
    return (len(set(values)) * 5 >= len(values) * 4 and sum(6 <= value.hour <= 22 for value in values) * 5 >= len(values) * 4
            and len({(value.hour, value.minute) for value in values}) * 2 > len(values))


class _Column:
    """What an open column writes over the postings: one kind of time throughout, blank cells apart."""

    def __init__(self, name, cells):
        self.other = bool(OTHER_TIME.search(name))
        self.values = [cell and cell[1] for cell in cells]
        self.whole = None not in cells
        written = [cell for cell in cells if cell is not None]
        kinds, values = {cell[0] for cell in written}, [cell[1] for cell in written]
        self.often = len(written) * 2 >= len(cells)
        self.kind = None
        if kinds == {"clock"}:
            if not _LENGTH.search(name) and (all(sure for *_rest, sure in written)
                                             or bool(_CLOCK_NAME.search(name)) and _plain_clocks(values)):
                self.kind = "clock"
        elif kinds and "clock" not in kinds:
            # Midnight in every row is a day written with an empty clock.
            self.kind = "stamp" if any(_clock_of(value) != (0, 0, 0) for value in values) else "date"
        # One time of day in every row is that of the printing or of the day's end, not of a posting.
        self.timed = self.kind in ("clock", "stamp") and len({_clock_of(value) for value in values}) > 1


def _clock_of(value):
    return value.hour, value.minute, value.second


def _columns(headers, rows, first, found, profile):
    """({open column: _Column}, the values of the known time columns, the own accounts) over the postings."""
    source = _source()
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    known = [item for field in ("trade_time", "time_part") for item in found.get(field, ())]
    money = [item for field in ("amount", "income_amt", "expense_amt") for item in found.get(field, ())]
    owner = [item for field in ("self_account", "self_card") for item in found.get(field, ())]
    names = {index: name for index, header in enumerate(headers) if index not in placed
             and (name := source._text(header).strip()) and not _NUMBER.search(name)}
    live = {index: [] for index in names}
    times, owners, heading = [], [], [source._text(cell) for cell in headers]
    for row in rows[first:]:
        if not live:
            return {}, [], []
        if not row or [source._text(cell) for cell in row] == heading:
            continue
        if source._later_header(row, found, profile):
            break
        if not any(source._money_cell(source._value(row, item)) for item in money):
            continue
        if any(table_structure_reading.total_cell(source._text(cell)) for cell in row):
            continue
        for index in list(live):
            cell = row[index] if index < len(row) else ""
            read = _read(cell)
            if read is None and source._text(cell):
                del live[index]
            else:
                live[index].append(read)
        times.append([_read(source._value(row, item)) for item in known])
        owners.append(tuple(source._text(source._value(row, item)) for item in owner))
    if len(times) < MIN_ROWS:
        return {}, [], []
    return {index: column for index, cells in live.items() if (column := _Column(names[index], cells)).kind}, times, owners


def _item(index, profile, headers):
    source = _source()
    return {"index": index, "factor": source.Decimal(1), "unit": "元/默认基础单位", "signed": False, "unit_currency": "",
            "basis": table_structure_reading.TIME_BASIS,
            **({"time_role": "unspecified", "zoned_time": profile in source.ZONED_PROFILES, "time_corroborates": False,
                "time_note_indices": tuple(place for place, value in enumerate(headers) if source._text(value) in {"备注", "说明"})}
               if profile in source.TIME_ROLE_PROFILES else {})}


def _by_owner(values, owners):
    """Whether the values progress inside each own account's rows, and in one of them at least."""
    groups = {}
    for value, owner in zip(values, owners):
        groups.setdefault(owner, []).append(value)
    runs = [group for group in groups.values() if len(set(group)) > 1]
    return bool(runs) and all(map(_progresses, runs))


def _posting(headers, found):
    """Whether the headings are those of single postings, as `import_readings.open_header` asks."""
    from .services.decisions import import_readings as readings

    given = set(found)
    return (bool(given & readings._MOVES or given & readings._OTHER_SIDE and given & readings._ENTRY)
            and not any(readings._SUMMED_UP.search(_source()._text(cell)) for cell in headers))


def place(headers, rows, first, found, profile):
    """Add to ``found`` the time columns only their cells tell. ``rows[first:]`` stand below the heading."""
    if found.get("time_part") or not any(found.get(field) for field in ("amount", "income_amt", "expense_amt")):
        return
    columns, times, owners = _columns(headers, rows, first, found, profile)
    mine = {index: column for index, column in columns.items() if not column.other}
    by = {kind: [index for index, column in mine.items() if column.kind == kind] for kind in ("clock", "date", "stamp")}

    def only(kind):
        """The one column of a kind, where it writes every posting, or None."""
        return by[kind][0] if len(by[kind]) == 1 and columns[by[kind][0]].whole else None

    def sole(*chosen):
        """Whether no other column writes the time of day, one of another name or with blank cells included."""
        return not any(column.timed for index, column in columns.items() if index not in chosen)

    if found.get("trade_time"):
        if len(found["trade_time"]) != 1 or any(item.get("time_format") for item in found["trade_time"]) or any(not row[0] for row in times):
            return
        known = {row[0][0] for row in times}
        days = [row[0][1] for row in times]
        if known == {"date"}:
            # The same day with its clock, or the clock alone. A blank cell says only that none was recorded there.
            same = [index for index in by["stamp"] if columns[index].often and all(
                value is None or value.date() == day.date() for value, day in zip(columns[index].values, days))]
            clocks = [index for index in by["clock"] if columns[index].often and columns[index].timed]
            if len(same) == 1:
                found["trade_time"].append(_item(same[0], profile, headers))
            elif not by["stamp"] and len(clocks) == len(by["clock"]) == 1:
                found["time_part"] = [_item(clocks[0], profile, headers)]
        elif known == {"clock"} and (day := only("date")) is not None and not by["stamp"] and _by_owner(
                [(value.date(), row[0][1]) for value, row in zip(columns[day].values, times)], owners):
            found["trade_time"].append(_item(day, profile, headers))
        return
    if not _posting(headers, found):
        return
    stamp, day, clock = only("stamp"), only("date"), only("clock")
    if stamp is not None and columns[stamp].timed and sole(stamp):
        if _by_owner(columns[stamp].values, owners):
            found["trade_time"] = [_item(stamp, profile, headers)]
    elif day is not None and clock is not None and not by["stamp"] and columns[clock].timed and sole(clock) and _by_owner(
            [(value.date(), at) for value, at in zip(columns[day].values, columns[clock].values)], owners):
        found["time_part"] = [_item(clock, profile, headers)]
        found["trade_time"] = [_item(day, profile, headers)]


def yield_to(mapping, labels, candidates):
    """Take back the columns told by their cells where the user's mapping names another one, or none."""
    for field in ("trade_time", "time_part"):
        items = candidates.get(field, ())
        if mapping.get(field) in {labels[item["index"]] for item in items}:
            continue
        kept = [item for item in items if item.get("basis") != table_structure_reading.TIME_BASIS]
        if kept:
            candidates[field] = kept
        elif items:
            del candidates[field]


def header(rows, profile):
    """The 0-based heading row of a ledger that names all but its time, where one column proves to be it, or None."""
    source = _source()
    fits = []
    for index, row in enumerate(rows[:HEADER_SCAN]):
        names = [text for cell in row or () if (text := source._text(cell).strip())]
        if len(set(names)) < 4 or any(map(source._written_value, names)):
            continue
        found = source._candidates(row, profile)
        if found.get("trade_time") or len(found) < 3 or not any(found.get(field) for field in ("amount", "income_amt", "expense_amt")):
            continue
        place(row, rows, index + 1, found, profile)
        if found.get("trade_time") and not any(
                source.other_heading([text for cell in below or () if (text := source._text(cell).strip())], names)
                for below in rows[index + 1:]):
            fits.append(index)
    return fits[0] if len(fits) == 1 else None
