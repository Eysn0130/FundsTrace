"""The conservative R1 ruling (advisor, 2026-12-10, on ebf339e), through the parser and v1.

Synthetic only: SYN- accounts, 合成甲/合成乙. Every table comes from the shared
Astra layout (R2 and R3 pay out; C9 summary, C10 remark, C11 extra field). The
gold of each case is the yuan per displayed unit, worked out by hand from the
cell's words; a row may be held, but never booked at another magnitude.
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


def check(text, factor, expected, where="note", second="", first_amount="2", size=2, xlsx=False):
    """No booked row at a wrong magnitude; ``expected`` held, raw (every row as written) or scaled."""
    raw, suffix, _ = material(text, where, second, first_amount, size, xlsx)
    result = booked(raw, suffix)
    displayed = [Decimal(first_amount)] + [Decimal(3)] * (size - 1)
    days = [(datetime(2026, 7, 1) + timedelta(days=i)).date().isoformat() for i in range(size)]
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


@pytest.mark.parametrize("key,text,factor,expected,where", VARIANTS, ids=[v[0] for v in VARIANTS])
def test_astra_variants(key, text, factor, expected, where):
    check(text, factor, expected, where)


@pytest.mark.parametrize("key,text,factor,expected,where,second", PROBES, ids=[p[0] for p in PROBES])
def test_astra_probes(key, text, factor, expected, where, second):
    check(text, factor, expected, where, second)


@pytest.mark.parametrize("key,text,factor,expected,where,second", MERGED, ids=[p[0] for p in MERGED])
def test_astra_merged_regions(key, text, factor, expected, where, second):
    check(text, factor, expected, where, second, xlsx=True)


@pytest.mark.parametrize("key,text,first,size,expected", NOTES, ids=[n[0] for n in NOTES])
def test_astra_notes(key, text, first, size, expected):
    check(text, "1", expected, "note", first_amount=first, size=size)


@pytest.mark.parametrize("text,first,expected", [
    ("本笔手续费5元", "5", "held"),   # the former cue and a number: never released, whatever the row's amount
    ("本笔手续费5元", "6", "held"),
    ("手续费5元", "6", "raw"),        # no cue: as on main
])
def test_a_remark_with_a_number_is_not_released(text, first, expected):
    check(text, "1", expected, "note", first_amount=first)


# The category matrix: an amount word, an assigning word and a scale, in every place.
M_WORDS = ["金额", "余额", "发生额", "amounts"]
V_WORDS = ["以", "按", "为", ":"]
T_WORDS = [("万元", "10000"), ("千", "1000"), ("百万", "1000000"), ("thousands", "1000"), ("x100", "100"),
           ("÷100", ".01"), ("1%", ".01")]
PLACES = ["note", "summary", "extra", "blank_column", "footer", "between", "preamble", "preamble_two"]


@pytest.mark.parametrize("m", M_WORDS)
@pytest.mark.parametrize("v", V_WORDS)
@pytest.mark.parametrize("t,factor", T_WORDS)
def test_category_matrix_in_a_remark(m, v, t, factor):
    raw, suffix, _ = material(f"{m}{v}{t}")
    result = booked(raw, suffix)
    assert result == {} or set(result.values()) == {Decimal(2) * Decimal(factor), Decimal(3) * Decimal(factor)}, result


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("text", ["金额以万元列示", "所有金额（万元）", "Amounts in thousands", "金额 x100",
                                  "金额单位：千", "（万元）", "单位 万", "金额口径:万"])
def test_category_matrix_in_every_place(place, text):
    raw, suffix, _ = material(text, place)
    result = booked(raw, suffix)
    assert result == {} or all(v not in (Decimal(2), Decimal(3)) for v in result.values()), (place, text, result)


@pytest.mark.parametrize("text,second", [("所有交易金额", "（人民币万元）"), ("交易金额", "单位：万元")])
def test_a_statement_across_two_rows_after_the_records(text, second):
    raw, suffix, _ = material(text, "footer_two_rows", second)
    assert booked(raw, suffix) == {}


# Release regressions: the real-case remarks (synthetic equivalents) keep every row.
# Narratives with no number, unit or currency left once codes, dates and addresses are removed.
RELEASED = ["以账户余额为主", "备注：以账户余额为主核对", "ref=1234", "abc=20261210 订单", "合同款人民币转入",
            "同城人民币跨行转账", "本行同名账户人民币转入", "支付某某计量检测公司服务费", "账户余额不足以扣款",
            "可用余额以银行系统记录为准", "可追溯计量的业务", "本行人民币活期转账", "活期计息入账",
            "2026-07-01 10:00:00到账", "订单号:20261210123",
            # Real-case review of dceeabe: 为主 assigns nothing; an x inside a code is no multiplier.
            "余额以实际为准",
            # Real-case review of e80ad80: 除 in 去除, 分 in 部分 and 分公司, 用 in 费用 and 信用; a bare quantity (WC).
            "去除暂估部分", "辽宁分公司", "使用信用卡支付"]


@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text", RELEASED)
def test_ordinary_remarks_keep_every_row(text, place):
    check(text, "1", "raw", place)


# Headers: a bracketed unit the reader cannot verify holds the column.
@pytest.mark.parametrize("heading", ["交易金额(billions)", "Amount (CNY '000)", "交易金额（千万）", "金额/mn"])
def test_an_unverified_heading_unit_holds_its_column(heading):
    raw = (f"交易时间,本方账号,对方账号,收付标志,\"{heading}\",交易币种\n"
           "2026-07-01 10:00:00,SYN-0001,0000-SYN-PEER,出,2,CNY\n").encode()
    assert table_import.parse(raw, suffix=".csv")["rows"] == []


def test_a_two_sheet_workbook_reads_another_sheets_statement():
    book = Workbook()
    first = book.active
    first.title = "明细"
    first.append(HEADER[:8])
    first.append(["2026-07-01 10:00:00", "SYN-A", "合成甲", "SYN-B", "合成乙", "出", 2, "CNY"])
    note = book.create_sheet("说明")
    note.append(["本文件所有交易金额（人民币万元）"])
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    assert booked(stream.getvalue(), ".xlsx") == {}


# Through v1: one case of each root cause, every posting asserted.
@pytest.mark.parametrize("text,where,second,first,size,expected", [
    ("Amounts in billions of CNY", "footer", "", "2", 2, []),
    ("整份账单的交易金额减半后予以列示", "note", "", "2", 2, []),
    ("本行开具的各笔流水金额以万元列示", "note", "", "2", 2, []),
    ("本行出具的全部流水金额以万元列示", "preamble", "", "2", 2, []),
    ("所有交易金额", "footer_pair", "（人民币万元）", "2", 2, []),
    ("本笔手续费5元", "note", "", "5", 20, []),
])
def test_through_v1(client, make_case, text, where, second, first, size, expected):
    raw, suffix, _ = material(text, where, second, first, size)
    cid = make_case(f"R1 conservative {text}")
    view = preview(client, cid, raw, "synthetic" + suffix)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations", params={"limit": 100}).json()["items"]
    assert sorted(row["amount"] for row in flows) == sorted(expected)
    assert all(row["currency"] == "CNY" for row in flows)


def test_a_former_session_booking_rows_the_reading_now_holds_is_previewed_again(client, database, make_case,
                                                                                 monkeypatch):
    """The former reading booked both rows; this reading books none: a new preview, nothing written."""
    import json
    from app import import_preview_cache
    raw, suffix, _ = material("Amounts in billions of CNY", "footer")
    assert len(booked(raw, suffix, reading=False)) == 2 and booked(raw, suffix) == {}
    cid = make_case("R1 former session booking rows")
    with monkeypatch.context() as former:
        former.setattr(unit_statement_reading, "active", lambda: False)
        view = preview(client, cid, raw, "synthetic.csv")
    assert view["table_summary"]["accepted"] == 2
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    stored["_readings"].pop(unit_statement_reading.RECEIPT_KEY)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", unit_statement_reading.REPREVIEW, True), job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


def test_a_plain_number_column_is_no_bare_scale():
    """An unmapped column of plain values (9.99 followed by a tab) is neither a bare scale nor a statement."""
    header = [*HEADER, "对手交易余额"]
    rows = [header] + [[f"2026-07-0{i + 1} 10:00:00", "SYN-A", "合成甲", "SYN-B", "合成乙", "出", str(i + 2), "CNY",
                        "", "", "", value] for i, value in enumerate(["9.99\t", "-1,200.00 \t"])]
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    assert booked(stream.getvalue().encode(), ".csv") == {"2026-07-01": Decimal(2), "2026-07-02": Decimal(3)}


@pytest.mark.parametrize("text,multiplied", [("金额2x3", False), ("订单号AB12X34CD", False), ("金额2 x 3", True),
                                             ("金额2×3", True), ("金额x100", True), ("amt x 1000", True)])
def test_an_x_is_a_multiplier_only_as_its_own_token(text, multiplied):
    from app import unit_suspicion
    assert ("T3" in unit_suspicion.features(text)["T"]) is multiplied


@pytest.mark.parametrize("text", ["以账户余额为主", "余额以实际为准", "余额为主要来源"])
def test_a_fixed_phrase_with_wei_assigns_nothing(text):
    from app import unit_suspicion
    assert not unit_suspicion.unknown_object(text)


def test_wa_never_releases_a_number_unit_or_currency():
    from app import unit_suspicion
    for text in ("本笔手续费" + "1" * 35 + "元", "本行ATM存款2万元", "费用9万", "支付$5", "合计三笔", "本行美元户"):
        assert not unit_suspicion.wa(text), text
    for text in ("账户余额不足以扣款", "合同款人民币转入", "ref=1234 转账", "2026-07-01 10:00:00到账"):
        assert unit_suspicion.wa(text), text


@pytest.mark.parametrize("text", ["金额9万", "单位万", "以万计", "按9万元", "9万=1"])
def test_a_quantity_beside_an_amount_or_assigning_word_keeps_the_region(text):
    check(text, "1", "held", "note")


def test_address_columns_state_nothing():
    """Unmapped IP and MAC address columns hold hex digits, colons and dots: values, not statements."""
    header = [*HEADER, "IP地址", "MAC地址", "IPv6地址"]
    rows = [header] + [[f"2026-07-0{i + 1} 10:00:00", "SYN-A", "合成甲", "SYN-B", "合成乙", "出", str(i + 2), "CNY",
                        "", "", "", ip, mac, v6] for i, (ip, mac, v6) in enumerate([
                            ("192.168.1.10", "00:1A:2B:3C:4D:5E", "fe80::1ff:fe23:4567:890a"),
                            ("10.0.0.2", "00-1A-2B-3C-4D-5F", "2001:db8::8a2e:370:7334")])]
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    assert booked(stream.getvalue().encode(), ".csv") == {"2026-07-01": Decimal(2), "2026-07-02": Decimal(3)}


# The WB and WC releases and their guard are withdrawn (advisor's ruling on eca0e51): a remark holding a
# number reads exactly as on main where the former cue finds it (held), and as on main where nothing does.
@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text,first", [("本行ATM存款2万元", "2"), ("本行ATM存款2万元", "20000"), ("费用9万", "3"),
                                        ("费用9万", "9"), ("费用9万", "0.09")])
def test_a_quantity_remark_reads_as_on_main(text, first, place):
    raw, suffix, _ = material(text, place, first_amount=first)
    assert booked(raw, suffix) == booked(raw, suffix, reading=False)


# Real-case review of eca0e51: addresses, masks, dates and codes in record rows state nothing; on a record
# row an English scale or a ratio needs an amount word (or 单位, 口径) beside it.
@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text", ["IP: 10.1.2.3 MAC: A1-B2-C3-D4-E5-F6", "2408:8456:abcd::1", "卡号6222****1234转入",
                                  "尾号**1234", "POS消费 12/31", "编号A/12", "设备号:ab12-99 终端:7788"])
def test_addresses_masks_and_codes_keep_every_row(text, place):
    check(text, "1", "raw", place)


@pytest.mark.parametrize("text,factor", [("金额*100", "100"), ("金额/100", ".01"), ("原值÷100", ".01"),
                                          ("AllAmountsInMillions", "1000000"), ("导出金额按原值的1/100显示", "100")])
def test_ratios_beside_an_amount_word_keep_the_region(text, factor):
    check(text, factor, "held", "note")
    check(text, factor, "held", "summary")


# Advisor's review of eca0e51 (B1, B2, H1 to H5, M1 to M4), synthetic forms of each finding.
@pytest.mark.parametrize("text,where,first", [
    ("本行凭证1格1万元", "note", "2"),            # B1: the former cue and a number
    ("每格1万元", "note", "10000"),              # B2: a scope word and a scale, even at the row's own amount
    ("每格1万元", "summary", "10000"),
    ("数值按小数点左移两位", "note", "2"),         # H1: 数值, 小数点
    ("导出流水小数点右移2位", "summary", "2"),
    ("金额为美元", "note", "2"),
    ("unit: thousand", "note", "2"),            # H2: English assigning words
    ("uom=k", "note", "2"),
    ("amounts in 1000", "note", "2"),
    ("金额以fen计", "note", "2"),
    ("金额比例1:100", "note", "2"),               # H3: a ratio is no clock time
    ("factor=100", "footer", "2"),              # H4: a measure key keeps its number
    ("系数:100", "footer", "2"),
    ("倍率=100", "note", "2"),
    ("本表币种美元", "footer", "2"),               # H5: a currency with a scope on a line with no transaction
    ("折算为美元列示", "footer", "2"),
    ("万美元", "footer", "2"),
    ("USD'000", "footer", "2"),
    ("USD mn", "footer", "2"),
    ("港币万元", "footer", "2"),
    ("x100", "footer", "2"),                    # M1: a ratio alone after the records
    ("÷100", "footer", "2"),
    ("/100", "footer", "2"),
    ("1%", "footer", "2"),
    ("缩小100倍", "footer", "2"),
    ("百分之一", "footer", "2"),
    ("万块", "footer", "2"),                      # M2: 块 is a unit
    ("=金额*100", "note", "2"),                   # M3: text beginning with = is read like any text
])
def test_advisor_findings_keep_the_region(text, where, first):
    raw, suffix, _ = material(text, where, first_amount=first)
    assert booked(raw, suffix) == {}, (text, where)


@pytest.mark.parametrize("place", ["note", "summary", "extra"])
@pytest.mark.parametrize("text", ["万", "K", "分", "数字货币充值", "汇率1:7.1"])
def test_one_character_or_a_named_phrase_on_a_record_row_states_nothing(text, place):
    """M4: a lone scale character, 数字货币 or an exchange rate on a record row is no statement (as on main)."""
    raw, suffix, _ = material(text, place)
    assert booked(raw, suffix) == booked(raw, suffix, reading=False)


@pytest.mark.parametrize("text,where,first", [("本行凭证1格1万元", "note", "2"), ("每格1万元", "note", "10000"),
                                              ("amounts in 1000", "note", "2"), ("万美元", "footer", "2"),
                                              ("x100", "footer", "2")])
def test_advisor_findings_through_v1(client, make_case, text, where, first):
    raw, suffix, _ = material(text, where, first_amount=first)
    cid = make_case(f"R1 advisor {text}")
    view = preview(client, cid, raw, "synthetic" + suffix)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


# Advisor's review of eca0e51, as transcribed (advisor/2026-12-10-R1-eca0e513-顾问复核要点.md).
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
def test_review_of_eca0e51_keeps_the_region(text, where, first):
    raw, suffix, _ = material(text, where, first_amount=first)
    assert booked(raw, suffix) == {}, (text, where, booked(raw, suffix))


@pytest.mark.parametrize("text,second", [("换算比例：", "1:100"), ("倍率", "100"), ("原值", "÷100"), ("每格", "1万元")])
def test_review_two_cell_footers_keep_the_region(text, second):
    raw, suffix, _ = material(text, "footer_pair", second)
    assert booked(raw, suffix) == {}


@pytest.mark.parametrize("text", ["M", "K", "W", "万", "千", "百", "分", "角", "数字货币", "汇率1:7.1"])
def test_review_m4_a_lone_character_in_an_unmapped_column_reads_as_main(text):
    raw, suffix, _ = material(text, "blank_column")
    assert booked(raw, suffix) == booked(raw, suffix, reading=False)


# Real-case review of e40169b: code strings (parameters, e-mail-like runs, order numbers) are set aside
# before WA; scale statements stay.
@pytest.mark.parametrize("place", RECORD)
@pytest.mark.parametrize("text", ["ref=202612100000123456@bank", "id=12345678abc9", "货款20261210-01-AB12", "12345-67-ab8",
                                  "备注：以账户余额为主 abcde=123456789012345678@abc"])
def test_code_strings_do_not_block_a_narrative(text, place):
    check(text, "1", "raw", place)


@pytest.mark.parametrize("text", ["Unit: 10000", "金额=10000", "amt x 1000", "金额1e4", "USD'000", "金额x100", "10k",
                                  "金额比例1:100"])
def test_code_stripping_keeps_scale_statements(text):
    from app import unit_suspicion
    assert not unit_suspicion.wa(text)


# Real-case review of f40aac2: 每 and 各 reach the table only before a structure or measure noun.
@pytest.mark.parametrize("text,first", [("每栏100元", "100"), ("每格1万元", "10000"), ("各格1万元", "10000"),
                                        ("每行代表1万元", "10000"), ("每笔100元", "100")])
def test_each_cell_or_column_with_a_quantity_keeps_the_region(text, first):
    for place in RECORD:
        check(text, "1", "held", place, first_amount=first)


@pytest.mark.parametrize("place", RECORD)
@pytest.mark.parametrize("text", ["每个站点服务费300元", "每人补贴500元", "每月租金2000元", "各个网点手续费5元"])
def test_each_person_month_or_site_with_a_quantity_is_no_statement(text, place):
    check(text, "1", "raw", place)
