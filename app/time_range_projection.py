"""Use registered wall-clock ranges on the private case SQL snapshot.

The two endpoints are for proving a selection or a bucket, never for reporting a
payment's time. They stay on the locked copy, with its own case and revision.
"""
from __future__ import annotations

from dataclasses import replace
import json
import re

from . import table_time_formats
from .services import case_database_check as check


_CLOCKS = {"ledger_rows": ("time",), "source_records": ("source_time",),
           "accounts": ("first_time", "last_time")}
_LIMITS = ("lo", "hi")
_FIELDS = frozenset(name for clocks in _CLOCKS.values() for name in clocks)
_PRIVATE = {f"_{clock}_{side}" for clock in _FIELDS for side in _LIMITS}
DAY_BOUND = """case when contains(time_evidence,?) then json_extract_string(try_cast(time_evidence as json),'$.policy')=? else false end"""
REFUSAL = "原表的时刻精度不足，无法确定所选流水是否符合条件或如何分组。请按整日或完整小时查，或用其他条件限定流水。"


def prepare(connection, read_markers):
    """Read just the printed ranges before the remaining clocks can be deferred.

    Keep every source's own interval. Multiple supports of one observation
    must agree to supply an hour. A card or a posting date cannot supply it.
    """
    printed = connection.execute(f"select 1 from record_clocks where {DAY_BOUND} limit 1",
                                 [table_time_formats.DAY_BOUND_POLICY] * 2).fetchone()
    if not printed and not connection.execute("""
            select 1 from ledger_rows where utc_time is null and "time"=date_trunc('day',"time")
            union all select 1 from record_clocks where flow_no is null and try_cast(registered_time as timestamp)::time=time '00:00:00'
            limit 1""").fetchone():
        return False
    for table, clocks in _CLOCKS.items():
        for name in clocks:
            for side in _LIMITS:
                connection.execute(f"alter table {table} add column _{name}_{side} timestamp")
    if printed:
        read_markers()
    # _lo replaces a marker whose scalar must be masked on display. A
    # registered date or written midnight retains its public scalar as the
    # lower edge. In both cases _hi makes the uncertainty explicit.
    connection.execute("""update ledger_rows l set
        _time_lo=if(b.agree and l."time"=date_trunc('day',b.lo),b.lo,if(b.printed,l."time",null)),
        _time_hi=if(b.agree and l."time"=date_trunc('day',b.hi),b.hi,l."time"+interval '23:59:59.999999')
        from (
            select flow_no,min(_source_time_lo) lo,max(_source_time_hi) hi,
                   count(_source_time_lo)>0 as printed, count(_source_time_lo)=count(*) and
                   min(_source_time_lo)=max(_source_time_lo) and min(_source_time_hi)=max(_source_time_hi) as agree
            from source_records where disposition in ('imported','duplicate') and flow_no in (
                select flow_no from ledger_rows where utc_time is null and "time"=date_trunc('day',"time"))
            group by flow_no
        ) b where l.flow_no=b.flow_no and l.utc_time is null and l."time"=date_trunc('day',l."time")""")
    # Recompute both extremes over all observations of the affected accounts.
    # A known payment outside the printed interval can still be the unique extreme.
    connection.execute("""update accounts a set
        first_time=if(b.flo=b.fhi,b.flo,null), last_time=if(b.llo=b.lhi,b.llo,null),
        _first_time_lo=if(b.flo<>b.fhi,b.flo,null),_first_time_hi=if(b.flo<>b.fhi,b.fhi,null),
        _last_time_lo=if(b.llo<>b.lhi,b.llo,null),_last_time_hi=if(b.llo<>b.lhi,b.lhi,null)
        from (select own_account,min(lo) flo,min(hi) fhi,max(lo) llo,max(hi) lhi
              from (select own_account,_time_hi,coalesce(_time_lo,"time") lo,coalesce(_time_hi,"time") hi
                   from ledger_rows)
              group by own_account having count(_time_hi)>0) b where a.account=b.own_account""")
    return True


