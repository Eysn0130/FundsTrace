"""Numbers that only count the rows of a table, and words in a number's column, prove nothing between two tables."""
import io
import zipfile
from itertools import permutations

import pytest

from app import table_import, table_structure_reading as structure
from app.services import imports
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_identity_dedup_p0 import MOMENT, PAID_HEAD, _import, _paid, _table
from test_posting_prints import asked, counted
from test_same_payment_table import BARE, HEAD, NAMELESS, NEXT, OTHER, OWN, STRANGER, _cells, _csv, _upload, _withdraw, but


def export(first, last, heading, balances, number):
    """The postings ``first`` to ``last`` of one ledger, their numbers written by ``number`` of the row in the file."""
    lines, balance = [["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "交易币种", *(["余额"] if balances else []), heading]], 1000
    for turn in range(20):
        balance -= turn + 1
        if first <= turn < last:
            lines.append([f"2026-01-{turn + 1:02d} 10:00:0{turn % 10}", "6222000011112222", "6222000033334444", "合成乙", "出", f"{turn + 1}.00", "CNY",
                          *([f"{balance}.00"] if balances else []), number(turn, turn - first)])
    return "\n".join(map(",".join, lines)).encode()


def load(client, make_case, *files):
    case = make_case("SYN row numbers")
    for file in files:
        assert complete(client, case, preview(client, case, file))["stage"] == "done"
    return case


@pytest.mark.parametrize("balances", [True, False], ids=["balances", "no balances"])
@pytest.mark.parametrize("heading", ["交易流水号", "业务流水号", "凭证号", "日志号"])
def test_two_exports_that_number_their_own_rows_are_one_ledger(client, make_case, heading, balances):
    case = load(client, make_case, *(export(*part, heading, balances, lambda turn, row: str(row + 1)) for part in ((0, 13), (6, 20))))
    assert counted(client, case) == (20, [("CNY", "210.00")]) and asked(client, case) == 0


TOTAL = "合计,,,,,,"
NOTES = ["说明：,,,,,,", "本表由系统生成,,,,,,", "共一页,,,,,,", "请核对,,,,,,"]
ADDRESSES = ["编号,网点,地址,电话,联系人,备注,", *(f"{turn},网点{turn},合成路{turn}号,0571888{turn},合成{turn},无," for turn in range(1, 7))]


def numbered(first, last, *after, remark=None, title=None):
    """Postings numbered from 1 in the first column, and what a table prints below them."""
    lines = [] if title is None else [title]
    lines.append("交易流水号,交易时间,本方账号,对方账号,收付标志,交易金额,摘要")
    for turn in range(first, last):
        lines.append(f"{turn - first + 1},2026-01-{turn + 1:02d} 10:00:0{turn % 10},6222000011112222,6222000033334444,出,{turn + 1}.00,"
                     + (remark if remark and turn == 9 else "转账"))
    return "\n".join([*lines, *after]).encode()


@pytest.mark.parametrize("after,remark,parts", [
    ([TOTAL.replace("合计", "总笔数：3")], None, ((0, 3), (2, 5))), ([TOTAL], None, ((0, 3), (2, 5))),
    (NOTES, None, ((0, 12), (4, 16))), (ADDRESSES, None, ((0, 12), (4, 16))),
    ([], "原流水号：20260101887766", ((0, 13), (6, 19))), ([], "退货 原流水号：3", ((0, 13), (6, 19)))],
    ids=["count of rows", "total", "notes", "a table of addresses", "names an original", "names a row"])
def test_what_else_a_table_prints_leaves_its_row_numbers_row_numbers(client, make_case, after, remark, parts):
    case = load(client, make_case, *(numbered(*part, *after, remark=remark) for part in parts))
    assert (counted(client, case)[0], asked(client, case)) == (parts[1][1], 0)


def test_pages_that_go_on_numbering_and_the_next_accounts_table():
    head, page = ["交易流水号", "交易时间"], lambda first, last: [[str(turn), "2026-01-02"] for turn in range(first, last)]
    rows = [head, *page(1, 4), ["第1页", ""], head, *page(4, 8), ["户名：合成乙", ""], head, *page(1, 3), head, *page(501, 504), head, *page(504, 507)]
    heads = [at + 1 for at, row in enumerate(rows) if row is head]
    assert [table_import.counts_rows(rows, first, 0, [1]) for first in heads] == [True, True, True, False, False]


def lines(first, last, start, note=lambda turn: "转账"):
    return [f"{start + turn - first},2026-01-{turn + 1:02d} 10:00:0{turn % 10},6222000011112222,6222000033334444,出,{turn + 1}.00,{note(turn)}"
            for turn in range(first, last)]


HEADING = "交易流水号,交易时间,本方账号,对方账号,收付标志,交易金额,摘要"


def test_a_line_of_units_under_the_heading_is_no_other_table(client, make_case):
    case = load(client, make_case, *("\n".join([HEADING, ",,,,借/贷,元,文字", *lines(*part, 1)]).encode() for part in ((0, 13), (6, 19))))
    assert (counted(client, case)[0], asked(client, case)) == (19, 0)


def test_a_table_listed_again_that_goes_on_numbering_is_one_table(client, make_case):
    case = load(client, make_case, "\n".join([HEADING, *lines(0, 10, 1), HEADING, *lines(0, 10, 11)]).encode())
    assert (counted(client, case)[0], asked(client, case)) == (10, 0)


@pytest.mark.parametrize("zipped", [False, True], ids=["file", "zip"])
def test_pages_that_go_on_numbering_are_read_alike_from_an_archive(client, make_case, zipped):
    case = make_case("SYN pages")
    for first in (0, 6):
        name, content = f"SYN-{first}.csv", "\n".join(line for page in range(0, 13, 5) for line in (
            HEADING, *lines(first + page, first + min(page + 5, 13), page + 1))).encode()
        if zipped:
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, "w") as archive:
                archive.writestr(name, content)
            name, content = f"SYN-{first}.zip", packed.getvalue()
        assert complete(client, case, preview(client, case, content, name))["stage"] == "done"
    assert (counted(client, case)[0], asked(client, case)) == (19, 0)


@pytest.mark.parametrize("amounts,named,left", [
    # The reversal takes back the row it names, though a nearer one is of its amount.
    (("50.00", "100.00", "100.00", "70.00"), 2, ["100.00", "50.00", "70.00"]),
    # The row it names is of another amount: no other row is taken back in its place.
    (("50.00", "100.00", "250.00", "70.00"), 3, ["100.00", "100.00", "250.00", "50.00", "70.00"])], ids=["named row", "another amount"])
def test_a_reversal_names_its_original_by_the_number_of_the_row(client, make_case, amounts, named, left):
    rows = [f"{at},2026-01-0{at} 10:00:00,6222000011112222,6222000033334444,出,{amount},转账" for at, amount in enumerate(amounts, 1)]
    rows.append(f"5,2026-01-04 11:00:00,6222000011112222,6222000033334444,进,100.00,冲正 原流水号：{named}")
    case = load(client, make_case, "\n".join([HEADING, *rows]).encode())
    flows = [flow for flow in client.get(f"/api/v1/cases/{case}/flows").json()["items"]]
    assert sorted(flow["amount"] for flow in flows) == left
    if named == 2:
        assert "2026-01-03 10:00:00" in {flow["trade_time"] for flow in flows if flow["amount"] == "100.00"}


@pytest.mark.parametrize("numbered,named", [(False, "123456"), (True, "2")], ids=["no number column", "row numbers"])
def test_a_reversal_in_another_file_still_finds_its_original(client, make_case, numbered, named):
    """A number that no posting of the case bears leaves the rest to tell, as where the text names none."""
    rows = [[str(at), f"2026-01-0{at} 10:00:00", OWN.format(10007), OTHER.format(20007), "出", f"{amount}.00", "转账"]
            for at, amount in enumerate((50, 100, 70), 1)]
    first = [line if numbered else line[1:] for line in (HEADING.split(","), *rows)]
    back = [HEADING.split(",")[1:], ["2026-01-02 11:00:00", OWN.format(10007), OTHER.format(20007), "进", "100.00", f"冲正 原流水号：{named}"]]
    case = load(client, make_case, *("\n".join(map(",".join, file)).encode() for file in (first, back)))
    assert counted(client, case) == (2, [("CNY", "120.00")])


@pytest.mark.parametrize("own_first", [True, False])
def test_a_reversal_that_names_a_row_of_its_own_table_takes_back_none_of_another_file(client, make_case, own_first):
    """Row 2 is of another amount (a partial reversal): the payment of that amount in the other file was not taken back."""
    def book(day, *amounts):
        return [f"{at},2026-01-0{day} 1{at}:00:00,6222000011112222,6222000033334444,出,{amount}.00,转账" for at, amount in enumerate(amounts, 1)]
    files = ["\n".join([HEADING, *book(3, 11, 12, 100)]).encode(), "\n".join([HEADING, *book(3, 21, 250, 40),
             "4,2026-01-03 15:00:00,6222000011112222,6222000033334444,进,100.00,冲正 原流水号：2"]).encode()]
    case = load(client, make_case, *(files[::-1] if own_first else files))
    assert counted(client, case) == (7, [("CNY", "534.00")])


def test_a_table_without_a_known_time_stays_open_to_a_chosen_one():
    rows = [line.split(",") for line in (HEADING.replace("交易时间", "DONGZHANGSJ"), *lines(0, 5, 1))]
    with structure.reading(structure.session_reading(structure.VERSION), "synthetic.csv"):
        found = table_import._candidates(rows[0], imports.TABLE_PROFILE, region_rows=(rows, 1, ""))
    assert "amount" in found and "trade_no" not in found and "trade_time" not in found


def test_issued_numbers_are_kept(client, make_case):
    files = [export(*part, "交易流水号", False, lambda turn, row: f"8800{turn * 7 + 13}") for part in ((0, 13), (6, 20))]
    case = load(client, make_case, *files)
    assert counted(client, case) == (20, [("CNY", "210.00")])
    flows = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
    assert all(flow["trade_no"].startswith("8800") for flow in flows)


@pytest.mark.parametrize("numbers,counts", [
    (["1", "2", "3", "4"], True), (["4", "3", "2", "1"], True), (["001", "002", "003"], True), (["No.1", "No.2"], True), (["1"], True),
    (["1", "", "2", "3", "4", "5", "6", "x", "7", "8"], True), (["1.0", "2.0", "3.0"], True),
    # From another start on, once more each day, or one for several rows: these may be the bank's.
    (["501", "502", "503"], False), (["1", "2", "1", "2", "1", "2"], False), (["1", "1", "2", "2", "3", "3"], False),
    (["1", "7", "9"], False), (["SYN1", "SYN2"], False), (["", ""], False)])
def test_which_columns_count_their_rows(numbers, counts):
    assert table_import.counts_rows([["交易流水号"], *([number] for number in numbers)], 1, 0) is counts


@pytest.mark.parametrize("dated_first", [True, False])
def test_a_word_in_the_number_column_keeps_a_dated_copy_the_same_ledger(client, make_case, dated_first):
    def rows(clock, number):
        balance, found = 900, []
        for turn in range(12):
            balance -= turn + 1
            found.append([f"2026-01-{turn + 1:02d}{clock}", OWN.format(10007), "合成甲", OTHER.format(20007), "合成乙", "出", f"{turn + 1}.00",
                          f"{balance}.00", number.format(turn), "CNY", "", ""])
        return _csv(HEAD, found)
    files, case = [("day.csv", rows("", "网银转账")), ("time.csv", rows(" 10:00:07", "SYN90{}"))], make_case("SYN dated")
    for file in files if dated_first else files[::-1]:
        _import(client, case, *file)
    assert counted(client, case) == (12, [("CNY", "78.00")]) and asked(client, case) == 0


@pytest.mark.parametrize("order", permutations(range(3)), ids=lambda order: "".join(map(str, order)))
def test_two_payment_numbers_are_asked_with_and_without_the_return(client, make_case, order):
    """Two issued numbers that differ count twice and are asked (table, row 2); a return in a file of its own changes nothing."""
    rows = [_paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY1"),
            _paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY2"),
            _paid(MOMENT, "SYN-P-C", "贷", "1000.00", "BANK20261201001235", "PAY3")]
    case = make_case("SYN payment numbers")
    for turn, at in enumerate(order):
        _import(client, case, f"SYN-{at}.csv", _table([PAID_HEAD, rows[at]], "csv"))
        if turn == 1 and 2 not in order[:2]:
            assert counted(client, case) == (2, [("CNY", "200.00")]) and asked(client, case) == 1
    assert counted(client, case) == (3, [("CNY", "300.00")]) and asked(client, case) == 1


@pytest.mark.parametrize("balance", ["", "0.00"], ids=["blank", "zero"])
@pytest.mark.parametrize("order", permutations(("named", "nameless", "stranger")), ids=lambda value: value if isinstance(value, str) else "-".join(value))
def test_a_counterparty_that_only_a_withdrawn_file_wrote_tells_nothing(client, make_case, order, balance):
    bare, following = but(BARE, balance=balance), but(NEXT, balance=balance)
    rows = {"named": bare, "nameless": but(bare, **NAMELESS), "stranger": but(bare, **STRANGER)}
    case, uploads = make_case("SYN withdrawn name"), {}
    for name in order:
        uploads[name] = _upload(client, case, f"SYN-{name}.csv", _csv(HEAD, [_cells(rows[name], 0, False), _cells(following, 1, False)]))
    assert counted(client, case)[0] == 3
    _withdraw(client, case, uploads["named"])
    # Joined to the other's payment, or counted beside it and asked: never two in silence.
    assert (counted(client, case)[0], asked(client, case)) in ((2, 0), (3, 1))
