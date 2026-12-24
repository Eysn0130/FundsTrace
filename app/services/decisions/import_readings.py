"""What a region's own arithmetic settles about its money units and its day/month order.

A heading can name a unit the reader does not know. That is a fact about one
column of one region, and the balance equation can state it exactly: only one
scale makes every step close beside a column whose unit is written.
A column of dates can leave open which part is the day. The chain puts the
postings in order, and the wrong reading makes the dates run back. A date of
trade can lie before its posting, so the chain speaks only where one reading
never runs back, and it needs a second witness (another dated column, the
period the table states, the same rows already booked from another source) or
many places over several months (`_day_order`). One witness against it, and
the column stays open.
Everything the balance-chain rule asks of a region (`import_balance_proof`:
steps, distinct amounts, movements both ways, one order) is asked here too.
What it cannot single out stays open for the 2+1 and the user.

A settled reading is frozen into the session (`import_column_decision`),
replayed by every parse (`table_import.region_readings`) and computed again
over the retained original before it is frozen. It never overrides a unit or
an order the source states: the parser refuses that.
"""
import datetime as dt
import re
import unicodedata
from decimal import Decimal
from itertools import product

from ... import account_keys, import_balance_proof, table_contracts, table_financial, table_import, table_time_formats

KIND = "region_reading"
VERSION = "region-reading-balance-v1"
UNIT, DAY, HEADER = "unit", "day_order", "header_row"
DAY_VERSION = "region-day-order-balance-v1"
# Without a second witness: how many places must tell the readings apart, over how many months.
DAY_PLACES, DAY_MONTHS = 5, 3
# A posting, value or booking date of the same row lies within days of its date of trade. The two
# readings of one date are four weeks apart at least, so a date cannot stand near both.
_NEAR_DAYS = 5
_WITNESS_ROWS = 3
HEADER_VERSION = "header-row-aliases-v1"
OPEN_HEADER_VERSION = "header-row-open-v1"
# A heading row stands near the top; a later one belongs to a further table and stays open.
HEADER_SCAN = 60
_WORDS = {Decimal("0.01"): "分", Decimal("0.1"): "角", Decimal(1): "元", Decimal(1000): "千元", Decimal(10000): "万元"}
# What the parser calls the scale of a money heading that writes none.
_SILENT = "元/默认基础单位"
_MONEY = ("amount", "income_amt", "expense_amt", "balance")


def stated(readings, member_path, header_row, kind):
    """{column: value} already frozen for one region. The user's answer holds for every column it was asked for,
    in every table of its heading (import_value_answers.bind)."""
    return {column: item["value"] for item in readings if item["reading"] == kind and item["member_path"] == member_path
            and header_row in item.get("header_rows", (item["header_row"],)) for column in item.get("columns", (item["column"],))}


def parse_input(readings):
    """The frozen readings as `table_import.region_readings` takes them, or None."""
    found = {}
    for item in readings:
        if item.get("decided_by") == "user":
            found.setdefault("answers", {}).setdefault((item["member_path"], item["header_row"]), {})[
                item["reading"], item["column"]] = item["value"]
            continue
        if item["reading"] == HEADER:
            found.setdefault("header_rows", {}).setdefault(item["member_path"], []).append(item["header_row"])
            continue
        found.setdefault("units" if item["reading"] == UNIT else "day_orders", {}).setdefault(
            (item["member_path"], item["header_row"]), {})[item["column"]] = item["value"]
    return found or None


def _roles(region):
    given = list(region.decided.values())
    return {role: n for n, role in region.decided.items() if given.count(role) == 1}


def _combination(roles):
    amount, income, expense = (roles.get(name) for name in _MONEY[:3])
    if "balance" not in roles or (amount is None) == (income is None or expense is None):
        return None
    return import_balance_proof.Combination(
        amount, *((income, expense) if amount is None else (None, None)), roles["balance"],
        roles.get("direction") if amount is not None else None)


