"""Written flags the balances of their own ledger contradict, and negatives beside a flag.

Every ledger is synthetic and its money is worked by hand: a book is a list of
true movements, and the export writes their flags right, or the wrong way round.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from test_amount_direction_rules import _question
from test_cross_source_support import cold_reopen
from test_review_direction_fixes import _zip
from test_signed_amount_direction import A, B, C, _csv, _import, _money_flows, _records, _xlsx

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "摘要"]
FLAG = {"in": "进", "out": "出"}
OTHER = {"in": "out", "out": "in"}
SAVINGS = [("in", "300.00", "代发工资"), ("out", "20.00", "消费"), ("out", "50.00", "取现"), ("in", "7.00", "转账"),
           ("out", "3.00", "手续费"), ("in", "1.25", "结息"), ("out", "41.00", "转账"),
           # Interest month by month at a deposit's rate is what proves money held.
           ("in", "0.30", "结息"), ("in", "0.31", "结息"), ("in", "0.32", "结息")]


def _book(own, movements, *, start="1000.00", wrong=False, owed=False, day=1, balances=True):
    """The rows of one ledger. owed: the balance is a debt, which a payment out raises."""
    balance, rows = Decimal(start), []
    for number, (direction, amount, text) in enumerate(movements):
        up = (direction == "in") != owed
        balance += Decimal(amount) if up else -Decimal(amount)
        stamp = datetime(2030, 2, day, 9) + timedelta(days=30 * number, hours=number)
        rows.append([f"{stamp:%Y-%m-%d %H:%M:%S}", own, B, amount, FLAG[OTHER[direction] if wrong else direction],
                     f"{balance:.2f}" if balances else "", "CNY", text])
    return rows


def _flows(own, movements):
    return sorted((own, B, amount) if direction == "out" else (B, own, amount) for direction, amount, _ in movements)


def _read(client, make_case, rows, name="flags.csv", body=None):
    case_id = make_case(f"SYN flags {name}")
    view, job = _import(client, case_id, name, body or _csv(HEADERS, rows))
    assert job["stage"] == "done"
    return case_id, _records(client, case_id, view)


def _undecided(records):
    return [row for row, item in records.items() if item["disposition"] == "unresolved"]


def _as_written(own, movements):
    """The flows of a ledger whose flags are all wrong when they are taken at their word (user ruling of 2026-12-24)."""
    return _flows(own, [(OTHER[way], amount, text) for way, amount, text in movements])


def _asked(records):
    """The counted rows with a question on their direction."""
    return [row for row, item in records.items()
            if item["disposition"] == "imported" and "amount_sign_question" in item["details"]]


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("descending", [False, True])
def test_one_ledger_written_the_wrong_way_round_is_read_by_its_balances_and_its_neighbour_stays(
        client, make_case, database, carrier, descending):
    wrong, right = _book(A, SAVINGS, wrong=True), _book(C, SAVINGS, day=5)
    if descending:
        wrong, right = wrong[::-1], right[::-1]
    rows = wrong + right
    body = {"csv": _csv(HEADERS, rows), "xlsx": _xlsx(HEADERS, rows, text=True),
            "zip": _zip("flags.csv", _csv(HEADERS, rows))}[carrier]
    case_id, records = _read(client, make_case, rows, f"flags.{carrier}", body)
    expected = sorted(_flows(A, SAVINGS) + _flows(C, SAVINGS))
    assert _money_flows(client, case_id) == expected
    bases = [records[row]["details"]["direction_basis"] for row in sorted(records)]
    assert bases == ["source_flag_reversed_by_balances"] * len(SAVINGS) + ["explicit_direction"] * len(SAVINGS)
    # The written flag stays where the original has it, and the reason beside it.
    assert "按余额认定" in records[2]["details"]["sign_convention"]
    cold_reopen(database)
    assert _money_flows(client, case_id) == expected


def test_a_header_printed_again_is_the_same_ledger(client, make_case):
    """Neither page shows a deposit alone: one has a single posting of interest, the other two."""
    movements = [("in", "7.00", "转账"), ("out", "20.00", "消费"), ("in", "0.30", "结息"), ("out", "5.00", "转账"),
                 ("in", "0.31", "结息"), ("in", "0.32", "结息")]
    rows = _book(A, movements, wrong=True)
    case_id, _ = _read(client, make_case, [*rows[:3], [""] * 8, HEADERS, *rows[3:]])
    assert _money_flows(client, case_id) == _flows(A, movements)


INTEREST = [("in", "300.00", "转账"), ("in", "0.80", "结息"), ("out", "40.00", "转账"), ("in", "0.70", "结息"),
            ("out", "3.00", "转账"), ("in", "0.75", "结息")]


@pytest.mark.parametrize("times,read", [(1, True), (30, False)], ids=["deposit", "loan"])
def test_interest_shows_a_deposit_only_at_a_deposits_rate(client, make_case, times, read):
    """A quarter's interest on about 1,300.00: 0.80 is a quarter of one percent a year, 24.00 seven and a half."""
    movements = [(way, f"{Decimal(amount) * (times if text == '结息' else 1):.2f}", text) for way, amount, text in INTEREST]
    rows = _book(A, movements, wrong=True)
    for row, stamp in zip(rows, ("2030-01-02", "2030-03-21", "2030-04-05", "2030-06-21", "2030-07-01", "2030-09-21")):
        row[0] = stamp + " 09:00:00"
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == (_flows if read else _as_written)(A, movements)
    assert not _undecided(records) and len(_asked(records)) == (0 if read else 1)


@pytest.mark.parametrize("title,expected", [("个人活期账户明细", "open"), ("个人贷款账户明细", "kept"), ("存贷款明细", "open")])
def test_a_title_settles_a_debt_and_turns_no_flag(client, make_case, title, expected):
    """A title that names a deposit is no proof: only the postings are (2026-12-23)."""
    movements = [("in", "20.00", "转账"), ("out", "5.00", "转账"), ("in", "9.00", "转账"), ("out", "2.00", "转账"),
                 ("in", "4.00", "转账")]
    rows = _book(A, movements, wrong=True)
    case_id, records = _read(client, make_case, rows, body=(title + ",,,,,,,\n").encode() + _csv(HEADERS, rows))
    assert _money_flows(client, case_id) == _as_written(A, movements)
    assert _asked(records) == {"open": [4], "kept": []}[expected]


@pytest.mark.parametrize("last", [("in", "125.00"), ("out", "125.00")])
def test_equal_amounts_read_upside_down_never_turn_a_right_ledger(client, make_case, last):
    """Newest first, dates only, five payments of 10.00. A filtered-out row makes the oldest posting
    close by accident the other way up, and every payment would then read as received."""
    rows = [["2030-02-01", A, B, "10.00", "出", f"{balance}.00", "CNY", "转账"] for balance in (90, 100, 110, 120, 130)]
    rows.append(["2030-02-01", A, B, "5.00", FLAG[last[0]], last[1], "CNY", "转账"])
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == sorted(
        [(A, B, "10.00")] * 5 + [(A, B, "5.00") if last[0] == "out" else (B, A, "5.00")])
    assert not _undecided(records)


def test_a_break_inside_a_reversed_ledger_follows_the_ledger(client, make_case):
    movements = [*SAVINGS, ("in", "6.00", "转账")]
    rows = _book(A, movements, wrong=True)
    rows[3][5] = ""  # 转账 7.00 in: no balance; the row after it closes with nothing.
    case_id, _ = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_a_debt_that_spending_raises_keeps_its_flags(client, make_case):
    """A card ledger no heading names: 消费 is 出 and raises the balance, 还款 is 进 and lowers it."""
    spent = [("out", "20.00", "消费"), ("out", "30.00", "消费"), ("in", "45.00", "还款"), ("out", "8.00", "消费"),
             ("in", "13.00", "还款")]
    case_id, records = _read(client, make_case, _book(A, spent, start="100.00", owed=True))
    assert _money_flows(client, case_id) == _flows(A, spent) and not _undecided(records)


def test_a_short_card_ledger_is_known_by_the_banks_word_for_a_purchase(client, make_case):
    """Two purchases (交易类型 零售交易) and their repayment, the balance a debt: three rows, all against a deposit's reading."""
    spent = [("out", "20.00", ""), ("out", "30.00", ""), ("in", "50.00", "")]
    rows = [[*row, kind] for row, kind in zip(_book(A, spent, start="0.00", owed=True),
                                              ("境内/银联零售交易", "境内/银联零售交易", "自动转账还款"))]
    case_id, records = _read(client, make_case, rows, body=_csv([*HEADERS, "交易类型"], rows))
    assert _money_flows(client, case_id) == _flows(A, spent) and not _undecided(records)


@pytest.mark.parametrize("lent,back,kind", [("放款", "收回", "个人消费贷款"), ("放款", "消费贷款收回", ""),
                                            ("放款", "取现还款", ""), ("转账", "零售交易入账", "")])
def test_what_comes_back_to_a_debt_is_no_spending(client, make_case, lent, back, kind):
    """消费贷款 names the loan, 零售交易入账 the money returned: neither proves money held."""
    movements = [("out", "900.00", lent), ("in", "5.00", back), ("in", "6.00", back), ("out", "500.00", lent),
                 ("out", "400.00", lent), *[("in", f"{amount}.00", back) for amount in range(7, 37)]]
    rows = [[*row, kind] for row in _book(A, movements, owed=True)]
    case_id, records = _read(client, make_case, rows, body=_csv([*HEADERS, "业务种类"], rows))
    assert _money_flows(client, case_id) == _flows(A, movements) and not _undecided(records)


def test_a_shops_sale_and_one_repayment_do_not_make_a_debt(client, make_case):
    """A deposit whose flags are all wrong: two sales received, two repayments paid."""
    movements = [("in", "50.00", "消费"), ("in", "70.00", "消费"), ("out", "30.00", "还款"), ("out", "20.00", "还款")]
    case_id, records = _read(client, make_case, _book(A, movements, wrong=True))
    assert _money_flows(client, case_id) == _as_written(A, movements) and len(_asked(records)) == 1
    # Three rows leave two to check: too few to speak against the flags, which stand, here wrongly.
    case_id, _ = _read(client, make_case, _book(A, movements[:3], wrong=True), "three.csv")
    assert _money_flows(client, case_id) == _as_written(A, movements[:3])


