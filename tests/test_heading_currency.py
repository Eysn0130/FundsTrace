"""The currency a heading line states, and a currency column of the domestic code alone. Synthetic rows."""
import csv
import io
import json
import re

import pytest
from openpyxl import Workbook

from app import table_import

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "余额", "摘要"]


def _row(i, flag="借", currency="人民币", summary="合成"):
    return [f"2026-01-{i % 28 + 1:02d} 10:{i % 60:02d}:00", "SYN-A1", f"SYN-B{i}", flag, f"{i + 1}.00", currency, "", summary]


def _plan(rows, head=HEAD, above=(), **options):
    text = io.StringIO()
    csv.writer(text).writerows([*above, head, *rows])
    return table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=True, _source_name="syn.csv",
                              suffix=".csv", _amount_sign=True, **options)


def _read(rows, **more):
    return _plan(rows, **more)["rows"]


@pytest.mark.parametrize("code", ["01", "001"])
def test_a_currency_column_of_the_domestic_code_alone_stays_open(code):
    booked = _read([_row(i, currency=code) for i in range(5)])
    assert [row["currency"] for row in booked] == [code] * 5
    assert len(_read([_row(i, currency=code if i else "") for i in range(5)])) == 5


@pytest.mark.parametrize("other", ["14", "USD", "02", "美元", "人民币", "CNY", "CN", "其他"])
def test_beside_any_other_code_the_domestic_one_stays_open(other):
    booked = _read([*[_row(i, currency="01") for i in range(4)], _row(4, currency=other)])
    named = {"USD": "USD", "美元": "USD", "人民币": "CNY", "CNY": "CNY"}.get(other, other)
    assert [row["currency"] for row in booked] == ["01"] * 4 + [named]


def test_a_foreign_note_keeps_the_domestic_code_open():
    """The rows count with the code as written, neither the yuan nor the currency named."""
    rows = [_row(i, currency="01") for i in range(4)]
    width = [""] * (len(HEAD) - 1)
    assert [row["currency"] for row in _read(rows, above=[["币种：美元", *width]])] == ["01"] * 4
    # The amount's own heading in a foreign currency leaves the amount itself unread.
    assert not _read(rows, head=[*HEAD[:4], "交易金额(美元)", *HEAD[5:]])


def test_the_earlier_reading_leaves_the_domestic_code_open():
    assert {row["currency"] for row in _read([_row(i, currency="01") for i in range(4)], _unit_statement=3)} == {"01"}


OWN = "6222000000000001"
BLOCK_HEAD = ["交易时间", "对方账号", "收付标志", "交易金额", "余额", "币种", "摘要"]


def _line(*cells):
    return [*cells, *[""] * (len(BLOCK_HEAD) - len(cells))]


def _page(day, currency=""):
    return [[f"2026-01-{day:02d} 09:00:00", "6222000000000099", "收入", "7.00", "107.00", currency, "合成"],
            [f"2026-01-{day + 1:02d} 09:00:00", "6222000000000099", "支出", "1.00", "106.00", currency, "合成美元"]]


def _book(*lines, **options):
    text = io.StringIO()
    csv.writer(text).writerows(lines)
    return table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=True, _source_name="syn.csv",
                              suffix=".csv", _amount_sign=True, **options)


def _totals(*lines, **options):
    return _book(*lines, **options)["stats"]["currency_totals"]


STATED = [("账号：" + OWN, "美元"), ("账号", OWN, "美元"), ("账号：" + OWN, "合成户名", "USD"), ("账号：" + OWN + " 美元",),
          ("账号：" + OWN, "币种：美元"), ("账号：" + OWN, "币种", "美元")]


@pytest.mark.parametrize("stated", STATED)
@pytest.mark.parametrize("again", [True, False])
def test_a_block_currency_is_that_of_its_blank_cells(stated, again):
    header = [BLOCK_HEAD] if again else []
    top = [_line("账号：" + OWN), BLOCK_HEAD, *_page(1)]
    assert _totals(_line(*stated), BLOCK_HEAD, *_page(1)) == {"USD": "8.00"}
    assert _totals(*top, _line(*stated), *header, *_page(3)) == {"CNY": "8.00", "USD": "8.00"}
    # Back to yuan where a block says so.
    assert _totals(*top, _line(*stated), *header, *_page(3), _line("账号：" + OWN, "人民币"), *header, *_page(5)) == {
        "CNY": "16.00", "USD": "8.00"}


