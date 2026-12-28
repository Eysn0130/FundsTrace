"""A currency the table writes outside a recognized currency column never becomes CNY.

The maintainer rule (2026-12-02) stays: a currency stated in the table is
followed, and a table without one, or a blank currency cell, is CNY. These
regressions cover statements the reader used to miss: a traditional or
symbol currency column (交易幣別, 外币符号), the currency format of a mapped
Excel amount cell, a unit or payment statement before the table (Unit: USD,
所有款项均以美元支付) and a label listing CNY with a foreign currency joined by
及, 和 or 与. None of these rows becomes CNY; an ordinary CNY table, a blank cell
and a name that merely contains a currency word keep booking CNY.

Coordinator's ruling of 2026-12-24 (unit-statement-reading-v4): a table without a
currency column that names a foreign currency elsewhere counts its rows, in no
currency, and asks once; before, those rows stayed pending. Where a currency
column says otherwise the row stays pending as it did.

All data is synthetic and every upload goes through the public v1 import API.
"""
import io

import pytest

from app import table_import
from test_cross_source_support import funds, register

HEAD = ["交易时间", "付款账号", "收款账号", "交易金额"]
FIRST = ["2026-01-02 10:00:00", "SYN-PAYER-0001", "SYN-PAYEE-0002", "12.34"]
SECOND = ["2026-01-02 11:00:00", "SYN-PAYER-0001", "SYN-PAYEE-0002", "5.00"]
CNY_5 = (1, [{"currency": "CNY", "amount": "5.00"}])
CNY_1234 = (1, [{"currency": "CNY", "amount": "12.34"}])
OPEN_1234 = (1, [{"currency": "", "amount": "12.34"}])
DEFAULT_BASIS = "沿用普通表格历史默认币种CNY；来源未提供币种"
BLANK_BASIS = "原表币种栏本行为空，按人民币计"


def _encode(rows, suffix, formats=None):
    """CSV text, or an openpyxl workbook whose cells may carry a number format.

    formats maps a 1-based (row, column) to (number value, number format).
    """
    if suffix == ".csv":
        return "\n".join(",".join(row) for row in rows).encode() + b"\n"
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    for (row, column), (value, number_format) in (formats or {}).items():
        cell = sheet.cell(row=row, column=column)
        cell.value = value
        cell.number_format = number_format
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _movements(source):
    return [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]


# Item 3: a traditional or symbol currency column is read on its row.

@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_traditional_currency_column_stating_hkd_never_books_cny(client, make_case, suffix):
    cid = make_case("Synthetic traditional currency column")
    rows = [[*HEAD, "交易幣別"], [*FIRST, "港幣"], [*SECOND, "人民币"]]
    source = register(client, cid, ("plain" + suffix, _encode(rows, suffix)))
    held, booked = _movements(source)
    assert (held["disposition"], held["reason_code"]) == ("unresolved", "invalid_currency")
    assert held["details"]["reason"] == "原表第 5 列像币种栏，现有依据无法核实，金额待核。"
    assert (booked["reason_code"], booked["details"]["currency_basis"]) == (
        "transaction_valid", "原表类币种栏本行写明人民币，按人民币计")
    assert funds(client, cid) == CNY_5


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_yen_sign_cell_beside_a_foreign_symbol_column_stays_pending(client, make_case, suffix):
    cid = make_case("Synthetic yen sign beside a euro symbol")
    rows = [[*HEAD, "币种", "外币符号"], [*FIRST, "¥", "€"], [*SECOND, "¥", ""]]
    source = register(client, cid, ("plain" + suffix, _encode(rows, suffix)))
    held, booked = _movements(source)
    assert (held["disposition"], held["reason_code"]) == ("unresolved", "invalid_currency")
    assert held["details"]["reason"] == "原表第 6 列像币种栏，现有依据无法核实，金额待核。"
    assert (booked["reason_code"], booked["details"]["currency_basis"]) == (
        "transaction_valid", "原表币种栏本行写¥，按人民币计")
    assert funds(client, cid) == CNY_5


# Item 4: the currency format of a mapped Excel amount cell.

