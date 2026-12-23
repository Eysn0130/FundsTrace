"""Refuse a total that would mix currencies or count one payment twice.

The canvas Agent writes its own SELECT. A sum of `amount` over a case with two currencies, or over both
ledgers of one folded payment, runs without an error and reads like an answer. This follows every money
column through the statement's checked syntax tree and lets a total, an extreme or a ranking run only where
it is shown to stay within one currency and, for a total, to meet each payment once. What it cannot follow
it refuses, naming the way to ask again: a second query costs a moment, a wrong total costs the case.
"""
import json
from typing import NamedTuple

from . import case_database

_MONEY = frozenset({"amount", "balance", "fact_amount"})
_CURRENCY = frozenset({"currency", "fact_currency"})
# These give one value of the rows they are asked over, or its place: repeated rows do no harm.
_ONE_OF = frozenset("""max min any_value arbitrary first last mode arg_max arg_min argmax argmin max_by min_by row_number
    rank dense_rank rank_dense percent_rank cume_dist ntile lag lead first_value last_value nth_value""".split())
_COUNTS = frozenset("count count_star count_if approx_count_distinct regr_count".split())
# These work on the values of one row.
_ROW = frozenset("""+ - * / // % abs round ceil ceiling floor sign coalesce ifnull nullif greatest least if concat || format
    printf to_char strftime trunc""".split())


class Refused(Exception):
    pass


class _Column(NamedTuple):
    kind: str = "plain"  # plain, currency, key or money
    # Whose currency it is: a mark shared with the currency column of the same record, ("=", name) once it is
    # limited to one currency, or None when that cannot be told.
    mark: object = None
    once: bool = False  # Each payment appears at most once.
    name: str = ""


_UNKNOWN = _Column("money")


class _Scope(NamedTuple):
    sources: list  # (alias, {name: _Column} or None when unknown)
    outer: "_Scope | None"
    items: list
    fixed: set  # The marks whose currency is one for each group.


def _constant(node):
    literal = node.get("literal") if isinstance(node, dict) and node.get("class") == "CONSTANT" else None
    if literal is None and isinstance(node, dict) and node.get("class") == "CONSTANT":
        literal = (node.get("value") or {}).get("value")
    return literal.get("text") if isinstance(literal, dict) else literal


def _inner(entry):
    """A select under "node", "query_node" or "query", whichever this engine writes."""
    while isinstance(entry, dict) and "type" not in entry:
        entry = entry.get("query_node") or entry.get("query") or entry.get("node")
    return entry


def _expressions(node):
    """The expressions directly below one, whatever its class calls them."""
    if isinstance(node, list):
        for item in node:
            yield from _expressions(item)
    elif isinstance(node, dict):
        if "class" in node:
            yield node
        else:
            yield from _expressions(list(node.values()))


def _below(node):
    return list(_expressions([value for value in node.values() if isinstance(value, (dict, list))]))


def _conjuncts(node):
    if isinstance(node, dict) and node.get("type") == "CONJUNCTION_AND":
        for child in node["children"]:
            yield from _conjuncts(child)
    elif isinstance(node, dict) and node:
        yield node