@pytest.mark.parametrize("stated", STATED)
def test_a_cell_that_names_another_currency_than_its_block_is_held(stated):
    top = [_line("账号：" + OWN), BLOCK_HEAD, *_page(1)]
    for written in ("CNY", "人民币", "欧元"):
        plan = _book(*top, _line(*stated), BLOCK_HEAD, *_page(3, written))
        assert plan["stats"]["currency_totals"] == {"CNY": "8.00"}
        held = [record for record in plan["records"] if record["reason_code"] == "invalid_currency"]
        assert len(held) == 2 and all("与原列不一致" in record["details"]["reason"] for record in held)
    assert _totals(*top, _line(*stated), BLOCK_HEAD, *_page(3, "美元")) == {"CNY": "8.00", "USD": "8.00"}


@pytest.mark.parametrize("currency", ["外币", "840", "人民币/美元", "多币种", "美元户 欧元户"])
def test_a_block_that_names_no_one_currency_holds_its_blank_cells(currency):
    top = [_line("账号：" + OWN), BLOCK_HEAD, *_page(1)]
    assert _totals(*top, _line("账号：" + OWN, "币种：" + currency), BLOCK_HEAD, *_page(3)) == {"CNY": "8.00"}


@pytest.mark.parametrize("stated", [("币种：美元",), ("账号：" + OWN, "货币基金：美元"), ("账号：" + OWN, "数字货币：美元")])
def test_a_currency_that_is_not_said_of_the_own_account_fills_no_blank_cell(stated):
    assert _totals(_line(*stated), BLOCK_HEAD, *_page(1)) == {}


def test_the_number_alone_after_a_foreign_block_leaves_the_currency_open():
    lines = [_line("账号：" + OWN), BLOCK_HEAD, *_page(1), _line("账号：" + OWN, "美元"), BLOCK_HEAD, *_page(3),
             _line("账号：" + OWN), BLOCK_HEAD]
    assert _totals(*lines, *_page(5)) == {"CNY": "8.00", "USD": "8.00"}
    assert _totals(*lines, *_page(5, "人民币")) == {"CNY": "16.00", "USD": "8.00"}


def test_a_remark_states_no_block_and_a_lone_currency_between_pages_leaves_the_next_open():
    rows = _page(1)
    rows[0][-1] = "账号：" + OWN + " 美元"
    top = [_line("账号：" + OWN), BLOCK_HEAD, *rows, *_page(3)]
    assert _totals(*top, _line("本页合计", "", "", "16.00"), *_page(5)) == {"CNY": "24.00"}
    assert _totals(*top, _line("美元"), _line("本页合计", "", "", "16.00"), *_page(5)) == {"CNY": "16.00"}


def test_the_earlier_reading_keeps_its_blank_cells():
    assert _totals(_line("账号：" + OWN, "美元"), BLOCK_HEAD, *_page(1), _unit_statement=3) == {"CNY": "8.00"}


HEADINGS = ["交易日期", "收入", "支出", "余额", "对方账号", "摘要"]
MOVES = [["2024-01-03", "1200.00", "", "1200.00", "20010000000000000026", "转存"], ["2024-01-04", "", "300.50", "899.50", "", "购汇 USD"]]


