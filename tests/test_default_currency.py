"""Default currency: a currency stated in the table is followed; a blank one is CNY.

A table without any currency column keeps the released CNY default, and the
record says so. Under a currency column, a blank cell of a movement row is
CNY too (maintainer rule, 2026-12-02), with its own recorded basis; it reads
as if the column said CNY, so a preamble naming one foreign currency, or
another currency-like column of the same row stating something else, still
withholds it. An unknown value never becomes CNY. Without a currency column,
a column that reads as a currency column but is not bound by this reader is
read on its row the same way: 人民币 or a blank cell reads as a CNY column,
anything else (货币名称 USD would otherwise be entered as 12.34 CNY) withholds
it. Without either, a note that uses a foreign currency name as a currency
(美元账户交易明细, not 户名：张福林 or 李福林账户) or whose currency label
cannot be read as CNY withholds the default.
"""
import time

import pytest

from test_cross_source_support import funds, register

HEAD = "交易时间,付款账号,收款账号,交易金额"
ROW = "2026-01-02 10:00:00,SYN-PAYER-0001,SYN-PAYEE-0002,12.34"


def test_table_without_currency_column_imports_as_cny_with_its_basis(client, make_case):
    cid = make_case("Synthetic no currency column")
    source = register(client, cid, ("plain.csv", f"{HEAD}\n{ROW}\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["currency_basis"] == "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


BLANK_BASIS = "原表币种栏本行为空，按人民币计"


def test_an_unknown_currency_value_never_becomes_cny(client, make_case):
    cid = make_case("Synthetic currency column XYZ")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},XYZ\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("heading", ["币种", "交易币种", "币种代码"])
def test_a_blank_currency_cell_is_cny_with_its_own_basis(client, make_case, heading):
    cid = make_case(f"Synthetic blank {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["currency_basis"] == BLANK_BASIS
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


def test_blank_and_stated_currencies_of_one_table_stay_apart(client, make_case):
    cid = make_case("Synthetic blank beside USD")
    other = "2026-01-02 11:00:00,SYN-PAYER-0003,SYN-PAYEE-0004,5.00"
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},\n{other},USD\n".encode()))
    assert [(row["reason_code"], row["details"].get("currency_basis")) for row in source["rows"].values()] == [
        ("transaction_valid", BLANK_BASIS), ("transaction_valid", None)]
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "12.34"}, {"currency": "USD", "amount": "5.00"}])


# Preamble labels whose value is not plainly CNY, including names beyond the
# parsed ones and numeric codes, in one cell or two.
NON_CNY_LABELS = ["币种:美元", "币种：USD", "Currency: GBP", "币种：韩元", "币种：泰铢", "币种：外币", "币种：840",
                  "币种,韩元", "币种：人民币/美元"]


@pytest.mark.parametrize("cover", NON_CNY_LABELS)
def test_a_preamble_naming_a_foreign_currency_withholds_a_blank_cell(client, make_case, cover):
    # The blank cell reads as a CNY column, which such a preamble contradicts.
    cid = make_case("Synthetic foreign preamble over blank cell")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD},币种\n{ROW},\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("unresolved", "invalid_currency")]
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("value,booked", [("USD", None), ("美元", None), ("XYZ", None), ("", "12.34"),
                                          ("人民币", "12.34"), ("CNY", "12.34")])
def test_another_currency_like_column_of_the_row_decides_a_blank_cell(client, make_case, value, booked):
    cid = make_case("Synthetic blank cell beside an account currency")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种,账户币种\n{ROW},,{value}\n".encode()))
    [row] = source["rows"].values()
    if booked:
        assert (row["reason_code"], row["details"]["currency_basis"]) == ("transaction_valid", BLANK_BASIS)
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": booked}])
    else:
        assert (row["disposition"], row["reason_code"]) == ("unresolved", "invalid_currency")
        assert row["details"]["reason"] == "原表第 6 列像币种栏，现有依据无法核实，金额待核。"
        assert funds(client, cid)[0] == 0


