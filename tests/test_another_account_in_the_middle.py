"""A line in the middle of a table that names a second own account, in whatever words. All values are synthetic."""
import pytest

from test_own_account_segments import FIRST, HEAD, ONE, PEER, SECOND, TOP, TWO, flow, of, owners

GROUPS = " ".join(SECOND[at:at + 4] for at in range(0, 16, 4))
NEW = ["Account: {}", "Account No.: {}", "A/C No: {}", "A/C: {}", "ACCOUNT NUMBER {}", "No. {}", "账号 {}", "账号 Account：{}", "主账号：{}",
       "虚构乙公司（{}）", "以下为账户{}的交易", "卡号 {}", "卡号{}", "户号 {}", "{}", "虚构乙 {}", "HKD{}"]
SAME = ["Account: {}", "账号 {}", "A/C No: {}", "虚构甲（{}）", "{}", "卡号 {}"]
OTHER = ["收款人账号 6200990000000088", "Beneficiary A/C No: 6200990000000088", "对方账号 6200990000000088", "转给 虚构丙 6200990000000088", "附言 6200990000000088",
         "客服电话：4008812345", "电话 13800138000", "13800138000", "客服电话 4008812345 或 4008812346", "第 3 页", "页码 000000000003", "凭证号 202607010000001", "流水号：900000000000123",
         "机构号 000000001234", "柜员号 000000001234", "网点代码：102100099996", "联行号 102100099996", "客户号 900000000012", "Customer No. 900000000012",
         "打印编号：20260705000000123456", "身份证号 110101199001011237", "11010119900101123X", "统一社会信用代码 911101010000000012",
         "Voucher No: 900000000000123", "Page 3 of 9", "Tel: 01088888888", "2026-07-01 至 2026-07-31", "20260701-20260731", "20260702 10:00:00", "打印时间：20260705101010",
         "本页合计 1234567890.12", "余额 1,234,567,890.12", "合计 123456789012", "笔数 2"]


@pytest.mark.parametrize("place", [[""], ["", "", "", "", "", ""]], ids=["alone", "whole row"])
@pytest.mark.parametrize("line", NEW)
@pytest.mark.parametrize("number", [SECOND, GROUPS, "620099******0002"], ids=["whole", "groups", "masked"])
def test_the_rows_below_another_number_are_not_the_first_accounts(line, number, place):
    found = owners(TOP, HEAD, *ONE, [line.format(number), *place[1:]], *TWO)
    assert "1" not in [found.get(3), found.get(4)] and {day: found[day] for day in (1, 2)} == of("1")


@pytest.mark.parametrize("line", ["Account: {}", "虚构乙公司（{}）", "账号 {}"])
def test_a_line_right_below_the_heading_and_one_after_it(line):
    found = owners(TOP, HEAD, [line.format(SECOND)], *ONE, *TWO)
    assert "1" not in found.values()
    assert owners(TOP, HEAD, *ONE, [line.format(SECOND)], *TWO, ["账号：" + FIRST], flow(5, "进", "1.00", "81.00"))[5] == "1"


@pytest.mark.parametrize("line", SAME)
@pytest.mark.parametrize("number", [FIRST, " ".join(FIRST[at:at + 4] for at in range(0, 16, 4)), "620099******0001"], ids=["whole", "groups", "masked"])
def test_the_same_account_again_changes_nothing(line, number):
    assert owners(TOP, HEAD, *ONE, [line.format(number)], *TWO) == of("1", "1")


@pytest.mark.parametrize("line", OTHER)
def test_a_number_the_line_calls_something_else(line):
    assert owners(TOP, HEAD, *ONE, [line], *TWO) == of("1", "1")


def test_a_label_and_its_number_in_two_cells():
    assert owners(TOP, HEAD, *ONE, ["Account No.", SECOND], *TWO).get(3) != "1"
    assert owners(TOP, HEAD, *ONE, ["流水号", "900000000000123"], *TWO) == of("1", "1")


def test_a_text_that_runs_on_below_its_row():
    for column in (4, 5):
        run_on = [""] * 6
        run_on[column] = "6200990000000088"
        assert owners(TOP, HEAD, *ONE, run_on, *TWO) == of("1", "1")


def test_a_page_that_prints_its_lines_again():
    top = [*TOP, "客户经理 900000000077"]
    lines = [["账号：" + FIRST, "户名：甲"], ["Card 6200990000000077"]]
    assert owners(top, lines[1], HEAD, *ONE, *lines, *TWO) == of("1", "1")
    assert owners(top, lines[1], HEAD, *ONE, lines[1], *TWO).get(3) != "1"  # The account itself is not said again.


def test_a_line_below_every_entry_is_its_own_detail():
    detail = ["虚构丙（" + PEER + "）"]
    assert owners(TOP, HEAD, *[line for row in (*ONE, *TWO) for line in (row, detail)]) == of("1", "1")


GOING_ON = [flow(3, "进", "50.00", "130.00"), flow(4, "出", "5.00", "125.00")]
UNPLACED = ["尾号0028", "账户B交易明细", "帐户乙", "虚构乙", "第二本"]
PLACED = ["第 3 页", "承前页", "接下页", "本页小计", "客服电话：95599", "打印时间：2026-07-05 10:00:00", "制表：张三", "起止日期：20260701-20260731", "币种：人民币",
          "虚构银行城东支行", "虚构银行对账单", "交易明细", "尾号0001", "户名：甲", "温馨提示：请妥善保管", "以下空白", "Page 3 of 9"]


def _no_balance(rows):
    return [[*row[:3], "", *row[4:]] for row in rows]


@pytest.mark.parametrize("line", UNPLACED)
def test_below_a_line_nobody_can_place_only_the_running_balance_goes_on(line):
    assert owners(TOP, HEAD, *ONE, [line], *GOING_ON) == of("1", "1")
    assert owners(TOP, HEAD, *ONE, [line], *TWO) == of("1")
    assert owners(TOP, HEAD, *_no_balance(ONE), [line], *_no_balance(TWO)) == of("1")
    # Printed above the table already, it is the page's own title.
    assert owners([*TOP, line], HEAD, *ONE, [line], *TWO) == of("1", "1") or line == "尾号0028"


@pytest.mark.parametrize("line", PLACED)
def test_a_page_s_foot_and_its_labels_hold_nothing_back(line):
    assert owners(TOP, HEAD, *ONE, [line], *TWO) == of("1", "1")
    assert owners(TOP, HEAD, *_no_balance(ONE), [line], *_no_balance(TWO)) == of("1", "1")
