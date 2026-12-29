"""One book names the other's card, the other names an account: one transfer, counted once (``card``).

A pays B. A's book writes B's card, and B's book prints the account, with or without that card. Every number is synthetic.
"""
import json

import pytest

from app import analysis_snapshot, db, mirror_cards, mirror_pairs
from test_folder_evidence import accepted, account, table, transaction
from test_cross_source_support import register
from test_mirror_pending_groups import export_import, package_meta
from test_own_account_transfers import _feedback

A, B, D, SHOP = "7000000000000101", "7000000000000202", "7000000000000303", "7000000000000909"
CA, CB, CB2 = "6222000011110001", "6222000011110002", "6222000011110003"
NAMES = {A: "合成甲", B: "合成乙", D: "合成乙", SHOP: "合成丁"}
PAID = ("10:00:00", "出", CB, "300.00")
GOT = ("10:00:02", "进", A, "300.00")


def _book(own, card, *moves):
    """A fixed bank table: (time, flag, counterparty, amount, *changes) a row, and business of its own long before and after."""
    rows = []
    moves = ("2041-02-10 09:00:00", "进", SHOP, "1.00"), *moves, ("2041-04-20 09:00:00", "进", SHOP, "1.00")
    for number, (clock, flag, peer, amount, *more) in enumerate(moves):
        row = {"交易账号": own, "交易卡号": card, "交易时间": clock if len(clock) > 8 else f"2041-03-15 {clock}", "收付标志": flag,
               "交易对手账卡号": peer, "对手户名": "", "对手开户银行": "", "交易金额": amount, "交易余额": "",
               "交易流水号": f"SYN{own[-3:]}{number}"}
        rows.append(transaction(**{**row, **(more[0] if more else {})}))
    return f"syn/流水{own[-3:]}{card[-1:]}.csv", table("transaction", rows)


def _holders(*rows):
    """The account table: (account, card, name)."""
    return "syn/账户.csv", table("account", [account(number, card, bank="", **{"账户开户名称": name}) for number, card, name in rows])


def _case(client, make_case, *members):
    cid = make_case("SYN card and account")
    for member in members:
        accepted(client, cid, [member], scope_bank=None)
    return cid


def _state(client, cid):
    """(rule of each folded pair, records counted but for the books' own business, groups waiting)."""
    rules = [row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])]
    waiting = db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])[0]["n"]
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    [other] = db.q_raw("select count(*) n from effective_flows where case_id=? and amount=1", [cid])
    return rules, stats["funds"]["count"]["upper"] - other["n"], waiting


SEVERAL = _holders((B, CB, "合成乙"), (D, CB, "合成乙"))
OTHERS = _holders((D, CB, "合成戊己"), (B, "", "合成乙"))  # The card is another person's than the book that prints it.


@pytest.mark.parametrize("members", [
    # The receipt's own row prints the card.
    [_book(A, CA, PAID), _book(B, CB, GOT)],
    # The account table gives the card two accounts, and one of them has the receipt.
    [_book(A, CA, PAID), _book(B, "", GOT), SEVERAL],
    # The other one's book is here too, and has none.
    [_book(A, CA, PAID), _book(B, "", GOT), _book(D, ""), SEVERAL],
    # Each writes the other's card.
    [_book(A, CA, PAID), _book(B, CB, ("10:00:02", "进", CA, "300.00"))],
    # The receipt names the card, the payment the account.
    [_book(A, CA, ("10:00:00", "出", B, "300.00")), _book(B, CB, ("10:00:02", "进", CA, "300.00"))],
    # The table agrees with the row, and the names are one person's.
    [_book(A, CA, (*PAID, {"对手户名": "合成乙"})), _book(B, CB, (*GOT, {"对手户名": "合成甲"})), _holders((A, CA, "合成甲"), (B, CB, "合成乙"))],
])
def test_the_card_paid_is_the_account_whose_book_has_the_receipt(client, make_case, members):
    cid = _case(client, make_case, *members)
    assert _state(client, cid) == (["card"], 1, 0)
    [kept] = db.q_raw("""select payer_account,payee_account from effective_flows f where case_id=? and amount=300
        and id in (select kept_id from mirror_pairs where case_id=f.case_id)""", [cid])
    owns = {row["raw_self_account"]: row["self_account"] for row in db.q_raw(
        "select distinct raw_self_account,self_account from effective_flows where case_id=?", [cid])}
    assert (kept["payer_account"], kept["payee_account"]) == (owns[A], owns[B])


@pytest.mark.parametrize("whole,after", [(True, (["card", "card"], 4, 0)), (False, ([], 6, 1))])
def test_payments_minutes_apart_pair_each_with_its_own_receipt_where_one_book_is_whole(client, make_case, whole, after):
    """Without balances each receipt may be the one of the payment five minutes before."""
    moves = [("2041-03-10 09:00:00", "进", SHOP, "1.00"), PAID, ("10:05:00", *PAID[1:]), ("2041-03-20 09:00:00", "进", SHOP, "1.00")]
    book = _book(A, CA, *((*move, {"交易余额": left if whole else ""})
                          for move, left in zip(moves, ("1001.00", "701.00", "401.00", "402.00"))))
    cid = _case(client, make_case, book, _book(B, "", GOT, ("10:05:02", *GOT[1:])), SEVERAL)
    rules, count, waiting = _state(client, cid)
    assert (rules, count + 2, waiting) == after


@pytest.mark.parametrize("members,count", [
    # The account table gives the card to somebody else.
    ([_book(A, CA, PAID), _book(B, CB, GOT), OTHERS], 2),
    # The payment names a person who is not the receipt's.
    ([_book(A, CA, (*PAID, {"对手户名": "合成戊己"})), _book(B, CB, (*GOT, {"对手户名": "合成甲"})),
      _holders((A, CA, "合成甲"), (B, CB, "张三丰"))], 2),
    # Two payments could be the one receipt's, or two receipts the one payment's.
    ([_book(A, CA, PAID, ("10:00:30", *PAID[1:])), _book(B, CB, GOT)], 3),
    ([_book(A, CA, PAID), _book(B, "", GOT), _book(D, "", GOT), SEVERAL], 3),
    # Each card has another holder whose book is not here: two transfers may just have met.
    ([_book(A, "", PAID), _book(B, "", ("10:00:02", "进", CA, "300.00")),
      _holders((B, CB, "合成乙"), (D, CB, "合成乙"), (A, CA, "合成甲"), (SHOP, CA, "合成甲"))], 2),
    # The receipt's row prints another card of the account.
    ([_book(A, CA, PAID), _book(B, CB2, GOT), SEVERAL], 2),
    # A payment to nobody named may be the receipt's.
    ([_book(A, CA, PAID, ("10:00:10", "出", "", "300.00")), _book(B, CB, GOT)], 3),
    # No time of day is written.
    ([_book(A, CA, ("2041-03-15", *PAID[1:])), _book(B, CB, ("2041-03-15", *GOT[1:]))], 2),
    # A lone payment to the card minutes later.
    ([_book(A, CA, PAID, ("10:06:00", *PAID[1:])), _book(B, CB, GOT)], 3),
    # The receipt names a card nobody explains.
    ([_book(A, CA, PAID), _book(B, CB, ("10:00:02", "进", CB2, "300.00"))], 2),
], ids=["another-holder", "two-names", "two-payments", "two-receipts", "both-uncertain", "another-card", "blank", "dates", "lone", "unknown"])
def test_what_is_not_certain_waits_and_is_counted_as_written(client, make_case, members, count):
    cid = _case(client, make_case, *members)
    assert _state(client, cid) == ([], count, 1)


ELSEWHERE = "7000000000000808"  # An account that has no book here.


