"""What the proof of a number (``number_proof``) does to the case: its payments with a receipt of their own are counted
once, nothing else of the number is read, and it all goes back with the files or the answers it rests on."""
import json

import pytest

from app import account_keys, analysis_snapshot, db, mirror_pairs, number_proof
from test_folder_evidence import accepted
from test_mirror_cards import A, B, D, SHOP, _book, _case, _state
from test_number_proof import E, N, PAYMENTS, _members

N2 = "6222000088880009"
MORE = [(book, clock.replace("2041-03", "2041-04"), amount) for book, clock, amount in PAYMENTS]
ALONE = [(f"2041-03-{day} 15:00:00", "出", N, "777.00") for day in (10, 11, 12)]


def _read_as(cid):
    """{account a written end is read as: how many ends}."""
    return {row["account"]: row["n"] for row in db.q_raw(
        "select account,count(*) n from mirror_card_ends where case_id=? group by 1", [cid])}


def _tied(cid):
    """Whether anything ties the number itself to an account."""
    return bool(db.q_raw("select 1 from card_account_aliases where case_id=? and card=?", [cid, N])
                or db.q_raw("select 1 from standing_ledger_identities where case_id=? and member=?", [cid, N]))


def test_the_numbers_are_cards_a_question_would_be_asked_of():
    assert account_keys.luhn(N) and account_keys.luhn(N2)


def test_the_payments_shown_are_counted_once_and_nothing_else_is_read(client, make_case):
    """Other payments to the number, whose receipts the case has not, stay payments to that number."""
    cid = _case(client, make_case, *_members(extra={A: ALONE}))
    assert _state(client, cid) == (["number"] * 4, 4 + len(ALONE), 0)
    assert _read_as(cid) == {B: 4} and not _tied(cid)
    assert db.q_raw("select count(*) n from effective_flows where case_id=? and payee_account=?", [cid, N])[0]["n"] == len(ALONE)
    [basis] = db.q_raw("select distinct basis from mirror_card_ends where case_id=?", [cid])
    assert basis["basis"].startswith("2 本账与 " + N) and "共 4 笔" in basis["basis"] and B in basis["basis"]


def test_too_little_leaves_every_payment_a_question(client, make_case):
    cid = _case(client, make_case, *_members(PAYMENTS[:2]))
    assert _state(client, cid) == ([], 4, 2) and _read_as(cid) == {}


def test_money_collected_under_one_number_for_several_people_is_nobodys(client, make_case):
    """Two books answer for payments to the number: neither is it, however many payments one of them has."""
    paid = [(book, clock.replace(":00:00", ":30:00"), amount) for book, clock, amount in MORE]
    members = _members(extra={A: [(c, "出", N, a) for b, c, a in paid if b == A], E: [(c, "出", N, a) for b, c, a in paid if b == E],
                              D: [(c[:-1] + "2", "进", b, a) for b, c, a in paid]})
    cid = _case(client, make_case, *members)
    assert _state(client, cid) == ([], 16, 8) and _read_as(cid) == {}


@pytest.mark.parametrize("enough", [True, False])
def test_two_cards_of_one_account_are_each_shown_by_their_own_payments(client, make_case, enough):
    """Taken in turn, neither card may have payments enough."""
    writes = lambda payments, number, book: [(c, "出", number, a) for b, c, a in payments if b == book]
    first, second = (PAYMENTS, MORE) if enough else (PAYMENTS[:2], PAYMENTS[2:])
    books = {book: [*writes(first, N, book), *writes(second, N2, book)] for book in (A, E)}
    books[B] = [(c[:-1] + "2", "进", b, a) for b, c, a in (*first, *second)]
    cid = _case(client, make_case, *(_book(book, "", *rows) for book, rows in books.items()))
    assert _state(client, cid) == ((["number"] * 8, 8, 0) if enough else ([], 8, 4))


def test_a_pair_told_apart_leaves_the_others_to_the_user(client, make_case):
    cid = _case(client, make_case, *_members())
    [one] = db.q_raw("""select list(f.id order by f.id) ids from mirror_pairs m join flows f on f.id=m.flow_id
        where m.case_id=? and f.amount=300""", [cid])
    [rule] = mirror_pairs.rule_groups(cid, one["ids"])
    mirror_pairs.decide(cid, rule["group_key"], one["ids"], "separate", analysis_snapshot.revision(cid))
    assert _state(client, cid) == ([], 8, 3) and _read_as(cid) == {}


