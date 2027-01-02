"""One row names the other's book and the balances of both books close around the two: one transfer (``both_books``, v99).

Every number is synthetic."""
from collections import Counter

import pytest

from app import db, mirror_pairs, mirror_whole_stretch
from test_cross_source_support import register
from test_folder_evidence import accepted
from test_mirror_cards import A, B, CA, D, SHOP, _case, _holders
from test_mirror_couples import _open, _waiting
from test_mirror_named import _whole

NOTE, OTHER = "6222000011119999", "6222000011118888"  # Nothing in the case explains them.
FIRST, LAST = ("09:00:00", "进", SHOP, "2.00"), ("19:00:00", "进", SHOP, "3.00")
PAID, GOT = ("10:00:00", "出", B, "300.00"), ("10:00:02", "进", A, "300.00")
# An equal payment of the same week keeps the older rules, which look fifteen days around, from deciding.
WEEK = ("2041-03-13 10:00:00", "出", SHOP, "300.00")
WEEK_IN = ("2041-03-13 11:00:00", "进", SHOP, "300.00")


def _a(*moves, **more):
    return _whole(A, CA, WEEK, WEEK_IN, FIRST, *moves, LAST, **more)


def _b(*moves, **more):
    return _whole(B, "", WEEK, WEEK_IN, FIRST, *moves, LAST, **more)


def _at(move, clock):
    return (clock, *move[1:])


def _says(move, number, **more):
    return (*move[:2], number, move[3], *([more] if more else []))


def _rules(cid):
    return sorted({row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])})


def _why(cid):
    """What the rule says of the pairs it looked at, in a rebuild of its own."""
    census, folds = Counter(), mirror_whole_stretch.folds
    with pytest.MonkeyPatch.context() as patch, db.transaction():
        patch.setattr(mirror_whole_stretch, "folds", lambda *args, **more: folds(*args, **more, census=census))
        mirror_pairs.rebuild(cid)
    return dict(census)


@pytest.mark.parametrize("backwards", [False, True], ids=["in-order", "other-order"])
@pytest.mark.parametrize("members", [
    (_a(PAID), _b(_says(GOT, NOTE))),
    (_a(PAID), _b(_says(GOT, ""))),
    (_a(_says(PAID, NOTE)), _b(GOT)),
    (_a(_says(PAID, "")), _b(GOT)),
], ids=["receipt-unknown", "receipt-blank", "payment-unknown", "payment-blank"])
def test_one_row_names_the_other_book(client, make_case, members, backwards):
    cid = _case(client, make_case, *members[::-1 if backwards else 1])
    assert _rules(cid) == ["both_books"], _why(cid)
    [pair] = db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])
    assert "双方余额规则" in mirror_pairs.rule_pairs(cid, [pair["flow_id"]])[pair["flow_id"]]["statement"]


def _c(*moves, **more):
    return _whole(D, "", FIRST, *moves, LAST, **more)


C_PAID = ("10:00:01", "出", B, "300.00")
GAP = ("10:04:00", "出", SHOP, "11.00", {"skip": True})


