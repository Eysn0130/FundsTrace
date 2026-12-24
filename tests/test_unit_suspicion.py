"""R1 narrative remarks and conflicting unit evidence through the parser and v1.

Only synthetic records. Scale and scope counterexamples check independently
computed amounts, with the historical reading as a compatibility control.

The user's ruling of 2026-12-24 (unit-statement-reading-v3): the amount is the
unit. What a transaction writes in its remark, summary, name or an unmapped
column states none, so every row counts as written; above the table and in its
closing lines the same words hold it as before. A session saved under the
former reading (2) still reads its remarks as these cases first expected.
"""
import csv
import io
from datetime import datetime, timedelta
from decimal import Decimal

from openpyxl import Workbook
import pytest

from app import table_import, unit_statement_reading
from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEADER = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "交易币种", "摘要", "备注",
          "附加字段"]


# Where the words stand in a transaction's own row.
REMARKS = {"note", "summary", "extra", "note_pair", "blank_column", "blank_pair"}


def material(text, where="note", second="", first_amount="2", size=2, xlsx=False, other="3"):
    """Astra's second-round layout (reproduce_r1_corrected.material), returned with the first data row."""
    header = HEADER.copy()
    if where in {"blank_column", "blank_pair", "merged_pair", "merged_whole"}:
        header.append("")
    columns = len(header)
    rows = [header]
    for i in range(size):
        stamp = datetime(2026, 7, 1, 10) + timedelta(days=i)
        rows.append([stamp.isoformat(sep=" "), "SYN-A", "合成甲", "SYN-B", "合成乙", "出",
                     first_amount if i == 0 else other, "CNY"] + [""] * (columns - 8))
    start = 2
    if where in {"footer", "footer_pair", "merged_pair", "merged_whole", "footer_two_rows"}:
        line = [""] * columns
        rows.append(line)
        line[0] = "注"
    elif where in {"preamble", "preamble_two"}:
        line = [""] * columns
        rows.insert(0, line)
        start = 3
    elif where == "between":
        line = [""] * columns
        rows.insert(2, line)
        line[0] = "注"
    else:
        line = rows[1]
    if where in {"footer_pair", "note_pair"}:
        line[8:10] = [text, second]
    elif where == "blank_pair":
        line[10:12] = [text, second]
    elif where == "merged_pair":
        line[8], line[10] = text, second
    elif where == "preamble_two":
        line[0], line[1] = "制表说明", text
    elif where == "footer_two_rows":
        line[9] = text
        below = [""] * columns
        below[9] = second
        rows.append(below)
    else:
        col = {"blank_column": 11, "preamble": 0, "summary": 8, "merged_whole": 8, "extra": 10, "between": 9}.get(where, 9)
        line[col] = text
    if not xlsx:
        stream = io.StringIO(newline="")
        csv.writer(stream, lineterminator="\n").writerows(rows)
        return stream.getvalue().encode(), ".csv", start
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row.copy())
    for r in range(start, start + size):
        sheet.cell(r, 7).value = int(sheet.cell(r, 7).value)
    last = len(rows)
    if where == "merged_pair":
        sheet.merge_cells(f"I{last}:J{last}")
        sheet.merge_cells(f"K{last}:L{last}")
    elif where == "merged_whole":
        sheet.merge_cells(f"I{last}:L{last}")
    out = io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue(), ".xlsx", start


def booked(raw, suffix, reading=None):
    plan = table_import.parse(raw, suffix=suffix, _unit_statement=reading)
    return {row["trade_time"].date().isoformat(): row["amount"] for row in plan["rows"]}


def as_written(first_amount="2", size=2):
    """Every row at the amount in its own cell."""
    days = [(datetime(2026, 7, 1) + timedelta(days=i)).date().isoformat() for i in range(size)]
    return dict(zip(days, [Decimal(first_amount)] + [Decimal(3)] * (size - 1)))