def test_an_amount_cell_formatted_in_euro_never_books_cny(client, make_case):
    cid = make_case("Synthetic euro amount format")
    rows = [HEAD, FIRST[:3], SECOND[:3]]
    blob = _encode(rows, ".xlsx", {(2, 4): (12.34, "[$€-407]#,##0.00"), (3, 4): (5, "General")})
    source = register(client, cid, ("plain.xlsx", blob))
    euro, booked = _movements(source)
    assert (euro["disposition"], euro["reason_code"]) == ("imported", "transaction_valid")
    assert euro["details"]["reason"] == "原表第 4 列本行金额格的显示格式写有非人民币币种，本行照常计入，币种待定。"
    assert (booked["reason_code"], booked["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == (2, [{"currency": "", "amount": "12.34"}, *CNY_5[1]])


# Item 5: a unit or payment statement before a table without a currency column.

@pytest.mark.parametrize("cover", ["Unit: USD", "所有款项均以美元支付", "除另有注明外均按美元表示"])
def test_a_unit_or_payment_statement_withholds_the_cny_default(client, make_case, cover):
    cid = make_case("Synthetic unit statement")
    source = register(client, cid, ("plain.csv", _encode([[cover], HEAD, FIRST], ".csv")))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["reason"] == "原表第 1 行的币种说明不能确认为人民币，本行照常计入，币种待定。"
    assert funds(client, cid) == OPEN_1234


# Item 6: a label listing CNY and a foreign currency joined by a conjunction.

@pytest.mark.parametrize("cover", ["币种：人民币及美元", "币种：美元及人民币", "币种：人民币和美元", "币种：人民币与港币"])
def test_a_label_joining_cny_and_a_foreign_currency_holds_a_blank_cell(client, make_case, cover):
    cid = make_case("Synthetic joined currency label")
    source = register(client, cid, ("plain.csv", _encode([[cover], [*HEAD, "币种"], [*FIRST, ""]], ".csv")))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"]) == ("unresolved", "invalid_currency")
    assert row["details"]["reason"] == "表前第 1 行写明的币种与原列不一致，金额待核。"
    assert funds(client, cid)[0] == 0


# Item 3, continued: other traditional and sign headings, and what still books CNY.

@pytest.mark.parametrize("heading", ["幣別", "幣種", "交易幣種", "貨幣", "貨幣名稱", "幣別代碼", "外币符号", "货币符号", "币符",
                                     "外币名称"])
def test_traditional_and_sign_currency_headings_read_as_currency_columns(heading):
    assert table_import._currency_heading(table_import._norm(heading))


@pytest.mark.parametrize("heading", ["金额符号", "符号", "交易金額", "外币金额", "摘要", "户名"])
def test_sign_and_amount_headings_are_not_currency_columns(heading):
    assert not table_import._currency_heading(table_import._norm(heading))


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("heading,value,basis", [
    ("交易幣別", "人民幣", "原表类币种栏本行写明人民币，按人民币计"),
    ("交易幣別", "人民币", "原表类币种栏本行写明人民币，按人民币计"),
    ("交易幣別", "RMB", "原表类币种栏本行写明人民币，按人民币计"),
    ("交易幣別", "", BLANK_BASIS),
    ("外币符号", "¥", "原表币种栏本行写¥，按人民币计"),
    ("外币符号", "", BLANK_BASIS)])
def test_a_traditional_or_sign_column_stating_cny_or_blank_books_cny(client, make_case, suffix, heading, value, basis):
    cid = make_case(f"Synthetic CNY in {heading}")
    source = register(client, cid, ("plain" + suffix, _encode([[*HEAD, heading], [*FIRST, value]], suffix)))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"], row["details"]["currency_basis"]) == (
        "imported", "transaction_valid", basis)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("heading,value", [("外币符号", "$"), ("币符", "£"), ("交易幣別", "新臺幣")])
def test_a_traditional_or_sign_column_stating_another_currency_stays_pending(client, make_case, heading, value):
    cid = make_case(f"Synthetic foreign in {heading}")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, heading], [*FIRST, value]], ".csv")))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"]) == ("unresolved", "invalid_currency")
    assert row["details"]["reason"] == "原表第 5 列像币种栏，现有依据无法核实，金额待核。"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("heading,value", [("幣種", "美元"), ("貨幣名稱", "USD")])
def test_a_traditional_column_naming_a_currency_books_that_currency(client, make_case, heading, value):
    cid = make_case(f"Synthetic foreign in {heading}")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, heading], [*FIRST, value]], ".csv")))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    items = client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()["items"]
    assert [item["currency"] for item in items] == ["USD"]


def test_a_blank_bound_cell_yields_to_a_traditional_column_of_its_row(client, make_case):
    cid = make_case("Synthetic blank cell beside 交易幣別")
    rows = [[*HEAD, "币种", "交易幣別"], [*FIRST, "", "港幣"], [*SECOND, "", ""]]
    source = register(client, cid, ("plain.csv", _encode(rows, ".csv")))
    held, booked = _movements(source)
    assert (held["reason_code"], held["details"]["reason"]) == (
        "invalid_currency", "原表第 6 列像币种栏，现有依据无法核实，金额待核。")
    assert (booked["reason_code"], booked["details"]["currency_basis"]) == ("transaction_valid", BLANK_BASIS)
    assert funds(client, cid) == CNY_5



# Item 3, continued: a traditional label before the table reads as its simplified form.

def test_without_a_currency_column_a_traditional_label_naming_usd_withholds_cny(client, make_case):
    cid = make_case("Synthetic traditional label USD")
    source = register(client, cid, ("plain.csv", _encode([["幣別：美元"], HEAD, FIRST], ".csv")))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["reason"] == "原表第 1 行的币种说明不能确认为人民币，本行照常计入，币种待定。"
    assert funds(client, cid) == OPEN_1234


def test_without_a_currency_column_a_traditional_label_naming_cny_keeps_the_default(client, make_case):
    cid = make_case("Synthetic traditional label CNY")
    source = register(client, cid, ("plain.csv", _encode([["幣別：人民幣"], HEAD, FIRST], ".csv")))
    [row] = _movements(source)
    assert (row["disposition"], row["reason_code"], row["details"]["currency_basis"]) == (
        "imported", "transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("traditional,simplified", [
    ("幣種：港幣", "币种：港币"), ("貨幣：全部", "货币：全部"), ("幣別,美元", "币别,美元"), ("幣種,人民幣", "币种,人民币"),
    ("幣種：人民幣及美元", "币种：人民币及美元"), ("幣種說明：見附表", "币种说明：见附表"),
    ("數字貨幣錢包明細", "数字货币钱包明细"), ("數字貨幣：USDT", "数字货币：USDT"), ("貨幣基金申購", "货币基金申购"),
    ("虛擬貨幣兌換記錄", "虚拟货币兑换记录"), ("貨幣資金：1,000.00", "货币资金：1,000.00")])
