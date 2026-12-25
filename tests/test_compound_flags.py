"""A flag that writes several things in one cell (借-人民币, C-贷-CNY, 贷-冲正) says each of them (2026-12-24): the
direction, the currency and the reversal it writes out. A part of no known meaning leaves the way to the balances, and
the row still counts where they prove it."""

import io

import openpyxl
import pytest

from app import table_amount_sign, table_import
from test_amount_direction_rules import A, B, _csv, _import, _money_flows, _stats, _totals

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "摘要"]


def _row(day, amount, flag, balance="", currency="", text="转账"):
    return [f"2030-06-{day:02d} 09:00:00", A, B, amount, flag, balance, currency, text]


def _read(rows, headers=HEADERS):
    """[(way or None, currency, reason)] of every row."""
    drop = [HEADERS.index(name) for name in HEADERS if name not in headers]
    rows = [[cell for n, cell in enumerate(row) if n not in drop] for row in rows]
    plan = table_import.parse(_csv(headers, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: ("in" if row["payee_account"] == A else "out", row["currency"]) for row in plan["rows"]}
    read = {record["source_row"] - 1: (*flows.get(record["record_no"], (None, None)), record["reason_code"])
            for record in plan["records"]}
    return [read[n] for n in range(1, len(rows) + 1)]


@pytest.mark.parametrize("paid,received", [
    ("借-人民币", "贷-人民币"), ("D-借-CNY", "C-贷-CNY"), ("借:转账", "贷:现金"), ("人民币／支出", "人民币／收入"),
    ("0-借-正常", "1-贷-正常"), ("借方（人民币）", "贷方（人民币）"), ("D-CNY", "C-CNY")])
def test_a_flag_of_known_parts_states_its_direction_without_a_balance(paid, received):
    assert [read[:2] for read in _read([_row(1, "10.00", received), _row(2, "4.00", paid)])] == [("in", "CNY"), ("out", "CNY")]


@pytest.mark.parametrize("flag", ["借-待定", "借-未冲正", "借-冲正失败", "借-贷-人民币", "C-借-CNY", "贷-撤销委托", "1-转账", "A/C",
                                  "借-冲正:N", "借-冲正0", "N-冲正-借", "借-撤销-N", "借-正常-冲正", "借-已冲正:N"])
def test_a_flag_with_a_part_of_no_known_meaning_goes_by_the_balances(flag):
    assert table_amount_sign.flag_word(flag.lower(), beside=True) is None
    rows = [_row(1, "10.00", "贷", "10.00"), _row(2, "4.00", flag, "6.00"), _row(3, "2.00", "贷", "8.00")]
    assert [way for way, _, _ in _read(rows)] == ["in", "out", "in"]
    # Without a balance it is asked about, and never guessed.
    assert _read([[*row[:5], "", *row[6:]] for row in rows])[1] == (None, None, "invalid_direction")


@pytest.mark.parametrize("headers", [HEADERS, [name for name in HEADERS if name != "交易币种"]])
def test_the_currency_a_flag_writes_is_the_rows(headers):
    assert [read[:2] for read in _read([_row(1, "10.00", "贷-美元"), _row(2, "4.00", "借-HKD")], headers)] == [
        ("in", "USD"), ("out", "HKD")]
    # Also where the way is told by the balances.
    rows = [_row(1, "10.00", "贷-美元", "10.00"), _row(2, "4.00", "待定-美元", "6.00"), _row(3, "2.00", "贷-美元", "8.00")]
    assert _read(rows, headers)[1][:2] == ("out", "USD")


def test_a_flag_against_the_currency_column_is_not_counted():
    assert _read([_row(1, "10.00", "贷-美元", currency="CNY"), _row(2, "4.00", "借-人民币", currency="CNY")]) == [
        (None, None, "invalid_currency"), ("out", "CNY", "transaction_valid")]


@pytest.mark.parametrize("balances", [("90.00", "60.00", "90.00"), ("", "", "")])
@pytest.mark.parametrize("back", ["借-冲正", "贷-冲正", "贷(冲销)", "冲正-贷"])
def test_a_reversal_a_flag_writes_takes_back_its_payment(balances, back):
    rows = [_row(1, "10.00", "借", balances[0]), _row(2, "30.00", "借", balances[1]), _row(3, "30.00", back, balances[2])]
    assert [read[::2] for read in _read(rows)] == [("out", "transaction_valid"), (None, "reversal_pair"), (None, "reversal_pair")]


def test_two_payments_whose_flags_say_that_neither_is_a_reversal_are_two():
    rows = [_row(1, "10.00", "借", "90.00"), _row(2, "30.00", "借-冲正:N", "60.00"), _row(3, "30.00", "贷-冲正:N", "90.00")]
    assert [way for way, _, _ in _read(rows)] == ["out", "out", "in"]
    assert [read[::2] for read in _read([[*row[:5], "", *row[6:]] for row in rows])][1:] == [(None, "invalid_direction")] * 2


@pytest.mark.parametrize("name", ["账户币种", "记账币种", "货币名称"])
def test_a_currency_like_column_must_write_what_the_flag_does(name):
    def read(flag, cell):
        plan = table_import.parse(_csv([*HEADERS[:6], name], [_row(1, "10.00", flag)[:6] + [cell]]), suffix=".csv",
                                  _amount_sign=True, _structure_reading=True)
        return [row["currency"] for row in plan["rows"]] or [plan["records"][0]["reason_code"]]
    assert read("借-USD", "USD") == read("借-USD", "") == ["USD"] and read("借-CNY", "人民币") == ["CNY"]
    assert read("借-CNY", "USD") == read("借-USD", "HKD") == read("借-USD", "CNY") == ["invalid_currency"]


def _parse(rows):
    return table_import.parse(_csv(NO_CURRENCY, [[*row[:6], row[7]] for row in rows]), suffix=".csv", _amount_sign=True, _structure_reading=True)


OPEN = table_import._FLAG_WITHOUT_CURRENCY  # It counts, its currency open: no yuan (ruling of 2026-12-24).
NO_CURRENCY = [name for name in HEADERS if name != "交易币种"]


@pytest.mark.parametrize("flag,open_as", [("借-韩元", "韩元"), ("借-US$", "US$"), ("借-外汇", "外汇"), ("借-美元-人民币", None), ("借-USD/CNY", None)])
@pytest.mark.parametrize("balance", ["6.00", ""])
def test_a_flag_whose_currency_is_not_read_never_counts_as_yuan(flag, open_as, balance):
    """Unread, it counts with its currency open as written; two currencies that contradict each other wait."""
    plan = _parse([_row(1, "10.00", "贷-美元", balance and "10.00"), _row(2, "4.00", flag, balance)])
    assert [row["currency"] for row in plan["rows"]] == ["USD", *([open_as] if open_as else [])]


@pytest.mark.parametrize("flag,currency,counted", [
    ("借-韩元", "CNY", []), ("借-韩元", "USD", []), ("借-外汇", "人民币", []), ("借-外汇", "USD", ["USD"]), ("借-韩元", "01", ["01"]),
    ("借-美元", "01", ["USD"]), ("借-美元", "人民币", []), ("借-韩元", "KRW", ["KRW"]), ("借-日币", "JPY", ["JPY"]), ("借-加币", "CAD", ["CAD"]),
    ("借-港纸", "HKD", ["HKD"]), ("840借", "USD", ["USD"]), ("借-日币现汇", "日元", ["JPY"]), ("借-日币", "USD", []),
    ("借-坚戈", "USD", ["USD"])])  # No other name is known for 坚戈: the column's currency stands (ruling of 2026-12-25).
def test_an_unread_flag_currency_beside_the_currency_column(flag, currency, counted):
    plan = table_import.parse(_csv(HEADERS, [_row(1, "10.00", flag, currency=currency)]), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == counted
    if not counted:
        assert plan["records"][0]["reason_code"] == "invalid_currency" and table_amount_sign.QUESTION in plan["records"][0]["details"]


@pytest.mark.parametrize("column,flag", [("USD", "借-韩元"), ("CNY", "借-韩元"), ("CNY", "借-美元"), ("USD", "借-HKD")])
def test_a_flag_and_a_currency_column_against_each_other_wait(column, flag):
    plan = table_import.parse(_csv(HEADERS, [_row(1, "10.00", "贷"), _row(2, "4.00", flag, currency=column)]), suffix=".csv",
                              _amount_sign=True, _structure_reading=True)
    assert plan["records"][-1]["reason_code"] == "invalid_currency"


def test_money_headed_as_yuan_against_a_foreign_flag_waits():
    names = [name.replace("交易金额", "交易金额(人民币)") for name in NO_CURRENCY]
    rows = [[*row[:6], row[7]] for row in (_row(1, "10.00", "贷"), _row(2, "4.00", "借-韩元"), _row(3, "5.00", "借-美元"))]
    plan = table_import.parse(_csv(names, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == ["CNY"] and {record["disposition"] for record in plan["records"][-2:]} == {"unresolved"}


@pytest.mark.parametrize("flag", ["借USD", "借美元", "USD借", "借-美元户", "借·美元"])
def test_a_currency_written_against_the_word_is_read_too(flag):
    plan = _parse([_row(1, "10.00", "贷-美元", "10.00"), _row(2, "4.00", flag, "6.00"), _row(3, "1.00", "贷-美元", "7.00")])
    assert [row["currency"] for row in plan["rows"]] == ["USD"] * 3


def test_a_row_without_a_currency_among_foreign_flags_is_asked_about():
    plan = _parse([_row(1, "30.00", "借-美元"), _row(2, "30.00", "贷-冲正"), _row(3, "5.00", "贷")])
    assert [row["currency"] for row in plan["rows"]] == ["USD", OPEN, OPEN]
    reversal, plain = plan["records"][-2:]
    assert table_amount_sign.SUSPECT_FIELD in reversal["details"]  # Its payment may be the one in dollars: a dot.
    assert any('"currency"' in record["details"].get(table_amount_sign.QUESTION, "") for record in (reversal, plain))
    # Among flags that write yuan, or none, it is yuan.
    plan = _parse([_row(1, "30.00", "借-人民币"), _row(3, "5.00", "贷")])
    assert [row["currency"] for row in plan["rows"]] == ["CNY", "CNY"]


def _two_tables(first, below, flags=("借-美元", "贷-美元")):
    """Rows of 10.00 and 5.00 under NO_CURRENCY, a blank row, then another header and rows of 3.00 and 4.00."""
    import csv
    import io
    text = io.StringIO()
    write = csv.writer(text).writerows
    write([NO_CURRENCY, *([*_row(day, amount, flag)[:6], "转账"] for day, amount, flag in zip((1, 2), ("10.00", "5.00"), first)), []])
    write([below, *([{"收付标志": flag, "交易金额": amount, "交易时间": f"2030-06-0{day} 09:00:00", "本方账号": A, "对方账号": B,
                      "币种": "USD"}.get(name, "1月1日元旦购汇USD款") for name in below]
                    for day, amount, flag in zip((3, 4), ("3.00", "4.00"), flags))])
    plan = table_import.parse(text.getvalue().encode(), suffix=".csv", _amount_sign=True, _structure_reading=True)
    return [(str(row["amount"]), row["currency"]) for row in plan["rows"]]


def test_each_table_of_a_sheet_reads_its_own_flags():
    moved = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "摘要"]
    yuan = [("10.00", "CNY"), ("5.00", "CNY")]
    assert _two_tables(("借", "贷"), moved) == [*yuan, ("3.00", "USD"), ("4.00", "USD")]
    assert _two_tables(("借-美元", "贷-美元"), moved, ("借", "贷")) == [("10.00", "USD"), ("5.00", "USD"), ("3.00", "CNY"), ("4.00", "CNY")]
    # The summary, or the currency column, of the later table stands where the first has its flag.
    for name in ("摘要", "币种"):
        below = ["交易时间", "本方账号", "对方账号", "交易金额", name, "收付标志"]
        assert _two_tables(("借", "贷"), below, ("借", "贷"))[:2] == yuan


def test_the_same_header_printed_again_is_the_same_table():
    assert _two_tables(("借-美元", "贷-美元"), NO_CURRENCY, ("借", "贷")) == [
        ("10.00", "USD"), ("5.00", "USD"), ("3.00", OPEN), ("4.00", OPEN)]
    assert _two_tables(("借", "贷"), NO_CURRENCY) == [("10.00", OPEN), ("5.00", OPEN), ("3.00", "USD"), ("4.00", "USD")]


@pytest.mark.parametrize("line", [["本页小计", "收入", "5.00", "支出", "10.00", "余额", "0.00"], ["账号", A, "户名", "测试甲", "币种", "", ""],
                                  ["户名", "账号", "开户行", "币种", "", "", ""]])
def test_a_line_that_is_no_header_ends_no_table(line):
    """10.00 and 5.00 write no currency; 3.00, below a line of heading words, is in dollars."""
    rows = [[*_row(1, "10.00", "借")[:6], ""], [*_row(1, "5.00", "贷")[:6], ""], line, [*_row(2, "3.00", "借-美元")[:6], ""],
            [*_row(2, "2.00", "借")[:6], ""]]
    plan = table_import.parse(_csv(NO_CURRENCY, rows), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == [
        ("10.00", OPEN), ("5.00", OPEN), ("3.00", "USD"), ("2.00", OPEN)]


@pytest.mark.parametrize("flag", ["冲正-美元", "待定-美元", "转账-USD", "美元", "USD-1", "冲正-韩元", "韩元", "退票-US$", "日币", "借-加币", "借-瑞郎", "冲正-韩圜", "借-NTD"])
def test_a_flag_of_a_currency_alone_makes_the_table_foreign_too(flag):
    plan = _parse([_row(1, "10.00", "借"), _row(2, "7.00", flag), _row(3, "3.00", "贷")])
    assert "CNY" not in [row["currency"] for row in plan["rows"]]


def test_a_header_printed_again_with_other_spaces_is_the_same():
    again = [name.replace("本方", "本方 ") for name in NO_CURRENCY]
    plan = table_import.parse(_csv(NO_CURRENCY, [[*_row(1, "10.00", "借")[:6], ""], again, [*_row(2, "3.00", "借-美元")[:6], ""]]),
                              suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == [OPEN, "USD"]


@pytest.mark.parametrize("first,second,currencies", [
    ("借", "借-美元", [OPEN, "USD", OPEN]), ("借-美元", "贷", ["USD", OPEN, OPEN]), ("借", "贷", ["CNY"] * 3)])
@pytest.mark.parametrize("head", [["交易时间,本方,,对方,,交易金额,收付标志,余额", ",账号,户名,账号,户名,,,"],
                                  ["交易时间,本方账号,户名,对方账号,对方户名,交易金额,收付标志,余额"]])
@pytest.mark.parametrize("tail", ["", ","])
def test_pages_that_print_their_header_again_are_one_table(first, second, currencies, head, tail):
    def row(day, amount, flag):
        return f"2030-06-{day:02d} 09:00:00,{A},甲,{B},乙,{amount},{flag},"
    lines = [*(line + tail for line in head), row(1, "10.00", first) + tail, *(line + ("" if len(head) == 1 else tail) for line in head),
             row(2, "13.00", second) + ("" if len(head) == 1 else tail), row(3, "12.00", "贷") + ("" if len(head) == 1 else tail)]
    plan = table_import.parse("\n".join(lines).encode(), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == list(zip(("10.00", "13.00", "12.00"), currencies))


@pytest.mark.parametrize("flag", ["借-美元", "借-韩元"])
@pytest.mark.parametrize("pages", [(2, 1), (1, 2), (1, 1), (2, 2)])
def test_a_page_may_print_the_lower_row_of_a_header_alone(flag, pages):
    head = [",本方信息,,对方信息,,,,", "交易时间,账号,户名,账号,户名,交易金额,收付标志,余额"]
    row = lambda day, amount, flag: f"2030-06-{day:02d} 09:00:00,{A},甲,{B},乙,{amount},{flag},"
    lines = [*head[-pages[0]:], row(1, "10.00", flag), *head[-pages[1]:], row(2, "13.00", "贷"), row(3, "12.00", "贷")]
    plan = table_import.parse("\n".join(lines).encode(), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert "CNY" not in {row["currency"] for row in plan["rows"]}


@pytest.mark.parametrize("word", ["日币", "加币", "葡币", "瑞郎", "韩圜", "CNH", "NTD", "日币现汇", "外汇户", "其他币种", "离岸人民币", "非人民币", "非 人民币", "非美元", "美钞"])
@pytest.mark.parametrize("beside", ["借-", "借", ""])
def test_a_common_name_of_a_foreign_currency_is_never_yuan(word, beside):
    rows = [_row(1, "10.00", "贷", "10.00"), _row(2, "4.00", beside + word, "6.00"), _row(3, "2.00", "贷", "8.00")]
    counted = {str(row["amount"]): row["currency"] for row in _parse(rows)["rows"]}
    # A currency alone is no direction, and 离岸 beside 人民币 is two currencies: that row waits.
    assert list(counted) == (["10.00", "4.00", "2.00"] if beside and word != "离岸人民币" else ["10.00", "2.00"])
    assert "CNY" not in counted.values()


@pytest.mark.parametrize("flag", ["日币支出", "日币借", "港纸支出", "外汇支出", "借方840", "840借", "D840"])
def test_a_direction_written_against_a_foreign_currency_hides_it_not(flag):
    rows = _parse([_row(1, "10.00", "贷", "10.00"), _row(2, "4.00", flag, "6.00"), _row(3, "2.00", "贷", "8.00")])["rows"]
    assert len(rows) == 3 and rows[0]["currency"] == rows[2]["currency"] == OPEN and rows[1]["currency"] in flag


@pytest.mark.parametrize("flag", ["贷-非冲正", "非冲正-贷", "非冲正交易", "贷-非撤销"])
@pytest.mark.parametrize("balances", [("70.00", "100.00", "105.00"), ("", "", "")])
@pytest.mark.parametrize("currency", ["", "人民币"])
def test_no_reversal_is_neither_a_reversal_nor_a_currency(flag, balances, currency):
    stated = table_amount_sign.compound_flag(flag)
    assert stated is None or stated["mark"] is None and not stated["currencies"]
    rows = [_row(day, amount, way, balance, currency) for day, amount, way, balance in zip(
        (1, 2, 3), ("30.00", "30.00", "5.00"), ("借-正常", flag, "贷-正常"), balances)]
    plan = table_import.parse(_csv(HEADERS, rows), suffix=".csv", _amount_sign=True, _structure_reading=True) if currency else _parse(rows)
    counted = [(str(row["amount"]), row["currency"]) for row in plan["rows"]]
    assert ("5.00", "CNY") in counted and (not balances[0] or ("30.00", "CNY") in counted[1:])
    assert not any(record["details"].get("reversal_role") for record in plan["records"])


def test_a_currency_number_beside_a_direction_is_a_currency():
    assert [row["currency"] for row in _parse([_row(1, "10.00", "贷", "10.00"), _row(2, "4.00", "借-840", "6.00")])["rows"]] == [OPEN, "840"]
    assert table_amount_sign.compound_flag("840") is None
    assert table_amount_sign.compound_flag("借-156")["currencies"] == ()


@pytest.mark.parametrize("second", ["交易时间,付款方,付款方,收款方,收款方,交易金额,收付标志,余额",
                                    "交易时间,对方,对方,本方,本方,交易金额,收付标志,余额"])
@pytest.mark.parametrize("between", [[], [f"账号：{A},,,,,,,"]])
def test_a_table_under_other_groups_reads_its_own_flags(second, between):
    lower = "交易时间,账号,户名,账号,户名,交易金额,收付标志,余额"
    row = lambda day, amount, flag: f"2030-06-{day:02d} 09:00:00,{A},甲,{B},乙,{amount},{flag},"
    lines = ["交易时间,本方,本方,对方,对方,交易金额,收付标志,余额", lower, row(1, "11.00", "贷"), row(2, "12.00", "贷"), *between,
             second, lower, row(3, "13.00", "借-美元"), row(4, "14.00", "贷")]
    plan = table_import.parse("\n".join(lines).encode(), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert "14.00" not in {str(row["amount"]) for row in plan["rows"] if row["currency"] == "CNY"}


@pytest.mark.parametrize("second", ["付款方", "本方信息", "本方"])
def test_a_table_under_merged_headings_reads_its_own_flags(second):
    book = openpyxl.Workbook()
    sheet = book.active
    row = lambda day, amount, flag: [f"2030-06-{day:02d} 09:00:00", A, "甲", B, "乙", amount, flag, None]
    for party, rows in (("本方", [row(1, "11.00", "贷"), row(2, "12.00", "贷")]),
                        (second, [row(3, "13.00", "借-美元"), row(4, "14.00", "贷")])):
        at = sheet.max_row + (sheet.max_row > 1)
        other = {"付款方": "收款方", "本方信息": "对方信息", "本方": "对方"}[party]
        for cells in (["交易时间", party, None, other, None, "交易金额", "收付标志", "余额"],
                      [None, "账号", "户名", "账号", "户名", None, None, None], *rows):
            sheet.append(cells)
        for span in ("A{0}:A{1}", "F{0}:F{1}", "G{0}:G{1}", "H{0}:H{1}", "B{0}:C{0}", "D{0}:E{0}"):
            sheet.merge_cells(span.format(at, at + 1))
    raw = io.BytesIO()
    book.save(raw)
    plan = table_import.parse(raw.getvalue(), suffix=".xlsx", _amount_sign=True, _structure_reading=True)
    assert "14.00" not in {str(row["amount"]) for row in plan["rows"] if row["currency"] == "CNY"}


@pytest.mark.parametrize("word", ["元", "本币", "人民币", "人民币元", "数币", "本位货币"])
@pytest.mark.parametrize("beside", ["借-", "借", "借方", "支出"])
def test_a_flag_of_the_own_currency_is_not_foreign(word, beside):
    rows = [_row(1, "10.00", "贷", "10.00"), _row(2, "4.00", beside + word, "6.00"), _row(3, "2.00", "贷", "8.00")]
    assert [(str(row["amount"]), row["currency"]) for row in _parse(rows)["rows"]] == [
        ("10.00", "CNY"), ("4.00", "CNY"), ("2.00", "CNY")]


def test_words_beside_an_unread_currency_leave_the_way_open():
    assert table_amount_sign.compound_flag("借-韩元")["direction"] == table_amount_sign.compound_flag("借-us$")["direction"] == "out"
    assert not any(table_amount_sign.compound_flag(flag)["direction"] for flag in ("借-韩元失败", "借-韩元未付", "借-韩元退票"))


def test_an_unread_foreign_currency_is_the_only_question():
    record = _parse([_row(1, "10.00", "借-韩元")])["records"][-1]
    assert record["disposition"] == "accepted" and table_amount_sign.QUESTION in record["details"]


def test_a_currency_column_that_agrees_with_the_flag_needs_no_other():
    names = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "账户币种"]
    plan = table_import.parse(_csv(names, [[*_row(1, "10.00", "借-美元")[:5], "USD", "CNY"]]), suffix=".csv",
                              _amount_sign=True, _structure_reading=True)
    assert [row["currency"] for row in plan["rows"]] == ["USD"]


def test_a_row_of_unknown_currency_turns_no_row_beside_it():
    rows = [_row(1, "10.00", "贷-USD", "110.00"), _row(2, "10.00", "贷", "120.00"), _row(3, "5.00", "待定-USD", "115.00")]
    assert [row["payee_account"] == A for row in _parse(rows)["rows"]][1:] in ([True], [True, False])


def test_a_row_not_read_keeps_the_currency_its_flag_writes():
    record = _parse([_row(1, "10.00", "待定-美元")])["records"][-1]
    assert record["details"][table_amount_sign.CURRENCY_FIELD] == "USD"
    rows = [_row(1, "10.00", "贷-美元", "110.00"), _row(2, "5.00", "借-美元", "105.00"), _row(3, "9.995", "借-美元", "100.00"),
            _row(4, "1.00", "贷-美元", "101.00")]
    rows[1][0] = "不详"
    assert _parse(rows)["records"][-2]["reason_code"] == "amount_precision"


def test_a_payment_a_flag_calls_taken_back_does_not_count_where_nothing_moved():
    rows = [_row(1, "10.00", "借-正常", "90.00"), _row(2, "30.00", "借-已冲正", "90.00"), _row(3, "5.00", "借-正常", "85.00")]
    assert [way for way, _, _ in _read(rows)] == ["out", None, "out"]


def test_a_summary_that_reads_like_a_flag_says_nothing():
    assert _read([_row(1, "10.00", "贷", text="借-美元"), _row(2, "4.00", "借", text="贷-港币")]) == [
        ("in", "CNY", "transaction_valid"), ("out", "CNY", "transaction_valid")]


def test_what_a_flag_writes_is_booked(client, make_case):
    cid = make_case("复合收付标志")
    _, job = _import(client, cid, "flags.csv", _csv(HEADERS, [
        _row(1, "10.00", "贷-美元"), _row(2, "4.00", "借-人民币"), _row(3, "30.00", "D-借-CNY"), _row(4, "30.00", "C-贷-冲正-CNY")]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, cid) == [(A, B, "4.00"), (B, A, "10.00")]
    assert _totals(_stats(client, cid)) == {"CNY": "4.00", "USD": "10.00"}