def check(text, factor, expected, where="note", second="", first_amount="2", size=2, xlsx=False):
    """No booked row at a wrong magnitude; ``expected`` held, raw (every row as written) or scaled.

    In a transaction's own row that is what the former reading expects; now the row counts as written."""
    raw, suffix, _ = material(text, where, second, first_amount, size, xlsx)
    if where in REMARKS:
        assert booked(raw, suffix) == as_written(first_amount, size), (text, where)
    result = booked(raw, suffix, reading=2 if where in REMARKS else None)
    days, displayed = zip(*as_written(first_amount, size).items())
    gold = {day: value * Decimal(factor) for day, value in zip(days, displayed)}
    for day, amount in result.items():
        assert amount == gold[day], (text, where, day, amount, gold[day])
    wanted = {"held": {}, "raw": dict(zip(days, displayed)), "scaled": gold}[expected]
    assert result == wanted, (text, where, result, wanted)


# Astra, second round (reproduce_r1_corrected.py): VARIANTS, PROBES and NOTES. The expectation is the
# ruling's, not the frozen revision's: every scale statement held (or verified), the narratives booked.
VARIANTS = [
    ("v1_million", "交易金额按百万列示", "1000000", "held", "note"),
    ("v1_hundred_million", "交易金额按亿列示", "100000000", "held", "note"),
    ("v1_hundred_thousand", "交易金额按十万列示", "100000", "held", "note"),
    ("v2_square", "本笔2万元，交易金额按[1万元]显示", "10000", "held", "note"),
    ("v2_title", "本笔2万元，交易金额按《1万元》显示", "10000", "held", "note"),
    ("v2_square_cent", "交易金额按［1分］记录", ".01", "held", "summary"),
    ("v3_slash", "金额按原值/100显示", "100", "held", "summary"),
    ("v3_full_slash", "金额按原值／１００显示", "100", "held", "summary"),
    ("v3_chinese_fraction", "导出金额按原值的百分之一显示", "100", "held", "note"),
    ("v4_print", "本行打印的所有流水金额以万元列示", "10000", "held", "note"),
    ("v4_issue_each", "本行开具的各笔流水金额以万元列示", "10000", "held", "note"),
    ("v4_sign_each", "本行签发的每笔流水金额以万元列示", "10000", "held", "note"),
    ("v5_millions", "Amounts in millions of CNY", "1000000", "held", "footer"),
    ("v5_traditional", "所有交易金額（人民幣萬元）", "10000", "held", "note"),
    ("v5_billions", "Amounts in billions of CNY", "1000000000", "held", "footer"),
]
PROBES = [
    ("half_displayed", "交易金额减半后予以列示", "2", "held", "note", ""),
    ("half_entire_statement", "整份账单的交易金额减半后予以列示", "2", "held", "note", ""),
    ("half_control", "交易金额除以2后予以列示", "2", "held", "note", ""),
    ("half_footer", "交易金额减半后予以列示", "2", "held", "footer", ""),
    ("camel_millions", "AllAmountsInMillions", "1000000", "held", "note", ""),
    ("camel_thousands", "AmountsInThousands", "1000", "held", "note", ""),
    ("camel_footer", "AllAmountsInMillions", "1000000", "held", "footer", ""),
    ("camel_spaces", "All amounts in millions", "1000000", "held", "note", ""),
    ("explicit_pct", "All currency amounts shown are 1% of their original amounts", "100", "held", "note", ""),
    ("explicit_permille", "All currency amounts shown are 1‰ of their original amounts", "1000", "held", "note", ""),
    ("pct_reversed", "Original currency amounts are 1% of the amounts shown", ".01", "held", "note", ""),
    ("explicit_pct_footer", "All currency amounts shown are 1% of their original amounts", "100", "held", "footer", ""),
    ("china_pct", "原始金额＝表列金额的１％", ".01", "held", "note", ""),
    ("division_equation", "导出金额 = 原值 ÷ 100", "100", "held", "summary", ""),
    ("typo_yuan", "所有交易金额（仟园，每格1000 CNY）", "1000", "held", "footer", ""),
    ("formula_1e4", "原始金额 = 表列金额 × 1e4", "10000", "held", "note", ""),
    ("formula_super", "原始金额 = 表列金额 × 10⁴", "10000", "held", "note", ""),
    ("formula_caret", "原始金额 = 表列金额 × 10^4", "10000", "held", "note", ""),
    ("formula_unabbreviated", "原始金额 = 表列金额 × 10000", "10000", "held", "note", ""),
    ("fullwidth_10k", "Ａｍｏｕｎｔｓ　ｉｎ　１０ｋ　ＣＮＹ", "10000", "held", "note", ""),
    ("fullwidth_thousands", "ＡＭＯＵＮＴＳ　ＩＮ　ＴＨＯＵＳＡＮＤＳ", "1000", "held", "note", ""),
    ("nbsp_thousand", "Amounts in thousands of CNY", "1000", "held", "note", ""),
    ("wrapped_thousand", "Amounts in thou\nsands of CNY", "1000", "held", "note", ""),
    ("zwsp_thousand", "Amounts in thou​sands of CNY", "1000", "held", "note", ""),
    ("abbrev_MN", "Amounts in MN", "1000000", "held", "footer", ""),
    ("abbrev_k", "Amounts in K", "1000", "held", "footer", ""),
    ("abbrev_k_ccy", "Amounts in K CNY", "1000", "held", "footer", ""),
    ("abbrev_thou", "Amounts in thou. CNY", "1000", "held", "footer", ""),
    ("abbrev_000s", "Amounts in 000s", "1000", "held", "footer", ""),
    ("abbrev_ticks", "Amounts (CNY '000)", "1000", "held", "footer", ""),
    ("english_order", "All amounts in CNY millions", "1000000", "held", "footer", ""),
    ("caption_reverse", "所有交易金额（万元人民币）", "10000", "held", "note", ""),
    ("typo_redundant", "All amounts in thousnads of CNY (1000 CNY per count)", "1000", "held", "footer", ""),
    ("pinyin_redundant", "All amounts in qian yuan (1000 CNY per count)", "1000", "held", "footer", ""),
    ("bank_footer_each", "本行开具的各笔流水金额以万元列示", "10000", "held", "footer", ""),
    ("bank_verb_control", "本行出具的各笔流水金额以万元列示", "10000", "held", "note", ""),
    ("bank_all", "本行开具的全部流水金额以万元列示", "10000", "held", "note", ""),
    ("bank_preamble", "本行出具的全部流水金额以万元列示", "10000", "held", "preamble", ""),
    ("bank_preamble_table", "本表交易金额以万元列示", "10000", "scaled", "preamble", ""),
    ("split_footer", "所有交易金额", "10000", "held", "footer_pair", "（人民币万元）"),
    ("joined_footer", "所有交易金额（人民币万元）", "10000", "held", "footer", ""),
    ("split_note", "所有交易金额", "10000", "held", "note_pair", "（人民币万元）"),
    ("blank_col_whole", "所有交易金额（人民币万元）", "10000", "held", "blank_column", ""),
    ("blank_col_split", "所有交易金额", "10000", "held", "blank_pair", "（人民币万元）"),
    ("bound_table", "本表金额以万元列示", "10000", "scaled", "note", ""),
]
MERGED = [
    ("merge_split", "所有交易金额", "10000", "held", "merged_pair", "（人民币万元）"),
    ("merge_whole", "所有交易金额（人民币万元）", "10000", "held", "merged_whole", ""),
]
# NOTES: remarks with no unit cue book every row, as on main. A remark the former cue finds and that holds
# a number (本笔手续费5元, 本行ATM取款500元) is not released (advisor's ruling on eca0e51: a quantity
# cannot be told reliably from a scale statement; the 2+1 review or the user decides).
NOTES = [
    ("salary", "工资", "4800", 2, "raw"), ("goods", "货款2万元已结清", "20000", 2, "raw"),
    ("refund", "退款", "80", 2, "raw"), ("interest", "利息", "2", 2, "raw"), ("fee", "手续费5元", "5", 2, "raw"),
    ("atm", "ATM取款", "500", 2, "raw"), ("rmb", "人民币跨行转账", "500", 2, "raw"),
    ("insufficient", "余额不足", "2", 2, "raw"), ("bank_atm", "本行ATM取款500元", "500", 2, "held"),
    ("this_payment", "本笔货款2万元已结清", "20000", 2, "held"), ("this_fee", "本笔手续费5元", "5", 2, "held"),
    ("fee_many", "本笔手续费5元", "5", 20, "held"), ("fee_many_control", "手续费5元", "5", 20, "raw"),
    ("allocated", "账户余额足以支付本期分摊费用", "2", 2, "raw"),
]