@pytest.mark.parametrize("members, why", [
    ((_a(PAID), _b(_says(GOT, D)), _c()), None),
    ((_a(PAID), _b(_says(GOT, ""), _says(_at(GOT, "10:09:00"), OTHER))), None),
    ((_a(PAID, _at(PAID, "10:09:00")), _b(_says(GOT, ""))), None),
    ((_a(PAID), _b(_says(GOT, NOTE), GAP)), "balances"),
    ((_a(PAID, GAP), _b(_says(GOT, NOTE))), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE), **{"交易余额": ""})), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE), **{"交易余额": "0.00"})), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE), ("10:05:00", "进", SHOP, "7.00", {"skip": True}), ("10:05:00", "出", SHOP, "7.00", {"交易是否成功": "0"}))), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE)), _c(C_PAID)), "other row"),
    ((_a(PAID), _b(_says(GOT, NOTE)), _c(_says(C_PAID, OTHER))), "other row"),
    ((_a(PAID), _b(_says(GOT, NOTE, 对手户名="合成丙")), _c(), _holders((A, CA, "合成甲"), (D, "", "合成丙"))), "holder of another book"),
    ((_a(PAID), _b(_says(GOT, NOTE, 对手户名="欧阳戊己")), _holders((A, CA, "合成甲"))), "another person"),
    # B's clock is twenty minutes slow: the receipt beside the first payment is the second one's.
    ((_a(PAID, _at(PAID, "10:20:00")), _b(_says(_at(GOT, "09:40:00"), ""), _says(_at(GOT, "10:00:00"), ""))), "clock off"),
    ((_a(PAID), _b(_says(_at(GOT, "10:02:30"), NOTE))), None),
    ((_a(PAID), _b(_says(_at(GOT, "09:59:00"), NOTE))), "order"),
], ids=["third-book", "second-receipt", "second-payment", "gap-in-named", "gap-in-naming", "no-balance", "zero-balance", "failed-row",
        "third-pays-named", "third-unknown", "third-holder", "another-name", "slow-clock", "too-late", "before"])
def test_what_is_not_proved_is_not_joined(client, make_case, members, why):
    cid = _case(client, make_case, *members)
    found = _why(cid)
    assert _rules(cid) == [] and not found.get("folded") and (found == {} if why is None else found.get(why)), found


@pytest.mark.parametrize("members, count", [
    # A second receipt eleven minutes later, and a second payment that names nobody.
    ((_a(PAID), _b(_says(GOT, ""), _says(_at(GOT, "10:12:00"), OTHER))), 1),
    ((_a(PAID, _says(_at(PAID, "10:09:00"), "")), _b(_says(GOT, NOTE))), 1),
    # A second receipt that names a third book and is joined there, each freeing the other.
    ((_a(PAID), _b(_says(GOT, NOTE), _says(_at(GOT, "10:05:02"), D)), _c(_at(PAID, "10:05:00"))), 2),
    # Rows of one second in any order are one step.
    ((_a(PAID, ("10:03:00", "进", SHOP, "5.00")), _b(("10:00:02", "进", SHOP, "8.00"), _says(GOT, NOTE), ("10:00:02", "出", SHOP, "9.00"))), 1),
], ids=["far-receipt", "payment-naming-nobody", "joined-elsewhere", "one-second"])
def test_rows_that_take_no_place(client, make_case, members, count):
    cid = _case(client, make_case, *members)
    found = _why(cid)
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == count, found


def test_a_third_book_takes_the_pair_back_and_gives_it_back(client, make_case):
    cid = _case(client, make_case, _a(PAID), _b(_says(GOT, NOTE)))
    assert _rules(cid) == ["both_books"]
    known = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])}
    accepted(client, cid, [_c(C_PAID)], scope_bank=None)
    assert _rules(cid) == [] and db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid]) == []
    [later] = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])} - known
    client.delete(f"/api/batches/{later}", params={"case_id": cid}).raise_for_status()
    assert _rules(cid) == ["both_books"]


def test_the_users_two_stands_and_travels_with_the_case(client, make_case):
    from app import analysis_snapshot
    from test_mirror_pending_groups import export_import
    cid = _case(client, make_case, _a(PAID), _b(_says(GOT, "")))
    _, restored = export_import(client, cid)
    assert _rules(restored) == ["both_books"]
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=?", [cid])]
    [group] = mirror_pairs.rule_groups(cid, ids)
    mirror_pairs.decide(cid, group["group_key"], ids, "separate", analysis_snapshot.revision(cid))
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _rules(cid) == []


@pytest.mark.parametrize("backwards", [False, True], ids=["in-order", "other-order"])
def test_two_rows_that_name_each_other_beside_equal_ones_of_the_day(client, make_case, backwards):
    """A second transfer an hour later keeps neither open."""
    members = (_a(PAID, _at(PAID, "11:00:00")), _b(GOT, _at(GOT, "11:00:02")))
    cid = _case(client, make_case, *members[::-1 if backwards else 1])
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == 2
    assert db.q_raw("select 1 from mirror_groups where case_id=? and verdict is null", [cid]) == []


