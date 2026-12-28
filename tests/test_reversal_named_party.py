"""A written reversal that names the party of its payment takes that payment back, though an equal payment to another
party stands hours before it and rows between move the balance on.

What is expected follows from the balances the rows write."""
from decimal import Decimal

import pytest

from test_amount_direction_rules import _csv, _import, _money_flows
from test_reversal_order_and_choice import FIRST, HEAD, OWN, PARTIES, _asked, _load, _row
from test_reversal_other_party import _other, 丁

A = (丁, "合成丁")


def _at(stamp, amount, way, party, summary, number):
    return [OWN, stamp, *_row("", amount, "", way, party, summary, number)[2:]]


def _book(rows, start="1500.00"):
    """The rows with the balance each leaves."""
    left, out = Decimal(start), []
    for row in rows:
        left += Decimal(row[2]) * (1 if row[4] == "进" else -1)
        out.append([*row[:3], str(left), *row[4:]])
    return out


def _hundreds(client, cid):
    return sorted(flow for flow in _money_flows(client, cid) if flow[2] == "100.00")


PAID_B = (OWN, PARTIES["乙"], "100.00")


@pytest.mark.parametrize("between", (False, True))
@pytest.mark.parametrize("names", ((A, A), (A, ("", "合成丁")), (("", "合成丁"), A), (A, (丁, ""))))
@pytest.mark.parametrize("times", (("2025-03-02 01:00:00", "2025-03-02 05:38:00", "2025-03-02 15:00:00"),
                                   ("2025-03-02 10:38:00", "2025-03-02 15:16:00", "2025-03-03 00:38:00")))
def test_the_payment_to_the_named_party_goes_and_the_equal_one_stays(client, make_case, times, names, between):
    first, paid, back = times
    rows = [_at(first, "100.00", "出", "乙", "转账", 201), _other(_at(paid, "100.00", "出", "乙", "转账", 203), *names[0]),
            *([_at(paid[:14] + "50:00", "9.00", "出", "丙", "消费", 204), _at(paid[:14] + "55:00", "20.00", "进", "甲", "转入", 205)] if between else []),
            _other(_at(back, "100.00", "进", "乙", "冲正", 206), *names[1]), _at("2025-03-03 16:00:00", "5.00", "出", "丙", "消费", 207)]
    cid = make_case("冲正写明对方")
    _load(client, cid, [FIRST, *_book(rows)])
    assert _hundreds(client, cid) == [PAID_B] and _asked(cid) == []


@pytest.mark.parametrize("turned", (False, True))
def test_a_row_printed_twice_beside_the_reversal_does_not_turn_it(client, make_case, turned):
    """1400 - 50 - 100 + 50 - 50 = 1250, + 100 = 1350, + 100 = 1450, printed twice. Read as three rows that all moved money, from the 1350
    of the second before, the only order has the 冲正 take 100 from 1450."""
    paid, back = "2025-03-02 05:38:00", "2025-03-02 15:00:00"
    rows = _book([_at("2025-03-02 01:00:00", "100.00", "出", "乙", "转账", 201), _at(paid, "50.00", "出", "丙", "消费", 202),
                  _other(_at(paid, "100.00", "出", "乙", "转账", 203), *A), _at(paid, "50.00", "进", "甲", "转入", 204),
                  _at(paid, "50.00", "出", "丙", "消费", 205), _other(_at(back, "100.00", "进", "乙", "冲正", 206), *A),
                  _at(back, "100.00", "进", "甲", "转入", 207)])
    table = [FIRST, *rows, rows[-1]]
    cid = make_case("冲正同秒重印")
    _load(client, cid, table[::-1] if turned else table)
    assert _hundreds(client, cid) == sorted([PAID_B, (PARTIES["甲"], OWN, "100.00")]) and "S206" not in _asked(cid)


