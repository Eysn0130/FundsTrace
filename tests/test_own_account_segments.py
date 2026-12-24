"""One sheet with one statement below the other, each under its own 账号：… (F89, ruling of 2026-12-24). All values are synthetic."""
import csv
import io

import pytest

from app import table_import
from test_table_structure_reading import carried, workbook_bytes

FIRST, SECOND, THIRD, PEER = "6200990000000001", "6200990000000002", "6200990000000003", "6200990000000009"
HEAD = ["交易时间", "收付标志", "交易金额", "余额", "对方账号", "摘要"]
TOP = ["账号：" + FIRST, "户名：甲"]


def flow(day, flag, amount, balance):
    return [f"2026-07-0{day} 10:00:00", flag, amount, balance, PEER, ""]


ONE = [flow(1, "进", "100.00", "100.00"), flow(2, "出", "20.00", "80.00")]
TWO = [flow(3, "进", "50.00", "50.00"), flow(4, "出", "5.00", "45.00")]


def owners(*rows):
    """{day: own account's last digit} of the counted rows."""
    width, text = max(map(len, rows)), io.StringIO()
    csv.writer(text).writerows([*row, *[""] * (width - len(row))] for row in rows)
    plan = table_import.parse(text.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)
    return {row["trade_time"].day: row["self_account"][-1:] for row in plan["rows"]}


def of(first=None, second=None):
    return {**({1: first, 2: first} if first else {}), **({3: second, 4: second} if second else {})}


@pytest.mark.parametrize("own", [False, True], ids=["no own column", "own column blank"])
@pytest.mark.parametrize("between", [
    [["账号：" + SECOND, "户名：乙"]],
    [["账号：" + SECOND, "户名：乙"], HEAD],
    [["合成银行对账单"], ["账号：" + SECOND], ["户名：乙"], HEAD],
    [["户名：乙", "账号：" + SECOND, "币种：人民币"]], [["户名：乙", "", "", "", "账号：" + SECOND]], [["账号", SECOND]], [["户名：甲", "", "", "", "账号：" + FIRST], ["账号：", SECOND, "户名：乙"]],
    [["账号：" + FIRST, "合计"], ["账号：" + SECOND]],
])
def test_each_statement_takes_its_own_account(own, between):
    def table(rows):
        return [["—", *row] if own else row for row in rows]
    head = ["本方账号", *HEAD] if own else HEAD
    lines = [head if line is HEAD else line for line in between]
    assert owners(TOP, head, *table(ONE), *lines, *table(TWO)) == of("1", "2")


@pytest.mark.parametrize("between", [
    [["账号：6200****0002"]], [["账号：" + SECOND], ["账号：" + THIRD]], [["户名：乙"]], [["乙", SECOND]],
    [["以下为另一客户"]], [["账号：" + SECOND + "/USD"]]])
def test_rows_below_another_that_cannot_be_told_are_nobodys(between):
    got = owners(TOP, HEAD, *ONE, *between, *TWO)
    assert 3 not in got and 4 not in got


@pytest.mark.parametrize("between", [[TOP], [["第 1 页"]], [["客户签名："]], [["客服电话：95599"]], [HEAD]])
def test_a_line_that_names_no_other_account_ends_nothing(between):
    assert owners(TOP, HEAD, *ONE, *between, *TWO) == of("1", "1")


def test_a_table_with_another_heading_takes_only_the_account_above_it():
    head = ["交易日期", "收入", "支出", "余额", "对方账号"]
    rows = [["2026-07-03", "50.00", "", "50.00", PEER], ["2026-07-04", "", "5.00", "45.00", PEER]]
    assert owners(TOP, HEAD, *ONE, ["账号：" + SECOND], ["户名：乙"], head, *rows) == of("1", "2")
    assert owners(TOP, HEAD, *ONE, ["合成银行"], head, *rows) == of("1")
    assert owners(["清单"], HEAD, *ONE, ["账号：" + SECOND], *TWO) == of(None, "2")


def test_a_page_goes_on_with_the_account_of_its_own_statement():
    later = [flow(5, "进", "1.00", "46.00")]
    assert owners(TOP, HEAD, *ONE, ["账号：" + SECOND], HEAD, *TWO, HEAD, *later) == {**of("1", "2"), 5: "2"}


def test_a_total_of_another_account_tells_nothing_of_the_rows_around_it():
    assert owners(TOP, HEAD, *ONE, ["账号：" + SECOND, "", "120.00"], *TWO) == {}
    assert owners(TOP, HEAD, *ONE, ["账号：" + SECOND], *TWO, ["账号：" + SECOND + " 小计", "", "55.00"]) == of("1", "2")


def test_lines_below_every_entry_are_its_details():
    rows = [line for entry, peer in zip([*ONE, *TWO], (SECOND, THIRD, SECOND, THIRD)) for line in (entry, ["账号：" + peer])]
    assert owners(TOP, HEAD, *rows) == of("1", "1")
    for detail in (["账号：" + PEER, "户名：丙"], ["户名：丙", "", "", "", "账号：" + PEER], ["账号", "", "", "", PEER]):
        assert owners(TOP, HEAD, *(line for entry in [*ONE, *TWO] for line in (entry, detail))) == of("1", "1")
    # Written below its rows, an account is not that of the next ones.
    assert owners(["清单"], HEAD, *ONE, ["账号：" + FIRST], *TWO, ["账号：" + SECOND]) == {}