@pytest.mark.parametrize("wrong", [True, False])
def test_a_deposit_with_few_balances_is_read_by_them(client, make_case, wrong):
    """Its interest proves money held; three rows in seven have a balance, and none agrees with its flag."""
    movements = []
    for month in range(8):
        movements += [("in", f"{month + 40}.00", "转账"), ("out", "3.00", "转账"), ("in", f"0.3{month}", "结息"),
                      ("out", "4.00", "转账"), ("in", "6.00", "转账"), ("out", "5.00", "转账"), ("in", "8.00", "转账")]
    rows = _book(A, movements, wrong=wrong)
    for number, row in enumerate(rows):
        row[5] = row[5] if number % 7 < 3 else ""
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements) and not _undecided(records) and not _asked(records)


@pytest.mark.parametrize("words", ["退款", "转账", ""])
def test_a_refund_in_a_short_debt_is_not_read_as_a_deposits(client, make_case, words):
    """No title, two rows against: the flags stand, but 出 -10.00 lowers the debt and is money back, whatever its
    summary. It counts so, and asks (2026-12-25)."""
    rows = _book(A, [("out", "20.00", "转账"), ("out", "35.00", "转账"), ("out", "7.00", "转账"), ("in", "10.00", words)],
                 start="100.00", owed=True)
    case_id, records = _read(client, make_case, _signed(rows, [3]))
    flows = _money_flows(client, case_id)
    assert (B, A, "10.00") in flows and (A, B, "10.00") not in flows and 5 in _asked(records) and not _undecided(records)


def test_a_stretch_written_wrong_in_a_long_right_ledger_is_asked_row_by_row(client, make_case):
    """Eight rows running in sixty, every balance closing: each counts as its balances say, and asks (2027-01-02)."""
    movements = [("in" if number % 2 else "out", f"{number + 1}.10", "转账") for number in range(60)]
    rows = _book(A, movements)
    for row, (way, _, _) in list(zip(rows, movements))[20:28]:
        row[4] = FLAG[OTHER[way]]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements)
    assert not _undecided(records) and _asked(records) == list(range(22, 30))


def test_a_negative_in_a_debt_is_read_by_what_the_debt_does(client, make_case):
    """出 -30.00 in a card ledger lowers the debt: the purchase came back, money received."""
    spent = [("out", "20.00", "消费"), ("out", "30.00", "消费"), ("in", "30.00", "消费"), ("out", "8.00", "消费"),
             ("in", "13.00", "还款")]
    case_id, records = _read(client, make_case, _signed(_book(A, spent, start="100.00", owed=True), [2]))
    assert _money_flows(client, case_id) == _flows(A, spent) and not _undecided(records)


@pytest.mark.parametrize("movements,start", [
    ([("in", "20.00", "转账"), ("out", "5.00", "转账"), ("in", "9.00", "转账"), ("out", "2.00", "转账")], "1000.00"),
    # Interest raises a loan as it raises a deposit.
    ([("in", "20.00", "结息"), ("in", "9.00", "结息"), ("out", "2.00", "贷款归还"), ("in", "4.00", "结息")], "1000.00"),
    # An overdrawn balance is no money held.
    ([("out", "20.00", "消费"), ("out", "5.00", "消费"), ("in", "9.00", "转账"), ("out", "2.00", "取现")], "10.00"),
    # Spending that lowers the balance is no proof: 消费借款 repaid reads the same (2026-12-23).
    ([("in", "20.00", "转账"), ("out", "5.00", "消费"), ("out", "6.00", "消费"), ("out", "7.00", "取现")], "1000.00"),
    # An employer pays wages: they say nothing of the balance.
    ([("in", "20.00", "代发工资"), ("in", "5.00", "代发工资"), ("in", "6.00", "代发工资"), ("in", "7.00", "代发工资")], "1000.00"),
], ids=["wording", "loan", "overdrawn", "spending", "wages"])
def test_a_ledger_against_its_flags_whose_kind_is_not_shown_counts_as_written_with_one_question(client, make_case, movements, start):
    case_id, records = _read(client, make_case, _book(A, movements, start=start, wrong=True))
    assert _money_flows(client, case_id) == _as_written(A, movements) and not _undecided(records)
    assert _asked(records) == [3]  # The first row a balance before it speaks against.
    question = _question(records[3])
    assert question["candidates"] == ["in", "out"] and "余额" in question["reason"]
    assert {"flag", "balance"} <= {cell["role"] for cell in question["cells"]}


@pytest.mark.parametrize("beside_wrong", [False, True])
@pytest.mark.parametrize("one_second", [False, True])
def test_two_rows_against_their_flags_count_as_written_unless_their_table_is_shown_wrong(client, make_case, beside_wrong, one_second):
    """Two rows left out explain them; a ledger of the same table proved wrong tells how the table writes its flags."""
    movements = [("in", "20.00", "转账"), ("out", "5.00", "转账"), ("out", "6.00", "转账")]
    rows, other = _book(C, movements, wrong=True), _book(A, SAVINGS, wrong=True) if beside_wrong else []
    if one_second:
        rows[1][0] = rows[0][0]
    case_id, records = _read(client, make_case, rows + other)
    assert not _undecided(records) and _asked(records) == [2] * beside_wrong
    assert _money_flows(client, case_id) == sorted(_flows(C, movements) + _flows(A, SAVINGS) if beside_wrong else _as_written(C, movements))


SHORT = [("out", "30.00", "转账"), ("out", "4.00", "转账"), ("in", "9.00", "转账")]


def _short(kind):
    """(the rows of a short book beside one proved reversed, whether they count as their balances say)."""
    rows = _book(C, SHORT, start="40.00", wrong=True, day=5)
    if kind == "one row":
        return rows[:1], False
    if kind == "one second":
        rows[1][0] = rows[2][0] = rows[0][0]
    elif kind == "equal amounts":  # Printed latest first these would read as their flags say.
        return _book(C, [("out", "5.00", "转账"), ("out", "5.00", "转账")], start="40.00", wrong=True, day=5), False
    elif kind == "a balance missing":
        rows[2][5] = ""
    elif kind == "a step open":
        rows[2][5] = "99.00"
    elif kind == "a purchase that raises it":
        return _book(C, [("out", "30.00", "消费"), *SHORT[1:]], start="40.00", owed=True, day=5), False
    elif kind == "a repayment":
        return _book(C, [*SHORT[:2], ("in", "9.00", "信用卡还款")], start="40.00", owed=True, day=5), False
    elif kind == "balances before each posting":
        rows = _book(C, SHORT, start="40.00", day=5)
        for row, balance in zip(rows, ("40.00", "10.00", "6.00")):
            row[5] = balance
    return rows, kind == "turned"


@pytest.mark.parametrize("first", [False, True])
@pytest.mark.parametrize("kind", ["turned", "one row", "one second", "equal amounts", "a balance missing", "a step open",
                                  "a purchase that raises it", "a repayment", "balances before each posting"])
def test_a_short_book_beside_a_reversed_one_is_turned_only_where_its_own_balances_say_so(client, make_case, kind, first):
    """Else it counts as written. It asks once either way: nothing tells money held from a debt."""
    short, turned = _short(kind)
    long = _book(A, SAVINGS, wrong=True)
    case_id, records = _read(client, make_case, short + long if first else long + short)
    written = sorted((B, C, row[3]) if (row[4] == "进") != turned else (C, B, row[3]) for row in short)
    assert _money_flows(client, case_id) == sorted(written + _flows(A, SAVINGS)) and not _undecided(records)
    assert len(_asked(records)) == 1
    if turned:
        assert _asked(records) == [2 if first else len(long) + 2] and "欠款" in _question(records[_asked(records)[0]])["reason"]


def test_a_short_book_keeps_its_flags_where_the_books_of_its_table_differ(client, make_case):
    """One book proves the flags reversed and another proves them right: neither speaks for a third."""
    short = _book(C, SHORT, start="40.00", wrong=True, day=5)
    rows = [*short, *_book(A, SAVINGS, wrong=True), *_book("SYN-OTHER", SAVINGS, day=9)]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == sorted(_as_written(C, SHORT) + _flows(A, SAVINGS) + _flows("SYN-OTHER", SAVINGS))
    assert _asked(records) == [3] and not _undecided(records)


@pytest.mark.parametrize("proof", ["a minus under 出", "balances before each posting"])
def test_a_book_that_proves_its_flags_right_in_another_way_keeps_a_short_one_as_written(client, make_case, proof):
    movements = [("out", "20.00", "转账"), ("out", "5.00", "转账"), ("out", "9.00", "转账"), ("out", "2.50", "转账"),
                 ("in", "3.10", "转账"), ("out", "4.20", "转账")]
    right = _book("SYN-OTHER", movements[:4] if proof.startswith("a minus") else movements, start="90.00", day=9)
    if proof.startswith("a minus"):
        for row in right:
            row[3] = "-" + row[3]
    else:
        for row, balance in zip(right, ["90.00", *(row[5] for row in right)]):
            row[5] = balance
    short = _book(C, SHORT, start="40.00", wrong=True, day=5)
    case_id, records = _read(client, make_case, [*short, *_book(A, SAVINGS, wrong=True), *right])
    flows = _money_flows(client, case_id)
    assert all(flow in flows for flow in _as_written(C, SHORT)) and _asked(records) == [3]
    assert sorted(flows) == sorted(_as_written(C, SHORT) + _flows(A, SAVINGS) + _flows("SYN-OTHER", movements[:len(right)]))


