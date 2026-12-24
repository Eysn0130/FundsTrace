"""The time of day of a posting whose known date column holds bare dates, told by a whole column (F86).

A heading the reader knows keeps its meaning; the cells of its column never change it. Only the clock such a
table writes beside its dates, under a heading of no known meaning, is looked for: the one column of clocks, or
the one that writes the same days with their clock.

A table that names no time is given none here, however well a column of times fits: lists of approvals, orders,
contracts and monthly totals write times in the order of their rows as a ledger does. Which column is the
posting's time is then a question.
"""
import re

from . import table_structure_reading, table_time_formats

# Dates and clocks that are not the posting's, by the words of their heading.
OTHER_TIME = re.compile(
    r"开户|開戶|销户|銷戶|出生|生日|到期|有效|起始|开始|截止|终止|结束|签发|签订|签署|合同|发证|证件|登记|注册|打印|导出|查询|反馈|申请|受理|制表|生成|下载|更新|创建|修改|授权|复核|审批|审核|提交|制单|录入|清算|到[账帐]"
    r"|起息|计息|计价|估值|对账|首次|末次|最近|最后|最早|最晚|上次|下次|应[还還付收]|约定|约[还還]|预计|预期|计划|还款日|放款日|统计|报表|数据日|账单|归档|扫描|冻结|解冻"
    r"|birth|expir|valid|open|print|export|query|updat|creat|modif|due|sign|plan|report", re.IGNORECASE)
# Six bare digits are a clock only under a heading that speaks of one (业务时刻), and no length of time is.
_CLOCK_NAME = re.compile(r"(?<![临臨及同小])[时時]|刻|time|clock", re.IGNORECASE)
_LENGTH = re.compile(r"[时時][长長限]|[用耗历歷工]时|[用耗历歷工]時|duration|elapsed", re.IGNORECASE)
# Numbers of another kind, which six or eight digits may be by chance.
_NUMBER = re.compile(r"号|號|码|碼|编|編|金额|余额|笔数|次数|数量|no\.?$|num|code|id$", re.IGNORECASE)
MIN_ROWS = 3
# How many cells that write no time a column may show before it is no column of times.
_ASTRAY = 20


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


def _plain_clocks(values):
    """Whether six bare digits are clocks and not numbers of six digits: most by day, not one run of numbers."""
    return (len(set(values)) * 5 >= len(values) * 4 and sum(6 <= value.hour <= 22 for value in values) * 5 >= len(values) * 4
            and len({(value.hour, value.minute) for value in values}) * 2 > len(values))


class _Column:
    """What an open column writes over the postings: one kind of time, blank cells and placeholders apart.

    ``sound`` where nothing else stands in it. One that is not is never taken, yet it may be the posting's own
    clock (91501 for 09:15:01), so it keeps another from being taken in its place."""

    def __init__(self, name, cells):
        self.values = [cell[1] if type(cell) is tuple else None for cell in cells]
        read = [cell for cell in cells if type(cell) is tuple]
        astray = [cell for cell in cells if type(cell) is str]
        kinds, values = {cell[0] for cell in read}, [cell[1] for cell in read]
        self.sound, self.kind = not astray, None
        self.often = len(read) * 2 >= len(cells)
        if not _LENGTH.search(name) and (kinds == {"clock"} and (
                all(sure for *_rest, sure in read) or bool(_CLOCK_NAME.search(name)) and _plain_clocks(values))
                or astray and _CLOCK_NAME.search(name) and kinds <= {"clock"} and all(re.fullmatch("[0-9]{1,6}", cell) for cell in astray)):
            self.kind = "clock"
        elif kinds and "clock" not in kinds and any(_clock_of(value) != (0, 0, 0) for value in values):
            self.kind = "stamp"
        # One time of day in every row is that of the printing or of the day's end, not of a posting.
        self.timed = len({_clock_of(value) for value in values}) > 1


def _no_time(text):
    """Whether a written cell is a placeholder where a time would stand."""
    from .services.import_posting_overlap import is_placeholder

    return bool(text) and text not in {"0", "00:00", "00:00:00", "000000"} and (
        is_placeholder(text) or text in {"\\N", "\\n"} or bool(re.fullmatch(r"0000[-/.]?00[-/.]?00(?:[ T]?00:?00(?::?00)?)?", text)))


def _clock_of(value):
    return value.hour, value.minute, value.second


