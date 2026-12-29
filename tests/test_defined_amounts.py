"""Amount and direction headings the administrator's templates and booking ledgers use, read where nothing else of the table speaks of a sum (v27)."""

import io

import pytest

from app import table_import


def counts(heading, others="", cells="", flags="借贷借贷"):
    raw = f"账号,交易日期,{heading},借贷标志,对方账号{others}\n" + "".join(
        f"6200990000000000001,2024-01-0{n},{n}0.50,{flag},6000990000000000011{cells}\n" for n, flag in enumerate(flags, 1))
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    return plan["stats"]["reason_counts"].get("transaction_valid", 0), plan["mapping"].get("amount")


@pytest.mark.parametrize("heading", ("打印交易金额", "记账金额", "入账金额", "记账金额(元)"))
def test_a_defined_amount_heading_alone_is_the_amount(heading):
    assert counts(heading) == (4, heading)
    assert counts(heading, ",手续费,摘要", ",1.00,转账")[0] == 4


def test_the_original_amount_needs_its_currency():
    assert counts("原币交易金额")[0] == 0
    assert counts("原币交易金额", ",币种", ",USD") == (4, "原币交易金额")


@pytest.mark.parametrize("heading", ("打印交易金额", "记账金额", "入账金额"))
@pytest.mark.parametrize("other", ("应付金额", "原币金额", "折算金额", "人民币", "出账金额", "本金"))
def test_beside_another_sum_it_is_not_chosen(heading, other):
    assert counts(heading, f",{other}", ",7.00")[0] == 0


@pytest.mark.parametrize("heading", ("贷款金额", "合同金额", "对手金额", "冻结金额", "业务金额"))
def test_no_other_amount_heading_is_taken(heading):
    assert counts(heading)[0] == 0


def test_the_amount_of_the_payment_keeps_its_place():
    assert counts("交易金额", ",记账金额", ",7.00") == (4, "交易金额")


def sides(heading, flags, others="", cells=""):
    raw = f"账号,交易日期,交易金额,{heading},对方账号{others}\n" + "".join(
        f"6200990000000000001,2024-01-0{n},{n}0.50,{flag},6000990000000000011{cells}\n" for n, flag in enumerate(flags, 1))
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    return [("in" if row["payee_account"] == "6200990000000000001" else "out") for row in plan["rows"]]


@pytest.mark.parametrize("heading", ("往来标志", "收款付款标志", "收付款标志"))
@pytest.mark.parametrize("came, went", (("收款", "付款"), ("来账", "往账"), ("收", "付"), ("贷", "借")))
def test_a_defined_direction_heading_is_read(heading, came, went):
    assert sides(heading, [came, went, came]) == ["in", "out", "in"]


def test_codes_and_other_words_under_it_wait():
    assert sides("往来标志", ["1", "2", "1"]) == []
    assert sides("往来标志", ["同业", "客户", "客户"]) == []
    assert sides("现转标志", ["收", "付", "收"]) == []


def test_the_direction_column_keeps_its_place():
    assert sides("借贷标志", ["贷", "借", "贷"], ",往来标志", ",往账") == ["in", "out", "in"]


def times(heading, cells, others=("记账日期", "2024-01-15")):
    raw = f"账号,{heading},交易金额,借贷标志,对方账号,{others[0]}\n" + "".join(
        f"6200990000000000001,{cell},{n}0.50,借,6000990000000000011,{others[1]}\n" for n, cell in enumerate(cells, 1))
    plan = table_import.parse(io.BytesIO(raw.encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    return [str(row["trade_time"]) for row in plan["rows"]]


@pytest.mark.parametrize("heading", ("交易时间戳", "本次交易时间", "交易时间/APSTRTM"))
def test_the_time_of_the_payment_goes_before_its_posting_day(heading):
    assert times(heading, ["2024-01-14 09:30:05", "", "2024-01-13"]) == ["2024-01-14 09:30:05", "2024-01-13 00:00:00"]  # A blank time waits (P1).


def test_a_second_time_of_the_payment_and_a_vague_day_choose_nothing_new():
    assert times("转出日期", ["2024-01-14"]) == ["2024-01-15 00:00:00"]
    assert times("交易时间戳", ["2024-01-14 09:30:05"], ("交易时间", "2024-01-13 08:00:00")) == ["2024-01-13 08:00:00"]


LEDGER = "账号,交易时间,交易金额,借贷标志,对方账号,备注\n6200990000000000001,2024-01-01 01:30:05,10.50,借,6000990000000000011,\n"


def held(line, ledger=LEDGER):
    counts = table_import.parse(io.BytesIO((ledger + line + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)["stats"]["reason_counts"]
    return sum(n for reason, n in counts.items() if reason not in ("transaction_valid", "footer_note"))


@pytest.mark.parametrize("line", ("-,-,-,-,-,-", "------,------,------,------,------,------", "=====,=====,=====,=====,=====,=====", "无,无,无,无,无,无",
                                  "/,/,/,/,/,/", "没有查询到数据,,,,,", "查询无结果,,,,,", "6200990000000000001,,,,,无交易记录", "No data found,,,,,"))
def test_a_line_that_says_nothing_is_no_payment(line):
    assert held(line) == held(line, LEDGER.split("\n")[0] + "\n") == 0


@pytest.mark.parametrize("line", ("6200990000000000001,-,-,-,-,-", "***,***,***,***,***,***", "-,-,10.50,-,-,-", "-,2024-01-02,-,-,-,-",
                                  "-,-,-,借,-,-", "6200990000000000001,2024-01-02,,,,无交易记录", "-,-,-,-,-,转账"))
def test_a_line_that_says_anything_still_waits(line):
    assert held(line) == 1