def test_a_book_of_six_rows_is_not_short(client, make_case):
    """Long enough for a proof of its own, it is not turned by its neighbour's."""
    movements = [("in", f"{amount}.00", "合成商户") for amount in (7, 8, 9, 10, 11, 12)]
    case_id, records = _read(client, make_case, [*_book(C, movements, owed=True, start="600.00", day=5), *_book(A, SAVINGS, wrong=True)])
    assert _money_flows(client, case_id) == sorted(_flows(C, movements) + _flows(A, SAVINGS)) and len(_asked(records)) == 1


def test_a_short_book_written_right_stays_beside_a_reversed_one(client, make_case):
    rows = [*_book(C, SHORT, start="40.00", day=5), *_book(A, SAVINGS, wrong=True)]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == sorted(_flows(C, SHORT) + _flows(A, SAVINGS))
    assert not _asked(records) and not _undecided(records)


@pytest.mark.parametrize("lent,back,kind", [
    ("放款", "收回", "个人消费借款"), ("放款", "收回", "消费授信"), ("放款", "消费账单缴款", ""), ("放款", "消费款存入", "")])
def test_no_word_of_spending_turns_a_debt(client, make_case, lent, back, kind):
    movements = [("out", "900.00", lent), ("in", "5.00", back), ("in", "6.00", back), ("out", "500.00", lent),
                 ("out", "400.00", lent), *[("in", f"{amount}.00", back) for amount in range(7, 37)]]
    rows = [[*row, kind] for row in _book(A, movements, owed=True)]
    case_id, records = _read(client, make_case, rows, body=_csv([*HEADERS, "业务种类"], rows))
    assert _money_flows(client, case_id) == _flows(A, movements) and not _undecided(records)


def test_every_settlement_of_a_debts_interest_is_read_however_it_is_worded(client, make_case):
    """1.8 percent a year on 100,000 owed, 结息 and 结息入账 by turns: a word missed would halve the rate."""
    movements = [("out", "450.00", "结息入账" if number % 2 else "结息") for number in range(12)]
    rows = _quarterly(_book(A, movements, start="100000.00", owed=True))
    case_id, _ = _read(client, make_case, rows)
    assert _money_flows(client, case_id) in ([], _flows(A, movements))


def test_loans_to_others_in_a_deposit_need_cash_drawn_beside_its_interest(client, make_case):
    """借款 in a summary may be the holder's loan to another. Interest alone then turns no flag; with cash drawn it is a deposit."""
    movements = [*SAVINGS, ("out", "60.00", "借款"), ("out", "30.00", ""), ("out", "40.00", "")]
    for kinds, read in ((["", ""], False), (["ATM取款", "柜面取款"], True)):
        rows = [[*row, kind] for row, kind in zip(_book(A, movements, wrong=True), [""] * (len(SAVINGS) + 1) + kinds)]
        case_id, _ = _read(client, make_case, rows, body=_csv([*HEADERS, "交易类型"], rows), name=f"loans{read}.csv")
        assert _money_flows(client, case_id) == (_flows if read else _as_written)(A, movements)


@pytest.mark.parametrize("kind", ["loan", "card", "available"])
@pytest.mark.parametrize("cash", ["柜面取款", "境外取现"])
def test_cash_drawn_from_a_debt_never_turns_it(client, make_case, kind, cash):
    """A right ledger: a loan paid out and drawn in cash, a card's cash advance, and a card whose balance is the
    credit left, which cash drawn lowers as it lowers a deposit. Each names its debt and its interest."""
    movements = [("in", "3000.00", "贷款还款"), ("out", "500.00", "贷款发放" if kind == "loan" else "信用消费"),
                 ("out", "200.00", ""), ("out", "9.00", "结息"), ("in", "800.00", "贷款还款"), ("out", "300.00", ""),
                 ("out", "9.10", "结息"), ("out", "120.00", ""), ("out", "9.20", "结息"), ("in", "60.00", "贷款还款")]
    rows = _book(A, movements, start="20000.00", owed=kind != "available")
    rows = [[*row, cash if not row[-1] else ""] for row in rows]
    case_id, _ = _read(client, make_case, rows, body=_csv([*HEADERS, "交易类型"], rows))
    # The credit left moves as the flags say; the others may wait, but are never booked the other way.
    assert _money_flows(client, case_id) in ([_flows(A, movements)] if kind == "available" else [[], _flows(A, movements)])


def test_one_row_against_its_flag_in_a_right_ledger_counts_as_its_balances_say(client, make_case):
    """The steps before and after it close only so. A row of twice its amount left out would look the same, so it asks."""
    movements = [("in" if number % 2 else "out", f"{number + 1}.10", "转账") for number in range(12)]
    rows = _book(A, movements)
    rows[5][4] = FLAG[OTHER[movements[5][0]]]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements)
    assert not _undecided(records) and _asked(records) == [7]


@pytest.mark.parametrize("wrong", [(2, 4, 7, 9), (2, 3, 4, 5, 6, 7, 8)], ids=["third", "most"])
def test_a_ledger_partly_against_its_flags_asks_the_rows_against(client, make_case, wrong):
    movements = [("in" if number % 2 else "out", f"{number + 1}.10", "转账") for number in range(12)]
    rows = _book(A, movements)
    for number in wrong:
        rows[number][4] = FLAG[OTHER[movements[number][0]]]
    case_id, records = _read(client, make_case, rows)
    # Where most rows deny their flag, the ledger may be a debt: as written.
    as_written = wrong if len(wrong) > 6 else ()
    assert _money_flows(client, case_id) == _flows(A, [(OTHER[way] if number in as_written else way, *rest)
                                                       for number, (way, *rest) in enumerate(movements)])
    assert not _undecided(records) and _asked(records) == [number + 2 for number in wrong]


def test_two_accounts_under_one_running_balance_count_as_written(client, make_case):
    """The balance is of both together, so each alone closes by chance only, a fifth of the time against its flag."""
    from test_import_column_values import HEAD, lines, table
    case_id = make_case("SYN shared balance")
    view, job = _import(client, case_id, "shared.csv", lines(HEAD, *table()))
    assert job["result"]["ok"] == 300 and not _undecided(_records(client, case_id, view))


def test_two_currencies_of_one_account_are_two_ledgers(client, make_case):
    dollars = [[*row[:6], "USD", row[7]] for row in _book(A, SAVINGS, day=5)]
    case_id, _ = _read(client, make_case, _book(A, SAVINGS, wrong=True) + dollars)
    assert _money_flows(client, case_id) == sorted(_flows(A, SAVINGS) * 2)


# A negative beside a flag.

PLAIN = SAVINGS[:7]


def _signed(rows, marked):
    """Write the rows ``marked`` as their opposite flag with a minus."""
    for number in marked:
        rows[number][4] = FLAG["out"] if rows[number][4] == FLAG["in"] else FLAG["in"]
        rows[number][3] = "-" + rows[number][3]
    return rows


@pytest.mark.parametrize("number", [1, 3], ids=["taken-back-receipt", "taken-back-payment"])
def test_a_negative_beside_a_flag_is_read_by_its_balance(client, make_case, number):
    """进 -20.00 that lowers the balance is a payment, 出 -7.00 that raises it a receipt."""
    case_id, records = _read(client, make_case, _signed(_book(A, SAVINGS), [number]))
    assert _money_flows(client, case_id) == _flows(A, SAVINGS)
    assert records[number + 2]["details"]["direction_basis"] == "source_running_balance"


def test_a_negative_its_balance_does_not_reach_follows_its_like_in_the_same_ledger(client, make_case):
    movements = PLAIN + [("in", "6.00", "转账"), ("out", "2.00", "转账"), ("in", "4.00", "转账")]
    rows = _signed(_book(A, movements), [3, 7, 9])
    rows[8][5] = ""  # Neither this row nor the last closes with the one before it.
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements)
    assert records[11]["details"]["direction_basis"] == "source_flagged_negative_balance_chain"
    # Another account of the same table is another ledger: its negative has no like there.
    # It counts as paid; where the balance after it closes only with it received, it counts so. Either asks where
    # its table paid the same before.
    lone = [("out", "5.00", "转账"), ("in", "6.00", "转账"), ("out", "6.00", "转账")]
    for paid, asks in ((lone[:2], []), (lone, [13])):
        other = _signed(_book(C, paid, day=9), [1])
        other[1][5] = ""
        case_id, records = _read(client, make_case, rows + other, f"two{len(paid)}.csv")
        assert not _undecided(records) and _asked(records) == asks


def test_negatives_of_one_flag_that_the_balances_read_both_ways_leave_the_rest_open(client, make_case):
    movements = PLAIN + [("in", "6.00", "转账"), ("out", "2.00", "转账"), ("in", "4.00", "转账")]
    rows = _signed(_book(A, movements), [3, 9])
    rows[6][3] = "-" + rows[6][3]  # 出 -41.00 that lowers the balance.
    rows[8][5] = ""
    case_id, records = _read(client, make_case, rows)
    # Between the balances about it, it closes as received alone: it counts so, and asks (2026-12-25).
    assert not _undecided(records) and _asked(records) == [11]
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_reversal_wording_never_settles_a_plain_negative(client, make_case):
    movements = PLAIN + [("in", "6.00", "冲正"), ("out", "2.00", "转账"), ("in", "4.00", "转账")]
    rows = _signed(_book(A, movements), [7, 9])
    rows[8][5] = ""
    case_id, records = _read(client, make_case, rows)
    assert not _undecided(records) and _asked(records) == [11]
    assert _money_flows(client, case_id) == _flows(A, movements)


@pytest.mark.parametrize("balances", [False, True])
def test_a_ledger_that_writes_every_payment_negative_uses_the_minus_as_notation(client, make_case, balances):
    rows = [[*row[:3], "-" + row[3] if row[4] == FLAG["out"] else row[3], *row[4:]]
            for row in _book(A, SAVINGS, balances=balances)]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, SAVINGS) and not _undecided(records)