@pytest.mark.parametrize("day", ["2041-03-03", "2041-03-02"], ids=["proved", "two-days-only"])
def test_a_number_other_transfers_prove_names_the_book(client, make_case, day):
    """Three payments of two books prove the number B's: a payment of A to it is joined with the receipt that writes an unknown one."""
    number, c, d = "9100000000000000001", "8000000001", "8000000002"
    of = [(c, "2041-03-01 09:00:00", "110.00"), (d, "2041-03-02 09:00:00", "120.00"), (c, f"{day} 12:00:00", "130.00")]
    books = [_whole(own, "", *((clock, "出", number, amount) for book, clock, amount in of if book == own)) for own in (c, d)]
    cid = _case(client, make_case, _a(_says(PAID, number)), _b(_says(_at(GOT, "10:00:40"), NOTE)), *books,
                # B's two files carry one balance on: 360.00 came in before the second begins with 5000.00.
                _whole(B, "", *((clock, "进", book, amount) for book, clock, amount in of), start="4640.00"))
    assert _rules(cid) == (["both_books", "number"] if day.endswith("3") else [])
    if day.endswith("3"):
        [end] = db.q_raw("""select e.basis from mirror_card_ends e join mirror_pairs p using (case_id,flow_id) join flows f on f.id=e.flow_id
            where e.case_id=? and p.rule='both_books' and f.self_account=? and e.role='payee'""", [cid, A])
        assert f"号码 {number} 由别的往来证明属于账号 {B} 的账本" in end["basis"]


def test_a_number_proved_to_be_a_third_books_keeps_the_pair_open(client, make_case):
    """This very pair is what keeps the number from being proved."""
    number, c, d, third = "9100000000000000001", "8000000001", "8000000002", "8000000003"
    of = [(c, "2041-03-01 09:00:00", "110.00"), (d, "2041-03-02 09:00:00", "120.00"), (c, "2041-03-03 12:00:00", "130.00")]
    books = [_whole(own, "", *((clock, "出", number, amount) for book, clock, amount in of if book == own)) for own in (c, d)]
    cid = _case(client, make_case, _a(PAID), _b(_says(GOT, number)), *books, _whole(third, "", *((clock, "进", book, amount) for book, clock, amount in of)))
    found = _why(cid)
    assert _rules(cid) == [] and found.get("number of another book") == 1, found


def _back(when, number="", **more):
    return (when, "进", number, "300.00", more)


@pytest.mark.parametrize("back, joined", [
    (_back("2041-03-17 10:00:00"), True), (_back("2041-03-17 10:00:00", OTHER), True),
    (_back("2041-03-17 10:00:00", 摘要说明="汇款退回"), False), (_back("2041-03-17 10:00:00", OTHER, 摘要说明="退款"), False),
    (_back("2041-03-17 10:00:00", 摘要说明="退款申请"), True), (_back("2041-03-14 10:00:00", 摘要说明="汇款退回"), True),
    (_back("2041-04-10 10:00:00", 摘要说明="汇款退回"), True), (_back("2041-04-10 10:00:00", 交易流水号="SYN7390T41"), False),
], ids=["no-words", "unknown-number", "sent-back", "refund", "asked-for-only", "before-the-payment", "long-after", "its-number-long-after"])
def test_money_that_comes_back_undoes_the_pair_only_where_it_is_written(client, make_case, back, joined):
    before = [back] if back[0] < "2041-03-15" else []
    after = [] if before else [back]
    member = _whole(A, CA, WEEK, WEEK_IN, *before, FIRST, (*PAID, {"交易流水号": "SYN7390T41"}), LAST, *after, start="7000.00")
    cid = _case(client, make_case, member, _b(_says(GOT, NOTE)))
    found = _why(cid)
    assert _rules(cid) == (["both_books"] if joined else []) and (joined or found.get("returned") == 1), found


