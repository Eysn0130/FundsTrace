"""Two accounts of one person that print one card, and whose rows name that card as the other end (ruling of 2027-01-02).

The layout of the file decides nothing: under general headings the holder's name stands on every row, and the transfer used to
be taken for a move inside one account. Where the card is these two accounts' alone, only the other account can be meant.
"""
import pytest

from app import db, mirror_pairs
from test_cross_source_support import register
from test_folder_evidence import accepted, table, transaction
from test_mirror_cards import A, B, CB, D, SHOP, _state

LAYOUTS = ["fixed", "general"]
OPENS, CLOSES = "2041-02-10 09:00:00", "2041-04-20 09:00:00"


def _rows(own, count, *, balances=True, opens=True, closes=False, more=()):
    """(time, way, counterparty, amount, balance) of a book: each day one transfer, out of A and into B on the even days and back on the
    odd ones, of an amount of its own. ``more``: further rows. ``opens``, ``closes``: business of its own long before and after."""
    rows = [(OPENS, "进", SHOP, 1)] * opens
    for day in range(count):
        out = (own == A) is (day % 2 == 0)
        rows.append((f"2041-03-{day + 2:02d} 10:00:0{0 if out else 2}", "出" if out else "进", CB, 300 + 7 * day))
    left, book = 50000, []
    for clock, way, peer, amount in sorted([*rows, *more, *[(CLOSES, "进", SHOP, 1)] * closes]):
        left += amount if way == "进" else -amount
        book.append((clock, way, peer, f"{amount}.00", f"{left}.00" if balances else ""))
    return book


def _file(layout, own, rows):
    if layout == "general":
        lines = ["交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号"]
        lines += [f"{clock},{own},{CB},合成戊,{peer},合成戊,{way},{amount},{left},CNY,SYN{own[-3:]}{at}"
                  for at, (clock, way, peer, amount, left) in enumerate(rows)]
        return f"{own[-3:]}.csv", "\n".join([*lines, ""]).encode()
    return f"syn/流水{own[-3:]}.csv", table("transaction", [transaction(**{
        "交易账号": own, "交易卡号": CB, "交易时间": clock, "收付标志": way, "交易对手账卡号": peer, "对手户名": "合成戊", "对手开户银行": "",
        "交易金额": amount, "交易余额": left, "交易流水号": f"SYN{own[-3:]}{at}"}) for at, (clock, way, peer, amount, left) in enumerate(rows)])


def _case(client, make_case, layout, *books):
    cid = make_case("SYN one card, two accounts")
    for own, rows in books:
        if layout == "fixed":
            accepted(client, cid, [_file(layout, own, rows)], scope_bank=None)
        else:
            register(client, cid, _file(layout, own, rows))
    return cid


@pytest.mark.parametrize("order", [(A, B), (B, A)], ids=["payer-first", "payee-first"])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_each_of_sixteen_transfers_counts_once_in_either_layout(client, make_case, layout, order):
    """The last one ends both books: nothing after it can confirm it, and nothing speaks against it."""
    cid = _case(client, make_case, layout, *((own, _rows(own, 16)) for own in order))
    assert _state(client, cid) == (["card"] * 16, 16, 0)
    kept = db.q_raw("""select payer_account,payee_account,own_transfer,count(*) n from effective_flows f where case_id=? and id in (
        select kept_id from mirror_pairs where case_id=f.case_id) group by all order by 1""", [cid])
    assert [tuple(row.values()) for row in kept] == [(A, B, None, 8), (B, A, None, 8)]


@pytest.mark.parametrize("shape", [{"opens": False, "closes": True}, {"opens": False}], ids=["begins-both", "begins-and-ends-both"])
def test_transfers_that_begin_or_end_both_books_count_once(client, make_case, shape):
    cid = _case(client, make_case, "general", *((own, _rows(own, 2, **shape)) for own in (A, B)))
    assert _state(client, cid) == (["card"] * 2, 2, 0)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("books,after", [
    # A third account of that card may be meant, though it books nothing like it.
    ([(A, {}), (B, {}), (D, {"count": 0, "closes": True})], ([], 4, 2)),
    # Two payments and one receipt.
    ([(A, {"more": [("2041-03-02 10:00:40", "出", CB, 300)]}), (B, {})], (["card"], 4, 1)),
    ([(A, {"balances": False}), (B, {"balances": False})], ([], 4, 2)),
], ids=["third-account", "two-payments", "no-balances"])
def test_what_else_may_be_meant_is_asked_in_either_layout(client, make_case, layout, books, after):
    cid = _case(client, make_case, layout, *((own, _rows(own, **{"count": 2, **shape})) for own, shape in books))
    assert _state(client, cid) == after


