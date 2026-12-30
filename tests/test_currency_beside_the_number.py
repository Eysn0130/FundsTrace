"""The currency written in the own account's line (账号：6222… 币种：港元) of a table without a currency column (2026-12-29).

It is the currency of the table: nothing else on the page says one. Any other line that names another keeps it open."""
from itertools import count

import pytest

from tests.test_default_currency import HEAD as TWO_ENDS, ROW as TWO_ENDED, _open, funds, register

NUMBERS = count()
HEAD = "交易时间,对方账号,摘要,支出金额"
ROW = "2026-01-02 10:00:00,SYN-PAYEE-0002,购物,12.34"

OWN = "6200990000000000001"


def read(client, make_case, *lines, after=(), head=HEAD, rows=(ROW,)):
    case = make_case(f"currency beside the number {next(NUMBERS)}")
    source = register(client, case, ("plain.csv", "\n".join([*lines, head, *rows, *after, ""]).encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] == "imported"]
    return funds(client, case), [row["details"].get("currency_basis") for row in rows], [row["details"].get("currency_question") for row in rows]


@pytest.mark.parametrize("line,code", [
    (f"戶口號碼,{OWN},戶名,云岭建材有限公司,貨幣,港元", "HKD"), (f"账号：{OWN},币种：港元", "HKD"), (f"账号：{OWN} 币种：美元", "USD"),
    (f"账号：{OWN}/USD", "USD"), (f"账号：{OWN},美元", "USD"), (f"账号：{OWN}\n币种：美元", "USD")])
def test_the_line_of_the_account_names_the_currency(client, make_case, line, code):
    booked, basis, asked = read(client, make_case, *line.split("\n"))
    assert booked == (1, [{"currency": code, "amount": "12.34"}]) and asked == [None]
    assert basis == ["原表没有币种栏，按本段账号处写明的币种计"]


@pytest.mark.parametrize("lines,after", [
    ((f"账号：{OWN},币种：人民币/美元",), ()), ((f"账号：{OWN},币种：14",), ()), ((f"账号：{OWN},币种：$",), ()), ((f"账号：{OWN},手续费币种：美元",), ()),
    (("美元账户交易明细", f"账号：{OWN}"), ()), ((f"账号：{OWN} 户名：合成 USD",), ()),
    (("港币账户交易明细", f"账号：{OWN},币种：美元"), ()), ((f"账号：{OWN},币种：美元",), ("以上金额币种为港元",)),
    ((f"账号：{OWN},币种：美元",), ("币种：14",))])
def test_anything_less_or_a_second_currency_leaves_it_open(client, make_case, lines, after):
    booked, _, asked = read(client, make_case, *lines, after=after)
    assert booked == _open(1, "12.34") and asked != [None]


def test_the_same_currency_again_changes_nothing(client, make_case):
    assert read(client, make_case, f"账号：{OWN},币种：美元", after=("以上币种：美元",))[0] == (1, [{"currency": "USD", "amount": "12.34"}])
    assert read(client, make_case, f"账号：{OWN},币种：人民币")[0] == (1, [{"currency": "CNY", "amount": "12.34"}])


LINE = f"账号：{OWN},币种：港元"


@pytest.mark.parametrize("head,cell", [(f"{HEAD},货币名称", "美元"), (f"{HEAD},币种", "USD"), (HEAD.replace("支出金额", "支出金额（美元）"), None),
                                       (HEAD.replace("支出金额", "支出金额(USD)"), None), (HEAD.replace("支出金额", "支出金额（人民币元）"), None)])
def test_a_cell_or_a_unit_in_another_currency_is_never_overruled(client, make_case, head, cell):
    booked, basis, _ = read(client, make_case, LINE, head=head, rows=[ROW if cell is None else f"{ROW},{cell}"])
    assert {item["currency"] for item in booked[1]} <= {"USD", "CNY", ""} and "原表没有币种栏，按本段账号处写明的币种计" not in basis


@pytest.mark.parametrize("cell", ["RMB12.34", "CNY 12.34", "¥12.34", "12.34元"])
def test_a_sum_written_in_another_currency_leaves_the_row_open(client, make_case, cell):
    booked, basis, _ = read(client, make_case, LINE, rows=[ROW.replace("12.34", cell)])
    if cell == "12.34元":  # 元 ends 港元 as well.
        assert booked[1] == [{"currency": "HKD", "amount": "12.34"}]
    else:
        assert "HKD" not in {item["currency"] for item in booked[1]}


def test_a_currency_with_no_number_beside_it_leaves_the_payments_open(client, make_case):
    booked, _, _ = read(client, make_case, "币种：港元", head=TWO_ENDS, rows=[TWO_ENDED])
    assert booked == _open(1, "12.34")


def test_an_account_statement_with_two_sides_and_a_balance(client, make_case):
    head = "交易日期,摘要,存入,支出,余额"
    rows = ["2026-01-02,工资,500.00,,1500.00", "2026-01-03,购物,,20.50,1479.50", "2026-01-04,购物,,79.50,1400.00"]
    (number, sums), basis, asked = read(client, make_case, LINE, head=head, rows=rows)
    assert number == 3 and {item["currency"] for item in sums} == {"HKD"} and len(set(basis)) == 1 and asked == [None] * 3