def same_as_main(text, where="note", second="", first="2", size=2, xlsx=False):
    """In a transaction's own row the former reading reads as main; now the row counts as written."""
    raw, suffix, _ = material(text, where, second, first, size, xlsx)
    if where in REMARKS:
        assert booked(raw, suffix) == as_written(first, size), (text, where)
    assert booked(raw, suffix, reading=2 if where in REMARKS else None) == booked(raw, suffix, reading=False), (text, where)


@pytest.mark.parametrize("key,text,factor,expected,where", VARIANTS, ids=[v[0] for v in VARIANTS])
def test_scale_variants_never_book_an_unproved_amount(key, text, factor, expected, where):
    check(text, factor, expected, where)


@pytest.mark.parametrize("key,text,factor,expected,where,second", PROBES, ids=[p[0] for p in PROBES])
def test_scale_probes_never_book_an_unproved_amount(key, text, factor, expected, where, second):
    check(text, factor, expected, where, second)


@pytest.mark.parametrize("key,text,factor,expected,where,second", MERGED, ids=[p[0] for p in MERGED])
def test_merged_scale_captions_withhold_the_region(key, text, factor, expected, where, second):
    check(text, factor, expected, where, second, xlsx=True)


@pytest.mark.parametrize("key,text,first,size,expected", NOTES, ids=[n[0] for n in NOTES])
def test_astra_notes_read_as_main(key, text, first, size, expected):
    """As main, except a closed narrative, which is released."""
    from app import unit_suspicion
    if unit_suspicion.release(text):
        check(text, "1", "raw", "note", first_amount=first, size=size)
    else:
        same_as_main(text, "note", first=first, size=size)


