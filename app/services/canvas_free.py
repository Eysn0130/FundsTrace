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
_TIME = re.compile(r"[年月日号天周]|星期|礼拜|季度|今|昨|最近|近期|之前|之后|以前|以后|以来|前后|期间|时候|当时|截[至止]|后来|[到至]\d")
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


def _bare(node, clock):
    """The same time condition, applied to one bound of a print."""
    if isinstance(node, dict):
        return {key: [clock] if key == "column_names" else _bare(value, clock) for key, value in node.items()}
    return [_bare(one, clock) for one in node] if isinstance(node, list) else node


def _written(db, where):
    tree = json.loads(db.execute("select json_serialize_sql('select 1 from ledger_rows where true')").fetchone()[0])
    tree["statements"][0]["node"]["where_clause"] = where
    return db.execute("select json_deserialize_sql(?)", [json.dumps(tree)]).fetchone()[0].split(" WHERE ", 1)[1]


_COLUMNS = {"time": "时间", "amount": "金额", "currency": "币种", "summary": "摘要", "trade_no": "流水号", "way": "收付方向", "file": "文件",
            "own_account": "本方账号", "own_name": "本方户名", "own_card": "本方卡号", "payer_account": "付款账号", "payer_name": "付款方",
            "payee_account": "收款账号", "payee_name": "收款方", "peer_account": "对方账号", "peer_name": "对方"}
_SIGNS = {"COMPARE_EQUAL": "是", "COMPARE_NOTEQUAL": "不是", "COMPARE_GREATERTHAN": "超过", "COMPARE_GREATERTHANOREQUALTO": "不低于",
          "COMPARE_LESSTHAN": "不到", "COMPARE_LESSTHANOREQUALTO": "不超过"}
_TIMES = {"COMPARE_EQUAL": "在", "COMPARE_GREATERTHAN": "晚于", "COMPARE_GREATERTHANOREQUALTO": "从", "COMPARE_LESSTHAN": "早于", "COMPARE_LESSTHANOREQUALTO": "不晚于"}
_TURNED = {"COMPARE_GREATERTHAN": "COMPARE_LESSTHAN", "COMPARE_LESSTHAN": "COMPARE_GREATERTHAN",
           "COMPARE_GREATERTHANOREQUALTO": "COMPARE_LESSTHANOREQUALTO", "COMPARE_LESSTHANOREQUALTO": "COMPARE_GREATERTHANOREQUALTO"}


def _value(node):
    while node.get("class") == "CAST":
        node = node["child"]
    literal = node.get("literal")
    return str(literal["text"]) if node.get("class") == "CONSTANT" and isinstance(literal, dict) and literal.get("text") not in (None, "") else None


def _column(node):
    """(its name in the books, whether the day alone is meant), or None where it is anything but a plain column."""
    if node.get("class") == "CAST" and node.get("child", {}).get("class") == "COLUMN_REF" and _is_time(node):
        return "time", str(node.get("type_expr", {}).get("type_name", "")).lower() == "date"
    return (node["column_names"][-1].lower(), False) if node.get("class") == "COLUMN_REF" and node["column_names"][-1].lower() in _COLUMNS else None


