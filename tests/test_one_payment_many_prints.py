"""One payment that several exports print, some of them under two own numbers: counted once, in any order.

Synthetic books only. The rules are the table 一笔还是两笔 of docs/money-contract.md.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import permutations

import pytest

from app import account_identity, db, interval_walk, same_side_pairs
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, START, _busy, _total
from test_ledger_identity_listed import _rows, _table

# What the exports write otherwise: the time of a day, and the summary of the payments without a number.
FORMS = "%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S"
NOTED = 1, 3, 5, 15, 17, 19


def _statement(count=44):
    """Three days of a receipt and a smaller payment without a clock, one day that returns to its balance, then a
    ledger in daily use. The payments of ``NOTED`` bear no number."""
    movements = [(day, Decimal(sign)) for day in range(3) for sign in (900 + day, -100 - day)]
    movements += [(5, Decimal(amount)) for amount in (-120, 120)]
    movements = [(datetime(2025, 12, 20) + timedelta(days=day), amount) for day, amount in movements]
    movements += [(stamp, amount if side == "贷" else -amount) for stamp, _, side, amount, *_ in _busy(count - len(movements))]
    rows, balance = [], Decimal(20000)
    for i, (stamp, amount) in enumerate(movements):
        balance += amount
        rows.append((stamp, COUNTERS[i % len(COUNTERS)], "贷" if amount > 0 else "借", abs(amount), balance,
                     "" if i in NOTED else f"SYN-R-{71003 + 7919 * i}"))
    return rows


def _export(name, rows, form=FORMS[1], note=None, owns=(ACCOUNT, THIRD), blank=""):
    cells = _rows(rows, form=form)
    for i in NOTED:
        if note and i < len(cells):
            cells[i][10] = note
    for line in cells:
        line[9] = line[9] or blank
    return _table(name, [(own, cells) for own in owns])


def _exports(rows, blank=""):
    return [_export("a.csv", rows, FORMS[0], "代付", blank=blank), _export("b.csv", rows, blank=blank),
            _export("c.csv", rows, note="汇兑", blank=blank)]


def _counted(client, cid):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    return client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]


@pytest.mark.parametrize("blank", ["", "-"])
@pytest.mark.parametrize("order", permutations(range(3)))
def test_each_payment_counts_once_whatever_export_comes_first(client, make_case, order, blank):
    cid, rows = make_case(), _statement()
    files = _exports(rows, blank)
    for at in order:
        register(client, cid, files[at])
        assert _counted(client, cid) == len(rows)
        assert not same_side_pairs.undecided_count(int(cid))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": _total(rows)}]


def test_the_count_stands_through_copies_restart_package_and_withdrawal(client, make_case, database):
    from test_cases import exported, import_package
    cid, rows = make_case(), _statement()
    a, b, _ = _exports(rows)
    # The same statement saved again: other bytes, the same rows.
    again = "b2.csv", b[1].replace(b"\n", b"\r\n")
    held = [register(client, cid, file) for file in (a, b, again, a)]

    def check(case):
        assert _counted(client, case) == len(rows)
        assert not same_side_pairs.undecided_count(int(case))

    check(cid)
    cold_reopen(database)
    check(cid)
    restored = import_package(client, exported(client, cid)).json()["case_id"]
    check(restored)
    for source in held[:-1]:
        assert withdraw(client, cid, source) == 200
        check(cid)
    assert withdraw(client, cid, held[-1]) == 200
    assert not db.q_raw("select * from flows where case_id=?", [cid])


def _pair(cid):
    return db.q_raw("""select p.group_key,p.left_id,p.right_id,f.self_account own from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id where p.case_id=? and p.judged is null order by p.left_id""", [cid])


def _answer(client, cid, pair, verdict):
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": pair["group_key"], "member_ids": [str(pair["left_id"]), str(pair["right_id"])], "verdict": verdict,
        "analysis_revision": revision})
    assert response.status_code == 200, response.text


def test_an_open_question_adds_one_payment_and_one_answer_settles_both_numbers(client, make_case):
    """The second export lacks the receipts of a day, so nothing shows whether its payment is the same one."""
    cid, rows = make_case(), _statement()
    broken = list(rows)
    # The balance the second export reaches the day with is not the one the first leaves.
    stamp, peer, side, amount, balance, serial = rows[2]
    broken[2] = stamp, peer, side, amount, balance + 1, serial
    register(client, cid, _export("a.csv", rows, FORMS[0], "代付"))
    register(client, cid, _export("b.csv", broken))
    open_count = _counted(client, cid)
    pending = _pair(cid)
    assert pending and open_count > len(rows)
    before = open_count
    for verdict, change in (("same", -1), ("open", 0), ("separate", 0), ("open", 0), ("same", -1)):
        payment = next(row for row in db.q_raw("""select p.group_key,p.left_id,p.right_id from same_side_group_pairs p
            join flows f on f.case_id=p.case_id and f.id=p.left_id where p.case_id=? and f.amount=101
              and f.self_account=? order by p.left_id""", [cid, ACCOUNT]))
        _answer(client, cid, payment, verdict)
        assert _counted(client, cid) == before + change
        asked = [row for row in _pair(cid) if row["own"] == THIRD and db.q_raw(
            "select 1 from flows where id=? and amount=101", [row["left_id"]])]
        assert not asked if verdict == "same" else True


def _day(rows, extra):
    """``rows`` with ``extra`` movements of one day without a clock before them, the balances carried."""
    balance, result = Decimal(5000), []
    for i, amount in enumerate(map(Decimal, extra)):
        balance += amount
        result.append((datetime(2025, 12, 1), COUNTERS[0], "贷" if amount > 0 else "借", abs(amount), balance, ""))
    shift = balance - Decimal(20000)
    return result + [(stamp, peer, side, amount, left + shift, serial) for stamp, peer, side, amount, left, serial in rows]


@pytest.mark.parametrize("owns", [((ACCOUNT, THIRD), (ACCOUNT, THIRD)), ((ACCOUNT,), (THIRD,)), ((ACCOUNT,), (ACCOUNT,))])
def test_a_payment_returned_and_made_again_stays_two(client, make_case, owns):
    """Both exports list the payment, its return and the same payment again: the balances need both."""
    cid, rows = make_case(), _day(_busy(40), (700, -100, 100, -100))
    for turn, (own, form) in enumerate(zip(owns, FORMS)):
        cells = _rows(rows, form=form)
        for at in (1, 3):
            cells[at][10] = ("代付", "转账")[turn]
        register(client, cid, _table(f"{turn}.csv", [(number, cells) for number in own]))
    assert _counted(client, cid) == len(rows)


@pytest.mark.parametrize("second,coarse,blank", [(4, "15:00", False), (0, "15:00", True), (4, "", False)])
def test_a_day_or_a_minute_does_not_bridge_a_payment_made_again(client, make_case, second, coarse, blank):
    """The balance goes on from the return, so one posting does not close the day. Each counts and the user is asked."""
    from test_ledger_identity import _book
    cid, rows = make_case(), _busy(60)
    stamp, peer, side, amount, balance, serial = rows[1]
    rows[1] = (stamp.replace(second=second), peer, side, amount, balance, serial)
    rows.insert(2, (stamp.replace(second=30), peer, "贷", amount, balance + amount, "SYN-RETURN"))
    for own in (ACCOUNT, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, rows)
        if own == ACCOUNT:
            data = data.replace(f" 15:00:{second:02}".encode(), (" " + coarse if coarse else "").encode())
            if blank:
                data = data.replace(serial.encode(), b"")
        register(client, cid, (name, data))
    _check(client, cid, 62, 122, _total([*rows, rows[1]]))
    [pair] = _pair(cid)
    _answer(client, cid, pair, "same")
    assert _counted(client, cid) == 61
    assert not account_identity.node_marks(int(cid), {ACCOUNT, THIRD}).get(ACCOUNT, {}).get("legs")


def test_two_postings_of_one_second_that_leave_two_balances_stay_two(client, make_case):
    """One table: number, second, amount and side alike, but the balances follow each other."""
    cid, rows = make_case(), _busy(40)
    stamp, peer, side, amount, balance, serial = rows[-1]
    twin = (stamp, peer, side, amount, balance + (amount if side == "贷" else -amount), serial)
    cells = _rows([*rows, twin])
    cells[-1][10] = "代付"
    register(client, cid, _table("one.csv", [(ACCOUNT, cells)]))
    assert _counted(client, cid) == 41
    register(client, cid, _table("two.csv", [(ACCOUNT, _rows([*rows, twin], form=FORMS[0]))]))
    assert _counted(client, cid) == 41


def test_walks():
    paid, back = (200, 100), (100, 200)
    walks = interval_walk.walks
    assert walks({paid: 1}) and walks({paid: 1, back: 1}) and walks({paid: 1, back: 1}, 200, 200)
    assert not walks({paid: 1, back: 1}, 200, 100) and walks({paid: 2, back: 1}, 200, 100)
    assert not walks({paid: 2}) and not walks({paid: 1, (50, 1000): 1}) and not walks({paid: 1}, 201) and not walks({})
