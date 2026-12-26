"""Tables that state one posting twice count it once, whatever else the two rows write (posting-identity-v14).

Rulings of 2026-12-24 (07:37, 07:41, 07:50): one own account, one transaction number, one second, one side, one
amount and one balance are one posting. Another card, branch, transaction type, summary or remark is no other
posting, and of rows that print each other one always counts. The amounts are counted by hand. Synthetic rows only.
"""
import io
from itertools import permutations
import zipfile

import pytest

from test_historical_posting_support import _withdraw
from test_posting_prints import ACCOUNT, CARD, HEAD, SECOND, asked, carried, counted, load, money, table
from test_table_structure_reading import workbook_bytes

WIDE = [*HEAD, "交易类型", "交易网点名称", "备注"]


def ledger(count=6, first=0, **cells):
    """``count`` receipts of 10.00, 11.00 ... on one running balance."""
    rows, balance = [], 1000 + sum(range(10, 10 + first))
    for number in range(first, first + count):
        balance += 10 + number
        row = dict(zip(WIDE, [CARD, ACCOUNT, "合成甲", f"2025-01-03 {10 + number // 60}:{number % 60:02d}:07", "收", f"{10 + number}.00",
                              f"{balance}.00", "CNY", f"SYN{number:05d}", f"62220000777{number}", f"合成乙{number}", "货款",
                              "转账", "合成一支行", "一"]))
        rows.append([{**row, **cells}[name] for name in WIDE])
    return rows


OTHER = {"card": {}, "branch": {"交易网点名称": "合成二支行"}, "type and branch": {"交易网点名称": "合成二支行", "交易类型": "代付"},
         "texts and branch": {"交易网点名称": "合成二支行", "摘要": "往来", "备注": "二"}, "a branch on one": {"交易网点名称": ""}}


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("cells", OTHER.values(), ids=OTHER)
@pytest.mark.parametrize("count", [1, 6])
@pytest.mark.parametrize("turned", [False, True], ids=["one after the other", "row by row"])
def test_one_batch_under_two_cards_of_an_account_counts_once(client, make_case, carrier, cells, count, turned):
    listings = [ledger(count), ledger(count, 交易卡号=SECOND, **cells)]
    rows = [row for pair in zip(*listings) for row in pair] if turned else [row for listing in listings for row in listing]
    case = make_case()
    for turn in range(2):
        [upload] = carried(carrier, [(WIDE, [*rows, *ledger(1, first=30 + turn)])])
        result = load(client, case, upload)
        assert result["table_summary"]["unresolved"] == 0
        # The same batch again, twice in another file, is still one.
        flows, [(_, amount)] = counted(client, case)
        assert (flows, amount) == (count + 1 + turn, f"{sum(range(10, 10 + count)) + 40 + turn * 41}.00")
    assert asked(client, case) == 0


def without(rows, *headings):
    return [["" if name in headings else cell for name, cell in zip(WIDE, row)] for row in rows]


@pytest.mark.parametrize("order", permutations(range(3)), ids=lambda order: "".join("ABC"[turn] for turn in order))
@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_a_file_with_balances_and_one_with_numbers_are_told_one_by_a_third(client, make_case, kind, order):
    """Neither half tells the other; the export that writes both does, whichever comes first."""
    case, whole = make_case(), ledger(3)
    files = [without(whole, "交易流水号"), without(whole, "交易后余额"), whole]
    results = [load(client, case, upload) for upload in carried(kind, [(WIDE, files[turn]) for turn in order])]
    assert (counted(client, case), asked(client, case)) == ((3, [("CNY", money(3))]), 0)
    if kind == "csv":
        [third] = [result for turn, result in zip(order, results) if turn == 2]
        _withdraw(client, case, third)
        # What is left tells nothing: both halves count, and each pair is asked.
        flows, _ = counted(client, case)
        assert (flows, asked(client, case)) in ((6, 3), (3, 0))


@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_a_file_with_balances_and_one_with_numbers_alone_count_and_are_asked(client, make_case, kind):
    case, whole = make_case(), ledger(3)
    plain = [[row[:len(HEAD)] for row in without(whole, heading)] for heading in ("交易流水号", "交易后余额")]
    for upload in carried(kind, [(HEAD, rows) for rows in plain]):
        load(client, case, upload)
    assert (counted(client, case)[0], asked(client, case)) == (6, 3)


