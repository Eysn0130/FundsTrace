"""A reversal among the rows of one second, one printed twice, and one with several equal payments (2026-12-27).

Whatever is expected here follows from the balances or the numbers the rows write, never from what the program answers."""
import itertools
import random

import pytest

from app import db, source_ledger
from test_amount_direction_rules import _csv, _import, _money_flows
from test_case_reversals import _dots
from test_table_cancellations import source, transaction

HEAD = ["交易账号", "交易时间", "交易金额", "交易余额", "收付标志", "交易对手账卡号", "对手户名", "摘要说明", "交易流水号", "日志号",
        "交易类型", "交易是否成功", "币种"]
OWN = "6200000000000001"
PARTIES = {"甲": "6200000000000009", "乙": "6200000000000002", "丙": "6200000000000003", "": ""}


def _row(clock, amount, balance, way, party, summary, number, kind=None):
    return [OWN, f"2025-03-01 {clock}", amount, balance, way, PARTIES[party], party, summary, f"S{number}", f"L{number}",
            kind or ("冲正" if "冲正" in summary else "消费"), "成功", "CNY"]


FIRST = _row("09:00:00", "500.00", "1500.00", "进", "甲", "转入", 100, "转账")
IN = (PARTIES["甲"], OWN, "500.00")


def _load(client, cid, *files):
    for number, rows in enumerate(files):
        _import(client, cid, f"{number}.csv", _csv(HEAD, rows))


def _asked(cid):
    """The rows of the case that count and bear the question, by the number each writes."""
    flows = [row["id"] for row in db.q_raw("select id from effective_flows where case_id=?", [int(cid)])]
    marked = [int(flow) for flow in source_ledger.reversal_suspects(int(cid), flows)]
    return sorted(row["trade_no"] for row in db.q_raw(
        "select trade_no from effective_flows where case_id=? and id in (select unnest(?::bigint[]))", [int(cid), marked]))


def _notes(cid):
    return [source_ledger.direction_question_note(int(cid), row["id"]) for row in db.q_raw(
        "select id from effective_flows where case_id=? order by id", [int(cid)])]


# 1500 - 30 = 1470, - 100 = 1370, + 30 = 1400, + 100 = 1500, and 11:05 goes on from 1500: the one order of the second.
SECOND = [_row("10:00:00", "100.00", "1500.00", "出", "乙", "冲正消费", 101), _row("10:00:00", "30.00", "1470.00", "出", "丙", "消费", 102),
          _row("10:00:00", "100.00", "1370.00", "出", "乙", "消费", 103), _row("10:00:00", "30.00", "1400.00", "出", "丙", "冲正消费", 104)]
LATER = _row("11:05:00", "100.00", "1400.00", "出", "乙", "消费", 105)


@pytest.mark.parametrize("order", list(itertools.permutations(range(4)))[::3])
@pytest.mark.parametrize("named", (True, False))
def test_the_balances_of_one_second_say_which_row_was_first_not_the_page(client, make_case, order, named):
    cid, rows = make_case("同秒冲正"), [FIRST, *(SECOND[index] for index in order), LATER]
    if not named:
        rows = [[*row[:5], "", "", *row[7:]] if row[6] == "乙" else row for row in rows]
    _load(client, cid, rows)
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"] if named else "", "100.00"), IN]
    assert _asked(cid) == []


@pytest.mark.parametrize("files", list(itertools.permutations(([FIRST, *SECOND[:2]], [*SECOND[2:], LATER]))))
def test_a_second_printed_over_two_files_is_read_the_same(client, make_case, files):
    cid = make_case("同秒冲正分两份")
    _load(client, cid, *files)
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"], "100.00"), IN] and _asked(cid) == []


def test_balances_that_allow_no_order_leave_the_page_to_speak(client, make_case):
    cid = make_case("同秒冲正对不上")
    _load(client, cid, [FIRST, _row("10:00:00", "100.00", "1370.00", "出", "乙", "冲正消费", 101),
                        _row("10:00:00", "30.00", "1470.00", "出", "丙", "消费", 102),
                        _row("10:00:00", "100.00", "1290.00", "出", "乙", "消费", 103)])
    assert "S101" in _asked(cid) and len(_money_flows(client, cid)) == 4


