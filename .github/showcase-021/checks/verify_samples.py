"""Check only the four public, synthetic examples distributed with this campaign."""

import csv
import hashlib
import json
import posixpath
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1] / "samples"
TOTAL = Decimal("14291.65")
FIRST = Decimal("12430.86")
SECOND = Decimal("1860.79")
REFERENCE = "DZ-2604-17"
ORIGINAL = "3f3f5057520cac1bbfb1cd96348918df4ea1a1e5da52c2c070ac017d9cbfb25b"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_network(arcs):
    """Follow the five changes of focus in meeting.mp4. Reversing a lookup never reverses a payment."""
    start, carrier, packaging, warehouse = "FT-3917", "FT-8046", "FT-9381", "FT-8603"
    selected = {
        (start, carrier): [(8, FIRST), (11, SECOND)],
        (start, packaging): [(12, Decimal("5100.10"))],
        (carrier, warehouse): [(16, Decimal("3340.96"))],
        (packaging, warehouse): [(18, Decimal("4240.27"))],
    }
    for relation, entries in selected.items():
        require(arcs.get(relation) == entries, f"Entries for {relation}")

    def payees(account):
        return {right for left, right in arcs if left == account}

    require(payees(carrier) & payees(packaging) == {warehouse}, "Common payee")
    focuses = [start, carrier, warehouse, packaging, start]
    for focus, count in zip(focuses, [6, 4, 4, 5, 6]):
        incident = {pair for pair in arcs if focus in pair}
        neighbors = {account for pair in incident for account in pair}
        require((len(neighbors), len(incident)) == (count, count - 1), f"Focus on {focus}")


def check_csv():
    statement = ROOT / "北仓运费.csv"
    data = statement.read_bytes().replace(b"\r\n", b"\n")
    original = data.replace(b"\n", b"\r\n")
    require(hashlib.sha256(original).hexdigest() == ORIGINAL, "Statement changed")
    with statement.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    require(len(rows) == len({r["交易流水号"] for r in rows}) == 22, "Transaction IDs")
    accounts, arcs, matched = set(), defaultdict(list), []
    gross = Decimal(0)
    for line, row in enumerate(rows, 2):
        require(row["币种"] == "CNY", f"Currency on row {line}")
        require(row["收支标志"] in ("收入", "支出"), f"Direction on row {line}")
        require(len(row) == 10, f"Columns on row {line}")
        for field in row.values():
            require(not field.lstrip().startswith(("=", "+", "-", "@")), f"Cell on row {line}")
        payer, recipient = row["本方账号"], row["对方账号"]
        if row["收支标志"] == "收入":
            recipient, payer = payer, recipient
        accounts.update((payer, recipient))
        amount = Decimal(row["交易金额"])
        arcs[payer, recipient].append((line, amount))
        gross += amount
        if (payer, recipient) == ("FT-3917", "FT-8046"):
            require(REFERENCE in row["摘要"], f"Reference on row {line}")
            matched.append((line, row["交易时间"], row["交易流水号"], amount))
    require(len(accounts) == 16 and len(arcs) == 17, "Network size")
    check_network(arcs)
    require(gross == Decimal("145391.19"), "Gross sum across all 22 entries")
    require(
        matched == [
            (8, "2026-05-07 17:34:31", "YS26-0507-4676", FIRST),
            (11, "2026-05-08 15:43:35", "YS26-0508-9305", SECOND),
        ],
        "North Warehouse payment details",
    )
    require(18 * 628 + Decimal("1126.86") == FIRST, "Scheduled trips")
    require(2 * 745 + Decimal("184.65") + Decimal("186.14") == SECOND, "Night trips")
    require(FIRST + SECOND == TOTAL == Decimal("14611.65") - 2 * 160, "Final bill")


def check_text(text, source):
    for token in (
        "合成", "14,611.65", "320.00", "22:18", "22:43", "岚汀食品", "汐桥冷运",
        f"{FIRST:,.2f}", f"{SECOND:,.2f}", f"{TOTAL:,.2f}", REFERENCE,
    ):
        require(token in text, f"{source} lacks {token}")