@pytest.mark.parametrize("currency_cell", [None, ""])
def test_a_traditional_label_reads_as_its_simplified_form(client, make_case, traditional, simplified, currency_cell):
    # Two-level reading (币别,美元) and the compound words (币种说明, 数字货币,
    # 货币基金) included, with or without a blank currency cell under it.
    outcomes = []
    for cover in (traditional, simplified):
        cid = make_case(f"Synthetic label {cover}")
        table = [HEAD, FIRST] if currency_cell is None else [[*HEAD, "币种"], [*FIRST, currency_cell]]
        source = register(client, cid, ("plain.csv", _encode([cover.split(","), *table], ".csv")))
        outcomes.append(([(row["reason_code"], row["details"].get("reason")) for row in _movements(source)],
                         funds(client, cid)))
    assert outcomes[0] == outcomes[1]


# Item 3, continued: every closed list and label reads its traditional form as the simplified one.

TRADITIONAL_PAIRS = [
    # Currency labels, their tails and compound words.
    ("幣種：歐元", "币种：欧元"), ("幣別：英鎊", "币别：英镑"), ("貨幣：韓元", "货币：韩元"), ("原幣：新臺幣", "原币：新台币"),
    ("幣種名稱：日圓", "币种名称：日圆"), ("貨幣代碼：USD", "货币代码：USD"), ("幣別類型：港幣", "币别类型：港币"),
    ("貨幣單位：美元", "货币单位：美元"), ("幣種符號：€", "币种符号：€"), ("幣種說明：見附表", "币种说明：见附表"),
    ("貨幣兌換：美元", "货币兑换：美元"), ("貨幣兌換服務", "货币兑换服务"), ("貨幣基金：美元", "货币基金：美元"),
    ("貨幣資金：美元", "货币资金：美元"), ("貨幣市場：美元", "货币市场：美元"), ("某某貨幣市場基金", "某某货币市场基金"),
    ("數字貨幣：USDT", "数字货币：USDT"), ("數字貨幣錢包明細", "数字货币钱包明细"), ("虛擬貨幣名稱：USDT", "虚拟货币名称：USDT"),
    # Account-kind labels.
    ("賬戶類型：歐元活期", "账户类型：欧元活期"), ("帳戶類別：美元活期", "帐户类别：美元活期"),
    ("賬戶性質：港幣定期", "账户性质：港币定期"), ("賬戶種類：英鎊儲蓄", "账户种类：英镑储蓄"),
    # Qualifiers, the closed list and several currencies.
    ("幣種：人民幣（現鈔）", "币种：人民币（现钞）"), ("幣別：人民幣 現匯", "币别：人民币 现汇"), ("幣種：人民幣鈔戶", "币种：人民币钞户"),
    ("幣種：人民幣匯戶", "币种：人民币汇户"), ("幣種：人民幣鈔匯", "币种：人民币钞汇"), ("幣種：本幣", "币种：本币"),
    ("幣種：現匯", "币种：现汇"), ("幣種：人民幣元", "币种：人民币元"), ("幣種：全部", "币种：全部"), ("幣種：多幣種", "币种：多币种"),
    ("幣種：本外幣", "币种：本外币"), ("幣別：人民幣及歐元", "币别：人民币及欧元"), ("幣別：歐元與人民幣", "币别：欧元与人民币"),
    # Foreign names.
    *[(f"幣種：{trad}", f"币种：{simp}") for trad, simp in (
        ("澳門元", "澳门元"), ("澳門幣", "澳门币"), ("澳幣", "澳币"), ("盧布", "卢布"), ("盧比", "卢比"), ("泰銖", "泰铢"),
        ("韓幣", "韩币"), ("臺幣", "台币"), ("蘭特", "兰特"), ("茲羅提", "兹罗提"), ("澳大利亞元", "澳大利亚元"),
        ("俄羅斯盧布", "俄罗斯卢布"), ("菲律賓比索", "菲律宾比索"), ("馬來西亞林吉特", "马来西亚林吉特"), ("泰國銖", "泰国铢"),
        ("韓國元", "韩国元"), ("印尼盧比", "印尼卢比"), ("印度尼西亞盧比", "印度尼西亚卢比"), ("新臺灣元", "新台湾元"),
        ("澳門帕塔卡", "澳门帕塔卡"), ("巴西里亞爾", "巴西里亚尔"), ("巴西雷亞爾", "巴西雷亚尔"),
        ("以色列新謝克爾", "以色列新谢克尔"), ("丹麥克朗", "丹麦克朗"), ("沙特里亞爾", "沙特里亚尔"), ("阿聯酋迪拉姆", "阿联酋迪拉姆"),
        ("波蘭茲羅提", "波兰兹罗提"), ("南非蘭特", "南非兰特"), ("外幣", "外币"), ("新西蘭元", "新西兰元"), ("印度盧比", "印度卢比"))],
    # Account block labels beside or above a currency label.
    *[(f"幣別,{trad}", f"币别,{simp}") for trad, simp in (
        ("戶名", "户名"), ("賬號", "账号"), ("帳號", "帐号"), ("開戶行", "开户行"), ("開戶銀行", "开户银行"),
        ("證件號碼", "证件号码"), ("證件類型", "证件类型"), ("客戶名稱", "客户名称"), ("查詢期間", "查询期间"),
        ("最後交易時間", "最后交易时间"), ("銷戶日期", "销户日期"), ("賬戶狀態", "账户状态"), ("鈔匯標誌", "钞汇标志"),
        ("可用餘額", "可用余额"), ("備註", "备注"), ("卡號", "卡号"), ("開戶網點代碼", "开户网点代码"))],
    ("戶名,賬號,幣別,開戶行\n張三,SYN-A,,某支行", "户名,账号,币别,开户行\n张三,SYN-A,,某支行"),
    ("戶名,賬號,幣別\n張三,SYN-A,歐元", "户名,账号,币别\n张三,SYN-A,欧元"),
]


