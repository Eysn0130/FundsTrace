"""The time of a posting under a heading of no known meaning, told by the whole column (F86).

A heading the reader knows keeps its meaning; the cells of its column never change it. Only what the
known headings leave open is looked for here: the clock of a table whose time column holds bare dates,
the date of one whose time column holds bare clocks, or both where no heading names a time at all.
Every posting of the table must write it and exactly one open column may fit, so a second date (起息日
without that name) or a second clock leaves the table to the questions. A heading that says what else
its dates are (开户日期, 打印时间) is never the posting's.
"""
import re

from . import table_structure_reading, table_time_formats

# Dates and clocks that are not the posting's, by the words of their heading.
OTHER_TIME = re.compile(
    r"开户|開戶|销户|銷戶|出生|生日|到期|有效|起始|开始|截止|终止|结束|签发|发证|证件|登记|注册|打印|导出|查询|反馈|申请|受理|制表|生成|下载|更新|创建|修改"
    r"|起息|计息|计价|估值|对账|首次|末次|最近|最后|最早|最晚|上次|下次|birth|expir|valid|open|print|export|query|updat|creat|modif", re.IGNORECASE)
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


def _columns(headers, rows, first, found, profile):
    """({open column: (kind, its values)}, the values of the known time columns, the own accounts) over the postings."""
    source = _source()
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    known = [item for field in ("trade_time", "time_part") for item in found.get(field, ())]
    money = [item for field in ("amount", "income_amt", "expense_amt") for item in found.get(field, ())]
    owner = [item for field in ("self_account", "self_card") for item in found.get(field, ())]
    live = {index: [] for index, header in enumerate(headers) if index not in placed and (name := source._text(header).strip())
            and not OTHER_TIME.search(name) and not _NUMBER.search(name)}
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
            read = _read(row[index]) if index < len(row) else None
            if read is None:
                del live[index]
            else:
                live[index].append(read)
        times.append([_read(source._value(row, item)) for item in known])
        owners.append(tuple(source._text(source._value(row, item)) for item in owner))
    if len(times) < MIN_ROWS:
        return {}, [], []
    kinds = {}
    for index, cells in live.items():
        named = {kind for kind, _value, _sure in cells}
        values = [value for _kind, value, _sure in cells]
        if named == {"clock"}:
            if any(value != values[0] for value in values) and (all(sure for *_rest, sure in cells) or _plain_clocks(values)):
                kinds[index] = "clock", values
        elif "clock" not in named:
            # Midnight in every row is a day written with an empty clock.
            timed = "stamp" in named and any((value.hour, value.minute, value.second) != (0, 0, 0) for value in values)
            kinds[index] = "stamp" if timed else "date", values
    return kinds, times, owners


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


def place(headers, rows, first, found, profile):
    """Add to ``found`` the time columns only their cells tell. ``rows[first:]`` stand below the heading."""
    if found.get("time_part") or not any(found.get(field) for field in ("amount", "income_amt", "expense_amt")):
        return
    kinds, times, owners = _columns(headers, rows, first, found, profile)
    by = {kind: [index for index, (each, _values) in kinds.items() if each == kind] for kind in ("clock", "date", "stamp")}
    if found.get("trade_time"):
        if len(found["trade_time"]) != 1 or any(item.get("time_format") for item in found["trade_time"]) or any(not row[0] for row in times):
            return
        known = {row[0][0] for row in times}
        days = [row[0][1] for row in times]
        if known == {"date"}:
            # The same day with its clock, or the clock alone.
            same = [index for index in by["stamp"] if all(a.date() == b.date() for a, b in zip(kinds[index][1], days))]
            if len(same) == 1:
                found["trade_time"].append(_item(same[0], profile, headers))
            elif not same and not by["stamp"] and len(by["clock"]) == 1:
                found["time_part"] = [_item(by["clock"][0], profile, headers)]
        elif known == {"clock"} and len(by["date"]) == 1 and not by["stamp"] and _by_owner(kinds[by["date"][0]][1], owners):
            found["trade_time"].append(_item(by["date"][0], profile, headers))
        return
    if len(by["stamp"]) == 1:
        if _by_owner(kinds[by["stamp"][0]][1], owners):
            found["trade_time"] = [_item(by["stamp"][0], profile, headers)]
    elif not by["stamp"] and len(by["date"]) == 1 and len(by["clock"]) <= 1:
        days = kinds[by["date"][0]][1]
        if by["clock"]:
            clocks = kinds[by["clock"][0]][1]
            if not _by_owner([(day.date(), clock) for day, clock in zip(days, clocks)], owners):
                return
            found["time_part"] = [_item(by["clock"][0], profile, headers)]
        elif not _by_owner(days, owners):
            return
        found["trade_time"] = [_item(by["date"][0], profile, headers)]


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
        if found.get("trade_time"):
            fits.append(index)
    return fits[0] if len(fits) == 1 else None
