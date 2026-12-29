"""One payment that several exports print, some of them under two own numbers: counted once, in any order.

Synthetic books only. The rules are the table 一笔还是两笔 of docs/money-contract.md.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, interval_walk, same_side_pairs
from test_cross_source_support import cold_reopen, register, withdraw
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, START, _busy, _total
from test_ledger_identity_listed import _rows, _table

# What the exports write otherwise: the time of a day, and the summary of the payments without a number.
FORMS = "%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S"
NOTED = 1, 3, 5, 15, 17, 19


def _statement(count=44, number=lambda i: 7100300017 + 77919011 * i):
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
                     "" if i in NOTED else f"SYN-R-{number(i)}"))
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
    # A reading that stopped with an error leaves every print counted, and every question unasked.
    assert account_identity.unread(int(cid)) is None
    return client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]


@pytest.mark.parametrize("order,blank", [((0, 1, 2), ""), ((1, 0, 2), "-"), ((2, 1, 0), "")])
def test_each_payment_counts_once_whatever_export_comes_first(client, make_case, order, blank):
    cid, rows = make_case(), _statement()
    files = _exports(rows, blank)
    for at in order:
        register(client, cid, files[at])
        assert _counted(client, cid) == len(rows)
        assert not same_side_pairs.undecided_count(int(cid))
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": _total(rows)}]


NUMBERS = {"short": lambda i: 71003 + 7919 * i, "a counter": lambda i: 12 + i, "one batch": lambda i: 71003}


@pytest.mark.parametrize("number", NUMBERS)
def test_a_table_under_two_numbers_counts_once_whatever_number_its_rows_bear(client, make_case, number):
    """The rows are the whole proof: one opening balance, a chain without a gap, 16 amounts to 4 parties, no row of its own under
    either number (decision of 2026-12-29). A number that proves nothing doesn't stand against it."""
    cid, rows = make_case(), _statement(number=NUMBERS[number])
    register(client, cid, _exports(rows, "")[0])
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (len(rows), 0)
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": _total(rows)}]


def _further(rows, stamp, amount, peer=COUNTERS[0]):
    """The statement with one more payment, and every balance after it the lower."""
    rows = sorted([*rows, (stamp, peer, "借", Decimal(amount), None, "SYN-R-999001")], key=lambda row: row[0])
    held, told = Decimal(20000), []
    for at, whom, side, money, _, number in rows:
        held += money if side == "贷" else -money
        told.append((at, whom, side, money, held, number))
    return told


# What each lacks of the whole proof. The first two are two real accounts that were opened alike.
def _near(kind):
    rows = _statement(number=NUMBERS["short"])
    if kind == "one row differs":
        at, peer, side, amount, _, number = rows[-1]
        other = [*rows[:-1], (at, peer, side, amount + 1, rows[-1][4] + (1 if side == "贷" else -1), number)]
        return rows, other
    if kind in ("a row of one's own last", "a row of one's own within"):
        stamp = rows[-1][0] + timedelta(hours=1) if kind.endswith("last") else rows[-3][0] + timedelta(seconds=1)
        return rows, _further(rows, stamp, 17)
    if kind == "a gap":
        rows = rows[:20] + rows[21:]
    return rows, rows


@pytest.mark.parametrize("kind", ["one row differs", "a row of one's own last", "a row of one's own within", "a gap", "a balance missing"])
def test_what_lacks_a_part_of_the_proof_is_counted_apart_and_asked(client, make_case, kind):
    """A short number proves nothing by itself: without the whole proof both listings count, and every row both state is asked."""
    cid, (one, other) = make_case(), _near(kind)
    listed = [_rows(rows, form=FORMS[0]) for rows in (one, other)]
    if kind == "a balance missing":
        for cells in listed:
            cells[30][cells[30].index(f"{one[30][4]:.2f}")] = ""
    register(client, cid, _table("near.csv", list(zip((ACCOUNT, THIRD), listed))))
    shared = len({row[:5] for row in one} & {row[:5] for row in other})
    assert _counted(client, cid) == len(one) + len(other)
    asked = db.q_raw("""select count(distinct left_id) one,count(distinct right_id) other from same_side_group_pairs
        where case_id=? and judged is null""", [int(cid)])[0]
    assert min(asked["one"], asked["other"]) >= shared, (kind, shared, dict(asked))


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