def _rows(text):
    return [line.split(",") for line in text.split("\n")]


@pytest.mark.parametrize("traditional,simplified", TRADITIONAL_PAIRS)
def test_a_traditional_note_reads_as_its_simplified_form(traditional, simplified):
    for reading in (table_import._preamble_withholds_cny, table_import._preamble_foreign_currency,
                    table_import._yen_note_row):
        assert reading(_rows(traditional)) == reading(_rows(simplified))
    note = [table_import._note_row(row) is not None for row in _rows(traditional)]
    assert note == [table_import._note_row(row) is not None for row in _rows(simplified)]


@pytest.mark.parametrize("traditional,simplified", [
    ("交易幣別", "交易币别"), ("幣種名稱", "币种名称"), ("貨幣代碼", "货币代码"), ("幣別代號", "币别代号"), ("幣種碼", "币种码"),
    ("幣種類型", "币种类型"), ("貨幣種類", "货币种类"), ("幣種簡稱", "币种简称"), ("貨幣單位", "货币单位"), ("幣種符號", "币种符号"),
    ("交易金額幣別", "交易金额币别"), ("貨幣匯率", "货币汇率"), ("幣別匯率", "币别汇率"), ("轉入貨幣金額", "转入货币金额"),
    ("原幣名稱", "原币名称")])
def test_a_traditional_heading_reads_as_its_simplified_form(traditional, simplified):
    norm = table_import._norm
    assert table_import._currency_heading(norm(traditional)) == table_import._currency_heading(norm(simplified))


@pytest.mark.parametrize("value", ["人民幣", "人民幣 現鈔", "人民幣（現匯）", "人民幣元", "港幣", "歐元", "人民幣及歐元"])
def test_a_traditional_currency_like_cell_reads_as_its_simplified_form(value):
    simplified = value.translate(str.maketrans("幣現鈔匯歐", "币现钞汇欧"))
    assert table_import._cny_words(value) == table_import._cny_words(simplified)


@pytest.mark.parametrize("cover", ["戶名,賬號,幣別,開戶行\n張三,SYN-A,,某支行", "幣別,帳號\n,SYN-A", "幣種：人民幣（現鈔）",
                                   "幣別：人民幣 現匯", "鈔匯標誌：現鈔"])
def test_a_traditional_account_block_or_qualifier_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic traditional block")
    rows = _rows(cover)
    width = max(len(HEAD), *(len(row) for row in rows))
    padded = [[*row, *[""] * (width - len(row))] for row in [*rows, HEAD, FIRST]]
    source = register(client, cid, ("plain.csv", _encode(padded, ".csv")))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("heading", ["貨幣匯率", "幣別匯率"])
def test_a_traditional_rate_column_is_not_a_currency_column(client, make_case, heading):
    cid = make_case("Synthetic traditional rate column")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, heading], [*FIRST, "1.00"]], ".csv")))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("cover,reason", [
    ("幣別：歐元", "表前第 1 行写明的币种与原列不一致，金额待核。"),
    ("幣別：英鎊", "表前第 1 行写明的币种与原列不一致，金额待核。"),
    ("幣別：韓元", "表前第 1 行写明的币种与原列不一致，金额待核。"),
    ("幣別：新臺幣", "表前第 1 行写明的币种与原列不一致，金额待核。"),
    ("幣別：人民幣及歐元", "表前第 1 行写明的币种与原列不一致，金额待核。")])
def test_a_traditional_preamble_holds_a_blank_currency_cell(client, make_case, cover, reason):
    cid = make_case("Synthetic traditional preamble over a blank cell")
    source = register(client, cid, ("plain.csv", _encode([[cover], [*HEAD, "币种"], [*FIRST, ""]], ".csv")))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["reason"]) == ("invalid_currency", reason)
    assert funds(client, cid)[0] == 0