PAID, BACK = _row("10:00:00", "100.00", "1400.00", "出", "乙", "消费", 301), _row("10:01:00", "100.00", "1500.00", "出", "乙", "冲正消费", 302)
SPENT = _row("12:00:00", "20.00", "1480.00", "出", "丙", "消费", 303)


@pytest.mark.parametrize("rows", ([FIRST, PAID, BACK, SPENT, BACK], [FIRST, PAID, BACK, SPENT, PAID], [FIRST, PAID, BACK, SPENT, PAID, BACK],
                                  [BACK, FIRST, PAID, BACK, SPENT], [FIRST, PAID, BACK, SPENT, BACK, BACK]))
def test_a_second_print_of_a_paired_row_goes_out_with_the_pair(client, make_case, rows):
    cid = make_case("冲正印两遍")
    _load(client, cid, rows)
    assert _money_flows(client, cid) == [(OWN, PARTIES["丙"], "20.00"), IN] and _asked(cid) == []


BETWEEN = _row("10:00:30", "30.00", "1370.00", "出", "丙", "消费", 150)
BACK_LATER = _row("10:30:00", "100.00", "1470.00", "出", "乙", "冲正消费", 151)


# One row alike without a balance is no proven second print; a run of them is.
@pytest.mark.parametrize("again,balances", (([PAID], True), ([PAID, BETWEEN], True), ([PAID, BETWEEN], False)))
def test_the_first_print_of_a_payment_goes_out_where_the_reversal_follows_the_second(client, make_case, again, balances):
    cid, rows = make_case("付款印两遍后冲正"), [FIRST, PAID, BETWEEN, *again, BACK_LATER]
    _load(client, cid, [row if balances else [*row[:3], "", *row[4:]] for row in rows])
    assert _money_flows(client, cid)[-1] == IN and all(payee != PARTIES["乙"] for _, payee, _ in _money_flows(client, cid))
    assert _asked(cid) == []


def test_of_two_payments_printed_twice_one_is_left(client, make_case):
    cid, (first, one, two, back) = make_case("两笔各印两遍"), _several()
    _load(client, cid, [first, one, two, one, two, back])
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"], "100.00"), IN] and _asked(cid) == ["S201"]


@pytest.mark.parametrize("name", ("rows.zip", "rows.csv"))
@pytest.mark.parametrize("number", ("SYN-REVERSAL1", "SYN-PAID1"))
@pytest.mark.parametrize("again", ((1,), (2,), (1, 2)))
def test_a_second_print_goes_out_in_the_registered_layout(client, make_case, name, number, again):
    cid = make_case("三十二列印两遍")
    rows = [transaction(), transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "10.00", "交易余额": "90.00", "交易流水号": "SYN-PAID1"}),
            transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-10.00", "交易余额": "100.00", "摘要说明": "冲正", "交易流水号": number}),
            transaction(**{"交易时间": "2026-01-01 10:05:00", "交易金额": "2.00", "交易余额": "98.00", "交易流水号": "SYN-SPENT1"})]
    payload, package = source([*rows, *(rows[index] for index in again)])
    _import(client, cid, name, package if name.endswith("zip") else payload)
    assert [amount for *_, amount in _money_flows(client, cid)] == ["1.00", "2.00"]
    assert source_ledger.reversal_counts(int(cid))["possible_reversal"] == 0


@pytest.mark.parametrize("files", list(itertools.permutations(([FIRST, PAID, SPENT], [BACK, SPENT, BACK]))))
def test_a_second_print_goes_out_where_the_payment_is_in_another_file(client, make_case, files):
    cid = make_case("冲正印两遍跨文件")
    _load(client, cid, *files)
    assert _money_flows(client, cid) == [(OWN, PARTIES["丙"], "20.00"), IN] and _asked(cid) == []


def _several(party="乙", summary="冲正消费", balance="1350.00", first="乙", number=203):
    return [FIRST, _row("10:00:00", "100.00", "1400.00", "出", first, "消费", 201), _row("10:20:00", "100.00", "1300.00", "出", party, "消费", 202),
            _row("10:25:00", "100.00", balance, "出", party, summary, number)]


