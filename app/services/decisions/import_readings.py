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
UNIT, DAY = "unit", "day_order"
DAY_VERSION = "region-day-order-balance-v1"
# Without a second witness: how many places must tell the readings apart, over how many months.
DAY_PLACES, DAY_MONTHS = 5, 3
# A posting, value or booking date of the same row lies within days of its date of trade. The two
# readings of one date are four weeks apart at least, so a date cannot stand near both.
_NEAR_DAYS = 5
_WITNESS_ROWS = 3
_WORDS = {Decimal("0.01"): "分", Decimal("0.1"): "角", Decimal(1): "元", Decimal(1000): "千元", Decimal(10000): "万元"}
# What the parser calls the scale of a money heading that writes none.
_SILENT = "元/默认基础单位"
_MONEY = ("amount", "income_amt", "expense_amt", "balance")


def stated(readings, member_path, header_row, kind):
    """{column: value} already frozen for one region."""
    return {item["column"]: item["value"] for item in readings if item["reading"] == kind
            and (item["member_path"], item["header_row"]) == (member_path, header_row)}


def parse_input(readings):
    """The frozen readings as `table_import.region_readings` takes them, or None."""
    found = {}
    for item in readings:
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


def settle(region, profile, readings=(), booked=None):
    """[(reading, column, value)] the region's balance chain singles out.

    `booked` holds the days the case already has for its rows (`booked_days`)."""
    if not region or not region.rows:
        return []
    roles = _roles(region)
    combination = _combination(roles)
    if combination is None:
        return []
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
                return []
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
            return []
        closing = [scales for scales in product(_WORDS, repeat=len(unread))
                   if _prove(region, roles, combination, {**factors, **dict(zip(unread, scales))})]
        if len(closing) != 1:
            return []
        if any(scale != 1 for scale in closing[0]) and (silent or _silent_beside(region, profile, factors)):
            # Beside a column on another scale, a heading that writes no unit is no longer yuan by default.
            return []
        factors.update(zip(unread, closing[0]))
        found = [(UNIT, column, _WORDS[scale]) for column, scale in zip(unread, closing[0])]
    dated = roles.get("trade_time")
    if dated is not None and dated not in stated(readings, region.member_path, region.header_row, DAY):
        if order := _day_order(region, roles, combination, factors, dated, booked):
            found.append((DAY, dated, order))
    return found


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


def _witness(region, column, order, days, booked):
    """Whether something other than the chain speaks for `order`: True, False where anything speaks
    against it, else None. `days` holds each row's day under both orders."""
    other, votes = "mdy" if order == "dmy" else "dmy", []

    def beside(stated):
        # Rows whose two readings are one day speak for neither.
        told = [(index, day) for index, day in stated if day and days[order][index] != days[other][index]]
        near = {each: sum(abs((days[each][index] - day).days) <= _NEAR_DAYS for index, day in told) for each in days}
        if near[other]:
            votes.append(False)
        elif near[order] >= _WITNESS_ROWS and near[order] * 2 >= len(told):
            votes.append(True)

    for place, texts in region.cells.items():
        proven = proven_order(texts) if place != column else "both"
        if proven == "both":
            continue
        if proven:
            votes.append(proven == order)  # one table writes its dates one way
        beside((index, _day(text, proven)) for index, text in enumerate(texts) if text)
    beside((booked or {}).items())
    for start, end in _periods(region):
        inside = {each: all(start <= day <= end for day in days[each]) for each in days}
        if not inside[order]:
            votes.append(False)
        elif not inside[other]:
            votes.append(True)
    return all(votes) if votes else None


def _day_order(region, roles, combination, factors, column, booked):
    """The day/month order of one wholly undecided date column, or None."""
    texts = [str(text or "").strip() for text in region.cells.get(column, ())]
    parts = [table_time_formats.day_month_parts(text) for text in texts]
    if not all(parts) or any(max(pair) > 12 for pair in parts):
        return None
    stamps = {order: [table_import._time(text, day_month=order) for text in texts] for order in ("dmy", "mdy")}
    if any(stamp is None for each in stamps.values() for stamp in each):
        return None
    proof = _prove(region, roles, combination, factors)
    if proof is None:
        return None
    keys, last = [roles[name] for name in ("self_account", "currency") if name in roles], {}
    back, places = {"dmy": 0, "mdy": 0}, {"dmy": [], "mdy": []}
    for index in range(len(texts)) if proof.order == "forward" else reversed(range(len(texts))):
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
    [order] = fits
    witness = _witness(region, column, order, {each: [stamp.date() for stamp in stamps[each]] for each in stamps}, booked)
    many = len(places[order]) >= DAY_PLACES and len(set(places[order])) >= DAY_MONTHS
    return order if witness or witness is None and many else None


def booked_days(case_id, region):
    """{row index: day} of the rows this case already holds from another source under the same
    account, amount and balance, where that source stated its days itself."""
    from ... import db

    roles = _roles(region)
    combination = _combination(roles)
    account = roles.get("self_account")
    if combination is None or account is None:
        return {}
    rows = {}
    for index, text in enumerate(region.cells[account]):
        amounts = [value for column in (combination.amount, combination.income, combination.expense) if column is not None
                   and (value := _scaled(region.cells[column][index], Decimal(1)))]
        balance = _scaled(region.cells[combination.balance][index], Decimal(1))
        if (key := account_keys.spelling_key(text)) and len(amounts) == 1 and balance is not None:
            rows.setdefault((key, abs(amounts[0]), balance), []).append(index)
    accounts = {key[0] for key in rows}
    if not accounts:
        return {}
    known = db.q_raw("""select distinct self_account from flows where case_id=? and self_account is not null""", [int(case_id)])
    written = [row["self_account"] for row in known if account_keys.spelling_key(row["self_account"]) in accounts]
    if not written:
        return {}
    inferred = {row["batch"] for row in db.q_raw("""select json_extract_string(result_json, '$.batch_id') as batch
                    from import_sessions where case_id=? and result_json like '%"day_order"%'""", [int(case_id)])}
    held = {}
    for row in db.q_raw(f"""select batch_id, self_account, amount, balance, trade_time from flows where case_id=?
                            and self_account in ({",".join("?" * len(written))}) and balance is not null
                            and trade_time is not null""", [int(case_id), *written]):
        if str(row["batch_id"]) not in inferred:
            key = (account_keys.spelling_key(row["self_account"]), abs(Decimal(str(row["amount"]))), Decimal(str(row["balance"])))
            held.setdefault(key, set()).add(dt.date.fromisoformat(str(row["trade_time"])[:10]))
    return {places[0]: next(iter(days)) for key, places in rows.items()
            if len(places) == 1 and len(days := held.get(key, ())) == 1}


def staged(scope, headings, reading, column, value):
    """What is kept of one settled reading: positions, the word and digests, no cell value."""
    from . import import_queue

    return {"kind": KIND, "version": 1, "reading": reading, "column": column, "value": value,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "header_sha256": import_queue._header_digest(headings),
            "proof": {"kind": KIND, "version": DAY_VERSION if reading == DAY else VERSION, "policy": import_balance_proof.POLICY}}
