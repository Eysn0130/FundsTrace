"""Check the public synthetic inputs and the 0.2.1 UI export. Requires openpyxl."""
import csv
import hashlib
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

HERE = Path(__file__).resolve().parents[1]
CASE = HERE.parents[1] / "docs/examples/harbor-path"
CSV = CASE / "fundstrace-synthetic.csv"
EXCEL = HERE / "editor/archive/assets/yunshan.xlsx"


def check():
    with CSV.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.reader(source))
    assert hashlib.sha256(CSV.read_bytes()).hexdigest() == (
        "ae8791ec2d6f43000ae03460df0e3f411518dceb305208e3cbb13af01d42e976"
    )
    original = load_workbook(CSV.with_suffix(".xlsx"), read_only=True)
    assert rows == [list(r) for r in original.active.values]
    entries = rows[1:]
    assert len(entries) == len({r[0] for r in entries}) == 12
    assert {(r[6], r[8]) for r in entries} == {("支出", "CNY")}
    edges = {}
    for row in entries:
        key = row[3][4], row[5][4]
        edges[key] = edges.get(key, Decimal(0)) + Decimal(row[7])
    assert len({r[i] for r in entries for i in (3, 5)}) == 7
    assert {"".join(k): str(v) for k, v in edges.items()} == {
        "AB": "480000.00", "BC": "182500.50", "BD": "120000.00",
        "BE": "175000.50", "CF": "162500.50", "DF": "110000.00",
        "EF": "165000.50", "FG": "437501.00",
    }
    for col, account, count, total in [(3, "B", 4, "477501.00"), (5, "F", 4, "437501.00")]:
        group = [Decimal(r[7]) for r in entries if r[col] == f"SYN-{account}001"]
        assert len(group) == count and sum(group) == Decimal(total)
    for i, payer, payee in [(9, "星桥商贸", "青禾工程"), (10, "青禾工程", "远帆供应")]:
        r = rows[i - 1]
        assert (r[0], r[2], r[4], r[7]) == (f"SYN-PATH-{i-1:03d}", payer, payee, "2500.25")
    book = load_workbook(EXCEL, read_only=True)
    assert len(book.sheetnames) == 6
    tracked = list(book["追踪流水"].values)[1:]
    observations = list(book["原始账簿观察"].values)[1:]
    assert len(tracked) == len(observations) == 12
    assert sorted((r[1], r[0], r[2], r[3], r[5], r[6], r[8], r[9], r[10]) for r in tracked) == sorted(
        tuple(r[:6] + r[7:]) for r in entries
    )
    assert sorted((r[8], r[6], r[7], r[3], r[5]) for r in observations) == sorted(
        (r[0], r[3], r[5], r[7], r[8]) for r in entries
    )
    with ZipFile(EXCEL) as package:
        for name in package.namelist():
            data = package.read(name)
            assert not any(x in data for x in (b'TargetMode="External"', b'/tmp/', b'/workspace/', b'<f>'))
    print("Verified CSV, XLSX, 12 transactions, 12 source observations, 7 accounts, 8 edges and 6 sheets.")


if __name__ == "__main__":
    check()