def test_a_minus_beside_out_that_no_balance_reads_is_a_payment(client, make_case):
    """The sign and the flag agree (2026-12-04): positive payments beside it do not open it."""
    rows = _signed(_book(A, PLAIN, balances=False), [3])
    case_id, records = _read(client, make_case, rows)
    assert not _undecided(records)
    assert _money_flows(client, case_id) == _flows(A, [*PLAIN[:3], ("out", "7.00", "转账"), *PLAIN[4:]])


@pytest.mark.parametrize("newest_first", [False, True])
def test_a_reversal_of_the_second_its_payment_was_made_is_read_by_the_printed_order(client, make_case, newest_first):
    """出 10, 出 -10 冲正 in one second to two parties, 出 10 again: the balances close row by row. 96 - 10 = 86, + 10 = 96:
    the 冲正 is money back and takes the first 10 back, whatever party it names (ruling of 2026-12-27)."""
    rows = [[f"2030-02-01 {clock}", A, other, amount, flag, balance, "CNY", text] for clock, other, amount, flag, balance, text in (
        ("08:00:00", C, "5.00", "进", "100.00", "转账"), ("08:30:00", C, "4.00", "出", "96.00", "转账"),
        ("09:00:00", C, "10.00", "出", "86.00", "转账"), ("09:00:00", B, "-10.00", "出", "96.00", "冲正"),
        ("09:05:00", C, "10.00", "出", "86.00", "转账"), ("10:00:00", C, "3.00", "进", "89.00", "转账"))]
    case_id, records = _read(client, make_case, rows[::-1] if newest_first else rows)
    assert not _undecided(records)
    assert _money_flows(client, case_id) == [(A, C, "10.00"), (A, C, "4.00"), (C, A, "3.00"), (C, A, "5.00")]


def test_a_reversal_in_a_debt_of_one_date_is_never_read_as_a_deposits(client, make_case):
    """进 10, 出 20, 出 20, 出 -20 冲正, one date, no title: the last is money back, never paid out."""
    rows = [["2030-02-01", A, B, amount, flag, balance, "CNY", text] for amount, flag, balance, text in (
        ("10.00", "进", "490.00", "转账"), ("20.00", "出", "510.00", "转账"), ("20.00", "出", "530.00", "转账"),
        ("-20.00", "出", "510.00", "冲正"))]
    case_id, _ = _read(client, make_case, rows)
    assert _money_flows(client, case_id).count((A, B, "20.00")) <= 2


# The review of c8acb2e4: right ledgers its reading turned, and wrong ones it let through.
OWED = [("out", "20.00", "消费"), ("out", "35.00", "消费"), ("in", "50.00", "还款"), ("out", "8.00", "消费"), ("in", "9.00", "还款")]


@pytest.mark.parametrize("title", ["账户交易明细（不含信用卡交易）", "账户交易明细（不含贷款账户）", "账户交易明细"])
def test_what_a_title_says_is_not_in_the_table_shows_nothing(client, make_case, title):
    right = _signed(_book(A, SAVINGS), [1, 2, 4, 6])
    body = (title + ",,,,,,,\n").encode()
    case_id, records = _read(client, make_case, right, body=body + _csv(HEADERS, right))
    assert _money_flows(client, case_id) == _flows(A, SAVINGS) and not _undecided(records)
    wrong = _book(A, SAVINGS, wrong=True)
    case_id, _ = _read(client, make_case, wrong, "wrong.csv", body + _csv(HEADERS, wrong))
    assert _money_flows(client, case_id) == _flows(A, SAVINGS)


def test_a_shops_sales_named_消费_do_not_make_its_balance_a_debt(client, make_case):
    movements = [("in", "100.00", "消费"), ("in", "60.00", "消费"), ("in", "35.00", "消费"), ("out", "20.00", "转账"),
                 ("in", "11.00", "消费")]
    rows = _book(A, movements)
    rows[3][3:5] = ["-20.00", "进"]
    case_id, _ = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements)


@pytest.mark.parametrize("title,read", [("中国邮政储蓄银行账户交易明细", True), ("活期便利贷账户明细", True), ("个人活期账户明细", False)])
def test_a_debt_is_never_turned_by_its_title(client, make_case, title, read):
    """A bank's name is no kind of account; a title the spending contradicts asks one question."""
    rows = _book(A, OWED, start="100.00", owed=True)
    case_id, records = _read(client, make_case, rows, body=(title + ",,,,,,,\n").encode() + _csv(HEADERS, rows))
    assert _money_flows(client, case_id) == _flows(A, OWED) and len(_asked(records)) == (not read)


def test_another_table_below_has_its_own_title(client, make_case):
    loan = [("out", "500.00", "放款"), ("in", "40.00", "归还"), ("in", "35.00", "归还"), ("in", "21.00", "归还")]
    held, owed = _book(A, SAVINGS), _book(C, loan, day=5, owed=True, start="600.00")
    rows = [*held, [""] * 8, ["贷款账户明细"] + [""] * 7, HEADERS, *owed]
    case_id, records = _read(client, make_case, rows, body=("个人活期账户明细,,,,,,,\n").encode() + _csv(HEADERS, rows))
    assert _money_flows(client, case_id) == sorted(_flows(A, SAVINGS) + _flows(C, loan))
    assert _undecided(records) == [len(SAVINGS) + 4]  # The title itself.


def test_a_table_of_other_columns_below_is_not_the_ledger_turned(client, make_case):
    below = [["2030-02-05 09:00:00", A, B, "70.10", "出", "CNY", "转账", ""], ["2030-02-05 10:00:00", A, B, "8.20", "进", "CNY", "转账", ""]]
    rows = [*_book(A, SAVINGS, wrong=True), [""] * 8,
            ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "摘要", ""], *below]
    case_id, _ = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == sorted([*_flows(A, SAVINGS), (A, B, "70.10"), (B, A, "8.20")])


@pytest.mark.parametrize("size", [9, 26])
def test_rows_of_one_time_printed_in_any_order_never_turn_a_right_ledger(client, make_case, size):
    """Two payments of 100.00 in one second, printed the other way round, then 50.00 received: down the
    page each balance moves against its flag, and the clock leaves an order in which none does."""
    movements = [("in" if number % 3 else "out", f"{number + 1}.10", "转账") for number in range(size)]
    tied = [("out", "100.00", "转账"), ("out", "100.00", "转账"), ("in", "50.00", "转账")]
    rows = _book(A, [*movements, *tied])
    rows[size + 1][0] = rows[size][0]
    rows[size], rows[size + 1] = rows[size + 1], rows[size]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, [*movements, *tied]) and not _undecided(records)


def test_clocks_out_of_the_posting_order_never_question_a_right_ledger(client, make_case):
    """Payments of 10.00 whose clocks do not follow the balances: by the clock alone two look received."""
    movements = [("in", "300.00", "转账"), ("out", "21.00", "转账"), *[("out", "10.00", "转账")] * 5, ("out", "32.00", "转账")]
    rows = _book(A, movements)
    stamps = [row[0] for row in rows]
    for row, moment in ((3, 5), (4, 3), (5, 4), (2, 6), (6, 2)):
        rows[row][0] = stamps[moment]
    case_id, records = _read(client, make_case, [rows[number] for number in (5, 0, 3, 7, 1, 6, 2, 4)])
    assert _money_flows(client, case_id) == _flows(A, movements) and not _undecided(records)


def test_equal_payments_written_with_a_minus_newest_first_are_payments(client, make_case):
    rows = [["2030-02-01", A, B, "-10.00", "出", f"{balance}.00", "CNY", "转账"] for balance in (90, 100, 110, 120, 130)]
    rows.append(["2030-02-01", A, B, "5.00", "进", "140.00", "CNY", "转账"])
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == sorted([(A, B, "10.00")] * 5 + [(B, A, "5.00")]) and not _undecided(records)


def test_a_ledger_mostly_against_its_flags_asks_each_row_its_balances_do_not_prove(client, make_case):
    movements = [("out" if number % 3 else "in", f"{number + 11}.10", "消费" if number % 3 else "转账") for number in range(14)]
    rows = _book(A, movements, wrong=True)
    rows[4][4] = FLAG[movements[4][0]]
    rows[9][5] = ""
    case_id, records = _read(client, make_case, rows)
    asked = _asked(records)
    assert asked and not _undecided(records)
    assert _money_flows(client, case_id) == sorted(
        _as_written(A, movements[:4] + movements[5:]) + _flows(A, movements[4:5]))
    assert not {2, 6, 11, 12} & set(asked)


def test_two_rows_with_a_balance_do_not_turn_the_rest(client, make_case):
    movements = [("in", "20.00", "转账"), ("out", "31.00", "消费"), ("out", "42.00", "消费"),
                 *(("in" if number % 2 else "out", f"{number}.10", "转账") for number in range(12))]
    rows = _book(A, movements)
    for row in rows[1:3]:
        row[4] = FLAG["in"]
    for row in rows[3:]:
        row[5] = ""
    case_id, records = _read(client, make_case, rows)
    assert not _undecided(records) and records[3]["details"].get("balance_chain_breakpoint")
    assert _money_flows(client, case_id) == _flows(A, [movements[0], *(("in", *row[1:]) for row in movements[1:3]), *movements[3:]])


def test_the_banks_own_classification_is_read_before_the_summary(client, make_case):
    """Two receipts a customer names 消费 say nothing against the bank's 交易类型 of the ledger."""
    movements = [*SAVINGS, ("in", "12.00", "消费"), ("in", "13.00", "消费")]
    rows = [[*row, {"消费": "消费", "取现": "取款", "手续费": "手续费"}.get(row[7], "转账")] for row in _book(A, movements, wrong=True)]
    for row in rows[-2:]:
        row[8] = "转账"
    case_id, _ = _read(client, make_case, rows, body=_csv([*HEADERS, "交易类型"], rows))
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_an_overdrawn_ledger_printed_out_of_order_counts_as_written_with_one_question(client, make_case):
    """By the clock three balances move against their flags and one is below zero; down the page none closes."""
    movements = [("out", "100.00", "转账"), ("out", "30.00", "转账"), ("in", "130.00", "转账"), ("in", "7.00", "转账")]
    first, second, third, last = _book(A, movements, start="0.00", wrong=True)
    case_id, records = _read(client, make_case, [third, first, last, second])
    assert _money_flows(client, case_id) == _as_written(A, movements)
    assert not _undecided(records) and len(_asked(records)) == 1