def _answer(client, cid, pair, verdict, status=200):
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{cid}/same-side-decisions", json={
        "group_key": pair["group_key"], "member_ids": [str(pair["left_id"]), str(pair["right_id"])], "verdict": verdict,
        "analysis_revision": revision})
    assert response.status_code == status, response.text
    return response.json()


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
        shown = client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]
        _answer(client, cid, payment, verdict)
        # What was read of the ledgers stands until it is read again: the whole case is never counted as written meanwhile.
        assert min(shown, before + change) <= client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] <= max(shown, before + change)
        assert _counted(client, cid) == before + change
        twin = next(row for row in db.q_raw("""select p.group_key,p.left_id,p.right_id,p.judged from same_side_group_pairs p
            join flows f on f.case_id=p.case_id and f.id=p.left_id where p.case_id=? and f.amount=101
              and f.self_account=? order by p.left_id""", [cid, THIRD]))
        assert (twin["judged"] is None) == (verdict == "open")
        if verdict != "open":
            # The opposite answer under the other number is refused, and names the one that stands.
            refused = _answer(client, cid, twin, {"same": "separate", "separate": "same"}[verdict], status=409)
            assert refused["error"]["code"] == "same_side_conflict" and _counted(client, cid) == before + change


def _day(rows, extra, serial=""):
    """``rows`` with ``extra`` movements of one day without a clock before them, the balances carried; the payments
    among these bear ``serial``."""
    balance, result = Decimal(5000), []
    for i, amount in enumerate(map(Decimal, extra)):
        balance += amount
        result.append((datetime(2025, 12, 1), COUNTERS[0], "贷" if amount > 0 else "借", abs(amount), balance,
                       serial if amount < 0 else ""))
    shift = balance - Decimal(20000)
    return result + [(stamp, peer, side, amount, left + shift, serial) for stamp, peer, side, amount, left, serial in rows]


@pytest.mark.parametrize("owns,serial", [(((ACCOUNT, THIRD), (ACCOUNT, THIRD)), ""), (((ACCOUNT,), (THIRD,)), ""),
                                         ((("SYNA-1000-2001",), ("SYNA10002001",)), ""), ((("SYNA-1000-2001", THIRD),) * 2, ""),
                                         (((ACCOUNT,), (ACCOUNT,)), "SYN-BATCH-1"), (((ACCOUNT, THIRD), (ACCOUNT, THIRD)), "SYN-BATCH-1")])
def test_a_payment_returned_and_made_again_stays_two(client, make_case, owns, serial):
    """Both exports list the payment, its return and the same payment again: the balances need both, also where one
    batch number stands on both."""
    cid, rows = make_case(), _day(_busy(40), (700, -100, 100, -100), serial)
    for turn, (own, form) in enumerate(zip(owns, FORMS)):
        cells = _rows(rows, form=form)
        for at in (1, 3):
            cells[at][10] = ("代付", "转账")[turn]
        register(client, cid, _table(f"{turn}.csv", [(number, cells) for number in own]))
    assert _counted(client, cid) == len(rows)


@pytest.mark.parametrize("second,coarse,blank,first", [
    (4, "15:00", False, ACCOUNT), (0, "15:00", True, ACCOUNT), (4, "", False, ACCOUNT), (4, "", False, "SYNA-1000-2001")])
def test_a_day_or_a_minute_does_not_bridge_a_payment_made_again(client, make_case, second, coarse, blank, first):
    """The balance goes on from the return, so one posting does not close the day. Each counts and the user is asked."""
    from test_ledger_identity import _book
    cid, rows = make_case(), _busy(60)
    stamp, peer, side, amount, balance, serial = rows[1]
    rows[1] = (stamp.replace(second=second), peer, side, amount, balance, serial)
    rows.insert(2, (stamp.replace(second=30), peer, "贷", amount, balance + amount, "SYN-RETURN"))
    for own in (first, THIRD):
        name, data = _book(own + ".csv", "本方账号", own, rows)
        if own == first:
            data = data.replace(f" 15:00:{second:02}".encode(), (" " + coarse if coarse else "").encode())
            if blank:
                data = data.replace(serial.encode(), b"")
        register(client, cid, (name, data))
    _check(client, cid, 62, 122, _total([*rows, rows[1]]))
    [pair] = _pair(cid)
    _answer(client, cid, pair, "same")
    assert _counted(client, cid) == 61
    read = first.replace("-", "")
    assert not account_identity.node_marks(int(cid), {read, THIRD}).get(read, {}).get("legs")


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