def test_a_zero_row_keeps_its_blank_currency(client, make_case):
    cid = make_case("Synthetic zero row blank currency")
    zero = "2026-01-02 10:00:00,SYN-PAYER-0001,SYN-PAYEE-0002,0.00"
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{zero},\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported"
    assert row["details"]["currency_basis"] == "来源币种未明确，按原始记录保留"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("heading,expected", [("交易金额(人民币元)", ("imported", "transaction_valid")),
                                              ("金额(美元)", ("unresolved", "unknown_unit"))])
def test_a_blank_cell_follows_the_amount_heading_unit(client, make_case, heading, expected):
    cid = make_case("Synthetic unit heading over blank cell")
    head = HEAD.replace("交易金额", heading)
    source = register(client, cid, ("plain.csv", f"{head},币种\n{ROW},\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == expected


def test_a_blank_cell_counts_as_a_currency_gap_for_the_principal_ledger(client, make_case):
    from app import principal_ledger
    cid = make_case("Synthetic blank currency ledger gap")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},\n".encode()))
    [row] = source["rows"].values()
    gaps = principal_ledger.source_currency_gaps(cid, "SYN-UNRELATED", [int(row["flow_id"])])
    assert [str(item["id"]) for item in gaps] == [str(row["flow_id"])]


@pytest.mark.parametrize("heading,value", [("货币名称", "USD"), ("账户币种", "美元"), ("记账币种", "USD"),
                                           ("币种(CCY)", "USD"), ("结算币种", "港币"), ("交易金额币种", "USD"),
                                           ("余额币种", "美元"), ("金额币别", "USD"), ("amount currency", "USD"),
                                           ("货币单位", "美元"), ("原币", "USD"), ("外币", "Y"), ("Curr", "USD"),
                                           ("币种名称", "美元"), ("币种名称", "XYZ")])
def test_an_unbound_currency_like_column_stating_another_currency_never_defaults_to_cny(
        client, make_case, heading, value):
    cid = make_case(f"Synthetic unbound currency {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert row["details"]["currency_basis"] != "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert row["details"]["reason"] == "原表第 5 列像币种栏，现有依据无法核实，金额待核。"
    assert funds(client, cid)[0] == 0


STATED_BASIS = "原表类币种栏本行写明人民币，按人民币计"


@pytest.mark.parametrize("heading,value,basis", [
    ("币种名称", "人民币", STATED_BASIS), ("币种名称", "", BLANK_BASIS), ("账户币种", "人民币", STATED_BASIS),
    ("货币名称", "CNY", STATED_BASIS), ("记账币种", "", BLANK_BASIS), ("结算币种", "人民币元", STATED_BASIS),
    ("交易币别", "RMB", STATED_BASIS)])
def test_an_unbound_currency_like_column_stating_cny_or_blank_books_cny(client, make_case, heading, value, basis):
    # The column is not bound, but its own cell decides (maintainer rule
    # 2026-12-02): 人民币 is followed and a blank cell is CNY.
    cid = make_case(f"Synthetic unbound currency CNY {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["currency_basis"] == basis
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("first,second,expected", [
    ("人民币", "人民币", ("transaction_valid", STATED_BASIS)), ("人民币", "", ("transaction_valid", STATED_BASIS)),
    ("", "", ("transaction_valid", BLANK_BASIS)), ("人民币", "美元", ("invalid_currency", 6)),
    ("美元", "人民币", ("invalid_currency", 5))])
def test_every_unbound_currency_like_column_of_the_row_must_read_cny(client, make_case, first, second, expected):
    cid = make_case("Synthetic two unbound currency columns")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种名称,账户币种\n{ROW},{first},{second}\n".encode()))
    [row] = source["rows"].values()
    reason, detail = expected
    assert row["reason_code"] == reason
    if reason == "transaction_valid":
        assert row["details"]["currency_basis"] == detail
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])
    else:
        assert row["details"]["reason"] == f"原表第 {detail} 列像币种栏，现有依据无法核实，金额待核。"
        assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("value,basis", [("人民币", STATED_BASIS), ("", BLANK_BASIS)])
@pytest.mark.parametrize("cover,withheld", [*[(cover, True) for cover in NON_CNY_LABELS],
                                            ("美元账户交易明细", False), ("户名：张福林", False)])
def test_only_a_preamble_stating_a_foreign_currency_withholds_an_unbound_column_reading_cny(
        client, make_case, value, basis, cover, withheld):
    # The column reads as a CNY column, as a blank bound cell does: only a
    # preamble label or amount statement naming a foreign currency contradicts
    # it; a title using one (美元账户交易明细) does not.
    cid = make_case("Synthetic preamble over unbound CNY")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD},币种名称\n{ROW},{value}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    if withheld:
        assert [(row["reason_code"], row["details"]["reason"]) for row in rows] == [
            ("invalid_currency", "表前第 1 行写明的币种与原列不一致，金额待核。")]
        assert funds(client, cid)[0] == 0
    else:
        assert [(row["reason_code"], row["details"]["currency_basis"]) for row in rows] == [
            ("transaction_valid", basis)]
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("value,gap", [("人民币", False), ("", True)])
def test_an_unbound_column_stating_cny_is_not_a_currency_gap_but_a_blank_one_is(client, make_case, value, gap):
    from app import principal_ledger
    cid = make_case("Synthetic unbound currency ledger gap")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种名称\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    gaps = principal_ledger.source_currency_gaps(cid, "SYN-UNRELATED", [int(row["flow_id"])])
    assert [str(item["id"]) for item in gaps] == ([str(row["flow_id"])] if gap else [])