def test_one_minus_the_balances_read_as_received_is_a_payment_where_every_payment_has_one(client, make_case):
    """Every 出 is written with a minus and every 进 without: a row left out may make one look received."""
    movements = [("out", "20.00", "转账"), ("in", "35.00", "转账"), ("out", "7.00", "转账"), ("out", "11.00", "转账"),
                 ("in", "4.00", "转账"), *(("out", f"{number}.30", "转账") for number in range(1, 6))]
    kept = _book(A, movements)
    for row in kept:
        row[3] = row[3] if row[4] == FLAG["in"] else "-" + row[3]
    for row in kept[3:]:  # 22.00 more came in before the 11.00 than the export shows.
        row[5] = f"{Decimal(row[5]) + 22:.2f}"
    case_id, records = _read(client, make_case, kept)
    assert _money_flows(client, case_id) == _flows(A, movements)
    assert not _undecided(records) and records[5]["details"].get("balance_chain_breakpoint")


def _titled(title, rows, headers=HEADERS):
    """One sheet with a line above its header."""
    return _csv([title, *[""] * (len(headers) - 1)], [headers, *rows])


def _without(movements, shown, **options):
    """The export of a right ledger that leaves out every row not in ``shown``."""
    return [row for number, row in enumerate(_book(A, movements, **options)) if number in shown]


LEFT_OUT = {
    # Wages of 1000.00 a month left out: only the payments of 500.00 to one party are exported.
    "one-party": [item for _ in range(6) for item in (("in", "1000.00", "工资"), ("out", "500.00", "转账"))],
    # Payments only: half of each receipt goes out again.
    "one-side": [item for half in ("310.00", "420.00", "275.00", "560.00", "130.00")
                 for item in (("in", f"{Decimal(half) * 2:.2f}", "货款"), ("out", half, "转账"))],
}


@pytest.mark.parametrize("case", LEFT_OUT)
def test_an_export_of_one_side_does_not_turn_a_right_ledger(client, make_case, case):
    """Every balance shown rises by the payment itself: a row left out by rule, not a flag written wrong."""
    movements = LEFT_OUT[case]
    shown = [number for number, (way, _, _) in enumerate(movements) if way == "out"]
    case_id, records = _read(client, make_case, None, body=_titled("个人活期账户明细", _without(movements, shown)))
    assert _money_flows(client, case_id) == _flows(A, [movements[number] for number in shown])
    assert not _undecided(records) and len(_asked(records)) == 1


def test_balances_printed_before_each_posting_do_not_turn_a_right_ledger(client, make_case):
    """In and out again at once: read as balances after the posting, each payment out would seem received."""
    movements = [item for amount in ("500.00", "820.00", "310.00", "275.00")
                 for item in (("in", amount, "货款"), ("out", amount, "转账"))]
    rows = _book(A, movements)
    before = ["1000.00", *(row[5] for row in rows[:-1])]
    for row, balance in zip(rows, before):
        row[5] = balance
    case_id, _ = _read(client, make_case, None, body=_titled("个人活期账户明细", rows))
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_a_deposit_named_as_the_account_that_pays_a_card_is_not_the_ledger(client, make_case):
    movements = [("out", "20.00", "超市"), ("out", "35.00", "餐饮"), ("in", "55.00", "还款"), ("out", "41.00", "加油"),
                 ("out", "12.00", "超市"), ("in", "53.00", "还款")]
    case_id, _ = _read(client, make_case, None, body=_titled(
        "账单日：每月5日 自动扣款储蓄账户尾号0001", _book(A, movements, owed=True)))
    assert _money_flows(client, case_id) == _flows(A, movements)


@pytest.mark.parametrize("word", ["退款", "转账"])
def test_a_payment_after_a_receipt_of_twice_its_amount_left_out_is_never_silent(client, make_case, word):
    """A shop pays 30.00; the receipt of 60.00 before it is not in the export. The balances read 30.00 received, so it
    asks, whatever its wording (ruling of 2027-01-02)."""
    movements = [("in", "80.00", "货款"), ("in", "45.00", "货款"), ("in", "60.00", "货款"), ("out", "30.00", word),
                 ("in", "25.00", "货款"), ("out", "10.00", "转账")]
    case_id, records = _read(client, make_case, _without(movements, [0, 1, 3, 4, 5]))
    assert _money_flows(client, case_id) == _flows(A, [*movements[:2], ("in", "30.00", word), *movements[4:]])
    assert _asked(records) == [4]


@pytest.mark.parametrize("exception", ["退汇", "手续费"])
def test_one_row_written_another_way_does_not_open_the_minus_of_the_others(client, make_case, exception):
    """178.20 received is left out before 出 -89.10, in a table that writes payments with a minus."""
    movements = [("in", "300.00", "货款"), ("out", "21.00", "转账"), ("out", "32.00", "转账"), ("out", "14.00", "转账"),
                 ("in", "90.00", "货款"), ("out", "17.00", "转账"), ("in", "178.20", "货款"), ("out", "89.10", "转账"),
                 ("out", "26.00", "转账"), ("out", "5.00", exception), ("in", "44.00", "货款"), ("out", "8.00", "转账")]
    rows = _book(A, movements)
    for row in rows:
        if row[4] == FLAG["out"] and row[7] != "手续费":
            row[3] = "-" + row[3]
        if row[7] == "退汇":
            row[4] = FLAG["in"]
    del rows[6]
    case_id, records = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements[:6] + movements[7:])


@pytest.mark.parametrize("between", ["第2页", "账户余额：1,020.00 元", "个人活期账户明细 第2页 2030-02-09"])
def test_a_page_mark_does_not_start_another_ledger(client, make_case, between):
    """The last page has one posting, which alone shows nothing."""
    movements = [*SAVINGS, ("out", "6.00", "消费"), ("in", "4.00", "转账")]
    rows = _book(A, movements, wrong=True)
    pages = [["个人活期账户明细 第1页 2030-02-01", *[""] * 7], HEADERS, *rows[:-1], [between, *[""] * 7], HEADERS, rows[-1]]
    case_id, _ = _read(client, make_case, None, body=_csv(pages[0], pages[1:]))
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_another_table_of_an_account_written_wrong_is_asked_when_nothing_shows_its_own_way(client, make_case):
    movements = [*SAVINGS, ("out", "6.00", "消费"), ("in", "4.00", "转账")]
    rows = _book(A, movements, wrong=True)
    body = _csv(["个人活期账户明细", *[""] * 7], [HEADERS, *rows[:-1], ["活期账户 二季度明细", *[""] * 7], HEADERS, rows[-1]])
    case_id, records = _read(client, make_case, None, body=body)
    assert _money_flows(client, case_id) == sorted(_flows(A, movements[:-1]) + _as_written(A, movements[-1:]))
    assert max(records) not in _undecided(records) and _asked(records) == [max(records)]


INCOME = [item for number in range(6) for item in (("in", f"0.{41 + number}", "结息"), ("in", f"0.{61 + number}", "入息"))]


def _quarterly(rows):
    """The same rows a quarter apart, as interest is paid."""
    for number, row in enumerate(rows):
        row[0] = f"{datetime(2020, 3, 21, 9) + timedelta(days=91 * number):%Y-%m-%d %H:%M:%S}"
    return rows


@pytest.mark.parametrize("payments", [0, 1])
def test_a_ledger_of_interest_received_written_as_paid_is_turned(client, make_case, payments):
    """Nearly every row has one flag; each names interest an account is paid, and every balance closes."""
    movements = [("in", "300.00", "转账"), *INCOME[:7], *[("out", "2.00", "转账")] * payments, *INCOME[7:]]
    rows = _quarterly(_book(A, movements, wrong=True))
    case_id, _ = _read(client, make_case, None, body=_titled("个人活期账户明细", rows))
    assert _money_flows(client, case_id) == _flows(A, movements)


@pytest.mark.parametrize("kind", ["overdraft", "left-out"])
@pytest.mark.parametrize("word", ["结息", "结息转出", "存款利息支出"])
def test_interest_at_no_deposits_rate_turns_nothing(client, make_case, kind, word):
    """An overdraft shown without a minus grows by its interest; or a receipt of twice each payment is left out."""
    if kind == "overdraft":
        movements = [("out", f"{number + 10}.00", word) for number in range(8)]
        rows = _quarterly(_book(A, movements, owed=True))
    else:
        movements = [item for number in range(8) for item in (
            ("in", f"{2 * (number + 3)}.00", "货款"), ("out", f"{number + 3}.00", word))]
        rows = _without(movements, range(1, 16, 2))
    case_id, records = _read(client, make_case, None, body=_titled("单位活期账户明细", rows))
    assert _money_flows(client, case_id) == _flows(A, [movement for movement in movements if movement[0] == "out"])
    assert not _undecided(records) and len(_asked(records)) == 1


@pytest.mark.parametrize("beside,turned", [
    ("", True), ("开户机构：合成农村信用合作联社", True), ("不含信用卡交易", True), ("可透支", False), ("信用", False),
    ("授信额度内", False), ("融资户", False), ("代扣贷款", False), ("借款人：甲", False),
])
def test_only_a_deposit_beside_no_word_of_debt_is_turned(client, make_case, beside, turned):
    body = _csv(["个人活期账户明细", beside, *[""] * 6], [HEADERS, *_book(A, SAVINGS, wrong=True)])
    case_id, _ = _read(client, make_case, None, body=body)
    assert _money_flows(client, case_id) == (_flows if turned else _as_written)(A, SAVINGS)


