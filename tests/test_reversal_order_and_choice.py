"""A reversal among the rows of one second, one printed twice, and one with several equal payments (2026-12-27).

Whatever is expected here follows from the balances or the numbers the rows write, never from what the program answers."""
import itertools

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
