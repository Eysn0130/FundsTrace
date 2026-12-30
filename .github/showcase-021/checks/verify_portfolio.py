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
    "analysis.docx": "dff43c53b139159db65f0d4c1a946c3e38efdd027fea28438edc4173f7688c00",
    "concentration.pptx": "0c63446154bb3ccf6ce9859df2e537f0354b36bbb3f85ba6fc4556fe4f8db65a",
    "connections.canvas": "d705600c3684abff2180bbbd1eed1e7ae87db128360c4f0d4f0c5a3b95f6fd66",
    "transfers.xlsx": "1866756dbf18942c70c5d32b638f078e9685167c681e291a050e77a266538863",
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
        content = [table(archive, i, strings) for i in range(1, 9)]
        check([count for _, count in content] == [34, 110, 6144, 15, 26, 36, 33, 1202], "Formula counts")
        home, daily, accounts, targets, sequence, destinations, steps, ledger = (
            cells for cells, _ in content
        )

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

    after = movement[2:]
    keys = Counter()
    count = Counter()
    running = 0
    for j, p in enumerate(after):
        running += p.cents
        keys[p.payee] += p.cents
        count[p.payee] += 1
        for letter, value in zip("ABDEFGH", (
            j + 1, p.row, p.payee, names[p.payee], Decimal(p.cents) / 100,
            Decimal(running) / 100, Decimal(running - movement[1].cents) / 100,
        )):
            expect(steps, letter + str(j + 5), value)
        elapsed = int((p.time - epoch).total_seconds())
        check(abs(steps[f"C{j + 5}"] * ONE_DAY - elapsed) < Decimal("0.001"), "Payment time")
        expect(steps, "I" + str(j + 5), "低于" if j < 7 else "首次超过" if j == 7 else "高于")
    running = 0
    for j, (key, total) in enumerate(keys.most_common()):
        r = str(j + 5)
        running += total
        original = [p.row for p in after if p.payee == key]
        for letter, value in zip("ABCDEHI", (j + 1, names[key], key, count[key], Decimal(total) / 100,
                                              original[0], original[1] if count[key] == 2 else None)):
            expect(destinations, letter + r, value)
        pct(destinations, "F" + r, total, keys.total())
        pct(destinations, "G" + r, running, keys.total())
        if j < 3:
            for col, letter in zip("ABCDEFGH", "BCDEFGHI"):
                expect(home, col + str(22 + j), destinations.get(letter + r))


def documents(names, payments):
    with ZipFile(ROOT / "analysis.docx") as archive:
        report = body_text(archive, "word/document.xml")
        tree = ET.fromstring(archive.read("word/document.xml"))
        def cell_text(cell):
            return " ".join("".join(t.text or "" for t in cell.findall(".//{*}t")).split())

        rows = [
            [[cell_text(cell) for cell in row.findall("./{*}tc")] for row in tbl.findall("./{*}tr")]
            for tbl in tree.findall(".//{*}tbl")
        ]
        check(list(map(len, rows)) == [4, 3, 6, 7, 7, 5, 11, 4, 13, 15], "Report tables")
    with ZipFile(ROOT / "concentration.pptx") as archive:
        slides = [body_text(archive, f"ppt/slides/slide{i}.xml") for i in range(1, 11)]
        check(len(ET.fromstring(archive.read("ppt/presentation.xml")).findall(
            "./{*}sldIdLst/{*}sldId")) == len(slides), "Slide count")

    for ix, key in enumerate((HUB, NEXT)):
        expected = []
        for p in payments:
            if key in (p.payer, p.payee):
                incoming = p.payee == key
                expected.append([str(p.row), p.time.strftime("%m-%d %H:%M:%S"),
                                 names[p.payer if incoming else p.payee],
                                 money(p.cents) if incoming else "—",
                                 "—" if incoming else money(p.cents)])
        check(rows[ix + 8][1:-1] == expected, "Statement appendix")

    cutoff = next(p for p in payments if p.row == 443)
    after = [p for p in payments if p.payer == NEXT and p.time > cutoff.time]
    sums, counts = Counter(), Counter()
    for p in after:
        sums[p.payee] += p.cents
        counts[p.payee] += 1
    for i, (key, cents) in enumerate(sums.most_common(), 1):
        original = "、".join(str(p.row) for p in after if p.payee == key)
        percent = f"{number(Decimal(cents) * 100 / sums.total())}%"
        wanted = [names[key], key, str(counts[key]), money(cents), percent, original]
        check(rows[6][i] == wanted and all(s in slides[8] for s in wanted), "Recipient ranking")
    for i, length in enumerate((7, 8, 11), 1):
        subtotal = sum(p.cents for p in after[:length])
        p = after[length - 1]
        delta = subtotal - cutoff.cents
        diff = ("+" if delta >= 0 else "−") + money(abs(delta))
        check(rows[7][i][1:] == [money(p.cents), money(subtotal), diff, str(p.row)], "Cumulative table")
        check(money(subtotal) in slides[7] and diff[1:] in slides[7], "Step chart")
    for i, facts in enumerate((
        ["77.16%", "1,099,814.29", "1,065"], ["1,151,792.30", "703,937.11", "96.54%"],
        ["3,271,667.47", "934,795.94", "10,882,740.85"], ["420,928.79", "1,846,298.13", "1,425,369.34"],
        ["25.35%", "361,279.92", "443"], ["50,918.16", "47,418.68", "98,336.84"],
        ["57,870.23", "52,988.33", "110,858.56", "11,801.89"], ["96,572.04", "536"],
        ["58.65%", "306,487.27", "522,597.86"], [cutoff.ref, "77.16%", "58.65%"],
    )):
        check(all(s in slides[i] for s in ["合成数据", "S-1024.csv", *facts]), f"Slide {i + 1}")
    return report, " ".join(slides)


