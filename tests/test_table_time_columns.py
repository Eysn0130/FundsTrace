"""The time of a posting told by the whole column (table_time_columns, F86). Synthetic rows only."""
import csv
import io

import pytest

from app import table_import

HEAD = ("交易时间", "本方账号", "对方账号", "收付方向", "交易金额", "账户余额")


def plan(headers, rows, version=True):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    writer.writerows(rows)
    return table_import.parse(out.getvalue().encode(), suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                              _structure_reading=version, _amount_sign=True)


def times(result):
    return [str(row["trade_time"]) for row in result["rows"]]


def ledger(columns, *, count=5):
    """Rows of one closing ledger, each opening with the cells of ``columns`` for that row."""
    return [[*(cells[n] for cells in columns), "SYN-BOOK", f"SYN-P{n}", "支", f"{n + 1}.00", f"{1000 - sum(range(1, n + 2))}.00"]
            for n in range(count)]


DAYS = [f"2026-01-0{n}" for n in range(1, 6)]
CLOCKS = ["09:15:01", "11:20:30", "08:05:59", "17:45:10", "14:00:02"]
BARE = [clock.replace(":", "") for clock in CLOCKS]
STAMPS = [f"{day} {clock}" for day, clock in zip(DAYS, CLOCKS)]


@pytest.mark.parametrize("names,columns", [
    # A known heading of the date: the clock beside it, or the same day with its clock, is never left out.
    (("交易日期", "业务时刻"), (DAYS, CLOCKS)), (("交易日期", "业务时刻"), (DAYS, BARE)), (("交易日期", "业务时点"), (DAYS, STAMPS)),
    (("交易日期", "业务时刻", "打印时间"), (DAYS, CLOCKS, ["2026-02-01 08:00:00"] * 5))])
def test_the_clock_beside_a_known_date_is_read_with_it(names, columns):
    assert times(plan((*names, *HEAD[1:]), ledger(columns))) == STAMPS


@pytest.mark.parametrize("names,columns", [
    # No heading names the time: which column it is, is a question, however well one fits.
    (("业务时点",), (STAMPS,)), (("本次日期时间",), ([stamp.replace("-", "").replace(":", "") for stamp in STAMPS],)),
    (("业务日", "业务时刻"), (DAYS, CLOCKS)), (("业务日", "交易时间"), (DAYS, CLOCKS)), (("业务日",), (DAYS,)),
    (("业务时点", "系统时点"), (STAMPS, STAMPS[::-1])), (("打印时间",), (STAMPS,)), (("开户日期",), (DAYS,)),
    (("业务时点", "系统时点"), ([*STAMPS[:2], "-", *STAMPS[3:]], [stamp.replace("2026-01", "2026-02") for stamp in STAMPS])),
    (("交易时间", "受理日期", "清算日期"), (CLOCKS, DAYS, [day.replace("2026-01", "2026-02") for day in DAYS]))])
def test_a_table_that_names_no_date_books_nothing(names, columns):
    assert not plan((*names, *HEAD[1:]), ledger(columns))["rows"]


@pytest.mark.parametrize("cells", [[*CLOCKS[:2], cell, *CLOCKS[3:]] for cell in ("-", "--", "无", "NULL", "0", "", "91501", "待补")]
                         + [["91501", "82030", "70559", "64510", "90002"], [clock.replace(":", "").lstrip("0") for clock in CLOCKS]])
def test_a_clock_with_cells_that_are_none_lends_its_place_to_no_other(cells):
    late = [f"20:0{n}:0{n}" for n in range(5)]
    assert times(plan(("交易日期", "业务时刻", "系统时刻", *HEAD[1:]), ledger((DAYS, cells, late)))) == [f"{day} 00:00:00" for day in DAYS]


@pytest.mark.parametrize("cell", ["-", "无", "NULL", "", "0000-00-00 00:00:00"])
def test_a_placeholder_is_a_blank_clock(cell):
    result = plan(("交易日期", "业务时刻", *HEAD[1:]), ledger((DAYS, [*CLOCKS[:2], cell, *CLOCKS[3:]])))
    assert times(result) == [*STAMPS[:2], f"{DAYS[2]} 00:00:00", *STAMPS[3:]]


@pytest.mark.parametrize("name,cells", [
    ("系统时点", ["2026-01-09 10:00:00"] * 5), ("内部标识", ["000101", "000102", "000103", "000104", "000105"]),
    ("内部标识", ["110105"] * 5), ("柜员代码", BARE), ("起息时刻", CLOCKS), ("授权时刻", CLOCKS), ("复核时间", STAMPS), ("清算时刻", CLOCKS), ("临时柜员", BARE)])
def test_a_known_date_keeps_its_day_beside_a_column_that_is_no_clock_of_it(name, cells):
    result = plan(("交易日期", name, *HEAD[1:]), ledger((DAYS, cells)))
    assert times(result) == [f"{day} 00:00:00" for day in DAYS]


