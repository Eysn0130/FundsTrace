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
cannot be read as CNY withholds the default: the rows count, in no currency.
"""
import io
import json
import time
import zipfile

import pytest

from app import db, table_amount_sign, table_import
from test_cross_source_support import funds, register
from test_transaction_status_rules import _import

HEAD = "交易时间,付款账号,收款账号,交易金额"
ROW = "2026-01-02 10:00:00,SYN-PAYER-0001,SYN-PAYEE-0002,12.34"


def test_table_without_currency_column_imports_as_cny_with_its_basis(client, make_case):
    cid = make_case("Synthetic no currency column")
    source = register(client, cid, ("plain.csv", f"{HEAD}\n{ROW}\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["currency_basis"] == "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


OPEN_REASON = "原表第 1 行的币种说明不能确认为人民币，本行照常计入，币种待定。"


def _open(count, amount):
    """The rows counted without a currency: a table with no currency column that names another one."""
    return count, [{"currency": "", "amount": amount}]


BLANK_BASIS = "原表币种栏本行为空，按人民币计"


def test_an_unknown_currency_value_never_becomes_cny(client, make_case):
    cid = make_case("Synthetic currency column XYZ")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},XYZ\n".encode()))
    [row] = source["rows"].values()
    # It counts in the currency as written, open, and is asked about (ruling of 2026-12-24).
    assert row["disposition"] == "imported" and table_amount_sign.QUESTION in row["details"]
    assert funds(client, cid) == (1, [{"currency": "XYZ", "amount": "12.34"}])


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


# A preamble stating a foreign currency, in one cell or two, under any label.
# A single-currency title explicitly conflicts with a written CNY cell (2026-12-29,
# docs/automatic-import.md and test_heading_currency). Keep all six cell variants.
FOREIGN_LABELS = ["美元账户交易明细", "币种:美元", "币种：USD", "Currency: GBP", "币种：韩元", "币种：泰铢", "币种：外币", "币种,韩元",
                  "币别：韩元", "原币：美元", "账户类型：美元活期",
                  # A qualifier written on, or a numeric code beside the name.
                  "币种：美元现汇", "币种：美元现钞", "币种：USD美元", "币种：美元USD", "币种：美元户", "币种：港币钞",
                  "币种：外币现汇", "币种,美元现汇", "币种：840 美元", "币种：840-美元",
                  # Full and traditional names, English names, signs and USDT.
                  "币种：日圆", "币种：港幣", "币种：加拿大元", "币种：US Dollar", "币种：US$", "币种：€", "币种：JP¥",
                  "币种：USDT",
                  # Labels written without a colon, with a copula or an English gloss.
                  "币种美元", "本对账单币种为美元", "币种(Currency):USD", "币种（美元）",
                  # A value beside its label whose first currency word is foreign.
                  "币种,美元（旧）", "币种,美元 活期",
                  # Compound words heading a value of their own.
                  "数字货币：美元", "币种说明：美元", "货币基金：美元", "货币兑换：美元"]
# A foreign currency beside CNY in either order, only a numeric code, or several currencies:
# only a blank cell yields to it.
BLANK_ONLY_LABELS = ["币种：840", "币种：人民币/美元", "币种：USD/人民币", "币种：美元/人民币", "币种：多币种",
                     "币种：本外币"]
# Values that state no foreign currency, titles, names and compound words that are not labels.
NEUTRAL_PREAMBLES = ["币种：全部", "查询条件：币种：全部 起始日期：2026-01-01", "币种：156", "币种：人民币(156)",
                     "本对账单币种为人民币", "产品名称：某某货币市场基金", "币种：人民币 第1页", "币种/钞汇：人民币/钞",
                     "币种：01", "CNY-人民币", "01-人民币", "币种：CNY-人民币", "Currency: ALL", "币种：--",
                     "货币资金：1,000.00", "币种：人民币现钞", "币种：CNY人民币", "币种：¥", "币种：￥", "币种：CNH",
                     "币种：$", "币种,福林贸易公司", "户名：张福林", "香港元朗支行", "CAD 图纸",
                     "罗美金账户", "Account in Europe", "币种说明：见附表", "数字货币钱包明细", "虚拟货币兑换记录",
                     "货币基金申购", "货币兑换服务"]
# A table without any currency column reads its notes strictly (the closed
# list): these neutral preambles still hold it.
# CNH (offshore CNY) is a CNY spelling (maintainer list F9, 2026-12-04).
STRICTLY_HELD = {"币种：人民币 第1页", "币种：$", "币种说明：见附表",
                 "货币资金：1,000.00"}
# The CNY cells a preamble can contradict: (currency heading, cell, recorded basis).
# These name a foreign currency without saying whose it is: a blank cell is not
# taken for yuan (unit-statement-reading-v4), one written 人民币 stays.
ASKED_WHERE_BLANK = {"币种：$"}
CNY_CELLS = {"bound CNY": ("币种", "人民币", None), "bound blank": ("币种", "", BLANK_BASIS),
             # ¥ is also the yen sign: it yields to what a blank cell yields to.
             "bound yen sign": ("币种", "¥", "原表币种栏本行写¥，按人民币计"),
             "unbound CNY": ("币种名称", "人民币", "原表类币种栏本行写明人民币，按人民币计"),
             "unbound blank": ("币种名称", "", BLANK_BASIS),
             "no currency column": (None, None, "沿用普通表格历史默认币种CNY；来源未提供币种")}


@pytest.mark.parametrize("kind", CNY_CELLS)
@pytest.mark.parametrize("cover", [*FOREIGN_LABELS, *BLANK_ONLY_LABELS, *NEUTRAL_PREAMBLES])
def test_a_preamble_contradicts_a_cny_cell_only_by_stating_a_foreign_currency(client, make_case, cover, kind):
    # A cell written or left blank as CNY yields to a preamble stating a
    # foreign currency; a blank cell also to a foreign list, a numeric code or
    # several currencies. Neutral words (全部, 01, 156) contradict
    # neither. Without a currency column the closed list decides.
    heading, cell, basis = CNY_CELLS[kind]
    cid = make_case(f"Synthetic preamble over {kind}")
    table = f"{HEAD},{heading}\n{ROW},{cell}\n" if heading else f"{HEAD}\n{ROW}\n"
    source = register(client, cid, ("plain.csv", f"{cover}\n{table}".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    if heading is None:
        held = cover in FOREIGN_LABELS or cover in BLANK_ONLY_LABELS or cover in STRICTLY_HELD
    else:
        held = cover in FOREIGN_LABELS or (cover in BLANK_ONLY_LABELS or cover in ASKED_WHERE_BLANK) and kind.endswith(("blank", "sign"))
        reason = "表前第 1 行写明的币种与原列不一致，金额待核。"
        if cover == "美元账户交易明细" and cell == "人民币":
            # A section title contradicts this row on its own original
            # line. Retain both currencies and the literal evidence.
            reason = "原表第 1 行写明的币种与原列不一致，金额待核。"
            [entry] = rows
            proof = json.loads(entry["details"]["currency_question"])
            assert (proof["line"], proof["text"], proof["candidates"]) == (1, cover, ["CNY", "USD"])
    if held and heading is None:
        assert [(row["reason_code"], row["details"]["reason"]) for row in rows] == [("transaction_valid", OPEN_REASON)]
        assert funds(client, cid) == _open(1, "12.34")
    elif held:
        assert [(row["reason_code"], row["details"]["reason"]) for row in rows] == [("invalid_currency", reason)]
        assert funds(client, cid)[0] == 0
    else:
        assert [(row["reason_code"], row["details"].get("currency_basis")) for row in rows] == [
            ("transaction_valid", basis)]
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


def test_a_currency_note_compound_still_holds_a_table_by_the_foreign_account_it_names(client, make_case):
    # 币种说明 is not a currency label, but 外币账户 in it states a foreign account.
    cid = make_case("Synthetic currency note compound")
    source = register(client, cid, ("plain.csv", f"币种说明：外币账户请见附表\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["reason_code"], row["details"]["reason"]) for row in rows] == [
        ("transaction_valid", OPEN_REASON)]
    assert funds(client, cid) == _open(1, "12.34")


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("value,currency", [("¥", "CNY"), ("￥", "CNY"), ("KZT", None), ("XXX", None), ("USDT", None),
                                            ("CNH", "CNY")])
def test_a_bound_currency_cell_reads_the_yuan_sign_as_cny_and_nothing_unlisted(
        client, make_case, suffix, value, currency):
    # The bound cell keeps its raw text (no NFKC), so the half- and full-width
    # signs are read on their own; an unlisted code counts as written, its currency open (2026-12-24).
    cid = make_case(f"Synthetic bound currency {value}")
    rows = [[*HEAD.split(","), "币种"], [*ROW.split(","), value]]
    source = register(client, cid, ("plain" + suffix, _encode(rows, suffix)))
    [row] = source["rows"].values()
    if currency:
        assert row["reason_code"] == "transaction_valid"
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])
    else:
        assert row["disposition"] == "imported" and table_amount_sign.QUESTION in row["details"]
        assert funds(client, cid) == (1, [{"currency": value, "amount": "12.34"}])


@pytest.mark.parametrize("value,booked", [("XYZ", None), ("", "12.34"), ("人民币", "12.34"), ("CNY", "12.34")])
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


@pytest.mark.parametrize("value", ["USD", "美元"])
@pytest.mark.parametrize("headings,blank", [("币种,账户币种", ","), ("币种,币种名称", ","), ("账户币种", "")])
def test_the_column_that_names_the_account_s_currency_books_it(client, make_case, headings, blank, value):
    cid = make_case("Synthetic account currency named")
    register(client, cid, ("plain.csv", f"{HEAD},{headings}\n{ROW},{blank}{value}\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "USD", "amount": "12.34"}])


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


def test_a_blank_cell_is_no_currency_gap_for_the_principal_ledger(client, make_case):
    """Blank is RMB (the maintainer's rule), there as everywhere."""
    from app import principal_ledger
    cid = make_case("Synthetic blank currency ledger gap")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},\n".encode()))
    [row] = source["rows"].values()
    gaps = principal_ledger.source_currency_gaps(cid, "SYN-UNRELATED", [int(row["flow_id"])])
    assert gaps == []
    # A currency column nobody could tell stays a gap.
    details = {**row["details"], "currency_basis": table_import.UNBOUND_CURRENCY_BASIS}
    db.x("update import_records set details_json=? where case_id=? and source_id=?", [json.dumps(details), cid, source["source_id"]])
    gaps = principal_ledger.source_currency_gaps(cid, "SYN-UNRELATED", [int(row["flow_id"])])
    assert [str(item["id"]) for item in gaps] == [str(row["flow_id"])]


