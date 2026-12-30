"""A written reversal that names its counterparty otherwise than its payment does (rulings of 2026-12-27).

What is expected follows from the balances and numbers the rows write. 1500 stands before every case."""
import itertools
from collections import Counter
from decimal import Decimal

import pytest

from app import db
from test_reversal_order_and_choice import FIRST, IN, OWN, PARTIES, _asked, _load, _notes, _row
from test_amount_direction_rules import _money_flows

丁, 戊 = "6200000000000014", "6200000000000025"


def _other(row, account, name):
    return [*row[:5], account, name, *row[7:]]


乙付 = (OWN, PARTIES["乙"], "100.00")


def _flows(client, cid):
    """What counts beside the opening receipt and the last payment."""
    return [flow for flow in _money_flows(client, cid) if flow != IN and flow[2] not in ("5.00", "1600.00")]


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


LOWER, LOWER_BACK = [*PAID[:3], "1300.00", *PAID[4:]], [*BACK[:3], "1400.00", *BACK[4:]]
# The fee comes back after the payment does.
SHORT_BACK = [*BACK[:3], "1498.00", *BACK[4:]]
LATE_FEE_BACK = _row("10:00:40", "2.00", "1500.00", "进", "丙", "冲正手续费", 204)


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("rows,last,left", (
    ([TWO, LOWER, LOWER_BACK], "1395.00", [(OWN, 戊, "100.00")]),
    ([TWO, _row("09:55:00", "7.00", "1393.00", "出", "丙", "转账", 208), [*PAID[:3], "1293.00", *PAID[4:]], [*BACK[:3], "1393.00", *BACK[4:]]],
     "1388.00", [(OWN, 戊, "100.00"), (OWN, PARTIES["丙"], "7.00")]),
    ([PAID, FEE[0], SHORT_BACK, LATE_FEE_BACK], "1495.00", []),
    ([PAID, PAID, FEE[0], FEE[0], SHORT_BACK, SHORT_BACK, LATE_FEE_BACK, LATE_FEE_BACK], "1495.00", [])))
def test_the_balances_rule_out_an_earlier_payment_and_set_a_fee_pair_aside(client, make_case, rows, last, left, turned):
    """1500 - 100 - 100 + 100 = 1400: back past the second only. 1500 - 100 - 2 + 100 + 2 = 1500: neither pair moved money."""
    cid, table = make_case("更早同额与后冲手续费"), [FIRST, *rows, _last(last)]
    _load(client, cid, table[::-1] if turned else table)
    assert sorted(_flows(client, cid)) == sorted(left)
    # Which of two payments to two parties came back only the user can say.
    assert _asked(cid) == (["S199"] if TWO in rows else [])


@pytest.mark.parametrize("prints", ((1, 1, 1), (1, 1, 2), (1, 2, 2), (2, 2, 2), (2, 1, 2)))
@pytest.mark.parametrize("name", ("合成丁", "待清算款项"))
def test_a_reversal_printed_twice_takes_one_payment_back(client, make_case, prints, name):
    cid, back = make_case("冲正重印只退一笔"), _other(LOWER_BACK, 丁, name)
    rows = [row for row, count in zip((TWO, LOWER, back), prints) for _ in range(count)]
    _load(client, cid, [FIRST, *rows, _last("1395.00")])
    assert _flows(client, cid) == [(OWN, 戊, "100.00")] and set(_asked(cid)) == {"S199"}
    assert any("冲正没有写明冲正哪一笔" in (note or "") for note in _notes(cid))


def test_an_earlier_payment_to_the_party_it_names_is_the_one(client, make_case):
    """The party both rows write goes before the balance, as with a payment to that party in another file."""
    cid = make_case("更早一笔对方相同")
    _load(client, cid, [FIRST, _other(TWO, 丁, "合成丁"), LOWER, LOWER_BACK, _last("1395.00")])
    assert _flows(client, cid) == [乙付] and _asked(cid) == []


def test_two_pairs_that_prove_only_each_other_prove_nothing(client, make_case):
    """Each 冲正 names a party of neither payment, and each pair is whole only once the other is."""
    cid = make_case("两对互为凭据")
    _load(client, cid, [FIRST, PAID, FEE[0], SHORT_BACK, _other(LATE_FEE_BACK, 戊, "合成戊"), _last("1495.00")])
    assert 乙付 in _flows(client, cid) and _asked(cid) == ["S202", "S204"]


