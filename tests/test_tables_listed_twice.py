"""A file that holds the same table twice counts it once, whatever its rows write (ruling of 2026-12-24, 14:17).

Ten tables, five pairs the same in every cell, with rows of one account under two numbers: the file states what one
table of each pair states. Synthetic rows only.
"""
import csv
import io
import zipfile

import pytest

from test_cross_source_support import CSV_HEADERS, base_rows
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
    # The holder's five accounts move alike to the balance, and the numbers of each only count its rows, which tells neither one
    # payment nor two (2026-12-29): the accounts are asked about, one group for each of the six days.
    if writes in ("all", "days"):
        assert results[0] == ((30, [("CNY", "375.00")]), 6)
    if writes == "no number":
        # The first posting of each table stands under both cards and no balance stands before it, so its one balance
        # proves nothing: both count and are asked (decision table row 4, 2026-12-26), in the group of their day.
        assert results[0] == ((35, [("CNY", "425.00")]), 6)


@pytest.mark.parametrize("turned", [False, True], ids=["pairs first", "one of each first"])
def test_the_pairs_and_one_of_each_in_two_files_state_the_same(client, make_case, turned):
    once = _tables(10, ("交易流水号",))
    files = [_uploads("workbook", [each for each in once for _ in range(2)])[0], ("one.csv", table([row for _, rows in once for row in rows]))]
    case = make_case("SYN pairs and one")
    for name, body in files[::-1] if turned else files:
        single(client, case, name, body)
    # Two rows of a day under two cards show too little to be one: both count, and are asked about once, together with
    # the rows of the same day, amount and balance under the holder's other accounts: one group for each of the six days.
    assert (counted(client, case), asked(client, case)) == ((40, [("CNY", "490.00")]), 6)


def test_a_sheet_that_only_shares_a_row_with_another_is_no_copy_of_it(client, make_case):
    """A day and an amount alone: the sheets differ, so each row counts, and those alike are asked about."""
    row = dict(zip(HEAD, ledger(1)[0]), 交易时间="2025-01-03", 交易流水号="", 交易后余额="")
    other = {**row, "交易金额": "7.00"}
    book = workbook_bytes([("甲", [HEAD, *[list(row.values())] * 2]), ("乙", [HEAD, list(row.values()), list(other.values())])])
    case = make_case("SYN sheets overlap")
    single(client, case, "book.xlsx", book)
    assert (counted(client, case), asked(client, case)) == ((4, [("CNY", "37.00")]), 1)


def _exports(rows, *, end="\n", quoted=False, bom=True, name="a", **change):
    """The 37 columns of a uniform feedback export, as one writer or another saves them."""
    base, lines = base_rows()[0], []
    for row in rows:
        cells = dict(zip(HEAD, row))
        line = {**base, "本方账号": cells["交易账号"], "本方卡号": cells["交易卡号"], "交易时间": cells["交易时间"], "借贷标志": cells["收付标志"],
                "交易金额": cells["交易金额"], "交易余额": cells["交易后余额"], "交易流水号": cells["交易流水号"], "交易对方账号": cells["对方账号"], **change}
        lines.append([line.get(heading, "") for heading in CSV_HEADERS])
    text = io.StringIO(newline="")
    csv.writer(text, lineterminator=end, quoting=csv.QUOTE_ALL if quoted else csv.QUOTE_MINIMAL).writerows([CSV_HEADERS, *lines])
    return f"d/{name}.csv", text.getvalue().encode("utf-8-sig" if bom else "utf-8")


def _zipped(*files):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for name, body in files:
            archive.writestr(name, body)
    return "export.zip", packed.getvalue()


