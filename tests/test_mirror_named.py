"""One row names the other's book, and that book is whole and holds one row it can be: one transfer, counted once (``named``).

A pays B 300 and writes a card of B's that nothing explains, or nothing; B's book writes A's account. Every number is synthetic.
"""
from collections import Counter

import pytest

from app import db, mirror_named, mirror_pairs
from test_folder_evidence import accepted
from test_mirror_cards import A, B, CA, CB, CB2, D, GOT, PAID, SHOP, _answer, _book, _case, _holders, _state
from test_mirror_pending_groups import export_import

NOTE = "6222000011119999"  # A card nothing in the case explains.
PAY = ("10:00:00", "出", NOTE, "300.00")
FIRST, LAST = ("2041-03-10 09:00:00", "进", SHOP, "2.00"), ("2041-03-20 09:00:00", "进", SHOP, "2.00")


def _whole(own, card, *moves, start="5000.00", **changes):
    """A book whose balances follow its rows. A move may end with changes of its own; ``skip`` leaves the row out, the balance
    moved all the same; ``extra`` moves the balance by more than the row says."""
    from decimal import Decimal
    left, rows = Decimal(start), []
    for clock, flag, peer, amount, *more in moves:
        more = dict(more[0]) if more else {}
        left += Decimal(amount) if flag == "进" else -Decimal(amount)
        if not more.pop("skip", False):
            rows.append((clock, flag, peer, amount, {"交易余额": f"{left:.2f}", **changes, **more}))
    return _book(own, card, *rows)


def _a(*moves, **options):
    return _whole(A, CA, FIRST, *moves, LAST, **options)


def _name(move, name, **more):
    return (*move[:4], {"对手户名": name, **more})


def _at(move, clock):
    return (clock, *move[1:])


BLANK = ("10:00:00", "出", "", "300.00")
PRIVATE = "6222000011112223"  # A sound card number.
ONE = (["named"], 1, 0)


def _why(cid):
    """What the rule says of the pairs it looked at, in a rebuild of its own."""
    census, folds = Counter(), mirror_named.folds
    with pytest.MonkeyPatch.context() as patch, db.transaction():
        patch.setattr(mirror_named, "folds", lambda *args, **more: folds(*args, **more, census=census))
        mirror_pairs.rebuild(cid)
    return dict(census)


def _facts(client, cid):
    """The state, less the two rows A's book opens and closes with."""
    rules, count, waiting = _state(client, cid)
    [other] = db.q_raw("select count(*) n from effective_flows where case_id=? and amount=2", [cid])
    return rules, count - other["n"], waiting


@pytest.mark.parametrize("members", [
    [_a(PAY), _book(B, "", GOT)],
    [_a(BLANK), _book(B, "", GOT)],
    # The other way round: B's book is the one named, and is whole.
    [_book(A, "", ("10:00:00", "出", B, "300.00")), _whole(B, "", FIRST, ("10:00:02", "进", NOTE, "300.00"), LAST)],
    [_book(A, "", ("10:00:00", "出", B, "300.00")), _whole(B, "", FIRST, ("10:00:02", "进", "", "300.00"), LAST)],
    # A payment sixteen days before, and one of the same day that names another book here.
    [_whole(A, CA, ("2041-02-27 09:00:00", *PAY[1:]), FIRST, PAY, LAST), _book(B, "", GOT)],
    [_a(PAY, ("12:00:00", "出", D, "300.00")), _book(B, "", GOT), _book(D, "", ("2041-03-01 09:00:00", "进", SHOP, "2.00"))],
    # The name A writes is the holder of B's book.
    [_a(_name(PAY, "合成乙")), _book(B, "", GOT), _holders((B, "", "合成乙"))],
    # Nobody knows the holder of B's book: the name A writes is no contradiction. Nor where D calls him alike.
    [_a(_name(PAY, "合成乙")), _book(B, "", GOT)],
    [_a(_name(PAY, "合成乙")), _book(B, "", GOT), _book(D, "", ("2041-03-01 09:00:00", "出", B, "2.00", {"对手户名": "合成乙"}))],
    # A writes the bank or the house that sent it, or the kind of transfer, and not B's holder.
    *([_a(_name(PAY, house)), _book(B, "", GOT), _holders((B, "", "合成乙"))] for house in ("合成财付通支付科技有限公司", "合成银行股份有限公司", "跨行转账")),
    # An equal payment to an account the table gives to somebody else, on another day; one to a private person's card, larger, beside it.
    [_a(BLANK, ("2041-03-17 10:00:00", "出", PRIVATE, "300.00")), _book(B, "", GOT), _holders((SHOP, PRIVATE, "合成丁"))],
    [_a(BLANK, ("10:00:20", "出", PRIVATE, "4000.00", {"对手户名": "合成丁"})), _book(B, "", GOT), _holders((SHOP, PRIVATE, "合成丁"))],
    ], ids=["number", "blank", "received-number", "received-blank", "far-payment", "names-a-third-book", "holder", "holder-unknown", "called-alike",
            "payment-house", "bank", "kind-of-transfer", "equal-to-another", "larger-to-a-person"])