def test_times_of_one_number_at_one_moment():
    """Listed twice under one number, a payment counts as often as the balances before and after the moment need."""
    from app.services.import_reprints import _times
    paid, back = ("N", Decimal(-100), Decimal(100)), (Decimal(100), Decimal(200))
    once, twice = {paid: 1}, {paid: 2}
    assert _times([back], twice, [Decimal(200)], [Decimal(100)]) == twice
    assert _times([back], twice, [Decimal(200)], [Decimal(200)]) == once
    # Nothing shows what the next moment starts from, or neither count leads there.
    assert _times([back], twice, [Decimal(200)]) == once and _times([back], twice, [Decimal(200)], [Decimal(750)]) == once
    assert _times([], twice, [Decimal(200)], [Decimal(100)]) == once
    # Nothing earlier tells the balance the moment starts from, and only one is left.
    first = Decimal(-600), Decimal(200)
    assert _times([first, back], twice, [None], [Decimal(100)]) == twice
    assert _times([first, back], twice, [None], [Decimal(200)]) == once and _times([first, back], twice, [None]) == once
    # A batch that prints the balance after all of it.
    assert _times([], twice, [Decimal(300)], [Decimal(100)]) == twice


def test_walks():
    paid, back = (200, 100), (100, 200)
    walks = interval_walk.walks
    assert walks({paid: 1}) and walks({paid: 1, back: 1}) and walks({paid: 1, back: 1}, 200, 200)
    assert not walks({paid: 1, back: 1}, 200, 100) and walks({paid: 2, back: 1}, 200, 100)
    assert not walks({paid: 2}) and not walks({paid: 1, (50, 1000): 1}) and not walks({paid: 1}, 201) and not walks({})


def test_one_file_that_writes_a_row_twice_speaks_for_two():
    paid, back, after = (200, 100), (100, 200), (100, 50)

    def one(opening, closing, moves):
        return interval_walk.Interval(moves, opening, closing, False, False).one(paid, (1, 2))
    # The balances need both, allow both, or allow one alone.
    assert not one(200, 50, {paid: {"a": {1, 2}}, back: {"a": {3}}, after: {"a": {4}}})
    assert not one(None, None, {paid: {"a": {1, 2}}, back: {"a": {3}}, after: {"a": {4}}})
    assert one(200, 100, {paid: {"a": {1, 2}}})
    # Two files that write it once each.
    assert one(None, None, {paid: {"a": {1}, "b": {2}}, after: {"a": {4}}})
    # The return stands with the payment, or in a third file alone, where a second payment may be missing.
    assert one(None, None, {paid: {"a": {1}, "b": {2}}, back: {"a": {3}}, after: {"a": {4}}})
    assert not one(None, None, {paid: {"a": {1}, "b": {2}}, back: {"c": {3}}, after: {"c": {4}}})
    assert not one(200, 50, {paid: {"a": {1}, "b": {2}}, back: {"a": {3}}, after: {"a": {4}, "b": {5}}})


# An account number and the same number with a sequence, or with a currency's code and a digit.
MAIN = "110020000001777"


@pytest.mark.parametrize("other,asked", [(MAIN + "001", 0), (MAIN + "CNY1", 0), ("6217000088880006", 12)])
def test_a_few_rows_under_two_numbers_count_once_or_are_asked(client, make_case, other, asked):
    """Twelve payments stand in two exports under two numbers. A number and its sequence are one book, each row one
    posting. Under two unrelated numbers each counts and is asked, and one answer settles one payment."""
    from test_ledger_identity import _book
    cid, rows = make_case(), _busy(15)
    register(client, cid, _book("long.csv", "本方账号", MAIN, rows))
    register(client, cid, _book("short.csv", "本方账号", other, rows[3:]))
    assert _counted(client, cid) == 15 + asked
    assert same_side_pairs.undecided_count(int(cid)) == asked
    if asked:
        _answer(client, cid, _pair(cid)[0], "same")
        assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (26, 11)


