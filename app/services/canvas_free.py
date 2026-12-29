"""What a query of the model's own really asked for, and whether it lost the first or the last day.

`time < '2026-06-30'` leaves out all of the 30th. So the conditions a query puts on the time are run by themselves over the
time the question is about: its one period, or the whole books where it names none. Where they leave out payments of the
first or the last day only, that is a slip: the rows are not shown, and the model is told how to write it. The conditions of
its WHERE are shown with its rows, as they were run. A join, a limit or a group drops payments as well, and no list of such
forms is ever complete: so with every such table it is counted how many payments of that time it does not hold.
"""
from datetime import timedelta
import json
import re

from . import canvas_dates, canvas_limits

_BOUNDS = {"COMPARE_LESSTHAN", "COMPARE_LESSTHANOREQUALTO", "COMPARE_GREATERTHAN", "COMPARE_GREATERTHANOREQUALTO"}
_CALLED = re.compile(r"(?:流水|账|帐|卡|尾|编|单|证)号码?|多少|日常|周转")
_TIME = re.compile(r"[年月日号天周]|星期|礼拜|季度|今|昨|最近|近期|之前|之后|以前|以后|以来|期间|时候|当时|截[至止]|后来|[到至]\d")
SHOWN = 300


def _is_time(node):
    if node.get("class") == "COLUMN_REF":
        return node["column_names"][-1].lower() == "time"
    if node.get("class") == "CAST":
        return _is_time(node["child"])
    if node.get("class") == "FUNCTION" and node["function_name"].lower() in ("date_trunc", "datetrunc", "strftime"):
        parts = [one.get("expression", one) for one in node.get("arguments") or node.get("children") or ()]
        whole = [one["literal"]["text"] for one in parts if one.get("class") == "CONSTANT" and isinstance(one.get("literal"), dict)]
        return any(map(_is_time, parts)) and all(text.lower() == "day" or text.startswith("%Y-%m-%d") for text in whole)
    return False


def _fixed(node):
    return not re.search('"class": "(?:COLUMN_REF|SUBQUERY)"', json.dumps(node))


def _bounds(node):
    """The conditions a WHERE surely puts on the time: those joined by AND."""
    if not isinstance(node, dict):
        return []
    if node.get("type") == "CONJUNCTION_AND":
        return [one for child in node["children"] for one in _bounds(child)]
    if node.get("type") in _BOUNDS and (_is_time(node["left"]) and _fixed(node["right"]) or _is_time(node["right"]) and _fixed(node["left"])):
        return [node]
    if node.get("type") == "COMPARE_BETWEEN" and _is_time(node["input"]) and _fixed(node["lower"]) and _fixed(node["upper"]):
        return [node]
    return []


def _wheres(tree):
    """Every WHERE of the statement, that of the outermost query first."""
    if isinstance(tree, dict):
        if tree.get("where_clause"):
            yield tree["where_clause"]
        for value in tree.values():
            yield from _wheres(value)
    elif isinstance(tree, list):
        for value in tree:
            yield from _wheres(value)


def _bare(node):
    """The same condition on a table of its own, so that `l.time` is `time`."""
    if isinstance(node, dict):
        return {key: value[-1:] if key == "column_names" else _bare(value) for key, value in node.items()}
    return [_bare(one) for one in node] if isinstance(node, list) else node


def _written(db, where):
    tree = json.loads(db.execute("select json_serialize_sql('select 1 from ledger_rows where true')").fetchone()[0])
    tree["statements"][0]["node"]["where_clause"] = where
    return db.execute("select json_deserialize_sql(?)", [json.dumps(tree)]).fetchone()[0].split(" WHERE ", 1)[1]


def span(question, books):
    """(first day, last day) the question is about, or None where it speaks of a time that is not read here."""
    plain = canvas_dates.years(re.sub(r"\s+", "", question), *books)
    plain = re.sub(r"[零〇一二三四五六七八九十]+(?=[年月日号点时])", lambda one: canvas_dates._digits(one[0]), plain)
    if week := canvas_dates.weekly(plain):
        plain = week[0]
    plain = _CALLED.sub("", canvas_dates._CLOCKS.sub("", plain))
    periods = canvas_limits._PERIOD.findall(plain)
    if len(periods) > 1 or _TIME.search(canvas_limits._PERIOD.sub("", plain)):
        return None
    if not periods:
        return tuple(books)
    try:
        found = canvas_dates.ranges(periods[0], *books)
    except canvas_dates.Unread:
        return None
    return found[0] if len(found) == 1 else None


def look(db, facts, sql, result):
    """(what to tell the model where the query lost the first or the last day, what to tell the person of the query)."""
    wheres = [*_wheres(json.loads(db.execute("select json_serialize_sql(?)", [sql]).fetchone()[0]))]
    said = "；".join(dict.fromkeys(_written(db, one) for one in wheres))
    said = "查询条件：`" + re.sub(r"\s+", " ", said.replace("`", "'"))[:SHOWN] + ("…" if len(said) > SHOWN else "") + "`。" if said else ""
    if result.limit is not None:
        said += f"查询只取 {result.limit} 行。"
    if result.listed < result.total or result.more:
        said += f"查询共有 {result.total}{' 多' if result.more else ''} 行，这里只有前 {result.listed} 行。"
    asked = span(facts.question, facts.books) if facts.question and facts.books and all(facts.books) else None
    for one in (bound for where in wheres for bound in _bounds(where)):
        if not asked:
            break
        held = "\"time\"::date between ?::date and ?::date"
        first, last, lost, early, late = db.execute(f"""select min(day),max(day),count(*) filter (not kept),min(day) filter (not kept),max(day) filter (not kept)
            from (select "time"::date as day,coalesce(({_written(db, _bare(one))}),false) as kept from ledger_rows where {held})""", [str(day) for day in asked]).fetchone()
        if not lost:
            continue
        ends = db.execute(f"""select count(*) from ledger_rows where {held} and "time"::date not in (?::date,?::date)
            and not coalesce(({_written(db, _bare(one))}),false)""", [*(str(day) for day in asked), first, last]).fetchone()[0]
        if not ends:
            days = "、".join(dict.fromkeys(str(day) for day in (early, late)))
            return (f"这次查询没有查全：时间条件漏掉了 {days} 的 {lost} 条流水，结果不给用户看。首末两天都要算在内，起点写 time >= '{asked[0]}'，"
                    f"终点写 time < '{asked[1] + timedelta(1)}'，再查一次。能用 case_db_summary 就用它。"), said
    return "", said


def beyond(db, facts):
    """How many payments the case has in the time the question is about, and how many of them the free queries did not find."""
    asked = span(facts.question, facts.books) if facts.question and all(facts.books) else None
    within, days = ("true", []) if not asked or asked == tuple(facts.books) else ('"time"::date between ?::date and ?::date', [str(day) for day in asked])
    key = "coalesce(fact_key,'flow:'||flow_no)"
    many, held = db.execute(f"""with found as (select distinct {key} payment from ledger_rows where flow_no in (select unnest(?::bigint[])))
        select count(distinct {key}),count(distinct {key}) filter ({key} in (select payment from found)) from ledger_rows where {within}""",
                            [[*facts.flows], *days]).fetchone()
    where = f"本案在 {asked[0]} 至 {asked[1]} " if days else "全案"
    return f"{where}共 {many} 笔，" + (f"其中 {many - held} 笔不在查询结果里。" if many > held else "都在查询结果里。")