def test_the_only_row_of_a_whole_book_is_the_one_named(client, make_case, members):
    cid = _case(client, make_case, *members)
    rules, count, waiting = _facts(client, cid)
    assert (rules, waiting) == (["named"], 0)
    pair = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=?", [cid])]
    told = mirror_pairs.rule_pairs(cid, pair)
    assert len(told) == 2 and all("一方写明规则" in one["statement"] for one in told.values())
    [end] = db.q_raw("select basis from mirror_card_ends where case_id=?", [cid])
    assert "没有缺行" in end["basis"]
    # Both rows stay, each with its own source.
    assert db.q_raw("select count(distinct (source_id,source_row)) n from flow_sources where case_id=? and flow_id in (select unnest(?::bigint[]))",
                    [cid, pair])[0]["n"] == 2


def test_two_payments_of_a_day_are_each_found(client, make_case):
    """B names A twice, for two amounts: neither row says that A's book lacks the other's payment."""
    cid = _case(client, make_case, _a(PAY, ("11:00:00", "出", NOTE, "70.00")), _book(B, "", GOT, ("11:00:03", "进", A, "70.00")))
    assert _facts(client, cid) == (["named", "named"], 2, 0)


NEAR = {
    # A second payment that may be the one meant, whatever it writes.
    "second-next-day": [_a(PAY, _at(PAY, "2041-03-16 10:00:00")), _book(B, "", GOT)],
    "second-blank": [_a(PAY, ("2041-03-12 10:00:00", *BLANK[1:])), _book(B, "", GOT)],
    "second-other-number": [_a(PAY, ("2041-03-17 10:00:00", "出", "6222000011118888", "300.00")), _book(B, "", GOT)],
    "second-masked": [_a(PAY, ("2041-03-17 10:00:00", "出", "6222****8888", "300.00")), _book(B, "", GOT)],
    "second-two-weeks-before": [_whole(A, CA, ("2041-03-01 09:30:00", *PAY[1:]), FIRST, PAY, LAST), _book(B, "", GOT)],
    "same-second": [_a(PAY, _name(PAY, "", 交易流水号="SYNOTHER")), _book(B, "", GOT)],
    "second-names-the-book": [_a(PAY, ("2041-03-17 10:00:00", "出", B, "300.00")), _book(B, "", GOT)],
    # A's book is not proved whole.
    "gap": [_a(PAY, ("2041-03-14 10:00:00", "出", SHOP, "300.00", {"skip": True})), _book(B, "", GOT)],
    "gap-of-another-amount": [_a(("2041-03-14 10:00:00", "出", SHOP, "50.00", {"skip": True}), PAY), _book(B, "", GOT)],
    "no-balances": [_book(A, CA, FIRST, PAY, LAST), _book(B, "", GOT)],
    "one-balance-missing": [_a((*PAY, {"交易余额": ""})), _book(B, "", GOT)],
    "row-entered-twice": [_a(PAY, ("2041-03-15 11:00:00", "出", SHOP, "9.00", {"交易流水号": "SYNT1"}),
                             ("2041-03-15 11:00:00", "出", SHOP, "0.00", {"交易金额": "9.00", "交易流水号": "SYNT2"})), _book(B, "", GOT)],
    # A payment is missing; two rows of one second after it close in neither order.
    "hole-beside-one-second": [_a(PAY, ("10:00:01", "出", SHOP, "40.00", {"skip": True}), ("11:00:00", "进", SHOP, "40.00"),
                                  ("11:00:00", "出", SHOP, "50.00")), _book(B, "", GOT)],
    # A payment and an equal sum the other way are missing, and B's book writes that the sum went back.
    "hole-that-cancels-out": [_a(PAY), _book(B, "", GOT, ("10:30:00", "出", A, "300.00"))],
    # A day without a time in A's book.
    "row-of-a-day": [_a(PAY, ("2041-03-17", "出", NOTE, "300.00")), _book(B, "", GOT)],
    # Somebody else is meant.
    "another-name": [_a(_name(PAY, "合成戊己")), _book(B, "", GOT), _holders((B, "", "合成乙"))],
    "longer-name": [_a(_name(PAY, "张三丰")), _book(B, "", GOT), _holders((B, "", "张三"))],
    # The house's name stands beside a person's, or on the row that names the book; or it settles in sums, here in one already joined.
    "house-and-a-person": [_a(_name(PAY, "支付宝-合成戊己")), _book(B, "", GOT), _holders((B, "", "合成乙"))],
    "house-on-the-other-row": [_a(PAY), _book(B, "", _name(GOT, "合成财付通支付科技有限公司")), _holders((A, CA, "合成甲"))],
    "house-with-a-sum": [_a(_name(PAY, "财付通"), ("10:05:00", "出", D, "900.00", {"对手户名": "财付通支付科技有限公司"})), _book(B, "", GOT),
                         _whole(D, "", ("10:05:02", "进", A, "900.00")), _holders((B, "", "合成乙"))],
    "house-with-another-house's-sum": [_a(_name(PAY, "跨行转账"), ("16:00:00", "出", D, "900.00", {"对手户名": "合成银行股份有限公司"})), _book(B, "", GOT),
                                       _whole(D, "", ("16:00:02", "进", A, "900.00")), _holders((B, "", "合成乙"))],
    # Friday's receipt, and a sum of the house on Monday, joined with its payment.
    "house-settles-on-monday": [_a(("10:00:02", "进", NOTE, "300.00", {"对手户名": "财付通"}), ("2041-03-18 09:30:00", "进", D, "900.00", {"对手户名": "财付通"})),
                                _book(B, "", ("10:00:00", "出", A, "300.00")), _whole(D, "", ("2041-03-18 09:29:58", "出", A, "900.00")), _holders((B, "", "合成乙"))],
    "house-known-as-a-holder": [_a(_name(PAY, "合成银行股份有限公司")), _book(B, "", GOT), _holders((B, "", "合成乙"), (SHOP, "", "合成银行股份有限公司"))],
    # B's receipt is missing from A's book, where a fee of the same amount stands: the balances show it.
    "house-and-a-gap": [_a(_name(BLANK, "合成银行股份有限公司"), ("10:00:30", "出", B, "300.00", {"skip": True})), _book(B, "", GOT), _holders((B, "", "合成乙"))],
    # Nobody knows B's holder; but the case knows the name as another's or as A's own, or D calls B's holder otherwise, or in letters that agree with nothing.
    "holder-of-another": [_a(_name(PAY, "合成乙")), _book(B, "", GOT), _holders((SHOP, "", "合成乙"))],
    "holder-of-its-own": [_a(_name(PAY, "合成甲")), _book(B, "", GOT), _holders((A, CA, "合成甲"))],
    "called-otherwise": [_a(_name(PAY, "合成乙")), _book(B, "", GOT), _book(D, "", ("2041-03-01 09:00:00", "出", B, "2.00", {"对手户名": "欧阳戊己"}))],
    "called-in-letters": [_a(_name(PAY, "合成乙")), _book(B, "", GOT), _book(D, "", ("2041-03-01 09:00:00", "出", B, "2.00", {"对手户名": "OUYANG WUJI"}))],
    # Two transfers, and A calls B's holder by two names.
    "two-names-for-one": [_a(_name(PAY, "合成乙"), ("11:00:00", "出", "", "70.00", {"对手户名": "欧阳戊己"})), _book(B, "", GOT, ("11:00:03", "进", A, "70.00"))],
    # A stranger pays A as much in the same minute, and what B paid went back.
    "stranger-and-returned": [_a(("10:00:02", "进", NOTE, "300.00", {"对手户名": "合成戊己"})), _book(B, "", ("10:00:00", "出", A, "300.00"), ("10:20:00", "进", "", "300.00"))],
    # An equal payment to somebody else's card, a few minutes away; or one to a card two books may own.
    "equal-close-by": [_a(BLANK, ("10:10:00", "出", PRIVATE, "300.00")), _book(B, "", GOT), _holders((SHOP, PRIVATE, "合成丁"))],
    "equal-to-its-other-card": [_a(BLANK, ("2041-03-17 10:00:00", "出", PRIVATE, "300.00")), _book(B, "", GOT), _holders((B, PRIVATE, "合成乙"))],
    "receipt-names-another": [_a(PAY), _book(B, "", _name(GOT, "合成戊己")), _holders((A, CA, "合成甲"))],
    "number-of-another": [_a(PAY), _book(B, "", GOT), _holders((SHOP, NOTE, "合成丁"))],
    "number-another-name-elsewhere": [_a(PAY, ("2041-03-16 10:00:00", "出", NOTE, "8.00", {"对手户名": "合成戊己"})), _book(B, "", GOT),
                                      _holders((B, "", "合成乙"))],
    "number-met-elsewhere": [_a(PAY, ("2041-03-16 10:00:00", "出", NOTE, "8.00")), _book(B, "", GOT), _book(D, "", ("2041-03-16 10:00:03", "进", A, "8.00"))],
    "masked-number": [_a(("10:00:00", "出", "6222****9999", "300.00")), _book(B, "", GOT)],
    # Two rows want one payment.
    "two-receipts": [_a(PAY), _book(B, "", GOT, ("2041-03-16 10:00:02", *GOT[1:]))],
    "two-books": [_a(PAY), _book(B, "", GOT), _book(D, "", ("2041-03-16 10:00:02", *GOT[1:]))],
    "two-books-by-card": [_a(PAY), _book(B, "", GOT), _book(D, "", ("2041-03-16 10:00:02", "进", CA, "300.00"))],
    # The amount with its fee, the amount brought back, a receipt booked late.
    "with-fee": [_a(PAY, ("10:05:00", "出", "", "305.00")), _book(B, "", GOT)],
    "came-back": [_a(PAY, ("10:20:00", "进", "", "300.00")), _book(B, "", GOT)],
    "came-back-and-again": [_a(PAY, ("10:20:00", "进", NOTE, "300.00"), _at(PAY, "10:30:00")), _book(B, "", GOT)],
    "much-later": [_a(PAY), _book(B, "", ("15:00:00", *GOT[1:]))],
    "receipt-first": [_a(PAY), _book(B, "", ("09:59:00", *GOT[1:]))],
    # The statement prints one card of the account, and the account has another.
    "part-of-the-cards": [_a(PAY), _book(B, "", GOT), _holders((A, CA, "合成甲"), (A, CB2, "合成甲"))],
    # B's own book lacks a row there.
    "gap-in-the-other": [_a(PAY), _whole(B, "", FIRST, GOT, ("2041-03-16 10:00:02", "进", SHOP, "300.00", {"skip": True}), LAST)],
}