def main():
    data = SOURCE.read_bytes()
    verify(data)
    names, payments = parse(data)
    for file, digest in DIGESTS.items():
        check(sha256((ROOT / file).read_bytes()).hexdigest() == digest, file)
    workbook(ROOT / "transfers.xlsx", names, payments)
    report, deck = documents(names, payments)
    raw = (ROOT / "connections.canvas").read_text(encoding="utf-8")
    board = loads(raw)
    nodes = {v["id"]: v for v in board["nodes"]}
    check(len(nodes) == len(board["nodes"]) == 35 and len(board["edges"]) == 25, "Board size")
    check(all(v["type"] in {"group", "text"} for v in nodes.values()), "Unexpected attachment")
    links = set()
    for e in board["edges"]:
        check({e["fromNode"], e["toNode"]} <= nodes.keys(), "Broken link")
        if e["toEnd"] == "arrow":
            links.add(tuple(HUB if x == "hub" else x for x in (e["fromNode"], e["toNode"])))
    focus = [p for p in payments if HUB in (p.payer, p.payee)]
    after = [p for p in payments if p.payer == NEXT and p.row > 443]
    check(nodes["after"]["type"] == "text" and NEXT in nodes["after"]["text"], "Second account")
    check(links == {(p.payer, p.payee) for p in focus} | {("after", p.payee) for p in after},
          "Directed links")
    check(sum(e["toEnd"] == "arrow" for e in board["edges"]) == 19, "Payment groups")
    references = {(e["fromNode"], e["toNode"]) for e in board["edges"] if e["toEnd"] == "none"}
    check(references == {("hub", "spot"), ("hub", "conc"), (NEXT, "posted"), ("prior", "posted"),
                         ("posted", "after"), ("after", "limit")}, "Evidence links")
    amounts = Counter()
    for p in after:
        amounts[p.payee] += p.cents
    for key, total in amounts.items():
        content = nodes[key]["text"]
        original = "、".join(str(p.row) for p in after if p.payee == key)
        share = f"{number(Decimal(total) * 100 / amounts.total())}%"
        check(all(s in content for s in [names[key], money(total), original, share]), "Second ranking")
    for key in {x for p in focus for x in (p.payer, p.payee)} - {HUB}:
        matches = [p for p in focus if key in (p.payer, p.payee)]
        check(names[key] in nodes[key]["text"] and money(sum(p.cents for p in matches)) in nodes[key]["text"],
              "Board counterparty")
        check(all(str(p.row) in nodes[key]["text"] for p in matches), "Row number")
    for value in ("77.16%", "1,846,298.13", "1,425,369.34", "361,279.92", "50,918.16",
                  "522,597.86", "58.65%", "19,430.15"):
        check(all(value in t for t in (report, deck, raw)), f"Text in three formats · {value}")
    print("10 report tables · 10 slides · 7,600 formula results · 19 payment arrows · 6 reference links")


if __name__ == "__main__":
    main()