def _walk(node):
    if isinstance(node, dict):
        yield node
        node = list(node.values())
    if isinstance(node, list):
        for part in node:
            yield from _walk(part)


def _name(node):
    if isinstance(node, dict) and node.get("class") == "COLUMN_REF":
        return node["column_names"][-1].lower()


def _args(node):
    return [child.get("expression", child) for child in node.get("arguments") or node.get("children") or ()]


def _bind(node, **values):
    """Substitute operands in an engine-parsed expression, preserving its AST format."""
    if isinstance(node, list):
        return [_bind(part, **values) for part in node]
    if not isinstance(node, dict):
        return node
    if (name := _name(node)) in values:
        return values[name]
    return {key: _bind(part, **values) for key, part in node.items()}


def _literal(node):
    if node.get("class") == "CONSTANT":
        value = node.get("literal") or node.get("value") or {}
        return str(value.get("text", value.get("value", "")))


def _cast(node):
    if node.get("class") == "CAST":
        target = node.get("type_expr") or node.get("cast_type") or {}
        return str(target.get("type_name") or target.get("id")).lower()


_DAY = frozenset("day month year quarter week isodow dow doy weekday dayofweek dayofmonth dayofyear yearweek weekofyear monthname dayname last_day".split())
_LESS = {"COMPARE_LESSTHAN", "COMPARE_LESSTHANOREQUALTO"}
_MORE = {"COMPARE_GREATERTHAN", "COMPARE_GREATERTHANOREQUALTO"}
_EQUAL = {"COMPARE_EQUAL", "COMPARE_NOTEQUAL"}


def _precision(node):
    """How much of a direct clock argument this expression needs. Unknown expressions need an instant."""
    if _cast(node) == "date":
        return "day"
    if node.get("class") == "FUNCTION":
        name, args = node["function_name"].lower(), _args(node)
        if name in ("date_trunc", "datetrunc", "date_part", "datepart", "extract") and len(args) == 2:
            name = (_literal(args[0]) or "").lower()
        if name == "strftime" and len(args) == 2:
            pattern = _literal(args[1]) or _literal(args[0])
            if pattern and re.fullmatch(r"(?:[^%]|%[YymdHIpjaAbBwUW%])*", pattern):
                return "hour" if re.search("%[HIp]", pattern) else "day"
        if name in _DAY:
            return "day"
        if name == "hour":
            return "hour"
    return "instant"