# Why each waits. Those without a reason never reach the rule: no written end meets the receipt within two minutes.
WHY = {
    "second-next-day": {"rival": 1},
    "second-blank": {"rival": 1},
    "second-other-number": {"rival": 1},
    "second-masked": {"rival": 1},
    "second-two-weeks-before": {"rival": 1},
    "second-names-the-book": {"rival": 1},
    "row-of-a-day": {"rival": 1},
    "came-back-and-again": {"rival": 1},
    "same-second": {"rival": 2},
    "gap": {"a book lacks a row": 1},
    "gap-of-another-amount": {"a book lacks a row": 1},
    "hole-beside-one-second": {"a book lacks a row": 1},
    "gap-in-the-other": {"a book lacks a row": 1},
    "no-balances": {"named book not whole": 1},
    "one-balance-missing": {"named book not whole": 1},
    "row-entered-twice": {"named book not whole": 1},
    "hole-that-cancels-out": {"rows around": 1},
    "another-name": {"another name": 1},
    "longer-name": {"another name": 1},
    "house-and-a-person": {"another name": 1},
    "house-on-the-other-row": {"another name": 1},
    "house-with-a-sum": {"a sum of the service": 1},
    "house-with-another-house's-sum": {"a sum of the service": 1},
    "house-settles-on-monday": {"a sum of the service": 1},
    "house-known-as-a-holder": {"holder of another": 1},
    "house-and-a-gap": {"a book lacks a row": 1},
    "receipt-names-another": {"another name": 1},
    "holder-of-another": {"holder of another": 1},
    "holder-of-its-own": {"holder of another": 1},
    "called-otherwise": {"holder of another": 1},
    "called-in-letters": {"holder of another": 1},
    "two-names-for-one": {"book named twice": 2},
    "stranger-and-returned": {"returned": 1},
    "equal-close-by": {"rival": 1},
    "equal-to-its-other-card": {"rival": 1},
    "number-of-another": {},
    "masked-number": {},
    "much-later": {},
    "number-another-name-elsewhere": {"number of another name": 1},
    "number-met-elsewhere": {"number meets another book": 2},
    "two-receipts": {"claim": 1},
    "two-books": {"claim": 1},
    "two-books-by-card": {"claim": 1},
    "with-fee": {"fee": 1},
    "came-back": {"back": 1},
    "receipt-first": {"order": 1},
    "part-of-the-cards": {"part of the cards": 1},
}


