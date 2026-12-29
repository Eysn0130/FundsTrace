"""冲正标志 written as 1 beside 0: the mark says nothing of which of the two rows it stands on (ruling of 2026-12-29).

A marked row with one proven partner leaves the count with it; any other marked row counts and is asked about."""
import csv
import io

import pytest

from app import table_import

OWN, SHOP, OTHER = "6200990000000000001", "6200880000000000011", "6200880000000000022"
HEAD = ["交易日期", "交易时间", "本方账号", "对方账号", "对方户名", "借贷标志", "交易金额", "交易流水号", "冲正标志"]


def row(minute, way, amount, mark, party=SHOP, name="虚构乙", day=1, number=None):
    return [f"2026-05-0{day}", f"09:{minute:02d}:07", OWN, party, name, way, amount, number or f"SYN{day}{minute:04d}", mark]


def read(lines, head=HEAD, opening=None):
    lines = [list(line) for line in lines]
    if opening is not None:
        head, stands = [*head, "账户余额"], opening
        for line in lines:
            amount = float(line[6])
            stands += amount if line[5] == "贷" else -amount
            line.append(f"{stands:.2f}")
    out = io.StringIO()
    csv.writer(out).writerows([head, *lines])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    asked = [record["row_index"] if "row_index" in record else at for at, record in enumerate(plan["records"])
             if "没有说明本行是冲正还是被冲正" in str(record["details"])]
    return len(plan["rows"]), sum(record["reason_code"] == "reversal_pair" for record in plan["records"]), len(asked)


FIRST, LAST = row(1, "贷", "50.00", "0"), row(9, "借", "3.00", "0")


@pytest.mark.parametrize("opening", [None, 1000])
@pytest.mark.parametrize("yes", ["1", "01", "1.0", "true", "√"])
@pytest.mark.parametrize("on", ["reversal", "payment", "both"])
@pytest.mark.parametrize("back", [("借", "-20.00"), ("贷", "20.00")])
def test_a_marked_row_and_its_only_partner_leave_the_count(back, on, yes, opening):
    paid = row(2, "借", "20.00", yes if on != "reversal" else "0")
    undone = row(3, *back, yes if on != "payment" else "0")
    assert read([FIRST, paid, undone, LAST], opening=opening) == (2, 2, 0)


@pytest.mark.parametrize("opening", [None, 1000])
@pytest.mark.parametrize("lines, counted", [
    ([row(2, "借", "20.00", "1")], 1),                                                                     # no partner
    ([row(2, "借", "20.00", "0"), row(3, "贷", "20.00", "1", OTHER, "虚构丙")], 2),                          # another party
    ([row(2, "借", "20.00", "0"), row(3, "贷", "20.01", "1")], 2),                                         # another amount
    ([row(2, "借", "20.00", "0"), row(3, "借", "20.00", "1")], 2),                                         # the same way
    ([row(2, "借", "20.00", "0"), row(3, "借", "20.00", "0"), row(4, "贷", "20.00", "1")], 3),              # two may be the one
    ([row(2, "借", "20.00", "0"), row(3, "贷", "20.00", "1", day=6)], 2),                                   # days apart
    ([row(2, "借", "20.00", "0", "", ""), row(3, "贷", "20.00", "1", "", "")], 2),                           # nobody is named
])
def test_a_marked_row_without_a_proven_partner_counts_and_is_asked_about(lines, counted, opening):
    assert read([FIRST, *lines], opening=opening) == (counted + 1, 0, 1)


def test_one_number_ties_the_two_where_nobody_is_named():
    lines = [row(2, "借", "20.00", "0", "", "", number="SYN20260501777"), row(3, "贷", "20.00", "1", "", "", number="SYN20260501777")]
    assert read([FIRST, *lines, LAST]) == (2, 2, 0)


@pytest.mark.parametrize("opening", [None, 1000])
def test_where_every_row_writes_it_no_pair_leaves_the_count(opening):
    lines = [row(1, "贷", "50.00", "1"), row(2, "借", "20.00", "1"), row(3, "贷", "20.00", "1"), row(9, "借", "3.00", "1")]
    assert read(lines, opening=opening) == (4, 0, 4)


@pytest.mark.parametrize("no", ["0", "", "否", "N", "正常", "-"])
def test_no_mark_changes_nothing(no):
    assert read([FIRST, row(2, "借", "20.00", no), row(3, "贷", "20.00", no), LAST], opening=1000) == (4, 0, 0)


@pytest.mark.parametrize("heading", ["现转标志", "备注", "成功标志"])
def test_a_one_under_another_heading_is_no_reversal(heading):
    assert read([FIRST, row(2, "借", "20.00", "0"), row(3, "贷", "20.00", "1"), LAST], [*HEAD[:-1], heading], 1000)[1:] == (0, 0)


def test_a_table_of_two_amount_columns():
    head = ["交易日期", "交易时间", "本方账号", "对方账号", "支出金额", "收入金额", "冲正标志"]
    lines = [["2026-05-01", f"09:0{n}:07", OWN, SHOP, out, into, mark] for n, (out, into, mark) in enumerate(
        [("", "50.00", "0"), ("20.00", "", "0"), ("", "20.00", "1"), ("7.00", "", "0"), ("-7.00", "", "1"), ("3.00", "", "0")])]
    assert read(lines, head) == (2, 4, 0)