class _Projection:
    """Two readings of a filter: can this row pass, and must it pass?

    The probe runs over the same table as the selection (including all its
    non-time predicates), before grouping, ordering or LIMIT. Intersecting
    two cuts can be undecidable even when neither endpoint passes both.
    """
    def __init__(self, connection, table):
        self.connection = connection
        self.clocks = _CLOCKS[table]
        self.probe = check._parsed(connection, "select 1 from ledger_rows")
        # Only system expressions are introduced. The caller's operands stay
        # syntax nodes. check.execute verifies both trees on their way to SQL.
        template = check._parsed(connection, """select coalesce(x,y), x and y, x or y, not x,
            x is not null, hour(x) is distinct from hour(y), x>=y, x<=y, case when x is null then y end, false, list_value(x,y)""")
        (self.coalesce, self.both, self.either, self.negate, self.present, self.different,
         self.ge, self.le, self.scalar, self.false, self.pair) = template["statements"][0]["node"]["select_list"]

    @staticmethod
    def _join(node, parts):
        # DuckDB folds adjacent ANDs and ORs into one list on reparse.
        # Build the same shape for the interval tests we introduce.
        return dict(node, children=[part for child in parts for part in (
            child["children"] if child["type"] == node["type"] else [child])])

    def _any(self, parts):
        return self._join(self.either, parts) if len(parts) > 1 else parts[0] if parts else self.false

    def _private(self, ref, side):
        return dict(ref, alias="", column_names=[*ref["column_names"][:-1], f"_{_name(ref)}_{side}"])

    def _edge(self, ref, side):
        return _bind(self.coalesce, x=self._private(ref, side), y=dict(ref, alias=""))

    def _unknown(self, ref, precision):
        if precision == "hour":
            return _bind(self.different, x=self._edge(ref, "lo"), y=self._edge(ref, "hi"))
        return dict(self.present, children=[self._private(ref, "hi")])

    def _replace(self, node, questions, need="instant"):
        """Use a representative only inside an expression constant on the whole range."""
        if isinstance(node, list):
            return [self._replace(part, questions, need) for part in node]
        if not isinstance(node, dict):
            return node
        if _name(node) in self.clocks:
            if need != "day":
                questions.append(self._unknown(node, need))
            return self._edge(node, "lo")
        if node.get("type") in ("OPERATOR_IS_NULL", "OPERATOR_IS_NOT_NULL") and _name(node["children"][0]) in self.clocks:
            # NULL tests refer to the same scalar a direct listing returns.
            ref = node["children"][0]
            return dict(node, children=[_bind(self.scalar, x=self._private(ref, "lo"), y=ref)])
        if str(node.get("function_name")).lower() == "time_bucket":
            args = _args(node)
            if (len(args) == 2 and (name := _name(args[1])) in self.clocks
                    and not any(_name(item) for item in _walk(args[0]))):
                # With a fixed width and origin the bucket only moves forward.
                # Equality at the two edges therefore proves the entire bucket.
                first, last = (_bind(node, **{name: self._edge(args[1], side)}) for side in _LIMITS)
                questions.append(dict(self.different, left=dict(first, alias=""), right=dict(last, alias="")))
                return first
        if "expression" in node and "name" in node:
            return dict(node, expression=self._replace(node["expression"], questions, need))
        result = {}
        for key, part in node.items():
            if key in ("filter", "filter_expr") and part:
                may, must = self._condition(part)
                if may != must:
                    questions.append(dict(self.different, left=may, right=must))
                result[key] = may
            else:
                need = _precision(node) if key in ("children", "child", "arguments") else "instant"
                result[key] = self._replace(part, questions, need)
        return result

    def _operand(self, item):
        # A printed range never crosses its day. Casting to the local time
        # of day therefore preserves the order of its two inclusive edges.
        ref = item["child"] if _cast(item) in ("time", "timestamp") else item
        if _name(ref) in self.clocks:
            return tuple(self._edge(ref, side) if ref is item else dict(item, child=self._edge(ref, side))
                         for side in _LIMITS)
        # These expressions also increase monotonically within a day. A
        # comparison can be certain without knowing the displayed minute.
        # minute(time), for example, resets on the hour and cannot do this.
        if item.get("class") == "FUNCTION":
            name, args = item["function_name"].lower(), _args(item)
            if name == "hour" and len(args) == 1:
                ref = args[0]
            elif (name in ("date_part", "datepart", "extract") and len(args) == 2
                  and (_literal(args[0]) or "").lower() == "hour"):
                ref = args[1]
            elif name == "strftime" and len(args) == 2 and _literal(args[1]) in ("%H", "%H:%M", "%H:%M:%S"):
                ref = args[0]
            if _name(ref) in self.clocks:
                return tuple(_bind(item, **{_name(ref): self._edge(ref, side)}) for side in _LIMITS)
        if not any(_name(n) in self.clocks for n in _walk(item)):
            return item, item

    def _condition(self, node):
        kind = node["type"]
        if kind in ("CONJUNCTION_AND", "CONJUNCTION_OR"):
            parts = [self._condition(child) for child in node["children"]]
            return tuple(self._join(node, items) for items in zip(*parts))
        if kind == "OPERATOR_NOT":
            may, must = self._condition(node["children"][0])
            return dict(node, children=[must]), dict(node, children=[may])
        if kind == "COMPARE_BETWEEN" and any(_name(n) in self.clocks for n in _walk(node["input"])):
            return self._condition(dict(self.both, children=[
                dict(self.ge, left=node["input"], right=node["lower"]),
                dict(self.le, left=node["input"], right=node["upper"])]))
        if kind in _LESS | _MORE | _EQUAL and any(_name(n) in self.clocks for n in _walk(node)):
            left, right = self._operand(node["left"]), self._operand(node["right"])
            if left and right:
                # DuckDB can silently discard an offset in a TIMESTAMP cast.
                # Only utc_time can establish an absolute filter.
                if any(re.search(r"[T ]\d\d:\d\d.*(?:Z|[+-]\d\d:?\d\d)$", _literal(n) or "", re.I)
                       for n in _walk(node)):
                    raise check.Rejected("time_precision", "原表的时刻精度不足，不能把本地时钟当成绝对时间。请用 utc_time 查询。")
                (lo, hi), (other_lo, other_hi) = left, right
                if kind in _EQUAL:
                    overlaps = dict(self.both, children=[dict(self.le, left=lo, right=other_hi),
                                                         dict(self.ge, left=hi, right=other_lo)])
                    same = dict(self.both, children=[dict(self.ge, left=lo, right=other_hi),
                                                     dict(self.le, left=hi, right=other_lo)])
                    if kind == "COMPARE_NOTEQUAL":
                        return dict(self.negate, children=[same]), dict(self.negate, children=[overlaps])
                    return overlaps, same
                pair = dict(node, left=lo, right=other_hi), dict(node, left=hi, right=other_lo)
                return pair if kind in _LESS else pair[::-1]
        questions = []
        value = self._replace(node, questions)
        if not questions:
            return value, value
        missing = self._any(questions)
        return (dict(self.either, children=[missing, value]),
                dict(self.both, children=[dict(self.negate, children=[missing]), value]))

    def _display_window(self, item, questions):
        """Compute the two bounds of a displayed MIN/MAX within each window.

        The partition and frame remain subject to the ordinary precision
        checks. Only the direct operand is replaced by its respective edge.
        """
        args = _args(item)
        if item.get("function_name", "").lower() not in ("min", "max") or len(args) != 1 or _name(args[0]) not in self.clocks:
            return None
        key = "arguments" if item.get("arguments") else "children"
        frame = self._replace(dict(item, alias="", **{key: []}), questions)
        ends = []
        for side in _LIMITS:
            edge = self._edge(args[0], side)
            [arg] = item[key]
            ends.append(dict(frame, **{key: [dict(arg, expression=edge) if "expression" in arg else edge]}))
        return dict(_bind(self.pair, x=ends[0], y=ends[1]), alias=item.get("alias", ""))

    def project(self, checked, tree, node, *, proved_only, days_alone):
        where = node.pop("where_clause")
        questions = []
        may, must = self._condition(where) if where else (None, None)
        # A direct listing can retain a row with an unknown scalar. Do not
        # turn that NULL into a grouping key, an order or a derived value.
        listing = not (node["group_expressions"] or node["group_sets"] or node["having"] or node["qualify"]
                       or node.get("aggregate_handling") == "FORCE_AGGREGATES"
                       or any(m["type"] == "DISTINCT_MODIFIER" for m in node["modifiers"]))
        selected = node.pop("select_list")
        replaced = self._replace(node, questions)
        columns, windows = [], []
        for position, item in enumerate(selected, 1):
            name = _name(item)
            if listing and name in self.clocks:
                alias = item.get("alias", "").lower()
                # DuckDB can reference a select-list alias in a later expression
                # or use the position as an implicit order. A masked scalar
                # cannot stand in for a comparison in either place.
                if (alias and alias != name and any(_name(n) == alias for n in _walk([selected, node, where]))
                        or any(_literal(order["expression"]) == str(position)
                               for modifier in node["modifiers"] for order in modifier.get("orders", []))):
                    questions.append(self._unknown(item, "instant"))
                scalar = _bind(self.scalar, x=self._private(item, "lo"), y=dict(item, alias=""))
                columns.append(dict(scalar, alias=item.get("alias") or item["column_names"][-1]))
            else:
                if (days_alone and listing and not node["modifiers"] and item.get("class") == "WINDOW"
                        and not any(_name(n) == item.get("alias", "").lower() for n in _walk([selected, where]))
                        and (bounds := self._display_window(item, questions))):
                    columns.append(bounds)
                    windows.append(position - 1)
                else:
                    columns.append(self._replace(item, questions))
        partial = False
        if where or questions:
            probe = self.probe["statements"][0]["node"]
            probe["from_table"] = node["from_table"]
            scope = "select 1 from (select 1) where uncertain limit 1"
            probe["select_list"] = [dict(self._any(questions), alias="uncertain")]
            if where:
                probe["select_list"] += [dict(may, alias="possible"), dict(must, alias="certain")]
                scope = "select 1 from (select 1) where possible and (certain is not true or uncertain) limit 1"
            probe_query = replace(checked, tree=json.dumps(self.probe))
            if proved_only and where and may != must:
                # The canvas reports uncertain payments beside a proved subtotal.
                # Never publish a zero for a partial cut, or an uncertain grouping
                # or order. Background checks still require a complete selection.
                known, partial, unclear = check.execute(self.connection, probe_query, """
                    select count(*) filter (where certain), count(*) filter (where possible and certain is not true),
                           count(*) filter (where certain and uncertain) from (select 1)""").fetchone()
                if unclear or partial and not known:
                    raise check.Rejected("time_precision", REFUSAL)
            elif check.execute(self.connection, probe_query, scope).fetchone():
                raise check.Rejected("time_precision", REFUSAL)
        replaced.update(select_list=columns, where_clause=must if partial else may)
        tree["statements"][0]["node"] = replaced
        return replace(checked, tree=json.dumps(tree), partial_time=bool(partial), window_bounds=tuple(windows))


