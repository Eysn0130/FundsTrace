"""A payment and a receipt of one time that name each other under one serial number are one transfer (v44).

A pays B 43 at 10:00:00 under one number. No balance proves the pair: the books cover a day or two around it, and B's begins
with it, or writes what is owed.
"""
from datetime import datetime

import pytest

from app import db, mirror_pairs, mirror_same_number
from app.services import import_posting_overlap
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


def _lacking(own, sign, clock, balances=True):
    """A book of a payment (or its receipt) between two rows, where its balances leave out another 43 beside it."""
    peer, start = (B if own == A else A), 1000
    figures = [start, start + sign * 86, start + sign * 86 - 7] if balances else [""] * 3
    return [_row(own, OTHER, 1, "2041-03-05 09:00:00", "500.00", str(figures[0]), f"SYN-{own[-1]}1"),
            _row(own, peer, sign, clock, balance=str(figures[1])),
            _row(own, OTHER, -1, "2041-03-24 09:00:00", "7.00", str(figures[2]), f"SYN-{own[-1]}2")]


def _whole(own, sign, clock):
    rows = _lacking(own, sign, clock)
    rows[1][7], rows[2][7] = str(1000 + sign * 43), str(1000 + sign * 43 - 7)
    return rows


@pytest.mark.parametrize("clock,folds", [(AT, True), (AT[:-3], False)], ids=["second", "minute"])
@pytest.mark.parametrize("short", ["payer", "payee"])
def test_a_book_short_of_a_row_beside_a_whole_one(client, make_case, clock, folds, short):
    # The other book whole, no second transfer was left out of both; a clock without seconds is not relied on.
    ours = _lacking(A, -1, clock) if short == "payer" else _whole(A, -1, clock)
    theirs = _lacking(B, 1, clock) if short == "payee" else _whole(B, 1, clock)
    assert (_rules(_case(client, make_case, ours, theirs)) == ["serial"]) is folds


@pytest.mark.parametrize("clock", [AT, AT[:-3]], ids=["second", "minute"])
@pytest.mark.parametrize("short", ["payer", "payee"])
def test_a_book_short_of_a_row_leaves_the_number_two_transfers(client, make_case, clock, short):
    # One number for a batch of two payments of 43, and each book lacks a half of one. Only one tells so by its balances.
    ours, theirs = _lacking(A, -1, clock, short == "payer"), _lacking(B, 1, clock, short == "payee")
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == []
    assert len(db.q_raw("select 1 from mirror_group_members where case_id=?", [cid])) == 2


@pytest.mark.parametrize("short", ["payer", "payee"])
@pytest.mark.parametrize("cells", [{8: "币种甲"}, {5: ""}, {8: "USD"}], ids=["currency", "direction", "dollars"])
def test_a_row_of_another_amount_beside_the_gap_does_not_make_the_book_whole(client, make_case, short, cells):
    # What the balances miss is not told by 7.00 in a currency nobody knows, nor by 7.00 that was not entered.
    ours, theirs = _lacking(A, -1, AT, short == "payer"), _lacking(B, 1, AT, short == "payee")
    beside = _row(A if short == "payer" else B, OTHER, -1, "2041-03-15 10:00:20", "7.00", number="SYN-Z031")
    for column, value in cells.items():
        beside[column] = value
    cid = _case(client, make_case, ours, theirs)
    register(client, cid, book("beside.csv", [beside], head=HEAD))
    assert _rules(cid) == []


CLOCK = datetime(2041, 3, 5, 9, 7, 3)
SECONDS = 2246087223  # CLOCK in UTC


@pytest.mark.parametrize("digits,minute,told", [
    *((digits, False, True) for digits in (
        "20410305090703", "410305090703", "0305090703", "05090703", "090703", "05032041090703", "03052041090703", "050341090703",
        "00000020410305090703", "000000090703", "20410305090703000", "20410305090703000000000", "204103050907", "20410305",
        "09070320410305", "09070305032041", "2041064090703", str(SECONDS), str(SECONDS - 8 * 3600), "0000" + str(SECONDS), f"{SECONDS - 8 * 3600}123", f"{SECONDS}000000")),
    *((digits, True, True) for digits in ("20410305090758", "05032041090758", "00000020410305090758", "20410305090758000",
                                          str(SECONDS + 40), f"{SECONDS + 40 - 8 * 3600}123")),
    # A time and more is a number of its own, and so is another time, or any other number.
    *((digits, False, False) for digits in ("20410305090703000417", "20410305090758", "20410306090703", str(SECONDS + 1),
                                            str(SECONDS + 100 * 3600), "10002692543000467", "417", "")),
    *((digits, True, False) for digits in ("20410305090758000417", "20410305090861", str(SECONDS + 61))),
])
def test_a_number_that_only_writes_the_time_is_known_however_it_is_written(digits, minute, told):
    clock = CLOCK.replace(second=0) if minute else CLOCK
    assert mirror_same_number._tells(digits, clock, minute) is told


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
    # A filler that column after column repeats.
    *(([_row(A, OTHER, 1, "2041-03-14 09:00:00", "500.00", "1000.00", filler), _row(A, B, -1, balance="957.00", number=filler),
        _row(A, OTHER, -1, "2041-03-16 09:00:00", "7.00", "950.00", filler)],
       [_row(B, A, 1, balance="43.00", number=filler), _row(B, OTHER, -1, "2041-03-16 11:00:00", "3.00", "40.00", filler)], [])
      for filler in ("SYNFILL999999", "0", "-", "NULL")),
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
      for number in ("101523", "15101523", "0315101523", "410315101523", "15032041101523", "00000020410315101523",
                     str(int((datetime(2041, 3, 15, 2, 15, 23) - datetime(1970, 1, 1)).total_seconds())))),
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