def _scaled(text, factor):
    """The amount one cell states under a unit, exact to the cent as the parser requires, or None."""
    if text is None or not str(text).strip():
        return None
    amount, error = table_import._money(str(text), {"factor": factor})
    return None if error else amount


def _prove(region, roles, combination, factors):
    """The balance proof of the region with each money column scaled by `factors`."""
    from . import import_queue

    rows = []
    for index in range(len(region.rows)):
        row = {column: texts[index] for column, texts in region.cells.items()}
        for column, factor in factors.items():
            row[column] = _scaled(row.get(column), factor)
        rows.append(row)
    keys = [roles[name] for name in ("self_account", "currency") if name in roles]
    return import_balance_proof.prove(
        rows, [combination], money=lambda value: value, direction=import_queue._chain_flag,
        segment=(lambda row: tuple(row.get(key) for key in keys)) if keys else None)


def _silent_beside(region, profile, columns):
    """Whether a money column outside the equation, such as the balance before, writes no unit.
    The same columns the parser checks (`table_import._stated_units`)."""
    names = [region.headings.get(n, "") for n in range(1, max(region.headings, default=0) + 1)]
    found = table_import._candidates(names, profile)
    return any(item.get("unit") == _SILENT and item["index"] + 1 not in columns
               for field in (*table_financial.MONEY_FIELDS, *table_contracts.MONEY_FIELDS)
               for item in found.get(field, ()) if "index" in item)


def _measured(region, profile, readings):
    """(roles, combination, {money column: factor}, unit readings found), or None where a scale stays open."""
    if not region or not region.rows:
        return None
    roles = _roles(region)
    combination = _combination(roles)
    if combination is None:
        return None
    known = stated(readings, region.member_path, region.header_row, UNIT)
    factors, unread, silent, anchored = {}, [], False, False
    for column in (roles[name] for name in _MONEY if name in roles):
        _base, factor, unit = table_import._header_parts(region.headings.get(column, ""), profile)
        if column in known:
            factor, unit = table_import._UNIT[known[column]], known[column]
        factors[column] = factor
        if factor is None:
            if unit not in table_import._NEUTRAL_UNIT_WORDS:
                # It names a scale or a currency nobody here reads: dollars close with dollars.
                return None
            unread.append(column)
        elif unit == _SILENT:
            silent = True
        else:
            anchored = True
    found = []
    if unread:
        if not anchored:
            # The chain proves how two columns compare, not which of them is in yuan. A table whose
            # headings write no unit at all may be in fen throughout, and closes one to one as well.
            return None
        closing = [scales for scales in product(_WORDS, repeat=len(unread))
                   if _prove(region, roles, combination, {**factors, **dict(zip(unread, scales))})]
        if len(closing) != 1:
            return None
        if any(scale != 1 for scale in closing[0]) and (silent or _silent_beside(region, profile, factors)):
            # Beside a column on another scale, a heading that writes no unit is no longer yuan by default.
            return None
        factors.update(zip(unread, closing[0]))
        found = [(UNIT, column, _WORDS[scale]) for column, scale in zip(unread, closing[0])]
    return roles, combination, factors, found


def settle(region, profile, readings=(), booked=None):
    """[(reading, column, value)] the region's balance chain singles out.

    `booked(factors)` gives the days the case already has for its rows
    (`booked_days`); it is asked only where the chain tells a date column's orders apart."""
    measured = _measured(region, profile, readings)
    if measured is None:
        return []
    roles, combination, factors, found = measured
    dated = roles.get("trade_time")
    if dated is not None and dated not in stated(readings, region.member_path, region.header_row, DAY):
        if order := _day_order(region, roles, combination, factors, dated, booked):
            found.append((DAY, dated, order))
    return found


