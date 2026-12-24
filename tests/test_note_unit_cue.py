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
    """The user's ruling of 2026-12-24: a remark holds no other row; a broken posting waits alone."""
    read = amounts(table(f"{time},SYN-BOOK,SYN-PEER,出,{money},CNY,{note}"))
    assert read[:3] == ["30.00", "50.00", "10.00"]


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


# Review of 672b5bb1: a row is read from the shape of its cells, not from the words in them.
WITH_BALANCE = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,交易余额,交易币种,交易流水号,摘要,备注"


def ledger(*rows):
    plain = [f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{amount},,CNY,SYN-N{day},," for day, amount in
             ((1, "30.00"), (2, "50.00"), (3, "10.00"))]
    return "\n".join((WITH_BALANCE, *plain, *rows, "")).encode()


@pytest.mark.parametrize("summary,note", [
    ("取现", "经办：甲，金额单位：万元"), ("取现", "审核：本表金额以万元列示"), ("取现", "合计3万元，金额单位：万元"), ("合计12月工资", "本表金额以万元列示"),
    ("经办:甲", "本表金额以万元列示"), ("打印费", "本表金额单位为万元"), ("手续费", "单位：万元")])
@pytest.mark.parametrize("time", ["2026-07-04 10:00:00", "07/04/2026 10:00:00", ""])
def test_a_posting_without_a_counterparty_is_a_posting_whatever_its_words(summary, note, time):
    assert amounts(ledger(f"{time},SYN-BOOK,,,出,20.00,70.00,CNY,,{summary},{note}"))[:3] == ["30.00", "50.00", "10.00"]


@pytest.mark.parametrize("summary", ["收款合计", "付款合计", "累计", "小计"])
@pytest.mark.parametrize("note", TABLE_NOTES)
def test_a_total_that_may_be_a_payment_never_scales_the_table(summary, note):
    read = amounts(ledger(f"2026-07-04 10:00:00,SYN-BOOK,,,出,20.00,70.00,CNY,,{summary},{note}"))
    assert set(read) <= {"30.00", "50.00", "10.00", "20.00"}


@pytest.mark.parametrize("line", [
    "导出时间,2026-08-01 12:00:00,,,,,,,,", "查询日期,2026-08-01,,,,,,,,", "户名,甲,,,,,,,,", "账号,6217000000000001001,,,,,,,,", "币种,人民币,,,,,,,,",
    "说明,合成文字,,,,,,,,", "填表人,甲,,,,,,,,", "制表人,甲,制表日期,2026-08-01,,,,,,", "第1页,共1页,,,,,,,,", "期末余额,6217000000000001001,,,,,70.00,,,",
    "合计,,4,,,90.00,,,,", "合计,,4笔,,,90.00,,,,", "合计,,共4笔,,,90.00,,,,", "合计,,/,,,90.00,,,--,", ",,收入合计,,,90.00,,,,", ",,,本月合计,,90.00,,,,",
    "收入总额,,,,收,90.00,,,,", "总收入,,,,收,90.00,,,,", "2026-08-01,,合计,,,90.00,,,,"])
@pytest.mark.parametrize("note", ["金额单位：万元", "本表金额以万元列示"])
def test_a_label_beside_its_content_and_a_total_state_the_unit(line, note):
    assert not {"30.00", "50.00", "10.00"} & set(amounts(ledger(f"{line},{note}")))


@pytest.mark.parametrize("time", ["2026-07-04 10:00:00", "07/04/2026 10:00:00"])
def test_a_posting_without_a_flag_column_scales_no_other(time):
    header, row = "交易时间,本方账号,对方账号,收入金额,支出金额,备注", "{time},SYN-BOOK,,,20.00,{note}"
    plain = [row.format(time=f"2026-07-0{day} 10:00:00", note="").replace("20.00", amount) for day, amount in ((1, "30.00"), (2, "50.00"))]
    raw = "\n".join((header, *plain, row.format(time=time, note="本表金额以万元列示"), "")).encode()
    assert amounts(raw)[:2] == amounts("\n".join((header, *plain, "")).encode())