@pytest.mark.parametrize("number,morning,evening", [
    # The time at seven past nine in the morning; at nine in the evening, a clock of twelve hours writes the same.
    ("2041/3/15 9:07:03", True, True), ("2041-3-15 9:07:03", True, True), ("SYN 20410315090703", True, True), ("090703", True, True),
    # As Greenwich reads it.
    ("20410315010703", True, True), ("20410315130703", False, True),
    ("SYN-1-23", False, False), ("20410315110703", False, False), ("010703", False, False),
])
def test_a_serial_that_is_the_time_is_known_through_its_separators(number, morning, evening):
    for hour, told in ((9, morning), (21, evening)):
        row = {"id": 1, "trade_no": number, "trade_time": datetime(2041, 3, 15, hour, 7, 3), "trade_time_utc": None}
        assert mirror_same_number._only_time(row, mirror_pairs._Dated()) is told


@pytest.mark.parametrize("word", ["网银转账", "TRANSFER", "0-0-0"])
def test_one_word_in_both_number_cells_folds_nothing(client, make_case, word):
    """A bank writes such a word on every row. With a number in its place the pair folds (above)."""
    named = lambda row: (*row[:9], word, *row[10:])
    cid = _case(client, make_case, [BEFORE, named(PAID), AFTER], [named(GOT), SPENT])
    assert _rules(cid) == [] and len(db.q_raw("select 1 from mirror_group_members where case_id=?", [cid])) == 2


@pytest.mark.parametrize("cell", ["", "-", "网银转账", "ＴＲＡＮＳＦＥＲ", "NaN", "000000", "0-0-0", "00.00"])
def test_every_rule_reads_a_number_cell_as_the_import_does(cell):
    assert import_posting_overlap.is_placeholder(cell)
    assert mirror_pairs._serial(cell) is mirror_pairs._evident_serial(cell) is mirror_pairs._plain_serial({"trade_no": cell}) is None


# A book takes 43 in and pays it on in the same second, and the bank gives the whole way one number.
def _but(row, **cells):
    return [cells.get(f"_{place}", cell) for place, cell in enumerate(row)]


FAR = "777777777"  # No account of the case.
EMPTY = _row(A, OTHER, 1, "2041-03-14 09:00:00", "5.00", "5.00", "SYN-Z001")
IN, ON = _row(A, FAR, 1, balance="48.00"), _row(A, B, -1, balance="5.00")
LATER = _row(A, OTHER, -1, "2041-03-16 09:00:00", "1.00", "4.00", "SYN-Z006")
OUT = _row(B, FAR, -1, balance="0.00")
QUIET = _row(B, OTHER, 1, "2041-03-16 11:00:00", "3.00", "3.00", "SYN-Z009")