@pytest.mark.parametrize("near", NEAR)
def test_a_near_miss_waits_and_loses_no_payment(client, make_case, near):
    cid = _case(client, make_case, *NEAR[near])
    rules, count, waiting = _facts(client, cid)
    assert _why(cid) == WHY[near]
    assert "named" not in rules
    written = db.q_raw("select count(*) n from flows where case_id=? and amount>2", [cid])[0]["n"]
    assert count == written - len(rules)
    assert db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid]) == [] or rules


@pytest.mark.parametrize("start,end", [("2041-03-15 09:59:00", None), (None, "2041-03-15 10:01:00")])
def test_a_statement_that_begins_or_ends_beside_the_payment_proves_nothing(client, make_case, start, end):
    """Within three days before a payment, and at once after it, the other half could stand outside the statement."""
    from test_folder_evidence import table, transaction
    rows = []
    for number, (clock, flag, peer, left) in enumerate(((FIRST[0], "进", SHOP, "1002.00"), ("2041-03-15 10:00:00", "出", NOTE, "702.00"),
                                                        (LAST[0], "进", SHOP, "704.00"))):
        if (start is None or clock > start) and (end is None or clock < end):
            rows.append(transaction(**{"交易账号": A, "交易卡号": CA, "交易时间": clock, "收付标志": flag, "交易对手账卡号": peer, "对手户名": "",
                                       "对手开户银行": "", "交易金额": "300.00" if flag == "出" else "2.00", "交易余额": left, "交易流水号": f"SYNE{number}"}))
    cid = _case(client, make_case, ("syn/短.csv", table("transaction", rows)), _book(B, "", GOT))
    assert db.q_raw("select 1 from mirror_pairs where case_id=?", [cid]) == []