@pytest.mark.parametrize("title", [
    "个人房贷明细", "消费贷明细", "小额信贷明细", "负债账户明细", "循环额度账户明细", "非按揭类个人贷款账户明细",
    "不含利息的个人贷款账户明细", "借据明细", "放款收回明细"])
def test_no_title_lets_a_card_number_turn_a_loan(client, make_case, title):
    movements = [("out", "20.00", "放款"), ("in", "5.00", "收回"), ("out", "35.00", "放款"), ("in", "9.00", "收回"),
                 ("out", "41.00", "放款"), ("in", "12.00", "收回")]
    body = _csv([title, "储蓄卡号：SYN-9", *[""] * 6], [HEADERS, *_book(A, movements, owed=True)])
    case_id, records = _read(client, make_case, None, body=body)
    assert _money_flows(client, case_id) == _flows(A, movements) and not _undecided(records)


def test_one_purchase_and_one_repayment_say_nothing_beside_other_postings(client, make_case):
    movements = [("out", "20.00", "消费"), ("in", "9.00", "还款"), ("in", "31.00", "转账"), ("out", "4.00", "转账")]
    case_id, records = _read(client, make_case, _book(A, movements, start="100.00", owed=True))
    assert _money_flows(client, case_id) == _flows(A, movements) and len(_asked(records)) == 1


@pytest.mark.parametrize("title,beside,read", [
    ("个人信用贷款账户明细（每月20日自动扣款）", "签约账户类型：活期", False),
    ("信用贷款账户明细 约定代扣", "借记卡号：SYN-9", False), ("以下贷款账户每月自动扣款", "储蓄卡号：SYN-9", False),
    ("个人信用贷款账户明细（每月20日自动扣款）", "", True), ("个人信用贷款还款明细", "储蓄卡号：SYN-9", False),  # Since v32 还款 marks no card ledger, and two lines that disagree are 算分不清 (docs/automatic-import.md).
    ("代扣贷款账户明细", "储蓄卡号：SYN-9", False), ("关联贷款账户明细", "储蓄卡号：SYN-9", False),
    ("约定利率贷款账户明细", "储蓄卡号：SYN-9", False), ("自动扣款个人贷款明细", "储蓄卡号：SYN-9", False),
    ("个人信用贷款还款明细 储蓄卡号：SYN-9", "", False),
])
def test_a_loan_repaid_from_a_deposit_card_keeps_its_flags(client, make_case, title, beside, read):
    movements = [("out", "20.00", "放款"), ("in", "5.00", "收回"), ("out", "35.00", "放款"), ("in", "9.00", "收回"),
                 ("out", "41.00", "放款"), ("in", "12.00", "收回")]
    body = _csv([title, beside, *[""] * 6], [HEADERS, *_book(A, movements, owed=True)])
    case_id, records = _read(client, make_case, None, body=body)
    assert _money_flows(client, case_id) == _flows(A, movements)
    assert not _undecided(records) and len(_asked(records)) == (not read)


def test_a_card_number_beside_a_loan_keeps_the_flags_of_a_savings_book_and_asks_once(client, make_case):
    """The title names a loan and a savings card and does not say whose balances these are: nothing is turned in silence, or left."""
    case_id, records = _read(client, make_case, None, body=_titled("储蓄卡号：SYN-9 贷款还款明细", _book(A, SAVINGS, wrong=True)))
    assert _money_flows(client, case_id) == _as_written(A, SAVINGS)
    assert not _undecided(records) and len(_asked(records)) == 1


@pytest.mark.parametrize("title", ["贷款还款活期账户交易明细", "个人住房贷款还款专用活期账户明细", "贷款还款明细 户名：SYN 活期账户", "绑定贷款还款的储蓄卡交易明细"])
def test_a_savings_account_that_repays_a_loan_is_still_one(client, make_case, title):
    """Its balances and the interest it receives correct flags written the wrong way round."""
    case_id, records = _read(client, make_case, None, body=_titled(title, _book(A, SAVINGS, wrong=True)))
    assert _money_flows(client, case_id) == _flows(A, SAVINGS) and not _undecided(records)


@pytest.mark.parametrize("words", [("扣息", "利息税"), ("结息扣税", "支付利息"), ("转账", "货款")])
def test_payments_exported_alone_are_not_turned_by_words_of_interest_paid(client, make_case, words):
    """Before each payment a receipt of twice its amount is left out."""
    movements = [item for number in range(8) for item in (
        ("in", f"{2 * (number + 3)}.00", "货款"), ("out", f"{number + 3}.00", words[number % 2]))]
    rows = _without(movements, range(1, 16, 2))
    case_id, records = _read(client, make_case, None, body=_titled("个人活期账户明细", rows))
    assert _money_flows(client, case_id) == _flows(A, [movement for movement in movements if movement[0] == "out"])
    assert not _undecided(records) and len(_asked(records)) == 1


@pytest.mark.parametrize("title,word", [("个人贷款账户明细", "结息"), ("信用卡账单明细 账单日：每月5日", "利息"), ("贷款账户明细", "付息")])
def test_interest_a_debt_grows_by_keeps_its_flags(client, make_case, title, word):
    movements = [("out", f"{number + 3}.00", word) for number in range(8)]
    case_id, _ = _read(client, make_case, None, body=_titled(title, _book(A, movements, owed=True)))
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_interest_received_is_not_turned_where_balances_do_not_all_close(client, make_case):
    movements = [("in", "300.00", "转账"), *INCOME]
    rows = _book(A, movements, wrong=True)
    del rows[4], rows[8], movements[4], movements[8]
    case_id, records = _read(client, make_case, None, body=_titled("个人活期账户明细", rows))
    assert _money_flows(client, case_id) == _as_written(A, movements)
    assert not _undecided(records) and len(_asked(records)) == 1


@pytest.mark.parametrize("note", ["如有欠款请及时还款", "借记卡客户如需还款请至网点"])
@pytest.mark.parametrize("shown", ["none", "last"])
def test_a_ledger_no_balance_speaks_against_keeps_its_flags(client, make_case, note, shown):
    """A notice about repayment beside a deposit's title is no reason to doubt a flag."""
    rows = _book(A, SAVINGS)
    for row in rows if shown == "none" else rows[:-1]:
        row[5] = ""
    body = _csv(["个人活期账户明细", *[""] * 7], [[note, *[""] * 7], HEADERS, *rows])
    case_id, _ = _read(client, make_case, None, body=body)
    assert _money_flows(client, case_id) == _flows(A, SAVINGS)


def test_a_card_statement_that_names_the_deposit_card_to_repay_from_keeps_its_flags(client, make_case):
    movements = [("out", "20.00", "超市"), ("out", "35.00", "餐饮"), ("in", "55.00", "还款"), ("out", "41.00", "加油"),
                 ("out", "12.00", "超市"), ("in", "53.00", "还款")]
    case_id, _ = _read(client, make_case, None, body=_titled(
        "账单日：每月5日 请使用本行储蓄卡还款", _book(A, movements, owed=True)))
    assert _money_flows(client, case_id) == _flows(A, movements)


def test_minus_payments_beside_balances_printed_before_each_posting_are_payments(client, make_case):
    movements = [item for amount in ("500.00", "820.00", "310.00", "275.00", "64.00")
                 for item in (("in", amount, "货款"), ("out", amount, "转账"))]
    rows = _book(A, movements)
    before = ["1000.00", *(row[5] for row in rows[:-1])]
    for row, balance in zip(rows, before):
        row[5] = balance
        if row[4] == FLAG["out"]:
            row[3] = "-" + row[3]
    case_id, _ = _read(client, make_case, rows)
    assert _money_flows(client, case_id) == _flows(A, movements)


ONE_FLAG = [("in", "300.00", ""), ("out", "20.00", ""), ("in", "7.00", ""), ("out", "50.00", ""), ("out", "3.00", ""), ("in", "41.00", ""),
            ("out", "60.00", ""), ("in", "15.00", ""), ("out", "11.00", ""), ("in", "80.00", ""),
            ("out", "25.00", ""), ("in", "9.00", "")]


@pytest.mark.parametrize("flag", ["in", "out"])
@pytest.mark.parametrize("missing", [(), (4,)])
def test_a_flag_that_never_changes_leaves_the_direction_to_the_balances(client, make_case, flag, missing):
    """Every row says 进 while the balance rises and falls by the rows' own amounts: the proved rows follow it, the
    others count as written with a question, and none is held."""
    rows = [[*row[:4], FLAG[flag], *row[5:]] for row in _book(A, ONE_FLAG)]
    for place in missing:
        rows[place][5] = ""
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == []
    # The first row has no balance before it, a blank one and the row below it have none on one side.
    unproved = {0, *missing, *(place + 1 for place in missing)}
    read = [(flag if place in unproved else way, amount, text) for place, (way, amount, text) in enumerate(ONE_FLAG)]
    assert _money_flows(client, case_id) == _flows(A, read)
    # Nothing tells a deposit from a debt here, whose rows would all be the other way: each row turned asks.
    turned = {place for place, (way, _, _) in enumerate(ONE_FLAG) if way != flag and place not in unproved}
    assert set(_asked(records)) == {place + 2 for place in unproved | turned}


def test_one_flag_in_an_export_of_one_side_stands(client, make_case):
    """The payments out are left out: the balances of the rest close with nothing, and 进 is what they are."""
    rows = [row for row in _book(A, ONE_FLAG * 2) if row[4] == "进"]
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and {payee for _, payee, _ in _money_flows(client, case_id)} == {A}


@pytest.mark.parametrize("flag,moves", [
    # Wages in two halves, moved on whole each month: the payment out of both is not in the export, the interest is.
    ("进", [step for month in range(9) for step in (5000, -10000, 5000, *((8.25 + month,) if month % 3 == 2 else ()))]),
    # Each sum comes in whole, unseen, and goes out in two halves.
    ("出", [step for amount in (100, 230, 310, 470, 590, 610, 730) for step in (2 * amount, -amount, -amount)])])
