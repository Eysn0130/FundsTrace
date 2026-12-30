"""Cross-check the presentation set against the synthetic statement, offline.

Run in this directory with Python 3.10 or later. Does not start an office suite,
evaluate spreadsheet formulas, access the application, or use real accounts.
"""
from collections import Counter
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from json import loads
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from verify_network import HUB, NEXT, SOURCE, check, parse, verify


DIGESTS = {
    "analysis.docx": "ea20a3f2db260548d62e1ddfc16ed45ff9265dc687f8c41108f1aba9779f999d",
    "concentration.pptx": "21348d03a6e4444750947fa7387ad0fb9709b25a076237d1b2aa151b74e056e6",
    "connections.canvas": "94ae3e36a502edbdbbd9b1c0aaf5b8efc49fa080879819610219714e33b1cafb",
    "transfers.xlsx": "69b2ae735c42254371eeddefdadf85e9cedc7b2fad42756ab0e83de879cf9894",
}
ROOT = SOURCE.parent
ONE_DAY = 86_400


def money(cents):
    return f"{Decimal(cents) / 100:,.2f}"


def number(value):
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def body_text(archive, path):
    tree = ET.fromstring(archive.read(path))
    return " ".join(t.text or "" for t in tree.findall(".//{*}t"))


def table(archive, index, strings):
    tree = ET.fromstring(archive.read(f"xl/worksheets/sheet{index}.xml"))
    check(not tree.findall(".//*[@hidden='1']"), "Unexpected hidden row or column")
    cells = {}
    formulas = 0
    for cell in tree.findall(".//{*}c"):
        value = cell.findtext("{*}v")
        formula = cell.find("{*}f")
        if formula is not None:
            check(value is not None and cell.get("t") in {None, "n"}, "Missing numeric result")
            formulas += 1
        if value is not None:
            cells[cell.get("r")] = strings[int(value)] if cell.get("t") == "s" else Decimal(value)
    return cells, formulas


def workbook(path: Path, names, payments) -> None:
    with ZipFile(path) as archive:
        strings = [s.text for s in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall(".//{*}t")]
        content = [table(archive, i, strings) for i in range(1, 7)]
        check([count for _, count in content] == [22, 110, 6144, 15, 26, 1202], "Formula counts")
        home, daily, accounts, targets, sequence, ledger = [cells for cells, _ in content]

    def expect(sheet, cell, expected):
        if sheet.get(cell) != expected:
            raise ValueError(f"Unexpected {cell} in {sheet['A1']}")

    def pct(sheet, cell, cents, amount):
        check(abs(sheet[cell] - Decimal(cents) / amount) < Decimal("1e-14"), f"Ratio {cell}")

    dates, paid, received, spent, earn = (Counter() for _ in range(5))
    total_by_day = Counter()
    epoch = datetime(1899, 12, 30)
    for p in payments:
        r = str(p.row + 3)
        for col, item in zip("ABEFGHI", (p.row, p.ref, p.payer, names[p.payer],
                                         p.payee, names[p.payee], Decimal(p.cents) / 100)):
            expect(ledger, col + r, item)
        delta = p.time - epoch
        check(abs(ledger["C" + r] * ONE_DAY - int(delta.total_seconds())) < Decimal("0.001"), "Clock")
        expect(ledger, "D" + r, delta.days)
        dates[p.time.day] += 1
        total_by_day[p.time.day] += p.cents
        paid[p.payer] += p.cents
        received[p.payee] += p.cents
        spent[p.payer] += 1
        earn[p.payee] += 1

    for day in range(7, 29):
        r = str(day - 2)
        expect(daily, "A" + r, (datetime(2026, 4, day) - epoch).days)
        expect(daily, "B" + r, dates[day])
        amount = Decimal(total_by_day[day]) / 100
        expect(daily, "D" + r, amount)
        expect(daily, "F" + r, number(amount / dates[day]))
        pct(daily, "C" + r, dates[day], len(payments))
        pct(daily, "E" + r, total_by_day[day], total_by_day.total())
    check(dates.most_common(1) == [(21, 169)] and total_by_day.most_common(1) == [(16, 115179230)], "Peaks")
    peak = [p for p in payments if p.time.day == 16 and HUB in {p.payer, p.payee}]
    check(len(peak) == 4 and sum(p.cents for p in peak) == 111191568, "Peak account")

    keys = set()
    previous = None
    for i in range(1, 1025):
        r = str(i + 4)
        key = accounts["B" + r]
        keys.add(key)
        gross = received[key] + paid[key]
        check(previous is None or gross <= previous, "Rank order")
        previous = gross
        for col, value in zip("ACDF", (i, names[key], earn[key], spent[key])):
            expect(accounts, col + r, value)
        for col, cents in zip("EGHI", (received[key], paid[key], gross, received[key] - paid[key])):
            expect(accounts, col + r, Decimal(cents) / 100)
    check(keys == set(names), "Account coverage")
    for col, cents in zip("ACE", (received[HUB], paid[HUB], received[HUB] - paid[HUB])):
        expect(home, col + "5", Decimal(cents) / 100)
    ranked = sorted((p for p in payments if p.payer == HUB), key=lambda p: -p.cents)
    running = 0
    for i, p in enumerate(ranked):
        running += p.cents
        r = str(i + 5)
        for col, val in zip("BCDEH", (HUB, names[p.payee], p.payee, Decimal(p.cents) / 100, p.row)):
            expect(targets, col + r, val)
        pct(targets, "F" + r, p.cents, paid[HUB])
        pct(targets, "G" + r, running, paid[HUB])
        for col, key in zip("ADEFG", "CEFGH"):
            expect(home, col + str(9 + i), targets[key + r])
        if i == 2:
            pct(home, "G5", running, paid[HUB])

    movement = [p for p in payments if NEXT in (p.payer, p.payee)]
    net = 0
    for i, p in enumerate(movement, 5):
        incoming = p.payee == NEXT
        net += p.cents if incoming else -p.cents
        expect(sequence, "A" + str(i), p.row)
        expect(sequence, "B" + str(i), p.ref)
        expect(sequence, ("F" if incoming else "G") + str(i), Decimal(p.cents) / 100)
        expect(sequence, "H" + str(i), Decimal(net) / 100)
    for i, cents in enumerate([movement[0].cents, movement[1].cents, sum(p.cents for p in movement[2:])]):
        expect(home, "C" + str(16 + i), Decimal(cents) / 100)


