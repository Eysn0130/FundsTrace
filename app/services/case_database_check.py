"""The statement check of the read-only case database (default deny).

DuckDB parses the statement into its syntax tree (``json_serialize_sql``, which
serializes SELECT only). The tree must hold exactly one statement, and every
node in it must be of a kind listed here: tables only the snapshot's own,
unqualified; functions only the listed ones, unqualified; no table function,
parameter, lambda, sample, time travel or recursive common table expression.
What then runs is written from that tree, and only if it reads back as the same
tree (``execute``): never the text as given, so what was checked is what executes.

This is the second layer. The snapshot itself is locked (no external access,
no setting change), so a gap here still cannot reach a file, the environment
or another database.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import duckdb

# Expression classes.
_CLASSES = frozenset({
    "COLUMN_REF", "CONSTANT", "FUNCTION", "WINDOW", "OPERATOR", "COMPARISON", "CONJUNCTION",
    "BETWEEN", "CASE", "CAST", "COLLATE", "SUBQUERY", "STAR", "TYPE", "POSITIONAL_REFERENCE",
})
# Classless nodes: query nodes, table references, result modifiers, orders, and the
# type descriptions a cast carries.
_TYPES = frozenset({
    "SELECT_NODE", "SET_OPERATION_NODE", "CTE_NODE",
    "BASE_TABLE", "JOIN", "SUBQUERY", "EXPRESSION_LIST", "EMPTY",
    "ORDER_MODIFIER", "LIMIT_MODIFIER", "DISTINCT_MODIFIER", "LIMIT_PERCENT_MODIFIER",
    "ORDER_DEFAULT", "ASCENDING", "DESCENDING",
    "DECIMAL_TYPE_INFO", "STRING_TYPE_INFO", "GENERIC_TYPE_INFO", "LIST_TYPE_INFO",
    "STRUCT_TYPE_INFO", "ARRAY_TYPE_INFO",
})
# Scalar, aggregate and window functions a ledger question needs. Nothing that reads
# a setting, a file, the clock (age with one argument reads it), randomness, the catalog or a variable,
# nor list_aggr (it calls an aggregate by its name given as text, past this list).
FUNCTIONS = frozenset("""
+ - * / // % ** ^ || ~~ !~~ ~~* !~~* ~~~ !~~~ & | << >> ~ @
abs ceil ceiling floor round trunc sign mod greatest least isnan isfinite isinf
lower upper lcase ucase length strlen length_grapheme char_length character_length octet_length
substr substring substring_grapheme left right left_grapheme right_grapheme trim ltrim rtrim
replace translate concat concat_ws contains starts_with ends_with prefix suffix instr strpos position
lpad rpad repeat reverse split_part string_split str_split array_to_string
regexp_matches regexp_full_match regexp_extract regexp_replace regexp_split_to_array
like_escape ilike_escape not_like_escape not_ilike_escape ascii chr unicode ord
format printf to_base hex unhex md5 sha256 hash nfc_normalize strip_accents
date_part datepart extract date_trunc datetrunc date_diff datediff date_sub datesub date_add
strftime strptime try_strptime year month day hour minute second millisecond microsecond
dayofweek dayofmonth dayofyear weekday week weekofyear isodow yearweek quarter epoch epoch_ms
make_date make_time make_timestamp last_day monthname dayname time_bucket
to_years to_months to_weeks to_days to_hours to_minutes to_seconds to_milliseconds to_microseconds
coalesce ifnull nullif if iif typeof
count count_star sum avg mean min max first last any_value arbitrary string_agg group_concat listagg
list array_agg arg_min arg_max argmin argmax min_by max_by median mode quantile quantile_cont quantile_disc
stddev stddev_samp stddev_pop var_samp var_pop variance bool_and bool_or count_if countif sumkahan fsum
approx_count_distinct product histogram entropy kurtosis skewness
row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value
list_value list_pack array_value struct_pack row list_extract list_element array_extract
list_contains list_has array_contains len array_length list_distinct list_sort list_reverse_sort
list_unique list_slice array_slice unnest
""".split())


TOO_DEEP = "语句太长或嵌套太深，请拆成几次查，或者用 in 代替一长串 or。"


class Rejected(Exception):
    """The statement is refused before it runs; ``code`` is stable, the message is for the model."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Checked:
    tree: str
    tables: tuple
    ordered: bool
    partial_time: bool = False  # A canvas filter can list proved matches with an explicit precision warning.
    window_bounds: tuple = ()  # Display-only MIN/MAX columns computed as pairs of inclusive bounds.


def _parsed(connection, sql):
    return json.loads(connection.execute("select json_serialize_sql(?)", [sql]).fetchone()[0])


def _shape(node):
    """A tree without the places its parts were written at, and whether a function was written as an operator: the
    engine writes `like … escape` as the function it is."""
    if isinstance(node, dict):
        return {key: _shape(value) for key, value in node.items()
                if key not in ("query_location", "query_location_length", "is_operator")}
    return [_shape(value) for value in node] if isinstance(node, list) else node


