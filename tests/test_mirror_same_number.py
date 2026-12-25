"""A payment and a receipt of one time that name each other under one serial number are one transfer (v44).

A pays B 43 at 10:00:00 under one number. No balance proves the pair: the books cover a day or two around it, and B's begins
with it, or writes what is owed.
"""
import pytest

from app import db, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import A, B, C, HEAD, NAMES, OTHER, _rules
from test_mirror_second_review import book

NUMBER = "SYN-Z005"
AT = "2041-03-15 10:00:00"


def _row(own, peer, sign, clock=AT, amount="43.00", balance="", number=NUMBER, account=None):
    return [clock, own, NAMES[own], peer if account is None else account, NAMES.get(peer, ""), "贷" if sign > 0 else "借",
            amount, balance, "CNY", number, "转账", ""]


BEFORE = _row(A, OTHER, 1, "2041-03-14 09:00:00", "500.00", "1000.00", "SYN-Z001")
PAID, GOT = _row(A, B, -1, balance="957.00"), _row(B, A, 1, balance="43.00")
AFTER = _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "950.00", "SYN-Z006")
SPENT = _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "40.00", "SYN-Z009")


def _case(client, make_case, ours, theirs, *others):
    cid = make_case("Synthetic shared number")
    for name, rows in (("a.csv", ours), ("b.csv", theirs), *((f"c{n}.csv", rows) for n, rows in enumerate(others))):
        register(client, cid, book(name, rows, head=HEAD))
    return cid


