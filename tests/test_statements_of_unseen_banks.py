"""Statements of banks no rule was written for (0.2.1): a clock column beside its day, plain headings, codes explained
below the table, sides named above the heading, reversals in other words.

Every file goes through the upload. All rows are invented; what each is worth was written down before the program read
it. Each rule has its near misses: what must be read, and what must be left to the user."""
import asyncio
from decimal import Decimal
import io
import json
import re

from fastapi import UploadFile
import openpyxl
import pytest

from app import table_import, table_movement_units, table_structure_reading, table_unseen_headings
from app.services import imports

OWN, PARTY = "6200990000000000001", "6000990000000000011"
ABOVE = [["虚构商业银行 账户交易明细"], ["户名：合成甲", "", f"账号：{OWN}"]]


def workbook(*lines, sheet="Sheet1"):
    book = openpyxl.Workbook()
    book.active.title = sheet
    for line in lines:
        book.active.append([cell or None for cell in line])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.fixture
def upload(database, make_case, monkeypatch):
    """(rows that will count by line, reason of each line that waits, the records by line) of a workbook."""
    plans, real = [], imports._parse_read
    monkeypatch.setattr(imports, "_parse_read", lambda *a, **k: plans.append(real(*a, **k)) or plans[-1])
    cid = make_case()

    def read(*lines, above=ABOVE, **options):
        plans.clear()
        asyncio.run(imports.upload(cid, UploadFile(file=io.BytesIO(workbook(*above, *lines, **options)), filename="a.xlsx")))
        plan = next(found for item in (plans[-1] if isinstance(plans[-1], tuple) else plans[-1:])
                    if (found := item if isinstance(item, dict) else getattr(item, "attrs", {}).get("table_plan")))
        # Lines are counted from the heading: 1 is the first below it.
        records = {int(record["source_row"]) - len(above) - 1: record for record in plan["records"]}
        lines = {record["record_no"]: line for line, record in records.items()}
        counted = {lines[row["_source_row"]]: row for row in plan["rows"]}
        return counted, {line: record["reason_code"] for line, record in records.items()
                         if record["disposition"] == "unresolved"}, records
    return read


def signed(row):
    return ("-" if row["payer_account"] == row["self_account"] else "") + format(row["amount"], ".2f")


def sums(counted):
    return {line: signed(row) for line, row in counted.items()}


def note(records, line):
    return records[line]["details"].get("table_structure_basis", "")


# The clock column ---------------------------------------------------------

HEAD = ["{day}", "{clock}", "支出金额", "收入金额", "余额", "对方户名", "对方账号", "摘要", "交易流水号"]
CLOCKS = ("09:30:15", "8:05:09", "23:59:01")


def pair(day, clock, clocks=CLOCKS, days=("2025-03-01", "2025-03-02", "2025-03-04")):
    money = [("10.00", "", "990.00"), ("", "25.00", "1015.00"), ("5.00", "", "1010.00")]
    return [[cell.format(day=day, clock=clock) for cell in HEAD],
            *([d, c, *m, "合成乙", PARTY, "货款", f"20250301000{n}"] for n, (d, c, m) in enumerate(zip(days, clocks, money)))]


def times(counted):
    return [str(counted[line]["trade_time"]) for line in sorted(counted)]


WHOLE = ["2025-03-01 09:30:15", "2025-03-02 08:05:09", "2025-03-04 23:59:01"]
DAYS = ["2025-03-01 00:00:00", "2025-03-02 00:00:00", "2025-03-04 00:00:00"]


def test_one_clock_column_belongs_to_the_one_day_whatever_its_name(upload):
    for day, clock in (("发生日期", "入账时间"), ("入账日期", "时间"), ("日期", "记账时刻"), ("交易日期", "时刻"), ("业务日期", "钟点"),
                       ("交易日", "HMS"), ("账务日期", "时间")):
        counted, waits, _ = upload(*pair(day, clock))
        assert (times(counted), waits) == (WHOLE, {}), (day, clock)


def test_a_payments_clock_beside_a_booking_day_is_a_note(upload):
    """入账日期 and 交易时间 may be of two days (ruling P1): the row counts by the day and says so."""
    for day, clock in (("记账日", "发生时间"), ("入账日期", "交易时间"), ("账务日期", "记账时刻")):
        counted, waits, records = upload(*pair(day, clock))
        assert (times(counted), waits) == (DAYS, {}), (day, clock)
        assert "09:30:15" in note(records, 1), (day, clock)


def test_a_row_without_its_clock_says_only_its_day(upload):
    counted, waits, _ = upload(*pair("发生日期", "入账时间", ("09:30:15", "", "23:59:01")))
    assert (times(counted), waits) == ([WHOLE[0], DAYS[1], WHOLE[2]], {})


def test_a_clock_of_something_else_is_left(upload):
    for clock in ("打印时间", "查询时间", "预约时间", "登录时间", "处理时长"):
        counted, waits, _ = upload(*pair("发生日期", clock))
        assert (times(counted), waits) == (DAYS, {}), clock


def test_two_days_and_one_clock_ask_unless_the_names_tie_them(upload):
    def with_second_day(day, second, clock):
        head, *rows = pair(day, clock)
        return [[second, *head], *(["2025-03-05", *row] for row in rows)]
    counted, waits, _ = upload(*with_second_day("交易日期", "起息日", "交易时间"))
    assert (times(counted), waits) == (WHOLE, {})
    # A day of settlement has no clock (development case I048).
    counted, waits, _ = upload(*with_second_day("记账日期", "清算日期", "时间"))
    assert (times(counted), waits) == (WHOLE, {})
    counted, waits, _ = upload(*with_second_day("入账日期", "过账日期", "时间"))
    assert counted == {} and set(waits.values()) == {"invalid_time"}


def test_a_column_that_is_no_clock_throughout_is_none(upload):
    counted, waits, _ = upload(*pair("发生日期", "钟点", ("09:30:15", "上午", "23:59:01")))
    assert (times(counted), waits) == (DAYS, {})


def with_balances(day, clock, balances, clocks=CLOCKS):
    head, *rows = pair(day, clock, clocks)
    return [head, *([*row[:4], after, *row[5:]] for row, after in zip(rows, balances))]


SUMS = (("990.00", "1015.00", "1010.00"), ("15000.00", "15025.00", "15020.00"), ("100000.00", "100025.00", "100020.00"),
        ("120000", "120025", "120020"))


def test_figures_alone_are_no_clock(upload):
    """100000.00 is the ten o'clock of a workbook and a credit line: only a heading or a colon tells."""
    for heading in ("授信额度", "可用额度", "留存数", "备用栏", "说明一", "时点结存", "时点存款", "时点存量", "时点", "存款时间"):
        for cells in (["100000.00"] * 3, ["12000.00"] * 3, ["12000"] * 3, ["100000"] * 3, ["10100.00", "20200.00", "123400.00"]):
            for balances in SUMS:
                counted, waits, records = upload(*with_balances("交易日期", heading, balances, cells))
                assert (times(counted), waits) == (DAYS, {}), (heading, cells)
                assert "clock" not in note(records, 1), (heading, cells)


def test_a_balance_that_could_be_a_clock_hides_no_clock(upload):
    for balances in SUMS:
        for day in ("记账日", "记账日期"):
            for clock in ("发生时间", "交易时间"):
                counted, waits, records = upload(*with_balances(day, clock, balances))
                assert (times(counted), waits) == (DAYS, {}), (day, clock, balances)
                assert "09:30:15" in note(records, 1), (day, clock, balances)
        counted, waits, _ = upload(*with_balances("发生日期", "入账时间", balances))
        assert (times(counted), waits) == (WHOLE, {}), balances


def test_a_workbooks_clock_is_read_under_a_heading_of_time_or_beside_a_colon(upload):
    for heading, cells in (("入账时间", ("93015.00", "80509.00", "235901.00")), ("钟点", ("09:30:15", "80509.0", "235901.0"))):
        counted, waits, _ = upload(*pair("发生日期", heading, cells))
        assert (times(counted), waits) == (WHOLE, {}), heading


# Plain headings -------------------------------------------------------------

def book(out, into, after, name="对方户名", number="对方账号", text="摘要", serial="交易流水号", day="交易日期"):
    return [[day, out, into, after, name, number, text, serial],
            ["2025-03-01", "10.00", "", "990.00", "合成乙", PARTY, "货款", "2025030100001"],
            ["2025-03-02", "", "25.00", "1015.00", "合成丙", PARTY[:-1] + "2", "往来款", "2025030200002"],
            ["2025-03-04", "5.00", "", "1010.00", "合成乙", PARTY, "运费", "2025030400003"]]


BOOKED = {1: "-10.00", 2: "25.00", 3: "-5.00"}


def test_plain_headings_of_money_and_balance(upload):
    for out, into, after in (("付出金额", "收入金额", "结存"), ("付方金额", "收方金额", "账户结余"), ("支取", "存入", "账面余额"),
                             ("提取", "存入", "結餘"), ("Paid Out", "Paid In", "Balance"), ("支出金額", "收入金額", "餘額"),
                             ("付出金额(元)", "收入金额(元)", "期后余额")):
        counted, waits, _ = upload(*book(out, into, after))
        assert (sums(counted), waits) == (BOOKED, {}), out
        assert [str(counted[line]["balance"]) for line in (1, 2, 3)] == ["990.00", "1015.00", "1010.00"], after


def test_plain_headings_of_the_other_side_and_the_serial(upload):
    for name, number, text, serial in (("往来户名", "往来账号", "交易详情", "核心流水"), ("对方单位名称", "对方账号", "Details", "业务编号"),
                                       ("Other Party", "Other Account", "交易詳情", "核心流水号")):
        counted, waits, _ = upload(*book("支出金额", "收入金额", "余额", name, number, text, serial))
        assert (sums(counted), waits) == (BOOKED, {}), name
        row = counted[1]
        assert (row["payee_name"], row["payee_account"], row["summary"], row["trade_no"]) == ("合成乙", PARTY, "货款", "2025030100001"), name


def test_one_side_of_the_money_alone_is_not_guessed(upload):
    for out, into in (("付出金额", "其他"), ("其他", "存入")):
        counted, waits, _ = upload(*book(out, into, "余额"))
        assert counted == {} and set(waits.values()) <= {"missing_amount", "unknown_table"} and {1, 2, 3} <= waits.keys(), out


def test_a_period_sum_is_no_payment(upload):
    """本期支出 of a table of days or months states sums; beside a clock or a serial number and one side a row, payments."""
    counted, waits, _ = upload(*book("本期支出", "本期收入", "账户结余"))
    assert (sums(counted), waits) == (BOOKED, {})
    counted, waits, _ = upload(["日期", "本期支出", "本期收入", "余额"], ["2025-03-01", "10.00", "", "990.00"], ["2025-03-02", "", "25.00", "1015.00"])
    assert counted == {} and {1, 2} <= waits.keys()
    head, *rows = book("本期支出", "本期收入", "余额")
    counted, waits, _ = upload(head, *([row[0], "10.00", "25.00", *row[3:]] for row in rows))
    assert counted == {} and {1, 2, 3} <= waits.keys()