@pytest.mark.parametrize("cover", ["币种:美元", "账户币种,美元", "币种：USD", "币种:韩元", "币种:外币",
                                   "币种:USDT", "币种:14", "账号,币种\nSYN-A,美元", "本表金额为美元",
                                   "Currency: GBP"])
def test_a_preamble_naming_a_foreign_currency_never_defaults_to_cny(client, make_case, cover):
    cid = make_case("Synthetic foreign preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    # 本表金额为美元 is also a measure statement, so the unit reader holds it first.
    expected = "unknown_unit" if cover.startswith("本表") else "invalid_currency"
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == [expected]
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cover", ["币种,韩元,开户行,SYN 支行", "币种,840,开户行,SYN 支行", "币种,14,开户行,SYN 支行",
                                   "户名,账号,币种\nSYN 户,SYN-A,韩元", "户名,账号,币种\nSYN 户,SYN-A,泰铢",
                                   "币种：人民币/美元", "币种：人民币 美元", "美元账户交易明细", "交易明细（美元）",
                                   "本账户为美元账户", "本表以美元计", "本表按港币列示", "以美元结算",
                                   "币种", "Account in HKD", "外币账户", "美元交易明细", "[USD]", "美元", "USD",
                                   "金额单位：美元", "美元户", "人民币及美元账户", "人民币/美元", "CNY/USD",
                                   "中国银行美元账户交易明细", "客户USD账户交易明细", "本外币账户交易明细", "原币：美元",
                                   "账户类型：美元活期", "某某公司美元流水"])
