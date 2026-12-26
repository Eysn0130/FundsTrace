"""What the proof of a number (``number_proof``) does to the case: its payments with a receipt of their own are counted
once, nothing else of the number is read, and it all goes back with the files or the answers it rests on."""
import pytest

from app import account_keys, analysis_snapshot, db, mirror_pairs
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