def test_a_traditional_yen_note_holds_a_yen_sign_cell(client, make_case):
    cid = make_case("Synthetic traditional yen note")
    source = register(client, cid, ("plain.csv", _encode([["注：日圓帳戶"], [*HEAD, "币种"], [*FIRST, "¥"]], ".csv")))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["reason"]) == (
        "invalid_currency", "表前第 1 行写明的币种与原列不一致，金额待核。")
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("value", ["人民幣", "人民幣元"])
def test_a_bound_currency_cell_written_in_traditional_cny_books_cny(client, make_case, value):
    cid = make_case("Synthetic bound traditional CNY")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, "币种"], [*FIRST, value]], ".csv")))
    [row] = _movements(source)
    assert row["reason_code"] == "transaction_valid"
    assert funds(client, cid) == CNY_1234


def test_a_bound_currency_cell_written_as_hkd_in_traditional_is_hkd(client, make_case):
    cid = make_case("Synthetic bound traditional HKD")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, "币种"], [*FIRST, "港幣"]], ".csv")))
    [row] = _movements(source)
    assert row["reason_code"] == "transaction_valid"
    assert funds(client, cid) == (1, [{"currency": "HKD", "amount": CNY_1234[1][0]["amount"]}])


@pytest.mark.parametrize("heading", ["外币符号", "外币名称", "外币代码", "币符"])
@pytest.mark.parametrize("value", ["无", "無", "-", "—", "156", ""])
def test_a_foreign_sign_column_with_a_placeholder_books_cny(client, make_case, heading, value):
    cid = make_case("Synthetic placeholder in a sign column")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, heading], [*FIRST, value]], ".csv")))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", BLANK_BASIS)
    assert funds(client, cid) == CNY_1234


def test_a_placeholder_in_an_established_currency_like_column_still_holds(client, make_case):
    # Only the newly read sign and name columns take a placeholder as blank.
    cid = make_case("Synthetic placeholder in 币种名称")
    source = register(client, cid, ("plain.csv", _encode([[*HEAD, "币种名称"], [*FIRST, "-"]], ".csv")))
    [row] = _movements(source)
    assert row["reason_code"] == "invalid_currency"
    assert funds(client, cid)[0] == 0

# Item 4, continued: which formats show another currency, and the rows they bear on.

@pytest.mark.parametrize("number_format,held", [("[$€-407]#,##0.00", True), ("£#,##0.00", True), ('"¥"#,##0.00', False)])
def test_an_xls_amount_format_is_read_as_in_xlsx(client, make_case, number_format, held):
    from xls_fixtures import Cell, workbook
    cid = make_case("Synthetic XLS amount format")
    blob = workbook([("Sheet1", [HEAD, [*FIRST[:3], Cell(12.34, number_format)], [*SECOND[:3], Cell(5, "General")]])])
    source = register(client, cid, ("plain.xls", blob))
    first, second = _movements(source)
    assert second["reason_code"] == "transaction_valid"
    if held:
        assert (first["reason_code"], first["details"]["reason"]) == (
            "transaction_valid", "原表第 4 列本行金额格的显示格式写有非人民币币种，本行照常计入，币种待定。")
        assert funds(client, cid) == (2, [{"currency": "", "amount": "12.34"}, *CNY_5[1]])
    else:
        assert first["reason_code"] == "transaction_valid"
        assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "17.34"}])

@pytest.mark.parametrize("number_format", [
    "[$€-407]#,##0.00", "[$€-x-euro2] #,##0.00", "[$USD] #,##0.00", "[$$-409]#,##0.00", "[$US$-409]#,##0.00",
    '"US$"#,##0.00', "£#,##0.00", "\\€#,##0.00", "_($* #,##0.00_)", "$#,##0.00", '"$"#,##0.00',
    "$#,##0.00_);($#,##0.00);0.00", "[$¥-411]#,##0.00", '#,##0.00"美元"', '#,##0.00" HKD"', "[$₩-412]#,##0",
    '"¥"#,##0.00;"$"#,##0.00', "[$HK$-C04]#,##0.00"])
def test_an_amount_format_showing_another_currency_is_read(number_format):
    assert table_import._format_names_other_currency(number_format)


@pytest.mark.parametrize("number_format", [
    "General", "0.00", "#,##0.00", "#,##0.00_ ", "#,##0.00;[Red]-#,##0.00", "¥#,##0.00;¥\\-#,##0.00",
    '"¥"#,##0.00', "￥#,##0.00", "[$¥-804]#,##0.00", '#,##0.00"元"', "#,##0.00\\元", "[$-409]#,##0.00",
    "[$-804]#,##0.00", '_ "¥"* #,##0.00_ ;_ "¥"* \\-#,##0.00_ ;_ "¥"* "-"??_ ;_ @_ ', "[DBNum1][$-804]General",
    "[>=10000]#,##0.00;0.00", '#,##0.00"人民币"', "0.00%", '_ * #,##0.00_ ;_ * -#,##0.00_ ;_ * "-"??_ ;_ @_ ',
    "_ ￥* #,##0.00_ ;_ ￥* -#,##0.00_ ", "[$RMB] #,##0.00", "[$CNY] #,##0.00"])
def test_an_amount_format_without_another_currency_is_not(number_format):
    assert not table_import._format_names_other_currency(number_format)


BUILTIN_CURRENCY_IDS = (5, 6, 7, 8, 42, 44)


def _builtin_strings():
    from openpyxl.styles.numbers import BUILTIN_FORMATS
    from xlrd.formatting import std_format_strings
    return [*(BUILTIN_FORMATS[i] for i in BUILTIN_CURRENCY_IDS), *(std_format_strings[i] for i in BUILTIN_CURRENCY_IDS)]


