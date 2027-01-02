"""Headings the administrator's templates define, with what each may not be taken for (rulings of 2026-12-29)."""
import csv
import io

import pytest

from app import table_import

OWN = "6200990000000000001"
MOVES = [("贷", "50.00"), ("借", "20.00"), ("贷", "7.10"), ("借", "3.05"), ("贷", "11.00"), ("借", "9.90")]


def table(columns, stands=True):
    """Rows of six payments; a column is (heading, function of the row's place)."""
    held, lines = 1000.0, []
    for n, (way, amount) in enumerate(MOVES):
        held += float(amount) if way == "贷" else -float(amount)
        lines.append([str(value(n)) for _, value in columns] + ([f"{held:.2f}"] if stands else []))
    return [[name for name, _ in columns] + (["账户余额"] if stands else []), *lines]


DAY = ("交易日期", lambda n: f"2026-05-0{n + 1}")
CLOCK = ("交易时间", lambda n: f"09:1{n}:07")
SELF = ("账号", lambda n: OWN)
OTHER = ("对方账号", lambda n: f"62008800000000{n * 37 + 11:05d}")
WAY = ("借贷标志", lambda n: MOVES[n][0])
SUM = ("交易金额", lambda n: MOVES[n][1])


def read(lines, known=True):
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    for row in plan["rows"] if known else ():
        way, amount = MOVES[int(str(row["trade_time"])[8:10]) - 1]
        assert row["amount"] == table_import.Decimal(amount)
    return plan


def ways(plan, own=OWN):
    """How many rows count, each with its money moving the way the row says."""
    for row in plan["rows"]:
        assert (row["payer_account"] == own) == (MOVES[int(str(row["trade_time"])[8:10]) - 1][0] == "借")
    return len(plan["rows"])


def side(way):
    return lambda n: MOVES[n][1] if MOVES[n][0] == way else ""


@pytest.mark.parametrize("stands", [True, False])
@pytest.mark.parametrize("out, into", [("借款金额", "贷款金额"), ("借款金额", "收入金额")])
def test_a_loan_heading_beside_its_other_side_is_debit_or_credit(out, into, stands):
    assert ways(read(table([DAY, CLOCK, SELF, OTHER, (out, side("借")), (into, side("贷"))], stands))) == 6


@pytest.mark.parametrize("columns", [[("贷款金额", side("贷"))], [("借款金额", side("借"))], [("借款金额", side("借")), ("还款金额", side("贷"))]])
def test_a_loan_heading_without_its_other_side_counts_nothing(columns):
    assert not read(table([DAY, CLOCK, SELF, OTHER, *columns]))["rows"]


@pytest.mark.parametrize("stands", [True, False])
@pytest.mark.parametrize("heading", ["交易金额(折美元)", "交易金额（折人民币）", "交易金额(折合美元)"])
def test_a_converted_figure_is_never_the_amount(heading, stands):
    converted = heading, lambda n: f"{float(MOVES[n][1]) / 7:.2f}"
    assert ways(read(table([DAY, CLOCK, SELF, OTHER, WAY, SUM, converted], stands))) == 6
    assert ways(read(table([DAY, CLOCK, SELF, OTHER, WAY, converted, SUM], stands))) == 6


@pytest.mark.parametrize("out, into", [("往账", "来账"), ("借", "贷"), ("转出", "转入"), ("往", "来")])
def test_a_flag_of_going_and_coming_is_read_where_all_its_words_are_clear(out, into):
    flag = "往来标志", lambda n: out if MOVES[n][0] == "借" else into
    assert ways(read(table([DAY, CLOCK, SELF, OTHER, SUM, flag], False))) == 6


@pytest.mark.parametrize("words", [("现金", "转账"), ("1", "0"), ("往账", "转账")])
def test_a_flag_with_any_other_word_decides_nothing(words):
    flag = "往来标志", lambda n: words[MOVES[n][0] == "贷"]
    assert not read(table([DAY, CLOCK, SELF, OTHER, SUM, flag], False))["rows"]


@pytest.mark.parametrize("cell, code", [("USD", "USD"), ("840", "USD"), ("CNY", "CNY"), ("156", "CNY"), ("人民币", "CNY"), ("港币", "HKD")])
def test_a_currency_code_is_the_currency(cell, code):
    plan = read(table([DAY, CLOCK, SELF, OTHER, WAY, SUM, ("交易币种代码", lambda n: cell)]))
    assert ways(plan) == 6 and {row["currency"] for row in plan["rows"]} == {code}


def test_a_currency_code_nobody_knows_waits():
    assert "CNY" not in {row["currency"] for row in read(table([DAY, CLOCK, SELF, OTHER, WAY, SUM, ("交易币种代码", lambda n: "X7")]))["rows"]}


@pytest.mark.parametrize("heading", ["工作时间", "交易时间/APSTRTM"])
def test_a_clock_beside_a_day(heading):
    plan = read(table([DAY, (heading, CLOCK[1]), SELF, OTHER, WAY, SUM]))
    assert ways(plan) == 6 and str(plan["rows"][0]["trade_time"])[11:19] == "09:10:07"


def test_hours_of_work_are_no_clock():
    plan = read(table([DAY, ("工作时间", lambda n: "09:00-17:00"), SELF, OTHER, WAY, SUM]))
    assert ways(plan) == 6 and "09:00" not in str(plan["rows"][0]["trade_time"])


def balances(plan):
    return {row["balance"] for row in plan["rows"]}


