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
    (("业务时点",), (STAMPS,)), (("本次日期时间",), ([stamp.replace("-", "").replace(":", "") for stamp in STAMPS],)),
    (("业务日", "业务时刻"), (DAYS, CLOCKS)), (("业务日", "业务时刻"), (DAYS, BARE)),
    # A known heading of the date: the clock beside it, or the same day with its clock, is never left out.
    (("交易日期", "业务时刻"), (DAYS, CLOCKS)), (("交易日期", "业务时刻"), (DAYS, BARE)), (("交易日期", "业务时点"), (DAYS, STAMPS)),
    (("业务日", "交易时间"), (DAYS, CLOCKS)),
    (("业务时点", "打印时间"), (STAMPS, ["2026-02-01 08:00:00"] * 5))])
def test_the_time_is_the_one_column_that_writes_it(names, columns):
    result = plan((*names, *HEAD[1:]), ledger(columns))
    assert times(result) == STAMPS


@pytest.mark.parametrize("names,columns", [
    # Two columns of times, one that stands still, and rows in no order: nothing says which or whether.
    (("业务时点", "系统时点"), (STAMPS, STAMPS[::-1])), (("业务时点",), (["2026-02-01 08:00:00"] * 5,)),
    (("业务时点",), ([STAMPS[n] for n in (2, 0, 4, 1, 3)],)), (("打印时间",), (STAMPS,)), (("开户日期",), (DAYS,)),
    (("业务时点",), ([*STAMPS[:4], "另见附件"],))])
def test_a_table_whose_time_is_not_told_books_nothing(names, columns):
    assert not plan((*names, *HEAD[1:]), ledger(columns))["rows"]


@pytest.mark.parametrize("name,cells", [
    ("系统时点", ["2026-01-09 10:00:00"] * 5), ("内部标识", ["000101", "000102", "000103", "000104", "000105"]),
    ("内部标识", ["110105"] * 5), ("柜员代码", BARE), ("起息时刻", CLOCKS)])
def test_a_known_date_keeps_its_day_beside_a_column_that_is_no_clock_of_it(name, cells):
    result = plan(("交易日期", name, *HEAD[1:]), ledger((DAYS, cells)))
    assert times(result) == [f"{day} 00:00:00" for day in DAYS]


def test_a_known_time_is_never_moved_by_another_column():
    result = plan((*HEAD[:1], "业务时点", *HEAD[1:]), ledger((STAMPS, [stamp.replace("2026-01", "2026-02") for stamp in STAMPS])))
    assert times(result) == STAMPS


def test_two_rows_prove_no_column():
    assert not plan(("业务时点", *HEAD[1:]), ledger((STAMPS,), count=2))["rows"]


def test_the_rows_of_two_accounts_each_run_their_own_way():
    rows = ledger((STAMPS,))
    other = [[*row[:1], "SYN-SECOND", *row[2:]] for row in rows]
    assert times(plan(("业务时点", *HEAD[1:]), [*rows, *other])) == STAMPS * 2


def test_an_earlier_reading_is_replayed_without_it():
    rows = ledger((DAYS, CLOCKS))
    assert times(plan(("交易日期", "业务时刻", *HEAD[1:]), rows, 11)) == [f"{day} 00:00:00" for day in DAYS]