def test_the_payment_a_reversal_did_not_take_is_asked_about(client, make_case):
    cid = make_case("两笔同额一笔冲正")
    _load(client, cid, _several())
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"], "100.00"), IN]
    assert _asked(cid) == ["S201"] and _dots(client, cid) == 1
    assert any("第 5 行冲正没有写明冲正哪一笔" in (note or "") for note in _notes(cid))


def test_a_payment_without_a_party_is_asked_about_in_its_detail_and_in_exports(client, make_case):
    cid = make_case("两笔同额无对方")
    _load(client, cid, _several("", first=""))
    assert _money_flows(client, cid) == [(OWN, "", "100.00"), IN] and _asked(cid) == ["S201"]
    assert any("第 5 行冲正没有写明冲正哪一笔" in (note or "") for note in _notes(cid))
    assert "本案 1 条记录可能为冲正" in source_ledger.question_export_note(int(cid))


@pytest.mark.parametrize("rows,left", (
    (_several(summary="冲正消费，原交易流水号S201"), "S202"), (_several(balance="1400.00"), "S201"), (_several(first="丙"), "S201")),
    ids=["the text names the number", "the balance is the one before the nearest", "the other is to another party"])
def test_nothing_is_asked_where_the_rows_say_which_payment_came_back(client, make_case, rows, left):
    cid = make_case("两笔同额能定")
    _load(client, cid, rows)
    assert _asked(cid) == []
    assert [row["trade_no"] for row in db.q_raw("select trade_no from effective_flows where case_id=? and amount=100",
                                                [int(cid)])] == [left]


def test_nothing_is_asked_where_both_payments_came_back(client, make_case):
    cid = make_case("两笔两冲正")
    _load(client, cid, [*_several(), _row("10:30:00", "100.00", "1450.00", "出", "乙", "冲正消费", 204)])
    assert _money_flows(client, cid) == [IN] and _asked(cid) == []


def test_nothing_is_asked_of_two_payments_of_one_second(client, make_case):
    cid = make_case("同秒两笔同额")
    _load(client, cid, [FIRST, _row("10:20:00", "100.00", "1400.00", "出", "乙", "消费", 201), _row("10:20:00", "100.00", "1300.00", "出", "乙", "消费", 202),
                        _row("10:25:00", "100.00", "1350.00", "出", "乙", "冲正消费", 203)])
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"], "100.00"), IN] and _asked(cid) == []


@pytest.mark.parametrize("files", list(itertools.permutations(("paid", "back"))))
def test_the_choice_is_asked_over_two_files_and_goes_with_the_reversal(client, make_case, files):
    cid, rows = make_case("两笔同额跨文件"), _several()
    held = {"paid": rows[:3], "back": rows[3:]}
    _load(client, cid, *(held[name] for name in files))
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"], "100.00"), IN] and _asked(cid) == ["S201"]
    assert any("冲正没有写明冲正哪一笔" in (note or "") for note in _notes(cid))


def _on(day, row):
    return [row[0], row[1].replace("2025-03-01", f"2025-{day}"), *row[2:]]


def _busy(seed):
    """A payment of 100.00, its reversal, another pair and one to five payments of one second, in one true order whose
    balances run on, printed in another with the reversal above its payment. (rows, the amounts that stay)."""
    draw = random.Random(seed)
    lone = [("乙", 100, "消费"), ("乙", -100, "冲正消费")]
    pair = [("丙", 55, "消费"), ("丙", -55, "冲正消费")]
    others = [("甲", amount, "消费") for amount in (11, 18, 25, 32, 39)[:draw.choice((2, 3, 4, 5))]]
    waiting, order, balance = [lone, pair, *([other] for other in others)], [], 1430
    while any(waiting):
        order.append(draw.choice([line for line in waiting if line]).pop(0))
    rows = []
    for number, (party, amount, summary) in enumerate(order, 200):
        balance -= amount
        rows.append(_row("10:00:00", f"{abs(amount)}.00", f"{balance}.00", "出", party, summary, number))
    draw.shuffle(rows)
    paid, back = (next(at for at, row in enumerate(rows) if row[6] == "乙" and ("冲正" in row[7]) == worded) for worded in (False, True))
    if paid < back:
        rows[paid], rows[back] = rows[back], rows[paid]
    return ([FIRST, _row("09:30:00", "70.00", "1430.00", "出", "丙", "消费", 150), *rows,
             _row("11:00:00", "5.00", f"{balance - 5}.00", "出", "甲", "消费", 400)], sorted(["500.00", "70.00", "5.00", *(f"{amount}.00" for _, amount, _ in others)]))