def execute(connection, checked, within=None):
    """Run a checked statement. `within` is a fixed statement of the program's own whose one subquery, written
    `(select 1)`, it takes the place of.

    It runs as the connection's own statement, so that `interrupt` ends it. The engine's function that runs a tree
    does so on a connection of its own, which no interruption reaches. The text is the engine's own writing of the
    checked tree, and runs only if it reads back, whole and in its place, as exactly that tree."""
    expected = json.loads(checked.tree)
    try:
        inner = text = connection.execute("select json_deserialize_sql(?)", [checked.tree]).fetchone()[0]
        if within is not None:
            text, outer = within.replace("(select 1)", f"({inner})"), _parsed(connection, within)
            outer["statements"][0]["node"]["from_table"]["subquery"] = expected["statements"][0]
            expected = outer
        same = _shape(_parsed(connection, text)) == _shape(expected)
    except RecursionError:
        raise Rejected("too_deep", TOO_DEEP) from None
    except (duckdb.InvalidInputException, duckdb.ParserException, duckdb.SerializationException) as error:
        if "nesting depth" in str(error):
            raise Rejected("too_deep", TOO_DEEP) from None
        same = False
    if not same:
        raise Rejected("rewrite", "这条语句不能按检查过的样子执行，请换一种写法，例如不用 VALUES 和带引号的字段名。")
    names = [row[0].lower() for row in connection.execute("describe " + inner).fetchall()]
    if twice := sorted({name for name in names if names.count(name) > 1}):
        raise Rejected("columns", f"结果里有重名的列：{'、'.join(twice)}。请用 as 起不同的名字。")
    return connection.execute(text)


def _unqualified(node, *, catalog, schema):
    path = (node.get("qualified_name") or {}).get("path")
    return not node.get(catalog) and not node.get(schema) and (path is None or len(path) == 1)


def check(connection, sql, tables, reserved=frozenset()):
    """`_check`, for a statement of any depth."""
    try:
        return _check(connection, sql, tables, reserved)
    except RecursionError:
        raise Rejected("too_deep", TOO_DEEP) from None


def _check(connection, sql, tables, reserved):
    """Check one statement against the snapshot's ``tables``; ``reserved`` names the catalog's
    built-in views and tables a common table expression may not shadow."""
    if not isinstance(sql, str) or not sql.strip():
        raise Rejected("empty", "请提供一条 SELECT 查询。")
    if len(sql) > 8000:
        raise Rejected("too_long", "查询语句过长（上限 8000 字）。")
    text = connection.execute("select json_serialize_sql(?)", [sql]).fetchone()[0]
    tree = json.loads(text)
    if tree.get("error"):
        reason = str(tree.get("error_message") or "")[:300]
        raise Rejected("not_select", "只接受一条 SELECT 查询，且须能被解析。" + (f"解析器说：{reason}" if reason else ""))
    statements = tree.get("statements") or []
    if len(statements) != 1:
        raise Rejected("statements", "一次只接受一条 SELECT 查询。")
    allowed = {name.lower() for name in tables}
    ctes = set()
    used = set()

    def names_of_ctes(node):
        if isinstance(node, dict):
            for entry in (node.get("cte_map") or {}).get("map") or []:
                name = str(entry.get("key", "")).lower()
                if name in reserved and name not in allowed:
                    raise Rejected("cte_name", f"子查询名 {name} 与内置对象重名，请换一个名字。")
                ctes.add(name)
            for value in node.values():
                names_of_ctes(value)
        elif isinstance(node, list):
            for value in node:
                names_of_ctes(value)

    def visit(node):
        if isinstance(node, list):
            for value in node:
                visit(value)
            return
        if not isinstance(node, dict):
            return
        kind = node.get("class")
        if kind is not None:
            if kind not in _CLASSES:
                raise Rejected("expression", f"不支持的表达式：{kind}。")
            if kind in ("FUNCTION", "WINDOW"):
                name = str(node.get("function_name", "")).lower()
                if name not in FUNCTIONS or not _unqualified(node, catalog="catalog", schema="schema"):
                    raise Rejected("function", f"不允许的函数：{name or '?'}。")
        elif "type" in node and isinstance(node["type"], str):
            shape = node["type"]
            if shape not in _TYPES:
                raise Rejected("node", f"不支持的查询成分：{shape}。")
            if shape == "BASE_TABLE":
                name = str(node.get("table_name", "")).lower()
                if not _unqualified(node, catalog="catalog_name", schema="schema_name"):
                    raise Rejected("qualified", "只能直接写表名，不能带库名或模式名。")
                if node.get("at_clause") is not None:
                    raise Rejected("time_travel", "不支持按时间点读表。")
                if name not in allowed and name not in ctes:
                    raise Rejected("table", f"只能查询 {('、'.join(tables))}，不能查询 {name}。")
                if name in allowed:
                    used.add(name)
            if node.get("sample") is not None:
                raise Rejected("sample", "不支持抽样，结果须可重放。")
        for value in node.values():
            visit(value)

    statement = statements[0]
    names_of_ctes(statement)
    visit(statement)
    modifiers = (statement.get("node") or {}).get("modifiers") or []
    ordered = any(m.get("type") == "ORDER_MODIFIER" for m in modifiers if isinstance(m, dict))
    return Checked(text, tuple(sorted(used)), ordered)