def test_the_balance_before_is_never_the_balance_after(upload):
    rows = [["交易日期", "金额", "期前余额", "期后余额", "对方户名", "对方账号", "摘要"],
            ["2025-03-01", "10.00", "1000.00", "990.00", "合成乙", PARTY, "货款"],
            ["2025-03-02", "25.00", "990.00", "1015.00", "合成乙", PARTY, "货款"]]
    counted, waits, _ = upload(*rows)
    assert (sums(counted), waits) == ({1: "-10.00", 2: "25.00"}, {})
    assert [str(counted[line]["balance"]) for line in (1, 2)] == ["990.00", "1015.00"]
    # Alone it is no balance after; and a pair that a row denies proves nothing by itself.
    counted, waits, _ = upload(*(row[:3] + row[4:] for row in rows))
    assert counted == {} and set(waits.values()) == {"missing_direction"}
    counted, waits, _ = upload(*rows[:2], ["2025-03-02", "25.00", "0.00", "1700.00", "合成乙", PARTY, "货款"])
    assert counted == {} and set(waits.values()) == {"missing_direction"}


def test_one_balance_on_every_row_is_the_day_of_the_exports(upload):
    head, *rows = book("支出金额", "收入金额", "账面余额")
    counted, waits, _ = upload(head, *([*row[:3], "1010.00", *row[4:]] for row in rows))
    assert (sums(counted), waits) == (BOOKED, {}) and all(row["balance"] is None for row in counted.values())


def test_a_kind_of_business_is_no_serial_number(upload):
    head, *rows = book("支出金额", "收入金额", "余额", serial="业务编号")
    for numbers in (("80010001", "80010001", "80010002"), ("1", "2", "3")):
        # 核心流水 may count the rows as well.
        counted, _, _ = upload(head, *([*row[:7], number] for row, number in zip(rows, numbers)))
        assert sums(counted) == BOOKED and not any(row["trade_no"] for row in counted.values()), numbers


def test_the_own_account_in_a_column_of_its_own(upload):
    head, *rows = book("付出金额", "收入金额", "结存", "往来户名", "往来账号")
    counted, waits, _ = upload(["所属账号", "所属户名", *head], *([OWN, "合成甲", *row] for row in rows), above=())
    assert (sums(counted), waits) == (BOOKED, {})
    assert {(row["self_account"], row["self_name"]) for row in counted.values()} == {(OWN, "合成甲")}
    assert counted[1]["payee_account"] == PARTY
    # Nobody named anywhere: 往来账号 may be either side, and the rows wait.
    counted, waits, _ = upload(head, *rows, above=())
    assert counted == {} and {1, 2, 3} <= waits.keys()


# A code explained below the table ------------------------------------------

def coded(codes, *legend, heading="应答"):
    head, *rows = book("支出金额", "收入金额", "余额")
    return [[*head, heading], *([*row, code] for row, code in zip(rows, codes)), [], *legend]


def test_a_failing_code_of_a_legend_moves_nothing(upload):
    for codes, legend in ((("A", "D", "A"), ["说明：A=交易成功；D=交易未成功，资金未划转"]), (("0000", "E102", "0000"), ["0000：成功，E102：失败"]),
                          (("Y", "N", "Y"), ["注：“N”表示交易失败"]), (("1", "0", "1"), ["1-交易成功 0-交易失败"])):
        lines = coded(codes, legend)
        for line, balance in zip(lines[1:4], ("990.00", "990.00", "985.00")):
            line[3] = balance
        counted, waits, records = upload(*lines)
        assert (sums(counted), waits) == ({1: "-10.00", 3: "-5.00"}, {}), legend
        assert records[2]["reason_code"] == "failed_transaction", legend


LEGEND = ["说明：0=交易成功；1=交易失败"]


def coded_book(heading, codes, legend, balance=True, moves=True):
    """Four payments with a code beside each; without ``moves`` the payments coded 1 leave the balance as it is."""
    head, sums, left = ["交易日期", "支出金额", "收入金额", "余额", "对方户名", "对方账号", "摘要", heading], (("10.00", ""), ("", "25.00"), ("5.00", ""), ("7.00", "")), Decimal("1000.00")
    rows = []
    for at, ((out, into), code) in enumerate(zip(sums, codes), 1):
        left += 0 if code == "1" and not moves else Decimal(into or 0) - Decimal(out or 0)
        rows.append([f"2025-03-0{at}", out, into, str(left), "合成乙", PARTY, "货款", code])
    return [row if balance else row[:3] + row[4:] for row in (head, *rows)] + [[], legend]


FOUR = {1: "-10.00", 2: "25.00", 3: "-5.00", 4: "-7.00"}


@pytest.mark.parametrize("heading", ["现转标志", "是否本行", "类别"])
def test_a_legend_takes_nothing_out_under_a_heading_of_something_else(upload, heading):
    counted, waits, records = upload(*coded_book(heading, "0110", LEGEND))
    assert (sums(counted), waits, asked(records)) == (FOUR, {}, [])
    # Nothing but the legend tells: the rows count, and those it may mean ask.
    counted, waits, records = upload(*coded_book(heading, "0110", LEGEND, balance=False))
    assert (sums(counted), waits, asked(records)) == (FOUR, {}, [2, 3])


@pytest.mark.parametrize("heading,legend", [("交易状态", LEGEND), ("应答", LEGEND), ("处理结果", LEGEND), ("记录标识", ["记录标识：0=交易成功；1=交易失败"])])
def test_a_legend_stands_for_the_column_of_the_outcome_or_the_one_it_names(upload, heading, legend):
    for balance in (True, False):
        counted, waits, records = upload(*coded_book(heading, "0110", legend, balance=balance, moves=False))
        assert (sums(counted), waits) == ({1: "-10.00", 4: "-7.00"}, {}), balance
        assert {records[line]["reason_code"] for line in (2, 3)} == {"failed_transaction"}
    # The balance moved by both: no code takes them out.
    counted, waits, _records = upload(*coded_book(heading, "0110", legend))
    assert (sums(counted), waits) == (FOUR, {})


def test_beside_a_column_of_the_outcome_no_other_one_asks(upload):
    lines = coded_book("交易状态", "0110", LEGEND, moves=False)
    counted, waits, records = upload([*lines[0], "现转标志"], *([*row, code] for row, code in zip(lines[1:5], "1001")), *lines[5:])
    assert (sums(counted), waits, asked(records)) == ({1: "-10.00", 4: "-7.00"}, {}, [])


def test_a_code_the_legend_leaves_out_asks_unless_the_balance_tells(upload):
    lines = coded(("A", "X", "A"), ["说明：A=交易成功；D=交易未成功"])
    counted, waits, records = upload(*lines)
    assert (sums(counted), waits) == (BOOKED, {}) and not records[2]["details"].get("amount_sign_question")
    counted, waits, records = upload(*(line[:3] + line[4:] for line in lines))
    assert (sums(counted), waits) == (BOOKED, {})
    assert [bool(records[line]["details"].get("amount_sign_question")) for line in (1, 2, 3)] == [False, True, False]


def test_a_legend_of_something_else_fails_nobody(upload):
    for legend in (["说明：A=柜面；D=网银"], ["A=本行；D=他行，失败请致电客服"], ["2025-03-05 10:20:30 打印成功"], []):
        counted, waits, _ = upload(*coded(("A", "D", "A"), legend))
        assert (sums(counted), waits) == (BOOKED, {}), legend


# Two header lines -----------------------------------------------------------

def test_the_side_named_above_the_heading_holds_its_account(upload):
    lower = ["户名", "账号", "开户行", "户名", "账号", "交易日期", "支取", "存入", "余额"]
    rows = [["合成乙", PARTY, "虚构银行", "合成甲", OWN, "2025-03-01", "10.00", "", "990.00"],
            ["合成丙", PARTY[:-1] + "2", "虚构银行", "合成甲", OWN, "2025-03-02", "", "25.00", "1015.00"]]
    for other, own in (("交易对象", "客户"), ("对方信息", "我方信息"), ("往来单位", "本人")):
        counted, waits, _ = upload([other, "", "", own, "", "交易信息"], lower, *rows, above=[["交易明细查询结果"]])
        assert ({line - 1: value for line, value in sums(counted).items()}, waits) == ({1: "-10.00", 2: "25.00"}, {}), other
        assert {row["self_account"] for row in counted.values()} == {OWN}, other


def test_two_groups_nobody_names_give_no_own_account(upload):
    lower = ["户名", "账号", "户名", "账号", "交易日期", "支出金额", "收入金额", "余额"]
    rows = [["合成乙", PARTY, "合成甲", OWN, "2025-03-01", "10.00", "", "990.00"], ["合成乙", PARTY, "合成甲", OWN, "2025-03-02", "", "25.00", "1015.00"]]
    for above in ([["客户", "", "其他", ""]], [["查询结果"]], []):
        counted, waits, _ = upload(lower, *rows, above=above)
        assert counted == {} and {1, 2} <= waits.keys(), above
    # The same account twice is one side written twice.
    counted, waits, _ = upload(lower, *(["合成甲", OWN, *row[2:]] for row in rows), above=())
    assert (sums(counted), waits) == ({1: "-10.00", 2: "25.00"}, {})


# Reversals ------------------------------------------------------------------

def reversed_book(remark, second="", heading="补充信息", back=("", "10.00", "1000.00"), number="2025030100002"):
    head = ["交易日期", "交易时间", "支出金额", "收入金额", "余额", "对方户名", "对方账号", "摘要", "交易流水号", heading]
    return [head, ["2025-03-01", "09:00:00", "", "50.00", "1000.00", "合成丙", PARTY[:-1] + "2", "货款", "2025030100000", ""],
            ["2025-03-01", "09:10:00", "10.00", "", "990.00", "合成乙", PARTY, "转账", "2025030100001", ""],
            ["2025-03-01", "09:12:00", *back, "合成乙", PARTY, remark, number, second],
            ["2025-03-02", "10:00:00", "5.00", "", "995.00", "合成丙", PARTY[:-1] + "2", "运费", "2025030200003", ""]]


def test_a_reversal_in_other_words_takes_both_rows_out(upload):
    for remark, second in (("错账冲回 原业务编号2025030100001", ""), ("红冲", ""), ("REVERSAL REF 2025030100001", ""),
                           ("转账", "冲回2025030100001"), ("转账", "REVERSAL REF 2025030100001"), ("转账", "冲正")):
        counted, waits, _ = upload(*reversed_book(remark, second))
        assert (sums(counted), waits) == ({1: "50.00", 4: "-5.00"}, {}), (remark, second)
    # A sentence in a remark only read since v25 may speak of something else: both count, and it asks.
    counted, waits, records = upload(*reversed_book("转账", "更正记账差错，冲回2025030100001"))
    assert (sums(counted), waits) == ({1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}, {}) and 3 in asked(records)
    counted, waits, _ = upload(*reversed_book("红字冲销", back=("-10.00", "", "1000.00"), number="2025030100001"))
    assert (sums(counted), waits) == ({1: "50.00", 4: "-5.00"}, {})


def test_words_that_reverse_nothing_leave_the_rows(upload):
    whole = {1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}
    for remark, second in (("转账", ""), ("还款（非冲回）", ""), ("未红冲", ""), ("转账", "non-reversal"), ("转账", "补充说明"),
                           ("转账", "冲回失败"), ("转账", "可撤销"), ("可撤销存款", ""), ("反冲正", "")):
        counted, waits, _ = upload(*reversed_book(remark, second))
        assert (sums(counted), waits) == (whole, {}), (remark, second)


# A title with a space -------------------------------------------------------