@pytest.mark.parametrize("turned", (False, True))
def test_a_row_missing_before_the_reversal_does_not_turn_it(client, make_case, turned):
    """1400 + 3 - 7 - 100 = 1296; a receipt of 7 is missing; 1303 - 100 = 1203, + 100 = 1303. From the 1403 of the second
    before, the only order has the 冲正 take 100."""
    paid, back = "2025-03-02 05:38:00", "2025-03-02 15:00:00"
    rows = _book([_at("2025-03-02 01:00:00", "100.00", "出", "乙", "转账", 201), _at(paid, "3.00", "进", "甲", "转入", 202),
                  _at(paid, "7.00", "出", "丙", "消费", 204), _other(_at(paid, "100.00", "出", "乙", "转账", 203), *A),
                  _at("2025-03-02 09:00:00", "7.00", "进", "甲", "转入", 205), _at(back, "100.00", "出", "丙", "消费", 207),
                  _other(_at(back, "100.00", "进", "乙", "冲正", 206), *A)])
    table = [FIRST, *rows[:4], *rows[5:]]
    cid = make_case("冲正之前缺一行")
    _load(client, cid, table[::-1] if turned else table)
    assert _hundreds(client, cid) == sorted([PAID_B, (OWN, PARTIES["丙"], "100.00")]) and "S206" not in _asked(cid)


CITED = "冲正原交易流水号2030060199998888777766665555"


def _unnumbered(rows, number=""):
    return [[*row[:8], number, *row[9:]] for row in rows]


def _reported(*more, first="2025-03-02 01:00:00", paid="2025-03-02 05:38:00", back="2025-03-02 15:00:00", text=CITED, named=A):
    """A payment to B, one to A, other rows, and a 冲正 from A whose text names a number no row bears; ``more``: (time, party, way)
    of further payments of the amount."""
    rows = [_at(first, "100.00", "出", "乙", "转账", 201), _other(_at(paid, "100.00", "出", "乙", "转账", 203), *A),
            _at("2025-02-01 09:00:00", "500.00", "进", "甲", "转入", 100),
            # More rows than ``just_before`` follows one by one.
            *(_at(f"{back[:11]}14:{at}:00", f"{at}.00", *(("出", "丙", "消费") if at % 2 else ("进", "甲", "转入")), at) for at in range(30, 37)),
            _other(_at(back, "100.00", "进", "乙", text, 206), *named), _at("2025-03-20 16:00:00", "5.00", "出", "丙", "消费", 207),
            *(_other(_at(time, "100.00", way, "乙", "转账", 210 + at), *party) for at, (time, party, way) in enumerate(more))]
    return _book(sorted(rows, key=lambda row: row[1]), "1000.00")


def _taken_back(client, cid):
    """Whether the pair left the count, and whether anything is asked."""
    return (丁, OWN, "100.00") not in _money_flows(client, cid), bool(_asked(cid))


@pytest.mark.parametrize("filler", ("", "0000", "ABCD"))
@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("times", ({}, dict(back="2025-03-03 15:00:00"), dict(first="2025-03-01 10:00:00")))
def test_a_number_no_row_bears_leaves_the_one_payment_to_the_party(client, make_case, times, turned, filler):
    """The balances run through every row and return to neither payment: one payment alone went to the party named."""
    table = _unnumbered(_reported(**times), filler)
    cid = make_case("冲正写长号而流水无号")
    _load(client, cid, table[::-1] if turned else table)
    assert _hundreds(client, cid) == [PAID_B] and _taken_back(client, cid) == (True, False)


@pytest.mark.parametrize("days,number,taken", ((3, "500123456789", True), (2, "500123456789", False), (3, "000012", False)))
def test_one_number_on_rows_of_many_days_is_no_issued_number(client, make_case, days, number, taken):
    """A bank may write one value on some rows of an account, whatever the day. A payment, its fee and its return bear one
    issued number, of two days at most. A short counter starts again each day."""
    others = [_at(f"2025-03-{day:02}", "1.00", "出", "丙", "消费", 300 + at) for at, day in enumerate((2, 5, 8)[:days] * 2)]
    others = [[row[0], f"{row[1]} 20:{at:02}:00", *row[2:8], number, *row[9:]] for at, row in enumerate(others)]
    rows = sorted([*_unnumbered(_reported()), *others], key=lambda row: row[1])
    cid = make_case("同一数字写在多日")
    _load(client, cid, _book(rows, "1000.00"))
    assert _taken_back(client, cid) == (taken, not taken)