def _table(line, currency=None, sep=",", workbook=False):
    """Two transactions below the own account and ``line``; the currency column is absent (None) or writes ``currency``."""
    cells = line.replace("O", OWN).split("|")
    lead = [cells] if OWN in "".join(cells) else [["账号：" + OWN], cells]
    more = [] if currency is None else [currency]
    rows = [*lead, HEADINGS + ["币种"][:len(more)], *([*row, *more] for row in MOVES)]
    if workbook:
        book, stream = Workbook(), io.BytesIO()
        for row in rows:
            book.active.append([cell or None for cell in row])
        book.save(stream)
        content, suffix = stream.getvalue(), ".xlsx"
    else:
        text = io.StringIO()
        csv.writer(text, delimiter=sep).writerows(rows)
        content, suffix = text.getvalue().encode(), ".tsv" if sep == "\t" else ".csv"
    return table_import.parse(io.BytesIO(content), suffix=suffix, _structure_reading=True, _amount_sign=True, _source_name="syn" + suffix)


def _outcome(plan):
    """The currencies booked ("" where it is open), and the candidates each transaction asks about."""
    held = [record["details"] for record in plan["records"] if "currency_question" in record["details"]]
    assert sum(record["reason_code"] == "invalid_currency" for record in plan["records"]) + sum(not row["currency"] for row in plan["rows"]) == len(held)
    return [row["currency"] for row in plan["rows"]], [json.loads(details["currency_question"])["candidates"] for details in held]


# The label however it is spaced, and the currency written right beside the own number.
OF_THE_ACCOUNT = ["币　种：美元", "币 种：USD", "币\u00a0种:美元", "币\u200b种：美元", "币　种|美元", "币　别：美元", "货 币：USD", "币　种　：　美　元", "币种：U S D",
                  "账号：O USD", "账号：O　USD", "账号：O美元", "账号：O(USD)", "账号：O（美元）", "账号：O-USD", "账号：O/USD", "账号|O USD",
                  "账号：O|USD", "卡号：O USD", "账号：O 币种 USD"]
# A currency is written, whose it is is not.
OF_NOBODY = ["账号：O 户名：合成 USD", "账号：O 合成 USD", "美元账户交易明细", "美 金 账 户 明 细", "HKD Savings Account Statement"]
# Names, remarks, rates and the domestic currency.
OF_NOTHING = ["户名：张福林", "户名：美元贸易公司", "户名：USD Trading Co", "香港元朗支行", "备注：购汇 USD", "摘要：购汇美元", "汇率 美元 7.1", "不含 USD",
              "地址：HKD Plaza", "币　种：人民币", "币 种：全部", "账号：O 人民币", "账号：O CNY", "打印币 别：人民币"]


@pytest.mark.parametrize("line", OF_THE_ACCOUNT)
def test_a_currency_stated_for_the_account_is_never_yuan(line):
    for options in ({}, {"sep": "\t"}, {"workbook": True}):
        assert _outcome(_table(line, "", **options)) == (["USD", "USD"], [])
        # A table without a currency column says no more and no less than one whose currency cells are all empty.
        # One spelt with gaps is asked about where no column of currencies stands there to be filled.
        gaps = re.search("美　元|U S D", line)
        assert _outcome(_table(line, None, **options)) == ((["", ""], [["CNY", "USD"]] * 2) if gaps else (["USD", "USD"], []))
    assert _outcome(_table(line, "人民币")) == ([], [["CNY", "USD"]] * 2)
    assert _outcome(_table(line, "美元")) == (["USD", "USD"], [])


@pytest.mark.parametrize("line", OF_NOBODY)
def test_a_currency_of_nobody_in_particular_is_asked_about(line):
    asked = ["CNY", "HKD" if "HKD" in line else "USD"]
    for options in ({}, {"sep": "\t"}, {"workbook": True}):
        assert _outcome(_table(line, "", **options)) == ([], [asked] * 2)
        # Without a currency column the rows count, in no currency.
        assert _outcome(_table(line, None, **options)) == (["", ""], [asked] * 2)
    # A currency on the own number's line contradicts a written 人民币; a title does not.
    assert _outcome(_table(line, "人民币")) == (([], [asked] * 2) if line == "账号：O 合成 USD" else (["CNY", "CNY"], []))


@pytest.mark.parametrize("line", OF_NOTHING)
def test_a_name_a_remark_or_a_rate_states_no_currency(line):
    for options in ({}, {"workbook": True}):
        assert _outcome(_table(line, "", **options)) == _outcome(_table(line, None, **options)) == (["CNY", "CNY"], [])