def test_a_title_may_part_its_words_by_a_space_and_a_payment_may_not():
    def title(text):
        with table_structure_reading.reading(True):
            return table_structure_reading.title_or_note(text)
    for text in ("云岭村镇银行 账户交易明细", "Bank of Somewhere 交易明细表", "虚构银行　对账单", "虚构银行 信托专户 资金明细"):
        assert title(text), text
    for text in ("转账 10.00 交易明细", f"{OWN} 交易明细", "合成乙 货款", "对方信息 交易明细", "工资 转账"):
        assert not title(text), text


def opened(day="发生日期", clock="入账时间"):
    head, *rows = pair(day, clock)
    return [[*head[:2], "划出数", "划入数", *head[4:]], *rows]


def test_a_table_whose_money_no_word_names_opens_and_waits_for_the_money(upload):
    for day, clock in (("发生日期", "入账时间"), ("记账日", "发生时间")):
        for above in (ABOVE, [["云岭村镇银行 账户交易明细"]], [["云岭村镇银行账户交易明细"]]):
            counted, waits, _ = upload(*opened(day, clock), above=above)
            assert (counted, waits) == ({}, {1: "missing_amount", 2: "missing_amount", 3: "missing_amount"}), (day, above)


def test_under_a_line_that_may_be_a_payment_or_name_a_side_it_stays_closed(upload):
    for line in (["合成乙 货款"], ["对方信息 交易明细"], ["转账 10.00 交易明细"]):
        counted, waits, _ = upload(*opened(), above=[line])
        assert counted == {} and set(waits.values()) == {"unknown_table"}, line


# What stands above the table --------------------------------------------------

def test_a_bare_account_column_beside_the_account_of_the_title(upload):
    """The balance runs on through rows of several numbers: one book, that of the title, and the numbers are the others'."""
    head = ["交易日期", "发生金额", "余额", "账号", "摘要"]
    numbers = [PARTY[:-1] + str(at) for at in range(4)]
    rows = [["2025-03-01", "10.00", "990.00", numbers[0], "货款"], ["2025-03-02", "25.00", "1015.00", numbers[1], "货款"],
            ["2025-03-03", "5.00", "1010.00", numbers[2], "货款"], ["2025-03-04", "7.00", "1017.00", numbers[3], "货款"]]
    counted, _, _ = upload(head, *rows)
    assert {line: value for line, value in sums(counted).items() if line > 1} == {2: "25.00", 3: "-5.00", 4: "7.00"}
    assert {row["self_account"] for row in counted.values()} == {OWN} and counted[2]["payer_account"] == numbers[1]
    # The title's own number in the column: as before.
    counted, _, _ = upload(head, *([*row[:3], OWN, row[4]] for row in rows))
    assert {row["self_account"] for row in counted.values()} == {OWN} and not any(row["payer_account"] in numbers for row in counted.values())


def test_accounts_under_a_main_account_are_not_one_book(upload):
    head = ["交易日期", "支出金额", "收入金额", "余额", "账号", "摘要"]
    one, two = PARTY[:-1] + "1", PARTY[:-1] + "2"
    rows = [["2025-03-01", "10.00", "", "990.00", one, "货款"], ["2025-03-02", "", "25.00", "325.00", two, "货款"],
            ["2025-03-03", "5.00", "", "985.00", one, "货款"], ["2025-03-04", "", "7.00", "332.00", two, "货款"]]
    counted, _, _ = upload(head, *rows)
    assert {row["self_account"] for row in counted.values()} == {one, two}
    # Ever new numbers, no balance: whose they are cannot be told.
    counted, waits, _ = upload([*head[:3], *head[4:]], *([*row[:3], PARTY[:-1] + str(at), row[5]] for at, row in enumerate(rows)))
    assert counted == {} and {1, 2, 3, 4} <= waits.keys()


def test_a_name_and_a_number_alone_above_a_statement_state_its_account(upload):
    counted, waits, _ = upload(*book("支出金额", "收入金额", "余额"), above=[["虚构商业银行"], ["合成甲", OWN]])
    assert (sums(counted), waits) == (BOOKED, {}) and {(row["self_account"], row["self_name"]) for row in counted.values()} == {(OWN, "合成甲")}
    for above in ([["客户号", OWN]], [["合成甲", OWN], ["合成丙", PARTY]], [["合成甲", "13800000000"]], [["合成甲", "11010119900307123X"]],
                  [["合成甲", OWN, "第1页"]], [["对方户名", OWN]]):
        counted, waits, _ = upload(*book("支出金额", "收入金额", "余额"), above=above)
        assert counted == {} and {1, 2, 3} <= waits.keys(), above


# Gross, fee and net; pages; several currencies ---------------------------------

def netted(rows=None):
    return [["交易日期", "资金方向", "订单金额", "通道费", "实际入账金额", "账面余额", "对方户名", "对方账号"],
            *(rows or [["2025-03-01", "转入", "100.00", "0.60", "99.40", "1099.40", "合成乙", PARTY],
                       ["2025-03-02", "转出", "50.00", "0.00", "50.00", "1049.40", "合成丙", PARTY[:-1] + "2"],
                       ["2025-03-03", "转入", "200.00", "1.20", "198.80", "1248.20", "合成乙", PARTY]])]


def test_the_net_that_moves_the_balance_is_the_payment(upload):
    counted, waits, _ = upload(*netted())
    assert (sums(counted), waits) == ({1: "99.40", 2: "-50.00", 3: "198.80"}, {})


def test_without_the_proof_no_sum_is_chosen(upload):
    head, one, two, three = netted()
    broken = [*three[:5], "1300.00", *three[6:]]
    unequal = [*three[:3], "1.00", *three[4:]]
    for last in (broken, unequal):
        counted, waits, _ = upload(head, one, two, last)
        assert counted == {} and {1, 2, 3} <= waits.keys()
    counted, waits, _ = upload(*(row[:5] + row[6:] for row in (head, one, two, three)))
    assert counted == {} and {1, 2, 3} <= waits.keys()


def test_a_balance_taken_over_from_the_page_before_goes_on(upload):
    head, *rows = book("支出金额", "收入金额", "余额")
    more = [["2025-03-05", "", "4.00", "1014.00", "合成乙", PARTY, "货款", "2025030500004"]]
    for word in ("接上页", "承前页", "Brought forward"):
        counted, waits, _ = upload(head, *rows, [], head, [word, "", "", "1010.00"], *more, [], head, [word, "", "", "1014.00"],
                                   ["2025-03-06", "4.00", "", "1010.00", "合成乙", PARTY, "货款", "2025030600005"])
        assert (sums(counted), waits) == ({**BOOKED, 7: "4.00", 11: "-4.00"}, {}), word
    total = ["Page total", "15.00", "25.00"]
    counted, waits, _ = upload(head, *rows, total, [], head, ["Brought forward", "", "", "1010.00"], *more, ["Grand total", "15.00", "29.00"])
    assert (sums(counted), waits) == ({**BOOKED, 8: "4.00"}, {})
    # Another balance than the page before had: a page is missing, and the line waits.
    counted, waits, _ = upload(head, *rows, [], head, ["接上页", "", "", "2000.00"], *more)
    assert 6 in waits


def test_each_currency_of_a_table_runs_on_its_own(upload):
    head, *rows = book("支出金额", "收入金额", "余额")
    counted, waits, _ = upload([*head, "币种"], [*rows[0], "人民币"], ["2025-03-01", "", "7.00", "507.00", "合成乙", PARTY, "货款", "2025030100009", "美元"],
                               [*rows[1], "人民币"], above=[["合成甲", OWN]])
    assert (sums(counted), waits) == ({1: "-10.00", 2: "7.00", 3: "25.00"}, {})
    assert [counted[line]["currency"] for line in (1, 2, 3)] == ["CNY", "USD", "CNY"]


def test_one_day_above_twelve_settles_the_order_of_day_and_month(upload):
    head, *rows = book("Paid Out", "Paid In", "Balance", day="Date")
    counted, waits, _ = upload(head, *([day, *row[1:]] for day, row in zip(("04-02-2025", "04-05-2025", "04-16-2025"), rows)), above=[["合成甲", OWN]])
    assert not waits and [str(counted[line]["trade_time"])[:10] for line in (1, 2, 3)] == ["2025-04-02", "2025-04-05", "2025-04-16"]
    counted, waits, _ = upload(head, *([day, *row[1:]] for day, row in zip(("04-02-2025", "04-05-2025", "04-06-2025"), rows)), above=[["合成甲", OWN]])
    assert counted == {} and {1, 2, 3} <= waits.keys()


def test_the_new_balance_headings_settle_a_missing_direction(upload):
    rows = [["2025-03-01", "10.00", "990.00"], ["2025-03-02", "25.00", "1015.00"], ["2025-03-03", "5.00", "1010.00"]]
    for heading in ("结存", "账户结余", "结余", "結餘", "期后余额"):
        counted, waits, _ = upload(["交易日期", "交易金额", heading], *rows)
        assert {line: value for line, value in sums(counted).items() if line > 1} == {2: "25.00", 3: "-5.00"}, heading
    for heading in ("期前余额", "欠款余额", "可用额度"):
        counted, waits, _ = upload(["交易日期", "交易金额", heading], *rows)
        assert counted == {}, heading


# What a table that is read leaves unread or open ----------------------------

def asked(records, field="amount_sign_question"):
    return [line for line, record in sorted(records.items()) if field in record["details"]]


def codes_of(codes, heading, sides="oiio"):
    """Payments without a balance, a code beside each."""
    return [["交易日期", "支出金额", "收入金额", "对方户名", "对方账号", "摘要", heading],
            *([f"2025-03-0{n}", *((f"{n}.00", "") if side == "o" else ("", f"{n}.00")), "合成乙", PARTY, "货款", code]
              for n, (code, side) in enumerate(zip(codes, sides), 1))]


def test_two_codes_nothing_explains_are_asked_about(upload):
    for heading in ("核对码", "处理码", "标志", "应答", "Flag", "冲补标志"):
        counted, waits, records = upload(*codes_of("1211", heading))
        assert (sums(counted), waits, asked(records)) == ({1: "-1.00", 2: "2.00", 3: "3.00", 4: "-4.00"}, {}, [1, 2, 3, 4]), heading


def test_codes_that_say_nothing_of_the_outcome_raise_no_question(upload):
    for codes, heading in (("1211", "渠道代码"), ("1211", "网点"), ("1211", "钞汇标志"), ("1211", "交易类型"), ("1211", "客户级别"),
                           ("1221", "核对码"),  # One code for money out, one for money in.
                           ("1111", "核对码"), (("货款", "运费", "货款", "货款"), "核对码")):
        counted, waits, records = upload(*codes_of(codes, heading))
        assert (len(counted), waits, asked(records)) == (4, {}, []), (codes, heading)