@pytest.mark.parametrize("packed", [False, True], ids=["workbook", "in an archive"])
@pytest.mark.parametrize("memo", ["货款", "往来"])
@pytest.mark.parametrize("blank,count,expected", [
    ((), 3, (3, 0)), (("交易流水号",), 3, (3, 0)), (("交易后余额",), 3, (3, 0)),
    # Neither a number nor a balance: rows whose two summaries differ count and are asked, however many (ruling of 2026-12-25).
    (("交易流水号", "交易后余额"), 3, (6, 3)), (("交易流水号", "交易后余额"), 25, (50, 25))])
def test_a_workbook_that_lists_its_rows_on_two_sheets_counts_them_once(client, make_case, packed, memo, blank, count, expected):
    case = make_case()
    first, second = ([row[:len(HEAD)] for row in without(ledger(count, 摘要=text), *blank)] for text in ("货款", memo))
    name, data = "w.xlsx", workbook_bytes([("全部", [HEAD, *first]), ("分表", [HEAD, *second])])
    if packed:
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr(name, data)
        name, data = "w.zip", stream.getvalue()
    load(client, case, (name, data))
    if first == second:
        # The same sheet in every cell is one sheet, however little it shows (ruling of 2026-12-24, 14:17).
        expected = count, 0
    assert (counted(client, case)[0], asked(client, case)) == expected


def test_what_two_sheets_of_a_workbook_state_each_counts(client, make_case):
    """One second may pay twice; each sheet lists other postings of it."""
    case, rows = make_case(), [row[:len(HEAD)] for row in ledger(4)]
    load(client, case, ("w.xlsx", workbook_bytes([("一", [HEAD, *rows[:2]]), ("二", [HEAD, *rows[1:]])])))
    assert (counted(client, case)[0], asked(client, case)) == (4, 0)


@pytest.mark.parametrize("change,expected", [
    # A masked name hides the characters it does not write.
    ({"对方账号": "", "对方户名": "合*"}, (3, 0)), ({"对方账号": "", "对方户名": "丙*"}, (6, 0)),
    # Leading zeros a kind of file drops neither tell two numbers apart nor prove them one.
    ({"交易流水号": "00077", "交易后余额": ""}, (6, 3)),
])
def test_what_two_exports_write_otherwise(client, make_case, change, expected):
    case = make_case()
    plain = {"对方账号": ""} if "对方户名" in change else {"交易流水号": "77", "交易后余额": ""}
    if "对方户名" in change:
        plain["交易流水号"] = change["交易流水号"] = ""
    for upload in carried("csv", [(HEAD, [row[:len(HEAD)] for row in ledger(3, **cells)]) for cells in (plain, change)]):
        load(client, case, upload)
    assert (counted(client, case)[0], asked(client, case)) == expected


def alike(balance, **cells):
    """One receipt of 10.00 of one second; ``cells`` are written otherwise."""
    [row] = ledger(1, **{"交易流水号": "", "交易后余额": balance, **cells})
    return row[:len(HEAD)]


@pytest.mark.parametrize("kind", ["csv", "zip"])
@pytest.mark.parametrize("first,second,count", [
    ([alike("")], [alike(""), alike("", 摘要="往来")], 2),
    # Neither a number nor a balance, and two summaries written: nothing proves them one, and they are asked (ruling of
    # 2026-12-25).
    ([alike(""), alike("", 摘要="别")], [alike(""), alike("")], 3),
    ([alike("0.00"), alike("0.00", 摘要="别")], [alike("0.00"), alike("0.00")], 3),
    ([alike("")], [alike("")] * 2 + [alike("", 摘要="别")], 3),
])
def test_what_two_exports_print_is_what_the_fuller_prints(client, make_case, kind, first, second, count):
    for turn, files in enumerate(([first, second], [second, first])):
        case = make_case(f"order {turn}")
        for upload in carried(kind, [(HEAD, rows) for rows in files]):
            load(client, case, upload)
        assert counted(client, case)[0] == count
        assert asked(client, case) or count == max(len(first), len(second))