EXPLAINED = {"somebody else's card": _holders((SHOP, NOTE, "合成丁")),
             "a book of its own": _book(NOTE, "", ("2041-03-01 09:00:00", "进", SHOP, "2.00")),
             "a second receipt": _book(D, "", ("2041-03-16 10:00:02", *GOT[1:]))}


@pytest.mark.parametrize("explained", EXPLAINED)
def test_what_a_later_file_says_of_the_number_counts_in_any_order(client, make_case, explained):
    """The fold goes when a file explains the number, whenever that file comes, and comes back when it is withdrawn."""
    members = [_a(PAY), _book(B, "", GOT)]
    seen = []
    for place in (0, 1):
        cid = _case(client, lambda name: make_case(f"{name} {place}"), *members[:place], EXPLAINED[explained], *members[place:])
        seen.append(_facts(client, cid))
    cid = _case(client, make_case, *members)
    assert _facts(client, cid) == ONE
    known = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])}
    accepted(client, cid, [EXPLAINED[explained]], scope_bank=None)
    seen.append(_facts(client, cid))
    assert "named" not in seen[0][0] and seen == seen[:1] * 3
    assert db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid]) == []
    if later := {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])} - known:
        client.delete(f"/api/batches/{later.pop()}", params={"case_id": cid}).raise_for_status()
        assert _facts(client, cid) == ONE