def main():
    data = SOURCE.read_bytes()
    verify(data)
    names, payments = parse(data)
    for file, digest in DIGESTS.items():
        check(sha256((ROOT / file).read_bytes()).hexdigest() == digest, file)
    workbook(ROOT / "transfers.xlsx", names, payments)
    with ZipFile(ROOT / "analysis.docx") as archive:
        report = body_text(archive, "word/document.xml")
    with ZipFile(ROOT / "concentration.pptx") as archive:
        deck = " ".join(body_text(archive, f"ppt/slides/slide{i}.xml") for i in range(1, 5))
    raw = (ROOT / "connections.canvas").read_text(encoding="utf-8")
    board = loads(raw)
    nodes = {v["id"]: v for v in board["nodes"]}
    check(len(nodes) == 21 and len(board["edges"]) == 16, "Board size")
    check(all(v["type"] in {"group", "text"} for v in nodes.values()), "Unexpected attachment")
    links = set()
    for e in board["edges"]:
        check({e["fromNode"], e["toNode"]} <= nodes.keys(), "Broken link")
        if e["toEnd"] == "arrow":
            links.add(tuple(HUB if x == "hub" else x for x in (e["fromNode"], e["toNode"])))
    focus = [p for p in payments if HUB in (p.payer, p.payee)]
    check(links == {(p.payer, p.payee) for p in focus}, "Directed links")
    for key in {x for pair in links for x in pair} - {HUB}:
        matches = [p for p in focus if key in (p.payer, p.payee)]
        check(names[key] in nodes[key]["text"] and money(sum(p.cents for p in matches)) in nodes[key]["text"],
              "Board counterparty")
        check(all(str(p.row) in nodes[key]["text"] for p in matches), "Row number")
    for value in ("77.16%", "1,846,298.13", "1,425,369.34", "361,279.92", "50,918.16", "522,597.86"):
        check(all(value in t for t in (report, deck, raw)), f"Text in three formats · {value}")
    print("Four files verified · 7,519 formula results · 10 payment arrows · 6 reference links")


if __name__ == "__main__":
    main()