def test_without_a_currency_column_any_foreign_or_unreadable_preamble_withholds_cny(client, make_case, cover):
    # Nothing else in such a table states its currency, so the preamble is
    # read strictly; the unit or measure readers may hold a statement first.
    cid = make_case("Synthetic strict preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [row["disposition"] for row in rows] == ["unresolved"]
    assert rows[0]["reason_code"] in {"invalid_currency", "unknown_unit", "conflicting_field"}
    assert funds(client, cid)[0] == 0


# Names, places and products that merely contain a foreign currency name or code.
INCIDENTAL_MENTIONS = ["户名：张福林", "韩元庆", "罗美金", "香格里拉大酒店", "格兰特贸易", "香港元朗", "增加元器件",
                       "CAD 图纸", "李福林账户交易明细", "罗美金账户", "格兰特交易明细", "平台币交易"]


@pytest.mark.parametrize("cover", INCIDENTAL_MENTIONS)
def test_a_name_that_merely_contains_a_currency_name_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic incidental mention")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("imported", "transaction_valid")]
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("cell,stated", [
    *[(text, False) for text in INCIDENTAL_MENTIONS], ("查询期间2026年1月1日元旦前后", False),
    ("单位名称：韩元庆贸易", False), ("户名为韩元庆", False), ("注：本账户不办理美元业务", False),
    ("CAD/CAM 图纸", False), ("人民币/CNY", False),
    ("美元账户交易明细", True), ("外币账户", True), ("美元交易明细", True), ("交易明细（美元）", True),
    ("合计（美元）", True), ("[USD]", True), ("美元", True), ("USD", True), ("美元：", True),
    ("USD 1,000.00", True), ("金额单位：美元", True), ("本表以美元计", True), ("以上金额为英镑", True),
    ("Account in HKD", True), ("HKD account", True), ("美元户", True), ("人民币及美元账户", True),
    ("本账户为美元账户", True), ("2026美元账户", True), ("本表按港币列示", True), ("人民币/美元", True),
    ("CNY/USD", True), ("美元、港币", True), ("人民币 美元", True),
    # Titles of foreign accounts whatever comes before the currency name.
    ("中国银行美元账户交易明细", True), ("某某有限公司美元账户对账单", True), ("客户USD账户交易明细", True),
    ("张三美元账户交易明细", True), ("开立美元账户", True), ("本账户是美元账户", True), ("本外币账户交易明细", True),
    ("美元活期存款账户明细", True), ("账户类型：美元活期", True), ("原币：美元", True), ("原币种：美元", True),
    ("币别：韩元", True), ("招商银行港币账户交易明细", True), ("外币活期账户交易明细", True),
    ("外币定期存款明细", True), ("某某公司美元对账单", True), ("公司USD流水", True), ("个人美元储蓄账户明细", True),
    ("某某公司美元流水", True), ("张三美元交易明细", True), ("某某公司港币明细", True), ("某行欧元对账", True),
    # Name-like currencies keep the lead rule before any use word; 业务 stays weak for every name.
    ("张三美金交易明细", False), ("某某公司福林流水", False), ("本账户不办理港币业务", False),
    # A person named after the currency is the accepted cost.
    ("陈美元账户", True),
    ("账户类型：个人结算账户", False), ("账户类型：个人;户名：张福林", False), ("原币：人民币", False)])
def test_a_bare_foreign_currency_name_counts_only_as_a_currency(cell, stated):
    """The strict note reading: a name or code outside a currency label must be used as a currency."""
    from app import table_import
    assert (table_import._preamble_withholds_cny([[cell]]) == 1) is stated


@pytest.mark.parametrize("cover", ["币种:人民币", "交易明细（币种：人民币）", "账户币种,CNY", "币种：人民币（CNY）",
                                   "户名,账号,币种\nSYN 户,SYN-A,人民币", "币种：人民币；钞汇：现钞", "币种：人民币（现钞）"])
@pytest.mark.parametrize("column", ["", ",币种", ",币种名称"])
def test_a_preamble_naming_cny_keeps_the_default(client, make_case, cover, column):
    # Also over a blank bound or unbound currency cell: a plainly CNY label never contradicts it.
    cid = make_case("Synthetic CNY preamble")
    blank = "," if column else ""
    register(client, cid, ("plain.csv", f"{cover}\n{HEAD}{column}\n{ROW}{blank}\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("heading", ["转入货币金额", "余额"])
def test_an_amount_heading_with_a_currency_word_is_not_a_currency_column(client, make_case, heading):
    cid = make_case(f"Synthetic amount heading {heading}")
    register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},1.00\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("cover", ["币种:美元", "币种：韩元", "币种：840"])
def test_a_preamble_naming_one_foreign_currency_contradicts_a_cny_column(client, make_case, cover):
    cid = make_case("Synthetic preamble against column")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD},币种\n{ROW},CNY\n".encode()))
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == ["invalid_currency"]
    assert funds(client, cid)[0] == 0


def test_repreview_without_currency_never_books_a_reported_currency_as_cny(client, make_case):
    """A repreview map that leaves out a single currency column keeps rows pending."""
    from app import table_import
    blob = f"{HEAD},交易币种\n{ROW},USD\n".encode()
    plan = table_import.parse(blob, suffix=".csv", mode="A",
                              mapping={"trade_time": "交易时间", "payer_account": "付款账号",
                                       "payee_account": "收款账号", "amount": "交易金额"})
    assert not plan["rows"]
    [record] = [item for item in plan["records"] if item["disposition"] != "auxiliary"]
    assert record["reason_code"] == "invalid_currency"


def test_two_currency_columns_keep_their_reading_on_repreview(client, make_case):
    """Two currency columns never enter an automatic map; a map without currency keeps reading them."""
    from app import table_import
    blob = f"{HEAD},交易币种,币种\n{ROW},USD,USD\n".encode()
    automatic = table_import.parse(blob, suffix=".csv")
    assert [(row["amount"], row["currency"]) for row in automatic["rows"]] == [(automatic["rows"][0]["amount"], "USD")]
    plan = table_import.parse(blob, suffix=".csv", mode="A",
                              mapping={"trade_time": "交易时间", "payer_account": "付款账号",
                                       "payee_account": "收款账号", "amount": "交易金额"})
    assert [row["currency"] for row in plan["rows"]] == ["USD"]


@pytest.mark.parametrize("heading", ["币种类别", "币种标识", "货币类别", "币种标志", "币种1"])
def test_currency_columns_named_beyond_the_known_tails_never_default(client, make_case, heading):
    cid = make_case(f"Synthetic currency heading {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},USD\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"


@pytest.mark.parametrize("cover", ["账号,SYN-A,币种,人民币,开户行,SYN 支行\n起止日期,2026-01-01,至,2026-12-31",
                                   "查询期间2026年1月1日元旦前后", "单位：元", "注：本账户不办理美元业务"])
def test_preamble_text_that_is_not_a_currency_statement_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic neutral preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("imported", "transaction_valid")]


@pytest.mark.parametrize("cover", ["查询期间2026年1月1日元旦前后", "注：本账户不办理美元业务"])
def test_preamble_mentions_do_not_withhold_a_cny_currency_column(client, make_case, cover):
    cid = make_case("Synthetic mention over CNY column")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD},币种\n{ROW},人民币\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("imported", "transaction_valid")]