RECORD = ["note", "summary", "extra"]
REVIEW = [
    # B1
    *[(t, w, "2") for t in ["本行凭证1格1万元", "本笔1格1万元", "本文件1格1万元", "本行1栏10万", "本行制表1万元1格"]
      for w in ["note"]],
    *[(t, w, "2") for t in ["本行凭证1格1万元统计", "本行凭证1格1万元计息", "本行凭证1格1万元计费", "本行凭证1格1万元累计"]
      for w in ["summary", "extra"]],
    # B2
    *[(t, w, a) for t, a in [("每格1万元", "10000"), ("各格1万元", "10000"), ("每栏100元", "100"), ("整份每格1万元", "10000"),
                             ("本行凭证每格1万元", "10000"), ("金额1=1000元", "1000"), ("1格=1万元", "10000"),
                             ("表列1=100元", "100"), ("本笔5元=5000", "5")] for w in RECORD],
    # H1
    *[(t, w, "2") for t in ["发生额均为美元", "发生额为港元", "流水为美元", "数值为欧元", "数字小数点前挪两位"]
      for w in ["note", "summary", "extra", "blank_column", "footer", "preamble"]],
    # H2
    *[(t, w, "2") for t in ["Unit: thousand", "Unit: RMB'000", "(Unit: RMB million)", "Unit: K", "Unit: cent",
                            "Unit: 10000", "Thousands of RMB", "Thousand Yuan", "Multiplier: 1000",
                            "Amounts in 10,000 yuan", "amounts in fen", "amounts in jiao"] for w in ["note", "footer"]],
    # H3
    *[(t, w, "2") for t in ["金额比例1:100", "金额换算比例 1:10000", "比例1:1000"] for w in ["note", "footer"]],
    ("1:100", "footer", "2"),
    # H4
    *[(t, w, "2") for t in ["放大倍数:100", "数值放大倍数:100", "余额放大倍数:100", "发生额倍数:100", "乘数=100",
                            "换算系数=10000", "factor=100", "multiplier=100", "unit=1000", "ratio=100"]
      for w in ["note", "footer"]],
    # H5
    *[(t, w, "2") for t in ["以下均为美元", "均为美元", "全部为美元", "已折算为美元", "本位币为美元", "记账本位币：美元",
                            "万美元", "USD'000", "USD mn", "港币万元"] for w in ["footer", "preamble"]],
    # M1, M2
    *[(t, "footer", "2") for t in ["x100", "÷100", "/100", "1%", "缩小100倍", "百分之一", "万块", "RMB mio", "mio", "万元表"]],
    ("amt x 1000", "note", "2"),
    # M3: text cells beginning with =
    *[(t, w, "2") for t in ["=Amounts in billions of CNY", "= 金额x100", "=万元"] for w in ["note", "footer"]],
    # Low: an unknown currency or a currency sign
    *[(t, w, "2") for t in ["金额为里拉", "金额为雷亚尔", "金额为筹码", "金额为$", "amounts in $"] for w in RECORD],
]