AGAIN = ("10:00:40", "进", "", "300.00")


@pytest.mark.parametrize("back, out, more, joined", [
    (AGAIN, None, (), False), (_says(AGAIN, OTHER), None, (), False), (("2041-03-16 23:00:00", *AGAIN[1:]), None, (), False),
    (AGAIN, ("10:00:30", "出", "", "300.00"), (), True), (AGAIN, ("10:30:30", "出", "", "300.00"), (), False),
    (_says(AGAIN, D), None, (_c(),), True), (_says(_at(AGAIN, "10:00:00"), ""), None, (), False), (_says(_at(AGAIN, "10:00:00"), OTHER), None, (), True),
    (_says(_at(AGAIN, "10:00:00"), B), None, (), False), (("2041-03-18 09:00:00", "进", B, "300.00"), None, (), False),
    (("2041-03-18 09:00:00", "进", B, "300.00"), ("11:00:00", "出", OTHER, "300.00"), (), False),
    (("2041-03-18 09:00:00", *AGAIN[1:]), None, (), True), (("2041-04-02 09:00:00", "进", B, "300.00"), None, (), True),
    (("2041-03-16", *AGAIN[1:]), None, (), False),
], ids=["at-once", "from-an-unknown-number", "next-day", "the-other-book-paid-it", "the-other-book-paid-later", "from-a-third-book", "same-second", "same-second-from-a-number", "same-second-from-the-book", "third-day-from-the-book", "third-day-though-the-book-paid-a-shop", "third-day-from-nobody", "long-after-from-the-book", "day-alone"])
def test_a_payment_that_may_have_failed_is_not_joined_with_a_strangers_money(client, make_case, back, out, more, joined):
    """A's 300 come back without a word, and B receives 300 from a stranger beside them: both books are whole."""
    first, last = (LAST, back) if len(back[0]) > 8 else (back, LAST)
    cid = _case(client, make_case, _whole(A, CA, FIRST, PAID, first, last, start="7000.00"), _b(_says(GOT, NOTE), *([out] if out else [])), *more)
    found = _why(cid)
    pairs = db.q_raw("""select 1 from mirror_pairs m join flows f on f.id=m.flow_id and f.case_id=m.case_id where m.case_id=? and m.flow_id<>m.peer_id
        and f.self_account=? and f.payer_account=? and f.trade_time='2041-03-15 10:00:00'""", [cid, A, A])
    assert bool(pairs) is joined and (joined or found.get("returned") == 1), found


def test_a_receipt_that_names_its_payer_is_joined_though_as_much_comes_later(client, make_case):
    cid = _case(client, make_case, _whole(A, CA, WEEK, FIRST, _says(PAID, NOTE), AGAIN, LAST, start="7000.00"), _b(GOT))
    assert _rules(cid) == ["both_books"]


@pytest.mark.parametrize("members, count", [
    # B's nameless receipt beside the payment, and one thirteen minutes, or a day, later that names A.
    ((_a(PAID), _b(_says(GOT, ""), _at(GOT, "10:13:00"))), 0),
    ((_a(PAID), _whole(B, "", WEEK, WEEK_IN, FIRST, _says(GOT, ""), LAST, ("2041-03-16 21:00:00", *GOT[1:]))), 0),
    # A paid twice: each receipt has its payment.
    ((_a(PAID, _at(PAID, "10:13:00")), _b(_says(GOT, ""), _at(GOT, "10:13:02"))), 2),
    ((_a(PAID, _at(PAID, "10:30:00")), _b(_says(GOT, ""), _says(_at(GOT, "10:30:02"), ""))), 2),
    # An earlier payment that names B has no receipt; or the receipt names A, and the earlier one of A's names B.
    ((_a(_at(PAID, "09:40:00"), PAID), _b(_says(GOT, NOTE))), 0),
    ((_a(_at(PAID, "09:40:00"), _says(PAID, NOTE)), _b(GOT)), 0),
    # Two days on it is another payment's.
    ((_a(PAID), _whole(B, "", WEEK, WEEK_IN, FIRST, _says(GOT, ""), LAST, ("2041-03-17 10:00:00", *GOT[1:]))), 1),
], ids=["later-receipt", "next-day-receipt", "both-paid", "two-silent", "earlier-payment", "earlier-payment-named", "two-days-later"])
@pytest.mark.parametrize("backwards", [False, True], ids=["in-order", "other-order"])
def test_a_row_that_names_the_book_is_the_better_partner(client, make_case, members, count, backwards):
    cid = _case(client, make_case, *members[::-1 if backwards else 1])
    found = _why(cid)
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == count, found
    # Nobody's row stays behind in silence: the three are one question.
    assert count or _waiting(cid) == 3