@pytest.mark.parametrize("kind", ["csv", "zip"])
def test_two_cards_of_one_file_print_one_posting_where_the_balance_proves_it(client, make_case, kind):
    """Counted twice and asked until 2026-12-26; now one second, balance and counterparty prove one payment."""
    files = [alike("1010.00")], [alike("1010.00", 摘要="往来"), alike("1010.00", 摘要="往来", 交易卡号=SECOND)]
    for turn, order in enumerate((files, files[::-1])):
        case = make_case(f"order {turn}")
        for upload in carried(kind, [(HEAD, rows) for rows in order]):
            load(client, case, upload)
        assert (counted(client, case)[0], asked(client, case)) == (1, 0), turn


@pytest.mark.parametrize("change", [{"对方账号": ""}, {"对方户名": "合*"}, {"摘要": "往来"}, {"交易流水号": ""}], ids=lambda change: next(iter(change)))
@pytest.mark.parametrize("again", ["csv", "zip"])
def test_one_original_imported_again_carries_its_postings_alone(client, make_case, change, again):
    """The second copy of an original is no conflict with what the first was booked under, and keeps the money when
    the others are withdrawn."""
    case, plain = make_case(), [row[:len(HEAD)] for row in ledger(3)]
    other = [plain[0], dict_row(plain[1], change), plain[2]]
    results = [load(client, case, upload) for upload in (
        ("a.csv", table(other)), ("b.csv", table(plain)), (f"b2.{again}", carried(again, [(HEAD, plain)])[0][1]))]
    assert [result["table_summary"]["unresolved"] for result in results] == [0, 0, 0]
    for result in results[:2]:
        _withdraw(client, case, result)
        assert counted(client, case) == (3, [("CNY", money(3))])


def dict_row(row, change):
    return [change.get(name, cell) for name, cell in zip(HEAD, row)]


@pytest.mark.parametrize("blank", ["交易后余额", "交易流水号"])
@pytest.mark.parametrize("shape", [(0, 0, 1, 2), (0, 1, 2, 0), (0, 1, 2, 0, 1, 2)], ids=["beside", "apart", "whole"])
@pytest.mark.parametrize("fuller_first", [False, True])
@pytest.mark.parametrize("carrier", ["csv", "zip"])
def test_a_row_one_file_lists_twice_and_another_leaves_blank_is_one(client, make_case, blank, shape, fuller_first, carrier):
    rows = ledger(3)
    bare = [["" if name == blank else cell for name, cell in zip(HEAD, row)] for row in rows]
    files = [(HEAD, bare), (HEAD, [rows[place] for place in shape])]
    case = make_case("SYN listed again")
    for upload in carried(carrier, files[::-1] if fuller_first else files):
        load(client, case, upload)
    assert counted(client, case)[0] == 3


@pytest.mark.parametrize("extra", [[], [("备注", "")], [("备注", "甲")]], ids=["none", "blank remark", "remark"])
@pytest.mark.parametrize("balance", ["1010.00", ""])
def test_a_remark_column_does_not_keep_an_open_row_out(client, make_case, extra, balance):
    """One export writes the balance or neither, the other the number alone: both count, and the pair is asked."""
    head = [*HEAD, *(name for name, _ in extra)]
    row = ledger(1)[0]
    case = make_case("SYN open pair")
    for turn, cells in enumerate(({"交易后余额": balance, "交易流水号": ""}, {"交易后余额": "", "交易流水号": "SN001"})):
        line = [cells.get(name, cell) for name, cell in zip(HEAD, row)] + [cell for _, cell in extra]
        load(client, case, (f"{turn}.csv", table([line], head)))
    assert (counted(client, case)[0], asked(client, case)) == (2, 1)


@pytest.mark.parametrize("how", ["one zip", "csv then zip", "zip then csv", "two zip"])
def test_an_open_row_of_an_archive_counts_and_is_asked(client, make_case, how):
    head, row = [*HEAD, "备注"], ledger(1)[0]
    files = [(head, [["" if name == blank else cell for name, cell in zip(HEAD, row)] + ["甲"]]) for blank in ("交易流水号", "交易后余额")]
    if how == "one zip":
        uploads = carried("zip", files)
    else:
        kinds = ("csv", "zip") if how == "csv then zip" else ("zip", "csv") if how == "zip then csv" else ("zip", "zip")
        uploads = [carried(kind, [file])[0] for kind, file in zip(kinds, files)]
    case = make_case("SYN open archive")
    for upload in uploads:
        load(client, case, upload)
    assert (counted(client, case)[0], asked(client, case)) == (2, 1)


