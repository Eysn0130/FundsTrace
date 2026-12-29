"""A foreign currency named anywhere outside a table's columns is asked about; no payment counts in CNY by default beside it."""
from collections import Counter
import io

import openpyxl
import pytest

from app import table_import
from test_second_table_under_an_unknown_heading import HEAD, OWN, ledger

ROWS, LATER = ledger(OWN), ledger(OWN, year=2025)


def read(lines, *, name="流水.csv", sheet=None):
    """The currencies of the payments counted; "" is asked about."""
    width = max(map(len, lines))
    lines = [[*line, *[""] * (width - len(line))] for line in lines]
    if sheet is None:
        raw = "\n".join(map(",".join, lines)).encode()
    else:
        book, held = openpyxl.Workbook(), io.BytesIO()
        book.active.title = sheet
        for line in lines:
            book.active.append(line)
        book.save(held)
        raw, name = held.getvalue(), name.replace(".csv", ".xlsx")
    plan = table_import.parse(io.BytesIO(raw), suffix=name[name.rindex("."):], _structure_reading=True, _amount_sign=True, _source_name=name)
    return dict(Counter(row["currency"] for row in plan["rows"])), plan


ASKED, YUAN = {"": 8}, {"CNY": 8}


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("title", [[], [["客户账户信息"]]])
@pytest.mark.parametrize("code", ["HKD", "usd", "港币", "美元", "840"])
@pytest.mark.parametrize("head", [["账户", "币种", "余额"], ["账号", "币种"], ["", "账户", "币种", "余额"]])
def test_a_small_table_between_the_payments(head, code, title, again):
    values = [{"币种": code, "余额": "1000.00", "": ""}.get(name, OWN) for name in head]
    found, _plan = read([HEAD, *ROWS, *title, head, values, *([HEAD] if again else []), *LATER])
    assert set(found) == {""}


def test_a_small_table_in_yuan_asks_nothing():
    assert set(read([HEAD, *ROWS, ["账户", "币种", "余额"], [OWN, "人民币", "1000.00"], HEAD, *LATER])[0]) == {"CNY"}


@pytest.mark.parametrize("title, expected", [
    *((text, ASKED) for text in ("usd", "Usd", "hkd", "HKD-港币", "USD_美元", "虚构银行usd对账单", "usd account", "币种:hkd", "外币账户")),
    *((text, YUAN) for text in ("参考汇率：USD 7.10  HKD 0.91", "非外币", "非外币账户", "840", "all", "客户:Husdon", "人民币"))])
def test_a_title_above(title, expected):
    assert read([[title], HEAD, *ROWS])[0] == expected


@pytest.mark.parametrize("cell", ["账户币种：港币", "币种：HKD", "港币", "usd"])
def test_a_cell_beside_the_table_speaks_as_a_line_above(cell):
    first = [[*ROWS[0], "", cell], *ROWS[1:]]
    assert read([HEAD, *first])[0] == ASKED
    assert "CNY" not in read([[*HEAD, "", cell], *ROWS])[0]


@pytest.mark.parametrize("cell, code", [("港币", "HKD"), ("HKD", "HKD"), ("usd", "USD"), ("美元", "USD")])
def test_a_currency_behind_every_payment_is_its_own(cell, code):
    assert read([HEAD, *([*row, "", cell] for row in ROWS)])[0] == {code: 8}
    mixed = [[*row, "", cell if number % 2 else "人民币"] for number, row in enumerate(ROWS)]
    assert read([HEAD, *mixed])[0] == {code: 4, "CNY": 4}
    # One row without it: which currency that one has is not told.
    assert "CNY" not in read([HEAD, *([*row, "", cell if number else ""] for number, row in enumerate(ROWS))])[0]


@pytest.mark.parametrize("remark", ["购汇美元", "美元货款", "美元贸易公司", "HKD 汇率 0.91"])
def test_words_beside_the_table_that_are_no_currency_ask_nothing(remark):
    assert read([HEAD, [*ROWS[0], "", remark], *ROWS[1:]])[0] == YUAN


@pytest.mark.parametrize("name, expected", [
    *((text, ASKED) for text in ("港币", "HKD", "美元活期", "港币账户流水", "usd流水", "HKD-1234", "外币", "jpy2024")),
    *((text, YUAN) for text in ("人民币", "Sheet1", "张港币", "ALL", "TOP", "流水2024"))])
def test_the_name_of_a_sheet_or_file_only_asks(name, expected):
    assert read([HEAD, *ROWS], name=name + ".csv")[0] == read([HEAD, *ROWS], sheet=name)[0] == expected


@pytest.mark.parametrize("line", [["币种：人民币"], ["单位：元"]])
def test_a_name_asks_nothing_where_the_table_names_the_yuan(line):
    assert read([line, HEAD, *ROWS], name="港币.csv")[0] == YUAN
    assert read([HEAD, *ROWS], name="外币.csv", sheet="人民币")[0] == YUAN
    head = ["交易金额(元)" if text == "交易金额" else text for text in HEAD]
    assert read([head, *ROWS], name="港币.csv")[0] == YUAN


@pytest.mark.parametrize("title", ["港币", "HKD", "外币", "美元账户交易明细"])
def test_a_title_against_the_column(title):
    def told(value):
        found, plan = read([[title], [*HEAD, "币种"], *([*row, value] for row in ROWS)])
        return found, plan["stats"]["reason_counts"].get("invalid_currency", 0)
    assert told("CNY") == told("人民币") == ({}, 8)
    assert told("HKD") == ({"HKD": 8}, 0)


@pytest.mark.parametrize("title", ["人民币", "本外币账户", "人民币/美元账户"])
def test_a_title_that_names_the_yuan_too_contradicts_nothing(title):
    assert read([[title], [*HEAD, "币种"], *([*row, "CNY"] for row in ROWS)])[0] == YUAN


@pytest.mark.parametrize("extra", ["", "12.50"])
def test_a_column_named_by_a_currency_beside_the_currency_column_says_nothing(extra):
    """A register heads one of its many columns 美元 and writes each payment's currency in the column 币种."""
    assert read([[*HEAD, "币种", "美元"], *([*row, "人民币", extra] for row in ROWS)])[0] == YUAN


def test_a_column_of_sums_named_by_a_currency_says_nothing_of_the_payments():
    assert read([[*HEAD, "美元"], *([*row, "12.50"] for row in ROWS)])[0] == YUAN