def test_frozen_v17_reads_a_blank_currency_cell_as_cny():
    """The blank-cell rule (maintainer, 2026-12-02) applies to every table version alike."""
    from app import table_import
    blob = f"{HEAD},币种\n{ROW},\n".encode()
    plan = table_import.parse(blob, suffix=".csv", profile="funds-trace-table-v17")
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == [("12.34", "CNY")]
    assert [item["reason_code"] for item in plan["records"]] == ["transaction_valid"]


@pytest.mark.parametrize("profile", ["funds-trace-table-v5", "funds-trace-table-v16"])
@pytest.mark.parametrize("stated,expected", [("USD", ("invalid_currency", None)),
                                             ("人民币", ("transaction_valid", STATED_BASIS)),
                                             ("", ("transaction_valid", BLANK_BASIS))])
def test_a_frozen_version_reads_its_unbound_heading_beside_a_currency_like_column(profile, stated, expected):
    """Read through 币种名称, the row reads 交易货币 too, which this version does not bind."""
    from app import table_import
    plan = table_import.parse(f"{HEAD},交易货币,币种名称\n{ROW},{stated},\n".encode(), suffix=".csv", profile=profile)
    [record] = plan["records"]
    assert (record["reason_code"], record["details"].get("currency_basis")) == (
        expected[0], expected[1] or "来源已报告币种，现有依据无法核实，按原始记录保留")
    assert [row["currency"] for row in plan["rows"]] == ([] if stated == "USD" else ["CNY"])


@pytest.mark.parametrize("profile", ["funds-trace-table-v5", "funds-trace-table-v16"])
def test_a_frozen_version_never_books_an_unbound_stated_currency_as_cny(profile):
    """A version that leaves 交易货币 unbound still reads its USD before booking a blank 币种 as CNY."""
    from app import table_import
    blob = f"{HEAD},币种,交易货币\n{ROW},,USD\n".encode()
    plan = table_import.parse(blob, suffix=".csv", profile=profile)
    assert not plan["rows"]
    assert [item["reason_code"] for item in plan["records"]] == ["invalid_currency"]


def _upload(client, cid, blob):
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("plain.csv", blob)})
    assert view.status_code == 200, view.text
    return view.json()