def test_two_accounts_in_two_currencies_are_each_told_by_their_line(client, make_case):
    other = f"账号：{OWN[:-1]}2,币种：美元"
    booked, _, _ = read(client, make_case, LINE, rows=[ROW, ROW.replace("12.34", "3.00")], after=("", other, HEAD, ROW.replace("12.34", "56.78"), ROW.replace("12.34", "1.00")))
    got = {(item["currency"], item["amount"]) for item in booked[1]}
    assert got <= {("HKD", "15.34"), ("USD", "57.78"), ("", "73.12"), ("", "57.78"), ("", "15.34")} and got, booked


def test_a_list_of_other_accounts_payments_takes_nothing_from_the_line_above(client, make_case):
    """Each row names its own payer, and it is not the account above the table."""
    booked, _, asked = read(client, make_case, LINE, head=TWO_ENDS, rows=[TWO_ENDED])
    assert booked == _open(1, "12.34") and asked != [None]


@pytest.mark.parametrize("sign", ["US$", "$", "USD ", "€", "NT$"])
@pytest.mark.parametrize("place", ["amount heading", "amount cell", "balance heading", "balance cell"])
def test_a_sign_of_another_currency_at_a_sum_or_its_balance_leaves_the_row_open(client, make_case, sign, place):
    name = f"({sign.strip()})" if "heading" in place else ""
    head = HEAD.replace("支出金额", "支出金额" + name * place.startswith("amount")) + ",余额" + name * place.startswith("balance")
    cell = sign if "cell" in place else ""
    rows = [ROW.replace("12.34", cell * place.startswith("amount") + "12.34") + "," + cell * place.startswith("balance") + "100.00"]
    booked, _, _ = read(client, make_case, LINE, head=head, rows=rows)
    assert "HKD" not in {item["currency"] for item in booked[1]}, booked


OTHER = "6200990000000000099"
DOLLARS = f"账号：{OWN},币种：美元"


@pytest.mark.parametrize("note", ["金额单位：人民币元", "以上金额均为人民币", "以下金额已折算为人民币", "币种：人民币", "人民币账户明细", "本表金额以RMB列示"])
def test_a_line_that_says_yuan_leaves_the_table_open(client, make_case, note):
    more = ROW.replace("12.34", "3.00").replace("01-02", "01-03")
    for lines, after, rows in (((note, DOLLARS), (), (ROW,)), ((DOLLARS, note), (), (ROW,)), ((DOLLARS,), (note,), (ROW,)), ((DOLLARS,), (), (ROW, note, more)),
                               ((f"{DOLLARS},{note}",), (), (ROW,))):
        booked, _, _ = read(client, make_case, *lines, after=after, rows=rows)
        assert "USD" not in {item["currency"] for item in booked[1]}, (lines, after, rows)


def test_a_bare_unit_of_yuan_or_dollars_changes_nothing(client, make_case):
    for note in ("单位：元", "金额单位：元"):
        assert read(client, make_case, DOLLARS, note)[0] == (1, [{"currency": "USD", "amount": "12.34"}])


def test_a_second_account_in_yuan_leaves_the_first_in_dollars(client, make_case):
    after = ("", f"账号：{OTHER},币种：人民币", HEAD, ROW.replace("12.34", "56.78"))
    booked, _, _ = read(client, make_case, DOLLARS, after=after)
    got = {item["amount"]: item["currency"] for item in booked[1]}
    assert got["12.34"] == "USD" and got["56.78"] != "USD"


@pytest.mark.parametrize("lines", [
    (f"账号：{OWN}", f"关联账号：{OTHER}，币种：美元"), (f"账号：{OWN}", f"关联账号：{OTHER},币种：美元"), (f"账号：{OWN},关联账号：{OTHER},币种：美元",),
    (f"账号：{OWN} 关联账号：{OTHER} 币种：美元",), (f"账号：{OWN}", f"关联账号：{OTHER}", "币种：美元"), (f"账号：{OWN},对方账户：北屿公司,币种：美元",),
    (f"账号：{OWN},{OTHER},币种：美元",), (f"关联账号：{OTHER},币种：美元,账号：{OWN}",), (f"账号：{OWN}", f"还款账号：{OTHER}/USD")])
def test_the_currency_of_another_account_is_not_taken(client, make_case, lines):
    booked, _, _ = read(client, make_case, *lines)
    assert "USD" not in {item["currency"] for item in booked[1]}, booked


@pytest.mark.parametrize("line", [f"账号：{OWN},币种：美元,关联账号：{OTHER}", f"币种：美元,账号：{OWN}", f"账号：{OWN},户名：合成甲,日期：2026-01-01至2026-01-31,币种：美元",
                                  f"账号：6200 9900 0000 0000 001 币种：美元"])
def test_its_own_currency_is_taken_beside_other_facts(client, make_case, line):
    booked, _, _ = read(client, make_case, line)
    assert booked == (1, [{"currency": "USD", "amount": "12.34"}])


@pytest.mark.parametrize("name,cells,taken", [("备用", ("人民币", "人民币"), False), ("钞汇标志", ("CNY", "CNY"), False), ("备用", ("人民币", ""), True), ("备用", ("美元", "美元"), True)])
def test_a_column_that_says_nothing_but_another_currency_holds_the_rows(client, make_case, name, cells, taken):
    rows = [f"{row},{cell}" for row, cell in zip((ROW, ROW.replace("12.34", "3.00").replace("01-02", "01-03")), cells)]
    booked, _, _ = read(client, make_case, DOLLARS, head=f"{HEAD},{name}", rows=rows)
    assert ("USD" in {item["currency"] for item in booked[1]}) == taken, booked