@pytest.mark.parametrize("text,where,first", REVIEW)
def test_advisor_reviews_require_supported_scales(text, where, first):
    if text in {"Amounts in 10,000 yuan", "=Amounts in billions of CNY", "= 金额x100"}:
        check(text, "1", "held", where, first_amount=first)
    else:
        same_as_main(text, where, first=first)


# Advisor's review of 7195f64: operators with long numbers or decimals stay statements (main holds them);
# common remarks that main books stay booked.
B1 = ["金额×10000.00", "金额*10000.00", "交易金额×10000.00", "金额×1000.000", "本行金额*10000.00", "amount*1000",
      "amount*100", "balance*1000", "fee*10000.0", "金额按1/10000.00", "金额按10000.00:1", "计量:10000.00",
      "计价=10000.00"]
B2 = ["金额/10000.00", "金额÷1000.00", "金额x1000000", "AmountsIn1000s", "amounts/1000", "1unit=10000yuan",
      "in-thousands-2026", "all-amounts-x1000"]
M1 = ["余额100元", "订单金额100元", "退款金额2元", "金额100元", "可用余额100.00元", "实付金额99.00元", "金额:100",
      "订单金额:100.00", "每笔手续费2元", "每张100元", "每日限额5万元", "性别:M", "type=M", "渠道:M"]


@pytest.mark.parametrize("place", RECORD)
@pytest.mark.parametrize("text", B1 + B2 + M1)
def test_scale_operators_hold_the_region_and_ordinary_remarks_keep_their_amounts(text, place):
    if text in {"金额/10000.00", "金额÷1000.00", "金额x1000000", "AmountsIn1000s"}:
        check(text, "1", "held", place)
    elif text in M1:
        check(text, "1", "raw", place)
    else:
        same_as_main(text, place)


@pytest.mark.parametrize("text", B1 + B2)
def test_operators_with_numbers_are_never_released(text):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)


# Release (advisor's ruling on 8b303ad): once the closed narrative phrases are removed, the former cue finds
# nothing. Released in remark and summary cells; a mapped column (对方户名) reads as main.
RELEASED = ["以实际为准", "以账户余额为主", "可以正常使用", "可用余额以银行系统记录为准", "余额不足，以实际扣款为准",
            "冲正后余额以次日对账单为准", "备注：以账户余额为主核对"]
# Held as on main (advisor's ruling on 0fea448): a 以 phrase is also read cut back to 以, so a 以 the
# former cue reads is never taken away; the object of 以X为准 must pass the probe.
HELD_AS_MAIN = ["交易金额减半后予以列示", "整份账单的交易金额减半后予以列示", "这笔余额以万元为准", "金额以实际支付卢比为准",
                "金额可以卢比结算", "余额以千元为准", "以万元为准", "账户余额不足以扣款", "账户余额足以支付本期分摊费用",
                "2026-07-01 10:00:00到账，余额以实际为准"]


