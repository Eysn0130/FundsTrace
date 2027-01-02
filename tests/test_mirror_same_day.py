"""A pair of one day that only one of its two rows ties to the other's book is asked about (v64).

A pays B 4300.17. One book writes the other's number, or its holder's name beside a number nothing explains. The other
writes no number at all, one nothing explains, or the day alone. Both counted, with nothing to say so.
"""
import csv
import io
import time

import pytest

from app import db, mirror_cards, mirror_pairs
from app.services.decisions import number_question
from test_mirror_mutual import register
from test_mirror_pending_groups import decide
from test_mirror_recheck_fixes import track_all

A, B, C, X = "622200000000000101", "622200000000000202", "622200000000000303", "622200000000000909"
NAMES = {A: "张三", B: "李四", C: "赵六"}
ZH = ["本方账号", "本方户名", "对方账号", "对方户名", "{}", "借贷标志", "交易金额", "币种", "摘要"]
EN = ["Account Number", "Account Name", "Counterparty Account", "Counterparty Name", "{}", "Debit/Credit", "Amount", "Currency", "Description"]
DAY = {"zh": "记账日期", "en": "Posting Date"}
CLOCK = {"zh": "交易时间", "en": "Transaction Time"}
FLAGS = {"zh": ("借", "贷"), "en": ("D", "C")}