@pytest.mark.parametrize("ours,theirs", [
    ([EMPTY, IN, ON, LATER], [GOT, SPENT]),
    ([BEFORE, PAID, AFTER], [GOT, OUT, QUIET]),
    ([EMPTY, IN, ON, LATER], [GOT, OUT, QUIET]),
    # Paid first, and covered in the same second.
    ([_but(EMPTY, _6="50.00", _7="50.00"), _but(ON, _7="7.00"), _but(IN, _7="50.00"), _but(LATER, _7="49.00")], [GOT, SPENT]),
], ids=["came-in", "went-on", "both", "covered-after"])
def test_money_passed_on_under_one_number_is_still_one_transfer(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    pairs = db.q_raw("""select m.rule,p.self_account paid,g.self_account got from mirror_pairs m join flows p on p.id in (m.flow_id,m.kept_id) and p.self_account=p.payer_account
        join flows g on g.id in (m.flow_id,m.kept_id) and g.self_account=g.payee_account where m.case_id=? and m.flow_id<>m.kept_id""", [cid])
    assert [(row["rule"], row["paid"], row["got"]) for row in pairs] == [("serial", A, B)]


@pytest.mark.parametrize("ours,theirs", [
    # The further row names nobody, a number cut short, or the other book.
    ([EMPTY, _but(IN, _3=""), ON, LATER], [GOT, SPENT]),
    ([EMPTY, _but(IN, _3="7777****77"), ON, LATER], [GOT, SPENT]),
    ([EMPTY, _row(A, B, 1, balance="48.00"), ON, LATER], [GOT, SPENT]),
    # Another sum, another second, or two of them.
    ([EMPTY, _but(IN, _6="44.00", _7="49.00"), _but(ON, _7="6.00"), _but(LATER, _7="5.00")], [GOT, SPENT]),
    ([EMPTY, _but(IN, _0="2041-03-15 09:59:59"), ON, LATER], [GOT, SPENT]),
    ([EMPTY, IN, _but(IN, _3="888888888", _7="91.00"), _but(ON, _7="48.00"), _but(LATER, _7="47.00")], [GOT, SPENT]),
    # It is a payment of the paying book: a batch, of which the receipt may be either's.
    ([BEFORE, PAID, _but(PAID, _3=FAR, _7="914.00")], [GOT, SPENT]),
    # The balances put another row between it and the payment, or there are none.
    ([EMPTY, IN, _row(A, OTHER, -1, amount="1.00", balance="47.00", number="SYN-Z003"), _but(ON, _7="4.00"), _but(LATER, _7="3.00")], [GOT, SPENT]),
    ([_but(row, _7="") for row in (EMPTY, IN, ON, LATER)], [_but(GOT, _7=""), _but(SPENT, _7="")]),
], ids=["blank", "masked", "sent-back", "another-sum", "another-second", "two", "batch", "between", "no-balances"])
def test_a_further_row_that_may_be_a_half_leaves_the_number_unproven(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    assert "serial" not in _rules(cid)


PART = "2041-03-01 10:00:07"  # Two weeks before, B is paid 30 and 2 in one second under one number of their own.


def _parts(own, *sums, clocks=(PART,) * 3):
    left, rows = (100 if own == A else 0), []
    for clock, amount in zip(clocks, sums):
        left += amount if own == B else -amount
        rows.append(_row(own, B if own == A else A, 1 if own == B else -1, clock, f"{amount}.00", f"{left}.00", "SYN-P001"))
    return rows


def _with_parts(ours, theirs, *, chain=True, balances=True):
    """A's book: its parts, then 43 taken in and paid on. B's: its parts, the 43, and two rows of its own."""
    start, held = _row(A, OTHER, 1, "2041-02-20 09:00:00", "100.00", "100.00", "SYN-Z011"), sum(int(row[6][:-3]) for row in theirs)
    left = 100 - sum(int(row[6][:-3]) for row in ours)
    got = _but(GOT, _7=f"{held + 43}.00" if balances else ""), _but(SPENT, _7=f"{held + 40}.00" if balances else "")
    last = _row(B, OTHER, -1, "2041-03-25 11:00:00", "1.00", f"{held + 39}.00" if balances else "", "SYN-Z012")
    if chain:
        rows = [_but(row, _7=f"{left + int(row[7][:-3])}.00") for row in (EMPTY, IN, ON, LATER)]
        if not balances:  # Only the two rows of the chain state one: they adjoin, and nothing tells the book is whole there.
            rows[0], rows[3] = _but(rows[0], _7=""), _but(rows[3], _7="")
    else:
        rows = [BEFORE, PAID, AFTER]
    return [start, *ours, *rows], [*theirs, *got, last]


@pytest.mark.parametrize("ours,theirs,options,folds", [
    # Each part has its payment and its receipt.
    ((30, 2), (30, 2), {}, True),
    ((30, 2), (30, 2), {"chain": False}, True),
    # B's statement has the small one twice, A's once: a half is missing somewhere. Whole balances tell that none is missing beside the 43.
    ((30, 2), (30, 2, 2), {}, True),
    ((30, 2), (30, 2), {"balances": False}, True),
    ((30, 2), (30, 2, 2), {"balances": False}, False),
    ((30, 2, 2), (30, 2), {"balances": False}, False),
    # The 43 stand under a number that no money coming in explains.
    ((30, 2), (30, 2, 2), {"chain": False}, False),
    # Equal sums under one number, or a number used again at another time, are batches.
    ((30, 30), (30, 30), {}, False),
    ((30, 2), (30, 2), {"clocks": (PART, "2041-03-01 11:00:07")}, False),
    ((30, 2), (30, 2), {"clocks": ("2041-03-01 10:00",) * 2}, False),
], ids=["even", "even-without-a-chain", "uneven-whole", "even-not-shown-whole", "uneven-receipts", "uneven-payments", "uneven-without-a-chain", "equal-sums", "two-times", "minute"])
def test_a_movement_in_parts_is_no_batch_where_each_part_has_both_halves(client, make_case, ours, theirs, options, folds):
    options = dict(options)
    clocks = options.pop("clocks", (PART,) * 3)
    a, b = _with_parts(_parts(A, *ours, clocks=clocks), _parts(B, *theirs, clocks=clocks), **options)
    cid = _case(client, make_case, a, b)
    rules = [row["rule"] for row in db.q_raw("select m.rule from mirror_pairs m join flows f on f.id=m.flow_id where m.case_id=? and m.flow_id<>m.kept_id and f.amount=43", [cid])]
    assert ("serial" in rules) is folds
