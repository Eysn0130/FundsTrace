"""The ``mutual`` rule where one ledger was delivered under two numbers and is counted once, though nothing says the
numbers are one account: the payer's book still names whichever number it knows."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, START, THIRD, _busy
from test_ledger_identity_copies import OTHER_CARD, _sheet

PAYS, SHOP = "6217000000000777", "6217000000000801"
SUM, AT = Decimal("777.77"), START + timedelta(days=4, hours=1)


def _with(*clocks):
    """The busy ledger with one more receipt from PAYS at each of these times."""
    more = [(clock, PAYS, "贷", SUM, None, f"SYN-IN-{number}") for number, clock in enumerate(clocks)]
    rows, balance = [], Decimal(20000)
    for clock, peer, side, amount, _, serial in sorted([*_busy(), *more]):
        balance += amount if side == "贷" else -amount
        rows.append((clock, peer, side, amount, balance, serial))
    return rows


def _payer(*payments):
    """PAYS' own book, which writes no balances: ``(time, number paid)``, among business of its own."""
    ends = [(AT - timedelta(days=30), SHOP, "5.00"), (AT + timedelta(days=30), SHOP, "6.00")]
    lines = [f"{clock:%Y-%m-%d %H:%M:%S},{PAYS},张三,{peer},{'李四' if peer else ''},借,{amount},"
             for clock, peer, amount in sorted([*ends, *((clock, peer, SUM) for clock, peer in payments)])]
    return "payer.csv", "\n".join(["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额", *lines, ""]).encode()


def _case(client, make_case, payments, receipts=(AT + timedelta(seconds=4),), copies=True):
    cid, rows = make_case("Synthetic copies of one ledger"), _with(*receipts)
    copy = len(rows) - 5  # The second number lacks one posting, so the two are counted once and not one account.
    listed = [(ACCOUNT, rows), (THIRD, rows[:copy] + rows[copy + 1:])] if copies else [(ACCOUNT, rows)]
    first = register(client, cid, _payer(*payments))
    register(client, cid, _sheet("listed.csv", listed))
    _settle(cid, copies)
    return cid, first


def _settle(cid, copies=True):
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    verdicts = {row["verdict"] for row in db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid])}
    assert (account_identity.ONCE in verdicts) is copies


def _pairs(cid):
    return [row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])]


def _counted(client, cid):
    """How many payments of the sum the case counts."""
    return db.q_raw("""select count(distinct coalesce(p.kept_id,s.kept_id,f.id)) n from flows f
        left join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id
        left join mirror_pairs p on p.case_id=f.case_id and p.flow_id=coalesce(s.kept_id,f.id)
        where f.case_id=? and f.amount=?""", [cid, SUM])[0]["n"]


@pytest.mark.parametrize("copies", [False, True])
@pytest.mark.parametrize("paid", [ACCOUNT, THIRD])
def test_a_payment_meets_its_receipt_under_either_number(client, make_case, paid, copies):
    if paid == THIRD and not copies:
        return
    cid, _ = _case(client, make_case, [(AT, paid)], copies=copies)
    assert _pairs(cid) == ["mutual"] and _counted(client, cid) == 1


@pytest.mark.parametrize("paid", [ACCOUNT, THIRD])
@pytest.mark.parametrize("second", [
    timedelta(seconds=1), timedelta(seconds=90), timedelta(days=3)], ids=["at once", "in the window", "days later"])
@pytest.mark.parametrize("named", ["the other number", "nobody"])
def test_a_second_payment_that_may_mean_the_same_ledger_keeps_both_waiting(client, make_case, paid, second, named):
    other = {ACCOUNT: THIRD, THIRD: ACCOUNT}[paid] if named == "the other number" else ""
    cid, _ = _case(client, make_case, [(AT, paid), (AT + second, other)])
    assert _pairs(cid) == [] and _counted(client, cid) == 3


def test_one_receipt_is_never_the_other_side_of_two_payments(client, make_case):
    """One payment to each number, and one receipt, which both numbers hold."""
    later = AT + timedelta(seconds=30)
    cid, _ = _case(client, make_case, [(AT, ACCOUNT), (later, THIRD)], receipts=(AT + timedelta(seconds=15),))
    assert _pairs(cid) == [] and _counted(client, cid) == 3