@pytest.mark.parametrize("form", ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"])
@pytest.mark.parametrize("turned", [False, True])
def test_a_row_listed_again_between_payments_of_one_amount_counts_once(client, make_case, form, turned):
    """Three payments of 50 within one written time, each with its number and balance; the second is listed again."""
    from datetime import datetime
    first, then = datetime(2025, 1, 3, 10, 0, 5), datetime(2025, 1, 4, 10, 0, 5)
    template = dict(zip(HEAD, ledger(1)[0]))
    rows = [[{**template, "交易时间": f"{stamp:{form}}", "收付标志": side, "交易金额": amount, "交易后余额": balance,
              "交易流水号": number, "摘要": text}[name] for name in HEAD] for stamp, side, amount, balance, number, text in (
        (first, "收", "300.00", "300.00", "SN0", "货款"), (then, "付", "50.00", "250.00", "SN1", "货款"),
        (then, "付", "50.00", "200.00", "SN2", "货款"), (then, "付", "50.00", "200.00", "SN2", "往来"),
        (then, "付", "50.00", "150.00", "SN3", "货款"))]
    case = make_case("SYN between payments")
    load(client, case, ("a.csv", table(rows[::-1] if turned else rows, HEAD)))
    assert (counted(client, case), asked(client, case)) == ((4, [("CNY", "450.00")]), 0)


@pytest.mark.parametrize("form", ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d"])
@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("moment,count,total", [
    (["付 100 800 B 货款", "付 100 800 B 往来", "收 100 900 X 退"], 5, "1330.00"),
    (["付 100 900 X 费", "付 100 700 B 货款", "付 100 700 B 往来"], 5, "1330.00"),
    (["付 100 800 B 货款", "付 100 800 B 往来", "收 100 900 X 退", "付 100 800 Y 货款"], 6, "1430.00"),
    (["付 100 900 B 货款", "付 100 900 B 往来", "付 100 800 X 货款"], 4, "1230.00"),
    (["付 100 900 X 费", "收 100 1000 Y 退", "付 100 900 B 货款", "付 100 900 B 往来"], 5, "1330.00"),
    (["付 50 950 X 费", "收 50 1050 B 货款", "收 50 1050 B 往来"], 5, "1180.00"),
    (["付 200 800 X 费", "收 200 1200 B 退款", "收 200 1200 B 往来"], 5, "1630.00"),
    (["收 50 1050 X 费", "付 50 950 B 货款", "付 50 950 B 往来"], 5, "1180.00"),
    (["付 100 900 X 费", "收 100 1000 Y 退", "付 100 800 B 货款", "付 100 800 B 往来"], 6, "1430.00"),
    (["付 100 900 X 费", "收 200 1100 Y 退", "付 100 900 B 货款", "付 100 900 B 往来"], 6, "1530.00"),
], ids=["money back after the batch",
        "a payment before the batch",
        "both",
        "one posting listed twice",
        "listed twice after money back",
        "a payment, then received twice",
        "a payment, then refunded twice",
        "a receipt, then paid twice",
        "paid and back, then paid twice",
        "paid and received, then paid twice"])
def test_rows_of_one_batch_count_as_often_as_the_balances_of_the_moment_need(client, make_case, form, turned, moment, count, total):
    """Postings from 1,000 on within one written time, two rows of them under one number with the balance after the
    batch: what the other rows of the moment leave tells whether the account paid once or twice. Two rows of one table
    under one number that both count are asked all the same (``same-side-pending-v14``)."""
    from datetime import datetime
    template = dict(zip(HEAD, ledger(1)[0]))
    rows = [[{**template, "交易时间": f"{datetime(2025, 1, day, 10, 0, 5):{form}}", "收付标志": side, "交易金额": amount,
              "交易后余额": balance, "交易流水号": "SN1" + number, "摘要": text}[name] for name in HEAD]
            for day, side, amount, balance, number, text in (
                (3, "收", "1000.00", "1000.00", "0", "货款"), *((4, *row.split()) for row in moment),
                (5, "付", "30.00", str(int(moment[-1].split()[2]) - 30), "3", "货款"))]
    case = make_case("SYN batch of the moment")
    load(client, case, ("a.csv", table(rows[::-1] if turned else rows, HEAD)))
    assert (counted(client, case), asked(client, case)) == ((count, [("CNY", total)]), int(count == len(moment) + 2))


def test_a_day_of_many_postings_listed_twice_is_read_in_linear_time():
    """Every balance of a day leads to the next: counting a batch must not walk the whole day for each of its rows."""
    from collections import Counter
    from decimal import Decimal
    from time import process_time
    from app.services import import_reprints
    stated = Counter({(("SN", n), Decimal(10), Decimal(1000 + 10 * n)): 2 for n in range(1, 5001)})
    begun = process_time()
    for openings in ([Decimal(1000)], [None], [Decimal(7)]):
        assert set(import_reprints._times([], stated, openings).values()) == {1}
    assert process_time() - begun < 5


@pytest.mark.parametrize("form", ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d"])
@pytest.mark.parametrize("carrier", ["one table", "listed again", "two sheets", "two files", "beside one that lists it once"])
def test_two_rows_alike_that_moved_the_balance_twice_both_count_and_are_asked(client, make_case, form, carrier):
    """Every cell and the number are one, and the balance fell by the sum of both (ruling of 2026-12-24, 14:10)."""
    from datetime import datetime
    template = dict(zip(HEAD, ledger(1)[0]))
    rows = [list({**template, "交易时间": f"{datetime(2025, 1, day, 10, 0, 5):{form}}", "收付标志": side, "交易金额": amount,
                  "交易后余额": balance, "交易流水号": number}.values())
            for day, side, amount, balance, number in (
                (3, "收", "50.00", "1100.00", "SN1"), (4, "付", "100.00", "900.00", "SN2"), (4, "付", "100.00", "900.00", "SN2"),
                (5, "付", "30.00", "870.00", "SN3"))]
    files = {"one table": [("a.csv", table(rows))], "listed again": [("a.csv", table([*rows, *rows]))],
             "two sheets": [("a.xlsx", workbook_bytes([("甲", [HEAD, *rows]), ("乙", [HEAD, *rows])]))],
             "two files": [("a.csv", table(rows)), ("b.csv", table(rows[::-1]))],
             "beside one that lists it once": [("a.csv", table([*rows[:2], rows[3]])), ("b.csv", table(rows))]}[carrier]
    case = make_case("SYN moved twice")
    for upload in files:
        load(client, case, upload)
    assert (counted(client, case), asked(client, case)) == ((4, [("CNY", "280.00")]), 1)


SHEET = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "交易流水号", "交易网点名称", "摘要", "备注"]
AT = "2036-08-22 09:11:12"


def paid(branch="合成一支行", texts=("货款", ""), balance="983.00", number="SYN-P1", at=AT):
    return [at, "SYN-A", "SYN-B", "付", "17.00", balance, number, branch, *texts]


def returned(balance="1000.00", number="SYN-P1", at=AT):
    return [at, "SYN-A", "SYN-B", "收", "17.00", balance, number, "合成一支行", "货款", ""]


BEFORE = ["2036-08-22 09:00:00", "SYN-A", "SYN-C", "收", "1000.00", "1000.00", "SYN-P0", "合成一支行", "货款", ""]


def after(balance):
    return ["2036-08-22 09:20:00", "SYN-A", "SYN-C", "付", "3.00", balance, "SYN-P9", "合成一支行", "货款", ""]


OTHER_BRANCH = {"branch": "合成二支行"}
AGAIN = {
    # The balances before and after say how often the account was charged, whatever the cells of the two rows.
    "balances say twice": ([BEFORE, paid(), returned(), paid(**OTHER_BRANCH), after("980.00")], 5, 1),
    "balances say twice, alike": ([BEFORE, paid(), returned(), paid(), after("980.00")], 5, 1),
    "balances say once": ([BEFORE, paid(), paid(**OTHER_BRANCH), returned(), after("997.00")], 4, 0),
    "balances say once, alike": ([BEFORE, paid(), paid(), returned(), after("997.00")], 4, 0),
    # Nothing around them tells, and each balance follows from the one before it (900, 1,000, 900): all three count, and
    # the two payments are asked, alike in every cell or not.
    "nothing tells": ([paid(), returned(), paid(**OTHER_BRANCH)], 3, 1),
    "nothing tells, alike": ([paid(), returned(), paid()], 3, 1),
    "no balance": ([paid(balance=""), returned(""), paid(balance="")], 3, 1),
    # The whole listed again: the balances are met by the payment and its return once each, and prove no more.
    "payment and return printed twice": ([BEFORE, paid(), returned(), paid(), returned(), after("997.00")], 4, 0),
    "payment, return, payment and a reprint": ([BEFORE, paid(), returned(), paid(), paid(), after("980.00")], 5, 1),
    "payment, return, payment, printed twice": (
        [BEFORE, paid(), returned(), paid(), paid(), returned(), paid(), after("980.00")], 5, 1),
    # A summary tells no two postings apart: the pair is asked about as with another branch.
    "nothing tells, another summary": ([paid(), returned(), paid(texts=("往来", ""))], 3, 1),
    "balances say twice, another summary": ([BEFORE, paid(), returned(), paid(texts=("往来", "")), after("980.00")], 5, 1),
    # A ledger that writes 0 in every row states no balance.
    "every balance zero": ([paid(balance="0.00"), returned("0.00"), paid(balance="0.00")], 3, 1),
}


@pytest.mark.parametrize("carrier", ["csv", "zip"])
@pytest.mark.parametrize("notes", [1, 2])
@pytest.mark.parametrize("rows,flows,questions", AGAIN.values(), ids=AGAIN)
def test_a_payment_its_return_and_the_payment_again_in_one_second(client, make_case, carrier, notes, rows, flows, questions):
    """One number names all three (rulings of 2026-12-25)."""
    case, width = make_case(), 8 + notes
    [upload] = carried(carrier, [(SHEET[:width], [row[:width] for row in rows])])
    assert load(client, case, upload)["table_summary"]["unresolved"] == 0
    assert (counted(client, case)[0], asked(client, case)) == (flows, questions)


NOTES = {
    "one number, other notes": ([paid(), paid(texts=("往来", "二"))], 1, 0),
    "one number, another branch": ([paid(), paid(**OTHER_BRANCH)], 1, 0),
    "one number, no balance": ([paid(balance=""), paid(balance="", **OTHER_BRANCH)], 1, 0),
    "another number": ([paid(), paid(number="SYN-P2")], 2, 0),
    "another balance": ([paid(), paid(balance="966.00")], 2, 0),
    "another number, no balance": ([paid(balance=""), paid(balance="", number="SYN-P2")], 2, 0),
    "neither number nor balance": ([paid(balance="", number=""), paid(balance="", number="", texts=("货款", "二"))], 2, None),
}


@pytest.mark.parametrize("carrier", ["csv", "zip"])
@pytest.mark.parametrize("rows,flows,questions", NOTES.values(), ids=NOTES)
@pytest.mark.parametrize("notes", [1, 2])
def test_two_columns_of_notes_neither_join_nor_part_two_rows(client, make_case, carrier, notes, rows, flows, questions):
    """What proves one posting beside one column of notes proves it beside two, and nothing else does (rulings of 2026-12-25)."""
    case, width = make_case(), 8 + notes
    [upload] = carried(carrier, [(SHEET[:width], [row[:width] for row in rows])])
    load(client, case, upload)
    assert counted(client, case)[0] == flows
    assert questions is None or asked(client, case) == questions


UNREAD = {
    # The balances around a moment prove nothing where a row between them could not be booked.
    "it hides the second payment": ([BEFORE, paid(), returned(), paid(**OTHER_BRANCH), returned(number="SYN-P5", at=""), after("997.00")], 5, 1),
    "it makes a reprint look paid": ([BEFORE, paid(), returned(), paid(), paid(number="SYN-P5", at=""), after("980.00")], 5, 1),
}


@pytest.mark.parametrize("notes", [1, 2])
@pytest.mark.parametrize("rows,flows,questions", UNREAD.values(), ids=UNREAD)
def test_a_row_without_a_time_leaves_the_balances_around_it_unproved(client, make_case, notes, rows, flows, questions):
    case, width = make_case(), 8 + notes
    [upload] = carried("csv", [(SHEET[:width], [row[:width] for row in rows])])
    assert load(client, case, upload)["table_summary"]["unresolved"] == 1
    assert (counted(client, case)[0], asked(client, case)) == (flows, questions)