# 5, 10, 12, 29, 33 stood in seconds of more than six rows; in 19, 22 and 38 a row beside the pair on the page spoke against it.
@pytest.mark.parametrize("seed", (5, 10, 12, 19, 22, 29, 33, 38, *range(100, 112)))
def test_the_order_is_found_among_the_other_rows_of_a_busy_second(client, make_case, seed):
    (rows, left), cid = _busy(seed), make_case("一秒多笔")
    _load(client, cid, rows)
    assert sorted(amount for *_, amount in _money_flows(client, cid)) == left and _asked(cid) == []


def test_a_reversal_that_moved_first_among_many_rows_stays_and_is_asked(client, make_case):
    """1430 + 100 = 1530 is the only way into the second: the money came in before the equal payment went out."""
    rows, balance = [], 1430
    for number, (party, amount, summary) in enumerate((("乙", -100, "冲正消费"), ("甲", 11, "消费"), ("甲", 18, "消费"), ("甲", 25, "消费"),
                                                       ("甲", 32, "消费"), ("甲", 39, "消费"), ("乙", 100, "消费")), 200):
        balance -= amount
        rows.append(_row("10:00:00", f"{abs(amount)}.00", f"{balance}.00", "出", party, summary, number))
    cid = make_case("一秒多笔先冲正")
    _load(client, cid, [FIRST, _row("09:30:00", "70.00", "1430.00", "出", "丙", "消费", 150), rows[2], rows[6], rows[0], *rows[3:6], rows[1]])
    assert [amount for *_, amount in _money_flows(client, cid)].count("100.00") == 2 and _asked(cid) == ["S200"]


@pytest.mark.parametrize("day,asked", (("02-28", ["S201"]), ("02-23", ["S201"]), ("02-20", [])))
def test_an_equal_payment_of_another_day_of_the_week_is_asked_about(client, make_case, day, asked):
    """The reversal follows its payment within two seconds, and its balance goes back past neither."""
    cid = make_case("他日同额")
    _load(client, cid, [_on("02-10", FIRST), _on(day, _row("10:00:00", "100.00", "1400.00", "出", "乙", "消费", 201)),
                        _row("10:20:00", "100.00", "1300.00", "出", "乙", "消费", 202), _row("10:20:02", "100.00", "1350.00", "出", "乙", "冲正消费", 203)])
    assert _money_flows(client, cid) == [(OWN, PARTIES["乙"], "100.00"), IN] and _asked(cid) == asked


@pytest.mark.parametrize("summary,balance,party", (("冲正消费，原交易流水号S202", "1350.00", "乙"), ("冲正消费", "1400.00", "乙"), ("冲正消费", "1350.00", "丙")),
                         ids=["the text names the number", "the balance goes back past the one taken", "the other is to another party"])
def test_another_day_is_not_asked_about_where_the_rows_say_which(client, make_case, summary, balance, party):
    cid = make_case("他日同额能定")
    _load(client, cid, [_on("02-10", FIRST), _on("02-28", _row("10:00:00", "100.00", "1400.00", "出", party, "消费", 201)),
                        _row("10:20:00", "100.00", "1300.00", "出", "乙", "消费", 202), _row("10:20:02", "100.00", balance, "出", "乙", summary, 203)])
    assert _asked(cid) == [] and [row["trade_no"] for row in db.q_raw(
        "select trade_no from effective_flows where case_id=? and amount=100", [int(cid)])] == ["S201"]