def test_the_question_names_the_line_and_its_text():
    [first, second] = [json.loads(record["details"]["currency_question"]) for record in _table("账号：O 户名：合成 USD")["records"]
                       if "currency_question" in record["details"]]
    assert first == second == {"policy": "currency-question-v1", "line": 1, "text": f"账号:{OWN} 户名:合成 USD", "candidates": ["CNY", "USD"]}


def test_the_earlier_reading_asks_nothing(line="账号：O 户名：合成 USD"):
    text = "\n".join([line.replace("O", OWN), ",".join(HEADINGS), *(",".join(row) for row in MOVES)])
    plan = table_import.parse(io.BytesIO(text.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _unit_statement=3)
    assert not any("currency_question" in record["details"] for record in plan["records"])


TWO_SIDED = (["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额"],
             [["2024-01-03 10:00:00", OWN, "甲", "6222000000000099", "乙", "100.00"], ["2024-01-04 10:00:00", "6222000000000099", "乙", OWN, "甲", "50.00"]])
ONE_SIDED = (["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"],
             [["2024-01-03 10:00:00", OWN, "6222000000000099", "出", "100.00"], ["2024-01-04 10:00:00", OWN, "6222000000000099", "进", "50.00"]])


@pytest.mark.parametrize("head,rows", [TWO_SIDED, ONE_SIDED])
@pytest.mark.parametrize("closing,foreign", [(["币种：美元"], True), (["币　种：美元"], True), (["币种", "美元"], True), (["以上金额币种为美元"], True),
                                             (["备注：购汇美元"], False), (["币种：人民币"], False), (["户名：张福林"], False)])
def test_a_closing_line_states_the_currency_of_blank_cells_too(head, rows, closing, foreign):
    def read(currency=None):
        more = [] if currency is None else [currency]
        text = io.StringIO()
        csv.writer(text).writerows([head + ["币种"][:len(more)], *([*row, *more] for row in rows), closing])
        return _outcome(table_import.parse(io.BytesIO(text.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                                           _source_name="syn.csv"))
    booked = ["CNY", "CNY"], []
    assert read("") == (([], [["CNY", "USD"]] * 2) if foreign else booked)
    assert read(None) == ((["", ""], [["CNY", "USD"]] * 2) if foreign else booked)
    # What the column writes is the rows' own currency: a closing line may be one of several totals.
    assert read("人民币") == booked and read("美元") == (["USD", "USD"], [])


BOOKED_HEAD = ["交易时间", "本方账号", "收付标志", "交易金额", "交易币种", "入账金额", "入账币种", "对方账号"]


def _booked(day, currency="", booked="", own=OWN):
    return [[f"2026-01-{day:02d} 09:00:00", own, "支出", "7.00", currency, "7.00", booked, "6222000000000099"]]


def _kept(plan):
    """({booked currency}, how many rows ask a currency question): "" is a row counted in no currency."""
    return ({row["currency"] for row in plan["rows"]},
            sum("currency_question" in record["details"] for record in plan["records"]))


@pytest.mark.parametrize("currency", ["", "美元", "欧元"])
def test_a_blank_booked_currency_is_that_of_its_block(currency):
    first, later = ["账号：" + OWN, "币种：美元"], ["账号：" + OWN, "币种：欧元"]
    pad = lambda line: [*line, *[""] * (len(BOOKED_HEAD) - len(line))]
    plan = _book(pad(first), BOOKED_HEAD, *_booked(1, currency), pad(later), BOOKED_HEAD, *_booked(3, currency))
    assert [row["currency"] for row in plan["rows"]] == ["USD", "EUR"]
    # Nobody's currency leaves it open, and a stated one that contradicts the account's is held.
    assert _kept(_book(pad(["账号：" + OWN + " 户名：合成 USD"]), BOOKED_HEAD, *_booked(1, currency))) == (set(), 1)
    assert _kept(_book(pad(first), BOOKED_HEAD, *_booked(1, currency, "人民币"))) == (set(), 1)


@pytest.mark.parametrize("text", ["账号：6222000000000034 美元", "转美元账户", "购汇美元", "USD", "收款人 卡号：6222000000000034（美元）"])
def test_a_remark_wrapped_to_its_own_line_states_no_block(text):
    wrapped = ["", "", "", "", "", "", text]
    lead = _line("账号：" + OWN)
    assert _totals(lead, BLOCK_HEAD, *_page(1), wrapped, *_page(3)) == {"CNY": "16.00"}
    head = [name for name in BLOCK_HEAD if name != "币种"]
    pages = [[cell for index, cell in enumerate(row) if index != 5] for row in (*_page(1), wrapped, *_page(3))]
    assert _totals(["账号：" + OWN], head, *pages) == {"CNY": "16.00"}


@pytest.mark.parametrize("line", [
    ("打印日期：2026-02-01 账号：" + OWN + " 币种：美元",), ("打印时间：2026-02-01", "账号：" + OWN, "币种：美元"),
    ("起始日期", "20260101", "账号", OWN, "币种", "美元"), ("第2页 共3页 账号：" + OWN + " 币种：美元",),
    ("本页合计 账号：" + OWN + " 美元", "", "", "8.00")])
def test_a_later_page_heading_counts_whatever_else_its_line_says(line):
    assert _totals(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), _line(*line), *_page(3)) == {"CNY": "8.00", "USD": "8.00"}


@pytest.mark.parametrize("label", ["手续费币种", "折算币种", "对方币种", "对手账户币种", "授信币种", "目标币种", "查询币种", "打印币种"])
def test_the_currency_of_something_else_fills_no_blank_cell(label):
    assert _kept(_book(_line("账号：" + OWN, label + "：美元"), BLOCK_HEAD, *_page(1))) == (set(), 2)
    assert _totals(_line("账号：" + OWN, label + "：美元"), BLOCK_HEAD, *_page(1, "人民币")) == {"CNY": "8.00"}
    # The account's own label beside it still counts.
    assert _totals(_line("账号：" + OWN, label + "：人民币 币种：美元"), BLOCK_HEAD, *_page(1)) == {"USD": "8.00"}


@pytest.mark.parametrize("label", ["账户币种", "记账币种", "交易币种", "结算币种", "原币种", "币别", "货币", "Currency", "CCY"])
def test_the_labels_of_the_account_currency_fill_it(label):
    assert _totals(_line("账号：" + OWN, label + "：美元"), BLOCK_HEAD, *_page(1)) == {"USD": "8.00"}


def test_a_row_of_another_account_takes_no_currency_from_the_block():
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "摘要"]
    rows = [["2026-01-01 09:00:00", OWN, "6222000000000099", "支出", "7.00", "", ""],
            ["2026-01-02 09:00:00", "6222000000000034", "6222000000000099", "支出", "1.00", "", ""]]
    plan = _book(_line("账号：" + OWN + " USD"), head, *rows)
    assert plan["stats"]["currency_totals"] == {"USD": "7.00"} and _kept(plan) == ({"USD"}, 1)