def test_the_number_explained_as_the_books_own_keeps_the_transfer(client, make_case):
    cid = _case(client, make_case, _a(PAY), _book(B, "", GOT))
    assert _facts(client, cid) == ONE
    accepted(client, cid, [_holders((B, NOTE, "合成乙"))], scope_bank=None)
    assert _facts(client, cid) == (["mutual"], 1, 0)  # Now both rows name each other.


def test_the_order_of_import_changes_nothing(client, make_case):
    found = set()
    members = [_a(PAY), _book(B, "", GOT), _book(D, "", ("2041-03-01 09:00:00", "进", SHOP, "2.00"))]
    for number, order in enumerate((members, members[::-1], [members[2], members[0], members[1]])):
        cid = _case(client, lambda name: make_case(f"{name} {number}"), *order)
        found.add(str(_facts(client, cid)))
    assert found == {str(ONE)}


def test_a_fold_taken_back_stays_two_and_travels_with_the_case(client, make_case):
    cid = _case(client, make_case, _a(PAY), _book(B, "", GOT))
    _, restored = export_import(client, cid)
    assert _facts(client, restored) == ONE
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=?", [cid])]
    from app import analysis_snapshot
    [group] = mirror_pairs.rule_groups(cid, ids)
    mirror_pairs.decide(cid, group["group_key"], ids, "separate", analysis_snapshot.revision(cid))
    rules, count, _ = _facts(client, cid)
    assert (rules, count) == ([], 2)
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _facts(client, cid)[:2] == ([], 2)
    _, restored = export_import(client, cid)
    assert _facts(client, restored)[:2] == ([], 2)


def test_only_the_one_record_is_read_as_the_book(client, make_case):
    """Another payment to the same number, with no receipt, keeps the number as its end."""
    cid = _case(client, make_case, _a(PAY, ("2041-03-17 10:00:00", "出", NOTE, "70.00")), _book(B, "", GOT))
    assert _facts(client, cid) == (["named"], 2, 0)
    ends = {row["amount"]: row["payee_account"] for row in db.q_raw(
        "select cast(amount as int) amount,payee_account from effective_flows where case_id=? and self_account=payer_account and amount>2", [cid])}
    assert ends[300] != ends[70]


EARLY = "2041-03-15 09:59:20", "进"  # B's clock runs behind: the receipt stands 40 seconds before the payment.


@pytest.mark.parametrize("later", ["10:01:00", "12:00:00", "2041-03-17 10:00:00"])
def test_a_receipt_on_a_clock_that_runs_behind_is_neither_passed_over_nor_lost(client, make_case, later):
    """The named book holds the true receipt a little before the payment and an equal one after it: both may be it."""
    paid = _book(A, "", ("10:00:00", "出", B, "300.00"))
    cid = _case(client, make_case, paid, _whole(B, "", FIRST, (*EARLY, NOTE, "300.00"), (later, "进", NOTE, "300.00"), LAST))
    rules, count, _ = _facts(client, cid)
    assert (rules, count) == ([], 3)


