"""An account whose table lists every one of its rows equally often counts once where its balances allow one chain only
(ruling of 2026-12-27). Synthetic rows; what is expected is counted by hand."""
from decimal import Decimal
import itertools

import pytest

from app import db, posting_prints
from app.posting_prints import Line
from test_relisted_rows import HEAD, carried, cells, counted, ledger, load, total

CHANGES = [300, -40, 75, -120, 60, -35, -200, -200, -200, 90, -15, 410, -66, 28, -9, 133, -71, 52, -18, 240]


def disordered(changes=CHANGES):
    """The rows from the newest up. Of three equal payments the clocks of the first two are written the wrong way round,
    so that by the clock two movements fit the second and the third better than one."""
    rows = ledger(changes)
    rows[6], rows[7] = [*rows[7][:3], rows[6][3], *rows[7][4:]], [*rows[6][:3], rows[7][3], *rows[6][4:]]
    return rows[::-1]


def asked(case):
    return db.q_raw("select count(*) n from same_side_group_pairs where case_id=? and judged is null", [int(case)])[0]["n"]


def twice(rows, moved=11):
    """All rows and then all of them again, one of them a line higher: no one distance between the two prints."""
    again = [*rows]
    again.insert(moved - 1, again.pop(moved))
    return [*rows, *again]


@pytest.mark.parametrize("kind", ("csv", "xlsx", "zip"))
def test_an_account_listed_whole_twice_counts_once_where_time_and_balance_disagree(client, make_case, kind):
    case = make_case("整本列两遍")
    load(client, case, carried(kind, twice(disordered())))
    assert counted(client, case) == total(CHANGES) and asked(case) == 0


def test_an_account_listed_three_times_counts_once(client, make_case):
    case, rows = make_case("整本列三遍"), disordered()
    load(client, case, carried("csv", [*twice(rows), *twice(rows, 5)[len(rows):]]))
    assert counted(client, case) == total(CHANGES) and asked(case) == 0


def lines(changes, times=2, *, opening=1000):
    """The rows of a ledger, each listed ``times`` often; its clock says nothing."""
    balances = list(itertools.accumulate(changes, initial=opening))[1:]
    return [Line(number + turn * len(changes) + 1, number + turn * len(changes) + 2, number, number, True, Decimal(balance), Decimal(change))
            for turn in range(times) for number, (change, balance) in enumerate(zip(changes, balances))]


def test_every_further_print_repeats_the_first():
    assert posting_prints.listed_whole(lines(CHANGES)) == {number + 20: number for number in range(1, 21)}
    assert posting_prints.listed_whole(lines(CHANGES, 3)) == {number + 20 * turn: number for turn in (1, 2) for number in range(1, 21)}


@pytest.mark.parametrize("rows", (
    lines(CHANGES, 1), lines(CHANGES)[:-1], [*lines(CHANGES), lines(CHANGES)[3]._replace(pos=99)],
    [line._replace(balance=None) if line.pos == 25 else line for line in lines(CHANGES)],
    [line._replace(cells=None) if line.pos == 25 else line for line in lines(CHANGES)],
    lines([100, -100] * 6), lines([*CHANGES, -sum(CHANGES)]), lines(CHANGES[:3]), lines([100, -30]),
    [line for line in lines(CHANGES) if line.cells != 4], [line._replace(exact=line.cells < 9) for line in lines(CHANGES)],
    [line._replace(balance=line.balance + 7000) if line.cells > 9 else line for line in lines(CHANGES)]),
    ids=["listed once", "one row listed once", "one row listed three times", "a blank balance", "an unread row",
         "payments that came back", "the account ends where it opened", "three rows", "two rows", "a row is missing", "nine seconds written", "two chains"])
def test_nothing_is_told_without_one_chain_listed_equally_often(rows):
    """Where the account ends where it opened it may have gone round twice, all movements and balances the same."""
    assert posting_prints.listed_whole(rows) == {}


def test_two_payments_and_two_returns_that_net_to_zero_stay_and_are_asked(client, make_case):
    """1000 - 100 = 900, + 100 = 1000, twice, all rows alike in pairs: nothing tells one round from two."""
    case, rows = make_case("一来一回两遍"), ledger([-100, 100])
    rows[1][3] = rows[0][3]
    load(client, case, carried("csv", [*rows, *rows]))
    assert counted(client, case) == (4, [("CNY", "400.00")]) and asked(case) == 2


@pytest.mark.parametrize("unread", ({"交易金额": "看不清"}, {"收付标志": "", "交易后余额": ""}, {"交易时间": "看不清"}, {"交易账号": "", "交易卡号": ""}),
                         ids=["amount", "direction and balance", "time", "own account"])
def test_payments_sent_returned_and_sent_again_on_one_day_all_count(client, make_case, unread):
    """Twelve payments, one return of them all and the twelve again: the return cannot be read, and only the day is written."""
    amounts, balance, sent = [11, 24, 37, 42, 58, 63, 71, 85, 96, 104, 114, 127], 5000, []
    for number, amount in enumerate(amounts):
        balance -= amount
        sent.append(cells("2025-01-03", -amount, balance, 对方账号=f"62220000777{number:02d}"))
    back = cells("2025-01-03", sum(amounts), 5000)
    for name, text in unread.items():
        back[HEAD.index(name)] = text
    case = make_case("发出退回再发")
    load(client, case, carried("csv", [*sent, back, *sent[::-1]]))
    assert counted(client, case)[0] >= 24 and asked(case) == 12