GUIDANCE = ["外币业务请咨询95588", "外币账户明细请另行打印", "本对账单不含外币账户交易", "本明细仅包含人民币账户，外币账户请另行查询",
            "外币交易按交易日汇率折算为人民币入账", "本行吸收的本外币存款依照《存款保险条例》受到保护", "本行美元汇率以当日牌价为准",
            "注意：美元账户需凭护照办理", "Notes: USD transactions are converted at daily rate", "人民币合计：1200.00 美元合计：0.00",
            "合计：人民币 1200.00 美元 0.00", "备注：外币户请到柜台",
            "美元汇率 7.10", "USD/CNY 7.10", "参考汇率：1美元=7.1人民币", "外币存款不受存款保险保障",
            "1、外币账户明细请另行打印", "1.外币业务请咨询95588", "（本对账单不含外币账户交易）", "(外币业务请咨询95588)",
            "温馨提示：如需打印外币账户明细，请到柜台办理", "如需查询外币账户请致电95588", "备注：外币对账单请到柜台打印",
            "以上内容为人民币账户明细，外币账户请至柜台查询", "本账户不支持外币业务", "本账户户主张福林", "户名：合成美元债券投资专户"]


@pytest.mark.parametrize("line", GUIDANCE)
@pytest.mark.parametrize("closing", [True, False])
def test_guidance_on_other_accounts_and_a_nought_total_hold_no_yuan(line, closing):
    head = [name for name in BLOCK_HEAD if name != "币种"]
    for columns, rows in ((BLOCK_HEAD, _page(1)), (head, [[cell for index, cell in enumerate(row) if index != 5] for row in _page(1)])):
        lines = [["账号：" + OWN], columns, *rows, [line]] if closing else [["账号：" + OWN], [line], columns, *rows]
        assert _totals(*lines) == {"CNY": "8.00"}