def test_the_reading_goes_back_with_the_files_it_rests_on(client, make_case):
    members = _members()
    cid = _case(client, make_case, *members)
    assert _state(client, cid)[0] == ["number"] * 4
    # Another book that answers for one payment takes it back; without that book it stands again.
    accepted(client, cid, [_book(D, "", ("2041-03-01 10:00:05", "进", A, "300.00"))], scope_bank=None)
    assert _state(client, cid)[0] == [] and _read_as(cid) == {}
    [batch] = db.q_raw("select distinct batch_id from flows where case_id=? and self_account like '%303%'", [cid])
    client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _state(client, cid) == (["number"] * 4, 4, 0)


def _ids(cid, amount, *books):
    rows = db.q_raw("select id,raw_self_account own from ledger_key_flows where case_id=? and amount=?", [cid, amount])
    return [next(row["id"] for row in rows if row["own"] == book) for book in books]


def _say(cid, pair, verdict, **options):
    groups = db.q_raw("""select distinct a.group_key from mirror_group_members a join mirror_group_members b using (case_id,group_key)
        where a.case_id=? and a.flow_id=? and b.flow_id=?""", [cid, *pair])
    [group] = groups or mirror_pairs.rule_groups(cid, pair) or mirror_pairs.fact_groups(cid, pair)
    mirror_pairs.decide(cid, group["group_key"], pair, verdict, analysis_snapshot.revision(cid), scope="pair" if groups else "group", **options)


def test_a_payment_to_nobody_named_some_minutes_before_may_be_the_one_received(client, make_case):
    """A paid B, naming nobody, and five minutes later N, for somebody without a book here; B's receipt comes late."""
    extra = {A: [("2041-03-09 09:55:00", "出", "", "777.00"), ("2041-03-09 10:00:00", "出", N, "777.00")],
             B: [("2041-03-09 10:00:02", "进", A, "777.00")]}
    cid = _case(client, make_case, *_members(extra=extra))
    assert _state(client, cid)[0] == ["number"] * 4
    assert not db.q_raw("select 1 from mirror_pairs p join flows f on f.id=p.flow_id where p.case_id=? and f.amount=777", [cid])


@pytest.mark.parametrize("actor", ["user", "model"])
def test_an_answer_for_another_book_speaks_against_this_one(client, make_case, actor):
    extra = {A: [("2041-03-09 10:00:00", "出", N, "777.00")], D: [("2041-03-09 10:00:02", "进", A, "777.00")]}
    cid = _case(client, make_case, *_members(extra=extra))
    assert _state(client, cid)[0] == []
    proof = {"model_proof": {"revision": mirror_pairs._model_revision(cid), "claim": "SYN", "scope_digest": "a" * 64}} if actor == "model" else {}
    _say(cid, _ids(cid, 777, A, D), "same", actor=actor, **proof)
    assert _state(client, cid)[0] == ["decided_same"]


def test_a_pair_called_the_same_again_counts_for_the_others(client, make_case):
    cid = _case(client, make_case, *_members(PAYMENTS[:3]))
    assert _state(client, cid)[0] == ["number"] * 3
    pair = _ids(cid, 300, A, B)
    _say(cid, pair, "separate")
    assert _state(client, cid)[0] == []
    _say(cid, pair, "same")
    assert sorted(_state(client, cid)[0]) == ["decided_same", "number", "number"]


def test_another_book_is_heard_where_an_answer_is_asked_again(client, make_case):
    """The user called the fifth payment and B's receipt one transfer; then D's book comes with a receipt of it too."""
    extra = {A: [("2041-03-09 10:00:00", "出", N, "777.00")], B: [("2041-03-09 10:00:02", "进", A, "777.00")]}
    cid = _case(client, make_case, *_members(extra=extra))
    assert _state(client, cid)[0] == ["number"] * 5
    _say(cid, _ids(cid, 777, A, B), "same")
    assert sorted(_state(client, cid)[0]) == ["decided_same"] + ["number"] * 4
    accepted(client, cid, [_book(D, "", ("2041-03-09 10:00:30", "进", A, "777.00"))], scope_bank=None)
    assert _state(client, cid)[0] == [] and _read_as(cid) == {}
    assert number_proof.prove(cid, N, B).reason == "another_book"


