"""Refuse a total that would mix currencies or count one payment twice.

The canvas Agent writes its own SELECT. A sum of `amount` over a case with two currencies, or over both
ledgers of one folded payment, runs without an error and reads like an answer. Rather than follow money
through every form SQL has, this lets money be totalled, compared or ranked in one plain form only: a single
SELECT over `ledger_rows` itself, where each group or the condition names one currency. Money in any other
form may be listed, not worked with. `case_db_summary` answers the rest, with each payment counted once.
"""
from functools import lru_cache
import json

from . import case_database

_CURRENCY = {"amount": {"currency"}, "balance": {"currency"}, "fact_amount": {"currency", "fact_currency"}}
_COUNTS = frozenset("count count_star count_if approx_count_distinct".split())
# These give one value of the rows they are asked over, or its place: repeated rows do no harm.
_ONE_OF = frozenset("""max min any_value arbitrary first last arg_max arg_min max_by min_by row_number
    rank dense_rank rank_dense percent_rank cume_dist lag lead first_value last_value nth_value""".split())
# These work on the values of one row.
_ROW = frozenset("""+ - * / // % abs round ceil ceiling floor sign coalesce ifnull nullif greatest least concat || format printf
    to_char strftime trunc""".split())


class _Refused(Exception):
    pass


@lru_cache(maxsize=1)
def _plain_names():
    """Every stored column that is not money. Read on first use: case_database imports this module."""
    return frozenset(name for _, columns in case_database.DESCRIPTIONS.values() for name in columns) - set(_CURRENCY)


def _walk(node):
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from _walk(child)


def _name(node):
    return str(node["column_names"][-1]).lower() if node.get("class") == "COLUMN_REF" else None


def _money(node):
    """The money an expression touches. A name that is no stored column may stand for money, a star or a
    position does."""
    found = set()
    for item in _walk(node):
        if item.get("class") == "COLUMN_REF" and _name(item) not in _plain_names():
            found.add(_name(item))
        elif item.get("class") in ("STAR", "POSITIONAL_REFERENCE"):
            found.add("*")
    return found


def _constant(node):
    value = node.get("literal", node.get("value")) if node.get("class") == "CONSTANT" else None
    value = value.get("text", value.get("value")) if isinstance(value, dict) else value
    return None if value is None else str(value)


def _conjuncts(node):
    if (node or {}).get("type") == "CONJUNCTION_AND":
        return [part for child in node["children"] for part in _conjuncts(child)]
    return [node] if node else []


def _named_currency(condition):
    """The currency columns a condition holds to one constant."""
    names = set()
    for part in _conjuncts(condition):
        if part.get("type") == "COMPARE_EQUAL":
            sides = part["left"], part["right"]
        elif part.get("type") == "COMPARE_IN" and len(part.get("children") or ()) == 2:
            sides = part["children"]
        else:
            continue
        names |= {_name(one) for one, other in (sides, sides[::-1]) if _constant(other) is not None}
    return names & {"currency", "fact_currency"}


def _whole(node):
    """A plain star: every column, under its own name."""
    return node.get("class") == "STAR" and not any(
        node.get(key) for key in ("columns", "expr", "exclude_list", "replace_list", "rename_list", "qualified_exclude_list"))


def _modifiers(node, kind):
    return [item for item in node.get("modifiers") or () if item.get("type") == kind]


def _cut(node):
    return any(item.get("type") in ("LIMIT_MODIFIER", "LIMIT_PERCENT_MODIFIER") or item.get("distinct_on_targets")
               for item in _walk(node))


def _functions(node):
    for item in _walk(node):
        if item.get("class") in ("FUNCTION", "WINDOW"):
            name = str(item.get("function_name", "")).lower()
            # A count over a window has an order of its own.
            if name not in _COUNTS or item["class"] == "WINDOW":
                yield name, item, _money([value for key, value in item.items() if key not in ("filter", "filter_expr")])


def totals(items):
    """Whether these output columns hold a count or a total, not only values of single rows."""
    return any(item.get("class") == "FUNCTION" and str(item.get("function_name", "")).lower() in _COUNTS | {"sum", "avg", "min", "max"}
               for item in _walk(items))


