"""Rebuild evidence coverage from a delivered first-judge body, separately from the live presenter."""
from hashlib import sha256
import json
from types import SimpleNamespace

from . import matrix
from .engine import require


def table(raw):
    return [row.split(",") for row in raw.decode("utf-8").splitlines()]


def issuer(sample, restored, targets):
    tables = [table(body) for body in sample.bodies]
    records = restored["记录"]
    anchor = restored["锚点"]
    offers = {row["代码"] for row in restored["竞争清单"]}
    expected = {"row:"+code for code in targets} | {"two:separate","outside:rows"}
    require(offers == expected and len(offers)==len(restored["竞争清单"]) and anchor not in targets
            and set(records) == {anchor,*targets}, "omitted competitor")
    available = {(n,i) for n,rows in enumerate(tables) for i in range(2,len(rows)+1)}
    payer = available - set(map(tuple,targets.values()))
    require(len(payer)==1 and len(available)==len(records), "not a complete question")
    books = {}
    for alias, record in records.items():
        member, line = next(iter(payer)) if alias==anchor else targets[alias]
        require((member,line) in available and line == record["原行"], "wrong row")
        label = record["表"]
        require(books.setdefault(member,label)==label, "inconsistent source label")
        columns = restored["表"][label]
        source = tables[member]
        require(columns["表头行"] == 1 and columns["成员"] == "table.csv"
                and [(n,h) for n,h,_ in columns[matrix.COLUMNS]] == list(enumerate(source[0],1)),
                "different ledger headers")
        role, side, flag = ("付方账本","支出","借") if alias==anchor else ("收方账本","收入","贷")
        require((record["侧别"], record["收付"], source[line-1][3]) == (role, side, flag)
                and record[matrix.ROW] == source[line-1], "modified original posting")
    require(len(set(books.values())) == 2 and set(books.values()) == set(restored["表"]), "wrong books")


def window(sample, restored, targets):
    lines = table(sample.bodies[0])
    rows = [restored["本笔入账"], *restored["全部候选出账"]]
    require(len(lines)==len(rows)+2 and len(rows)==len(sample.ids) and sample.ids==sample.manifest,
            "incomplete allocation question")
    require(restored["成员"]=="table.csv" and str(restored["表头行"])=="1", "source member changed")
    expected = {f"R{n-3}":n for n in range(4,len(lines)+1)}
    if len(expected) > 1:
        expected["ALL"] = "destination"
    expected["RANGE"] = "range"
    require(targets==expected, "incomplete options")
    for n,(entry,values) in enumerate(zip(rows,lines[2:],strict=True),3):
        require(entry["原行"] == n and entry[matrix.TRACE]==[
            [i,h,v] for i,(h,v) in enumerate(zip(lines[0],values,strict=True),1)],
            "incorrect target evidence")


def check(record, sample):
    from app.services import desktop_model_trial as native
    raw = record["request_json"].encode()
    payload = json.loads(raw, object_pairs_hook=native._distinct_keys)
    text = payload["state"]
    q = payload["questions"]["choice"]
    form = record["presentation"]
    if sample.kind=="direction":
        from .. import mapping
        rows = table(sample.bodies[0])
        copy = SimpleNamespace(header=tuple(rows[0]), rows=tuple(map(tuple, rows[1:])))
        rebuilt = mapping.material(copy,tuple(form["coverage"]["shown"]))
        require(not isinstance(rebuilt,str)
                and native._first_packet(rebuilt.text,rebuilt.question,rebuilt.options)==raw
                and sorted(rebuilt.shown_columns)==form["coverage"]["shown_columns"]
                and record["targets"] == {"direction":3}, "native preview differs from physical sample")
        return
    restored = matrix.restore(sample.kind,text)
    require(matrix.card(sample.kind,restored)==text, "different matrix encoding")
    if sample.kind=="issuer":
        issuer(sample,restored,record["targets"])
    else:
        window(sample,restored,record["targets"])
    full = json.dumps(restored,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    original = native._first_packet(full,q["instructions"],q["criteria"])
    require(len(original)==form["full_request_bytes"] and sha256(original).hexdigest()==form["full_request_sha256"],
            "changed material in compact question")
