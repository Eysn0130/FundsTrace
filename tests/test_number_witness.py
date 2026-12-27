"""A place in the book's own original may make up for too few payments, and for nothing else (``number_proof``). The search
itself has its own tests; but for the last tests here it is given what it found."""
import sys
from types import SimpleNamespace

import pytest

from app import db, number_proof
from app.services import decisions
from app.services.decisions import evidence_number
from test_mirror_cards import A, B, CB, D, SEVERAL, SHOP, _book, _case, _holders
from test_number_proof import E, N, PAYMENTS, _members

FEW = PAYMENTS[:1]
CARD = "6217000010000001"


class _Search:
    """The search of the originals, which finds what the test says; ``rows``: those of the book in its table."""
    SETTLED_OWN = evidence_number.SETTLED_OWN

    def __init__(self, cid):
        self.places, self.complete, self.asked = [], True, []
        self.rows = {}
        for row in db.q_raw("""select f.self_account account,s.source_id,r.member_path,r.source_row from flows f
                join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
                join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
                where f.case_id=? order by r.source_row""", [cid]):
            self.rows.setdefault(row["account"], []).append((row["source_id"], row["member_path"], row["source_row"]))

    def add(self, book=B, heading="查询用卡", role="unread", column=9, **more):
        source, member, _ = self.rows[book][0]
        rows = [row for *_, row in self.rows[book]]
        place = SimpleNamespace(**{"source_id": source, "member_path": member, "header_row": 1, "column": column, "heading": heading,
                                   "role": role, "rows": len(rows), "of": len(rows), "alone": len(rows), "with_own": 0, "first": tuple(rows[:3])} | more)
        self.places.append(place)
        return source, member, 1, column

    def search(self, case_id, number, accounts, *, check):
        check()
        self.asked.append((number, tuple(accounts)))
        return SimpleNamespace(places=tuple(self.places), complete=self.complete)


@pytest.fixture
def opened(client, make_case, monkeypatch):
    def build(payments=FEW, *, extra=(), members=None):
        extra = dict(extra)
        extra[B] = [*extra.get(B, ()), ("2041-03-20 09:00:00", "进", SHOP, "9.00")]
        cid = _case(client, make_case, *(members or _members(payments, extra=extra)))
        found = _Search(cid)
        monkeypatch.setitem(sys.modules, "app.services.decisions.evidence_number", found)
        monkeypatch.setattr(decisions, "evidence_number", found, raising=False)
        return cid, found
    return build


def _read(cid):
    return db.q_raw("select * from mirror_card_ends where case_id=? order by all", [cid])


@pytest.mark.parametrize("heading", ["查询用卡", "本户卡片", "主卡号码", "Card No."])
def test_a_place_makes_up_for_too_few_payments(opened, heading):
    cid, found = opened()
    witness = found.add(heading=heading)
    assert number_proof.prove(cid, N, B).reason == "few_books"
    for prove in (number_proof.prove, number_proof.confirm):
        answer = prove(cid, N, B, witness=witness)
        assert (answer.proved, answer.reason, len(answer.payments)) == (True, number_proof.STATED, 1)
    assert found.asked == [(N, (B,))] * 2 and not _read(cid)


@pytest.mark.parametrize("heading", [
    "", "商户代码", "凭证号", "交易发生地", "摘要说明", "原卡号", "已销户卡号", "对方账号", "担保人账号", "代办人卡号", "收款账号", "停用卡号", "受益人卡号", "子女卡号", "社保卡号", "加油卡号", "到期卡号", "收费账号", "保证人账号", "附属卡号", "Former card"])
def test_a_heading_that_speaks_of_something_else_lifts_nothing(opened, heading):
    cid, found = opened()
    assert number_proof.prove(cid, N, B, witness=found.add(heading=heading)) == (False, "witness_heading", (), ())


@pytest.mark.parametrize("more,reason", [
    ({"role": "outside"}, "witness_missing"), ({"role": "candidate"}, "witness_not_a_column"), ({"role": "unknown"}, "witness_not_a_column"),
    ({"role": "other"}, "witness_other_party"), ({"rows": 99}, "witness_other_rows"), ({"of": 99}, "witness_other_rows"), ({"alone": 0}, "witness_other_rows"),
    ({"first": (999,)}, "witness_other_rows")])
def test_a_place_that_is_not_the_books_own_column_lifts_nothing(opened, more, reason):
    cid, found = opened()
    assert number_proof.prove(cid, N, B, witness=found.add(**more)).reason == reason


def test_a_column_that_names_the_number_as_the_other_party_speaks_against_every_place(opened):
    cid, found = opened()
    witness = found.add()
    found.add(heading="对方卡号", role="other", column=5)
    assert number_proof.prove(cid, N, B, witness=witness).reason == "witness_other_party"


