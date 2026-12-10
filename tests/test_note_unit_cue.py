"""A remark withholds a table's amounts only when it can state their unit.

Counterexample kept: a remark such as 单位万元 or 本表金额为美元 can change
every amount of the region, so the region stays unresolved. A remark that
only names this row, record or table, or uses 单位 for an organisation
(单位往来款, 本笔货款, 本行转入), says nothing about a unit and no longer
withholds the whole region, including rows without a remark.
"""
import pytest

from app import table_import

HEADER = "交易时间,本方账号,对方账号,收付标志,交易金额,交易币种,备注"
ROWS = ("2026-07-03 16:18:19,SYN-BOOK,SYN-PEER,入,1.03,CNY,{note}",
        "2026-07-04 09:00:00,SYN-BOOK,SYN-PEER,出,2.05,CNY,")


def read(note):
    raw = "\n".join((HEADER, *(row.format(note=note) for row in ROWS), "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE)
    postings = [record for record in plan["records"] if record["source_row"] in (2, 3)]
    return [str(row["amount"]) for row in plan["rows"]], [record["reason_code"] for record in postings]


@pytest.mark.parametrize("note", ["单位往来款", "本笔货款", "本行转入", "本表共一页", "开户行代发工资",
                                  "本笔分期", "本行分行转入"])
def test_remark_naming_a_row_or_an_organisation_keeps_the_amounts(note):
    assert read(note) == (["1.03", "2.05"], ["transaction_valid", "transaction_valid"])


@pytest.mark.parametrize("note", ["单位分红", "本笔按分期还款", "本行按分行汇总", "单位按分红发放"])
def test_remark_with_a_minor_unit_after_an_assigning_word_is_held_by_the_conservative_ruling(note):
    """单位 or 按 right before 分 is how 分 is assigned (单位分, 按分计). Under unit-statement-reading-v1's
    conservative ruling (advisor, 2026-12-10) such a remark keeps the region; the former reading kept the rows."""
    amounts, reasons = read(note)
    assert amounts == [] and set(reasons) == {"unknown_unit"}


@pytest.mark.parametrize("note", ["单位万元", "本表金额为美元", "计量单位千元", "面额",
                                  # 1.50 yuan recorded as 150 fen would be booked as 150.00.
                                  "本表以分计", "单位分", "单位(分)", "以分为单位",
                                  "本表金额为分", "本表金额均为分", "本表数字均为分", "本表金额已乘100"])
def test_remark_that_can_state_a_unit_still_withholds_the_region(note):
    amounts, reasons = read(note)
    assert amounts == [] and set(reasons) == {"unknown_unit"}


@pytest.mark.parametrize("cover", ["本表以分计", "本表金额以分计", "单位万元", "金额单位(万元)",
                                   "本表金额为分", "本表数字均为分", "本表金额已乘100", "金额放大100倍"])
def test_cover_line_stating_a_scale_withholds_the_rows(cover):
    raw = "\n".join((cover, HEADER, *(row.format(note="") for row in ROWS), "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE)
    postings = [record for record in plan["records"] if record["source_row"] in (3, 4)]
    assert plan["rows"] == [] and {record["reason_code"] for record in postings} == {"unknown_unit"}


@pytest.mark.parametrize("cover", ["单位:元", "单位：元", "金额单位：元", "金额单位(元)", "单位元", "(单位:元)", "单位：人民币元"])
def test_cover_line_naming_the_base_unit_keeps_the_amounts(cover):
    raw = "\n".join((cover, HEADER, *(row.format(note="") for row in ROWS), "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE)
    assert [str(row["amount"]) for row in plan["rows"]] == ["1.03", "2.05"]
