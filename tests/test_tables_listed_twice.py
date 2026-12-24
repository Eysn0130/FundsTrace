"""A file that holds the same table twice counts it once, whatever its rows write (ruling of 2026-12-24, 14:17).

Ten tables, five pairs the same in every cell, with rows of one account under two numbers: the file states what one
table of each pair states. Synthetic rows only.
"""
import pytest

from test_overlap_reading_context import single
from test_posting_prints import ACCOUNT, CARD, HEAD, SECOND, asked, carried, counted, ledger, table
from test_table_structure_reading import workbook_bytes


def _tables(stamp, blank, parts=5):
    """Tables of an account each; every third row stands under both of its cards."""
    made = []
    for part in range(parts):
        rows = []
        for number, row in enumerate(ledger(6)):
            cells = dict(zip(HEAD, row))
            cells.update({"交易账号": f"{ACCOUNT}{part}", "交易时间": f"2025-01-{3 + number:02d}{cells['交易时间'][10:]}"[:stamp],
                          "交易卡号": f"{CARD}{part}", "交易流水号": f"SYN{part}{number:05d}"})
            cells.update(dict.fromkeys(blank, ""))
            rows.append(list(cells.values()))
            if number % 3 == 0:
                rows.append(list({**cells, "交易卡号": f"{SECOND}{part}"}.values()))
        made.append((HEAD, rows))
    return made


def _uploads(kind, tables):
    if kind == "files":
        return carried("csv", tables)
    if kind == "zip":
        return carried("zip", tables)
    if kind == "one sheet":
        return [("book.xlsx", workbook_bytes([("Synthetic", [line for head, rows in tables for line in (head, *rows)])]))]
    return [("book.xlsx", workbook_bytes([(f"表{number}", [head, *rows]) for number, (head, rows) in enumerate(tables)]))]


WRITES = {"all": (19, ()), "no number": (19, ("交易流水号",)), "days": (10, ()), "days no number": (10, ("交易流水号",)),
          "days alone": (10, ("交易流水号", "交易后余额")), "minutes alone": (16, ("交易流水号", "交易后余额"))}


@pytest.mark.parametrize("kind,writes", [
    *((kind, writes) for kind in ("workbook", "one sheet") for writes in WRITES), ("zip", "days no number"), ("zip", "days alone"),
    ("files", "days no number"), ("files", "days alone")])
def test_five_pairs_of_the_same_table_state_what_one_of_each_does(client, make_case, kind, writes):
    stamp, blank = WRITES[writes]
    # A file each is an import each: two pairs say what five do.
    once = _tables(stamp, blank, 2 if kind == "files" else 5)
    twice = [each for each in once for _ in range(2)]
    results = []
    for tables in (once, twice, [*once, *once[::-1]]):
        case = make_case(f"SYN pairs {len(results)}")
        for name, body in _uploads(kind, tables):
            single(client, case, name, body)
        results.append((counted(client, case), asked(client, case)))
    assert results[1:] == results[:1] * 2
    if writes in ("all", "no number", "days"):
        assert results[0] == ((30, [("CNY", "375.00")]), 0)


@pytest.mark.parametrize("turned", [False, True], ids=["pairs first", "one of each first"])
def test_the_pairs_and_one_of_each_in_two_files_state_the_same(client, make_case, turned):
    once = _tables(10, ("交易流水号",))
    files = [_uploads("workbook", [each for each in once for _ in range(2)])[0], ("one.csv", table([row for _, rows in once for row in rows]))]
    case = make_case("SYN pairs and one")
    for name, body in files[::-1] if turned else files:
        single(client, case, name, body)
    # Two rows of a day under two cards show too little to be one: both count, and are asked about once.
    assert (counted(client, case), asked(client, case)) == ((40, [("CNY", "490.00")]), 10)


def test_a_sheet_adds_what_the_same_sheet_beside_it_lacks(client, make_case):
    """Two rows alike in one sheet are two payments there; the other sheet lists one of them and a row of its own."""
    row = dict(zip(HEAD, ledger(1)[0]), 交易时间="2025-01-03", 交易流水号="", 交易后余额="")
    other = {**row, "交易金额": "7.00"}
    book = workbook_bytes([("甲", [HEAD, *[list(row.values())] * 2]), ("乙", [HEAD, list(row.values()), list(other.values())])])
    case = make_case("SYN sheets overlap")
    single(client, case, "book.xlsx", book)
    assert counted(client, case) == (3, [("CNY", "27.00")])