@pytest.mark.parametrize("heading,alone,reason", [
    ("原销户卡号", 1, "witness_contradicted"), ("原销户卡号", 0, "witness_contradicted"), ("担保人", 0, "witness_contradicted"), ("原因说明", 0, number_proof.STATED), ("主卡号码", 1, number_proof.STATED)])
def test_another_column_that_says_otherwise_of_the_number_is_heard(opened, heading, alone, reason):
    cid, found = opened()
    witness = found.add()
    found.add(heading=heading, column=11, alone=alone)
    assert number_proof.prove(cid, N, B, witness=witness).reason == reason


def test_a_place_must_stand_there_when_it_is_asked_again(opened):
    cid, found = opened()
    witness = found.add()
    kept = found.search(cid, N, (B,), check=lambda: None)
    assert number_proof.prove(cid, N, B, witness=witness, found=kept).proved and len(found.asked) == 1
    found.complete = False
    assert number_proof.confirm(cid, N, B, witness=witness).reason == "witness_incomplete"
    found.places.clear()
    found.complete = True
    assert number_proof.confirm(cid, N, B, witness=witness).reason == "witness_missing"


@pytest.mark.parametrize("extra,reason", [
    ({D: [("2041-03-01 10:00:03", "进", A, "300.00")]}, "another_book"),
    ({B: [("2041-03-01 10:00:40", "进", A, "300.00")]}, "no_free_pair")])
def test_a_place_lifts_no_other_reason(opened, extra, reason):
    cid, found = opened(extra=extra)
    assert number_proof.prove(cid, N, B, witness=found.add()).reason == reason and not found.asked


def test_what_the_rows_around_say_is_heard_before_a_write(opened):
    """A third book paid the same book the same sum a little later, and that book does not show it."""
    cid, found = opened(extra={D: [("2041-03-01 10:06:00", "出", B, "300.00")]})
    witness = found.add()
    assert number_proof.prove(cid, N, B, witness=witness).proved
    assert number_proof.confirm(cid, N, B, witness=witness) == (False, "no_free_pair", (), ()) and not _read(cid)


def test_enough_payments_need_no_place(opened):
    cid, found = opened(PAYMENTS)
    assert number_proof.prove(cid, N, B, witness=("gone", "", 1, 1)).reason != number_proof.STATED and not found.asked


@pytest.mark.parametrize("cells,also,alone,reason", [
    ([CARD] * 3, (), False, number_proof.STATED), ([CARD, CARD, ""], (), False, "witness_other_rows"),
    ([CARD] * 3, [("原销户卡号", [CARD, "", ""])], False, "witness_contradicted"),
    # The book moves money with the payer alone: the number in every row may be the payer's.
    ([CARD] * 3, (), True, "witness_one_party")])
def test_the_place_is_found_in_the_original_itself(client, make_case, cells, also, alone, reason):
    from app.services.decisions import evidence_number
    from test_number_search import _book as statement
    from test_proven_destinations import A as PAYER, B as BOOK, C as OTHER, imported
    cid = make_case()
    imported(client, cid, statement(PAYER, [("2026-03-01 10:00:00", CARD, "付", "100.00", "S0001"), ("2026-03-09 10:00:00", OTHER, "付", "7.00", "S0002")]), "payer.csv")
    third = PAYER if alone else OTHER
    rows = [("2026-02-01 10:00:00", third, "付", "1.00", "T0001"), ("2026-03-01 10:00:02", PAYER, "收", "100.00", "T0002"),
            ("2026-04-01 10:00:00", third, "付", "1.00", "T0003")]
    imported(client, cid, statement(BOOK, rows, extra=[("查询用卡", cells), *also]), "book.csv")
    [book] = [row["self_account"] for row in db.q_raw("select distinct self_account from ledger_key_flows where case_id=? and raw_self_account=?", [cid, BOOK])]
    found = evidence_number.search(cid, CARD, [BOOK], check=lambda: None)
    [place] = [place for place in found.places if place.heading == "查询用卡"]
    witness = place.source_id, place.member_path, place.header_row, place.column
    before = _read(cid)
    assert number_proof.prove(cid, CARD, book).reason == "few_books"
    assert number_proof.prove(cid, CARD, book, witness=witness, found=found).reason == reason
    answer = number_proof.confirm(cid, CARD, book, witness=witness)
    assert (answer.reason, len(answer.payments)) == (reason, int(answer.proved)) and _read(cid) == before


W, R, REST = ("2041-03-01 10:00:00", "出", N, "300.00"), ("2041-03-01 10:00:02", "进", A, "300.00"), ("2041-03-20 09:00:00", "进", SHOP, "9.00")