# Review of 0a14b355: signed amounts under an own account named above the table; NULL and labelled words are no numbers.
@pytest.mark.parametrize("header,row", [
    ("交易时间,交易金额,余额,对方账号,对方户名,摘要,备注", "{time},{amount},70.00,,,取现,{note}"),
    ("交易时间,交易金额,余额,对方账号,对方户名,交易流水号,摘要,备注", "{time},{amount},70.00,,,,取现,{note}"),
    ("交易时间,交易金额,交易币种,对方账号,对方户名,摘要,备注", "{time},{amount},CNY,,,取现,{note}"),
    ("交易时间,收付标志,交易金额,对方账号,备注", "{time},,{amount},,{note}"),
    ("交易时间,本方账号,交易金额,余额,对方账号,备注", "{time},0018,{amount},70.00,,{note}"),
    ("交易时间,本方账号,交易金额,余额,对方账号,备注", "{time},{own},{amount},70.00,,{note}")])
@pytest.mark.parametrize("time", ["2026-07-0{} 10:00:00", "2026-07-0{}", "07/1{}/2026"])
@pytest.mark.parametrize("note", TABLE_NOTES)
def test_a_posting_of_a_plain_personal_statement_holds_nothing_by_its_remark(header, row, time, note):
    def read(last):
        rows = [row.format(time=time.format(day), amount=amount, note=last if day == 3 else "",
                           own="" if day == 3 else "6217000000000001001")
                for day, amount in ((1, "-30.00"), (2, "-50.00"), (3, "-10.00"))]
        raw = "\n".join(("账号：6217000000000001001", header, *rows, "")).encode()
        plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                  _structure_reading=True, _amount_sign=True)
        return [str(row["amount"]) for row in plan["rows"]]
    assert len(read("")) >= 2 and read(note) == read("")


@pytest.mark.parametrize("line", [
    *(f"合计,{blank},{blank},{blank},{blank},110.00,{blank},{blank},{blank},{blank}" for blank in ("NULL", "null", "N/A", "***")),
    "打印日期2026-08-01,柜员号0001,网点号0102,,,,,,,", "2026-08-01,柜员0001,网点0102,,,,,,,", "2026-08-01,柜员0001,,,,,,,验证码AB12CD,",
    "回单编号20260801,验证码AB12,0102网点,,,,,,,"])
@pytest.mark.parametrize("note", ["金额单位：万元", "本表金额以万元列示"])
def test_filled_blanks_and_labelled_codes_make_no_posting(line, note):
    assert not {"30.00", "50.00", "10.00"} & set(amounts(ledger(f"{line},{note}")))


def test_a_total_that_may_be_a_payment_holds_nothing_where_the_heading_states_the_unit():
    raw = ledger("2026-07-04 10:00:00,SYN-BOOK,,,出,20.00,70.00,CNY,,收款合计,金额单位：万元").replace("交易金额".encode(), "交易金额(元)".encode(), 1)
    assert amounts(raw)[:3] == ["30.00", "50.00", "10.00"]