def check_board():
    board = json.loads((ROOT / "review.canvas").read_text(encoding="utf-8"))
    nodes = {n["id"] for n in board["nodes"]}
    edges = {e["id"] for e in board["edges"]}
    require(len(nodes) == len(board["nodes"]) == 9, "Board nodes")
    require(len(edges) == len(board["edges"]) == 8, "Board edges")
    require(all(n["type"] == "text" for n in board["nodes"]), "Text-only board")
    text = "\n".join(n["text"] for n in board["nodes"])
    require(not re.search(r"https?://|file:|!\[|<\w", text, flags=re.I), "External board reference")
    check_text(text, "Canvas")
    adjacent = defaultdict(set)
    for edge in board["edges"]:
        left, right = edge["fromNode"], edge["toNode"]
        require({left, right} <= nodes and left != right, "Missing board endpoint or loop")
        adjacent[left].add(right)
        adjacent[right].add(left)
    reached = {"contract"}
    for _ in range(len(nodes)):
        reached |= {n for key in reached for n in adjacent[key]}
    require(reached == nodes, "Disconnected board")


def check_office(filename):
    # This is a content regression check for these authored files, not an Office security scanner.
    strings = []
    with ZipFile(ROOT / filename) as doc:
        names = set(doc.namelist())
        require(len(names) == len(doc.namelist()) and doc.testzip() is None, filename)
        if filename.endswith(".pptx"):
            slides = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            require(len(slides) == 3, "Presentation length")
        for name in sorted(names):
            require(name.endswith((".xml", ".rels")), f"Unexpected binary {name}")
            require(not any(part in name.lower() for part in (
                "notesslides", "notesmasters", "comments", "embeddings", "printersettings", "thumbnail",
            )), f"Unexpected attachment or note in {name}")
            member = doc.getinfo(name)
            require(not member.comment and not member.extra and not doc.comment, f"Archive metadata in {name}")
            require(not name.startswith(("/", "customXml/")) and ".." not in name, name)
            data = doc.read(name)
            require(not re.search(rb"<!ENTITY|<!DOCTYPE|file:|mailto:|/(?:tmp|workspace|home|users|root|private)/|[a-z]:\\[a-z]", data, re.I), name)
            root = ElementTree.fromstring(data)
            if name.endswith(".rels"):
                base = posixpath.dirname(posixpath.dirname(name))
                for link in root:
                    target = link.attrib["Target"]
                    require(link.get("TargetMode") != "External", name)
                    actual = posixpath.normpath(posixpath.join(base, target)).lstrip("/")
                    require(actual in names, f"Missing target {actual}")
            for node in root.iter():
                tag = node.tag.split("}")[-1]
                require(tag not in {"hyperlink", "altChunk", "oleObject", "instrText", "hlinkClick"}, tag)
                require(tag not in {
                    "delText", "vanish", "webHidden", "del", "ins", "commentReference", "hlinkHover",
                    "lastModifiedBy", "lastPrinted", "modified", "created",
                }, f"Hidden content or edit history in {name}")
                require(node.get("hidden") not in {"1", "true"} and node.get("show") not in {"0", "false"},
                        f"Hidden element in {name}")
                if tag == "creator":
                    require(node.text == "循迹 FundsTrace", f"Unexpected author in {name}")
                if name.startswith(("ppt/slideLayouts/", "ppt/slideMasters/")):
                    require(tag not in {"t", "fld", "ph"}, f"Unused template field in {name}")
                if tag == "t" and name.startswith(("word/document.", "word/footer", "ppt/slides/slide")):
                    strings.append(node.text or "")
    check_text("".join(strings), filename)


if __name__ == "__main__":
    check_csv()
    check_board()
    check_office("review.docx")
    check_office("briefing.pptx")
    print("Verified 22 transactions, 16 accounts and 17 directed pairs.")
    print("Verified five graph views. Rows 16 and 18 identify the same payee, FT-8603.")
    print("Rows 8 + 11 match the Word note, Canvas board and three slides. CNY 14,291.65.")
