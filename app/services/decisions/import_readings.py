"""What a region's own arithmetic settles about its money units and day/month order.

A heading can name a unit the reader does not know, and a column of dates can
leave open which part is the day. Both are facts about one column of one
region, and the balance equation can state them exactly: only one scale makes
every step close beside a column whose unit is written, and only one date order
never runs against the closed chain.
Everything the balance-chain rule asks of a region (`import_balance_proof`:
steps, distinct amounts, movements both ways, one order) is asked here too.
What it cannot single out stays open for the 2+1 and the user.

A settled reading is frozen into the session (`import_column_decision`),
replayed by every parse (`table_import.region_readings`) and computed again
over the retained original before it is frozen. It never overrides a unit or
an order the source states: the parser refuses that.
"""
import re
from decimal import Decimal
from itertools import product

from ... import import_balance_proof, table_contracts, table_financial, table_import, table_time_formats

KIND = "region_reading"
VERSION = "region-reading-balance-v1"
UNIT, DAY = "unit", "day_order"
_WORDS = {Decimal("0.01"): "分", Decimal("0.1"): "角", Decimal(1): "元", Decimal(1000): "千元", Decimal(10000): "万元"}
# What the parser calls the scale of a money heading that writes none.
_SILENT = "元/默认基础单位"
_DATED = re.compile(r"\d{4}\D{0,2}\d{1,2}\D{0,2}\d{1,2}")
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


def _prove(region, roles, combination, factors, when=None):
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
        segment=(lambda row: tuple(row.get(key) for key in keys)) if keys else None, when=when,
        timed=lambda _combination: when is not None)


def _silent_beside(region, profile, columns):
    """Whether a money column outside the equation, such as the balance before, writes no unit.
    The same columns the parser checks (`table_import._stated_units`)."""
    names = [region.headings.get(n, "") for n in range(1, max(region.headings, default=0) + 1)]
    found = table_import._candidates(names, profile)
    return any(item.get("unit") == _SILENT and item["index"] + 1 not in columns
               for field in (*table_financial.MONEY_FIELDS, *table_contracts.MONEY_FIELDS)
               for item in found.get(field, ()) if "index" in item)


def settle(region, profile, readings=()):
    """[(reading, column, value)] the region's balance chain singles out."""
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
    clock = roles.get("trade_time")
    if clock is not None and clock not in stated(readings, region.member_path, region.header_row, DAY):
        found += _day_order(region, roles, combination, factors, clock)
    return found


def _day_order(region, roles, combination, factors, column):
    parts = [table_time_formats.day_month_parts(str(text or "").strip()) for text in region.cells[column]]
    # Every date of the column must be open: one that proves its order has already decided it.
    if not all(parts) or any(max(pair) > 12 for pair in parts):
        return []

    def when(order):
        return lambda row: table_import._time(row.get(column), day_month=order)

    if _prove(region, roles, combination, factors) is None:
        return []
    fits = [order for order in ("dmy", "mdy") if _prove(region, roles, combination, factors, when(order))]
    if len(fits) != 1 or _dated_otherwise(region, column, *fits):
        return []
    return [(DAY, column, fits[0])]


def _dated_otherwise(region, column, order):
    """Whether another column of a row states the very day the refused order reads there.
    The chain orders the postings, and a date of trade can lie before its posting."""
    chosen, refused = [[table_import._time(text, day_month=each) for text in region.cells[column]]
                       for each in (order, "mdy" if order == "dmy" else "dmy")]
    for other, texts in region.cells.items():
        if other == column:
            continue
        for text, taken, left in zip(texts, chosen, refused):
            if text and _DATED.search(str(text)) and (day := table_import._time(str(text).strip())):
                if str(day)[:10] == str(left)[:10] != str(taken)[:10]:
                    return True
    return False


def staged(scope, headings, reading, column, value):
    """What is kept of one settled reading: positions, the word and digests, no cell value."""
    from . import import_queue

    return {"kind": KIND, "version": 1, "reading": reading, "column": column, "value": value,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "header_sha256": import_queue._header_digest(headings),
            "proof": {"kind": KIND, "version": VERSION, "policy": import_balance_proof.POLICY}}