def test_a_cancellation_in_a_column_nobody_reads_is_asked_about(upload):
    whole = {1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}
    for note in ("客户撤单退回", "已取消", "customer cancelled", "作废"):
        counted, waits, records = upload(*reversed_book("转账", note, heading="经办意见"))
        assert (sums(counted), waits, asked(records)) == (whole, {}, [2, 3]), note
    # The other row names another party, or another sum came back: nothing fits.
    lines = reversed_book("转账", "客户撤单退回", heading="经办意见")
    lines[3][3], lines[3][4], lines[4][4] = "9.00", "999.00", "994.00"
    assert asked(upload(*lines)[2]) == []
    lines = reversed_book("转账", "客户撤单退回", heading="经办意见")
    lines[3][5:7] = "合成丁", PARTY[:-1] + "7"
    assert asked(upload(*lines)[2]) == []
    for note, heading in (("可撤销", "经办意见"), ("未冲正", "经办意见"), ("撤销失败", "经办意见"), ("客户要求加急", "经办意见"),
                          ("撤单路支行", "开户网点"), ("取消贸易公司", "商户名称")):
        counted, waits, records = upload(*reversed_book("转账", note, heading=heading))
        assert (sums(counted), waits, asked(records)) == (whole, {}, []), (note, heading)


def test_a_read_table_names_the_columns_it_leaves_unread(upload, monkeypatch):
    seen, finish = [], table_unseen_headings.Unsaid.finish
    monkeypatch.setattr(table_unseen_headings.Unsaid, "finish", lambda self, plan, write: (finish(self, plan, write), seen.append(plan))[0])
    head, *rows = book("支出金额", "收入金额", "余额")
    upload([*head, "经办意见", "网点", "空列", "可用余额"], *([*row, "加急", "0101", "", "7.00"] for row in rows))
    [document] = seen[-1]["documents"]
    assert document["unread_columns"] == [{"header_row": 3, "column": len(head) + 1, "heading": "经办意见"},
                                          {"header_row": 3, "column": len(head) + 4, "heading": "可用余额"}]
    upload(head, *rows)
    assert "unread_columns" not in seen[-1]["documents"][0]


def test_a_number_a_spreadsheet_cut_is_asked_about_once(upload):
    head, *rows = book("支出金额", "收入金额", "余额")
    place = head.index("对方账号")
    counted, waits, records = upload(head, *([*row[:place], number, *row[place + 1:]] for row, number in zip(rows, ("6.00099E+18", PARTY, "6.00099E+18"))))
    assert (sums(counted), waits, asked(records, "party_account_question")) == (BOOKED, {}, [1])
    assert asked(upload(head, *rows)[2], "party_account_question") == []


def ends(*pairs):
    return [["交易日期", "付款账号", "付款户名", "收款账号", "收款户名", "金额"],
            *([f"2025-03-0{n}", payer, "合成甲", payee, "合成乙", f"{n}.00"] for n, (payer, payee) in enumerate(pairs, 1))]


def test_payers_and_payees_without_an_owner_are_asked_whose_they_are(upload):
    third = PARTY[:-1] + "9"
    for pairs, expected in ((((OWN, PARTY), (PARTY, OWN), (OWN, PARTY)), [1]), (((OWN, PARTY), (PARTY, third), (third, OWN)), [1]),
                            (((OWN, PARTY), (third, OWN)), [1]), (((OWN, PARTY),), [])):
        counted, waits, records = upload(*ends(*pairs), above=[["转账明细"]])
        assert (len(counted), waits, asked(records, "party_account_question")) == (len(pairs), {}, expected), pairs


def test_a_line_above_payers_and_payees_names_the_owner(upload):
    two = ((OWN, PARTY), (PARTY, OWN), (OWN, PARTY))
    for line in ([f"账号：{OWN}"], ["户名：合成甲"], ["账户名称", "合成甲"], [f"户名：合成甲  账号：{OWN}"]):
        lines = ends(*two)
        lines[2][2], lines[2][4] = "合成乙", "合成甲"
        counted, waits, records = upload(*lines, above=[["转账明细"], line])
        assert (sums(counted), waits, asked(records, "party_account_question")) == ({1: "-1.00", 2: "2.00", 3: "-3.00"}, {}, []), line
    # The number of the other side, both numbers, one that isn't on every row, a name both sides bear.
    for line, pairs in (([f"对方账号：{PARTY}"], two), ([f"账号：{OWN}", f"账号：{PARTY}"], two), ([f"账号：{OWN}"], (*two, (PARTY, PARTY[:-1] + "9"))),
                        (["户名：合成丙"], two), (["经办：合成甲"], two)):
        lines = ends(*pairs)
        lines[2][2], lines[2][4] = "合成乙", "合成甲"
        counted, waits, records = upload(*lines, above=[["转账明细"], line])
        assert (len(counted), waits, asked(records, "party_account_question")) == (len(pairs), {}, [1]), line


def test_a_reversal_in_a_column_of_any_name_is_asked_about_but_no_place(upload):
    whole = {1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}
    for heading in ("处理说明", "渠道附注", "凭证说明", "流水附记", "错误信息", "Type text"):
        for said in ("客户撤单退回", "错账更正", "returned to sender"):
            counted, waits, records = upload(*reversed_book("转账", said, heading=heading))
            assert (sums(counted), waits, asked(records)) == (whole, {}, [2, 3]), (heading, said)
    for heading in ("交易发生地", "交易网点名称", "商户名称", "交易地点"):
        counted, waits, records = upload(*reversed_book("转账", "合成撤销冲正", heading=heading))
        assert (sums(counted), waits, asked(records)) == (whole, {}, []), heading


def test_a_cancellation_in_a_remark_is_asked_about_whoever_the_remark_belongs_to(upload):
    whole = {1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}
    for heading in ("柜员备注", "经办行附言", "操作员说明", "网点备注", "机构附言", "商户说明", "柜员批注", "备注", "附言", "交易描述", "客户附言"):
        for said in ("该笔2025030100001已取消", "客户撤单", "作废", "cancelled"):
            counted, waits, records = upload(*reversed_book("转账", said, heading=heading))
            if said == "客户撤单" and heading in ("备注", "交易描述"):  # 撤单 is 撤销 in other letters: in a remark the rules read, the proven pair goes out.
                assert (sums(counted), waits) == ({1: "50.00", 4: "-5.00"}, {}), heading
                continue
            assert (sums(counted), waits, asked(records)) == (whole, {}, [2, 3]), (heading, said)
    # The words the rules know take nothing out in a column no rule reads: they ask.
    for heading in ("柜员说明", "网点备注", "商户附言"):
        counted, waits, records = upload(*reversed_book("转账", "冲正", heading=heading))
        assert (sums(counted), waits) == (whole, {}) and 3 in asked(records), heading
    # Who or where alone; money that really came back; a cancellation that did not happen; no payment that fits it.
    for heading, said, back in (("柜员", "已取消", None), ("网点名称", "已取消", None), ("商户名称", "取消", None), ("备注", "订单取消退款", None),
                                ("备注", "退汇", None), ("柜员备注", "未取消", None), ("备注", "取消失败", None), ("备注", "已取消", ("", "10.01", "1000.01"))):
        counted, waits, records = upload(*reversed_book("转账", said, heading=heading, **({"back": back} if back else {})))
        assert (len(counted), waits, asked(records)) == (4, {}, []), (heading, said)


# Accounts, clocks and days written in fewer words --------------------------

def bare_clocks(clocks, days=("记账日期",), heading="时间"):
    money = [("10.00", "", "990.00"), ("", "25.00", "1015.00"), ("5.00", "", "1010.00"), ("", "1.00", "1011.00")]
    return [[*days, heading, "支出金额", "收入金额", "余额", "对方户名", "对方账号"],
            *([*[f"2025-03-0{at + ahead}" for ahead in range(len(days), 0, -1)], clock, *sums, "合成乙", PARTY]
              for at, (clock, sums) in enumerate(zip(clocks, money)))]


def test_a_clock_without_its_leading_nought(upload):
    for days in (("记账日期",), ("清算日期", "记账日期"), ("交易日期",)):
        for heading in ("时间", "时刻"):
            counted, waits, _ = upload(*bare_clocks(("111928", "71452", "175932", "512"), days, heading))
            assert (not waits, [str(row["trade_time"])[11:19] for row in counted.values()]) == (
                True, ["11:19:28", "07:14:52", "17:59:32", "00:05:12"]), (days, heading)
            assert [str(row["trade_time"])[:10] for row in counted.values()] == [f"2025-03-0{n}" for n in (1, 2, 3, 4)], (days, heading)
    # No clock once filled up, none of six figures, a number that counts the rows, a heading that names no time.
    for clocks, heading in ((("111928", "71462", "175932", "232037"), "时间"), (("11928", "71452", "75932", "32037"), "时间"),
                            (("100001", "100002", "100003", "100004"), "时间"), (("111928", "71452", "175932", "232037"), "备用值"),
                            (("100000", "50000", "200000", "30000"), "时点存款")):
        counted, _waits, _ = upload(*bare_clocks(clocks, heading=heading))
        assert {str(row["trade_time"])[11:19] or "00:00:00" for row in counted.values()} <= {"00:00:00"}, (clocks, heading)


def test_a_fund_account_and_a_hong_kong_account_above_the_table(upload):
    lines = book("付出金额", "收入金额", "结存")
    for own in (["资金账号", OWN], [f"资金账号：{OWN}"], ["戶口號碼", OWN, "戶名", "合成甲"], [f"戶口號碼：{OWN}"], ["客户姓名", "合成甲", "资金账号", OWN]):
        counted, waits, _ = upload(*lines, above=[["账户明细"], own])
        assert (sums(counted), waits, {row["self_account"] for row in counted.values()}) == (BOOKED, {}, {OWN}), own
    for own in ([f"对方戶口號碼：{PARTY}"], ["客户号", "620099000001"], ["联系电话", "13800000000"], ["营业执照号码", OWN],
                ["资金账号", OWN, "资金账号", OWN[:-1] + "7"], ["资金账号", "6200********0001"]):
        counted, waits, _ = upload(*lines, above=[["账户明细"], own])
        assert (counted, {*waits}) == ({}, {1, 2, 3}), own
    # The label that was read before still goes first.
    counted, waits, _ = upload(*lines, above=[["账户明细"], [f"账号：{OWN}", "资金账号：6200990000000000077"]])
    assert (waits, {row["self_account"] for row in counted.values()}) == ({}, {OWN})


def test_a_heading_printed_again_under_its_title_keeps_the_account(upload):
    head, *rows = book("付出金额", "收入金额", "结存")
    title = ["账户交易明细"]
    later = ["2025-03-05", "1.00", "", "1009.00", "合成乙", PARTY, "货款", "2025030500004"]
    last = ["2025-03-06", "", "1.00", "1010.00", "合成乙", PARTY, "货款", "2025030600005"]
    for own in ([f"账号：{OWN}"], ["合成甲", OWN], ["资金账号", OWN]):
        for again in ([title], [own], [title, own]):
            counted, waits, _ = upload(head, *rows, *again, head, later, *again, head, last, above=[title, own])
            assert (waits, [signed(row) for row in counted.values()], {row["self_account"] for row in counted.values()}) == (
                {}, ["-10.00", "25.00", "-5.00", "-1.00", "1.00"], {OWN}), (own, again)
    # The balance starts anew, another title, another number: whose rows they are is not said.
    for again, row in (([title], [*later[:3], "5009.00", *later[4:]]), ([["账户明细二"]], later), ([["合成甲", OWN[:-1] + "7"]], later)):
        counted, waits, _ = upload(head, *rows, *again, head, row, above=[title, ["合成甲", OWN]])
        assert ([*counted], 6 in waits) == ([1, 2, 3], True), again