def _by_model(cid, pair, claim="SYN"):
    return dict(actor="model", model_proof={"revision": mirror_pairs._model_revision(cid), "claim": claim, "scope_digest": "a" * 64})


@pytest.mark.parametrize("actor", ["user", "model"])
def test_only_a_person_takes_another_books_receipt_out_of_the_way(client, make_case, actor):
    """The fifth payment has a receipt in B's book and one in D's: the rule folds nothing until a person says it is B's."""
    extra = {A: [("2041-03-09 10:00:00", "出", N, "777.00")], B: [("2041-03-09 10:00:02", "进", A, "777.00")],
             D: [("2041-03-09 10:00:30", "进", A, "777.00")]}
    cid = _case(client, make_case, *_members(extra=extra))
    assert _state(client, cid)[0] == []
    pair = _ids(cid, 777, A, B)
    _say(cid, pair, "same", **(_by_model(cid, pair) if actor == "model" else {}))
    assert sorted(_state(client, cid)[0]) == ["decided_same"] + ["number"] * (4 if actor == "user" else 0)
    # The proof behind a question hears the other book as well.
    assert number_proof.prove(cid, N, B).reason == number_proof.confirm(cid, N, B).reason == ("one_book_only" if actor == "user" else "another_book")


@pytest.mark.parametrize("actor", ["user", "model"])
def test_only_a_persons_answer_counts_for_the_others(client, make_case, monkeypatch, actor):
    """Three payments are just enough for the rule. One of them was answered before the rule looked at them."""
    with monkeypatch.context() as before:
        before.setattr(number_proof, "folds", lambda *_args: ([], {}, {}))
        cid = _case(client, make_case, *_members(PAYMENTS[:3]))
        pair = _ids(cid, PAYMENTS[0][2], A, B)
        _say(cid, pair, "same", **(_by_model(cid, pair) if actor == "model" else {}))
        assert _state(client, cid)[0] == ["decided_same"]
    with db._lock, db.case_transaction(cid):
        mirror_pairs.rebuild(cid)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
    assert sorted(_state(client, cid)[0]) == ["decided_same"] + ["number"] * (2 if actor == "user" else 0)


@pytest.mark.parametrize("actor", ["user", "model"])
def test_only_a_person_explains_a_third_books_row_beside_a_pair(client, make_case, actor):
    """Five minutes after the first payment B's book pays A the same amount. A has it from a number nothing explains."""
    unknown = "6228480000009999"
    payments = (("2041-03-01 10:00:00", A, "100.00"), ("2041-03-02 10:00:00", A, "200.00"), ("2041-03-03 10:00:00", E, "300.00"))
    cid = _case(client, make_case,
                _book(A, "", (payments[0][0], "出", N, "100.00"), ("2041-03-01 10:05:02", "进", unknown, "100.00"), (payments[1][0], "出", N, "200.00")),
                _book(E, "", (payments[2][0], "出", N, "300.00")), _book(B, "", ("2041-03-01 10:05:00", "出", A, "100.00")),
                _book(D, "", *((clock[:-1] + "2", "进", payer, amount) for clock, payer, amount in payments)))
    assert _state(client, cid)[0] == []
    [paid] = _ids(cid, 100, B)
    [got] = [row["id"] for row in db.q_raw("select id from ledger_key_flows where case_id=? and raw_payer_account=?", [cid, unknown])]
    _say(cid, [paid, got], "same", **(_by_model(cid, [paid, got]) if actor == "model" else {}))
    assert sorted(_state(client, cid)[0]) == ["decided_same"] + ["number"] * (3 if actor == "user" else 0)
    with db._lock, db.case_transaction(cid):
        assert number_proof.confirm(cid, N, D).proved is (actor == "user")


