"""Private read-only serialization of the same approved card evidence.

Factor repeated physical headers and field names. The translator must be a
left inverse for the *entire* input including order of records, each heading,
nulls, amounts, competing explanations, tool numbers and clock strings.
No financial conclusion, metrics or answer changes the representation.
"""
import json
from .engine import require


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def same(left, right):
    # Ignore JSON object-key order only. Lists are physical order.
    canonical = lambda value: json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return canonical(left) == canonical(right)


def _dictionary(keys, *rows):
    require(len(set(keys)) == len(keys) and all(set(row) == set(keys) for row in rows), "undisclosed field")
    return [[row[k] for k in keys] for row in rows]


def pair(data):
    fields = ["表", "原行", "侧别", "收付", "按列顺序的原值"]
    tables, layouts = {}, {}
    for key, table in data["表"].items():
        require("未列出的列号" not in table, "omitted dossier column")
        columns = table["列号、原表头、用途"]
        name, _ = layouts.setdefault(encode(columns), ("L"+str(len(layouts)+1), columns))
        tables[key] = {k:v for k,v in table.items() if k != "列号、原表头、用途"}
        tables[key]["列组"] = name
    rows = data["记录"]
    encoded = _dictionary(fields, *rows.values())
    values = {k:v for k,v in data.items() if k not in {"记录", "表", "竞争清单"}}
    values["列组（列号、原表头、用途）"] = dict(layouts.values())
    values["表"] = tables
    values["记录字段"] = fields
    values["记录"] = dict(zip(rows, encoded, strict=True))
    values["竞争清单（代码、说明）"] = _dictionary(["代码","说明"], *data["竞争清单"])
    return values


def expand_pair(data):
    tables = data.pop("表")
    layouts = data.pop("列组（列号、原表头、用途）")
    for table in tables.values():
        table["列号、原表头、用途"] = layouts[table.pop("列组")]
    keys = data.pop("记录字段")
    rows = {k:dict(zip(keys, row, strict=True)) for k,row in data.pop("记录").items()}
    rivals = [{"代码":c,"说明":s} for c,s in data.pop("竞争清单（代码、说明）")]
    return {**data, "表":tables, "记录":rows, "竞争清单":rivals}


def window(data):
    # Physical heading sharing is allowed only inside this single product ledger.
    saved, headings = [], None
    for row in (data["本笔入账"], *data["全部候选出账"]):
        cells = row["列号、表头、原值"]
        header = [[n,h] for n,h,_ in cells]
        require(cells and header == [[n+1,c[1]] for n,c in enumerate(cells)]
                and (headings is None or header == headings), "different physical heading")
        headings = header
        saved.append([row["原行"], [c[2] for c in cells]])
    rest = {k:v for k,v in data.items() if k not in ("本笔入账", "全部候选出账")}
    return {**rest, "列号、表头":headings, "记录字段":["原行","按列号顺序的原值"],
            "本笔入账":saved[0], "全部候选出账":saved[1:]}


def expand_window(data):
    headings = data.pop("列号、表头")
    require(data.pop("记录字段") == ["原行","按列号顺序的原值"], "layout")

    def row(value):
        n, cells = value
        return {"原行":n, "列号、表头、原值":[[*h,c] for h,c in zip(headings,cells,strict=True)]}

    return {**data, "本笔入账":row(data["本笔入账"]), "全部候选出账":[row(r) for r in data["全部候选出账"]]}


def card(kind, data):
    require(kind in ("issuer","window"), "card")
    pack, unpack = (pair, expand_pair) if kind == "issuer" else (window, expand_window)
    wire = encode(pack(data))
    restored = unpack(json.loads(wire))
    require(same(data, restored), "lossy material")
    if kind == "issuer":
        require(list(data["记录"]) == list(restored["记录"]), "record order")
    return wire
