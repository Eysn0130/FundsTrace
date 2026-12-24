"""The currency a heading line states, and a currency column of the domestic code alone. Synthetic rows."""
import csv
import io
import json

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
def test_a_currency_column_of_the_domestic_code_alone_is_rmb(code):
    booked = _read([_row(i, currency=code) for i in range(5)])
    assert [row["currency"] for row in booked] == ["CNY"] * 5
    assert len(_read([_row(i, currency=code if i else "") for i in range(5)])) == 5


@pytest.mark.parametrize("other", ["14", "USD", "02", "美元", "人民币", "CNY", "CN", "其他"])
def test_beside_any_other_code_the_domestic_one_stays_open(other):
    booked = _read([*[_row(i, currency="01") for i in range(4)], _row(4, currency=other)])
    assert len(booked) <= 1 and all(str(row["trade_time"]).startswith("2026-01-05") for row in booked)


def test_a_foreign_note_keeps_the_domestic_code_open():
    rows = [_row(i, currency="01") for i in range(4)]
    width = [""] * (len(HEAD) - 1)
    assert not _read(rows, above=[["币种：美元", *width]])
    assert not _read(rows, head=[*HEAD[:4], "交易金额(美元)", *HEAD[5:]])


def test_the_earlier_reading_leaves_the_domestic_code_open():
    assert not _read([_row(i, currency="01") for i in range(4)], _unit_statement=3)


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
    """The currencies booked, and the candidates each held transaction asks about."""
    held = [record["details"] for record in plan["records"] if record["reason_code"] == "invalid_currency"]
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
        assert _outcome(_table(line, None, **options)) == ([], [["CNY", "USD"]] * 2)
    assert _outcome(_table(line, "人民币")) == ([], [["CNY", "USD"]] * 2)
    assert _outcome(_table(line, "美元")) == (["USD", "USD"], [])


@pytest.mark.parametrize("line", OF_NOBODY)
def test_a_currency_of_nobody_in_particular_is_asked_about(line):
    asked = ["CNY", "HKD" if "HKD" in line else "USD"]
    for options in ({}, {"sep": "\t"}, {"workbook": True}):
        assert _outcome(_table(line, "", **options)) == _outcome(_table(line, None, **options)) == ([], [asked] * 2)
    # A currency on the own number's line contradicts a written 人民币; a title does not.
    assert _outcome(_table(line, "人民币")) == (([], [asked] * 2) if line == "账号：O 合成 USD" else (["CNY", "CNY"], []))


@pytest.mark.parametrize("line", OF_NOTHING)
def test_a_name_a_remark_or_a_rate_states_no_currency(line):
    for options in ({}, {"workbook": True}):
        assert _outcome(_table(line, "", **options)) == _outcome(_table(line, None, **options)) == (["CNY", "CNY"], [])


def test_the_question_names_the_line_and_its_text():
    [first, second] = [json.loads(record["details"]["currency_question"]) for record in _table("账号：O 户名：合成 USD")["records"]
                       if record["reason_code"] == "invalid_currency"]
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
    assert read(None) == read("") == (([], [["CNY", "USD"]] * 2) if foreign else booked)
    # What the column writes is the rows' own currency: a closing line may be one of several totals.
    assert read("人民币") == booked and read("美元") == (["USD", "USD"], [])