# 1300 - 100 = 1200, - 100 = 1100, + 100 = 1200: the reversal came last and goes back past the one taken. The others follow from nothing.
@pytest.mark.parametrize("balances,asked", ((("1200.00", "1200.00", "1100.00"), []), (("1950.00", "1290.00", "1177.00"), ["S201"])))
def test_a_payment_of_the_same_second_goes_before_one_hours_earlier(client, make_case, balances, asked):
    cid, (back, one, two) = make_case("同秒优先"), balances
    _load(client, cid, [_on("02-28", FIRST), _row("05:40:00", "100.00", "1400.00", "出", "乙", "消费", 201), _row("09:00:00", "100.00", "1300.00", "出", "丙", "消费", 202),
                        _row("10:00:00", "100.00", back, "出", "乙", "冲正消费", 203), _row("10:00:00", "100.00", one, "出", "乙", "消费", 204),
                        _row("10:00:00", "100.00", two, "出", "乙", "消费", 205)])
    left = [row["trade_no"] for row in db.q_raw("select trade_no from effective_flows where case_id=? and amount=100 order by trade_no", [int(cid)])]
    assert left in (["S201", "S202", "S204"], ["S201", "S202", "S205"]) and _asked(cid) == asked


def test_balances_that_put_the_second_payment_after_the_reversal_leave_the_earlier_one_taken(client, make_case):
    """1300 + 100 = 1400, then 1400 - 100 = 1300: in its second the reversal moved first."""
    cid = make_case("同秒在后")
    _load(client, cid, [_on("02-28", FIRST), _row("05:40:00", "100.00", "1400.00", "出", "乙", "消费", 201), _row("09:00:00", "100.00", "1300.00", "出", "丙", "消费", 202),
                        _row("10:00:00", "100.00", "1400.00", "出", "乙", "冲正消费", 203), _row("10:00:00", "100.00", "1300.00", "出", "乙", "消费", 204)])
    assert [row["trade_no"] for row in db.q_raw("select trade_no from effective_flows where case_id=? and amount=100 order by trade_no",
                                                [int(cid)])] == ["S202", "S204"] and _asked(cid) == []


@pytest.mark.parametrize("split", (0, 3))
@pytest.mark.parametrize("order", ((0, 1, 2), (1, 0, 2)))
def test_one_payment_and_two_like_reversals_of_a_second_leave_nothing(client, make_case, split, order):
    """1500 - 100 = 1400, + 100 = 1500, - 100 = 1400, + 100 = 1500: one of the two, whichever, takes the payment of its
    second back, and the other returns the balance exactly past the one to 丙 (ruling of 2026-12-27)."""
    second = [_row("10:00:00", "100.00", "1400.00", "出", "乙", "消费", 201), _row("10:00:00", "100.00", "1500.00", "出", "乙", "冲正消费", 202),
              _row("10:00:00", "100.00", "1500.00", "出", "乙", "冲正消费", 203)]
    rows = [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *(second[at] for at in order), _row("11:00:00", "5.00", "1495.00", "出", "丙", "消费", 400)]
    cid = make_case("一笔两冲正")
    _load(client, cid, *([rows[:split], rows[split:]] if split else [rows]))
    left = [row["trade_no"] for row in db.q_raw("select trade_no from effective_flows where case_id=? and amount=100 order by trade_no", [int(cid)])]
    assert left == [] and _asked(cid) == []


@pytest.mark.parametrize("order", sorted(set(itertools.permutations((0, 1, 0, 1)))))
@pytest.mark.parametrize("number,others", ((201, 0), (202, 0), (202, 2)))
def test_a_pair_printed_twice_within_its_second_goes_out_whole(client, make_case, order, number, others):
    """Two prints of a payment and two of its reversal: no reversal takes back another print of itself."""
    paid, back = _row("10:00:00", "100.00", "1300.00", "出", "乙", "消费", 201), _row("10:00:00", "100.00", "1400.00", "出", "乙", "冲正消费", number)
    more = [_row("10:00:00", "11.00", "1389.00", "出", "甲", "消费", 301), _row("10:00:00", "18.00", "1371.00", "出", "甲", "消费", 302)][:others]
    second = [(paid, back)[at] for at in order]
    cid = make_case("一秒内成对印两遍")
    _load(client, cid, [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *second[:2], *more, *second[2:],
                        _row("11:00:00", "5.00", f"{1366 if others else 1395}.00", "出", "丙", "消费", 400)])
    assert all(payee != PARTIES["乙"] for _, payee, _ in _money_flows(client, cid)) and _asked(cid) == []