@pytest.mark.parametrize("number_format", _builtin_strings())
def test_a_builtin_currency_format_filled_in_by_the_reader_is_not_read(number_format):
    # The workbook names only the number (5-8, 42, 44); Excel shows the
    # locale's currency there (¥ in Chinese Windows), so the $ the reader fills
    # in is no statement.
    assert not table_import._format_names_other_currency(number_format)


def test_the_builtin_currency_strings_are_exactly_the_readers_ones():
    assert table_import._BUILTIN_CURRENCY_FORMATS == frozenset(_builtin_strings())


@pytest.mark.parametrize("builtin", [7, 44])
def test_an_xlsx_amount_with_a_builtin_currency_format_books_cny(client, make_case, builtin):
    import zipfile
    from openpyxl.styles.numbers import BUILTIN_FORMATS
    cid = make_case("Synthetic builtin currency format")
    blob = _encode([HEAD, FIRST[:3]], ".xlsx", {(2, 4): (12.34, BUILTIN_FORMATS[builtin])})
    with zipfile.ZipFile(io.BytesIO(blob)) as book:
        styles = book.read("xl/styles.xml")
    assert b"$" not in styles and f'numFmtId="{builtin}"'.encode() in styles
    source = register(client, cid, ("plain.xlsx", blob))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("builtin", [7, 44])
def test_an_xls_amount_with_a_builtin_currency_format_books_cny(client, make_case, builtin):
    from xlwt.Style import StyleCollection
    from xls_fixtures import Cell, workbook
    cid = make_case("Synthetic XLS builtin currency format")
    # xlwt writes these strings as the built-in number only, with no FORMAT record.
    written = StyleCollection._std_num_fmt_list[builtin if builtin < 23 else builtin - 37 + 23]
    blob = workbook([("Sheet1", [HEAD, [*FIRST[:3], Cell(12.34, written)]])])
    assert b"$" not in blob
    source = register(client, cid, ("plain.xls", blob))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("number_format", ["$#,##0.00", "[$$-409]#,##0.00"])
def test_an_xlsx_amount_with_a_written_dollar_format_is_in_no_currency(client, make_case, number_format):
    cid = make_case("Synthetic written dollar format")
    blob = _encode([HEAD, FIRST[:3]], ".xlsx", {(2, 4): (12.34, number_format)})
    source = register(client, cid, ("plain.xlsx", blob))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["reason"]) == (
        "transaction_valid", "原表第 4 列本行金额格的显示格式写有非人民币币种，本行照常计入，币种待定。")
    assert funds(client, cid) == OPEN_1234


@pytest.mark.parametrize("cell,held", [("", True), ("人民币", False)])
def test_an_amount_format_bears_on_a_blank_currency_like_column_only(client, make_case, cell, held):
    cid = make_case("Synthetic euro format beside an unbound currency column")
    blob = _encode([[*HEAD, "币种名称"], [*FIRST[:3], "", cell]], ".xlsx", {(2, 4): (12.34, "[$€-407]#,##0.00")})
    source = register(client, cid, ("plain.xlsx", blob))
    [row] = _movements(source)
    if held:
        assert (row["reason_code"], row["details"]["reason"]) == (
            "invalid_currency", "原表第 4 列本行金额格的显示格式写有非人民币币种，金额待核。")
        assert funds(client, cid)[0] == 0
    else:
        assert (row["reason_code"], row["details"]["currency_basis"]) == (
            "transaction_valid", "原表类币种栏本行写明人民币，按人民币计")
        assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("number_format", ["¥#,##0.00", '"¥"#,##0.00', "[$¥-804]#,##0.00", '#,##0.00"元"',
                                           "#,##0.00;[Red]-#,##0.00"])
def test_a_cny_or_plain_amount_format_keeps_the_default(client, make_case, number_format):
    cid = make_case("Synthetic CNY amount format")
    blob = _encode([HEAD, FIRST[:3]], ".xlsx", {(2, 4): (12.34, number_format)})
    source = register(client, cid, ("plain.xlsx", blob))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("cell,expected", [
    ("", ("invalid_currency", None)), ("¥", ("invalid_currency", None)),
    # A currency written out in its column is followed; the format does not override it.
    ("人民币", ("transaction_valid", [{"currency": "CNY", "amount": "12.34"}])),
    ("USD", ("transaction_valid", [{"currency": "USD", "amount": "12.34"}]))])
def test_an_amount_format_bears_on_a_blank_or_yen_currency_cell_only(client, make_case, cell, expected):
    cid = make_case("Synthetic euro format beside a currency cell")
    blob = _encode([[*HEAD, "币种"], [*FIRST[:3], "", cell]], ".xlsx", {(2, 4): (12.34, "[$€-407]#,##0.00")})
    source = register(client, cid, ("plain.xlsx", blob))
    [row] = _movements(source)
    reason, totals = expected
    assert row["reason_code"] == reason
    if totals is None:
        assert row["details"]["reason"] == "原表第 4 列本行金额格的显示格式写有非人民币币种，金额待核。"
        assert funds(client, cid)[0] == 0
    else:
        assert funds(client, cid) == (1, totals)