@pytest.mark.parametrize("line", ["美元账单", "HKD Statement", "活期存款USD", "以上交易均为美元", "本表均为美元", "本位币：美元", "CUR: USD",
                                  "交易明细 美元", "账号 USD", "美元合计：2.00", "美元账户余额：0.00", "usd", "$", "币种：14", "币种：dollar",
                                  "备注：以上金额均为美元", "对方账号：全部；USD", "对方账号：6222000000000026。以上交易均为美元", "对方户名：合成甲 USD", "对方户名：全部|美元", OWN + " 美元", "户名：合成 USD",
                                  # Guidance words after a statement leave it standing.
                                  "美元账户 汇率 7.10", "美元账户对账单请核对", "美元账户交易明细仅供参考", "美元账户柜台流水", "账户性质：美元结汇户",
                                  "美元对账单联系电话95588", "以上交易均为美元如有疑问请联系95588", "美元结汇账户交易明细", "以上金额为美元折合人民币另行计算",
                                  "USD Account Exchange Rate 7.10", "All amounts are in USD please contact us for queries",
                                  "USD Statement of Account Please contact us", "户名：合成 USD 汇率 7.10", "美元活期存款 牌价 7.1",
                                  # So does a remark on the account, and a yuan total converted from the currency.
                                  "备注：本账户为美元账户", "备注：本户为美元户", "备注：交易金额为美元", "美元余额：0.00 折合人民币合计：1200.00",
                                  "美元账户明细请咨询95588", "美元账户明细需凭护照打印", "美元交易明细折合人民币", "外币账户明细折算为人民币",
                                  "美元余额 0.00 换算人民币合计：1200.00", "币种 USD/CNY 7.10", "USD Balance 0.00 Equivalent CNY 1200.00"])
def test_a_currency_named_in_any_of_these_ways_is_asked_about(line):
    head = [name for name in BLOCK_HEAD if name != "币种"]
    without = [[cell for index, cell in enumerate(row) if index != 5] for row in _page(1)]
    assert _kept(_book(["账号：" + OWN], [line], head, *without)) == ({""}, 2)
    assert _kept(_book(["账号：" + OWN], head, *without, [line])) == ({""}, 2)
    assert _kept(_book(["账号：" + OWN], head, *without, [line], *without)) == ({""}, 4)
    assert _kept(_book(_line("账号：" + OWN), _line(line), BLOCK_HEAD, *_page(1))) == (set(), 2)


@pytest.mark.parametrize("line", ["币种 美元汇率 7.10", "币种 美元请咨询95588", "币种 美元 汇率 7.10", "Currency USD Exchange Rate 7.10", "交易币种 USD/汇率 7.10", "币种美元请核对",
                                  "备注：币种为美元", "账号：" + OWN + " USD请核对", "账号：" + OWN + " 美元 汇率 7.10"])
def test_a_currency_stated_for_the_account_counts_whatever_follows_it(line):
    head = [name for name in BLOCK_HEAD if name != "币种"]
    without = [[cell for index, cell in enumerate(row) if index != 5] for row in _page(1)]
    assert _kept(_book(["账号：" + OWN], [line], head, *without)) == ({""}, 2)
    assert _totals(_line("账号：" + OWN), _line(line), BLOCK_HEAD, *_page(1)) == {"USD": "8.00"}