def test_halves_of_a_sum_left_out_never_turn_an_export_of_one_side(client, make_case, flag, moves):
    balance, rows = Decimal(20000), []
    for number, move in enumerate(moves):
        balance += Decimal(str(move))
        if (move > 0) == (flag == "进"):
            rows.append([f"{datetime(2030, 1, 1, 9) + timedelta(days=9 * number):%Y-%m-%d %H:%M:%S}", A, B, f"{abs(move):.2f}", flag,
                         f"{balance:.2f}", "CNY", "结息" if move % 1 else ""])
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and {payee for _, payee, _ in _money_flows(client, case_id)} == {A if flag == "进" else B}


# 18 postings, 9 in and 8 out after the first; the amounts out are three, one of them come in too.
FEW_TURNED = (200, 500, -700, 500, -700, 500, -300, 1000, -200, 200, -300, 1000, -700, 500, 1000, -200, 1000, -300)


@pytest.mark.parametrize("flag", ["in", "out"])
@pytest.mark.parametrize("printed", ["by time", "upwards", "mixed"])
@pytest.mark.parametrize("title", ["", "信用卡账单明细"])
def test_one_flag_over_few_amounts_follows_balances_that_all_close(client, make_case, flag, printed, title):
    """Every row has a time of its own and every balance closes: two amounts no agreeing row has are enough."""
    balance, rows, owed = Decimal(20000), [], bool(title)
    for number, move in enumerate(FEW_TURNED):
        move = move if (flag == "in") != owed else -move
        balance += move
        rows.append([f"2030-01-{number + 1:02d} 09:{number:02d}:00", A, B, f"{abs(move)}.00", FLAG[flag], f"{balance:.2f}", "CNY", ""])
    ways = [flag, *(flag if move > 0 else OTHER[flag] for move in FEW_TURNED[1:])]
    assert (ways[1:].count(flag), ways.count(OTHER[flag])) == (9, 8)
    order = {"by time": range(18), "upwards": range(17, -1, -1),
             "mixed": [*range(0, 18, 2), *range(17, 0, -2)]}[printed]
    body = _csv([title], [HEADERS, *(rows[at] for at in order)]) if title else _csv(HEADERS, [rows[at] for at in order])
    case_id, records = _read(client, make_case, rows, body=body)
    assert _undecided(records) == []
    assert _money_flows(client, case_id) == _flows(A, [(way, row[3], "") for way, row in zip(ways, rows)])
    turned = {place + (3 if title else 2) for place, at in enumerate(order) if ways[at] != flag}
    assert _asked(records) if title else turned <= set(_asked(records))


@pytest.mark.parametrize("flag", ["in", "out"])
@pytest.mark.parametrize("word", ["冲正", "撤销"])
def test_a_reversal_of_one_flag_over_repeated_amounts_follows_its_balance(client, make_case, flag, word):
    """The amounts turned are too few to read the ledger by, but a reversal no original is found for has its own way."""
    balance, rows, sign = Decimal(20000), [], 1 if flag == "in" else -1
    for number, move in enumerate((700, 300, 200, -310, 700, -700, -200, -300, 500)):
        balance += sign * move
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{abs(move)}.00", FLAG[flag], f"{balance:.2f}", "CNY",
                     word if number == 3 else ""])
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and _asked(records)
    assert ((A, B, "310.00") if flag == "in" else (B, A, "310.00")) in _money_flows(client, case_id)


def test_two_rows_against_one_flag_do_not_turn_an_export_of_one_side(client, make_case):
    """Two payments of twice the next sum are left out, and every balance still closes."""
    balance, rows = Decimal(20000), []
    for number, move in enumerate((5000, 8000, -300, 6000, -150, 7000)):
        balance += move
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{abs(move)}.00", "进", f"{balance:.2f}", "CNY", ""])
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and {payee for _, payee, _ in _money_flows(client, case_id)} == {A} and _asked(records)


@pytest.mark.parametrize("gap", ["a missing row", "one time for two"])
def test_one_flag_over_few_amounts_with_an_open_step_counts_as_written(client, make_case, gap):
    balance, rows = Decimal(20000), []
    for number, move in enumerate(FEW_TURNED):
        balance += move + 7777 * (gap == "a missing row" and number == 9)
        rows.append([f"2030-01-{number + (gap != 'one time for two' or number != 9):02d} 09:00:00", A, B, f"{abs(move)}.00", "进",
                     f"{balance:.2f}", "CNY", ""])
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and {payee for _, payee, _ in _money_flows(client, case_id)} == {A} and _asked(records)


def test_a_minus_no_balance_reaches_counts_as_its_constant_flag(client, make_case):
    rows = [[*row[:4], "出", *row[5:]] for row in _book(A, ONE_FLAG)]
    rows[-2][3], rows[-2][5] = "-25.00", ""
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and (A, B, "25.00") in _money_flows(client, case_id) and len(rows) in _asked(records)


@pytest.mark.parametrize("flag", ["进", "出"])
@pytest.mark.parametrize("moves,gaps", [
    ([500, -200, 200, -100, 100, -500, 500, -200, -200, 100, -100, -500, 200, 500, -100, 500, -500, -200], {7, 10, 13, 17}),
    # Read upwards the sums close too, so hardly a row proves its direction.
    ([500, -200, 200, 100, -100, 500, -500, 200, -300, 100, -200, 500, 300, -300, -100, 200, -500, 100], {8, 10, 14, 16}),
])
def test_a_constant_flag_over_round_sums_with_rows_left_out_is_never_silent(client, make_case, flag, moves, gaps):
    """The same few sums both ways, and rows whose balances close with nothing: as written, and asked about."""
    balance, rows = Decimal(20000), []
    for number, move in enumerate(moves):
        balance += move + 7777 * (number in gaps)
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{abs(move)}.00", flag, f"{balance:.2f}", "CNY", ""])
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and len(_money_flows(client, case_id)) == len(rows) and _asked(records)


@pytest.mark.parametrize("flag", ["进", "出"])
@pytest.mark.parametrize("moves", [(300, -20, 7, -50, -3, 41, -60, 15, -11, -25, -33), (300, -20, 7, 50, -3, 41, -60, 15, 11, -25, 33)])
@pytest.mark.parametrize("paid", [-421, 88])
def test_a_reversal_under_a_constant_flag_still_takes_back_its_original(client, make_case, flag, moves, paid):
    """The flag of the original says nothing here: its balance shows the way it went, and the pair counts for neither."""
    book = [(move, "转账", number) for number, move in enumerate(moves)]
    book += [(paid, "转账", 77), (-paid, "冲正", 77), (9, "转账", 90)]
    balance, rows = Decimal(20000), []
    for number, (move, memo, code) in enumerate(book):
        balance += move
        rows.append([f"2030-01-{number + 1:02d} 10:00:00", A, f"62220099{code:02d}", f"{abs(move)}.00", flag,
                     f"{balance:.2f}", "CNY", memo, f"SN4410{code:02d}"])
    case_id, records = _read(client, make_case, rows, body=_csv([*HEADERS, "流水号"], rows))
    left = [row for row, item in records.items() if item["disposition"] != "imported"]
    assert left == [len(moves) + 2, len(moves) + 3] and _undecided(records) == []
    assert len(_money_flows(client, case_id)) == len(moves) + 1 and _asked(records)


@pytest.mark.parametrize("flag", ["in", "out"])
@pytest.mark.parametrize("title,words,read", [
    ("信用卡账单明细", ("", ""), "owed"), ("贷记卡交易明细", ("", ""), "owed"), ("信用卡账单明细", ("还款", "消费"), "owed"),
    # Words of a summary name no debt: the flags stand, and every row against them is asked about.
    ("", ("还款", "消费"), "flag"), ("", ("", ""), "held")])
def test_a_constant_flag_in_a_debt_is_never_quietly_read_as_a_deposit(client, make_case, flag, title, words, read):
    moves = [(way, amount, words[way == "out"]) for way, amount, _ in ONE_FLAG]
    rows = [[*row[:4], FLAG[flag], *row[5:]] for row in _book(A, moves, start="5000.00", owed=True)]
    case_id, records = _read(client, make_case, rows, body=_csv([title], [HEADERS, *rows]) if title else None)
    first = 3 if title else 2
    # The first row has no balance before it.
    ways = [flag, *({"owed": way, "flag": flag, "held": OTHER[way]}[read] for way, _, _ in moves[1:])]
    assert _undecided(records) == []
    assert _money_flows(client, case_id) == _flows(A, [(way, amount, text) for way, (_, amount, text) in zip(ways, moves)])
    asked = set(_asked(records))
    if read == "owed":
        turned = next(place for place, way in enumerate(ways) if way != flag)
        assert asked == {first, first + turned}
    else:
        # The last row closes the page: read upwards it proves nothing, and only a turned row is asked there.
        wrong = {place for place, (way, _, _) in enumerate(moves) if 0 < place < len(moves) - (read == "flag") and OTHER[way] != flag}
        assert wrong <= {row - first for row in asked}


@pytest.mark.parametrize("flag", ["进", "出"])
@pytest.mark.parametrize("note", ["信用卡自动还款：已开通", "关联信用卡：无", "客服：信用卡请拨打热线", "自动还款：未开通"])
def test_a_note_about_a_card_titles_no_debt(client, make_case, flag, note):
    """A deposit whose page mentions a card is no card's bill: the flags stand, and each row against them is asked."""
    rows = [[*row[:4], flag, *row[5:]] for row in _book(A, ONE_FLAG, start="5000.00")]
    case_id, records = _read(client, make_case, rows, body=_csv(["活期账户交易明细"], [[note], HEADERS, *rows]))
    ways = {payer == A for payer, _, _ in _money_flows(client, case_id)}
    asked = {row - 4 for row in _asked(records)}
    wrong = {place for place, (way, _, _) in enumerate(ONE_FLAG) if 0 < place < len(ONE_FLAG) - 1 and FLAG[way] != flag}
    assert _undecided(records) == [] and wrong <= asked and ways