def test_the_only_receipt_on_a_clock_that_runs_behind_waits(client, make_case):
    cid = _case(client, make_case, _book(A, "", ("10:00:00", "出", B, "300.00")), _whole(B, "", FIRST, (*EARLY, NOTE, "300.00"), LAST))
    assert _facts(client, cid) == ([], 2, 1) and _why(cid) == {"order": 1}


# A's book is whole, but wages or settlements stand in it as one row: the row that fits may be another transfer, and the true one
# lies in the sum. Three transfers were made, and two rows of A and one of B are seen.
SUM = ("10:00:20", "出", "", "4000.00")
INNER = "6222000099990077"  # An inner account of the bank, which nothing in the case explains.
MONTH = ("2041-02-11 09:00:00", "进", SHOP, "2.00")
SUMS = {
    "same-minute": [_a(BLANK, SUM), _book(B, "", GOT)],
    "two-hours-before": [_a(_at(SUM, "08:00:00"), BLANK), _book(B, "", GOT)],
    "day-before": [_a(_at(SUM, "2041-03-14 17:00:00"), BLANK), _book(B, "", GOT)],
    "after-midnight": [_a(BLANK, _at(SUM, "2041-03-16 00:20:00")), _book(B, "", GOT)],
    "inner-account": [_a(BLANK, (*SUM[:2], INNER, SUM[3])), _book(B, "", GOT)],
    "beside-a-number": [_a(PAY, (*SUM[:2], INNER, SUM[3])), _book(B, "", GOT)],
    # B's book shows the parts of a sum paid to B.
    "to-the-receiver": [_a(BLANK, (*SUM[:2], B, SUM[3])), _book(B, "", GOT)],
    "named-wages": [_a(BLANK, _name(SUM, "合成代发工资")), _book(B, "", GOT)],
    # An inner account of the bank that the table explains: by a person's name but with no card, or by a card and a name of no person.
    "inner-like-a-person": [_a(BLANK, (*SUM[:2], INNER, SUM[3])), _book(B, "", GOT), _holders((INNER, "", "合成丁"))],
    "card-of-no-person": [_a(BLANK, (*SUM[:2], PRIVATE, SUM[3])), _book(B, "", GOT), _holders((SHOP, PRIVATE, "代发工资户"))],
    # A merchant: B paid it, its book holds the day's settlement and an equal receipt of somebody else.
    "settlement": [_book(A, "", ("10:00:00", "出", B, "300.00")),
                   _whole(B, "", FIRST, ("10:00:02", "进", "", "300.00"), ("2041-03-16 01:00:00", "进", "", "5000.00"), LAST)],
}
# D's statement shows a month earlier that the named book leaves single rows out.
LEFT_OUT = {
    "another-employee": [_whole(A, CA, MONTH, ("2041-02-15 10:00:20", "出", "", "3900.00"), FIRST, BLANK, LAST), _book(B, "", GOT),
                         _book(D, "", ("2041-02-15 10:00:02", "进", A, "77.00"))],
    "another-customer": [_book(A, "", ("10:00:00", "出", B, "300.00")),
                         _whole(B, "", MONTH, ("2041-02-16 01:00:00", "进", "", "3900.00"), FIRST, ("10:00:02", "进", "", "300.00"), LAST),
                         _whole(D, "", MONTH, ("2041-02-15 10:00:00", "出", B, "77.00"), LAST)],
}


@pytest.mark.parametrize("members,why", [*((one, "a sum beside it") for one in SUMS.values()), *((one, "book not singly listed") for one in LEFT_OUT.values())],
                         ids=[*SUMS, *LEFT_OUT])
def test_a_book_that_holds_transfers_in_sums_proves_nothing(client, make_case, members, why):
    cid = _case(client, make_case, *members)
    rules, _, waiting = _state(client, cid)
    assert rules == [] and waiting == 1 and _why(cid) == {why: 1}


