"""A reversible, column-oriented display for requests with repeated ledger fields.

Only unaided diagnostic state is rearranged. First-judge instructions, options,
question schemas, authority and time limits remain native. The same state goes to
the blind reviewer. A cell has either one string shared by the complete row of
records or one string per record. An empty string is a value. No delta coding,
matching hints or replacement aliases. Never turn a missing cell into a blank.
"""
from . import compact
from .engine import require

LAYOUT = "column_matrix_v2"
ORDER = "按记录顺序的原值（只列一个值表示各记录相同）"
PAIR_FIELDS = ("表", "原行", "侧别", "收付")
COLUMNS = "列号、原表头、用途"
ROW = "按列顺序的原值"
TRACE = "列号、表头、原值"


def _line(*fields):
    require(all(type(s) in (int, str) and not (set(str(s)) & set(',\n\r"'))
                and (not str(s) or str(s).isprintable()) for s in fields), "unsafe matrix field")
    return ",".join(map(str, fields))


def _lines(headings, values):
    require(len(values) >= 2 and headings and list(range(1,len(headings)+1)) == [h[0] for h in headings],
            "non-contiguous heading")
    for label, cells in zip(headings, zip(*values, strict=True), strict=True):
        require(all(type(s) is str for s in cells), "absent cell")
        same = all(s == cells[0] for s in cells)
        yield _line(*label, *(cells[:1] if same else cells))


def _columns(lines, labels, count):
    headings = []
    values = [[] for _ in range(count)]
    for n, row in enumerate(lines, 1):
        require(row[0] == str(n), "changed heading")
        headings.append([n, *row[1:labels]])
        data = row[labels:]
        if len(data) == 1:
            data *= count
        for record, text in zip(values, data, strict=True):
            record.append(text)
    return headings, values


def _pair(source):
    # The driver already checked the physical values against both registered books.
    tables, records = source["表"], source["记录"]
    require(len(tables) == 2 and len(records) >= 2, "book inventory")
    columns = next(iter(tables.values()))[COLUMNS]
    for key in ("版本","已定事实","编号","锚点"):
        yield _line(key, source[key])
    yield "表,成员,工作表,表头行"
    for name, table in tables.items():
        require(table[COLUMNS] == columns, "different table layouts")
        yield _line(name,table["成员"],table["工作表"],table["表头行"])
    yield _line("记录", *records)
    for field in PAIR_FIELDS:
        yield _line(field, *(record[field] for record in records.values()))
    yield _line("列号", "原表头", "用途", ORDER)
    yield from _lines(columns, [r[ROW] for r in records.values()])
    yield "竞争清单,代码,说明"
    for rival in source["竞争清单"]:
        yield _line(rival["代码"],rival["说明"])


def _unpair(rows):
    data = dict(rows[:4])
    require(rows[4] == ["表","成员","工作表","表头行"] and rows[7][0] == "记录", "table heading")
    names = rows[7][1:]
    require(len(names) >= 2 and len(set(names)) == len(names), "record names")
    data["记录"] = records = {name:{} for name in names}
    for field, row in zip(PAIR_FIELDS, rows[8:12], strict=True):
        require(row[0] == field, "field order")
        for record, value in zip(records.values(),row[1:],strict=True):
            record[field] = int(value) if field == "原行" else value
    require(rows[12] == ["列号","原表头","用途",ORDER], "column legend")
    end = rows.index(["竞争清单","代码","说明"],13)
    labels, values = _columns(rows[13:end],3,len(names))
    data["表"] = {key:{"成员":member, "工作表":sheet, "表头行":int(n), COLUMNS:labels}
                 for key, member, sheet, n in rows[5:7]}
    for record, cells in zip(records.values(),values,strict=True):
        record[ROW] = cells
    data["竞争清单"] = [{"代码":code,"说明":text} for code,text in rows[end+1:]]
    return data


def _window(source):
    first = source["本笔入账"]
    rest = source["全部候选出账"]
    yield _line("成员",source["成员"])
    yield _line("表头行",source["表头行"])
    yield _line("记录", "本笔入账", *(["候选出账"]*len(rest)))
    yield _line("原行",first["原行"],*(row["原行"] for row in rest))
    yield _line("列号","表头", ORDER)
    labels = [c[:2] for c in first[TRACE]]
    yield from _lines(labels, [[v for _,_,v in row[TRACE]] for row in [first,*rest]])


def _unwindow(rows):
    data = dict(rows[:2])
    require(rows[2] == ["记录","本笔入账"] + ["候选出账"]*(len(rows[3])-2) and rows[3][0] == "原行"
            and rows[4] == ["列号","表头",ORDER], "trace heading")
    numbers = rows[3][1:]
    labels, values = _columns(rows[5:],2,len(numbers))
    items = [{"原行":int(n), TRACE:[[*label,v] for label,v in zip(labels, row, strict=True)]}
             for n,row in zip(numbers,values,strict=True)]
    return {**data,"本笔入账":items[0],"全部候选出账":items[1:]}


def restore(kind, text):
    require(kind in ("issuer","window"), "domain")
    rows = [line.split(",") for line in text.split("\n")]
    return (_unpair if kind == "issuer" else _unwindow)(rows)


def card(kind, source):
    # Require the earlier independent inverse and its checks on omissions and header alignment too.
    compact.card(kind, source)
    text = "\n".join((_pair if kind == "issuer" else _window)(source))
    given = restore(kind, text)
    require(compact.same(source,given), "incomplete matrix")
    if kind == "issuer":
        require(list(given["记录"]) == list(source["记录"]) and list(given["表"]) == list(source["表"]),
                "changed assignment")
    return text