@pytest.mark.parametrize("order", list(itertools.permutations(range(4)))[1::6])
def test_two_reversals_of_one_number_in_a_second_do_not_take_each_other_back(client, make_case, order):
    """1400 - 100 = 1300, + 100 = 1400, - 11 = 1389, - 100 = 1289, + 100 = 1389: both payments came back."""
    pairs = [_row("10:00:00", "100.00", "1300.00", "出", "乙", "消费", 201), _row("10:00:00", "100.00", "1400.00", "出", "乙", "冲正消费", 209),
             _row("10:00:00", "100.00", "1289.00", "出", "乙", "消费", 202), _row("10:00:00", "100.00", "1389.00", "出", "乙", "冲正消费", 209)]
    cid = make_case("两冲正同号")
    _load(client, cid, [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *(pairs[at] for at in order),
                        _row("10:00:00", "11.00", "1389.00", "出", "甲", "消费", 301), _row("11:00:00", "5.00", "1384.00", "出", "丙", "消费", 400)])
    assert all(payee != PARTIES["乙"] for _, payee, _ in _money_flows(client, cid)) and _asked(cid) == []


@pytest.mark.parametrize("above", (False, True))
def test_a_written_off_row_is_taken_back_within_its_second(client, make_case, above):
    """1400 - 100 = 1300, + 100 = 1400: 冲账 names no payment here, and the 冲正 of the second takes it back."""
    rows = [_row("10:00:00", "100.00", "1300.00", "出", "乙", "冲账", 201), _row("10:00:00", "100.00", "1400.00", "进", "乙", "冲正", 202)]
    cid = make_case("冲账被冲正")
    _load(client, cid, [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *(rows[::-1] if above else rows),
                        _row("11:00:00", "5.00", "1395.00", "出", "丙", "消费", 400)])
    assert all(PARTIES["乙"] not in ends[:2] for ends in _money_flows(client, cid))


@pytest.mark.parametrize("order", list(itertools.permutations(range(3))))
@pytest.mark.parametrize("after,back", (("1465.00", True), ("1365.00", False), ("900.00", True)))
def test_the_row_after_the_second_says_where_it_ended(client, make_case, order, after, back):
    """1500 - 30 = 1470, - 100 = 1370, + 100 = 1470. Next - 5 = 1465 goes on from the end and 900 from no row of the
    second, but 1365 only from the 1370 that the payment left: then the 100 never came back."""
    second = [_row("10:00:00", "30.00", "1470.00", "出", "丙", "消费", 101), _row("10:00:00", "100.00", "1370.00", "出", "乙", "消费", 102),
              _row("10:00:00", "100.00", "1470.00", "出", "乙", "冲正消费", 103)]
    cid = make_case("同秒之后")
    _load(client, cid, [FIRST, *(second[at] for at in order), _row("11:00:00", "5.00", after, "出", "丙", "消费", 104)])
    assert ((OWN, PARTIES["乙"], "100.00") not in _money_flows(client, cid)) is back


PAIR = [_row("10:00:00", "100.00", "1300.00", "出", "乙", "消费", 201), _row("10:00:00", "100.00", "1400.00", "出", "乙", "冲正消费", 202)]


@pytest.mark.parametrize("again", ((0, 1, 0), (0, 0, 1), (1, 0, 0), (0, 1, 1)))
def test_a_row_printed_again_does_not_end_its_second(client, make_case, again):
    """1400 - 100 = 1300, + 100 = 1400, - 5 = 1395: the third print moved nothing."""
    cid = make_case("同秒多印一行")
    _load(client, cid, [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *(PAIR[at] for at in again),
                        _row("11:00:00", "5.00", "1395.00", "出", "丙", "消费", 400)])
    assert all(payee != PARTIES["乙"] for _, payee, _ in _money_flows(client, cid)) and _asked(cid) == []


