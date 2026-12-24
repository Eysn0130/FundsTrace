"""A remark changes no amount of its table; a line above the table that can state a unit withholds it.

The user's ruling of 2026-12-24: remarks are written by those who pay, the
amount is the unit.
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
                                  "本笔分期", "本行分行转入", "单位分红",
                                  "本笔按分期还款", "本行按分行汇总", "单位按分红发放"])
def test_remark_naming_a_row_or_an_organisation_keeps_the_amounts(note):
    assert read(note) == (["1.03", "2.05"], ["transaction_valid", "transaction_valid"])


@pytest.mark.parametrize("note", ["单位万元", "本表金额为美元", "计量单位千元", "面额", "本表以分计", "单位分", "单位(分)", "以分为单位",
                                  "本表金额为分", "本表金额均为分", "本表数字均为分", "本表金额已乘100"])
def test_remark_that_speaks_of_a_unit_keeps_the_amounts_too(note):
    assert read(note) == (["1.03", "2.05"], ["transaction_valid", "transaction_valid"])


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


# Review of 71980ceb: which rows are transactions, and what the table says of itself.
TABLE_NOTES = ["本表金额单位为万元", "金额单位：万元", "本表金额以万元列示"]


def table(*rows):
    """Three plain postings and the given rows below them."""
    plain = [f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,出,{amount},CNY," for day, amount in ((1, "30.00"), (2, "50.00"), (3, "10.00"))]
    return "\n".join((HEADER, *plain, *rows, "")).encode()


def amounts(raw, suffix=".csv"):
    return [str(row["amount"]) for row in table_import.parse(
        raw, suffix=suffix, profile=table_import.VOUCHER_REFERENCE_PROFILE)["rows"]]


@pytest.mark.parametrize("note", TABLE_NOTES)
@pytest.mark.parametrize("time", ["", "07/02/2026 10:02:00", "2026-07-04 10:00:00", "未知"])
@pytest.mark.parametrize("money", ["", "CNY20.00", "RMB 20", "20.00-", "未知"])
def test_a_badly_written_posting_scales_no_other(note, time, money):
    assert amounts(table(f"{time},SYN-BOOK,SYN-PEER,出,{money},CNY,{note}"))[:3] == ["30.00", "50.00", "10.00"]


@pytest.mark.parametrize("line", [
    "合计,,,,110.00,,金额单位：万元", ",合计,,,110.00,,金额单位：万元", "2026-08-01,打印日期,,,,,单位：万元", "2026-08-01,,制表：甲,,,,金额单位：万元",
    "2026-08-01,制表：甲,,,,,金额单位：万元", "共计笔数,,,,4,,单位：万元", ",共计笔数,,,4,,单位：万元",
    "2026-08-01 12:00:00,打印时间,,,,,本表金额以万元列示", "2026-08-01,本页合计,,出,90.00,CNY,单位：万元", "注,,,,,,单位：万元"])
def test_a_total_or_closing_line_still_states_the_unit(line):
    assert not {"30.00", "50.00", "10.00"} & set(amounts(table(line)))


def workbook(*sheets):
    import io
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets:
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("note", ["本文件金额单位为万元", "本工作簿金额单位为万元", "货款，本文件单位：万元", "另表金额以分计", "第二页金额以万元列示"])
@pytest.mark.parametrize("place", ["remark", "closing line", "cover"])
def test_a_remark_in_one_sheet_holds_no_other(note, place):
    first = [HEADER.split(","), *(line.format(note=note if place == "remark" else "").split(",") for line in ROWS)]
    if place == "closing line":
        first.append(["合计", "", "", "", "", "", note])
    if place == "cover":
        first.insert(0, [note])
    second = [HEADER.split(","), *(line.format(note="").split(",") for line in ROWS)]
    raw = workbook(("第一页", first), ("第二页", second))
    if place == "remark":
        assert amounts(raw, ".xlsx") == ["1.03", "2.05"] * 2
        return
    try:
        assert len(amounts(raw, ".xlsx")) < 4
    except table_import.TableImportError as refused:
        assert "声明跨表" in str(refused) or "指向另一表" in str(refused)