def leaning(region, profile, readings=()):
    """Every day/month order the region's date column or its balance chain speaks for, enough to settle it or not."""
    column = _roles(region).get("trade_time")
    if column is None:
        return frozenset()
    proven = proven_order(region.cells.get(column, ()))
    spoken = {"dmy", "mdy"} if proven == "both" else {proven} if proven else set()
    if (measured := _measured(region, profile, readings)) is not None:
        roles, combination, factors, _found = measured
        if (told := _chain_order(region, roles, combination, factors, column)) is not None:
            spoken.add(told[0])
    return frozenset(spoken)


_ENGLISH = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_DAY_NAMED = re.compile(r"(\d{1,2})[-/. ]?([a-z]{3})[a-z]*[-/., ]*(\d{4})(?!\d)")
_MONTH_NAMED = re.compile(r"([a-z]{3})[a-z]*[-/. ]*(\d{1,2})[-/., ]+(\d{4})(?!\d)")


def _day(text, order=None):
    """The day a cell states without a doubt (or under `order`), or None: year first, or an English month."""
    text = unicodedata.normalize("NFKC", str(text or "")).strip()
    if stamp := table_import._time(text, day_month=order):
        return stamp.date()
    for pattern, day, month in ((_DAY_NAMED, 1, 2), (_MONTH_NAMED, 2, 1)):
        if (match := pattern.match(text.lower())) and match[month] in _ENGLISH:
            try:
                return dt.date(int(match[3]), _ENGLISH.index(match[month]) + 1, int(match[day]))
            except ValueError:
                return None
    return None


def proven_order(texts):
    """The day/month order a column's own dates prove, both when they prove two ("both"), else None."""
    parts = [pair for text in texts if (pair := table_time_formats.day_month_parts(str(text or "").strip()))]
    first, second = any(a > 12 >= b for a, b in parts), any(b > 12 >= a for a, b in parts)
    return "both" if first and second else "dmy" if first else "mdy" if second else None


_PERIOD_GAP = re.compile(r"至|到|~|-|—|终止|截止|结束|to")
_OTHER_DATE = re.compile(r"打印|制表|导出|生成|出具|申请")
_WRITTEN_DAY = re.compile(r"(?<!\d)\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|(?<!\d)20\d{6}(?!\d)")


def _periods(region):
    """The periods (start, end) the lines around the table state in dates that leave nothing open."""
    lines = [unicodedata.normalize("NFKC", " ".join(str(text) for _column, text in sorted(entry[1].items()) if text))
             for entry in region.outside]
    text, found = "\n".join(lines), set()
    dates = list(_WRITTEN_DAY.finditer(text))
    for left, right in zip(dates, dates[1:]):
        gap = text[left.end():right.start()]
        start, end = _day(left[0]), _day(right[0])
        if len(gap) <= 16 and _PERIOD_GAP.search(gap) and not _OTHER_DATE.search(gap) and start and end and start < end:
            found.add((start, end))
    return found


_SHORT_DAY = re.compile(r"(?<!\d)\d{1,2}[-/.]\d{1,2}[-/.]\d{4}(?!\d)")
_DAY_HEADING = re.compile(r"日期|时间|日$|date|time", re.IGNORECASE)
# Dates of a person, an account or a paper are not the days of the postings.
_OTHER_DAY_HEADING = re.compile(r"开户|销户|出生|生日|到期|有效|起始|截止|终止|签发|发证|证件|登记|注册|打印|导出|查询|birth|expir|valid|open",
                                re.IGNORECASE)


def _dated_column(region, place):
    """Whether a column is wholly dates of its rows: its heading says so and every written cell is one."""
    heading = unicodedata.normalize("NFKC", str(region.headings.get(place) or ""))
    if not _DAY_HEADING.search(heading) or _OTHER_DAY_HEADING.search(heading):
        return False
    written = [text for text in region.cells[place] if text and str(text).strip()]
    return len(written) >= _WITNESS_ROWS and all(
        _day(text) or table_time_formats.day_month_parts(str(text).strip()) for text in written)