def test_two_accounts_that_share_a_few_amounts_are_not_one(client, make_case):
    """The second of a number and its sequence holds a payment of its own among the common ones: nothing is folded, and
    each equal row is asked."""
    from test_ledger_identity import _book
    cid, rows = make_case(), _busy(16)
    stamp, peer, _, amount, balance, serial = rows[8]
    own = (stamp + timedelta(minutes=1), peer, "贷", Decimal("3.21"), Decimal("777.00"), "SYN-OWN-1")
    register(client, cid, _book("long.csv", "本方账号", MAIN, rows))
    register(client, cid, _book("short.csv", "本方账号", MAIN + "001", [*rows[4:9], own, *rows[9:]]))
    assert _counted(client, cid) == 16 + 13
    assert same_side_pairs.undecided_count(int(cid)) == 12


def _balances(rows, change):
    return [(*row[:4], change(at, row[4]), row[5]) for at, row in enumerate(rows)]


@pytest.mark.parametrize("change,other,counted,asked", [
    # One balance of zero among rows whose balances prove the book.
    (lambda at, balance: Decimal(0) if at == 5 else balance, MAIN + "001", 15, 0),
    # Every balance zero, or all but two: nothing is proven, whatever the numbers look like, and each equal row is asked.
    (lambda at, balance: Decimal(0), MAIN + "001", 27, 12),
    (lambda at, balance: balance if at in (5, 6) else Decimal(0), MAIN + "001", 27, 12),
    (lambda at, balance: Decimal(0), "6217000088880006", 27, 12)], ids=["one zero", "all zero", "two balances", "unrelated, all zero"])
def test_a_balance_of_zero_neither_proves_nor_refuses(client, make_case, change, other, counted, asked):
    from test_ledger_identity import _book
    cid, rows = make_case(), _balances(_busy(15), change)
    register(client, cid, _book("long.csv", "本方账号", MAIN, rows))
    register(client, cid, _book("short.csv", "本方账号", other, rows[3:]))
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (counted, asked)


@pytest.mark.parametrize("serial,questions", [("SYN-Z-{:010d}", 0), ("SYN-Z-{}", 12)], ids=["the bank's own numbers", "a counter"])
def test_two_accounts_with_like_numbers_and_empty_balances_stay_two(client, make_case, serial, questions):
    """One payer pays both the same amounts in the same seconds under numbers of their own; both are emptied each time.
    A counter is no number of its own: the rows may be one book's, and are asked (ruling of 2026-12-29)."""
    from test_ledger_identity import _book
    cid, rows = make_case(), _balances(_busy(15), lambda at, balance: Decimal(0))
    register(client, cid, _book("long.csv", "本方账号", MAIN, rows))
    register(client, cid, _book("short.csv", "本方账号", MAIN + "001", [(*row[:5], serial.format(at if questions else 4100300017 + 77919011 * at)) for at, row in enumerate(rows[3:])]))
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (27, questions)


@pytest.mark.parametrize("serial,seconds", [("", 19), ("SYN-BATCH-7", 19), ("", 16), ("", 10)])
def test_equal_rows_without_a_number_of_their_own_are_asked(client, make_case, serial, seconds):
    """Also where one of the two exports writes the minute or the day alone in some of them."""
    from test_ledger_identity import _book
    cid, rows = make_case(), [(*row[:5], serial) for row in _busy(15)]
    register(client, cid, _book("long.csv", "本方账号", MAIN, rows))
    name, data = _book("short.csv", "本方账号", "6217000088880006", rows[3:])
    for stamp, *_ in rows[9:]:
        data = data.replace(f"{stamp:%Y-%m-%d %H:%M:%S}".encode(), f"{stamp:%Y-%m-%d %H:%M:%S}"[:seconds].encode())
    register(client, cid, (name, data))
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (27, 12)
    # A row that only the comparison of two books brings is read like any other: its pairs may meet the rules for those.
    _, read = same_side_pairs._groups(int(cid))
    assert read and all({"lesser", "balanced", "holder", "text", "known", "own"} <= row.keys() for found in read.values() for row in found)


def _coarse(name, rows, seconds, holder="李四"):
    """An export of an account with an unrelated number that writes the day (10) or the minute (16) alone."""
    from test_ledger_identity import _book
    name, data = _book(name, "本方账号", "6217000088880006", rows, holder=holder)
    for stamp, *_ in rows:
        data = data.replace(f"{stamp:%Y-%m-%d %H:%M:%S}".encode(), f"{stamp:%Y-%m-%d %H:%M:%S}"[:seconds].encode())
    return name, data