@pytest.mark.parametrize("ours,theirs", [
    # B's book begins with the receipt.
    ([BEFORE, PAID, AFTER], [GOT, SPENT]),
    # B's is a card's, and its balance is what is owed.
    ([BEFORE, PAID, AFTER], [_row(B, OTHER, -1, "2041-03-12 09:00:00", "50.00", "80.00", "SYN-Z002"),
                             _row(B, A, 1, balance="37.00"), _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "40.00", "SYN-Z009")]),
    # No balances at all; A's book ends where B's begins, both to the second.
    ([_row(A, B, -1), _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", number="SYN-Z006")], [_row(B, A, 1)]),
    ([BEFORE, PAID], [GOT, SPENT]),
    # Another payment to B a minute later, whose receipt B's book lacks.
    ([BEFORE, PAID, _row(A, B, -1, "2041-03-15 10:01:00", balance="914.00", number="SYN-Z007")], [GOT, SPENT]),
    # Another number both books write, on another transfer between them.
    ([BEFORE, PAID, _row(A, B, -1, "2041-03-16 08:00:00", "9.00", "948.00", "SYN-Z008")],
     [GOT, _row(B, A, 1, "2041-03-16 08:00:00", "9.00", "52.00", "SYN-Z008")]),
    # One number for the interest both books are paid at one time, or for a transfer whose fee one book adds to it.
    ([BEFORE, PAID, _row(A, OTHER, 1, "2041-03-16 08:00:05", "0.20", "957.20", "SYN-Z008")],
     [GOT, _row(B, OTHER, 1, "2041-03-16 08:00:05", "0.10", "43.10", "SYN-Z008")]),
    ([BEFORE, PAID, _row(A, B, -1, "2041-03-16 08:00:05", "10.00", "947.00", "SYN-Z008")],
     [GOT, _row(B, A, 1, "2041-03-16 08:00:05", "9.00", "52.00", "SYN-Z008")]),
    # All A held, into an empty account.
    ([_row(A, OTHER, 1, "2041-03-14 09:00:00", "43.00", "43.00", "SYN-Z001"), _row(A, B, -1, balance="0.00")], [GOT, SPENT]),
])
def test_one_number_folds_the_pair_whatever_the_balances_leave_open(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    [pair] = db.q_raw("""select m.rule from mirror_pairs m join effective_flows f on f.id=m.flow_id join effective_flows k
        on k.id=m.kept_id where m.case_id=? and m.flow_id<>m.kept_id and f.amount=43 and f.trade_no=? and k.trade_no=f.trade_no""",
                      [cid, NUMBER])
    assert pair["rule"] == "serial"


OWED = _row(B, OTHER, -1, "2041-03-14 10:00:00", "50.00", "80.00", "SYN-Z002")


@pytest.mark.parametrize("card", [False, True], ids=["account", "card"])
@pytest.mark.parametrize("ours", [[PAID], [PAID, AFTER], [BEFORE, PAID], [BEFORE, PAID, AFTER]], ids=["only", "first", "last", "middle"])
@pytest.mark.parametrize("place", ["only", "first", "last", "middle"])
def test_the_pair_folds_wherever_it_stands_in_either_book(client, make_case, card, ours, place):
    got = _row(B, A, 1, balance="37.00") if card else _row(B, A, 1, balance="93.00")
    before = OWED if card else _row(B, OTHER, 1, "2041-03-14 10:00:00", "50.00", "50.00", "SYN-Z002")
    after = _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "40.00" if card else "90.00", "SYN-Z009")
    theirs = [*([before] if place in {"last", "middle"} else []), got, *([after] if place in {"first", "middle"} else [])]
    assert _rules(_case(client, make_case, ours, theirs)) == ["serial"]


@pytest.mark.parametrize("ours,theirs,others", [
    # A third record writes the number: on another amount, or in a third book.
    ([BEFORE, PAID, _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "950.00")], [GOT, SPENT], []),
    ([BEFORE, PAID, AFTER], [GOT, SPENT], [[_row(C, OTHER, -1, "2041-03-25 09:00:00", "8.00", "10.00")]]),
    # Each book numbers its own rows: another number in both stands on rows that are no payment and its receipt.
    ([BEFORE, PAID, AFTER], [GOT, _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "40.00", "SYN-Z006")], []),
    # Another number, second or amount, an account not written in full, a number that is only the time.
    ([BEFORE, PAID, AFTER], [_row(B, A, 1, balance="43.00", number="SYN-Z105"), SPENT], []),
    ([BEFORE, PAID, AFTER], [_row(B, A, 1, "2041-03-15 10:00:01", balance="43.00"), SPENT], []),
    ([BEFORE, PAID, AFTER], [_row(B, A, 1, amount="43.01", balance="43.01"), SPENT], []),
    ([BEFORE, PAID, AFTER], [_row(B, A, 1, balance="43.00", account="6222****0001"), SPENT], []),
    ([BEFORE, _row(A, B, -1, balance="957.00", number="20410315100000"), AFTER],
     [_row(B, A, 1, balance="43.00", number="20410315100000"), SPENT], []),
    *(([BEFORE, _row(A, B, -1, "2041-03-15 10:15:23", balance="957.00", number=number), AFTER],
       [_row(B, A, 1, "2041-03-15 10:15:23", balance="43.00", number=number), SPENT], [])
      for number in ("101523", "15101523", "0315101523", "410315101523")),
    # A's book gives each batch one number: this one's payment and receipt may be two of it.
    ([BEFORE, *(_row(A, B, -1, f"2041-03-14 {hour}:00:00", f"{hour}.00", number="SYN-Z003") for hour in (11, 12)),
      _row(A, B, -1), AFTER], [_row(B, A, 1), SPENT], []),
    # A number that is the time, where the cell leaves out its seconds.
    ([BEFORE, _row(A, B, -1, "2041-03-15 10:15", balance="957.00", number="20410315101523"), AFTER],
     [_row(B, A, 1, "2041-03-15 10:15", balance="43.00", number="20410315101523"), SPENT], []),
    # The same batches, on what B pays A.
    ([BEFORE, *(_row(A, B, 1, f"2041-03-14 {hour}:00:00", f"{hour}.00", number="SYN-Z003") for hour in (11, 12)),
      _row(A, B, -1), AFTER], [_row(B, A, 1), SPENT], []),
    # Another number in both books, on rows of one day, or one minute, that write no more.
    *(([BEFORE, PAID, _row(A, OTHER, -1, clock, "7.00", number="SYN-Z008")],
       [GOT, _row(B, OTHER, -1, clock, "3.00", number="SYN-Z008")], []) for clock in ("2041-03-16", "2041-03-16 08:00")),
    # To the minute in one book, and in the other a second receipt within it.
    ([BEFORE, _row(A, B, -1, AT[:-3], balance="957.00"), AFTER],
     [_row(B, A, 1, balance="43.00"), _row(B, A, 1, "2041-03-15 10:00:40", balance="86.00", number="SYN-Z007"), SPENT], []),
    # Sent back, and written under the payee: the balance is the one the payment left from.
    ([BEFORE, PAID, AFTER], [_row(B, A, 1, balance="1000.00"), SPENT], []),
    # To the minute, one book ends where the other begins.
    ([BEFORE, _row(A, B, -1, AT[:-3], balance="957.00")], [_row(B, A, 1, AT[:-3], balance="43.00"), SPENT], []),
    # To the minute, with another payment and receipt of the amount in it.
    ([BEFORE, _row(A, B, -1, AT[:-3], balance="957.00"), _row(A, B, -1, AT[:-3], balance="914.00", number="SYN-Z007"), AFTER],
     [_row(B, A, 1, AT[:-3], balance="43.00", number="SYN-Z007"), _row(B, A, 1, AT[:-3], balance="86.00"), SPENT], []),
    # The day only.
    ([BEFORE, _row(A, B, -1, AT[:10], balance="957.00"), AFTER], [_row(B, A, 1, AT[:10], balance="43.00"), SPENT], []),
])
def test_a_number_that_tells_nothing_leaves_the_pair_to_the_other_rules(client, make_case, ours, theirs, others):
    assert _rules(_case(client, make_case, ours, theirs, *others)) == []


def test_only_the_pair_the_user_told_apart_stays_two(client, make_case):
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [GOT, SPENT])
    payer, payee = (row["id"] for row in db.q_raw(
        "select id from flows where case_id=? and amount=43 order by self_account", [cid]))
    assert [pair[2] for pair in mirror_pairs.proved(cid)] == ["serial"]
    assert mirror_pairs.proved(cid, apart=frozenset({frozenset((payer, payee))})) == []
    other = db.q_raw("select id from flows where case_id=? and trade_no='SYN-Z009'", [cid])[0]["id"]
    assert [pair[2] for pair in mirror_pairs.proved(cid, apart=frozenset({frozenset((payer, other))}))] == ["serial"]


def test_a_third_record_of_the_number_undoes_the_fold(client, make_case):
    cid = _case(client, make_case, [BEFORE, PAID, AFTER], [GOT, SPENT])
    assert _rules(cid) == ["serial"]
    register(client, cid, book("late.csv", [_row(C, OTHER, -1, "2041-03-25 09:00:00", "8.00", "10.00")], head=HEAD))
    assert _rules(cid) == []