def test_a_known_time_is_never_moved_by_another_column():
    result = plan((*HEAD[:1], "业务时点", *HEAD[1:]), ledger((STAMPS, [stamp.replace("2026-01", "2026-02") for stamp in STAMPS])))
    assert times(result) == STAMPS


def test_an_earlier_reading_is_replayed_without_it():
    rows = ledger((DAYS, CLOCKS))
    assert times(plan(("交易日期", "业务时刻", *HEAD[1:]), rows, 11)) == [f"{day} 00:00:00" for day in DAYS]


# Lists that run in the order of their dates and are no ledgers: nothing of them was paid by being listed.
PARTIES = ("付款账号", "收款账号", "付款户名", "收款户名", "金额")
MONTHS = [f"2026-0{n}-01" for n in range(1, 6)]


def listed(times, extra=()):
    return [["SYN-A", f"SYN-{n}", "合成甲", f"合成{n}", "1000.00", *(cells[n] for cells in extra), time] for n, time in enumerate(times)]


def monthly(times):
    return [["SYN-A", "合成甲", "300.00", "100.00", f"{1000 + 200 * n}.00", time] for n, time in enumerate(times)]


LISTS = {
    "contracts": ((*PARTIES, "合同签订日期"), listed(MONTHS)),
    "contracts numbered": ((*PARTIES, "摘要", "签约日"), listed(MONTHS, [["合成货款"] * 5])),
    "contracts timed": ((*PARTIES, "摘要", "合同时间"), listed([f"{day} {clock}" for day, clock in zip(MONTHS, CLOCKS)], [["合成货款"] * 5])),
    "repayments": ((*PARTIES, "约定还款日"), listed([day.replace("2026", "2027") for day in MONTHS])),
    "repayments with a direction": ((*PARTIES, "收付方向", "期次日"), listed(MONTHS, [["支"] * 5])),
    "months": (("本方账号", "本方户名", "收入金额", "支出金额", "余额", "统计日期"), monthly(MONTHS)),
    "months under a plain name": (("本方账号", "本方户名", "收入金额", "支出金额", "余额", "所属日"), monthly(MONTHS)),
    **{f"approvals {name}": (("单号", *PARTIES, "用途", name, "审批状态"), [
        [f"SYN-N{n}", "SYN-A", f"SYN-{n}", "合成甲", f"合成{n}", "1000.00", "合成货款", stamp, state]
        for n, (stamp, state) in enumerate(zip(STAMPS, ("已通过", "已驳回", "待审批", "已通过", "已撤销")))])
       for name in ("审批时间", "提交时间", "制单时间", "下单时间", "开票时间", "签约时点", "业务时点")},
    "months at their close": (("本方账号", "本方户名", "收入金额", "支出金额", "余额", "时点"), monthly([f"{day} 23:59:59" for day in MONTHS])),
}


@pytest.mark.parametrize("headers,rows", LISTS.values(), ids=LISTS)
def test_a_list_in_the_order_of_its_dates_is_no_ledger(headers, rows):
    assert not plan(headers, rows)["rows"]


@pytest.mark.parametrize("names,columns", [
    # A blank cell of the true time, or a heading that says something else, never lends the time to another date.
    (("业务时点", "约定还款日"), ([*STAMPS[:2], "", *STAMPS[3:]], MONTHS)), (("交易创建时间", "清算日期"), (STAMPS, DAYS)),
    (("业务时点", "清算日"), ([*STAMPS[:2], "", *STAMPS[3:]], DAYS)), (("业务日",), (DAYS,)),
    (("业务日", "业务时刻", "制单创建时间"), (DAYS, CLOCKS, STAMPS)), (("业务日", "办理时长"), (DAYS, ["00:05:00", "00:06:10", "00:07:20", "00:05:30", "00:09:00"])),
    (("业务日", "经办"), (DAYS, BARE))])
def test_bare_dates_alone_are_left_to_the_questions(names, columns):
    assert not plan((*names, *HEAD[1:]), ledger(columns))["rows"]


@pytest.mark.parametrize("name", ["柜员", "网点", "地区", "经办", "办理时长"])
def test_six_digits_are_a_clock_only_under_a_heading_that_speaks_of_one(name):
    assert times(plan(("交易日期", name, *HEAD[1:]), ledger((DAYS, BARE)))) == [f"{day} 00:00:00" for day in DAYS]


@pytest.mark.parametrize("name,cells", [("业务时刻", [*CLOCKS[:2], "", *CLOCKS[3:]]), ("业务时点", [*STAMPS[:2], "", *STAMPS[3:]])])
def test_a_blank_clock_takes_no_other_row_its_time(name, cells):
    result = plan(("交易日期", name, *HEAD[1:]), ledger((DAYS, cells)))
    assert times(result) == [*STAMPS[:2], f"{DAYS[2]} 00:00:00", *STAMPS[3:]]