SHARED, FEE = ("2041-03-28 10:00:00", "出", SHOP, "21.00"), {"摘要说明": "手续费"}


@pytest.mark.parametrize("number, shared, back, joined", [
    ("SYN7390T41", (), {}, False), ("SYN7390T41", [SHARED], {}, True), ("7390", (), {}, True), ("20410315100000", (), {}, True),
    # A fee has the number of its payment; words that say it came back need no number of this payment's alone.
    ("SYN7390T41", [("10:00:00", "出", "", "2.00", FEE)], {}, False), ("SYN7390T41", [("10:00:01", "出", "", "2.00", FEE)], {}, False),
    ("SYN7390T41", [SHARED], {"摘要说明": "退汇"}, False),
], ids=["its-own", "a-batch", "too-short", "the-time", "with-its-fee", "a-fee-a-second-later", "written-as-returned"])
def test_only_a_number_of_this_payments_own_says_that_it_came_back(client, make_case, number, shared, back, joined):
    serial = {"交易流水号": number}
    after = [(*row[:4], {**serial, **(row[4] if len(row) > 4 else {})}) for row in shared]
    member = _whole(A, CA, WEEK, WEEK_IN, FIRST, (*PAID, serial), *[row for row in after if len(row[0]) < 9], LAST, *[row for row in after if len(row[0]) > 9],
                    _back("2041-04-10 10:00:00", **serial, **back), start="7000.00")
    assert _rules(_case(client, make_case, member, _b(_says(GOT, NOTE)))) == (["both_books"] if joined else [])


FIRM = "合成贸易有限公司"


@pytest.mark.parametrize("held, book_says, said, joined, other_person", [
    ("合成甲", False, FIRM, True, False), (FIRM, False, "合成甲", True, False), ("合成甲", False, "欧阳戊己", False, True), (FIRM, False, "合成运输有限公司", False, False),
    ("合成甲", False, "合成银行股份有限公司", True, False), ("合成甲", True, FIRM, False, False),
], ids=["a-firm-for-a-person", "a-person-for-a-firm", "two-persons", "two-firms", "sent-through-a-bank", "the-book-says-it"])
def test_a_firm_and_its_person_are_no_two_parties_where_only_the_account_table_names_the_holder(client, make_case, held, book_says, said, joined, other_person):
    rest = _b(_says(GOT, NOTE, 对手户名=said)), _holders((A, CA, held))
    if book_says:
        lines, left = ["交易时间,本方账号,本方卡号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,交易流水号"], 5000
        for at, (clock, way, peer, amount) in enumerate((WEEK, WEEK_IN, *((f"2041-03-15 {row[0]}", *row[1:]) for row in (FIRST, PAID, LAST)))):
            left += float(amount) * (1 if way == "进" else -1)
            lines.append(f"{clock},{A},{CA},{held},{peer},,{way},{amount},{left:.2f},CNY,SYNA{at}")
        cid = _case(client, make_case, *rest)
        register(client, cid, ("own.csv", "\n".join([*lines, ""]).encode()))
    else:
        cid = _case(client, make_case, _a(PAID), *rest)
    assert _rules(cid) == (["both_books"] if joined else []), _why(cid)
    if joined and "银行" not in said:
        [pair] = db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])
        statement = mirror_pairs.rule_pairs(cid, [pair["flow_id"]])[pair["flow_id"]]["statement"]
        assert said in statement and held in statement
    elif not joined:
        # A third person may have paid: such questions of two books stand on one card.
        [question] = _open(cid)
        assert question["facts"].get("other_person", False) is other_person