@pytest.mark.parametrize("members", [
    # The larger row says whose it is, went the other way, stands two days away, or is smaller.
    [_a(BLANK, (*SUM[:2], D, SUM[3])), _book(B, "", GOT), _book(D, "")],
    [_a(BLANK, (SUM[0], "进", "", SUM[3])), _book(B, "", GOT)],
    [_a(BLANK, _at(SUM, "2041-03-17 10:00:00")), _book(B, "", GOT)],
    [_a(BLANK, (*SUM[:3], "299.00")), _book(B, "", GOT)],
    # D's payment of a month earlier has its row in the named book.
    [_whole(A, CA, MONTH, ("2041-02-15 10:00:00", "出", "", "77.00"), FIRST, BLANK, LAST), _book(B, "", GOT), _book(D, "", ("2041-02-15 10:00:02", "进", A, "77.00"))],
], ids=["to-a-book", "other-way", "two-days", "smaller", "has-its-row"])
def test_rows_that_are_no_sum_leave_the_proof(client, make_case, members):
    cid = _case(client, make_case, *members)
    folded = db.q_raw("select count(*) n from mirror_pairs p join flows f on f.id=p.flow_id where p.case_id=? and p.rule='named' and p.flow_id<>p.kept_id and f.amount=300", [cid])
    assert folded == [{"n": 1}]


def test_equal_payments_on_a_steady_clock_are_not_crossed(client, make_case):
    """Both receipts stand 128 seconds before their own payments: within two minutes of the first payment stands the second one's."""
    pays = [("10:00:00", "出", NOTE, "300.00"), ("10:03:00", "出", NOTE, "300.00")]
    got = [("09:57:52", "进", A, "300.00"), ("10:00:52", "进", A, "300.00")]
    cid = _case(client, make_case, _a(*pays), _book(B, "", *got))
    assert _state(client, cid)[0] == []


FROM_CARD = ("10:00:02", "进", CA, "300.00")  # B's book writes the card A's book prints.


def test_the_card_the_named_book_alone_prints_names_it(client, make_case):
    cid = _case(client, make_case, _a(PAY), _book(B, "", FROM_CARD))
    assert _facts(client, cid) == ONE
    # Both rows are read as the two books, and say why.
    ends = db.q_raw("select role,account,basis from mirror_card_ends where case_id=? order by role", [cid])
    accounts = {row["raw_self_account"]: row["self_account"] for row in db.q_raw("select distinct raw_self_account,self_account from effective_flows where case_id=?", [cid])}
    assert [(row["role"], row["account"]) for row in ends] == [("payee", accounts[B]), ("payer", accounts[A])]
    assert CA in ends[0]["basis"] and CA in ends[1]["basis"]


@pytest.mark.parametrize("members", [
    # Another book prints the card as well, or lists it, or the account table gives it to somebody else.
    [_a(PAY), _book(B, "", FROM_CARD), _book(D, CA)],
    [_a(PAY), _book(B, "", FROM_CARD), _holders((SHOP, CA, ""))],
    [_a(PAY), _book(B, "", FROM_CARD), _holders((A, CA, "合成甲"), (SHOP, CA, "合成丁"))],
    # A second payment that may be the one, to a number nobody explains and in somebody else's name.
    [_a(PAY, ("12:00:00", "出", CB2, "300.00", {"对手户名": "合成中间人"})), _book(B, "", FROM_CARD)],
    # The amount comes back from another number.
    [_a(PAY, ("15:00:00", "进", CB2, "300.00", {"对手户名": "合成中间人"})), _book(B, "", FROM_CARD)],
    [_a(PAY, ("15:00:00", "进", CB2, "300.00", {"对手户名": "合成中间人"})), _book(B, "", GOT)],
], ids=["two-print", "another-account", "two-accounts", "go-between", "back", "back-by-account"])
def test_what_keeps_a_named_card_from_settling_it(client, make_case, members):
    cid = _case(client, make_case, *members)
    rules, _, waiting = _facts(client, cid)
    assert rules == [] and waiting >= 1