def test_a_balance_cell_formatted_in_dollars_holds_the_default_too(client, make_case):
    cid = make_case("Synthetic dollar balance format")
    head = ["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "余额"]
    row = ["2026-01-02 10:00:00", "SYN-OWN-0001", "SYN-OTHER-0002", "借", "", ""]
    blob = _encode([head, row], ".xlsx", {(2, 5): (1.03, "#,##0.00"), (2, 6): (98.97, "[$$-409]#,##0.00")})
    source = register(client, cid, ("ledger.xlsx", blob))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["reason"]) == (
        "transaction_valid", "原表第 6 列本行金额格的显示格式写有非人民币币种，本行照常计入，币种待定。")
    assert funds(client, cid) == (1, [{"currency": "", "amount": "1.03"}])


@pytest.mark.parametrize("bound", [True, False])
def test_the_layout_trial_reads_an_amount_format_as_the_parser_does(client, make_case, bound):
    from test_import_layout_review import FIELDS, region, setup_review
    cid = make_case("Synthetic trial amount format")
    head = ["发生时点", "已调单账户", "对方账号", "交易金额", "收付标志", "交易币种"]
    rows = [head, ["2026-01-01 10:00:00", "SYN-A", "SYN-B", "", "出", ""],
            ["2026-01-01 10:05:00", "SYN-A", "SYN-C", "", "入", ""]]
    blob = _encode(rows, ".xlsx", {(2, 4): (100.25, "[$€-407]#,##0.00"), (3, 4): (22.5, "#,##0.00")})
    _, url, revision = setup_review(client, cid, blob, "synthetic.xlsx")
    fields = FIELDS if bound else {key: value for key, value in FIELDS.items() if key != "currency"}
    response = client.post(url + "/dry-run", json={**revision, "regions": [
        region("worksheets/0001", header=1, last=3, fields=fields)]})
    assert response.status_code == 200, response.text
    held, booked = response.json()["regions"][0]["rows"]
    assert (held["preview"], held["reason"]) == (None, "invalid_currency")
    assert (booked["preview"]["amount"], booked["preview"]["currency"]) == ("22.50", "CNY")


# Item 5, continued: the column case, and statements that are not about the table's currency.

def test_a_unit_statement_holds_a_blank_currency_cell(client, make_case):
    cid = make_case("Synthetic unit statement over a blank cell")
    rows = [["Unit: USD"], [*HEAD, "币种"], [*FIRST, ""], [*SECOND, "人民币"]]
    source = register(client, cid, ("plain.csv", _encode(rows, ".csv")))
    held, written = _movements(source)
    assert (held["reason_code"], held["details"]["reason"]) == (
        "invalid_currency", "表前第 1 行写明的币种与原列不一致，金额待核。")
    # A single foreign currency also contradicts a cell written as CNY.
    assert written["reason_code"] == "invalid_currency"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cell", ["", "人民币"])
def test_a_payment_statement_contradicts_only_a_blank_currency_cell(client, make_case, cell):
    # 所有款项均以美元支付 says of no account that it is in dollars: a cell that
    # names its currency stands, a blank one is asked about.
    cid = make_case("Synthetic payment statement over a currency column")
    source = register(client, cid, ("plain.csv", _encode([["所有款项均以美元支付"], [*HEAD, "币种"], [*FIRST, cell]], ".csv")))
    [row] = _movements(source)
    assert row["reason_code"] == ("transaction_valid" if cell else "invalid_currency")
    assert funds(client, cid) == (CNY_1234 if cell else (0, []))


@pytest.mark.parametrize("cover", ["Unit: 元", "Unit: CNY", "单位：元", "所有款项均以人民币支付", "按美元汇率折算为人民币",
                                   "产品名称：某某美元货币基金", "户名：张福林", "李福林账户交易明细", "Business Unit: USD Desk",
                                   "本卡境外消费可以美元支付", "如以外币支付，按当日汇率折算人民币", "不以美元支付",
                                   "若以港币付款则另行通知"])
def test_a_statement_naming_no_foreign_currency_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic neutral statement")
    source = register(client, cid, ("plain.csv", _encode([[cover], HEAD, FIRST], ".csv")))
    [row] = _movements(source)
    assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("cell", ["Unit: USD", "Units = HKD", "所有款项均以美元支付", "除另有注明外均按美元表示",
                                  "本表以港币收付", "款项以 USD 付款"])
def test_a_unit_or_payment_statement_reads_as_a_currency_statement(cell):
    assert table_import._foreign_currency_statement().search(cell)


@pytest.mark.parametrize("cell", ["Unit: 元", "Business Unit Report", "按美元汇率折算为人民币", "以人民币支付",
                                  "本账户不办理美元业务", "某某美元货币基金", "Business Unit: USD Desk", "可以美元支付",
                                  "不以美元支付", "如以外币支付", "若以港币付款", "不得以美元支付", "如需以美元支付"])
def test_other_statements_do_not(cell):
    assert not table_import._foreign_currency_statement().search(cell)


# Item 6, continued: a written CNY cell, a single currency with its qualifiers, and the strict reading.

@pytest.mark.parametrize("value,level", [
    ("人民币及美元", "blank"), ("美元及人民币", "blank"), ("人民币和美元", "blank"), ("人民币与港币", "blank"),
    ("人民币以及美元", "blank"), ("人民币或美元", "blank"), ("CNY&USD", "blank"), ("人民币+美元", "blank"),
    ("美元及港币", "foreign"), ("人民币现钞及现汇", None), ("人民币", None), ("全部", None)])