def _repreview_and_commit(client, cid, view, mapping):
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    repreview = client.post(f"{base}/preview", json={"mode": "A", "mapping": mapping})
    assert repreview.status_code == 200, repreview.text
    body = {"mode": "A", "mapping": mapping, "mark_accounts": []}
    if ready := repreview.json().get("ready_evidence") or repreview.json().get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(f"{base}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return job["result"]


def test_v1_repreview_of_two_currency_columns_keeps_reading_them(client, make_case):
    """Through the public import API: editing another field keeps both currency columns read."""
    cid = make_case("Synthetic v1 two currency columns")
    view = _upload(client, cid, f"{HEAD},摘要,交易币种,币种\n{ROW},SYN 货款,USD,USD\n".encode())
    assert "currency" not in view["mapping"]
    result = _repreview_and_commit(client, cid, view, {**view["mapping"], "summary": "摘要"})
    assert result["ok"] == 1
    assert funds(client, cid) == (1, [{"currency": "USD", "amount": "12.34"}])


def test_v1_repreview_that_drops_the_only_currency_column_keeps_rows_pending(client, make_case):
    """Through the public import API: a map without the single currency column books nothing as CNY."""
    cid = make_case("Synthetic v1 dropped currency column")
    view = _upload(client, cid, f"{HEAD},交易币种\n{ROW},USD\n".encode())
    assert view["mapping"].get("currency") == "交易币种"
    mapping = {key: value for key, value in view["mapping"].items() if key != "currency"}
    result = _repreview_and_commit(client, cid, view, mapping)
    assert result["ok"] == 0
    assert funds(client, cid)[0] == 0


LEDGER_HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额"


def _ledger_row(stamp, amount, balance):
    return f"{stamp},SYN-OWN-0001,SYN-OTHER-0002,借,{amount},{balance}"


@pytest.mark.parametrize("cover,reason", [("本表以美元计", "invalid_currency"), ("本表按港币列示", "invalid_currency"),
                                          ("美元账户交易明细", "invalid_currency"), ("币种,韩元,开户行,SYN 支行", "invalid_currency")])
def test_own_ledger_tables_read_the_preamble_strictly_too(client, make_case, cover, reason):
    cid = make_case("Synthetic own-ledger strict preamble")
    blob = f"{cover}\n{LEDGER_HEAD}\n{_ledger_row('2026-01-02 10:00:00', '1.03', '98.97')}\n".encode()
    source = register(client, cid, ("ledger.csv", blob))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("unresolved", reason)]
    assert funds(client, cid)[0] == 0


def _blocks(layout):
    """Synthetic sheets whose foreign-currency note sits after the first table header."""
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92")
    if layout == "account blocks":
        return [["账号：SYN-BOOK-1 币种：人民币"], LEDGER_HEAD.split(","), first.split(","), [],
                ["账号：SYN-BOOK-2 币种：美元"], LEDGER_HEAD.split(","), second.split(",")]
    if layout == "between blocks":
        return [LEDGER_HEAD.split(","), first.split(","), [], ["美元账户交易明细"],
                LEDGER_HEAD.split(","), second.split(",")]
    return [LEDGER_HEAD.split(","), first.split(","), second.split(","), ["注：以上金额为美元"]]


def _encode(rows, suffix):
    if suffix == ".csv":
        # Pad every line to one width: a ragged CSV is refused before any reading.
        width = max(len(row) for row in rows)
        return "\n".join(",".join([*row, *[""] * (width - len(row))]) for row in rows).encode() + b"\n"
    import io
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("layout", ["account blocks", "between blocks", "closing note"])
def test_a_foreign_currency_note_anywhere_in_the_sheet_withholds_cny(client, make_case, suffix, layout):
    # A note after the first header (a later account block, a line between
    # blocks, a closing note) states the currency as much as a preamble does.
    cid = make_case(f"Synthetic sheet note {layout}")
    source = register(client, cid, ("sheet" + suffix, _encode(_blocks(layout), suffix)))
    booked = [row for row in source["rows"].values() if row["disposition"] == "imported"]
    assert booked == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_summary_naming_a_foreign_currency_does_not_withhold_cny(client, make_case, suffix):
    # Cells of transaction rows are not notes: 购汇美元 is what the CNY movement paid for.
    cid = make_case("Synthetic summary mention")
    head = LEDGER_HEAD + ",摘要"
    rows = [head.split(","), (_ledger_row("2026-01-02 10:00:00", "1.03", "98.97") + ",购汇美元").split(",")]
    register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])