DAILY = [("2025-03-01", "10.00", "", ""), ("", "", "5.00", ""), ("", "2.00", "", "1007.00"), ("2025-03-02", "", "7.00", "1000.00"),
         ("", "1.00", "", "1001.00"), ("2025-03-04", "3.00", "", "1004.00")]


def test_a_day_written_once_goes_on_where_the_balances_run_on(upload):
    def read(changed=None, opening=("承前结余", "", "", "", "1000.00")):
        rows = [*DAILY]
        for at, row in (changed or {}).items():
            rows[at] = row
        above = [["账户交易明细"], [f"账号：{OWN}"], *([list(opening)] if opening else [])]
        return upload(["日期", "摘要", "存入", "支取", "余额", "对方账号"], *([day, "货款", into, out, after, PARTY] for day, into, out, after in rows), above=above)
    counted, waits, records = read()
    assert (sums(counted), waits) == ({1: "10.00", 2: "-5.00", 3: "2.00", 4: "-7.00", 5: "1.00", 6: "3.00"}, {})
    assert [str(row["trade_time"])[:10] for row in counted.values()] == ["2025-03-01"] * 3 + ["2025-03-02"] * 2 + ["2025-03-04"]
    assert "沿用第" in note(records, 2) and "沿用第" not in note(records, 1)
    # The balances break off, no balance stands before, a day is written twice, one cell alone is blank.
    for changed, opening, left in (({2: ("", "2.00", "", "1008.00")}, True, {2, 3}), ({}, False, {2, 3}),
                                   ({4: ("2025-03-02", "1.00", "", "1001.00")}, True, {2, 3}),
                                   ({1: ("2025-03-01", "", "5.00", ""), 2: ("2025-03-01", "2.00", "", "1007.00")}, True, {5})):
        counted, waits, _ = read(changed, *(() if opening else (None,)))
        assert {*waits} == left, (changed, opening)


def lost_remark(heading, again, said, others="货款"):
    head = ["账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额", heading]
    row = lambda day, amount, side, after, text: [OWN, f"2025-03-0{day} 09:30:0{day}", amount, side, PARTY, "合成乙", after, text]
    return [head, row(1, "50.00", "进", "1000.00", others), row(2, "10.00", "出", "990.00", others), row(3, "20.00", "进", "1010.00", others),
            [*head[:-1], again], row(4, "5.00", "出", "1005.00", others), row(5, "30.00", "进", "1035.00", said), row(6, "7.00", "出", "1028.00", others)]


def test_a_reversal_below_a_repeated_heading_that_lost_the_remark_is_asked_about(upload):
    whole = {1: "50.00", 2: "-10.00", 3: "20.00", 5: "-5.00", 6: "30.00", 7: "-7.00"}
    for heading in ("摘要", "备注", "用途", "交易类型", "冲正标志"):
        others = "" if heading == "冲正标志" else "货款"
        for again in ("某某", "XQ"):
            for said in ("冲正", "已撤销", "冲回"):
                counted, waits, records = upload(*lost_remark(heading, again, said, others))
                # Without PR 876 the rows below a heading that lost a word the rules read wait together.
                assert {4, 5, 6, 7} >= {*waits} >= {5, 6, 7} or (sums(counted), waits, asked(records)) == (whole, {}, [6]), (heading, again, said)
    # A column nobody can name asks as well where its cell writes a reversal.
    for heading, again in (("某某", "XQ"), ("开户网点", "某某")):
        counted, waits, records = upload(*lost_remark(heading, again, "冲正"))
        assert {4, 5, 6, 7} >= {*waits} >= {5, 6, 7} or (sums(counted), waits, asked(records)) == (whole, {}, [6]), heading
    # A word that names something else, and a text that takes nothing back.
    for heading, again, said in (("摘要", "商户名称", "冲正"), ("摘要", "交易地点", "撤销"), ("摘要", "某某", "未冲正"), ("摘要", "某某", "运费")):
        counted, waits, records = upload(*lost_remark(heading, again, said))
        assert {4, 5, 6, 7} >= {*waits} >= {5, 6, 7} or (sums(counted), waits, asked(records)) == (whole, {}, []), (heading, again, said)


def reversed_under(headings, said, usual="转账", back="10.00", minus=False):
    """Four payments in a ledger with a flag; the third gives the second back and says so under the first heading."""
    head = ["交易日期", "交易时间", "借贷标志", "交易金额", "余额", "对方户名", "对方账号", *headings]
    money = [("贷", "50.00", "1000.00"), ("借", "10.00", "990.00"), ("借" if minus else "贷", ("-" if minus else "") + back, "1000.00"), ("借", "5.00", "995.00")]
    return [head, *([f"2025-03-0{at}", f"09:30:0{at}", *sums, "合成乙", PARTY, said if at == 3 else usual, *["01" if "代码" in name else "货款" for name in headings[1:]]]
                    for at, sums in enumerate(money, 1))]


REAL_LAYOUTS = (["资金来源和用途"], ["交易名称"], ["交易描述"], ["交易代码描述", "摘要代码"], ["业务摘要", "技术摘要"], ["技术摘要", "业务摘要"], ["交易码说明"], ["业务类型名称"],
                ["交易代码名称"], ["附加描述"], ["银行摘要", "信息"], ["客户附言", "信息"])


@pytest.mark.parametrize("headings", REAL_LAYOUTS)
def test_a_reversal_under_the_headings_of_real_layouts_takes_its_pair_out(upload, headings):
    for said in ("冲正", "反交易"):
        for minus in (False, True):
            counted, waits, _ = upload(*reversed_under(headings, said, minus=minus))
            assert (sums(counted), waits) == ({1: "50.00", 4: "-5.00"}, {}), (said, minus)
    for said in ("反冲正", "可撤销存款", "未冲正", "非冲正", "非反交易"):
        counted, waits, records = upload(*reversed_under(headings, said))
        assert (len(counted), waits, asked(records)) == (4, {}, []), said


def test_a_reversal_in_a_column_nobody_reads_marks_its_row(upload):
    whole = {1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}
    for headings, usual in ((["信息", "银行摘要", "客户附言"], "转账"), (["XQ"], "转账"), (["交易渠道名称"], "柜台"), (["凭证说明"], ""), (["交易状态"], "成功"), (["交易结果"], "成功"),
                            (["处理结果描述"], "成功"), (["记录状态"], "正常")):
        for said in ("冲正", "已冲正", "抹账", "红冲", "反交易"):
            counted, waits, records = upload(*reversed_under(headings, said, usual))
            assert (sums(counted), waits, asked(records)) == (whole, {}, [2, 3]), (headings, said)
        # Nothing on the sheet fits it: the row counts and asks alone.
        counted, waits, records = upload(*reversed_under(headings, "冲正", usual, back="11.00"))
        assert (len(counted), waits, asked(records)) == (4, {}, [3]), headings
    for headings, said, usual in ((["XQ"], "反冲正", "转账"), (["XQ"], "可撤销", "转账"), (["XQ"], "未冲正", "转账"), (["XQ"], "非冲正", "转账"), (["XQ"], "冲正", "冲正"),
                                  (["交易网点名称"], "冲正", "合成"), (["商户名称"], "撤销", "合成"), (["交易地点"], "撤销", "合成"), (["冲正标志"], "否", "否")):
        counted, waits, records = upload(*reversed_under(headings, said, usual, back="11.00"))
        assert (len(counted), waits, asked(records)) == (4, {}, []), (headings, said)