def _witness(region, column, order, days, booked):
    """Whether something other than the chain speaks for `order`: True, False where anything speaks
    against it, else None. `days` holds each row's day under both orders. A column speaks for an order
    only by dates that stand near the rows' own: that it writes its day first says nothing of a paper's date.

    Any cell may speak against an order. Only a column of the rows' own days, rows booked under days
    their source wrote out, or a stated period speaks for one."""
    other, votes = "mdy" if order == "dmy" else "dmy", []

    def beside(stated, sure):
        # Rows whose two readings are one day speak for neither.
        told = [(index, day) for index, day in stated if day and days[order][index] and days[order][index] != days[other][index]]
        near = {each: sum(abs((days[each][index] - day).days) <= _NEAR_DAYS for index, day in told) for each in days}
        if near[other]:
            votes.append(False)
        elif sure and near[order] >= _WITNESS_ROWS and near[order] * 2 >= len(told):
            votes.append(True)

    for place, texts in region.cells.items():
        proven = proven_order(texts) if place != column else "both"
        if proven == "both":
            continue
        sure = _dated_column(region, place)
        if proven and proven != order:
            votes.append(False)  # one table writes its dates one way
        beside([(index, _day(text, proven)) for index, text in enumerate(texts) if text], sure)
    for kind in (True, False):
        beside([(index, day) for index, (day, sure) in (booked or {}).items() if sure == kind], kind)
    around = proven_order(match for entry in region.outside for text in entry[1].values() if text
                          for match in _SHORT_DAY.findall(unicodedata.normalize("NFKC", str(text))))
    if around and around != order:
        votes.append(False)
    for start, end in _periods(region):
        inside = {each: all(start <= day <= end for day in days[each] if day) for each in days}
        if not inside[order]:
            votes.append(False)
        elif not inside[other]:
            votes.append(True)
    return all(votes) if votes else None


def _chain_order(region, roles, combination, factors, column):
    """(order, the months its telling places fall in, both readings' stamps) of a wholly undecided
    date column where the chain leaves exactly one order that never runs back, or None."""
    texts = [str(text or "").strip() for text in region.cells.get(column, ())]
    # A blank cell writes no day: it neither speaks for an order nor stops one.
    parts = [table_time_formats.day_month_parts(text) for text in texts if text]
    if not parts or not all(parts) or any(max(pair) > 12 for pair in parts):
        return None
    stamps = {order: [table_import._time(text, day_month=order) if text else None for text in texts]
              for order in ("dmy", "mdy")}
    if any(stamp is None for each in stamps.values() for text, stamp in zip(texts, each) if text):
        return None
    proof = _prove(region, roles, combination, factors)
    if proof is None:
        return None
    keys, last = [roles[name] for name in ("self_account", "currency") if name in roles], {}
    back, places = {"dmy": 0, "mdy": 0}, {"dmy": [], "mdy": []}
    for index in range(len(texts)) if proof.order == "forward" else reversed(range(len(texts))):
        if not texts[index]:
            continue
        account = tuple(region.cells[key][index] for key in keys)
        if (before := last.get(account)) is not None:
            runs = {order: stamps[order][index] >= stamps[order][before] for order in stamps}
            for order, other in (("dmy", "mdy"), ("mdy", "dmy")):
                back[order] += not runs[order]
                if runs[order] and not runs[other]:
                    places[order].append((stamps[order][index].year, stamps[order][index].month))
        last[account] = index
    fits = [order for order in stamps if not back[order] and places[order]]
    if len(fits) != 1:
        return None
    return fits[0], places[fits[0]], stamps


def _day_order(region, roles, combination, factors, column, booked):
    """The day/month order of one wholly undecided date column, or None."""
    told = _chain_order(region, roles, combination, factors, column)
    if told is None:
        return None
    order, places, stamps = told
    witness = _witness(region, column, order, {each: [stamp and stamp.date() for stamp in stamps[each]] for each in stamps},
                       booked(factors) if booked else {})
    many = len(places) >= DAY_PLACES and len(set(places)) >= DAY_MONTHS
    return order if witness or witness is None and many else None