@pytest.mark.parametrize("books, joined", [
    ((_c(),), True), ((_c(_says(_at(PAID, "09:30:00"), "")),), False), ((_c(_says(_at(PAID, "10:00:30"), SHOP)),), False),
    ((_c(_says(PAID, "", 交易是否成功="失败")),), True), ((_c(), _holders((A, CA, "合成甲"))), False),
], ids=["nothing-there", "an-equal-row-earlier", "an-equal-row-beside", "a-failed-row", "holder-known"])
@pytest.mark.parametrize("backwards", [False, True], ids=["in-order", "other-order"])
def test_the_holder_of_another_book_speaks_against_a_pair_only_where_this_books_is_known(client, make_case, books, joined, backwards):
    members = _a(PAID), _b(_says(GOT, NOTE, 对手户名="合成丙")), _holders((D, "", "合成丙")), *books
    cid = _case(client, make_case, *members[::-1 if backwards else 1])
    assert (_rules(cid) == ["both_books"]) is joined, _why(cid)


def _late(ahead, days=None):
    """Transfers whose receipts B writes so many seconds before A writes the payment: A's book, and B's in two files."""
    books, days = {True: [WEEK, WEEK_IN], False: [WEEK, WEEK_IN]}, days or range(16, 16 + len(ahead))
    for at, (day, early) in enumerate(zip(days, ahead)):
        amount, minute, second = f"{300 + at}.00", *divmod(120 - early, 60)
        for paying, clock, peer in ((True, "10:02:00", B), (False, f"10:{minute:02d}:{second:02d}", NOTE)):
            at_ = lambda time: f"2041-03-{day} {time}"
            books[paying] += [(at_(f"0{8 + at // 8}:{10 + at}:00"), "进", SHOP, "2.00"), (at_(clock), "出" if paying else "进", peer, amount), (at_("19:00:00"), "进", SHOP, "2.00")]
    *_, one, two, three = books[False]
    balance = 5000 + sum(float(row[3]) * (1 if row[1] == "进" else -1) for row in books[False][:-3])
    return _whole(A, CA, *books[True]), _whole(B, "", *books[False][:-3]), _whole(B, "", one, two, three, start=f"{balance:.2f}")


@pytest.mark.parametrize("ahead, days, count", [
    ((60, 65, 75), None, 3), ((60, 65), None, 0), ((60, 65, 85), None, 0), ((60, 65, 70), (16, 16, 17), 0),
], ids=["three", "two", "too-unlike", "two-days"])
def test_a_receipt_before_its_payment_is_a_late_clocks_where_three_days_show_it(client, make_case, ahead, days, count):
    cid = _case(client, make_case, *_late(ahead, days))
    pairs = db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])
    assert len(pairs) == count and _waiting(cid) == 2 * (len(ahead) - count), _why(cid)
    if count:
        assert "时钟不一致" in mirror_pairs.rule_pairs(cid, [pairs[0]["flow_id"]])[pairs[0]["flow_id"]]["statement"]


