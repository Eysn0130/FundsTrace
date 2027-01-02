"""A full time that stands beside a payment's day, under a heading that does not say whose time it is.

What the heading says decides, never a guess:

| Heading beside 交易日期 (the day alone)                 | The payment's time |
| ------------------------------------------------------ | --- |
| 交易时间, 业务时间, 发生时间 ...                          | read by the rules of table_import |
| 操作时间, 办理时间, 经办时间                              | only where the whole table proves it (``adopt``) |
| 记账时间, 入账时间, 处理时间, 受理时间                     | never: the booking's or the receipt's own time |
| 录入时间, 创建时间, 审批时间, 更新时间, 登记时间 ...        | never: entered, approved or changed before or after it |
| 打印时间, 查询时间, 导出时间, 起始时间 ...                 | never, and nothing to tell: of the print or the query |

Without proof the payment keeps its day, the clock stays open, and the table says so once (``beside``)."""
import datetime as dt
import json
import re

BASIS = "operation_time_proved_by_its_rows"
OPEN = "open_clocks"
_MAY_BE_ITS_OWN = re.compile(r"(?:操作|办理|辦理|经办|經辦)(?:日期)?(?:时间|時間|时刻|時刻)")
_OF_THE_PRINT = re.compile(r"打印|列印|查询|查詢|导出|導出|下载|下載|生成|制表|起始|开始|開始|截止|截至|结束|結束|到期|print|query|export|download|start|begin|end", re.I)
_NAMES_TIME = re.compile(r"时间|時間|时刻|時刻|时分|time|clock", re.I)
_COLON = re.compile(r"\d\s*[:：时時点點]\s*\d")
_PLAIN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")  # As most tables write it: read without the slow reader.
_NOT_ITS_OWN = frozenset(("posting", "receipt", "settlement"))
LEAST = 3  # Steps from one payment to the next within a day: one or two stand in order by chance.
SAMPLE = 200  # Payments that show what a column writes.
RUN = 2000  # Payments that show which way the balances of a table run.
SPREAD = dt.timedelta(hours=1)  # Clocks closer than this on all days together are those of a batch.


def _names(parser, headers):
    return [parser._norm(parser._text(header)) for header in headers]


def _full(parser, cell):
    """The time a cell writes with its day, else None."""
    text = parser._text(cell).strip()
    stamp = parser._time(cell) if text and not parser._date_only(cell) else None
    return stamp if stamp is not None and stamp.tzinfo is None else None


def _clock_columns(parser, names, found, rows):
    """The columns in which these rows write a clock, with or without a day, and that no rule reads as the payment's time
    or as anything else."""
    placed = {item["index"] for field, items in found.items() for item in items if "index" in item and not (
        field in ("trade_time", "time_part") and item.get("time_role") in _NOT_ITS_OWN)}
    columns = []
    for index, name in enumerate(names):
        if index in placed or _OF_THE_PRINT.search(name):
            continue
        cells = [(row[index], text) for row in rows if index < len(row) and re.search(r"\d", text := parser._text(row[index]))]
        clocks = [cell for cell, text in cells if (_COLON.search(text) or _NAMES_TIME.search(name)) and (
            _full(parser, cell) is not None or parser.table_financial.clock(text.strip()) is not None)]
        if clocks and len(clocks) * 2 > len(cells):
            columns.append(index)
    return columns


def _day(found):
    """The one column that gives the payment its day, where no clock is read beside it."""
    items = [item for item in found.get("trade_time", ()) if item.get("time_role") not in _NOT_ITS_OWN]
    clocks = [item for item in found.get("time_part", ()) if item.get("time_role") not in _NOT_ITS_OWN]
    return items[0] if len(items) == 1 and "index" in items[0] and not items[0].get("time_format") and not clocks else None


