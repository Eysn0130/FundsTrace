"""What a region's own arithmetic settles about its money units and day/month order.

A heading can name a unit the reader does not know, and a column of dates can
leave open which part is the day. Both are facts about one column of one
region, and the balance equation can state them exactly: only one scale makes
every step close, and only one date order never runs against the closed chain.
Everything the balance-chain rule asks of a region (`import_balance_proof`:
steps, distinct amounts, movements both ways, one order) is asked here too.
What it cannot single out stays open for the 2+1 and the user.

A settled reading is frozen into the session (`import_column_decision`),
replayed by every parse (`table_import.region_readings`) and computed again
over the retained original before it is frozen. It never overrides a unit or
an order the source states: the parser refuses that.
"""
from decimal import Decimal
from itertools import product
import re
import unicodedata

from ... import import_balance_proof, table_import, table_time_formats

KIND = "region_reading"
VERSION = "region-reading-balance-v1"
UNIT, DAY = "unit", "day_order"
_WORDS = {Decimal("0.01"): "分", Decimal("0.1"): "角", Decimal(1): "元", Decimal(1000): "千元", Decimal(10000): "万元"}
# A heading's bracket that only announces a unit without naming one.
_NEUTRAL = frozenset({"单位", "计量单位", "金额单位", "货币单位"})
_CURRENCY = re.compile(r"[币圆镑盾铢]|[美欧日港澳加]元|卢[布比]|法郎|比索|[a-z]{3}")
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


def _currency_known(region, roles, column):
    """Whether a scale is all the heading leaves open. A closed chain proves a scale, never a currency:
    dollars close with dollars. So the heading must name nothing but the word for a unit, or every row
    must state its currency in a decided column while the heading names none."""
    named = re.search(r"[(\[]([^()\[\]]*)[)\]]\s*$", unicodedata.normalize("NFKC", region.headings.get(column, "")))
    word = table_import._norm(named[1]) if named else ""
    if word in _NEUTRAL:
        return True
    if not word or table_import._source_currency(word.upper()) in table_import._ISO_CURRENCIES or _CURRENCY.search(word):
        return False
    cells = region.cells.get(roles.get("currency"), ())
    return bool(cells) and all(text and table_import._source_currency(text.strip()) in table_import._ISO_CURRENCIES
                               for text in cells)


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


def settle(region, profile, readings=()):
    """[(reading, column, value)] the region's balance chain singles out."""
    if not region or not region.rows:
        return []
    roles = _roles(region)
    combination = _combination(roles)
    if combination is None:
        return []
    known = stated(readings, region.member_path, region.header_row, UNIT)
    factors, unread = {}, []
    for column in (roles[name] for name in _MONEY if name in roles):
        factor = (table_import._UNIT[known[column]] if column in known
                  else table_import._header_parts(region.headings.get(column, ""), profile)[1])
        factors[column] = factor
        if factor is None:
            unread.append(column)
    found = []
    if unread:
        if not all(_currency_known(region, roles, column) for column in unread):
            return []
        if len(unread) == len(factors):
            # No column anchors the scale: every common factor closes alike.
            return []
        closing = [scales for scales in product(_WORDS, repeat=len(unread))
                   if _prove(region, roles, combination, {**factors, **dict(zip(unread, scales))})]
        if len(closing) != 1:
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
    return [(DAY, column, fits[0])] if len(fits) == 1 else []


def staged(scope, headings, reading, column, value):
    """What is kept of one settled reading: positions, the word and digests, no cell value."""
    from . import import_queue

    return {"kind": KIND, "version": 1, "reading": reading, "column": column, "value": value,
            "scope": {key: scope[key] for key in ("source_sha256", "member_path", "header_row",
                                                  "region_last_row", "preview_revision")},
            "header_sha256": import_queue._header_digest(headings),
            "proof": {"kind": KIND, "version": VERSION, "policy": import_balance_proof.POLICY}}