@pytest.mark.parametrize("actor", ["user", "model"])
@pytest.mark.parametrize("answered", [True, False])
def test_a_payment_decided_to_be_another_books_says_whose_the_number_is(client, make_case, actor, answered):
    """The first payment and a receipt in the book of ``other`` from a number nothing explains are said to be one. B's book may
    have a receipt of it as well (``answered``); four more payments answer there."""
    unknown, other, more = "6222000066660007", "7000000000000606", ("2041-03-20 10:00:00", A, "880.00")
    [_, clock, amount] = PAYMENTS[0]
    members = _members([one for one in PAYMENTS if answered or one != PAYMENTS[0]], extra={
        A: [(more[0], "出", N, more[2]), *([] if answered else [(clock, "出", N, amount)])], B: [(more[0][:-1] + "2", "进", A, more[2])]})
    cid = _case(client, make_case, *members, _book(other, "", (clock[:-1] + "1", "进", unknown, amount)))
    pair = [_ids(cid, amount, A)[0], _ids(cid, amount, other)[0]]
    _force(cid, pair, actor)
    assert "number" not in _state(client, cid)[0]
    assert number_proof.prove(cid, N, B).reason == "another_book"


def _force(cid, pair, actor, verdict="same"):
    """Store an answer about two rows as ``decide`` does, whatever question the case asks today."""
    revision = mirror_pairs._model_revision(cid)
    basis = {"facts": {}, "score_same": None, **({"model_proof": {"revision": revision, "claim": "SYN", "scope_digest": "a" * 64}} if actor == "model" else {})}
    with db._lock, db.case_transaction(cid):
        answered = mirror_pairs.answered_cards(cid)
        mirror_pairs._store(cid, {"verdict": verdict, "actor": actor, "score_same": None, "basis": json.dumps(basis),
                                  "stated": [(pair, dict(zip(pair, ("payer", "payee"))), None)], "sources": mirror_pairs._sources(cid, set(pair)),
                                  "kept": []})
        mirror_pairs._apply_answers(cid, answered)


@pytest.mark.parametrize("holder,answered,folded", [("X", True, 0), ("X", False, 0), ("B", True, 4)])
def test_a_bank_number_shared_with_another_books_receipt_says_whose_the_number_is(client, make_case, holder, answered, folded):
    """The first payment and one receipt have one bank number, second and amount. In X's book it is from a number nothing
    explains, and B's book may have a receipt two seconds later (``answered``). In B's own it is that very receipt."""
    serial, unknown, other = {"交易流水号": "TX30000001"}, "6222000066660007", "7000000000000606"
    first = PAYMENTS[0]
    writes = lambda book: [(clock, "出", N, amount, *([serial] if (own, clock, amount) == first else []))  # noqa: E731
                           for own, clock, amount in PAYMENTS if own == book]
    receipts = [(first[1] if one == first and holder == "B" else one[1][:-1] + "2", "进", one[0], one[2],
                 *([serial] if one == first and holder == "B" else [])) for one in PAYMENTS if one != first or answered]
    more = [] if answered else [("2041-03-20 10:00:00", A, "880.00")]
    books = [_book(A, "", *writes(A), *((clock, "出", N, amount) for clock, _, amount in more)), _book(E, "", *writes(E)),
             _book(B, "", *receipts, *((clock[:-1] + "2", "进", payer, amount) for clock, payer, amount in more))]
    if holder == "X":
        books.append(_book(other, "", (first[1], "进", unknown, first[2], serial)))
    cid = _case(client, make_case, *books)
    assert _state(client, cid)[0].count("number") == folded
    assert number_proof.prove(cid, N, B).proved is bool(folded)
    if holder == "X" and answered:
        # Told apart, the two say nothing of each other.
        _force(cid, [_ids(cid, first[2], A)[0], _ids(cid, first[2], other)[0]], "user", "separate")
        assert _state(client, cid)[0].count("number") == 4


def test_a_decided_payment_is_found_by_whichever_of_its_records_writes_the_number(client, make_case):
    """One payment of A's stands twice in its book, as number M and as N, and is decided to be the one in the book of ``other``."""
    unknown, other = "6222000066660007", "7000000000000606"
    cid = _case(client, make_case, *_members(extra={A: [("2041-03-20 10:00:00", "出", unknown, "880.00"), ("2041-03-20 15:00:00", "出", N, "880.00")]}),
                _book(other, "", ("2041-03-20 10:00:01", "进", A, "880.00")))
    [kept, copy] = [row["id"] for row in db.q_raw(
        "select id from flows where case_id=? and amount=880 and self_account=? order by trade_time", [cid, A])]
    [receipt] = _ids(cid, 880, other)
    _force(cid, [kept, receipt], "user")
    assert number_proof.prove(cid, N, B).proved
    db.x("insert into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [cid, copy, kept])
    assert number_proof.prove(cid, N, B).reason == "another_book"