def booked_days(case_id, region, factors):
    """{row index: (day, sure)} of the rows this case already holds from another source under the same
    account, currency, amount and balance, each money column read at its factor.

    A day is sure only where the import that booked it is still on record and wrote its days out itself. One
    inferred by this rule, or whose import is not on record (a restored case package), can only speak against."""
    from ... import db

    roles = _roles(region)
    combination = _combination(roles)
    account, currency = roles.get("self_account"), roles.get("currency")
    if combination is None or account is None:
        return {}
    rows = {}
    for index, text in enumerate(region.cells[account]):
        amounts = [value for column in (combination.amount, combination.income, combination.expense) if column is not None
                   and (value := _scaled(region.cells[column][index], factors[column]))]
        balance = _scaled(region.cells[combination.balance][index], factors[combination.balance])
        if (key := account_keys.spelling_key(text)) and len(amounts) == 1 and balance is not None:
            written = str(region.cells[currency][index] or "").strip() if currency is not None else ""
            rows.setdefault((key, abs(amounts[0]), balance), []).append(
                (index, table_import._source_currency(written) if written else None))
    accounts = {key[0] for key in rows}
    if not accounts:
        return {}
    known = db.q_raw("""select distinct self_account from flows where case_id=? and self_account is not null""", [int(case_id)])
    written = [row["self_account"] for row in known if account_keys.spelling_key(row["self_account"]) in accounts]
    if not written:
        return {}
    batches = {row["batch"]: row["inferred"] for row in db.q_raw("""
        select json_extract_string(result_json, '$.batch_id') as batch,
            coalesce(json_extract(result_json, '$.column_readings')::varchar like '%"day_order"%', false) as inferred
        from import_sessions where case_id=? and result_json is not null""", [int(case_id)])}
    held = {}
    for row in db.q_raw("""select batch_id, self_account, amount, balance, currency, trade_time from flows where case_id=?
                           and self_account in (select unnest(?::varchar[])) and trade_time is not null
                           and balance in (select unnest(?::varchar[])::decimal(38,2))""",
                        [int(case_id), written, sorted({str(key[2]) for key in rows})]):
        key = (account_keys.spelling_key(row["self_account"]), abs(Decimal(str(row["amount"]))), Decimal(str(row["balance"])))
        held.setdefault(key, []).append((dt.date.fromisoformat(str(row["trade_time"])[:10]), row["currency"],
                                         batches.get(str(row["batch_id"])) is False))
    found = {}
    for key, places in rows.items():
        [(index, code), *more] = places
        same = [(day, sure) for day, money, sure in held.get(key, ()) if code is None or money == code]
        if not more and len({day for day, _sure in same}) == 1:
            found[index] = same[0][0], any(sure for _day, sure in same)
    return found


# A line that sums up or carries over, or a page's own line, is no posting, dated or not.
_NO_POSTING = re.compile(r"合计|小计|总计|累计|共计|期初|期末|上期|承前|过次|本页|结转余额")
# A side of a posting, named in a cell above the heading: that cell may be the upper level of the heading.
_SIDE_WORD = re.compile(r"对方|对手|对端|本方|我方|本端|双方|第三方|关联|收方|付方|收款|付款|汇款|转入|转出|汇入|汇出|受益|商户|户主|单位")
# The other side alone: a note may name the own side (本方账号：…) or a unit (单位：元), never this one.
_OTHER_SIDE_WORD = re.compile("|".join(word for word in _SIDE_WORD.pattern.split("|")
                                       if word not in ("本方", "我方", "本端", "单位")) + "|往来|他行")