class _Reader:
    def __init__(self, several, folded):
        self.several, self.folded = several, folded
        self.same, self.named, self.marks = {}, {}, 0

    # -- whose currency

    def mark(self):
        self.marks += 1
        return self.marks

    def root(self, mark):
        while mark in self.same:
            mark = self.same[mark]
        return ("=", self.named[mark]) if mark in self.named else mark

    def mixed(self):
        if self.several:
            raise Refused("mixed")

    def alike(self, parts):
        """Money of one row or one group put together: all of one currency."""
        parts = [part._replace(mark=self.root(part.mark)) for part in parts]
        if len({part.mark for part in parts}) > 1:
            self.mixed()
        return [parts[0]._replace(once=all(part.once for part in parts))] if parts else []

    # -- names

    def find(self, names, scope):
        names = [str(name).lower() for name in names]
        *table, name = names[-2:]
        inner = scope
        while scope is not None:
            sources = [columns for alias, columns in scope.sources if not table or alias == table[0]]
            if any(columns is None for columns in sources):
                return _UNKNOWN
            found = [columns[name] for columns in sources if name in columns]
            if found:
                return found[0]
            scope = scope.outer
        for item in inner.items if not table else ():
            if str(item.get("alias", "")).lower() == name:
                return self.column({**item, "alias": ""}, inner._replace(items=[]))
        return _UNKNOWN

    def column(self, node, scope):
        """What one listed expression gives: a stored column as it is, or a value worked out."""
        if node.get("class") == "COLUMN_REF":
            return self.find(node["column_names"], scope)
        parts = self.alike(self.money(node, scope))
        return parts[0]._replace(name="") if parts else _Column()

    # -- expressions: the money in each, checked on the way

    def money(self, node, scope):
        kind = node.get("class")
        if kind == "COLUMN_REF":
            column = self.find(node["column_names"], scope)
            return [column] if column.kind == "money" else []
        if kind in ("STAR", "POSITIONAL_REFERENCE"):
            return [_UNKNOWN]
        if kind == "SUBQUERY":
            for child in _expressions(node.get("child") or []):
                self.money(child, scope)
            # What the nested query fixes holds there only.
            kept = dict(self.same), dict(self.named)
            columns = self.select(_inner(node["subquery"]), scope, self.ctes)
            found = [column._replace(mark=self.root(column.mark)) for _, column in columns if column.kind == "money"]
            self.same, self.named = kept
            return found if node.get("subquery_type") == "SCALAR" else []
        if kind in ("FUNCTION", "WINDOW"):
            return self.function(node, scope)
        if kind == "CASE":
            parts = self.money(node["else_expr"], scope) if node.get("else_expr") else []
            for check in node["case_checks"]:
                self.money(check["when_expr"], scope)
                parts += self.limited(self.money(check["then_expr"], scope), check["when_expr"], scope)
            return self.alike(parts)
        parts = self.alike([part for child in _below(node) for part in self.money(child, scope)])
        return parts if kind in ("CAST", "COLLATE") or node.get("type") == "OPERATOR_COALESCE" else []

    def function(self, node, scope):
        name = str(node.get("function_name", "")).lower()
        window = node["class"] == "WINDOW"
        arguments = [part for child in _expressions(node.get("arguments") or node.get("children") or [])
                     for part in self.money(child, scope)]
        order = [part for child in _expressions([node.get("orders") or [], node.get("order_bys") or [],
                                                 node.get("arg_orders") or []]) for part in self.money(child, scope)]
        condition = node.get("filter") or node.get("filter_expr")
        if condition:
            self.money(condition, scope)
        partitions = list(_expressions(node.get("partitions") or []))
        for child in partitions:
            self.money(child, scope)
        if name in _COUNTS or not arguments and not order:
            return []
        if name in _ROW and not window:
            return self.alike(arguments)
        arguments, order = (self.alike(self.limited(parts, condition, scope)) for parts in (arguments, order))
        fixed = {self.root(column.mark) for child in partitions if child.get("class") == "COLUMN_REF"
                 and (column := self.find(child["column_names"], scope)).kind == "currency"} if window else scope.fixed
        for part in arguments + order:
            if not (isinstance(part.mark, tuple) or part.mark is not None
                    and (part.mark in {self.root(mark) for mark in fixed} or self.outside(part.mark, scope))):
                self.mixed()
        if name not in _ONE_OF and arguments and (node.get("distinct") or not arguments[0].once):
            raise Refused("twice")
        return [part._replace(once=part.once and not window) for part in arguments]

    def outside(self, mark, scope):
        """Whether an enclosing query's current row already fixes this currency."""
        scope = scope.outer
        while scope is not None:
            if any(self.root(column.mark) == mark for _, columns in scope.sources for column in (columns or {}).values()):
                return True
            scope = scope.outer
        return False

    def names_one(self, condition, scope):
        """(mark, currency) for each currency column a condition holds to one named currency."""
        for part in _conjuncts(condition):
            if part.get("type") == "COMPARE_EQUAL":
                sides = part["left"], part["right"]
            elif part.get("type") == "COMPARE_IN" and len(part.get("children") or ()) == 2:
                sides = tuple(part["children"])
            else:
                continue
            for column, value in (sides, sides[::-1]):
                if column.get("class") == "COLUMN_REF" and _constant(value) is not None:
                    found = self.find(column["column_names"], scope)
                    if found.kind == "currency":
                        yield found.mark, _constant(value)

    def limited(self, parts, condition, scope):
        held = {self.root(mark): value for mark, value in self.names_one(condition, scope)}
        return [part._replace(mark=("=", held[self.root(part.mark)])) if self.root(part.mark) in held else part
                for part in parts]

    # -- queries

    def table(self, source, scope_of):
        """The sources of a FROM, the conditions every row of them meets, and whether it joins any."""
        kind = source.get("type")
        if kind == "EMPTY":
            return [], [], False
        if kind == "JOIN":
            left, right = self.table(source["left"], scope_of), self.table(source["right"], scope_of)
            held = [source["condition"]] if source.get("condition") else []
            sources = left[0] + right[0]
            if source.get("join_type") == "INNER":
                for name in map(str.lower, source.get("using_columns") or ()):
                    pair = [columns[name] for _, columns in sources if columns and name in columns]
                    if len(pair) == 2 and all(column.kind == "currency" for column in pair):
                        self.link(*pair)
                return sources, left[1] + right[1] + held, True
            for condition in held:
                self.unheld.append(condition)
            return sources, left[1] + right[1], True
        alias = str(source.get("alias") or source.get("table_name") or "").lower()
        renamed = [str(name).lower() for name in source.get("column_name_alias") or ()]
        if kind == "SUBQUERY":
            columns = self.select(_inner(source["subquery"]), None, self.ctes)
        elif kind == "BASE_TABLE" and str(source["table_name"]).lower() in self.ctes:
            name = str(source["table_name"]).lower()
            node, aliases, ctes = self.ctes[name]
            columns = self.select(node, None, ctes)
            renamed += aliases[len(renamed):]
        elif kind == "BASE_TABLE" and str(source["table_name"]).lower() in case_database.DESCRIPTIONS and not renamed:
            mark = self.mark()
            columns = [(name, _Column("money", mark, not self.folded, name) if name in _MONEY
                        else _Column("currency", mark) if name in _CURRENCY
                        else _Column("key", mark) if name == "fact_key" else _Column())
                       for name in case_database.DESCRIPTIONS[str(source["table_name"]).lower()][1]]
        else:
            return [(alias, None)], [], False
        named = {}
        for index, (name, column) in enumerate(columns):
            named.setdefault(renamed[index] if index < len(renamed) else name, column)
        return [(alias, named)], [], False

    def link(self, one, other):
        one, other = self.root(one.mark), self.root(other.mark)
        if one != other and not isinstance(one, tuple) and not isinstance(other, tuple) and None not in (one, other):
            self.same[one] = other

    def select(self, node, outer, ctes):
        """The (name, column) pairs a query gives, every total inside it checked."""
        kept, self.ctes = getattr(self, "ctes", {}), dict(ctes)
        unheld, self.unheld = getattr(self, "unheld", []), []
        try:
            for entry in (node.get("cte_map") or {}).get("map") or ():
                self.ctes[str(entry["key"]).lower()] = (
                    _inner(entry["value"]), [str(name).lower() for name in entry["value"].get("aliases") or ()],
                    dict(self.ctes))
            if node["type"] == "SELECT_NODE":
                return self.plain(node, outer)
            if node["type"] == "SET_OPERATION_NODE":
                sides = node.get("children") or [node["left"], node["right"]]
                columns = self.combined([self.select(_inner(side), outer, self.ctes) for side in sides])
                self.ranked(node, columns, _Scope([("", dict(columns))], outer, [], set()))
                return columns
            raise Refused("unread")
        finally:
            self.ctes, self.unheld = kept, unheld

    def combined(self, sides):
        shared = [self.mark() if all(side[index][1].kind == "currency" for side in sides) else None
                  for index in range(len(sides[0]))]
        columns = []
        for index, (name, _) in enumerate(sides[0]):
            here = [side[index][1] for side in sides]
            if shared[index]:
                columns.append((name, _Column("currency", shared[index])))
            elif any(column.kind == "money" for column in here):
                marks = {self.root(column.mark) for column in here}
                mark = marks.pop() if len(marks) == 1 and isinstance(next(iter(marks)), tuple) else next(
                    (one for at, one in enumerate(shared) if one and all(
                        self.root(side[at][1].mark) == self.root(side[index][1].mark) for side in sides)), None)
                # Two lists may repeat one payment between them.
                columns.append((name, _Column("money", mark, not self.folded and all(c.once for c in here))))
            else:
                columns.append((name, _Column()))
        return columns

    def listed(self, items, scope):
        for item in items:
            if item.get("class") == "STAR" and not item.get("columns"):
                if item.get("replace_list") or item.get("rename_list"):
                    raise Refused("unread")
                left_out = {str(name[-1] if isinstance(name, list) else name).lower() for name in item.get("exclude_list") or ()}
                for alias, columns in scope.sources:
                    if item.get("relation_name") and str(item["relation_name"]).lower() != alias:
                        continue
                    if columns is None:
                        raise Refused("unread")
                    yield from ((name, column) for name, column in columns.items() if name not in left_out)
            elif item.get("class") == "STAR":
                raise Refused("unread")
            else:
                name = item.get("alias") or (item["column_names"][-1] if item.get("class") == "COLUMN_REF" else "")
                yield str(name).lower(), self.column(item, scope)

    def plain(self, node, outer):
        sources, held, joined = self.table(node.get("from_table") or {"type": "EMPTY"}, None)
        if joined:
            # A join may repeat a record.
            sources = [(alias, columns and {name: column._replace(once=False) for name, column in columns.items()})
                       for alias, columns in sources]
        items = node.get("select_list") or []
        scope = _Scope(sources, outer, items, set())
        where = node.get("where_clause")
        held += [where] if where else []
        local = {self.root(column.mark) for _, columns in sources for column in (columns or {}).values()} - {None}
        known = set()
        for condition in held:
            for part in _conjuncts(condition):
                if part.get("type") == "COMPARE_EQUAL" and all(
                        part[side].get("class") == "COLUMN_REF" for side in ("left", "right")):
                    pair = [self.find(part[side]["column_names"], scope) for side in ("left", "right")]
                    if all(column.kind == "currency" for column in pair):
                        self.link(*(pair if self.root(pair[0].mark) in local else pair[::-1]))
                if part.get("type") == "OPERATOR_IS_NOT_NULL" and part["children"][0].get("class") == "COLUMN_REF":
                    column = self.find(part["children"][0]["column_names"], scope)
                    known |= {column.mark} if column.kind == "key" else set()
        for condition in held:
            for mark, value in self.names_one(condition, scope):
                root = self.root(mark)
                if root in local and not isinstance(root, tuple):
                    self.named[root] = value
        for condition in [*held, *self.unheld]:
            self.money(condition, scope)

        groups = []
        for item in node.get("group_expressions") or ():
            number = _constant(item)
            if number is not None and str(number).isdecimal() and 0 < int(number) <= len(items):
                item = items[int(number) - 1]
            groups.append(self.column(item, scope))
        sets = node.get("group_sets") or []
        if node.get("aggregate_handling") == "FORCE_AGGREGATES":
            groups = [self.find(item["column_names"], scope) for item in items if item.get("class") == "COLUMN_REF"]
            sets = []
        scope.fixed.update(column.mark for index, column in enumerate(groups)
                           if column.kind == "currency" and all(index in one for one in sets))

        def by_payment(columns):
            keys = {column.mark for column in columns if column.kind == "key"} & known
            return bool(keys) and all(column.kind in ("key", "currency") or column.name == "fact_amount" for column in columns)

        columns = list(self.listed(items, scope))
        for key in ("having", "qualify"):
            if node.get(key):
                self.money(node[key], scope)
        distinct = any(one.get("type") == "DISTINCT_MODIFIER" and not one.get("distinct_on_targets")
                       for one in node.get("modifiers") or ())
        if len(sets) <= 1 and by_payment(groups) or distinct and by_payment([column for _, column in columns]):
            columns = [(name, column._replace(once=True)) for name, column in columns]
        self.ranked(node, columns, scope)
        return columns

    def ranked(self, node, columns, scope):
        """An order by money that a limit cuts picks the largest: one currency, or the currency is shown."""
        modifiers = node.get("modifiers") or ()
        cut = any(one.get("type") in ("LIMIT_MODIFIER", "LIMIT_PERCENT_MODIFIER") or one.get("distinct_on_targets")
                  for one in modifiers)
        shown = {self.root(column.mark) for _, column in columns if column.kind == "currency"}
        given = _Scope([("", dict(columns))], None, [], scope.fixed)
        for item in _expressions([one.get("orders") or [] for one in modifiers if one.get("type") == "ORDER_MODIFIER"]):
            number = _constant(item)
            if number is not None and str(number).isdecimal() and 0 < int(number) <= len(columns):
                parts = [columns[int(number) - 1][1]]
            elif item.get("class") == "COLUMN_REF" and str(item["column_names"][-1]).lower() in given.sources[0][1]:
                parts = [self.find(item["column_names"][-1:], given)]
            else:
                parts = self.money(item, scope)
            for part in parts if cut else ():
                mark = self.root(part.mark)
                if part.kind == "money" and not isinstance(mark, tuple) and (mark is None or mark not in shown):
                    self.mixed()