def test_withdrawing_the_payers_book_leaves_the_receipt_alone(client, make_case):
    cid, payer = _case(client, make_case, [(AT, THIRD)])
    assert _pairs(cid) == ["mutual"]
    assert withdraw(client, cid, payer) == 200
    _settle(cid)
    assert _pairs(cid) == [] and _counted(client, cid) == 1


@pytest.mark.parametrize("paid", [ACCOUNT, THIRD])
def test_a_pair_told_apart_stays_apart_under_either_number(client, make_case, paid):
    cid, _ = _case(client, make_case, [(AT, paid)])
    [pair] = db.q_raw("select kept_id,peer_id from mirror_pairs where case_id=? and flow_id=kept_id", [cid])
    ids = [pair["kept_id"], pair["peer_id"]]
    from app import mirror_mutual, mirror_pairs
    classes = mirror_pairs._Classes(cid)
    serials = mirror_pairs._Serials(cid, mirror_pairs._mark_reused(
        mirror_pairs._rule_candidates(cid, classes.books), classes.reused_numbers))
    assert len(mirror_mutual.folds(cid, classes, {}, frozenset(), serials)) == 1
    assert not mirror_mutual.folds(cid, classes, {}, classes.expand({frozenset(ids)}), serials)
    # What another rule or the user decided of the row kept holds for its copy.
    assert not mirror_mutual.folds(cid, classes, {ids[0]: -1, ids[1]: -2}, frozenset(), serials)


def _own(name, own, moves, holder="张三", named=""):
    """A book without balances: ``(time, other number, direction, amount)``; ``named`` is whom it names there."""
    ends = [(AT - timedelta(days=30), SHOP, "借", "5.00"), (AT + timedelta(days=30), SHOP, "借", "6.00")]
    rows = [f"{clock:%Y-%m-%d %H:%M:%S},{own},{holder},{peer},{named if peer != SHOP else ''},{side},{amount},"
            for clock, peer, side, amount in sorted([*ends, *moves])]
    return name, "\n".join(["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额", *rows, ""]).encode()


def _several(client, make_case, payer, *others, lacking=()):
    """The ledger under three numbers, each but the first without a posting of its own; ``lacking`` hold no receipt."""
    cid, rows = make_case("Synthetic copies beside other books"), _with(AT + timedelta(seconds=4))
    late = len(rows) - 5
    listed = [(own, [row for at, row in enumerate(rows) if at != without and (own not in lacking or row[3] != SUM)])
              for own, without in ((ACCOUNT, None), (THIRD, late), (OTHER_CARD, late - 7))]
    for book in (payer, *others, _sheet("listed.csv", listed)):
        register(client, cid, book)
    _settle(cid)
    return _pairs(cid), _counted(client, cid)


@pytest.mark.parametrize("paid", [ACCOUNT, OTHER_CARD])
def test_one_of_three_numbers_meets_the_receipt(client, make_case, paid):
    """The control of the cases below, in which the payer's book names nobody."""
    assert _several(client, make_case, _own("payer.csv", PAYS, [(AT, paid, "借", SUM)])) == (["mutual"], 1)


@pytest.mark.parametrize("paid,also", [(THIRD, ACCOUNT), (ACCOUNT, OTHER_CARD)])
def test_a_second_payment_to_a_number_whose_book_lacks_the_receipt_keeps_both_waiting(client, make_case, paid, also):
    payer = _own("payer.csv", PAYS, [(AT, paid, "借", SUM), (AT + timedelta(seconds=1), also, "借", SUM)])
    assert _several(client, make_case, payer, lacking=(also,)) == ([], 3)


def test_the_book_of_the_number_paid_must_hold_the_receipt(client, make_case):
    assert _several(client, make_case, _own("payer.csv", PAYS, [(AT, THIRD, "借", SUM)]), lacking=(THIRD,)) == ([], 2)


@pytest.mark.parametrize("sent,paid", [(ACCOUNT, THIRD), (THIRD, ACCOUNT)])
def test_an_older_return_from_another_number_keeps_the_pair_waiting(client, make_case, sent, paid):
    payer = _own("payer.csv", PAYS, [(AT - timedelta(days=20), sent, "贷", SUM), (AT, paid, "借", SUM)])
    assert _several(client, make_case, payer) == ([], 3)