@pytest.mark.parametrize("again", ((0, 1, 1), (1, 0, 1), (1, 1, 0), (0, 0, 1, 1), (0, 1, 0, 1)))
def test_a_reversal_printed_again_takes_no_money_that_stayed_out(client, make_case, again):
    """1400 - 100 = 1300, and - 5 = 1295 goes on from there: the 100 never came back, however often its 冲正 is printed."""
    cid = make_case("同秒冲正多印一行")
    _load(client, cid, [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *(PAIR[at] for at in again),
                        _row("11:00:00", "5.00", "1295.00", "出", "丙", "消费", 400)])
    assert (OWN, PARTIES["乙"], "100.00") in _money_flows(client, cid)


def _dated(day, amount, balance, number):
    return [OWN, day, *_row("", amount, balance, "出", "丙", "消费", number)[2:]]


@pytest.mark.parametrize("rows,back", (
    # 1400 - 100 = 1300 of the day alone, then - 100 = 1200: the pair ended on 1400.
    ([_dated("2025-03-02", "100.00", "1300.00", 301), _dated("2025-03-03 09:00:00", "100.00", "1200.00", 302)], True),
    # 1300 - 5 = 1295: the second ended on what the payment left.
    ([_dated("2025-03-02", "5.00", "1295.00", 301)], False),
    ([_dated("2025-03-02", "5.00", "1295.00", 301), _dated("2025-03-03 09:00:00", "5.00", "1290.00", 302)], False)))
def test_a_row_of_the_day_alone_may_be_the_next(client, make_case, rows, back):
    cid = make_case("次日只写日期")
    _load(client, cid, [FIRST, _row("09:30:00", "100.00", "1400.00", "出", "丙", "消费", 150), *PAIR, *rows])
    assert ((OWN, PARTIES["乙"], "100.00") not in _money_flows(client, cid)) is back


@pytest.mark.parametrize("paid", list(itertools.permutations(range(3))))
@pytest.mark.parametrize("turned", (False, True))
def test_reversals_that_restore_the_balance_printed_last_moved_money(client, make_case, paid, turned):
    """1500 - 100 - 100 - 100 = 1200, then + 100 = 1300 and + 100 = 1400: one payment stays, whatever the page prints last."""
    first = [_row("10:00:00", "100.00", f"{1400 - 100 * at}.00", "出", "乙", "消费", 201 + at) for at in range(3)]
    back = [_row("10:00:01", "100.00", "1300.00", "出", "乙", "冲正消费", 211), _row("10:00:01", "100.00", "1400.00", "出", "乙", "冲正消费", 212)]
    cid = make_case("前一秒乱序")
    _load(client, cid, [FIRST, *(first[at] for at in paid), *(back[::-1] if turned else back),
                        _row("11:00:00", "5.00", "1395.00", "出", "丙", "消费", 400)])
    assert _money_flows(client, cid) == sorted([(OWN, PARTIES["乙"], "100.00"), (OWN, PARTIES["丙"], "5.00"), IN])
    assert _asked(cid) == []


@pytest.mark.parametrize("rows", (
    # 1500 - 30 = 1470, and a 冲正 of 100 leaves 1470: its payment stands in no row.
    [_row("10:00:00", "30.00", "1470.00", "出", "丙", "消费", 202)],
    # 1500 - 100 = 1400, + 100 = 1500 from another party: the second ended on 1500, where the 冲正 leaves it too.
    [_row("10:00:00", "100.00", "1400.00", "出", "乙", "消费", 201), _row("10:00:00", "100.00", "1500.00", "进", "丙", "转入", 202)]))
def test_a_reversal_whose_payment_is_missing_takes_no_other(client, make_case, rows):
    left = "1470.00" if len(rows) == 1 else "1500.00"
    paid = _row("09:30:00", "100.00", "1500.00", "出", "乙", "消费", 150)
    start = [_row("09:00:00", "500.00", "1600.00", "进", "甲", "转入", 100, "转账"), paid] if len(rows) == 1 else [FIRST]
    cid = make_case("冲正原付款缺失")
    _load(client, cid, [*start, *rows, _row("10:00:01", "100.00", left, "出", "乙", "冲正消费", 211),
                        _row("11:00:00", "5.00", f"{float(left) - 5:.2f}", "出", "丙", "消费", 400)])
    assert (OWN, PARTIES["乙"], "100.00") in _money_flows(client, cid) and _asked(cid) == ["S211"]
