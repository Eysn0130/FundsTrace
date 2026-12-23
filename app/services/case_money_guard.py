"""Refuse a total that would mix currencies or count one payment twice.

The canvas Agent writes its own SELECT. A sum of `amount` over a case with two currencies, or over both
ledgers of one folded payment, runs without an error and reads like an answer. The statement's checked
syntax tree shows both, so the program refuses it and names the way to ask again. It is asked only of
statements that aggregate money. When in doubt it refuses: a second query costs a moment, a wrong total
costs the case.
"""
import json

_TOTALS = frozenset("sum avg mean fsum sumkahan median quantile quantile_cont quantile_disc product".split())
_EXTREMES = frozenset("max min arg_max arg_min argmax argmin max_by min_by".split())
_MONEY = frozenset({"amount", "balance", "fact_amount"})
_CURRENCY = frozenset({"currency", "fact_currency"})
# Counts and positions of the snapshot's tables: a total of these is not money.
_PLAIN = frozenset({"records", "record_no", "flow_no", "src_row", "header_row", "kept_flow_no", "time", "utc_time",
                    "source_time", "first_time", "last_time", "trade_no"})


def _children(node):
    return node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()


def _walk(node, *, inside=True):
    """Every dict of this query's own expressions. With inside=False, not those of a nested query."""
    if isinstance(node, dict):
        yield node
        if not inside and node.get("type") in ("SELECT_NODE", "SET_OPERATION_NODE"):
            return
    for child in _children(node):
        yield from _walk(child, inside=inside)


def _column(node):
    names = node.get("column_names") if isinstance(node, dict) and node.get("class") == "COLUMN_REF" else None
    return str(names[-1]).lower() if names else None


def _columns(node):
    return {name for item in _walk(node) if (name := _column(item))}


def _one_currency(condition):
    """Whether the condition holds for the rows of one named currency only."""
    if not isinstance(condition, dict):
        return False
    kind = condition.get("type")
    if kind == "CONJUNCTION_AND":
        return any(map(_one_currency, condition["children"]))
    if kind == "COMPARE_EQUAL":
        sides = condition["left"], condition["right"]
    elif kind == "COMPARE_IN" and len(condition["children"]) == 2:
        sides = condition["children"]
    else:
        return False
    return any(_column(a) in _CURRENCY and b.get("class") == "CONSTANT" for a, b in (sides, sides[::-1]))


def _source_one_currency(source, ctes, seen=()):
    if not isinstance(source, dict):
        return False
    kind = source.get("type")
    if kind == "SUBQUERY":
        return _query_one_currency((source.get("subquery") or {}).get("node"), ctes, seen)
    if kind == "BASE_TABLE":
        name = str(source.get("table_name", "")).lower()
        return name in ctes and name not in seen and _query_one_currency(ctes[name], ctes, (*seen, name))
    if kind == "JOIN":
        # Only the side that carries the money matters, and it is not known which: both, or a side of no money.
        sides = [source.get("left"), source.get("right")]
        return any(_source_one_currency(side, ctes, seen) for side in sides) and all(
            _source_one_currency(side, ctes, seen) or str(side.get("table_name", "")).lower() not in ("ledger_rows", *ctes)
            and side.get("type") == "BASE_TABLE" for side in sides)
    return False


def _query_one_currency(node, ctes, seen=()):
    return (isinstance(node, dict) and node.get("type") == "SELECT_NODE"
            and (_one_currency(node.get("where_clause")) or _source_one_currency(node.get("from_table"), ctes, seen)))


def _aggregates(node):
    own = {key: value for key, value in node.items() if key not in ("from_table", "cte_map")}
    for item in _walk(list(own.values()), inside=False):
        if item.get("class") in ("FUNCTION", "WINDOW"):
            name = str(item.get("function_name", "")).lower()
            if name in _TOTALS or name in _EXTREMES:
                columns = _columns(item.get("arguments") or item.get("children"))
                if columns - _PLAIN - _CURRENCY:
                    yield name, columns, item


def _argument_one_currency(item):
    if _one_currency(item.get("filter") or item.get("filter_expr")):
        return True
    cases = [n for n in _walk(item.get("arguments") or item.get("children")) if n.get("class") == "CASE"]
    return any(all(_one_currency(check.get("when_expr")) for check in case["case_checks"])
               and (case.get("else_expr") or {}).get("class") == "CONSTANT" for case in cases)


def refusal(tree, currencies, folded):
    """Why this checked statement may not run, or None. `currencies` are the ledger's distinct ones and
    `folded` says whether any observation is another record of a payment already counted."""
    statement = json.loads(tree)["statements"][0]["node"]
    if not _columns(statement) & _MONEY:
        return None
    ctes = {str(entry["key"]).lower(): (entry["value"].get("query_node") or entry["value"].get("query") or {})
            for node in _walk(statement) for entry in (node.get("cte_map") or {}).get("map") or []}
    # A node under "query" may hold the select one level down.
    ctes = {name: node.get("node", node) for name, node in ctes.items()}
    distinct = "fact_key" in _columns(statement)
    for node in _walk(statement):
        if node.get("type") != "SELECT_NODE":
            continue
        # A currency listed beside an aggregate is grouped by: the engine refuses it otherwise.
        listed = any(_column(item) in _CURRENCY for item in [*node.get("select_list", ()), *node.get("group_expressions", ())])
        for name, _, item in _aggregates(node):
            # A window lists its currency per row without dividing the total by it.
            divided = (any(_column(p) in _CURRENCY for p in item.get("partitions") or ())
                       if item["class"] == "WINDOW" else listed)
            if len(currencies) > 1 and not (divided or _argument_one_currency(item) or _query_one_currency(node, ctes)):
                shown = "、".join(value or "未注明" for value in currencies)
                return (f"未执行：本案有 {shown} 多个币种，不同币种的金额不能相加或比大小。"
                        "请在 SELECT 和 GROUP BY 中加入 currency 重新查询，并按币种分别答复。")
            if folded and name in _TOTALS and not distinct:
                return ("未执行：本案有同一笔款的多条记录，直接加总会重复计数。"
                        "请改用 case_db_summary，sql 写 SELECT flow_no FROM ledger_rows WHERE 条件，"
                        "以返回的 transactions、total 作为笔数和金额。")
    return None