def book(client, cid, own, rows, *, lang="zh", day=False, holder=None):
    """Rows (when, other number, other name, paid) or with an amount, between two of other days and amounts."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([name.format((DAY if day else CLOCK)[lang]) for name in (ZH if lang == "zh" else EN)])
    edge = 7 + int(own[-1])
    for when, number, name, paid, *amount in [("2041-03-01 09:00:00", "", "", True, f"{edge}.01"), *rows, ("2041-03-28 09:00:00", "", "", True, f"{edge}.02")]:
        writer.writerow([own, NAMES[own] if holder is None else holder, number, name, when, FLAGS[lang][not paid], *(amount or ["4300.17"]), "CNY", ""])
    register(client, cid, (f"{own}.csv", out.getvalue().encode("utf-8-sig")))


def groups(cid):
    return [sorted(map(int, row["ids"])) for row in db.q_raw(
        "select list(flow_id) ids from mirror_group_members where case_id=? group by group_key order by group_key", [cid])]


def moved(cid):
    return [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=4300.17 order by id", [cid])]


def folded(cid):
    return db.q_raw("select count(*) n from mirror_pairs where case_id=? and flow_id<>peer_id", [cid])[0]["n"]


def registered(monkeypatch, holders):
    """The account table gives these accounts these holders."""
    made = mirror_cards._Links.__init__

    def init(self, case_id):
        made(self, case_id)
        for account, name in holders.items():
            self.names[account].add(name)
    monkeypatch.setattr(mirror_cards._Links, "__init__", init)


PAID, GOT = "2041-03-15 10:00:00", "2041-03-15 10:00:20"


@pytest.mark.parametrize("lang", ["zh", "en"])
@pytest.mark.parametrize("ours,theirs", [(True, False), (False, True), (True, True)])
@pytest.mark.parametrize("number,name,back", [(X, "", True), (X, "李*", True), (X, "李四", False), (X, "李四", True), (B, "李四", False)])
def test_a_row_written_to_the_day_alone_waits_with_the_one_that_may_be_its_own(client, make_case, lang, ours, theirs, number, name, back):
    cid = make_case("Synthetic day alone")
    book(client, cid, A, [(PAID, number, name, True)], lang=lang, day=ours)
    book(client, cid, B, [(GOT, A, NAMES[A], False) if back else (GOT, "", "", False)], lang=lang, day=theirs)
    assert folded(cid) == 0 and groups(cid) == [moved(cid)]
    # It is the user's question: no number question is made of it.
    assert number_question.pending(cid) == []


@pytest.mark.parametrize("when,name", [("10:03:00", ""), ("10:03:00", "张三"), ("16:30:00", ""), ("10:03:00", "张*")])
@pytest.mark.parametrize("payment_blank", [False, True])
def test_a_row_with_a_time_and_no_number_waits_later_that_day(client, make_case, when, name, payment_blank):
    cid = make_case("Synthetic blank")
    said = "李*" if name == "张*" else "李四" if name else ""
    book(client, cid, A, [(PAID, "", said, True) if payment_blank else (PAID, B, "李四", True)])
    book(client, cid, B, [(f"2041-03-15 {when}", A, "张三", False) if payment_blank else (f"2041-03-15 {when}", "", name, False)])
    assert folded(cid) == 0 and groups(cid) == [moved(cid)]


@pytest.mark.parametrize("when", ["10:03:00", "10:40:00", "17:00:00"])
@pytest.mark.parametrize("name", ["", "李四"])
@pytest.mark.parametrize("payment_names", [True, False])
def test_a_number_nothing_explains_waits_later_that_day(client, make_case, when, name, payment_names):
    cid = make_case("Synthetic late number")
    book(client, cid, A, [(PAID, B, "李四", True) if payment_names else (PAID, X, name, True)])
    book(client, cid, B, [(f"2041-03-15 {when}", X, name and "张三", False) if payment_names else (f"2041-03-15 {when}", A, "张三", False)])
    assert folded(cid) == 0 and groups(cid) == [moved(cid)]


@pytest.mark.parametrize("amounts,open_groups", [(("77.31", "78.32"), 3), (("4300.17", "4300.17"), 1)])
def test_the_questions_for_the_models_stay_the_same(client, make_case, monkeypatch, amounts, open_groups):
    """One payment to the number is answered at once, which is a number question; two more are answered later that day,
    of other amounts or of the same, where the rows wait in one group."""
    two, three = amounts
    cid = make_case("Synthetic number question")
    book(client, cid, A, [(PAID, X, "", True), ("2041-03-17 10:00:00", X, "", True, two), ("2041-03-18 10:00:00", X, "", True, three)])
    book(client, cid, B, [(GOT, A, "张三", False), ("2041-03-17 10:30:00", A, "张三", False, two), ("2041-03-18 15:00:00", A, "张三", False, three)])

    def asked():
        number_question._kept.clear()
        return number_question.candidates(cid, 0), number_question.pending(cid)
    with_rule, count = asked(), len(groups(cid))
    monkeypatch.setattr(mirror_cards, "_same_day", lambda *args: [])
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert (count, len(groups(cid))) == (open_groups, 1)
    assert asked() == with_rule and len(with_rule[1]) == 1


def test_a_holder_only_the_account_table_names(client, make_case, monkeypatch):
    """The receipt names the payer's holder, whom the payer's own rows never write."""
    cid = make_case("Synthetic register")
    registered(monkeypatch, {A: "张三"})
    book(client, cid, A, [(PAID, B, "李四", True)], holder="")
    book(client, cid, B, [(GOT, "", "张三", False)])
    assert groups(cid) == [moved(cid)]


@pytest.mark.parametrize("payment,receipts,day", [
    ((PAID, B, "李四", True), [("2041-03-15 09:40:00", "", "", False)], False),  # Booked before the payment.
    ((PAID, B, "李四", True), [("2041-03-16 10:00:00", "", "", False)], True),  # Another day.
    ((PAID, B, "李四", True), [(GOT, "", "", False, "4300.18")], True),
    ((PAID, B, "李四", True), [(GOT, "", "", False), ("2041-03-15 11:00:00", "", "", False)], True),  # Two may be it.
    ((PAID, "", "", True), [(GOT, "", "", False)], True),  # Amount and day alone.
    ((PAID, X, "", True), [(GOT, "", "", False)], True),
    ((PAID, B, "李四", True), [(GOT, "6222********0404", "", False)], True),  # A number that is not A's.
    ((PAID, B, "李四", True), [(GOT, "6.2284E+17", "", False)], True),  # Nor these digits.
    ((PAID, X, "王五", True), [("2041-03-15 10:20:00", A, "张三", False)], False),
    ((PAID, X, "", True), [("2041-03-15 10:20:00", A, "王五", False)], False),
])
def test_what_speaks_against_it_or_says_too_little_asks_nothing(client, make_case, payment, receipts, day):
    cid = make_case("Synthetic silent")
    book(client, cid, A, [payment])
    book(client, cid, B, receipts, day=day)
    assert folded(cid) == 0
    if len(receipts) == 1:
        assert groups(cid) == []
        return
    # The posting-day column provides no order of payment. Under v84 the two
    # prints that are themselves in question leave *both* competitors visible.
    # No automatic choice and no reduction in the number of observations.
    from test_competing_book_51 import _check
    assert day and len(receipts) == 2
    payment_id, one, two = moved(cid)
    [pair] = db.q_raw("select left_id,right_id,judged from same_side_group_pairs where case_id=?", [cid])
    assert pair["judged"] is None and {pair["left_id"], pair["right_id"]} == {one, two}
    assert groups(cid) == [[payment_id, one, two]]
    positions = [("table.csv", 3, A), ("table.csv", 3, B), ("table.csv", 4, B)]
    _check(client, cid, "4300.17", positions, 1, 2)


@pytest.mark.parametrize("payment,receipt", [((PAID, X, "王五", True), (GOT, A, "张三", False)), ((PAID, B, "李四", True), (GOT, "", "王五", False))])
def test_another_persons_name_beside_a_row_that_names_the_book_is_asked_about(client, make_case, payment, receipt):
    """One book names the other's very account. That the other writes somebody else's name leaves it open, not silent (v96)."""
    cid = make_case("Synthetic other name")
    book(client, cid, A, [payment])
    book(client, cid, B, [receipt], day=True)
    assert folded(cid) == 0 and groups(cid) == [moved(cid)]


def test_two_unrelated_candidates_are_asked_about_together(client, make_case):
    # With different source precision these two receipts are not an open
    # same-side pair. Amount, date and the account alone cannot pick either: all three count, and since v96 (mirror_couples)
    # the question shows both receipts, where nothing was said of it before.
    cid = make_case("Synthetic unmatched receipts")
    book(client, cid, A, [(PAID, B, "李四", True)])
    book(client, cid, B, [(GOT, "", "", False), ("2041-03-15", "", "", False)], day=True)
    assert not db.q_raw("select 1 from same_side_group_pairs where case_id=?", [cid])
    assert len(moved(cid)) == 3 and folded(cid) == 0 and groups(cid) == [moved(cid)]


@pytest.mark.parametrize("third", [("2041-03-15 10:30:00", B, "李四", True), ("2041-03-15 10:30:00", "", "", True)])
def test_a_second_payment_that_may_be_the_receipts_is_asked_about_as_well(client, make_case, third):
    cid = make_case("Synthetic two payments")
    book(client, cid, A, [(PAID, B, "李四", True)])
    book(client, cid, C, [third])
    book(client, cid, B, [(GOT, "", "", False)], day=True)
    # Counted, and asked since v96. The question holds every row that names the book; C's row that names nobody is in none.
    one, two, got = moved(cid)
    assert folded(cid) == 0 and groups(cid) == [[one, two, got] if third[1] else [one, got]]


@pytest.mark.parametrize("in_b,in_c", [(1, 1), (1, 9), (9, 1)])
def test_a_holder_of_two_books_leaves_open_which_was_paid(client, make_case, in_b, in_c):
    cid = make_case("Synthetic two books of one holder")
    book(client, cid, A, [(PAID, X, "李四", True)])
    for own, count in ((B, in_b), (C, in_c)):
        book(client, cid, own, [(f"2041-03-15 1{k}:00:00", "", "", False) for k in range(count)], day=True, holder="李四")
    assert groups(cid) == []


@pytest.mark.parametrize("names_back", [False, True])
def test_the_book_that_names_the_payer_is_not_hidden_behind_another(client, make_case, monkeypatch, names_back):
    """The holder of B and C stands in the account table alone; C's receipt writes the payer's number."""
    cid = make_case("Synthetic register of two")
    registered(monkeypatch, {B: "李四", C: "李四"})
    book(client, cid, A, [(PAID, X, "李四", True)])
    book(client, cid, B, [(GOT, "", "", False)], day=True, holder="")
    if names_back:
        book(client, cid, C, [(GOT, A, "张三", False)], day=True, holder="")
    found = groups(cid)
    # Two may be it, and neither is offered as the only one: the question holds both (v96).
    assert found == [moved(cid)]


def test_a_pair_that_waits_already_is_asked_about_once(client, make_case):
    cid = make_case("Synthetic once")
    # Both name the other's book: the ordinary question. The second pair is this rule's.
    book(client, cid, A, [(PAID, B, "李四", True), ("2041-03-20 10:00:00", B, "李四", True, "99.31")])
    book(client, cid, B, [(GOT, A, "张三", False), ("2041-03-20 10:00:00", "", "", False, "99.31")], day=True)
    found = groups(cid)
    assert sorted(map(len, found)) == [2, 2] and len({one for group in found for one in group}) == 4


@pytest.mark.parametrize("answer", ["same", "separate"])
def test_the_answer_stands(client, make_case, answer):
    cid = make_case("Synthetic answer")
    book(client, cid, A, [(PAID, B, "李四", True)])
    book(client, cid, B, [(GOT, "", "", False)], day=True)
    pair = moved(cid)
    [group] = track_all(client, cid)["mirror_pending"]
    before = client.get(f"/api/v1/cases/{cid}/stats").json()["flows"]
    assert decide(client, cid, group, answer).status_code == 200
    assert not track_all(client, cid)["mirror_pending"]
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == before - (answer == "same")
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert not track_all(client, cid)["mirror_pending"] and moved(cid) == pair


def test_many_equal_rows_of_a_day_are_not_put_side_by_side(client, make_case):
    """Written straight into the case: 20,000 equal payments and receipts of a day would be 400 million pairs."""
    cid = make_case("Synthetic dense")
    book(client, cid, A, [(PAID, B, "李四", True)])
    book(client, cid, B, [(GOT, "", "", False)], day=True)
    assert groups(cid) == [moved(cid)]
    names = [row["c"] for row in db.q_raw("select column_name c from information_schema.columns where table_name='flows' and column_name<>'id' order by ordinal_position")]
    with db.transaction():
        db.x(f"""insert into flows(id,{",".join(names)}) select (select max(id) from flows)+row_number() over (),{",".join("f." + name for name in names)}
            from flows f, range(20000) where f.case_id=? and f.amount=4300.17""", [cid])
    assert len(moved(cid)) == 40002
    links, classes = mirror_cards._Links(cid), mirror_pairs._Classes(cid)
    start = time.monotonic()
    lots = mirror_cards._may_be_one(cid)
    assert mirror_cards._same_day(cid, links, classes, frozenset(), frozenset(), lots) == []
    assert time.monotonic() - start < 10