@pytest.mark.parametrize("members", [
    # A second payment that writes only its day, or only its minute; its own book's number; a card of two books.
    [_book(A, "", W, ("2041-03-01", "出", "", "300.00")), _book(B, "", R, REST)],
    [_book(A, "", W, ("2041-03-01", "出", "6222000099990015", "300.00")), _book(B, "", R, REST)],
    [_book(A, "", ("2041-03-01 10:01", "出", N, "300.00"), ("2041-03-01 09:59", "出", "", "300.00")),
     _book(B, "", ("2041-03-01 10:01:30", "进", A, "300.00"), REST)],
    [_book(A, "", W, ("2041-03-01 10:00:01", "出", A, "300.00")), _book(B, "", R, REST)],
    [_book(A, "", W, ("2041-03-01 10:00:01", "出", CB, "300.00")), _book(B, "", R, REST), _book(D, ""), SEVERAL],
    # One to nobody named, three minutes before.
    [_book(A, "", W, ("2041-03-01 09:57:00", "出", "", "300.00")), _book(B, "", R, REST)],
    # A second receipt that writes only its day: in the book, and in a third one that names the payer.
    [_book(A, "", W), _book(B, "", R, REST, ("2041-03-01", "进", "", "300.00"))],
    [_book(A, "", W), _book(B, "", R, REST), _book(D, "", ("2041-03-01", "进", A, "300.00"))],
    # The payee is written by the name of another person, one character longer.
    [_book(A, "", (*W, {"对手户名": "张三丰"})), _book(B, "", R, REST), _holders((B, "", "张三"))],
], ids=["day", "day, unknown number", "minute", "own number", "card of two", "three minutes", "receipt by day", "third book by day", "name"])
def test_a_second_row_is_a_rival_whatever_its_cells_leave_open(opened, members):
    cid, found = opened(members=members)
    witness = found.add()
    for prove in (number_proof.prove, number_proof.confirm):
        assert prove(cid, N, B, witness=witness) == (False, "no_free_pair", (), ())


def test_the_number_under_another_persons_name_speaks_against_every_place(opened):
    """Another book paid the number on another day, to 王五六."""
    cid, found = opened(members=[_book(A, "", W), _book(B, "", R, REST), _holders((B, "", "合成乙")),
                                 _book(D, "", ("2041-03-06 10:00:00", "出", N, "80.00", {"对手户名": "王五六"}))])
    assert number_proof.prove(cid, N, B, witness=found.add()).reason == "witness_other_name"


def test_a_payment_of_the_book_to_the_number_speaks_against_every_place(opened):
    cid, found = opened(extra={B: [("2041-03-08 09:00:00", "出", N, "55.00")]})
    assert number_proof.prove(cid, N, B, witness=found.add()).reason == "witness_other_party" and not found.asked


def test_a_pair_told_apart_on_a_copy_of_the_payment_stays_apart(opened, monkeypatch):
    cid, found = opened(members=[_book(A, "", W, ("2041-03-01 10:00:01", "出", D, "300.00")), _book(B, "", R, REST), _book(D, "")])
    rows = db.q_raw("select id,raw_self_account own,raw_payee_account payee from ledger_key_flows where case_id=? and amount=300", [cid])
    [kept], [copy], [receipt] = ([row["id"] for row in rows if test(row)] for test in (
        lambda row: row["payee"] == N, lambda row: row["payee"] == D, lambda row: row["own"] == B))
    db.x("insert into same_side_folds values (?,?,?),(?,?,?)", [cid, kept, kept, cid, copy, kept])
    witness = found.add()
    assert number_proof.prove(cid, N, B, witness=witness).proved
    monkeypatch.setattr(number_proof.mirror_pairs, "_standing", lambda case_id: ({frozenset((copy, receipt)): ("separate", "d")}, {}, {}))
    assert number_proof.prove(cid, N, B, witness=witness).reason == "contradicted"


def test_a_column_the_import_settled_as_own_still_needs_the_whole_proof(opened):
    """主账号 may mean the customer's number: the import's reading replaces the question, never the evidence."""
    cid, found = opened()
    witness = found.add(heading="主账号", role="own")
    assert number_proof.prove(cid, N, B, witness=witness).reason == number_proof.STATED
    [place] = found.places
    place.alone -= 1
    assert number_proof.prove(cid, N, B, witness=witness).reason == "witness_other_rows"
    place.alone, place.heading = place.rows, "原主账号"
    assert number_proof.prove(cid, N, B, witness=witness).reason == "witness_heading"


@pytest.mark.parametrize("role,heading,reason", [
    ("read", "本户卡片", "witness_not_a_column"), ("candidate", "本户卡片", "witness_not_a_column"), ("unread", "业主账号", "witness_heading"), ("unread", "入账账号", "witness_not_asked")])
def test_another_use_an_undecided_one_and_a_word_for_somebody_state_nothing(opened, role, heading, reason):
    cid, found = opened()
    assert number_proof.prove(cid, N, B, witness=found.add(heading=heading, role=role)).reason == reason