@pytest.mark.parametrize("order", ((0, 1), (1, 0)))
@pytest.mark.parametrize("cut", (3, 7))
def test_so_it_is_where_the_two_stand_in_two_files(client, make_case, cut, order):
    table = _unnumbered(_reported())
    cid, files = make_case("冲正与付款分两份"), (table[:cut], table[cut:])
    _load(client, cid, *(files[at] for at in order))
    assert _hundreds(client, cid) == [PAID_B] and _taken_back(client, cid) == (True, False)


BLANK = ("", "")


@pytest.mark.parametrize("more,left", (
    ([("2025-03-02 06:00:00", A, "出")], 3), ([("2025-03-02 04:00:00", A, "出")], 3), ([("2025-03-02 06:00:00", BLANK, "出")], 3),
    ([("2025-02-20 06:00:00", A, "出")], 2)))
def test_where_another_payment_may_fit_both_count_and_the_reversal_is_asked(client, make_case, more, left):
    """The last: a payment ten days before is no rival."""
    cid = make_case("冲正写长号另有同额")
    _load(client, cid, _unnumbered(_reported(*more)))
    back, asked = _taken_back(client, cid)
    assert (back, asked, sum(flow[0] == OWN for flow in _hundreds(client, cid))) == ((False, True, left) if left == 3 else (True, False, left))


def test_a_payment_the_file_leaves_out_may_be_the_one(client, make_case):
    """The balances fall by 100 between the payment and the reversal in no row: that payment may be what came back. A second file that
    holds it changes nothing."""
    whole = _unnumbered(_reported(("2025-03-02 06:00:00", A, "出")))
    at = next(at for at, row in enumerate(whole) if row[1] == "2025-03-02 06:00:00")
    cid = make_case("两笔之间缺一笔同额付款")
    _load(client, cid, whole[:at] + whole[at + 1:])
    assert _taken_back(client, cid) == (False, True)
    _import(client, cid, "缺的一笔.csv", _csv(HEAD, whole[at:at + 1]))
    assert _taken_back(client, cid) == (False, True)


def test_a_second_payment_with_a_reversal_of_its_own_is_no_rival(client, make_case):
    """A is paid twice, and each payment comes back past other rows."""
    table = _reported(("2025-03-02 16:00:00", A, "出"), ("2025-03-02 18:00:00", A, "进"))
    table[-2][7] = CITED[:-1] + "6"
    rows = [*table[:-2], _at("2025-03-02 17:00:00", "3.00", "出", "丙", "消费", 230), *table[-2:]]
    cid = make_case("两笔各自冲正")
    _load(client, cid, _unnumbered(_book(rows, "1000.00")))
    assert _hundreds(client, cid) == [PAID_B]


def test_where_the_table_writes_numbers_or_a_row_bears_the_named_one_it_is_asked(client, make_case):
    numbers = [[*row[:8], f"A030060800001{at:06d}", *row[9:]] for at, row in enumerate(_reported())]
    for name, table in (("numbers", [[*row[:8], "" if "S203" == old[8] else row[8], *row[9:]] for row, old in zip(numbers, _reported())]),
                        ("borne", [[*row[:8], CITED[-28:] if at == 1 else "", *row[9:]] for at, row in enumerate(_reported())])):
        cid = make_case(name)
        _load(client, cid, table)
        assert _taken_back(client, cid) == (False, True), name


@pytest.mark.parametrize("change", ("no balances", "the reversal does not close"))
def test_where_the_balances_do_not_run_through_both_it_is_asked(client, make_case, change):
    table = _unnumbered(_reported())
    for row in table:
        if change == "no balances" or change == "the reversal does not close" and row[7] == CITED:
            row[3] = "" if change == "no balances" else "7777.00"
    cid = make_case("余额不连续的长号冲正")
    _load(client, cid, table)
    assert _taken_back(client, cid) == (False, True)