def test_the_default_of_a_version_that_did_not_look_for_a_currency_column_stays_a_gap(client, make_case):
    """v0.1.17 and earlier gave CNY by default beside a column 账户币种 that names USD, and recorded no readings."""
    from app import principal_ledger
    cid = make_case("Synthetic default currency of an old import")
    source = register(client, cid, ("plain.csv", f"{HEAD}\n{ROW}\n".encode()))
    [row] = source["rows"].values()
    ask = lambda: [str(item["id"]) for item in principal_ledger.source_currency_gaps(cid, "SYN-UNRELATED", [int(row["flow_id"])])]
    assert ask() == []
    db.x("update import_sources set readings_json=null where case_id=?", [cid])
    assert ask() == [str(row["flow_id"])]


@pytest.mark.parametrize("heading,value", [("记账币种", "USD"),
                                           ("币种(CCY)", "USD"), ("结算币种", "港币"), ("交易金额币种", "USD"),
                                           ("余额币种", "美元"), ("金额币别", "USD"), ("amount currency", "USD"),
                                           ("货币单位", "美元"), ("原币", "USD"), ("外币", "Y"), ("Curr", "USD"),
                                           ("币种名称", "XYZ")])
def test_an_unbound_currency_like_column_stating_another_currency_never_defaults_to_cny(
        client, make_case, heading, value):
    cid = make_case(f"Synthetic unbound currency {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert row["details"]["currency_basis"] != "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert row["details"]["reason"] == "原表第 5 列像币种栏，现有依据无法核实，金额待核。"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("value, currency", [("USD", "USD"), ("CNY", "CNY"), ("人民币", "CNY")])
def test_the_name_of_the_currency_is_a_currency_column(client, make_case, value, currency):
    cid = make_case(f"Synthetic named currency {value}")
    register(client, cid, ("plain.csv", f"{HEAD},货币名称\n{ROW},{value}\n".encode()))
    assert funds(client, cid) == (1, [{"currency": currency, "amount": "12.34"}])


STATED_BASIS = "原表类币种栏本行写明人民币，按人民币计"


@pytest.mark.parametrize("heading,value,basis", [
    ("币种名称", "人民币", STATED_BASIS), ("币种名称", "", BLANK_BASIS), ("账户币种", "人民币", STATED_BASIS),
    ("记账币种", "", BLANK_BASIS), ("结算币种", "人民币元", STATED_BASIS),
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
    ("", "", ("transaction_valid", BLANK_BASIS)), ("人民币", "美元", ("transaction_valid", None)),
    ("美元", "人民币", ("transaction_valid", None)), ("美元", "", ("transaction_valid", "USD"))])
def test_every_unbound_currency_like_column_of_the_row_must_read_cny(client, make_case, first, second, expected):
    """Two columns that contradict each other leave the row's currency open; one alone names it."""
    cid = make_case("Synthetic two unbound currency columns")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种名称,账户币种\n{ROW},{first},{second}\n".encode()))
    [row] = source["rows"].values()
    reason, detail = expected
    assert row["reason_code"] == reason
    currency = "CNY" if detail in (STATED_BASIS, BLANK_BASIS) else detail or "币种待定"
    if currency == "CNY":
        assert row["details"]["currency_basis"] == detail
    assert funds(client, cid) == (1, [{"currency": currency, "amount": "12.34"}])


@pytest.mark.parametrize("value", ["人民币", ""])
def test_an_unbound_column_stating_cny_or_blank_is_no_currency_gap(client, make_case, value):
    from app import principal_ledger
    cid = make_case("Synthetic unbound currency ledger gap")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种名称\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    gaps = principal_ledger.source_currency_gaps(cid, "SYN-UNRELATED", [int(row["flow_id"])])
    assert gaps == []


@pytest.mark.parametrize("cover", ["币种:美元", "账户币种,美元", "币种：USD", "币种:韩元", "币种:外币",
                                   "币种:USDT", "币种:14", "账号,币种\nSYN-A,美元", "本表金额为美元",
                                   "Currency: GBP"])
def test_a_preamble_naming_a_foreign_currency_never_defaults_to_cny(client, make_case, cover):
    cid = make_case("Synthetic foreign preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    # 本表金额为美元 is also a measure statement, so the unit reader holds it first.
    unit = cover.startswith("本表")
    expected = "unknown_unit" if unit else "transaction_valid"
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == [expected]
    assert funds(client, cid) == ((0, []) if unit else _open(1, "12.34"))


@pytest.mark.parametrize("cover", ["币种,韩元,开户行,SYN 支行", "币种,840,开户行,SYN 支行", "币种,14,开户行,SYN 支行",
                                   "户名,账号,币种\nSYN 户,SYN-A,韩元", "户名,账号,币种\nSYN 户,SYN-A,泰铢",
                                   "币种：人民币/美元", "币种：人民币 美元", "美元账户交易明细", "交易明细（美元）",
                                   "本账户为美元账户", "本表以美元计", "本表按港币列示", "以美元结算",
                                   "Account in HKD", "外币账户", "美元交易明细", "[USD]", "美元", "USD",
                                   "金额单位：美元", "美元户", "人民币及美元账户", "人民币/美元", "CNY/USD",
                                   "中国银行美元账户交易明细", "客户USD账户交易明细", "本外币账户交易明细", "原币：美元",
                                   "账户类型：美元活期", "某某公司美元流水"])
def test_without_a_currency_column_any_foreign_or_unreadable_preamble_withholds_cny(client, make_case, cover):
    # Nothing else in such a table states its currency, so the preamble is
    # read strictly; the unit or measure readers may hold a statement first.
    cid = make_case("Synthetic strict preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    if rows[0]["disposition"] == "imported":
        assert rows[0]["details"]["currency_basis"] == "来源已报告币种，现有依据无法核实，按原始记录保留"
        assert funds(client, cid) == _open(1, "12.34")
    else:
        assert rows[0]["reason_code"] in {"unknown_unit", "conflicting_field"} and funds(client, cid)[0] == 0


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
                                   "查询期间2026年1月1日元旦前后", "单位：元", "注：本账户不办理美元业务", "币种",
                                   "币种：全部"])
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
        time.sleep(.05)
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


@pytest.mark.parametrize("cover", ["本表以美元计", "本表按港币列示", "美元账户交易明细", "币种,韩元,开户行,SYN 支行"])
def test_own_ledger_tables_read_the_preamble_strictly_too(client, make_case, cover):
    cid = make_case("Synthetic own-ledger strict preamble")
    blob = f"{cover}\n{LEDGER_HEAD}\n{_ledger_row('2026-01-02 10:00:00', '1.03', '98.97')}\n".encode()
    source = register(client, cid, ("ledger.csv", blob))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [(row["disposition"], row["reason_code"]) for row in rows] == [("imported", "transaction_valid")]
    assert funds(client, cid) == _open(1, "1.03")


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
    assert sum(row["disposition"] == "imported" for row in source["rows"].values()) == 2
    assert funds(client, cid) == _open(2, "3.08")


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
        time.sleep(.05)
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
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else _open(1, "1.03")
    assert funds(client, cid) == expected


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_file_of_the_same_package_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account file {currency}")
    blob = _zip([("账户信息.csv", f"账号,SYN-BOOK-1\n币种,{currency}\n"), ("交易明细.csv", LEDGER_TEXT)])
    _import_all(client, cid, "bundle.zip", blob)
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else _open(1, "1.03")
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
    assert sum(row["disposition"] == "imported" for row in source["rows"].values()) == 2
    assert funds(client, cid) == _open(2, "3.08")


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_total_row_naming_a_foreign_currency_withholds_cny(client, make_case, suffix):
    cid = make_case("Synthetic foreign total row")
    rows = [LEDGER_HEAD.split(","), _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","),
            ["合计（美元）", "", "", "", "1.03", ""]]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert sum(row["disposition"] == "imported" for row in source["rows"].values()) == 1
    assert funds(client, cid) == _open(1, "1.03")


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_list_sheet_with_dates_and_balances_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account list sheet {currency}")
    _import_all(client, cid, "book.xlsx", _workbook([("账户信息", [ACCOUNT_LIST_HEAD, ACCOUNT_LIST_ROW(currency)]),
                                                      ("交易明细", LEDGER_SHEET)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else _open(1, "1.03")
    assert funds(client, cid) == expected


@pytest.mark.parametrize("currency,booked", [("美元", None), ("人民币", "1.03")])
def test_an_account_list_file_with_dates_and_balances_decides_the_default(client, make_case, currency, booked):
    cid = make_case(f"Synthetic account list file {currency}")
    listing = ",".join(ACCOUNT_LIST_HEAD) + "\n" + ",".join(ACCOUNT_LIST_ROW(currency)) + "\n"
    _import_all(client, cid, "bundle.zip", _zip([("账户信息.csv", listing), ("交易明细.csv", LEDGER_TEXT)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else _open(1, "1.03")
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
    assert sum(row["disposition"] == "imported" for row in source["rows"].values()) == 2
    assert funds(client, cid) == _open(2, "3.08")


@pytest.mark.parametrize("note", ["本账户为英镑账户", "美金账户"])
def test_any_foreign_name_on_another_sheet_withholds_cny(client, make_case, note):
    cid = make_case(f"Synthetic sheet note {note}")
    _import_all(client, cid, "book.xlsx", _workbook([("说明", [[note]]), ("交易明细", LEDGER_SHEET)]))
    assert funds(client, cid) == _open(1, "1.03")


def test_any_foreign_name_in_another_file_withholds_cny(client, make_case):
    cid = make_case("Synthetic file note")
    _import_all(client, cid, "bundle.zip", _zip([("说明.csv", "本账户为英镑账户\n"), ("交易明细.csv", LEDGER_TEXT)]))
    assert funds(client, cid) == _open(1, "1.03")


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("name", ["张福林", "美元账户"])
def test_the_party_of_a_payment_without_its_time_names_no_currency(client, make_case, suffix, name):
    # A row with an account, a side and money is a payment, held or not: what stands under 对方户名 is
    # its party's name (a heading fixes what its column means, ruling of 2026-12-24).
    cid = make_case(f"Synthetic held row {name}")
    head = [*LEDGER_HEAD.split(","), "对方户名"]
    rows = [head, [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), "罗美金"],
            ["", "SYN-OWN-0001", "SYN-OTHER-0003", "借", "2.05", "96.92", name]]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert source["rows"][3]["reason_code"] == "missing_time"
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("column", [0, 6], ids=["first cell", "party cell"])
@pytest.mark.parametrize("name,booked", [("张福林", "1.03"), ("罗美金账户", "1.03"), ("美元账户", None), ("【港币户】", None)])
def test_a_line_of_the_table_that_only_names_a_currency_leaves_no_cny(client, make_case, suffix, column, name, booked):
    # No time, account or money: a heading line of the table's own says what follows is in dollars. Under
    # 对方户名 the same words are a name (ruling of 2026-12-24).
    booked = "1.03" if column == 6 else booked
    cid = make_case(f"Synthetic section line {name}")
    head, line = [*LEDGER_HEAD.split(","), "对方户名"], [""] * 7
    line[column] = name
    rows = [head, line, [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), "罗美金"]]
    register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    # What the heading line says is in dollars counts in no currency and is asked about (F91).
    assert funds(client, cid) == (1, [{"currency": "CNY" if booked else "", "amount": "1.03"}])


@pytest.mark.parametrize("heading", ["对方户名", "本方户名", "户名", "对方开户行", "摘要", "备注", "附言"])
@pytest.mark.parametrize("at", [1, 2, 3], ids=["below the header", "between payments", "last"])
def test_a_currency_word_where_names_and_remarks_stand_changes_no_other_row(heading, at):
    """A wrapped name or remark (美元账户) says nothing of the payments around it (ruling of 2026-12-24)."""
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", heading]
    for words in ("美元账户", "美元户", "港币户", "【美元账户】"):
        rows = [head, *([f"2026-01-0{day} 10:00:00", "SYN-OWN-0001", "SYN-OTHER-0003", "出", "1.03", "货款"] for day in (1, 2))]
        rows.insert(at, ["", "", "", "", "", words])
        plan = table_import.parse(_encode(rows, ".csv"), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                                  _structure_reading=True)
        assert [row["currency"] for row in plan["rows"]] == ["CNY", "CNY"], words


@pytest.mark.parametrize("line,at,currency", [
    (["美元账户", "", "", "", "", ""], 1, ""),  # Above every payment, in the first column: the table's own heading line.
    (["美元账户", "", "", "", "", ""], 3, "CNY"),  # Below a payment the first column goes on with a name.
])
def test_a_currency_line_in_a_first_column_of_names(line, at, currency):
    rows = [["户名", "交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
            *(["合成户", f"2026-01-0{day} 10:00:00", "SYN-OWN-0001", "SYN-OTHER-0003", "出", "1.03"] for day in (1, 2))]
    rows.insert(at, line)
    plan = table_import.parse(_encode(rows, ".csv"), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                              _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == [currency] * 2


@pytest.mark.parametrize("first", ["户名", "账户名称", "开户行", "交易时间"])
@pytest.mark.parametrize("words", ["美元账户", "（美元）", "美元账户交易明细", "中国银行美元账户", "美元现汇账户"])
@pytest.mark.parametrize("between", [[], [""], ["账号：SYN-OWN-0002"], ["", "查询期间：2026-01-01至2026-01-31"]],
                         ids=["next line", "blank below", "account below", "period below"])
def test_a_currency_line_above_the_next_header_is_that_parts_heading(first, words, between):
    # No column writes a currency: every payment of the sheet counts in none, and the sheet asks once (F91).
    plan = _parted(first, [words, *between])
    assert [row["currency"] for row in plan["rows"]] == [""] * 4
    assert sum(table_amount_sign.QUESTION in record["details"] for record in plan["records"] if record["disposition"] == "accepted") == 1


@pytest.mark.parametrize("first", ["户名", "开户行"])
def test_a_name_that_goes_on_below_a_payment_is_no_heading_though_the_header_comes_again(first):
    assert _parts(first, [], names=["美元账户"]) == ["CNY"] * 4


def test_a_held_payment_below_the_name_ends_it_too():
    rows = _part_rows("户名", [], names=["美元账户"])
    rows[3] = ["罗美金", "", *rows[3][2:]]  # The payment right below it writes no time.
    plan = table_import.parse(_encode(rows, ".csv"), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                              _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == ["CNY"] * 3


@pytest.mark.parametrize("below", ["美元活期", "美元账户", "账号：1"])
def test_a_line_below_the_header_takes_nothing_from_the_heading_above_it(below):
    assert "CNY" not in _parts("户名", ["美元账户"], below=[below])


def _part_rows(first, lines, names=(), below=()):
    """Two payments, ``names`` between them, ``lines`` alone in the first column, the header again, two payments."""
    head = [first, *(name for name in ("交易时间", "本方账号", "对方账号", "收付标志", "交易金额") if name != first)]
    def paid(day):
        cells = {"交易时间": f"2026-01-0{day} 10:00:00", "本方账号": "SYN-OWN-0001", "对方账号": "SYN-OTHER-0003", "收付标志": "出", "交易金额": "1.03"}
        return [cells.get(name, "合成支行") for name in head]
    alone = lambda words: [words, *[""] * (len(head) - 1)]
    return [head, paid(1), *map(alone, names), paid(2), *map(alone, lines), head, *map(alone, below), paid(3), paid(4)]


def _parted(first, lines, names=(), below=()):
    return table_import.parse(_encode(_part_rows(first, lines, names, below), ".csv"), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)


def _parts(first, lines, names=(), below=()):
    return [row["currency"] for row in _parted(first, lines, names, below)["rows"]]


@pytest.mark.parametrize("lines,names,booked", [(["美元账户"], [], 5), (["美元账户", "账号：SYN-OWN-0002"], [], 5), ([], ["美元账户"], 5)])
def test_an_archive_reads_the_heading_of_a_part_as_a_file_does(client, make_case, lines, names, booked):
    """Its rows are let go as they are read."""
    cid = make_case("Synthetic archive of parts")
    other = [[*LEDGER_HEAD.split(","), "币种"], [*_ledger_row("2026-02-02 10:00:00", "2.05", "98.97").split(","), "人民币"]]
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("a.csv", _encode(_part_rows("户名", lines, names), ".csv"))
        archive.writestr("b.csv", _encode(other, ".csv"))
    _import(client, cid, "parts.zip", raw.getvalue())
    count, totals = funds(client, cid)
    assert count == booked and [total["currency"] for total in totals] == (["", "CNY"] if lines else ["CNY"])


def test_a_bank_cell_below_a_yuan_subtotal_changes_no_other_row():
    rows = [["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "对方开户行"],
            ["2026-01-01 10:00:00", "SYN-OWN-0001", "SYN-OTHER-0003", "出", "1.03", "合成支行"],
            ["人民币小计", "", "", "", "", ""], ["", "", "", "", "", "美元账户"]]
    plan = table_import.parse(_encode(rows, ".csv"), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                              _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == ["CNY"]


@pytest.mark.parametrize("note,booked", [("户名：张福林\n", "1.03"), ("交易明细（美元）\n", None)])
def test_another_member_withholds_only_when_it_states_a_foreign_currency(client, make_case, note, booked):
    cid = make_case("Synthetic member mention")
    _import_all(client, cid, "bundle.zip", _zip([("说明.csv", note), ("交易明细.csv", LEDGER_TEXT)]))
    expected = (1, [{"currency": "CNY", "amount": booked}]) if booked else _open(1, "1.03")
    assert funds(client, cid) == expected


UNBOUND_LEDGER_HEAD = [*LEDGER_HEAD.split(","), "币种名称"]


@pytest.mark.parametrize("value", ["人民币", ""])
@pytest.mark.parametrize("carrier", ["account sheet", "account file", "later note"])
def test_notes_beyond_the_preamble_do_not_withhold_an_unbound_column_reading_cny(client, make_case, value, carrier):
    # Another sheet or member stating 美元 does not contradict the row's own CNY
    # reading; a note after the table keeps only a blank cell from it.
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
    held = carrier == "later note" and not value
    assert funds(client, cid) == ((0, []) if held else (1, [{"currency": "CNY", "amount": "1.03"}]))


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
    assert sum(row["disposition"] == "imported" for row in source["rows"].values()) == 2
    assert funds(client, cid) == _open(2, "3.08")


def _every_foreign_name():
    from app import table_import
    return sorted(table_import._foreign_currency_names())


@pytest.mark.parametrize("name", [*_every_foreign_name(), "us dollar", "HONG KONG DOLLAR", "Japanese Yen", "Euro Dollar",
                                  "Euro", "euros", "Pound Sterling", "Swiss Franc", "Korean Won", "Mexican Peso",
                                  "Israeli New Shekel", "US$", "HK$", "C$", "A$", "S$", "NT$", "MOP$", "€", "£", "JP¥",
                                  "ＵＳ＄", "ＨＫ＄", "￡", "ＪＰ￥", "USDT", "ｕｓｄｔ", "日圆", "円", "港幣"])
def test_every_listed_foreign_name_and_sign_states_a_foreign_currency(name):
    """Each Chinese name (national standard and quotation names), English name and sign, in any case or width."""
    from app import table_import
    label = f"币种：{name}"
    assert table_import._preamble_foreign_currency([[label]]) == (1, 1)
    assert table_import._preamble_withholds_cny([[label]]) == 1


@pytest.mark.parametrize("value", ["¥", "￥", "CNY¥", "ＣＮＹ￥", "人民币", "全部", "CNH", "$", "US", "C", "A", "S",
                                   "UxSx Dollar", "Dollar", "in Europe", "in Dongguan", "in France", "福林贸易公司"])
def test_cny_signs_and_unlisted_words_state_no_foreign_currency(value):
    """The yuan sign and CNH are CNY; a bare $, a letter or a dotted name with other letters names no currency: it leaves a blank cell open."""
    from app import table_import
    yuan = value in {"¥", "￥", "CNY¥", "ＣＮＹ￥", "人民币", "全部", "CNH"}
    assert table_import._preamble_foreign_currency([[f"币种：{value}"]]) == (None, None if yuan else 1)


@pytest.mark.parametrize("cell", ["US", "C", "A", "S", "金额单位：C", "Account in Europe", "in Dongguan", "in France",
                                  "UxSx Dollar account", "货币兑换服务", "货币基金申购", "货币资金余额", "货币市场基金",
                                  "数字货币钱包明细", "虚拟货币兑换记录", "币种说明见附表"])
def test_escaped_names_and_compound_words_never_hold_a_table_without_a_currency_column(cell):
    """Names are escaped and bounded (US$ is not "US" at the end, U.S. Dollar not UxSx Dollar); compounds are not labels."""
    from app import table_import
    assert table_import._preamble_withholds_cny([[cell]]) is None


PERMITTED = ["", "--", "-", "全部", "所有", "ALL", "不限", "人民币", "人民币元", "CNY", "RMB", "元", "¥", "￥", "156", "01",
             "CNH", "本币"]
WITHHELD = ["14", "日圆", "港幣", "USDT", "KZT", "$", "多币种", "本外币", "美元", "人民币/美元", "840"]


@pytest.mark.parametrize("value", [*PERMITTED, *WITHHELD])
def test_a_table_without_a_currency_column_passes_only_the_closed_list(client, make_case, value):
    cid = make_case(f"Synthetic closed list {value}")
    source = register(client, cid, ("plain.csv", f"币种：{value}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    if value in PERMITTED:
        assert [row["reason_code"] for row in rows] == ["transaction_valid"]
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])
    else:
        assert [(row["reason_code"], row["details"]["reason"]) for row in rows] == [
            ("transaction_valid", OPEN_REASON)]
        assert funds(client, cid) == _open(1, "12.34")


@pytest.mark.parametrize("value,booked", [("全部", True), ("多币种", False)])
@pytest.mark.parametrize("carrier", ["later note", "account sheet", "package member"])
def test_the_closed_list_reads_notes_after_the_table_and_beside_it(client, make_case, carrier, value, booked):
    cid = make_case(f"Synthetic closed list {carrier} {value}")
    if carrier == "later note":
        register(client, cid, ("sheet.csv", _encode([*LEDGER_SHEET, [], [f"币种：{value}"]], ".csv")))
    elif carrier == "account sheet":
        _import_all(client, cid, "book.xlsx", _workbook([("账户信息", ACCOUNT_SHEET(value)), ("交易明细", LEDGER_SHEET)]))
    else:
        _import_all(client, cid, "bundle.zip", _zip([("账户信息.csv", f"账号,SYN-BOOK-1\n币种,{value}\n"),
                                                     ("交易明细.csv", LEDGER_TEXT)]))
    assert funds(client, cid) == ((1, [{"currency": "CNY", "amount": "1.03"}]) if booked else _open(1, "1.03"))


def test_a_preview_saved_under_interpretation_4_asks_for_a_new_preview(client, database, make_case):
    """Under 4, 币种：全部 held the table; committing that ready unchanged would book it unseen."""
    import json
    from app.services import imports
    cid = make_case("Synthetic currency interpretation 4 ready")
    view = _upload(client, cid, f"币种：全部\n{HEAD}\n{ROW}\n".encode())
    with database.transaction():
        [saved] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        persisted = json.loads(saved["request_json"])
        assert persisted[imports.SOURCE_CURRENCY_INTERPRETATION_KEY] == imports.SOURCE_CURRENCY_INTERPRETATION_VERSION == 7
        persisted[imports.SOURCE_CURRENCY_INTERPRETATION_KEY] = 4
        database.x("update import_sessions set request_json=? where import_id=?",
                   [json.dumps(persisted), view["import_id"]])
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    blocked = client.post(f"{base}/commit", json=body)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "preview_changed"
    assert funds(client, cid)[0] == 0
    result = _repreview_and_commit(client, cid, view, view["mapping"])
    assert result["ok"] == 1
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("cover,booked", [
    ("币种,缅元", False), ("币种,泰达币", False), ("币种,USDC", False), ("币种,Dollar", False), ("币种,巴基斯坦卢比", False),
    ("户名,账号,币种\n张三,SYN-A,缅元", False), ("币种,户名\n缅元,张三", False), ("币种：现汇", False),
    ("币种,现汇", False), ("币种：本币", True),
    ("币种,\n开户行,某支行", True), ("币种", True), ("币种,福林贸易公司", True)])
def test_a_written_label_value_is_read_beside_or_below_its_label(client, make_case, cover, booked):
    """Without a currency column, whatever is written as a label's value must be on the closed list.

    The value beside the label, else below it, counts even unread (缅元, USDC);
    another label of the block (户名, 开户行) is not a value, nor is a name that
    only starts like a currency (福林贸易公司). A qualifier alone (现汇) is not CNY.
    """
    cid = make_case("Synthetic label value beside or below")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    if booked:
        assert [row["reason_code"] for row in rows] == ["transaction_valid"]
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])
    else:
        assert [row["details"]["reason"] for row in rows] == [OPEN_REASON]
        assert funds(client, cid) == _open(1, "12.34")


@pytest.mark.parametrize("cover,label", [
    ("数字货币：USDT", True), ("数字货币钱包明细", False), ("虚拟货币名称：USDT", True), ("虚拟货币：泰达币", True),
    ("虚拟货币兑换记录", False), ("数字货币类型,USDT", True), ("数字货币钱包明细（USDT）", True),
    ("币种说明：美元", True), ("币种说明见附表", False), ("货币兑换：美元", True), ("货币兑换服务", False),
    ("货币基金：美元", True), ("货币基金申购", False), ("货币资金：美元", True), ("货币资金余额", False),
    ("货币市场：美元", True), ("某某货币市场基金", False)])
def test_a_compound_word_heads_a_value_only_before_a_colon_or_alone(client, make_case, cover, label):
    """数字货币：USDT is a label with an unlisted value; 数字货币钱包明细 is running text (（USDT） holds by brackets)."""
    cid = make_case("Synthetic compound currency label")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [row["reason_code"] for row in rows] == ["transaction_valid"]
    assert funds(client, cid) == (_open(1, "12.34") if label else (1, [{"currency": "CNY", "amount": "12.34"}]))


@pytest.mark.parametrize("cover,head,cell,booked", [
    ("", "币种,币种名称", "¥,日元", False), ("币种：人民币/日元", "币种", "¥", False), ("币种：日元", "币种", "¥", False),
    ("币种：人民币/日元", "币种", "人民币", True), ("日元账户交易明细", "币种", "¥", False), ("", "币种名称", "¥", True),
    ("币种：人民币/日元", "币种名称", "¥", False)])
def test_a_yen_sign_cell_yields_to_what_a_blank_cell_yields_to(client, make_case, cover, head, cell, booked):
    """¥ is CNY but also the yen sign: a currency-like column of its row, or a preamble label listing
    a foreign currency, holds it as it holds a blank cell; so does any note naming the yen."""
    cid = make_case("Synthetic yen sign cell")
    blob = (f"{cover}\n" if cover else "") + f"{HEAD},{head}\n{ROW},{cell}\n"
    source = register(client, cid, ("plain.csv", blob.encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    assert [row["reason_code"] for row in rows] == ["transaction_valid" if booked else "invalid_currency"]


@pytest.mark.parametrize("cover,where,booked", [
    ("日元账户交易明细", "preamble", False), ("日圆", "preamble", False), ("JPY", "preamble", False),
    ("円", "preamble", False), ("注：以上金额为日元", "after", False),
    # Not the yen: a title over a ¥ cell holds it as it holds a blank cell; a date before 元旦 does not.
    ("美元账户交易明细", "preamble", False), ("查询期间：2026年1月1日元旦假期", "preamble", True), (None, None, True)])
@pytest.mark.parametrize("sign", ["¥", "￥"])
def test_a_note_naming_the_yen_holds_a_yen_sign_cell(client, make_case, cover, where, booked, sign):
    """¥ is also the yen sign: a note of the sheet naming the yen (日元, 日圆, 円, JPY, JP¥), before or
    after the table, keeps it from CNY and names its row, as any foreign currency stated there does."""
    cid = make_case("Synthetic yen note over yen sign")
    rows = [[*HEAD.split(","), "币种"], [*ROW.split(","), sign]]
    if where == "preamble":
        rows.insert(0, [cover])
    elif where == "after":
        rows.append([cover])
    source = register(client, cid, ("plain.csv", _encode(rows, ".csv")))
    [row] = [row for row in source["rows"].values() if row["details"].get("reason", "").startswith(("原表第", "表前第", "资金"))]
    if booked:
        assert row["reason_code"] == "transaction_valid"
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])
    else:
        line = 1 if where == "preamble" else 3
        assert (row["reason_code"], row["details"]["reason"]) == (
            "invalid_currency", f"{'表前' if line == 1 else '原表'}第 {line} 行写明的币种与原列不一致，金额待核。")
        assert funds(client, cid)[0] == 0


def test_a_title_naming_the_yen_holds_a_blank_cell(client, make_case):
    cid = make_case("Synthetic yen note over blank cell")
    register(client, cid, ("plain.csv", f"日元账户交易明细\n{HEAD},币种\n{ROW},\n".encode()))
    assert funds(client, cid) == (0, [])


@pytest.mark.parametrize("kind", CNY_CELLS)
@pytest.mark.parametrize("heading,value", [("客户号", "美元"), ("客户号", "人民币"), ("客户号", "缅元"),
                                           ("账户类型", "美元"), ("地址", "人民币")])
def test_a_horizontal_account_block_reads_the_value_under_its_currency_heading(client, make_case, kind, heading, value):
    """户名｜账号｜币种｜客户号 over 张三｜…｜美元｜…: the heading right of 币种 is not its value, the cell below is.

    美元 holds every kind of row; 人民币 holds none; an unread value (缅元)
    holds a blank cell and a table without a currency column.
    """
    cid = make_case(f"Synthetic account block {heading} {value} over {kind}")
    currency, cell, basis = CNY_CELLS[kind]
    block = f"户名,账号,币种,{heading}\n张三,SYN-A,{value},某值"
    table = f"{HEAD},{currency}\n{ROW},{cell}\n" if currency else f"{HEAD}\n{ROW}\n"
    source = register(client, cid, ("plain.csv", f"{block}\n{table}".encode()))
    rows = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
    if value == "美元" or value == "缅元" and (currency is None or kind.endswith(("blank", "sign"))):
        assert [(row["reason_code"], row["details"]["reason"]) for row in rows] == [
            # The line that writes the currency is named: the value's own, or the label's over a value nobody reads.
            ("transaction_valid", OPEN_REASON.replace("第 1 行", "第 2 行") if value == "美元" else OPEN_REASON) if currency is None
            else ("invalid_currency", "表前第 1 行写明的币种与原列不一致，金额待核。")]
        assert funds(client, cid) == (_open(1, "12.34") if currency is None else (0, []))
    else:
        assert [(row["reason_code"], row["details"].get("currency_basis")) for row in rows] == [
            ("transaction_valid", basis)]
        assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("block_head,block_row", [
    # 开户日期 falls in the table's time column and 余额 in its amount column.
    (["开户日期", "账号", "户名", "币种", "余额"], ["2020-01-01", "SYN-BOOK-2", "SYN 户", "美元", "1000.00"]),
    (["开户日期", "账号", "户名", "账户币种", "余额"], ["2020-01-01 09:00:00", "SYN-BOOK-2", "SYN 户", "USD", "1000.00"]),
])
def test_an_account_block_aligned_with_time_and_amount_columns_withholds_cny(client, make_case, suffix,
                                                                              block_head, block_row):
    # The block row reads a time and money in the ledger's columns, but the
    # parser does not accept it as a transaction: its currency still applies.
    cid = make_case("Synthetic aligned account block")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    rows = [LEDGER_HEAD.split(","), first, [], block_head, block_row, LEDGER_HEAD.split(","), second]
    source = register(client, cid, ("sheet" + suffix, _encode(rows, suffix)))
    assert sum(row["disposition"] == "imported" for row in source["rows"].values()) == 2
    assert funds(client, cid) == _open(2, "3.08")


def _aligned_block(currency="USD", currency_column=False):
    headings = LEDGER_HEAD.split(",")
    first = _ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(",")
    second = _ledger_row("2026-01-03 10:00:00", "2.05", "96.92").split(",")
    if currency_column:
        headings.append("交易币种")
        first.append("CNY")
        second.append("CNY")
    return [headings, first, [], ["开户日期", "账号", "户名", "账户币种", "余额"],
            ["2020-01-01 09:00:00", "SYN-BOOK-2", "SYN 户", currency, "1000.00"], headings, second]


@pytest.mark.parametrize("currency,explicit,expected", [
    ("人民币", False, "CNY"), ("USD", True, "CNY"), ("HKD", False, ""), ("港幣", False, ""),
    ("840", False, ""), ("未载明", False, ""),
])
def test_an_aligned_block_only_withholds_an_unproved_default(client, make_case, currency, explicit, expected):
    cid = make_case("Synthetic CNY and foreign controls")
    source = register(client, cid, ("SYN-L.csv", _encode(_aligned_block(currency, explicit), ".csv")))
    assert [source["rows"][n]["reason_code"] for n in (2, 7)] == ["transaction_valid"] * 2
    assert funds(client, cid) == (2, [{"currency": expected, "amount": "3.08"}])


def test_a_foreign_summary_on_a_held_transaction_does_not_withhold_other_rows(client, make_case):
    cid = make_case("Synthetic held remark")
    rows = [[*LEDGER_HEAD.split(","), "摘要"],
            [*_ledger_row("2026-01-02 10:00:00", "1.03", "98.97").split(","), "货款"],
            ["2026-01-03 10:00:00", "SYN-BOOK", "SYN-C", "不明", "2.05", "", "USD"]]
    source = register(client, cid, ("SYN-L.csv", _encode(rows, ".csv")))
    assert source["rows"][3]["disposition"] == "unresolved"
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "1.03"}])


def test_a_ready_under_currency_6_cannot_commit_an_aligned_foreign_block(client, database, make_case, monkeypatch):
    from app import table_import
    from app.services import imports
    from test_feedback_import_api import complete
    cid = make_case("Synthetic currency 6 aligned block")
    with monkeypatch.context() as former:
        former.setattr(imports, "SOURCE_CURRENCY_INTERPRETATION_VERSION", 6)
        former.setattr(table_import, "_account_currency_row", lambda *args: False)
        # The block's 账户币种 stands in the ledger's flag column; that reading read no currency off a flag.
        former.setattr(table_import, "_flags_name_foreign", lambda *args, **kwargs: False)
        ready = _upload(client, cid, _encode(_aligned_block(), ".csv"))
    assert ready["stats"]["ok"] == 2
    base = f"/api/v1/cases/{cid}/imports/{ready['import_id']}"
    body = {"mode": ready["mode"], "mapping": ready["mapping"], "mark_accounts": []}
    if evidence := ready.get("ready_evidence") or ready.get("layout_review"):
        body["ready_revision"] = evidence["revision"]
    blocked = client.post(base + "/commit", json=body)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "preview_changed"
    assert funds(client, cid)[0] == 0
    current = client.post(base + "/preview", json={"mode": ready["mode"], "mapping": ready["mapping"]})
    assert current.status_code == 200, current.text
    job = complete(client, cid, current.json())
    assert job["stage"] == "done" and job["result"]["ok"] == 2, job
    count, [total] = funds(client, cid)
    assert (count, total["currency"]) == (2, "")


def test_a_booked_amount_brings_no_yuan_to_a_row_whose_currency_is_open(client, make_case):
    """CNY, the default of a booked amount without a currency, is no evidence. A column of the booked currency, bound to no
    role here, holds the row as any such column does."""
    def booked(name, heads, cells):
        cid = make_case(f"Synthetic open booked {name}")
        source = register(client, cid, ("plain.csv", f"账户：美元、港币\n{HEAD},入账金额{heads}\n{ROW},12.00{cells}\n".encode()))
        [row] = [row for row in source["rows"].values() if row["disposition"] != "auxiliary"]
        return funds(client, cid), row["details"]
    held, details = booked("alone", "", "")
    assert held == (1, [{"currency": "", "amount": "12.00"}])
    assert details["reason"] == OPEN_REASON and "currency_question" in details
    for name, cell in (("blank", ","), ("written", ",HKD")):
        held, details = booked(name, ",入账币种", cell)
        assert held[0] == 0 and "金额待核" in details["reason"]