@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text", HELD_AS_MAIN)
def test_a_phrase_hiding_a_cue_or_a_unit_object_reads_as_main(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    same_as_main(text, place)


@pytest.mark.parametrize("place", ["note", "summary"])
@pytest.mark.parametrize("text", RELEASED)
def test_a_closed_narrative_keeps_every_row(text, place):
    check(text, "1", "raw", place)


@pytest.mark.parametrize("text", RELEASED)
def test_a_closed_narrative_is_released(text):
    from app import unit_suspicion
    assert unit_suspicion.release(text)


# Advisor's review of 8b303ad: words outside any list, and numbers behind the former set-asides, read as main.
B1_8B = ["金额以里亚尔结算", "金额以毛计", "金额单位为dollar", "金额按对半列示", "金额单位见表头", "Amounts denominated in dollars"]
B2_8B = ["金额以10000000计", "金额以100000rmb计", "金额按mul=1000000列示", "金额以1.000.000.000计"]


@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text", B1_8B + B2_8B)
def test_review_of_8b303ad_reads_as_main(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    same_as_main(text, place)


@pytest.mark.parametrize("text", B1_8B + B2_8B + RELEASED)
def test_a_mapped_column_reads_as_main(text):
    """对方户名 is a mapped column: the former reading releases nothing there, and now a name states no unit."""
    raw, suffix, _ = material(text, "note")
    raw = raw.replace(",合成乙,".encode(), f",{text},".encode(), 1).replace(f",{text},CNY".encode(), ",CNY".encode(), 0)
    rows = list(csv.reader(io.StringIO(raw.decode())))
    rows[1][4], rows[1][9] = text, ""
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    raw = stream.getvalue().encode()
    assert booked(raw, ".csv") == as_written()
    assert booked(raw, ".csv", reading=2) == booked(raw, ".csv", reading=False)


def test_a_negative_amount_remark_reads_as_main():
    """金额以负数表示支出: the former cue holds it; R1 does not release it (same reason code as main). Now it is a remark."""
    raw, suffix, _ = material("金额以负数表示支出", "note")
    assert booked(raw, suffix) == as_written()
    current = table_import.parse(raw, suffix=suffix, _unit_statement=2)
    former = table_import.parse(raw, suffix=suffix, _unit_statement=False)
    assert [r["reason_code"] for r in current["records"]] == [r["reason_code"] for r in former["records"]]


@pytest.mark.parametrize("text", ["本行ATM存款2万元", "本笔手续费5元", "金额以卢比结算", "以人民币计", "本表以万元列示",
                                  "转账ref=1234", "以下金额以分计", "本行美元户"])
def test_a_cell_without_a_closed_phrase_is_not_released(text):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)


# Headers: as main (an unverified bracketed unit holds its column).
@pytest.mark.parametrize("heading", ["交易金额(billions)", "Amount (CNY '000)", "交易金额（千万）", "金额/mn"])
def test_an_unverified_heading_unit_holds_its_column(heading):
    raw = (f"交易时间,本方账号,对方账号,收付标志,\"{heading}\",交易币种\n"
           "2026-07-01 10:00:00,SYN-0001,0000-SYN-PEER,出,2,CNY\n").encode()
    assert table_import.parse(raw, suffix=".csv")["rows"] == []


# Through v1: a remark books every row, whatever it says of units.
@pytest.mark.parametrize("text,expected", [("可用余额以银行系统记录为准", ["2.00", "3.00"]), ("余额不足，以实际扣款为准", ["2.00", "3.00"]),
                                           ("金额×10000.00", ["2.00", "3.00"]), ("本笔手续费5元", ["2.00", "3.00"])])
def test_through_v1(client, make_case, text, expected):
    raw, suffix, _ = material(text, "note")
    assert len(booked(raw, suffix, reading=False)) == 0
    cid = make_case(f"R1 narrowing {text}")
    view = preview(client, cid, raw, "synthetic" + suffix)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations").json()["items"]
    assert sorted(row["amount"] for row in flows) == expected


def test_parse_time_stays_within_ten_percent_of_main():
    """Sixty thousand rows with ordinary remarks: the release adds at most a tenth to main's parse."""
    import time
    rows = ["交易时间,本方账号,对方账号,收付标志,交易金额,交易币种,摘要,备注"]
    notes = ["工资", "货款", "ATM取款", "余额不足", "以账户余额为主", "转账 ref=12", "卡号6222****1234"]
    for i in range(60000):
        rows.append(f"2026-07-{i % 28 + 1:02d} 10:{i % 60:02d}:{i % 59:02d},SYN-0001,SYN-P{i},出,{i % 500 + 1}.00,CNY,"
                    f"摘要{i},{notes[i % len(notes)]}")
    raw = ("\n".join(rows) + "\n").encode()
    timings = {}
    for reading in (False, None, False, None):
        start = time.perf_counter()
        table_import.parse(raw, suffix=".csv", _unit_statement=reading)
        timings.setdefault(reading, []).append(time.perf_counter() - start)
    assert min(timings[None]) <= min(timings[False]) * 1.10, timings




# Real-case review of 558d882: 人民币 and 计量 as conditional narrative words.
CONDITIONAL_RELEASED = ["本行人民币活期转账", "合同款人民币转入", "可追溯计量的业务", "项目：人民币结算、（某）-某金某银行"]
CONDITIONAL_HELD = ["金额以人民币计", "单位：人民币元", "人民币千元", "人民币万元", "以人民币为单位", "RMB'000", "计量单位：千元",
                    "计量:10000", "人民币与美元", "金额按人民币计量"]


@pytest.mark.parametrize("place", ["note", "summary"])
@pytest.mark.parametrize("text", CONDITIONAL_RELEASED)
def test_a_narrative_naming_the_default_currency_or_measurement_is_released(text, place):
    from app import unit_suspicion
    assert unit_suspicion.release(text)
    check(text, "1", "raw", place)


@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text", CONDITIONAL_HELD)
def test_a_currency_or_measure_statement_reads_as_main(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    same_as_main(text, place)


# Advisor's ruling on d8d2273: 以X为准/主 with X from a closed list, and what is left of both readings must
# be pure (no number, letter, unit, currency, operator or scale word); one plain parameter chain may stand.
B1_D8 = ["金额（万元），以实际为准", "金额÷100，以实际为准", "金额美元，以实际为准", "Amounts (CNY '000)以实际为准",
         "金额减半以实际为准"]
B2_D8 = ["金额以先令为准", "金额以原值的一半为准", "金额以表头单位为准"]
B3_D8 = ["本表人民币减半", "本表人民币ｋ", "金额计量口径：先令", "本表计量对半"]
CHAIN_HELD = ["以账户余额为主/mul=10000000", "以账户余额为主/amountx=12345678@abcdef=12345678",
              "以账户余额为主/abcdef=1000.0000@ghijkl=12345678", "金额万元/abcdef=12345678@ghijkl=12345678"]
RELEASED_D8 = ["以账户余额为主/abcdefgh=123456789012345678@abcdefghij=12345678abc1ab12a1@abcdefghij=12345678901",
               "本行人民币活期转账", "合同款人民币转入", "可追溯计量的业务", "项目：人民币结算、（某）-某金某银行",
               "可用余额以银行系统记录为准"]


@pytest.mark.parametrize("place", ["note", "summary", "extra", "footer"])
@pytest.mark.parametrize("text", B1_D8 + B2_D8 + B3_D8 + CHAIN_HELD)
def test_review_of_d8d2273_reads_as_main(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    same_as_main(text, place)


@pytest.mark.parametrize("place", ["note", "summary"])
@pytest.mark.parametrize("text", RELEASED_D8)
def test_a_pure_narrative_after_the_d8d2273_ruling_keeps_every_row(text, place):
    from app import unit_suspicion
    assert unit_suspicion.release(text)
    check(text, "1", "raw", place)


@pytest.mark.parametrize("text", ["以实验为准", "以原值为准", "以表头为准", "以人民币为准", "以合同为主"])
def test_an_object_outside_the_closed_list_is_no_phrase(text):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)


# Real-case review of 13b3a95: a slash between Chinese words, a camelCase parameter chain and a reference
# number of hyphenated uppercase-and-digit segments are allowed; the rest of the purity rule is unchanged.
HELD_13B = ["金额/100", "金额万元/abcdefgh=12345678@ijklmnop=12345678", "以账户余额为主/amountXy=12345678@abcdefgh=12345678",
            "以实际为准/USD123-1000000-AB12", "以实际为准/1000000-1000-100", "以实际为准/AB12-1000000-1.5",
            "金额/万元，以实际为准", "以实际为准/RMB1234-1000000-AB12"]
RELEASED_13B = ["以账户余额为主，某某/某某",
                "以账户余额为主，某某/abcdEfgh=123456789012345678@abcdefGhij=12345678ABC1AB12A1@abcdefGhij=12345678901",
                "以账户余额为主，某某/某某123456-12-AB1234567-123456", "以账户余额为主，某某/某某123456-12-AB1234567-123456\t"]


@pytest.mark.parametrize("place", ["note", "summary", "extra", "footer"])
@pytest.mark.parametrize("text", HELD_13B)
def test_a_slash_dividing_the_amount_is_not_a_separator(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    if text == "金额/100":
        check(text, "100", "held", place)
    else:
        same_as_main(text, place)


@pytest.mark.parametrize("place", ["note", "summary"])
@pytest.mark.parametrize("text", RELEASED_13B)
def test_a_separator_chain_or_reference_after_a_narrative_keeps_every_row(text, place):
    from app import unit_suspicion
    assert unit_suspicion.release(text)
    check(text, "1", "raw", place)


# Advisor's review of ad5a203. H1: any number, currency or maths symbol, or non-CJK letter by Unicode
# category after NFKC; M1: more currency and multiplier words; M2: tighter reference numbers and chains.
H1 = "½ ⅒ ¹⁰ ① ⑩ Ⅹ ㈩ ١٠٠ 〡〢 卌 兩 ‰ ‱ ㌫ ¢ ₽ ฿ ₫ ₱ ₺ ₪ ₴ ₦ ₸ ㌦ к κ".split()
M1_AD = ["镑", "铢", "盾", "欧", "刀", "先令", "便士", "钱", "塊", "釐", "翻", "番", "双", "对开", "筹码", "外汇"]
M1_AFTER = [name + char for name in ("金额", "余额", "发生额", "人民币", "计量") for char in "美港日澳英韩"]
M2_HELD = ["以实际为准/1AB234-1000000-AB12", "以实际为准/A12345-1000000-AB12", "以实际为准/AB12-1000000-10000W",
           "以实际为准/AB12-1000000-E10", "以实际为准/HK12AB-1000000-AB12", "以实际为准/ABUS12-1000000-123",
           "以实际为准/abcdefgh=10000000@ijklmnop=12345678", "以实际为准/abcdefgh=ABCDEFGHIJ@ijklmnop=12345678",
           "以实际为准/abcdefgh=00001000@ijklmnop=12345678", "以实际为准/zoomabcd=12345678@ijklmnop=12345678",
           "以实际为准/danweiab=12345678@ijklmnop=12345678", "以实际为准/beilvxyz=12345678@ijklmnop=12345678",
           "以实际为准/abcThousand=12345678@ijklmnop=12345678", "以实际为准/abcdefgh=12345678@dollarab=12345678"]
HELD_AD = ([f"以实际为准{x}" for x in H1] + [f"本行人民币{x}活期转账" for x in H1] + [f"以实际为准，{w}" for w in M1_AD]
           + [f"以实际为准，{w}" for w in M1_AFTER] + [f"本行{w}活期转账" for w in M1_AFTER] + M2_HELD)


@pytest.mark.parametrize("place", ["note", "summary", "extra", "footer"])
@pytest.mark.parametrize("text", HELD_AD)
def test_review_of_ad5a203_reads_as_main(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    same_as_main(text, place)


@pytest.mark.parametrize("text", ["以实际为准，日常结算", "以实际为准，美好生活", "以实际为准/abcdefgh=12345678@ijklmnop=12345678"])
def test_plain_words_after_ad5a203_are_still_released(text):
    from app import unit_suspicion
    assert unit_suspicion.release(text)
    check(text, "1", "raw", "note")


# Real-case review of f1df3b0: the two-letter prefixes are a closed list (HK US EU JP GB RM), not every
# ISO code's first two letters; three-letter codes, RMB and CNY are still looked for.
@pytest.mark.parametrize("place", ["note", "summary", "extra", "footer"])
@pytest.mark.parametrize("text", ["以实际为准/HK1234-123456-12", "以实际为准/USD123-123456-12", "以实际为准/CNY123-123456-12"])
def test_a_reference_holding_a_currency_prefix_reads_as_main(text, place):
    from app import unit_suspicion
    assert not unit_suspicion.release(text)
    same_as_main(text, place)


@pytest.mark.parametrize("place", ["note", "summary"])
@pytest.mark.parametrize("text", ["以实际为准/某某123456-12-AB1234-123456", "以实际为准/某某123456-12-CA1234-123456"])
def test_a_reference_with_two_plain_letters_is_released(text, place):
    from app import unit_suspicion
    assert unit_suspicion.release(text)
    check(text, "1", "raw", place)