@pytest.mark.parametrize("cells", [("备注：", "币种：美元"), ("备注", "", "币种：美元")])
def test_a_label_beside_an_empty_remark_is_not_the_remark(cells):
    assert _totals(_line("账号：" + OWN), _line(*cells), BLOCK_HEAD, *_page(1)) == {"USD": "8.00"}
    assert _totals(_line("账号：" + OWN), _line("备注：", "购汇美元"), BLOCK_HEAD, *_page(1)) == {"CNY": "8.00"}


@pytest.mark.parametrize("lines,later", [
    ([["账号：" + OWN], ["", "", "", "", "", "", "币种：美元"]], {"CNY": "8.00", "USD": "8.00"}),
    ([["", "", "", "", "", "", "美元账户交易明细"], ["账号：" + OWN]], {"CNY": "8.00"}),
    ([["", "", "", "", "", "", "美元账户交易明细"], ["账号：" + OWN], BLOCK_HEAD], {"CNY": "8.00"})])
def test_a_centred_heading_of_a_later_block_is_no_wrapped_remark(lines, later):
    assert _totals(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), *[_line(*line) for line in lines], *_page(3)) == later


@pytest.mark.parametrize("wrapped", ["币种：美元", "交易币种：USD 汇率7.10", "购汇 交易币种 美元"])
@pytest.mark.parametrize("lines", [[None, "账号"], ["账号", "表头", None]])
def test_a_line_that_may_be_a_remark_or_a_heading_fills_no_cell(wrapped, lines):
    written = {None: ["", "", "", "", "", "", wrapped], "账号": _line("账号：" + OWN), "表头": BLOCK_HEAD}
    plan = _book(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), *[written[line] for line in lines], *_page(3))
    assert _kept(plan) == ({"CNY"}, 2)
    assert _totals(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), *[written[line] for line in lines], *_page(3, "人民币")) == {"CNY": "16.00"}


@pytest.mark.parametrize("text", ["以上金额均为美元", "以上交易币种：美元", "美元账户交易明细", "币种：美元", "交易币种：美元", "Currency: USD",
                                  "美元活期存款", "All amounts are in USD", "USD Statement", "美元合计：150.00"])
def test_a_centred_closing_statement_is_no_wrapped_remark(text):
    assert _kept(_book(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), ["", "", "", "", "", "", text])) == (set(), 2)


def test_an_account_s_name_alone_in_the_remarks_is_the_remark_above_going_on():
    """Nothing but 美元账户 in the column of the parties' words: a remark, which decides no currency (_currency_line)."""
    assert _kept(_book(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), ["", "", "", "", "", "", "美元账户"])) == ({"CNY"}, 0)


def test_a_line_that_may_be_a_remark_does_not_turn_a_dollar_block_to_yuan():
    wrapped = ["", "", "", "", "", "", "币种：人民币"]
    assert _kept(_book(_line("账号：" + OWN + " 美元"), BLOCK_HEAD, *_page(1), wrapped, *_page(3))) == ({"USD"}, 2)
    assert _totals(_line("账号：" + OWN), BLOCK_HEAD, *_page(1), wrapped, *_page(3)) == {"CNY": "16.00"}


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("line", ["账户币种：HKD", "账户币种,HKD,开户行,虚构银行,账户状态,正常", "美元", "USD", "HKD账户", "(港币)", ",,,美元", "币种,港币",
                                  "制表：张三,复核：李四,币种：港币", "单位：美元", "甲,乙,丁,金额(美元),戊,己,庚"])
def test_no_blank_cell_below_a_line_that_names_a_currency_counts_in_yuan(line, again):
    """Whatever ends the part above, the rows below it never take the yuan for granted; with the account they take its currency."""
    lines = [_line("账号：" + OWN), BLOCK_HEAD, *_page(1), _line(*line.split(",")), *([BLOCK_HEAD] if again else []), *_page(3)]
    assert _totals(*lines) in ({"CNY": "8.00"}, {})
    assert all(row["trade_time"].day < 3 for row in _book(*lines)["rows"])