@pytest.mark.parametrize("flag,moves,minus", [
    # A month of purchases with one repayment, written 进 throughout, or repayments with one purchase, all 出.
    ("进", (300, 57, -200, 41, 60, 11, 25, 130, 19), False), ("出", (-300, -57, 200, -41, -60, -11, -25, -130, -19), False),
    # The money back is written with a minus.
    ("进", (300, 57, -200, 41, 60, -15, 11, 25, -9, 130, 19), True), ("出", (300, 57, -200, 41, 60, -15, 11, 25, -9, 130, 19), True)])
def test_a_card_titled_bill_with_one_flag_reads_its_balance_as_owed(client, make_case, flag, moves, minus):
    balance, rows, true = Decimal(5000), [], []
    for number, move in enumerate(moves):
        balance += move
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{move if minus else abs(move)}.00", flag, f"{balance:.2f}", "CNY", ""])
        true.append(("out" if move > 0 else "in", f"{abs(move)}.00", ""))
    # The first row has no balance before it.
    true[0] = ("in" if flag == "进" else "out", *true[0][1:])
    case_id, records = _read(client, make_case, rows, body=_csv(["信用卡账单明细"], [HEADERS, *rows]))
    assert _undecided(records) == [] and _money_flows(client, case_id) == _flows(A, true)
    assert _asked(records) or flag == "出" and minus


def test_purchases_alone_flagged_in_on_a_card_are_asked_about(client, make_case):
    rows = [[*row[:4], "进", *row[5:]] for row in _book(A, [("out", f"{n}.00", "") for n in (30, 57, 41, 60, 11)], start="5000.00", owed=True)]
    case_id, records = _read(client, make_case, rows, body=_csv(["信用卡账单明细"], [HEADERS, *rows]))
    assert _undecided(records) == [] and len(_money_flows(client, case_id)) == len(rows) and _asked(records)


@pytest.mark.parametrize("title,flag,moves", [
    # Fourteen purchases rightly 出 and one repayment, or the other way round, on a card's bill.
    ("信用卡账单明细", "出", (300, 57, 41, -200, 60, 11, 25, 130, 19, 72, 88, 14, 9, 33, 47)),
    ("信用卡账单明细", "进", (-300, -57, -41, 200, -60, -11, -25, -130, -19, -72, -88, -14, -9, -33, -47)),
    # A title no reader takes for a card's bill, or none: one row alone falls where the flag says 进.
    ("信用卡历史账单查询结果", "进", (300, 57, 41, -200, 60, 11, 25, 130, 19, 72, 88)),
    ("", "进", (300, 57, 41, -200, 60, 11, 25, 130, 19, 72, 88)), ("", "出", (-300, -57, -41, 200, -60, -11, -25, -130, -19))])
def test_one_row_against_a_constant_flag_is_never_silent(client, make_case, title, flag, moves):
    balance, rows = Decimal(5000), []
    for number, move in enumerate(moves):
        balance += move
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{abs(move)}.00", flag, f"{balance:.2f}", "CNY", ""])
    case_id, records = _read(client, make_case, rows, body=_csv([title], [HEADERS, *rows]) if title else None)
    assert _undecided(records) == [] and _asked(records) == [3 + 3 if title else 3 + 2]
    assert len(_money_flows(client, case_id)) == len(rows)


@pytest.mark.parametrize("word", ["退款", "退货", "冲正"])
@pytest.mark.parametrize("title", ["", "信用卡账单明细"])
def test_a_refund_the_constant_flag_reads_the_wrong_way_is_asked_about(client, make_case, title, word):
    """Purchases and one refund, all written 出: the refund counts as written, the balance says it came back."""
    balance, rows = Decimal(9000), []
    for number, amount in enumerate((300, 57, 41, 60, 11, 25, 130, 19, 72, 88)):
        back = number == 4
        balance += amount if back != bool(title) else -amount
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{amount}.00", "出", f"{balance:.2f}", "CNY", word if back else "消费"])
    case_id, records = _read(client, make_case, rows, body=_csv([title], [HEADERS, *rows]) if title else None)
    assert _undecided(records) == [] and len(_money_flows(client, case_id)) == len(rows)
    # A reversal in a deposit is read by its balance, so nothing is left to ask.
    read = word == "冲正" and not title
    assert ((B, A, "11.00") in _money_flows(client, case_id)) == read
    assert _asked(records) == ([] if read else [6 + bool(title)])


@pytest.mark.parametrize("flag,amounts,balances,asked", [
    # Both balances that can be compared run against the flag, whichever way the page is read.
    ("进", (100, 200, 300), (5000, 4800, 4500), True), ("出", (100, 200, 300), (5000, 5200, 5500), True),
    # From the last row back to the first every balance follows the flag: the order printed, not the flag.
    ("进", (100, 100, 300), (5000, 4900, 4800), False), ("出", (100, 100, 300), (5000, 5100, 5200), False),
    # One of them does not.
    ("进", (100, 100, 300), (5000, 4900, 4600), True)])
@pytest.mark.parametrize("clock", ["", " 09:00:00"])
def test_three_rows_against_their_flag_are_asked_about_unless_printed_latest_first(
        client, make_case, flag, amounts, balances, asked, clock):
    rows = [[f"2030-01-{number + 1:02d}{clock}", A, B, f"{amount}.00", flag, f"{balance}.00", "CNY", ""]
            for number, (amount, balance) in enumerate(zip(amounts, balances))]
    case_id, records = _read(client, make_case, rows)
    assert _undecided(records) == [] and _money_flows(client, case_id) == _flows(
        A, [("in" if flag == "进" else "out", f"{amount}.00", "") for amount in amounts])
    assert bool(_asked(records)) == asked


@pytest.mark.parametrize("word", ["退款", "转账"])
@pytest.mark.parametrize("flag", ["进", "出"])
def test_a_row_its_own_two_balances_turn_keeps_their_direction_and_asks(client, make_case, flag, word):
    headers = [*HEADERS[:5], "交易前账面余额", "交易后账面余额", *HEADERS[6:]]
    balance, rows, sign = Decimal(9000), [], 1 if flag == "进" else -1
    for number, amount in enumerate((300, 57, 41, 60, 11, 25, 130, 19, 72, 88, 31, 44)):
        before, balance = balance, balance + (-sign if number == 4 else sign) * amount
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{amount}.00", flag, f"{before:.2f}", f"{balance:.2f}", "CNY",
                     word if number == 4 else "转账"])
    case_id, records = _read(client, make_case, rows, body=_csv(headers, rows))
    back = (A, B, "11.00") if flag == "进" else (B, A, "11.00")
    assert _undecided(records) == [] and back in _money_flows(client, case_id) and _asked(records) == [6]


@pytest.mark.parametrize("flag", ["进", "出"])
@pytest.mark.parametrize("right,wrong,turned", [(0, 1, 0), (0, 2, 0), (1, 1, 0), (2, 2, 0), (2, 1, 1), (3, 2, 2)])
def test_rows_are_turned_only_where_more_rows_of_their_book_bear_the_flag_out(client, make_case, flag, right, wrong, turned):
    # A loan, or two columns exchanged, denies every flag of a short book too.
    headers = [*HEADERS[:5], "交易前账面余额", "交易后账面余额", *HEADERS[6:]]
    balance, rows, sign = Decimal(9000), [], 1 if flag == "进" else -1
    for number, amount in enumerate((300, 57, 41, 60, 11)[:right + wrong]):
        before, balance = balance, balance + (sign if number < right else -sign) * amount
        rows.append([f"2030-01-{number + 1:02d} 09:00:00", A, B, f"{amount}.00", flag, f"{before:.2f}", f"{balance:.2f}", "CNY", "转账"])
    case_id, records = _read(client, make_case, rows, body=_csv(headers, rows))
    against = {(B, A) if flag == "进" else (A, B)}
    flows = _money_flows(client, case_id)
    assert sum((payer, payee) not in against for payer, payee, _ in flows) == turned, (flows, _undecided(records))
    assert turned == 0 or len(_asked(records)) == turned


@pytest.mark.parametrize("flag,way", [("出", "out"), ("进", "in")])
def test_a_card_titled_bill_with_a_row_without_a_time_is_read(client, make_case, flag, way):
    moves = [(way, f"{amount}.00", "") for amount in (300, 57, 41, 60, 11, 25, 130, 19)]
    rows = _book(A, moves, start="5000.00", owed=True)
    assert {row[4] for row in rows} == {flag}
    rows[4][0] = ""
    case_id, records = _read(client, make_case, rows, body=_csv(["信用卡账单明细"], [HEADERS, *rows]))
    # The row without a time waits or counts as before; the others are read.
    assert set(_flows(A, moves[:4] + moves[5:])) <= set(_money_flows(client, case_id)) <= set(_flows(A, moves))


@pytest.mark.parametrize("word", ["冲正", "撤销"])
@pytest.mark.parametrize("flag", ["进", "出"])
@pytest.mark.parametrize("both", [False, True])
def test_a_reversal_in_a_loan_with_one_flag_keeps_the_direction_of_its_balance(client, make_case, flag, word, both):
    headers = [*HEADERS[:5], "交易前账面余额", "交易后账面余额", *HEADERS[6:]] if both else HEADERS
    balance, rows, sign = Decimal(9000), [], 1 if flag == "出" else -1
    for number, amount in enumerate((300, 57, 41, 60, 11, 25, 130, 19)):
        before, balance = balance, balance + (-sign if number == 4 else sign) * amount
        rows.append([f"2030-01-{number + 1:02d} 10:00:00", A, B, f"{amount}.00", flag, *([f"{before:.2f}"] if both else []),
                     f"{balance:.2f}", "CNY", word if number == 4 else "转账"])
    case_id, records = _read(client, make_case, rows, body=_csv(["贷款账户交易明细"], [headers, *rows]))
    back = (B, A, "11.00") if flag == "出" else (A, B, "11.00")
    assert _undecided(records) == [] and back in _money_flows(client, case_id) and len(_money_flows(client, case_id)) == len(rows)