def _columns(headers, rows, first, found, profile):
    """({open column: _Column}, the values of the known time columns) over the postings."""
    source = _source()
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    known = found["trade_time"]
    money = [item for field in ("amount", "income_amt", "expense_amt") for item in found.get(field, ())]
    names = {index: name for index, header in enumerate(headers) if index not in placed
             and (name := source._text(header).strip()) and not _NUMBER.search(name) and not OTHER_TIME.search(name)}
    live, astray = {index: [] for index in names}, dict.fromkeys(names, 0)
    times, heading = [], [source._text(cell) for cell in headers]
    for row in rows[first:]:
        if not live:
            return {}, []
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
            text = source._text(cell).strip()
            read = _read(cell)
            if read is None and text and not _no_time(text):
                astray[index] += 1
                read = text
                if astray[index] > _ASTRAY and astray[index] * 2 > len(live[index]) and not re.fullmatch("[0-9]{1,6}", text):
                    del live[index]
                    continue
            live[index].append(read)
        times.append([_read(source._value(row, item)) for item in known])
    if len(times) < MIN_ROWS:
        return {}, []
    return {index: column for index, cells in live.items() if (column := _Column(names[index], cells)).kind}, times


def _item(index, profile, headers):
    source = _source()
    return {"index": index, "factor": source.Decimal(1), "unit": "元/默认基础单位", "signed": False, "unit_currency": "",
            "basis": table_structure_reading.TIME_BASIS,
            **({"time_role": "unspecified", "zoned_time": profile in source.ZONED_PROFILES, "time_corroborates": False,
                "time_note_indices": tuple(place for place, value in enumerate(headers) if source._text(value) in {"备注", "说明"})}
               if profile in source.TIME_ROLE_PROFILES else {})}


def place(headers, rows, first, found, profile):
    """Add to ``found`` the clock of its bare dates. ``rows[first:]`` stand below the heading."""
    if (found.get("time_part") or len(found.get("trade_time", ())) != 1 or found["trade_time"][0].get("time_format")
            or not any(found.get(field) for field in ("amount", "income_amt", "expense_amt"))):
        return
    columns, times = _columns(headers, rows, first, found, profile)
    if not columns or any(row[0] is None or row[0][0] != "date" for row in times):
        return
    days = [row[0][1].date() for row in times]
    # The same day with its clock, or the clock alone. A blank cell says only that none was recorded there.
    stamps = [index for index, column in columns.items() if column.kind == "stamp"]
    same = [index for index in stamps if columns[index].often and all(
        value is None or value.date() == day for value, day in zip(columns[index].values, days))]
    clocks = [index for index, column in columns.items() if column.kind == "clock"]
    chosen = same if same else clocks if not stamps else []
    if len(chosen) != 1 or not (columns[chosen[0]].sound and columns[chosen[0]].often and columns[chosen[0]].timed):
        return
    if same:
        found["trade_time"].append(_item(same[0], profile, headers))
    else:
        found["time_part"] = [_item(clocks[0], profile, headers)]


def written(row, candidates):
    """``candidates`` without the clock in which this row writes only a placeholder (-, 无, 0000-00-00 00:00:00):
    like a blank cell it says that no time of day was recorded, and the row keeps its date."""
    source, found = _source(), candidates
    for field in ("trade_time", "time_part"):
        told = [item for item in candidates.get(field, ()) if field == "time_part" or item.get("basis") == table_structure_reading.TIME_BASIS]
        if empty := [item for item in told if _no_time(source._text(source._value(row, item)).strip())]:
            found = {**found, field: [item for item in found[field] if item not in empty]}
    return found


def yield_to(mapping, labels, candidates):
    """Take back the clock told by its cells where the user's mapping chooses another time, or leaves it out.

    A mapping without a time chooses none: the preview shows no single column where two give the time together."""
    chosen = mapping.get("trade_time")
    if chosen is None and "time_part" not in mapping:
        return
    for field in ("trade_time", "time_part"):
        items = candidates.get(field, ())
        told = [item for item in items if item.get("basis") == table_structure_reading.TIME_BASIS]
        named = mapping.get(field)
        if not told or named in {labels[item["index"]] for item in told} or field == "trade_time" and named is None:
            continue
        if kept := [item for item in items if item not in told]:
            candidates[field] = kept
        else:
            del candidates[field]