def test_a_list_joined_by_a_conjunction_names_each_currency(value, level):
    assert table_import._stated_currency_level(value) == level


def test_a_joined_label_lets_a_cell_written_as_cny_book(client, make_case):
    cid = make_case("Synthetic joined label over a CNY cell")
    rows = [["币种：人民币及美元"], [*HEAD, "币种"], [*FIRST, "人民币"]]
    source = register(client, cid, ("plain.csv", _encode(rows, ".csv")))
    [row] = _movements(source)
    assert row["reason_code"] == "transaction_valid"
    assert funds(client, cid) == CNY_1234


@pytest.mark.parametrize("cover,booked", [("币种：人民币现钞及现汇", True), ("币种：人民幣", True),
                                          ("币种：人民币及美元", False), ("币种：人民币和港币", False)])
def test_without_a_currency_column_a_joined_label_passes_only_cny_with_its_qualifiers(client, make_case, cover, booked):
    cid = make_case("Synthetic joined label strict")
    source = register(client, cid, ("plain.csv", _encode([[cover], HEAD, FIRST], ".csv")))
    [row] = _movements(source)
    if booked:
        assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", DEFAULT_BASIS)
        assert funds(client, cid) == CNY_1234
    else:
        assert (row["reason_code"], row["details"]["reason"]) == (
            "transaction_valid", "原表第 1 行的币种说明不能确认为人民币，本行照常计入，币种待定。")
        assert funds(client, cid) == OPEN_1234


# Compatibility: a ready saved under interpretation 5, and a source booked by the old reading.

def _v5_carrier(kind):
    """A file whose one movement interpretation 5 booked as CNY and 6 holds."""
    if kind == "csv":
        return "plain.csv", _encode([["Unit: USD"], HEAD, FIRST], ".csv")
    if kind == "xlsx":
        return "plain.xlsx", _encode([HEAD, FIRST[:3]], ".xlsx", {(2, 4): (12.34, "[$€-407]#,##0.00")})
    if kind == "xls":
        from xls_fixtures import Cell, workbook
        return "plain.xls", workbook([("Sheet1", [HEAD, [*FIRST[:3], Cell(12.34, "[$€-407]#,##0.00")]])])
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("member.csv", _encode([["Unit: USD"], HEAD, FIRST], ".csv"))
    return "plain.zip", out.getvalue()


@pytest.mark.parametrize("kind", ["csv", "xlsx", "xls", "zip"])
def test_a_ready_saved_under_interpretation_5_asks_for_a_new_preview(client, database, make_case, kind):
    import json
    import time
    from app.services import imports
    cid = make_case(f"Synthetic currency interpretation 5 ready {kind}")
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": _v5_carrier(kind)})
    assert view.status_code == 200, view.text
    view = view.json()
    with database.transaction():
        [saved] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        persisted = json.loads(saved["request_json"])
        assert persisted[imports.SOURCE_CURRENCY_INTERPRETATION_KEY] == imports.SOURCE_CURRENCY_INTERPRETATION_VERSION == 7
        persisted[imports.SOURCE_CURRENCY_INTERPRETATION_KEY] = 5
        database.x("update import_sessions set request_json=? where import_id=?",
                   [json.dumps(persisted), view["import_id"]])
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    blocked = client.post(f"{base}/commit", json=body)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "preview_changed"
    assert funds(client, cid)[0] == 0
    current = client.post(f"{base}/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
    assert current.status_code == 200, current.text
    current = current.json()
    body = {"mode": current["mode"], "mapping": current["mapping"], "mark_accounts": []}
    if ready := current.get("ready_evidence") or current.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(f"{base}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done" and job["result"]["ok"] == 1
    assert funds(client, cid)[1][0]["currency"] == ""


def test_a_source_booked_by_the_old_reading_keeps_its_receipt_until_withdrawn(client, make_case, monkeypatch):
    from test_cross_source_support import withdraw
    cid = make_case("Synthetic old reading of Unit: USD")
    blob = _encode([["Unit: USD"], HEAD, FIRST], ".csv")
    # Interpretation 5 read no unit statement: stand in for it while the old source is booked.
    with monkeypatch.context() as old:
        old.setattr(table_import, "_preamble_withholds_cny", lambda rows: None)
        old.setattr(table_import, "currency_note_row", lambda rows, transactions: None)
        prior = register(client, cid, ("plain.csv", blob))
    assert [row["reason_code"] for row in _movements(prior)] == ["transaction_valid"]
    assert funds(client, cid) == CNY_1234
    # A new upload of the same bytes reads it anew, in no currency: another reading of
    # the same rows, which adds no payment. The old receipt is not reinterpreted.
    again = register(client, cid, ("plain.csv", blob))
    assert [row["reason_code"] for row in _movements(again)] == ["conflicting_field"]
    assert funds(client, cid) == CNY_1234
    assert withdraw(client, cid, prior) == 200
    # The second copy counts as it does in a case that never held the first: one payment, its currency still open.
    count, rows = funds(client, cid)[:2]
    assert (count, [row["currency"] for row in rows]) == (1, [""])