def test_a_waiting_row_that_writes_a_reversal_bears_the_mark(upload):
    head = ["交易时间", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额"]
    one, two = (OWN, "合成甲"), (PARTY, "合成乙")
    rows = [["2025-03-01 09:00:00", *two, *one, "50.00", ""], ["2025-03-02 09:00:00", *one, *two, "10.00", ""],
            ["2025-03-03 09:00:00", *one, *two, "-10.00", "冲正"], ["2025-03-04 09:00:00", *one, *two, "5.00", ""]]
    counted, waits, records = upload([*head, "XQ"], *rows)
    assert ([*counted], waits, records[3]["details"].get("reversal_note")) == ([1, 2, 4], {3: "negative_amount"}, "冲正行，原交易未定")
    counted, waits, _ = upload([*head, "交易名称"], *rows)
    assert ([*counted], waits) == ([1, 4], {})


# Headings and signs of real layouts ----------------------------------------

LEDGER = [("出", "10.00", "990.00"), ("进", "25.00", "1015.00"), ("出", "5.00", "1010.00"), ("进", "1.00", "1011.00")]
MOVED = {1: "-10.00", 2: "25.00", 3: "-5.00", 4: "1.00"}


def ledger(heads, cells, above=ABOVE, rows=LEDGER):
    return dict(above=above), [[*heads], *([*cells(at, *row)] for at, row in enumerate(rows, 1))]


def when(at):
    return f"2025-03-0{at} 09:30:0{at}"


def test_a_minus_beside_payer_and_payee_that_repeats_the_side_counts(upload):
    heads = ["交易时间", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额"]
    own, other = (OWN, "合成甲"), (PARTY, "合成乙")

    def cells(balance=True, changed=None, last=""):
        def of(at, way, amount, after):
            minus = (way == "出") if (changed or {}).get(at) is None else changed[at]
            return [when(at), *(own if way == "出" else other), *(other if way == "出" else own), ("-" if minus else "") + amount, *([after] if balance else []), last if at == 3 else "货款"]
        return of
    for balance in (True, False):
        options, lines = ledger([*heads, *(["余额"] if balance else []), "摘要"], cells(balance))
        counted, waits, records = upload(*lines, **options)
        assert (sums(counted), waits) == (MOVED, {}), balance
        assert "负号只重复付款方一侧" in str(dict(records[1]["details"])) and "负号只重复" not in str(dict(records[2]["details"]))
    # One payment of the own side without a minus, one receipt with one, a reversal, one minus alone, all of one side.
    for changed, last, rows in (({3: False}, "", LEDGER), ({2: True}, "", LEDGER), (None, "冲正", LEDGER), (None, "已取消", LEDGER), (None, "", LEDGER[:2]),
                                (None, "", [LEDGER[0], LEDGER[2]])):
        options, lines = ledger([*heads, "余额", "摘要"], cells(True, changed, last), rows=rows)
        _counted, waits, _ = upload(*lines, **options)
        assert waits and {*waits.values()} == {"negative_amount"}, (changed, last, len(rows))


def test_up_and_down_as_a_flag(upload):
    for heading in ("增减标志", "增减", "借贷标志", "收付标志"):
        for up, down in (("增", "减"), ("增加", "减少")):
            for balance in (True, False):
                options, lines = ledger(["交易时间", heading, "交易金额", *(["余额"] if balance else []), "对方账号"],
                                        lambda at, way, amount, after: [when(at), up if way == "进" else down, amount, *([after] if balance else []), PARTY])
                counted, waits, _ = upload(*lines, **options)
                assert (sums(counted), waits) == (MOVED, {}), (heading, up, balance)
    # On a debt 增 means that more is owed; a third word, or one of the two alone, is no pair.
    for title, words in (("信用卡交易明细", {}), ("贷款账户交易明细", {}), ("账户交易明细", {4: "其他"}), ("账户交易明细", {2: "减", 4: "减"})):
        options, lines = ledger(["交易时间", "增减标志", "交易金额", "对方账号"], lambda at, way, amount, _after: [
            when(at), words.get(at, "增" if way == "进" else "减"), amount, PARTY], above=[[title], [f"账号：{OWN}"]])
        counted, _waits, _ = upload(*lines, **options)
        assert not counted, (title, words)


def test_a_day_and_its_clock_under_working_time(upload):
    heads = ["工作时间", "借贷标志", "交易金额", "余额", "对方账号"]
    options, lines = ledger(heads, lambda at, way, amount, after: [when(at), "借" if way == "出" else "贷", amount, after, PARTY])
    counted, waits, _ = upload(*lines, **options)
    assert (sums(counted), waits, str(counted[2]["trade_time"])) == (MOVED, {}, "2025-03-02 09:30:02")
    options, lines = ledger(heads, lambda at, way, amount, after: [when(at)[11:], "借" if way == "出" else "贷", amount, after, PARTY])
    assert not upload(*lines, **options)[0]


def test_the_working_day_goes_with_its_own_clock_before_the_day_of_booking(upload):
    for booked in ("入帐时间", "入账日期"):
        options, lines = ledger(["工作日期", "工作时间", booked, "借贷标志", "交易金额", "余额", "对方账号"], lambda at, way, amount, after: [
            when(at)[:10], f"23:30:0{at}", when(at + 1)[:10], "借" if way == "出" else "贷", amount, after, PARTY])
        counted, waits, records = upload(*lines, **options)
        assert (sums(counted), waits, [str(row["trade_time"]) for row in counted.values()]) == (
            MOVED, {}, [f"2025-03-0{at} 23:30:0{at}" for at in (1, 2, 3, 4)]), booked
        assert f"{booked}写的是「2025-03-02」" in str(dict(records[1]["details"]))
    # Alone it is the day; the day of the payment itself goes before both.
    options, lines = ledger(["入帐时间", "借贷标志", "交易金额", "余额", "对方账号"], lambda at, way, amount, after: [
        when(at)[:10], "借" if way == "出" else "贷", amount, after, PARTY])
    assert [str(row["trade_time"])[:10] for row in upload(*lines, **options)[0].values()] == [f"2025-03-0{at}" for at in (1, 2, 3, 4)]
    options, lines = ledger(["交易日期", "工作日期", "工作时间", "借贷标志", "交易金额", "余额", "对方账号"], lambda at, way, amount, after: [
        when(at + 1)[:10], when(at)[:10], f"23:30:0{at}", "借" if way == "出" else "贷", amount, after, PARTY])
    assert {str(row["trade_time"])[10:] for row in upload(*lines, **options)[0].values()} <= {" 00:00:00"}


def test_the_first_payment_against_the_balance_the_statement_opens_with(upload):
    heads, cells = ["交易时间", "交易金额", "余额", "对方账号"], lambda at, _way, amount, after: [when(at), amount, after, PARTY]
    title, own = ["账户交易明细"], [f"账号：{OWN}"]
    for opening in (["期初余额：1000.00"], ["上期余额", "1,000.00"], ["承前结余:1000.00"]):
        _, lines = ledger(heads, cells)
        counted, waits, records = upload(*lines, above=[title, opening, own])
        assert (sums(counted), waits) == (MOVED, {}), opening
        # Joined with PR 914 a table that names no deposit asks once whether its balance is money held.
        assert "期初余额与本行余额之差" in str(dict(records[1]["details"])) or asked(records) == [1]
        counted, waits, _ = upload(lines[0], *reversed(lines[1:]), above=[title, opening, own])
        assert (sorted(sums(counted).values()), waits) == (sorted(MOVED.values()), {}), opening
    _, lines = ledger(heads, cells)
    broken = [*lines[:3], [when(3), "5.00", "900.00", PARTY]]
    for name, above, body in (("none stated", [title, own], lines), ("another sum", [title, ["期初余额：1001.00"], own], lines), ("two", [title, ["期初余额：1000.00"], ["上期余额：980.00"], own], lines),
                              ("the end", [title, ["期末余额：1000.00"], own], lines), ("a gap", [title, ["期初余额：1000.00"], own], broken),
                              ("a debt", [["信用卡交易明细"], ["期初余额：1000.00"], own], lines)):
        assert upload(*body, above=above)[1].get(1) == "missing_direction", name


@pytest.mark.parametrize("form", ["opening", "flag", "minus", "working day"])
def test_what_these_readings_count_is_booked(client, make_case, form):
    from test_reselect_unread_column import booked, commit
    own, other = (OWN, "合成甲"), (PARTY, "合成乙")
    options, lines = {
        "opening": lambda: ledger(["交易时间", "交易金额", "余额", "对方账号"], lambda at, _way, amount, after: [when(at), amount, after, PARTY],
                                  above=[["账户交易明细"], ["期初余额：1000.00"], [f"账号：{OWN}"]]),
        "flag": lambda: ledger(["交易时间", "增减标志", "交易金额", "对方账号"], lambda at, way, amount, _after: [when(at), "增" if way == "进" else "减", amount, PARTY]),
        "minus": lambda: ledger(["交易时间", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额"], lambda at, way, amount, _after: [
            when(at), *(own if way == "出" else other), *(other if way == "出" else own), ("-" if way == "出" else "") + amount]),
        "working day": lambda: ledger(["工作日期", "工作时间", "入帐时间", "借贷标志", "交易金额", "余额", "对方账号"], lambda at, way, amount, after: [
            when(at)[:10], f"23:30:0{at}", when(at + 1)[:10], "借" if way == "出" else "贷", amount, after, PARTY]),
    }[form]()
    case = make_case()
    answer = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.xlsx", workbook(*options["above"], *lines))})
    assert answer.status_code == 200, answer.text
    if answer.json().get("ready_evidence"):
        commit(client, case, answer.json())
    assert {amount: sides[0] for amount, sides in booked(client, case).items()} == {
        amount: OWN if way == "出" else PARTY for way, amount, _after in LEDGER}


# The review of 2026-12-29 ---------------------------------------------------

def two_ways(heading, said):
    """5,000.00 paid, and 5,000.00 received a week later from the same party with these words."""
    head = ["交易日期", "支出金额", "收入金额", "余额", "对方户名", "对方账号", *(["摘要"] if heading != "摘要" else []), heading]
    middle = ["货款"] if heading != "摘要" else []
    return [head, ["2025-03-01", "5000.00", "", "5000.00", "合成乙", PARTY, *middle, "一"], ["2025-03-07", "", "5000.00", "10000.00", "合成乙", PARTY, *middle, said],
            ["2025-03-10", "10.00", "", "9990.00", "合成乙", PARTY, *middle, "二"]]


BOTH = {1: "-5000.00", 2: "5000.00", 3: "-10.00"}


@pytest.mark.parametrize("heading,said", [("案由", "诉讼撤销退费"), ("项目", "冲销坏账收回"), ("XQ", "冲正"), ("网点附言", "冲正")])
def test_a_column_nobody_reads_as_a_remark_pairs_nothing_and_asks(upload, heading, said):
    counted, waits, records = upload(*two_ways(heading, said))
    assert (sums(counted), waits) == (BOTH, {}) and 2 in asked(records)


@pytest.mark.parametrize("heading", ["客户附言", "客户留言", "资金用途", "附言", "用途", "业务附注"])
def test_a_payers_own_sentence_takes_no_payment_out(upload, heading):
    for said in ("归还，冲销借款", "撤销订单，定金退还", "撤销采购，退保证金"):
        counted, waits, records = upload(*two_ways(heading, said))
        assert (sums(counted), waits) == (BOTH, {}) and 2 in asked(records), said
    # The word by itself is the bank's, whoever's column it stands in.
    for said in ("冲正", "该笔交易已冲正", "转账撤销", "冲正 20250301000012"):
        counted, waits, _records = upload(*two_ways(heading, said))
        assert (sums(counted), waits) == ({3: "-10.00"}, {}), said


@pytest.mark.parametrize("heading", ["摘要", "备注", "附言", "用途", "客户附言"])
def test_an_invoice_taken_back_is_no_payment_taken_back(upload, heading):
    for said in ("票已红冲，退款", "发票红冲"):
        counted, waits, _records = upload(*two_ways(heading, said))
        assert (sums(counted), waits) == (BOTH, {}), said
    counted, waits, _records = upload(*two_ways(heading, "红冲"))
    assert (sums(counted), waits) == ({3: "-10.00"}, {})


@pytest.mark.parametrize("name,number", [("虚构商业银行云岭支行", "102100099996"), ("云岭公司营业部", "301290000007"), ("虚构商业银行云岭支行", OWN), ("合成甲", "102100099996")])
def test_what_stands_beside_a_bank_and_twelve_digits_are_no_own_account(upload, name, number):
    counted, waits, _records = upload(*two_ways("摘要", "货款"), above=[["账户交易明细"], [name, number]])
    assert not counted and {1, 2, 3} <= waits.keys()


def test_a_holder_beside_a_number_still_names_the_book(upload):
    counted, waits, _records = upload(*two_ways("摘要", "货款"), above=[["账户交易明细"], ["合成甲", OWN]])
    assert (sums(counted), waits) == (BOTH, {}) and {row["self_account"] for row in counted.values()} == {OWN}


def grouped_days(days, more=None):
    sums_, left, rows = (("10.00", ""), ("", "25.00"), ("5.00", ""), ("7.00", ""), ("3.00", ""), ("1.00", ""), ("9.00", "")), Decimal("1000.00"), []
    for day, (out, into), other in zip(days, sums_, more or [None] * 7):
        left += Decimal(into or 0) - Decimal(out or 0)
        rows.append([day, out, into, str(left), "货款", *([other] if more else [])])
    return [["交易日期", "支出金额", "收入金额", "余额", "摘要", *(["起息日"] if more else [])], *rows]


def test_a_day_on_the_last_row_of_its_group_is_carried_nowhere(upload):
    days = ["", "2025-03-01", "", "", "2025-03-05", "", "2025-03-08"]
    counted, waits, _records = upload(*grouped_days(days))
    assert sorted(counted) == [2, 5, 7] and sorted(waits) == [1, 3, 4, 6]
    # Written on the first row of each group it goes on, as before.
    days = ["2025-03-01", "", "2025-03-05", "", "", "2025-03-08", ""]
    counted, waits, _records = upload(*grouped_days(days))
    assert not waits and [str(row["trade_time"])[8:10] for _line, row in sorted(counted.items())] == ["01", "01", "05", "05", "05", "08", "08"]


def test_no_day_is_carried_past_another_day_of_the_row(upload):
    days = ["2025-03-01", "", "", "2025-03-05", "", "2025-03-08", ""]
    counted, waits, _records = upload(*grouped_days(days, ["2025-03-01", "2025-03-03", "2025-03-04", "2025-03-05", "2025-03-06", "2025-03-08", "2025-03-08"]))
    assert sorted(counted) == [1, 4, 6] and sorted(waits) == [2, 3, 5, 7]
    counted, waits, _records = upload(*grouped_days(days, ["2025-03-01"] * 3 + ["2025-03-05"] * 2 + ["2025-03-08"] * 2))
    assert len(counted) == 7 and not waits


def clocked(heading, cells=("17:30:01", "09:31:02", "11:32:09")):
    head, *rows = two_ways("摘要", "货款")
    return [[*head, heading], *([*row, cell] for row, cell in zip(rows, cells))]


@pytest.mark.parametrize("heading", ["审批时间", "审核时间", "录入时间", "制单时间", "复核时间", "打印时间", "上传时间", "同步时间", "确认时间", "修改时间", "时点"])
def test_a_clock_of_other_work_is_no_time_of_the_payment(upload, heading):
    counted, waits, _records = upload(*clocked(heading))
    assert (sums(counted), waits) == (BOTH, {}) and {str(row["trade_time"])[11:19] for row in counted.values()} <= {"", "00:00:00"}


@pytest.mark.parametrize("heading", ["交易时间", "时间", "发生时间", "时刻", "交易时刻", "Transaction Time", "Time"])
def test_a_clock_the_bank_writes_for_the_payment_is_read(upload, heading):
    counted, waits, _records = upload(*clocked(heading))
    assert not waits and [str(row["trade_time"])[11:19] for _line, row in sorted(counted.items())] == ["17:30:01", "09:31:02", "11:32:09"]


@pytest.mark.parametrize("heading", ["在途时间资金", "定时款", "时间存款", "时间金额"])
def test_no_sum_becomes_a_clock(upload, heading):
    counted, waits, _records = upload(*clocked(heading, ("100000", "120000", "093000")))
    assert {str(row["trade_time"])[11:19] for row in counted.values()} <= {"", "00:00:00"}


@pytest.mark.parametrize("cells,read", [
    (("17时30分01秒", "9时31分02秒", "11时32分09秒"), ["17:30:01", "09:31:02", "11:32:09"]),
    (("05:30:01 PM", "09:31:02 AM", "11:32:09 AM"), ["17:30:01", "09:31:02", "11:32:09"]),
    (("下午", "", "晚间"), None), (("25:71:00", "99:99", "??"), None)])
def test_a_clock_in_other_words_is_read_and_an_unreadable_one_holds_no_row_back(upload, cells, read):
    counted, waits, _records = upload(*clocked("交易时间", cells))
    assert (sums(counted), waits) == (BOTH, {})
    assert [str(row["trade_time"])[:10] for _line, row in sorted(counted.items())] == ["2025-03-01", "2025-03-07", "2025-03-10"]
    clocks = [str(row["trade_time"])[11:19] for _line, row in sorted(counted.items())]
    assert clocks == read if read else {*clocks} <= {"", "00:00:00"}


@pytest.mark.parametrize("heading", ["摘要", "备注", "附言", "用途", "客户附言"])
def test_a_sentence_on_an_order_a_ticket_or_a_debt_asks_only_beside_an_equal_payment(upload, heading):
    for said in ("撤销婚礼预订的违约金", "已取消订单的仓储费", "老王说冲销旧账用这笔", "请把发票冲正后寄来，货款先付", "冲销旧账"):
        rows = two_ways(heading, said)
        counted, waits, records = upload(*rows)
        assert (sums(counted), waits) == (BOTH, {}) and {1, 2} <= {*asked(records)}, said
        # Of any other party it may be the one as well.
        rows[2][5] = "6217000000000000999"
        assert {1, 2} <= {*asked(upload(*rows)[2])}, said
        # Another amount, the same way, or more than a week before: nothing it could take back.
        rows = two_ways(heading, said)
        rows[2][2:4] = "5000.01", "10000.01"
        rows[3][3] = "9990.01"
        counted, waits, records = upload(*rows)
        assert (len(counted), waits, asked(records)) == (3, {}, []) and "possible_reversal_reason" not in str(records), said
        rows = two_ways(heading, said)
        rows[2][0], rows[3][0] = "2025-03-09", "2025-03-10"
        assert asked(upload(*rows)[2]) == [], said
    if heading in ("摘要", "备注"):  # The payment itself taken back is no such sentence.
        for said in ("订单支付撤销", "冲正机票款", "交易撤销 订单退回"):
            counted, waits, records = upload(*two_ways(heading, said))
            assert not waits and (sums(counted) == {3: "-10.00"} or 2 in asked(records) or "possible_reversal_reason" in json.dumps(dict(records[2]["details"]))), said


def ended(days, clocks, apart=True):
    """Seven payments whose days and clocks stand as given."""
    head, *rows = grouped_days([""] * 7)
    if apart:
        return [[head[0], "交易时间", *head[1:]], *([day, clock, *row[1:]] for day, clock, row in zip(days, clocks, rows))]
    return [["交易时间", *head[1:]], *([clock, *row[1:]] for clock, row in zip(clocks, rows))]


ENDS = ["", "2025-03-01", "", "", "2025-03-05", "", "2025-03-08"]
RUNS = ["10:01:00", "14:02:00", "09:03:00", "11:04:00", "15:05:00", "08:06:00", "09:07:00"]


def test_a_day_at_the_end_of_its_group_is_proved_by_the_clocks(upload):
    counted, waits, records = upload(*ended(ENDS, RUNS))
    assert not waits and [str(row["trade_time"])[8:19] for _line, row in sorted(counted.items())] == [
        f"{day} {clock}" for day, clock in zip(("01", "01", "05", "05", "05", "08", "08"), RUNS)]
    assert "原表把日期写在同一天交易的末尾" in str(dict(records[1]["details"]))
    fails = {"a clock falls inside a group": (ENDS, [*RUNS[:2], "12:03:00", *RUNS[3:]]),
             "the clocks say nothing of the place": (ENDS, ["10:01:00", "14:02:00", "14:03:00", "14:04:00", "15:05:00", "16:06:00", "17:07:00"]),
             "rows after the last day": (["", "2025-03-01", "", "2025-03-05", "", "2025-03-08", ""], RUNS),
             "a day that goes back": (["", "2025-03-05", "", "", "2025-03-01", "", "2025-03-08"], RUNS)}
    for why, (days, clocks) in fails.items():
        counted, waits, _records = upload(*ended(days, clocks))
        assert sorted(waits) == [at for at, day in enumerate(days, 1) if not day], why
    broken = ended(ENDS, RUNS)
    broken[3][4] = "990.00"
    assert 1 in upload(*broken)[1]


def test_a_line_below_a_group_that_names_its_day_dates_the_rows_above(upload):
    head, *rows = ended(ENDS, RUNS, apart=False)
    line = lambda text: [text, "", "", "", ""]
    table = [head, *rows[:2], line("以上为 2025-03-01 交易"), *rows[2:5], line("以上为 2025-03-05 交易"), *rows[5:]]
    counted, waits, _records = upload(*table, line("以上为 2025-03-08 交易"))
    assert not waits and [str(row["trade_time"])[8:19] for _line, row in sorted(counted.items())] == [
        f"{day} {clock}" for day, clock in zip(("01", "01", "05", "05", "05", "08", "08"), RUNS)]
    # The rows below the last such line have no day; a line that says something else dates nothing.
    assert sorted(upload(*table)[1]) == [8, 9]
    counted, waits, _records = upload(*[line(row[0].replace("以上为", "打印于")) if "以上" in row[0] else row for row in table])
    assert not counted


@pytest.mark.parametrize("taken,reads", [("手续费", True), ("佣金", True), ("代扣税", True), ("Fee", True), ("MDR Fee", True), ("Commission", True), ("Tax", True),
                                         ("利息", False), ("本金", False), ("Interest", False), ("Principal", False), ("优惠", False), ("消费", False), ("Coffee", False)])
def test_only_a_charge_taken_off_proves_the_net(upload, taken, reads):
    head = ["交易日期", "收付标志", "Total" if taken.isascii() else "合计数", taken, "甲", "余额", "对方账号", "摘要"]
    rows, left = [], Decimal("1000.00")
    for at, (way, whole, off) in enumerate((("收", "50.00", "1.00"), ("付", "20.00", "0.00"), ("收", "80.00", "2.00"), ("收", "30.00", "0.50")), 1):
        net = Decimal(whole) - Decimal(off)
        left += net if way == "收" else -net
        rows.append([f"2025-03-0{at}", way, whole, off, str(net), str(left), PARTY, "货款"])
    counted, waits, _records = upload(head, *rows)
    whole = {1: "49.00", 2: "-20.00", 3: "78.00", 4: "29.50"}, {}
    assert (sums(counted), waits) == whole if reads else not counted and {1, 2, 3, 4} <= waits.keys()


@pytest.mark.parametrize("above", ["状态说明：1 成功　0 失败", "状态说明：1=成功；0=失败"])
def test_a_legend_reports_on_no_payment_itself(upload, above):
    head, *rows = two_ways("摘要", "货款")
    rows[1][3], rows[2][3] = "5000.00", "4990.00"  # The second one failed: the balance did not move.
    table = [[*head, "状态"], *([*row, code] for row, code in zip(rows, "101"))]
    title = [["账户交易明细"], [f"账号：{OWN}"]]
    counted, waits, _records = upload(*table, above=[*title, [above]])
    assert (sums(counted), waits) == ({1: "-5000.00", 3: "-10.00"}, {})
    # What the line says besides still holds.
    counted, waits, _records = upload(*table, above=[*title, [above + "。本表所列均为申请，未入账"]])
    assert not counted


# The second look at the joint head (2026-12-29) -----------------------------

@pytest.mark.parametrize("line", ["共3笔，2 成功 1 失败", "成功失败笔数：3 成功 1 失败", "本表共 4 笔 3 成功 1 失败", "合计：1 成功 0 失败",
                                  "注：1 未成功交易不在本表列示", "注：1：未成功交易不在本表列示", "1 失败", "3 成功 1 失败", "注：1=交易失败"])
@pytest.mark.parametrize("balance", [True, False])
def test_a_count_of_payments_or_a_numbered_note_takes_nothing_out(upload, line, balance):
    counted, waits, records = upload(*coded_book("交易状态", "1111", [line], balance=balance))
    assert counted.keys() | waits.keys() == FOUR.keys() and not [record for record in records.values() if record["reason_code"] == "failed_transaction"]
    assert all(sums(counted)[at] == FOUR[at] for at in counted)
    if line.startswith("注：1"):
        assert balance or waits or asked(records), "the doubt is visible"
    elif not waits and not asked(records):
        # The line explains no code: it says no more than none at all.
        without, held, plain = upload(*coded_book("交易状态", "1111", ["以上为全部明细"], balance=balance))
        assert (sums(counted), waits, asked(records)) == (sums(without), held, asked(plain))


@pytest.mark.parametrize("heading,line", [("交易状态", "状态说明：1 失败　0 成功"), ("交易状态", "0 成功 1 失败"), ("交易状态", "状态说明：1 未入账 0 已入账"),
                                          ("交易状态(0 成功 1 失败)", ""), ("交易状态", "注：1=交易失败")])
def test_a_legend_with_a_space_or_of_one_failing_code_is_still_read(upload, heading, line):
    counted, waits, records = upload(*coded_book(heading, "0110", [line], balance=False))
    assert (sums(counted), waits) == ({1: "-10.00", 4: "-7.00"}, {})
    assert {records[at]["reason_code"] for at in (2, 3)} == {"failed_transaction"}


@pytest.mark.parametrize("line", ["1 失败 0 成功", "0=成功，1=失败"])
def test_codes_that_succeeded_everywhere_count(upload, line):
    counted, waits, records = upload(*coded_book("交易状态", "0000", [line], balance=False))
    assert (sums(counted), waits, asked(records)) == (FOUR, {}, [])


def _taken_back(heading, word, original, day, number=""):
    """A payment, its reversal by the same party on ``day``, another payment."""
    head = ["交易日期", "支出金额", "收入金额", "余额", "对方户名", "对方账号", "交易流水号", heading]
    return [head, ["2025-03-01", "5000.00", "", "5000.00", "合成乙", PARTY, "20250301000001", original],
            [day, "", "5000.00", "10000.00", "合成乙", PARTY, "20250309000002", word + number],
            ["2025-03-21", "10.00", "", "9990.00", "合成乙", PARTY, "20250321000003", "货款"]]


@pytest.mark.parametrize("word", ["冲正-酒店房费", "冲正：物流运费", "冲正-会员年费", "抹账-保险理赔", "冲正-偿还借款张三", "冲正酒店房费"])
def test_the_banks_word_before_the_text_of_the_original_pairs(upload, word):
    original = word.partition("-")[2] or word.partition("：")[2] or "酒店房费"
    for day in ("2025-03-02", "2025-03-20"):
        counted, waits, _records = upload(*_taken_back("摘要", word, original, day))
        plain, held, _records = upload(*_taken_back("摘要", "冲正", original, day))
        assert (sums(counted), waits) == (sums(plain), held) == ({3: "-10.00"}, {}), day


@pytest.mark.parametrize("word", ["冲正-酒店房费", "活动冲正 重复入账", "冲正器退货"])
def test_the_banks_word_before_another_text_counts(upload, word):
    """Not the text of the payment before it: the words are no bank's note on that payment, and the row asks."""
    counted, waits, records = upload(*_taken_back("摘要", word, "货款", "2025-03-02"))
    assert (sums(counted), waits) == ({1: "-5000.00", 2: "5000.00", 3: "-10.00"}, {})
    assert "possible_reversal_reason" in records[2]["details"]


def test_a_stated_number_of_the_original_keeps_the_pair(upload):
    for word in ("冲正-酒店房费", "撤销酒店预订"):
        counted, waits, _records = upload(*_taken_back("摘要", word, "酒店预订", "2025-03-20", " 原流水号20250301000001"))
        assert (sums(counted), waits) == ({3: "-10.00"}, {}), word


@pytest.mark.parametrize("word", ["撤销婚礼预订的违约金", "已取消订单的仓储费", "老王说冲销旧账用这笔", "请把发票冲正后寄来，货款先付"])
def test_what_a_person_calls_off_still_counts(upload, word):
    for day in ("2025-03-02", "2025-03-20"):
        counted, waits, _records = upload(*_taken_back("摘要", word, "酒店房费", day))
        assert (sums(counted), waits) == ({1: "-5000.00", 2: "5000.00", 3: "-10.00"}, {}), day


@pytest.mark.parametrize("opening,counts", [("期初余额：1000.00", True), ("期初余额：990.00", False), ("", False)])
def test_a_failing_code_on_the_first_payment_goes_by_the_opening_balance(upload, opening, counts):
    title = [["账户交易明细"], [f"账号：{OWN}"], *([[opening]] if opening else [])]
    counted, waits, _records = upload(*coded_book("交易状态", "1000", LEGEND), above=title)
    assert (sums(counted), waits) == ({at: sum_ for at, sum_ in FOUR.items() if counts or at > 1}, {})


@pytest.mark.parametrize("cell,waits", [("2025-03-01 -03-05", True), ("2025-03-01 03-05", True), ("2025-03-01 09-30-05", False), ("2025-03-01 09:3*", False)])
def test_a_span_of_days_written_with_a_dash_waits(upload, cell, waits):
    head, *rows = two_ways("摘要", "货款")
    counted, held, _records = upload(["交易时间", *head[1:]], *([cell, *row[1:]] for row in rows))
    assert bool(held) == waits and bool(counted) != waits


def of_company(upload, caption, title="账户交易明细", heads=("支出金额", "收入金额")):
    return upload(["交易日期", *heads, "余额", "对方户名", "对方账号", "摘要"], ["2025-03-01", "", "50.00", "1050.00", "合成乙", PARTY, "货款"],
                  ["2025-03-02", "20.00", "", "1030.00", "合成乙", PARTY, "货款"], ["2025-03-03", "", "70.00", "1100.00", "合成乙", PARTY, "货款"],
                  ["2025-03-04", "30.00", "", "1070.00", "合成乙", PARTY, "货款"], above=[[title], caption if isinstance(caption, list) else [caption], [f"账号：{OWN}"]])


def test_a_company_named_as_the_unit_above_the_table_is_no_unit_of_measure(upload):
    whole = {1: "50.00", 2: "-20.00", 3: "70.00", 4: "-30.00"}
    for caption in ("单位：云岭信息技术有限公司", "单位: 云岭（北屿）贸易有限公司", "單位：云岭实业集团", "单位：北屿县教育局", "单位：北屿县第一人民医院", "单位：北屿村村民委员会",
                    "开户单位：云岭信息技术有限公司", "编制单位：云岭机械厂", "核算单位：云岭信息技术有限公司", "单位名称：云岭信息技术有限公司",
                    "单位：云岭信息技术有限公司  2025年3月", "单位：云岭信息技术有限公司  日期：2025-03-01至2025-03-31", "单位：云岭信息技术有限公司 第1页",
                    "单位：泰安虚构有限公司", "单位：万达虚构有限公司", "单位：美的虚构有限公司", "单位：万泰虚构有限公司", "单位：万福林虚构有限公司", "单位：英德虚构有限公司",
                    ["单位：云岭信息技术有限公司", "单位：元"], ["单位", "云岭信息技术有限公司"]):
        counted, waits, _ = of_company(upload, caption)
        assert (sums(counted), waits) == (whole, {}), caption


def test_a_caption_that_may_speak_of_the_amounts_still_holds_the_table(upload):
    for caption in ("单位：万元", "单位：万元科技有限公司", "单位：人民币万元", "单位：云岭公司（万元）", "单位：云岭公司 万元", "单位：云岭公司 金额单位：万元", "单位：云岭公司，万元",
                    "单位：云岭万元公司", "单位：合成甲", "单位：美元中心", "单位：港币中心", "金额单位：云岭信息技术有限公司", "计量单位：云岭信息技术有限公司",
                    "单位：万美元虚构银行", "单位：千港币虚构公司", "单位：百万英镑虚构公司", "单位：泰铢虚构公司", "单位：万台币虚构公司", "单位：万USD虚构公司",
                    "单位：千瑞士法郎虚构公司", ["单位：云岭信息技术有限公司", "单位：万元"], ["单位：云岭信息技术有限公司", "金额单位：万元"]):
        counted, waits, _ = of_company(upload, caption)
        # Where 单位：万元 above a table is read as its unit (PR 913), the sums are in 万元; never in plain yuan.
        assert not counted and {*waits} == {1, 2, 3, 4} or not waits and all(abs(float(sum_)) >= 200000 for sum_ in sums(counted).values()), caption


def test_an_earlier_reading_keeps_the_company_as_a_unit_it_does_not_know():
    for version, known in ((True, True), (25, True), (24, False), (23, False)):
        with table_structure_reading.reading(version):
            assert (table_movement_units._statement("单位：云岭信息技术有限公司") is None) is known, version


def test_a_company_s_cash_book_counts_its_debit_side_as_money_in(upload):
    counted, waits, _ = of_company(upload, "单位：云岭信息技术有限公司", "银行存款日记账", ("贷方金额", "借方金额"))
    assert (sums(counted), waits) == ({1: "50.00", 2: "-20.00", 3: "70.00", 4: "-30.00"}, {})
    # A bank's own statement of the same company: its debit side is money out.
    counted, waits, _ = of_company(upload, "单位：云岭信息技术有限公司", heads=("借方金额", "贷方金额"))
    assert (sums(counted), waits) == ({1: "50.00", 2: "-20.00", 3: "70.00", 4: "-30.00"}, {})


@pytest.mark.parametrize("heading", ["柜员备注", "网点附言", "核对说明", "核心附加备注", "经办摘要"])
def test_a_remark_by_its_last_word_pairs_where_it_names_the_payment(upload, heading):
    for said in ("冲正 原流水号2025030100001", "冲正-货款 原流水号2025030100001"):
        counted, waits, _records = upload(*reversed_book("转账", said, heading=heading))
        assert (sums(counted), waits) == ({1: "50.00", 4: "-5.00"}, {}), said
    # Without the number both count; 柜员备注 was read by its name before, so the bank's word alone pairs there.
    for said in ("冲正", "冲正-酒店房费")[heading == "柜员备注":]:
        counted, waits, records = upload(*reversed_book("转账", said, heading=heading))
        assert (sums(counted), waits) == ({1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}, {}) and 3 in asked(records), said


@pytest.mark.parametrize("heading,said", [("XQ", "冲正 原流水号2025030100001"), ("项目", "冲正 原流水号2025030100001"),
                                          ("客户备注", "归还，冲销往来 原流水号2025030100001"), ("对方备注", "冲正 原流水号2025030100001")])
def test_other_headings_and_the_payers_sentences_never_pair(upload, heading, said):
    counted, waits, records = upload(*reversed_book("转账", said, heading=heading))
    assert (sums(counted), waits) == ({1: "50.00", 2: "-10.00", 3: "10.00", 4: "-5.00"}, {})


def test_the_question_names_two_different_rows(upload):
    _counted, _waits, records = upload(*two_ways("摘要", "撤销婚礼预订的违约金"))
    for at in (1, 2):
        reason = json.loads(records[at]["details"]["amount_sign_question"])["reason"]
        assert len({*re.findall(r"原第 (\d+) 行", reason)}) == 2, reason


PAGED = ["交易时间", "收入金额", "支出金额", "余额", "对方账号", "对方户名"]


def second_page(*between):
    """(payments counted, reasons of the payments that wait) of twelve rows under one account, with these lines after the sixth."""
    left, rows = 5000, []
    for day in range(1, 13):
        into, out = (day * 7, 0) if day % 3 else (0, day * 5)
        left += into - out
        rows.append([f"2025-03-{day:02d} 09:00:00", f"{into}.00" if into else "", f"{out}.00" if out else "", f"{left}.00", "6000990000000000011", "虚构公司"])
    lines = [["交易明细"], ["账号：6200990000000000001"], PAGED, *rows[:6], *between, *rows[6:]]
    raw = "\n".join(",".join([*line, *[""] * (6 - len(line))]) for line in lines).encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    return [row["self_account"] for row in plan["rows"]], [
        record["reason_code"] for record in plan["records"] if record["disposition"] == "unresolved" and record["source_row"] > 9 + len(between)]


@pytest.mark.parametrize("mark", ["续表", "（续表）", "接上页", "续上页", "转下页", "第 2 页"])
def test_a_page_mark_between_two_pages_holds_nothing_back(mark):
    own = "6200990000000000001"
    for between in ([[mark], PAGED], [[mark], ["交易明细"], [f"账号：{own}"], PAGED], [["交易明细"], [mark], PAGED]):
        assert second_page(*between) == ([own] * 12, []), between


@pytest.mark.parametrize("mark", ["续表二 理财产品", "其他账户明细续表", "续表 另一账户"])
def test_more_than_the_page_mark_still_holds_the_rows_back(mark):
    counted, waits = second_page([mark], PAGED)
    assert len(counted) == 6 and len(waits) == 6


def test_a_page_mark_hides_no_other_account():
    first, second = "6200990000000000001", "6200990000000000028"
    counted, _ = second_page(["续表"], [f"账号：{second}"], PAGED)
    assert counted[:6] == [first] * 6 and first not in counted[6:]