@pytest.mark.parametrize("first", ["long", "short"])
@pytest.mark.parametrize("seconds", [10, 16])
def test_two_unlike_numbers_are_asked_where_one_export_never_writes_the_second(client, make_case, seconds, first):
    """No row of the one meets a row of the other to the second. Each common row is asked, none is folded."""
    from test_ledger_identity import _book
    cid, rows = make_case(), _busy(15)
    exports = [_book("long.csv", "本方账号", MAIN, rows), _coarse("short.csv", rows[3:], seconds)]
    for export in exports if first == "long" else exports[::-1]:
        register(client, cid, export)
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (27, 12)
    assert account_identity.repeats(int(cid), MAIN, "6217000088880006")["total"] == 12


@pytest.mark.parametrize("seconds", [10, 16])
@pytest.mark.parametrize("change,holder", [
    # Two balances in common.
    (lambda at, amount, balance: (amount, Decimal(5000 + at % 2)) if at < 6 else (amount, balance), "李四"),
    # Money that comes to an empty account.
    (lambda at, amount, balance: (amount, amount), "李四"),
    # Two holders.
    (lambda at, amount, balance: (amount, balance), "王五"),
], ids=["two balances", "empty account", "two holders"])
def test_two_accounts_that_share_a_few_rows_by_chance_are_not_asked(client, make_case, seconds, change, holder):
    """By the day alone six equal rows say nothing. Written to the minute they are six in a row with nothing between them, and
    with no number on either file: each counts, and is asked (ruling of 2026-12-29), but for two holders."""
    from test_ledger_identity import _book
    cid = make_case()
    rows = [(START + timedelta(days=5 * at, hours=9, seconds=7), COUNTERS[at % 3], side, *change(at, amount, balance), "")
            for at, (_, _, side, amount, balance, _) in enumerate(_busy(12))]
    other = [row if at < 6 else (*row[:3], row[3] + 7, row[4] + 1000, "") for at, row in enumerate(rows)]
    register(client, cid, _book("one.csv", "本方账号", MAIN, rows))
    register(client, cid, _coarse("other.csv", other, seconds, holder))
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (24, 6 if seconds == 16 and holder == "李四" else 0)


def test_rows_of_their_own_on_the_same_days_do_not_silence_the_question(client, make_case):
    """Each of two exports of one book may leave out another payment of the same days: the common ones are asked."""
    from test_ledger_identity import _book
    cid = make_case()
    rows = [(START + timedelta(days=at // 4, hours=9 + at % 4, seconds=7), COUNTERS[at % 3], side, amount, balance, "")
            for at, (_, _, side, amount, balance, _) in enumerate(_busy(20))]
    register(client, cid, _book("one.csv", "本方账号", MAIN, [row for at, row in enumerate(rows) if at not in (9, 13)]))
    register(client, cid, _coarse("other.csv", [row for at, row in enumerate(rows) if at not in (10, 14)], 10))
    assert (_counted(client, cid), same_side_pairs.undecided_count(int(cid))) == (36, 16)


def test_a_large_book_is_read_in_little_memory(client, make_case, database):
    """An interval of a book that holds most of a large case is read without holding the journal of its rows."""
    cid, rows = make_case(), _statement()
    register(client, cid, _export("a.csv", rows))
    count, limit = 60_000, 96 * 1024 ** 2
    db.x("""insert into import_records select r.* replace(100000+i as record_no,100000+i as source_row,
            json_object('filler',repeat(md5(i::varchar),120)) as details_json)
        from import_records r, range(?) t(i) where r.case_id=? and r.record_no=1""", [count, cid])
    db.x("""insert into flows select f.* replace(10000000+i as id,timestamp '2015-01-01'+to_seconds(i*3600) as trade_time)
        from flows f, range(?) t(i) where f.id=(select min(id) from flows where case_id=?)""", [count, cid])
    db.x("""insert into flow_sources select s.* replace(10000000+i as flow_id,100000+i as source_row)
        from flow_sources s, range(?) t(i) where s.case_id=? and s.flow_id=(select min(id) from flows where case_id=?)""", [count, cid, cid])
    day = datetime(2025, 12, 20)
    before = database.memory_bytes(database._limit_text(database.con()))
    try:
        database._set_memory_limit(database.con(), limit)
        with db.import_transaction():
            [found] = interval_walk.read(int(cid), {(ACCOUNT, "CNY", False, day, day + timedelta(days=1))}).values()
    finally:
        database._set_memory_limit(database.con(), before)
    assert found.times() and found.closes()