# A note listing column names (账号、户名) heads those columns.
_LISTED_COLUMNS = re.compile(r"[:：].*(?:[账帐卡]号|[账帐]户|户名|姓名|名称)\s*(?:$|[、,，/和及])")
_TITLE = re.compile(r"(?=\S*(?:交易|流水|收支|往来明细|对[账帐]|报表))\S*(?:明细|流水|清单|对[账帐]单|报表)(?:表|单)?(?:[(（].*[)）])?")
_NOTE = re.compile(r"[^:：]+[:：]\s*\S.*|\S*说明")


def _title_or_note(text):
    """Whether a cell above a heading can only be the table's title or a note. Any other words may be the
    heading's upper level, which says whose the columns below it are, so they are never taken for a title."""
    text = unicodedata.normalize("NFKC", text).strip()
    return bool(_NOTE.fullmatch(text) and not _OTHER_SIDE_WORD.search(text) and not _LISTED_COLUMNS.search(text)
                or _TITLE.fullmatch(text) and not _SIDE_WORD.search(text))


def _named(headings, profile):
    """The uses the ordinary reading gives a heading row, in the words the reader itself knows."""
    from app import table_structure_reading

    with table_structure_reading.reading(True):
        return table_import._candidates(headings, profile)


def _record(row, uses, width, scales):
    """Whether one original row states a posting under `uses` {column: field}, every typed cell readable.
    `scales` {column: factor or None} is what each money heading names."""
    from . import import_queue

    texts = {column: str(text).strip() for column, text in row.items() if text is not None and str(text).strip()}
    if not texts or max(texts) > width or any(
            _NO_POSTING.search(text) and len(text) <= 16 for column, text in texts.items() if uses.get(column) not in _MONEY):
        return False
    money = 0
    for column, field in uses.items():
        text = texts.get(column)
        if field == "trade_time":
            if text is None or table_import._time(text) is None:
                return False
        elif field in _MONEY and text is not None:
            factor = scales.get(column)
            if re.fullmatch(r"\d{8,}", text) or all(
                    _scaled(text, one) is None for one in ((factor,) if factor is not None else _WORDS)):
                return False
            money += field != "balance"
        elif field == "direction" and text is not None and import_queue._chain_flag(text) is None:
            return False
    return money > 0


def _closes(body, uses, names, profile):
    """Whether the balance equation bears the reading out: None only where the table writes no balance.

    A balance that cannot be followed step by step, or that the first or the last row leaves blank
    (a total under the table), bears nothing out: False.

    Each money column counts at the scale its heading names. Where a heading names none,
    one scale has to close every step; which one it is stays with the unit rule."""
    from . import import_assessed

    given = list(uses.values())
    roles = {field: column for column, field in uses.items() if given.count(field) == 1}
    factors = {column: table_import._header_parts(names[column], profile)[1]
               for column, field in uses.items() if field in _MONEY}

    def read(scales):
        def text(row, column):
            value = row.get(column)
            if column not in scales or value is None:
                return value
            amount = _scaled(value, scales[column])
            return None if amount is None else format(amount, "f")

        class Body:
            decided = {}
            rows = tuple(range(len(body)))
            cells = {column: tuple(text(row, column) for row in body)
                     for column in {column for row in body for column in row} | set(uses)}
        return import_assessed._chain(Body, roles)[1]

    balances = [column for column, field in uses.items() if field == "balance"]
    if not any(row.get(column) for row in body for column in balances):
        return None
    if len(balances) != 1 or not body[0].get(balances[0]) or not body[-1].get(balances[0]):
        return False
    unread = [column for column, factor in factors.items() if factor is None]
    closes = read({**factors, **dict.fromkeys(unread, Decimal(1))})
    if closes is not False or not unread or len(unread) == len(factors):
        return closes is True
    return any(read({**factors, **dict(zip(unread, scales))}) is True
               for scales in product(_WORDS, repeat=len(unread)))