@pytest.mark.parametrize("named,paid", [(ACCOUNT, THIRD), (THIRD, ACCOUNT)])
def test_a_third_book_naming_another_number_keeps_the_pair_waiting(client, make_case, named, paid):
    other = _own("third.csv", "6217000000000900", [(AT + timedelta(minutes=5), named, "借", SUM)], holder="孙七")
    assert _several(client, make_case, _own("payer.csv", PAYS, [(AT, paid, "借", SUM)]), other) == ([], 3)


def test_the_ledger_says_who_holds_it_under_each_of_its_numbers(client, make_case):
    """Two books call the number 王五; the ledger itself says 李四."""
    other = _own("third.csv", "6217000000000900", [(AT + timedelta(days=25), THIRD, "借", "9.00")], holder="孙七", named="王五")
    assert _several(client, make_case, _own("payer.csv", PAYS, [(AT, THIRD, "借", SUM)], named="王五"), other) == ([], 2)


ELSE = "6217000000000955"


def _again(client, make_case, days=3, same=False, paid=None, got=None):
    """As above, but the two books meet on several days, each time in an amount of its own (or in the ``same``).
    ``paid``, ``got``: (seconds later, name) of a row of that book with somebody else on each day, of the same amount;
    ``paid`` may write "day" or "midnight" in place of a time."""
    sums, clocks = [SUM + (0 if same else at) for at in range(days)], [AT + timedelta(days=at) for at in range(days)]
    rows, balance = [], Decimal(20000)
    receipts = [(clock + timedelta(seconds=4), PAYS, "贷", amount, None, f"SYN-IN-{at}") for at, (clock, amount) in enumerate(zip(clocks, sums))]
    receipts += [(clock + timedelta(seconds=got[0]), ELSE, "贷", amount, None, f"SYN-ELSE-{at}")
                 for at, (clock, amount) in enumerate(zip(clocks, sums)) if got]
    for clock, peer, side, amount, _, serial in sorted([*_busy(), *receipts]):
        balance += amount if side == "贷" else -amount
        rows.append((clock, peer, side, amount, balance, serial))
    cid, late = make_case("Synthetic name again and again"), len(rows) - 5
    moves = [(clock, THIRD, "借", amount) for clock, amount in zip(clocks, sums)]
    moves += [(clock.replace(hour=0, minute=0, second=0) if paid[0] in ("day", "midnight") else clock + timedelta(seconds=paid[0]),
               ELSE, "借", amount) for clock, amount in zip(clocks, sums) if paid]
    name, book = _own("payer.csv", PAYS, moves, named="王五")
    if paid:
        book = book.replace(f"{ELSE},王五".encode(), f"{ELSE},{paid[1]}".encode())
    if paid and paid[0] == "day":
        book = book.replace(b" 00:00:00,", b",")
    register(client, cid, (name, book))
    register(client, cid, _own("third.csv", "6217000000000900", [(AT + timedelta(days=25), THIRD, "借", "9.00")], holder="孙七", named="王五"))
    register(client, cid, _sheet("listed.csv", [(ACCOUNT, rows), (THIRD, rows[:late] + rows[late + 1:])]))
    _settle(cid)
    return cid


@pytest.mark.parametrize("days,met", [(2, 0), (3, 3)])
def test_a_name_does_not_part_two_books_that_meet_again_and_again(client, make_case, days, met):
    cid = _again(client, make_case, days)
    assert _pairs(cid) == ["mutual_name"] * met
    from app import mirror_pairs
    paid = [row["id"] for row in db.q_raw("select id from flows where case_id=? and self_account=? and amount>=?", [cid, PAYS, SUM])]
    told = mirror_pairs.rule_pairs(cid, paid)
    assert len(told) == met and all("户名不同" in one["statement"] and "可改答为两笔" in one["statement"] for one in told.values())


def test_one_amount_again_and_again_is_not_enough_against_a_name(client, make_case):
    assert _pairs(_again(client, make_case, same=True)) == []