def adopt(parser, headers, found, dated):
    """Read 操作时间 as the payment's time where every row proves it: the same day as the payment's own, payments in the
    order of the rows or of the balances, no other clock in the table, and clocks that no batch would write."""
    names = _names(parser, headers)
    named = [index for index, name in enumerate(names) if _MAY_BE_ITS_OWN.fullmatch(name)]
    if len(named) != 1 or (day := _day(found)) is None:
        return
    [column] = named
    if column == day["index"]:
        return
    rows = dated()
    if _clock_columns(parser, names, found, rows[:SAMPLE]) != [column]:
        return
    # Nor one that is filled further down alone.
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    others = [index for index, name in enumerate(names) if index != column and index not in placed and _NAMES_TIME.search(name) and not _OF_THE_PRINT.search(name)]
    if others and any(parser._text(row[index]).strip() for row in rows[SAMPLE:] for index in others):
        return
    owns = [item for field in ("self_account", "self_card") for item in found.get(field, ()) if "index" in item]
    books = {}
    for row in rows:
        value, cell = parser._value(row, day), row[column]
        if type(value) is type(cell) is str and _PLAIN.fullmatch(cell) and cell[:10] == value:
            try:
                stamp = dt.datetime.fromisoformat(cell)
            except ValueError:
                return
            books.setdefault(tuple(parser._text(parser._value(row, item)) for item in owns), []).append((stamp, row))
            continue
        stamp = _full(parser, cell)
        if stamp is None or not parser._date_only(value) or (written := parser._time(value)) is None or written.date() != stamp.date():
            return
        books.setdefault(tuple(parser._text(parser._value(row, item)) for item in owns), []).append((stamp, row))
    clocks = [dt.timedelta(hours=stamp.hour, minutes=stamp.minute, seconds=stamp.second) for book in books.values() for stamp, _row in book]
    if not clocks or max(clocks) - min(clocks) < SPREAD:
        return
    if sum(one.date() == two.date() and one != two for book in books.values()
           for (one, _), (two, _) in zip(book, book[1:])) < LEAST or not _in_order(parser, found, [*books.values()]):
        return
    found["trade_time"].append({**{key: day[key] for key in ("factor", "unit", "signed", "unit_currency", "time_role", "zoned_time", "time_corroborates")
                                   if key in day}, "index": column, "basis": BASIS})


def _in_order(parser, found, books):
    """Whether the payments of each book follow one another by these clocks as its rows or its balances have them."""
    stamps = [[stamp for stamp, _row in book] for book in books]
    down = all(one <= two for book in stamps for one, two in zip(book, book[1:]))
    up = all(one >= two for book in stamps for one, two in zip(book, book[1:]))
    balances = [item for item in found.get("balance", ()) if "index" in item]
    ahead = back = None
    if len(balances) == 1:
        ahead = back = True
        for book in books:
            if down or up:
                book = book[:RUN]  # The rows stand in order; the balances only say whether it is the other way round.
            # Payments of one moment stay in the order of the rows.
            ordered = sorted(book[::-1] if up and not down else book, key=lambda line: line[0])
            figures = [(parser._money(parser._value(row, balances[0]), balances[0])[0], abs(parser._movement(row, found)[0])) for _stamp, row in ordered]
            if any(balance is None or not amount for balance, amount in figures):
                ahead = back = None
                break
            steps = list(zip(figures, figures[1:]))
            ahead &= all(abs(two[0] - one[0]) == two[1] for one, two in steps)
            back &= all(abs(two[0] - one[0]) == one[1] for one, two in steps)
    if ahead:
        return True
    return (up or down) and not back


def beside(parser, headers, found, rows):
    """Note the columns whose clocks stay open beside a payment's day."""
    if found.get("trade_time") and (day := _day(found)) is not None and any(parser._date_only(parser._value(row, day)) for row in rows):
        if columns := _clock_columns(parser, _names(parser, headers), found, rows):
            found["trade_time"][0][OPEN] = tuple(columns)