def _plainly(node):
    """[a condition in the person's words, or None for one that is not put into words]"""
    kind, parts = node.get("type"), [one.get("expression", one) for one in node.get("arguments") or node.get("children") or ()]
    if kind == "CONJUNCTION_AND":
        return [one for child in node["children"] for one in _plainly(child)]
    if node.get("class") == "COMPARISON" and kind in _SIGNS:
        left, right = node["left"], node["right"]
        if _value(left) is not None:
            left, right, kind = right, left, _TURNED.get(kind, kind)
        column, value = _column(left), _value(right)
        if column and value is not None:
            if column[0] != "time":
                known = column[0] == "amount" or kind in ("COMPARE_EQUAL", "COMPARE_NOTEQUAL")
                return [f"{_COLUMNS[column[0]]}{_SIGNS[kind]} {value}" if known else None]
            if kind in _TIMES:
                # As a time, a bare day is its first moment.
                bare = not column[1] and re.fullmatch(r"\d{4}-\d\d-\d\d", value) and kind not in ("COMPARE_GREATERTHANOREQUALTO", "COMPARE_LESSTHAN")
                return [f"时间{_TIMES[kind]} {value}" + (" 0 点" if bare else " 起" if _TIMES[kind] == "从" else "")]
    if kind == "COMPARE_BETWEEN" and (column := _column(node["input"])) and None not in (low := _value(node["lower"]), high := _value(node["upper"])):
        # As a time, a bare day ends as it begins.
        return [f"{_COLUMNS[column[0]]}从 {low} 到 {high}" + (" 0 点" if column == ("time", False) and re.fullmatch(r"\d{4}-\d\d-\d\d", high) else "")]
    if kind == "COMPARE_IN" and (column := _column(parts[0])) and None not in (values := [*map(_value, parts[1:])]):
        return [f"{_COLUMNS[column[0]]}是 {'、'.join(values)} 之一"]
    if node.get("class") == "FUNCTION" and len(parts) == 2 and (column := _column(parts[0])) and (value := _value(parts[1])):
        if node["function_name"] in ("~~", "~~*") and re.fullmatch("%[^%_]+%", value):
            value = value.strip("%")
        elif node["function_name"] != "contains":
            return [None]
        return [f"{_COLUMNS[column[0]]}含“{value}”"]
    return [None]


def _simple(tree):
    """Whether it is one SELECT straight from the payments. Anywhere else a condition may mean the opposite, or be of another table."""
    text, node = json.dumps(tree), tree["statements"][0]["node"]
    table = node.get("from_table") or {}
    return (len(tree["statements"]) == 1 and node.get("type") == "SELECT_NODE" and table.get("type") == "BASE_TABLE"
            and table.get("table_name", "").lower() == "ledger_rows" and text.count('"SELECT_NODE"') == 1 and '"class": "SUBQUERY"' not in text
            and not any(one.get("alias", "").lower() in _COLUMNS and one.get("column_names", [""])[-1].lower() != one["alias"].lower() for one in node["select_list"])
            and not node.get("having") and not node.get("qualify") and not node.get("group_expressions"))


def _conditions(wheres):
    """The conditions of a query for a reader who knows no SQL. What is not put into words is said to be unchecked."""
    found = [one for where in wheres for one in _plainly(where)]
    if not found:
        return ""
    said = [*dict.fromkeys(re.sub(r"\s+", " ", one).replace("`", "'") for one in found if one)]
    text = "；".join([one for one in said if one.startswith("时间")] + [one for one in said if not one.startswith("时间")])
    other = None in found or len(text) > SHOWN
    if len(text) > SHOWN:
        text = "；".join(one for one in said if one.startswith("时间"))[:SHOWN]
    return (f"查询条件：{text}。" if text else "") + (f"查询还有别的条件，程序{UNSURE}。" if other else "")


_DATED = r"\d{4}-\d\d(?:-\d\d)?(?:[ T][\d:.]+)?"
UNSURE = "没能确认"


def _literals(tree):
    """What a query writes out: the words, days and numbers in it, wherever they stand."""
    if isinstance(tree, dict):
        if tree.get("class") == "CONSTANT" and isinstance(literal := tree.get("literal"), dict) and literal.get("text") not in (None, ""):
            yield re.sub(r"\s+", " ", str(literal["text"])).strip("% ").replace("`", "'")
        for value in tree.values():
            yield from _literals(value)
    elif isinstance(tree, list):
        for value in tree:
            yield from _literals(value)


def _unsure(tree):
    """A query whose conditions are not put into words: what is written in it, and that no more than that is known."""
    named = [one for one in dict.fromkeys(_literals(tree)) if re.fullmatch(_DATED, one) or re.search(r"[\u4e00-\u9fff]|\d{4}", one)]
    text = "、".join(one if re.fullmatch(_DATED, one) else f"“{one}”" for one in named)
    return "查的是本案流水" + (f"，查询里写到 {text}" if text and len(text) <= SHOWN else "") + f"。程序{UNSURE}这次查询的条件，请逐笔对照下面的流水。"


