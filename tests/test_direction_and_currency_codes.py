"""A flag with a code beside its word, and a currency column of the domestic code alone. Synthetic rows."""
import csv
import io

import pytest

from app import table_import
from app.table_amount_sign import flag_word

HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "余额", "摘要"]


@pytest.mark.parametrize("out, into", [("0-借", "1-贷"), ("D-支出", "C-收入"), ("借/付", "贷/收"), ("D付方", "C收方"), ("D:借", "C:贷"),
                                       ("D - 借", "C - 贷"), ("取款", "存款"), ("１－借", "２－贷"), ("DEBIT-支出", "CREDIT-收入")])
def test_a_flag_is_read_by_the_word_beside_its_code(out, into):
    assert flag_word(table_import._enum(into)) == "in"
    booked = _read([_row(i, out if i % 2 else into) for i in range(6)])
    assert [row["payer_account"] == "SYN-A1" for row in booked] == [bool(i % 2) for i in range(6)]


@pytest.mark.parametrize("flag", ["D-贷", "C-借", "借/贷", "C-支出", "0-转账", "借贷", "收付", "C0", "-贷款", "1-借-贷", "借:往来款项", "0-"])
def test_a_flag_whose_parts_disagree_or_say_nothing_is_not_guessed(flag):
    assert flag_word(table_import._enum(flag)) is None
    assert _read([_row(0, flag), _row(1, "借")])[0]["payer_account"] == "SYN-A1"
    assert len(_read([_row(0, flag), _row(1, "借")])) == 1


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


def test_a_remark_or_a_counterparty_states_no_block():
    rows = _page(1)
    rows[0][-1] = "账号：" + OWN + " 美元"
    assert _totals(_line("账号：" + OWN), BLOCK_HEAD, *rows, *_page(3), _line("美元"), _line("本页合计", "", "", "16.00"), *_page(5)) == {
        "CNY": "24.00"}


def test_the_earlier_reading_keeps_its_blank_cells():
    assert _totals(_line("账号：" + OWN, "美元"), BLOCK_HEAD, *_page(1), _unit_statement=3) == {"CNY": "8.00"}