@pytest.mark.parametrize("why,rows,last,asked", (
    ("a receipt without the word", [PAID, [*BACK[:7], "转账", *BACK[8:10], "消费", *BACK[11:]]], "1495.00", []),
    ("an earlier equal payment without a balance", [[*TWO[:3], "", *TWO[4:]], LOWER, LOWER_BACK], "1395.00", ["S202"]),
    ("an earlier equal payment, a gap after it", [
        TWO, [*LOWER[:3], "1290.00", *LOWER[4:]], [*LOWER_BACK[:3], "1390.00", *LOWER_BACK[4:]]], "1385.00", ["S202"]),
    ("a row that is no pair, before a fee that comes back later", [
        PAID, FEE[0], _row("10:00:25", "7.00", "1391.00", "出", "丙", "转账", 208), [*BACK[:3], "1491.00", *BACK[4:]], LATE_FEE_BACK[:3] + ["1493.00"] + LATE_FEE_BACK[4:]],
     "1488.00", ["S202"]),
    ("a gap before the later 冲正 of the fee", [PAID, FEE[0], SHORT_BACK, [*LATE_FEE_BACK[:3], "1503.00", *LATE_FEE_BACK[4:]]], "1498.00", ["S202"]),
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


NAMED = _to("2025-02-28", "09:00:00", "100.00", "1500.00", 150)
BEFORE = [FIRST[0], "2025-02-28 08:00:00", "1600.00", "1600.00", *FIRST[4:8], "S90", *FIRST[9:]]
SHORT, LONG = [FIRST, PAID, BACK, _last("1495.00")], [BEFORE, NAMED, PAID, BACK, _last("1495.00")]
OLDER = _to("2025-01-28", "09:00:00", "100.00", "700.00", 140)
UNDONE = [NAMED, _to("2025-02-28", "09:00:30", "100.00", "1600.00", 151)]
UNDONE[1][4], UNDONE[1][7], UNDONE[1][10] = BACK[4], BACK[7], BACK[10]


@pytest.mark.parametrize("why,files,left", (
    ("alone in a third file", [[NAMED], SHORT], [乙付]),
    ("in the longer of two exports", [SHORT, LONG], [乙付]),
    ("in the longer of two exports, the shorter without its first row", [SHORT[1:], LONG], [乙付]),
    ("the pair in two files", [[NAMED], SHORT, [*SHORT, _row("12:00:00", "5.00", "1490.00", "出", "丙", "消费", 401)]], [乙付]),
    ("taken back by its own 冲正", [UNDONE, SHORT], []),
    # The one of a month ago may be meant as well: all three count, and the 冲正 is asked.
    ("two of them, the later taken back", [UNDONE, SHORT, [OLDER]], [乙付, (OWN, 丁, "100.00"), (丁, OWN, "100.00")])))
def test_a_payment_to_the_written_party_in_another_file_is_the_one(client, make_case, why, files, left):
    """The 冲正 names 丁: one payment of 100 leaves with it, the one to 丁 where the case holds one still free."""
    for at, order in enumerate(itertools.permutations(files)):
        cid = make_case(f"另一份有对方相同的付款{at}")
        _load(client, cid, *order)
        flows = [flow for flow in _flows(client, cid) if flow[2] == "100.00"]
        assert flows == left and _asked(cid) == (["S202"] if len(left) > 1 else []), (why, [files.index(one) for one in order], flows)


@pytest.mark.parametrize("paid,back,word", ((PAID, BACK, "同一份文件"),))
def test_the_detail_says_why_the_two_are_a_pair(client, make_case, paid, back, word):
    from app import case_reversals
    cid = make_case("冲正对方不同的说明")
    _load(client, cid, [FIRST, paid, back, _last("1495.00")])
    notes = [case_reversals.note(cid, row["flow_id"]) for row in db.q_raw("select flow_id from case_reversals where case_id=?", [int(cid)])]
    assert len(notes) == 2 and all(word in note and "余额正好退回付款之前" in note for note in notes), (
        notes, db.q_raw("select details_json from import_records where case_id=? and source_row=4", [int(cid)]))


@pytest.mark.parametrize("size", (60,))
def test_a_run_of_payments_taken_back_in_the_opposite_order_leaves_whole(client, make_case, size):
    paid = [_row(f"10:{at:02d}:00", f"{at + 1}.00", f"{1500 - (at + 1) * (at + 2) // 2}.00", "出", "乙", "转账", 1000 + at) for at in range(size)]
    back = [_other(_row(f"11:{size - 1 - at:02d}:00", f"{at + 1}.00", f"{1500 - at * (at + 1) // 2}.00", "进", "乙", "冲正", 2000 + at), 丁, "合成丁") for at in reversed(range(size))]
    cid = make_case("整批倒序冲正")
    first = [*FIRST[:2], "2000.00", "2000.00", *FIRST[4:]]
    _load(client, cid, [first, *([*row[:3], f"{float(row[3]) + 500:.2f}", *row[4:]] for row in (*paid, *back))])
    assert [flow for flow in _money_flows(client, cid) if flow[2] != "2000.00"] == [] and _asked(cid) == []


UNREAD = _to("2025-02-28", "09:00:00", "1OO.OO", "1500.00", 150)
TIMELESS = [NAMED[0], "时间不明", *NAMED[2:]]
AFTER = [FIRST[0], "2025-03-22 09:00:00", "100.00", "1395.00", *_last("0")[4:8], "S500", *_last("0")[9:]]


@pytest.mark.parametrize("why,files", (
    ("beside it, with an unrelated file", [[BEFORE, UNREAD, PAID, BACK, _last("1495.00")], [AFTER]]),
    ("without a time", [[BEFORE, TIMELESS, PAID, BACK, _last("1495.00")], [AFTER]]),
    ("in another file", [[UNREAD], SHORT])))
def test_a_row_of_the_case_nobody_can_read_may_be_the_payment(client, make_case, why, files):
    for at, order in enumerate(itertools.permutations(files)):
        cid = make_case(f"另一份读不出的付款{at}")
        _load(client, cid, *order)
        flows = _flows(client, cid)
        assert 乙付 in flows and (丁, OWN, "100.00") in flows and "S202" in _asked(cid), (why, at, flows)


def test_a_冲账_of_another_party_is_one_question(client, make_case):
    from app.source_ledger import reversal_counts
    cid = make_case("冲账对方不同只问一次")
    _load(client, cid, [FIRST, PAID, [cell.replace("冲正", "冲账") for cell in BACK], _last("1495.00")])
    assert 乙付 in _flows(client, cid) and reversal_counts(int(cid))["possible_reversal"] == 1


@pytest.mark.parametrize("turned", (False, True))
def test_a_pair_about_one_that_goes_elsewhere_waits_with_it(client, make_case, turned):
    """The 冲正 of 100 takes back the payment to 丁, so the 100 to 乙 stands between the 50 and its 冲正."""
    outer = [_row("09:59:00", "50.00", "1450.00", "出", "丙", "转账", 210), _row("10:01:00", "50.00", "1500.00", "进", "丙", "冲正", 211)]
    outer[1] = _other(outer[1], 戊, "合成戊")
    inner = [[*PAID[:3], "1350.00", *PAID[4:]], [*BACK[:3], "1450.00", *BACK[4:]]]
    files = [[NAMED], [FIRST, outer[0], *inner, outer[1], _last("1495.00")]]
    cid = make_case("外层随内层")
    _load(client, cid, *(files[::-1] if turned else files))
    flows = _flows(client, cid)
    assert [flow for flow in flows if flow[2] == "100.00"] == [乙付]
    assert len([flow for flow in flows if flow[2] == "50.00"]) == 2 and "S211" in _asked(cid)


def test_two_equal_payments_to_one_party_leave_nothing_to_ask(client, make_case):
    cid = make_case("两笔同额同一对方")
    _load(client, cid, [FIRST, _other(TWO, PARTIES["乙"], "乙"), LOWER, LOWER_BACK, _last("1395.00")])
    assert _flows(client, cid) == [乙付] and _asked(cid) == []


def test_two_payments_of_the_first_second_of_a_book_are_asked_about(client, make_case):
    cid, first = make_case("开头同秒两笔"), [TWO[0], PAID[1], *TWO[2:]]
    _load(client, cid, [first, LOWER, LOWER_BACK, _last("1395.00")])
    assert _flows(client, cid) == [(OWN, 戊, "100.00")] and _asked(cid) == ["S199"]


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("last,left", (("1395.00", 1), ("1495.00", 0)))
def test_on_a_day_without_clocks_the_next_row_says_whether_the_money_stayed_out(client, make_case, last, left, turned):
    """1500 - 100 = 1400: gone on from 1400 the money is out and both count; gone on from 1500 it came back."""
    day = [[row[0], "2025-03-02", *row[2:]] for row in (PAID, BACK)]
    cid = make_case("只有日期的冲正")
    _load(client, cid, [FIRST, *(day[::-1] if turned else day), [OWN, "2025-03-03 08:00:00", *_last(last)[2:]]])
    assert sorted(_flows(client, cid)) == (sorted([乙付, (丁, OWN, "100.00")]) if left else [])


@pytest.mark.parametrize("turned", (False, True))
@pytest.mark.parametrize("balances,left", ((("1500.00", "1600.00"), 1), (("1400.00", "1500.00"), 0)))
def test_the_last_day_of_a_book_without_clocks_is_told_by_the_day_before(client, make_case, balances, left, turned):
    """1500 + 100 = 1600, - 100 = 1500: the 冲正 came first and the payment stayed out. 1500 - 100 + 100: it came back."""
    day = [[row[0], "2025-03-02", row[2], balance, *row[4:]] for row, balance in zip((PAID, BACK), balances)]
    cid = make_case("末日只有日期的冲正")
    _load(client, cid, [FIRST, *(day[::-1] if turned else day)])
    assert sorted(_flows(client, cid)) == (sorted([乙付, (丁, OWN, "100.00")]) if left else [])


def test_every_party_the_balance_alone_chose_is_asked_about():
    """Invented ledgers of which it is known what came back: the total is never wrong, and a wrong party never silent."""
    import random
    from datetime import datetime, timedelta
    from app import case_reversals
    wrong = asked = 0
    for seed in range(600):
        chance, stands, rows, paid = random.Random(seed), 100000, [], []
        for at in range(chance.randint(5, 12)):
            back = len(paid) > 1 and chance.random() < .3
            one = chance.choice(paid) if back else None
            amount = 10000 if back or chance.random() < .6 else chance.choice((700, 1300))
            way = "in" if back or amount == 1300 else "out"
            stands += amount if way == "in" else -amount
            party = "62000000000000" + (f"9{at}" if back else chance.choice("123") + "1")
            rows.append(case_reversals._fact(
                currency="CNY", own=OWN, amount=f"{amount / 100:.2f}", sign="+", flag=way, balance=f"{stands / 100:.2f}", chain_balance=True,
                time=str(datetime(2025, 3, 1, 9) + timedelta(minutes=at)), midnight=False, number="", counter=party, counter_name="", sub="",
                position=("a", "", at + 1), record=("a", at + 1), rows=[(("a", at + 1), at + 1)], sources={"a"}, told={"a"} if back else set(),
                reversal=back, proposed=back, elsewhere=lambda: False))
            if back:
                paid.remove(one)
                rows[-1]["truth"] = one["position"][2]
            elif amount == 10000:
                paid.append(rows[-1])
        by_row, truth = {fact["position"][2]: fact for fact in rows}, {fact["truth"] for fact in rows if "truth" in fact}
        found = {flow: value for (_, flow), value in case_reversals._pairs(rows).items()}
        out = {flow for flow, value in found.items() if value[1]}
        moved = [Decimal(by_row[row]["amount"]) * (1 if by_row[row]["flag"] == "in" else -1) for row in out]
        assert sum(moved) == 0, seed
        gone = {row for row in out if by_row[row]["flag"] == "out"}
        if sum("truth" in by_row[row] for row in out) == len(truth) and Counter(
                by_row[row]["counter"] for row in gone) != Counter(by_row[row]["counter"] for row in truth):
            wrong += 1
            asked += any(value[0] == "equal_beside" for value in found.values())
    assert wrong > 60 and asked == wrong, (wrong, asked)


@pytest.mark.parametrize("text,left", (("冲正", 0), ("撤消", 0), ("沖正", 0), ("借款冲销", 2), ("撤销担保金", 2)))
def test_only_the_banks_own_word_takes_a_payment_of_another_party_back(client, make_case, text, left):
    """Directly after an equal opposite payment the balance is always back: it proves a pair for the bank's word alone."""
    cid = make_case(f"另一方的{text}")
    _load(client, cid, [FIRST, PAID, [cell.replace("冲正", text) for cell in BACK], _last("1495.00")])
    assert len(_flows(client, cid)) == left and bool(_asked(cid)) == bool(left)