@pytest.mark.parametrize("other", [{"end": "\r\n"}, {"quoted": True, "bom": False}], ids=["line ends", "quotes and no mark"])
@pytest.mark.parametrize("numbered", [True, False])
def test_one_table_saved_twice_in_an_archive_counts_once_whatever_its_bytes(client, database, make_case, other, numbered):
    """Five tables, each saved a second time with other bytes and the same cells, some rows under both cards. The rows
    of the holder's five accounts are alike in second, amount and balance, and their numbers only count the rows of each: one group
    for each of the six days is asked. Without numbers the first posting of each, with no balance before it, counts under both cards
    and is asked with them (row 4)."""
    once = [rows for _, rows in _tables(19, () if numbered else ("交易流水号",))]
    first = [_exports(rows, name=f"a{part}") for part, rows in enumerate(once)]
    second = [_exports(rows, name=f"b{part}", **other) for part, rows in enumerate(once)]
    results = []
    for files in (first, [file for pair in zip(first, second) for file in pair], [*second, *first]):
        case = make_case(f"SYN archive {len(results)}")
        single(client, case, *_zipped(*files))
        results.append((counted(client, case), asked(client, case)))
    assert results == [((30, [("CNY", "375.00")]) if numbered else (35, [("CNY", "425.00")]), 6)] * 3
    if numbered:
        return
    # Each account's row under its two cards is a pair of its own in the group of its day: answered as one, it counts once.
    cards = database.q_raw("""select p.group_key,p.left_id,p.right_id,l.self_account own from same_side_group_pairs p
        join flows l on l.case_id=p.case_id and l.id=p.left_id join flows r on r.case_id=p.case_id and r.id=p.right_id
        where p.case_id=? and p.judged is null and l.self_account=r.self_account and l.amount=10""", [case])
    assert len({pair["own"] for pair in cards}) == len(cards) == 5
    answer = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": cards[0]["group_key"], "member_ids": [str(cards[0]["left_id"]), str(cards[0]["right_id"])], "verdict": "same",
        "analysis_revision": client.get("/api/graph", params={"case_id": case}).json()["analysis_revision"]})
    assert answer.status_code == 200, answer.text
    assert counted(client, case) == (34, [("CNY", "415.00")])


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("change", [{}, {"交易摘要": "往来"}, {"日志号": "LOG9"}], ids=["the same", "another summary", "another number"])
def test_what_two_files_of_an_archive_both_list_counts_once_unless_an_issued_number_differs(client, make_case, turned, change):
    """One second, number and balance are one posting, whatever text another column writes. Another log number in the
    other file tells two postings, and each of the four is asked about (decision table row 2)."""
    rows = ledger(12)
    files = [_exports(rows[:8], name="a", 日志号="LOG1"), _exports(rows[4:], name="b", **{"日志号": "LOG1", **change})]
    case = make_case("SYN archive overlap")
    single(client, case, *_zipped(*(files[::-1] if turned else files)))
    # 10.00 to 21.00 once each; the four both files list are 14.00 to 17.00.
    expected = (16, [("CNY", "248.00")]), 4
    assert (counted(client, case), asked(client, case)) == (expected if "日志号" in change else ((12, [("CNY", "186.00")]), 0))


@pytest.mark.parametrize("stamp", [10, 16])
def test_a_day_that_two_pages_share_keeps_the_payment_each_of_them_lists(client, make_case, stamp):
    """Two sheets are two pages of one book; the same amount stands last on one and first on the other."""
    rows = [dict(zip(HEAD, row), 交易流水号="", 交易后余额="") for row in ledger(10)]
    for number, row in enumerate(rows):
        row["交易时间"] = f"2025-01-{3 + number:02d} 10:07:00"[:stamp]
    rows[5] = dict(rows[4])
    pages = [[list(row.values()) for row in part] for part in (rows[:5], rows[5:])]
    case = make_case("SYN pages")
    single(client, case, "book.xlsx", workbook_bytes([(f"第{number}页", [HEAD, *page]) for number, page in enumerate(pages, 1)]))
    assert (counted(client, case)[0], asked(client, case)) == (10, 1)


def test_two_sheets_alike_below_two_card_numbers_are_two_tables(client, make_case):
    """The card stands above the heading alone: what is above a table belongs to it."""
    place = HEAD.index("交易卡号")
    fees = [[cell for index, cell in enumerate(row) if index != place]
            for row in ledger(4, 交易流水号="", 交易后余额="", 摘要="月费")]
    head = [heading for heading in HEAD if heading != "交易卡号"]
    case = make_case("SYN cards above")
    single(client, case, "book.xlsx", workbook_bytes([(f"表{number}", [[f"交易卡号：{card}"], head, *fees]) for number, card in enumerate((CARD, SECOND))]))
    assert (counted(client, case)[0], asked(client, case)) == (8, 4)
