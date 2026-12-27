"""A written reversal that names its counterparty otherwise than its payment does (rulings of 2026-12-27).

What is expected follows from the balances and numbers the rows write. 1500 stands before every case."""
import itertools

import pytest

from app import db
from test_reversal_order_and_choice import FIRST, IN, OWN, PARTIES, _asked, _load, _notes, _row
from test_amount_direction_rules import _money_flows

丁, 戊 = "6200000000000014", "6200000000000025"


def _other(row, account, name):
    return [*row[:5], account, name, *row[7:]]


def _flows(client, cid):
    """What counts beside the opening receipt and the last payment."""
    return [flow for flow in _money_flows(client, cid) if flow != IN and flow[2] != "5.00"]


def _last(balance, clock="11:00:00"):
    return _row(clock, "5.00", balance, "出", "丙", "消费", 400)


PAID = _row("10:00:00", "100.00", "1400.00", "出", "乙", "转账", 201)
BACK = _other(_row("10:00:30", "100.00", "1500.00", "进", "乙", "冲正", 202), 丁, "合成丁")
FEE = [_row("10:00:10", "2.00", "1398.00", "出", "丙", "手续费", 203), _row("10:00:20", "2.00", "1400.00", "进", "丙", "冲正手续费", 204)]


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("rows", ([PAID, BACK], [PAID, *FEE, BACK], [PAID, PAID, BACK, BACK], [PAID, BACK, PAID, BACK], [PAID, BACK, BACK],
                                  [PAID, FEE[0], _other(FEE[1], 戊, "合成戊"), BACK]))
def test_the_balance_exactly_back_takes_the_payment_back_whatever_party_is_written(client, make_case, rows, turned):
    """1500 - 100 = 1400, (- 2, + 2,) + 100 = 1500, - 5 = 1495: nothing moved but the 5."""
    cid, table = make_case("冲正对方不同"), [FIRST, *rows, _last("1495.00")]
    _load(client, cid, table[::-1] if turned else table)
    assert _flows(client, cid) == [] and _asked(cid) == []


@pytest.mark.parametrize("order", list(itertools.permutations(range(4)))[::3])
def test_in_one_second_the_balances_say_what_stands_between(client, make_case, order):
    rows = [[row[0], "2025-03-01 10:00:00", *row[2:]] for row in (PAID, *FEE, BACK)]
    cid = make_case("同秒冲正对方不同")
    _load(client, cid, [FIRST, *(rows[at] for at in order), _last("1495.00")])
    assert _flows(client, cid) == [] and _asked(cid) == []


def test_both_rows_keep_the_party_each_writes(client, make_case):
    cid = make_case("冲正对方各写各的")
    _load(client, cid, [FIRST, PAID, BACK, _last("1495.00")])
    text = str(db.q_raw("select * from import_records where case_id=?", [int(cid)]))
    assert PARTIES["乙"] in text and 丁 in text


TWO = _other(_row("09:50:00", "100.00", "1400.00", "出", "丙", "转账", 199), 戊, "合成戊")


@pytest.mark.parametrize("why,rows,last,asked", (
    ("a receipt without the word", [PAID, [*BACK[:7], "转账", *BACK[8:10], "消费", *BACK[11:]]], "1495.00", []),
    ("two equal payments before it", [TWO, [*PAID[:3], "1300.00", *PAID[4:]], [*BACK[:3], "1400.00", *BACK[4:]]], "1395.00", ["S202"]),
    ("back by chance through rows that are no pair", [
        PAID, _row("10:00:10", "50.00", "1450.00", "进", "甲", "转入", 205), _row("10:00:20", "50.00", "1400.00", "出", "丙", "转账", 206), BACK],
     "1495.00", ["S202"]),
    ("another balance", [PAID, _row("10:00:10", "3.00", "1397.00", "出", "丙", "转账", 207), [*BACK[:3], "1497.00", *BACK[4:]]], "1492.00", ["S202"]),
    ("no balance", [[*PAID[:3], "", *PAID[4:]], [*BACK[:3], "", *BACK[4:]]], "1495.00", ["S202"]),
    ("the pair between reaches out of the two", [
        _row("09:58:00", "2.00", "1498.00", "出", "丙", "手续费", 203), [*PAID[:3], "1398.00", *PAID[4:]],
        _row("10:00:20", "2.00", "1400.00", "进", "丙", "冲正手续费", 204), [*BACK[:3], "1500.00", *BACK[4:]]], "1495.00", ["S202"])))
def test_without_that_proof_both_count(client, make_case, why, rows, last, asked):
    cid = make_case("冲正对方不同证明不足")
    _load(client, cid, [FIRST, *rows, _last(last)])
    flows = [(payer, payee) for payer, payee, amount in _flows(client, cid) if amount == "100.00"]
    assert (OWN, PARTIES["乙"]) in flows and (丁, OWN) in flows, why
    assert _asked(cid) == asked, why