def _plain(node, several, folded):
    """One SELECT over ledger_rows, its aliases replaced by what they stand for."""
    items = [item for item in node["select_list"] if item.get("class") != "STAR"]
    given = {str(item["alias"]).lower(): item for item in items if item.get("alias")}

    met = 0

    def resolved(value, depth=0):
        nonlocal met
        met += 1
        if met > 50_000:
            raise _Refused("form")
        if isinstance(value, list):
            return [resolved(item, depth) for item in value]
        if not isinstance(value, dict):
            return value
        name = _name(value)
        if name in given and name not in _plain_names() and name not in _CURRENCY:
            if depth > 8:
                raise _Refused("form")
            return resolved(given[name], depth + 1)
        return {key: resolved(item, depth) for key, item in value.items()}

    def positioned(expressions):
        for item in expressions:
            number = _constant(item)
            if number is not None and number.isdecimal():
                # A position after a star could be any column.
                stars = [one for one in node["select_list"] if one.get("class") == "STAR"]
                item = stars[0] if stars else node["select_list"][int(number) - 1]
            yield resolved(item)

    items, everything = resolved(items), resolved(node["select_list"])
    if len(node.get("group_sets") or ()) > 1:
        raise _Refused("mixed" if several else "form")
    groups = items if node.get("aggregate_handling") == "FORCE_AGGREGATES" else list(
        positioned(node.get("group_expressions") or ()))
    named = _named_currency(node.get("where_clause"))

    def within_one(money, fixed):
        if not money <= set(_CURRENCY):
            raise _Refused("form")
        if several and any(not _CURRENCY[name] & fixed for name in money):
            raise _Refused("mixed")

    # Each total is to be read beside its currency.
    shown = {_name(item) for item in items} | (
        {"currency", "fact_currency"} if any(_whole(item) for item in node["select_list"]) else set())
    orders = [item["orders"] for item in _modifiers(node, "ORDER_MODIFIER")]
    orders = list(positioned([order["expression"] for group in orders for order in group]))
    rest = {key: value for key, value in node.items() if key not in ("select_list", "modifiers", "from_table", "group_expressions")}
    for name, item, money in _functions([everything, orders, groups, resolved(rest)]):
        if not money or name in _ROW and item["class"] == "FUNCTION":
            continue
        # A window runs across the groups, so only its own partitions divide it.
        parts = item.get("partitions") or () if item["class"] == "WINDOW" else groups
        within_one(money, named | {_name(part) for part in parts} & shown)
        if name not in _ONE_OF and (folded or item.get("distinct")):
            raise _Refused("twice")
    if _cut(node):
        for item in orders:
            within_one(_money(item), named | shown)


def _listed(statement):
    """Any other form: money may be shown and matched for equality, never worked with."""
    if any(item.get("type") == "SET_OPERATION_NODE" or item.get("column_name_alias") or item.get("aliases")
           for item in _walk(statement)):
        raise _Refused("form")
    for name, item, money in _functions(statement):
        if money and not (name in _ROW and item["class"] == "FUNCTION"
                          and sum(bool(_money(part)) for part in item.get("arguments") or item.get("children") or ()) < 2):
            raise _Refused("form")
    # An order inside another query decides which row comes first, with a LIMIT or without.
    last = {id(item) for item in _modifiers(statement, "ORDER_MODIFIER")}
    for item in _walk(statement):
        kind = str(item.get("type", ""))
        if (item.get("class") == "SUBQUERY" and _money(item)
                or kind == "COMPARE_BETWEEN" and _money(item["input"]) and _money([item["lower"], item["upper"]])
                or kind.startswith("COMPARE_") and kind != "COMPARE_EQUAL" and "left" in item
                and _money(item["left"]) and _money(item["right"])
                or kind == "ORDER_MODIFIER" and (id(item) not in last or _cut(statement)) and (
                    _money(item) or any(_constant(order["expression"]) is not None for order in item["orders"]))):
            raise _Refused("form")


def _check(statement, several, folded):
    for item in _walk(statement):
        # A stored name given to something else would make every reading of names below untrue.
        given = [str(item.get("alias") or "").lower()]
        given += [str(entry["key"]).lower() for entry in (item.get("cte_map") or {}).get("map") or ()]
        for alias in given:
            if (alias in _plain_names() or alias in _CURRENCY) and _name(item) != alias:
                raise _Refused("form", alias)
    source = statement.get("from_table") or {}
    nested = [item for item in _walk(statement) if item.get("class") == "SUBQUERY"]
    if (statement["type"] == "SELECT_NODE" and source.get("type") == "BASE_TABLE" and not source.get("column_name_alias")
            and str(source["table_name"]).lower() == "ledger_rows"
            and not (statement.get("cte_map") or {}).get("map") and not any(map(_money, nested))):
        _plain(statement, several, folded)
    else:
        _listed(statement)


def refusal(tree, currencies, folded):
    """Why this checked statement may not run, or None. `currencies` are the ledger's distinct ones and
    `folded` says whether any observation is another record of a payment already counted."""
    statement = json.loads(tree)["statements"][0]["node"]
    if "ledger_rows" not in {str(item.get("table_name", "")).lower() for item in _walk(statement)}:
        return None
    # A source under a column's name hides the whole row behind it.
    hidden = any(str(item.get("alias") or "").lower() in _plain_names() for item in _walk(statement) if "class" not in item)
    if not hidden and not _money(statement):
        return None
    try:
        _check(statement, len(currencies) > 1, folded)
        return None
    except _Refused as refused:
        reason, *taken = refused.args
    except Exception:
        # A form of the tree not met before.
        reason, taken = "form", []
    if reason == "mixed":
        shown = "、".join(value or "未注明" for value in currencies)
        return (f"未执行：本案有 {shown} 多个币种，不同币种的金额不能相加或比大小。"
                "请在 SELECT 和 GROUP BY 中加入 currency 重新查询，并按币种分别答复。")
    if reason == "twice":
        return ("未执行：同一笔款可能有多条记录，直接加总会重复计数。"
                "请改用 case_db_summary，sql 写 SELECT flow_no FROM ledger_rows WHERE 条件，"
                "按需选 by（可按对方、月份、摘要），以返回的 transactions、total 作为笔数和金额。"
                "条件要用到其他表时，先查出 flow_no，再把流水号写进条件。")
    if taken:
        return f"未执行：别名 {taken[0]} 与本案表中的列同名，请换一个别名再查。"
    return ("未执行：金额的合计、比较和排名只能直接查 ledger_rows 一张表，不套子查询、不关联、不合并，"
            "关联条件可写成 WHERE flow_no IN (SELECT flow_no FROM …)。"
            "合计请用 case_db_summary。")