def open_in(candidates):
    return next((item[OPEN] for item in candidates.get("trade_time", ()) if OPEN in item), ())


def count(parser, row, candidates, stamp, place, seen):
    """Count a payment that stands at its day alone while the table writes a clock nobody can call its own."""
    if stamp.time() == dt.time.min:
        for column in open_in(candidates):
            if column < len(row) and re.search(r"\d", parser._text(row[column])):
                path, header_row, headers = place()
                key = path, header_row, column + 1, parser._text(headers[column])
                seen[key] = seen.get(key, 0) + 1


def note(plan, seen):
    """Say once per table which clocks stay open, and for how many payments."""
    documents = {document["member_path"]: document for document in plan["documents"]}
    for (path, header_row, column, heading), rows in sorted(seen.items()):
        if path in documents:
            documents[path].setdefault(OPEN, []).append({"header_row": header_row, "column": column, "heading": heading, "rows": rows})


def give(case_id, source_id):
    """Let the payments these rows joined take the clock proved here where they stand at their day alone: the same rows in a
    file too short to prove it may have been imported first, and the order of the files decides nothing."""
    from . import db
    given = []
    for row in db.q_raw("""select fs.flow_id,f.trade_time,r.details_json from flow_sources fs
            join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.source_id=? and fs.disposition='duplicate' and f.trade_time_utc is null
              and f.trade_time=date_trunc('day',f.trade_time) and contains(r.details_json,?)""", [case_id, source_id, BASIS]):
        if (stamp := proved(json.loads(row["details_json"]))) is not None and stamp.date() == row["trade_time"].date():
            given.append((row["flow_id"], stamp))
    _set(case_id, given)


def held_by(case_id, batch_id):
    """The payments this import proves the clock of and another import holds too."""
    from . import db
    return [row["flow_id"] for row in db.q_raw("""
            with own as (select fs.flow_id,fs.source_id,fs.source_row from flow_sources fs join import_source_operations op
                   on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active where fs.case_id=? and op.batch_id=?),
                 shared as (select distinct fs.flow_id from flow_sources fs join import_source_operations op
                   on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
                   where fs.case_id=? and op.batch_id<>? and fs.flow_id in (select flow_id from own))
            select distinct own.flow_id from own join shared using (flow_id)
              join import_records r on r.case_id=? and r.source_id=own.source_id and r.record_no=own.source_row
              where contains(r.details_json,?)""", [case_id, batch_id, case_id, batch_id, case_id, BASIS])]


def take_back(case_id, flow_ids):
    """After a withdrawal: a payment whose remaining rows all write its day alone stands at its day again."""
    from . import db
    if not flow_ids:
        return
    dated, clocked = {}, set()
    for row in db.q_raw("""select fs.flow_id,f.trade_time,r.details_json from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, flow_ids]):
        if day_alone(json.loads(row["details_json"])):
            dated[row["flow_id"]] = dt.datetime.combine(row["trade_time"].date(), dt.time.min)
        else:
            clocked.add(row["flow_id"])
    _set(case_id, [(flow_id, day) for flow_id, day in dated.items() if flow_id not in clocked])


def proved(details):
    """The clock a record's own table proves, else None."""
    from . import table_import
    stamps = {table_import._time(value["raw"]) for value in _written(details) if not table_import._date_only(value["raw"])}
    return stamps.pop() if details.get(BASIS) and len(stamps) == 1 else None


def day_alone(details):
    from . import table_import
    return bool(values := _written(details)) and all(table_import._date_only(value["raw"]) for value in values)


def _written(details):
    return json.loads(details.get("source_time_evidence") or "{}").get("values", ())


def _set(case_id, times):
    from . import db
    if times:
        db.x("""update flows set trade_time=t.stamp from (select unnest(?::bigint[]) id,unnest(?::timestamp[]) stamp) t
            where flows.case_id=? and flows.id=t.id""", [[item[0] for item in times], [item[1] for item in times], case_id])