@pytest.mark.parametrize("members,after", [
    # The table gives the card to one account without a book and names nobody, or the very holder of the book that prints it.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], (["card"], 1, 0)),
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"), (B, "", "合成乙"))], (["card"], 1, 0)),
    # It names another person than the book's.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成戊己"), (B, "", "合成乙"))], ([], 2, 1)),
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "张三丰"), (B, "", "张三"))], ([], 2, 1)),
    # Nobody knows the holder of the book that prints the card: missing, and no contradiction (v73). The row names nobody, or the table's holder.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], (["card"], 1, 0)),
    ([_book(A, CA, (*PAID, {"对手户名": "-"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], (["card"], 1, 0)),
    ([_book(A, CA, (*PAID, {"对手户名": "合成乙"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], (["card"], 1, 0)),
    # The row names another person than the table, a longer name, or one of no person.
    ([_book(A, CA, (*PAID, {"对手户名": "合成戊己"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], ([], 2, 1)),
    ([_book(A, CA, (*PAID, {"对手户名": "张三"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "张三丰"))], ([], 2, 1)),
    ([_book(A, CA, (*PAID, {"对手户名": "支付宝"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], ([], 2, 1)),
    ([_book(A, CA, (*PAID, {"对手户名": "ZHANG SAN"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "张三"))], ([], 2, 1)),
    # Other rows of the case call the book's holder otherwise than the table does the card's: by the account or by the card, in
    # another book or in another payment of the same payer. Or the table gives another card of the book to somebody else.
    ([_book(A, CA, PAID), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "合成戊己"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], ([], 3, 1)),
    ([_book(A, CA, PAID), _book(D, "", ("11:00:00", "出", CB, "41.00", {"对手户名": "合成戊己"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], ([], 3, 1)),
    ([_book(A, CA, (*PAID, {"对手户名": "合成乙"}), ("12:00:00", "出", B, "42.00", {"对手户名": "合成戊己"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], ([], 3, 1)),
    ([_book(A, CA, PAID), _book(B, CB, GOT), _book(B, CB2, ("13:00:00", "进", SHOP, "5.00")), _holders((ELSEWHERE, CB, "合成乙"), ("7000000000000909", CB2, "合成戊己"))], ([], 3, 1)),
    # They call him as the table does; or he names himself, and what others write is no more than theirs.
    ([_book(A, CA, PAID), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "合成乙"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"))], (["card"], 2, 0)),
    ([_book(A, CA, PAID), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "合成戊己"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"), (B, "", "合成乙"))], (["card"], 2, 0)),
    # The table names nobody for the card, and nobody else does: whatever the row writes contradicts nothing. Nor where others write the same.
    ([_book(A, CA, (*PAID, {"对手户名": "合成乙"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], (["card"], 1, 0)),
    ([_book(A, CA, (*PAID, {"对手户名": "支付宝"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], (["card"], 1, 0)),
    ([_book(A, CA, (*PAID, {"对手户名": "合成乙"})), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "合成乙"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], (["card"], 2, 0)),
    # But rows of the case call him otherwise than the row does, or by two names, or in other letters.
    ([_book(A, CA, (*PAID, {"对手户名": "合成乙"})), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "合成戊己"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], ([], 3, 1)),
    ([_book(A, CA, PAID), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "合成戊己"}), ("12:00:00", "出", CB, "42.00", {"对手户名": "合成乙"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], ([], 4, 1)),
    ([_book(A, CA, (*PAID, {"对手户名": "张三"})), _book(D, "", ("11:00:00", "出", B, "41.00", {"对手户名": "ZHANG SAN"})), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], ([], 3, 1)),
    # The table names two people for the card.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, "合成乙"), (ELSEWHERE, CB, "欧阳庚辛"))], ([], 2, 1)),
    # It gives the card to two others.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""), (SHOP, CB, ""))], ([], 2, 1)),
    # The account it names has a book here, without this receipt, and B's very row prints the card (v74).
    ([_book(A, CA, PAID), _book(B, CB, GOT), _book(ELSEWHERE, ""), _holders((ELSEWHERE, CB, ""))], (["card"], 1, 0)),
    # Another book prints the card as well.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _book(D, CB), _holders((ELSEWHERE, CB, ""))], ([], 2, 1)),
    # The receipt's own row prints no card, only another row of its book does.
    ([_book(A, CA, PAID), _book(B, CB, (*GOT, {"交易卡号": ""})), _holders((ELSEWHERE, CB, ""))], ([], 2, 1)),
    # Two payments may be the one receipt's.
    ([_book(A, CA, PAID, ("10:00:30", *PAID[1:])), _book(B, CB, GOT), _holders((ELSEWHERE, CB, ""))], ([], 3, 1)),
], ids=["no-name", "same-holder", "two-names", "longer-name", "holder-unknown", "a-dash", "the-tables-name", "another-name-written",
        "shorter-name-written", "no-persons-name", "latin-letters", "called-otherwise",
        "card-called-otherwise", "called-otherwise-by-the-payer", "other-card-of-another", "called-alike", "names-himself", "a-name-and-no-holder", "a-service-and-no-holder", "called-alike-and-no-holder",
        "called-otherwise-and-no-holder", "called-by-two-names", "called-in-latin", "two-holders", "two-accounts", "a-book-of-its-own", "two-print", "row-without-card", "two-payments"])
def test_a_card_the_table_gives_to_an_account_without_a_book_is_the_only_book_that_prints_it(client, make_case, members, after):
    assert _state(client, cid := _case(client, make_case, *members)) == after
    # The table read first or last says the same.
    assert _state(client, _case(client, lambda name: make_case(name + " again"), *members[::-1])) == after


def _chained(own, *rows):
    """A book whose balances are written out: (clock, way, amount, balance), the other end a shop's."""
    return _book(own, "", *((clock, flag, SHOP, amount, {"交易余额": left}) for clock, flag, amount, left in rows))


ITS = _holders((ELSEWHERE, CB, "合成乙"))
ITS_BOOK = [("2041-03-10 09:00:00", "进", "5.00", "5000.00"), ("2041-03-20 09:00:00", "进", "5.00", "5005.00")]


@pytest.mark.parametrize("members,rules,count,waiting", [
    # One card of two accounts, and both have a book here. B's row prints the card; the other book has no row of the kind.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _chained(ELSEWHERE, *ITS_BOOK), ITS], ["card"], 3, 0),
    ([_book(A, CA, PAID), _book(B, CB, GOT), _book(ELSEWHERE, CB, ("2041-03-01 09:00:00", "进", SHOP, "5.00")), ITS], ["card"], 2, 0),
    # The other book has an equal receipt, of another day and from anybody; or its balances miss one.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _book(ELSEWHERE, "", ("2041-03-16 11:00:00", "进", SHOP, "300.00")), ITS], [], 3, 1),
    ([_book(A, CA, PAID), _book(B, CB, GOT), _chained(ELSEWHERE, ITS_BOOK[0], ("2041-03-20 09:00:00", "进", "5.00", "5305.00")), ITS], [], 4, 1),
    # A third book prints the card. The table gives it to a third account.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _chained(ELSEWHERE, *ITS_BOOK), _book(D, CB), ITS], [], 4, 1),
    ([_book(A, CA, PAID), _book(B, CB, GOT), _chained(ELSEWHERE, *ITS_BOOK), _holders((ELSEWHERE, CB, "合成乙"), (D, CB, "合成乙"))], [], 4, 1),
    # The two books are two people's. The payment names somebody else than the account table.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _chained(ELSEWHERE, *ITS_BOOK), _holders((ELSEWHERE, CB, "合成乙"), (B, "", "欧阳戊己"))], [], 4, 1),
    ([_book(A, CA, (*PAID, {"对手户名": "欧阳戊己"})), _book(B, CB, GOT), _chained(ELSEWHERE, *ITS_BOOK), ITS], [], 4, 1),
    # Only another row of B's book prints the card.
    ([_book(A, CA, PAID), _book(B, CB, (*GOT, {"交易卡号": ""})), _chained(ELSEWHERE, *ITS_BOOK), ITS], [], 4, 1),
], ids=["no-such-row", "both-print-it", "equal-receipt", "a-gap", "third-book", "third-account", "two-people", "another-name", "row-without-card"])
def test_one_card_of_two_accounts_with_a_book_each_is_the_one_whose_row_prints_it(client, make_case, members, rules, count, waiting):
    for order in (members, members[::-1]):
        cid = _case(client, lambda name: make_case(f"{name} {len(order)} {order is members}"), *order)
        assert _state(client, cid) == (rules, count, waiting)
        read = db.q_raw("select account,basis from mirror_card_ends where case_id=?", [cid])
        assert len(read) == len(rules) and all(CB in one["basis"] and B in one["basis"] for one in read)


NOBODYS = _holders((ELSEWHERE, CB, ""))  # The table gives B's card to an account that has no book.


@pytest.mark.parametrize("members,after", [
    # The card went over to the other account in the middle of the period: the receipt of that minute is another transfer's.
    ([_book(A, CA, PAID), _book(B, CB, ("2041-03-01 09:00:00", "进", SHOP, "9.00"), (*GOT, {"交易卡号": CB2})), NOBODYS], ([], 3, 1)),
    # A's book prints the card it paid beside its own account, and the holder of that card paid B at the same time.
    ([_book(A, CB, PAID), _book(B, "", ("10:00:02", "进", CB, "300.00")), NOBODYS], ([], 2, None)),
    # The table writes the account otherwise, and that account has a book.
    ([_book(A, CA, PAID), _book(B, CB, GOT), _book(ELSEWHERE, ""), _holders(("7000 0000 0000 0808", CB, ""))], ([], 2, 1)),
    # Of two receipts of the minute one prints the card, the other prints none.
    ([_book(A, CA, PAID), _book(B, CB, GOT, ("10:00:20", *GOT[1:], {"交易卡号": ""})), NOBODYS], ([], 3, 1)),
    # Two transfers close together, the receipts booked a little before their payments: each finds its own.
    ([_book(A, CA, PAID, ("10:03:24", *PAID[1:])), _book(B, CB, ("09:59:34", *GOT[1:]), ("10:02:58", *GOT[1:])), NOBODYS], None),
], ids=["moved", "the-payers-column", "written-otherwise", "one-prints-none", "close-together"])
@pytest.mark.parametrize("holder", ["", "合成乙"], ids=["names-nobody", "names-a-holder"])
def test_where_the_card_on_the_row_does_not_settle_it(client, make_case, members, after, holder):
    cid = _case(client, make_case, *(_holders((ELSEWHERE, CB, holder)) if member is NOBODYS else member for member in members))
    if after is None:
        met = db.q_raw("""select abs(date_diff('second',a.trade_time,b.trade_time)) apart from mirror_pairs m join flows a on a.id=m.flow_id
            join flows b on b.id=m.peer_id where m.case_id=? and m.flow_id<>m.kept_id""", [cid])
        assert {row["apart"] for row in met} <= {26}
        assert met or _state(client, cid)[2]
    else:
        rules, count, waiting = _state(client, cid)
        assert (rules, count) == after[:2] and after[2] in (waiting, None)


def test_the_card_is_read_from_any_print_of_the_record(client, make_case):
    """The table prints the receipt twice, once with each number of its account; the two are one record, kept by the other number."""
    from app import mirror_pairs
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, CB, (*GOT, {"交易卡号": CB2}), GOT), NOBODYS)
    prints = {row["own_card"]: row["id"] for row in db.q_raw("""select f.id,c.own_card from flows f join flow_source_cards c on c.flow_id=f.id and c.case_id=f.case_id
        where f.case_id=? and f.amount=300 and f.self_account=f.payee_account""", [cid])}
    assert mirror_pairs._Classes(cid).kept == {}
    db.x("insert into same_side_folds select ?,unnest(?::bigint[]),?", [cid, [prints[CB2], prints[CB]], prints[CB2]])
    with db.transaction():
        mirror_pairs.rebuild(cid)
    [met] = db.q_raw("select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])
    assert met["rule"] == "card" and prints[CB2] in (met["flow_id"], met["kept_id"], met["peer_id"])


def test_only_this_payment_is_read_as_the_account(client, make_case):
    """Another payment to a card of two accounts, with no receipt, stays with the card."""
    cid = _case(client, make_case, _book(A, CA, PAID, ("2041-03-25 10:00:00", "出", CB, "70.00")), _book(B, "", GOT), SEVERAL)
    assert _state(client, cid) == (["card"], 2, 0)
    ends = {row["amount"]: row["payee_account"] for row in db.q_raw(
        "select cast(amount as int) amount,payee_account from effective_flows where case_id=? and self_account=payer_account", [cid])}
    assert ends[300] != ends[70]


def _answer(client, cid, verdict):
    [group] = db.q_raw("select group_key from mirror_groups where case_id=?", [cid])
    members = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_group_members where case_id=?", [cid])]
    from app import analysis_snapshot
    return mirror_pairs.decide(cid, group["group_key"], members, verdict, analysis_snapshot.revision(cid))


@pytest.mark.parametrize("verdict,after", [("same", (["decided_same"], 1, 0)), ("separate", ([], 2, 0))])
def test_the_user_answers_a_waiting_card_pair(client, make_case, verdict, after):
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, CB, GOT), OTHERS)
    _answer(client, cid, verdict)
    assert _state(client, cid) == after
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _state(client, cid) == after


def test_a_fold_the_user_undoes_stays_two(client, make_case):
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, CB, GOT))
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=?", [cid])]
    [rule] = mirror_pairs.rule_groups(cid, ids)
    from app import analysis_snapshot
    mirror_pairs.decide(cid, rule["group_key"], ids, "separate", analysis_snapshot.revision(cid))
    assert _state(client, cid) == ([], 2, 0)


def test_without_the_other_book_the_card_is_a_card_again(client, make_case):
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, CB, GOT))
    [batch] = db.q_raw("select distinct batch_id from flows where case_id=? and self_account like '%202%'", [cid])
    client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": cid})
    left = db.q_raw("select count(*) n from flows where case_id=? and amount=300", [cid])[0]["n"]
    assert (left, _state(client, cid)[:2]) == (1, ([], 1))
    assert not db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid])


def test_a_run_that_may_stand_one_off_waits(client, make_case):
    """A payment a day and a receipt just after each: every receipt may be the one of the day before, and no balance says
    otherwise."""
    days = [f"2041-03-{day:02d} 10:00:0" for day in (10, 11, 12)]
    cid = _case(client, make_case, _book(A, CA, *((day + "0", *PAID[1:]) for day in days)),
                _book(B, "", *((day + "2", *GOT[1:]) for day in days)), SEVERAL)
    rules, count, waiting = _state(client, cid)
    assert (rules, count) == ([], 6) and waiting


# A card nothing in the case explains, and a receipt that names the payer's account.
UNKNOWN = "6222000077770005"
TO_UNKNOWN = ("10:00:00", "出", UNKNOWN, "300.00")


@pytest.mark.parametrize("payments,receipts,more,count,waiting", [
    ([TO_UNKNOWN], [_book(B, "", GOT)], [], 2, 1),
    ([TO_UNKNOWN], [_book(B, "", ("10:02:00", *GOT[1:]))], [], 2, 1),
    # Either receipt may be the payment's; either payment the receipt's.
    ([TO_UNKNOWN], [_book(B, "", GOT), _book(D, "", GOT)], [], 3, 1),
    ([TO_UNKNOWN, ("10:00:30", *TO_UNKNOWN[1:])], [_book(B, "", GOT)], [], 3, 1),
    # The account table gives the card to another account, whose book is not here.
    ([TO_UNKNOWN], [_book(B, "", GOT)], [_holders((SHOP, UNKNOWN, "合成丁"))], 2, 0),
    # Or it registers the number as an account of its own, with a card or without.
    ([("10:00:00", "出", SHOP, "300.00")], [_book(B, "", GOT)], [_holders((SHOP, "", "合成丁"))], 2, 0),
    ([("10:00:00", "出", SHOP, "300.00")], [_book(B, "", GOT)], [_holders((SHOP, UNKNOWN, "合成丁"))], 2, 0),
    # A card registered as its own account: that does not say whose it is.
    ([TO_UNKNOWN], [_book(B, "", GOT)], [_holders((UNKNOWN, "", "合成丁"))], 2, 1),
    ([TO_UNKNOWN], [_book(B, "", GOT)], [_holders((UNKNOWN, UNKNOWN, "合成丁"))], 2, 1),
    # The receipt names a number nobody explains, the payment the receipt's account.
    ([("10:00:00", "出", B, "300.00")], [_book(B, "", ("10:00:02", "进", "7000000000000", "300.00"))], [], 2, 1),
    # The receipt names another payer; the amounts differ; both are payments. A receipt later that day waits too (v64).
    ([TO_UNKNOWN], [_book(B, "", ("10:00:02", "进", D, "300.00"))], [], 2, 0),
    ([TO_UNKNOWN], [_book(B, "", (*GOT[:3], "300.01"))], [], 2, 0),
    ([TO_UNKNOWN], [_book(B, "", ("10:00:02", "出", A, "300.00"))], [], 2, 0),
    ([TO_UNKNOWN], [_book(B, "", ("10:02:01", *GOT[1:]))], [], 2, 1),
    # The number is no card's, by its check digit or its length: an account's, and as likely another number of the book's.
    ([("10:00:00", "出", UNKNOWN[:-1] + str((int(UNKNOWN[-1]) + 1) % 10), "300.00")], [_book(B, "", GOT)], [], 2, 1),
    ([("10:00:00", "出", "7000000000000", "300.00")], [_book(B, "", GOT)], [], 2, 1),
    ([("10:00:00", "出", "7000000000000", "300.00")], [_book(B, "", ("10:02:01", *GOT[1:]))], [], 2, 1),
    # A number too short for an account names nobody, as an empty cell does; one that shows its end alone is not this book's.
    ([("10:00:00", "出", "7000000", "300.00")], [_book(B, "", GOT)], [], 2, 1),
    ([("10:00:00", "出", "7000********0005", "300.00")], [_book(B, "", GOT)], [], 2, 0),
    # Only the day is written: asked about since v64.
    ([("2041-03-15", *TO_UNKNOWN[1:])], [_book(B, "", ("2041-03-15", *GOT[1:]))], [], 2, 1),
    # The payment names a person who is not the receipt's.
    ([(*TO_UNKNOWN, {"对手户名": "合成戊己"})], [_book(B, "", GOT)], [_holders((B, "", "张三丰"))], 2, 0),
], ids=["one", "two-minutes", "two-receipts", "two-payments", "registered", "account-registered", "account-and-card-registered", "card-as-account", "card-as-both", "receipt-names-it", "other-payer", "amount", "direction", "late", "check-digit",
        "length", "account-late", "short", "masked", "dates", "two-names"])
def test_a_payment_to_a_card_nobody_explains_waits_with_a_receipt_from_its_account(
        client, make_case, payments, receipts, more, count, waiting):
    cid = _case(client, make_case, _book(A, "", *payments), *receipts, *more)
    assert _state(client, cid) == ([], count, waiting)


@pytest.mark.parametrize("number", [UNKNOWN, "7000000000000"], ids=["card", "account"])
@pytest.mark.parametrize("verdict,after", [("same", (["decided_same"], 1, 0)), ("separate", ([], 2, 0))])
def test_the_user_answers_whose_the_unknown_number_is_for_that_payment_alone(client, make_case, number, verdict, after):
    cid = _case(client, make_case, _book(A, "", ("10:00:00", "出", number, "300.00"), ("2041-03-25 10:00:00", "出", number, "70.00")), _book(B, "", GOT))
    _answer(client, cid, verdict)
    after = after[0], after[1] + 1, after[2]
    assert _state(client, cid) == after
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _state(client, cid) == after
    [other] = db.q_raw("select payee_account from effective_flows where case_id=? and amount=70", [cid])
    [own] = db.q_raw("select distinct self_account from effective_flows where case_id=? and raw_self_account=?", [cid, B])
    assert other["payee_account"] != own["self_account"]


@pytest.mark.parametrize("payments,receipts", [
    ([PAID, ("06:00:00", *PAID[1:])], [GOT]),
    ([("10:00:00", "出", B, "300.00"), ("10:00:20", *TO_UNKNOWN[1:])], [GOT]),
    ([PAID], [GOT, ("14:00:00", *GOT[1:])]),
], ids=["earlier-payment", "unknown-card", "later-receipt"])
def test_what_a_record_told_apart_may_still_be_waits(client, make_case, payments, receipts):
    """10:00:00 and 10:00:02 are two transfers, says the user: the third row may be the other half of either."""
    from app import analysis_snapshot
    cid = _case(client, make_case, _book(A, CA, *payments), _book(B, CB, *receipts))
    ids = [row["id"] for row in db.q_raw("""select id from flows where case_id=? and amount=300
        and strftime(trade_time,'%H:%M:%S') in ('10:00:00','10:00:02')""", [cid])]
    held = db.q_raw("select group_key from mirror_group_members where case_id=? and flow_id=?", [cid, ids[0]])
    key = held[0]["group_key"] if held else mirror_pairs.rule_groups(cid, ids)[0]["group_key"]
    mirror_pairs.decide(cid, key, ids, "separate", analysis_snapshot.revision(cid), scope="pair" if held else "group")
    assert _state(client, cid) == ([], 3, 1)


def test_an_answer_stands_when_the_card_is_registered_to_another_account_later(client, make_case):
    cid = _case(client, make_case, _book(A, "", TO_UNKNOWN), _book(B, "", GOT))
    _answer(client, cid, "same")
    accepted(client, cid, [_holders((SHOP, UNKNOWN, "合成丁"))], scope_bank=None)
    assert _state(client, cid) == (["decided_same"], 1, 0)


@pytest.mark.parametrize("more", [[], [_holders((D, CB2, "合成戊"))]], ids=["nothing-on-cards", "an-unrelated-card"])
def test_an_answer_gives_way_to_the_cards_own_book(client, make_case, more):
    """The card turns out to have a book here, with a receipt from the payer of its own."""
    cid = _case(client, make_case, _book(A, "", TO_UNKNOWN), _book(B, "", GOT))
    _answer(client, cid, "same")
    for member in (_book(UNKNOWN, "", ("10:00:01", *GOT[1:])), *more):
        accepted(client, cid, [member], scope_bank=None)
    assert _state(client, cid) == ([], 3, 1)


def test_an_answer_stands_when_what_tied_the_card_is_withdrawn(client, make_case):
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, "", ("10:00:02", "进", UNKNOWN, "300.00")), SEVERAL)
    _answer(client, cid, "same")
    [source] = db.q_raw("""select o.source_id,o.batch_id from import_source_operations o where o.case_id=?
        and o.source_id not in (select source_id from flow_sources where case_id=o.case_id)""", [cid])
    client.delete(f"/api/v1/cases/{cid}/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": str(source["batch_id"])}).raise_for_status()
    assert _state(client, cid) == (["decided_same"], 1, 0)


# One card of two accounts: either book writes, as the other end, the card it prints itself.

def _own_card(own, flag, *, balances=True, first=False, name="合成戊", then=0, kind=""):
    """``then``: how much its next balance is out; ``kind``: the bank's own kind of the transfer."""
    moved = 1000 + (300 if flag == "进" else -300)
    around = [("2041-03-14 09:00:00", "进", SHOP, "1.00", 1000), ("10:00:00", flag, CB, "300.00", moved),
              ("2041-03-16 09:00:00", "进", SHOP, "1.00", moved + 1 + then)]
    path, content = _book(own, CB, *((*move, {"交易余额": f"{left}.00" if balances else "", "对手户名": name if move[2] == CB else "",
                                               "交易类型": kind if move[2] == CB else ""})
                                     for *move, left in around))
    if first:  # The book begins with the transfer.
        lines = content.splitlines(True)
        content = type(content)().join([lines[0], *lines[3:]])
    return path, content


REGISTERED = _holders((A, CB, ""))


@pytest.mark.parametrize("payer,payee,after", [
    ({}, {}, (["card"], 1, 0)),
    ({}, {"first": True}, (["card"], 1, 0)),
    ({}, {"balances": False}, ([], 2, 1)),
    ({"balances": False}, {"first": True}, ([], 2, 1)),
    ({}, {"first": True, "then": 7700}, ([], 2, 1)),
    ({"first": True, "then": 7700}, {}, ([], 2, 1)),
    ({"kind": "现金取款"}, {"kind": "现金存款"}, ([], 2, 1)),
], ids=["both-chain", "one-begins", "one-without-balances", "no-chain", "receipt-begins-broken", "payment-begins-broken", "cash"])
def test_a_transfer_between_two_accounts_of_one_card_folds_where_the_books_show_it(client, make_case, payer, payee, after):
    cid = _case(client, make_case, _own_card(A, "出", **payer), _own_card(B, "进", **payee), REGISTERED)
    assert _state(client, cid) == after
    if after[0]:
        [kept] = db.q_raw("""select payer_account,payee_account,own_transfer from effective_flows f where case_id=? and amount=300
            and id in (select kept_id from mirror_pairs where case_id=f.case_id)""", [cid])
        assert tuple(kept.values()) == (A, B, None)


@pytest.mark.parametrize("verdict,after", [("same", (["decided_same"], 1, 0)), ("separate", ([], 2, 0))])
def test_the_user_answers_a_transfer_between_two_accounts_of_one_card(client, make_case, verdict, after):
    cid = _case(client, make_case, _own_card(A, "出"), _own_card(B, "进", balances=False), REGISTERED)
    _answer(client, cid, verdict)
    assert _state(client, cid) == after
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _state(client, cid) == after


@pytest.mark.parametrize("balances,answer,after", [
    (True, None, (["card"], 1, 0)), (False, None, ([], 2, 1)), (False, "same", (["decided_same"], 1, 0))], ids=["folded", "waiting", "answered"])
def test_a_restored_case_reads_one_card_as_the_case_did(client, make_case, balances, answer, after):
    cid = _case(client, make_case, _own_card(A, "出"), _own_card(B, "进", balances=balances), REGISTERED)
    if answer:
        _answer(client, cid, answer)
    assert _state(client, cid) == after
    _, restored = export_import(client, cid)
    assert _state(client, restored) == after


@pytest.mark.parametrize("moves", [
    [("10:00:00", "出"), ("10:00:00", "进"), ("10:00:00", "进")], [("2041-03-15", "出"), ("2041-03-15", "进")]], ids=["three", "date-only"])
def test_what_is_no_lone_pair_at_one_moment_is_not_read_as_inside_the_account(client, make_case, moves):
    book = _book(A, CB, *((clock, flag, CB, "300.00", {"对手户名": "合成戊"}) for clock, flag in moves))
    cid = _case(client, make_case, book, REGISTERED)
    assert _state(client, cid) == ([], len(moves), 0)
    assert {row["own_transfer"] for row in db.q_raw("select own_transfer from effective_flows where case_id=? and amount=300", [cid])} == {None}


@pytest.mark.parametrize("holder,own", [("", True), ("张三丰", False)], ids=["unknown", "another-holder"])
def test_one_out_and_one_in_at_once_under_the_accounts_own_card_are_inside_it(client, make_case, holder, own):
    """Nobody is known as the holder: the number alone says it. A name known to be another's keeps the reading it had."""
    moves = [("10:00:00", flag, CB, "300.00", {"对手户名": "合成戊", "交易余额": left}) for flag, left in (("出", "700.00"), ("进", "1000.00"))]
    cid = _case(client, make_case, _book(A, CB, *moves), _holders((A, CB, holder)))
    assert _state(client, cid) == ([], 2, 0)
    found = db.q_raw("select own_transfer from effective_flows where case_id=? and amount=300", [cid])
    assert {row["own_transfer"] for row in found} == ({"out", "in"} if own else {None})


# Review of 28090c2b.

def test_a_payment_the_balances_show_missing_keeps_the_pair_waiting(client, make_case):
    """A's balances lack one payment of 300.00 just after this one: the receipt may be that one's."""
    book = _book(A, CA, ("2041-03-14 09:00:00", "进", SHOP, "1.00", {"交易余额": "1001.00"}), (*PAID, {"交易余额": "701.00"}),
                 ("10:02:30", "出", SHOP, "10.00", {"交易余额": "391.00"}), ("2041-03-16 09:00:00", "进", SHOP, "1.00", {"交易余额": "392.00"}))
    cid = _case(client, make_case, book, _book(B, "", GOT), SEVERAL)
    rules, _, waiting = _state(client, cid)
    assert (rules, waiting) == ([], 1)


@pytest.mark.parametrize("clock", ["10:03:00", "2041-03-16 09:00:00"])
def test_a_receipt_booked_later_waits(client, make_case, clock):
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, "", (clock, *GOT[1:])), SEVERAL)
    assert _state(client, cid) == ([], 2, 1)


def test_the_user_answers_a_pair_whose_receipt_writes_a_number_nobody_has(client, make_case):
    """Both ends are read by the answer, or it would be accepted and change nothing."""
    cid = _case(client, make_case, _book(A, CA, PAID), _book(B, "", ("10:00:02", "进", "6222000099990009", "300.00")), SEVERAL)
    assert _state(client, cid) == ([], 2, 1)
    _answer(client, cid, "same")
    assert _state(client, cid) == (["decided_same"], 1, 0)
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _state(client, cid) == (["decided_same"], 1, 0)


def test_a_long_run_of_one_amount_is_read_in_time(client, make_case):
    """A payment every five minutes, each with its receipt, and one receipt more at the end: every pair waits, one let go
    after the other. It took the cube of their number."""
    import time
    cid, count = make_case("SYN run of one amount"), 600
    for first, own, payee, lag in ((0, A, CB, 0), (count, B, B, 3)):
        db.x("""insert into flows(id,case_id,batch_id,payer_account,payee_account,self_account,amount,currency,trade_time,trade_no)
            select ?+i,?,1,?,?,?,100,'CNY',timestamp '2041-03-15'+to_seconds((i*300+?)::bigint),?||i from range(1,?) r(i)""",
             [first, cid, A, payee, own, lag, own[-3:], count + 1])
    db.x("""insert into flows(id,case_id,batch_id,payer_account,payee_account,self_account,amount,currency,trade_time,trade_no)
        values (?,?,1,?,?,?,100,'CNY',timestamp '2041-03-15'+to_seconds(?::bigint),'LAST'),
               (?,?,1,?,?,?,7,'CNY',timestamp '2041-03-01','D')""",
         [2 * count + 1, cid, A, B, B, count * 300 + 480, 2 * count + 2, cid, SHOP, D, D])
    for own in (B, D):
        db.x("""insert into flow_source_cards(case_id,flow_id,role,own_account,own_card)
            select case_id,id,'self',self_account,? from flows where case_id=? and self_account=?""", [CB, cid, own])
    started = time.process_time()
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert time.process_time() - started < 60
    assert not db.q_raw("select 1 from mirror_pairs where case_id=?", [cid])
    assert db.q_raw("select count(distinct flow_id) n from mirror_group_members where case_id=?", [cid]) == [{"n": 2 * count + 1}]


# Review of 774111c3: a row that writes its own card, which another account bears too.

def _balanced(own, card, start, *moves):
    """A book whose balances chain: ``start``, then (time, flag, counterparty, name, balance) of 300.00 each, then one after."""
    return _book(own, card, ("2041-03-14 09:00:00", "进", SHOP, "1.00", {"交易余额": f"{start}.00"}),
                 *((clock, flag, peer, "300.00", {"对手户名": name, "交易余额": f"{left}.00"}) for clock, flag, peer, name, left in moves),
                 ("2041-03-16 09:00:00", "进", SHOP, "1.00", {"交易余额": f"{moves[-1][-1] + 1 if moves else start + 1}.00"}))


PAYS, GETS = _balanced(A, CA, 1000, ("10:00:00", "出", CB, "", 700)), ("10:00:02", "进", A, "", 1300)


@pytest.mark.parametrize("second,third,after", [
    # On at once to the other account of the card.
    ([("10:00:40", "出", CB, "合成戊", 1000)], ("10:00:41", "进", CB, "合成戊", 1300), (["card", "card"], 2, 0)),
    ([], ("10:05:00", "进", CB, "合成戊", 1300), (["card"], 2, 0)),
    ([], ("10:00:30", "进", CB, "", 1300), (["card"], 2, 0)),
], ids=["passed-on", "minutes-later", "inside"])
def test_a_row_that_writes_its_own_card_takes_no_receipt_that_names_the_payer(client, make_case, second, third, after):
    cid = _case(client, make_case, PAYS, _balanced(B, CB, 1000, GETS, *second), _balanced(D, CB, 1000, third))
    assert _state(client, cid) == after


@pytest.mark.parametrize("name", ["", "合成戊"], ids=["inside", "named"])
def test_it_waits_with_the_payment_once_the_other_receipt_is_told_apart(client, make_case, name):
    cid = _case(client, make_case, PAYS, _balanced(B, CB, 1000, GETS), _balanced(D, CB, 1000, ("10:00:30", "进", CB, name, 1300)))
    assert _state(client, cid) == (["card"], 2, 0)
    ids = sorted({row[name] for row in db.q_raw("select flow_id,kept_id from mirror_pairs where case_id=?", [cid]) for name in row})
    [rule] = mirror_pairs.rule_groups(cid, ids)
    mirror_pairs.decide(cid, rule["group_key"], ids, "separate", analysis_snapshot.revision(cid))
    assert _state(client, cid) == ([], 3, 1)


@pytest.mark.parametrize("celled", [True, False], ids=["cells", "restored"])
def test_the_own_numbers_of_a_large_case_are_read_within_a_small_memory(client, make_case, celled):
    """Joins stand as written there, and the right side is held: never the records, whose details are a few KB each."""
    cid = int(make_case("SYN large"))
    few, every = "n%50=0", 100_000
    said = "{\"endpoints\":{\"payee\":{\"card\":\"' || (6222000000000000+n) || '\"}}}"
    db.x("insert into flow_sources(case_id,source_id,source_row,flow_id,disposition) select ?,'large',n,n,'imported' from range(1,?) t(n)", [cid, every])
    db.x(f"insert into own_transfers(case_id,flow_id,direction,own) select ?,n,'out',n%100=0 from range(1,?) t(n) where {few}", [cid, every])
    db.x(f"""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,disposition,reason_code,details_json)
        select ?,'large',n,'',n,n::varchar,'imported','',json_object('text',repeat(md5(n::varchar),100),'resolution_evidence','{said}') from range(1,?) t(n)""", [cid, every])
    db.x("insert into flow_source_cards(case_id,flow_id,role,own_card,own_account) select ?,n,'payer',(6222000000000000+n)::varchar,'A' from range(1,?) t(n)", [cid, every])
    if celled:
        db.x("""insert into import_identity_cells(case_id,source_id,record_no,side,account_value,card_value,joined_value)
            select ?,'large',n,'counter','',(6222000000000000+n)::varchar,'' from range(1,?) t(n)""", [cid, every])
    limit = db.q_raw("select current_setting('memory_limit') m")[0]["m"]
    db.x("set memory_limit='160MB'")
    try:
        with db.import_transaction():
            found = mirror_cards._own_numbers(cid)
    finally:
        db.x(f"set memory_limit='{limit}'")
    ids = list(range(50, every, 50))
    assert found == (ids, [str(6222000000000000 + n) for n in ids], [True] * len(ids))


def _feedback_book(own, flag, columns, *, chains=True):
    """The same transfer in a bank feedback table, which is read by its own rules and keeps no identity cells."""
    moved = 1000 + (300 if flag == "进" else -300)
    return f"流水{own[-3:]}.csv", _feedback(columns, [
        ("2041-03-14 09:00:00", SHOP, "丁", "进", "1.00", "1000.00", f"S{own[-3:]}1"),
        ("2041-03-15 10:00:00", CB, "合成戊", flag, "300.00", f"{moved}.00" if chains else "", f"S{own[-3:]}2"),
        ("2041-03-16 09:00:00", SHOP, "丁", "进", "1.00", f"{moved + 1}.00" if chains else "", f"S{own[-3:]}3")], own=own, card=CB, holder="")


@pytest.mark.parametrize("columns,chains,after", [(31, True, (["card"], 1, 0)), (37, True, (["card"], 1, 0)), (31, False, ([], 2, 1))])
def test_a_bank_feedback_table_says_its_own_card_too(client, make_case, columns, chains, after):
    """Found on a real case: imported by itself such a table has no evidence of its parties either."""
    cid = make_case("SYN feedback tables of one card")
    for own, flag in ((A, "出"), (B, "进")):
        register(client, cid, _feedback_book(own, flag, columns, chains=chains or own == A))
    assert db.q_raw("select 1 from import_identity_cells where case_id=?", [cid]) == []
    assert db.q_raw("""select 1 from import_records where case_id=? and contains(details_json,'"resolution_evidence"')""", [cid]) == []
    assert _state(client, cid) == after
    _, restored = export_import(client, cid)
    assert _state(client, restored) == after


# Review of 5cf20628: a third record that may be of either account of the card.

def _named_book(own, card, name, clock, flag, peer):
    """A plain table that says whose book it is, with business of its own long before."""
    rows = [("2041-02-10 09:00:00", SHOP, "进", "1.00"), (f"2041-03-15 {clock}", peer, flag, "300.00")]
    return f"{own}.csv", "\n".join([
        "交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,交易流水号",
        *(f"{at},{own},{card},{name},{to},,{way},{amount},CNY,N{own[-3:]}{number}" for number, (at, to, way, amount) in enumerate(rows)), ""]).encode()


def _waiting(cid):
    """The books of each group that waits, and how many pairs it proposes."""
    groups = db.q_raw("""select g.facts_json,list(distinct f.self_account order by f.self_account) books from mirror_groups g
        join mirror_group_members m on m.case_id=g.case_id and m.group_key=g.group_key join flows f on f.id=m.flow_id
        where g.case_id=? and g.verdict is null group by all""", [cid])
    return [(row["books"], json.loads(row["facts_json"])["pair_count"]) for row in groups]


@pytest.mark.parametrize("balances", [True, False])
def test_two_accounts_of_a_card_wait_with_a_third_book_that_names_the_card(client, make_case, balances):
    """A pays and B receives under their own card; D has a receipt from that card, as A's may be."""
    cid = _case(client, make_case, _own_card(A, "出", balances=balances), _own_card(B, "进", balances=balances), REGISTERED)
    register(client, cid, _named_book(D, "", "合成戊", "10:00:10", "进", CB))
    assert (_state(client, cid), _waiting(cid)) == (([], 3, 1), [([A, B, D], 0)])
    ids = [row["id"] for own in (A, D) for row in db.q_raw(
        "select id from flows where case_id=? and amount=300 and self_account=?", [cid, own])]
    [group] = db.q_raw("select distinct group_key from mirror_group_members where case_id=?", [cid])
    mirror_pairs.decide(cid, group["group_key"], ids, "separate", analysis_snapshot.revision(cid), scope="pair")
    assert _state(client, cid)[1:] == (3, 1)


def test_a_payment_to_nobody_named_waits_beside_one_that_names_the_receipts_book(client, make_case):
    """The table gives the card to B and another, A's own rows print it: D's receipt from the card may be of B or of A."""
    cid = _case(client, make_case, _book(A, CB, ("10:00:00", "出", "", "300.00")), _book(B, "", ("10:00:05", "出", D, "300.00")),
                _book(D, "", ("10:00:10", "进", CB, "300.00")), _holders((B, CB, "合成乙"), (SHOP, CB, "合成乙")))
    assert (_state(client, cid), _waiting(cid)) == (([], 3, 1), [([A, B, D], 0)])


# Review of c5f6dc2c: the third record leaves with another payment.

E = "7000000000000404"


def test_two_accounts_of_a_card_still_wait_when_the_third_record_is_anothers(client, make_case):
    """E's payment names D's account, whose receipt names the card E's rows print too: those two are one transfer."""
    cid = _case(client, make_case, _own_card(A, "出", balances=False), _own_card(B, "进", balances=False, name="合成己"),
                _book(E, CB, ("10:00:08", "出", D, "300.00")))
    register(client, cid, _named_book(D, "", "合成戊", "10:00:10", "进", CB))
    rules, count, waiting = _state(client, cid)
    assert (len(rules), count, waiting, [books for books, _ in _waiting(cid)]) == (1, 3, 1, [[A, B]])


def test_two_accounts_of_a_card_still_wait_when_the_user_gives_the_third_record_to_another(client, make_case):
    cid = _case(client, make_case, _own_card(A, "出", balances=False), _own_card(B, "进", balances=False, name="合成己"),
                _own_card(E, "出", balances=False), REGISTERED)
    register(client, cid, _named_book(D, "", "合成戊", "10:00:10", "进", CB))
    assert _waiting(cid) == [([A, B, D, E], 0)]
    ids = [row["id"] for own in (E, D) for row in db.q_raw("select id from flows where case_id=? and amount=300 and self_account=?", [cid, own])]
    [group] = db.q_raw("select distinct group_key from mirror_group_members where case_id=?", [cid])
    mirror_pairs.decide(cid, group["group_key"], ids, "same", analysis_snapshot.revision(cid), scope="pair")
    assert (_state(client, cid), [books for books, _ in _waiting(cid)]) == ((["decided_same"], 3, 1), [[A, B]])


def test_a_card_nobody_explains_waits_whichever_row_names_it_and_however_the_other_names_its_book(client, make_case):
    """Either the payment or the receipt names the unknown card, the other names that row's book by its account or its card,
    0 to 120 seconds later, or a second before."""
    from app import account_keys
    rows, wanted = [], {}
    for at, (names, by_card, gap) in enumerate((names, by_card, gap) for names in ("出", "进") for by_card in (False, True)
                                               for gap in (0, 1, 59, 60, 119, 120)):
        one, two, card = f"70000001{at:04d}0001", f"70000001{at:04d}0002", f"62220001{at:04d}0001"
        unknown = next(number for last in range(10) if account_keys.luhn(number := f"62220001{at:04d}777{last}"))
        payer, payee = (one, two) if names == "出" else (two, one)
        wanted[one] = f"{names} {'card' if by_card else 'account'} {gap}"
        for own, flag, second in ((payer, "出", 0), (payee, "进", gap)):
            naming = own == one
            rows += [[f"2041-03-15 10:{second // 60:02d}:{second % 60:02d}", own, card if naming else "", unknown if naming else card if by_card else one,
                      flag, f"{500 + at}.00", "CNY", f"SYN{own}"], ["2041-02-15 10:00:00", own, card if naming else "", SHOP, "进", "1.00", "CNY", f"SYF{own}"]]
    cid = make_case("SYN unknown card both ways")
    register(client, cid, ("流水.csv", "\n".join(["交易时间,本方账号,本方卡号,对方账号,收付标志,交易金额,币种,交易流水号", *map(",".join, rows), ""]).encode()), timeout=200)
    waits = {row["own"] for row in db.q_raw("""select f.self_account own from mirror_groups g join mirror_group_members m
        on m.case_id=g.case_id and m.group_key=g.group_key join flows f on f.id=m.flow_id where g.case_id=? and g.verdict is null""", [cid])}
    assert [what for one, what in wanted.items() if one not in waits] == []


def _plain(cid, client, name, rows):
    """(account, card printed, clock, flag, counterparty, its name, amount, own name) a row, with business of its own before."""
    lines = ["交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,交易流水号"]
    for at, (own, card, clock, flag, peer, peer_name, amount, own_name) in enumerate(rows):
        lines += [f"2041-02-15 10:00:00,{own},{card},{own_name},{SHOP},,进,1.00,CNY,SYF{name}{at}",
                  f"2041-03-15 {clock},{own},{card},{own_name},{peer},{peer_name},{flag},{amount}.00,CNY,SYN{name}{at}"]
    register(client, cid, (f"{name}.csv", "\n".join([*lines, ""]).encode()), timeout=200)


def _nobodys(at):
    from app import account_keys
    return next(number for last in range(10) if account_keys.luhn(number := f"62220001{at:04d}777{last}"))


def _groups(cid):
    """{amount: [(accounts, verdict, asked again, pairs suggested)]}."""
    found = {}
    for row in db.q_raw("""select f.amount::int amount,g.group_key,g.verdict,any_value(g.facts_json) facts,
            list(right(f.self_account,1) order by f.self_account) own from mirror_groups g join mirror_group_members m on m.case_id=g.case_id
            and m.group_key=g.group_key join flows f on f.id=m.flow_id where g.case_id=? group by all order by g.group_key""", [cid]):
        facts = json.loads(row["facts"])
        found.setdefault(row["amount"], []).append(("".join(row["own"]), row["verdict"], bool(facts.get("answer_contradicted")), len(facts.get("pairs", ()))))
    return found


def _judge(cid, amount, verdict, scope, two=(1, 2)):
    ids = [row["id"] for own in two for row in db.q_raw(
        "select id from flows where case_id=? and amount=? and right(self_account,1)=? order by id limit 1", [cid, amount, str(own)])]
    keys = db.q_raw("select group_key from mirror_group_members where case_id=? and flow_id in (?,?) group by group_key having count(*)=2", [cid, *ids])
    key = keys[0]["group_key"] if keys else next(item["group_key"] for item in (
        *mirror_pairs.rule_groups(cid, ids), *mirror_pairs.fact_groups(cid, ids)) if set(map(int, item["member_ids"])) == set(ids))
    mirror_pairs.decide(cid, key, ids, verdict, analysis_snapshot.revision(cid), scope=scope)


def test_a_later_book_reopens_the_answer_only_where_the_number_may_be_its_own(client, make_case):
    """1 pays, 2 has the receipt, the user says they are one. Then 3's book comes, with the same receipt."""
    own = lambda at, which: f"70000003{at:04d}000{which}"
    card = lambda at, which: f"62220003{at:04d}000{which}"
    first, late, holders, wanted = [], [], [], {}

    def scene(says, peer, *, name="", late_peer=None, clock="10:00:20", reopens=True, tied=(), late_name="", more=()):
        at, amount = len(wanted), 700 + len(wanted)
        fill = lambda value: value(at) if callable(value) else value
        holders.extend((own(at, account), card(at, number), holder) for account, number, holder in tied)
        first.extend([(own(at, 1), card(at, 1), "10:00:00", "出", fill(peer), name, amount, ""),
                      (own(at, 2), card(at, 2), "10:00:05", "进", own(at, 1), "", amount, name)])
        late.append((own(at, 3), "", clock, "进", fill(late_peer) if late_peer else own(at, 1), "", amount, late_name))
        late.extend((own(at, 1), card(at, 1), "10:00:18", "出", fill(peer) if peer else own(at, 3), "", amount, "") for peer in more)
        wanted[amount] = says, reopens
    others = ((3, 2, "合成丙"),)
    scene("the table gives the card to 3", lambda at: card(at, 2), tied=others)
    scene("3 names 1 by a card of two accounts", lambda at: card(at, 2), tied=(*others, (1, 1, "合成甲"), (4, 1, "合成甲")), late_peer=lambda at: card(at, 1))
    scene("a card nobody explains", _nobodys)
    scene("no counterparty at all", "")
    scene("a masked number that 3's fits", lambda at: own(at, 3)[:12] + "****")
    scene("a masked number that is not 3's", lambda at: f"70000003****{own(at, 2)[-4:]}", reopens=False)
    scene("a name that is not 3's holder", "", name="合成乙", late_name="李小明", reopens=False)
    scene("another payment names 3", lambda at: card(at, 2), tied=others, more=("",), reopens=False)
    scene("another payment names a card of 3 and another", _nobodys, tied=(*others, (4, 2, "合成丙")),
          more=(lambda at: card(at, 2),), reopens=False)
    scene("three minutes later", lambda at: card(at, 2), tied=others, clock="10:03:30", reopens=False)
    cid = make_case("SYN later book")
    accepted(client, cid, [_holders(*holders)], scope_bank=None)
    _plain(cid, client, "first", first)
    asked = _groups(cid)
    assert [says for amount, (says, _) in wanted.items() if [group[:2] for group in asked.get(amount, ())] != [("12", None)]] == []
    for amount in wanted:
        _judge(cid, amount, "same", "pair")
    _plain(cid, client, "late", late)
    now = _groups(cid)
    assert {says: any(group[:3] == ("12", None, True) for group in now.get(amount, ())) for amount, (says, _) in wanted.items()} == {
        says: reopens for says, reopens in wanted.values()}
    # The same answer again, by either scope, then any other and back.
    for amount, says, turns in ((700, "card", (("same", "pair"), ("separate", "group"), ("same", "pair"))),
                                (701, "shared card", (("same", "group"),)), (702, "nobody's card", (("same", "group"),))):
        for verdict, scope in turns:
            _judge(cid, amount, verdict, scope)
            folded = db.q_raw("""select count(*) n from mirror_pairs p join flows f on f.id=p.flow_id
                where p.case_id=? and p.flow_id<>p.kept_id and f.amount=? and p.rule='decided_same'""", [cid, amount])[0]["n"]
            assert folded == (verdict == "same"), (says, verdict, scope)


def test_a_card_nobody_explains_is_asked_about_with_every_record_it_may_belong_to(client, make_case):
    """Two records may be the other half of one that names an unknown card: one names its book by the account, one by a card."""
    own = lambda at, which: f"70000004{at:04d}000{which}"
    card = lambda at, which: f"62220004{at:04d}000{which}"
    rows = [(own(0, 1), card(0, 1), "10:00:00", "出", _nobodys(8000), "", 800, ""), (own(0, 2), "", "10:00:05", "进", own(0, 1), "", 800, ""),
            (own(0, 3), "", "10:00:20", "进", card(0, 1), "", 800, ""),
            (own(1, 2), card(1, 2), "10:00:05", "进", _nobodys(8001), "", 801, ""), (own(1, 1), "", "10:00:00", "出", own(1, 2), "", 801, ""),
            (own(1, 3), "", "10:00:02", "出", card(1, 2), "", 801, "")]
    cid = make_case("SYN every candidate")
    _plain(cid, client, "all", rows)
    assert {amount: [(group[0], group[1], group[3]) for group in groups] for amount, groups in _groups(cid).items()} == {
        800: [("123", None, 0)], 801: [("123", None, 0)]}


def test_near_misses_of_names_cards_and_candidates(client, make_case):
    """1 pays the card 2's rows print, five seconds before 2's receipt from 1, but for what each scene changes."""
    own = lambda at, which: f"70000005{at:04d}000{which}"
    card = lambda at, which: f"62220005{at:04d}000{which}"
    rows, holders, wanted = [], [], {}

    def scene(folds, asked, name="", holder="", *, payments=(("10:00:00", None),), payer=True, printed=True, tied=(), book=""):
        at, amount = len(wanted), 850 + len(wanted)
        holders.extend((own(at, account), card(at, 2), said) for account, said in tied)
        for clock, peer in payments:
            rows.append((own(at, 1), card(at, 1), clock, "出", card(at, 2) if peer is None else peer, name, amount, ""))
        rows.append((own(at, 2), card(at, 2) if printed else "", "10:00:05", "进", own(at, 1) if payer else "", "", amount, holder))
        if book:
            rows.append((own(at, 2), card(at, 2), "11:00:00", "进", SHOP, "", 2, book))
        wanted[amount] = folds, asked
    # The holder's name stands on other rows of the book, or in the account table.
    scene(0, "12", "张三", "", book="张三丰")
    scene(0, "12", "张三", "-", book="张三丰")
    scene(0, "12", "张三", "张三", tied=((2, "李四光"),))
    # No other person's name.
    for name, holder in (("支付宝", "张三"), ("阿里木·买买提", "阿里木买买提"), ("阿里木•买买提", "阿里木·买买提"), ("ZHANG SAN", "张三"), ("张三（工资）", "张三")):
        scene(1, "", name, holder)
    # The table gives the card to an account without a ledger too: only a receipt that names the payer says it was paid here.
    both = ((2, "合成乙"), (4, "合成乙"))
    scene(1, "", printed=False, tied=both)
    scene(0, "12", printed=False, tied=both, payer=False)
    # A payment to a card nobody explains is as good as one to nobody, or one of six hours before.
    scene(0, "112", payments=(("10:00:00", _nobodys(8100)), ("10:00:03", "")))
    scene(0, "112", payments=(("04:01:00", None), ("10:00:00", _nobodys(8101))))
    # The mark within a name does not silence the question about an unknown card either.
    scene(0, "12", "阿里木•买买提", "阿里木·买买提", payments=(("10:00:00", _nobodys(8102)),))
    # The payer names 2's holder, who has another book here: the two wait with one suggestion already, and keep it.
    scene(0, "12", "合成王五", "合成王五", payments=(("10:00:00", _nobodys(8103)),))
    rows.append((own(len(wanted) - 1, 5), "", "11:00:00", "进", SHOP, "", 2, "合成王五"))
    cid = make_case("SYN near misses")
    accepted(client, cid, [_holders(*holders)], scope_bank=None)
    _plain(cid, client, "all", rows)
    groups = _groups(cid)
    folded = {row["amount"]: row["n"] for row in db.q_raw("""select f.amount::int amount,count(*) n from mirror_pairs p join flows f on f.id=p.flow_id
        where p.case_id=? and p.flow_id<>p.kept_id and p.rule='card' group by all""", [cid])}
    assert {amount: (folded.get(amount, 0), "".join(group[0] for group in groups.get(amount, ()))) for amount in wanted} == wanted
    assert groups[max(wanted)][0][3] == 1


def test_a_long_run_to_a_card_nobody_explains_is_read_in_a_small_memory(client, make_case):
    """A payment a second for twenty minutes, and as many receipts that name the payer: each may be any of those near it."""
    def book(own, card, flag, peer):
        lines = ["交易时间,本方账号,本方卡号,对方账号,收付标志,交易金额,币种,交易流水号"]
        lines += [f"2041-03-15 10:{at // 60:02d}:{at % 60:02d},{own},{card},{peer},{flag},100.00,CNY,SYN{own}{at}" for at in range(1200)]
        return f"{own}.csv", "\n".join([*lines, ""]).encode()
    cid = make_case("SYN dense run")
    before = db.q_raw("select current_setting('memory_limit') n")[0]["n"]
    db.x("set memory_limit='2GB'")
    try:
        for member in (book(A, CA, "出", _nobodys(8200)), book(B, CB, "进", A)):
            register(client, cid, member, timeout=200)
    finally:
        db.x(f"set memory_limit='{before}'")
    assert db.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])[0]["n"] == 1


# A card listed beside the own account under a heading that does not say whose it is, and names written with other marks.

def _sheet(own, card, *moves, heading="卡号", start="本方账号"):
    """(clock, flag, counterparty, its name, amount) a row; the card under ``heading``, with business of its own before."""
    lines = [f"交易时间,{start},{heading},对方账号,对方户名,收付标志,交易金额,币种,交易流水号",
             f"2041-02-15 10:00:00,{own},{card},{SHOP},,进,1.00,CNY,SYF{own}"]
    lines += [f"2041-03-15 {clock},{own},{card},{peer},{name},{flag},{amount}.00,CNY,SYN{own}{at}"
              for at, (clock, flag, peer, name, amount) in enumerate(moves)]
    return f"{own}{card[-3:]}.csv", "\n".join([*lines, ""]).encode()


def test_a_card_only_listed_beside_the_account_is_reason_to_ask_and_never_to_fold(client, make_case):
    """A pays the card B's own rows list under 卡号: with A named back, with nobody named, and near misses. The cards fail
    the check digit, so nothing but the list speaks for them."""
    cid = make_case("SYN listed card")
    card = lambda at: f"62220009{at:04d}0000"
    scenes = {  # {amount: (the receipt's clock, flag, counterparty, its name), whether the two wait}
        501: (("10:00:05", "进", A, ""), True), 502: (("10:00:05", "进", "", ""), True), 503: (("10:00:05", "进", "", "合成戊"), True),
        504: (("10:09:05", "进", A, ""), True), 505: (("10:00:05", "出", A, ""), False), 506: (("10:00:05", "进", D, ""), True),
        507: (("10:00:05", "进", "7000000205040001", ""), False)}  # nothing says whose D is, the other has a book here
    register(client, cid, _sheet(A, CA, *(("10:00:00", "出", card(at), "", at) for at in scenes)))
    for at, ((clock, flag, peer, name), _) in scenes.items():  # the card with spaces in it once
        register(client, cid, _sheet(f"70000002{at:04d}0001", card(at) if at != 502 else "6222 0009 0502 0000", (clock, flag, peer, name, at),
                                     heading=("卡号", "查询卡号")[at % 2]))
    groups = _groups(cid)
    assert {at for at in scenes if any(verdict is None for _, verdict, *_ in groups.get(at, ()))} == {at for at, (_, waits) in scenes.items() if waits}
    assert db.q_raw("select count(*) n from mirror_pairs where case_id=?", [cid])[0]["n"] == 0
    _, restored = export_import(client, cid)
    assert _groups(restored).keys() == groups.keys()
    _, again = export_import(client, restored)
    assert _groups(again).keys() == groups.keys()


@pytest.mark.parametrize("said", ["an account", "a named account", "an account without a book", "an account whose book has no receipt",
                                  "an account whose book has the receipt", "an account, and both books have the receipt", "a book of its own"])
def test_a_listed_card_that_something_gives_to_another_is_still_asked_about(client, make_case, said):
    """The book of B lists the number beside its own account and has the receipt. The account table says that the number is
    an account, or another account's card: one of the two is meant, and nobody but the user can say which. The answer holds."""
    cid, numbers = make_case("SYN listed card, told otherwise by the table"), {at: f"62220009{at:04d}0000" for at in (501, 502)}
    held, folds = said.startswith(("an account w", "an account, ")), "the receipt" in said and "no receipt" not in said
    if said == "a book of its own":
        for number in numbers.values():
            register(client, cid, _sheet(number, ""))
    else:
        accepted(client, cid, [_holders(*((D, number, "合成丁") if held else (number, "", "合成乙" if "named" in said else "")
                                          for number in numbers.values()))], scope_bank=None)
    register(client, cid, _sheet(A, CA, *(("10:00:00", "出", number, "", at) for at, number in numbers.items())))
    if "whose book" in said or "both books" in said:
        register(client, cid, _sheet(D, "", *([("10:00:05", "进", A, "", at) for at in numbers] if folds else [])))
    for at, peer in ((501, A), (502, "")):  # the receipt names A, or nobody
        if "has the" not in said:
            register(client, cid, _sheet(f"70000002{at:04d}0001", numbers[at], ("10:00:05", "进", peer, "", at)))
        else:  # another day: no receipt of this payment
            register(client, cid, _sheet(f"70000002{at:04d}0001", numbers[at]))
    waiting = lambda: {at: [verdict for _, verdict, *_ in groups] for at, groups in _groups(cid).items()}
    folded = lambda: [row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])]
    if folds:
        # Of two books that both name A back, either may be the payment's.
        both = {501: [None]} if "both books" in said else {}
        assert waiting() == both and len(folded()) == 2 - len(both)
        return
    assert (waiting(), folded()) == ({501: [None], 502: [None]}, [])
    from app import analysis_snapshot
    for group in db.q_raw("select group_key,list(flow_id) ids from mirror_group_members where case_id=? group by 1", [cid]):
        mirror_pairs.decide(cid, group["group_key"], group["ids"], "same", analysis_snapshot.revision(cid), scope="pair")
    assert db.q_raw("select count(*) n from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])[0]["n"] == 2
    assert not any(None in verdicts for verdicts in waiting().values())
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert len(folded()) == 2


def test_a_name_with_another_mark_is_the_same_name(client, make_case):
    """A pays 阿里木·买买提 and writes no account; B's book writes the name with another mark. A name that may be cut
    short is asked about and never folds (v64); another name is another person."""
    cid = make_case("SYN middle dot")
    rows = [(f"70000003{at:04d}0001", f"70000003{at:04d}0002", 600 + at, paid, own) for at, (paid, own) in enumerate((
        ("阿里木·买买提", "阿里木·买买提"), ("阿里木•买买提", "阿里木·买买提"), ("阿里木买买提", "阿里木・买买提"),
        ("阿里木 买买提", "阿里木．买买提"), ("阿里木·买买", "阿里木·买买提"), ("合成戊", "阿里木·买买提")))]
    _plain(cid, client, "付", [(one, "", "10:00:00", "出", "", paid, amount, "合成甲") for one, _, amount, paid, _ in rows])
    _plain(cid, client, "收", [(two, "", "10:00:05", "进", one, "", amount, own) for one, two, amount, _, own in rows])
    paired = {row["amount"] for row in db.q_raw(
        "select f.amount::int amount from mirror_pairs p join flows f on f.id=p.flow_id where p.case_id=?", [cid])}
    assert _groups(cid).keys() | paired == {600, 601, 602, 603, 604} and 604 not in paired


def test_python_and_sql_leave_the_same_of_a_name():
    from app import counterparty
    names = [f"合成{chr(code)}甲" for code in range(1, 0x10000) if not 0xD800 <= code < 0xE000 and (
        chr(code).isspace() or chr(code) in counterparty._NAME_MARKS)] + ["John Smith", "", None, "a\\b'c"]
    rows = db.q_raw(f"select {counterparty.sql_unmarked('name')} read from (select unnest(?::varchar[]) name)", [names])
    assert [row["read"] for row in rows] == list(map(counterparty.unmarked, names)) == ["合成甲"] * (len(names) - 4) + ["JohnSmith", "", "", "a\\b'c"]


def test_the_listed_cards_take_the_room_the_package_leaves_and_stop_no_export(client, make_case):
    cid = make_case("SYN many listed cards")
    register(client, cid, _sheet(B, "6222000988880000", ("10:00:05", "进", "", "", 500)))
    register(client, cid, _sheet(A, CA, ("10:00:00", "出", "6222000988880000", "", 500)))
    db.x("""insert into restored_own_cards select ?,'SYN' || repeat('合成',28) || lpad(i::varchar,5,'0'),
        '6222' || lpad(i::varchar,15,'0') from range(10000) r(i)""", [cid])
    content, restored = export_import(client, cid)
    kept = package_meta(content)[0]["listed_own_cards"]
    assert [B, "6222000988880000"] in kept[:2] and 1000 < len(kept) < 10000
    assert _groups(restored).keys() == _groups(cid).keys() == {500}


# One bank number, written time and amount in two books, where a row names a number without a book here.

MAIN, MAIN2 = "7000000000000505", "7000000000000606"


def _numbered(own, card, flag, peer, name="", clock="10:00:00", number="SYNSAME1", *more):
    """A book whose one payment of 300 bears ``number``; ``card`` stands on its every row."""
    return _book(own, card, (clock, flag, peer, "300.00", {"交易流水号": number, "对手户名": name}), *more)


@pytest.mark.parametrize("names,number,register", [
    ("a card nobody explains, its check digit wrong", CB, ()),
    ("a card registered to an account without a book", CB, ((MAIN, CB, "合成乙"),)),
    ("a card registered to several, none with a book", CB, ((MAIN, CB, "合成乙"), (MAIN2, CB, "合成乙"))),
    ("19 digits where the register has 16", CB + "001", ((B, CB, "合成乙"),)),
    ("something behind the card", CB + "_0", ((B, CB, "合成乙"),)),
    ("something behind the account", B + "-1", ()),
])
def test_two_rows_of_one_bank_number_are_never_counted_twice_unasked(client, make_case, names, number, register):
    cid = _case(client, make_case, _numbered(A, CA, "出", number), _numbered(B, "", "进", A), *([_holders(*register)] if register else []))
    assert _state(client, cid) == ([], 2, 1)
    _answer(client, cid, "same")
    assert _state(client, cid) == (["decided_same"], 1, 0)


@pytest.mark.parametrize("payer,payee,after", [
    # Each names the card the other's own rows print, registered to a main account whose book is not here.
    ((CB, ""), (CA, ""), (["card"], 1, 0)), ((CB, "合成乙"), (CA, "合成甲"), (["card"], 1, 0)), ((CB, ""), (A, ""), (["card"], 1, 0)),
    # Near misses: another person's name, and a card neither prints.
    ((CB, "合成戊己"), (CA, ""), ([], 2, 1)), ((CB2, ""), (CA, ""), ([], 2, 1)),
])
def test_the_card_a_book_prints_settles_whose_the_number_is_beside_one_bank_number(client, make_case, payer, payee, after):
    cid = _case(client, make_case, _numbered(A, CA, "出", *payer), _numbered(B, CB, "进", *payee),
                _holders((MAIN, CB, "合成乙"), (MAIN2, CA, "合成甲"), (A, "", "合成甲"), (B, "", "合成乙")))
    assert _state(client, cid) == after
    if after[0]:
        [kept] = db.q_raw("""select payer_account,payee_account from effective_flows f where case_id=? and amount=300
            and id in (select kept_id from mirror_pairs where case_id=f.case_id)""", [cid])
        assert (kept["payer_account"], kept["payee_account"]) == (A, B)
        _, restored = export_import(client, cid)
        assert _state(client, restored) == after


@pytest.mark.parametrize("change", ["printed for two books", "registered to another book", "registered to another person",
                                    "numbers whole batches", "numbers whole batches to the account",
                                    "listed for another book", "a third row bears the number", "the minute alone"])
def test_a_printed_card_settles_nothing_where_something_speaks_against_it(client, make_case, change):
    clock, more, accounts = "10:00:00", [], [(MAIN, CB, "合成乙"), (MAIN2, CA, "合成甲"), (B, "", "合成乙")]
    batch = []
    if change == "printed for two books":
        more = [_book(D, CB)]
    elif change == "registered to another book":
        more, accounts = [_book(D, "")], [(D, CB, "合成乙"), *accounts[1:]]
    elif change == "registered to another person":
        accounts[0] = (MAIN, CB, "合成戊己")
    elif change.startswith("numbers whole batches"):
        batch = [("2041-03-18 10:00:00", "出", B if "account" in change else CB, amount, {"交易流水号": "SYNBATCH1"}) for amount in ("11.00", "12.00")]
    elif change == "a third row bears the number":
        more = [_book(D, "", ("2041-03-19 10:00:00", "出", SHOP, "5.00", {"交易流水号": "SYNSAME1"}))]
    elif change == "the minute alone":
        clock = "2041-03-15 10:00"
    cid = _case(client, make_case, _numbered(A, CA, "出", CB, "", clock, "SYNSAME1", *batch), _numbered(B, CB, "进", CA, "", clock),
                *more, _holders(*accounts))
    if change == "listed for another book":
        assert _state(client, cid) == (["card"], 1, 0)
        register(client, cid, _sheet(D, CB))
    rules, _, waiting = _state(client, cid)
    assert (rules, waiting) == ([], 1)


@pytest.mark.parametrize("change", ["a fee bears the number", "sent back by the balances", "the receipt names its own account",
                                    "the receipt names its own registered card"])
def test_what_keeps_one_bank_number_from_proving_keeps_no_question_away(client, make_case, change):
    """The payment names a number nothing explains; each book's rows are counted, and somebody is asked."""
    peer, paid, got, fee, accounts = A, "", "", (), []
    if change == "a fee bears the number":
        fee = [("10:00:00", "出", SHOP, "0.50", {"交易流水号": "SYNSAME1"})]
    elif change == "sent back by the balances":
        paid, got = "700.00", "1000.00"
    elif "card" in change:
        peer, accounts = CB, [_holders((B, CB, "合成乙"))]
    else:
        peer = B
    same = {"交易流水号": "SYNSAME1"}
    cid = _case(client, make_case, _book(A, CA, ("10:00:00", "出", CB2, "300.00", {**same, "交易余额": paid}), *fee),
                _book(B, "", ("10:00:00", "进", peer, "300.00", {**same, "交易余额": got})), *accounts)
    assert _state(client, cid) == ([], 2 + len(fee), 1)
    _answer(client, cid, "same")
    assert _state(client, cid) == (["decided_same"], 1 + len(fee), 0)


def test_a_fold_by_the_printed_card_leaves_the_next_payment_to_the_card_rule(client, make_case):
    """Two payments of one amount; the books tell the second by the card, with the first read as the transfer it is."""
    paid = [(clock, flag, peer, amount, {"交易余额": left, "交易流水号": number}) for clock, flag, peer, amount, left, number in (
        ("2041-03-10 09:00:00", "进", SHOP, "1.00", "1001.00", "SYNOWN1"), ("10:00:00", "出", CB, "300.00", "701.00", "SYNSAME1"),
        ("10:05:00", "出", CB, "300.00", "401.00", "SYNOWN2"), ("2041-03-20 09:00:00", "进", SHOP, "1.00", "402.00", "SYNOWN3"))]
    cid = _case(client, make_case, _book(A, CA, *paid),
                _book(B, CB, ("10:00:00", "进", A, "300.00", {"交易流水号": "SYNSAME1"}), ("10:05:00", "进", A, "300.00")),
                _holders((B, CB, "合成乙"), (MAIN, CB, "合成乙"), (A, CA, "合成甲")))
    assert _state(client, cid) == (["card", "card"], 2, 0)