def _third(rows, **change):
    """The third book, whose last balance is ``by`` off, or with a row of 300 whose way nobody can read."""
    *head, last = rows
    if "by" in change:
        return [*head, (*last[:4], f"{float(last[4]) + change['by']:.2f}")]
    return [*head, ("2041-03-02 10:00:07", "", CB, "300.00", ""), last]


@pytest.mark.parametrize("rows", [
    _rows(D, 0, opens=False, closes=True), _rows(D, 0), _rows(D, 0, closes=True, balances=False), _third(_rows(D, 0, closes=True), by=300),
    _third(_rows(D, 0, closes=True), by=-300), _third(_rows(D, 0, closes=True)),
], ids=["begins-later", "ends-earlier", "no-balances", "lacks-a-receipt", "lacks-a-payment", "a-row-without-a-way"])
@pytest.mark.parametrize("third_first", [False, True], ids=["third-last", "third-first"])
def test_a_third_book_that_was_not_read_there_may_hold_the_other_half(client, make_case, rows, third_first):
    books = [(A, _rows(A, 0, closes=True, more=[("2041-03-02 10:00:07", "出", CB, 300)])), (D, rows), (B, _rows(B, 0, closes=True, more=[("2041-03-02 10:00:07", "进", CB, 300)]))]
    found, _, waiting = _state(client, _case(client, make_case, "fixed", *(books[1:] + books[:1] if third_first else books)))
    assert found == [] and waiting


@pytest.mark.parametrize("gap, third, balances, rules", [
    (7, (), True, 1), (7, (), False, 0),
    # Up to a minute apart no other row of 300 may stand within ten minutes of the two.
    (30, (), True, 1), (66, (), True, 1), (68, (), True, 0), (30, [("2041-03-02 10:09:00", "进", SHOP, 300)], True, 0), (30, [("2041-03-02 10:12:00", "进", SHOP, 300)], True, 1),
    (7, [("2041-03-02 10:09:00", "进", SHOP, 300)], True, 1),
    # Another row of 300 in the third book, in that second or near it, or beside one of the two.
    (7, [("2041-03-02 10:00:07", "出", CB, 300)], True, 0), (7, [("2041-03-02 10:01:30", "进", SHOP, 300)], True, 0), (7, [("2041-03-02 10:45:30", "进", SHOP, 300)], True, 1),
], ids=["one-second", "no-balances", "seconds-later", "a-minute-later", "over-a-minute", "another-near-them", "another-further-off", "another-near-one-second", "a-third-payment", "a-third-receipt", "further-off"])
@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_card_three_books_print_is_the_other_books_where_the_two_stand_alone_in_one_second(client, make_case, layout, gap, third, balances, rules):
    at = f"2041-03-02 10:{gap // 60:02d}:{gap % 60:02d}"
    cid = _case(client, make_case, layout, (A, _rows(A, 0, closes=True, balances=balances, more=[("2041-03-02 10:00:07", "出", CB, 300)])),
                (D, _rows(D, 0, closes=True, more=third)), (B, _rows(B, 0, closes=True, balances=balances, more=[(at, "进", CB, 300)])))
    found, count, waiting = _state(client, cid)
    assert found == ["card"] * rules and count == 2 + len(third) - rules and bool(waiting) is not bool(rules)


@pytest.mark.parametrize("order", [(A, B), (B, A)], ids=["payer-first", "payee-first"])
@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("turned", [(A,), (B,), (A, B)], ids=["payer", "payee", "both"])
def test_a_move_that_may_be_inside_an_account_is_asked(client, make_case, layout, order, turned):
    """300 out and in again at one moment, both naming the card, is a move inside the account as well as it is half of a transfer."""
    back = {A: ("2041-03-02 10:00:00", "进", CB, 300), B: ("2041-03-02 10:00:02", "出", CB, 300)}
    cid = _case(client, make_case, layout, *((own, _rows(own, 1, closes=True, more=[back[own]] if own in turned else [])) for own in order))
    rules, count, waiting = _state(client, cid)
    assert (rules, count) == ([], 2 + len(turned)) and waiting


def test_a_move_without_its_other_half_stays_inside_the_account(client, make_case):
    """B's book has no such row: A's keeps the reading it has, asks nothing, and is B's transfer once B's file brings the row."""
    cid = _case(client, make_case, "general", (A, _rows(A, 1, closes=True)), (B, _rows(B, 0, closes=True)))
    assert _state(client, cid) == ([], 1, 0)
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert db.q_raw("select own_transfer,payee_account from effective_flows where case_id=? and amount=300", [cid]) == [
        {"own_transfer": "out", "payee_account": ""}]