def project(connection, checked, descriptions, *, proved_only=False, days_alone=False):
    """Only a direct selection has unambiguous column bindings. Refuse unclear uses of a ranged clock."""
    tables = set(checked.tables) & _CLOCKS.keys()
    if not tables:
        return checked
    tree = json.loads(checked.tree)
    node = tree["statements"][0]["node"]
    table = node.get("from_table") or {}
    direct = (node["type"] == "SELECT_NODE" and table.get("type") == "BASE_TABLE"
              and not node["cte_map"]["map"] and not any(part.get("class") == "SUBQUERY" for part in _walk(node)))
    if direct and any(item.get("class") == "STAR" for item in node["select_list"]):
        # A plain * must expose exactly the original public columns, in order.
        ref = check._parsed(connection, "select x")["statements"][0]["node"]["select_list"][0]
        items = []
        for item in node["select_list"]:
            if item.get("class") != "STAR":
                items.append(item)
            elif any(item.get(key) for key in ("columns", "expr", "exclude_list", "replace_list", "rename_list",
                                                "qualified_exclude_list", "relation_name")):
                raise check.Rejected("time_precision", REFUSAL)
            else:
                items.extend(dict(ref, column_names=[name]) for name in descriptions[table["table_name"].lower()][1])
        node["select_list"] = items
    names = {name for part in _walk(node) if (name := _name(part))}
    if (names & _PRIVATE or any(part.get("class") in ("STAR", "POSITIONAL_REFERENCE")
            or part.get("ref_type") == "NATURAL"
            or any(name.lower() in _PRIVATE | _FIELDS for name in part.get("using_columns") or ())
            or part.get("column_name_alias") or part.get("type") == "BASE_TABLE"
            and (part.get("alias") or part["table_name"]).lower() in names for part in _walk(node))):
        raise check.Rejected("time_precision", REFUSAL)
    if not any(names.intersection(_CLOCKS[name]) for name in tables):
        return checked
    if not direct:
        raise check.Rejected("time_precision", REFUSAL)
    name = table["table_name"].lower()
    return _Projection(connection, name).project(checked, tree, node, proved_only=proved_only and name == "ledger_rows",
                                                  days_alone=days_alone)