def _copied(balance, back, clock="10:00:02", number=201, name="待清算款项"):
    """A payment and its 冲销, which copies flag and number and names a subject of the bank's books at another account."""
    return [_row("10:00:00", "100.00", balance, "出", "乙", "转账", 201),
            _other(_row(clock, "100.00", back, "出", "乙", "冲销", number), 丁, name)]


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("balances", (("", ""), ("1500.00", "1500.00"), ("0.00", "0.00")))
def test_one_number_takes_back_a_payment_whose_flag_the_reversal_copies(client, make_case, balances, turned):
    """The next row goes on from the 1500 before the two: no money moved."""
    table = [FIRST, *_copied(*balances), _last("1495.00")]
    cid = make_case("冲销同流水号")
    _load(client, cid, table[::-1] if turned else table)
    assert _flows(client, cid) == [] and _asked(cid) == []


@pytest.mark.parametrize("why,rows,last", (
    ("the balances go down twice", _copied("1400.00", "1300.00"), "1295.00"),
    ("the row after says that both moved", _copied("", ""), "1295.00"),
    ("another number", _copied("", "", number=202), "1495.00"),
    ("plainly another party", _copied("", "", name="合成丁"), "1495.00")))
def test_one_number_is_no_proof_against_the_balances_or_a_plain_other_party(client, make_case, why, rows, last):
    cid = make_case("冲销同号两笔")
    _load(client, cid, [FIRST, *rows, _last(last)])
    assert (OWN, PARTIES["乙"], "100.00") in _flows(client, cid) and len(_flows(client, cid)) == 2, why


def _to(day, clock, amount, balance, number, account=丁, name="合成丁"):
    """A payment to the party the 冲正 names."""
    row = _other(_row(clock, amount, balance, "出", "乙", "转账", number), account, name)
    return [row[0], f"{day} {clock}", *row[2:]]


@pytest.mark.parametrize("why,early", (
    ("ten days before, to the party it names", _to("2025-02-19", "09:00:00", "100.00", "900.00", 150)),
    ("ten days before, of its number", _to("2025-02-19", "09:00:00", "100.00", "900.00", 58213947, 戊, "合成戊")),
    ("the day before, an amount nobody can read", _to("2025-02-28", "09:00:00", "1OO.OO", "900.00", 150))))
def test_a_payment_that_fits_the_written_party_better_leaves_the_question(client, make_case, why, early):
    cid = make_case("另有对方相同的付款")
    back = [*BACK[:8], "S58213947", *BACK[9:]]  # An issued number: a short counter starts again each day.
    _load(client, cid, [early, FIRST, PAID, back, _last("1495.00")])
    flows = _flows(client, cid)
    assert (OWN, PARTIES["乙"], "100.00") in flows and (丁, OWN, "100.00") in flows, why
    assert "S58213947" in _asked(cid), why


@pytest.mark.parametrize("turned", (False, True))
def test_a_payment_to_the_written_party_in_another_file_is_asked_about(client, make_case, turned):
    """The book proves that 100 came back; which of the two payments it was, only the user can say."""
    cid, files = make_case("另一份有对方相同的付款"), [[_to("2025-02-28", "09:00:00", "100.00", "900.00", 150)], [FIRST, PAID, BACK, _last("1495.00")]]
    _load(client, cid, *(files[::-1] if turned else files))
    assert _flows(client, cid) == [(OWN, 丁, "100.00")] and _asked(cid) == ["S150"]
    assert any("冲正没有写明冲正哪一笔" in (note or "") for note in _notes(cid))


@pytest.mark.parametrize("size", (60,))
def test_a_run_of_payments_taken_back_in_the_opposite_order_leaves_whole(client, make_case, size):
    paid = [_row(f"10:{at:02d}:00", f"{at + 1}.00", f"{1500 - (at + 1) * (at + 2) // 2}.00", "出", "乙", "转账", 1000 + at) for at in range(size)]
    back = [_other(_row(f"11:{size - 1 - at:02d}:00", f"{at + 1}.00", f"{1500 - at * (at + 1) // 2}.00", "进", "乙", "冲正", 2000 + at), 丁, "合成丁") for at in reversed(range(size))]
    cid = make_case("整批倒序冲正")
    first = [*FIRST[:2], "2000.00", "2000.00", *FIRST[4:]]
    _load(client, cid, [first, *([*row[:3], f"{float(row[3]) + 500:.2f}", *row[4:]] for row in (*paid, *back))])
    assert [flow for flow in _money_flows(client, cid) if flow[2] != "2000.00"] == [] and _asked(cid) == []