def unanswered(facts, sql, shown):
    """Whether a query that found nothing looked for a word or number that the results shown do not have. One that only looked
    for the same again, in its own way, says nothing to the person."""
    asked, shown = re.sub(r"[\s,，]", "", facts.question), re.sub(r"[\s,，]", "", "".join(shown))
    for one in (re.sub(r"\s", "", text) for text in _literals(sql)):
        if re.fullmatch(_DATED.replace("[ T]", "T?"), one) or one in shown:
            continue
        if re.search(r"[\u4e00-\u9fff]", one) or re.fullmatch(r"\d{3,}(?:\.\d+)?", one) and one in asked or re.search(r"[A-Za-z].*\d", one) and "%Y" not in one:
            return True
    return False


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


def narrower(facts):
    """The one period the question names, where it is less than the whole books, or ''."""
    if not facts.question or not facts.books or not all(facts.books) or not (asked := span(facts.question, facts.books)) or asked[0] <= facts.books[0] and asked[1] >= facts.books[1]:
        return ""
    return f"{asked[0]} 至 {asked[1]}"


def written(db, sql):
    return json.loads(db.execute("select json_serialize_sql(?)", [sql]).fetchone()[0])


def look(db, facts, sql, result, window=None):
    """(what to tell the model where the query lost the first or the last day, what to tell the person of the query)."""
    tree = written(db, sql)
    wheres = [*_wheres(tree)]
    said = _conditions(wheres) if _simple(tree) else _unsure(tree)
    if result.limit is not None:
        said += f"查询只取 {result.limit} 行。"
    if result.listed < result.total or result.more:
        said += f"查询共有 {result.total}{' 多' if result.more else ''} 行，这里只有前 {result.listed} 行。"
    asked = span(facts.question, facts.books) if facts.question and facts.books and all(facts.books) else None
    for one in (bound for where in wheres for bound in _bounds(where)):
        if not asked:
            break
        # Do not count unrelated hours as missing from an explicit stretch.
        # The checked statement used the print's two edges, not its stored
        # midnight. Both must also pass this first/last day check.
        held, params = window or ('"time"::date between ?::date and ?::date', list(asked))
        left, right = (_written(db, _bare(one, name)) for name in ("lo", "hi"))
        lost, early, late, middle = db.execute(f"""
            with scoped as (select "time"::date as day,coalesce(_time_lo,"time") lo,coalesce(_time_hi,"time") hi
                from sided_rows where {held}),
            limits as (select min(day) a,max(day) b from scoped)
            select count(*),min(day),max(day),count(*) filter (where day not in (a,b))
            from scoped,limits where not coalesce(({left}) and ({right}),false)""", params).fetchone()
        if lost and not middle:
            days = "、".join(dict.fromkeys(str(day) for day in (early, late)))
            return (f"这次查询没有查全：时间条件漏掉了 {days} 的 {lost} 条流水，结果不给用户看。首末两天都要算在内，起点写 time >= '{asked[0]}'，"
                    f"终点写 time < '{asked[1] + timedelta(1)}'，再查一次。能用 case_db_summary 就用它。"), said
    return "", said


def beyond(db, facts):
    """(how many payments the case has in the time the question is about, and how many of them the free queries did not find,
    whether they found every one)"""
    asked = span(facts.question, facts.books) if facts.question and all(facts.books) else None
    within, days = ("true", []) if not asked or asked == tuple(facts.books) else ('"time"::date between ?::date and ?::date', [str(day) for day in asked])
    key = "coalesce(fact_key,'flow:'||flow_no)"
    many, held = db.execute(f"""with found as (select distinct {key} payment from ledger_rows where flow_no in (select unnest(?::bigint[])))
        select count(distinct {key}),count(distinct {key}) filter ({key} in (select payment from found)) from ledger_rows where {within}""",
                            [[*facts.flows], *days]).fetchone()
    where = f"本案在 {asked[0]} 至 {asked[1]} " if days else "全案"
    return f"{where}共 {many} 笔，" + (f"其中 {many - held} 笔不在查询结果里。" if many > held else "都在查询结果里。"), many == held