def _workbook(sheets):
    import io
    from openpyxl import Workbook
    book = Workbook()
    for number, (title, rows) in enumerate(sheets):
        sheet = book.active if number == 0 else book.create_sheet()
        sheet.title = title
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _zip(members):
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, text in members:
            archive.writestr(name, text.encode())
    return out.getvalue()


def _import_all(client, cid, name, blob):
    """Upload, commit the automatic reading and wait (any number of documents)."""
    view = _upload_named(client, cid, name, blob)
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(f"{base}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return job["result"]


def _upload_named(client, cid, name, blob):
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, blob)})
    assert view.status_code == 200, view.text
    return view.json()


ACCOUNT_SHEET = lambda currency: [["账号", "SYN-BOOK-1"], ["币种", currency]]
LEDGER_SHEET = [LEDGER_HEAD.split(","), _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")]
LEDGER_TEXT = f"{LEDGER_HEAD}\n{_ledger_row('2026-01-02 10:00:00', '1.03', '98.97')}\n"


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_sheet_of_the_same_workbook_decides_the_default(client, make_case, currency, booked):
    # Bank packages often state the currency on an account sheet beside the
    # transaction sheet; a foreign one there keeps the sheet from CNY.
    cid = make_case(f"Synthetic account sheet {currency}")
    _import_all(client, cid, "book.xlsx", _workbook([("账户信息", ACCOUNT_SHEET(currency)), ("交易明细", LEDGER_SHEET)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_file_of_the_same_package_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account file {currency}")
    blob = _zip([("账户信息.csv", f"账号,SYN-BOOK-1\n币种,{currency}\n"), ("交易明细.csv", LEDGER_TEXT)])
    _import_all(client, cid, "bundle.zip", blob)
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


def test_a_sibling_transaction_summary_is_not_a_currency_note(client, make_case):
    # Only notes and account sheets are read across sheets; a transaction row's
    # summary (购汇美元) on another sheet says nothing about this one.
    cid = make_case("Synthetic sibling summary")
    first = [[*LEDGER_HEAD.split(","), "摘要"], [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), "购汇美元"]]
    second = [LEDGER_HEAD.split(","), _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")]
    _import_all(client, cid, "book.xlsx", _workbook([("A", first), ("B", second)]))
    assert funds(client, cid) == (2, [{"currency": "CNY", "amount": "3.08"}])


ACCOUNT_LIST_HEAD = ["户名", "账号", "币种", "开户日期", "余额"]
ACCOUNT_LIST_ROW = lambda currency: ["SYN 户", "SYN-BOOK-2", currency, "2020-01-01", "1000.00"]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_an_account_list_block_with_dates_and_balances_withholds_cny(client, make_case, suffix):
    # An account list row carries an opening date and a balance; it is still
    # not a transaction of the table, so its 美元 is read.
    cid = make_case("Synthetic account list block")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = [LEDGER_HEAD.split(","), first, [], ACCOUNT_LIST_HEAD, ACCOUNT_LIST_ROW("美元"),
            LEDGER_HEAD.split(","), second]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_total_row_naming_a_foreign_currency_withholds_cny(client, make_case, suffix):
    cid = make_case("Synthetic foreign total row")
    rows = [LEDGER_HEAD.split(","), _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","),
            ["合计（美元）", "", "", "", "1.03", ""]]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_list_sheet_with_dates_and_balances_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account list sheet {currency}")
    _import_all(client, cid, "book.xlsx", _workbook([("账户信息", [ACCOUNT_LIST_HEAD, ACCOUNT_LIST_ROW(currency)]),
                                                      ("交易明细", LEDGER_SHEET)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_list_file_with_dates_and_balances_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account list file {currency}")
    listing = ",".join(ACCOUNT_LIST_HEAD) + "\n" + ",".join(ACCOUNT_LIST_ROW(currency)) + "\n"
    _import_all(client, cid, "bundle.zip", _zip([("账户信息.csv", listing), ("交易明细.csv", LEDGER_TEXT)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("note,where", [("英镑账户交易明细", "between"), ("美金账户交易明细", "between"),
                                        ("泰铢账户交易明细", "between"), ("注：以上金额为英镑", "after")])
def test_any_foreign_name_in_a_later_note_withholds_cny(client, make_case, suffix, note, where):
    # The note rows read after the first header use the same foreign names as the preamble.
    cid = make_case(f"Synthetic later note {note}")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = ([LEDGER_HEAD.split(","), first, [], [note], LEDGER_HEAD.split(","), second] if where == "between"
            else [LEDGER_HEAD.split(","), first, second, [note]])
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("note", ["本账户为英镑账户", "美金账户"])
def test_any_foreign_name_on_another_sheet_withholds_cny(client, make_case, note):
    cid = make_case(f"Synthetic sheet note {note}")
    _import_all(client, cid, "book.xlsx", _workbook([("说明", [[note]]), ("交易明细", LEDGER_SHEET)]))
    assert funds(client, cid) == (0, [])


def test_any_foreign_name_in_another_file_withholds_cny(client, make_case):
    cid = make_case("Synthetic file note")
    _import_all(client, cid, "bundle.zip", _zip([("说明.csv", "本账户为英镑账户\n"), ("交易明细.csv", LEDGER_TEXT)]))
    assert funds(client, cid) == (0, [])


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("name,booked", [("张福林", "1.03"), ("美元账户", None)])
def test_a_table_row_that_is_not_a_transaction_is_read_by_the_same_rule(client, make_case, suffix, name, booked):
    # A row without its time is a note row; its counterparty 张福林 is a name,
    # 美元账户 states a currency. The transaction row's own 罗美金 is never read.
    cid = make_case(f"Synthetic held row {name}")
    head = [*LEDGER_HEAD.split(","), "对方户名"]
    rows = [head, [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), "罗美金"],
            ["", "SYN-OWN-0001", "SYN-OTHER-0003", "借", "2.05", "96.92", name]]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert source["rows"][3]["reason_code"] == "missing_time"
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


@pytest.mark.parametrize("note,booked", [("户名：张福林\n", "1.03"), ("交易明细（美元）\n", None)])
def test_another_member_withholds_only_when_it_states_a_foreign_currency(client, make_case, note, booked):
    cid = make_case("Synthetic member mention")
    _import_all(client, cid, "bundle.zip", _zip([("说明.csv", note), ("交易明细.csv", LEDGER_TEXT)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else (0, [])
    assert funds(client, cid) == expected


UNBOUND_LEDGER_HEAD = [*LEDGER_HEAD.split(","), "币种名称"]


@pytest.mark.parametrize("value", ["人民币", ""])
@pytest.mark.parametrize("carrier", ["account sheet", "account file", "later note"])
def test_notes_beyond_the_preamble_do_not_withhold_an_unbound_column_reading_cny(client, make_case, value, carrier):
    # As for a blank bound cell: another sheet or member stating 美元, or a
    # note after the table, does not contradict the row's own CNY reading.
    # (Without 币种名称 each of these withholds the default; see above.)
    cid = make_case(f"Synthetic {carrier} beside unbound CNY")
    first = [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), value]
    if carrier == "account sheet":
        _import_all(client, cid, "book.xlsx", _workbook([("账户信息", ACCOUNT_SHEET("美元")),
                                                          ("交易明细", [UNBOUND_LEDGER_HEAD, first])]))
    elif carrier == "account file":
        ledger = ",".join(UNBOUND_LEDGER_HEAD) + "\n" + ",".join(first) + "\n"
        _import_all(client, cid, "bundle.zip", _zip([("账户信息.csv", "账号,SYN-BOOK-1\n币种,美元\n"),
                                                     ("交易明细.csv", ledger)]))
    else:
        register(client, cid, ("sheet.csv", _encode([UNBOUND_LEDGER_HEAD, first, [], ["美元账户交易明细"]], ".csv")))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_an_account_block_opening_with_its_date_is_still_a_note(client, make_case, suffix):
    # 开户日期 in the first column reads as a time, but the row has no money
    # in the table's amount column: it is an account row, not a transaction.
    cid = make_case("Synthetic dated account block")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = [LEDGER_HEAD.split(","), first, [], ["开户日期", "账号", "币种", "余额"],
            ["2020-01-01", "SYN-BOOK-2", "美元", "1000.00"], LEDGER_HEAD.split(","), second]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert [row for row in source["rows"].values() if row["disposition"] == "imported"] == []
    assert funds(client, cid)[0] == 0