def _names(node):
    if isinstance(node, dict):
        if node.get("class") == "COLUMN_REF":
            yield str(node["column_names"][-1]).lower()
        elif node.get("class") in ("STAR", "POSITIONAL_REFERENCE") or node.get("column_name_alias"):
            yield "amount"
        node = list(node.values())
    if isinstance(node, list):
        for child in node:
            yield from _names(child)


ONCE = ("SELECT currency,sum(a) FROM (SELECT fact_key,currency,any_value(fact_amount) a FROM ledger_rows "
        "WHERE fact_key IS NOT NULL GROUP BY fact_key,currency) GROUP BY currency")


def refusal(tree, currencies, folded):
    """Why this checked statement may not run, or None. `currencies` are the ledger's distinct ones and
    `folded` says whether any observation is another record of a payment already counted."""
    statement = json.loads(tree)["statements"][0]["node"]
    if not _MONEY & set(_names(statement)):
        return None
    several = len(currencies) > 1
    try:
        _Reader(several, folded).select(statement, None, {})
        return None
    except Refused as refused:
        reason = str(refused)
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration, RecursionError):
        reason = "unread"
    if reason == "mixed":
        shown = "、".join(value or "未注明" for value in currencies)
        return (f"未执行：本案有 {shown} 多个币种，不同币种的金额不能相加或比大小。"
                "请在 SELECT 和 GROUP BY 中加入 currency 重新查询，并按币种分别答复。")
    if reason == "twice":
        return ("未执行：同一笔款可能有多条记录，关联也会使一条记录出现多次，直接加总会重复计数。"
                "请改用 case_db_summary，sql 写 SELECT flow_no FROM ledger_rows WHERE 条件，"
                f"以返回的 transactions、total 作为笔数和金额。它不能分的组，按 fact_key 去重再加总：{ONCE}")
    if several or folded:
        return ("未执行：这种写法无法核对金额是否同币种、是否重复。请写明列名，用普通的 SELECT、WHERE、GROUP BY 查询，"
                "或改用 case_db_summary。")
    return None