def test_an_earlier_reading_keeps_what_it_read():
    text = "\n".join(",".join(row) for row in ([*TOP, "", "", "", ""], HEAD, *ONE, ["账号：" + SECOND, *[""] * 5], *TWO))
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=12)
    assert {row["self_account"] for row in plan["rows"]} == {FIRST}


@pytest.mark.parametrize("line", [
    ["", "", "", "", "", "账号：" + THIRD], ["", "", "", "", "", "卡号：" + THIRD + " 货款"], ["", "", "", "", "账号：" + THIRD, ""],
    ["", "出", "7.00", "", "", "账号：" + THIRD], ["", "", "", "", THIRD, ""], ["", "", "", "", "", "户名：丁"], ["", "", "", "", "", "转其他账户"],
    ["10:00:00", "", "", "", THIRD, ""], ["10:00:00", "-", "", "", "", "账号：" + THIRD], ["10:00:00", "", "", "", "", "户名：丁"],
    ["回单编号", "2026070100012345"], ["证件号码：", "110101199001011234"], ["2026070100012345"],
    ["户名：*甲"], ["户名：甲(个人)"], ["账号：6200********0001", "户名：甲"]])
def test_an_entrys_own_words_and_other_numbers_begin_no_statement(line):
    assert owners(TOP, HEAD, *ONE, line, *TWO) == of("1", "1")
    assert owners(TOP, HEAD, line, *ONE, *TWO) == of("1", "1")


def test_a_holder_first_named_between_the_rows_is_the_accounts():
    top = ["账号：" + FIRST]
    assert owners(top, HEAD, *ONE, ["客户姓名：甲"], *TWO) == of("1", "1")
    assert owners(top, HEAD, ["客户姓名：甲"], *ONE, ["客户姓名：乙"], *TWO) == of("1")


def test_a_card_right_below_the_heading_is_the_accounts():
    assert owners(TOP, HEAD, ["卡号：" + SECOND], *ONE, *TWO) == of("1", "1")


@pytest.mark.parametrize("label", ["账号", "卡号", "账号："])
def test_a_short_number_behind_its_label_is_no_amount(label):
    head = ["交易日期", "收入", "支出", "余额", "对方账号", "摘要"]
    one = [["2026-07-01", "100.00", "", "100.00", PEER, ""], ["2026-07-02", "", "20.00", "80.00", PEER, ""]]
    two = [["2026-07-03", "50.00", "", "50.00", PEER, ""], ["2026-07-04", "", "5.00", "45.00", PEER, ""]]
    line = [label, "987654323"]
    for between in ([line], [line, head]):
        assert owners(TOP, head, *one, *between, *two) == of("1", "3")
    assert owners(TOP, head, *one, line) == of("1")


def test_a_number_behind_its_label_is_read_in_any_column():
    head = ["交易时间", "对方账号", "收付标志", "交易金额", "余额"]
    one, two = ([[row[0], row[4], *row[1:4]] for row in rows] for rows in (ONE, TWO))
    assert owners(TOP, head, *one, ["账号", SECOND], *two) == of("1", "2")
    assert owners(TOP, head, *one, ["", "账号", SECOND], *two).get(3) != "1"


def test_every_carrier_reads_the_units_of_a_later_table_alike(client, make_case):
    rows = [[*TOP, *[""] * 5], [*HEAD, ""], [*ONE[0], ""], ["账号：" + SECOND, *[""] * 6], [*HEAD, "单位"],
            [*flow(3, "进", "50.00", ""), "万元"], [*flow(4, "出", "5.00", ""), "万元"]]
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    for carrier, (*_rest, flows) in carried(client, make_case, "单位.csv", text.getvalue().encode()).items():
        assert sorted(float(flow[2]) for flow in flows) == [100, 50000, 500000], carrier


def test_every_carrier_reads_the_accounts_alike(client, make_case):
    other = ["交易日期", "收入", "支出", "余额", "对方账号", "摘要"]
    rows = [[*TOP, "", "", "", ""], HEAD, *ONE, ["账号：" + SECOND, *[""] * 5], HEAD, *TWO, ["账号：" + THIRD, *[""] * 5], other,
            ["2026-07-05", "7.00", "", "7.00", PEER, ""]]
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    for name, raw in (("分段.csv", text.getvalue().encode()), ("分段.xlsx", workbook_bytes([("Synthetic", rows)]))):
        for carrier, (_booked, _held, _reasons, _totals, flows) in carried(client, make_case, name, raw).items():
            accounts = sorted(account for flow in flows for account in flow[:2] if account != PEER)
            assert accounts == [FIRST] * 2 + [SECOND] * 2 + [THIRD], (name, carrier)