def header_row(rows, profile):
    """The one heading row of a member the reader found none in, or None.

    `rows` are all of its original rows, {row: {column: text}}. The reader needs a
    time and an amount it knows by name; here exactly one of the two is missing.
    A row is the heading only where the whole table says so:

    - it names at least three further uses the rules know, in distinct headings;
    - exactly one other column can be the missing one, by its heading and by its cells;
    - every row below states a posting under that reading, down to the last one, so a
      repeated heading, a total or a second table leaves the member open;
    - above it stand only titles and notes of one cell in the first column, none of them
      an upper level of the heading (对方信息): only what is plainly a title or a note passes;
    - where the table writes balances, every step closes from the first row to the last.

    Two rows or two columns that could both be meant leave it open. This gives no
    column a use: that stays with the rules and the questions."""
    written = {number: {column: str(text).strip() for column, text in cells.items()
                        if text is not None and str(text).strip()} for number, cells in sorted(rows.items())}
    written = {number: cells for number, cells in written.items() if cells}
    fits = []
    for number, names in written.items():
        if number > HEADER_SCAN:
            break
        if (len(names) < 5 or len(set(names.values())) != len(names)
                or any(any(char.isdigit() for char in text) for text in names.values())):
            continue
        width = max(names)
        known = _named([names.get(n, "") for n in range(1, width + 1)], profile)
        uses = {item["index"] + 1: field for field, items in known.items() for item in items
                if type(item.get("index")) is int}
        money = {n for n, field in uses.items() if field in table_import._MODEL_COVERS["amount"]}
        times = {n for n, field in uses.items() if field == "trade_time"}
        if bool(money) == bool(times) or len(set(uses.values())) < 4 or any(
                len(cells) > 1 or 1 not in cells
                or not _title_or_note(cells[1])
                for above, cells in written.items() if above < number):
            continue
        body = [cells for below, cells in written.items() if below > number]
        scales = {n: table_import._header_parts(name, profile)[1] for n, name in names.items()}
        wanted = ("trade_time",) if money else ("amount",)
        readings = [(n, field) for n, name in names.items() if n not in uses for field in wanted
                    if field in table_import._model_confirm_headings(name, profile, table_import.READING_PROFILES)
                    and all(_record(row, {**uses, n: field}, width, scales) for row in body)]
        if body and len(readings) == 1 and _closes(
                body, {**uses, readings[0][0]: readings[0][1]}, names, profile) is not False:
            fits.append(number)
    return fits[0] if len(fits) == 1 else None


# What a posting names beside its time and its amount. A list of balances or of accounts names none.
_MOVES = frozenset(("direction", "income_amt", "expense_amt"))
_OTHER_SIDE = frozenset(("counter_name", "counter_account", "payer_name", "payer_account", "payee_name", "payee_account"))
_ENTRY = frozenset(("summary", "trade_no", "balance"))
# How much of a column has to be written in the missing item's form for it to be that item at all.
_FORMED = Decimal("0.9")


# A heading that sums up many postings (转出笔数, 交易总额, 首次交易时间): its table lists accounts or parties, not postings.
_SUMMED_UP = re.compile(r"笔数(?!额)|次数(?!额)|总额|总金额|总笔|总数|总计|合计|累计|小计|汇总|平均|均值|占比|首次|首笔|末次|末笔|最早|最晚|最近|最后"
                        r"|最大|最高|最小|最低")


# The day of a contract, an instalment still due or a report. 实际还款日期 and 放款日期 are days money moved.
_LIST_DAY = re.compile(r"合同|签订|签署|签约|约定|约[还還]|应[还還付收]|计划|预计|到期|统计|报表|账单")