def test_the_present_balance_is_read_where_it_moves():
    # The templates say what it is, not at which moment: 2027-01-02, only twenty closing steps make it the balance after.
    def lines(count, before=False, wrong=None):
        held, rows = 1000, [["交易日期", "交易时间", "账号", "对方账号", "借贷标志", "交易金额", "当前余额"]]
        for n in range(count):
            left = held - (10 + n) * (1 if n % 3 else -1)
            rows.append([f"2026-05-{n + 1:02d}", "09:10:07", OWN, OTHER[1](n), "借" if n % 3 else "贷", f"{10 + n}.00",
                         f"{held if before else left + (n == wrong)}.00"])
            held = left
        return rows
    plan = read(lines(21), False)
    assert len(plan["rows"]) == 21 and all((row["payer_account"] == OWN) == (row["amount"] % 3 != 1) for row in plan["rows"])
    assert None not in balances(plan) and len(balances(plan)) > 15
    newest_first = lines(21)
    assert balances(read([newest_first[0], *newest_first[:0:-1]], False)) == balances(plan)
    for rows in (lines(20), lines(25, before=True), lines(25, wrong=12), [*lines(25)[:1], *([*row[:-1], "1035.15"] for row in lines(25)[1:])]):
        kept = read(rows, False)
        assert len(kept["rows"]) == len(rows) - 1 and balances(kept) == {None}


@pytest.mark.parametrize("heading", ["对方付款人名称", "交易对手标准名称"])
def test_the_other_party_by_another_name(heading):
    plan = read(table([DAY, CLOCK, SELF, OTHER, (heading, lambda n: "虚构乙"), WAY, SUM]))
    assert ways(plan) == 6 and "虚构乙" in {plan["rows"][0]["payer_name"], plan["rows"][0]["payee_name"]}


NAMED = ["账户代号", "账卡号", "人民币账号(卡号)", "外汇账号（卡号）", "基本账号"]


@pytest.mark.parametrize("heading", NAMED)
def test_an_own_account_by_name(heading):
    assert ways(read(table([DAY, CLOCK, (heading, lambda n: OWN), OTHER, WAY, SUM], False))) == 6


@pytest.mark.parametrize("beside", ["子账号", "关联账号", "人民币账号(卡号)"])
def test_not_where_another_account_stands_beside_it(beside):
    assert not read(table([DAY, CLOCK, ("外汇账号(卡号)", lambda n: OWN), (beside, lambda n: "6200990000000000055"), OTHER, WAY, SUM], False))["rows"]


UNSAID = ["相关帐号", "关联账号", "对应卡号", "线索号码", "款项账号", "交易产品号", "内部结算账号", "子账户账号", "分账号"]


@pytest.mark.parametrize("heading", UNSAID)
def test_a_number_of_unsaid_owner_is_own_only_where_the_balance_runs_on(heading):
    assert ways(read(table([DAY, CLOCK, (heading, lambda n: OWN), OTHER, WAY, SUM]))) == 6
    assert not read(table([DAY, CLOCK, (heading, lambda n: OWN), OTHER, WAY, SUM], False))["rows"]
    changing = heading, lambda n: f"62009900000000{n * 41 + 7:05d}"
    assert not read(table([DAY, CLOCK, changing, OTHER, WAY, SUM]))["rows"]


@pytest.mark.parametrize("heading", ["交易账/卡号", "交易账号", "本方账号", "账号"])
@pytest.mark.parametrize("other", [(), (OTHER,)])
def test_numbers_that_change_under_one_running_balance_are_not_the_own_account(heading, other):
    changing = heading, lambda n: f"62009900000000{n * 41 + 7:05d}"
    assert not read(table([DAY, CLOCK, changing, *other, WAY, SUM]))["rows"]


def test_two_accounts_with_a_balance_each_are_both_own():
    held, lines = {0: 1000.0, 1: 70.0}, [["交易日期", "交易时间", "交易账/卡号", "对方账号", "借贷标志", "交易金额", "账户余额"]]
    for n, (way, amount) in enumerate(MOVES):
        held[n % 2] += float(amount) if way == "贷" else -float(amount)
        lines.append([DAY[1](n), CLOCK[1](n), f"620099000000000000{n % 2 + 1}", OTHER[1](n), way, amount, f"{held[n % 2]:.2f}"])
    assert len(read(lines)["rows"]) == 6


def test_a_name_under_the_heading_account_is_the_holders():
    plan = read(table([DAY, CLOCK, SELF, ("账户", lambda n: "虚构甲"), OTHER, WAY, SUM]))
    assert ways(plan) == 6 and "虚构甲" in {plan["rows"][0]["payer_name"], plan["rows"][0]["payee_name"]}


def test_an_account_and_its_card_that_come_back_on_one_balance_are_the_own_account():
    """Those who are paid change from row to row; an account and its card take turns."""
    import csv
    left, out = 5000, io.StringIO()
    rows = []
    for at in range(10):
        left += 100 + at if at % 3 else -(40 + at)
        rows.append([("6200990000000000001", "6228000000000000777")[at % 2], f"2026-05-{at + 1:02d} 08:01:02", str(100 + at if at % 3 else 40 + at),
                     "收" if at % 3 else "付", f"60009900000000005{at:02d}", str(left)])
    csv.writer(out).writerows([["账号", "交易时间", "交易金额", "收付标志", "对方账号", "账户余额"], *rows])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == 10