# Review of 47856e62: a broken posting scales nothing, and by the ruling of 2026-12-24 holds nothing either.
@pytest.mark.parametrize("time,amount", [("", "-10.00"), ("同上", "-10.00"), ("2026-07-03 10:00:00", ""), ("2026-07-03", "未知"), ("", "")])
@pytest.mark.parametrize("note", TABLE_NOTES)
def test_a_broken_line_of_a_personal_statement_never_scales_the_others(time, amount, note):
    raw = "\n".join(("账号：6217000000000001001", "交易时间,交易金额,余额,对方账号,对方户名,摘要,备注", "2026-07-01 10:00:00,-30.00,170.00,,,取现,",
                     "2026-07-02 10:00:00,-50.00,120.00,,,取现,", f"{time},{amount},110.00,,,取现,{note}", "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE, _structure_reading=True, _amount_sign=True)
    assert [str(row["amount"]) for row in plan["rows"]][:2] == ["30.00", "50.00"]
    assert not any(record["reason_code"] == "unknown_unit" for record in plan["records"])


@pytest.mark.parametrize("line", ["2026-08-01 12:00:00,,,,,共4笔,,,,", "2026-08-01,,,,,共4笔,,CNY,,", "2026-08-01,,,,,4,,NULL,,", "2026-08-01,,,,,4,,,,"])
@pytest.mark.parametrize("note", TABLE_NOTES)
def test_a_count_beside_a_date_is_no_posting(line, note):
    assert not {"30.00", "50.00", "10.00"} & set(amounts(ledger(f"{line},{note}")))


@pytest.mark.parametrize("unit,booked", [("余额单位", False), ("金额单位", True)])
def test_only_a_unit_written_for_the_amounts_themselves_settles_an_unclear_line(unit, booked):
    header = WITH_BALANCE.replace("交易币种", unit)
    plain = [f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{amount},70.00,元,SYN-N{day},," for day, amount in ((1, "30.00"), (2, "50.00"))]
    raw = "\n".join((header, *plain, "2026-08-01,,收入合计,,,80.00,,,,,金额单位：万元", "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE, _structure_reading=True)
    assert [str(row["amount"]) for row in plan["rows"]] == (["30.00", "50.00"] if booked else [])


@pytest.mark.parametrize("place", [0, 5])
def test_a_line_of_its_own_speaks_for_the_table(place):
    line = ",".join("本表金额以万元列示" if index == place else "" for index in range(11))
    assert amounts(ledger(line)) in (["300000.00", "500000.00", "100000.00"], [])


REMARK = "," * 10 + "本表金额以万元列示"
PLAIN = ["30.00", "50.00", "10.00"]


@pytest.mark.parametrize("above", [
    (), ("," * 10 + "合同第三期款项",), (REMARK, REMARK), (",,,合成乙有限,,,,,,,",), ("," * 10,), ("第1页 共2页" + "," * 10,),
    ("打印日期：2026-07-31" + "," * 10,), (",,本页合计,,,80.00,,,,,",), (WITH_BALANCE,)])
def test_a_remark_on_a_line_of_its_own_scales_nothing(above):
    """Both reviews of PR 513, and main: a remark wrapped onto a line of its own multiplied every amount by ten
    thousand, also in two lines and more, over a page, a total or the heading printed again."""
    header, first, second, third, *rest = ledger().decode().splitlines()
    for rows in ((first, second, *above, REMARK, third), (first, second, third, *above, REMARK), (*above, REMARK, first, second, third)):
        assert amounts("\n".join((header, *rows, *rest, "")).encode()) == PLAIN


def test_a_remark_in_the_first_column_scales_nothing_on_a_line_of_its_own():
    def turned(line):
        *cells, note = line.split(",")
        return ",".join((note, *cells))
    header, first, second, third, *rest = map(turned, ledger().decode().splitlines())
    lone = turned(REMARK)
    for rows in ((first, second, third, lone), (first, lone, second, third), (first, turned("," * 10 + "合同第三期款项"), lone, second, third),
                 (first, "," * 10, lone, second, third)):
        assert amounts("\n".join((header, *rows, *rest, "")).encode()) == PLAIN


@pytest.mark.parametrize("words", ["单位：万元", "金额单位：万元", "本表金额单位为万元", "本表金额以万元列示"])
def test_a_unit_below_the_table_outside_its_remarks_is_asked_wherever_it_stands(words):
    """Second review of PR 513: written under 收付标志 or another bank column, the unit was passed over and ten
    thousand yuan booked as one."""
    header, *rows = ledger().decode().splitlines()
    for column in range(1, 9):
        for time in ("", "2026-08-01", "2026-07-01至2026-07-31"):
            line = ",".join(words if index == column else time if not index else "" for index in range(11))
            assert not set(PLAIN) & set(amounts("\n".join((header, *rows, line, "")).encode())), (column, time)


@pytest.mark.parametrize("line", ["注：单位万元", "注:本表金额单位为万元", "说明：金额以万元列示"])
def test_a_footnote_mark_before_a_unit_hides_none_of_it(line):
    header, *rows = ledger().decode().splitlines()
    for lines in ((line, header, *rows), (header, *rows, line)):
        assert not {"30.00", "50.00", "10.00"} & set(amounts("\n".join((*lines, "")).encode()))


# Review of eb79e5ba: a formula is read by the result the workbook stored.
@pytest.mark.parametrize("note", TABLE_NOTES)
def test_an_amount_written_as_a_formula_is_an_amount(note):
    from test_formula_results import _workbook

    def read(last):
        rows = [["账号：6217000000000001001"], ["交易时间", "交易金额", "余额", "对方账号", "对方户名", "摘要", "备注"],
                ["2026-07-01 10:00:00", -30.5, 170, "", "", "取现", ""], ["2026-07-02 10:00:00", -50.5, 119.5, "", "", "取现", ""],
                ["2026-07-03 10:00:00", "=0-10.5", "=C4-10.5", "", "", "取现", last]]
        plan = table_import.parse(_workbook(rows, {"B5": ("", "-10.5"), "C5": ("", "109")}), suffix=".xlsx",
                                  profile=table_import.VOUCHER_REFERENCE_PROFILE, _structure_reading=True, _amount_sign=True)
        return [str(row["amount"]) for row in plan["rows"]]
    assert len(read("")) == 3 and read(note) == read("")


# The follow-up of 70d8aa79: whole amounts need no decimals beside a clock or a sign, and a label is no posting.
@pytest.mark.parametrize("time,amount", [("2026-07-0{} 09:00:00", "-{}0"), ("2026-07-0{}", "-{}0"), ("2026-07-0{} 09:00", "{}0")])
@pytest.mark.parametrize("note", TABLE_NOTES)
def test_a_whole_amount_beside_a_clock_or_a_sign_is_a_posting(time, amount, note):
    def read(last):
        rows = [f"{time.format(day)},{amount.format(day)},,,取现,{last if day == 3 else ''}" for day in (1, 2, 3)]
        raw = "\n".join(("账号：6217000000000001001", "交易时间,交易金额,对方账号,对方户名,摘要,备注", *rows, "")).encode()
        plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                  _structure_reading=True, _amount_sign=True)
        return [str(row["amount"]) for row in plan["rows"]]
    assert len(read("")) == (3 if "-" in amount else 0) and read(note) == read("")


@pytest.mark.parametrize("line", [
    "过次页,,,,,90.00,70.00,,,", "承前页,SYN-BOOK,,,,90.00,70.00,,,", "本期发生额,SYN-BOOK,,,收,90.00,,,,", "期末余额,SYN-BOOK,,,,,70.00,,,",
    "第1页,,,,,,,,1/3,", "打印日期,,,,,,,,T0012,", ",SYN-BOOK,,,贷,90.00,,,,贷方总额", ",,,,,90.00,70.00,,,过次页"])
@pytest.mark.parametrize("note", ["金额单位：万元", "本表金额以万元列示"])
def test_a_label_where_the_time_belongs_is_no_posting(line, note):
    assert not {"30.00", "50.00", "10.00"} & set(amounts(ledger(f"{line},{note}")))


# The coordinator's ruling of 2026-12-24: (人民币) and (CNY) name the currency; yuan unless a unit is written elsewhere.
@pytest.mark.parametrize("word", ["(人民币)", "（人民币）", "(CNY)", "(RMB)", "/人民币"])
@pytest.mark.parametrize("above,column,booked", [
    ("", "", ["30.00", "50.00"]), ("本表金额以万元列示", "", ["300000.00", "500000.00"]), ("金额单位：元", "", ["30.00", "50.00"]),
    ("", "万元", ["300000.00", "500000.00"]), ("", "元", ["30.00", "50.00"])])
def test_a_currency_in_the_heading_is_no_unit(word, above, column, booked):
    header = WITH_BALANCE.replace("交易金额", "交易金额" + word).replace("交易余额", "交易余额" + word)
    if column:
        header = header.replace("交易币种", "金额单位")
    plain = [f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{amount},,{column},SYN-N{day},," for day, amount in ((1, "30.00"), (2, "50.00"))]
    plan = table_import.parse("\n".join((*([above] if above else ()), header, *plain, "")).encode(), suffix=".csv",
                              profile=table_import.VOUCHER_REFERENCE_PROFILE, _structure_reading=True)
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == [(amount, "CNY") for amount in booked]


@pytest.mark.parametrize("above", ["本表金额以万元列示", "本表金额以分列示"])
def test_a_unit_in_the_heading_still_contradicts_another(above):
    header = WITH_BALANCE.replace("交易金额", "交易金额(人民币元)")
    raw = "\n".join((above, header, "2026-07-01 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,30.00,,CNY,SYN-N1,,", "")).encode()
    assert amounts(raw) == []


# Review of c1b95f22: a label anywhere in a line that lacks a time or an amount makes it a footer's.
@pytest.mark.parametrize("line", [
    "打印时间,2026-08-01 10:00:00,T0012,,,,,,", "打印时间：,2026-08-01 10:00:00,,,,,,,T0012", "打印日期,2026-08-01,,,,,,,DY20260801001",
    "期末余额,2026-08-31 23:59:59,SYN-BOOK1,,,,,920.00,", "操作人,2026-08-31 23:59:59,,SYN-PEER,,收,,,", "柜员号,2026-08-31 23:59:59,0012,,,,,,T0012"])
@pytest.mark.parametrize("note", ["金额单位：万元", "本表金额以万元列示"])
def test_a_footer_labelled_in_the_serial_column_is_no_posting(line, note):
    header = "序号,交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,账户余额,交易流水号,备注"
    plain = [f"{day},2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{day}.00,,SYN-N{day}," for day in range(1, 6)]
    raw = "\n".join((header, *plain, f"{line},{note}", "")).encode()
    assert amounts(raw) == []
    # A posting that lacks its amount holds nothing, whatever its summary or party is called.
    broken = f"6,2026-07-06 10:00:00,SYN-BOOK,SYN-PEER,合成单位,出,,,SYN-N6,{note}"
    assert len(amounts("\n".join((header, *plain, broken, "")).encode())) == 5


@pytest.mark.parametrize("word", ["(人民币)", "(CNY)", "/人民币"])
@pytest.mark.parametrize("cells,booked", [
    (("万元", "", ""), ["10000.00"]), (("", "", "万元"), ["30000.00"]),
    (("万元", "元", ""), ["10000.00", "2.00"]), (("万元", "千元", ""), ["10000.00", "2000.00"]), (("", "", ""), ["1.00", "2.00", "3.00"]), (("元", "", ""), ["1.00", "2.00", "3.00"]),
    (("万元",) * 3, ["10000.00", "20000.00", "30000.00"])])
def test_a_blank_unit_beside_another_unit_waits(word, cells, booked):
    header = WITH_BALANCE.replace("交易金额", "交易金额" + word).replace("交易币种", "金额单位")
    rows = [f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{day}.00,,{unit},SYN-N{day},," for day, unit in enumerate(cells, 1)]
    assert amounts("\n".join((header, *rows, "")).encode()) == booked


def test_the_pages_of_one_table_share_what_its_unit_column_writes():
    header = WITH_BALANCE.replace("交易金额", "交易金额(人民币)").replace("交易币种", "金额单位")
    row = lambda day, unit: f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{day}.00,,{unit},SYN-N{day},,"
    assert amounts("\n".join((header, row(1, "万元"), row(2, ""), header, row(3, ""), "")).encode()) == ["10000.00"]
    assert amounts("\n".join((header, row(1, "万元"), row(2, ""), header, row(3, "元"), row(4, ""), "")).encode()) == ["10000.00", "3.00"]


# Second review of the follow-up batch (27e663ba): a footer is told by what it lacks, not by a list of labels.
@pytest.mark.parametrize("line", [
    "制表人：合成甲,2026-08-01 10:00:00,T0012,,,,,,", "第1页,2026-08-01 10:00:00,T0012,,,,,,", "操作员：合成,2026-08-01 10:00:00,T0012,,,,,,",
    "打印：,2026-08-01 10:00:00,T0012,,,,,,", "打印时间(北京),2026-08-01 10:00:00,,,,,,,T0012", "期末,2026-08-31 23:59:59,SYN-BOOK1,,,,,920.00,"])
def test_a_footer_with_no_side_and_no_other_party_is_no_posting(line):
    header = "序号,交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,账户余额,交易流水号,备注"
    plain = [f"{day},2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{day}.00,,SYN-N{day}," for day in range(1, 4)]
    assert amounts("\n".join((header, *plain, f"{line},金额单位：万元", "")).encode()) == []


@pytest.mark.parametrize("kind", ["个人", "法人", "自然人", "事业单位", "金融机构", "营业网点"])
@pytest.mark.parametrize("note", ["单位代发工资3000元", "本行转入500元", "单位往来款2万元"])
def test_a_party_kind_beside_a_broken_posting_holds_nothing(kind, note):
    header = "交易时间,本方账号,对方账号,对方户名,对方类型,收付标志,交易金额,交易流水号,备注"
    row = lambda day, amount, text="": f"2026-07-0{day} 10:00:00,SYN-BOOK1,SYN-PEER1,合成乙,{kind},出,{amount},SYN-N{day},{text}"
    assert amounts("\n".join((header, row(1, "30.00"), row(2, "50.00"), row(3, "", note), "")).encode()) == ["30.00", "50.00"]


@pytest.mark.parametrize("word", ["", "(人民币)", "(CNY)"])
@pytest.mark.parametrize("last", ["", ",,,,,,,制表人：合成,,,", ",,,,,,,共1页,,,", "合计,,,,,6.00,,共3笔,,,"])
def test_a_unit_column_no_posting_fills_is_no_unit_column(word, last):
    header = WITH_BALANCE.replace("交易金额", "交易金额" + word).replace("交易币种", "金额单位")
    row = lambda day: f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{day}.00,,,SYN-N{day},,"
    assert amounts("\n".join((header, row(1), row(2), header, row(3), last, "")).encode()) == ["1.00", "2.00", "3.00"]
    # What the table says of its unit elsewhere still stands.
    assert "1.00" not in amounts("\n".join(("金额单位：万元", header, row(1), row(2), "")).encode())


# Third review (177bb83a): a unit entered only where it is not yuan, in books whose balances prove the blank rows yuan.
def test_no_blank_row_is_scaled_by_a_neighbour():
    header = WITH_BALANCE.replace("交易币种", "金额单位")
    balance, rows = 100000, []
    for day, (amount, unit) in enumerate((("120.00", ""), ("35.50", ""), ("3.00", "万元"), ("80.00", ""), ("66.00", "")), 1):
        balance -= float(amount) * (10000 if unit else 1)
        rows.append(f"2026-07-0{day} 10:00:00,SYN-BOOK,SYN-PEER,合成乙,出,{amount},{balance:.2f},{unit},SYN-N{day},,")
    assert set(amounts("\n".join((header, *rows, "")).encode())) <= {"120.00", "35.50", "80.00", "66.00", "30000.00"}


@pytest.mark.parametrize("first,between,second", [
    (("", ""), "账号：SYN-OTHER", ("万元", "")), (("万元", ""), "金额单位：元", ("", "")), (("万元", ""), "", ("", ""))])
def test_books_under_the_same_heading_lend_each_other_no_unit(first, between, second):
    header = WITH_BALANCE.replace("交易币种", "金额单位")
    row = lambda day, own, unit: f"2026-07-0{day} 10:00:00,{own},SYN-PEER,合成乙,出,{day}.00,,{unit},SYN-N{day},,"
    raw = "\n".join((header, *(row(n, "SYN-BOOK", unit) for n, unit in enumerate(first, 1)), between + "," * header.count(","), header,
                     *(row(n, "SYN-OTHER", unit) for n, unit in enumerate(second, 3)), "")).encode()
    written = {f"{n}0000.00" for n, unit in enumerate((*first, *second), 1) if unit}
    assert set(amounts(raw)) <= written


# Review of 4e2dd09c: a dated footer, and a unit outside the remarks of a broken line, were read as yuan.
STATEMENT = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,账户余额,交易状态,交易网点,摘要,备注"


def statement(line, **more):
    plain = ["2026-07-01 10:00:00,SYN-BOOK1,SYN-PEER1,合成乙,入,500.00,1500.00,成功,,货款,",
             "2026-07-02 10:00:00,SYN-BOOK1,SYN-PEER1,合成乙,出,100.00,1400.00,成功,,货款,"]
    return amounts("\n".join((STATEMENT, *plain, line, "")).encode(), **more)


@pytest.mark.parametrize("own", ["", "SYN-BOOK1"])
@pytest.mark.parametrize("amount,balance", [("600.00", ""), ("", "1400.00"), ("", "")])
@pytest.mark.parametrize("label", ["合计", "本页合计", "本月合计", "本期合计", "总计", "小计", "累计", "过次页", "承前页", "期末余额",
                                   "期初余额", "第1页", "第1页/共3页", "制表人", "上期结转", "上年结转", "本页结转", "结转下页",
                                   "共2笔", "交易笔数", "总收入", "总支出金额", "余额合计", "账户余额", "当前余额", "以下空白", "1/2页", "Page 1", "制表人：合成甲", "打印日期"])
def test_a_dated_footer_holds_the_table_for_its_unit(label, amount, balance, own):
    assert statement(f"2026-07-31,{own},,,,{amount},{balance},,,{label},金额单位：万元") == []
    if amount:
        assert statement(f",{own},,,,{amount},,,,{label},金额单位：万元") == []


@pytest.mark.parametrize("summary", ["经办：合成丙", "操作员：甲", "打印：合同", "累计", "小计", "本期余额", "上期结转", "共2笔"])
def test_a_signed_posting_is_no_footer_whatever_its_summary(summary):
    head = "交易时间,本方账号,对方账号,对方户名,交易金额,账户余额,交易流水号,摘要,备注"
    raw = "\n".join((head, "2026-07-01 10:00:00,SYN-BOOK1,SYN-PEER1,合成乙,500.00,1500.00,SYN-N1,货款,",
                     f"2026-07-02 10:00:00,SYN-BOOK1,SYN-PEER1,合成乙,-20.00,1480.00,SYN-N2,{summary},金额单位：万元", "")).encode()
    records = {record["source_row"]: record["reason_code"] for record in table_import.parse(
        raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE)["records"]}
    assert "unknown_unit" not in records.values()


@pytest.mark.parametrize("place", ["交易网点", "备注"])
@pytest.mark.parametrize("cells", [
    {"本方账号": "SYN-BOOK1", "对方账号": "SYN-PEER1", "收付标志": "出"},
    {"交易时间": "2026-07-03 10:00:00", "本方账号": "SYN-BOOK1", "对方账号": "SYN-PEER1"},
    {"对方账号": "SYN-PEER1", "交易金额": "20.00"},
    {"交易时间": "2026-07-03", "交易金额": "20"},
    {"交易时间": "2026-07-03", "本方账号": "SYN-BOOK1"}], ids=["no time", "no amount", "no side", "bare", "account"])
def test_a_line_that_is_no_whole_posting_holds_the_table_by_a_unit_outside_its_remark(cells, place):
    line = ",".join({**cells, place: "金额单位：万元"}.get(name, "") for name in STATEMENT.split(","))
    read = statement(line)
    if len(cells) == 2 and "20" in cells.values():
        place = "交易网点"  # a date and a bare count may be a footer: whatever cell writes the unit is asked about
    assert read == [] if place == "交易网点" else read[:2] == ["500.00", "100.00"]


def test_a_payment_to_someone_called_total_holds_nothing():
    read = statement("2026-07-03 10:00:00,SYN-BOOK1,SYN-PEER2,合计,出,20.00,1380.00,成功,,货款,金额单位：万元")
    assert read == ["500.00", "100.00", "20.00"]