def open_header(rows, profile):
    """The heading row of a ledger that names all but its time or its amount, or None.

    Less is asked than of ``header_row`` because less follows: the row is taken for
    the heading and nothing else, every row below stays held, and which column is
    the missing one is left to the questions and to the user. A list that is no
    ledger (balances, account details, a cover page) must not be opened so:

    - the row names at least four uses the rules know, in distinct headings without digits, one of
      them the time or the amount and not both;
    - no heading sums up many postings (笔数, 总额, 首次交易时间), as a list of accounts or parties does;
    - they are a posting's: a direction or a split amount, or the other party beside a summary, a number or a balance;
    - a column no rule knows is written as the missing item throughout (dates, or money), and is no list's
      own day by its heading (合同签订日期, 统计日期);
    - the known time and money columns are written so too;
    - no other row of the first lines could be the heading, one printed again excepted,
      and none above it is an upper level;
    - no row anywhere below is another heading (``table_import.other_heading``): a second table with
      its columns in another order would be read by the first one's."""
    from . import import_queue

    written = {number: {column: str(text).strip() for column, text in cells.items()
                        if text is not None and str(text).strip()} for number, cells in sorted(rows.items())}
    written = {number: cells for number, cells in written.items() if cells}

    def dated(text):
        return table_import._time(text) is not None

    def money(text):
        return not re.fullmatch(r"\d{8,}", text) and any(_scaled(text, one) is not None for one in _WORDS)

    fits = []
    for number, names in written.items():
        if number > HEADER_SCAN:
            break
        if (len(names) < 5 or len(set(names.values())) != len(names)
                or any(any(char.isdigit() for char in text) or _SUMMED_UP.search(text) for text in names.values())):
            continue
        width = max(names)
        known = _named([names.get(n, "") for n in range(1, width + 1)], profile)
        uses = {item["index"] + 1: field for field, items in known.items() for item in items
                if type(item.get("index")) is int}
        given = set(uses.values())
        amounts = {n for n, field in uses.items() if field in table_import._MODEL_COVERS["amount"]}
        times = {n for n, field in uses.items() if field == "trade_time"}
        if (bool(amounts) == bool(times) or len(given) < 4
                or not (given & _MOVES or given & _OTHER_SIDE and given & _ENTRY)):
            continue
        body = [cells for below, cells in written.items() if below > number and cells != names]
        entries = [cells for cells in body if len(cells) * 2 >= len(names)]

        def formed(column, form):
            texts = [cells[column] for cells in entries if cells.get(column)]
            return bool(texts) and sum(map(form, texts)) >= _FORMED * len(texts) and len(texts) * 2 >= len(entries)

        def other_day(column):
            """合同签订日期, 约定还款日, 统计日期 over bare dates: a list of contracts, of instalments, of months."""
            return (_LIST_DAY.search(names[column])
                    and all(table_import._date_only(cells[column]) for cells in entries if dated(cells.get(column) or "")))

        missing = dated if amounts else money
        if (not entries or not all(formed(n, dated) for n in times)
                or not any(formed(n, money) for n in amounts) and amounts
                or not any(formed(n, missing) for n in names if n not in uses
                           and not import_queue._private_identity(names[n])
                           and not (amounts and other_day(n)))):
            continue
        fits.append((number, names))
    if not fits or any(names != fits[0][1] for _number, names in fits):
        return None
    number, names = fits[0]
    if any(table_import.other_heading(cells.values(), names.values()) for line, cells in written.items() if line > number):
        return None
    if any(not _title_or_note(text) for line, cells in written.items() if line < number for text in cells.values()):
        return None
    return number


def staged(scope, headings, reading, column, value, parser, *, opened=False):
    """What is kept of one settled reading: positions, the word and digests, no cell value."""
    from . import import_queue

    return {"kind": KIND, "version": 1, "reading": reading, "column": column, "value": value,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "header_sha256": import_queue._header_digest(headings),
            "proof": {"kind": KIND, "parser": parser, **(
                {"version": OPEN_HEADER_VERSION if opened else HEADER_VERSION} if reading == HEADER else
                {"version": DAY_VERSION if reading == DAY else VERSION, "policy": import_balance_proof.POLICY})}}