@pytest.mark.parametrize("peer, got, day, joined", [
    (NOTE, "14:02:02", 17, 1), (A, "14:02:02", 17, 1), (A, "14:00:55", 17, 4), (A, "14:02:02", 21, 4),
], ids=["on-time-by-this-rule", "on-time-by-another-rule", "as-late", "on-time-days-later"])
def test_a_transfer_that_is_on_time_speaks_against_a_late_clock(client, make_case, peer, got, day, joined):
    """Three receipts stand about a minute before their payments, and a fourth transfer of the two books, this way, stands right."""
    books = {True: [WEEK, WEEK_IN], False: [WEEK, WEEK_IN]}
    moves = [(f"2041-03-{16 + at}", "10:02:00", f"10:0{(120 - early) // 60}:{(120 - early) % 60:02d}", NOTE, f"{300 + at}.00") for at, early in enumerate((60, 65, 70))]
    for date, paid, received, other, amount in sorted([*moves, (f"2041-03-{day}", "14:02:00", got, peer, "400.00")]):
        for paying, clock, end in ((True, paid, B), (False, received, other)):
            books[paying] += [(f"{date} {'08' if clock < '12' else '13'}:00:00", "进", SHOP, "2.00"),
                              (f"{date} {clock}", "出" if paying else "进", end, amount),
                              (f"{date} {'11' if clock < '12' else '19'}:00:00", "进", SHOP, "2.00")]
    cid = _case(client, make_case, _whole(A, CA, *books[True]), _whole(B, "", *books[False]))
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == joined, _why(cid)


@pytest.mark.parametrize("said, later, joined", [
    (FIRM, "合成甲", False), (FIRM, "", False), (FIRM, "欧阳戊己", True), (FIRM, FIRM, True), ("合成甲", "合成甲", True),
], ids=["the-holder", "nobody", "another-person", "the-same-firm", "no-other-name"])
def test_a_row_under_his_own_name_goes_before_one_under_a_firms(client, make_case, said, later, joined):
    """B receives as much the next morning as well."""
    next_day = ("2041-03-16 09:30:00", "进", "", "300.00", {"对手户名": later})
    receipts = _whole(B, "", WEEK, WEEK_IN, FIRST, _says(GOT, NOTE, 对手户名=said), LAST, next_day, ("2041-03-16 19:00:00", "进", SHOP, "2.00"))
    cid = _case(client, make_case, _a(PAID), receipts, _holders((A, CA, "合成甲")))
    assert (_rules(cid) == ["both_books"]) is joined, _why(cid)
    assert joined or _waiting(cid) == 2


def test_late_clocks_are_judged_again_when_a_file_comes_or_goes(client, make_case):
    one, two, third = _late((60, 65, 75))
    cid = _case(client, make_case, two, one)
    joined = lambda: len(db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid]))
    assert joined() == 0 and _waiting(cid) == 4
    known = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])}
    accepted(client, cid, [third], scope_bank=None)
    assert joined() == 3 and _waiting(cid) == 0
    [batch] = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])} - known
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert joined() == 0 and _waiting(cid) == 4


@pytest.mark.parametrize("calls, holder_of_b, paid_to, said, joined", [
    ("司马庚辛", "", "", "欧阳戊己", False), ("司马庚辛", "", "", "司马庚辛", True), ("", "", "", "欧阳戊己", True),
    ("司马庚辛", "", "", "美团", True), ("司马庚辛", "", "", "待清算商户款项", True), ("司马庚辛", "", "", "合成某某便利商店", True),
    ("", "司马庚辛", "欧阳戊己", "", False), ("", "司马庚辛", "司马庚辛", "", True), ("", "司马庚辛", "合成某某便利商店", "", True),
], ids=["others-call-him-otherwise", "others-call-him-so", "nobody-knows-him", "a-platform", "a-clearing-name", "a-shop",
        "paid-to-another-person", "paid-to-him", "paid-to-a-shop"])
def test_only_a_second_persons_name_on_either_row_keeps_the_pair_open(client, make_case, calls, holder_of_b, paid_to, said, joined):
    """Who holds A's book stands nowhere but in a third book that paid it; who holds B's, in the account table."""
    third = _c(("2041-03-18 10:00:00", "出", A, "77.00", {"对手户名": calls}))
    cid = _case(client, make_case, _a(_says(PAID, B, 对手户名=paid_to)), _b(_says(GOT, NOTE, 对手户名=said)), third,
                *([_holders((B, "", holder_of_b))] if holder_of_b else []))
    assert (_rules(cid) == ["both_books"]) is joined, _why(cid)
    assert joined or _waiting(cid) == 2