@pytest.mark.parametrize("beside", [
    {"paid": (3, "")}, {"paid": (3, "李四（工资）")}, {"paid": (-60, "李**")}, {"paid": (300, "赵六")}, {"got": (3, "")}],
    ids=["paid nobody", "paid the holder with a note", "paid the holder masked", "paid another later", "got from another"])
def test_a_name_counts_where_the_same_was_paid_to_another_number_at_that_moment(client, make_case, beside):
    """The ledger may have been delivered under a number that is not its own: the receipt is then the other payment's."""
    assert _pairs(_again(client, make_case, **beside)) == []


def test_the_same_paid_to_another_number_an_hour_later_changes_nothing(client, make_case):
    assert _pairs(_again(client, make_case, paid=(3600, "赵六"))) == ["mutual_name"] * 3


@pytest.mark.parametrize("days,met", [(3, 0), (4, 3)])
def test_a_pair_that_fails_another_check_does_not_count_for_the_name(client, make_case, monkeypatch, days, met):
    from app import mirror_same_number
    monkeypatch.setattr(mirror_same_number, "sent_back", lambda payment, receipt, owed: payment["amount"] == SUM)
    assert _pairs(_again(client, make_case, days)) == ["mutual_name"] * met


def test_two_accounts_with_receipts_of_their_own_are_never_read_for_each_other(client, make_case):
    one, two = _with(AT + timedelta(seconds=4)), _with(AT + timedelta(seconds=8))
    two = [(*row[:5], "SYN-IN-OTHER") if row[3] == SUM else row for row in two]
    for paid, expected in (((ACCOUNT, THIRD), {(ACCOUNT, 4), (THIRD, 8)}), ((ACCOUNT,), set()), ((THIRD,), set())):
        cid = make_case("Synthetic two accounts " + "".join(paid))
        register(client, cid, _own("payer.csv", PAYS, [(AT + timedelta(seconds=at), to, "借", SUM) for at, to in enumerate(paid)]))
        register(client, cid, _sheet("listed.csv", [(ACCOUNT, one), (THIRD, two)]))
        account_identity.ensure_all()
        assert account_identity.wait_idle(120)
        met = db.q_raw("""select f.payee_account paid,g.self_account own,g.trade_time clock from mirror_pairs m join flows f on f.id=m.flow_id
            join flows g on g.id=m.peer_id where m.case_id=? and m.flow_id<>m.peer_id and f.self_account=?""", [cid, PAYS])
        assert {(row["own"], (row["clock"] - AT).seconds) for row in met} == expected and all(row["paid"] == row["own"] for row in met)


@pytest.mark.parametrize("written", ["day", "midnight"])
def test_another_payment_without_a_time_may_be_the_one_meant(client, make_case, written):
    assert _pairs(_again(client, make_case, paid=(written, "赵六"))) == []


@pytest.mark.parametrize("beside", [False, True])
@pytest.mark.parametrize("named", [ACCOUNT, THIRD])
def test_the_ledger_that_pays_may_be_the_one_under_several_numbers(client, make_case, named, beside):
    """It pays PAYS on three days and, ``beside``, the same to another number three seconds later; PAYS' book names ``named``."""
    clocks = [AT + timedelta(days=at) for at in range(3)]
    moves = [(clock, PAYS, "借", SUM + at, None, f"SYN-OUT-{at}") for at, clock in enumerate(clocks)]
    moves += [(clock + timedelta(seconds=3), ELSE, "借", SUM + at, None, f"SYN-ELSE-{at}") for at, clock in enumerate(clocks) if beside]
    rows, balance = [], Decimal(20000)
    for clock, peer, side, amount, _, serial in sorted([*_busy(), *moves]):
        balance += amount if side == "贷" else -amount
        rows.append((clock, peer, side, amount, balance, serial))
    cid, late = make_case("Synthetic ledger of several numbers that pays"), len(rows) - 5
    register(client, cid, _own("payee.csv", PAYS, [(clock + timedelta(seconds=5), named, "贷", SUM + at) for at, clock in enumerate(clocks)], named="王五"))
    register(client, cid, _sheet("listed.csv", [(ACCOUNT, rows), (THIRD, rows[:late] + rows[late + 1:])]))
    _settle(cid)
    found = _pairs(cid)
    assert found == [] if beside else len(found) == 3 and set(found) <= {"mutual", "mutual_name"}
